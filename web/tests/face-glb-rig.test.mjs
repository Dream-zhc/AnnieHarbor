import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES} from '../src/face-frames.ts';
import {ANCHOR_SITES} from '../src/actuator-protocol.ts';
import {
  arkitMorphIndex,
  arkitMouthGains,
  isArkitRig,
  BLUEMAID_ANCHORS_LOCAL,
  buildGlbModelActions,
  GLB_BODY_CLIPS,
  projectGlbFaceMorphs,
} from '../src/face-glb-rig.ts';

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
  const clipNames=GLB_BODY_CLIPS.map(c=>c.clipName);
  const morphNames=new Set(['happy','aa','ih','ou','ee','oh','smile','blinkLeft','blinkRight','lookLeft','lookRight','lookUp','lookDown','foldPalm','portraitHair']);
  const actions=buildGlbModelActions(clipNames,morphNames);
  const body=actions.filter(a=>a.group==='body');
  assert.equal(body.length,7);
  assert.equal(actions.length,10);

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
