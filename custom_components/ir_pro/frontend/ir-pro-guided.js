import {controlledStateFields} from './ir-pro-model.js?v=1.6.0';

const fanNames=['low','medium','high','speed_4','speed_5'];
function groups(d){
  const visit=node=>node?.type!=='group'?[]:node.group==='custom'?(node.children||[]).flatMap(visit):[node];
  return d.rows.flatMap(row=>row.cells||[]).flatMap(visit);
}
const temperatureModes=['cool','heat','auto'];
const extras={light:'Luz',eco:'Eco',turbo:'Turbo',sleep:'Noche'};
const extraIcons={light:'light',eco:'leaf',turbo:'zap',sleep:'moon'};

export function initialGuide(d) {
  const fan=groups(d).find(item=>item.group==='fan');
  const swing=groups(d).find(item=>item.group==='swing');
  const config=d.guide?structuredClone(d.guide.config):{
    mode:'cool',split:false,toggle:false,
    limits:Object.fromEntries([...temperatureModes,'dry','fan'].map(mode=>[mode,{low:16,high:30,step:temperatureModes.includes(mode)?1:0}]))
  };
  if(d.limits){config.limits=structuredClone(d.limits);config.split=new Set(Object.values(d.limits).map(r=>[r.low,r.high].join())).size>1;}
  config.count=fan?.fanSpeedCount??5;
  config.automatic=fan?.fanAuto!==false;
  // A single independent swing key has no folder to read these values from.
  config.positions=swing?.swingPositionCount??0;
  config.continuous=swing?swing.swingAuto!==false:!!config.toggle;
  config.stop=swing?swing.swingOff!==false:!!config.toggle;
  config.toggle=config.toggle&&config.positions===0&&config.continuous&&config.stop;
  return config;
}

export function guideActive(d) {
  const profile=d.guide;
  return !!profile?.enabled&&profile.fields.join()===controlledStateFields(d,{power:true}).join()&&
    (!profile.capabilities||groups(d).filter(item=>item.group==='swing').every(item=>
      item.swingPositionCount===profile.config.positions&&item.swingAuto===profile.config.continuous&&item.swingOff===profile.config.stop))&&
    groups(d).filter(item=>item.group==='fan').every(item=>item.fanSpeedCount===profile.config.count&&item.fanAuto===profile.config.automatic);
}

export function guideStatus(d) {
  if(!guideActive(d))return '';
  const {config,protocol}=d.guide,s=d.state;
  if(!s.power&&d.guide.togglePower)return 'Alternar encendido';
  if(!s.power)return d.guide.samples?.some(step=>step.action==='off')?'Apagado aprendido':'';
  if(config.modes&&!config.modes.includes(s.mode))return '';
  const rule=d.limits[s.mode];
  const cap=d.guide.capabilities?.[s.mode];
  if(d.guide.capabilities)return cap?.fans.includes(s.fan)&&(!cap.step||
    (s.temperature>=cap.low&&s.temperature<=cap.high&&(s.temperature-cap.low)%cap.step===0))?d.guide.label:'';
  const fan=s.fan==='auto'?config.automatic:fanNames.slice(0,config.count).includes(s.fan);
  if(protocol==='lg2'&&fan&&(!temperatureModes.includes(s.mode)||(rule.step===1&&Number.isInteger(s.temperature)&&
    s.temperature>=Math.max(rule.low,16)&&s.temperature<=Math.min(rule.high,30))))return 'Protocolo LG';
  const matching=d.guide.samples?.filter(sample=>sample.state.power&&Object.entries(sample.state)
    .every(([key,v])=>s[key]===v||(key==='temperature'&&!rule.step&&!config.limits[s.mode].step)));
  if(matching?.length)return matching.some(sample=>sample.action==='on')?'Encendido aprendido':'Ajuste aprendido';
  return '';
}

export function limitTarget(d,direction) {
  const {low,high,step}=(d.guide?.capabilities&&guideActive(d)&&d.guide.capabilities[d.state.mode])||d.limits[d.state.mode];
  if(!step)return d.state.temperature;
  return Math.min(high,Math.max(low,low+(Math.round((d.state.temperature-low)/step)+direction)*step));
}

export function stepCount(c) {
  return 2+(c.limits[c.mode].step?2:0)+Math.min(c.count-1,2)+Number(c.automatic)+
    c.positions+Number(c.continuous)+Number(c.stop)+(c.extras||[]).reduce((n,k)=>
      n+(c.extraModes?.[k]?c.extraModes[k].length*(c.dualExtras?.includes(k)?2:1):2),0);
}

// Describe each capture using the requested state, even after Skip or Previous.
export function guideInstruction(plan,index,config,{modes,locale,h,glyph}){
  const {action,state,control,attempt,signal}=plan[index];
  if(action==='off')return {
    title:glyph('power')+h('Graba el apagado'),
    detail:'',
    prepare:h('Deja el mando encendido. Si ya lo está, no toques nada.'),
    press:h('Pulsa una vez el botón de apagar.')
  };
  // An independent swing packet has no climate fields. Show the last requested
  // settings as context, without adding them to the recording.
  const base=action==='swing'?plan.slice(0,index).reverse().find(item=>item.state.fan)?.state:null;
  const target={...base,...state};
  const modeName=modes.find(m=>m.value===target.mode).name;
  const mode=h(modeName);
  const step=config.limits[target.mode].step;
  const climate=mode+(step?' · '+locale.number(target.temperature)+' °C':'');
  const level=fanNames.indexOf(target.fan)+1;
  const fan=target.fan==='auto'?h('Ventilador automático'):h('Ventilador {number}',{number:level});
  const detail=climate+' · '+fan;
  if(action==='extra'||action==='mode_key'){
    const key=control==='turbo'?'Turbo / Jet Mode':control==='light'?'Luz (LIGHT OFF)':control==='sleep'?'Noche (SLEEP)':extras[control];
    const params={key:{i18n:key}};
    const title=glyph(extraIcons[control])+(attempt?h('{key} · {attempt} de 2',{...params,attempt}):
      h(signal==='off'?'Desactivar {key}':'Activar {key}',params)+' · '+mode);
    if(signal==='off')return {
      title,detail:'',
      prepare:h('Deja la función activada en este modo. Si ya lo está, no toques nada.'),
      press:h('Pulsa la tecla que desactiva {key}. Si no existe, elige «Omitir paso».',params)
    };
    if(attempt===2)return {
      title,detail,
      prepare:h('Si la función quedó activa, desactívala. Luego pon {degrees} °C.',{degrees:locale.number(target.temperature)}),
      press:h('Vuelve a pulsar {key} una vez. Comprobaremos si la señal cambia con la temperatura.',params)
    };
    return {
      title,detail,
      prepare:h(attempt?'Enciende el mando si hace falta y pon los ajustes de arriba.':'Enciende el mando si hace falta. Si la función está activa, desactívala. Pon los ajustes de arriba.'),
      press:h('Pulsa {key} una sola vez.',params)
    };
  }
  if(action==='swing'){
    const number=Number(state.swing.split('_')[1]);
    const icon=number?'swing-position-'+number:state.swing==='off'?'swing-off':'swing';
    const title=glyph(icon)+(number?h('Oscilación · Posición {number}',{number}):h(state.swing==='off'?'Parar oscilación':'Oscilación continua'));
    if(config.toggle)return {
      title,detail,
      prepare:h(state.swing==='auto'?'Desactiva la oscilación en el mando si está activa.':'Activa la oscilación en el mando si está parada.'),
      press:h(state.swing==='auto'?'Pulsa Oscilación (SWING) una vez para que las lamas suban y bajen.':'Pulsa de nuevo Oscilación (SWING) para detener las lamas.')
    };
    return {
      title,detail,
      prepare:number?h('Mantén estos ajustes. Con Oscilación (SWING), quédate a un toque de la posición {number}.',{number}):
        h(state.swing==='auto'?'Con SWING, quédate a un toque de la oscilación continua.':
          config.continuous?'Deja activada la oscilación continua en el mando.':'Mantén los ajustes de arriba y busca la tecla de parada.'),
      press:number?h('Pulsa SWING una vez para elegir la posición {number}.',{number}):
        h(state.swing==='auto'?'Pulsa SWING para que las lamas suban y bajen sin parar.':'Pulsa una vez SWING o la tecla que detiene las lamas.')
    };
  }
  const swing=config.stop?'<span class="guide-swing">'+h('Oscilación desactivada')+'</span>':'';
  if(action==='on')return {
    title:glyph('power')+h('Graba el encendido'),detail:detail+swing,
    prepare:h('Enciende el mando, pon los ajustes de arriba y vuelve a apagarlo.'),
    press:h('Pulsa una vez el botón de encendido.')
  };
  if(action==='up'||action==='down'){
    const up=action==='up';
    return {
      title:glyph(up?'plus':'minus')+h(up?'Sube a {degrees} °C':'Baja a {degrees} °C',{degrees:locale.number(target.temperature)}),
      detail:mode+' · '+fan+swing,
      prepare:h('Con el mando encendido, pon {degrees} °C y mantén los demás ajustes.',{degrees:locale.number(target.temperature+(up?-step:step))}),
      press:h(up?'Pulsa una vez el botón de subir (+ o ▲).':'Pulsa una vez el botón de bajar (− o ▼).')
    };
  }
  return {
    title:glyph(level?'fan-speed-'+config.count+'-'+level:'auto')+(level?h('Ventilador · Velocidad {number}',{number:level}):fan),detail:climate+swing,
    prepare:level?h('Deja el ventilador en la velocidad {before}. Usa la tecla FAN si necesitas cambiarla.',{before:level-1}):
      h('Con Ventilador (FAN), quédate a un toque de Automático.'),
    press:level?h('Pulsa FAN una vez para pasar a {number}.',{number:level}):h('Pulsa FAN una vez para elegir Automático.')
  };
}

export function openGuide(ctx) {
  const {d,locale,modes,showModal,modalBody:body,modalFoot:foot,h,field,checkField,selectOptions,glyph,bindText,signal,capture,request,finish}=ctx;
  const config=initialGuide(d),creation=!!ctx.creation;
  if(creation){config.modes=modes.map(m=>m.value);config.extras=[];config.extraModes={};config.dualExtras=[];}
  const fields=controlledStateFields(d,{power:true});
  const canLearn=!ctx.sendOnly&&['power,mode,temperature,fan','power,mode,temperature,fan,swing'].includes(fields.join());
  if(!canLearn&&!ctx.settings){
    showModal('Aprendizaje guiado','<p>'+h('Para esta prueba, configura encendido, modo, temperatura y ventilador como ajustes del mando. La oscilación puede ser independiente.')+'</p>',[{label:'Cancelar'}]);
    return;
  }
  const numbers=(min,max)=>Array.from({length:max-min+1},(_,i)=>({name:String(i+min),value:String(i+min)}));
  const select=(key,label,items,value)=>field(label,'<select name="'+key+'">'+selectOptions(items,String(value))+'</select>');
  const check=(key,label)=>checkField(key,label,config[key]);
  const warning='<p id="form-error" class="warning" role="alert" hidden></p>';
  const q=key=>body.querySelector('[name="'+key+'"]');
  const steps=[{value:'1',name:'1 °C'},{value:'0.5',name:'0,5 °C'},{value:'0',name:'Sin ajuste'}];
  const guideName=d.guide?.label||(d.guide?.protocol==='lg2'?'Protocolo LG':'Aprendizaje parcial');
  const refs=[];
  let plan=[],index=0,controller,timer,result;
  async function start(){
    const life=signal();
    if(q('mode')&&!readSettings())return;
    if(creation&&Object.values(config.extraModes).some(list=>!list.length)){
      const error=body.querySelector('#form-error');
      error.hidden=false;bindText(error,'Selecciona al menos un modo para cada botón según modo.');error.scrollIntoView({block:'nearest'});return;
    }
    if(creation&&(!['heat','cool'].includes(config.mode)||!config.limits[config.mode].step)){
      const error=body.querySelector('#form-error');
      error.hidden=false;bindText(error,'Selecciona Frío o Calor y un paso de temperatura para comparar encendido y ajuste.');
      error.scrollIntoView({block:'nearest'});return;
    }
    const submitted=structuredClone(config);
    for(const button of foot.children)button.disabled=true;
    let response;
    try{response=await request('plan',{config:submitted});}finally{if(!life.aborted)for(const button of foot.children)button.disabled=false;}
    if(life.aborted||JSON.stringify(submitted)!==JSON.stringify(config)){
      if(creation)request('cancel',{}).catch(()=>{});
      return;
    }
    plan=response.plan;
    begin();
  }
  function notice(){
    const rule=config.limits[config.mode];
    showModal('Aprendizaje guiado','<div class="guide-settings"><p>'+
      h('Antes de empezar, comprueba los datos de tu mando. Para corregirlos, pulsa «Configurar mando».')+'</p>'+
      '<div class="guide-group"><strong>'+h(modes.find(m=>m.value===config.mode).name)+' · '+
      (rule.step?rule.low+'–'+rule.high+' °C':h('Sin ajuste'))+'</strong><span>'+
      (config.count===1?h('1 velocidad'):h('{count} velocidades',{count:config.count}))+(config.automatic?' + '+h('Automático'):'')+'</span><span>'+
      h('Posiciones fijas de oscilación')+' · '+config.positions+(config.continuous?' · '+h('Oscilación continua'):'')+
      (config.stop?' · '+h('Parada de la oscilación'):'')+'</span></div>'+
      '<strong class="guide-count">'+h('{count} pasos en total',{count:stepCount(config)})+'</strong><p>'+h('Ten el mando original a mano. Al pulsar «Empezar», IR Pro escuchará la primera señal. Podrás repetir u omitir pasos.')+'</p>'+warning+'</div>',
      [{label:'Cancelar'},{label:'Configurar mando',run:settings},{label:'Empezar',className:'primary',run:start}]);
  }
  const settingButtons=[{label:'Cancelar'},{label:'Empezar',className:'primary',run:start}];
  if(!creation)settingButtons.splice(1,0,{label:'Guardar límites',run:async()=>{
    if(!readSettings())return;
    const life=signal();
    foot.lastElementChild.disabled=true;
    let response;
    try{response=await request('limits',{config:structuredClone(config)});}finally{if(!life.aborted)foot.lastElementChild.disabled=false;}
    if(!life.aborted)finish(response);
  }});
  if(d.guide?.capabilities||!canLearn)settingButtons.pop();
  function extraFields(key,name){
    const selected=config.extraModes[key]??(key==='turbo'?['cool','heat']:[config.mode]);
    const perMode=key in config.extraModes||key==='turbo'&&!config.extras.includes(key);
    return '<div class="guide-extra">'+checkField('extra_'+key,key==='turbo'?'Turbo / Jet Mode':name,config.extras.includes(key))+
      '<div data-extra="'+key+'" class="guide-extra-options" hidden>'+
      checkField('per_mode_'+key,'Botón según modo',perMode)+
      '<div class="guide-extra-options" data-extra-modes="'+key+'">'+
      '<div class="setup-options">'+modes.map(m=>checkField(key+'_'+m.value,m.name,selected.includes(m.value))).join('')+'</div>'+
      checkField('dual_'+key,'Doble acción',config.dualExtras.includes(key))+
      '<span class="small muted">'+h('Marca «Doble acción» solo si quieres grabar cómo activar y desactivar esta función en cada modo.')+'</span></div></div></div>';
  }
  function settings(){
    const testModes=creation||!config.modes?modes:modes.filter(m=>config.modes.includes(m.value));
    showModal('Configuración del mando','<div class="guide-settings">'+
      (d.guide?'<div class="guide-profile"><strong>'+h(guideName)+'</strong><button class="btn" type="button" name="toggleProfile">'+
        h(d.guide.enabled?'Desactivar perfil':'Activar perfil')+'</button></div>':'')+
      '<div class="guide-pair">'+select('mode','Modo de prueba',testModes,config.mode)+
      select('step','Grados por pulsación',steps,config.limits[config.mode].step)+'</div>'+
      '<div class="guide-pair" data-range>'+['low','high'].map((key,i)=>field(i?'Máxima (°C)':'Mínima (°C)',
        '<input type="number" inputmode="numeric" name="'+key+'" min="1" max="99" step="1" required>')).join('')+'</div>'+
      check('split','Límites distintos para cada modo')+
      (creation?'<div class="guide-group"><strong>'+h('Modos del mando')+'</strong><div class="setup-options">'+
        modes.map(m=>checkField('mode_'+m.value,m.name,config.modes.includes(m.value))).join('')+'</div></div>':'')+
      '<div class="guide-group">'+select('count','Velocidades del ventilador sin contar Auto',numbers(1,5),config.count)+
      check('automatic','También tiene velocidad automática')+'</div>'+
      '<div class="guide-group">'+select('positions','Posiciones fijas de oscilación',numbers(0,6),config.positions)+
      check('continuous','Las lamas pueden subir y bajar solas')+check('stop','Se puede detener la oscilación')+
      check('toggle','Un mismo botón para oscilar y parar')+'</div>'+
      (creation?'<div class="guide-group"><strong>'+h('Teclas opcionales')+'</strong>'+
        '<span class="small muted">'+h('Marca solo las teclas que quieras usar. Si una tecla hace algo distinto en Frío y Calor, marca «Botón según modo».')+'</span>'+
        Object.entries(extras).map(([key,name])=>extraFields(key,name)).join('')+'</div>':'')+
      '<div class="guide-count" role="status"></div><p class="small muted" data-guide-note></p><p class="small muted">'+
      h(creation?'Usa Frío o Calor. Desactiva las funciones especiales del mando original. Al pulsar «Empezar», IR Pro escuchará la primera señal.':
        d.guide?.capabilities||!canLearn?'Puedes cambiar los límites de temperatura sin volver a grabar las señales.':
        'Para cambiar solo la temperatura, pulsa «Guardar límites». Para grabar las señales, pulsa «Empezar».')+'</p>'+warning+'</div>',settingButtons,()=>{
        const life=signal();
        function refresh(){
          const rule=config.limits[config.mode];
          if(d.guide?.capabilities||!canLearn){
            for(const field of ['count','automatic','positions','continuous','stop','toggle'])q(field).disabled=true;
          }
          q('low').value=rule.low;q('high').value=rule.high;q('step').value=rule.step;
          q('step').disabled=!temperatureModes.includes(config.mode);
          body.querySelector('[data-range]').hidden=!rule.step;
          q('toggle').closest('label').hidden=!!config.positions||!config.continuous||!config.stop;
          q('toggle').checked=config.toggle;
          const note=body.querySelector('[data-guide-note]');
          if(creation){
            for(const m of modes){
              const box=q('mode_'+m.value);
              box.disabled=m.value===config.mode;
              if(box.disabled)box.checked=true;
            }
            config.modes=modes.filter(m=>q('mode_'+m.value).checked).map(m=>m.value);
            config.extraModes={};config.dualExtras=[];
            for(const key of Object.keys(extras)){
              body.querySelector('[data-extra="'+key+'"]').hidden=!config.extras.includes(key);
              const byMode=q('per_mode_'+key).checked;
              body.querySelector('[data-extra-modes="'+key+'"]').hidden=!byMode;
              for(const m of modes)q(key+'_'+m.value).closest('label').hidden=!config.modes.includes(m.value);
              if(byMode&&config.extras.includes(key))config.extraModes[key]=config.modes.filter(value=>q(key+'_'+value).checked);
              if(config.extraModes[key]&&q('dual_'+key).checked)config.dualExtras.push(key);
            }
          }
          note.hidden=creation||!canLearn||!!d.guide?.capabilities||fields.length===4&&['cool','heat'].includes(config.mode)&&rule.step===1&&[3,5].includes(config.count);
          if(!note.hidden)bindText(note,'Con estos ajustes se guardará cada señal por separado. La detección de LG requiere Frío o Calor, saltos de 1 °C, 3 o 5 velocidades y oscilación independiente.');
          body.querySelector('.guide-count').hidden=!!d.guide?.capabilities||!canLearn;
          bindText(body.querySelector('.guide-count'),'{count} pasos en total',{count:stepCount(config)});
        }
        body.addEventListener('change',event=>{
          if(!readSettings()){q('mode').value=config.mode;return;}
          if(event.target===q('mode'))config.mode=q('mode').value;
          refresh();
        },{signal:life});
        q('toggleProfile')?.addEventListener('click',async event=>{
          const button=event.currentTarget;button.disabled=true;
          try{
            const response=await request(d.guide.enabled?'disable':'enable',{});
            if(!life.aborted)finish(response);
          }catch(error){if(!life.aborted){showError(error);button.disabled=false;}}
        },{signal:life});
        refresh();
      });
  }
  function showError(error){
    const status=body.querySelector('#form-error');
    status.hidden=false;status.textContent=locale.error(error);
  }
  function readSettings(){
    const low=q('low').valueAsNumber,high=q('high').valueAsNumber;
    const error=body.querySelector('#form-error');
    error.hidden=true;
    if(!Number.isInteger(low)||!Number.isInteger(high)||low<1||high>99||high<=low){
      error.hidden=false;bindText(error,'Indica dos grados enteros entre 1 y 99. La máxima debe superar la mínima.');return false;
    }
    config.split=q('split').checked;
    for(const [mode,rule] of Object.entries(config.limits)){
      if(!config.split||mode===config.mode){rule.low=low;rule.high=high;}
    }
    config.limits[config.mode].step=Number(q('step').value);
    for(const key of ['count','positions'])config[key]=Number(q(key).value);
    for(const key of ['automatic','continuous','stop','toggle'])config[key]=q(key).checked;
    config.toggle=config.toggle&&config.positions===0&&config.continuous&&config.stop;
    if(creation){
      config.modes=modes.filter(m=>q('mode_'+m.value).checked).map(m=>m.value);
      config.extras=Object.keys(extras).filter(key=>q('extra_'+key).checked);
    }
    return true;
  }
  function stop(){
    clearTimeout(timer);
    controller?.abort();
  }
  function begin(){
    showModal('Aprendizaje guiado','',[
      {label:'Cancelar'},
      {label:'Paso anterior',run:()=>{
        stop();
        if(index===0){refs.length=0;settings();return;}
        --index;
        if(plan[index].attempt===2&&refs[index-1]===null)--index;
        refs.length=index;result=null;listen();
      }},
      {label:creation?'Crear mando':'Guardar',className:'primary',run:async()=>{
        if(!result)return;
        const life=signal();
        foot.children[0].disabled=true;foot.children[1].disabled=true;
        try{
          const response=await request('apply',{config,refs:[...refs],protocol:result.protocol});
          if(!life.aborted)finish(response);
          else if(creation)ctx.reconcile(response);
        }finally{if(!life.aborted){foot.children[0].disabled=false;foot.children[1].disabled=false;}}
      }},
      {label:'Omitir paso',run:()=>{
        if(index>=plan.length)return;
        stop();
        const step=plan[index];
        refs[index++]=null;
        // An independent key is verified by a pair of samples. There is
        // nothing to compare if the first one was deliberately omitted.
        if(step.action==='extra'&&step.attempt===1)refs[index++]=null;
        listen();
      }}
    ],()=>{
      signal().addEventListener('abort',()=>{
        stop();
        if(creation)request('cancel',{}).catch(()=>{});
      },{once:true});
      listen();
    });
  }
  function omissions(review){
    const skipped=refs.flatMap((ref,i)=>ref==null?[i+1]:[]);
    const incompatible=(review.blocked||[]).filter(n=>!skipped.includes(n));
    return (skipped.length?'<p>'+h('Pasos omitidos · {steps}',{steps:skipped.join(', ')})+'</p>':'')+
      (incompatible.length?'<p>'+h('No se han reconocido las señales de los pasos {steps}. Usa «Paso anterior» para repetirlos o continúa sin ellas.',{steps:incompatible.join(', ')})+'</p>':'');
  }
  function setupPreview(review){
    const cards=review.rows.map(row=>'<div class="setup-row">'+row.map(item=>item?
      '<div class="setup-key"><span style="color:'+item.color+'">'+glyph(item.icon)+'</span>'+h(item.icon==='power'?'Apagado':item.name)+'</div>':'<div></div>').join('')+'</div>').join('');
    const joint=review.fields.includes('swing');
    const hasSwing=config.positions||config.continuous||config.stop;
    const pending=review.pending.map(key=>h(extras[key])).join(' · ');
    const routed=(review.modeKeys||[]).map(item=>'<div><span>'+h(extras[item.control])+' · '+
      h(modes.find(m=>m.value===item.mode).name)+'</span><span>'+h(item.learned?'Señal recibida':
        item.missing?.length===1&&item.missing[0]==='off'?'Falta desactivar':item.missing?.length===1&&item.missing[0]==='on'?'Falta activar':'Sin señal')+'</span></div>').join('');
    const caps=Object.entries(review.capabilities).map(([mode,cap])=>{
      const name=h(modes.find(m=>m.value===mode).name);
      const count=cap.fans.filter(f=>f!=='auto').length;
      const speeds=count===1?h('1 velocidad'):count?h('{count} velocidades',{count}):'';
      const range=cap.low===cap.high?cap.low:cap.low+'–'+cap.high;
      return '<div><span>'+name+'</span><span>'+(cap.step?range+' °C · ':'')+speeds+
        (cap.fans.includes('auto')?(count?' + ':'')+h('Automático'):'')+'</span></div>';
    }).join('');
    return '<div class="guide-summary setup-summary"><strong>'+h(review.label?'Protocolo detectado · {name}':'Aprendizaje parcial',{name:review.label})+'</strong>'+
      '<p class="guide-count">'+(review.togglePower
        ?h('{count} ajustes · 1 tecla de encendido · {independent} acciones independientes',{count:review.states-1,independent:review.independent})
        :h('{states} estados · {independent} acciones independientes',{states:review.states,independent:review.independent}))+'</p>'+
      '<div class="setup-preview">'+cards+'</div>'+
      (review.togglePower?'<p class="warning">'+h('Esta tecla alterna el encendido. Los ajustes se envían sin cambiarlo.')+'</p>':'')+
      (review.label?'<p>'+h(joint?'El mando envía la oscilación junto con el resto de ajustes.':hasSwing?'La oscilación se envía por separado.':review.togglePower?'Modo, temperatura y ventilador forman el ajuste.':'Encendido, modo, temperatura y ventilador forman el estado.')+'</p>':
       '<p>'+h('IR Pro ha reconocido parte del mando. Puedes guardar las señales que funcionan y añadir las demás después.')+'</p>')+
      (caps?'<div class="setup-caps small muted">'+caps+'</div>':'')+
      (pending?'<p>'+h('Pendiente de aprender')+' · '+pending+'</p>':'')+
      (routed?'<div class="setup-caps"><strong>'+h('Botón según modo')+'</strong>'+routed+
        '<p class="small muted">'+h('Cada señal se enviará tal como se grabó. Puede cambiar también la temperatura o el ventilador.')+'</p></div>':'')+
      omissions(review)+
      '<p class="small muted">'+h('Pulsa «Crear mando» para guardarlo. Podrás cambiar los botones y usar las entidades en Home Assistant.')+'</p></div>';
  }
  function retry(error,life){
    if(life.aborted)return;
    const status=body.querySelector('.guide-status');
    status.classList.remove('listening','received');
    status.innerHTML='<strong>'+h(index===plan.length?'No se ha podido revisar':'No se ha recibido la señal')+
      '</strong><button type="button" class="btn" name="retry">'+h(index===plan.length?'Volver a intentar':'Volver a escuchar')+'</button>';
    showError(error);
    q('retry').addEventListener('click',listen,{once:true,signal:life});
  }
  async function listen(){
    stop();controller=new AbortController();
    const life=controller.signal;
    foot.children[2].hidden=true;
    foot.children[3].hidden=index===plan.length;
    bindText(foot.children[1],index?'Paso anterior':'Ajustes');
    body.scrollTop=0;
    if(index===plan.length){
      if(!refs.some(Boolean)){
        body.innerHTML='<div class="guide-summary">'+h('No hay señales para guardar. Vuelve al paso anterior o cancela el aprendizaje.')+'</div>';return;
      }
      body.innerHTML='<div class="guide-status" role="status">'+h('Comprobando las señales…')+'</div>'+warning;
      try{
        const review=await request('review',{config,refs:[...refs]});
        if(life.aborted)return;
        result=review;
        if(result.canApply===false){
          body.innerHTML='<div class="guide-summary">'+omissions(result)+h('Se conserva el perfil anterior. Para cambiar su configuración, vuelve atrás y completa los pasos omitidos.')+'</div>';return;
        }
        if(creation){
          body.innerHTML=setupPreview(result)+warning;
          foot.children[2].hidden=false;
          return;
        }
        const detected=result.protocol==='lg2';
        body.innerHTML='<div class="guide-summary"><strong>'+h(detected?'Protocolo LG reconocido':'Aprendizaje parcial')+'</strong>'+
          '<p>'+h('{count} señales recibidas',{count:refs.filter(Boolean).length})+'</p><p>'+h(detected?
            'IR Pro distingue encendido, ajuste y apagado. Generará las combinaciones compatibles cuando uses el mando.':
            'No se ha confirmado un protocolo compatible. Puedes guardar las señales recibidas y aprender las demás cuando las necesites.')+'</p>'+
          omissions(result)+
          '<p class="muted small">'+h('Se conservan tus estados, entidades y señales independientes. Se aplicarán los límites y las opciones de este recorrido.')+'</p></div>'+warning;
        foot.children[2].hidden=false;
      }catch(error){retry(error,life);}
      return;
    }
    const {title,detail,prepare,press}=guideInstruction(plan,index,config,ctx);
    body.innerHTML='<div class="guide-step" aria-live="polite"><div class="guide-progress">'+
      h('Paso {index} de {count}',{index:index+1,count:plan.length})+
      '<progress max="'+plan.length+'" value="'+(index+1)+'"></progress></div><h3>'+title+'</h3>'+
      (detail?'<strong class="guide-target">'+detail+'</strong>':'')+
      '<ol class="guide-actions"><li><strong>'+h('Apunta hacia otro lado')+'</strong><p>'+prepare+'</p></li>'+
      '<li><strong>'+h('Apunta a {receiver}',{receiver:ctx.receiver||{i18n:'tu receptor IR'}})+'</strong><p>'+press+'</p></li></ol>'+
      '<div class="guide-status state-learn-status listening" role="status"><span class="state-learn-symbol">'+glyph('radio')+'</span><strong>'+h('Escuchando el mando original')+'</strong></div>'+
      '</div>'+warning;
    try{
      const response=await capture(life);
      if(life.aborted)return;
      if(!response?.signal_ref||!response.learned)throw new Error();
      foot.children[3].hidden=true;
      const status=body.querySelector('.guide-status');
      status.classList.remove('listening');status.classList.add('received');
      status.innerHTML='<span class="state-learn-symbol">'+glyph('check')+'</span><strong>'+h('Señal recibida')+'</strong>';
      timer=setTimeout(()=>{if(!life.aborted){refs[index++]=response.signal_ref;listen();}},500);
    }catch(error){retry(error,life);}
  }
  if(creation||ctx.settings||d.guide?.capabilities)settings();else notice();
}

export const guideStyles=`
#ir-remote-studio .remote-button.by-mode:disabled{filter:grayscale(1);opacity:.42;cursor:not-allowed}
#ir-remote-studio .remote-button.by-mode.is-on{border-color:var(--button-color);background:color-mix(in srgb,var(--button-color) 12%,var(--control))}
#ir-remote-studio .remote-button.by-mode.is-on .button-symbol{background:var(--button-color);color:#0f1721}
#ir-remote-studio .guide-extra-options .guide-extra-options{padding:0;margin:0;border:0}
#ir-remote-studio #modal .option:is([data-menu-action="delete"],[data-emitter-action="delete"]){color:color-mix(in srgb,#d14f4f 68%,var(--ink));background:color-mix(in srgb,#d14f4f 8%,var(--surface));border-color:color-mix(in srgb,#d14f4f 36%,var(--line))}
#ir-remote-studio #modal .option:is([data-menu-action="delete"],[data-emitter-action="delete"]) svg{color:inherit}
#ir-remote-studio #modal .option:is([data-menu-action="delete"],[data-emitter-action="delete"]):hover{background:color-mix(in srgb,#d14f4f 15%,var(--surface))}
#ir-remote-studio .mode-routes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,190px),1fr));gap:12px}
#ir-remote-studio .mode-routes .field{margin:0;min-width:0}
#ir-remote-studio .guide-extra-options{display:grid;gap:12px;margin:10px 0 6px;padding:12px 14px;border:1px solid var(--line);border-radius:12px;background:var(--control)}
#ir-remote-studio .guide-step h3 svg{width:24px;height:24px;margin-right:8px;vertical-align:middle;color:var(--accent)}
#ir-remote-studio #modal:has(.guide-step,.guide-settings,.guide-summary,#new-device-icon) #modal-foot{flex-wrap:wrap;gap:8px}
@media(max-width:500px){
 #ir-remote-studio #modal:has(.guide-step,.guide-settings,.guide-summary,#new-device-icon) #modal-foot{padding:10px 12px}
 #ir-remote-studio #modal:has(.guide-step,.guide-settings,.guide-summary,#new-device-icon) #modal-foot .btn{flex:1 1 auto;padding-inline:6px;min-width:0;white-space:normal;line-height:1.3}
 #ir-remote-studio #modal:has(.guide-step,#new-device-icon,.guide-settings:not(:has(.guide-group input))) #modal-foot{flex-wrap:nowrap;align-items:stretch}
 #ir-remote-studio #modal:has(.guide-step,#new-device-icon) #modal-foot .btn{flex-basis:0}
}
#ir-remote-studio .state-list{margin-top:14px;border-top:1px solid var(--line);padding-top:10px}
#ir-remote-studio .state-list summary{display:flex;align-items:center;gap:10px;font-weight:600;cursor:pointer;min-height:36px;list-style:none}
#ir-remote-studio .state-list summary::-webkit-details-marker{display:none}
#ir-remote-studio .state-total{margin-left:auto;background:var(--surface-raised);border:1px solid var(--line);color:var(--muted);font-size:12px;padding:2px 9px;border-radius:20px;font-variant-numeric:tabular-nums}
#ir-remote-studio .state-list summary svg{width:18px;height:18px;color:var(--muted)}
#ir-remote-studio .state-list[open] summary svg{transform:rotate(180deg)}
#ir-remote-studio .state-list-tools,#ir-remote-studio .state-pages{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:10px 0}
#ir-remote-studio .state-search{display:flex;align-items:center;gap:8px;min-width:0;flex:1;max-width:400px;border-radius:12px;padding:0 12px;background:var(--control);color:var(--muted);border:1px solid var(--line)}
#ir-remote-studio .state-search svg{flex:0 0 17px;width:17px;height:17px}
#ir-remote-studio .state-search:focus-within{border-color:var(--accent)}
#ir-remote-studio .state-list-tools input{appearance:none;-webkit-appearance:none;min-width:0;flex:1;scroll-margin-top:76px;min-height:42px;border:0;border-radius:12px;padding:8px 0;background:transparent;color:var(--ink);font:inherit;outline:none}
#ir-remote-studio .state-list-tools input::-webkit-search-cancel-button{appearance:none;width:15px;height:15px;cursor:pointer;background:linear-gradient(45deg,transparent 45%,currentColor 45% 55%,transparent 55%),linear-gradient(-45deg,transparent 45%,currentColor 45% 55%,transparent 55%);opacity:.7}
#ir-remote-studio .state-list-tools input::placeholder{color:var(--muted)}
#ir-remote-studio .state-list .state-table-select{font-weight:500;line-height:1.5}
#ir-remote-studio .state-list .state-table-select:hover{color:var(--ink);text-decoration:underline;text-underline-offset:3px}
#ir-remote-studio .state-list tr.is-current .state-table-select{color:var(--accent)}
#ir-remote-studio .state-list .state-table-entity code{user-select:all;white-space:normal}
#ir-remote-studio .state-list-tools [role=status]{max-width:40%;font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums;text-align:right}
#ir-remote-studio .state-pages[hidden],#ir-remote-studio .state-list table[hidden]{display:none}
#ir-remote-studio .state-list .state-origin{display:block;color:var(--muted);font-size:11px;white-space:nowrap;flex-shrink:0}
@container(max-width:500px){
 #ir-remote-studio .state-list-tools input{font-size:16px}
 #ir-remote-studio .state-list .state-table thead{display:none}
 #ir-remote-studio .state-list .state-table tbody,#ir-remote-studio .state-list .state-table tr{display:block}
 #ir-remote-studio .state-list .state-table td{display:block;border:0;padding:0 10px 8px}
 #ir-remote-studio .state-list .state-table tr+tr{border-top:1px solid var(--line)}
 #ir-remote-studio .state-list .state-table tr td:first-child{display:flex;align-items:center;gap:10px;padding:8px 10px 1px}
 #ir-remote-studio .state-list .state-table-select{font-size:12px}
 #ir-remote-studio .state-list .state-table-entity code{color:var(--muted)}
 #ir-remote-studio .state-list .state-copy{flex-basis:36px;height:36px}
}
#ir-remote-studio .setup-choice[hidden]{display:none}
#ir-remote-studio .setup-options{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
#ir-remote-studio .setup-options label{overflow-wrap:anywhere;min-width:0}
#ir-remote-studio .setup-preview{max-width:370px;margin:14px auto;display:grid;gap:8px}
#ir-remote-studio .setup-row{display:flex;gap:8px;justify-content:center}
#ir-remote-studio .setup-row>div{flex:1;min-width:0;max-width:calc((100% - 16px)/3)}
#ir-remote-studio .setup-key{display:grid;justify-items:center;align-content:center;gap:4px;padding:8px 3px;min-height:64px;background:var(--control);border:1px solid var(--line);border-radius:13px;font-size:12px;line-height:1.28;overflow-wrap:anywhere}
#ir-remote-studio .setup-key svg{width:24px;height:24px;display:block}
#ir-remote-studio .setup-caps{display:grid;gap:6px;padding:12px 0;border-block:1px solid var(--line)}
#ir-remote-studio .setup-caps>div{display:flex;justify-content:space-between;gap:10px;text-align:right}
#ir-remote-studio .setup-caps>div>span:first-child{text-align:left}
#ir-remote-studio .guide-settings{display:grid;gap:14px}
#ir-remote-studio .guide-pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;align-items:end}
#ir-remote-studio .guide-settings .field{margin:0;min-width:0}
#ir-remote-studio .guide-settings .choice{display:flex;align-items:center;flex-direction:row;margin:0;padding:0;gap:10px}
#ir-remote-studio .guide-settings [hidden],#ir-remote-studio #modal-foot button[hidden]{display:none!important}
#ir-remote-studio .guide-group{display:grid;gap:11px;padding-top:14px;border-top:1px solid var(--ir-line,var(--divider-color,#4446))}
#ir-remote-studio .guide-count,#ir-remote-studio .guide-target{font-weight:600;color:var(--accent)}
#ir-remote-studio .guide-step,#ir-remote-studio .guide-summary{text-align:center;line-height:1.55}
#ir-remote-studio .guide-progress,#ir-remote-studio .guide-profile{display:flex;align-items:center;justify-content:space-between;gap:16px}
#ir-remote-studio .guide-progress progress{flex:1;min-width:0;width:40%;height:8px;accent-color:var(--accent)}
#ir-remote-studio .guide-step h3{margin:18px 0 4px;font-size:19px;line-height:1.3}
#ir-remote-studio .guide-actions{display:grid;gap:14px;text-align:left;list-style:none;padding:0;margin:18px 0 0;counter-reset:guide-action;line-height:1.45}
#ir-remote-studio .guide-actions li{position:relative;padding-left:34px;counter-increment:guide-action;overflow-wrap:anywhere}
#ir-remote-studio .guide-actions li::before{content:counter(guide-action);position:absolute;left:0;top:-1px;display:grid;place-items:center;width:24px;height:24px;border:1px solid var(--line);border-radius:50%;font-weight:600;background:var(--control)}
#ir-remote-studio .guide-actions li:last-child::before{color:var(--accent);border-color:var(--accent)}
#ir-remote-studio .guide-actions p{margin:3px 0 0;font-size:14px}
#ir-remote-studio .guide-step .guide-status{margin:12px auto 0}
#ir-remote-studio .guide-step .guide-target{display:block;text-wrap:balance;font-size:14px}
#ir-remote-studio .guide-swing{display:block}
@media(max-height:680px){
 #ir-remote-studio .guide-step h3{margin-top:10px}
 #ir-remote-studio .guide-actions{gap:9px;margin-top:12px}
 #ir-remote-studio .guide-step .guide-status{margin-block:6px 0;min-height:84px;gap:4px}
 #ir-remote-studio .guide-step .state-learn-symbol{width:46px;height:46px}
}
#ir-remote-studio .guide-status{margin:14px auto;min-height:110px}
#ir-remote-studio .guide-status .state-learn-symbol{background:#0878ce29;border:2px solid #42b6ff;color:#42b6ff;box-shadow:0 0 18px #138ffc44}
#ir-remote-studio .guide-status.received .state-learn-symbol{animation:ir-guide-flash .5s ease-out both}
@keyframes ir-guide-flash{
  0%,35%{background:#149959;color:white;border-color:#76ffaf;box-shadow:0 0 15px #35f785aa,0 0 38px #43ff988c;transform:scale(1.05)}
  100%{background:#0878ce29;color:#42b6ff;border-color:#42b6ff;box-shadow:0 0 18px #138ffc44;transform:scale(1)}
}
@media(prefers-reduced-motion:reduce){#ir-remote-studio .guide-status.received .state-learn-symbol{animation:none;background:#12804d;color:white}}
@media(max-width:420px){#ir-remote-studio #modal:has(.guide-settings,.guide-summary) .modal-foot{flex-wrap:wrap;gap:6px;padding:12px}#ir-remote-studio #modal:has(.guide-settings,.guide-summary) .btn{padding-inline:10px}}
`;
