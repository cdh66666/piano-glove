'use strict';
const $=id=>document.getElementById(id), fingers=['拇指','食指','中指','无名指','小指'];
// Original five-key exercises. Each number is a finger; 0 is a rest.
const music={a:[1,3,2,4,3,1,0,2,3,5,4,2,3,1],b:[3,4,5,3,2,0,2,1,4,3,5,4,2,3,1,0]};
const fields=s=>Object.fromEntries([...s.matchAll(/(\w+)=([^\s]+)/g)].map(m=>[m[1],m[2]]));
const delay=ms=>new Promise(r=>setTimeout(r,ms));
let draft={},snapshot=null,epoch=0,busy=false,moving=false,stopJob=null,stopped=true;
function say(text,bad=false){$('note').textContent=text;$('note').classList.toggle('bad',bad)}
function check(ok,msg){if(!ok)throw Error(msg)}
function live(token){check(epoch===token&&!document.hidden,'操作已取消')}
async function api(path,data,ms=2800,keepalive=false){
 const r=await fetch('/api/'+path,{method:data?'POST':'GET',headers:{'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined,cache:'no-store',keepalive,signal:AbortSignal.timeout(ms)});
 const j=await r.json();check(r.ok&&j.ok!==false,'USB 通信异常，请检查连接');return j
}
async function command(token,cmd,prefix,timeout=1300){
 live(token);
 check(/^(INFO|PROFILE AUTO|ARM CHECK|STATUS_ALL|RATE|RATE HOME [1-5]|CAL ORIGIN|CAL SAVE|CAL CAPTURE [0-4] \d+ \d+ \d+|SETDIR [0-4] (min|max)|RATE [1-5] [1-9]\d* 20 100 1)$/.test(cmd),'不支持此操作');
 const {lines=[]}=await api('send',{cmd,timeoutMs:timeout,quietMs:35},timeout+1200);
 live(token);
 const fail=lines.find(l=>/^(ERR |RATE_FAILED)/.test(l));
 if(fail){
  if(fail.includes('arrival_timeout'))throw Error('未在规定时间内到位，请检查连杆、限位和供电');
  if(fail.includes('outside'))throw Error('反馈超出允许范围，已停止，请检查机构');
  throw Error('主控拒绝或动作未完成 · '+fail.slice(0,95));
 }
 const last=lines.find(l=>l.startsWith('OK '+prefix+' '));
 check(last,'主控未确认 '+prefix);return [fields(last),lines]
}
function render(){
 paintEdit();const run=!Object.keys(draft).length&&!!snapshot?.usable&&$('ready').checked&&!busy&&!stopJob;
 $('connect').disabled=busy||!!stopJob;$('connect').textContent=snapshot?'刷新状态':'连接 COM9';
 $('center').disabled=busy||!snapshot?.center||!!stopJob;
 $('ready').disabled=busy||!!Object.keys(draft).length||!snapshot?.usable||!!stopJob;
 $('a').disabled=$('b').disabled=!run;
 $('cal').setAttribute('aria-disabled',String(busy||!!stopJob));
 for(const [i,b] of [...$('keys').children].entries()){
  b.disabled=!run;b.querySelector('small').textContent=snapshot?.rows[i]?.online==='1'?'ID '+(i+1)+' · '+snapshot.rows[i].pos:'ID '+(i+1)
 }
 $('state').textContent=snapshot?'COM9 · '+snapshot.online+'/5 在线 · '+(moving?'动作中':snapshot.usable?'行程已读':'待检查'):'台式 USB · 待读取'
}
async function read(token,connect=false){
 let st=await api('status');live(token);
 if(!st.connected&&connect){await api('connect',{port:'COM9',baud:115200},5500);live(token);st=await api('status')}
 check(st.connected&&st.port==='COM9','请连接台式机 COM9');
 let [i]=await command(token,'INFO','INFO');
 if(connect&&i.probed==='0'&&i.fw==='PIANO_GLOVE_2'&&['2.2.5-r35.0','2.2.5-r36.0'].includes(i.ver)&&['armed','enroll_active','auto_active','sweep'].every(k=>i[k]==='0')){
  await command(token,'PROFILE AUTO','PROFILE',2800);
  [i]=await command(token,'INFO','INFO')
 }
 check(i.fw==='PIANO_GLOVE_2'&&['2.2.5-r35.0','2.2.5-r36.0'].includes(i.ver)&&i.axes==='5'&&i.first_id==='1'&&i.profile==='STS'&&i.range==='4095'&&i.probed==='1','请检查五指 STS 主控、型号和供电');
 check(['armed','enroll_active','auto_active','sweep'].every(k=>i[k]==='0'),'设备忙或仍在使能，请先停止');
 const [h,lines]=await command(token,'STATUS_ALL','STATUS_ALL',2300);
 const rows=lines.filter(l=>l.startsWith('SLOT ')).map(fields).sort((a,b)=>+a.slot-+b.slot);
 check(h.armed==='0'&&rows.length===5&&rows.every((r,n)=>+r.slot===n&&+r.id===n+1),'五指 ID 或反馈未确认');
 const online=rows.filter(r=>r.online==='1'&&Number.isInteger(+r.pos)&&+r.pos>=0&&+r.pos<=4095).length;
 const center=online===5&&i.cal_origin==='1';
 const valid=online===5&&rows.every(r=>r.valid==='1'&&r.wrap==='0'&&['min','max'].includes(r.press)&&[r.min,r.standby,r.max].every(v=>/^\d+$/.test(v))&&+r.min<+r.max&&+r.max<=4095&&+r.min<=+r.standby&&+r.standby<=+r.max);
 const usable=valid&&i.calibrated==='1';
 return {rows,online,center,usable,valid,canHome:i.ver==='2.2.5-r36.0',signature:JSON.stringify([i.ver,i.origin_epoch,...rows.map(r=>[r.id,r.min,r.max,r.standby,r.press])])}
}
async function checkOff(token){
 const [head,lines]=await command(token,'ARM CHECK','ARM CHECK',2400);
 const rows=lines.filter(l=>l.startsWith('ARM_CHECK_SLOT ')).map(fields);
 check(head.armed==='0'&&rows.length===5&&rows.every((r,i)=>+r.slot===i&&+r.id===i+1&&r.torque==='0'&&r.ok==='1'),'未确认五指已卸力，请检查电源和反馈')
}
function release(){
 if(stopJob)return stopJob;
 stopJob=(async()=>{
 const s=await api('status');check(s.connected&&s.port==='COM9','COM9 已断开，无法确认卸力');
 const {lines}=await api('send',{cmd:'SAFE',timeoutMs:1400,quietMs:40},2600,true);
 check(lines.some(l=>/^OK SAFE .*armed=0/.test(l)),'卸力未确认')
 })().finally(()=>{stopJob=null;render()});
 return stopJob
}
async function halt(){
 const token=++epoch;$('ready').checked=false;snapshot=null;moving=false;$('modal').close();say('正在停止…');render();
 try{await release();await checkOff(token);say('五台已卸力。请重新读取状态。')}catch{say('未确认卸力，请断开舵机电源。',true)}
}
async function task(fn){
 if(busy||stopJob)return;
 const t=++epoch;busy=true;render();
 try{await fn(t)}catch(e){
  if(epoch!==t)return;
  const stop=moving;moving=false;snapshot=null;$('ready').checked=false;
  let msg=e.message;
  if(stop){try{await release();await checkOff(t);msg+=' · 已卸力'}catch{msg+=' · 未确认卸力，请切断舵机电源'}}
  if(epoch===t)say(msg,true)
 }finally{busy=false;moving=false;for(const b of $('keys').children)b.classList.remove('active');render()}
}
$('connect').onclick=()=>task(async t=>{
 $('ready').checked=false;say('读取中…');snapshot=await read(t,true);draft={};$('edit').open=!snapshot.usable||snapshot.rows.some(outside);
 say(snapshot.usable?(snapshot.canHome?'已读原校准。试按前先自动抬起，轻微偏离可回位。单独抬起见下方行程栏。':'当前 r35，偏离行程需先手动复位。已读原校准。'):snapshot.online<5?'请检查五指供电和连接。':snapshot.valid?'已有端点未整组保存，请核对下方读数，补录后保存。':'需重新记录行程。若跨零，请先设中位。',!snapshot.usable)
});
$('center').onclick=()=>{if(snapshot?.center&&!busy){$('ready').checked=false;render();$('modal').showModal()}};
$('cancel').onclick=()=>$('modal').close();
$('confirm').onclick=()=>{
 $('modal').close();task(async t=>{
  const prev=snapshot;check(prev?.center,'请重新读取');const now=await read(t);
  check(now.center&&now.signature===prev.signature,'状态变化，已取消');await checkOff(t);
  snapshot=null;draft={};render();say('正在重设中位，保持静止，不要断电。');
  const [ok]=await command(t,'CAL ORIGIN','CAL ORIGIN',12000);
  check(ok.target==='2048'&&ok.verified==='1'&&ok.motion==='0','中位未确认，请检查后重新校准');
  snapshot=await read(t);check(!snapshot.usable,'请复核校准状态');say('当前位置已记成 2048。请重新记录五指抬起和按下。')
 })
};
async function stroke(t,id,expected){
 live(t);const now=await read(t);check(now.usable&&now.signature===expected,'校准或连接改变，已停止');snapshot=now;
 const r=now.rows[id-1],start=+r.standby,end=+r[r.press],distance=Math.abs(end-start);
 check(distance>=4,'该指行程已保存，但主控一次往返指令至少需要 4 个计数');
 check(canStart(now,r),'偏离行程过大或主控未支持自动归位，请卸力后检查机构');
 check(Number.isFinite(+r.temperature)&&+r.temperature<65,'舵机温度异常，暂停使用');
 const speed=Math.ceil(Math.max(distance,Math.abs(start-Number(r.pos)))/.38+100);
 const b=$('keys').children[id-1];b.classList.add('active');moving=true;render();
 const [ack]=await command(t,'RATE '+id+' '+speed+' 20 100 1','RATE_START',2500);
 check(Number(ack.slots)===(1<<(id-1))&&ack.cycles==='1','动作确认不匹配');
 const began=performance.now();
 while(true){
  await delay(60);live(t);
  const [status]=await command(t,'RATE','RATE',1100);
  check(!now.canHome||status.mode==='RATE','返回了其他动作的状态，请检查连接');
  if(status.active==='0'){check(status.valid==='1'&&status.done==='1/1'&&status.lost==='0','未完成往返，请检查卡阻');break}
  check(status.active==='1'&&performance.now()-began<(now.canHome?10000:2700),'动作超时，请检查卡阻')
 }
 await checkOff(t);b.classList.remove('active');moving=false;render()
}

// Feedback may drift after torque release. Commands and stored endpoints never expand.
function canStart(st,r){
 if(!st.usable||r.wrap!=='0'||r.online!=='1')return false;
 const margin=st.canHome?Math.floor((+r.max- +r.min)*15/100):0;
 const p=Number(r.pos);
 return Number.isInteger(p)&&p>=0&&p<=4095&&p>=+r.min-margin&&p<=+r.max+margin
}
function home(n){
 if(!snapshot?.canHome||!snapshot.usable||Object.keys(draft).length||!$('ready').checked)return;
 const expected=snapshot.signature;
 return task(async t=>{
  const st=await read(t);const r=st.rows[n];
  check(st.signature===expected&&canStart(st,r),'反馈变化或超出允许回位区间，请检查机构');
  check(Number.isFinite(+r.temperature)&&+r.temperature<65,'舵机温度异常，暂停使用');
  await checkOff(t);live(t);moving=true;
  say(fingers[n]+'正在单独抬起，完成后卸力');render();
  const [ack]=await command(t,'RATE HOME '+(n+1),'RATE_HOME_START',2500);
  check(+ack.id===n+1,'归位确认不匹配');
  const began=performance.now();
  while(true){
   await delay(60);live(t);
   const [q]=await command(t,'RATE','RATE',1100);
   check(q.mode==='HOME'&&+q.id===n+1,'归位反馈不匹配');
   if(q.active==='0'){check(q.valid==='1'&&q.done==='1/1'&&q.lost==='0'&&/^\d+$/.test(q.pos)&&/^\d+$/.test(q.after),'归位未完成，请检查机构');break}
   check(q.active==='1'&&performance.now()-began<8000,'归位超时')
  }
  await checkOff(t);moving=false;
  await delay(520);live(t);
  const after=await read(t);
  check(after.signature===expected&&after.usable,'标定或连接发生变化，请重新读取');
  snapshot=after;
  say(fingers[n]+'已抬起并卸力，卸力后读数 '+after.rows[n].pos+'，抬起目标 '+r.standby+'。')
 })
}
function outside(r){return +r.pos<+r.min||+r.pos>+r.max}
function pair(r,n){
 const ok=r.valid==='1'&&r.wrap==='0'&&['min','max'].includes(r.press)&&+r.min<+r.max;
 return [draft[n]?.[0]??(ok?+r[r.press==='max'?'min':'max']:null),draft[n]?.[1]??(ok?+r[r.press]:null)]
}
function paintEdit(){
 const rows=snapshot?.rows||[];
 const list=$('fix');list.replaceChildren();
 let complete=rows.length===5&&snapshot.online===5;
 rows.forEach((r,n)=>{
  const el=document.createElement('div');el.className='finger';
  const label=document.createElement('small');label.textContent=fingers[n]+' · '+(r.pos??'离线');
  const [a,b]=pair(r,n),valid=[a,b].every(v=>Number.isInteger(v)&&v>=0&&v<=4095)&&a!==b;
  if(!valid||+r.pos<Math.min(a,b)||+r.pos>Math.max(a,b)){label.className='outside';label.textContent+=valid?(canStart(snapshot,r)?' 可回位':' 超出范围'):' 待录'}
  complete=complete&&valid;el.append(label);
  for(const [end,v] of [a,b].entries()){
   const button=document.createElement('button');button.disabled=busy||!!stopJob||snapshot.online!==5;
   button.textContent=(end?'记按下 ':'记抬起 ')+(v??'—');
   if(draft[n]?.[end]!=null)button.className='changed';
   button.onclick=()=>task(async t=>{
    $('ready').checked=false;const st=await read(t);check(st.online===5&&st.signature===snapshot.signature,'设备或端点已变化，请刷新');
    await checkOff(t);snapshot=st;(draft[n]??={})[end]=+st.rows[n].pos;
    say(fingers[n]+(end?'按下':'抬起')+'已记 '+draft[n][end]+'，未写入主控')
   });
   el.append(button)
  }
  if(snapshot.canHome){
   const lift=document.createElement('button');lift.textContent='抬起归位';lift.title='仅抬起'+fingers[n]+'，完成后卸力';
   lift.disabled=busy||!!stopJob||!$('ready').checked||!!Object.keys(draft).length||!canStart(snapshot,r);
   lift.onclick=()=>home(n);el.append(lift);el.classList.add('hasLift')
  }
  list.append(el)
 });
 $('commit').disabled=!complete||busy||!!stopJob;
}
$('commit').onclick=()=>{
 if(!snapshot||!confirm('请核对每指方向和位置。将写入黄色修改并确认整组行程。保持 USB 连接，未修改的手指保留原记录。'))return;
 task(async t=>{
  $('ready').checked=false;
  const now=await read(t);check(now.signature===snapshot.signature&&now.online===5,'反馈已变，请重新读取');
  const pairs=now.rows.map(pair);
  const bad=pairs.findIndex(([a,b],n)=>![a,b].every(v=>Number.isInteger(v)&&v>=0&&v<=4095)||a===b);
  check(bad<0,'端点重合或缺失，请重新记录');
  await checkOff(t);
  for(const [n,[a,b]] of pairs.entries()){
   if(!draft[n])continue;
   const dir=b>a?'max':'min';
   const [d]=await command(t,'SETDIR '+n+' '+dir,'SETDIR');
   check(+d.slot===n&&d.press===dir,'方向回读异常，请重新读取');
   const [v]=await command(t,'CAL CAPTURE '+n+' '+Math.min(a,b)+' '+a+' '+Math.max(a,b),'CAL CAPTURE');
   check(+v.slot===n,'端点写入未确认，请重新读取');
  }
  const verify=st=>st.valid&&st.rows.every((r,n)=>+r.min===Math.min(...pairs[n])&&+r.max===Math.max(...pairs[n])&&r.press===(pairs[n][1]>pairs[n][0]?'max':'min')&&+r.standby===(draft[n]?pairs[n][0]:+now.rows[n].standby));
  check(verify(await read(t)),'端点或方向回读不符，可能部分写入，请核对');
  const [saved]=await command(t,'CAL SAVE','CAL SAVE',3000);
  const final=await read(t);check(saved.calibrated==='1'&&final.usable&&verify(final),'未确认保存，请重新读取');
  snapshot=final;draft={};say('整组已保存并回读。请核对卸力后的反馈。')
 })
};
function play(seq,title){
 if(!snapshot?.usable||Object.keys(draft).length||!$('ready').checked)return;
 const expected=snapshot.signature;
 task(async t=>{
  await checkOff(t);
  for(const [n,id] of seq.entries()){
   live(t);const began=performance.now();
   say(title+' · '+(n+1)+' / '+seq.length+'　'+(id?fingers[id-1]:'休止'));
   if(id)await stroke(t,id,expected);
   if(seq.length>1)await delay(Math.max(0,1000-(performance.now()-began)))
  }
  live(t);say(title+' · 完成，已卸力')
 })
}
fingers.forEach((name,i)=>{const b=document.createElement('button');b.innerHTML=name+'<small></small>';b.onclick=()=>play([i+1],name);$('keys').append(b)});
$('a').onclick=()=>play(music.a,'窗前雨');$('b').onclick=()=>play(music.b,'晚风');$('ready').onchange=render;
$('stop').onclick=halt;$('cal').onclick=e=>{if(busy||stopJob)e.preventDefault()};
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('modal').open)halt()});
function interrupt(){if(busy&&!$('modal').open){epoch++;if(moving)fetch('/api/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({cmd:'SAFE',timeoutMs:1400,quietMs:40}),keepalive:true}).catch(()=>{});moving=false;snapshot=null;say('已中止，请确认卸力再重新连接。',true)}$('ready').checked=false;render()}
window.addEventListener('pagehide',interrupt);document.addEventListener('visibilitychange',()=>{if(document.hidden)interrupt()});render();
