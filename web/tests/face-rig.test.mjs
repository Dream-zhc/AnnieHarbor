import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ARKIT_COUNT,ARKIT_INDEX,decodeFaceFrames,FaceTimeline,streamKey} from '../src/face-frames.ts';
import {decaySpringDamper,FaceInertializer} from '../src/face-inertialize.ts';
import {envelope} from '../src/face-curves.ts';
import {ACTION_CLIPS,blinkCurve,DEMEANOR_MOUTH,ExpressionLayer,FACE_COMMANDS,restrainMouth,
  sampleBlinkInterval} from '../src/face-rig.ts';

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

test('D3 feedback changes cheeks or brows during listening and releases on the next turn',()=>{
  for(const [cue,index] of [['listen_joy','cheekSquintLeft'],['listen_care','browInnerUp']]){
    const layer=new ExpressionLayer(0,sequence([0.99]));
    const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
    const listen={layer:'social_gaze',attention:'listen',gazeTarget:{yaw:0,pitch:0,roll:0}};
    layer.trigger(cue,1,1,'auto','social_gaze');
    layer.apply(base,1.4,false,out,1,listen);
    assert.ok(out[ARKIT_INDEX[index]]>0.45,cue);
    assert.equal(out[ARKIT_INDEX.jawOpen],0);
    base[ARKIT_INDEX.jawOpen]=0.38;
    layer.apply(base,1.41,true,out);
    layer.apply(base,1.64,true,out);
    assert.ok(!layer.activeNames.includes(cue));
    assert.ok(out[ARKIT_INDEX[index]]<0.2);
    assert.equal(out[ARKIT_INDEX.jawOpen],base[ARKIT_INDEX.jawOpen]);
  }
});

function lcg(seed=42){
  let s=seed>>>0;
  return ()=>{s=(Math.imul(1664525,s)+1013904223)>>>0;return s/0x100000000;};
}

test('inertialization decays at exact half-life and smoothly blends abrupt facial action switches without lag on speech lips',()=>{
  const [half]=decaySpringDamper(1,0,0.08,0.08);
  assert.ok(Math.abs(half-0.5)<0.002,`exact half-life decay got ${half}`);
  const [settled,vel]=decaySpringDamper(1,0,0.05,1.2);
  assert.equal(settled,0);
  assert.equal(vel,0);

  // Abrupt switch from peak frown to smile or clear() must stay C1 continuous (no 1-frame snap to 0).
  const layer=new ExpressionLayer(0,()=>0.95);
  const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  layer.trigger('frown',0.1,1,'manual');
  for(let i=1;i<=36;i++)layer.apply(base,0.1+i/60,false,out);
  const peakBrow=out[ARKIT_INDEX.browDownLeft];
  assert.ok(peakBrow>0.85,`frown reaches full brow peak (${peakBrow})`);

  // Hard clear mid-frown: next 16 ms frame smoothly starts decaying instead of snapping from ~1.0 to 0.
  layer.clear();
  let prevBrow=peakBrow,maxDrop=0;
  for(let i=1;i<=30;i++){
    layer.apply(base,0.7+i/60,false,out);
    maxDrop=Math.max(maxDrop,Math.abs(out[ARKIT_INDEX.browDownLeft]-prevBrow));
    prevBrow=out[ARKIT_INDEX.browDownLeft];
  }
  assert.ok(maxDrop<0.22,`brow relaxes smoothly without pop (maxDrop=${maxDrop.toFixed(3)})`);
  assert.ok(out[ARKIT_INDEX.browDownLeft]<0.08,'brow settles near neutral within 0.5 s');

  // look_left -> look_right replacement smoothly transitions eyeLookOutLeft without teleporting.
  layer.trigger('look_left',2.0,1,'manual');
  for(let i=1;i<=36;i++)layer.apply(base,2.0+i/60,false,out);
  const beforeSwitch=out[ARKIT_INDEX.eyeLookOutLeft];
  assert.ok(beforeSwitch>0.45);
  layer.trigger('look_right',2.61,1,'manual');
  layer.apply(base,2.61+1/60,false,out);
  assert.ok(out[ARKIT_INDEX.eyeLookOutLeft]>beforeSwitch*0.45,'gaze switch carries smooth inertia instead of snapping to 0');
  for(let i=2;i<=20;i++)layer.apply(base,2.61+i/60,false,out);
  assert.ok(out[ARKIT_INDEX.eyeLookOutLeft]<0.04&&out[ARKIT_INDEX.eyeLookInLeft]>0.35,'eye finishes turning right');

  // Speech articulation channels pass through with zero lag while inertializer is active.
  const inert=new FaceInertializer();
  const raw=new Float32Array(ARKIT_COUNT),res=new Float32Array(ARKIT_COUNT);
  raw[ARKIT_INDEX.jawOpen]=0.1;raw[ARKIT_INDEX.browDownLeft]=0.9;
  inert.step(raw,0.016,res,{transition:false,speaking:true,base:raw});
  raw[ARKIT_INDEX.jawOpen]=0.72;raw[ARKIT_INDEX.browDownLeft]=0.0;
  inert.step(raw,0.016,res,{transition:true,speaking:true,base:raw});
  assert.equal(res[ARKIT_INDEX.jawOpen],raw[ARKIT_INDEX.jawOpen],'spoken jawOpen has zero lag');
  assert.ok(res[ARKIT_INDEX.browDownLeft]>0.6,'expressive brow transitions smoothly even on abrupt drop');
});

test('physiological blinks vary naturally in timing, depth and L/R micro-asymmetry, and couple with gaze shifts & eyelid pitch',()=>{
  const rng=lcg(2026);
  const intervals=Array.from({length:80},()=>sampleBlinkInterval(rng));
  assert.ok(intervals.some(s=>s<1.9),'includes quick natural follow-up blinks');
  assert.ok(intervals.some(s=>s>4.8),'includes longer focused gaze holds');
  assert.ok(sampleBlinkInterval(()=>0.5,'sleepy')>sampleBlinkInterval(()=>0.5,null));

  // 45 s idle simulation: full blinks, soft incomplete blinks, subtle L/R asymmetry, microsaccades, idle facial habits.
  const layer=new ExpressionLayer(0,lcg(77),{idlePatrol:true});
  const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  let sawFullBlink=false,sawSoftBlink=false,sawAsym=false,sawHabit=false;
  let inBlink=false,blinkPeak=0;
  for(let i=1;i<=45*60;i++){
    const t=i/60;
    layer.apply(base,t,false,out);
    const l=out[ARKIT_INDEX.eyeBlinkLeft],r=out[ARKIT_INDEX.eyeBlinkRight];
    const peak=Math.max(l,r);
    if(Math.abs(l-r)>0.008&&Math.abs(l-r)<0.12&&peak>0.25)sawAsym=true;
    if(layer.activeNames.some(n=>n.startsWith('idle_')))sawHabit=true;
    assert.equal(out[ARKIT_INDEX.jawOpen],0,'idle facial micro-habits never open jaw like silent muttering');
    assert.equal(out[ARKIT_INDEX.mouthPucker],0,'idle facial micro-habits never pucker mouth');
    if(peak>0.35){inBlink=true;blinkPeak=Math.max(blinkPeak,peak);}
    else if(inBlink){
      if(blinkPeak>=0.90)sawFullBlink=true;
      else if(blinkPeak>=0.50&&blinkPeak<0.88)sawSoftBlink=true;
      inBlink=false;blinkPeak=0;
    }
  }
  assert.ok(sawFullBlink,'natural full blinks reach >= 0.90 without being damped flat');
  assert.ok(sawSoftBlink,'includes natural soft/incomplete blinks');
  assert.ok(sawAsym,'left and right eyelids have subtle physiological micro-asymmetry');
  assert.ok(sawHabit,'calm idle plays subtle non-repeating facial micro-habits');

  // Steady fixation exhibits subtle microsaccades instead of frozen eyeballs.
  const fixLayer=new ExpressionLayer(0,lcg(99),{idlePatrol:false});
  const fixCenter={layer:'social_gaze',attention:'listen',gazeTarget:{yaw:0,pitch:0,roll:0}};
  let minEyeX=Infinity,maxEyeX=-Infinity;
  for(let i=1;i<=240;i++){
    fixLayer.apply(base,i/60,false,out,1,fixCenter);
    const ex=out[ARKIT_INDEX.eyeLookOutLeft]-out[ARKIT_INDEX.eyeLookInLeft];
    minEyeX=Math.min(minEyeX,ex);maxEyeX=Math.max(maxEyeX,ex);
  }
  // Watching a face: small saccades between the eyes and mouth (about ±0.045) plus microsaccades, never big swings.
  assert.ok(maxEyeX-minEyeX>0.05&&maxEyeX-minEyeX<0.2,
    `steady gaze scans the face with small saccades (span=${(maxEyeX-minEyeX).toFixed(3)})`);

  // Gaze-shift blink + downward/upward eyelid-gaze coupling.
  const gLayer=new ExpressionLayer(0,()=>0.4,{idlePatrol:false});
  const lookDown={layer:'social_gaze',attention:'listen',gazeTarget:{yaw:0,pitch:0.32,roll:0}};
  for(let i=1;i<=30;i++)gLayer.apply(base,i/60,false,out,1,lookDown);
  assert.ok(out[ARKIT_INDEX.eyeBlinkLeft]>0.05&&out[ARKIT_INDEX.eyeBlinkLeft]<=0.23,
    `looking down subtly lowers upper eyelid (${out[ARKIT_INDEX.eyeBlinkLeft].toFixed(3)})`);

  const lookUp={layer:'social_gaze',attention:'listen',gazeTarget:{yaw:0,pitch:-0.32,roll:0}};
  for(let i=1;i<=35;i++)gLayer.apply(base,0.5+i/60,false,out,1,lookUp);
  assert.ok(out[ARKIT_INDEX.eyeWideLeft]>0.05&&out[ARKIT_INDEX.browOuterUpLeft]>0.05,
    'looking up gently lifts upper eyelid and brows');

  // Sharp gaze jump triggers a gaze-shift blink (and respects cooldown).
  const lookRight={layer:'social_gaze',attention:'listen',gazeTarget:{yaw:-0.45,pitch:0,roll:0}};
  let firedGazeBlink=false;
  for(let i=1;i<=12;i++){
    gLayer.apply(base,1.6+i/60,false,out,1,lookRight);  // past the cooldown of the blink the look-up jump may evoke
    if(gLayer.activeNames.some(n=>n.includes('blink')))firedGazeBlink=true;
  }
  assert.ok(firedGazeBlink,'sharp gaze/head shift naturally evokes a gaze-shift blink');
});

test('the restrained mouth opens a little less but keeps b/p/m sealed and rounding intact',()=>{
  const w=new Float32Array(ARKIT_COUNT);
  w[ARKIT_INDEX.jawOpen]=0.5;w[ARKIT_INDEX.mouthClose]=0.2;w[ARKIT_INDEX.mouthFunnel]=0.3;
  w[ARKIT_INDEX.mouthPressLeft]=0.4;w[ARKIT_INDEX.mouthLowerDownLeft]=0.4;
  restrainMouth(w,DEMEANOR_MOUTH.restrained);
  assert.ok(Math.abs(w[ARKIT_INDEX.jawOpen]-w[ARKIT_INDEX.mouthClose]-0.27)<1e-6,'the opening shrinks to 90%');
  assert.ok(Math.abs(w[ARKIT_INDEX.mouthLowerDownLeft]-0.38)<1e-6,'lips shrink half as much');
  assert.ok(Math.abs(w[ARKIT_INDEX.mouthFunnel]-0.3)<1e-6&&Math.abs(w[ARKIT_INDEX.mouthPressLeft]-0.4)<1e-6);
  const sealed=new Float32Array(ARKIT_COUNT);
  sealed[ARKIT_INDEX.jawOpen]=sealed[ARKIT_INDEX.mouthClose]=0.17;
  restrainMouth(sealed,DEMEANOR_MOUTH.restrained);
  assert.equal(sealed[ARKIT_INDEX.jawOpen],sealed[ARKIT_INDEX.mouthClose]);
  const same=new Float32Array(ARKIT_COUNT).fill(0.4);
  restrainMouth(same,DEMEANOR_MOUTH.lively);
  assert.ok(same.every(v=>Math.abs(v-0.4)<1e-6));
});

/** Plays a reply through the timeline like the workbench does: voice 0–1 s, a 0.9 s breath, voice 1.9–2.9 s. */
function playReply(style,{stopAt=null,mood=null,until=4}={}){
  const timeline=new FaceTimeline();
  const voiced=frame=>frame<30||(frame>=57&&frame<87);
  const fill=(frame,index)=>index===24&&voiced(frame)?Math.round(255*(0.32+0.16*Math.sin(frame))):0;
  timeline.add(decodeFaceFrames({type:'face_frames',robot_id:'annie-a',conversation_id:'turn-a',stream_epoch:1,seq:1,
    start_sample:0,sample_rate:24000,fps:30,frame_count:90,layout:'arkit52',encoding:'u8',final:true,
    weights:Buffer.from(Array.from({length:90*ARKIT_COUNT},(_,i)=>fill(Math.floor(i/ARKIT_COUNT),i%ARKIT_COUNT))).toString('base64')}),0);
  const layer=new ExpressionLayer(0,()=>0.3,{demeanor:style});
  const sample=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  const trace=[];
  for(let t=0;t<until;t+=1/60){
    if(stopAt!==null&&t>=stopAt&&timeline.stoppedAt===null)timeline.stop(streamKey('turn-a',1),Math.round(t*24000));
    const cursor=t*24000;
    sample.fill(0);
    const speaking=timeline.sample(cursor,sample)==='active';
    if(speaking)restrainMouth(sample,DEMEANOR_MOUTH[style]);
    const ahead=speaking?timeline.lookahead(cursor):null;
    const speech={silentAhead:ahead?.silentS??0,until:ahead?.until??(timeline.final&&timeline.stoppedAt===null?'end':'unknown'),
      interrupted:timeline.stoppedAt!==null,mood};
    const head=layer.apply(sample,t,speaking,out,1.15,undefined,speech);
    trace.push({t,speaking,head:{...head},out:out.slice(),active:layer.activeNames});
  }
  return trace;
}
const at=(trace,t)=>trace.reduce((best,row)=>Math.abs(row.t-t)<Math.abs(best.t-t)?row:best);
const seenIn=(trace,from,to,name)=>trace.some(row=>row.t>=from&&row.t<to&&row.active.includes(name));

test('a breath between sentences lowers the eyes and lids, then she looks up just before the next sentence',()=>{
  const trace=playReply('restrained');
  const before=at(trace,0.95),pause=at(trace,1.62),resumed=at(trace,1.95);
  const down=row=>row.out[ARKIT_INDEX.eyeLookDownLeft];
  assert.ok(down(pause)>0.18,`eyes lowered during the breath (${down(pause).toFixed(3)})`);
  assert.ok(pause.out[ARKIT_INDEX.eyeBlinkLeft]>0.15&&pause.out[ARKIT_INDEX.eyeBlinkLeft]<0.4,'lids follow, eyes stay open');
  assert.ok(pause.head.pitch-before.head.pitch>0.015,'the head dips a little');
  assert.ok(seenIn(trace,1.0,1.4,'deep_blink'),'a slow deep blink at the start of the breath');
  assert.ok(seenIn(trace,1.62,1.9,'speak_lift'),'looks up (brows lift) before speaking again');
  assert.ok(down(resumed)<down(pause)*0.5,'eyes are back on the listener when the sentence starts');
  const blink=trace.find(row=>row.active.includes('deep_blink'));
  const blinkEnd=trace.findLast(row=>row.active.includes('deep_blink'));
  assert.ok(blinkEnd.t-blink.t>0.33&&blinkEnd.t-blink.t<0.5,`deep blink lasts ~0.4 s (${(blinkEnd.t-blink.t).toFixed(2)})`);
  // The lively style keeps the old behaviour: no breath gesture.
  const lively=playReply('lively');
  assert.ok(at(lively,1.62).out[ARKIT_INDEX.eyeLookDownLeft]<0.08);
  assert.ok(!seenIn(lively,0,4,'speak_lift')&&!seenIn(lively,0,4,'deep_blink'));
});

test('a finished reply leaves a short smile; an interrupted one does not; a sad one only relaxes',()=>{
  const done=playReply('restrained');
  assert.ok(seenIn(done,2.9,3.2,'afterglow_smile'));
  const smile=at(done,3.4).out[ARKIT_INDEX.mouthSmileLeft];
  assert.ok(smile>0.15&&smile<0.4,`lingering smile (${smile.toFixed(3)})`);
  assert.ok(at(done,3.99).out[ARKIT_INDEX.mouthSmileLeft]<smile,'and it fades');
  const cut=playReply('restrained',{stopAt:2.4});
  assert.ok(!seenIn(cut,2.3,4,'afterglow_smile')&&!seenIn(cut,2.3,4,'afterglow_soft'),'no smile after a barge-in');
  const sad=playReply('restrained',{mood:'sad'});
  assert.ok(seenIn(sad,2.9,3.2,'afterglow_soft')&&!seenIn(sad,2.9,4,'afterglow_smile'));
  assert.ok(!seenIn(playReply('lively'),2.9,4,'afterglow_smile'));
});

test('restrained: no blink in the middle of an open syllable, the eyelids rest slightly lower, the head moves less',()=>{
  const run=(style,closedFrom)=>{
    const layer=new ExpressionLayer(0,()=>0.3,{demeanor:style}),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
    let firstBlink=null;
    for(let t=0;t<4.5;t+=1/60){
      const closed=t>=closedFrom&&t<closedFrom+0.15;
      base[ARKIT_INDEX.jawOpen]=closed?0:0.4;
      layer.apply(base,t,true,out,1.15,undefined,{silentAhead:0,until:'voice',interrupted:false,mood:null});
      if(firstBlink===null&&layer.activeNames.some(name=>name.includes('blink')))firstBlink=t;
    }
    return firstBlink;
  };
  // The natural blink is due at ~2.46 s.
  assert.ok(run('lively',9)<2.5);
  const waited=run('restrained',2.8);
  assert.ok(waited>=2.79&&waited<2.85,`blinks when the lips close (${waited})`);
  const overdue=run('restrained',9);
  assert.ok(overdue>3.6&&overdue<3.75,`never waits more than 1.2 s (${overdue})`);

  const idle=style=>{
    const layer=new ExpressionLayer(0,()=>0.3,{demeanor:style}),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
    for(let t=0;t<=1;t+=1/60)layer.apply(base,t,false,out,1.15);
    return out[ARKIT_INDEX.eyeBlinkLeft];
  };
  assert.ok(Math.abs(idle('restrained')-0.1)<0.02&&idle('lively')<0.02);

  const tilt=style=>{
    const layer=new ExpressionLayer(0,()=>0.3,{demeanor:style}),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
    layer.trigger('tilt_left',0,1,'manual');
    let peak=0;
    for(let t=0;t<1.8;t+=1/60)peak=Math.max(peak,layer.apply(base,t,false,out,1.15).roll);
    return peak;
  };
  assert.ok(tilt('restrained')<tilt('lively')*0.8,'commanded head moves are smaller and slower');
});
