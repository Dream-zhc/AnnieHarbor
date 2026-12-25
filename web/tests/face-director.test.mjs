// 判断层：26 个典型场景选对表情组，次数管得住，手一直放着不算反复碰，做没做都有日志。
import test from 'node:test';
import assert from 'node:assert/strict';
import {appraise,Director,GROUPS,levelOf,LEVEL_LABELS,MOMENTS,rankGroups,SKIPPED} from '../src/face-director.ts';

const REST={phase:'rest',face:true,known:false};
const label=id=>GROUPS[id].label;
/** 选中的组：先按现场修正，再找最近的。 */
function pick(kind,ctx={},scene={}){
  const where={...REST,...scene};
  return label(rankGroups(kind,appraise(kind,ctx),where)[0].id);
}

// 设计稿附录 A 的 26 个核对场景。
const SCENARIOS=[
  ['轻碰头脸，看见手过来','touch',{seen:true},{},'享受'],
  ['轻碰头脸，正在听对方说','touch',{},{phase:'listen'},'浅笑'],
  ['轻碰头脸，一分钟内第三次','touch',{repeats:2},{},'无奈'],
  ['轻碰头脸，刚被怼过','touch',{feeling:-1},{},'好奇|浅笑'],
  ['轻拍肩膀，没看见','shoulder',{seen:false},{},'好奇'],
  ['轻拍肩膀，第三次','shoulder',{repeats:2},{},'无奈|嫌弃'],
  ['用力按，没看见','press',{seen:false},{},'惊一下'],
  ['用力按，看见了','press',{seen:true},{},'嫌弃'],
  ['碰鼻子','nose',{},{},'嫌弃'],
  ['凑近，没看见','near',{seen:false},{},'好奇|惊一下'],
  ['凑近，看见了','near',{seen:true},{},'好奇'],
  ['凑近，第三次','near',{repeats:2},{},'无奈|嫌弃'],
  ['气味','smell',{},{},'好奇'],
  ['响动','sound',{},{},'惊一下|好奇'],
  ['熟人突然出现','friend',{seen:false},{},'惊喜|真笑'],
  ['熟人看着走来','friend',{seen:true},{},'真笑|浅笑'],
  ['生人出现','stranger',{},{},'好奇'],
  ['挥手','wave',{},{},'浅笑'],
  ['对方笑','smile',{},{},'浅笑'],
  ['对方大笑','laugh',{},{},'真笑'],
  ['对方难过','sad',{},{},'关切'],
  ['对方说好消息','good_news',{},{phase:'listen'},'惊喜'],
  ['被夸，机灵','praise',{},{persona:'annie'},'得意'],
  ['被夸，毒舌','praise',{},{persona:'annie-savage'},'得意'],
  ['被夸，温柔','praise',{},{persona:'annie-calm'},'不好意思'],
  ['被怼','scold',{},{},'嫌弃|无奈'],
];
test('all 26 reference situations pick a fitting expression',()=>{
  assert.equal(SCENARIOS.length,26);
  const wrong=SCENARIOS.filter(([,kind,ctx,scene,want])=>!want.split('|').includes(pick(kind,ctx,scene)))
    .map(([name,kind,ctx,scene,want])=>`${name}: ${pick(kind,ctx,scene)}，应为 ${want}`);
  assert.deepEqual(wrong,[]);
});

test('the persona only leans towards its own groups and changes how big it plays',()=>{
  const act=persona=>{const d=new Director();d.notice('praise',0);return d.step(0.3,{...REST,persona}).play;};
  assert.equal(act('annie').group,'proud');
  assert.equal(act('annie-calm').group,'bashful');
  assert.ok(act('annie-deadpan').gain<act('annie-calm').gain&&act('annie-calm').gain<act('annie').gain);
  assert.equal(levelOf(0.3),'light');assert.equal(levelOf(0.5),'mid');assert.equal(levelOf(0.8),'strong');
});

/** 按 60 帧跑，返回每次演出的 [时刻, 组, 档]。 */
function play(d,events,seconds,scene=()=>REST){
  const out=[];
  for(let i=0;i<seconds*60;i++){
    const t=i/60;
    for(const [at,kind,opt] of events)if(Math.abs(at-t)<1/120)d.notice(kind,t,opt);
    const {play}=d.step(t,scene(t));
    if(play)out.push([Math.round(t*100)/100,label(play.group),play.level,play.variant]);
  }
  return out;
}

test('signals about the same thing are merged, and a more specific one may replace the first guess',()=>{
  // Hand comes close, radar and touch report within the same quarter second: one reaction, to the touch.
  assert.deepEqual(play(new Director(),[[1,'near'],[1.1,'touch']],3).map(x=>x[1]),['享受']);
  // Seen first as somebody, a second later recognized as a friend: surprise turns into joy.
  assert.deepEqual(play(new Director(),[[1,'stranger'],[2.2,'friend']],5).map(x=>x[1]),['好奇','惊喜']);
  // The other way round changes nothing: she already knows more.
  assert.deepEqual(play(new Director(),[[1,'touch'],[2,'near']],5).map(x=>x[1]),['享受']);
});

test('being patted again and again stops being nice, a hand resting there is one touch',()=>{
  const d=new Director();
  assert.deepEqual(play(d,[[1,'touch'],[5,'touch'],[9,'touch'],[13,'touch']],16).map(x=>x[1]),['享受','浅笑','无奈','嫌弃']);
  // The board repeats a held press about once a second.
  const held=new Director(),marks=Array.from({length:6},(_,i)=>[1+i,'touch']);
  assert.deepEqual(play(held,marks,9).map(x=>x[1]),['享受']);
  const still=new Director();still.notice('touch',0);
  let sustained=0;
  for(let t=0;t<6;t+=1/60){
    if([1,2,3].some(at=>Math.abs(at-t)<1/120))still.notice('touch',t);
    if(still.step(t,REST).sustain)sustained=t;
  }
  assert.ok(sustained>4.2&&sustained<4.8,`she stays with it while the hand is there (${sustained.toFixed(1)} s)`);
});

test('expressions keep their distance: levels step down, then nothing; variants rotate',()=>{
  const d=new Director();
  const got=play(d,[[1,'laugh'],[14,'laugh'],[21,'laugh'],[23,'wave'],[24.5,'smell']],40);
  assert.deepEqual(got.map(x=>x.slice(0,3)),[[1.25,'真笑','strong'],[14.25,'真笑','mid'],[23.25,'浅笑','light']]);
  assert.notEqual(got[0][3],got[1][3],'the same group plays another variant next time');
  const skipped=d.takeRows().filter(row=>row.skip).map(row=>[row.moment,row.skip]);
  assert.deepEqual(skipped,[['对方大笑','刚做过同一组'],['闻到气味','离上一次太近']]);
});

test('while someone talks she never goes above medium, and a command keeps the face to itself',()=>{
  const listening=play(new Director(),[[1,'laugh']],3,()=>({...REST,phase:'listen'}));
  assert.equal(listening[0][2],'mid');
  assert.deepEqual(play(new Director(),[[1,'press',{seen:true}]],3)[0].slice(1,3),['嫌弃','mid'],'only laughing, delight and a start come in strong');
  const d=new Director();
  assert.deepEqual(play(d,[[1,'touch']],4,t=>({...REST,busy:t<2?'manual':null})),[],'missed is missed, never made up');
  assert.equal(d.takeRows()[0].skip,'按钮指令优先');
});

test('a scolding cools the next friendly touch, and the feeling fades by half in twenty seconds',()=>{
  const d=new Director();
  assert.deepEqual(play(d,[[1,'scold'],[6,'touch']],8).map(x=>x[1]),['嫌弃','好奇']);
  const a=d.feeling(30),b=d.feeling(50);
  assert.ok(Math.abs(b/a-0.5)<0.01);
  assert.ok(new Director().step(0,{...REST,valence:-0.8}).warmth<-0.2,'a bad day shows a little even when nothing happens');
});

test('every decision leaves one row: what happened, the score, what was picked and how it ended',()=>{
  const d=new Director();
  play(d,[[1,'touch',{seen:true}]],3);
  assert.equal(d.takeRows().length,0,'an expression still playing is not reported yet');
  d.ended(1,'演完');
  const [row]=d.takeRows();
  assert.deepEqual([row.moment,row.phase,row.facts,row.pick,row.skip,row.end],
    ['轻碰头脸','rest',['轻碰头脸','看见了'],'享受.轻.01',null,'演完']);
  assert.ok(row.score.length===3&&row.runner_up);
  assert.deepEqual(d.takeRows(),[],'reported once');
  // Same facts, same decisions: a log can be replayed with other parameters.
  const events=[[1,'stranger'],[3,'touch'],[6,'touch'],[9,'press'],[15,'smile'],[18,'friend']];
  assert.deepEqual(play(new Director(),events,25),play(new Director(),events,25));
});

test('only fixed words reach the log: the server refuses a whole batch over one stray character',()=>{
  // Same rule as FixedWords in annie_web: letters (Chinese included), digits, spaces and a few marks.
  const allowed=/^[\p{L}\p{N}_ .·（）()-]{1,24}$/u;
  const words=[...Object.values(MOMENTS).map(m=>m.label),...Object.values(GROUPS).map(g=>g.label),...Object.values(SKIPPED),
    '看见了','没看见','一分钟内第 4 次','跟着对方','演完','换成别的','中途收掉',
    ...Object.values(GROUPS).flatMap(g=>Object.values(LEVEL_LABELS).map(level=>g.label+'.'+level+'.01'))];
  assert.deepEqual(words.filter(word=>!allowed.test(word)),[]);
});

test('what the kernel remembers of the person in front shows on her face',()=>{
  const pick=(kind,scene,opts={})=>{const d=new Director();d.notice(kind,1,opts);
    for(let t=1;t<2;t+=1/60){const cue=d.step(t,{phase:'rest',face:true,known:true,persona:'annie',...scene});if(cue.play)return GROUPS[cue.play.group].label;}return null;};
  assert.equal(pick('touch',{}),'享受');
  assert.equal(pick('touch',{hurt:true,scar:0.32}),'无奈','hurt a moment ago: being petted is not enjoyed');
  assert.equal(pick('wave',{hurt:true,scar:0.64}),'无奈','a friendly wave never gets disgust or pity');
  assert.ok(['惊喜','真笑'].includes(pick('friend',{bond:0.7})));
  assert.ok(!['惊喜','真笑','浅笑'].includes(pick('friend',{scar:0.6})),'someone she fell out with is not beamed at');
  const calm=new Director(),sore=new Director();
  assert.ok(calm.step(1,{phase:'rest',face:true,known:true}).warmth===0);
  assert.ok(sore.step(1,{phase:'rest',face:true,known:true,hurt:true}).warmth<-0.4,'and it stays on her face between events');
});

// 文本模型开口前写的心情词，直接定这一下演什么。
import {FELT,feltMood} from '../src/face-director.ts';
import {readFileSync} from 'node:fs';

test('心情词表和后端是同一张，每个词都有去处',()=>{
  const source=readFileSync(new URL('../../packages/annie-brain/src/annie_brain/saying.py',import.meta.url),'utf8');
  const words=/MOODS = \(([^)]*)\)/.exec(source)[1].match(/[\u4e00-\u9fff]+/g);
  assert.deepEqual(Object.keys(FELT).sort(),[...words].sort());
  for(const [mood,felt] of Object.entries(FELT))if(felt)for(const id of felt.groups)assert.ok(GROUPS[id],mood+' '+id);
});

test('心里什么感觉，脸上就是什么；同一句只演一次',()=>{
  const run=(moods,scene={...REST,phase:'gap'})=>{
    const director=new Director(),picks=[];
    for(const [mood,at] of moods){
      director.feel(mood,at);
      const cue=director.step(at+0.3,scene);
      picks.push(cue.play?label(cue.play.group):null);
    }
    return {picks,director};
  };
  assert.deepEqual(run([['得意',0]]).picks,['得意']);
  assert.deepEqual(run([['委屈',0]]).picks,['关切']);
  assert.deepEqual(run([['平静',0]]).picks,[null]);
  assert.deepEqual(run([['没听过的词',0]]).picks,[null]);
  // 话音刚落时想了一次，开口前确认一次：不重演。改了主意：马上换。
  assert.deepEqual(run([['得意',0],['得意',1.5]]).picks,['得意',null]);
  assert.deepEqual(run([['好奇',0],['心疼',1.2]]).picks,['好奇','关切']);
  // 连着几句都得意：换一组近的，不会每句都摆同一张脸。
  assert.deepEqual(run([['得意',0],['得意',9]]).picks,['得意','浅笑']);
});

test('心情词比规则猜的更准：刚按“被怼”皱了眉，她心里其实觉得好笑，就换过来',()=>{
  const director=new Director(),scene={...REST,phase:'gap'};
  director.notice('scold',0);
  assert.ok(director.step(0.3,scene).play);
  director.feel('开心',0.8);
  const cue=director.step(1.1,scene);
  assert.equal(label(cue.play.group),'浅笑');
  assert.equal(director.last.moment,'心里开心');
  assert.match(director.last.moment,/^[\w .·（）()\u4e00-\u9fff-]{1,24}$/);  // 服务端日志只收固定词
  assert.ok(director.feeling(1.1)>0);
});

test('说这一句时的语气跟着心情走',()=>{
  assert.equal(feltMood('委屈'),'sad');
  assert.equal(feltMood('得意'),GROUPS.proud.mood);
  assert.equal(feltMood('平静'),null);
  assert.equal(feltMood('没听过的词'),null);
});

test('委屈之后脸会沉一阵，高兴之后会暖一阵',()=>{
  const warmth=mood=>{const director=new Director();director.feel(mood,0);director.step(0.3,REST);return director.step(5,REST).warmth;};
  assert.ok(warmth('委屈')<-0.3);
  assert.ok(warmth('开心')>0.3);
});
