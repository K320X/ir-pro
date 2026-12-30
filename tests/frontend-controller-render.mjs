import {withLocale} from './frontend-test-locale.mjs';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import {randomUUID} from 'node:crypto';
import {styles} from '../custom_components/ir_pro/frontend/ir-pro-theme.js';
import {exportModel,importModel,STATE_FIELDS,controlledStateFields,recordStateFields,projectState,stateRecordMatches,findSavedState,independentStateEffect} from '../custom_components/ir_pro/frontend/ir-pro-model.js';
import {icon as renderIcon} from '../custom_components/ir_pro/frontend/ir-pro-icons.js';
import './frontend-control-editor.mjs';

// Execute the actual controller render functions. This catches reentrant routing
// after a failed creation; a separate implementation of render would miss it.
const source=readFileSync(new URL('../custom_components/ir_pro/frontend/ir-pro-controller.js',import.meta.url),'utf8');
const extract=name=>{
  const start=[source.indexOf('  function '+name+'('),source.indexOf('  async function '+name+'(')].filter(index=>index>=0).sort((a,b)=>a-b)[0];
  const next=/\n  (?:async )?function /g;next.lastIndex=start+1;const end=next.exec(source)?.index??source.length;
  assert.ok(start>=0&&end>start,'Controller function '+name+' is present');
  return source.slice(start,end);
};
const renderCode=['renderRemote','rowTone','deviceLabel','emitterHeading','renderHome','render','clearActionError','handleActionError'].map(extract).join('\n');
let warningCount=0,actionErrorCount=0,html='';
const app={
  set innerHTML(value){html=value;warningCount=0;actionErrorCount=0;},
  querySelector(selector){return selector==='[data-save-failure]'&&warningCount?{}:null;},
  insertAdjacentHTML(position,value){assert.equal(position,'afterbegin');html=value+html;if(value.includes('data-save-failure'))warningCount++;if(value.includes('data-action-error'))actionErrorCount++;}
};
const context={app,view:'remote',saveFailed:true,actionError:'',editing:false,model:{emitters:[],selected:'rolled-back-device'},ensureModelEntities(){},captureScrollPosition:()=>()=>{},refreshAmbientReadings(){},lastAmbientSnapshot:'',lastRenderedRoute:'',queueMicrotask(){},flushDeferredEnvelope(){},glyph:()=>'',esc:value=>value??''};
context.selected=()=>context.model.emitters.flatMap(emitter=>emitter.devices).find(device=>device.id===context.model.selected);
context.emitterFor=id=>context.model.emitters.find(emitter=>emitter.devices.some(device=>device.id===id));
vm.createContext(withLocale(context));vm.runInContext(renderCode,context);

// A failed new remote no longer exists in the confirmed model. Route to home
// before rendering, while retaining exactly one persistent save failure alert.
vm.runInContext('render();',context);
assert.equal(context.view,'home');assert.equal(warningCount,1);assert.match(html,/Emisores/);assert.match(html,/Recargar panel/);
vm.runInContext('render();',context);assert.equal(warningCount,1);

// Compact home rows keep every independent action, including the add button
// whose visible label is hidden in narrow panels. Model names are user data.
context.model.emitters=[
  {id:'living',name:'IR <sala>',model:'RM4 mini',iconColor:'blue',rowColor:'icon',devices:[
    {id:'tv',name:'TV & audio',icon:'remote',iconColor:'violet',rowColor:'icon'},{id:'ac',name:'Split',icon:'air-vent'}
  ]},
  {id:'office',name:'IR oficina',model:'',receiverId:'',devices:[]}
];
for(const language of ['es','en']){
  context.locale.setLanguage(language);
  vm.runInContext('renderHome();',context);
  assert.equal((html.match(/data-add-device=/g)||[]).length,2);
  assert.equal((html.match(/data-emitter-menu=/g)||[]).length,2);
  assert.equal((html.match(/data-device-menu=/g)||[]).length,2);
  assert.deepEqual([...html.matchAll(/data-open="([^"]+)"/g)].map(match=>match[1]),['tv','ac']);
  assert.match(html,/IR &lt;sala&gt;<\/h2>.*RM4 mini/);
  assert.match(html,/TV &amp; audio/);
  assert.deepEqual([...html.matchAll(/class="device-item" data-tone="([^"]+)"/g)].map(match=>match[1]),['violet','neutral']);
  assert.deepEqual([...html.matchAll(/class="device-icon" data-tone="([^"]+)"/g)].map(match=>match[1]),['violet','theme']);
  assert.match(html,/class="emitter-header" data-tone="blue"><div class="emitter-title" data-tone="blue"/);
  assert.match(html,/class="emitter-header" data-tone="neutral"><div class="emitter-title" data-tone="theme"/);
  assert.ok(html.includes('aria-label="'+(language==='es'?'Añadir dispositivo a':'Add device to')+' IR &lt;sala&gt;"'));
  assert.ok(html.includes('>'+context.locale.t('Solo emitir')+'<'));
  assert.ok(html.includes('>'+context.locale.t('Añade tu primer dispositivo.')+'<'));
  assert.doesNotMatch(html,/> · |>(Mando|Remote|Tus mandos infrarrojos|Your infrared remotes)</);
}
context.locale.setLanguage('es');

// Existing remote failures and repeated HA updates keep the same single alert.
const remote={id:'existing',name:'Split salón',type:'simple',icon:'remote',rows:[]};
context.model={emitters:[{id:'emitter',name:'IR salón',model:'RM4 mini',devices:[remote]}],selected:remote.id};context.view='remote';
vm.runInContext('render();render();',context);assert.equal(warningCount,1);assert.match(html,/Split salón/);
assert.match(html,/class="remote-navigation"[\s\S]*data-home>[\s\S]*Emisores<\/span><\/button><span class="muted remote-emitter">IR salón<\/span>/);
assert.ok(!html.includes('<h1>Split salón</h1><p class="muted">IR salón</p>'));
assert.match(source,/hassChanged\(\)\{refreshAmbientReadings\(\);\}/,'HA state updates must only patch ambient values, preserving the existing view and alerts');

context.saveFailed=false;vm.runInContext('render();',context);assert.equal(warningCount,0);
vm.runInContext("handleActionError({code:'service_unavailable',message:'El emisor no está disponible.'});",context);
assert.equal(actionErrorCount,1);assert.equal(context.saveFailed,false);assert.match(html,/El emisor no está disponible/);
vm.runInContext('render();',context);assert.equal(actionErrorCount,1);
vm.runInContext("handleActionError({code:'invalid_signal',message:'Este estado no tiene señal.'});",context);
assert.equal(actionErrorCount,1);assert.equal(context.saveFailed,false);
vm.runInContext("handleActionError({message:'Fallo de conexión'});clearActionError();",context);assert.equal(actionErrorCount,0);

// Informational feedback remains an aria-live announcement, without a visible
// lower notification or hidden=true that would silence assistive technology.
const classes=new Set(['visible','show']);
const notice={textContent:'',hidden:true,attributes:{},setAttribute(name,value){this.attributes[name]=value;},classList:{remove(...names){names.forEach(name=>classes.delete(name));},add(name){classes.add(name);}}};
context.$=selector=>selector==='#toast'?notice:null;context.toastTimer=null;context.clearTimeout=()=>{};context.setTimeout=()=>1;
vm.runInContext(extract('toast')+"\ntoast('Entidad copiada.');",context);
assert.equal(notice.textContent,'Entidad copiada.');assert.equal(notice.hidden,false);assert.ok(classes.has('sr-only'));assert.ok(!classes.has('visible'));assert.ok(!classes.has('show'));
const primaryRules=styles.match(/\.btn\.primary(?::hover)?\{[^}]*\}/g);
assert.ok(primaryRules?.length);assert.ok(primaryRules.filter(rule=>rule.includes('color:')).every(rule=>rule.includes('color:#0f1721')));

// Run the real factory without touching existing devices or copying any learned
// signal. Only creation chooses a template; the two AC icons share one layout.
const beforeFactory=JSON.stringify(context.model);context.uid=randomUUID;context.copy=structuredClone;context.independentStateEffect=independentStateEffect;
const factoryOptions=source.slice(source.indexOf('  const clamp ='),source.indexOf('  const button ='));
const constructors=source.slice(source.indexOf('  const button ='),source.indexOf('  function validateDevice'));
vm.runInContext(factoryOptions+'\n'+constructors+"\nglobalThis.freshRemote=newRemote('Aire nuevo','wind');globalThis.splitRemote=newRemote('Split nuevo','air-vent');globalThis.tvRemote=newRemote('Televisor nuevo','tv');",context);
const fresh=JSON.parse(JSON.stringify(context.freshRemote));assert.equal(JSON.stringify(context.model),beforeFactory);
assert.deepEqual(fresh.state,{power:false,mode:'cool',temperature:24,fan:'auto',swing:'off'});
assert.equal(fresh.type,'stateful');assert.equal(fresh.rows[0].type,'display');assert.equal(fresh.rows[0].style,'modern');assert.equal(fresh.rows[0].accent,'#ffffff');assert.equal(fresh.rows[0].height,2);assert.equal(fresh.rows[0].width,3);
assert.deepEqual(fresh.rows.slice(1).map(row=>row.cells.map(node=>node?.name||null)),[['Modo','Encendido/apagado','Ventilador'],['Bajar','Oscilación','Subir'],['Luz']]);
assert.ok(fresh.rows.slice(1).every(row=>row.height===1));assert.equal(fresh.rows[3].columns,1);
const dual=fresh.rows[1].cells[1],fan=fresh.rows[1].cells[2],swing=fresh.rows[2].cells[1],light=fresh.rows[3].cells[0];
assert.equal(dual.type,'dual');assert.deepEqual(dual.actions.map(action=>[action.name,action.icon,action.action]),[['Apagado','power-off','power_on'],['Encendido','power','power_off']]);
assert.equal(fan.fanSpeedCount,5);assert.equal(fan.fanAuto,true);assert.equal(swing.swingPositionCount,6);assert.equal(swing.swingAuto,true);assert.equal(swing.swingOff,true);
assert.equal(swing.sendMode,'independent');assert.equal(fan.sendMode,'settings');assert.equal(dual.sendMode,'settings');
assert.equal(swing.independentActions.length,8);assert.deepEqual(swing.independentActions.map(node=>independentStateEffect(node)),['position_1','position_2','position_3','position_4','position_5','position_6','auto','off'].map(value=>({swing:value})));
assert.ok(swing.independentActions.every(node=>node.action==='learned'&&!node.entity&&!node.signals&&!node.signal_refs));
assert.deepEqual(controlledStateFields(fresh),['power']);assert.deepEqual(controlledStateFields(fresh,{...fresh.state,power:true}),['power','mode','temperature','fan']);
const withoutIdentity=device=>JSON.stringify(device,(key,value)=>['id','name','icon'].includes(key)?undefined:value);
assert.equal(withoutIdentity(fresh),withoutIdentity(context.splitRemote));
const generatedIds=device=>[device.id,...device.rows.flatMap(row=>[row.id,...(row.cells||[]).filter(Boolean).flatMap(node=>[node.id,...(node.independentActions||[]).map(child=>child.id)])])];
assert.equal(new Set([...generatedIds(fresh),...generatedIds(context.splitRemote)]).size,generatedIds(fresh).length+generatedIds(context.splitRemote).length);
const tv=JSON.parse(JSON.stringify(context.tvRemote)),tvControls=tv.rows.flatMap(row=>row.cells.filter(Boolean));
assert.equal(tv.type,'simple');assert.equal(tvControls.length,17);assert.ok(tv.rows.every(row=>row.height===1&&row.columns===3));
assert.deepEqual(tv.rows.map(row=>row.cells.map(node=>node?.name||null)),[[null,'Encender/apagar',null],['Volumen −','Silencio','Volumen +'],['Canal −','Fuente','Canal +'],['1','2','3'],['4','5','6'],['7','8','9'],[null,'0',null]]);
const tvPower=tvControls.find(node=>node.type==='dual');
assert.deepEqual(tvPower.actions.map(side=>[side.name,side.action]),[['Encender','learned'],['Apagar','learned']]);
assert.ok(tvControls.filter(node=>node!==tvPower).every(node=>node.type==='button'&&node.action==='learned'));
assert.deepEqual(tvControls.filter(node=>/^\d$/.test(node.name)).map(node=>[node.name,node.icon,node.showName]),['1','2','3','4','5','6','7','8','9','0'].map(name=>[name,'none',true]));
assert.ok(!JSON.stringify([fresh,tv]).includes('signal_ref'));assert.ok(tvControls.every(node=>!node.entity&&!node.signals));
const tvWire=exportModel({version:1,emitters:[{id:'tv-emitter',sourceId:'source',name:'IR salón',devices:[tv]}]}).emitters[0].devices[0];
assert.equal(tvWire.functions.length,17);assert.equal(tvWire.functions.filter(fn=>fn.type==='button').length,16);
const tvPowerFunction=tvWire.functions.find(fn=>fn.key===tvPower.id);
assert.equal(tvPowerFunction.type,'switch');assert.deepEqual(tvPowerFunction.signal_refs,{});
tvPowerFunction.signal_refs={on:'captured-tv-on',off:'captured-tv-off'};tvPowerFunction.signals={on:true,off:true};
const restoredTV=importModel({version:1,emitters:[{id:'tv-emitter',sourceId:'source',name:'IR salón',devices:[tvWire]}]}).emitters[0].devices[0];
assert.deepEqual(restoredTV.rows[0].cells[1].signal_refs,{on:'captured-tv-on',off:'captured-tv-off'});

// The TV power editor exposes separate on/off learning channels, and pressing
// its single tile sends those two actions alternately through the real handler.
const learningTarget={innerHTML:''};
const learningContext={d:tv,draft:tvPower,signalBusy:false,$:()=>learningTarget,$$:()=>[],esc:String,glyph:()=>'',independentStateEffect};
vm.createContext(withLocale(learningContext));
vm.runInContext(source.split('\n').find(line=>line.trimStart().startsWith('const entityDomain ='))+'\n'+source.slice(source.indexOf('    const renderLearningFields=()=>'),source.indexOf('    const openEntityEditor='))+'\nrenderLearningFields();',learningContext);
assert.match(learningTarget.innerHTML.replace(/<[^>]+>/g,''),/Encender · Acción 1/);assert.match(learningTarget.innerHTML.replace(/<[^>]+>/g,''),/Apagar · Acción 2/);
assert.match(learningTarget.innerHTML,/data-signal="on"/);assert.match(learningTarget.innerHTML,/data-signal="off"/);assert.ok(!learningTarget.innerHTML.includes('data-signal="press"'));
const powerCalls=[];
const tvRuntime={d:restoredTV,b:restoredTV.rows[0].cells[1],independentSending:false,signalBusy:false,disposed:false,dualStateIndex:(d,b)=>b.activeSide===1?1:0,dualPowerLinked:()=>false,dualActions:b=>b.actions,queuePhysical:async action=>action(),api:{call:async(action,data)=>{powerCalls.push([action,data]);return {on:data.on};}},render(){},toast(){}};
vm.createContext(withLocale(tvRuntime));vm.runInContext(extract('learnedActionFor')+'\n'+extract('executeAction'),tvRuntime);
assert.equal(await vm.runInContext('executeAction(d,b)',tvRuntime),true);assert.equal(tvRuntime.b.activeSide,1);
assert.equal(await vm.runInContext('executeAction(d,b)',tvRuntime),true);assert.equal(tvRuntime.b.activeSide,0);
assert.deepEqual(powerCalls.map(([action,data])=>[action,data.function_key,data.on]),[['press',tvPower.id,true],['press',tvPower.id,false]]);

// Exercise the actual creation dialog: icon selection determines the initial
// template without another type selector. Later name/icon edits are cosmetic.
let deviceDialog,creationSaves=0,creationCloses=0,creationRenders=0;
const creationFields=new Map();
const input=(value='')=>({value,textContent:'',attributes:{},setAttribute(name,value){this.attributes[name]=value;},listeners:{},addEventListener(name,callback){this.listeners[name]=callback;}});
const creationEmitter={id:'creation-emitter',sourceId:'creation-source',name:'IR salón',devices:[]};
const creationContext={uid:randomUUID,copy:structuredClone,independentStateEffect,model:{version:1,emitters:[creationEmitter]},view:'home',editing:true,esc:String,modalAbort:{signal:{}},$:selector=>creationFields.get(selector),showModal(title,body,buttons,setup){deviceDialog={title,body,buttons};setup?.();},persist(){creationSaves++;},closeModal(){creationCloses++;},render(){creationRenders++;},toast(){},formError(message){throw new Error(message);}};
creationContext.modalFoot={lastElementChild:{}};
creationContext.startSetup=(emitter,d)=>{assert.equal(emitter,creationEmitter);creationContext.guided=d;};
vm.createContext(withLocale(creationContext));
vm.runInContext(factoryOptions+'\n'+['selectOptions','field'].map(name=>source.split('\n').find(line=>line.trimStart().startsWith('const '+name+' ='))).join('\n')+'\n'+constructors+'\n'+['newDevice','colorChoices','rowTone','deviceLabel','renameDevice','emitterHeading','renameEmitter'].map(extract).join('\n'),creationContext);
for(const [index,icon] of ['air-vent','wind','tv'].entries()){
  creationFields.set('#new-device-name',input('Nuevo '+index));creationFields.set('#new-device-icon',input('air-vent'));creationFields.set('#template-description',input());
  vm.runInContext('newDevice("creation-emitter")',creationContext);
  assert.equal(deviceDialog.title,'Añadir dispositivo');assert.match(deviceDialog.body,/Nombre del dispositivo/);assert.match(deviceDialog.body,/>Icono</);assert.ok(!/new-device-kind|Mando con estados|Mando de botones|Tipo de mando/.test(deviceDialog.body));
  const iconOptions=[...deviceDialog.body.matchAll(/<option value="([^"]+)"/g)].map(([,value])=>value);assert.deepEqual(iconOptions,['air-vent','wind','tv','remote','fan','light']);
  assert.match(creationFields.get('#template-description').textContent,/Incluye pantalla/);
  creationFields.get('#new-device-icon').value=icon;creationFields.get('#new-device-icon').listeners.change();
  assert.match(creationFields.get('#template-description').textContent,icon==='tv'?/teclado numérico/:/Incluye pantalla/);
  assert.ok(!deviceDialog.body.includes('new-guide'));
  assert.equal(creationContext.modalFoot.lastElementChild.hidden,icon==='tv');
  if(icon!=='tv'){
    deviceDialog.buttons.find(button=>button.label==='Aprender mando').run();
    assert.equal(creationContext.guided.icon,icon);assert.equal(creationSaves,index);
  }
  deviceDialog.buttons.find(button=>button.label==='Crear mando').run();
  const created=creationEmitter.devices.at(-1);assert.equal(created.icon,icon);assert.equal(created.type,icon==='tv'?'simple':'stateful');assert.equal(creationContext.model.selected,created.id);assert.equal(creationContext.view,'remote');assert.equal(creationContext.editing,false);
  const createdFunctions=exportModel(creationContext.model).emitters[0].devices.at(-1).functions;
  assert.equal(createdFunctions.length,icon==='tv'?17:9);assert.equal(createdFunctions.filter(fn=>fn.state_effect?.swing).length,icon==='tv'?0:8);
}
assert.equal(creationSaves,3);assert.equal(creationCloses,3);assert.equal(creationRenders,3);
const existingTV=creationEmitter.devices.at(-1),existingPower=existingTV.rows[0].cells[1];
existingPower.entity='switch.tv_salon';existingPower.signal_refs={on:'existing-on',off:'existing-off'};existingPower.signals={on:true,off:true};existingPower.activeSide=1;
const existingTVBefore=structuredClone(existingTV),wireBeforeRename=exportModel(creationContext.model);
creationContext.d=existingTV;creationFields.set('#rename-device',input('TV renombrada'));creationFields.set('#rename-device-icon',input('air-vent'));
creationContext.glyph=renderIcon;
for(const key of ['#iconColor','#rowColor','.device-appearance','.device-preview','.device-icon','strong','.tone-name'])creationFields.set(key,input());
vm.runInContext('renameDevice(d)',creationContext);assert.equal(deviceDialog.title,'Nombre, icono y color');
assert.equal((deviceDialog.body.match(/name="iconColor"/g)||[]).length,8);
assert.equal((deviceDialog.body.match(/name="rowColor"/g)||[]).length,10);
assert.match(deviceDialog.body,/value="neutral"[^>]+ checked>/);
assert.match(deviceDialog.body,/value="theme"[^>]+ checked>/);
const chooseColor=(value,key='#iconColor')=>creationFields.get(key).listeners.change({target:{value}});
const previewTone=selector=>creationFields.get(selector).attributes['data-tone'];
creationFields.get('#rename-device').listeners.input();
creationFields.get('#rename-device-icon').listeners.change();
assert.equal(creationFields.get('strong').textContent,'TV renombrada');
assert.equal(creationFields.get('.device-icon').innerHTML,renderIcon('air-vent'));
chooseColor('icon','#rowColor');
chooseColor('violet');
assert.equal(previewTone('.device-appearance'),'violet');
assert.equal(creationFields.get('.tone-name').textContent,'Violeta');
assert.equal(previewTone('.device-preview'),'violet');
chooseColor('blue','#rowColor');
assert.equal(previewTone('.device-preview'),'blue');
assert.equal(previewTone('.device-icon'),'violet');
assert.deepEqual(JSON.parse(JSON.stringify(existingTV)),existingTVBefore,'Selecting a swatch only edits the draft');
assert.equal(creationSaves,3);
deviceDialog.buttons.find(button=>button.label==='Guardar').run();
const expectedTV={...existingTVBefore,name:'TV renombrada',icon:'air-vent',iconColor:'violet',rowColor:'blue'};assert.deepEqual(JSON.parse(JSON.stringify(existingTV)),expectedTV);
const wireAfterRename=exportModel(creationContext.model),oldWireTV=wireBeforeRename.emitters[0].devices.at(-1),newWireTV=wireAfterRename.emitters[0].devices.at(-1);
assert.deepEqual(newWireTV.functions,oldWireTV.functions);assert.deepEqual(newWireTV.layout,oldWireTV.layout);assert.deepEqual(newWireTV.studio.rows,oldWireTV.studio.rows);assert.equal(newWireTV.studio.type,'simple');
assert.equal(importModel(wireAfterRename).emitters[0].devices.at(-1).iconColor,'violet');
assert.equal(importModel(wireAfterRename).emitters[0].devices.at(-1).rowColor,'blue');
assert.equal(wireAfterRename.emitters[0].devices[0].rowColor,undefined);
assert.equal(wireAfterRename.emitters[0].devices[0].iconColor,undefined);
vm.runInContext('renameDevice(d)',creationContext);
assert.match(deviceDialog.body,/value="violet"[^>]+ checked>/);
assert.match(deviceDialog.body,/value="blue"[^>]+ checked>/);
chooseColor('neutral','#rowColor');chooseColor('theme');deviceDialog.buttons.find(button=>button.label==='Guardar').run();
assert.equal(exportModel(creationContext.model).emitters[0].devices.at(-1).rowColor,'neutral');
assert.equal(exportModel(creationContext.model).emitters[0].devices.at(-1).iconColor,'theme');
creationFields.set('#emitter-name',input('Estudio'));
for(const key of ['#rowColor','.emitter-preview .emitter-header','.emitter-title','h2'])creationFields.set(key,input());
const beforeColors=exportModel(creationContext.model).emitters[0];
vm.runInContext('renameEmitter(model.emitters[0])',creationContext);
assert.equal(deviceDialog.title,'Cambiar nombre y color');
assert.match(deviceDialog.body,/value="neutral"[^>]+ checked>/);
creationFields.get('#emitter-name').listeners.input();
assert.equal(creationFields.get('h2').textContent,'Estudio');
chooseColor('violet');
assert.equal(previewTone('.emitter-title'),'violet');
assert.equal(previewTone('.emitter-preview .emitter-header'),'neutral');
chooseColor('icon','#rowColor');chooseColor('green');
assert.equal(previewTone('.emitter-preview .emitter-header'),'green');
chooseColor('blue','#rowColor');chooseColor('coral');
assert.equal(previewTone('.emitter-title'),'coral');
assert.equal(previewTone('.emitter-preview .emitter-header'),'blue');
assert.deepEqual(exportModel(creationContext.model).emitters[0],beforeColors);
deviceDialog.buttons.find(button=>button.label==='Guardar').run();
const colored=exportModel(creationContext.model);
assert.deepEqual(colored.emitters[0],{...beforeColors,name:'Estudio',iconColor:'coral',rowColor:'blue'});
const reloadedEmitter=importModel(colored).emitters[0];
assert.equal(reloadedEmitter.iconColor,'coral');assert.equal(reloadedEmitter.rowColor,'blue');
console.log('AC/TV templates, creation dialog, preserved rename identities and real dual on/off learning and presses passed.');
light.entity='button.ir_salon_aire_nuevo_luz';
for(const [index,action] of swing.independentActions.entries())action.entity='button.ir_salon_aire_nuevo_oscilacion_'+index;
const wire=exportModel({version:1,emitters:[{id:'new-emitter',sourceId:'source',name:'IR salón',model:'RM4 mini',devices:[fresh]}]});
assert.equal(wire.emitters[0].devices[0].functions.length,9);assert.equal(wire.emitters[0].devices[0].functions.find(fn=>fn.key===light.id).type,'button');
assert.ok(!source.includes('Mando con ajustes'));
vm.runInContext(extract('displayAccent'),context);
assert.equal(vm.runInContext("displayAccent('#b9c9b0')",context),'#f4f6f8');
assert.equal(vm.runInContext("displayAccent('#B9C9B0')",context),'#f4f6f8');
assert.equal(vm.runInContext("displayAccent('#f4f6f8')",context),'#f4f6f8');
assert.equal(vm.runInContext("displayAccent('#c6b5ff')",context),'#c6b5ff');
assert.match(source,/draft\.accent=displayAccent\(draft\.accent\)/,'Editing must show the same resolved color in its picker and preview');

const captureContext={controlledStateFields,recordStateFields,stateRecordMatches,viewedSavedStateId:null,savedStateFor:()=>null,configurationKey:JSON.stringify,configurationLabel:()=> 'Apagado',esc:String,glyph:()=>'',stateTable:()=>'',d:{state:{power:false},savedStates:[]}};
vm.createContext(withLocale(captureContext));vm.runInContext(extract('stateCapturePanel'),captureContext);
const captureHTML=vm.runInContext('stateCapturePanel(d)',captureContext);
assert.match(captureHTML,/data-learn-state><span data-ir-text="[^"]+">Aprender estado<\/span><\/button>/);
assert.ok(!captureHTML.includes('Aprender este estado del mando original'));

// Bulk deletion is a separate server operation. The confirmation does not edit
// local rows, signals or entities, and only a canonical response replaces them.
const bulkWire=structuredClone(wire),bulkDevice=bulkWire.emitters[0].devices[0];
const savedId='saved-state',independentId=bulkDevice.studio.rows[2].cells[1].independentActions.find(node=>node.value==='auto').id;
const savedFunction={key:savedId,name:'Apagado',type:'button',entity:'button.split_apagado',icon:'power-off',color:'#ff8b80',showName:true,signals:{press:true},signal_refs:{press:'captured-state'},on:null};
const independentFunction={key:independentId,name:'Oscilación',type:'button',entity:'button.split_oscilacion',icon:'swing',color:'#56c4ed',showName:true,signals:{press:true},signal_refs:{press:'captured-swing'},state_effect:{swing:'auto'},on:null};
bulkDevice.functions.push(savedFunction);Object.assign(bulkDevice.functions.find(fn=>fn.key===independentId),independentFunction);
bulkDevice.studio.savedStates=[{id:savedId,name:'Apagado',entity:savedFunction.entity,settings:{power:false},signal:{kind:'learned',id:'captured-state'}}];
bulkDevice.layout.rows.push({id:'layout-'+savedId,columns:1,height:2,cells:[savedId]});
const deletedWire=structuredClone(bulkWire);deletedWire.emitters[0].devices[0].studio.savedStates=[];deletedWire.emitters[0].devices[0].functions=deletedWire.emitters[0].devices[0].functions.filter(fn=>fn.key!==savedId);deletedWire.emitters[0].devices[0].layout.rows=deletedWire.emitters[0].devices[0].layout.rows.filter(row=>!row.cells.includes(savedId));
let bulkDialog,bulkError='',bulkClosed=0,bulkRenders=0,bulkCalls=[],queuedRequest;
const bulkContext={recordStateFields,isAdmin:true,saveFailed:false,signalBusy:false,independentSending:false,disposed:false,revision:10,catalog:[],confirmedWire:structuredClone(bulkWire),model:importModel(bulkWire,bulkDevice.id),viewedSavedStateId:savedId,importModel,copy:structuredClone,validateDevice:()=>true,esc:String,glyph:()=>'',configurationLabel:()=> 'Apagado',configurationKey:JSON.stringify,showModal(title,body,buttons){bulkDialog={title,body,buttons};},queueRequest:action=>new Promise((resolve,reject)=>{queuedRequest=async()=>{try{resolve(await action());}catch(error){reject(error);}};}),api:{call:async(action,data)=>{bulkCalls.push([action,data]);return {revision:12,model:deletedWire,catalog:[{id:'updated'}]};}},closeModal(){bulkClosed++;},render(){bulkRenders++;},toast(){},formError(message){bulkError=message;}};
vm.createContext(withLocale(bulkContext));vm.runInContext(extract('deleteAllSavedStates')+'\n'+extract('stateTable'),bulkContext);bulkContext.d=bulkContext.model.emitters[0].devices[0];
const bulkBefore=JSON.stringify(bulkContext.model);
vm.runInContext('deleteAllSavedStates(d)',bulkContext);
assert.deepEqual(Array.from(bulkDialog.buttons,button=>button.label),['Cancelar','Eliminar estados']);assert.equal(bulkCalls.length,0);assert.equal(JSON.stringify(bulkContext.model),bulkBefore);
assert.match(bulkDialog.body,/class="warning" role="alert"/);assert.match(bulkDialog.body,/⚠/);assert.match(bulkDialog.body,/Eliminación definitiva/);assert.match(bulkDialog.body,/automatizaciones, scripts y paneles/);assert.match(bulkDialog.body,/no se puede deshacer/);assert.equal(bulkDialog.buttons[0].run,undefined);
const tableWithBulk=vm.runInContext('stateTable(d,null)',bulkContext);assert.match(tableWithBulk,/<\/table>.*data-delete-all-states/s);
assert.match(tableWithBulk,/^<details class="state-list" data-state-list><summary>/);
assert.ok(!tableWithBulk.includes(' open>'),'The list starts collapsed');
const catalogDevice={...bulkContext.d,guide:{generatedCount:282}};
bulkContext.withProfile=catalogDevice;
const collapsed=vm.runInContext('stateTable(withProfile,null)',bulkContext);
assert.match(collapsed,/<span class="state-total">283<\/span>/);
assert.ok(!collapsed.includes('data-copy-state-entity'),'Do not render the whole catalogue at startup');
assert.match(collapsed,/data-state-search/);
bulkContext.generated=[{id:'preset:ac:heat:26:high',name:'Calor 26 °C',entity:'button.heat_26',generated:true}];
const page=vm.runInContext('stateTable(withProfile,null,generated)',bulkContext);
assert.match(page,/data-view-preset="preset:ac:heat:26:high"/);
assert.match(page,/data-copy-state-entity="preset:ac:heat:26:high"/);
assert.ok(!page.includes('data-delete-saved-state')&&!page.includes('data-delete-all-states'));
assert.match(page,/Generado/);
assert.match(page,/<code>button.heat_<wbr>26<\/code>/);
// New states are appended. Repeated renders must not reverse the stored list
// or move copy/selection actions to a different entity, even without dates.
const tableStates=[
  {id:'old',name:'Apagado',entity:'button.off',settings:{power:false}},
  {id:'heat',name:'Calor',entity:'button.heat',createdAt:'2026-01-01T10:00:00Z'},
  {id:'cool',name:'Frío',entity:'button.cool',createdAt:'2026-01-01T10:00:00Z'}
];
bulkContext.tableDevice={savedStates:Object.freeze(tableStates)};
for(const isAdmin of [true,false]){
  bulkContext.isAdmin=isAdmin;
  const html=vm.runInContext('stateTable(tableDevice,tableDevice.savedStates[1])',bulkContext);
  const rows=Array.from(html.matchAll(/<tr[^>]*>.*?<\/tr>/g),match=>match[0]).slice(1);
  assert.equal(rows.length,3);
  for(const [index,id] of ['cool','heat','old'].entries()){
    const row=rows[index];
    assert.ok(row.includes('data-view-saved-state="'+id+'"'));
    assert.ok(row.includes('data-copy-state-entity="'+id+'"'));
    assert.ok(row.includes('<code>'+tableStates[2-index].entity+'</code>'));
    assert.equal(row.includes('aria-current="true"'),id==='heat');
  }
}
bulkContext.isAdmin=false;assert.ok(!vm.runInContext('stateTable(d,null)',bulkContext).includes('data-delete-all-states'));bulkContext.isAdmin=true;
const deleting=bulkDialog.buttons[1].run();assert.equal(JSON.stringify(bulkContext.model),bulkBefore);assert.equal(bulkCalls.length,0);
bulkContext.revision=11;await queuedRequest();await deleting;
assert.equal(bulkCalls.length,1);assert.equal(bulkCalls[0][0],'delete_saved_states');assert.equal(bulkCalls[0][1].device_id,bulkDevice.id);assert.equal(bulkCalls[0][1].expected_revision,11);
assert.equal(bulkClosed,1);assert.equal(bulkRenders,1);assert.equal(bulkContext.viewedSavedStateId,null);assert.equal(bulkContext.revision,12);assert.equal(bulkContext.model.selected,bulkDevice.id);
const afterBulk=exportModel(bulkContext.model).emitters[0].devices[0];
assert.equal(afterBulk.studio.savedStates.length,0);assert.deepEqual(afterBulk.studio.rows,JSON.parse(bulkBefore).emitters[0].devices[0].rows);
const canonicalFunctions=functions=>functions.map(fn=>[fn.key,fn.entity,fn.signal_refs,fn.state_effect]).sort(([left],[right])=>left.localeCompare(right));
assert.deepEqual(canonicalFunctions(afterBulk.functions),canonicalFunctions(deletedWire.emitters[0].devices[0].functions));
assert.equal(vm.runInContext('stateTable(model.emitters[0].devices[0],null)',bulkContext),'');

// A conflict or an unconfirmed response must leave the original states visible.
for(const response of [new Error('La configuración ha cambiado. Recarga el panel.'),{}]){
 bulkContext.model=importModel(bulkWire,bulkDevice.id);bulkContext.d=bulkContext.model.emitters[0].devices[0];bulkContext.viewedSavedStateId=savedId;bulkError='';
 bulkContext.api.call=async()=>{if(response instanceof Error)throw response;return response;};
 vm.runInContext('deleteAllSavedStates(d)',bulkContext);const pending=bulkDialog.buttons[1].run();await queuedRequest();await pending;
 assert.equal(JSON.stringify(bulkContext.model),bulkBefore);assert.equal(bulkContext.viewedSavedStateId,savedId);assert.equal(bulkClosed,1);assert.ok(bulkError);assert.equal(bulkContext.saveFailed,false);
}

// Unknown combinations prepare the UI without a request. An unexpected backend
// invalid_signal for an apparently learned state must remain a real inline error.
let sends=0,learned=false,sendFailure=null;
const sendContext={independentSending:false,emitterFor:()=>({sourceId:'source'}),copy:structuredClone,controlledStateFields,d:{id:'remote',state:fresh.state},configurationCopy:state=>({...state}),render(){},toast(){},clearActionError(){},savedStateFor:()=>learned?{signal:{kind:'learned',id:'real'}}:null,persist:async after=>{try{return await after();}catch(error){sendFailure=error;return false;}},api:{call:async()=>{sends++;throw {code:'invalid_signal',message:'Referencia perdida'};}}};
vm.createContext(withLocale(sendContext));vm.runInContext(extract('commitState'),sendContext);
assert.equal(await vm.runInContext("commitState(d,'Preparado',true)",sendContext),false);assert.equal(sends,0);
learned=true;assert.equal(await vm.runInContext("commitState(d,'Enviar',true)",sendContext),false);assert.equal(sends,1);assert.equal(sendFailure.code,'invalid_signal');
console.log('Frontend rendering, quiet accessible feedback, state remote defaults, canonical entities and unlearned-send guards passed.');

// Run the real capture dialog and save callback with eight already learned,
// independent swing options. Its name, entity and settings never include swing.
const scopedRemote=structuredClone(fresh);scopedRemote.savedStates=[];scopedRemote.state={power:true,mode:'cool',temperature:24,fan:'high',swing:'position_4'};
const scopedSwing=scopedRemote.rows[2].cells[1];scopedSwing.sendMode='independent';
scopedSwing.independentActions=Array.from({length:8},(_,index)=>({id:'independent-'+index,name:'Posición '+index,type:'button',action:'learned',value:index<6?'position_'+(index+1):index===6?'auto':'off',state_effect:{swing:index<6?'position_'+(index+1):index===6?'auto':'off'},signals:{press:true},signal_refs:{press:'reference-'+index},entity:'button.swing_'+index}));
const savedIndependent=JSON.stringify(scopedSwing.independentActions),elements=new Map();
const element=()=>({value:'',textContent:'',innerHTML:'',hidden:false,disabled:false,classList:{add(){},remove(){}},addEventListener(){}});
for(const id of ['state-record-name','state-record-entity','state-learn-status','retry-state-capture','test-state-capture'])elements.set('#'+id,element());
let captureDialog,captureCalls=[],captureSaves=0,captureSnapshot;
const scopedContext={d:scopedRemote,controlledStateFields,recordStateFields,projectState,stateRecordMatches,findSavedState,isAdmin:true,saveFailed:false,signalBusy:false,disposed:false,operation:0,viewedSavedStateId:null,saveQueue:Promise.resolve(),modalFoot:{lastElementChild:{disabled:false}},modalAbort:{signal:new AbortController().signal},uid:randomUUID,copy:structuredClone,esc:String,glyph:()=>'',clamp:(value,min,max,fallback)=>Number.isFinite(Number(value))?Math.min(max,Math.max(min,Math.round(Number(value)))):fallback,emitterFor:()=>({name:'IR salón',sourceId:'source'}),allEntityRecords:()=>[],field:(label,input)=>'<label>'+label+input+'</label>',$:selector=>elements.get(selector),showModal(title,body,buttons,setup){captureDialog={title,body,buttons};elements.get('#state-record-name').value=body.match(/id="state-record-name"[^>]*value="([^"]*)"/)[1];setup?.();},queueRequest:action=>action(),api:{call:async(action,data)=>{captureCalls.push([action,data]);return {signal_ref:'captured-climate',captured:true};}},persist:async()=>{captureSaves++;captureSnapshot=structuredClone(scopedRemote);return true;},closeModal(){},render(){},toast(){},formError(message){throw new Error(message);},flushDeferredEnvelope(){}};
vm.createContext(withLocale(Object.assign(scopedContext,{setTimeout,clearTimeout})));
vm.runInContext(extract('receiverName')+'\n'+extract('captureSignal'),scopedContext);
vm.runInContext(source.slice(source.indexOf('  const modes ='),source.indexOf('  const symbols ='))+'\n'+source.split('\n').find(line=>line.trimStart().startsWith('const entitySlug ='))+'\n'+source.split('\n').find(line=>line.trimStart().startsWith('const savedStateFor ='))+'\n'+['configurationLabel','stateCapturePanel','stateTable','proposedStateEntity','learnState','viewSavedState'].map(extract).join('\n'),scopedContext);
assert.equal(scopedRemote.savedStates.length,0);const beforeCapture=vm.runInContext('stateCapturePanel(d)',scopedContext);assert.ok(!beforeCapture.includes('Oscilación'));assert.ok(!beforeCapture.includes('state-table'));
vm.runInContext('learnState(d)',scopedContext);await new Promise(resolve=>setImmediate(resolve));
assert.match(captureDialog.body,/Encendido · Frío · 24 °C · Ventilador 3/);assert.ok(!captureDialog.body.includes('Oscilación'));assert.ok(!captureDialog.body.includes('oscilacion'));
assert.match(captureDialog.body,/button\.ir_salon_aire_nuevo_encendido_frio_24_c_ventilador_3/);
await captureDialog.buttons.at(-1).run();assert.equal(captureSaves,1);assert.equal(captureCalls.length,1);assert.equal(captureCalls[0][0],'learn');assert.equal(scopedRemote.savedStates.length,1);
const climate=scopedRemote.savedStates[0];assert.deepEqual(Array.from(climate.controlled_fields),['power','mode','temperature','fan']);assert.deepEqual(climate.settings,{power:true,mode:'cool',temperature:24,fan:'high'});assert.equal(JSON.stringify(scopedSwing.independentActions),savedIndependent);
scopedRemote.state.swing='position_6';assert.equal(findSavedState(scopedRemote)?.id,climate.id);scopedRemote.state.temperature=29;
vm.runInContext('viewSavedState(d,d.savedStates[0].id)',scopedContext);assert.equal(scopedRemote.state.temperature,24);assert.equal(scopedRemote.state.swing,'position_6');
const legacy={id:'legacy-wide',name:'Mi estado antiguo',entity:'button.original',settings:{power:true,mode:'heat',temperature:25,fan:'low',swing:'position_2'},signal:{kind:'learned',id:'old-reference'}};scopedRemote.savedStates.push(legacy);const legacyBefore=JSON.stringify(legacy);
vm.runInContext('viewSavedState(d,"legacy-wide")',scopedContext);assert.equal(scopedRemote.state.swing,'position_2');assert.match(vm.runInContext('stateCapturePanel(d)',scopedContext),/data-relearn-state="legacy-wide"/);assert.equal(findSavedState(scopedRemote),undefined);assert.equal(JSON.stringify(legacy),legacyBefore);assert.ok(!Object.hasOwn(legacy,'controlled_fields'));
assert.equal(captureSnapshot.savedStates[0].entity,climate.entity);
scopedRemote.state={power:true,mode:'cool',temperature:24,fan:'high',swing:'position_6'};scopedContext.independentSending=false;scopedContext.model={version:1,selected:scopedRemote.id,emitters:[{id:'scope-emitter',sourceId:'source',name:'IR salón',devices:[scopedRemote]}]};scopedContext.importModel=importModel;scopedContext.validateDevice=()=>true;scopedContext.configurationCopy=state=>projectState(state,STATE_FIELDS);scopedContext.clearActionError=()=>{};scopedContext.persist=async after=>after();scopedContext.api.call=async(action,data)=>{captureCalls.push([action,data]);return {revision:20,model:exportModel(scopedContext.model)};};
scopedContext.catalog=[];scopedContext.revision=0;scopedContext.confirmedWire={};vm.runInContext(extract('adoptCommandEnvelope')+'\n'+extract('commitState'),scopedContext);assert.equal(await vm.runInContext('commitState(d,"Enviar",true)',scopedContext),true);
assert.equal(captureCalls.at(-1)[0],'send_state');assert.deepEqual(Array.from(captureCalls.at(-1)[1].controlled_fields),['power','mode','temperature','fan']);assert.equal(captureCalls.at(-1)[1].state.swing,'position_6');assert.equal(scopedRemote.state.swing,'position_6');
console.log('Real scoped capture flow excludes swing from summary/name/entity/settings, preserves eight signals and manages legacy recordings without reinterpretation.');
const noPowerRemote=structuredClone(fresh);noPowerRemote.state={power:false,mode:'cool',temperature:24,fan:'high',swing:'off'};noPowerRemote.savedStates=[];noPowerRemote.rows[1].cells[1].sendMode='independent';scopedContext.d=noPowerRemote;scopedContext.viewedSavedStateId=null;scopedContext.signalBusy=false;
scopedContext.showModal=(title,body,buttons)=>{captureDialog={title,body,buttons};};
vm.runInContext('learnState(d)',scopedContext);assert.ok(!/(Encender|Apagar|Encendido|Apagado)/.test(captureDialog.body));assert.match(captureDialog.body,/Frío · 24 °C · Ventilador 3/);
assert.match(captureDialog.body,/Apunta hacia otro lado[\s\S]*25 °C[\s\S]*Apunta a IR salón[\s\S]*bajar para llegar a 24 °C/);
noPowerRemote.limits={cool:{low:16,high:24,step:0.5}};
vm.runInContext('learnState(d)',scopedContext);
assert.match(captureDialog.body,/23,5 °C[\s\S]*subir para llegar a 24 °C/);
delete noPowerRemote.limits;
for(const row of noPowerRemote.rows)for(const node of row.cells||[])if(node){if(node.type==='group'&&node.group!=='custom')node.sendMode='independent';if(['temp_up','temp_down'].includes(node.action))node.sendMode='independent';}
assert.deepEqual(controlledStateFields(noPowerRemote),[]);const noAggregateHTML=vm.runInContext('stateCapturePanel(d)',scopedContext);assert.ok(!noAggregateHTML.includes('data-learn-state'));assert.match(noAggregateHTML,/Todos los ajustes se controlan por separado/);const previousDialog=captureDialog;vm.runInContext('learnState(d)',scopedContext);assert.equal(captureDialog,previousDialog);

// Official state folders render the current state without rewriting their name,
// chosen color, configured icon, state identity or learned references.
const symbolContext={editing:false,esc:String,glyph:name=>'<glyph data-name="'+name+'"></glyph>',dualPowerLinked:()=>false,dualStateIndex:()=>0};
vm.createContext(withLocale(symbolContext));
const options=source.slice(source.indexOf('  const modes ='),source.indexOf('  const symbols ='));
const clampDefinition=source.split('\n').find(line=>line.trimStart().startsWith('const clamp ='));
const modeDefinition=source.split('\n').find(line=>line.trimStart().startsWith('const currentMode ='));
vm.runInContext(clampDefinition+'\n'+options+'\n'+modeDefinition+'\n'+extract('buttonSymbol')+'\n'+extract('buttonHTML'),symbolContext);
const stateRemote={type:'stateful',state:{power:false,mode:'heat',temperature:24,fan:'auto',swing:'off'}};
const stateFolder={id:'folder',type:'group',group:'fan',name:'Mi ventilador',icon:'settings',color:'#ad68cb',showName:true,fanSpeedCount:5};
symbolContext.d=stateRemote;symbolContext.b=stateFolder;symbolContext.r={id:'row'};
{
 const key={id:'jet',name:'Jet',showName:true,icon:'zap',color:'#ffdd99',type:'by_mode',modeMap:{cool:'cool',heat:'heat',dry:'cool'},
   children:['cool','heat'].map(value=>({value,id:value,type:'button',action:'learned',signals:{press:true},signal_refs:{press:value}}))};
 const runtime={independentSending:false,signalBusy:false,disposed:false,d:stateRemote,b:key,independentStateEffect,render(){},toast(){},
   queuePhysical:callback=>callback(),api:{call:async(action,data)=>{assert.equal(action,'press');calls.push(data.function_key);return {on:calls.length%2===1};}}};
 const calls=[];
 vm.createContext(withLocale(runtime));vm.runInContext(extract('executeAction'),runtime);
 symbolContext.b=key;
 const html=()=>vm.runInContext('buttonHTML(d,b,r,0)',symbolContext);
 const press=()=>vm.runInContext('executeAction(d,b)',runtime);
 for(const mode of ['cool','cool','heat','dry','fan','auto']){
   stateRemote.state.mode=mode;const allowed=!!key.modeMap[mode];
   assert.equal(html().includes(' disabled'),!allowed);assert.equal(await press(),allowed);
 }
 assert.deepEqual(calls,['cool','cool','heat','cool']);
 symbolContext.editing=true;assert.ok(!html().includes(' disabled'));symbolContext.editing=false;
 const child=key.children[0];stateRemote.state.mode='cool';
 Object.assign(child,{type:'dual',signals:{on:true},signal_refs:{on:'1'}});
 assert.match(html(),/ disabled/);assert.equal(await press(),false);
 child.signals.off=true;child.signal_refs.off='2';
 assert.equal(await press(),true);assert.match(html(),/aria-pressed="true"/);
 stateRemote.state.mode='dry';assert.equal(await press(),true);assert.match(html(),/aria-pressed="false"/);
 assert.deepEqual(calls,['cool','cool','heat','cool','cool','cool']);
 symbolContext.b=stateFolder;
}
const originalFolder=JSON.stringify(stateFolder);
const symbol=()=>vm.runInContext('buttonSymbol(d,b)',symbolContext);
assert.equal(symbol(),'auto');
for(const [level,value] of ['low','medium','high','speed_4','speed_5'].entries()){
 stateRemote.state.fan=value;assert.equal(symbol(),'fan-speed-5-'+(level+1));
}
stateFolder.fanSpeedCount=2;stateRemote.state.fan='speed_5';assert.equal(symbol(),'fan-speed-5-5');assert.equal(stateFolder.fanSpeedCount,2);
stateRemote.state.fan='low';assert.equal(symbol(),'fan-speed-2-1');
stateFolder.fanSpeedCount=5;stateRemote.state.fan='auto';assert.equal(JSON.stringify(stateFolder),originalFolder);
for(const [value,expected] of [['cool','snowflake'],['heat','sun'],['dry','droplet'],['fan','fan'],['auto','auto']]){
 stateFolder.group='mode';stateRemote.state.mode=value;assert.equal(symbol(),expected);
}
stateFolder.group='swing';
for(const value of ['off','auto',...Array.from({length:6},(_,i)=>'position_'+(i+1))]){
 stateRemote.state.swing=value;assert.equal(symbol(),value==='off'?'swing-off':value==='auto'?'swing':'swing-'+value.replace('_','-'));
}
stateRemote.state.swing='position_2';
let folderHTML=vm.runInContext('buttonHTML(d,b,r,0)',symbolContext);
assert.match(folderHTML,/data-name="swing-position-2"/);assert.match(folderHTML,/aria-label="Mi ventilador"/);assert.match(folderHTML,/--button-color:#ad68cb/);assert.match(folderHTML,/title="Oscilación posición 2"/);assert.match(folderHTML,/>Mi ventilador<\/span>/);
symbolContext.editing=true;folderHTML=vm.runInContext('buttonHTML(d,b,r,0)',symbolContext);assert.match(folderHTML,/Editar carpeta/);assert.match(folderHTML,/data-name="swing-position-2"/);
stateFolder.group='custom';stateFolder.name='Ventilador';assert.equal(symbol(),'settings');
stateFolder.group='fan';stateRemote.type='simple';assert.equal(symbol(),'settings');
stateRemote.type='stateful';stateFolder.type='button';assert.equal(symbol(),'settings');
assert.match(source,/symbol=buttonSymbol\(d,draft,visual\)/,'Editing preview uses the same state symbol as the remote');
symbolContext.temperatureAvailable=()=>false;symbolContext.b={id:'temperature',type:'button',name:'Subir',action:'temp_up',icon:'plus',color:'#56c4ed',showName:true,sendMode:'independent'};symbolContext.editing=false;symbolContext.d.state.mode='fan';
assert.ok(!vm.runInContext('buttonHTML(d,b,r,0)',symbolContext).includes(' disabled'));
symbolContext.b.sendMode='settings';assert.ok(vm.runInContext('buttonHTML(d,b,r,0)',symbolContext).includes(' disabled'));

// Number controls use their visible digit in compact rows without reserving an
// icon slot. Their line height keeps the glyph metrics inside the tile.
symbolContext.d=tv;symbolContext.b=tv.rows.at(-1).cells[1];symbolContext.r=tv.rows.at(-1);
const digitHTML=vm.runInContext('buttonHTML(d,b,r,0)',symbolContext);
assert.match(digitHTML,/class="remote-button is-number"/);assert.match(digitHTML,/aria-label="0"/);assert.match(digitHTML,/class="button-label">0<\/span>/);assert.ok(!digitHTML.includes('class="button-symbol"'));
assert.match(styles,/\.layout-row\[data-height="1"\] \.remote-button\.is-number \.button-label\{font-size:24px;line-height:1\.2;/);
for(const icon of ['tv-input','volume-off'])assert.notEqual(renderIcon(icon),renderIcon('remote'));

// Position IDs and labels remain stable; only their pictograms reverse. One is
// vertical/down and six is horizontal/up, with one active ray per fixed position.
const expectedRays=['M17 13V21','M15.146 12.706 12.674 20.315','M13.473 11.854 8.771 18.326','M12.146 10.527 5.674 15.229','M11.294 8.854 3.685 11.326','M11 7H3'];
for(let position=1;position<=6;position++){
 const rays=[...renderIcon('swing-position-'+position).matchAll(/<path d="([^"]+)"([^>]*)\/>/g)].slice(1);
 assert.equal(rays.length,6);assert.deepEqual(rays.filter(([,path,attrs])=>!attrs.includes('opacity')).map(([,path])=>path),[expectedRays[position-1]]);
 assert.equal(rays.filter(([,path,attrs])=>attrs.includes('opacity=".18"')).length,5);
}
assert.equal([...renderIcon('swing').matchAll(/<path /g)].length,7);
assert.ok(!renderIcon('swing').includes('opacity'));
assert.equal([...renderIcon('swing-off').matchAll(/<path /g)].length,1);
console.log('Live folder icons, unchanged labels/colors, editing preview and six reversed swing pictograms passed.');
