import test from 'node:test';
import assert from 'node:assert/strict';
import {CoExpression,parseFaceUser,parseVisionFace} from '../src/face-coexpression.ts';

const face=(at,values={})=>({at,smile:0.05,cheek:0.05,jawOpen:0,browUp:0.15,browDown:0.05,frown:0.03,eyeWide:0.1,
  browInner:0.15,browOuter:0.18,
  pitch:0,yaw:0,roll:0,x:0.5,y:0.45,w:0.2,h:0.26,...values});

/** Feeds 15 fps camera faces from `from` to `to` (seconds) and steps the 60 fps render loop in between. */
function run(co,from,to,valuesAt,speaking=false){
  const rows=[];
  let nextFrame=from;
  for(let t=from;t<to;t+=1/60){
    if(t>=nextFrame){co.ingest(face(t,valuesAt(t)));nextFrame+=1/15;}
    const cue=co.step(t,1/60,speaking);
    rows.push({t,cue,smile:cue?.weights.mouthSmileLeft??0,brow:cue?.weights.browInnerUp??0,pitch:cue?.head?.pitch??0,
      readout:co.readout(t)});
  }
  return rows;
}

test('face_user: only messages for this robot, the biggest face, and an empty frame means nobody is there',()=>{
  const message={type:'face_user',room_id:'roomv3',robot_id:'annie-b',faces:[
    {x:0.2,y:0.4,w:0.08,h:0.1,smile:0.9},{x:0.55,y:0.45,w:0.22,h:0.28,smile:0.3,cheek:0.2,pitch:0.1,brow_up:0.4}]};
  const parsed=parseFaceUser(message,'roomv3','annie-b',12);
  assert.equal(parsed.smile,0.3);assert.equal(parsed.browUp,0.4);assert.equal(parsed.at,12);
  assert.equal(parseFaceUser({...message,robot_id:'annie-a'},'roomv3','annie-b',12),undefined);
  assert.equal(parseFaceUser({type:'face_backchannel'},'roomv3','annie-b',12),undefined);
  assert.equal(parseFaceUser({...message,faces:[]},'roomv3','annie-b',12),null);
  assert.equal(parseFaceUser({...message,faces:[{x:2,y:0.4,w:0.1,h:0.1,smile:0.5}]},'roomv3','annie-b',12),null);
});

test('she starts smiling with you as your smile begins, before it peaks, and lets it fade a little after yours',()=>{
  const co=new CoExpression();
  // Neutral 0–1.5 s, then the smile rises over 0.6 s to 0.75, holds to 3.5 s, falls by 3.8 s.
  const smileAt=t=>t<1.5?0.05:t<2.1?0.05+0.7*(t-1.5)/0.6:t<3.5?0.75:t<3.8?0.75-0.7*(t-3.5)/0.3:0.05;
  const rows=run(co,0,5,t=>({smile:smileAt(t),cheek:smileAt(t)*0.8}));
  assert.ok(rows.filter(row=>row.t<1.5).every(row=>row.smile<0.03),'no smile while you are neutral');
  const onset=rows.find(row=>row.smile>0.15);
  assert.ok(onset&&onset.t<1.95,`her smile is visible early in your smile's rise (${onset?.t.toFixed(2)} s, yours peaks at 2.1 s)`);
  const atPeak=rows.find(row=>row.t>=2.1);
  const held=rows.find(row=>row.t>=3.2);
  assert.ok(atPeak.smile>held.smile*0.8,'already near full when your smile peaks');
  assert.ok(held.readout.state==='co_smile');
  assert.ok(rows.find(row=>row.t>=3.9).smile>0.05,'still a trace just after yours is gone');
  assert.ok(rows.at(-1).smile<0.03,'then it is gone too');
});

test('while she is talking she only echoes your smile lightly',()=>{
  const smileAt=t=>t<1?0.05:0.7;
  const listening=run(new CoExpression(),0,3,t=>({smile:smileAt(t)})).at(-1).smile;
  const talking=run(new CoExpression(),0,3,t=>({smile:smileAt(t)}),true).at(-1).smile;
  assert.ok(talking<listening*0.65&&talking>0.15,`talking ${talking.toFixed(2)} vs listening ${listening.toFixed(2)}`);
});

test('a person who always looks a bit smiley is not mistaken for smiling',()=>{
  const rows=run(new CoExpression(),0,6,()=>({smile:0.35,cheek:0.3}));
  assert.ok(rows.filter(row=>row.t>1).every(row=>row.smile<0.08));
});

test('a sustained frown gets concern (inner brows up, a small tilt), not a mirrored frown',()=>{
  const rows=run(new CoExpression(),0,4,t=>t<1?{}:{frown:0.55,browDown:0.5});
  const late=rows.at(-1);
  assert.ok(late.brow>0.18&&(late.cue.head.roll??0)>0.02,'concerned brows and tilt');
  assert.ok(late.readout.state==='concern');
  assert.ok((late.cue.weights.browDownLeft??0)===0,'never frowns back');
  const brief=run(new CoExpression(),0,1.6,t=>t>1&&t<1.3?{frown:0.55,browDown:0.5}:{});
  assert.ok(brief.every(row=>row.brow<0.1),'a brief frown is ignored');
});

test('when you nod while she listens she nods back a little; while she talks she acknowledges with a smile',()=>{
  const nodAt=t=>t>1&&t<1.5?0.12*Math.sin(Math.PI*(t-1)/0.5):0;
  const listening=run(new CoExpression(),0,3,t=>({pitch:nodAt(t)}));
  assert.ok(listening.some(row=>row.pitch>0.03),'a small mirrored nod');
  assert.ok(listening.some(row=>row.readout.state==='nod'));
  const talking=run(new CoExpression(),0,3,t=>({pitch:nodAt(t)}),true);
  assert.ok(talking.every(row=>row.pitch<0.01),'no nod while talking');
  assert.ok(talking.some(row=>row.smile>0.06),'a brief acknowledging smile');
});

test('distance follows face size, and everything fades when you leave the frame',()=>{
  const co=new CoExpression();
  const rows=run(co,0,2,()=>({smile:0.7,w:0.28}));
  const distance=rows.at(-1).cue.distance;
  assert.ok(distance>0.4&&distance<0.6,`~0.5 m for a face 28% of the frame (${distance.toFixed(2)})`);
  co.ingest(null);
  let cue=null;
  for(let t=2;t<4;t+=1/60)cue=co.step(t,1/60,false);
  assert.ok(cue===null||(cue.weights.mouthSmileLeft??0)<0.02);
  assert.equal(co.readout(4).present,false);
});

test('raised inner brows over level outer brows read as worry; a surprised whole-brow raise does not',()=>{
  const worried=run(new CoExpression(),0,4,t=>t<1?{}:{browInner:0.78,browOuter:0.38,browUp:0.78}).at(-1);
  assert.equal(worried.readout.state,'concern');
  const surprised=run(new CoExpression(),0,4,t=>t<1?{}:{browInner:0.9,browOuter:0.75,browUp:0.9,eyeWide:0.2,jawOpen:0.4}).at(-1);
  assert.notEqual(surprised.readout.state,'concern');
  assert.ok(surprised.brow>0.15,'a surprised face gets a small brow lift back');
});

test('the same fields inside vision.perception face tracks work without the sidecar',()=>{
  const message={type:'vision.perception',kind:'face',tracks:[{x:0.5,y:0.4,w:0.3,h:0.36,smile:0.6,brow_inner:0.2,brow_outer:0.2,pitch:0.1}]};
  const face=parseVisionFace(message,5);
  assert.equal(face.smile,0.6);assert.equal(face.w,0.3);assert.equal(face.pitch,0.1);assert.equal(face.at,5);
  assert.equal(parseVisionFace({type:'vision.perception',kind:'face',tracks:[{x:0.5,y:0.4,name:'张三'}]},5),undefined,
    'today\'s tracks without expression fields are left to the gaze logic');
  assert.equal(parseVisionFace({type:'vision.perception',kind:'face',tracks:[]},5),undefined,'absence is judged by staleness');
  assert.equal(parseVisionFace({type:'vision.perception',kind:'gesture'},5),undefined);
});

test('clear changes in the other face are reported once each: a smile, a real laugh, distress, leaning in',()=>{
  const face=(over={})=>parseFaceUser({type:'face_user',room_id:'r',robot_id:'a',faces:[{x:0.5,y:0.45,w:0.16,h:0.2,smile:0,...over}]},'r','a',0);
  const watch=(change)=>{
    const social=new CoExpression(),seen=[];
    for(let i=0;i<8*60;i++){
      const t=i/60;
      if(i%4===0)social.ingest({...face(t>2?change(t):{}),at:t});
      social.step(t,1/60,false);
      seen.push(...social.takeEvents());
    }
    return seen;
  };
  assert.deepEqual(watch(()=>({smile:0.45})),['smile']);
  assert.deepEqual(watch(()=>({smile:0.9,jaw_open:0.4})).filter(kind=>kind==='laugh'),['laugh']);
  assert.deepEqual(watch(()=>({frown:0.5,brow_inner:0.6,brow_outer:0.1})),['sad']);
  assert.deepEqual(watch(()=>({w:0.42,h:0.5})),['near'],'from across the table to right in front of her');
  assert.deepEqual(watch(()=>({})),[]);
});
