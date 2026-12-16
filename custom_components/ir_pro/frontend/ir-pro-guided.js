import {controlledStateFields} from './ir-pro-model.js?v=1.2.1';

const fanNames=['low','medium','high','speed_4','speed_5'];
function groups(d){
  const visit=node=>node?.type!=='group'?[]:node.group==='custom'?(node.children||[]).flatMap(visit):[node];
  return d.rows.flatMap(row=>row.cells||[]).flatMap(visit);
}
const temperatureModes=['cool','heat','auto'];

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
  config.positions=swing?.swingPositionCount??0;
  config.continuous=!!swing&&swing.swingAuto!==false;
  config.stop=!!swing&&swing.swingOff!==false;
  config.toggle=config.toggle&&config.positions===0&&config.continuous&&config.stop;
  return config;
}

export function guideActive(d) {
  const profile=d.guide;
  return !!profile?.enabled&&profile.fields.join()===controlledStateFields(d,{power:true}).join()&&
    groups(d).filter(item=>item.group==='fan').every(item=>item.fanSpeedCount===profile.config.count&&item.fanAuto===profile.config.automatic);
}

export function guideStatus(d) {
  if(!guideActive(d))return '';
  const {config,protocol}=d.guide,s=d.state;
  if(!s.power)return d.guide.samples?.some(step=>step.action==='off')?'Apagado aprendido':'';
  const rule=d.limits[s.mode];
  const fan=s.fan==='auto'?config.automatic:fanNames.slice(0,config.count).includes(s.fan);
  if(protocol==='lg2'&&fan&&(!temperatureModes.includes(s.mode)||(rule.step===1&&Number.isInteger(s.temperature)&&
    s.temperature>=Math.max(rule.low,16)&&s.temperature<=Math.min(rule.high,30))))return 'Protocolo LG';
  const matching=d.guide.samples?.filter(sample=>sample.state.power&&Object.entries(sample.state)
    .every(([key,v])=>s[key]===v||(key==='temperature'&&!rule.step&&!config.limits[s.mode].step)));
  if(matching?.length)return matching.some(sample=>sample.action==='on')?'Encendido aprendido':'Ajuste aprendido';
  return '';
}

export function limitTarget(d,direction) {
  const {low,high,step}=d.limits[d.state.mode];
  if(!step)return d.state.temperature;
  return Math.min(high,Math.max(low,low+(Math.round((d.state.temperature-low)/step)+direction)*step));
}

export function stepCount(c) {
  return 2+(c.limits[c.mode].step?2:0)+Math.min(c.count-1,2)+Number(c.automatic)+
    c.positions+Number(c.continuous)+Number(c.stop);
}

export function openGuide(ctx) {
  const {d,locale,modes,fans,showModal,modalBody:body,modalFoot:foot,h,field,checkField,selectOptions,glyph,bindText,signal,capture,request,finish}=ctx;
  const config=initialGuide(d);
  const fields=controlledStateFields(d,{power:true});
  if(!['power,mode,temperature,fan','power,mode,temperature,fan,swing'].includes(fields.join())){
    showModal('Aprendizaje guiado','<p>'+h('Para esta prueba, configura encendido, modo, temperatura y ventilador como ajustes del mando. La oscilación puede ser independiente.')+'</p>',[{label:'Cancelar'}]);
    return;
  }
  const numbers=(min,max)=>Array.from({length:max-min+1},(_,i)=>({name:String(i+min),value:String(i+min)}));
  const select=(key,label,items,value)=>field(label,'<select name="'+key+'">'+selectOptions(items,String(value))+'</select>');
  const check=(key,label)=>checkField(key,label,config[key]);
  const warning='<p id="form-error" class="warning" role="alert" hidden></p>';
  const q=key=>body.querySelector('[name="'+key+'"]');
  const steps=[{value:'1',name:'1 °C'},{value:'0.5',name:'0,5 °C'},{value:'0',name:'Sin ajuste'}];
  const guideName=d.guide?.protocol==='lg2'?'Protocolo LG':'Aprendizaje parcial';
  const refs=[];
  let plan=[],index=0,controller,timer,result;
  const settingButtons=[{label:'Cancelar'},{label:'Empezar',className:'primary',run:async()=>{
    const life=signal();
    if(!readSettings())return;
    const submitted=structuredClone(config);
    foot.children[1].disabled=true;
    let response;
    try{response=await request('plan',{config:submitted});}finally{if(!life.aborted)foot.children[1].disabled=false;}
    if(JSON.stringify(submitted)!==JSON.stringify(config))return;
    if(life.aborted)return;
    plan=response.plan;
    begin();
  }}];
  settingButtons.splice(1,0,{label:'Guardar límites',run:async()=>{
    if(!readSettings())return;
    const life=signal();
    foot.lastElementChild.disabled=true;
    let response;
    try{response=await request('limits',{config:structuredClone(config)});}finally{if(!life.aborted)foot.lastElementChild.disabled=false;}
    if(!life.aborted)finish(response);
  }});
  function settings(){
    showModal('Configuración del mando','<div class="guide-settings">'+
      (d.guide?'<div class="guide-profile"><strong>'+h(guideName)+'</strong><button class="btn" type="button" name="toggleProfile">'+
        h(d.guide.enabled?'Desactivar perfil':'Activar perfil')+'</button></div>':'')+
      '<div class="guide-pair">'+select('mode','Modo de prueba',modes,config.mode)+
      select('step','Paso de temperatura',steps,config.limits[config.mode].step)+'</div>'+
      '<div class="guide-pair" data-range>'+['low','high'].map((key,i)=>field(i?'Máxima (°C)':'Mínima (°C)',
        '<input type="number" inputmode="numeric" name="'+key+'" min="1" max="99" step="1" required>')).join('')+'</div>'+
      check('split','Límites distintos para cada modo')+
      '<div class="guide-group">'+select('count','Velocidades del ventilador',numbers(1,5),config.count)+
      check('automatic','Ventilador automático')+'</div>'+
      '<div class="guide-group">'+select('positions','Posiciones fijas de oscilación',numbers(0,6),config.positions)+
      check('continuous','Oscilación continua')+check('stop','Parada de la oscilación')+
      check('toggle','Un mismo botón para oscilar y parar')+'</div>'+
      '<div class="guide-count" role="status"></div><p class="small muted" data-guide-note></p><p class="small muted">'+
      h('«Guardar límites» aplica solo los grados. «Empezar» inicia la escucha y permite revisar el resultado antes de guardar.')+'</p>'+warning+'</div>',settingButtons,()=>{
        const life=signal();
        function refresh(){
          const rule=config.limits[config.mode];
          q('low').value=rule.low;q('high').value=rule.high;q('step').value=rule.step;
          q('step').disabled=!temperatureModes.includes(config.mode);
          body.querySelector('[data-range]').hidden=!rule.step;
          q('toggle').closest('label').hidden=!!config.positions||!config.continuous||!config.stop;
          q('toggle').checked=config.toggle;
          const note=body.querySelector('[data-guide-note]');
          note.hidden=fields.length===4&&['cool','heat'].includes(config.mode)&&rule.step===1&&[3,5].includes(config.count);
          if(!note.hidden)bindText(note,'En esta configuración se guardan las capturas exactas. Para detectar LG usa Frío o Calor con pasos de 1 °C, 3 o 5 velocidades y oscilación independiente.');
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
    return true;
  }
  function instruction({action,state}){
    const mode=h(modes.find(m=>m.value===config.mode).name);
    const climate=mode+(config.limits[config.mode].step&&state.temperature!=null?' · '+locale.number(state.temperature)+' °C':'');
    const fan=h(fans.find(f=>f.value===state.fan)?.name||'Ventilador');
    const detail=climate+' · '+fan;
    if(action==='on')return [h('Enciende con estos ajustes'),detail+('swing' in state?' · '+h('Oscilación desactivada'):''),'Con el mando apagado, apunta al receptor y pulsa Encender.'];
    if(action==='off')return [h('Apaga el equipo'),h('Con el mando encendido'),'Apunta al receptor y pulsa Apagar.'];
    if(action==='up'||action==='down')return [h(action==='up'?'Sube la temperatura un paso':'Baja la temperatura un paso'),detail,
      action==='up'?'Pulsa una vez para subir hasta este valor.':'Pulsa una vez para bajar hasta este valor.'];
    if(action==='fan')return [h('Cambia la velocidad'),detail,state.fan==='auto'?'Pulsa Ventilador para pasar a automático.':'Prepara la velocidad anterior y pulsa Ventilador una vez.'];
    if(state.swing==='auto')return [h('Activa la oscilación continua'),h('Las lamas suben y bajan'),'Pulsa Oscilación.'];
    if(state.swing==='off')return [h('Para la oscilación'),h('Las lamas dejan de moverse'),config.toggle?'Pulsa de nuevo el mismo botón.':'Pulsa la tecla que detiene la oscilación.'];
    const n=Number(state.swing.split('_')[1]);
    return [h('Selecciona la posición {number}',{number:n}),h('Posición fija {number}',{number:n}),'Apunta solo al seleccionar esta posición.'];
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
        refs.length=--index;result=null;listen();
      }},
      {label:'Guardar',className:'primary',run:async()=>{
        if(!result)return;
        const life=signal();
        foot.children[0].disabled=true;foot.children[1].disabled=true;
        try{
          const response=await request('apply',{config,refs:[...refs],protocol:result.protocol});
          if(!life.aborted)finish(response);
        }finally{if(!life.aborted){foot.children[0].disabled=false;foot.children[1].disabled=false;}}
      }}
    ],()=>{
      signal().addEventListener('abort',stop,{once:true});
      listen();
    });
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
    bindText(foot.children[1],index?'Paso anterior':'Configuración');
    body.scrollTop=0;
    if(index===plan.length){
      body.innerHTML='<div class="guide-status" role="status">'+h('Comprobando las señales…')+'</div>'+warning;
      try{
        const review=await request('review',{config,refs:[...refs]});
        if(life.aborted)return;
        result=review;
        const detected=result.protocol==='lg2';
        body.innerHTML='<div class="guide-summary"><strong>'+h(detected?'Protocolo LG reconocido':'Aprendizaje parcial')+'</strong>'+
          '<p>'+h('{count} señales recibidas',{count:refs.length})+'</p><p>'+h(detected?
            'IR Pro distingue encendido, ajuste y apagado. Generará las combinaciones compatibles cuando uses el mando.':
            'No se ha confirmado un protocolo compatible. Puedes guardar las señales recibidas y aprender las demás cuando las necesites.')+'</p>'+
          (result.blocked?.length?'<p>'+h('Se omitirán los pasos incompatibles {steps}. Puedes volver atrás y repetirlos.',{steps:result.blocked.join(', ')})+'</p>':'')+
          '<p class="muted small">'+h('Se conservan tus estados, entidades y señales independientes. Se aplicarán los límites y las opciones de este recorrido.')+'</p></div>'+warning;
        foot.children[2].hidden=false;
      }catch(error){retry(error,life);}
      return;
    }
    const [title,detail,hint]=instruction(plan[index]);
    body.innerHTML='<div class="guide-step" aria-live="polite"><div class="guide-progress">'+
      h('Paso {index} de {count}',{index:index+1,count:plan.length})+
      '<progress max="'+plan.length+'" value="'+(index+1)+'"></progress></div><h3>'+title+'</h3>'+
      '<strong class="guide-target">'+detail+'</strong><p>'+h(hint)+'</p>'+
      '<div class="guide-status state-learn-status listening" role="status"><span class="state-learn-symbol">'+glyph('radio')+'</span><strong>'+h('Escuchando el mando original')+'</strong></div>'+
      '<p class="small muted">'+h('Prepara los cambios apuntando hacia otro lado. Apunta al receptor solo para la última pulsación.')+'</p></div>'+warning;
    try{
      const response=await capture(life);
      if(life.aborted)return;
      if(!response?.signal_ref||!response.learned)throw new Error();
      const status=body.querySelector('.guide-status');
      status.classList.remove('listening');status.classList.add('received');
      status.innerHTML='<span class="state-learn-symbol">'+glyph('check')+'</span><strong>'+h('Señal recibida')+'</strong>';
      timer=setTimeout(()=>{if(!life.aborted){refs[index++]=response.signal_ref;listen();}},500);
    }catch(error){retry(error,life);}
  }
  settings();
}

export const guideStyles=`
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
