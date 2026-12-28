import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES} from '../src/face-frames.ts';
import {ANCHOR_SITES} from '../src/actuator-protocol.ts';
import {
  arkitMorphIndex,
  arkitMouthGains,
  projectLilyFace,
  projectSoraFace,
  isArkitRig,
  BLUEMAID_ANCHORS_LOCAL,
  buildGlbModelActions,
  GLB_BODY_CLIPS,
  projectGlbFaceMorphs,
} from '../src/face-glb-rig.ts';

test('Sora compensates for the missing mouthClose without modifying the source frame',()=>{
  const i=ARKIT_INDEX,w=new Float32Array(ARKIT_COUNT),out=w.slice();
  w[i.jawOpen]=w[i.mouthClose]=0.33;
  w[i.mouthPucker]=0.14;w[i.mouthFunnel]=0.1;
  w[i.mouthLowerDownLeft]=0.1;w[i.mouthUpperUpRight]=0.2;
  const original=w.slice();
  assert.equal(projectSoraFace(w,true,out),out);
  assert.deepEqual(w,original);
  for(const k of [i.jawOpen,i.mouthFunnel,i.mouthPucker,i.mouthLowerDownLeft,i.mouthUpperUpRight]){
    assert.equal(out[k],0);
  }
  w.fill(0);
  let prev=0;
  for(let n=1;n<=100;n++){
    w[i.jawOpen]=n/100;
    projectSoraFace(w,true,out);
    assert.ok(out[i.jawOpen]>prev&&out[i.jawOpen]<0.7);
    prev=out[i.jawOpen];
  }
});

test('Sora rounds a voiced vowel separately from a pressed lip or a manual pout',()=>{
  const i=ARKIT_INDEX,w=new Float32Array(ARKIT_COUNT),out=w.slice();
  w[i.mouthPucker]=0.41;w[i.mouthFunnel]=0.07;
  w[i.mouthShrugLower]=0.17;w[i.mouthPressLeft]=0.07;
  projectSoraFace(w,true,out);
  assert.ok(out[i.mouthPucker]>0.65&&out[i.jawOpen]>0.13);
  assert.ok(out[i.mouthShrugLower]<w[i.mouthShrugLower]);
  projectSoraFace(w,false,out);
  assert.equal(out[i.jawOpen],0);
  w[i.mouthPressLeft]=0.5;
  w[i.mouthPucker]=w[i.mouthFunnel]=1;
  projectSoraFace(w,true,out);
  assert.equal(out[i.jawOpen],0);
  assert.ok(out[i.mouthFunnel]+out[i.mouthPucker]<1.00001);
});

test('Sora keeps left and right gaze independent through a wink and resets on the next frame',()=>{
  const i=ARKIT_INDEX,w=new Float32Array(ARKIT_COUNT),out=w.slice();
  w[i.eyeWideLeft]=w[i.eyeBlinkLeft]=w[i.eyeLookUpLeft]=w[i.eyeLookUpRight]=1;
  w[i.browInnerUp]=0.5;
  projectSoraFace(w,false,out);
  assert.equal(out[i.eyeWideLeft]+out[i.eyeLookUpLeft]+out[i.eyeLookDownLeft],0);
  assert.equal(out[i.eyeLookUpRight],1);
  assert.equal(out[i.browInnerUp],0.5);
  w.fill(0);projectSoraFace(w,false,out);
  assert.equal(out[i.eyeBlinkLeft]+out[i.eyeLookUpRight]+out[i.browInnerUp],0);
  assert.equal(out[i.eyeLookDownLeft],out[i.eyeLookDownRight]);
});

test('BlueMaid GLB mapping projects ARKit vowels, blinks, gaze with blink occlusion, and smile/happy cleanly',()=>{
  const w=new Float32Array(ARKIT_COUNT);
  w[ARKIT_INDEX.jawOpen]=0.7;
  const open=projectGlbFaceMorphs(w);
  assert.ok(open.aa>0.55,'open jaw drives aa vowel');
  assert.ok(open.ou<0.1&&open.oh<0.1,'unrounded open jaw stays aa');

  w[ARKIT_INDEX.mouthFunnel]=0.8;
  const rounded=projectGlbFaceMorphs(w);
  assert.ok(rounded.oh>0.5,'open + funnel drives oh vowel');

  // Gaze looks left when eyeLookOutLeft/eyeLookInRight rise, and hides during full blink.
  const g=new Float32Array(ARKIT_COUNT);
  g[ARKIT_INDEX.eyeLookOutLeft]=0.6;
  g[ARKIT_INDEX.eyeLookInRight]=0.6;
  const glance=projectGlbFaceMorphs(g);
  assert.ok(glance.lookLeft>0.6&&glance.lookRight===0);

  g[ARKIT_INDEX.eyeBlinkLeft]=0.95;
  g[ARKIT_INDEX.eyeBlinkRight]=0.95;
  const blinked=projectGlbFaceMorphs(g);
  assert.equal(blinked.blinkLeft,1);
  assert.equal(blinked.lookLeft,0,'closed eyelids suppress gaze morphs');

  // Gentle smile drives smile morph; big laugh/excited drives happy eyes.
  const s=new Float32Array(ARKIT_COUNT);
  s[ARKIT_INDEX.mouthSmileLeft]=s[ARKIT_INDEX.mouthSmileRight]=0.65;
  const gentle=projectGlbFaceMorphs(s);
  assert.ok(gentle.smile>0.5&&gentle.happy===0,'gentle smile keeps eyes open');

  s[ARKIT_INDEX.cheekSquintLeft]=s[ARKIT_INDEX.cheekSquintRight]=0.6;
  const joyful=projectGlbFaceMorphs(s,'excited',['laughing']);
  assert.ok(joyful.happy>0.5,'full smile + cheek squint triggers happy eyes');
});

test('BlueMaid exposes all 7 skeletal body actions, 3 morph actions, and all 27 anatomical surface anchor sites',()=>{
  const clipNames=['Idle','Wave','TailSwing','Talk','Portrait','Walk','Run'];
  const morphNames=new Set(['happy','aa','ih','ou','ee','oh','smile','blinkLeft','blinkRight','lookLeft','lookRight','lookUp','lookDown','foldPalm','portraitHair']);
  const actions=buildGlbModelActions(clipNames,morphNames);
  const body=actions.filter(a=>a.group==='body');
  assert.equal(body.length,7);
  assert.equal(actions.length,10);

  const studioClips=['Idle','Walk','Wave','Talk','Confident','Argue','Cheer','Laugh','Drink','Clap','Think','Shrug','Phone'];
  const studioActions=buildGlbModelActions(studioClips,new Set(ARKIT_NAMES));
  assert.equal(studioActions.filter(a=>a.group==='body').length,13);
  assert.ok(GLB_BODY_CLIPS.length>=16);

  const anatomical=ANCHOR_SITES.filter(site=>site!=='custom');
  const sites=Object.keys(BLUEMAID_ANCHORS_LOCAL);
  assert.equal(sites.length,anatomical.length);
  for(const site of anatomical){
    const def=BLUEMAID_ANCHORS_LOCAL[site];
    assert.ok(def,`missing BlueMaid anchor ${site}`);
    assert.equal(def.bone,site.startsWith('neck_')?'neck':'head');
  }
});

test('ARKit-named morphs are recognised across naming styles and decide the direct 52-channel path',()=>{
  assert.equal(arkitMorphIndex('eyeBlinkLeft'),ARKIT_INDEX.eyeBlinkLeft);
  assert.equal(arkitMorphIndex('blendShape1.jawOpen'),ARKIT_INDEX.jawOpen);
  assert.equal(arkitMorphIndex('Mouth_Smile_Left'),ARKIT_INDEX.mouthSmileLeft);
  assert.equal(arkitMorphIndex('viseme_aa'),undefined);
  assert.equal(arkitMorphIndex('aa'),undefined);
  assert.equal(isArkitRig(['aa','ih','ou','ee','oh','blinkLeft','blinkRight']),false);
  assert.equal(isArkitRig([...ARKIT_NAMES,'viseme_aa']),true);
  assert.equal(isArkitRig(ARKIT_NAMES.slice(0,30)),false);
});

test('weak mouth shapes are boosted to the reference, with closure scaled together with the jaw',()=>{
  const strong=arkitMouthGains(0.21,0.1);
  assert.ok(strong.every(gain=>gain===1));
  const weak=arkitMouthGains(0.12,0.04);
  assert.ok(Math.abs(weak[ARKIT_INDEX.jawOpen]-0.19/0.12)<1e-6);
  assert.equal(weak[ARKIT_INDEX.mouthClose],weak[ARKIT_INDEX.jawOpen]);
  assert.equal(weak[ARKIT_INDEX.mouthFunnel],weak[ARKIT_INDEX.mouthPucker]);
  assert.ok(Math.abs(weak[ARKIT_INDEX.mouthFunnel]-1.7)<1e-6);
  assert.equal(weak[ARKIT_INDEX.eyeBlinkLeft],1);
  assert.equal(weak[ARKIT_INDEX.mouthSmileLeft],1);
  assert.ok(arkitMouthGains(0,0).every(gain=>gain===1));
});

test('Lily rounds a voiced vowel even at zero jaw, without opening a pout or rewriting the servo frame',()=>{
  const i=ARKIT_INDEX,raw=new Float32Array(ARKIT_COUNT),out=raw.slice();
  raw[i.mouthPucker]=0.38;
  raw[i.mouthFunnel]=0.1;
  raw[i.mouthSmileLeft]=0.4;
  const original=raw.slice();
  projectLilyFace(raw,true,out);
  assert.ok(out[i.jawOpen]-out[i.mouthClose]>0.2);
  assert.ok(out[i.mouthSmileLeft]<raw[i.mouthSmileLeft]);
  assert.ok(Math.abs(out[i.mouthPucker]/out[i.mouthFunnel]-3.8)<1e-5);
  assert.deepEqual(raw,original);
  projectLilyFace(raw,false,out);
  assert.deepEqual(out,raw);
  raw[i.mouthPressRight]=0.4;
  assert.equal(projectLilyFace(raw,true,out)[i.jawOpen],0);
  raw.fill(0);
  assert.deepEqual(projectLilyFace(raw,true,out),raw);
});

test('Lily keeps a bilabial seal, limits combined rounding and opens progressively without clipping',()=>{
  const i=ARKIT_INDEX,raw=new Float32Array(ARKIT_COUNT),out=raw.slice();
  raw[i.mouthPucker]=raw[i.mouthFunnel]=1;
  let lastJaw=0;
  for(let n=1;n<=100;n++){
    raw[i.jawOpen]=raw[i.mouthClose]=n/100;
    projectLilyFace(raw,true,out);
    assert.equal(out[i.jawOpen],out[i.mouthClose]);
    assert.ok(out[i.mouthPucker]+out[i.mouthFunnel]<=1);
    assert.ok(out[i.jawOpen]>lastJaw&&out[i.jawOpen]<1.25);
    lastJaw=out[i.jawOpen];
  }
});

test('Lily lowers the upper lid on downward gaze, while preserving winks and horizontal tracking',()=>{
  const i=ARKIT_INDEX,raw=new Float32Array(ARKIT_COUNT),out=raw.slice();
  raw[i.eyeLookDownLeft]=0.7;
  raw[i.eyeLookUpLeft]=0.1;
  raw[i.eyeLookUpRight]=0.7;
  raw[i.eyeLookOutRight]=0.35;
  projectLilyFace(raw,false,out);
  assert.equal(out[i.eyeLookUpLeft],0);
  assert.ok(out[i.eyeBlinkLeft]>0.3&&out[i.eyeBlinkLeft]<0.5);
  assert.ok(out[i.eyeLookUpRight]>0.2&&out[i.eyeLookUpRight]<0.4);
  assert.equal(out[i.eyeLookOutRight],raw[i.eyeLookOutRight]);
  raw[i.eyeBlinkLeft]=raw[i.eyeWideLeft]=raw[i.eyeSquintLeft]=1;
  projectLilyFace(raw,true,out);
  assert.equal(out[i.eyeBlinkLeft],1);
  assert.equal(out[i.eyeWideLeft]+out[i.eyeSquintLeft],0);
  assert.equal(out[i.eyeBlinkRight],0);
});

test('Sora seals a smiling bilabial and releases the same A2F closure on a voiced round vowel',()=>{
  const i=ARKIT_INDEX,w=new Float32Array(ARKIT_COUNT),out=w.slice();
  w[i.jawOpen]=0.15;
  w[i.mouthSmileLeft]=w[i.mouthSmileRight]=0.4;
  w[i.mouthUpperUpRight]=0.13;
  w[i.mouthLowerDownLeft]=0.21;
  w[i.eyeBlinkLeft]=0.7;
  const original=w.slice();
  projectSoraFace(w,true,out,{jaw:0.07,round:0,close:0.86});
  assert.equal(out[i.jawOpen],0);
  assert.equal(out[i.mouthUpperUpRight]+out[i.mouthLowerDownLeft],0);
  assert.ok(out[i.mouthSmileLeft]>0.24&&out[i.mouthSmileLeft]<0.4);
  assert.equal(out[i.eyeBlinkLeft],w[i.eyeBlinkLeft]);
  assert.deepEqual(w,original);

  // “坡”第 105 帧圆唇形态先到，下颌为零。第 109 帧元音已经响起，A2F 仍在闭唇。
  w[i.jawOpen]=0;w[i.mouthPucker]=0.24;
  projectSoraFace(w,true,out,{jaw:0.08,round:0.06,close:0.84});
  assert.equal(out[i.mouthPucker]+out[i.jawOpen],0);
  w[i.mouthClose]=w[i.jawOpen]=0.22;
  projectSoraFace(w,true,out,{jaw:0.51,round:0.6,close:0.12});
  assert.ok(out[i.mouthPucker]>0.6&&out[i.jawOpen]>0.2&&out[i.jawOpen]<0.3);
  const ready={jaw:0.51,round:0.6,close:0.12};
  assert.deepEqual(projectSoraFace(w,false,out,ready),projectSoraFace(w,false,w.slice()));
  assert.deepEqual(projectSoraFace(w,true,out,{...ready,round:NaN}),projectSoraFace(w,true,w.slice()));
});
