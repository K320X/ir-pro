import assert from 'node:assert/strict';
import {initialGuide,guideActive,guideStatus,stepCount,limitTarget,guideInstruction} from '../custom_components/ir_pro/frontend/ir-pro-guided.js';
import {createI18n} from '../custom_components/ir_pro/frontend/ir-pro-i18n.js';
import {messages} from '../custom_components/ir_pro/frontend/ir-pro-translations.js';
import {exportModel,importModel,findSavedState} from '../custom_components/ir_pro/frontend/ir-pro-model.js';
import {icon} from '../custom_components/ir_pro/frontend/ir-pro-icons.js';

const fan={type:'group',group:'fan',fanSpeedCount:5,fanAuto:true,sendMode:'settings'};
const swing={type:'group',group:'swing',swingPositionCount:6,swingAuto:true,swingOff:true,sendMode:'independent'};
const state={mode:'cool',power:true,temperature:24,fan:'low',swing:'off'};
const d={type:'stateful',id:'remote',name:'AC',rows:[{type:'buttons',cells:[fan,swing]}],state};
const config=initialGuide(d);
const toggle=initialGuide({...d,guide:{config:{...config,toggle:true,positions:0}},
  rows:[{type:'buttons',cells:[fan,{type:'button',action:'swing',sendMode:'independent'}]}]});
assert.ok(toggle.toggle&&toggle.continuous&&toggle.stop&&toggle.positions===0);
assert.equal(stepCount(config),15);
assert.equal(stepCount({...config,mode:'dry',positions:0,count:1,automatic:false}),4);
assert.ok(!icon('fan-speed-1-1').includes('NaN'));
const fields=['power','mode','temperature','fan'];
d.guide={enabled:true,config,protocol:'lg2',fields,samples:[]};
d.limits=structuredClone(config.limits);
assert.equal(guideActive(d),true);
assert.equal(guideStatus(d),'Protocolo LG');
assert.equal(guideStatus({...d,state:{...state,power:false},guide:{...d.guide,protocol:'whirlpool191',togglePower:true}}),'Alternar encendido');
fan.sendMode='independent';
assert.equal(guideActive(d),false);
assert.equal(guideStatus(d),'');
fan.sendMode='settings';
d.limits.heat={low:14,high:32,step:0.5};
state.mode='heat';state.temperature=14;
assert.equal(limitTarget(d,-1),14);
assert.equal(limitTarget(d,1),14.5);
assert.equal(guideStatus(d),'');
state.temperature=32;
assert.equal(limitTarget(d,1),32);
state.mode='cool';
assert.equal(limitTarget(d,0),30);
assert.equal(config.limits.heat.low,16);
assert.equal(initialGuide(d).split,true);
const generated={...state,temperature:24};
d.state=generated;
d.guide.protocol='manual';
d.guide.samples=[{action:'down',state:{power:true,temperature:24,mode:'cool',fan:'low'}}];
assert.equal(guideStatus(d),'Ajuste aprendido');
d.savedStates=['on','adjust'].map(intent=>({id:intent,name:intent,entity:'button.'+intent,controlled_fields:fields,settings:generated,intent}));
assert.equal(findSavedState(d).id,'on');
assert.equal(findSavedState(d,generated,fields,'adjust').id,'adjust');
const wire=exportModel({emitters:[{devices:[d]}]});
assert.equal(wire.emitters[0].devices[0].studio.guide,undefined,'The panel never submits a trusted protocol');
wire.emitters[0].devices[0].studio.guide=d.guide;
const imported=importModel(wire).emitters[0].devices[0];
assert.deepEqual(imported.limits,d.limits);
assert.equal(guideStatus(imported),'Ajuste aprendido');
assert.equal(stepCount({...config,extras:['light','eco']}),19);
const routed={...config,extras:['light','turbo'],extraModes:{turbo:['cool','heat']}};
assert.equal(stepCount(routed),19);
assert.equal(stepCount({...routed,dualExtras:['turbo']}),21);
assert.equal(stepCount({...routed,extraModes:{turbo:['heat']}}),18);

// Each instruction is self-contained when revisiting a step. Only the last
// button press should be aimed at the receiver, even on a half-degree remote.
for(const language of ['es','en']){
 const locale=createI18n(language);
 const modes=[{value:'cool',name:'Frío'},{value:'heat',name:'Calor'},{value:'dry',name:'Deshumidificar'}];
 const h=(source,params)=>{
   assert.ok(Object.hasOwn(messages.en,source),source);
   const label=locale.t(source,params);
   assert.doesNotMatch(label,/undefined|NaN|\{\w+\}/);
   return label;
 };
 const cfg=structuredClone(config);cfg.limits.cool.step=0.5;
 const state={power:true,mode:'cool',temperature:24,fan:'low',swing:'off'};
 const plan=[{action:'on',state},{action:'up',state:{...state,temperature:24.5}},{action:'down',state},
   {action:'fan',state:{...state,fan:'speed_5'}},{action:'fan',state:{...state,fan:'auto'}},
   ...['position_1','position_6','auto','off'].map(swing=>({action:'swing',state:{swing}})),
   {action:'off',state:{power:false}},
   ...[1,2].map(attempt=>({action:'extra',control:'light',attempt,state:{...state,temperature:attempt===1?24:24.5}})),
   ...['press','on','off'].map(signal=>({action:'mode_key',control:'turbo',signal,state:{...state,mode:'heat'}})),
   {action:'mode_key',control:'sleep',signal:'press',state:{...state,mode:'dry'}}];
 const step=i=>guideInstruction(plan,i,cfg,{modes,locale,h,glyph:icon});
 const steps=plan.map((_,i)=>step(i));
 assert.ok(steps.every(s=>s.title&&s.prepare&&s.press));
 assert.ok(steps[1].prepare.includes('24 °C')&&steps[1].title.includes(locale.number(24.5)));
 assert.ok(steps[2].prepare.includes(locale.number(24.5))&&steps[2].title.includes('24 °C'));
 assert.match(steps[3].prepare,/4/);assert.match(steps[3].press,/5/);
 assert.match(steps[4].press,/FAN/);assert.match(steps[5].press,/SWING.*1/);
 assert.match(steps[6].press,/SWING.*6/);assert.ok(steps[5].detail.includes(locale.t('Ventilador automático')));
 assert.notEqual(steps[7].press,steps[8].press);
 assert.ok(!steps[9].detail);assert.ok(steps[11].prepare.includes(locale.number(24.5)));
 for(const i of [10,11])assert.match(steps[i].press,/LIGHT OFF/);
 assert.ok(steps[12].title.includes(locale.t('Calor')));assert.notEqual(steps[13].press,steps[14].press);
 assert.ok(steps[14].press.includes(locale.t('Omitir paso')));assert.doesNotMatch(steps[15].detail,/°C/);
 cfg.toggle=true;assert.match(step(7).press,/SWING/);assert.match(step(8).press,/SWING/);
}
const combined=structuredClone(d);
combined.rows[0].cells[1].sendMode='settings';
combined.guide={enabled:true,config:{...config,modes:['cool','dry']},protocol:'gree64',label:'Gree 64',
  fields:[...fields,'swing'],capabilities:{cool:{low:16,high:30,step:1,fans:['low']}}};
combined.state={...state,power:true,mode:'cool',temperature:30,fan:'low'};
assert.equal(guideStatus(combined),'Gree 64');
assert.equal(limitTarget(combined,1),30);
combined.state.mode='heat';
assert.equal(guideStatus(combined),'');
combined.rows[0].cells[1].swingPositionCount=2;
assert.equal(guideActive(combined),false);
console.log('Guided learning plan, bounds, profile ownership, scope changes and capture intents passed.');
