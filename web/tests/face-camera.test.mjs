import test from 'node:test';
import assert from 'node:assert/strict';
import {FaceCamera} from '../src/face-camera.ts';

const ANNA_FRAMING={
  closeupHalf:1.97,closeupY:19.49,
  halfHalf:6.20,halfY:16.35,
  fullHalf:11.93,fullY:11.05,
  minHalf:0.82,maxHalf:16.1,
  centerX:0,centerZ:0,hasBody:true,
};

const HEAD_ONLY={
  closeupHalf:0.54,closeupY:0.1,
  halfHalf:0.54,halfY:0.1,
  fullHalf:0.54,fullY:0.1,
  minHalf:0.22,maxHalf:1.15,
  centerX:0,centerZ:0,hasBody:false,
};

test('full-body avatar switches smoothly between closeup, half and full presets',()=>{
  const cam=new FaceCamera(ANNA_FRAMING,'closeup');
  assert.equal(cam.preset,'closeup');
  assert.equal(cam.current.targetY,ANNA_FRAMING.closeupY);

  cam.setPreset('half');
  assert.equal(cam.preset,'half');
  assert.equal(cam.target.halfHeight,ANNA_FRAMING.halfHalf);
  assert.equal(cam.target.targetY,ANNA_FRAMING.halfY);
  // Smoothly approaches target over frames without snapping on frame 1.
  assert.equal(cam.step(0.016),true);
  assert.ok(cam.current.halfHeight>ANNA_FRAMING.closeupHalf&&cam.current.halfHeight<ANNA_FRAMING.halfHalf);
  for(let i=0;i<60;i++)cam.step(0.03);
  assert.ok(Math.abs(cam.current.halfHeight-ANNA_FRAMING.halfHalf)<0.01);
  assert.ok(Math.abs(cam.current.targetY-ANNA_FRAMING.halfY)<0.01);

  cam.setPreset('full');
  cam.step(0.016,true); // reduced motion snaps cleanly
  assert.equal(cam.current.halfHeight,ANNA_FRAMING.fullHalf);
  assert.equal(cam.current.targetY,ANNA_FRAMING.fullY);
});

test('seamless wheel zoom tracks body vertical center and clamps bounds',()=>{
  const cam=new FaceCamera(ANNA_FRAMING,'closeup');
  // Zoom out smoothly toward full body: targetY slides down from head toward full body center.
  for(let i=0;i<15;i++)cam.zoomBy(120);
  assert.equal(cam.preset,'full');
  assert.ok(cam.target.halfHeight<=ANNA_FRAMING.maxHalf);
  assert.ok(cam.target.targetY<ANNA_FRAMING.halfY);

  // Zoom all the way in: returns to closeup and clamps at minHalf.
  for(let i=0;i<30;i++)cam.zoomBy(-180);
  assert.equal(cam.preset,'closeup');
  assert.equal(cam.target.halfHeight,ANNA_FRAMING.minHalf);
  assert.equal(cam.target.targetY,ANNA_FRAMING.closeupY);
});

test('orbit, pan and reset clamp safely and respect manual pan until preset reset',()=>{
  const cam=new FaceCamera(ANNA_FRAMING,'half');
  cam.orbitBy(500,-400);
  assert.ok(Math.abs(cam.target.yaw)<=Math.PI);
  assert.ok(Math.abs(cam.target.pitch)<=0.65);

  cam.panBy(60,-80,360);
  const pannedY=cam.target.targetY;
  cam.zoomBy(80); // manual pan stays intact during wheel zoom
  assert.equal(cam.target.targetY,pannedY);

  cam.setPreset('half');
  assert.equal(cam.target.yaw,0);
  assert.equal(cam.target.pitch,0);
  assert.equal(cam.target.targetX,0);
  assert.equal(cam.target.targetY,ANNA_FRAMING.halfY);
});

test('head-only white model stays in closeup preset while still allowing wheel zoom and orbit',()=>{
  const cam=new FaceCamera(HEAD_ONLY,'full');
  assert.equal(cam.preset,'closeup');
  cam.zoomBy(-200);
  assert.ok(cam.target.halfHeight<HEAD_ONLY.closeupHalf);
  assert.equal(cam.preset,'closeup');
  const eye=cam.eye(24,1);
  assert.ok(Number.isFinite(eye.z)&&eye.distance>0);
});

test('macro framing and optical stageShift damp smoothly and clamp safely',()=>{
  const cam=new FaceCamera(ANNA_FRAMING,'closeup');
  cam.setMacro();
  assert.ok(cam.target.halfHeight<ANNA_FRAMING.closeupHalf);
  cam.setStageShift(0.115);
  assert.equal(cam.step(0.016),true);
  assert.ok(cam.stageShift>0&&cam.stageShift<0.115);
  for(let i=0;i<60;i++)cam.step(0.03);
  assert.ok(Math.abs(cam.stageShift-0.115)<0.005);
  cam.setStageShift(0.9,true);
  assert.equal(cam.stageShift,0.25);
});
