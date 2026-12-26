const test=require('node:test'),assert=require('node:assert/strict'),{idleFeedbackReader}=require('../delivery-demo.js');
test('new firmware feedback state suffix does not become extra position values',async()=>{const f=fixture();f.hooks.send=async()=>['OK POSALL 100 200 300 400 500 armed=0 bench_active=0'];assert.equal(await idleFeedbackReader(f.hooks).tick(),true);assert.deepEqual(f.out[0].rows.map(r=>r.pos),[100,200,300,400,500]);});
function fixture(){let identity='COM3:1',allowed=true,out=[],cmds=[],lost=[];const hooks={getState:()=>({connected:true,mode:'bridge',identity}),getRange:()=>1023,allowed:()=>allowed,send:async cmd=>{cmds.push(cmd);return ['OK POSALL 100 200 300 400 500'];},onFeedback:(rows,hardware)=>out.push({rows,hardware}),onUnavailable:e=>lost.push(e.message)};return{hooks,out,cmds,lost,setIdentity:v=>identity=v,setAllowed:v=>allowed=v};}
test('idle reader asks only five-axis POSALL with minimal quiet and valid live values',async()=>{const f=fixture(),r=idleFeedbackReader(f.hooks);for(let i=0;i<10;i++)assert(await r.tick());assert.deepEqual(f.cmds,Array(10).fill('POSALL'));assert.equal(f.out.length,10);assert.equal(f.out[0].hardware.range,1023);assert.equal(f.out[0].rows[4].pos,500);});
test('busy poll never overlaps and stale identity does not update cards',async()=>{const f=fixture();let finish;f.hooks.send=()=>new Promise(resolve=>finish=resolve);const r=idleFeedbackReader(f.hooks),first=r.tick();assert.equal(await r.tick(),false);f.setIdentity('COM3:2');finish(['OK POSALL 100 200 300 400 500']);assert.equal(await first,false);assert.equal(f.out.length,0);});
test('motion or maintenance skips idle polling; broken feedback requests re-identification',async()=>{const f=fixture(),r=idleFeedbackReader(f.hooks);f.setAllowed(false);assert.equal(await r.tick(),false);assert.equal(f.cmds.length,0);f.setAllowed(true);f.hooks.send=async()=>['OK POSALL 100 200 -1 400 500'];assert.equal(await r.tick(),false);assert.equal(f.out.length,0);assert.equal(f.lost.length,0,'一次读坏不算掉线');await r.tick();await r.tick();assert.equal(f.lost.length,1,'连续 3 次读坏才算掉线');});

test('five-axis reader rejects both obsolete six-position and truncated packets',async()=>{
 for(const payload of ['1 2 3 4 5 6','1 2 3 4','1 2 3 4 5 armed=0 6']){
  const f=fixture();f.hooks.send=async()=>['OK POSALL '+payload+' armed=0 bench_active=0'];
  assert.equal(await idleFeedbackReader(f.hooks).tick(),false);assert.equal(f.out.length,0);
 }
});
