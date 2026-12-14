import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ARKIT_COUNT,ARKIT_INDEX} from '../src/face-frames.ts';
import {ACTION_CLIPS,blinkCurve,envelope,ExpressionLayer,FACE_COMMANDS} from '../src/face-rig.ts';

const sequence=values=>{let i=0;return ()=>values[i++%values.length];};

test('a blink closes fast and opens slower, like a real one',()=>{
  assert.equal(blinkCurve(0),0);
  assert.equal(blinkCurve(0.08),1);
  assert.equal(blinkCurve(0.3),0);
  const closing=[0,0.01,0.02,0.03,0.04,0.05,0.06,0.07].filter(t=>blinkCurve(t)<0.5).length;
  const opening=[0.11,0.13,0.15,0.17,0.19,0.21,0.23,0.25,0.27].filter(t=>blinkCurve(t)>0.5).length;
  assert.ok(closing<=5&&opening>=3);
  assert.equal(envelope(0.5,0.2,0.5,0.2),1);assert.equal(envelope(1.5,0.2,0.5,0.2),0);
});

test('every robot action script and every panel button has a clip',()=>{
  const catalog=JSON.parse(readFileSync(new URL('../../config/action_scripts.json',import.meta.url))).scripts;
  const layer=new ExpressionLayer(0,sequence([0.5]));
  for(const script of catalog)assert.ok(layer.has(ACTION_CLIPS[script.id]),script.id);
  for(const command of FACE_COMMANDS)assert.ok(layer.has(command.id),command.id);
});

test('a commanded blink tops up the speech frames and a nod lowers the head',()=>{
  const layer=new ExpressionLayer(0,sequence([0.99])),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  base[ARKIT_INDEX.jawOpen]=0.4;base[ARKIT_INDEX.eyeBlinkLeft]=0.3;
  layer.trigger('blink',1);
  layer.apply(base,1.08,true,out);
  assert.equal(out[ARKIT_INDEX.eyeBlinkLeft],1);  // max, not sum
  assert.ok(Math.abs(out[ARKIT_INDEX.jawOpen]-0.4)<1e-6);
  layer.trigger('nod',2);
  assert.ok(layer.apply(base,2.2,true,out).pitch>0.15);
  layer.trigger('look_left',3);
  const head=layer.apply(base,3.6,true,out);
  assert.ok(head.yaw>0.3&&out[ARKIT_INDEX.eyeLookOutLeft]>0.4);  // her own left
  layer.trigger('surprise',4,1.5);
  layer.apply(base,4.5,true,out);
  assert.equal(out[ARKIT_INDEX.browInnerUp],1);  // exaggerated, still clamped
});

test('she blinks on her own unless the speech frames bring their own blinks',()=>{
  const blinks=(speaking,framesBlink)=>{
    const layer=new ExpressionLayer(0,sequence([0.1,0.5])),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
    let count=0;
    for(let t=0;t<20;t+=1/60){
      base[ARKIT_INDEX.eyeBlinkLeft]=base[ARKIT_INDEX.eyeBlinkRight]=framesBlink&&t%3<0.1?1:0;
      layer.apply(base,t,speaking,out);if(layer.activeNames.some(name=>name.includes('blink')))count++;
    }
    return count;
  };
  assert.ok(blinks(false,false)>30);
  assert.ok(blinks(true,false)>30);  // Audio2Face-3D frames never blink
  assert.equal(blinks(true,true),0);  // LAM-A2E frames blink every few seconds
});

test('while she speaks, a phrase after a pause gets a beat (brows or a small nod)',()=>{
  const layer=new ExpressionLayer(0,sequence([0.1])),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  const seen=new Set();
  for(let t=0;t<3;t+=1/60){
    base[ARKIT_INDEX.jawOpen]=t%1<0.4?0:0.5;  // 0.4 s pause, then a phrase
    layer.apply(base,t,true,out);
    for(const name of layer.activeNames)seen.add(name);
  }
  assert.ok(seen.has('beat_nod')||seen.has('brow_flash'));
  assert.ok(!seen.has('blink'));
});

test('commands move the brows and mouth corners without overriding spoken vowels and closed lips',()=>{
  for(const command of ['smile','surprise','pout','laugh','yawn','sad','smirk','frown']){
    const layer=new ExpressionLayer(0,()=>0.99),base=new Float32Array(ARKIT_COUNT),out=base.slice();
    base[ARKIT_INDEX.jawOpen]=base[ARKIT_INDEX.mouthClose]=0.17;
    base[ARKIT_INDEX.mouthFunnel]=0.22;
    layer.trigger(command,0,1.15);
    layer.apply(base,0.5,true,out);
    for(const name of ['jawOpen','mouthClose','mouthPucker','mouthFunnel','mouthUpperUpLeft','mouthPressLeft']){
      assert.equal(out[ARKIT_INDEX[name]],base[ARKIT_INDEX[name]],command+' '+name);
    }
    assert.ok(out.some((v,i)=>v>base[i]),command);
    if(command==='surprise'){
      layer.apply(base,0.6,false,out);
      assert.ok(out[ARKIT_INDEX.jawOpen]>base[ARKIT_INDEX.jawOpen]);
    }
  }
});

test('idle patrol moves eyes before neck and yields smoothly to speaking and cloud actions',()=>{
  const layer=new ExpressionLayer(0,sequence([0.85,0.9,0.2,0.5]),{idlePatrol:true});
  const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  let maxStep=0,prevYaw=0,patrolSawTurn=false;
  for(let i=1;i<=360;i++){
    const t=i/60;
    const head=layer.apply(base,t,false,out);
    maxStep=Math.max(maxStep,Math.abs(head.yaw-prevYaw));
    prevYaw=head.yaw;
    if(Math.abs(head.yaw)>0.12)patrolSawTurn=true;
  }
  assert.equal(layer.mode,'patrol');
  assert.ok(patrolSawTurn,'idle patrol should smoothly turn the neck');
  assert.ok(maxStep<0.06,'damped spring must prevent jerky per-frame jumps');

  // Cloud action takes priority over patrol cleanly.
  layer.trigger('look_left',6.05,1,'cloud');
  let cloudHead={pitch:0,yaw:0,roll:0};
  for(let i=1;i<=35;i++){
    cloudHead=layer.apply(base,6.05+i/60,false,out);
  }
  assert.equal(layer.mode,'cloud');
  assert.ok(cloudHead.yaw>0.25);

  // Speaking suppresses patrol and smoothly recenters after cloud clip ends.
  let speakHead={pitch:0,yaw:0,roll:0};
  for(let i=1;i<=120;i++){
    speakHead=layer.apply(base,7.6+i/60,true,out);
  }
  assert.equal(layer.mode,'speaking');
  assert.ok(Math.abs(speakHead.yaw)<0.08);
});
