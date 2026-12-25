// Vision V3 的消息（格式取自 robot_vision_v3 ef96964 和《大脑接入 Vision V3》）→ 事实、时刻 → 她的反应。
import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX as I} from '../src/face-frames.ts';
import {AliveEngine} from '../src/face-perception.ts';
import {ExpressionLayer} from '../src/face-rig.ts';
import {VisionV3} from '../src/face-vision-v3.ts';

const person=(more={})=>({person_id:'person_1',name:null,label:'中间的人',identity_state:'unknown',distance_m:1.25,facing_robot:true,
  lip_speaking:false,is_waving:false,liveness_ok:true,...more});
const summary=(people,more={})=>({type:'gaze_summary',robot_id:'annie-b',people,gaze_target:{target_person_id:people[0]?.person_id??null},events:[],...more});
const look=(emotion,emotion_intensity=null,status='ok')=>({type:'vision_feedback',robot_id:'annie-b',feedback:{status,emotion,emotion_intensity}});
const idle={speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true};

test('who is there: the followed person, their side, their distance, and whether they face her',()=>{
  const eyes=new VisionV3();
  const {fact}=eyes.read(summary([person({person_id:'p2',label:'左边第二个人',distance_m:1.8}),person({person_id:'p3',label:'右边的人'})],{gaze_target:{target_person_id:'p3'}}),0);
  assert.deepEqual([fact.people,fact.label,fact.known,fact.v3],[2,'右边的人',false,{distance:1.25,facing:true,near:2}]);
  assert.ok(fact.yaw<-0.2,'on the right of the picture is on her own right');
  const known=eyes.read(summary([person({name:'张三',identity_state:'identified',label:'张三'})]),1).fact;
  assert.deepEqual([known.label,known.known,known.hasDirection],['张三',true,false],'a name says nothing about where');
  assert.equal(eyes.read(summary([person({name:'张三',identity_state:'pending'})]),2).fact.known,false,'not sure yet: not a friend');
  assert.equal(eyes.read(summary([]),3).fact.people,0);
  assert.equal(eyes.read(summary([person({distance_m:5}),person({liveness_ok:false})]),4).fact.people,0,'far away or a photo: nobody in front of her');
  for(const other of [null,1,{type:'session_state'},{type:'gaze_summary'},{type:'vision_feedback'},look('happy','strong','failed')])
    assert.equal(eyes.read(other,5),null);
});

test('one-off happenings are told once: a look, a thing held up, someone passing',()=>{
  const eyes=new VisionV3(),read=(people,t,events=[])=>eyes.read(summary(people,{events}),t);
  assert.deepEqual(read([person()],0).moments,[],'someone new is greeted as new, not for looking');
  assert.deepEqual(read([person({facing_robot:false})],1).moments,[]);
  assert.deepEqual(read([person()],2).moments,['look']);
  assert.deepEqual(read([person()],2.5).moments,[],'still looking: not again');
  read([person({facing_robot:false,distance_m:3})],3);
  assert.deepEqual(read([person({distance_m:3})],4).moments,[],'from across the room it is not her they look at');
  const cup=['object_presented:person_1:cup'];
  assert.deepEqual(read([person()],5,cup).moments,['object']);
  for(let t=5.2;t<30;t+=0.2)assert.deepEqual(read([person()],t,cup).moments,[],'V3 repeats it on every frame');
  assert.deepEqual(read([person()],41,cup).moments,['object'],'put down and held up again');
  assert.deepEqual(read([person()],42,['object_presented:person_9:book']).moments,[],'somebody else’s');
  assert.equal(read([person()],50,['person_passing:person_2:moving_left']).passer,1);
  assert.equal(read([person()],55,['person_passing:person_2:moving_right']).passer,-1);
  assert.equal(read([person()],55.4,['person_passing:person_2:moving_right']).passer,null);
});

test('nine expressions: some she answers, some she leaves alone, and a mood that lasts is answered once',()=>{
  const says=(emotion,intensity)=>new VisionV3().read(look(emotion,intensity),0).moments;
  assert.deepEqual([says('happy','strong'),says('happy','moderate'),says('happy','subtle')],[['laugh'],['smile'],[]]);
  assert.deepEqual(['sad','surprised','confused','tired','annoyed'].map(e=>says(e,'moderate')[0]),['sad','amazed','confused','weary','upset']);
  assert.deepEqual([says('neutral'),says('curious','moderate'),says('focused','moderate')],[[],[],[]]);
  const eyes=new VisionV3();
  assert.deepEqual([0,15,30,45].map(t=>eyes.read(look('sad','moderate'),t).moments.length),[1,0,0,1]);
  assert.equal(eyes.read(look('focused','moderate'),50).focused,true);
  assert.equal(eyes.read(look('neutral'),65).focused,false);
});

/** 主程序转来的消息每 0.2 秒一条，跑真实的两层。 */
function live(seconds,at,{coords,closed=true}={}){
  let seed=7;const random=()=>(seed=(seed*48271)%2147483647)/2147483647;
  const eyes=new VisionV3(),alive=new AliveEngine(0,random),layer=new ExpressionLayer(0,random,{idlePatrol:true,demeanor:'natural'});
  const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT),rows=[];
  const row={robot_id:'b',generation:1,ready:true,state:'connected',speech_active:false,wakeword:{enabled:true,state:closed?'SLEEP':'ACTIVE',asleep_by:'timeout'},speech_output:{state:'idle'}};
  for(let frame=0;frame<seconds*60;frame++){
    const t=frame/60;
    if(frame%57===0)alive.syncRealtime(row,t);
    if(coords&&frame%2===0)alive.observeRoom('facecoord',coords(t),t);
    if(frame%12===0)for(const message of [at(t)].flat())if(message)alive.observeV3(eyes.read(message,t),t);
    const d=alive.step(t,idle),head=layer.apply(base,t,false,out,1,d,undefined,null);
    rows.push({t,layer:d.layer,yaw:d.gazeTarget?.yaw,distance:d.distance,play:d.cue.play,pitch:head.pitch*57.3,
      x:(out[I.eyeLookOutLeft]-out[I.eyeLookInLeft]),y:out[I.eyeLookUpLeft]-out[I.eyeLookDownLeft],blink:out[I.eyeBlinkLeft]});
  }
  return {rows,alive};
}

test('without coordinates V3 says roughly where to look; with them the coordinates decide',()=>{
  const left=()=>summary([person({label:'左边的人'})]);
  const alone=live(3,left).rows.at(-1);
  assert.ok(alone.yaw>0.2&&alone.distance===1.25);
  const box=t=>({type:'vision.perception',kind:'face',detected:true,bbox:{x1:700,x2:900,y1:250,y2:450},frame:{width:1280,height:720},name:'未知'});
  const both=live(3,left,{coords:box}).rows.at(-1);
  assert.ok(both.yaw<-0.05,'the exact box is on the other side: that is where she looks');
  const {alive}=live(3,left);
  alive.observeRoom('visualllm',{type:'visualllm',observations:{people:[{label:'右侧的人',name:'小明',known:true,position:{text:'右侧'}}]}},3.01);
  assert.ok(alive.step(3.02,idle).gazeTarget.yaw>0.2,'the old description does not pull her away');
  assert.match(alive.snapshot(3.03,{idlePatrol:true,perceptionEnabled:true}).visionLabel,/小明/,'it only lends the name');
});

test('something held up: her eyes go down to it, then back to the face',()=>{
  const {rows}=live(9,t=>summary([person()],{events:t>5?['object_presented:person_1:cup']:[]}));
  const eyes=(from,to)=>{const part=rows.filter(r=>r.t>=from&&r.t<to&&r.blink<0.35);return part.reduce((sum,r)=>sum+r.y,0)/part.length;};
  assert.ok(eyes(5.4,6.1)<eyes(4,5)-0.2,`down (${eyes(5.4,6.1).toFixed(2)})`);
  assert.ok(Math.abs(eyes(7.2,8)-eyes(4,5))<0.12,`and back (${eyes(7.2,8).toFixed(2)})`);
});

test('a passer-by gets a glance the way they went',()=>{
  const side=direction=>{const {rows}=live(14,t=>summary([],{events:t>=12&&t<12.1?[`person_passing:person_2:${direction}`]:[]}));
    const at=(a,b)=>{const part=rows.filter(r=>r.t>=a&&r.t<b);return part.reduce((sum,r)=>sum+r.x,0)/part.length;};
    return at(12.15,12.45)-at(11.6,12);};
  assert.ok(side('moving_left')>0.12&&side('moving_right')<-0.12);
});

test('someone busy with their own things is not stared at, and one look back brings her eyes back',()=>{
  const seen=(emotion)=>{const {rows}=live(100,t=>[summary([person({facing_robot:false})]),t%15<0.1?look(emotion):null]);
    const later=rows.filter(r=>r.t>12);return later.filter(r=>r.layer==='social_gaze').length/later.length;};
  const busy=seen('focused'),normal=seen('neutral');
  assert.ok(busy<0.25&&normal>busy+0.15,`${(busy*100).toFixed(0)}% against ${(normal*100).toFixed(0)}%`);
  const {rows}=live(60,t=>[summary([person({facing_robot:t>=50})]),t%15<0.1?look('focused'):null]);
  assert.ok(rows.filter(r=>r.t>50.3&&r.t<52.5).every(r=>r.layer!=='patrol'));
  assert.equal(rows.find(r=>r.t>50&&r.play)?.play.group,'soft_smile');
});
