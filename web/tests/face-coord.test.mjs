// 嵌入式逐帧人脸坐标（reb_anniefacecoord_v1）：格式、方位、和别的视觉来源谁说了算、丢脸、平滑追随。
import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX} from '../src/face-frames.ts';
import {boxDirection,boxDistance,boxText,CoordMeter,parseFaceBox} from '../src/face-coord.ts';
import {AliveEngine,parseRoomPerception} from '../src/face-perception.ts';
import {ExpressionLayer} from '../src/face-rig.ts';

// 嵌入式 2026-12-25 实际发来的一条
const SAMPLE={type:'vision.perception',kind:'face',source:'local',detected:true,
  bbox:{x1:645.1336669921875,y1:125.68095397949219,x2:841.0772094726562,y2:313.2164764404297},
  frame:{width:1280,height:720},ts:1798184009641,name:'未知',from:'anonymous-e525e75e',room:'roomv3'};
const at=(x,{y=0.45,w=0.16,...more}={})=>({...SAMPLE,...more,
  bbox:{x1:(x-w/2)*1280,x2:(x+w/2)*1280,y1:(y-w*0.9)*720,y2:(y+w*0.9)*720}});
const idle={speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true};
const text=(position,people=1)=>({type:'visualllm',observations:{people:people?[{subject_id:'p1',label:'小明',name:'小明',known:true,position:{text:position}}]:[]}});

test('the message as the device really sends it becomes a direction and a distance',()=>{
  const box=parseFaceBox(SAMPLE);
  assert.ok(Math.abs(box.x-0.5806)<1e-3&&Math.abs(box.y-0.3048)<1e-3&&Math.abs(box.w-0.1531)<1e-3);
  assert.equal(box.name,'','“未知” is not a name');
  const {yaw,pitch}=boxDirection(box);
  assert.ok(yaw<-0.04&&yaw>-0.07,'right of the middle of the picture: to her own right');
  assert.ok(pitch<-0.05&&pitch>-0.09,'above the middle: up');
  assert.ok(Math.abs(boxDistance(box)-0.91)<0.01);
  assert.equal(boxText(box),'左边偏上 · 约 0.9 米','told as you see it, facing the screen');
  assert.equal(boxText({...box,name:'张三'}),'张三 · 左边偏上 · 约 0.9 米');
  const fact=parseRoomPerception('facecoord',SAMPLE);
  assert.deepEqual([fact.people,fact.label,fact.known],[1,'面前的朋友',false]);
  assert.equal(parseRoomPerception('facecoord',{...SAMPLE,name:'张三'}).known,true);
});

test('no face is not the same as a broken message',()=>{
  for(const none of [{...SAMPLE,detected:false},{...SAMPLE,detected:false,bbox:null},{...SAMPLE,detected:false,bbox:undefined,frame:undefined}]){
    assert.equal(parseFaceBox(none),null);
    assert.equal(parseRoomPerception('facecoord',none).people,0);
  }
  for(const bad of [{...SAMPLE,bbox:undefined},{...SAMPLE,frame:{width:0,height:720}},{...SAMPLE,frame:null},
    {...SAMPLE,bbox:{...SAMPLE.bbox,x1:'645'}},{...SAMPLE,bbox:{...SAMPLE.bbox,x2:600}},{...SAMPLE,bbox:{...SAMPLE.bbox,y2:NaN}}]){
    assert.equal(parseFaceBox(bad),undefined);
    assert.equal(parseRoomPerception('facecoord',bad),null,'skipped, she does not think the person has left');
  }
  for(const other of [null,'x',{type:'WELCOME'},{...SAMPLE,kind:'gesture'},{type:'vision.perception',kind:'face',tracks:[]}])
    assert.equal(parseFaceBox(other),undefined);
  assert.equal(parseFaceBox(at(0.98)).x+parseFaceBox(at(0.98)).w/2,1,'a face half out of the picture is cut at its edge');
});

test('fresh coordinates point the eyes; a slow text description only lends its name',()=>{
  const alive=new AliveEngine(0,()=>0.5);
  for(let t=1;t<3;t+=1/30)alive.observeRoom('facecoord',at(0.3),t);
  const yaw=alive.step(3,idle).gazeTarget.yaw;
  assert.ok(Math.abs(yaw-0.136)<1e-6);
  alive.observeRoom('visualllm',text('偏右'),3);
  assert.equal(alive.step(3.01,idle).gazeTarget.yaw,yaw,'“on the right” from a second ago does not pull them away');
  alive.observeRoom('facecoord',at(0.3),3.03);
  assert.match(alive.snapshot(3.04,{idlePatrol:true,perceptionEnabled:true}).visionLabel,/小明/,'and she still knows who it is');
  alive.observeRoom('visualllm',text('',0),3.05);
  assert.equal(alive.step(3.06,idle).layer,'social_gaze','“nobody there” is only late');
  alive.observeRoom('visualllm',text('偏右'),5);
  assert.ok(alive.step(5.01,idle).gazeTarget.yaw<-0.2,'the coordinates have stopped: the text is all there is');
  assert.ok(alive.step(5.02,idle).distance===null);
});

/** 每 1/60 秒走一帧，返回她还看着人的最后时刻。 */
function lookingUntil(alive,from,feed){
  let last=null;
  for(let t=from;t<from+9;t+=1/60){feed?.(t);if(alive.step(t,idle).facing)last=t;}
  return last-from;
}

test('someone who turns away is waited for, someone who walks out of the picture is not',()=>{
  const see=(x,feed)=>{
    const alive=new AliveEngine(0,()=>0.5);
    for(let t=1;t<2;t+=1/30){alive.observeRoom('facecoord',at(x),t);alive.step(t,idle);}
    return lookingUntil(alive,2,feed&&(t=>feed(alive,t)));
  };
  const lost=(alive,t)=>alive.observeRoom('facecoord',{...SAMPLE,detected:false},t);
  assert.ok(Math.abs(see(0.5,lost)-2.5)<0.1,`turned away in the middle: ${see(0.5,lost)}`);
  assert.ok(Math.abs(see(0.95,lost)-0.6)<0.1,`left by the side: ${see(0.95,lost)}`);
  // 没脸时干脆不发的设备：断流也算没看见。
  assert.ok(Math.abs(see(0.5)-2.5)<0.1,`silent stream: ${see(0.5)}`);
  const alive=new AliveEngine(0,()=>0.5);
  for(let t=1;t<2;t+=1/30)alive.observeRoom('facecoord',at(0.5),t);
  assert.ok(lookingUntil(alive,2,t=>alive.observeRoom('facecoord',{...SAMPLE,detected:Math.floor(t*30)%5!==0},t))>8.9,
    'a detector that misses every fifth frame changes nothing');
});

test('“no face” thirty times a second does not argue with a description of someone far away',()=>{
  const none={...SAMPLE,detected:false,bbox:undefined};
  const alive=new AliveEngine(0,()=>0.5);
  let flips=0,was=null,arrivals=0;
  const watch=(from,to,send)=>{
    for(let frame=Math.round(from*60);frame<to*60;frame++){
      const t=frame/60;
      if(frame%60===0)alive.observeRoom('visualllm',text('在左边，离我比较远'),t);
      if(frame%2===0)alive.observeRoom('facecoord',send(t),t);
      const d=alive.step(t,idle);
      if(d.cue.play?.moment==='friend')arrivals++;
      if(was!==null&&d.facing!==was)flips++;
      was=d.facing;
    }
  };
  watch(0,20,()=>none);
  assert.deepEqual([flips,was,arrivals],[0,true,1],'someone is there the whole time');
  // 走到近前由坐标接手；从画面边上走了，仍然按坐标算走了，不等描述慢一拍的「还在」。
  watch(20,26,()=>at(0.3));
  watch(26,27,()=>at(0.95));
  assert.equal(flips,0);
  watch(27,28.2,()=>none);
  assert.equal(was,false,'the face she was following is gone');
  flips=0;
  watch(28.2,40,()=>none);
  assert.deepEqual([flips,was],[1,true],'the description still sees them further off: back to that, and steady');
});

/** 真实动作层跑一段，返回逐帧的视线（头 + 眼，度）。 */
function gaze(seconds,where){
  let seed=7;const random=()=>(seed=(seed*48271)%2147483647)/2147483647;
  const alive=new AliveEngine(0,random),layer=new ExpressionLayer(0,random);
  const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT),rows=[];
  for(let frame=0;frame<seconds*60;frame++){
    const t=frame/60;
    if(frame%2===0)alive.observeRoom('facecoord',at(where(t,random)),t);
    const head=layer.apply(base,t,false,out,1,alive.step(t,idle),undefined,null);
    rows.push({t,blink:out[ARKIT_INDEX.eyeBlinkLeft],person:(0.5-where(t,()=>0.5))*0.68*57.3,
      x:head.yaw*57.3+((out[ARKIT_INDEX.eyeLookOutLeft]-out[ARKIT_INDEX.eyeLookInLeft])+
        (out[ARKIT_INDEX.eyeLookInRight]-out[ARKIT_INDEX.eyeLookOutRight]))/2*30});
  }
  return rows;
}
const jumps=rows=>rows.filter((row,i)=>i&&row.blink<0.3&&rows[i-1].blink<0.3&&Math.abs(row.x-rows[i-1].x)*60>40).length;

test('someone walking past is followed smoothly, someone standing still does not make her eyes shake',t=>{
  const walk=gaze(14,time=>time<2?0.5:0.5-0.3*Math.sin((time-2)*1.05)).filter(row=>row.t>2.5);
  const off=walk.filter(row=>row.blink<0.3).map(row=>Math.abs(row.x-row.person)).sort((a,b)=>a-b);
  t.diagnostic(`walking: ${off[off.length>>1].toFixed(1)}° off, ${jumps(walk)} jumps in 11.5 s`);
  assert.ok(off[off.length>>1]<2.2,`on them while they walk (${off[off.length>>1].toFixed(1)}°)`);
  assert.ok(jumps(walk)<=9,`one flowing movement, not a staircase (${jumps(walk)})`);
  const quiet=gaze(20,()=>0.62),noisy=gaze(20,(_,random)=>0.62+(random()+random()+random()-1.5)*0.012);
  const speed=rows=>Math.sqrt(rows.slice(120).reduce((sum,row,i)=>{
    const v=(row.x-rows[i+119].x)*60;return sum+(Math.abs(v)<20?v*v:0);},0)/rows.length);
  t.diagnostic(`standing still: eye drift ${speed(quiet).toFixed(2)}°/s, with a shaking box ${speed(noisy).toFixed(2)}°/s`);
  assert.ok(speed(noisy)<speed(quiet)*1.6+0.5);
});

test('the workbench can tell how often coordinates arrive and how late',()=>{
  const meter=new CoordMeter();
  assert.equal(meter.read(0),null);
  for(let i=0;i<30;i++)meter.note(parseFaceBox(SAMPLE),{ts:5000+i*33},1000+i*33,5040+i*33);
  assert.deepEqual([meter.read(1957).fps,meter.read(1957).delayMs],[30,40]);
  meter.note(null,{ts:0},1990,1798184009641);
  assert.equal(meter.read(1990).box,null);
  assert.equal(meter.read(4000),null,'nothing for a second: the line disappears');
  const apart=new CoordMeter();
  for(let i=0;i<5;i++)apart.note(null,{ts:9e12},i,1000);
  assert.equal(apart.read(5).delayMs,null,'clocks that do not agree give no number');
});
