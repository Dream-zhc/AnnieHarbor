import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX} from '../src/face-frames.ts';
import {ExpressionLayer} from '../src/face-rig.ts';
import {availableModelActions,MMD_MORPHS,ModelMorphController,writeMmdMorphs} from '../src/face-mmd-rig.ts';

const names=[...MMD_MORPHS];
const vowels=['あ','あ２','い','え','う','お'];
const opening=frame=>vowels.reduce((sum,name)=>sum+frame[name],0);
function pose(values,command){
  const weights=new Float32Array(ARKIT_COUNT),out=new Float32Array(names.length);
  for(const [name,value] of Object.entries(values))weights[ARKIT_INDEX[name]]=value;
  if(command){
    const layer=new ExpressionLayer(0,()=>0.5);
    layer.trigger(command,0);
    layer.apply(weights,0.1,false,weights);
  }
  writeMmdMorphs(names,weights,out);
  return Object.fromEntries(names.map((key,index)=>[key,out[index]]));
}

test('PMX morph order is local to each file, and idle clears all previous weights',()=>{
  const local=['FaceRed','あ２','constructor','あ','まばたき'];
  const weights=new Float32Array(ARKIT_COUNT),out=new Float32Array(local.length).fill(1);
  weights[ARKIT_INDEX.jawOpen]=0.8;
  writeMmdMorphs(local,weights,out);
  assert.ok(out[1]>out[3]&&out[3]>0);
  assert.equal(out[0]+out[2]+out[4],0);
  writeMmdMorphs(local,weights.fill(0),out);
  assert.ok(out.every(value=>value===0));
});

test('closed b/p/m lips stay sealed through a smile, rounding and eyebrow motion',()=>{
  const frame=pose({jawOpen:0.24,mouthClose:0.24,mouthSmileLeft:1,mouthFunnel:0.5,
    mouthStretchLeft:0.35,mouthUpperUpLeft:1,mouthLowerDownRight:1,browDownRight:1});
  assert.equal(opening(frame),0);
  assert.ok(frame.口角上げ左>0&&frame.怒り右>0);
  assert.equal(frame.口角上げ右+frame.怒り左,0);
});

test('opening and vowel transitions use a continuous shared budget',()=>{
  for(const articulation of [{},{mouthPucker:1},{mouthStretchLeft:0.35,mouthStretchRight:0.35}]){
    let previous=0;
    for(let i=0;i<=100;i++){
      const frame=pose({...articulation,jawOpen:i/100});
      const sum=opening(frame);
      assert.ok(sum>=previous&&sum<=1&&sum-previous<0.02);
      previous=sum;
    }
  }
  const narrow=pose({jawOpen:0.16,mouthPucker:1});
  const wide=pose({jawOpen:0.65,mouthFunnel:1});
  const stretched=pose({jawOpen:0.17,mouthStretchLeft:0.4,mouthStretchRight:0.4});
  assert.ok(narrow.う>narrow.お&&wide.お>wide.う&&stretched.い>stretched.あ);
  assert.ok(Math.abs(opening(wide)-opening(pose({jawOpen:0.65})))<1e-6);
});

test('a blink suppresses gaze and squint on the closing eye only, without opening the mouth',()=>{
  const base={eyeLookInRight:0.5,eyeLookOutLeft:0.5,eyeWideLeft:0.5,eyeSquintRight:0.5};
  const left=pose(base,'wink_left'),right=pose(base,'wink_right');
  assert.equal(left.ウィンク２,1);
  assert.equal(left.びっくり左+left.Out_L+left.ウィンク+left.まばたき+opening(left),0);
  assert.ok(left.In_R>0&&left.じと目右>0);
  assert.equal(right.ウィンク２右,1);
  assert.equal(right.In_R+right.じと目右+right.ウィンク右+right.まばたき,0);
  assert.ok(right.Out_L>0&&right.びっくり左>0);
  const both=pose(base,'blink');
  assert.equal(both.まばたき,1);
  assert.equal(both.ウィンク２+both.ウィンク２右+both.Out_L+both.In_R,0);
});

test('model-native morph actions expose available PMX morphs, toggle effects and hide iris overlays on blink',()=>{
  const shapes=['あ','まばたき','照れ','星目','ワ','笑い目+左','笑い目+右'];
  const actions=availableModelActions(shapes);
  const ids=new Set(actions.map(a=>a.id));
  assert.ok(ids.has('mmd_blush')&&ids.has('mmd_star_eye')&&ids.has('mmd_cat_mouth')&&ids.has('mmd_smile_eye_plus'));
  assert.ok(!ids.has('mmd_tears'));  // missing morph is not advertised

  const ctrl=new ModelMorphController();
  const weights=new Float32Array(ARKIT_COUNT),out=new Float32Array(shapes.length);
  assert.equal(ctrl.trigger('mmd_blush',1),true);
  assert.equal(ctrl.trigger('mmd_star_eye',1),true);
  assert.equal(ctrl.trigger('mmd_cat_mouth',1),true);
  for(let i=1;i<=30;i++){
    out.fill(0);
    ctrl.apply(shapes,weights,out,1+i/60);
  }
  assert.ok(out[2]>0.85&&out[3]>0.85&&out[4]>0.9);

  // Blinking suppresses star_eye overlay so stars do not poke through closed eyelids, while blush stays.
  weights[ARKIT_INDEX.eyeBlinkLeft]=weights[ARKIT_INDEX.eyeBlinkRight]=0.95;
  out.fill(0);
  ctrl.apply(shapes,weights,out,1.6);
  assert.ok(out[2]>0.85&&out[3]<0.05);

  // Toggling blush off fades it out smoothly.
  ctrl.trigger('mmd_blush',1.7);
  for(let i=1;i<=50;i++){
    out.fill(0);
    ctrl.apply(shapes,weights,out,1.7+i/60);
  }
  assert.equal(out[2],0);
});
