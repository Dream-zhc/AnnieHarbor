import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES} from '../src/face-frames.ts';
import {ExpressionLayer} from '../src/face-rig.ts';
import {availableModelActions,hasGazeMorphs,MMD_MORPHS,MMD_PACK_MORPHS,ModelMorphController,mouthProfile,writeMmdMorphs} from '../src/face-mmd-rig.ts';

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

test('semantic 3-tier mood drives split brow/eye morphs with onset pulses, rare clean stickers and blink safety',()=>{
  const shapes=['あ','まばたき','笑い目+左','笑い目+右','にこり','照れ','涙','びっくり左','びっくり右','瞳小','怒り左','怒り右','困る左','困る右'];
  const ctrl=new ModelMorphController();
  const weights=new Float32Array(ARKIT_COUNT),out=new Float32Array(shapes.length);

  // 1. Routine excited + laughing pulses 笑い目+ / にこり above baseline, relaxes after pulse, and never shows blush sticker.
  ctrl.setMood('excited',['laughing'],0);
  let peakSmileEye=0;
  for(let i=1;i<=120;i++){
    out.fill(0);
    ctrl.apply(shapes,weights,out,i/60);
    peakSmileEye=Math.max(peakSmileEye,out[2]);
  }
  assert.equal(out[0],0,'mouth vowel is never touched by mood');
  assert.ok(peakSmileEye>0.8,'laughing pulse reaches vivid smile-eye peak');
  assert.ok(out[2]<0.55&&out[2]>0.32,'settles back to subtle excited baseline after pulse');
  assert.equal(out[5],0,'routine excited does not pop blush sticker');

  // 2. Angry uses split 怒り左/右 clearly and never shows blush or tears.
  ctrl.setMood('angry',[],2.2);
  for(let i=1;i<=30;i++){
    out.fill(0);
    ctrl.apply(shapes,weights,out,2.2+i/60);
  }
  assert.ok(out[10]>0.8&&out[11]>0.8,'angry onset drives strong split anger brows');
  assert.equal(out[5],0);assert.equal(out[6],0);

  // 3. Amazed + gasp fires wide eyes & small pupil, suppressed cleanly on blink.
  ctrl.setMood('amazed',['gasp'],3.0);
  for(let i=1;i<=25;i++){
    out.fill(0);
    ctrl.apply(shapes,weights,out,3.0+i/60);
  }
  assert.ok(out[7]>0.6&&out[9]>0.35);
  weights[ARKIT_INDEX.eyeBlinkLeft]=weights[ARKIT_INDEX.eyeBlinkRight]=0.95;
  out.fill(0);
  ctrl.apply(shapes,weights,out,3.5);
  assert.ok(out[7]<0.05&&out[9]<0.05,'blink suppresses wide/small-pupil overlay');

  // 4. Shy pops clean binary blush sticker (1.0, never half-clipped); sustained sad (>1.4 s) unlocks tears.
  weights[ARKIT_INDEX.eyeBlinkLeft]=weights[ARKIT_INDEX.eyeBlinkRight]=0;
  ctrl.setMood('shy',[],4.0);
  out.fill(0);
  ctrl.apply(shapes,weights,out,4.1);
  assert.equal(out[5],1,'shy pops clean binary blush sticker');

  // Brief empathetic never shows tears; sustained sad (>1.4 s) pops clean binary tears.
  ctrl.setMood('empathetic',[],7.0);
  for(let i=1;i<=60;i++){out.fill(0);ctrl.apply(shapes,weights,out,7.0+i/60);}
  assert.ok(out[12]>0.5,'empathetic shows worried brow');
  assert.equal(out[6],0,'empathetic never flashes tears');
  ctrl.setMood('sad',[],9.0);
  for(let i=1;i<=100;i++){out.fill(0);ctrl.apply(shapes,weights,out,9.0+i/60);}
  assert.equal(out[6],1,'sustained sad (>1.4 s) unlocks clean tear sticker');

  // Clearing mood fades baseline and clears stickers cleanly.
  ctrl.setMood(null,[],12.0);
  for(let i=1;i<=150;i++){out.fill(0);ctrl.apply(shapes,weights,out,12.0+i/60);}
  assert.ok(out.every(v=>v===0),'clearing mood fades all morphs back to zero');
});

test('interrupting mid-angry-pulse fast-releases scowl and angry clears lingering shy blush',()=>{
  const shapes=['あ','まばたき','怒り左','怒り右','照れ'];
  const ctrl=new ModelMorphController();
  const weights=new Float32Array(ARKIT_COUNT),out=new Float32Array(shapes.length);

  // Shy blush pops cleanly, then switching to angry clears blush immediately.
  ctrl.setMood('shy',[],0);
  out.fill(0);ctrl.apply(shapes,weights,out,0.05);
  assert.equal(out[4],1);
  ctrl.setMood('angry',[],0.2);
  for(let i=1;i<=15;i++){out.fill(0);ctrl.apply(shapes,weights,out,0.2+i/60);}
  assert.equal(out[4],0,'angry clears lingering shy blush');
  assert.ok(out[2]>0.7,'angry onset pulse is strong');

  // Interrupt at t=0.45 s: lingering angry pulse must fast-release within 0.35 s (not hang 1.4 s).
  ctrl.setMood(null,[],0.45);
  for(let i=1;i<=30;i++){out.fill(0);ctrl.apply(shapes,weights,out,0.45+i/60);}
  assert.ok(out[2]<0.15,`angry brow fast-releases on interrupt (got ${out[2].toFixed(3)})`);
});

test('leaving shy for showcase laugh, curious reflex or idle clears blush immediately without lingering',()=>{
  const shapes=['あ','まばたき','照れ','怒り左','びっくり左'];
  const ctrl=new ModelMorphController();
  const weights=new Float32Array(ARKIT_COUNT),out=new Float32Array(shapes.length);

  // Showcase: shy -> null (laugh) must drop 照れ on the very next frame.
  ctrl.setMood('shy',[],1.0);
  out.fill(0);ctrl.apply(shapes,weights,out,1.05,1.2);
  assert.equal(out[2],1);
  ctrl.setMood(null,[],1.2);
  out.fill(0);ctrl.apply(shapes,weights,out,1.22,1.2);
  assert.equal(out[2],0,'shy -> null clears blush immediately');

  // Perception: pet_head (shy) -> radar_close (curious) must drop 照れ immediately.
  ctrl.setMood('shy',[],2.0);
  out.fill(0);ctrl.apply(shapes,weights,out,2.1,1.15);
  assert.equal(out[2],1);
  ctrl.setMood('curious',[],2.2);
  out.fill(0);ctrl.apply(shapes,weights,out,2.22,1.15);
  assert.equal(out[2],0,'shy -> curious clears blush immediately');

  // Gain slider scales semantic brow/eye intensity while keeping binary stickers clean 0/1.
  const low=new Float32Array(shapes.length),high=new Float32Array(shapes.length);
  const cLow=new ModelMorphController(),cHigh=new ModelMorphController();
  cLow.setMood('angry',[],0);cHigh.setMood('angry',[],0);
  for(let i=1;i<=20;i++){
    low.fill(0);high.fill(0);
    cLow.apply(shapes,weights,low,i/60,0.5);
    cHigh.apply(shapes,weights,high,i/60,1.8);
  }
  assert.ok(high[3]>low[3]*1.6,`higher gain visibly strengthens non-sticker morphs (${low[3].toFixed(2)} vs ${high[3].toFixed(2)})`);
});

test('a PMX with half-width names and unsplit brows or corners is still driven, without double-driving split models',()=>{
  const haku=['あ','まばたき','ｳｨﾝｸ２右','怒り','口角上げ','にこり','上'];
  const weights=new Float32Array(ARKIT_COUNT),out=new Float32Array(haku.length);
  weights[ARKIT_INDEX.eyeBlinkRight]=0.9;weights[ARKIT_INDEX.browDownLeft]=1;
  weights[ARKIT_INDEX.mouthSmileLeft]=weights[ARKIT_INDEX.mouthSmileRight]=0.6;
  weights[ARKIT_INDEX.browInnerUp]=weights[ARKIT_INDEX.browOuterUpLeft]=weights[ARKIT_INDEX.browOuterUpRight]=0.5;
  writeMmdMorphs(haku,weights,out);
  assert.ok(out[2]>0.9,'ｳｨﾝｸ２右 follows the right eye blink');
  assert.ok(out[3]>0.3&&out[3]<0.5,'unsplit 怒り takes the average of a one-sided frown');
  assert.ok(out[4]>0.2,'unsplit 口角上げ follows the smile');
  assert.ok(out[6]>0.2,'unsplit 上 follows raised brows');
  // A model that has both the combined and the split morph keeps driving only the split one.
  const anna=['怒り','怒り左','怒り右'],annaOut=new Float32Array(3);
  writeMmdMorphs(anna,weights,annaOut);
  assert.equal(annaOut[0],0);
  assert.ok(annaOut[1]>0.7&&annaOut[2]===0);
  assert.deepEqual(availableModelActions(['ん','ワ','怒り']).map(a=>a.id).sort(),['mmd_brow_angry','mmd_cat_mouth','mmd_hmm_mouth']);
});

test('the big open vowel goes to whichever morph really opens wider, and b/p/m press the lips with ん',()=>{
  const shapes={'あ':0.09,'あ２':0.09,'ワ':0.24};
  const haku=mouthProfile(name=>shapes[name]??0);
  assert.equal(haku.open2,'ワ');
  assert.equal(mouthProfile(name=>({'あ':0.06,'あ２':0.137,'ワ':0.057})[name]??0).open2,'あ２');
  assert.equal(mouthProfile(name=>({'あ':0.06})[name]??0).open2,'あ');
  const names=['あ','あ２','ワ','ん'],weights=new Float32Array(ARKIT_COUNT);
  weights[ARKIT_INDEX.jawOpen]=0.6;
  const anna=new Float32Array(4),hakuOut=new Float32Array(4),plain=new Float32Array(4);
  writeMmdMorphs(names,weights,anna);
  writeMmdMorphs(names,weights,hakuOut,haku);
  writeMmdMorphs(names,weights,plain,{open2:'あ'});
  assert.ok(anna[1]>0.4&&anna[2]===0);
  assert.equal(hakuOut[1],0);
  assert.ok(Math.abs(hakuOut[2]-anna[1])<1e-6&&Math.abs(hakuOut[0]-anna[0])<1e-6,'あ２ moves to ワ unchanged');
  assert.ok(Math.abs(plain[0]-(anna[0]+anna[1]))<1e-6&&plain[1]===0,'without a bigger morph the budget stays on あ');
  weights.fill(0);
  weights[ARKIT_INDEX.jawOpen]=weights[ARKIT_INDEX.mouthClose]=0.1;
  weights[ARKIT_INDEX.mouthPressLeft]=weights[ARKIT_INDEX.mouthPressRight]=0.3;
  writeMmdMorphs(names,weights,anna);
  assert.ok(anna[3]>0.4,'closed lips press with ん');
  weights[ARKIT_INDEX.mouthClose]=0;
  writeMmdMorphs(names,weights,anna);
  assert.equal(anna[3],0,'ん lets go once the mouth opens');
});

test('a PMX with ARKit morphs is driven channel by channel, and only the parts it lacks fall back to Japanese morphs',()=>{
  // 面捕改模：ARKit 形态缺 eyeBlink、browDown、browOuterUp，另带日文元音和まばたき。
  const missing=new Set(['eyeBlinkLeft','eyeBlinkRight','browDownLeft','browDownRight','browOuterUpLeft','browOuterUpRight']);
  const local=['あ','い','まばたき','困る','笑い',...ARKIT_NAMES.filter(name=>!missing.has(name))];
  assert.ok(local.every(name=>MMD_PACK_MORPHS.has(name)||name==='笑い'));
  const weights=new Float32Array(ARKIT_COUNT),out=new Float32Array(local.length);
  weights[ARKIT_INDEX.jawOpen]=0.6;weights[ARKIT_INDEX.mouthFunnel]=0.4;
  weights[ARKIT_INDEX.eyeBlinkLeft]=weights[ARKIT_INDEX.eyeBlinkRight]=0.9;
  weights[ARKIT_INDEX.eyeLookOutLeft]=0.5;
  writeMmdMorphs(local,weights,out);
  const level=name=>out[local.indexOf(name)];
  assert.equal(level('jawOpen'),weights[ARKIT_INDEX.jawOpen]);
  assert.equal(level('mouthFunnel'),weights[ARKIT_INDEX.mouthFunnel]);
  assert.equal(level('eyeLookOutLeft'),0.5);
  assert.equal(level('あ')+level('い'),0);
  assert.ok(level('まばたき')>0.9);
  assert.ok(hasGazeMorphs(local));
  // 不到 40 个 ARKit 形态的普通 PMX 照旧走日文映射。
  const plain=['あ','まばたき','jawOpen'],few=new Float32Array(plain.length);
  writeMmdMorphs(plain,weights,few);
  assert.ok(few[0]>0&&few[2]===0);
  assert.equal(hasGazeMorphs(plain),false);
});
