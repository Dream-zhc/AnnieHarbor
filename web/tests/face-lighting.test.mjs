import test from 'node:test';
import assert from 'node:assert/strict';
import {
  LIGHTING_PRESETS,
  RENDER_QUALITIES,
  computeOrbitLightVectors,
  lightConfigFor,
  qualityMeta,
} from '../src/face-lighting.ts';

test('all studio lighting presets provide valid 4-point rig configs across every model profile',()=>{
  assert.deepEqual(LIGHTING_PRESETS.map(p=>p.id),['studio','daylight','cinematic','inspect']);
  for(const profile of ['sora','photoreal','stylized','white']){
    for(const preset of LIGHTING_PRESETS){
      const cfg=lightConfigFor(profile,preset.id);
      assert.ok(cfg.keyIntensity>0&&cfg.rimIntensity>0&&cfg.hemiIntensity>0,`${profile}:${preset.id}`);
      assert.equal(cfg.keyPos.length,3);
      assert.equal(cfg.fillPos.length,3);
      assert.equal(cfg.rimPos.length,3);
      assert.equal(cfg.bouncePos.length,3);
      assert.ok(cfg.exposure>=0.9&&cfg.exposure<=1.2);
    }
  }
  // Cinematic lighting has higher key-to-ambient contrast than neutral inspect lighting.
  const cine=lightConfigFor('photoreal','cinematic');
  const inspect=lightConfigFor('photoreal','inspect');
  assert.ok(cine.keyIntensity/cine.hemiIntensity>inspect.keyIntensity/inspect.hemiIntensity);
});

test('render quality tiers enforce bounded DPR and shadows only in high quality mode',()=>{
  assert.deepEqual(RENDER_QUALITIES.map(q=>q.id),['balanced','high','smooth']);
  assert.equal(qualityMeta('smooth').maxDpr,1);
  assert.equal(qualityMeta('smooth').shadows,false);
  assert.equal(qualityMeta('balanced').maxDpr,1.5);
  assert.equal(qualityMeta('balanced').shadows,false);
  assert.equal(qualityMeta('high').maxDpr,2);
  assert.equal(qualityMeta('high').shadows,true);
});

test('interactive 2D softbox orbit computes opposing fill/rim vectors and stays bounded',()=>{
  const leftKey=computeOrbitLightVectors(-0.6,0.5);
  const rightKey=computeOrbitLightVectors(0.6,0.5);
  assert.ok(leftKey.key[0]<0&&rightKey.key[0]>0);
  assert.ok(leftKey.fill[0]>0&&rightKey.fill[0]<0,'fill counter-balances key horizontally');
  assert.ok(leftKey.rim[2]<0&&rightKey.rim[2]<0,'rim stays behind portrait silhouette');
  const clamped=computeOrbitLightVectors(99,-99);
  assert.ok(clamped.key.every(Number.isFinite));
});
