import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX} from '../src/face-frames.ts';
import {GNM_SAMPLE_CLIP,openxr68ToArkit52} from '../src/face-gnm-clip.ts';
import {ExpressionLayer} from '../src/face-rig.ts';

test('openxr68ToArkit52 converts eye-look orientation and strips OpenXR resting lip press',()=>{
  const out=openxr68ToArkit52({
    eyes_look_left_l:0.6,
    eyes_look_left_r:0.6,
    brow_lowerer_l:0.4,
    lip_pressor_l:0.55,
    lip_pressor_r:0.70,
    lip_corner_puller_l:0.35,
    dimpler_l:0.9,
    jaw_drop:0.45,
    tongue_out:0.8,
  });
  assert.ok(Math.abs(out[ARKIT_INDEX.eyeLookOutLeft]-0.6)<1e-6);
  assert.ok(Math.abs(out[ARKIT_INDEX.eyeLookInRight]-0.6)<1e-6);
  assert.equal(out[ARKIT_INDEX.eyeLookInLeft],0);
  assert.equal(out[ARKIT_INDEX.mouthPressLeft],0);
  assert.ok(out[ARKIT_INDEX.mouthPressRight]<0.12);
  assert.ok(out[ARKIT_INDEX.mouthSmileLeft]>0.5);
  assert.ok(Math.abs(out[ARKIT_INDEX.jawOpen]-0.45)<1e-6);
  assert.ok(Math.abs(out[ARKIT_INDEX.tongueOut]-0.8)<1e-6);
});

test('GNM_SAMPLE_CLIP reproduces key phases with smooth boundary fades',()=>{
  assert.equal(GNM_SAMPLE_CLIP.frames,100);
  assert.equal(GNM_SAMPLE_CLIP.fps,10);
  assert.equal(GNM_SAMPLE_CLIP.duration,10);
  const w=new Float32Array(ARKIT_COUNT);

  const start=GNM_SAMPLE_CLIP.sample(0,w);
  assert.deepEqual(start,{yaw:0,pitch:0,roll:0});
  assert.ok(w.every(v=>v===0));

  // ~2.0s: surprised brow lift & wide eyes
  GNM_SAMPLE_CLIP.sample(2.0,w);
  assert.ok(w[ARKIT_INDEX.browOuterUpLeft]>0.75);
  assert.ok(w[ARKIT_INDEX.eyeWideLeft]>0.85);

  // ~4.0s: open mouth, tongue out, head turned right with eyes looking back left
  const tongueHead=GNM_SAMPLE_CLIP.sample(4.0,w);
  assert.ok(w[ARKIT_INDEX.jawOpen]>0.45);
  assert.ok(w[ARKIT_INDEX.tongueOut]>0.7);
  assert.ok(tongueHead.yaw<-0.1);

  // ~6.0s: warm smile with lifted cheeks
  const smileHead=GNM_SAMPLE_CLIP.sample(6.0,w);
  assert.ok(w[ARKIT_INDEX.mouthSmileLeft]>0.55);
  assert.ok(w[ARKIT_INDEX.cheekSquintLeft]>0.25);
  assert.ok(smileHead.roll<-0.05);

  // Past end returns neutral cleanly
  const end=GNM_SAMPLE_CLIP.sample(10.0,w);
  assert.deepEqual(end,{yaw:0,pitch:0,roll:0});
  assert.ok(w.every(v=>v===0));
});

test('ExpressionLayer plays GNM performance clip cleanly and yields to speech or manual actions',()=>{
  const layer=new ExpressionLayer(0,()=>0.5,{idlePatrol:true,demeanor:'restrained'});
  const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  layer.showPerformance(1,GNM_SAMPLE_CLIP);
  assert.equal(layer.previewKind,'performance');
  assert.equal(layer.previewLabel,GNM_SAMPLE_CLIP.label);

  // Advance to t=4.2s into the clip (now=5.2s)
  let head={pitch:0,yaw:0,roll:0};
  for(let t=1.05;t<=5.2;t+=1/60){
    head=layer.apply(base,t,false,out,1.0);
  }
  assert.equal(layer.previewKind,'performance');
  assert.ok(out[ARKIT_INDEX.jawOpen]>0.45,'jawOpen should track GNM clip');
  assert.ok(out[ARKIT_INDEX.tongueOut]>0.65,'tongueOut should track GNM clip');
  assert.ok(head.yaw<-0.08,'head yaw should track GNM clip');
  assert.equal(layer.activeNames.some(name=>name.includes('blink')),false,'auto-blink stays suppressed during capture');

  // Real speech preempts the preview immediately
  layer.apply(base,5.25,true,out,1.0);
  assert.equal(layer.previewKind,null);
  assert.equal(layer.previewLabel,null);

  // Playing past full duration ends automatically
  layer.showPerformance(10,GNM_SAMPLE_CLIP);
  layer.apply(base,20.1,false,out,1.0);
  assert.equal(layer.previewKind,null);
});
