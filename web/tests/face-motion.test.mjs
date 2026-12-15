import test from 'node:test';
import assert from 'node:assert/strict';
import {AuditionJaw,liveAudition,updateAudition} from '../src/audition-cursor.ts';
import {ARKIT_COUNT,ARKIT_INDEX} from '../src/face-frames.ts';
import {readHeadMotion} from '../src/face-motion.ts';
import {CURATED_MOTIONS,getPoolMotion,MOTION_POOL_LABELS,pickAnyPoolMotion,
  pickPoolMotion} from '../src/face-motion-pool.ts';
import {AliveEngine} from '../src/face-perception.ts';
import {ExpressionLayer} from '../src/face-rig.ts';

function rotZ(yaw){
  const c=Math.cos(yaw),s=Math.sin(yaw);
  return [[c,-s,0,0],[s,c,0,0],[0,0,1,0],[0,0,0,1]];
}

test('readHeadMotion parses Reachy JSON head rotation, clamps angles and rejects invalid data',()=>{
  const text=JSON.stringify({
    time:[0,0.5,1.0],
    set_target_data:[
      {head:rotZ(0)},
      {head:rotZ(0.9)},  // exceeds 0.43 rad clamp
      {head:rotZ(-0.2)},
    ],
  });
  const motion=readHeadMotion(text);
  assert.equal(motion.duration,1.0);
  assert.equal(motion.sample(0).yaw,0);
  const mid=motion.sample(0.5);
  assert.ok(mid.yaw>0.42&&mid.yaw<=0.4301,`clamped yaw at mid (${mid.yaw})`);
  assert.equal(Math.abs(motion.sample(1.0).yaw),0,'edge fade-out lands smoothly at zero');

  for(const bad of [
    'not json',
    JSON.stringify({time:[0],set_target_data:[{head:rotZ(0)}]}),
    JSON.stringify({time:[0,0.05],set_target_data:[{head:rotZ(0)},{head:rotZ(0)}]}),
    JSON.stringify({time:[0,1,0.5],set_target_data:[{head:rotZ(0)},{head:rotZ(0)},{head:rotZ(0)}]}),
    JSON.stringify({time:[0,1],set_target_data:[{head:[[2,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]},{head:rotZ(0)}]}),
  ]){
    assert.throws(()=>readHeadMotion(bad));
  }
});

test('AuditionJaw follows live audition volume, stops when paused/stale and cross-fades to A2F',()=>{
  const fill=amp=>({getFloatTimeDomainData(buf){buf.fill(amp);}});
  updateAudition('roomv2',{stream:'s1',state:'playing',held:false,playedMs:200,bufferMs:500},1000,fill(0.15));
  assert.ok(liveAudition('roomv2',1100));
  assert.equal(liveAudition('roomv2',1300),null,'stale progress (>250 ms) cannot drive jaw');
  assert.equal(liveAudition('roomv3',1100),null,'other room stays isolated');

  updateAudition('roomv2',{stream:'s1',state:'playing',held:true,playedMs:200,bufferMs:500},1100,fill(0.15));
  assert.equal(liveAudition('roomv2',1120),null,'held/paused audition cannot drive jaw');
  updateAudition('roomv2',null,1150);

  const jaw=new AuditionJaw();
  let v=0;
  for(let i=0;i<10;i++)v=jaw.sample('s1',fill(0.12),1000+i*16,0.016,null);
  assert.ok(v>0.25&&v<=0.56,`voiced RMS lifts jaw (${v.toFixed(3)})`);
  const handoffMid=jaw.sample('s1',fill(0.12),1000+10*16+40,0.04,0.1);
  assert.ok(handoffMid<v&&handoffMid>0.1,'mid-handoff blends smoothly toward A2F jaw');
  const handoffDone=jaw.sample('s1',fill(0.12),1000+10*16+90,0.05,0.1);
  assert.equal(handoffDone,0.1,'handoff completes within 80 ms');
});

test('gain slider scales live expressions immediately while demo yields to live speech/reflex',()=>{
  const base=new Float32Array(ARKIT_COUNT),low=new Float32Array(ARKIT_COUNT),high=new Float32Array(ARKIT_COUNT);
  const layer=new ExpressionLayer(0,()=>0.5);
  layer.previewGain(0);
  const headLow=layer.apply(base,0.3,false,low,0.5);
  const headHigh=layer.apply(base,0.32,false,high,2.0);
  assert.ok(high[ARKIT_INDEX.mouthSmileLeft]>low[ARKIT_INDEX.mouthSmileLeft]*2,'smile scales live with slider');
  assert.ok(Math.abs(headHigh.roll)>Math.abs(headLow.roll),'head tilt scales live with slider');

  layer.showExpressions(1.0);
  layer.apply(base,1.1,false,low,1.15);
  assert.equal(layer.previewKind,'showcase');
  // Live speech cancels preview immediately without queuing it back.
  layer.apply(base,1.2,true,low,1.15);
  assert.equal(layer.previewKind,null);
  assert.equal(layer.previewLabel,null);
});

test('curated Reachy motion pool covers all 8 scenes with smooth clamped non-repeating trajectories',()=>{
  assert.equal(CURATED_MOTIONS.length,24);
  for(const pool of Object.keys(MOTION_POOL_LABELS)){
    const items=CURATED_MOTIONS.filter(item=>item.pool===pool);
    assert.equal(items.length,3,`pool ${pool} has 3 distinct motions`);
    let prev=null;
    for(let i=0;i<8;i++){
      const picked=pickPoolMotion(pool,()=>0,prev);
      assert.ok(picked&&picked.id!==prev,`pool ${pool} never repeats ${prev}`);
      prev=picked.id;
    }
  }
  const any1=pickAnyPoolMotion(()=>0,null);
  const any2=pickAnyPoolMotion(()=>0,any1.id);
  assert.notEqual(any1.id,any2.id);
  assert.equal(getPoolMotion(any1.id)?.id,any1.id);

  for(const item of CURATED_MOTIONS){
    assert.ok(item.duration>=1.2&&item.duration<=4.0,`${item.id} snappy duration (${item.duration})`);
    const start=item.motion.sample(0),end=item.motion.sample(item.duration);
    assert.equal(Math.abs(start.yaw)+Math.abs(start.pitch)+Math.abs(start.roll),0,`${item.id} starts at 0`);
    assert.equal(Math.abs(end.yaw)+Math.abs(end.pitch)+Math.abs(end.roll),0,`${item.id} ends at 0`);
    let peak=0;
    for(let s=1;s<40;s++){
      const p=item.motion.sample(item.duration*s/40);
      assert.ok(Math.abs(p.yaw)<=0.405&&Math.abs(p.pitch)<=0.245&&Math.abs(p.roll)<=0.225,item.id);
      peak=Math.max(peak,Math.abs(p.yaw),Math.abs(p.pitch),Math.abs(p.roll));
    }
    assert.ok(peak>0.04,`${item.id} has visible head motion (peak=${peak.toFixed(3)})`);
  }
});

test('sensor reflexes draw different Reachy pool motions across repeats and yield immediately to speech',()=>{
  const alive=new AliveEngine(0,()=>0.3);
  const layer=new ExpressionLayer(0,()=>0.2,{idlePatrol:true});
  const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  const opts={speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true};

  // First touch_head draws one motion from the 'touch' pool.
  alive.simulate('touch_head',1.0);
  const d1=alive.step(1.05,opts);
  layer.apply(base,1.05,false,out,1.15,d1);
  const firstId=layer.activePoolId;
  assert.ok(firstId&&getPoolMotion(firstId)?.pool==='touch',`expected touch pool motion, got ${firstId}`);

  // Clicking touch_head again draws a DIFFERENT motion from the 'touch' pool (never stuck on one curve).
  alive.simulate('touch_head',1.8);
  const d2=alive.step(1.85,opts);
  layer.apply(base,1.85,false,out,1.15,d2);
  const secondId=layer.activePoolId;
  assert.ok(secondId&&getPoolMotion(secondId)?.pool==='touch');
  assert.notEqual(secondId,firstId,'consecutive touch triggers pick distinct Reachy motions');

  // Speech starts -> pool motion releases smoothly within 0.2 s without fighting speaking.
  const dSpeak=alive.step(1.9,{...opts,speaking:true});
  layer.apply(base,1.9,true,out,1.15,dSpeak);
  assert.equal(layer.activePoolId,null,'speech immediately begins releasing pool motion');
  for(let i=1;i<=15;i++){
    const t=1.9+i/60;
    layer.apply(base,t,true,out,1.15,alive.step(t,{...opts,speaking:true}));
  }
  assert.equal(layer.activePoolLabel,null);
});
