// 活人感的判断层，设计见 docs/规划/活人感融合框架与GNM动作库设计.md。
// 传感器、视觉、听觉只报「发生了什么」。这里把每件事换算成同样的几个数，按现场修正，从动作库里选
// 最接近的一组表情，并管住次数。纯计算：不联网、不读时钟、不碰画面，同一串事实总得到同一串决定。

import {variantCount} from './face-repertoire.ts';

export type Level='light'|'mid'|'strong';
export const LEVEL_LABELS:Record<Level,string>={light:'轻',mid:'中',strong:'强'};
/** 对话进行到哪：没人说话、对方在说、她在想、她在说、她刚说完等对方。 */
export type Phase='rest'|'listen'|'gap'|'speak'|'after';

type Aim='me'|'you'|'it'|'touch'|'praise';
type Point=readonly [surprise:number,like:number,force:number];

/** 一件事本来有多意外、多喜欢、多强烈，冲着谁。`rank` 越大越具体；`again` 同一类一分钟内再来会烦；
 * `sudden` 可能没看见就发生；`ttl` 过了就不补演。 */
type MomentDef={label:string;point:Point;aim:readonly Aim[];rank:number;ttl:number;again?:string;sudden?:boolean};
export const MOMENTS={
  touch:{label:'轻碰头脸',point:[0.30,0.50,0.30],aim:['me','touch'],rank:4,ttl:1.2,again:'touch',sudden:true},
  shoulder:{label:'轻拍肩膀',point:[0.50,0.15,0.30],aim:['me'],rank:4,ttl:1.2,again:'touch',sudden:true},
  nose:{label:'碰鼻子',point:[0.40,-0.35,0.40],aim:['me'],rank:4,ttl:1.2,again:'touch',sudden:true},
  press:{label:'用力按',point:[0.85,-0.55,0.80],aim:['me'],rank:5,ttl:1.2,again:'touch',sudden:true},
  near:{label:'有人凑近',point:[0.60,0.05,0.40],aim:['me'],rank:1,ttl:1.2,again:'near',sudden:true},
  smell:{label:'闻到气味',point:[0.55,0,0.30],aim:['it'],rank:2,ttl:2,again:'smell'},
  sound:{label:'听到响动',point:[0.72,-0.05,0.40],aim:['it'],rank:1,ttl:0.8,again:'sound'},
  friend:{label:'熟人来了',point:[0.50,0.75,0.55],aim:['me','you'],rank:3,ttl:3,sudden:true},
  stranger:{label:'有人来了',point:[0.45,0.18,0.30],aim:['you'],rank:2,ttl:3},
  met:{label:'和来人对上目光',point:[0.10,0.42,0.30],aim:['you'],rank:3,ttl:1},
  wave:{label:'挥手',point:[0.20,0.50,0.35],aim:['you','me'],rank:3,ttl:1.5},
  smile:{label:'对方笑',point:[0.10,0.50,0.32],aim:['you'],rank:2,ttl:1},
  laugh:{label:'对方大笑',point:[0.20,0.85,0.75],aim:['you'],rank:4,ttl:1.2},
  sad:{label:'对方难过',point:[0.20,-0.60,0.40],aim:['you'],rank:3,ttl:2.5},
  good_news:{label:'听到好消息',point:[0.60,0.70,0.55],aim:['you'],rank:4,ttl:2.5},
  praise:{label:'被夸',point:[0.28,0.60,0.42],aim:['praise'],rank:4,ttl:2.5},
  scold:{label:'被怼',point:[0.30,-0.45,0.40],aim:['me'],rank:4,ttl:2.5},
  felt:{label:'心里',point:[0.30,0,0.40],aim:['me','you'],rank:5,ttl:2.5},
} as const satisfies Record<string,MomentDef>;
export type MomentKind=keyof typeof MOMENTS;

/** 动作库的分组：每组在同一个空间里占一个位置。`strong`：有「强」档，别的组最多到「中」。
 * `mood` 是给模型脸红、特效的语气名。 */
type GroupDef={label:string;point:Point;aim:readonly Aim[];restOnly?:boolean;strong?:boolean;mood:string};
export const GROUPS={
  soft_smile:{label:'浅笑',point:[0.12,0.42,0.30],aim:['me','you'],mood:'warm'},
  laugh:{label:'真笑',point:[0.22,0.85,0.72],aim:['me','you'],strong:true,mood:'excited'},
  delight:{label:'惊喜',point:[0.62,0.70,0.58],aim:['me','you'],strong:true,mood:'excited'},
  startle:{label:'惊一下',point:[0.85,-0.20,0.60],aim:['me','it'],strong:true,mood:'amazed'},
  curious:{label:'好奇',point:[0.55,0.08,0.32],aim:['me','you','it'],mood:'curious'},
  puzzled:{label:'疑惑',point:[0.45,-0.28,0.30],aim:['you','it'],mood:'curious'},
  care:{label:'关切',point:[0.15,-0.60,0.40],aim:['you'],mood:'empathetic'},
  enjoy:{label:'享受',point:[0.20,0.52,0.30],aim:['touch'],restOnly:true,mood:'warm'},
  bashful:{label:'不好意思',point:[0.30,0.58,0.38],aim:['praise'],mood:'shy'},
  proud:{label:'得意',point:[0.22,0.66,0.48],aim:['praise'],mood:'playful'},
  disgust:{label:'嫌弃',point:[0.32,-0.55,0.45],aim:['me','it'],mood:'scornful'},
  helpless:{label:'无奈',point:[0.05,-0.25,0.30],aim:['me'],mood:'reluctantly'},
} as const satisfies Record<string,GroupDef>;
export type GroupId=keyof typeof GROUPS;
const GROUP_IDS=Object.keys(GROUPS) as GroupId[];

/** 她开口前写在心里话最前面的心情词（annie_brain.saying.MOODS）→ 最像的几组，前面的优先；喜欢、轻重直接给。
 * 这个词是看过整段对话才写的，比传感器知道得多：不再按现场修正，只管次数。平静不做表情。 */
type Felt={groups:readonly GroupId[];like:number;force:number;
  /** 给模型脸红、特效的语气名；不写就用那一组自己的。 */
  mood?:string};
export const FELT:Record<string,Felt|null>={
  平静:null,
  开心:{groups:['soft_smile','laugh'],like:0.55,force:0.40},
  得意:{groups:['proud','soft_smile'],like:0.55,force:0.45},
  害羞:{groups:['bashful','soft_smile'],like:0.50,force:0.45},
  好奇:{groups:['curious','puzzled'],like:0.10,force:0.35},
  惊讶:{groups:['startle','curious'],like:0,force:0.50},
  无奈:{groups:['helpless','puzzled'],like:-0.20,force:0.40},
  嫌弃:{groups:['disgust','helpless'],like:-0.45,force:0.45},
  // 眉心往上、嘴角往下：替别人难过和自己委屈，脸上是同一副样子。
  委屈:{groups:['care','helpless'],like:-0.55,force:0.50,mood:'sad'},
  生气:{groups:['disgust','helpless'],like:-0.65,force:0.60,mood:'angry'},
  担心:{groups:['care','puzzled'],like:-0.15,force:0.35},
  心疼:{groups:['care','helpless'],like:-0.15,force:0.45},
  难过:{groups:['care','helpless'],like:-0.45,force:0.50,mood:'sad'},
  不舍:{groups:['care','soft_smile'],like:0.05,force:0.40},
};

/** 说这一句时脸上带着的语气名；平静或不认识的词没有。 */
export const feltMood=(mood:string)=>{const felt=FELT[mood];return felt?felt.mood??GROUPS[felt.groups[0]].mood:null;};

/** 性格只改两样：偏爱哪几组、整体幅度。键是 config/personas.toml 里的风格 id。 */
export const PERSONA_ACTING:Record<string,{favour:readonly GroupId[];amp:number}>={
  annie:{favour:['proud'],amp:1},
  'annie-calm':{favour:['care','bashful','soft_smile'],amp:0.85},
  'annie-deadpan':{favour:['helpless'],amp:0.6},
  'annie-savage':{favour:['proud','disgust'],amp:1},
};
const PLAIN={favour:[] as readonly GroupId[],amp:1};

export type Scene={
  phase:Phase;
  /** 面前有没有人、认不认得。 */
  face:boolean;known:boolean;
  /** 内在生活的心情（−1～1）和精力低不低。 */
  valence?:number|null;tired?:boolean;
  /** 刚被眼前的人伤到，还没缓过来；和这个人攒下的亲近、疙瘩（0～1，不认识就是 0）。都由服务端的内核给。 */
  hurt?:boolean;bond?:number;scar?:number;
  persona?:string|null;
  /** 指令、云端动作正在用脸：这时发生的事记下来，不演也不补演。 */
  busy?:'manual'|'cloud'|'off'|null;
};
export type Performance={
  id:number;group:GroupId;level:Level;variant:number;moment:MomentKind;
  /** 性格幅度。 */
  gain:number;
  /** 给模型脸红、特效的语气名。 */
  mood:string;
};
/** 演出日志的一行：做了、没做都记，只有固定词和数字，没有对话内容。 */
export type Decision={
  at:number;moment:string;phase:Phase;facts:string[];score:[number,number,number];
  pick:string|null;runner_up:string|null;skip:string|null;end?:string|null;
};
export type DirectorCue={
  play:Performance|null;
  /** 第一拍：眼睛、眉毛先有反应（0～1），不等判断。 */
  orient:number;
  /** 正在演的事还在继续（手还放在头上）：保持段跟着延长。 */
  sustain:boolean;
  /** 余温：刚才的高兴或不快，约 20 秒消一半，加一点当天的心情（−1～1）。 */
  warmth:number;
};

const MERGE_S=0.25;       // 等这么久，把同时到的几路信号合成一件事
const LATE_S=1;           // 页面切到后台画面会停：这么久都没来得及决定的事，回来不补演
const EPISODE_S=3;        // 这么久以内更具体的信息可以换掉刚才的判断（由愣转笑）
const HELD_S=1.6;         // 板端按住约每秒重报一次：这不算又碰了一次
const HELD_MAX_S=8;       // 一直按着，过了这么久也会烦
const AGAIN_S=60;
const SAME_GROUP_S=12;
const FELT_AGAIN_S=5;     // 对方话音刚落想了一次，开口前又确认一次：同一个心情只演一次
const NEAR_ENOUGH=0.18;   // 换成次接近的一组时，最多差这么多
const FEELING_HALF_S=20;
/** 两次情绪表情之间：同档或更强的那次过去多久才能再来。 */
const LEVEL_GAP_S:Record<Level,number>={light:2.5,mid:6,strong:20};
const LEVELS:readonly Level[]=['light','mid','strong'];
/** 没做的原因。只用固定词，服务端按同一条规则校验后才写进日志。 */
export const SKIPPED={late:'过期',off:'感知已关闭',manual:'按钮指令优先',cloud:'对话动作优先',
  same:'同一件事正在演',repeat:'刚做过同一组',none:'没有合适的一组',soon:'离上一次太近'} as const;

const clamp=(v:number,lo:number,hi:number)=>Math.min(hi,Math.max(lo,v));
export const levelOf=(force:number):Level=>force<0.42?'light':force<=0.62?'mid':'strong';

export type Context={seen?:boolean|null;repeats?:number;known?:boolean;feeling?:number;valence?:number|null;tired?:boolean;force?:number;
  hurt?:boolean;bond?:number;scar?:number};
/** 一件事 → 意外、喜欢、强度，按现场修正。对所有来源都用同一套规则。 */
export function appraise(kind:MomentKind,ctx:Context={}):[number,number,number]{
  const def:MomentDef=MOMENTS[kind];
  let [surprise,like,force]=def.point as [number,number,number];
  force=ctx.force??force;
  // 看见了就不惊；没看见就发生的更惊。
  if(def.sudden&&ctx.seen===true)surprise*=0.55;
  else if(def.sudden&&ctx.seen===false)surprise+=0.18;
  const repeats=def.again?Math.min(3,ctx.repeats??0):0;
  surprise*=Math.pow(0.5,repeats);like-=0.32*repeats;
  if(ctx.known&&def.aim.includes('me'))like+=0.12;
  // 刚闹得不愉快：喜欢最多减 0.35；刚被哄得高兴，也只多一点点。
  const feeling=ctx.feeling??0;
  let mood=(feeling<0?0.35*feeling:0.06*feeling)+0.1*clamp(ctx.valence??0,-1,1);
  // 记在这个人身上的：处得好更高兴一点，心里有疙瘩就热不起来。
  if(def.aim.includes('me'))mood=ctx.hurt?-1:mood+0.15*(ctx.bond??0)-1.2*(ctx.scar??0);
  // 再不高兴，善意的动作（挥手、轻碰）头一回最多换来无奈，不会直接嫌弃。
  like+=Math.max(-0.8,mood);
  if(ctx.tired)force*=0.75;
  return [clamp(surprise,0,1),clamp(like,-1,1),clamp(force,0,1)];
}

/** 离这件事最近的几组，近的在前。喜欢占的分量最大，强度最小。 */
export function rankGroups(kind:MomentKind,score:readonly number[],scene:Pick<Scene,'phase'|'persona'>,hint?:GroupId|null){
  const aim:readonly Aim[]=MOMENTS[kind].aim;
  const favour=(PERSONA_ACTING[scene.persona??'']??PLAIN).favour;
  return GROUP_IDS.filter(id=>{
    const group:GroupDef=GROUPS[id];
    // 听人说话、自己说话时不闭眼享受。
    if(group.restOnly&&scene.phase!=='rest'&&scene.phase!=='after')return false;
    return group.aim.some(item=>aim.includes(item));
  }).map(id=>{
    const [s,l,f]=GROUPS[id].point;
    const distance=Math.hypot(score[0]-s,1.3*(score[1]-l),0.7*(score[2]-f));
    return {id,distance:distance-(favour.includes(id)?0.1:0)-(hint===id?0.1:0)};
  }).sort((a,b)=>a.distance-b.distance);
}

type Pending={kind:MomentKind;at:number;seen:boolean|null;repeats:number;hint?:GroupId|null;force?:number;demo?:boolean;felt?:string};
type Played={group:GroupId;level:Level;at:number;rank:number;kind:MomentKind;id:number};

export class Director{
  private pending:Pending[]=[];
  private past:{family:string;at:number}[]=[];
  private held:{kind:MomentKind;since:number;last:number}|null=null;
  private orientAt=-Infinity;
  private orientLevel=0;
  private feelingValue=0;
  private feelingAt=0;
  private played:Played[]=[];
  private felt:{mood:string;at:number}|null=null;
  private used=new Map<string,number>();
  private nextId=1;
  private rows:Decision[]=[];
  private open=new Map<number,Decision>();
  /** 工作台显示用：最近一次决定。 */
  last:Decision|null=null;

  /** 报一件刚发生的事。`at` 是发生的时间，`seen` 是她事先看见了没有，`force` 是传感器量到的强度（不知道就不给）。
   * `demo`：面板上点的，次数限制放开，每次点都有反应。 */
  notice(kind:MomentKind,now:number,opt:{at?:number;seen?:boolean|null;hint?:GroupId|null;force?:number;demo?:boolean}={}){
    const def:MomentDef=MOMENTS[kind],at=opt.at??now;
    const held=this.held;
    if(def.again&&held?.kind===kind&&now-held.last<HELD_S){
      held.last=now;
      // 手一直放着不是又碰一次；放得太久才算。
      if(now-held.since<HELD_MAX_S)return;
      held.since=now;
    }else if(def.again)this.held={kind,since:now,last:now};
    if(now-at>def.ttl){this.skip(kind,now,SKIPPED.late);return;}
    let repeats=0;
    if(def.again){
      this.past=this.past.filter(item=>now-item.at<AGAIN_S);
      repeats=this.past.filter(item=>item.family===def.again).length;
      this.past.push({family:def.again,at:now});
    }
    // 先看见有人凑近，再被碰到：她是看着手过来的。
    const approached=kind!=='near'&&def.again==='touch'&&
      this.past.some(item=>item.family==='near'&&now-item.at<2.5);
    const seen=opt.seen??(approached?true:null);
    this.pending.push({kind,at:now,seen,repeats,hint:opt.hint,force:opt.force,demo:opt.demo});
    const [surprise,,force]=appraise(kind,{seen,repeats,force:opt.force});
    this.turnTo(surprise,force,now);
  }

  private turnTo(surprise:number,force:number,now:number){
    const orient=surprise<0.2?0:clamp(surprise*(0.5+0.7*force),0,1);
    if(orient>0&&(now-this.orientAt>0.5||orient>this.orientLevel)){this.orientAt=now;this.orientLevel=orient;}
  }

  /** 她自己的反应：开口前那句心里话的心情词。 */
  feel(mood:string,now:number){
    const felt=FELT[mood];
    if(!felt||this.felt?.mood===mood&&now-this.felt.at<FELT_AGAIN_S)return;
    this.felt={mood,at:now};
    this.pending.push({kind:'felt',at:now,seen:null,repeats:0,felt:mood});
    this.turnTo(GROUPS[felt.groups[0]].point[0],felt.force,now);
  }

  feeling(now:number){
    return this.feelingValue*Math.pow(0.5,Math.max(0,now-this.feelingAt)/FEELING_HALF_S);
  }

  /** 每帧调用一次。到点的事只在这一刻决定，错过就不排队。 */
  step(now:number,scene:Scene):DirectorCue{
    let play:Performance|null=null;
    while(this.pending.length&&now-this.pending[0].at>LATE_S)this.skip(this.pending.shift()!.kind,now,SKIPPED.late);
    if(this.pending.length&&(scene.busy||now-this.pending[0].at>=MERGE_S)){
      const batch=this.pending;this.pending=[];
      play=this.decide(batch,now,scene);
    }
    if(this.held&&now-this.held.last>=HELD_S)this.held=null;
    const age=now-this.orientAt;
    const orient=scene.busy||age>0.9?0:this.orientLevel*Math.min(1,age/0.09)*(1-smooth((age-0.35)/0.45));
    const current=this.played.at(-1);
    return {play,orient,sustain:!!this.held&&this.held.kind===current?.kind&&now-current.at<HELD_MAX_S,
      // 自己的情绪 20 秒就淡；内核说她还委屈着，脸就一直沉着。
      warmth:clamp(0.65*(scene.hurt?Math.min(this.feeling(now),-0.85):this.feeling(now))+0.35*clamp(scene.valence??0,-1,1),-1,1)};
  }

  private decide(batch:Pending[],now:number,scene:Scene):Performance|null{
    const top=batch.reduce((best,item)=>MOMENTS[item.kind].rank>=MOMENTS[best.kind].rank?item:best);
    const def:MomentDef=MOMENTS[top.kind];
    const felt=top.felt?FELT[top.felt]:null;
    const score:[number,number,number]=felt?[GROUPS[felt.groups[0]].point[0],felt.like,felt.force*(scene.tired?0.75:1)]:appraise(top.kind,{seen:top.seen,repeats:top.repeats,force:top.force,known:scene.known,
      feeling:this.feeling(now),valence:scene.valence,tired:scene.tired,hurt:scene.hurt,bond:scene.bond,scar:scene.scar});
    const facts:string[]=batch.map(item=>MOMENTS[item.kind].label+(item.felt??''));
    if(top.seen!==null)facts.push(top.seen?'看见了':'没看见');
    if(top.repeats)facts.push('一分钟内第 '+(top.repeats+1)+' 次');
    const row:Decision={at:now,moment:def.label+(top.felt??''),phase:scene.phase,facts:[...new Set(facts)],
      score:score.map(v=>Math.round(v*100)/100) as Decision['score'],pick:null,runner_up:null,skip:null};
    // 高兴或不快先记在心里，演不演都算数。
    this.feelingValue=clamp(this.feeling(now)+2.4*score[1]*(0.5+score[2]),-1,1);
    this.feelingAt=now;
    if(scene.busy)return this.close(row,SKIPPED[scene.busy]);

    const ranked=felt?felt.groups.map((id,index)=>({id,distance:0.15*index})):rankGroups(top.kind,score,scene,top.hint);
    row.runner_up=ranked[1]?GROUPS[ranked[1].id].label:null;
    const previous=this.played.at(-1);
    // 同一件事里更具体的信息可以换掉刚才的判断：由愣转笑，或者凑近之后真的碰到了。
    const upgrade=!!previous&&now-previous.at<EPISODE_S&&(def.rank>previous.rank||!!felt&&previous.kind==='felt');
    const recent=(id:GroupId)=>this.played.some(item=>item.group===id&&now-item.at<SAME_GROUP_S);
    let choice=ranked[0];
    if(choice&&recent(choice.id)&&!top.demo){
      if(upgrade&&previous.group===choice.id)return this.close(row,SKIPPED.same);
      const other=ranked.find(item=>!recent(item.id));
      if(!other||other.distance-ranked[0].distance>NEAR_ENOUGH)return this.close(row,SKIPPED.repeat);
      choice=other;
    }
    if(!choice)return this.close(row,SKIPPED.none);
    let level=levelOf(score[2]);
    // 听和说的时候最多到「中」；浅笑、无奈这类本来就没有「强」。
    const group:GroupDef=GROUPS[choice.id];
    if(level==='strong'&&(!group.strong||scene.phase!=='rest'&&scene.phase!=='after'))level='mid';
    if(!upgrade&&!top.demo)while(!this.levelFree(level,now)){
      const lower=LEVELS[LEVELS.indexOf(level)-1];
      if(!lower)return this.close(row,SKIPPED.soon);
      level=lower;
    }
    const variant=this.variant(choice.id,now);
    const id=this.nextId++;
    this.played.push({group:choice.id,level,at:now,rank:def.rank,kind:top.kind,id});
    if(this.played.length>24)this.played.shift();
    row.pick=GROUPS[choice.id].label+'.'+LEVEL_LABELS[level]+'.'+String(variant+1).padStart(2,'0');
    this.last=row;this.open.set(id,row);
    return {id,group:choice.id,level,variant,moment:top.kind,gain:(PERSONA_ACTING[scene.persona??'']??PLAIN).amp,
      mood:felt?.mood??GROUPS[choice.id].mood};
  }

  private levelFree(level:Level,now:number){
    const from=LEVELS.indexOf(level);
    return this.played.every(item=>LEVELS.indexOf(item.level)<from||now-item.at>=LEVEL_GAP_S[level]);
  }

  /** 同组几条里用最久没用过的那条。 */
  private variant(group:GroupId,now:number){
    let best=0,oldest=Infinity;
    for(let index=0;index<variantCount(group);index++){
      const at=this.used.get(group+index)??-Infinity;
      if(at<oldest){oldest=at;best=index;}
    }
    this.used.set(group+best,now);
    return best;
  }

  private close(row:Decision,skip:string){
    row.skip=skip;this.last=row;this.rows.push(row);
    return null;
  }

  private skip(kind:MomentKind,now:number,reason:string){
    this.close({at:now,moment:MOMENTS[kind].label,phase:'rest',facts:[MOMENTS[kind].label],
      score:[...MOMENTS[kind].point] as Decision['score'],pick:null,runner_up:null,skip:null},reason);
  }

  /** 由别的层直接回应、不占表情名额的事（跟着对方一起笑）：只记心情和日志。 */
  mirrored(kind:MomentKind,now:number,phase:Phase){
    const score=appraise(kind);
    this.feelingValue=clamp(this.feeling(now)+0.8*score[1]*(0.5+score[2]),-1,1);this.feelingAt=now;
    const row:Decision={at:now,moment:MOMENTS[kind].label,phase,facts:[MOMENTS[kind].label],score,
      pick:'跟着对方',runner_up:null,skip:null,end:null};
    this.last=row;this.rows.push(row);
  }

  /** 动作层报告一次演出怎么结束的。 */
  ended(id:number,end:string){
    const row=this.open.get(id);
    if(!row)return;
    row.end=end;this.open.delete(id);this.rows.push(row);
  }

  /** 取走还没上报的日志。 */
  takeRows(){return this.rows.splice(0);}

  clear(){
    this.pending=[];this.past=[];this.held=null;this.orientAt=-Infinity;this.orientLevel=0;
    this.feelingValue=0;this.played=[];this.felt=null;
  }
}

function smooth(x:number){const t=clamp(x,0,1);return t*t*(3-2*t);}
