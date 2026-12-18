import {controlledStateFields} from './ir-pro-model.js?v=1.4.1';

const fanNames=['low','medium','high','speed_4','speed_5'];
function groups(d){
  const visit=node=>node?.type!=='group'?[]:node.group==='custom'?(node.children||[]).flatMap(visit):[node];
  return d.rows.flatMap(row=>row.cells||[]).flatMap(visit);
}
const temperatureModes=['cool','heat','auto'];
const extras={light:'Luz',eco:'Eco',turbo:'Turbo',sleep:'Noche',timer:'Temporizador'};
const extraIcons={light:'light',eco:'leaf',turbo:'zap',sleep:'moon',timer:'timer'};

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

export function openGuide(ctx) {
  const {d,locale,modes,showModal,modalBody:body,modalFoot:foot,h,field,checkField,selectOptions,glyph,bindText,signal,capture,request,finish}=ctx;
  const config=initialGuide(d),creation=!!ctx.creation;
  if(creation){config.modes=modes.map(m=>m.value);config.extras=[];config.extraModes={};config.dualExtras=[];config.timerHours=1;}
  const fields=controlledStateFields(d,{power:true});
  const canLearn=['power,mode,temperature,fan','power,mode,temperature,fan,swing'].includes(fields.join());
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
      h('Antes de empezar, comprueba los límites de temperatura, las velocidades del ventilador y la oscilación. Puedes cambiarlos en «Configurar mando».')+'</p>'+
      '<div class="guide-group"><strong>'+h(modes.find(m=>m.value===config.mode).name)+' · '+
      (rule.step?rule.low+'–'+rule.high+' °C':h('Sin ajuste'))+'</strong><span>'+
      (config.count===1?h('1 velocidad'):h('{count} velocidades',{count:config.count}))+(config.automatic?' + '+h('Automático'):'')+'</span><span>'+
      h('Posiciones fijas de oscilación')+' · '+config.positions+(config.continuous?' · '+h('Oscilación continua'):'')+
      (config.stop?' · '+h('Parada de la oscilación'):'')+'</span></div>'+
      '<strong class="guide-count">'+h('{count} pasos en total',{count:stepCount(config)})+'</strong>'+warning+'</div>',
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
      (key==='timer'?select('timerHours','Apagar después de (horas)',numbers(1,23),config.timerHours):'')+
      checkField('per_mode_'+key,'Botón según modo',perMode)+
      '<div class="guide-extra-options" data-extra-modes="'+key+'">'+
      '<div class="setup-options">'+modes.map(m=>checkField(key+'_'+m.value,m.name,selected.includes(m.value))).join('')+'</div>'+
      checkField('dual_'+key,'Doble acción',config.dualExtras.includes(key))+
      '<span class="small muted">'+h('Con una señal puedes repetir la misma acción. Marca «Doble acción» para aprender también cómo desactivarla.')+'</span></div></div></div>';
  }
  function settings(){
    const testModes=creation||!config.modes?modes:modes.filter(m=>config.modes.includes(m.value));
    showModal('Configuración del mando','<div class="guide-settings">'+
      (d.guide?'<div class="guide-profile"><strong>'+h(guideName)+'</strong><button class="btn" type="button" name="toggleProfile">'+
        h(d.guide.enabled?'Desactivar perfil':'Activar perfil')+'</button></div>':'')+
      '<div class="guide-pair">'+select('mode','Modo de prueba',testModes,config.mode)+
      select('step','Paso de temperatura',steps,config.limits[config.mode].step)+'</div>'+
      '<div class="guide-pair" data-range>'+['low','high'].map((key,i)=>field(i?'Máxima (°C)':'Mínima (°C)',
        '<input type="number" inputmode="numeric" name="'+key+'" min="1" max="99" step="1" required>')).join('')+'</div>'+
      check('split','Límites distintos para cada modo')+
      (creation?'<div class="guide-group"><strong>'+h('Modos del mando')+'</strong><div class="setup-options">'+
        modes.map(m=>checkField('mode_'+m.value,m.name,config.modes.includes(m.value))).join('')+'</div></div>':'')+
      '<div class="guide-group">'+select('count','Velocidades del ventilador',numbers(1,5),config.count)+
      check('automatic','Ventilador automático')+'</div>'+
      '<div class="guide-group">'+select('positions','Posiciones fijas de oscilación',numbers(0,6),config.positions)+
      check('continuous','Oscilación continua')+check('stop','Parada de la oscilación')+
      check('toggle','Un mismo botón para oscilar y parar')+'</div>'+
      (creation?'<div class="guide-group"><strong>'+h('Teclas adicionales')+'</strong>'+
        '<span class="small muted">'+h('Una tecla normal se comprueba dos veces. Un botón según modo guarda una pulsación completa por cada modo elegido, incluidos los ajustes que envíe.')+'</span>'+
        Object.entries(extras).map(([key,name])=>extraFields(key,name)).join('')+'</div>':'')+
      '<div class="guide-count" role="status"></div><p class="small muted" data-guide-note></p><p class="small muted">'+
      h(creation?'Usa Frío o Calor para la prueba. Desactiva los temporizadores y las funciones especiales. Al terminar podrás revisar el mando antes de crearlo.':
        d.guide?.capabilities?'Este perfil conserva la calibración del mando original. Puedes ajustar los límites o desactivarlo.':
        '«Guardar límites» aplica solo los grados. «Empezar» inicia la escucha y permite revisar el resultado antes de guardar.')+'</p>'+warning+'</div>',settingButtons,()=>{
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
          if(!note.hidden)bindText(note,'En esta configuración se guardan las capturas exactas. Para detectar LG usa Frío o Calor con pasos de 1 °C, 3 o 5 velocidades y oscilación independiente.');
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
      config.timerHours=Number(q('timerHours').value);
    }
    return true;
  }
  function instruction({action,state,control,attempt,hours,signal:side}){
    if(action==='off')return [h('Apaga el equipo'),h('Con el mando encendido'),h('Apunta al receptor y pulsa Apagar.')];
    const base=action==='swing'?plan.slice(0,index).reverse().find(item=>item.state.fan)?.state:null;
    const target={...base,...state};
    const name=target.mode||config.mode;
    const mode=h(modes.find(m=>m.value===name).name);
    const climate=mode+(config.limits[name].step&&target.temperature!=null?' · '+locale.number(target.temperature)+' °C':'');
    const fan=target.fan==='auto'?h('Ventilador automático'):h('Ventilador {number}',{number:fanNames.indexOf(target.fan)+1});
    const detail=climate+' · '+fan;
    if(action==='extra'||action==='mode_key'){
      const key=control==='turbo'?'Turbo / Jet Mode':extras[control];
      const verb=side==='on'?h('Activar')+' ':side==='off'?h('Desactivar')+' ':'';
      const title=glyph(extraIcons[control])+verb+h(key)+(attempt?' · '+attempt+'/2':' · '+mode);
      if(side==='off')return [title,mode+' · '+h('Función activa'),h(control==='timer'?
        'Con el temporizador activo, apunta al confirmar la cancelación. Si tu mando no lo permite, omite este paso.':
        'Deja la función activa en este modo. Apunta solo al hacer la pulsación que la desactiva. Si no existe, omite este paso.')];
      const prep=h(attempt===2?'Vuelve al mismo estado inicial de la tecla y cambia la temperatura al valor indicado, sin apuntar al receptor.':
        'Enciende el mando y prepara estos ajustes sin apuntar al receptor.');
      if(control==='timer'){
        return [title,detail+' · '+h('Apagar en {hours} h',{hours}),prep+' '+
          h('Cancela el temporizador anterior si lo hay. Programa el apagado en {hours} h y apunta solo al pulsar SET o confirmar. Si tu mando pide una hora del día, omite este paso.',{hours})];
      }
      const press=h(attempt===2?'Apunta al receptor y vuelve a pulsar {key} una vez para repetir la misma acción.':
        'Apunta al receptor y pulsa {key} una vez.',{key:{i18n:key}});
      return [title,detail,prep+' '+(action==='mode_key'?h('Si la función ya está activa, desactívala antes de grabar.')+' ':'')+press];
    }
    if(action==='swing'){
      const n=Number(state.swing.split('_')[1]);
      const icon=n?'swing-position-'+n:state.swing==='off'?'swing-off':'swing';
      const label=n?h('Posición {number}',{number:n}):h(state.swing==='off'?'Parar oscilación':'Oscilación continua');
      const hint=n?h('Pulsa Oscilación hasta llegar a la posición {number}. Apunta solo en la pulsación que la selecciona.',{number:n}):
        h(state.swing==='auto'?'Apunta al pulsar Oscilación para que las lamas suban y bajen.':
          config.toggle?'Pulsa de nuevo el mismo botón.':'Apunta al pulsar la tecla que detiene la oscilación.');
      return [glyph(icon)+(n?h('Oscilación')+' · ':'')+label,detail+' · '+label,h('Mantén el modo, la temperatura y el ventilador.')+' '+hint];
    }
    const settings=detail+(config.stop?' · '+h('Oscilación desactivada'):'');
    if(action==='on')return [h('Enciende con estos ajustes'),settings,h('Con el mando apagado, apunta al receptor y pulsa Encender.')];
    if(action==='up'||action==='down')return [h(action==='up'?'Sube la temperatura un paso':'Baja la temperatura un paso'),settings,
      h(action==='up'?'Pulsa una vez para subir hasta este valor.':'Pulsa una vez para bajar hasta este valor.')];
    return [glyph('fan')+h('Cambia la velocidad'),settings,h(state.fan==='auto'?'Pulsa Ventilador para pasar a automático.':'Prepara la velocidad anterior y pulsa Ventilador una vez.')];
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
      (incompatible.length?'<p>'+h('Se omitirán los pasos incompatibles {steps}. Puedes volver atrás y repetirlos.',{steps:incompatible.join(', ')})+'</p>':'');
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
       '<p>'+h('Se guardarán solo las señales compatibles que has capturado. Podrás aprender más estados manualmente.')+'</p>')+
      (caps?'<div class="setup-caps small muted">'+caps+'</div>':'')+
      (pending?'<p>'+h('Pendiente de aprender')+' · '+pending+'</p>':'')+
      (routed?'<div class="setup-caps"><strong>'+h('Botón según modo')+'</strong>'+routed+
        '<p class="small muted">'+h('Cada señal se enviará tal como se grabó. Puede cambiar también la temperatura o el ventilador.')+'</p></div>':'')+
      omissions(review)+
      '<p class="small muted">'+h('Al crear el mando, IR Pro comprobará las entidades en Home Assistant. Podrás editar la distribución y las teclas.')+'</p></div>';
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
    bindText(foot.children[1],index?'Paso anterior':'Configuración');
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
    const [title,detail,hint]=instruction(plan[index]);
    body.innerHTML='<div class="guide-step" aria-live="polite"><div class="guide-progress">'+
      h('Paso {index} de {count}',{index:index+1,count:plan.length})+
      '<progress max="'+plan.length+'" value="'+(index+1)+'"></progress></div><h3>'+title+'</h3>'+
      '<strong class="guide-target">'+detail+'</strong><p>'+hint+'</p>'+
      '<div class="guide-status state-learn-status listening" role="status"><span class="state-learn-symbol">'+glyph('radio')+'</span><strong>'+h('Escuchando el mando original')+'</strong></div>'+
      '<p class="small muted">'+h('Prepara los cambios apuntando hacia otro lado. Apunta al receptor solo para la última pulsación.')+'</p></div>'+warning;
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
#ir-remote-studio .guide-step h3{margin:22px 0 6px;font-size:19px}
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
