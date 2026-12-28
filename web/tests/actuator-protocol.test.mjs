import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX} from '../src/face-frames.ts';
import {
  GROUP_ORDER,
  SimulatedActuatorDevice,
  buildActuatorQuery,
  buildTelemetryLease,
  decodeActuatorManifest,
  decodeActuatorState,
  decodeHeadPoseTarget,
  headPoseToProtocolDeg,
  protocolDegToHeadPose,
  servoLimitRatio,
} from '../src/actuator-protocol.ts';
import {
  DualTrackHistory,
  NECK_LIMITS,
  SERVO_COUNT,
  sampleActualJointsToChannels,
  sampleVirtualServos,
} from '../src/face-servos.ts';
import {aggregateSiteAnchors,filterSiteAnchors,layoutSurfaceCallouts} from '../src/servo-anchors.ts';
import {faceStudioUrl,servoMonitorUrl} from '../src/servo-bridge.ts';

test('head pose sign conversion aligns 3D internal radians with first-person protocol degrees',()=>{
  // Internal HeadPose: pitch+ = down, yaw+ = her left, roll+ = tilt to her left shoulder
  // Protocol: yaw_deg+ = her left, pitch_deg+ = look UP, roll_deg+ = tilt to her right shoulder
  const proto=headPoseToProtocolDeg({yaw:Math.PI/18,pitch:-Math.PI/12,roll:-Math.PI/18});
  assert.ok(Math.abs(proto.yawDeg-10)<1e-6);
  assert.ok(Math.abs(proto.pitchDeg-15)<1e-6);
  assert.ok(Math.abs(proto.rollDeg-10)<1e-6);

  const back=protocolDegToHeadPose(proto);
  assert.ok(Math.abs(back.yaw-Math.PI/18)<1e-6);
  assert.ok(Math.abs(back.pitch+Math.PI/12)<1e-6);
  assert.ok(Math.abs(back.roll+Math.PI/18)<1e-6);
  assert.equal(GROUP_ORDER[0],'neck');
});

test('protocol decoders parse manifest, state, head.pose.target and reject mismatched robot_id',()=>{
  const manifest=decodeActuatorManifest({
    type:'robot.actuators.manifest',
    data:{
      schema_version:1,
      robot_id:'annie-b',
      robot_model:'head-v1',
      firmware_rev:'1.0.0',
      feedback_mode:'sensor_measured',
      accepted_streams:['face_frames.arkit52','head.pose.target'],
      joints:[{id:'neck_yaw',label:'颈左右',group:'neck',site:'neck_yaw',unit:'deg',min:-45,max:45,neutral:0}],
      servos:[{key:'neck_yaw_m',label:'颈水平',group:'neck',site:'neck_yaw',unit:'deg',neutral:90,min:45,max:135,linkage_group:'neck_a'}],
    },
  },'annie-b',1000);
  assert.ok(manifest);
  assert.equal(manifest.feedbackMode,'sensor_measured');
  assert.equal(manifest.servos[0].linkage_group,'neck_a');
  assert.equal(decodeActuatorManifest({type:'robot.actuators.manifest',data:{robot_id:'annie-a',servos:[{key:'x'}]}},'annie-b'),null);

  const state=decodeActuatorState({
    type:'robot.actuators.state',
    ts:2000,
    data:{
      robot_id:'annie-b',
      seq:9,
      feedback_mode:'commanded_shadow',
      active_owner:{neck:'head.pose.target',mouth:'face_frames'},
      joints:{neck_yaw:12.5,neck_pitch:4.0,jaw_open:0.5},
      servo_angles:[102.5],
      clamped:['neck_yaw_m'],
    },
  },'annie-b',2001);
  assert.ok(state);
  assert.equal(state.seq,9);
  assert.equal(state.joints.neck_yaw,12.5);
  assert.deepEqual(state.clamped,['neck_yaw_m']);

  const target=decodeHeadPoseTarget({
    type:'head.pose.target',
    data:{robot_id:'annie-b',mode:'speaking',head:{yaw_deg:15,pitch_deg:-5,roll_deg:3},gaze:{x:0.2,y:-0.1,mode:'override'},blend_ms:180,ttl_ms:1200},
  },'annie-b',3000);
  assert.ok(target);
  assert.equal(target.yawDeg,15);
  assert.equal(target.pitchDeg,-5);
  assert.equal(target.gazeMode,'override');

  const query=buildActuatorQuery('annie-b',4000);
  assert.equal(query.type,'robot.actuators.query');
  const lease=buildTelemetryLease('annie-b',20,true,60,4000);
  assert.equal(lease.data.hz,20);
  assert.equal(servoMonitorUrl('annie-b','roomv3'),'/?view=servo-monitor&robot=annie-b&room=roomv3');
  assert.equal(faceStudioUrl('annie-b','roomv3','Sora05.glb'),'/?view=face-studio&robot=annie-b&room=roomv3&model=Sora05.glb');
});

test('simulated actuator device enforces soft limits, reports clamps and keeps neck servos first',()=>{
  const sim=new SimulatedActuatorDevice('annie-b',1000);
  assert.equal(sim.manifest.servos[0].group,'neck');
  const w=new Float32Array(ARKIT_COUNT);
  // At rest, unidirectional jaw_l/jaw_r sitting at neutral=90 must NOT trigger false clamp warnings
  const restState=sim.step(w,{yaw:0,pitch:0,roll:0},0.1,{speaking:false,mode:'idle'},1100);
  assert.deepEqual(restState.clamped,[]);
  w[ARKIT_INDEX.jawOpen]=1;
  // Extreme yaw beyond neck_yaw_m soft limit (45 deg) should trigger clamp
  let st=sim.step(w,{yaw:1.4,pitch:0,roll:0},0.5,{speaking:true,mode:'speaking'},1500);
  for(let i=0;i<10;i++)st=sim.step(w,{yaw:1.4,pitch:0,roll:0},0.1,{speaking:true,mode:'speaking'},1600+i*100);
  assert.ok(st.clamped.includes('neck_yaw_m'));
  assert.ok(st.servoAngles[0]<=135);
  const ratio=servoLimitRatio(sim.manifest.servos[0],st.servoAngles[0]);
  assert.equal(ratio.clamped,true);
});

test('3D skin-surface anchor aggregation and anti-collision layout keep neck first and prevent label overlap',()=>{
  const sim=new SimulatedActuatorDevice('annie-a',1000);
  const w=new Float32Array(ARKIT_COUNT);
  const st=sim.step(w,{yaw:0.2,pitch:-0.1,roll:0},0.1,{speaking:false,mode:'patrol'},1100);
  const all=aggregateSiteAnchors(sim.manifest,st);
  assert.equal(all[0].group,'neck');
  const neckOnly=filterSiteAnchors(all,'neck');
  assert.equal(neckOnly.length,3);
  assert.equal(filterSiteAnchors(all,'none').length,0);

  // Project all sites into tightly bunched y positions to test anti-collision spread
  const projected=Object.fromEntries(all.map(item=>[item.site,{x:220,y:200,visible:true,depth:0.2}]));
  const layouts=layoutSurfaceCallouts(all,projected,500,600);
  assert.equal(layouts.length,all.length);
  const leftYs=layouts.filter(l=>l.align==='left').map(l=>l.cardY).sort((a,b)=>a-b);
  for(let i=1;i<leftYs.length;i++){
    assert.ok(leftYs[i]-leftYs[i-1]>=18,`left rail labels overlapped: ${leftYs[i-1]} vs ${leftYs[i]}`);
  }
  const bottomXs=layouts.filter(l=>l.align==='center').map(l=>l.cardX).sort((a,b)=>a-b);
  assert.equal(bottomXs.length,3);
  assert.ok(bottomXs[1]-bottomXs[0]>60);
});

test('dual track history records target and embedded feedback curves with aligned neck polarity',()=>{
  const history=new DualTrackHistory(SERVO_COUNT,32);
  const w=new Float32Array(ARKIT_COUNT);
  w[ARKIT_INDEX.jawOpen]=0.6;
  const target=sampleVirtualServos(w,{yaw:NECK_LIMITS.yaw*0.5,pitch:-NECK_LIMITS.pitch*0.5,roll:0});
  const protoPitchDeg=NECK_LIMITS.pitch*0.5*(180/Math.PI);  // looking up
  const actual=sampleActualJointsToChannels({neck_yaw:NECK_LIMITS.yaw*0.5*(180/Math.PI),neck_pitch:protoPitchDeg,jaw_open:0.55});
  assert.ok(Math.abs(target[1]-actual[1])<1e-5,'target and actual pitch channel polarity must match');
  assert.equal(history.record(target,actual,100),true);
  assert.equal(history.record(target,actual,110),false);
  assert.equal(history.length,1);
  assert.ok(Math.abs(history.actualAt(0,9)-0.55)<1e-5);
});
