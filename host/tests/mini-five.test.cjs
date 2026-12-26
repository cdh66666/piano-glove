const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function rig(version='2.2.5-r35.0') {
  let homeId;
  const calls = [], el = {};
  const rows = Array.from({length:5},(_,i)=>({
    slot:i,id:i+1,online:1,valid:1,wrap:0,min:1800,max:2200,
    standby:1800,pos:2000,press:'max',temperature:29
  }));
  function node() {
    return {children:[], checked:false, classList:{add(){},remove(){},toggle(){}},
      setAttribute(){}, querySelector(){return {};}, append(x){this.children.push(x);},
      replaceChildren(){this.children=[];},showModal(){this.open=true;},close(){this.open=false;}};
  }
  const doc={getElementById:id=>el[id]??=node(),createElement:node,addEventListener(){}};
  const props=r=>Object.entries(r).map(([key,v])=>key+'='+v).join(' ');
  async function mock(url,options){
    if(url==='/api/status')return {ok:true,json:()=>({port:'COM9',connected:true})};
    assert.equal(url,'/api/send');
    const {cmd}=JSON.parse(options.body);calls.push(cmd);
    const [,n,dir]=cmd.split(' ');let lines;
    if(cmd==='INFO')lines=['OK INFO fw=PIANO_GLOVE_2 ver='+version+' axes=5 first_id=1 profile=STS range=4095 probed=1 armed=0 auto_active=0 enroll_active=0 sweep=0 cal_origin=1 origin_epoch=0 calibrated=1'];
    else if(cmd==='STATUS_ALL')lines=[...rows.map(r=>'SLOT '+props(r)),'OK STATUS_ALL armed=0'];
    else if(cmd==='ARM CHECK')lines=[...rows.map(r=>'ARM_CHECK_SLOT slot='+r.slot+' id='+r.id+' torque=0 ok=1'),'OK ARM CHECK armed=0'];
    else if(cmd.startsWith('SETDIR ')){rows[n].press=dir;lines=['OK SETDIR slot='+n+' press='+dir];}
    else if(cmd.startsWith('CAL CAPTURE ')){
      const [i,min,standby,max]=cmd.split(' ').slice(2).map(Number);
      Object.assign(rows[i],{min,standby,max});lines=['OK CAL CAPTURE slot='+i];
    }else if(cmd==='CAL SAVE')lines=['OK CAL SAVE calibrated=1'];
    else if(cmd==='SAFE')lines=['OK SAFE armed=0'];
    else if(cmd.startsWith('RATE HOME ')){
      homeId=+dir;
      rows[homeId-1].pos=1797;
      lines=['OK RATE_HOME_START id='+homeId];
    }else if(cmd==='RATE')lines=['OK RATE active=0 valid=1 done=1/1 lost=0 '+(homeId?'mode=HOME id='+homeId+' pos=1800 after=1797':'mode=RATE id=0')];
    else if(cmd.startsWith('RATE '))lines=['OK RATE_START slots='+(1<<(Number(n)-1))+' cycles=1'];
    else throw Error('Unexpected command '+cmd);
    return {ok:true,json:()=>({ok:true,lines})};
  }
  const ctx=vm.createContext({document:doc,window:{addEventListener(){}},fetch:mock,
    confirm:()=>true,setTimeout,AbortSignal,performance});
  vm.runInContext(fs.readFileSync(path.join(__dirname,'..','mini-five.js'),'utf8'),ctx);
  async function click(button) {
    assert.ok(!button.disabled);
    await button.onclick();
    for(let i=0;i<100 && vm.runInContext('busy||!!stopJob',ctx);i++)
      await new Promise(resolve=>setTimeout(resolve,5));
    assert.ok(!vm.runInContext('busy||!!stopJob',ctx));
  }
  return {calls,el,rows,click};
}

test('five cuffs read passively, save mixed directions only on confirmation, preserve other fingers',async()=>{
  const {calls,el,rows,click}=rig();
  assert.deepEqual(calls,[]);
  await click(el.connect);assert.equal(el.keys.children.length,5);
  assert.ok(el.keys.children.every(k=>k.disabled));
  const unchanged=JSON.stringify(rows.slice(2));
  for(const [n,a,b] of [[0,2431,1900],[1,1720,2320]]){
    rows[n].pos=a;await click(el.fix.children[n].children[1]);
    rows[n].pos=b;await click(el.fix.children[n].children[2]);
  }
  assert.ok(calls.every(x=>['STATUS_ALL','INFO','ARM CHECK'].includes(x)));
  await click(el.commit);
  assert.match(el.note.textContent,/已保存并回读/);
  assert.deepEqual(calls.filter(c=>/^(SETDIR|CAL )/.test(c)),[
    'SETDIR 0 min','CAL CAPTURE 0 1900 2431 2431',
    'SETDIR 1 max','CAL CAPTURE 1 1720 1720 2320','CAL SAVE']);
  assert.equal(JSON.stringify(rows.slice(2)),unchanged);
  assert.equal(el.ready.checked,false);
});

test('one command per selected finger, cancel center and stop disarm the controls',async()=>{
  const {calls,el,click}=rig();await click(el.connect);
  await click(el.center);await click(el.cancel);
  assert.ok(!calls.includes('CAL ORIGIN'));
  el.ready.checked=true;el.ready.onchange();
  for(const button of el.keys.children)await click(button);
  assert.deepEqual(calls.filter(k=>k.startsWith('RATE ')).map(k=>Number(k.split(' ')[1])),[1,2,3,4,5]);
  await click(el.stop);assert.deepEqual(calls.slice(-2),['SAFE','ARM CHECK']);
  assert.ok(!el.ready.checked&&el.keys.children.every(k=>k.disabled));
});

test('an offline finger prevents saving or playing',async()=>{
  const {calls,el,rows,click}=rig();rows[3].online=0;await click(el.connect);
  assert.ok(el.ready.disabled&&el.commit.disabled&&el.keys.children.every(k=>k.disabled));
  assert.deepEqual(calls,['INFO','STATUS_ALL']);
});

test('r36 recovers only on request from small passive overshoot and never chases rebound',async()=>{
  const {calls,el,rows,click}=rig('2.2.5-r36.0');
  rows[1].pos=2210;
  await click(el.connect); assert.ok(!calls.some(c=>c.startsWith('RATE')));
  assert.ok(el.fix.children[1].children[3].disabled);
  el.ready.checked=true;el.ready.onchange();
  await click(el.fix.children[1].children[3]);
  assert.match(el.note.textContent,/1797/);
  assert.deepEqual(calls.filter(c=>c.startsWith('RATE ')),['RATE HOME 2']);
  assert.ok(!calls.some(c=>/^(SETDIR|CAL )/.test(c)));
});

test('r36 tolerates passive overshoot but refuses gross overtravel and wrapped calibration',async()=>{
  const {calls,el,rows,click}=rig('2.2.5-r36.0');
  rows[0].pos=1798; rows[1].pos=2300;
  await click(el.connect); el.ready.checked=true;el.ready.onchange();
  assert.equal(el.fix.children[1].children[3].disabled,true);
  await click(el.keys.children[0]);
  assert.equal(calls.filter(c=>c.startsWith('RATE 1 ')).length,1);
  await click(el.keys.children[1]);
  assert.equal(calls.filter(c=>c.startsWith('RATE 2 ')).length,0);
  rows[1].wrap=1;await click(el.connect);assert.ok(el.ready.disabled);
});
