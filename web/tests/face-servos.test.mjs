import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX} from '../src/face-frames.ts';
import {formatServoValue,NECK_LIMITS,sampleVirtualServos,SERVO_CHANNELS,SERVO_COUNT,ServoHistory} from '../src/face-servos.ts';

test('virtual servos map 3-DOF neck limits, eye/brow channels and sealed jaw cleanly',()=>{
  const w=new Float32Array(ARKIT_COUNT);
  w[ARKIT_INDEX.jawOpen]=0.5;
  w[ARKIT_INDEX.mouthClose]=0.5;  // sealed b/p/m -> jaw channel must stay 0
  w[ARKIT_INDEX.mouthSmileLeft]=0.8;
  w[ARKIT_INDEX.mouthSmileRight]=0.8;
  w[ARKIT_INDEX.eyeBlinkLeft]=1;
  w[ARKIT_INDEX.browDownLeft]=0.6;
  w[ARKIT_INDEX.browOuterUpRight]=0.7;
  const out=sampleVirtualServos(w,{pitch:-NECK_LIMITS.pitch,yaw:NECK_LIMITS.yaw*2,roll:0});
  assert.equal(out.length,SERVO_COUNT);
  assert.equal(out[0],1);          // clamped yaw
  assert.equal(out[1],-1);         // pitch at -limit
  assert.equal(out[5],0);          // left eyelid closed
  assert.ok(out[6]>0.7);           // right eyelid relaxed open
  assert.ok(out[7]<-0.5);          // left brow down
  assert.ok(out[8]>0.6);           // right brow up
  assert.equal(out[9],0);          // sealed jaw = 0
  assert.ok(out[10]>0.75);         // positive smile
  assert.match(formatServoValue(0,1),/^\+31\.\d°$/);
  assert.equal(formatServoValue(9,0.5),'50%');
});

test('30 Hz servo history enforces minimum sample interval and wraps cleanly',()=>{
  const history=new ServoHistory(16);
  const sample=new Float32Array(SERVO_COUNT);
  assert.equal(history.record(sample,100),true);
  assert.equal(history.record(sample,110),false);  // < 33 ms ignored
  for(let i=1;i<=25;i++){
    sample[0]=i/25;
    assert.equal(history.record(sample,100+i*40),true);
  }
  assert.equal(history.length,16);
  assert.ok(Math.abs(history.at(15,0)-1)<1e-6);
  assert.ok(history.at(0,0)<history.at(15,0));
  const last=history.latest();
  assert.equal(last[0],1);
  assert.equal(SERVO_CHANNELS.length,SERVO_COUNT);
});
