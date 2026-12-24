// 活人感的长时统计回归：把感知仲裁、共情回应和动作层按工作台的顺序连起来跑几分钟（固定随机种子），
// 指标对照人的范围（眨眼频率与间隔离散度、看人的比例、视线跳动、头动跃变、表情冲突与顶格）。
// 离线评估脚本里的同类场景用真实回复跑过，这里用合成的说话帧守住回归。
import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX,decodeFaceFrames,FaceTimeline} from '../src/face-frames.ts';
import {DEMEANOR_MOUTH,ExpressionLayer,restrainMouth,restrainSpeechSmile} from '../src/face-rig.ts';
import {AliveEngine} from '../src/face-perception.ts';
import {CoExpression,parseFaceUser} from '../src/face-coexpression.ts';

const FPS=60,ROOM='roomv3',ROBOT='annie-b';
const rng=seed=>()=>(seed=(seed*48271)%2147483647)/2147483647;

/** 一段合成回复的帧：每 2 s 一句，短停顿和整秒换气交替，音节开合起伏。 */
function replyChunks(seconds,key){
  const jaw=Array.from({length:Math.round(seconds*30)},(_,frame)=>
    frame%60<(frame%120<60?45:30)?0.18+0.2*Math.max(0,Math.sin(frame*Math.PI/4)):0);
  return Array.from({length:Math.ceil(jaw.length/90)},(_,k)=>{
    const part=jaw.slice(k*90,k*90+90);
    return decodeFaceFrames({type:'face_frames',robot_id:ROBOT,conversation_id:key,stream_epoch:1,seq:k+1,
      start_sample:k*90*800,sample_rate:24000,fps:30,frame_count:part.length,layout:'arkit52',encoding:'u8',
      final:(k+1)*90>=jaw.length,weights:Buffer.from(Array.from({length:part.length*ARKIT_COUNT},(_,i)=>
        i%ARKIT_COUNT===ARKIT_INDEX.jawOpen?Math.round(255*part[Math.floor(i/ARKIT_COUNT)]):0)).toString('base64')});
  });
}

/** 按场景跑：`person` 有人时的方位（可带检测抖动），`script(t)` 返回当时的对话阶段。 */
function run({seconds,person=null,jitter=0,script=()=>'active',replies=[],seed=3,style='natural'}){
  const random=rng(seed),noise=rng(seed+101);
  const alive=new AliveEngine(0,random),layer=new ExpressionLayer(0,random,{demeanor:style});
  const social=new CoExpression(),timeline=new FaceTimeline();
  const base=new Float32Array(ARKIT_COUNT),sample=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  const rows=[];let reply=null,nextReadout=0,nextVision=0,nextFace=0;
  for(let frame=0;frame<seconds*FPS;frame++){
    const t=frame/FPS,phase=script(t);
    const due=replies.find(r=>!r.started&&t>=r.at);
    if(due){due.started=true;reply={...due,T0:t+0.6};for(const chunk of replyChunks(due.seconds,`turn-${due.at}`))timeline.add(chunk,t*1000);}
    if(t>=nextReadout&&phase!=='offline'){
      const row={robot_id:ROBOT,generation:1,ready:true,state:'connected',wakeword:{enabled:true,state:'ACTIVE'},
        speech_active:phase==='user',speech_output:{state:'idle'}};
      if(phase==='think')row.response_id='r';
      if(phase==='followup')row.wakeword={enabled:true,state:'FOLLOWUP',deadline_remaining_ms:8000};
      alive.syncRealtime(row,t);nextReadout=t+0.1;
    }
    if(person!==null&&t>=nextVision){
      const yaw=person+(noise()+noise()+noise()-1.5)*jitter*2;
      alive.observeRoom('visualdata',{type:'vision.perception',kind:'face',tracks:[{x:0.5-yaw/0.68,y:0.45,w:0.24,h:0.3}]},t);
      nextVision=t+1/12;
    }
    if(person!==null&&t>=nextFace){
      const face=parseFaceUser({type:'face_user',room_id:ROOM,robot_id:ROBOT,faces:[{x:0.5-person/0.68,y:0.45,w:0.24,h:0.3,smile:0}]},ROOM,ROBOT,t);
      if(face!==undefined)social.ingest(face);
      nextFace=t+1/15;
    }
    let speaking=false,cursor=null;
    if(reply&&t>=reply.T0){
      cursor=(t-reply.T0)*24000;
      if(timeline.sample(cursor,sample)==='active')speaking=true;else if(cursor>reply.seconds*24000+24000)reply=null;
    }
    if(speaking){restrainMouth(sample,DEMEANOR_MOUTH[style]);restrainSpeechSmile(sample,style,null);}
    const ahead=speaking&&cursor!==null?timeline.lookahead(cursor):null;
    const speech=timeline.key?{silentAhead:ahead?.silentS??0,until:ahead?.until??(timeline.final?'end':'unknown'),
      interrupted:false,mood:null,accents:ahead?timeline.accents(cursor):undefined}:undefined;
    for(let i=0;i<ARKIT_COUNT;i++)base[i]=speaking?Math.min(1,sample[i]):base[i]*0.87;
    const directive=alive.step(t,{speaking,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true,maai:true});
    const head=layer.apply(base,t,speaking,out,1.15,directive,speech,social.step(t,1/FPS,speaking));
    rows.push({t,speaking,user:phase==='user',head:{...head},out:out.slice()});
  }
  return rows;
}

const blinkLevel=row=>(row.out[ARKIT_INDEX.eyeBlinkLeft]+row.out[ARKIT_INDEX.eyeBlinkRight])/2;
const gazeDeg=row=>({x:((row.out[ARKIT_INDEX.eyeLookOutLeft]-row.out[ARKIT_INDEX.eyeLookInLeft])+
  (row.out[ARKIT_INDEX.eyeLookInRight]-row.out[ARKIT_INDEX.eyeLookOutRight]))/2*30,
  y:(row.out[ARKIT_INDEX.eyeLookUpLeft]-row.out[ARKIT_INDEX.eyeLookDownLeft])*30});
function blinks(rows){
  const at=[];let armed=true;
  rows.forEach((row,i)=>{const b=blinkLevel(row);if(armed&&b>0.5){at.push(i/FPS);armed=false;}else if(b<0.2)armed=true;});
  return at;
}
/** 看着人的比例：头 + 眼的世界方向离人不超过 6°（眨眼的帧不算）。 */
function contact(rows,person){
  const open=rows.filter(row=>blinkLevel(row)<0.35);
  const on=open.filter(row=>{const g=gazeDeg(row);return Math.hypot(row.head.yaw*57.3+g.x-person*57.3,g.y)<6;});
  return on.length/open.length;
}
function saccadesPerMin(rows){
  let count=0,last=-1;
  for(let i=1;i<rows.length;i++){
    if(blinkLevel(rows[i])>0.35)continue;
    const a=gazeDeg(rows[i-1]),b=gazeDeg(rows[i]);
    if(Math.hypot(b.x-a.x,b.y-a.y)*FPS>40&&i-last>3){count++;last=i;}
  }
  return count/(rows.length/FPS)*60;
}

test('alone for three minutes: human blink statistics, no social expressions at nobody, no jumps',t=>{
  const rows=run({seconds:180,script:()=>'offline'});
  const at=blinks(rows),gaps=at.slice(1).map((v,i)=>v-at[i]);
  const mean=gaps.reduce((a,b)=>a+b,0)/gaps.length,cv=Math.sqrt(gaps.reduce((a,b)=>a+(b-mean)**2,0)/gaps.length)/mean;
  const perMin=at.length/3;
  t.diagnostic(`blinks ${perMin.toFixed(1)}/min, interval CV ${cv.toFixed(2)}`);
  assert.ok(perMin>=12&&perMin<=22,`about 15–20 blinks a minute at rest (${perMin.toFixed(1)})`);
  assert.ok(cv>0.35&&cv<1.2,`irregular like a person's, not a metronome (CV ${cv.toFixed(2)})`);
  const smile=Math.max(...rows.map(row=>row.out[ARKIT_INDEX.mouthSmileLeft]));
  const brow=Math.max(...rows.map(row=>row.out[ARKIT_INDEX.browInnerUp]));
  assert.ok(smile<0.12&&brow<0.3,`no smiling or brow-raising at nobody (smile ${smile.toFixed(2)}, brow ${brow.toFixed(2)})`);
  for(let i=1;i<rows.length;i++){
    const d=Math.max(Math.abs(rows[i].head.yaw-rows[i-1].head.yaw),Math.abs(rows[i].head.pitch-rows[i-1].head.pitch))*57.3*FPS;
    assert.ok(d<90,`head never jumps (${d.toFixed(0)}°/s at ${rows[i].t.toFixed(2)} s)`);
  }
});

test('with someone sitting there silently she looks at them about half the time, not a stare',t=>{
  const rows=run({seconds:120,person:0.05});
  const share=contact(rows.slice(5*FPS),0.05);
  t.diagnostic(`looking at the person ${Math.round(share*100)}%`);
  assert.ok(share>0.4&&share<0.8,`looks at the person ${Math.round(share*100)}% of the time`);
});

test('a jittery face detector does not make her eyes jitter',t=>{
  const calm=saccadesPerMin(run({seconds:90,person:0,script:()=>'user'}).slice(3*FPS));
  const jittery=saccadesPerMin(run({seconds:90,person:0,jitter:0.015,script:()=>'user'}).slice(3*FPS));
  t.diagnostic(`saccades ${calm.toFixed(0)}/min clean, ${jittery.toFixed(0)}/min with detection noise`);
  assert.ok(jittery<calm*1.25+5,`about as many saccades with ±1° detection noise (${jittery.toFixed(0)} vs ${calm.toFixed(0)} a minute)`);
});

for(const style of ['restrained','natural'])test(style+' conversation keeps eye contact between breaths, without brow saturation or eyelid conflicts',t=>{
  const script=t=>t<6?'user':t<7.5?'think':t<28?'active':t<34?'user':t<35.5?'think':t<56?'active':'followup';
  const rows=run({seconds:60,person:0,style,script,replies:[{at:7.5,seconds:20},{at:35.5,seconds:20}]});
  const speaking=rows.filter(row=>row.speaking);
  assert.ok(speaking.length>30*FPS,'she talked');
  const share=contact(speaking,0);
  t.diagnostic(`looking at the listener ${Math.round(share*100)}% while talking, ${Math.round(contact(rows.filter(row=>row.user).slice(30),0)*100)}% while listening`);
  assert.ok(share>0.6&&share<0.92,`looks at the listener ${Math.round(share*100)}% while talking`);
  const listening=rows.filter(row=>row.user);
  assert.ok(contact(listening.slice(30),0)>0.7,'and most of the time while listening');
  for(const row of rows){
    assert.ok(row.out[ARKIT_INDEX.browInnerUp]<0.99,`brows never hit the stop (${row.t.toFixed(2)} s)`);
    assert.ok(!(blinkLevel(row)>0.6&&row.out[ARKIT_INDEX.eyeWideLeft]>0.25),'eyes are never shut and wide open at once');
  }
});
