// 清醒程度：醒着、歇着、犯困、睡着。Vigilance 定现在是哪种、什么事吵得醒她；SleepActs 把它算成低头、合眼、
// 睁眼抬头的曲线，动作层只管叠上去。纯计算，时间由调用方给。设计见 docs/规划/睡醒待机与传感器动作绑定.md。
import {type Axis,clamp,envelope,follow,smooth} from './face-curves.ts';
import type {MomentKind} from './face-director.ts';
import type {ArkitName} from './face-frames.ts';
import {curve} from './face-repertoire.ts';
import type {HeadPose} from './face-rig.ts';

export type Vigil='awake'|'rest'|'drowsy'|'asleep';
/** 对方让她别出声：去睡，或者只是闭嘴。 */
export type SleepOrder='sleep'|'hush'|null;

/** 一件事有多吵（0～1）。到 0.5 睡着也会醒，到 0.2 只动一下。喊名字不在这里：那总是叫得醒。 */
export const NOISE:Partial<Record<MomentKind,number>>={
  press:1,nose:0.8,touch:0.7,shoulder:0.7,friend:0.7,near:0.6,wave:0.6,stranger:0.55,smell:0.4,sound:0.3,
};
const WAKE_AT=0.5;
const STIR_AT=0.2;
const ORDERED=0.6;        // 被叫去睡的打六折：只有用力按和喊名字叫得醒，来人、轻碰只动一下
const DROWSY_LIGHT=0.25;  // 还在犯困时，更小的动静就醒
export const DROWSY_S=21.5; // 先打个哈欠，头垂下去惊回来两次，第三次没起来
const YAWN_S=2.5;
const HUSH_S=8;           // 被叫闭嘴：先抿着嘴低头不看人，过一会儿才睡
const BACK_S=8;           // 被叫去睡后让人碰醒，没别的事，过这么久接着睡
const STIR_GAP_S=15;      // 旁边一直有动静时，越来越不当回事
const STIR_S=1.8;
const WAKE_S=2.6;

export type VigilCue={
  state:Vigil;
  /** 进入这个状态多久（秒）。 */
  age:number;
  /** 要喊名字才听得见：歇着的样子和「在听」要一眼分得开。 */
  closed:boolean;
  /** 是对方叫她去睡的。 */
  ordered:boolean;
  /** 刚被叫闭嘴：抿着嘴。 */
  hushed:boolean;
  /** 刚从困或睡里醒来：叫醒的、自己慢慢醒的（来了人）、被按醒的。 */
  woke:{age:number;by:'call'|'gentle'|'start'}|null;
  /** 睡着时的小动静：动一下，或者睁一只眼看看。 */
  stir:{age:number;kind:'stir'|'peek'}|null;
  /** 面前的人相对她正前方的方向（弧度），睁一只眼时往那边看。 */
  toward?:{yaw:number;pitch:number}|null;
};
export type VigilInput={
  /** 在对话、说话，或者有人正用按钮、指令让她做动作。 */
  engaged:boolean;
  closed:boolean;
  order:SleepOrder;
  face:boolean;
  /** 有没有在用的视觉来源。没有就不知道面前有没有人，多等一倍。 */
  sees:boolean;
  tired:boolean;
  /** 多久没动静开始犯困（秒）；0 是不自己打瞌睡。 */
  doze:number;
};

export class Vigilance{
  private state:Vigil='rest';
  private since:number;
  private born:number;
  private quietAt:number;
  private obeyed:SleepOrder=null;  // 已经照做的那次吩咐
  private ordered=false;
  private alone=false;
  private hushUntil=-Infinity;
  private wokeAt=-Infinity;
  private wokeBy:'call'|'gentle'|'start'='call';
  private stirAt=-Infinity;
  private stirKind:'stir'|'peek'='stir';
  private stirs:number[]=[];

  constructor(now:number){this.since=this.born=this.quietAt=now;}

  get asleep(){return this.state==='asleep';}

  private set(state:Vigil,now:number){if(state!==this.state){this.state=state;this.since=now;}}

  private wake(now:number,by:'call'|'gentle'|'start'){
    if(this.state!=='asleep'&&this.state!=='drowsy')return;
    this.wokeAt=now;this.wokeBy=by;this.stirAt=-Infinity;this.set('rest',now);
  }

  /** 旁边发生了一件事。返回 `slept`：睡着没醒，这件事不用再选表情；`woke`：被它吵醒，之前闭着眼没看见。 */
  disturb(now:number,noise:number,kind:'stir'|'peek'='stir'):'awake'|'woke'|'slept'{
    if(this.state==='awake'||this.state==='rest'){
      if(noise>=STIR_AT)this.quietAt=now;
      return 'awake';
    }
    const felt=noise*(this.ordered?ORDERED:1),closed=this.state==='asleep';
    if(felt>=(closed?WAKE_AT:DROWSY_LIGHT)){
      this.wake(now,noise>=0.9?'start':'gentle');
      this.quietAt=now;this.alone=false;
      return closed?'woke':'awake';
    }
    this.stirs=this.stirs.filter(at=>now-at<180);
    if(closed&&felt>=STIR_AT&&now-this.stirAt>STIR_GAP_S*(1+this.stirs.length)){
      this.stirAt=now;this.stirKind=kind;this.stirs.push(now);
    }
    return 'slept';
  }

  /** 面板上点「没人理她」：不等，直接到开始犯困的那一刻。 */
  bore(now:number){if(this.state==='rest'){this.quietAt=-Infinity;this.hushUntil=now;this.alone=true;}}

  step(now:number,input:VigilInput):VigilCue{
    const ordered=input.order!==null&&!input.engaged;
    if(input.engaged){
      this.wake(now,'call');
      this.quietAt=now;this.hushUntil=-Infinity;this.obeyed=null;this.alone=false;this.set('awake',now);
    }else if(ordered){
      if(this.obeyed!==input.order){
        this.obeyed=input.order;this.hushUntil=-Infinity;
        // 打开网页时她已经睡着了：直接是睡着的样子，不再演一遍去睡。
        if(now-this.born<3){this.state='asleep';this.since=now-60;}
        else if(input.order==='hush'){this.set('rest',now);this.hushUntil=now+HUSH_S;}
        else this.set('asleep',now);
      }else if(now>=this.hushUntil&&now-this.quietAt>=BACK_S)this.set('asleep',now);
    }else{
      this.obeyed=null;
      if(this.state==='awake')this.set('rest',now);
      // 有人在面前就不睡；睡着了来人，慢慢醒过来看看。
      if(input.face&&!this.alone){this.wake(now,'gentle');this.quietAt=now;}
      const limit=input.doze>0?input.doze*(input.tired?0.5:1)*(input.sees?1:2):Infinity;
      if(this.state==='rest'&&now-this.quietAt>=limit)this.set('drowsy',now);
      else if(this.state==='drowsy'&&now-this.since>=DROWSY_S)this.set('asleep',now);
    }
    this.ordered=ordered;
    return {state:this.state,age:now-this.since,closed:input.closed,ordered,hushed:ordered&&now<this.hushUntil,
      woke:now-this.wokeAt<WAKE_S?{age:now-this.wokeAt,by:this.wokeBy}:null,
      stir:this.asleep&&now-this.stirAt<STIR_S?{age:now-this.stirAt,kind:this.stirKind}:null};
  }
}

const SLEEP_PITCH=0.29;   // 约 17°：脖子俯仰最多 18.9°，留一点给呼吸
const SLEEP_ROLL=0.07;
const REST_LOW=0.1;       // 要喊名字才听的时候，头略低、眼皮略松
const REST_LID=0.08;
const BOB_S=7;            // 打瞌睡：头越垂越低，猛地惊回来
const BREATH_S=4.3;       // 睡着约每分钟 14 次，吸气占四成，呼完停一下
/** 偷看固定用一侧眼睛。相机装在哪只眼睛里定下来后，就换成那一侧：睁眼的同时能看见人。 */
const PEEK_EYE='Left',SHUT_EYE='Right';
/** 醒来时眼皮怎么睁开（相对醒来那一刻合着多少）。叫醒的 0.2 秒内睁开大半，再眨一下看清。 */
const WAKE_LIDS={
  call:curve([[0,1],[0.03,1],[0.2,0.24],[0.33,0.6],[0.5,0.05],[0.66,0]]),
  gentle:curve([[0,1],[0.45,0.5],[0.75,0.88],[1.2,0.28],[1.45,0.6],[1.85,0.06],[2.3,0]]),
  start:curve([[0,1],[0.12,0],[0.7,0]]),
};
const WAKE_HEAD={call:7.5,gentle:3.2,start:11};

export type SleepPose={
  weights:Partial<Record<ArkitName,number>>;
  head:HeadPose;
  lids:{left:number;right:number};
  /** 眼睛合着：目光停下（0～1）。 */
  dark:number;
  /** 困着、睡着或赌气：不巡视，不做待机小动作。 */
  still:boolean;
  /** 眼皮正由这里开合，别再插自动眨眼。 */
  lidsBusy:boolean;
  /** 低着头时眼睛还看着原处（醒着、刚醒是 1）；困了眼睛就跟着头往下掉（0）。 */
  steady:number;
  look:{x:number;y:number}|null;
  /** 睡得多沉（0～1），和睡着时这一口气吸了多少（0～1）。 */
  deep:number;air:number;
};
const both=(name:string,value:number)=>({[name+'Left']:value,[name+'Right']:value*0.94});

export class SleepActs{
  private random:()=>number;
  private sink:Axis={pos:0,vel:0};
  private lid:Axis={pos:0,vel:0};
  private hush:Axis={pos:0,vel:0};
  private deep:Axis={pos:0,vel:0};
  private roll:Axis={pos:0,vel:0};
  private yaw:Axis={pos:0,vel:0};
  private lean={roll:0,yaw:0};
  private wokeAge=Infinity;
  private lidFrom=0;
  private side=1;
  private yawns=false;
  private state:Vigil='awake';
  private shiftAt=Infinity;
  private smackAt=-Infinity;
  private steady=1;

  constructor(random:()=>number){this.random=random;}

  step(now:number,dt:number,cue:VigilCue|null,reduced=false):SleepPose{
    const state=cue?.state??'awake',age=cue?.age??0,woke=cue?.woke??null;
    if(state!==this.state){
      if(state==='drowsy')this.yawns=this.random()<0.65;
      if(state==='asleep'){
        this.side=this.random()<0.5?-1:1;
        this.lean={roll:this.side*SLEEP_ROLL*(0.7+0.6*this.random()),yaw:this.side*0.04*this.random()};
        this.shiftAt=now+22+28*this.random();
      }
      this.state=state;
    }
    if(woke&&woke.age<this.wokeAge)this.lidFrom=this.lid.pos;
    this.wokeAge=woke?.age??Infinity;

    const weights:SleepPose['weights']={};
    const add=(more:Record<string,number>)=>{
      for(const [name,value] of Object.entries(more))weights[name as ArkitName]=(weights[name as ArkitName]??0)+value;
    };
    let sink=0,lid=0,sinkSpeed=woke?WAKE_HEAD[woke.by]:3,lidSpeed=10,brow=0,lift=0;
    if(state==='asleep'){
      // 被叫去睡：先点一下头表示听到了，再合眼、低头，约 2.5 秒。
      const start=cue!.ordered?0.5:0;
      lid=age>=start?1:0;lidSpeed=4.2;
      if(age<start){sink=reduced?0:0.45*envelope(age,0.18,0.04,0.25);sinkSpeed=14;}
      else{sink=age>=start+0.25?1:0;sinkSpeed=2.3;}
    }else if(state==='drowsy'){
      const t=age-YAWN_S,round=Math.floor(t/BOB_S),p=t/BOB_S-round;
      sink=0.14;lid=0.34;sinkSpeed=6;
      if(reduced){sink=0.4;lid=0.5;}
      else if(t<0){
        const yawn=this.yawns?envelope(age-0.2,0.8,0.45,0.85):0;
        lid+=0.5*yawn;lift=0.1*yawn;
        add({jawOpen:0.62*yawn,mouthFunnel:0.12*yawn,browInnerUp:0.3*yawn,...both('eyeSquint',0.3*yawn)});
      }else if(p<0.74||round>1){
        const k=smooth(p/0.74);
        sink=0.14+([0.5,0.74,0.92][Math.min(2,round)]-0.14)*k*k;lid=0.3+0.6*k;
      }else{sinkSpeed=13;lidSpeed=18;lid=0.12+0.18*smooth((p-0.8)/0.2);brow=0.3*envelope(p-0.74,0.03,0.05,0.12);}
    }else if(cue?.hushed){sink=0.6;lid=0.34;}
    else if(state==='rest'&&cue!.closed){sink=REST_LOW;lid=REST_LID;}
    follow(this.sink,sink,sinkSpeed,dt);
    if(woke&&woke.age<2.3&&state!=='asleep'){
      this.lid.pos=Math.max(lid,this.lidFrom*WAKE_LIDS[woke.by](woke.age));this.lid.vel=0;
      brow+=(woke.by==='gentle'?0.12:0.24)*envelope(woke.age,0.16,0.2,0.7);
    }else follow(this.lid,lid,lidSpeed,dt);
    if(brow>1e-3)add({browInnerUp:brow,...both('browOuterUp',brow*0.7)});

    const deep=follow(this.deep,state==='asleep'?smooth((this.sink.pos-0.4)/0.5):0,state==='asleep'?6:12,dt);
    if(deep>0.5&&now>=this.shiftAt&&!reduced){
      // 睡一会儿换个姿势，偶尔吧唧一下嘴。
      this.lean={roll:clamp(this.lean.roll+(this.random()*2-1)*0.07,-0.1,0.1),yaw:(this.random()*2-1)*0.06};
      if(this.random()<0.4)this.smackAt=now+0.5;
      this.shiftAt=now+22+28*this.random();
    }
    follow(this.roll,state==='asleep'?this.lean.roll:0,state==='asleep'?2.2:4,dt);
    follow(this.yaw,state==='asleep'?this.lean.yaw:0,state==='asleep'?2.2:4,dt);

    // 呼吸：吸气四成，慢慢呼出，停一下。胸肩起伏，头跟着抬一点。
    const x=((now%BREATH_S)+BREATH_S)%BREATH_S/BREATH_S;
    const air=reduced?0:x<0.4?smooth(x/0.4):1-smooth((x-0.4)/0.42);
    let left=this.lid.pos,right=left,look:SleepPose['look']=null;
    const head={pitch:SLEEP_PITCH*this.sink.pos-0.016*air*deep-lift,yaw:this.yaw.pos,roll:this.roll.pos};
    if(deep>1e-3)add({jawOpen:0.035*deep,browInnerUp:0.04*deep});
    const smack=now-this.smackAt;
    if(smack>=0&&smack<1.1&&state==='asleep'){
      const chew=Math.max(0,Math.sin(smack*Math.PI*2/0.55))*envelope(smack,0.08,0.7,0.3);
      add({jawOpen:0.07*chew,mouthPucker:0.1*chew,...both('mouthPress',0.22*envelope(smack,0.12,0.6,0.35)*(1-chew))});
    }
    const stir=cue?.stir??null;
    if(stir?.kind==='stir'){
      const k=envelope(stir.age,0.18,0.3,1);
      left-=0.16*k;right-=0.13*k;head.pitch-=0.045*k;head.roll+=0.035*this.side*k;
      add({browInnerUp:0.14*k,...both('browDown',0.12*k),...both('mouthPress',0.1*k)});
    }else if(stir){
      // 睁一只眼看看，嘴角一翘，又合上。低着头，眼睛要往上翻一点才看得到前面。
      const k=envelope(stir.age,0.14,1.05,0.3);
      left-=0.62*k;head.pitch-=0.05*k;
      add({[`browOuterUp${PEEK_EYE}`]:0.3*k,[`mouthSmile${PEEK_EYE}`]:0.16*k,[`eyeSquint${SHUT_EYE}`]:0.18*k});
      look={x:clamp((cue?.toward?.yaw??0)*1.9,-0.5,0.5),y:clamp(0.4-(cue?.toward?.pitch??0)*1.9,-0.2,0.6)};
    }
    const sulk=follow(this.hush,cue?.hushed?1:0,6,dt);
    if(sulk>1e-3){
      add({browInnerUp:0.3*sulk,mouthShrugLower:0.3*sulk,mouthPucker:0.1*sulk,...both('mouthPress',0.36*sulk),...both('mouthFrown',0.32*sulk)});
      if(cue?.hushed)look={x:0.42*this.side,y:-0.5};
    }else if(state==='drowsy')look={x:0,y:-0.35*this.sink.pos};
    const down=state==='asleep'||state==='drowsy';
    this.steady+=((down?0:1)-this.steady)*(1-Math.exp(-dt/0.05));
    return {weights,head,lids:{left:clamp(left,0,1),right:clamp(right,0,1)},look,
      dark:state==='asleep'&&stir?.kind!=='peek'?smooth((this.lid.pos-0.55)/0.35):0,
      still:down||!!cue?.hushed,steady:this.steady,lidsBusy:down||!!cue?.hushed||!!woke&&woke.age<1.2,
      deep,air};
  }
}
