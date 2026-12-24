// 话轮动作和动作库：空档里先接住目光、移开想、声音快到看回来；问完抬着眉等；动作库的曲线守住质检门槛。
import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX} from '../src/face-frames.ts';
import {ExpressionLayer} from '../src/face-rig.ts';
import {asksBack,TurnActs} from '../src/face-turns.ts';
import {nodAct,perform,REPERTOIRE} from '../src/face-repertoire.ts';

const rng=seed=>()=>(seed=(seed*48271)%2147483647)/2147483647;
const FPS=60;

/** 只跑话轮层：attention 和 voiceIn 按时间给。 */
function turns(seconds,at,seed=5){
  const acts=new TurnActs(rng(seed)),rows=[];
  for(let i=0;i<seconds*FPS;i++){const t=i/FPS;rows.push({t,...acts.step(t,1/FPS,{attention:'think',voiceIn:null,ending:null,busy:false,...at(t)})});}
  return rows;
}

test('in a normal gap she holds the look, looks away to think, and is back before her voice',()=>{
  for(let seed=1;seed<=30;seed++){
    // 1.2 s from the end of their sentence to her first sound, known 0.5 s ahead.
    const rows=turns(1.2,t=>({voiceIn:t>0.7?1.2-t:null}),seed);
    const away=rows.filter(row=>row.look);
    assert.ok(away.length>0,'she does look away');
    assert.ok(away[0].t>=0.29&&away[0].t<0.36,`first she takes in what was said (${away[0].t.toFixed(2)} s)`);
    assert.ok(away.at(-1).t<0.94,`and is back a quarter of a second before speaking (${away.at(-1).t.toFixed(2)} s)`);
    assert.ok(Math.hypot(away[0].look.x,away[0].look.y)>0.35,'clearly away, not a twitch');
  }
});

test('a long wait keeps changing every one to three seconds and checks back in now and then',()=>{
  let glances=0;
  for(let seed=1;seed<=20;seed++){
    const rows=turns(12,()=>({}),seed);
    const key=row=>row.look?`${row.look.x.toFixed(2)},${row.look.y.toFixed(2)}`:'person';
    let last=0.3,longest=0;
    for(let i=1;i<rows.length;i++)if(key(rows[i])!==key(rows[i-1])){longest=Math.max(longest,rows[i].t-last);last=rows[i].t;}
    assert.ok(longest<3,`never frozen for ${longest.toFixed(1)} s`);
    for(let i=60;i<rows.length;i++)if(!rows[i].look&&rows[i-1].look)glances++;
    assert.ok(rows.slice(180).every(row=>row.state==='thinking'));
    // Brows and head follow smoothly, no steps.
    for(let i=1;i<rows.length;i++)assert.ok(Math.abs(rows[i].head.yaw-rows[i-1].head.yaw)*FPS<0.9);
  }
  assert.ok(glances>=15,`${glances} short looks back in 20 waits`);
});

test('after a question the brows stay up until they answer, or slowly give up',()=>{
  const waiting=turns(6,t=>({attention:t<0.02?'answer':'followup',ending:t<0.01?'question':null}));
  const brow=t=>waiting[Math.round(t*FPS)].weights.browInnerUp??0;
  assert.ok(brow(0.6)>0.2&&brow(1.7)>0.25,'expecting an answer');
  assert.ok(brow(4)<0.12&&brow(4)>0.01&&brow(5.9)<brow(4),'letting go little by little');
  const answered=turns(3,t=>({attention:t<1?'followup':'listen',ending:t<0.01?'question':null}));
  assert.ok((answered[Math.round(1.7*FPS)].weights.browInnerUp??0)<0.02,'gone as soon as they talk');
  assert.ok(turns(3,t=>({attention:'followup',ending:t<0.01?'statement':null})).every(row=>row.state==='none'));
  // The readout may lag and still say "thinking" for a moment after her last word: she does not look away.
  const lagging=turns(1.5,t=>({attention:t<0.7?'think':'followup',ending:t<0.01?'question':null}));
  assert.ok(lagging.every(row=>!row.look)&&(lagging[60].weights.browInnerUp??0)>0.2);
});

test('a reply that hands the turn back is recognized by how it ends',()=>{
  for(const text of ['你呢？','你想先看哪个?','要我再讲一遍吗','“真的假的？”','这样行不行～'])assert.ok(asksBack(text),text);
  for(const text of ['好的。','我还在想呢。','你问什么？我听不清。','','吗啡是药。'])assert.ok(!asksBack(text),text);
});

/** 整个动作层：一段两秒的回复说完，问句和陈述各是什么样。 */
function reply(asking){
  const layer=new ExpressionLayer(0,rng(9),{demeanor:'natural'}),base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT),rows=[];
  for(let i=0;i<5*FPS;i++){
    const t=i/FPS,voiced=t>=0.5&&t<2,speaking=t<2.6;
    base[ARKIT_INDEX.jawOpen]=voiced?0.2+0.15*Math.max(0,Math.sin(t*28)):0;
    const speech={silentAhead:t<0.5?0.5-t:0,until:t<2?'voice':'end',interrupted:false,asking};
    layer.apply(base,t,speaking,out,1,{layer:speaking?'speaking':'social_gaze',attention:speaking?'answer':'followup',triggerClip:null,
      gazeTarget:{yaw:0,pitch:0,roll:0}},speech);
    rows.push({t,brow:out[ARKIT_INDEX.browInnerUp],smile:out[ARKIT_INDEX.mouthSmileLeft],jaw:out[ARKIT_INDEX.jawOpen],
      base:base[ARKIT_INDEX.jawOpen],names:layer.activeNames,breath:layer.breathLift});
  }
  return rows;
}

test('questions and statements end differently, on the last word rather than when the audio runs out',()=>{
  const ask=reply(true),tell=reply(false),max=(rows,key,from,to)=>Math.max(...rows.filter(r=>r.t>=from&&r.t<to).map(r=>r[key]));
  assert.ok(max(ask,'brow',2.3,2.6)>0.15,'brows go up while the last of the audio is still playing');
  assert.ok(max(ask,'brow',2.8,3.6)>max(tell,'brow',2.8,3.6)+0.1,'a question keeps them raised, a statement lets go');
  assert.ok(!ask.some(r=>r.names.includes('afterglow_smile'))&&tell.some(r=>r.names.some(n=>n.startsWith('afterglow'))));
  // Silence in front of the first word: she breathes in just before the voice, once, not when the audio starts.
  const inhales=ask.filter((r,i)=>r.names.includes('inhale')&&!ask[i-1]?.names.includes('inhale')).map(r=>r.t);
  assert.equal(inhales.length,1);
  assert.ok(inhales[0]>0.05&&inhales[0]<0.2,`${inhales[0].toFixed(2)} s, voice at 0.5 s`);
  for(const rows of [ask,tell])for(const r of rows)if(r.t>0.55&&r.t<2)assert.ok(Math.abs(r.jaw-r.base)<1e-6,'the mouth stays the voice’s');
});

test('every placeholder expression passes the library checks: starts and ends at rest, sane pace, no gaze or stray lids',()=>{
  for(const [group,recipes] of Object.entries(REPERTOIRE))for(let variant=0;variant<recipes.length;variant++)
    for(const level of ['light','mid','strong'])for(let seed=1;seed<=4;seed++){
      const act=perform(group,level,variant,rng(seed*977+variant)),name=`${group}.${level}.${variant+1}`;
      let peak=0,prev=act.pose(0).head;
      for(const t of [0,act.duration]){
        const {weights,head}=act.pose(t);
        assert.ok(Object.values(weights).every(v=>v<=0.03),`${name} face at rest at ${t.toFixed(1)} s`);
        assert.ok(Math.hypot(head.pitch,head.yaw,head.roll)<0.012,`${name} head at rest`);
      }
      const smile=[];
      for(let t=1/FPS;t<act.duration;t+=1/FPS){
        const {weights,head,look}=act.pose(t);
        peak=Math.max(peak,Math.hypot(head.pitch-prev.pitch,head.yaw-prev.yaw,head.roll-prev.roll)*FPS*57.3);prev=head;
        assert.ok(Object.entries(weights).every(([key,v])=>v>=0&&v<=1&&!/^eyeLook|^tongue/.test(key)),`${name} leaves gaze to the gaze module`);
        if(look)assert.ok(Math.abs(look.x)<=0.45&&Math.abs(look.y)<=0.45);
        smile.push(weights.mouthSmileLeft??0);
      }
      assert.ok(peak<(group==='laugh'||group==='startle'?95:62),`${name} head ${peak.toFixed(0)}°/s`);
      if(['soft_smile','laugh'].includes(group)){
        // Real smiles take about half a second to form and longer to leave.
        const top=Math.max(...smile),first=smile.findIndex(v=>v>0.03),apex=smile.findIndex(v=>v>top*0.95),
          gone=smile.findLastIndex(v=>v>top*0.7),onset=(apex-first)/FPS,release=(smile.length-gone)/FPS;
        assert.ok(onset>0.2&&onset<0.9,`${name} smile forms in ${onset.toFixed(2)} s`);
        assert.ok(release>onset*1.3,`${name} leaves slower than it came`);
      }
    }
});

test('two performances of the same variant are never identical, and they lean either way',()=>{
  const random=rng(31),sides=new Set(),durations=new Set();
  for(let i=0;i<24;i++){
    const act=perform('curious','mid',0,random);
    durations.add(act.duration.toFixed(3));sides.add(Math.sign(act.pose(act.duration*0.4).head.roll));
  }
  assert.equal(sides.size,2);assert.ok(durations.size>20);
});

test('listening nods vary like people’s: mostly one or two, about four degrees, gentle',()=>{
  const random=rng(77),depths=[];let fastest=0;
  for(let i=0;i<300;i++){
    const act=nodAct(random);let low=0,prev=0;
    for(let t=0;t<=act.duration;t+=1/FPS){const p=act.pose(t).head.pitch;low=Math.max(low,p);fastest=Math.max(fastest,Math.abs(p-prev)*FPS*57.3);prev=p;}
    assert.ok(Math.abs(prev)<0.004,'ends where it began');
    depths.push(low*57.3);
  }
  const mean=depths.reduce((a,b)=>a+b)/depths.length;
  assert.ok(mean>3&&mean<5,`mean ${mean.toFixed(1)}°`);
  assert.ok(new Set(depths.map(d=>d.toFixed(1))).size>25,'no two alike');
  assert.ok(fastest<75,`${fastest.toFixed(0)}°/s`);
});
