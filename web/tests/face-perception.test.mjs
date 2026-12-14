import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT} from '../src/face-frames.ts';
import {AliveEngine,parseRoomPerception,positionTextToAngles} from '../src/face-perception.ts';
import {ExpressionLayer} from '../src/face-rig.ts';

test('parseRoomPerception normalizes real visualllm, touch, radar, gas, face and gesture packets',()=>{
  const vis=parseRoomPerception('visualllm',{
    type:'visualllm',
    observations:{people:[{label:'小明',name:'小明',known:true,is_gaze_target:true,position:{text:'偏左'},action:'挥手'}]},
  });
  assert.equal(vis?.kind,'vision');
  assert.equal(vis?.label,'小明');
  assert.equal(vis?.wave,true);
  assert.ok(vis&&vis.yaw>0.2);

  const touch=parseRoomPerception('visualdata',{type:'touch',data:{level:2,name:'头顶'}});
  assert.deepEqual(touch,{kind:'touch',level:2,part:'头顶'});

  const radar=parseRoomPerception('visualdata',{type:'pressure',data:{sensor_type:'radar',level:3}});
  assert.deepEqual(radar,{kind:'radar',close:true});

  const gas=parseRoomPerception('visualdata',{type:'gas',data:{level:1}});
  assert.deepEqual(gas,{kind:'gas',level:1});

  const face=parseRoomPerception('visualdata',{type:'vision.perception',kind:'face',tracks:[{x:0.2,y:0.4,name:'Alice'}]});
  assert.equal(face?.kind,'vision');
  assert.ok(face&&face.yaw>0.15);

  const right=positionTextToAngles('画面偏右，偏下');
  assert.ok(right.yaw<-0.2&&right.pitch>0.05);
});

test('AliveEngine enforces reachy_alive priority: speaking/cloud > reflex > social_gaze > patrol > idle',()=>{
  let randIdx=0;
  const vals=[0.2,0.7,0.4,0.1];
  const alive=new AliveEngine(0,()=>vals[randIdx++%vals.length]);

  // Idle patrol by default when nobody is around.
  const d0=alive.step(1,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d0.layer,'patrol');

  // Seeing a person on the left triggers social_gaze toward their yaw and suppresses wandering.
  alive.observe({kind:'vision',people:1,label:'小明',known:true,yaw:0.28,pitch:-0.02},2);
  const d1=alive.step(2.1,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d1.layer,'social_gaze');
  assert.ok(d1.gazeTarget&&d1.gazeTarget.yaw>0.25);

  // Touching the head fires a higher-priority shy reflex with blush moodHint.
  alive.observe({kind:'touch',level:2,part:'头顶'},3);
  const d2=alive.step(3.02,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d2.layer,'reflex');
  assert.equal(d2.triggerClip,'shy');
  assert.equal(d2.moodHint,'shy');

  // Speaking outranks reflex & gaze immediately.
  const d3=alive.step(3.5,{speaking:true,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d3.layer,'speaking');

  // After face hold expires (>10 s) and nobody speaks, returns cleanly to patrol.
  const d4=alive.step(15,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d4.layer,'patrol');

  // Turning off patrol & perception yields clean idle.
  const d5=alive.step(16,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:false,perceptionEnabled:false});
  assert.equal(d5.layer,'idle');
});

test('ExpressionLayer smoothly tracks multi-stage neck transitions with eye-lead, single reflex fire and listening nod',()=>{
  const alive=new AliveEngine(0,()=>0.2);
  const layer=new ExpressionLayer(0,()=>0.5,{idlePatrol:true});
  const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  let head={pitch:0,yaw:0,roll:0},prev={pitch:0,yaw:0,roll:0},prevT=0,maxSpeed=0;
  const dt=1/60;
  const stepAt=(t,dir,speaking=false)=>{
    head=layer.apply(base,t,speaking,out,1,dir);
    const actualDt=Math.max(1e-3,t-prevT);
    const speed=Math.max(
      Math.abs(head.yaw-prev.yaw)/actualDt,
      Math.abs(head.pitch-prev.pitch)/actualDt,
      Math.abs(head.roll-prev.roll)/actualDt,
    );
    maxSpeed=Math.max(maxSpeed,speed);
    prev={...head};prevT=t;
    return head;
  };
  const run=(fromT,steps,speaking=false)=>{
    let peak={pitch:0,yaw:0,roll:0};
    for(let i=1;i<=steps;i++){
      const t=fromT+i*dt;
      const dir=alive.step(t,{speaking,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
      stepAt(t,dir,speaking);
      if(Math.abs(head.yaw)>Math.abs(peak.yaw))peak.yaw=head.yaw;
      if(Math.abs(head.pitch)>Math.abs(peak.pitch))peak.pitch=head.pitch;
      if(Math.abs(head.roll)>Math.abs(peak.roll))peak.roll=head.roll;
    }
    return peak;
  };

  // Stage 1: person_left -> smooth convergence to +yaw with eye-lead
  alive.simulate('person_left',0.1);
  run(0.1,90);
  assert.equal(layer.mode,'social_gaze');
  assert.ok(head.yaw>0.32,'neck clearly tracks left person');

  // Stage 2: person_right -> smooth cross-field swing to -yaw without velocity spike
  alive.simulate('person_right',1.7);
  run(1.7,110);
  assert.ok(head.yaw<-0.32,'neck smoothly swings to right person');

  // Stage 3: touch_head reflex fires clip exactly once and complements head pose (no yaw cancellation)
  alive.simulate('touch_head',3.6);
  const first=alive.step(3.61,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  const second=alive.step(3.626,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(first.triggerClip,'shy');
  assert.equal(second.triggerClip,null,'reflex clip fires once and only once');
  stepAt(3.61,first,false);
  const shyPeak=run(3.63,75);
  assert.ok(shyPeak.pitch>0.14&&Math.abs(shyPeak.yaw)>0.10,'shy reflex visibly tucks & turns without cancellation');

  // Stage 4: speaking takes over smoothly and returns near center
  run(5.0,90,true);
  assert.equal(layer.mode,'speaking');
  assert.ok(Math.abs(head.yaw)<0.08,'speaking smoothly recenters neck');

  // Stage 5: listening triggers real 'nod' clip after 1.8 s
  alive.simulate('clear',6.6);
  alive.observe({kind:'hearing',speaking:true},6.7);
  let sawNod=false;
  for(let i=1;i<=150;i++){
    const t=6.7+i*dt;
    const dir=alive.step(t,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
    if(dir.triggerClip==='nod')sawNod=true;
    stepAt(t,dir,false);
  }
  assert.equal(sawNod,true,'listening emits valid nod clip in CLIPS');
  assert.ok(maxSpeed<=2.75,`all transitions stay servo-safe (maxSpeed=${maxSpeed.toFixed(2)} rad/s)`);
});

test('rapid demo simulation buttons respond immediately without debounce drop and parse string touch levels',()=>{
  const parsed=parseRoomPerception('visualdata',{type:'touch',data:{level:'3',name:'脸颊'}});
  assert.deepEqual(parsed,{kind:'touch',level:3,part:'脸颊'});

  const alive=new AliveEngine(0,()=>0.5);
  alive.simulate('touch_head',1.0);
  const d1=alive.step(1.01,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d1.layer,'reflex');assert.equal(d1.triggerClip,'shy');

  // Clicking another simulation reflex only 0.4 s later must NOT be swallowed by hardware cooldown.
  alive.simulate('wave',1.4);
  const d2=alive.step(1.41,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d2.layer,'reflex');assert.equal(d2.triggerClip,'smile');

  alive.simulate('gas',1.8);
  const d3=alive.step(1.81,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d3.layer,'reflex');assert.equal(d3.triggerClip,'sniff');
});
