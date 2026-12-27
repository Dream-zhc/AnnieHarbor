// 睡、醒、待机：什么时候困、什么吵得醒、低头睁眼有多快，全部走真实的判断层和动作层。
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ARKIT_COUNT,ARKIT_INDEX as I} from '../src/face-frames.ts';
import {AliveEngine} from '../src/face-perception.ts';
import {ExpressionLayer} from '../src/face-rig.ts';
import {DROWSY_S} from '../src/face-vigilance.ts';

const DEG=57.2958,NECK=18.9;
const row=(state,more={})=>({robot_id:'b',generation:1,ready:true,state:'connected',speech_active:false,response_id:null,
  wakeword:{enabled:true,state,wakes:0,deadline_remaining_ms:null,candidate_speech:false,asleep_by:null,...more},speech_output:{state:'idle',playback_state:null}});
const expired=row('SLEEP',{wakes:1,asleep_by:'timeout'}),told=row('SLEEP',{wakes:1,asleep_by:'told'}),hushed=row('SLEEP',{wakes:1,asleep_by:'hushed'});
const called=row('WAKE_WAIT',{wakes:2,deadline_remaining_ms:5000}),talking=row('ACTIVE',{wakes:1});

/** 一台她：`until(t, status, feed)` 一直跑到 t，状态每 0.95 秒读一次，和网页一样。 */
function her({seed=7,hz=60,...options}={}){
  let s=seed;const random=()=>(s=(s*48271)%2147483647)/2147483647;
  const alive=new AliveEngine(0,random),layer=new ExpressionLayer(0,random,{idlePatrol:true,demeanor:'natural'});
  const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT),rows=[];
  let frame=0,read=-1;
  const run=(end,status,feed,more={})=>{
    const from=rows.length;read=-1;
    for(;frame<=end*hz;frame++){
      const t=frame/hz;
      if(status&&(read<0||t-read>=0.95)){alive.syncRealtime(status,t);read=t;}
      feed?.(t);
      const d=alive.step(t,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true,dozeAfter:60,...options,...more});
      const head=layer.apply(base,t,!!more.speaking,out,1,{...d,reducedMotion:!!options.reduced},undefined,null);
      rows.push({t,pitch:head.pitch*DEG,yaw:head.yaw*DEG,roll:head.roll*DEG,left:out[I.eyeBlinkLeft],right:out[I.eyeBlinkRight],brow:out[I.browInnerUp],
        press:out[I.mouthPressLeft],smile:out[I.mouthSmileLeft],jaw:out[I.jawOpen],up:out[I.eyeLookUpLeft]-out[I.eyeLookDownLeft],breath:layer.breathLift,
        vigil:d.vigil?.state,layer:d.layer,summary:d.summary,gaze:d.gazeTarget,play:d.cue.play});
    }
    return rows.slice(from);
  };
  return {alive,run,rows,see:(yaw,distance=0.8,edge=false)=>t=>alive.observe({kind:'vision',people:1,label:'面前的朋友',known:false,yaw,pitch:0,coord:{distance,edge}},t)};
}
const first=(rows,when)=>rows.find(when)?.t??Infinity;
const share=(rows,when)=>rows.filter(when).length/rows.length;

test('told to go: a nod, then her eyes close and her head sinks; her name brings her back within half a second',()=>{
  const x=her();
  x.run(4,talking);
  const down=x.run(20,told),at=t=>down.find(r=>r.t>=4+t);
  assert.ok(Math.max(...down.filter(r=>r.t<4.6).map(r=>r.pitch))>3,'a nod first: heard you');
  assert.ok(at(0.5).left<0.3&&at(1.8).left>0.9,'eyes close after the nod');
  assert.ok(at(3.5).pitch>14,`head down (${at(3.5).pitch.toFixed(1)}°)`);
  assert.ok(down.every(r=>r.pitch<NECK&&r.vigil==='asleep'),'never past what the neck can do');
  const calm=down.filter(r=>r.t>9),breaths=calm.filter((r,i)=>i&&calm[i-1].breath<0.5&&r.breath>=0.5).length;
  assert.ok(breaths>=2&&breaths<=3,`slow breathing, about 14 a minute (${breaths} in 11 s)`);
  assert.ok(calm.every(r=>r.left>0.95&&r.layer==='idle'&&!r.gaze),'no looking around, no blinking');
  const up=x.run(23,called);
  assert.ok(first(up,r=>r.left<0.5)-20<0.2,`eyes half open in ${(1000*(first(up,r=>r.left<0.5)-20)).toFixed(0)} ms`);
  assert.ok(first(up,r=>r.pitch<3)-20<0.45,`head up in ${(1000*(first(up,r=>r.pitch<3)-20)).toFixed(0)} ms`);
  assert.ok(Math.min(...up.map(r=>r.pitch))>-8.5,'without being thrown back');
  assert.ok(up.some(r=>r.t<20.4&&r.up>0.25),'her eyes find you before her head is up');
});

test('the listening window running out is not sleep: with someone there she stays up, alone she dozes off',()=>{
  const x=her();
  const beside=x.run(300,expired,t=>x.see(0.05)(t));
  assert.ok(beside.every(r=>r.vigil==='rest'),'five minutes beside someone and still awake');
  const alone=x.run(400,expired);
  const drowsy=first(alone,r=>r.vigil==='drowsy'),asleep=first(alone,r=>r.vigil==='asleep');
  assert.ok(Math.abs(drowsy-300-60)<4,`tired after a minute alone (${(drowsy-300).toFixed(0)} s)`);
  assert.ok(Math.abs(asleep-drowsy-DROWSY_S)<0.1);
  const nodding=alone.filter(r=>r.t>=drowsy&&r.t<asleep);
  let bobs=0;for(let i=30;i<nodding.length;i++)if(nodding[i-30].pitch-nodding[i].pitch>3&&nodding[i-1].pitch-nodding[i-31].pitch>-3)bobs++;
  assert.ok(bobs>=2,'her head jerks back up on the way');
  assert.ok(alone.at(-1).pitch>14&&alone.at(-1).left>0.95);
  const back=x.run(406,expired,x.see(-0.15));
  assert.equal(back.at(-1).vigil,'rest');
  const open=first(back,r=>r.left<0.3)-400;
  assert.ok(open>0.6&&open<2.2,`someone comes: she wakes slowly, not with a start (${open.toFixed(1)} s)`);
  assert.ok(back.some(r=>r.play),'and then greets them with her face');
});

test('told to sleep she sleeps through visitors and light touches; a hard press wakes her, then she goes back',()=>{
  const x=her();
  x.run(3,talking);x.run(10,told);
  const visitor=x.run(16,told,x.see(0.2));
  assert.ok(visitor.every(r=>r.vigil==='asleep'));
  assert.ok(visitor.some(r=>r.left<0.5&&r.right>0.9),'one eye opens for a look');
  assert.ok(visitor.at(-1).left>0.95,'and closes again');
  x.alive.observe({kind:'touch',level:2,part:'头顶'},x.rows.at(-1).t+0.01);
  const stroked=x.run(48,told);
  assert.ok(stroked.every(r=>r.vigil==='asleep'&&!r.play));
  assert.ok(Math.min(...stroked.filter(r=>r.t<18).map(r=>r.left))>0.7,'a stroke only stirs her');
  x.alive.observe({kind:'touch',level:5,part:'额头'},48.02);
  const pressed=x.run(70,told);
  assert.ok(first(pressed,r=>r.left<0.4)-48<0.2,'pressed hard: awake at once');
  assert.equal(pressed.find(r=>r.play)?.play.group,'startle','she never saw it coming');
  assert.equal(pressed.at(-1).vigil,'asleep','left alone, she goes back to sleep');
  assert.ok(first(pressed.filter(r=>r.t>50),r=>r.vigil==='asleep')<58);
});

test('told to shut up she presses her lips and looks away before she falls asleep',()=>{
  const x=her();
  x.run(3,talking);
  const sulk=x.run(10.5,hushed);
  assert.ok(sulk.filter(r=>r.t>4&&r.t<10).every(r=>r.press>0.3&&r.left<0.75),'lips pressed, eyes still open');
  assert.ok(share(sulk.filter(r=>r.t>4&&r.t<10),r=>r.up<-0.15)>0.95,'not looking at you');
  assert.equal(x.run(15,hushed).at(-1).vigil,'asleep');
  const y=her();y.run(3,talking);y.run(5,hushed);
  const sent=y.run(8.5,told);
  assert.ok(sent.at(-1).vigil==='asleep'&&sent.at(-1).left>0.95&&sent.at(-1).press<0.1,'then sent to bed: no more sulking');
});

test('a noise makes her peek once; a room full of talk does not keep doing it',()=>{
  const x=her();
  x.run(3,talking);x.run(20,row('SLEEP',{asleep_by:'told'}));
  const loud=her({seed:3});
  loud.run(200,expired);
  assert.equal(loud.rows.at(-1).vigil,'asleep');
  let peeks=0,wall=5e12;
  for(let t=200;t<380;t+=6){
    const speak=now=>{if(now<t+1&&Math.round(now*60)%6===0)loud.alive.observeBackchannel({type:'face_backchannel',room_id:'r',robot_id:'b',audio_end_ms:wall+=100,
      p_bc:0.1,infer_ms:9,candidate:false,activity:true},'r','b',now,wall);};
    const part=loud.run(t+6,expired,speak);
    if(part.some(r=>r.left<0.5&&r.right>0.9))peeks++;
    assert.ok(part.every(r=>r.vigil==='asleep'));
  }
  assert.ok(peeks>=2&&peeks<=5,`thirty bursts of talk in three minutes: ${peeks} peeks`);
});

test('a reconnect does not wake her, a page opened late finds her asleep, a voice of her own wakes her',()=>{
  const x=her();
  x.run(3,talking);x.run(12,told);
  const lost=x.run(16,{...told,state:'disconnected',ready:false},x.see(0));
  assert.ok(lost.every(r=>r.vigil==='asleep'),'still told to sleep while the line is down');
  assert.equal(x.run(20,told,x.see(0)).at(-1).vigil,'asleep');
  const late=her();
  const opened=late.run(3,told);
  assert.ok(Math.max(...opened.filter(r=>r.t<0.6).map(r=>r.pitch))<Math.max(...opened.map(r=>r.pitch)),'no nod for an old order');
  assert.equal(opened[5].vigil,'asleep');
  const speaks=x.run(22,told,undefined,{speaking:true});
  assert.equal(speaks.at(-1).vigil,'awake','a reminder: eyes open while she talks');
  assert.ok(speaks.at(-1).left<0.5&&speaks.at(-1).pitch<6);
});

test('dozing can be switched off, waits longer without eyes, and comes sooner when she is tired',()=>{
  const when=(options,feed)=>{const x=her({hz:20,...options});return first(x.run(200,expired,feed),r=>r.vigil==='drowsy');};
  assert.equal(when({dozeAfter:0}),Infinity);
  assert.equal(when({idlePatrol:false}),Infinity,'standby motion off: she keeps still, awake');
  assert.ok(Math.abs(when({})-120)<2,'nothing tells her whether anyone is there');
  const x=her({hz:20});x.alive.observe({kind:'vision',people:0,label:'',known:false,yaw:0,pitch:0},0);
  assert.ok(Math.abs(first(x.run(200,expired),r=>r.vigil==='drowsy')-60)<2,'her eyes say nobody is');
  assert.ok(Math.abs(when({energyPct:20})-60)<2);
});

test('waiting for her name she keeps someone company without staring, and follows whoever moves',()=>{
  const x=her();
  const still=x.run(120,expired,x.see(0.08)).filter(r=>r.t>10);
  const looking=share(still,r=>r.layer==='social_gaze');
  assert.ok(looking>0.3&&looking<0.65,`on you ${(looking*100).toFixed(0)}% of the time`);
  const walk=x.run(140,expired,t=>x.see(0.25*Math.sin((t-120)*0.9))(t));
  assert.ok(share(walk.filter(r=>r.t>121),r=>r.layer==='social_gaze')>0.99,'someone walking keeps her eyes');
  const open=her();
  const listening=open.run(60,row('ACTIVE'),open.see(0.08)).filter(r=>r.t>6);
  assert.ok(share(listening,r=>r.layer==='social_gaze')>0.99,'able to hear you without her name: she stays with you');
  const done=her();
  done.run(10,row('FOLLOWUP',{deadline_remaining_ms:30000}),done.see(0.08));
  const closing=done.run(14,expired,done.see(0.08));
  assert.ok(first(closing,r=>r.layer!=='social_gaze')<11.8,'the window closes: her eyes let go of you, she is not listening now');
});

test('she watches a guest leave, backs off when someone leans in fast, and not when they just sit close',()=>{
  const x=her();
  x.run(8,expired,x.see(0.3));
  x.run(8.4,expired,x.see(0.34,0.8,true));
  const gone=x.run(12,expired,t=>x.alive.observe({kind:'vision',people:0,label:'',known:false,yaw:0,pitch:0,coord:null},t));
  const parting=gone.filter(r=>r.summary==='目送');
  assert.ok(Math.abs(parting.length/60-1.3)<0.2&&Math.max(...parting.map(r=>r.gaze.yaw))>0.34,'her eyes go with them');
  const near=distance=>{const y=her();y.run(16,expired,y.see(0,1.1));return y.run(22,expired,t=>y.see(0,distance(t-16))(t));};
  const lean=near(t=>Math.max(0.35,1.1-1.5*t)),slow=near(t=>1.1-0.11*t);
  assert.equal(lean.filter(r=>r.play?.moment==='near').length,1,'leaned in: once');
  assert.ok(lean.filter(r=>r.t>18&&r.gaze).every(r=>r.gaze.pitch<-0.04),'and her head gives way a little');
  assert.equal(slow.filter(r=>r.play?.moment==='near').length,0,'drifting closer is nothing to startle at');
  const sits=her();assert.equal(sits.run(10,expired,sits.see(0,0.4)).filter(r=>r.play?.moment==='near').length,0,'already close: normal');
});

test('called without a question she tilts her head; before the window closes she looks at you once more',()=>{
  const x=her();
  x.run(3,expired,x.see(0));
  const waits=x.run(7.9,called,t=>{x.see(0)(t);if(Math.abs(t-3.02)<0.01)x.alive.syncRealtime(called,t);});
  const before=waits.filter(r=>r.t>4.6&&r.t<5),after=waits.filter(r=>r.t>6&&r.t<6.6);
  const mean=(rows,f)=>rows.reduce((sum,r)=>sum+f(r),0)/rows.length;
  assert.ok(mean(after,r=>r.brow)>mean(before,r=>r.brow)+0.12,'“yes?”');
  const y=her({seed:5});
  for(let t=0;t<30;t+=0.9)y.run(t,row('FOLLOWUP',{deadline_remaining_ms:Math.max(1,30000-t*1000)}),y.see(0));
  const look=y.rows.filter(r=>r.t>26&&r.t<27.4),quiet=y.rows.filter(r=>r.t>18&&r.t<24);
  assert.ok(mean(look,r=>r.brow)>mean(quiet,r=>r.brow)+0.12,'anything else?');
});

test('falling asleep and waking never jump, at any frame rate and in any order',()=>{
  for(const hz of [24,60,120]){
    const x=her({hz,seed:hz});let t=2;
    x.run(t,talking);
    for(const [seconds,status,event] of [[1.1,told],[0.3,called],[2,told],[4,told,'touch'],[0.7,called],[3,hushed],[6,hushed],[1,talking],[70,expired],[9,expired,'sound'],[20,expired],[0.4,called],[3,told]]){
      if(event==='touch')x.alive.observe({kind:'touch',level:5,part:'额头'},t);
      if(event==='sound')x.alive.simulate('sound',t);
      x.run(t+=seconds,status);
    }
    let head=0,lid=0;
    for(let i=1;i<x.rows.length;i++){
      head=Math.max(head,Math.abs(x.rows[i].pitch-x.rows[i-1].pitch)*hz);
      lid=Math.max(lid,Math.abs(x.rows[i].left-x.rows[i-1].left)*hz);
    }
    assert.ok(head<130,`${hz} Hz: head at most ${head.toFixed(0)}°/s`);
    assert.ok(lid<26,`${hz} Hz: lids at most ${lid.toFixed(0)} per second, no faster than a blink`);
  }
});

test('reduced motion: she still sleeps with her eyes closed, without the nodding',()=>{
  const x=her({reduced:true,dozeAfter:5});
  const rows=x.run(60,expired),doze=rows.filter(r=>r.vigil==='drowsy');
  let turns=0;for(let i=60;i<doze.length;i+=30)if(Math.abs(doze[i].pitch-doze[i-30].pitch)>2)turns++;
  assert.ok(turns<=1);
  assert.ok(rows.at(-1).left>0.95);
});

test('every change is written down with its reason, in words the server accepts',()=>{
  const x=her();
  x.run(3,talking);x.run(8,told);x.run(10,called);x.run(200,expired);x.run(203,expired,x.see(0));
  const rows=x.alive.director.takeRows();
  assert.deepEqual(rows.filter(r=>r.moment==='困了'||r.moment==='醒来').map(r=>`${r.moment}·${r.facts[0]}→${r.pick}`),
    ['困了·让她去睡→睡着了','醒来·喊名字→醒着','困了·很久没动静→打瞌睡','困了·很久没动静→睡着了','醒来·有人来了→歇着']);
  const y=her({dozeAfter:5});y.run(135,expired);y.alive.observe({kind:'radar',close:true},135);y.run(136,expired);
  assert.ok(y.alive.director.takeRows().some(r=>r.moment==='醒来'&&r.facts[0]==='有人凑近'),'what woke her, also from a doze');
  const pattern=/FixedWords = Annotated\[str, Field\(pattern=r"(.+)"\)\]/.exec(readFileSync('../packages/annie-web/src/annie_web/__init__.py','utf8'))[1];
  const words=new RegExp(pattern.replaceAll('\\w','\\p{L}\\p{N}_'),'u');
  for(const row of rows)for(const text of [row.moment,...row.facts,row.pick,row.skip])if(text)assert.match(text,words);
});
