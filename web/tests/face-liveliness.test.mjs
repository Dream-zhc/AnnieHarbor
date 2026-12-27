import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX,decodeFaceFrames,FaceTimeline} from '../src/face-frames.ts';
import {DEMEANOR_MOUTH,ExpressionLayer,restrainMouth,restrainSpeechSmile} from '../src/face-rig.ts';
import {AliveEngine} from '../src/face-perception.ts';

/** The reply's frames as face_frames chunks of at most 90 frames (3 s), like the sidecar sends them. */
const chunks=jaw=>Array.from({length:Math.ceil(jaw.length/90)},(_,k)=>{
  const part=jaw.slice(k*90,k*90+90);
  return decodeFaceFrames({type:'face_frames',robot_id:'annie-b',conversation_id:'turn-b',stream_epoch:1,seq:k+1,
    start_sample:k*90*800,sample_rate:24000,fps:30,frame_count:part.length,layout:'arkit52',encoding:'u8',
    final:(k+1)*90>=jaw.length,weights:Buffer.from(Array.from({length:part.length*ARKIT_COUNT},(_,i)=>
      i%ARKIT_COUNT===ARKIT_INDEX.jawOpen?Math.round(255*part[Math.floor(i/ARKIT_COUNT)]):0)).toString('base64')});
});
const frames=jaw=>chunks(jaw)[0];

/** Voice 0–1 s, a 0.9 s pause, voice 1.9–2.9 s; `loud` frames open twice as wide (a stressed syllable). */
function reply(loud=new Set()){
  return Array.from({length:90},(_,frame)=>{
    const voiced=frame<30||(frame>=57&&frame<87);
    if(!voiced)return 0;
    const syllable=0.18+0.17*Math.max(0,Math.sin(frame*Math.PI/4));
    return loud.has(frame)?Math.min(1,syllable*2.2):syllable;
  });
}

function play(style,jaw,{until=3.5,accents=true}={}){
  const timeline=new FaceTimeline();
  for(const chunk of chunks(jaw))timeline.add(chunk,0);
  const layer=new ExpressionLayer(0,()=>0.3,{demeanor:style});
  const sample=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  const trace=[];
  for(let t=0;t<until;t+=1/60){
    const cursor=t*24000;
    sample.fill(0);
    const speaking=timeline.sample(cursor,sample)==='active';
    if(speaking)restrainMouth(sample,DEMEANOR_MOUTH[style]);
    const ahead=speaking?timeline.lookahead(cursor):null;
    const speech={silentAhead:ahead?.silentS??0,until:ahead?.until??'end',interrupted:false,mood:null,
      accents:accents&&ahead?timeline.accents(cursor):undefined};
    const head=layer.apply(sample,t,speaking,out,1.15,undefined,speech);
    trace.push({t,speaking,head:{...head},out:out.slice(),active:layer.activeNames,jaw:sample[ARKIT_INDEX.jawOpen],
      breath:layer.breathLift});
  }
  return trace;
}
const at=(trace,t)=>trace.reduce((best,row)=>Math.abs(row.t-t)<Math.abs(best.t-t)?row:best);
const first=(trace,name)=>trace.find(row=>row.active.includes(name));

test('before the next sentence she takes a breath: lips part, nostrils widen, chin lifts, then the voice takes the mouth',()=>{
  for(const style of ['restrained','lively']){
    const trace=play(style,reply());
    const inhale=first(trace,'inhale');
    assert.ok(inhale&&inhale.t>1.4&&inhale.t<1.85,`${style}: inhale starts ~0.4 s before the second sentence (${inhale?.t.toFixed(2)})`);
    const breath=trace.filter(row=>row.t>inhale.t+0.15&&row.t<1.88);
    assert.ok(breath.some(row=>row.out[ARKIT_INDEX.jawOpen]>0.03),`${style}: lips part during the inhale`);
    assert.ok(breath.some(row=>row.out[ARKIT_INDEX.noseSneerLeft]>0.03),`${style}: nostrils widen`);
    assert.ok(trace.filter(row=>row.active.includes('inhale')).length<60,'one breath, not a held pose');
    // Once the voice starts, the mouth is the voice's alone.
    for(const row of trace.filter(row=>row.t>1.95&&row.t<2.3))assert.ok(Math.abs(row.out[ARKIT_INDEX.jawOpen]-row.jaw)<0.02);
  }
  // No inhale inside running speech.
  assert.ok(!play('restrained',reply()).some(row=>row.t<1.2&&row.active.includes('inhale')));
});

test('the timeline finds stressed syllables ahead, and she nods or lifts her brows just before them',()=>{
  const jaw=reply(new Set([66]));
  const timeline=new FaceTimeline();
  timeline.add(frames(jaw),0);
  const cursor=Math.round(2.0*24000);
  const ahead=timeline.accents(cursor);
  const loud=ahead.find(item=>Math.abs(item.inS-(66/30-2.0))<0.02);
  assert.ok(loud&&loud.strength>1.5,`the loud syllable stands out (${loud?.strength.toFixed(2)})`);
  assert.ok(ahead.filter(item=>item!==loud).every(item=>item.strength<1.3),'ordinary syllables do not');
  const trace=play('lively',jaw);
  const peakAt=66/30;
  const beat=trace.find(row=>row.t>1.95&&(row.active.includes('speech_nod')||row.active.includes('brow_flash')));
  assert.ok(beat&&beat.t<peakAt&&peakAt-beat.t<0.5,`the beat starts just before the stressed syllable (${beat?.t.toFixed(2)} vs ${peakAt.toFixed(2)})`);
  if(beat.active.includes('speech_nod')){
    // The head is lowest close to the syllable, not long after it.
    const nod=trace.filter(row=>row.t>beat.t&&row.t<beat.t+1.2);
    const lowest=nod.reduce((a,b)=>b.head.pitch>a.head.pitch?b:a);
    assert.ok(Math.abs(lowest.t-peakAt)<0.2,`nod bottom at ${lowest.t.toFixed(2)} vs syllable ${peakAt.toFixed(2)}`);
    assert.ok(lowest.head.pitch-at(trace,beat.t).head.pitch>0.03,'a visible nod (over ~2°)');
  }
  // Without a stressed syllable, mid-phrase beats do not fire at random.
  const plain=play('lively',reply());
  assert.ok(!plain.some(row=>row.t>2.05&&row.t<2.9&&(row.active.includes('brow_flash'))));
});

test('when her head nods or sways without a target, her eyes counter-rotate and stay put',()=>{
  const layer=new ExpressionLayer(0,()=>0.5),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  let rest=0;
  for(let t=0;t<2;t+=1/60){layer.apply(base,t,false,out);rest=out[ARKIT_INDEX.eyeLookUpLeft]-out[ARKIT_INDEX.eyeLookDownLeft];}
  layer.trigger('nod',2);
  let deepest={pitch:0,eyes:0};
  for(let t=2;t<2.9;t+=1/60){
    const head=layer.apply(base,t,false,out);
    const eyes=out[ARKIT_INDEX.eyeLookUpLeft]-out[ARKIT_INDEX.eyeLookDownLeft];
    if(head.pitch>deepest.pitch)deepest={pitch:head.pitch,eyes};
  }
  assert.ok(deepest.pitch>0.12,'the head nods down');
  assert.ok(deepest.eyes-rest>0.8*1.25*0.9*deepest.pitch*0.8,
    `the eyes look up by about as much as the head went down (${(deepest.eyes-rest).toFixed(3)} for ${deepest.pitch.toFixed(3)} rad)`);
});

test('her eyes converge on a near person and relax to parallel when nobody is there',()=>{
  const run=(speaking,social)=>{
    const layer=new ExpressionLayer(0,()=>0.5),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
    for(let t=0;t<2.5;t+=1/60)layer.apply(base,t,speaking,out,1,undefined,undefined,social);
    return Math.min(out[ARKIT_INDEX.eyeLookInLeft],out[ARKIT_INDEX.eyeLookInRight]);
  };
  const idle=run(false,null),talking=run(true,null),near=run(false,{weights:{},distance:0.5}),far=run(false,{weights:{},distance:2});
  assert.ok(idle<0.02,`almost parallel alone (${idle.toFixed(3)})`);
  assert.ok(talking>0.04&&talking<0.06,`talking to someone ~0.9 m away (${talking.toFixed(3)})`);
  assert.ok(near>0.08&&near<=0.1,`0.5 m converges more (${near.toFixed(3)})`);
  assert.ok(far<talking,'2 m converges less');
});

test('a social smile from the camera lifts the mouth corners even while she talks, but never her jaw',()=>{
  const layer=new ExpressionLayer(0,()=>0.5),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  base[ARKIT_INDEX.jawOpen]=0.3;
  const social={weights:{mouthSmileLeft:0.4,mouthSmileRight:0.4,jawOpen:0.5,mouthFunnel:0.4,browInnerUp:0.2},head:{roll:0.05},distance:0.8};
  for(let t=0;t<1;t+=1/60)layer.apply(base,t,true,out,1,undefined,undefined,social);
  assert.ok(out[ARKIT_INDEX.mouthSmileLeft]>0.35);
  assert.ok(Math.abs(out[ARKIT_INDEX.jawOpen]-0.3)<0.02&&out[ARKIT_INDEX.mouthFunnel]<0.02);
  assert.ok(out[ARKIT_INDEX.browInnerUp]>0.15);
});

/** Where both eyes point together (vergence cancels out): x>0 her left, y>0 up. */
const gazeOf=out=>({x:((out[ARKIT_INDEX.eyeLookOutLeft]-out[ARKIT_INDEX.eyeLookInLeft])+
  (out[ARKIT_INDEX.eyeLookInRight]-out[ARKIT_INDEX.eyeLookOutRight]))/2,
  y:(out[ARKIT_INDEX.eyeLookUpLeft]-out[ARKIT_INDEX.eyeLookDownLeft])});

test('listening scans the face without a timer pulling her off the speaker',()=>{
  let seed=7;const random=()=>(seed=(seed*16807)%2147483647)/2147483647;
  const layer=new ExpressionLayer(0,random,{demeanor:'natural'}),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  const person={layer:'social_gaze',attention:'listen',gazeTarget:{yaw:0,pitch:0,roll:0}};
  const xs=[];
  for(let t=0;t<30;t+=1/60){layer.apply(base,t,false,out,1,person);xs.push({t,...gazeOf(out)});}
  // Saccades: the gaze settles on a few distinct points rather than drifting or staring at one.
  const settled=xs.filter((row,i)=>i>0&&Math.abs(row.x-xs[i-1].x)<0.002);
  const points=new Set(settled.map(row=>Math.round(row.x/0.03)));
  assert.ok(points.size>=3,`several fixation points (${points.size})`);
  assert.ok(xs.every(({x,y})=>Math.abs(x)<0.2&&Math.abs(y)<0.18),'no unrelated look-away in 30 s');
  assert.ok(xs.some(({y})=>y< -0.06),'still shifts down toward the speaker’s mouth');
});

test('a long known pause draws the eyes down, a syllable gap or a phrase start never sends them away',()=>{
  for(const style of ['natural','restrained']){
    const jaw=Array.from({length:30*14},(_,frame)=>{
      const inPhrase=frame%60;
      const longPause=frame>=90&&frame<120||frame>=270&&frame<300;
      return !longPause&&inPhrase<45?0.2+0.18*Math.max(0,Math.sin(frame*Math.PI/4)):0;
    });
    const trace=play(style,jaw,{until:14});
    for(const t of [3.35,9.35]){
      assert.ok(gazeOf(at(trace,t).out).y< -0.19,'lower during a known one-second pause');
      assert.ok(at(trace,t+0.45).breath>0.55,'inhale reaches the upper body before voice');
    }
    for(const t of [1.75,4.1,5.75,7.75,10.1,11.75,13.75]){
      const {x,y}=gazeOf(at(trace,t).out);
      assert.ok(Math.hypot(x,y)<0.17,'keeps contact at '+t+' s');
    }
  }
});

test('natural tracking starts with the eyes, shares the angle with the neck and keeps the same target on handoff',()=>{
  const layer=new ExpressionLayer(0,()=>0.45,{demeanor:'natural'});
  const base=new Float32Array(ARKIT_COUNT),out=base.slice();
  const run=(i,yaw,speaking=false)=>{
    const head=layer.apply(base,i/60,speaking,out,1,{layer:speaking?'speaking':'social_gaze',
      attention:speaking?'answer':'listen',gazeTarget:{yaw,pitch:0,roll:0}});
    return {head:head.yaw,x:gazeOf(out).x};
  };
  const frames=Array.from({length:240},(_,i)=>run(i,i<150?0.38:-0.38,i>=90&&i<150));
  assert.ok(frames[5].x>0.25&&Math.abs(frames[5].head)<0.01);
  for(const i of [85,112,144,235]){
    const {x,head}=frames[i],yaw=i<150?0.38:-0.38;
    assert.ok(head/yaw>0.66&&head/yaw<0.86,'neck leaves a share for the eyes');
    assert.ok(Math.abs(head+x/1.9-yaw)<0.045,'gaze on target while talking or listening');
  }
  assert.ok(frames[155].x< -0.2&&frames[155].head>0.2,'eyes lead on reversal too');
});

test('vertical refocus leads with the eyes, then holds the new target with the neck',()=>{
  const layer=new ExpressionLayer(0,()=>0.45,{demeanor:'natural'});
  const base=new Float32Array(ARKIT_COUNT),out=base.slice();
  for(let i=0;i<200;i++){
    const pitch=i<100?0.24:-0.24;
    const head=layer.apply(base,i/60,false,out,1,{layer:'social_gaze',attention:'listen',
      gazeTarget:{yaw:0,pitch,roll:0}});
    const y=gazeOf(out).y;
    if(i===5)assert.ok(y< -0.16&&Math.abs(head.pitch)<0.01);
    if(i===105)assert.ok(y>0.16&&head.pitch>0.14);
    if(i===95||i===195)assert.ok(Math.abs(head.pitch-y/1.9-pitch)<0.04);
  }
});

test('a stranger gets a curious look, then a small smile; not when they look upset, not for a sound alone',()=>{
  let brows=[];
  function smile(person,sound=false,weights={}){
    const alive=new AliveEngine(0,()=>0.5),layer=new ExpressionLayer(0,()=>0.5,{demeanor:'natural'});
    const base=new Float32Array(ARKIT_COUNT),out=base.slice();
    if(sound)alive.simulate('sound',0);
    alive.gloomy=(weights.mouthFrownRight??0)>0;
    brows=[];
    return Array.from({length:360},(_,i)=>{
      const directive=alive.step(i/60,{speaking:false,hasManual:false,hasCloud:false,
        perceptionEnabled:true,idlePatrol:true,previewYaw:person?0.15:null});
      layer.apply(base,i/60,false,out,1,directive,undefined,{weights});
      brows.push(out[ARKIT_INDEX.browInnerUp]);
      return out[ARKIT_INDEX.mouthSmileLeft];
    });
  }
  const arrival=smile(true);
  assert.ok(Math.max(...brows.slice(0,90))>0.2,'first the brows: who is this?');
  assert.ok(Math.max(...arrival.slice(0,100))<0.06&&Math.max(...arrival.slice(110,240))>0.2,'then a smile while they are still there');
  assert.ok(arrival[359]<arrival[200]*0.5,'which fades to a trace, not to a held grin');
  assert.ok(Math.max(...smile(false))<0.01);
  assert.ok(Math.max(...smile(false,true))<0.06,'a sound is not a person');
  assert.ok(Math.max(...smile(true,false,{mouthFrownRight:0.2}))<0.06,'no greeting smile at someone upset');
});

test('natural feedback has full articulation and stops preparing an interrupted phrase',()=>{
  const layer=new ExpressionLayer(0,()=>0.5,{demeanor:'natural'});
  assert.equal(DEMEANOR_MOUTH.natural,1);
  const base=new Float32Array(ARKIT_COUNT),out=base.slice();
  for(let i=0;i<150;i++){
    const speaking=i<55;
    layer.apply(base,i/60,speaking,out,1,{layer:speaking?'speaking':'social_gaze',
      attention:speaking?'answer':'listen',gazeTarget:{yaw:0,pitch:0,roll:0}},
      {silentAhead:1.1-i/60,until:speaking?'voice':'unknown',interrupted:!speaking});
    if(i===54)assert.ok(layer.breathLift>0.45);
    if(i>=55)assert.ok(!layer.activeNames.includes('inhale'));
    if(i>=68)assert.ok(out[ARKIT_INDEX.jawOpen]<0.01,'releases the lips after an interrupted breath');
    if(i>72){
      assert.ok(Math.abs(gazeOf(out).y)<0.15);
      assert.ok(!layer.activeNames.includes('afterglow_smile'));
    }
  }
});

test('a listening nod is not stacked on a nod already playing, and a social smile does not add onto the afterglow',()=>{
  const layer=new ExpressionLayer(0,()=>0.5),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  layer.trigger('nod',1,1,'cloud');
  const listenNod={layer:'social_gaze',attention:'listen',gazeTarget:{yaw:0,pitch:0,roll:0},triggerClip:'listen_nod'};
  layer.apply(base,1.2,false,out,1,listenNod);
  assert.ok(!layer.activeNames.includes('listen_nod'),'the second nod is skipped');
  layer.apply(base,3,false,out,1,listenNod);
  assert.ok(layer.activeNames.includes('listen_nod'),'a later one plays');
  const smiling=new ExpressionLayer(0,()=>0.5);
  smiling.trigger('afterglow_smile',0,1,'auto');
  const social={weights:{mouthSmileLeft:0.3,mouthSmileRight:0.3},distance:null};
  smiling.apply(base,0.6,false,out,1,undefined,undefined,social);
  assert.ok(out[ARKIT_INDEX.mouthSmileLeft]<0.31,`max, not sum (${out[ARKIT_INDEX.mouthSmileLeft].toFixed(2)})`);
});

test('a thinking glance looks up and a little aside, not an eye roll, and is not doubled',()=>{
  const layer=new ExpressionLayer(0,()=>0.5),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  layer.trigger('glance_up',0,1,'cloud');
  const thinking={layer:'social_gaze',attention:'think',attentionAge:0.5,gazeTarget:{yaw:0,pitch:0,roll:0}};
  let up=0,aside=0;
  for(let t=0;t<0.7;t+=1/60){
    layer.apply(base,t,false,out,1,thinking);
    up=Math.max(up,out[ARKIT_INDEX.eyeLookUpLeft]);aside=Math.max(aside,out[ARKIT_INDEX.eyeLookOutLeft]);
  }
  assert.ok(up>0.25&&up<0.5,`up about 15° (${up.toFixed(2)})`);
  assert.ok(aside>0.1,`and slightly to one side (${aside.toFixed(2)})`);
});

test('while talking the mouth corners do not grin on every syllable unless the line is happy',()=>{
  const smile=(style,mood)=>{
    const w=new Float32Array(ARKIT_COUNT);w[ARKIT_INDEX.mouthSmileLeft]=0.6;w[ARKIT_INDEX.mouthSmileRight]=0.6;
    w[ARKIT_INDEX.jawOpen]=0.5;
    restrainSpeechSmile(w,style,mood);
    assert.equal(w[ARKIT_INDEX.jawOpen],0.5,'the jaw is untouched');
    return w[ARKIT_INDEX.mouthSmileLeft];
  };
  assert.ok(Math.abs(smile('restrained',null)-0.27)<0.01,'restrained, neutral: less than half');
  assert.ok(Math.abs(smile('lively',null)-0.42)<0.01,'lively, neutral: about two thirds');
  assert.ok(smile('restrained','excited')>0.5&&smile('lively','喜')>0.5,'a happy line keeps its smile');
  assert.ok(smile('restrained','sad')<0.2,'a sad line hardly smiles');
});
