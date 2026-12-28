// 表情预览的动作层：眨眼、皱眉、点头这些不用录，按曲线实时算，叠加在旁路给的嘴型表情上。
// 对话里她做的动作（reb_main 的 action_trigger）和面板按钮都走这里。
import {ARKIT_COUNT,ARKIT_INDEX,type ArkitName,type SpeechAccent,type SpeechLookahead} from './face-frames.ts';
import {envelope,smooth} from './face-curves.ts';
import {FaceAttention} from './face-attention.ts';
import {FaceInertializer} from './face-inertialize.ts';
import type {AliveDirective,Attention} from './face-perception.ts';
import type {HeadMotion} from './face-motion.ts';
import {pickPoolMotion,type MotionPoolKey} from './face-motion-pool.ts';
import type {FacePerformanceClip} from './face-gnm-clip.ts';
import type {DirectorCue,GroupId,Level,Performance} from './face-director.ts';
import {type Act,nodAct,perform,variantCount} from './face-repertoire.ts';
import {TurnActs} from './face-turns.ts';
import {SleepActs,type VigilCue} from './face-vigilance.ts';

export type HeadPose={pitch:number;yaw:number;roll:number};  // 弧度：低头 / 向她自己的左边转 / 向她左肩歪
export type ControlMode='manual'|'cloud'|'speaking'|'reflex'|'social_gaze'|'patrol'|'idle';
export type TriggerSource='manual'|'cloud'|'auto';
export const CONTROL_MODE_LABELS:Record<ControlMode,string>={
  manual:'手动指令',cloud:'云端动作',speaking:'说话驱动',
  reflex:'感知反射',social_gaze:'社交注视',patrol:'待机巡视',idle:'安静待机',
};
export type ExternalAliveDirective={
  layer:ControlMode;
  gazeTarget:{yaw:number;pitch:number;roll:number}|null;
  triggerClip:string|null;
  energy?:number;
  attention?:Attention;
  wakeAge?:number;
  /** 判断层这一帧的决定：演哪条、第一拍的反应、余温。 */
  cue?:DirectorCue|null;
  /** 面前有没有人：余温的笑意是给人看的，没人时收着。 */
  facing?:boolean;
  /** 醒着、歇着、犯困还是睡着。 */
  vigil?:VigilCue|null;
  /** 听对方说话的窗口还有多久关（秒）。 */
  closingIn?:number|null;
  idleMood?:AliveDirective['idleMood'];
  response?:AliveDirective['response'];
  distance?:number|null;
  reducedMotion?:boolean;
};
/** 神态风格。写实克制学首形 Origin F1：嘴型收一点、句间换气垂眸、句尾留一点笑意、头动小而慢。 */
export type Demeanor='natural'|'restrained'|'lively';
export const DEMEANORS:{id:Demeanor;label:string;title:string}[]=[
  {id:'natural',label:'自然亲和',title:'保持说话口型，放松眉眼，视线先到、头颈跟随，长句换气时短暂垂眸'},
  {id:'restrained',label:'写实克制',title:'嘴型收一成；句间停顿垂眸换气、开口前抬眼看人；句尾留一点笑意；头动小而慢'},
  {id:'lively',label:'活泼',title:'嘴型原样；每句开头点头挑眉，头动大而快'},
];
export const DEMEANOR_MOUTH:Record<Demeanor,number>={natural:1,restrained:0.9,lively:1};
// 旧版首次打开就写入 restrained，无法区分默认值和手选。保留旧版主动选的活泼。
export const DEMEANOR_KEY='annie_face_demeanor_v2';
export function savedDemeanor():Demeanor{
  try{
    const style=window.localStorage.getItem(DEMEANOR_KEY);
    if(style==='natural'||style==='restrained'||style==='lively')return style;
    if(window.localStorage.getItem('annie_face_demeanor')==='lively')return 'lively';
  }catch{/* 无存储权限时仍可在本页切换。 */}
  return 'natural';
}
export function saveDemeanor(style:Demeanor){
  try{window.localStorage.setItem(DEMEANOR_KEY,style);}catch{}
}
/** 说话时从表情时间轴读到的前瞻：嘴还要闭多久、这段回复是被打断还是说完了、这句话的语义情绪，
 * 以及接下来已经知道的重读音节（`accents`），用来提前一点点头、挑眉。 */
export type SpeechCue={silentAhead:number;until:SpeechLookahead['until'];interrupted:boolean;mood?:string|null;
  accents?:readonly SpeechAccent[];
  /** 这段回复是以问句收尾的：说完等着对方接话。 */
  asking?:boolean};
/** 对方的脸带来的回应（face-coexpression）：叠加的表情、头动，以及对方离多远（米，眼睛按它会聚）。 */
export type SocialCue={weights:Partial<Record<ArkitName,number>>;head?:Partial<HeadPose>;distance?:number|null};
const LIP_PARTS=['mouthLowerDownLeft','mouthLowerDownRight','mouthUpperUpLeft','mouthUpperUpRight',
  'mouthStretchLeft','mouthStretchRight'] as const;
/** A2F 的嘴角上扬随每个音节一起一落，看起来像一直咧嘴笑（首形的说话测试里嘴角几乎不动）。
 * 语气开心时保留，平常收掉大半（写实克制收得更多），难过、生气时几乎不笑。原地改说话帧。 */
export function restrainSpeechSmile(weights:Float32Array,style:Demeanor,mood?:string|null){
  const tone=mood??'';
  const keep=POSITIVE_MOOD.test(tone)?0.85:NEGATIVE_MOOD.test(tone)?0.3:style==='restrained'?0.45:style==='natural'?0.62:0.7;
  weights[ARKIT_INDEX.mouthSmileLeft]*=keep;weights[ARKIT_INDEX.mouthSmileRight]*=keep;
  return weights;
}
/** 原地收小说话口型：下巴和闭唇按同一比例缩，b/p/m 照样闭得上；圆唇、抿唇不缩，口型照样清楚。 */
export function restrainMouth(weights:Float32Array,scale:number){
  if(scale===1)return weights;
  weights[ARKIT_INDEX.jawOpen]*=scale;
  weights[ARKIT_INDEX.mouthClose]*=scale;
  const lips=0.5+0.5*scale;
  for(const name of LIP_PARTS)weights[ARKIT_INDEX[name]]*=lips;
  return weights;
}
type Weights=Partial<Record<ArkitName,number>>;
type Pose={weights:Weights;head?:Partial<HeadPose>};
type Clip={duration:number;pose:(t:number)=>Pose;act?:Act};
type SpringAxis={pos:number;vel:number};

function stepSpring(axis:SpringAxis,goal:number,omega:number,dt:number,maxSpeed=2.6){
  if(dt<=0)return axis.pos;
  const e=Math.exp(-omega*dt);
  const d=axis.pos-goal;
  const c2=axis.vel+omega*d;
  const nextPos=goal+(d+c2*dt)*e;
  const nextVel=(axis.vel-omega*c2*dt)*e;
  if(dt<=0.25){
    const delta=nextPos-axis.pos;
    const limit=maxSpeed*dt;
    if(Math.abs(delta)>limit){
      axis.pos+=Math.sign(delta)*limit;
      axis.vel=Math.sign(delta)*maxSpeed;
      return axis.pos;
    }
  }
  axis.pos=nextPos;
  axis.vel=nextVel;
  return axis.pos;
}

/** A real blink: closes in ~70 ms, opens slower (~160 ms). */
export function blinkCurve(t:number){
  return blinkProfile(t,0.07,0.04,0.16);
}
function blinkProfile(t:number,closeS:number,holdS:number,openS:number){
  if(t<0||t>closeS+holdS+openS)return 0;
  if(t<closeS)return Math.pow(t/closeS,1.6);
  if(t<closeS+holdS)return 1;
  return 1-smooth((t-closeS-holdS)/openS);
}
type AutoBlinkKind='full'|'soft'|'double'|'gaze'|'sleepy'|'deep';
/** 按生理分布采样自然眨眼间隔：大多数 2.5–5.4 s（每分钟约 14 次），夹杂 1.0–1.9 s 短连眨与 5.4–8 s 专注凝视。 */
export function sampleBlinkInterval(
  random:()=>number,
  mood?:AliveDirective['idleMood']|null,
  attention?:Attention,
):number{
  const u=Math.min(0.9999,Math.max(0,random()));
  let sec:number;
  if(u<0.14)sec=1.0+(u/0.14)*0.9;
  else if(u<0.84)sec=2.5+Math.pow((u-0.14)/0.7,1.25)*2.9;
  else sec=5.4+((u-0.84)/0.16)*2.6;
  if(mood==='sleepy')sec*=1.18;
  else if(mood==='dreamy')sec*=1.08;
  else if(attention==='listen'||mood==='curious')sec*=1.12;
  return sec;
}
function makeAutoBlinkClip(kind:AutoBlinkKind,random:()=>number):{name:string;clip:Clip}{
  const r=()=>random();
  const asym=(r()*2-1)*0.005;  // 左右眼睑 ±5 ms 极细微生理不同步，打破机械镜像感且不会显得像眨单眼
  const asymAmp=(r()*2-1)*0.018;
  if(kind==='double'){
    const close1=0.058+r()*0.018,hold1=0.024+r()*0.018,open1=0.125+r()*0.035;
    const gap=0.22+r()*0.055;
    const close2=0.06+r()*0.018,hold2=0.026+r()*0.018,open2=0.145+r()*0.04;
    const amp1=0.92+r()*0.08,amp2=amp1*(0.82+r()*0.14);
    const duration=gap+close2+hold2+open2+Math.abs(asym)+0.01;
    return {name:'double_blink',clip:{duration,pose:t=>{
      const l=Math.max(amp1*blinkProfile(t,close1,hold1,open1),amp2*blinkProfile(t-gap,close2,hold2,open2));
      const rr=Math.max(amp1*blinkProfile(t-asym,close1,hold1,open1),amp2*blinkProfile(t-gap-asym,close2,hold2,open2));
      const peak=Math.max(l,rr);
      return {weights:{eyeBlinkLeft:Math.min(1,l),eyeBlinkRight:Math.min(1,rr),
        eyeSquintLeft:peak*0.09,eyeSquintRight:peak*0.09}};
    }}};
  }
  if(kind==='deep'){
    // 句间换气、情绪转折时的慢深眨眼：约 0.4 秒，闭眼时头跟着轻轻一低。
    const closeS=0.11+r()*0.02,holdS=0.07+r()*0.02,openS=0.19+r()*0.04,amp=0.97+r()*0.03;
    const duration=closeS+holdS+openS+Math.abs(asym)+0.01;
    return {name:'deep_blink',clip:{duration,pose:t=>{
      const l=Math.min(1,amp*blinkProfile(t,closeS,holdS,openS));
      const rr=Math.min(1,amp*blinkProfile(t-asym,closeS,holdS,openS));
      const peak=Math.max(l,rr);
      return {weights:{eyeBlinkLeft:l,eyeBlinkRight:rr,eyeSquintLeft:peak*0.14,eyeSquintRight:peak*0.14},
        head:{pitch:0.028*envelope(t,closeS,holdS,openS+0.12)}};
    }}};
  }
  const closeS=kind==='sleepy'?0.088+r()*0.034:kind==='soft'?0.052+r()*0.018:kind==='gaze'?0.05+r()*0.016:0.058+r()*0.024;
  const holdS=kind==='sleepy'?0.055+r()*0.038:kind==='soft'?0.014+r()*0.016:kind==='gaze'?0.02+r()*0.016:0.026+r()*0.022;
  const openS=kind==='sleepy'?0.195+r()*0.085:kind==='soft'?0.105+r()*0.045:kind==='gaze'?0.115+r()*0.04:0.138+r()*0.068;
  const amp=kind==='soft'?0.58+r()*0.22:kind==='gaze'?0.82+r()*0.16:0.93+r()*0.07;
  const duration=closeS+holdS+openS+Math.abs(asym)+0.01;
  return {name:'blink',clip:{duration,pose:t=>{
    const l=Math.min(1,Math.max(0,(amp+asymAmp)*blinkProfile(t,closeS,holdS,openS)));
    const rr=Math.min(1,Math.max(0,(amp-asymAmp)*blinkProfile(t-asym,closeS,holdS,openS)));
    const squint=Math.max(l,rr)*(kind==='sleepy'?0.16:0.10);
    return {weights:{eyeBlinkLeft:l,eyeBlinkRight:rr,eyeSquintLeft:squint,eyeSquintRight:squint}};
  }}};
}
const scale=(weights:Weights,k:number):Weights=>Object.fromEntries(
  Object.entries(weights).map(([name,value])=>[name,(value??0)*k])) as Weights;
const both=(base:string,value:number):Weights=>({[base+'Left']:value,[base+'Right']:value}) as Weights;
function held(duration:number,weights:Weights,head:Partial<HeadPose>={},attack=0.22,release=0.35):Clip{
  return {duration,pose:t=>{
    const k=envelope(t,attack,Math.max(0,duration-attack-release),release);
    return {weights:scale(weights,k),head:Object.fromEntries(Object.entries(head).map(([a,v])=>[a,(v??0)*k]))};
  }};
}
const swing=(t:number,duration:number,cycles:number)=>Math.sin(Math.PI*2*cycles*t/duration)*envelope(t,0.08,duration-0.28,0.2);

const blink:Clip={duration:0.28,pose:t=>({weights:both('eyeBlink',blinkCurve(t))})};
const CLIPS:Record<string,Clip>={
  blink,
  double_blink:{duration:0.55,pose:t=>({weights:both('eyeBlink',Math.max(blinkCurve(t),blinkCurve(t-0.26)))})},
  wink_left:held(0.6,{eyeBlinkLeft:1,cheekSquintLeft:0.35,mouthSmileLeft:0.35,browDownLeft:0.2},{roll:0.05},0.08,0.25),
  wink_right:held(0.6,{eyeBlinkRight:1,cheekSquintRight:0.35,mouthSmileRight:0.35,browDownRight:0.2},{roll:-0.05},0.08,0.25),
  frown:held(1.6,{...both('browDown',1),browInnerUp:0.25,...both('noseSneer',0.45),...both('eyeSquint',0.45),...both('mouthFrown',0.35),...both('mouthPress',0.3)},{pitch:0.05}),
  brow_raise:held(1.3,{browInnerUp:0.9,...both('browOuterUp',0.9),...both('eyeWide',0.4)},{pitch:-0.04},0.15,0.35),
  smile:held(1.8,{...both('mouthSmile',0.85),...both('cheekSquint',0.55),...both('eyeSquint',0.35),...both('mouthDimple',0.3),jawOpen:0.08}),
  laugh:{duration:1.6,pose:t=>{
    const k=envelope(t,0.15,1.05,0.4),ha=0.5+0.5*Math.sin(t*Math.PI*2*4.5);
    return {weights:scale({...both('mouthSmile',0.95),...both('cheekSquint',0.7),...both('eyeSquint',0.55),
      jawOpen:0.18+0.22*ha,...both('mouthUpperUp',0.25)},k),head:{pitch:-0.09*k}};
  }},
  surprise:held(1.4,{browInnerUp:0.95,...both('browOuterUp',0.85),...both('eyeWide',0.85),jawOpen:0.32,mouthFunnel:0.2},{pitch:-0.05},0.12,0.4),
  smirk:held(1.5,{mouthSmileLeft:0.7,mouthDimpleLeft:0.35,cheekSquintLeft:0.35,eyeSquintLeft:0.3,browDownRight:0.25,mouthPressRight:0.2},{roll:0.06,yaw:-0.04}),
  pout:held(1.6,{mouthPucker:0.75,...both('browDown',0.55),mouthShrugLower:0.3,...both('mouthFrown',0.25)},{pitch:0.04}),
  sad:held(2.0,{browInnerUp:0.75,...both('mouthFrown',0.6),...both('eyeLookDown',0.3),...both('eyeSquint',0.15),mouthShrugLower:0.2},{pitch:0.12}),
  skeptical:held(1.6,{browDownLeft:0.55,browOuterUpRight:0.6,...both('eyeSquint',0.35),...both('mouthPress',0.3),mouthLeft:0.15},{roll:-0.07}),
  look_left:held(1.3,{eyeLookOutLeft:0.55,eyeLookInRight:0.55},{yaw:0.42},0.25,0.4),
  look_right:held(1.3,{eyeLookInLeft:0.55,eyeLookOutRight:0.55},{yaw:-0.42},0.25,0.4),
  look_center:held(3,{}),
  look_up:held(1.3,{...both('eyeLookUp',0.6),browInnerUp:0.2},{pitch:-0.3},0.25,0.4),
  look_down:held(1.3,{...both('eyeLookDown',0.6)},{pitch:0.3},0.25,0.4),
  // 一瞥约 15–20°：0.75 那么大会像翻白眼。想事情时往上看也略偏一侧，不是直直往上翻。
  glance_left:held(0.72,{eyeLookOutLeft:0.5,eyeLookInRight:0.5},{},0.08,0.2),
  glance_right:held(0.72,{eyeLookInLeft:0.5,eyeLookOutRight:0.5},{},0.08,0.2),
  glance_up:held(0.72,{...both('eyeLookUp',0.4),eyeLookOutLeft:0.18,eyeLookInRight:0.18,browInnerUp:0.08},{},0.08,0.2),
  glance_down:held(0.72,{...both('eyeLookDown',0.45)},{},0.08,0.2),
  nod:{duration:0.85,pose:t=>({weights:{},head:{pitch:0.2*Math.max(0,Math.sin(Math.PI*2*t/0.85))}})},
  shake:{duration:1.6,pose:t=>({weights:both('browDown',0.2*envelope(t,0.2,1.0,0.4)),head:{yaw:0.3*swing(t,1.6,2)}})},
  tilt_left:held(1.8,{browInnerUp:0.2},{roll:0.24}),
  tilt_right:held(1.8,{browInnerUp:0.2},{roll:-0.24}),
  cross_eyes:held(2.0,{...both('eyeLookIn',0.9)},{},0.2,0.35),
  sniff:held(1.4,{...both('noseSneer',0.65),...both('eyeSquint',0.35),...both('cheekSquint',0.2)},{pitch:-0.1},0.15,0.4),
  yawn:held(2.1,{jawOpen:0.85,...both('eyeBlink',0.55),browInnerUp:0.35,mouthFunnel:0.15},{pitch:-0.12},0.5,0.6),
  think:held(2.2,{...both('eyeLookUp',0.5),eyeLookOutLeft:0.3,eyeLookInRight:0.3,browInnerUp:0.3,...both('mouthPress',0.25)},{roll:0.12,yaw:0.1}),
  shy:held(2.0,{...both('eyeLookDown',0.5),...both('mouthSmile',0.45),...both('cheekSquint',0.3)},{pitch:0.16,yaw:-0.12}),
  proud:held(1.9,{...both('mouthSmile',0.65),...both('cheekSquint',0.35),...both('eyeSquint',0.2)},{pitch:-0.14}),
  listen:held(2.4,{...both('eyeWide',0.12),browInnerUp:0.12},{roll:-0.12,yaw:-0.06}),
  // 倾听时的「我在听」只动眉眼和俯仰，不占用说话口型或改变注视的左右方向。
  listen_nod:{duration:0.62,pose:t=>({
    weights:{browInnerUp:0.16*envelope(t,0.08,0.07,0.30),...both('eyeSquint',0.19*envelope(t,0.14,0.04,0.30))},
    head:{pitch:0.17*envelope(t,0.14,0.06,0.23)-0.045*envelope(t-0.32,0.11,0.02,0.17)},
  })},
  listen_brow:held(0.55,{browInnerUp:0.28,...both('browOuterUp',0.18),...both('eyeWide',0.12)},{},0.11,0.31),
  // D3 只选择听者表情。点头时机仍由 MaAI 决定，保留真实注视方向。
  listen_joy:held(1.35,{...both('mouthSmile',0.62),...both('cheekSquint',0.55),
    ...both('eyeSquint',0.25)},{},0.21,0.48),
  listen_care:held(1.55,{browInnerUp:0.75,...both('mouthFrown',0.43),
    ...both('eyeSquint',0.16)},{roll:0.055},0.24,0.52),
  // 说话节拍：一句开头、重读的字上眉毛一挑、头轻点一下（像真人说话那样）
  beat_nod:{duration:0.45,pose:t=>{
    const k=Math.sin(Math.PI*Math.min(1,t/0.45));
    return {weights:{browInnerUp:0.3*k,...both('browOuterUp',0.25*k)},head:{pitch:0.07*k}};
  }},
  brow_flash:held(0.6,{browInnerUp:0.55,...both('browOuterUp',0.5),...both('eyeWide',0.15)},{},0.12,0.3),
  // 重读音节上的点头：比句头的点头慢一点、深一点，头颈弹簧滤过后仍有 2–4°，眉毛跟着轻轻一抬。
  speech_nod:{duration:0.7,pose:t=>{
    const k=Math.sin(Math.PI*Math.min(1,t/0.7));
    return {weights:{browInnerUp:0.08*envelope(t,0.1,0.1,0.3),...both('browOuterUp',0.05*envelope(t,0.1,0.1,0.3))},
      head:{pitch:0.12*k}};
  }},
  // 待机面部微循环池（绝不占用 jawOpen / mouthPucker，不干说话口型；唤醒/说话立即平滑让位）
  idle_exhale:held(2.7,{...both('eyeSquint',0.12),...both('eyeBlink',0.22),browInnerUp:0.08,...both('mouthPress',0.07)},{pitch:0.032},0.55,0.85),
  idle_lip_press:held(2.3,{...both('mouthPress',0.22),...both('mouthDimple',0.12),browInnerUp:0.14,browDownLeft:0.07},{roll:0.038},0.4,0.7),
  idle_gentle_relax:held(2.5,{browInnerUp:0.16,...both('eyeSquint',0.10),mouthShrugLower:0.10},{pitch:0.024,yaw:0.03},0.5,0.8),
  // 语义情绪起势微姿态（只动眉眼与轻度头颈，绝不改动说话嘴型）
  mood_angry:held(1.5,{...both('browDown',0.55),...both('noseSneer',0.35),...both('eyeSquint',0.3)},{pitch:0.09,roll:-0.06},0.16,0.42),
  mood_empathy:held(1.8,{browInnerUp:0.55,...both('eyeLookDown',0.12)},{pitch:0.08,roll:0.13},0.22,0.5),
  mood_sad:held(2.0,{browInnerUp:0.65,...both('eyeLookDown',0.22)},{pitch:0.13,roll:0.09},0.25,0.55),
  mood_excited:held(1.3,{...both('cheekSquint',0.45),...both('browOuterUp',0.35)},{pitch:-0.07,roll:0.06},0.14,0.38),
  mood_mischief:held(1.5,{browDownLeft:0.22,browOuterUpRight:0.48,...both('cheekSquint',0.35)},{roll:0.11,yaw:-0.08},0.18,0.42),
  mood_amazed:held(1.3,{browInnerUp:0.7,...both('browOuterUp',0.65),...both('eyeWide',0.55)},{pitch:-0.09},0.12,0.4),
  mood_sigh:held(1.7,{browInnerUp:0.5,...both('eyeLookDown',0.25)},{pitch:0.14},0.25,0.55),
  // 写实克制（首形 Origin F1 式）：换气后抬眼看人、句尾留一点笑意、重点句慢慢歪一点头、微扬下巴。
  speak_lift:held(0.75,{browInnerUp:0.1,...both('browOuterUp',0.07),...both('eyeWide',0.07)},{pitch:-0.022},0.14,0.42),
  afterglow_smile:held(1.5,{...both('mouthSmile',0.24),...both('cheekSquint',0.16),...both('eyeSquint',0.08),
    ...both('mouthDimple',0.08)},{pitch:0.012},0.14,0.72),
  afterglow_soft:held(1.5,{browInnerUp:0.14,...both('mouthPress',0.1),...both('eyeSquint',0.06)},{pitch:0.03},0.18,0.72),
  emphasis_tilt_left:held(1.8,{browInnerUp:0.08},{roll:0.08,pitch:-0.045},0.45,0.75),
  emphasis_tilt_right:held(1.8,{browInnerUp:0.08},{roll:-0.08,pitch:-0.045},0.45,0.75),
  // 开口前吸一口气：嘴唇微微分开、鼻翼一张、下巴微抬、眉眼略提；开口时嘴部让给说话口型。
  inhale:{duration:0.62,pose:t=>{
    const k=envelope(t,0.26,0.12,0.24);
    return {weights:{jawOpen:0.06*k,...both('mouthLowerDown',0.05*k),...both('noseSneer',0.09*k),
      browInnerUp:0.07*k,...both('eyeWide',0.05*k)},head:{pitch:-0.024*k}};
  }},
};

export const EMOTION_ONSET_CLIPS:Record<string,string>={
  angry:'mood_angry',怒:'mood_angry',scornful:'mood_angry',
  empathetic:'mood_empathy',
  sad:'mood_sad',哀:'mood_sad',
  excited:'mood_excited',喜:'mood_excited',乐:'mood_excited',
  mischievously:'mood_mischief',playful:'mood_mischief',
  amazed:'mood_amazed',
};
export const SOUND_ONSET_CLIPS:Record<string,string>={
  laughing:'mood_excited',giggles:'mood_excited',sighing:'mood_sigh',gasp:'mood_amazed',snorts:'mood_mischief',
};

/** Panel buttons, in display order (all universal face & neck clips). */
export const FACE_COMMANDS:{id:string;label:string}[]=[
  {id:'blink',label:'眨眼'},{id:'double_blink',label:'连眨两下'},{id:'wink_left',label:'左眼 Wink'},
  {id:'wink_right',label:'右眼 Wink'},{id:'smile',label:'微笑'},{id:'laugh',label:'大笑'},
  {id:'frown',label:'皱眉'},{id:'brow_raise',label:'挑眉'},{id:'surprise',label:'惊讶'},
  {id:'smirk',label:'坏笑'},{id:'skeptical',label:'怀疑'},{id:'pout',label:'噘嘴'},{id:'sad',label:'难过'},
  {id:'shy',label:'害羞'},{id:'proud',label:'得意'},{id:'think',label:'思考'},{id:'yawn',label:'打哈欠'},
  {id:'cross_eyes',label:'斗鸡眼'},{id:'sniff',label:'轻嗅'},{id:'listen',label:'倾听'},
  {id:'nod',label:'点头'},{id:'shake',label:'摇头'},{id:'tilt_left',label:'左歪头'},{id:'tilt_right',label:'右歪头'},
  {id:'look_left',label:'看左边'},{id:'look_center',label:'看正前方'},{id:'look_right',label:'看右边'},
  {id:'look_up',label:'往上看'},{id:'look_down',label:'往下看'},
];
export const COMMAND_LABELS:Record<string,string>=Object.fromEntries(FACE_COMMANDS.map(item=>[item.id,item.label]));

/** Robot action scripts (config/action_scripts.json) -> preview clips. Left/right are her own. */
export const ACTION_CLIPS:Record<string,string>={
  agree_micro_nod:'nod',listen_tilt:'listen',listen_turn:'listen',confused_tilt:'skeptical',confused_up:'think',
  shy_retract:'shy',embarrass_left:'look_left',embarrass_right:'look_right',sniff_forward:'sniff',
  sigh_droop:'sad',yawn_stretch:'yawn',look_left:'look_left',look_right:'look_right',look_up:'look_up',
  micro_pitch:'proud',micro_tilt:'tilt_right',micro_tilt_left:'tilt_left',micro_turn:'glance_right',
  micro_turn_left:'glance_left',eye_glance_left:'glance_left',eye_glance_right:'glance_right',
  eye_glance_up:'glance_up',eye_glance_down:'glance_down',eye_drift:'glance_up',glance_co_left:'look_left',
  glance_co_right:'look_right',shake_head:'shake',tilt_head_left:'tilt_left',cross_eyes:'cross_eyes',
  think_tilt:'think',think_curious:'think',fast_double_blink:'double_blink',wink_left:'wink_left',
  wink_right:'wink_right',surprise:'surprise',smirk:'smirk',proud:'proud',skeptical:'skeptical',shy:'shy',
};

const BLINK_CHANNELS=new Set([ARKIT_INDEX.eyeBlinkLeft,ARKIT_INDEX.eyeBlinkRight]);
const BROW_RAISE=[ARKIT_INDEX.browInnerUp,ARKIT_INDEX.browOuterUpLeft,ARKIT_INDEX.browOuterUpRight];
const BROW_RAISE_SET=new Set(BROW_RAISE);
const ASYMMETRIC_PAIRS=['cheekSquint','eyeSquint','browOuterUp','browDown','noseSneer']
  .map(name=>[ARKIT_INDEX[`${name}Left` as ArkitName],ARKIT_INDEX[`${name}Right` as ArkitName]] as const);
/** 按剩余空间叠加：已经很高时再加只补一点，不会顶到头。 */
const screen=(current:number,add:number)=>{const c=Math.min(1,Math.max(0,current));return c+Math.max(0,add)*(1-c);};
// 共情的笑和句尾余韵、语义情绪的笑取较大的一个，不叠成大笑。
const SOCIAL_MAX=/^(mouthSmile|cheekSquint|eyeSquint|mouthDimple)/;
// 独处时的小动作只留生理性的（呼气、抿唇、舒眉）：对着空气浅笑、挑眉是给人看的社交信号，没人时做反而怪。
const IDLE_HABIT_CLIPS=['idle_exhale','idle_lip_press','idle_gentle_relax'] as const;
const FRAMES_BLINK_S=6;  // speech frames that blinked within this long blink by themselves
const PHRASE_BREAK_S=0.6;  // 嘴闭上后还要这么久才开口：句间换气，垂眸、放松眼皮、头低一点
const PHRASE_BLINK_S=0.3;  // 短一些的停顿只在停顿处眨一下眼
const RESUME_LEAD_S=0.2;   // 下一句开口前这么久先抬眼看人
const LID_RELAX=0.1;       // 写实克制时上眼皮平时微微放松，不瞪眼
const NEGATIVE_MOOD=/sad|angry|scornful|empath|sigh|哀|怒/;
const POSITIVE_MOOD=/happy|joy|excit|playful|mischiev|amaz|laugh|喜|乐/;
const GAZE_BLINK_COOLDOWN_S=0.9;
const EYE_PER_RAD=1.25;    // 头转 1 弧度，眼睛反向转这么多（eyeLook 权重）
const VOR_GAIN=0.9;        // 前庭眼反射：点头、晃头时眼睛反向补偿，视线停在原处
// 点头的最低点、挑眉的最高处落在重读音节上：点头经头颈弹簧约 0.42 s 后到最低点，挑眉 0.12 s 后到最高处。
const BEAT_LEAD_S:Record<'speech_nod'|'brow_flash',number>={speech_nod:0.42,brow_flash:0.12};
const ACT_RELEASE_S=0.35;     // 动作库的表情被打断时，眉眼这么久收回
const ACT_MOUTH_RELEASE_S=0.15;
const ARTICULATION=/^(jaw|mouth(?!Smile|Frown|Dimple))/;
const INHALE_LEAD_S=0.42;  // 句间停顿后，下一句开口前这么久吸气
const INHALE_MIN_PAUSE_S=0.55;
const MAX_ACTIVE=6;
const SHOWCASE=['smile','surprise','skeptical','frown','sad','shy','laugh'] as const;
const SHOWCASE_STEP=2.25;
const GAIN_POSE=held(1.7,{...both('mouthSmile',0.48),...both('cheekSquint',0.4),
  ...both('browOuterUp',0.38),browInnerUp:0.24},{roll:0.105},0.12,0.3);
const PERF_KEEP_GAIN=new Set(
  (['eyeBlinkLeft','eyeBlinkRight','eyeLookDownLeft','eyeLookDownRight','eyeLookInLeft','eyeLookInRight',
    'eyeLookOutLeft','eyeLookOutRight','eyeLookUpLeft','eyeLookUpRight','jawForward','jawLeft','jawOpen',
    'jawRight','mouthClose','mouthFunnel','mouthLeft','mouthLowerDownLeft','mouthLowerDownRight',
    'mouthPressLeft','mouthPressRight','mouthPucker','mouthRight','mouthRollLower','mouthRollUpper',
    'mouthShrugLower','mouthShrugUpper','mouthStretchLeft','mouthStretchRight','mouthUpperUpLeft',
    'mouthUpperUpRight','tongueOut'] as const).map(name=>ARKIT_INDEX[name]),
);
type Preview={kind:'gain'|'showcase'|'motion'|'performance';start:number;label:string;motion?:HeadMotion;
  performance?:FacePerformanceClip};

/** Mixes speech frames, commanded/cloud actions and smooth idle neck patrol. Times are in seconds. */
export class ExpressionLayer{
  private preview:Preview|null=null;
  private perfScratch=new Float32Array(ARKIT_COUNT);
  get previewLabel(){return this.preview?.label??null;}
  get previewKind(){return this.preview?.kind??null;}
  stopPreview(){if(this.preview)this.transitionPending=true;this.preview=null;}
  showExpressions(now:number){this.transitionPending=true;this.preview={kind:'showcase',start:now,label:'表情演示'};}
  showMotion(now:number,label:string,motion:HeadMotion){this.transitionPending=true;this.preview={kind:'motion',start:now,label,motion};}
  showPerformance(now:number,clip:FacePerformanceClip){
    this.transitionPending=true;
    this.preview={kind:'performance',start:now,label:clip.label,performance:clip};
  }
  previewGain(now:number){
    if(this.preview?.kind==='gain'){
      this.preview.start=Math.max(this.preview.start,now-0.25);
    }else if(!this.preview&&(this.mode==='idle'||this.mode==='patrol')){
      this.preview={kind:'gain',start:now,label:'强度预览'};
    }
  }

  private previewPose(now:number):Pose|null{
    const demo=this.preview;
    if(!demo)return null;
    const t=now-demo.start;
    if(demo.performance&&t<demo.performance.duration)return {weights:{},head:demo.performance.sample(t,this.perfScratch)};
    if(demo.motion&&t<demo.motion.duration)return {weights:{},head:demo.motion.sample(t)};
    if(demo.kind==='gain'&&t<GAIN_POSE.duration)return GAIN_POSE.pose(t);
    if(demo.kind==='showcase'){
      const name=SHOWCASE[Math.floor(t/SHOWCASE_STEP)];
      if(name){
        demo.label=COMMAND_LABELS[name];
        const at=t%SHOWCASE_STEP;
        return at<CLIPS[name].duration?CLIPS[name].pose(at):{weights:{}};
      }
    }
    this.stopPreview();
    return null;
  }
  // `id` 是判断层给这次演出的编号；`stretch` 是保持段被拉长了多少秒。
  private active:{name:string;clip:Clip;start:number;gain:number;source:TriggerSource;
    owner?:ControlMode;releaseAt?:number;id?:number;stretch:number}[]=[];
  private playing=new Map<number,{end:number;replaced:boolean}>();
  private endedActs:{id:number;end:string}[]=[];
  private turns:TurnActs;
  private sleep:SleepActs;
  private voiced=false;
  private lifted=false;
  private concluded=true;
  private warmth=0;
  private asked=false;
  private nextBlink:number;
  private lastBlinkAt=-Infinity;
  private nextGaze:number;
  private gaze={x:0,y:0,tx:0,ty:0};
  private prevGazeTarget={tx:0,ty:0};
  private prevYawGoal=0;
  private microGaze={x:0,y:0,nextAt:0};
  private random:()=>number;
  private last:number;
  private quiet=0;
  private lastBeat=-Infinity;
  private framesBlinkAt=-Infinity;
  private jaw=0;
  private rising=false;
  private idlePatrol=false;
  private patrolGoal={pitch:0,yaw:0,roll:0};
  private patrolFrom={pitch:0,yaw:0,roll:0};
  private attentiveBrow=0;
  private attentiveLid=0;
  private attention=new FaceAttention();
  private breath=0;
  get breathLift(){return this.breath;}
  private seen={yaw:0,pitch:0};           // 眼睛此刻认准的方向
  private aim={yaw:0,pitch:0,vYaw:0,vPitch:0};  // 目标上一帧在哪、正以多快在移动
  private returningUntil=0;
  private relaxedLid=0;
  private patrolStart=0;
  private nextPatrol=0;
  private poolMotion:{id:string;label:string;pool:MotionPoolKey;start:number;motion:HeadMotion;
    weight:number;releaseAt?:number}|null=null;
  private lastPoolPick:Partial<Record<MotionPoolKey,string>>={};
  private lastWakeStartedAt=-Infinity;
  private nextIdleMotionAt=0;
  private nextIdleHabitAt=0;
  private lastIdleHabit:string|null=null;
  private inertializer=new FaceInertializer();
  private transitionPending=false;
  private lastSig='';
  private headSpring={
    pitch:{pos:0,vel:0},
    yaw:{pos:0,vel:0},
    roll:{pos:0,vel:0},
  };
  private lastMode:ControlMode='idle';
  private style:Demeanor;
  private closedFor=0;
  private inBreak=false;
  private breakAmt=0;
  private breakSide=0;
  private pauseBlinkDone=false;
  private lastSpokeAt=-Infinity;
  private speechMood:string|null=null;
  private emphasisSide=1;
  // 不由视线决定的头动（呼吸摆动、点头、歪头、回应），眼睛按它反向补偿
  private vor={pitch:{pos:0,vel:0},yaw:{pos:0,vel:0}};
  private verge=0.012;
  private inhaled=false;
  private lastAccentAt=-Infinity;
  private lastNodAt=-Infinity;
  private lastFocus:Attention='rest';
  private focusAt=-Infinity;
  private lastAccentBeat=-Infinity;
  private pendingBeat:{at:number;clip:'speech_nod'|'brow_flash';gain:number}|null=null;

  constructor(now=0,random=Math.random,options?:{idlePatrol?:boolean;demeanor?:Demeanor}){
    this.random=random;this.last=now;
    this.style=options?.demeanor??'lively';
    this.nextBlink=now+1.8+random()*2.2;
    this.nextGaze=now+1.4+random()*2.0;
    this.microGaze.nextAt=now+0.6+random()*0.8;
    this.idlePatrol=Boolean(options?.idlePatrol);
    this.nextPatrol=now+1.2+random()*1.8;
    this.nextIdleMotionAt=now+4.5+random()*4.0;
    this.nextIdleHabitAt=now+5.2+random()*3.8;
    this.turns=new TurnActs(random);
    this.sleep=new SleepActs(random);
  }

  get activePoolLabel(){
    const m=this.poolMotion;
    return m&&m.releaseAt===undefined?`${m.label} (${m.id})`:null;
  }

  get activePoolId(){
    const m=this.poolMotion;
    return m&&m.releaseAt===undefined?m.id:null;
  }

  private startPoolMotion(pool:MotionPoolKey,now:number,weight=0.92){
    const picked=pickPoolMotion(pool,this.random,this.lastPoolPick[pool]);
    if(!picked)return null;
    this.lastPoolPick[pool]=picked.id;
    this.poolMotion={id:picked.id,label:picked.label,pool,start:now,motion:picked.motion,weight};
    return picked;
  }

  has(name:string){return name in CLIPS;}

  setIdlePatrol(enabled:boolean,now?:number){
    const next=Boolean(enabled);
    if(next===this.idlePatrol)return;
    this.idlePatrol=next;
    if(next){
      const t=now??this.last;
      this.nextPatrol=t+0.4;
    }else{
      this.patrolGoal={pitch:0,yaw:0,roll:0};
    }
  }

  get idlePatrolEnabled(){return this.idlePatrol;}

  get demeanor():Demeanor{return this.style;}

  setDemeanor(style:Demeanor){
    if(style===this.style)return;
    this.style=style;this.inBreak=false;this.transitionPending=true;
  }

  get mode():ControlMode{return this.lastMode;}

  trigger(name:string,now:number,gain=1,source:TriggerSource='manual',owner?:ControlMode){
    const clip=CLIPS[name];
    if(!clip)return false;
    return this.pushClip(name,clip,now,gain,source,owner);
  }

  /** 手动试演动作库 12 组活人感表情（轻/中/强），平滑惯性衔接当前表情。 */
  triggerRepertoire(group:GroupId,level:Level,now:number,variant?:number){
    const count=variantCount(group);
    const chosen=variant===undefined?Math.floor(this.random()*count):((variant%count)+count)%count;
    const act=perform(group,level,chosen,this.random,1);
    this.stopPreview();
    return this.pushClip('act_'+group,{duration:act.duration,pose:act.pose,act},now,1,'manual');
  }

  private pushClip(name:string,clip:Clip,now:number,gain:number,source:TriggerSource,owner?:ControlMode){
    if(source==='auto'&&this.active.some(item=>item.name===name&&item.source!=='auto'&&now-item.start<item.clip.duration))return false;
    // 连续方向指令只保留最后一个，避免同时向左右转；并标记结构切换由惯性层平滑衔接。
    const before=this.active.length;
    this.active=this.active.filter(item=>item.name!==name&&
      !(name.startsWith('look_')&&item.name.startsWith('look_'))).slice(-(MAX_ACTIVE-1));
    if(this.active.length!==before||source!=='auto')this.transitionPending=true;
    this.active.push({name,clip,start:now,gain,source,owner,stretch:0});
    if(name.includes('blink'))this.lastBlinkAt=now;
    return true;
  }

  /** 演一条动作库里的表情。上一条从当前的脸直接过渡过来，不先回中性。 */
  private play(next:Performance,now:number){
    for(const item of this.active)if(item.id!==undefined){
      item.releaseAt??=now;
      const row=this.playing.get(item.id);
      if(row)row.replaced=true;
    }
    const act=perform(next.group,next.level,next.variant,this.random,next.gain);
    this.pushClip('act_'+next.group,{duration:act.duration,pose:act.pose,act},now,1,'auto');
    this.active.at(-1)!.id=next.id;
    this.playing.set(next.id,{end:now+act.duration,replaced:false});
  }

  private nod(now:number,options?:{count?:number;depth?:number}){
    const act=nodAct(this.random,options);
    return this.pushClip('listen_nod',{duration:act.duration,pose:act.pose,act},now,1,'auto');
  }

  /** 面板试看：当作她刚问完一句。 */
  askBack(){this.asked=true;}

  /** 取走刚结束的演出：演完、换成别的，还是中途收掉。 */
  takeEnded(){return this.endedActs.splice(0);}

  private triggerAutoBlink(kind:AutoBlinkKind,now:number,mood?:AliveDirective['idleMood']|null,attention?:Attention){
    const built=makeAutoBlinkClip(kind,this.random);
    const ok=this.pushClip(built.name,built.clip,now,1,'auto');
    if(ok)this.nextBlink=now+sampleBlinkInterval(this.random,mood,attention);
    return ok;
  }

  clear(){this.active=[];this.poolMotion=null;this.stopPreview();this.transitionPending=true;}

  /** `speaking`: speech frames are driving the face; `gain` makes her own beats as exaggerated as the
   * speech. Optional `directive` connects the reachy_alive perception & idle arbiter cleanly. */
  apply(base:Float32Array,now:number,speaking:boolean,out:Float32Array,gain=1,
    directive?:ExternalAliveDirective,speech?:SpeechCue,social?:SocialCue|null):HeadPose{
    // 切换标签页或重载模型后，时间轴按实时时间取帧，头眼只推进一小步。
    const rawDt=Math.max(0,now-this.last);
    const dt=Math.min(directive?0.08:Infinity,rawDt);
    const focus=directive?.attention??'rest';
    if(focus!==this.lastFocus){this.lastFocus=focus;this.focusAt=now;}
    const age=now-this.focusAt;
    const motion=directive?.reducedMotion?0.3:1;
    const waking=envelope(directive?.wakeAge??Infinity,0.12,0.21,0.63);
    const expression=Math.min(2.2,Math.max(0.5,gain));
    // 低头合眼、睁眼抬头：直接叠在最后的姿态上，不经过跟人的弹簧，快慢才准。
    const nap=this.sleep.step(now,dt,directive?.vigil??null,!!directive?.reducedMotion);
    const restrained=this.style==='restrained',natural=this.style==='natural';
    const posture=Math.min(1.55,Math.pow(expression,0.7))*(restrained?0.72:natural?0.91:1);
    const opening=base[ARKIT_INDEX.jawOpen]-base[ARKIT_INDEX.mouthClose];
    out.set(base);
    // 写实克制：说话时 A2F 的抬眉收两成，眉毛不再每句都忙。
    if(restrained&&speaking)for(const index of BROW_RAISE)out[index]*=0.8;

    if(speaking)this.beats(opening,now,dt,restrained||natural,speech?.accents);
    else{this.quiet=0;this.jaw=0;this.rising=false;this.pendingBeat=null;}
    if(speaking&&Math.max(base[ARKIT_INDEX.eyeBlinkLeft],base[ARKIT_INDEX.eyeBlinkRight])>0.5)this.framesBlinkAt=now;
    const perfDemo=this.preview?.kind==='performance'&&this.preview.performance!==undefined&&
      now-this.preview.start<this.preview.performance.duration&&!speaking;
    // 闭着眼享受时不用再眨；惊讶睁大眼的最高点也不眨，否则看着像打瞌睡。
    const lidsBusy=this.active.some(item=>item.clip.act&&item.releaseAt===undefined&&
      (item.clip.act.ownsLids||now-item.start<item.clip.act.openUntil));
    const canAutoBlink=!waking&&!perfDemo&&!lidsBusy&&!nap.lidsBusy&&(!speaking||now-this.framesBlinkAt>FRAMES_BLINK_S);
    this.closedFor=speaking&&opening<0.06?this.closedFor+dt:0;
    // 写实克制：说话时的自然眨眼等到嘴闭上或停顿再眨（最多晚 1.2 秒），不在张嘴发音时眨。
    const midSyllable=restrained&&speaking&&opening>0.12&&now-this.nextBlink<1.2;
    if(now>=this.nextBlink&&canAutoBlink&&!midSyllable){
      const roll=this.random();
      const moodHint=directive?.idleMood;
      const kind:AutoBlinkKind=roll<0.14?'double':moodHint==='sleepy'||moodHint==='dreamy'?'sleepy':roll<0.30?'soft':'full';
      this.triggerAutoBlink(kind,now,moodHint,focus);
    }
    const blinking=()=>this.active.some(item=>item.name.includes('blink')||item.name.startsWith('wink_'));
    // 句间停顿后开口前吸一口气（前瞻知道下一句什么时候开口）。
    const yielding=speech?.interrupted||focus==='listen';
    if(yielding){
      // 打断时清掉上一句话准备的动作，交给惯性层收尾，手动命令和用户的回应不受影响。
      this.active=this.active.filter(item=>item.source!=='auto'||
        !/^(inhale|afterglow_|speak_lift|emphasis_tilt_|speech_nod|beat_nod|brow_flash)/.test(item.name));
      this.pendingBeat=null;
    }
    // 她的声音还有多久能听见：还没开播、开头的静音、句间停顿都算。
    const voiceIn=speech?.until==='voice'&&!speech.interrupted?speech.silentAhead:null;
    const voice=speaking&&opening>0.1;
    if(yielding||voice||!speaking&&voiceIn===null)this.inhaled=false;
    else if(!this.inhaled&&voiceIn!==null&&voiceIn<=INHALE_LEAD_S&&voiceIn>0.08&&
      (!this.voiced||this.closedFor+voiceIn>=INHALE_MIN_PAUSE_S)){
      this.inhaled=true;
      this.trigger('inhale',now,restrained?1:0.85,'auto');
    }
    if((natural||restrained)&&speaking&&speech&&!yielding){
      // 句间停顿：前瞻知道还要停多久。长的垂眸换气（多半带一次慢深眨眼），短的只在停顿处眨一下；
      // 下一句开口前 0.2 秒抬眼看人。前瞻不明（帧没到）时不猜。
      if(this.closedFor===0)this.pauseBlinkDone=false;
      const knownPause=speech.until==='voice'||speech.until==='horizon';
      if(!this.inBreak&&this.closedFor>=0.1&&knownPause){
        if(speech.silentAhead>=PHRASE_BREAK_S){
          this.inBreak=true;this.pauseBlinkDone=true;
          this.breakSide=this.random()<0.4?(this.random()<0.5?-1:1):0;
          if(canAutoBlink&&!blinking()&&this.random()<0.65)this.triggerAutoBlink('deep',now,directive?.idleMood,focus);
        }else if(!this.pauseBlinkDone&&speech.silentAhead>=PHRASE_BLINK_S){
          this.pauseBlinkDone=true;
          if(canAutoBlink&&!blinking()&&now-this.lastBlinkAt>1&&this.random()<0.55){
            this.triggerAutoBlink('soft',now,directive?.idleMood,focus);
          }
        }
      }
      if(this.inBreak&&!knownPause)this.inBreak=false;
      if(this.inBreak&&(opening>0.1||speech.until==='voice'&&speech.silentAhead<=RESUME_LEAD_S)){
        this.inBreak=false;
        this.trigger('speak_lift',now,1,'auto');
      }
      // 换了一种情绪说下一句时，先慢慢眨一下眼。
      const tone=speech.mood??null;
      if(tone&&this.speechMood&&tone!==this.speechMood&&canAutoBlink&&!blinking()){
        this.triggerAutoBlink('deep',now,directive?.idleMood,focus);
      }
      if(tone)this.speechMood=tone;
    }else this.inBreak=false;
    this.breakAmt+=((this.inBreak?1:0)-this.breakAmt)*(1-Math.exp(-dt/(this.inBreak?0.18:0.1)));
    // 第一个字出口前抬眼看人。
    const starting=!this.voiced&&!this.lifted&&!yielding&&(voice||voiceIn!==null&&voiceIn<=RESUME_LEAD_S);
    if(starting){
      this.lifted=true;
      if(restrained||natural)this.trigger('speak_lift',now,0.8,'auto');
    }
    if(voice){this.voiced=true;this.concluded=false;}
    // 前瞻确认后面没有声音了，就在最后一个字落下时收尾，不等音频尾巴播完；被打断不算说完。
    let ending:'question'|'statement'|null=null;
    if(this.voiced&&!this.concluded&&!yielding&&speech?.until==='end'&&!speech.interrupted&&
      (!speaking||this.closedFor>=0.05)){
      this.concluded=true;
      ending=speech.asking?'question':'statement';
      if(ending==='statement'&&(restrained||natural)){
        // 语气难过、生气时只是轻轻抿嘴放松。不是每次都一模一样地笑：有时只放松，偶尔什么也不做；幅度也有深有浅。
        const tone=this.speechMood??speech.mood??'';
        const pick=this.random();
        if(NEGATIVE_MOOD.test(tone))this.trigger('afterglow_soft',now,1,'auto');
        else if(pick<0.65||natural&&POSITIVE_MOOD.test(tone))this.trigger('afterglow_smile',now,(natural?0.95:0.75)+0.4*this.random(),'auto');
        else if(pick<0.85)this.trigger('afterglow_soft',now,0.8,'auto');
      }
    }
    if(this.asked){this.asked=false;ending='question';}
    if(!speaking&&voiceIn===null&&(yielding||now-this.lastSpokeAt>0.6)){this.voiced=this.lifted=false;this.concluded=true;}
    if(speaking)this.lastSpokeAt=now;
    else this.speechMood=null;
    // 倾听点头和对话动作（如服务端的停顿点头）各自触发，相隔不到半秒会变成连点两下：已经在点头就不再叠。
    const nodBusy=/nod/.test(directive?.triggerClip??'')&&
      this.active.some(item=>/nod/.test(item.name)&&now-item.start<item.clip.duration+0.5);
    if(directive?.triggerClip&&!speaking&&!nodBusy){
      if(directive.triggerClip==='listen_nod')this.nod(now);
      else this.trigger(directive.triggerClip,now,1,'auto',directive.layer);
    }
    const cue=directive?.cue??null;
    if(cue?.play)this.play(cue.play,now);
    for(const item of this.active){
      const act=item.clip.act;
      if(!act)continue;
      // 她开口、或者对方开始说话时，不能还闭着眼享受。
      if(act.ownsLids&&(speaking||focus==='listen'||focus==='wake'))item.releaseAt??=now;
      const at=now-item.start-item.stretch;
      if(cue?.sustain&&item.id!==undefined&&at>=act.hold[0]&&at<=act.hold[1])item.stretch+=dt;
    }
    this.active=this.active.filter(item=>now-item.start-item.stretch<=item.clip.duration&&
      now-(item.releaseAt??Infinity)<(item.clip.act?ACT_RELEASE_S:0.2));
    for(const [id,row] of this.playing)if(!this.active.some(item=>item.id===id)){
      this.playing.delete(id);
      this.endedActs.push({id,end:row.replaced?'换成别的':now>=row.end-0.1?'演完':'中途收掉'});
    }
    const hasManual=this.active.some(item=>item.source==='manual');
    const hasCloud=this.active.some(item=>item.source==='cloud');
    // 演示仅供本机选动作，唤醒、对话、传感器和显式指令立即接管，无延后重播。
    if(hasManual||hasCloud||speaking||focus!=='rest'||directive?.layer==='reflex'||directive?.response||cue?.play||
      directive?.idleMood==='curious')this.stopPreview();
    const previewPose=this.previewPose(now);
    const centered=this.active.some(item=>item.name==='look_center');
    const directedTarget=centered?{yaw:0,pitch:0,roll:0}:directive?.gazeTarget;
    const directedLayer=directedTarget&&(directive?.layer==='reflex'||directive?.layer==='social_gaze')
      ?directive.layer:null;
    const patrolling=!previewPose&&!directedTarget&&this.idlePatrol&&!speaking&&!hasManual&&!hasCloud&&!nap.still;
    const previousMode=this.lastMode;
    this.lastMode=hasManual?'manual':hasCloud?'cloud':speaking?'speaking':directedLayer??(patrolling?'patrol':'idle');

    // 待机面部微循环池（轻呼气、轻抿唇、舒眉），每 12–24 s 一次，仅在安静待机/巡视时触发，绝不干扰对话与感知。
    const calmIdle=(this.lastMode==='patrol'||this.lastMode==='idle')&&!speaking&&!hasManual&&!hasCloud&&!previewPose&&
      !directedTarget&&!directive?.reducedMotion&&!nap.still;
    if(calmIdle&&now>=this.nextIdleHabitAt&&!this.active.some(item=>item.name.startsWith('idle_'))){
      const choices=IDLE_HABIT_CLIPS.filter(id=>id!==this.lastIdleHabit);
      const picked=choices[Math.min(choices.length-1,Math.floor(this.random()*choices.length))]??IDLE_HABIT_CLIPS[0];
      this.lastIdleHabit=picked;
      this.trigger(picked,now,0.85+this.random()*0.25,'auto',this.lastMode);
      this.nextIdleHabitAt=now+12+this.random()*12;
    }else if(!calmIdle&&now>=this.nextIdleHabitAt){
      this.nextIdleHabitAt=now+4.0+this.random()*3.5;
    }

    // 唤醒先抬眉睁眼，倾听时放松，思考时只短暂移开视线。独立于说话口型。
    const attentive=!speaking&&!hasManual&&!hasCloud&&directedLayer!==null;
    // 空档和收尾：想的时候移开目光，声音快到了看回来；问完抬着眉等对方接话。
    const turn=this.turns.step(now,dt,{attention:focus,age,closingIn:directive?.closingIn??null,voiceIn,ending,
      busy:speaking&&!this.concluded||hasManual||hasCloud||!!previewPose});
    if(turn.caught&&now-this.lastNodAt>1.4)this.nod(now,{count:1,depth:0.045});
    if(this.active.some(item=>item.name.includes('nod')))this.lastNodAt=now;
    const mood=previewPose?null:directive?.idleMood;
    const interest=mood==='curious'?0.47:attentive?(focus==='listen'?0.23:focus==='wake'?0.19:
      focus==='followup'?0.12*Math.exp(-age/4):mood==='company'?0.06:0):0;
    const alpha=1-Math.exp(-dt/(attentive?0.07:0.13));
    // 第一拍：事情刚发生，眉眼先有反应，选好的表情随后接上。
    const orient=hasManual||hasCloud||previewPose?0:cue?.orient??0;
    this.attentiveBrow+=(interest+(attentive?waking*0.60:0)+orient*0.5-this.attentiveBrow)*alpha;
    this.attentiveLid+=((attentive?waking*0.58+interest*0.62:0)+orient*0.55-this.attentiveLid)*alpha;
    const brow=motion*expression*this.attentiveBrow;
    out[ARKIT_INDEX.browInnerUp]+=brow;
    out[ARKIT_INDEX.browOuterUpLeft]+=brow*0.76;
    out[ARKIT_INDEX.browOuterUpRight]+=brow*0.63;
    out[ARKIT_INDEX.eyeWideLeft]+=this.attentiveLid*motion*expression;
    out[ARKIT_INDEX.eyeWideRight]+=this.attentiveLid*motion*expression;
    const droop=mood==='sleepy'?0.56:mood==='dreamy'?0.23:0;
    this.relaxedLid+=(droop-this.relaxedLid)*(1-Math.exp(-dt/(droop?0.45:0.1)));
    const passing=directive?.response;
    const glimpse=passing?.kind==='passer'?motion*envelope(passing.age,0.12,0.23,0.54):0;
    // 对方举起东西：先看手里（脸的下方），一秒多后看回对方的脸。
    const shown=passing?.kind==='object'?envelope(passing.age,0.16,0.9,0.3):0;
    const frown=Math.max(social?.weights.mouthFrownLeft??0,social?.weights.mouthFrownRight??0);
    for(const side of ['Left','Right'] as const){
      out[ARKIT_INDEX[`eyeSquint${side}`]]+=this.relaxedLid*motion*expression;
      if(attentive&&waking)out[ARKIT_INDEX[`mouthSmile${side}`]]+=waking*expression*motion*0.31;
    }
    for(const [name,value] of Object.entries(turn.weights)){
      const index=ARKIT_INDEX[name as ArkitName],add=(value??0)*motion*expression;
      out[index]=SOCIAL_MAX.test(name)?Math.max(out[index],add):BROW_RAISE_SET.has(index)?screen(out[index],add):out[index]+add;
    }
    // 余温：刚才的高兴或不快在脸上留一点，慢慢退，不立刻变回面无表情。没人在时只留一丝。
    this.warmth+=((speaking||hasManual||hasCloud||previewPose?0:cue?.warmth??0)-this.warmth)*(1-Math.exp(-dt/0.9));
    if(Math.abs(this.warmth)>0.02){
      const k=Math.abs(this.warmth)*motion*expression*(directive?.facing||focus!=='rest'?1:0.4);
      for(const side of ['Left','Right'] as const){
        const raise=(name:ArkitName,value:number)=>{out[ARKIT_INDEX[name]]=Math.max(out[ARKIT_INDEX[name]],value*k);};
        if(this.warmth>0){raise(`mouthSmile${side}`,0.13);raise(`cheekSquint${side}`,0.09);raise(`mouthDimple${side}`,0.04);}
        else{raise(`browDown${side}`,0.09);raise(`mouthPress${side}`,0.09);raise(`mouthFrown${side}`,0.06);}
      }
    }

    // 动作请求的视线（害羞往旁边躲、叹气往下看）优先，其次是想事情时移开的目光。
    let request=turn.look;
    if(shown>0.3)request={x:0.07,y:-0.44};
    for(const item of this.active){
      const look=item.releaseAt===undefined?item.clip.act?.pose(now-item.start-item.stretch).look:null;
      if(look)request=look;
    }
    let basePitch=0,baseYaw=0,baseRoll=0;
    if(!directedTarget&&this.attention.tracking){
      this.attention.reset();
      this.gaze.tx=this.gaze.ty=0;
    }
    if(directedTarget){
      // 人脸检测框每次会抖一两个像素（约 ±1°）：对方没动时眼睛不跟着抖，慢慢修正。对方在走动就跟紧（平滑追随），
      // 不然是一格一格地追，还慢半拍。一下变了超过约 3° 才跳过去（眼跳）。
      const {yaw,pitch}=directedTarget,aim=this.aim;
      const stepYaw=yaw-aim.yaw,stepPitch=pitch-aim.pitch;
      const moving=this.attention.tracking&&dt>0&&Math.hypot(stepYaw,stepPitch)<=0.05?1/dt:0;
      const settle=1-Math.exp(-dt/0.15);
      aim.vYaw+=(stepYaw*moving-aim.vYaw)*settle;aim.vPitch+=(stepPitch*moving-aim.vPitch)*settle;
      aim.yaw=yaw;aim.pitch=pitch;
      const driftYaw=yaw-this.seen.yaw,driftPitch=pitch-this.seen.pitch;
      if(!this.attention.tracking||Math.hypot(driftYaw,driftPitch)>0.05){this.seen.yaw=yaw;this.seen.pitch=pitch;}
      else{
        const follow=1-Math.exp(-dt/0.6*(1+Math.hypot(aim.vYaw,aim.vPitch)/0.02));
        this.seen.yaw+=driftYaw*follow;this.seen.pitch+=driftPitch*follow;
      }
      baseYaw=this.seen.yaw;
      // 从睡梦里叫醒时，头本来就在往上抬，少抬一点，免得冲过头。
      basePitch=this.seen.pitch-(attentive?waking*(directive?.vigil?.woke?0.06:0.16)*posture:0);
      baseRoll=directedTarget.roll*posture;
      basePitch+=0.09*shown;
      // 从睡梦里叫醒时，抬头本身就是动作，不再叠一条。
      if(attentive&&(directive?.wakeAge??Infinity)<0.25&&!directive?.vigil?.woke){
        const wakeStarted=now-(directive?.wakeAge??0);
        if(Math.abs(wakeStarted-this.lastWakeStartedAt)>0.35){
          this.lastWakeStartedAt=wakeStarted;
          this.startPoolMotion('wake',now,0.7);
        }
      }
      // 眨眼等指令保留现场视线，明确转头指令则独占对应轴。
      if(hasManual||hasCloud){
        if(this.active.some(i=>i.name==='look_left'||i.name==='look_right'||i.name==='shake'))baseYaw=0;
        if(this.active.some(i=>i.name==='look_up'||i.name==='look_down'))basePitch=0;
      }
      const watching=(directedLayer!==null||speaking)&&!hasManual&&!hasCloud&&!centered;
      const coordinated=natural&&!centered;
      const look=this.attention.step(now,this.random,{
        yaw:baseYaw,pitch:basePitch,headYaw:this.headSpring.yaw.pos/motion,headPitch:this.headSpring.pitch.pos/motion,
        focus:speaking?'answer':focus,watching,coordinated,
        company:watching&&!speaking&&focus==='rest'&&mood==='company',
        // 这些阶段已经有明确的视线目标，暂停脸内换焦，避免垂眸或思考时又跳一次。
        responding:!!passing||waking>0||!!request||turn.state==='gap'||this.inBreak||this.breakAmt>0.1||
          (social?.weights.mouthSmileLeft??0)>0.05||frown>0.05,
      });
      // 朝向由头颈和双眼一起完成。眼睛只补头颈当前还欠的角度，不把同一目标加两次。
      const residualYaw=look.yaw-this.headSpring.yaw.pos/motion;
      const residualPitch=look.pitch-this.headSpring.pitch.pos/motion;
      const x=coordinated?residualYaw*1.9:residualYaw*1.25+look.yaw*0.16;
      const y=coordinated?-residualPitch*1.9:-residualPitch*1.25-look.pitch*0.14;
      // 躲开、往下看、想事情时允许转得更偏一点，不然低头和眼睛补偿一抵，看着还在盯人。
      const reach=request?[0.62,0.52]:[0.42,0.28];
      this.gaze.tx=Math.max(-reach[0],Math.min(reach[0],x+(request?.x??look.scan.x)*motion));
      this.gaze.ty=Math.max(-reach[1],Math.min(reach[1],y+(request?.y??look.scan.y)*motion));
      this.nextGaze=now+1.4;
      baseYaw=look.neckYaw;
      basePitch=look.neckPitch;
    }else if(patrolling){
      if(previousMode!=='patrol'&&previousMode!=='idle'&&directive){
        // 放松后不跳回上一次巡视目标；先慢慢回中，再发起下一次巡视。
        this.patrolGoal={pitch:0,yaw:0,roll:0};
        this.patrolStart=now-1;
        this.returningUntil=now+1.4;
        this.nextPatrol=now+1.6+this.random()*2.2;
      }
      if(directive&&!this.preview&&!this.poolMotion&&now>=this.nextIdleMotionAt&&now>=this.returningUntil){
        const idlePool=mood==='dreamy'||mood==='sleepy'?'idle_calm':'idle_curious';
        const picked=this.startPoolMotion(idlePool,now,mood==='sleepy'?0.62:0.82);
        this.nextIdleMotionAt=now+(picked?.duration??2.5)+4.5+this.random()*5.0;
      }
      if(now>=this.nextPatrol){
        this.patrolFrom=this.patrolGoal;
        const center=Math.abs(this.patrolFrom.yaw)>0.05||this.random()<0.3;
        const span=this.random()>0.85?0.34:0.23;
        this.patrolGoal=center
          ?{yaw:(this.random()*2-1)*0.05,pitch:(this.random()*2-1)*0.03,roll:(this.random()*2-1)*0.03}
          :{yaw:(this.random()<0.5?-1:1)*span*(0.64+0.36*this.random()),pitch:-0.10+this.random()*0.2,roll:(this.random()*2-1)*0.10};
        this.patrolStart=now;
        // 写实克制的待机更安静：环顾的间隔长一些，不像在东张西望。
        const calmer=restrained?1.6:1;
        this.nextPatrol=now+(center?4+this.random()*4:1.7+this.random()*1.4)*calmer;
        // Eyes immediately glance toward the new patrol direction (eye-lead, neck-follow). 按头现在的朝向算眼睛
        // 要转多少，和随后几帧的算法一致；原来按「头已经回正」算，头偏着时眼睛会先跳错再跳回来。
        this.gaze.tx=Math.max(-0.42,Math.min(0.42,(this.patrolGoal.yaw-this.headSpring.yaw.pos)*1.2+this.patrolGoal.yaw*0.18));
        this.gaze.ty=Math.max(-0.28,Math.min(0.28,-(this.patrolGoal.pitch-this.headSpring.pitch.pos)*1.2-this.patrolGoal.pitch*0.15));
        this.nextGaze=this.nextPatrol;
      }
      if(now-this.patrolStart<0.14){
        basePitch=this.patrolFrom.pitch;baseYaw=this.patrolFrom.yaw;baseRoll=this.patrolFrom.roll;
      }else{
        basePitch=this.patrolGoal.pitch;
        baseYaw=this.patrolGoal.yaw;
        baseRoll=this.patrolGoal.roll;
        // As the neck catches up, eyes relax smoothly toward a small residual offset.
        const residualYaw=this.patrolGoal.yaw-this.headSpring.yaw.pos;
        const residualPitch=this.patrolGoal.pitch-this.headSpring.pitch.pos;
        this.gaze.tx=Math.max(-0.35,Math.min(0.35,residualYaw*1.2+this.patrolGoal.yaw*0.18));
        this.gaze.ty=Math.max(-0.24,Math.min(0.24,-residualPitch*1.2-this.patrolGoal.pitch*0.15));
      }
    }else if(nap.still){
      this.gaze.tx=nap.look?.x??0;this.gaze.ty=nap.look?.y??-0.1;
      this.nextGaze=now+0.4;
    }else if(now>=this.nextGaze){
      // 没有视觉目标时：说话多半看着前方的人，写实克制更稳，换视线的间隔更长。
      const range=speaking?(restrained?0.06:0.12):0.22;
      this.gaze.tx=(this.random()*2-1)*range;this.gaze.ty=(this.random()*2-1)*range*0.6;
      this.nextGaze=now+(speaking&&restrained?2.5+this.random()*3:1.2+this.random()*2.8);
    }

    if(patrolling){baseYaw*=posture;basePitch*=posture;baseRoll*=posture;}
    if(mood==='curious'){
      const amount=natural&&directedTarget?0.55:1;
      basePitch-=0.10*posture*amount;baseRoll+=0.15*posture*amount;
    }
    if(mood==='dreamy')baseRoll-=0.145*posture;
    if(mood==='sleepy'){basePitch+=0.17*posture;baseYaw*=0.45;}

    // 转视 / 转头伴随眨眼（Gaze-Shift Blink）：大幅扫视或明显转头时自然带一次轻快眨眼，把视线跳变藏在眨眼里；
    // 跳得越远越可能眨（中等幅度约四分之一，很大的约七成）。
    const gazeJump=Math.hypot(this.gaze.tx-this.prevGazeTarget.tx,this.gaze.ty-this.prevGazeTarget.ty);
    const yawJump=Math.abs(baseYaw-this.prevYawGoal);
    const blinkBusy=this.active.some(item=>item.name.includes('blink')||item.name.startsWith('wink_'));
    if(canAutoBlink&&!blinkBusy&&!hasManual&&!previewPose&&now-this.lastBlinkAt>=GAZE_BLINK_COOLDOWN_S&&
      (gazeJump>0.3||yawJump>0.22)&&this.random()<Math.min(0.7,0.25+Math.max(gazeJump-0.3,yawJump-0.22)*1.5)){
      this.triggerAutoBlink('gaze',now,mood,focus);
    }
    this.prevGazeTarget.tx=this.gaze.tx;
    this.prevGazeTarget.ty=this.gaze.ty;
    this.prevYawGoal=baseYaw;

    // 微眼跳（Microsaccade）：注视驻停时每 0.55–1.55 s 极小幅微调焦距，消除“眼珠冻住”的塑料感。
    if(now>=this.microGaze.nextAt){
      const microScale=hasManual||hasCloud?0:speaking?0.45:1;
      this.microGaze.x=(this.random()*2-1)*0.022*microScale;
      this.microGaze.y=(this.random()*2-1)*0.014*microScale;
      this.microGaze.nextAt=now+0.8+this.random()*1.2;
    }

    const eyeOffset=mood==='dreamy'?0.11:mood==='sleepy'?-0.1:0;
    const lowered=this.inBreak&&!hasManual&&!hasCloud?1:0;
    const targetEyeX=this.gaze.tx+this.microGaze.x+lowered*this.breakSide*0.07;
    const targetEyeY=this.gaze.ty+eyeOffset+this.microGaze.y-lowered*0.30;
    const saccadeDist=Math.hypot(targetEyeX-this.gaze.x,targetEyeY-this.gaze.y);
    // 眼跳（看脸时两眼与嘴之间的小跳也算）采用快的弹道时间常数（~32 ms），微眼跳平滑收拢（~65 ms）。
    const eyeTau=saccadeDist>0.04?0.032:0.065;
    const follow=1-Math.exp(-dt/eyeTau);
    this.last=now;
    this.gaze.x+=(targetEyeX-this.gaze.x)*follow;this.gaze.y+=(targetEyeY-this.gaze.y)*follow;
    const aside=(passing?.side??(baseYaw>0?-1:1))*glimpse*0.41;
    // 追人、巡视时眼睛已按头的实际朝向算余量；其余时候（没有视觉目标）用前庭眼反射把点头、
    // 呼吸摆动、歪头抵掉，视线停在原处，不跟着头飘。
    const stabilize=!directedTarget&&!patrolling?VOR_GAIN*EYE_PER_RAD:0;
    // 动作库的头动是自己画好的平滑曲线，不经过跟人的弹簧，时间才准；眼睛同样反向补偿。
    const swing=this.gesture(now,turn.head,motion*posture);
    const counter=VOR_GAIN*(natural&&directedTarget?1.9:EYE_PER_RAD);
    const eyeX=this.gaze.x*motion+aside-stabilize*this.vor.yaw.pos-counter*(swing.yaw+nap.steady*nap.head.yaw);
    const eyeY=this.gaze.y*motion+stabilize*this.vor.pitch.pos+counter*(swing.pitch+nap.steady*nap.head.pitch);
    addGaze(out,eyeX,eyeY);
    // 两眼会聚：看着近处的人时两眼略向内（0.5 米约 0.09，1 米约 0.045），没人时近乎平行。
    const near=social?.distance??directive?.distance??(directedTarget||speaking?0.9:null);
    const vergeGoal=near?Math.min(0.1,0.045/Math.max(0.3,near)):0.012;
    this.verge+=(vergeGoal-this.verge)*(1-Math.exp(-dt/0.35));
    out[ARKIT_INDEX.eyeLookInLeft]+=this.verge*motion;
    out[ARKIT_INDEX.eyeLookInRight]+=this.verge*motion;

    // 视线-眼睑 / 视线-眉毛生理耦合（Eyelid-Gaze & Brow-Gaze Coupling）：
    // 下视时上眼皮自然略垂（上限 0.22，绝不遮瞳孔或误触发 framesBlink）；上视时微抬眼皮与眉梢。
    if(!hasManual&&!waking){
      const coupleScale=speaking?0.75:1;
      if(eyeY<-0.02){
        const lidDrop=Math.min(0.3,(-eyeY)*0.8)*motion*coupleScale;
        out[ARKIT_INDEX.eyeBlinkLeft]=Math.max(out[ARKIT_INDEX.eyeBlinkLeft],lidDrop);
        out[ARKIT_INDEX.eyeBlinkRight]=Math.max(out[ARKIT_INDEX.eyeBlinkRight],lidDrop);
      }else if(eyeY>0.03){
        // 往上看时上眼皮跟着抬；说话时眉毛归说话，只抬眼皮。
        const lidLift=Math.min(0.18,eyeY*0.42)*motion*coupleScale;
        const browLift=speaking?0:Math.min(0.14,eyeY*0.30)*motion;
        out[ARKIT_INDEX.eyeWideLeft]+=lidLift;
        out[ARKIT_INDEX.eyeWideRight]+=lidLift;
        out[ARKIT_INDEX.browInnerUp]+=browLift*0.85;
        out[ARKIT_INDEX.browOuterUpLeft]+=browLift;
        out[ARKIT_INDEX.browOuterUpRight]+=browLift;
      }
    }
    if(this.breakAmt>1e-3){
      // 换气垂眸：眼睛往下（偶尔略偏一侧，眼跳在上面），上眼皮跟着放下来。
      const k=this.breakAmt*motion;
      out[ARKIT_INDEX.eyeBlinkLeft]=Math.max(out[ARKIT_INDEX.eyeBlinkLeft],0.26*k);
      out[ARKIT_INDEX.eyeBlinkRight]=Math.max(out[ARKIT_INDEX.eyeBlinkRight],0.26*k);
    }
    const breathScale=0.85+0.3*(directive?.energy??0.85);
    // 胸肩和下巴共用同一呼吸相位，开口前的吸气只接管这一口。胸肩位移不进入舵机目标。
    const phase=now*1.31+0.24*Math.sin(now*0.57);
    const inhale=this.active.find(item=>item.name==='inhale');
    const prep=inhale&&!speech?.interrupted?envelope(now-inhale.start,0.26,0.12,0.24):0;
    const usual=(0.5-0.5*Math.sin(phase))*breathScale*(speaking?0.30:0.56);
    const breathTarget=Math.max(prep,usual*(1-nap.deep)+nap.deep*(0.1+0.8*nap.air));
    this.breath+=((directive?.reducedMotion?0:breathTarget)-this.breath)*(1-Math.exp(-dt/(breathTarget>this.breath?0.1:0.38)));
    const breath={
      pitch:(Math.sin(now*0.53)*0.015+Math.sin(phase)*0.006)*breathScale*(1-nap.deep),
      yaw:Math.sin(now*0.37+1.1)*0.025*breathScale*(1-0.8*nap.deep),
    };
    const goal:HeadPose={
      pitch:breath.pitch+basePitch+0.06*this.breakAmt,
      yaw:breath.yaw+baseYaw,
      roll:Math.sin(now*0.29+2.3)*0.012*breathScale+baseRoll,
    };
    // 不改变视线的那部分头动，眼睛反向补偿（前庭眼反射）。
    const involuntary={pitch:breath.pitch,yaw:breath.yaw};
    if(this.poolMotion){
      const idleAbandoned=this.poolMotion.pool.startsWith('idle_')&&!patrolling;
      if(speaking||hasManual||hasCloud||previewPose||centered||idleAbandoned){
        this.poolMotion.releaseAt??=now;
      }
      const elapsed=now-this.poolMotion.start;
      const relElapsed=this.poolMotion.releaseAt===undefined?0:now-this.poolMotion.releaseAt;
      if(elapsed>=this.poolMotion.motion.duration||relElapsed>=0.18){
        this.poolMotion=null;
      }else{
        const fade=this.poolMotion.releaseAt===undefined?1:1-smooth(relElapsed/0.18);
        const pose=this.poolMotion.motion.sample(elapsed);
        const amp=this.poolMotion.weight*fade*posture;
        goal.yaw+=pose.yaw*amp;
        goal.pitch+=pose.pitch*amp;
        goal.roll+=pose.roll*amp;
      }
    }
    const perfPose=this.preview?.kind==='performance'?previewPose:null;
    if(perfPose){
      // 完整面部+头眼捕捉回放：直接以捕捉帧驱动，避免待机视线/眨眼/呼吸漂移叠在捕捉曲线上。
      for(let i=0;i<ARKIT_COUNT;i++)out[i]=Math.min(1,this.perfScratch[i]*(PERF_KEEP_GAIN.has(i)?1:expression));
      goal.pitch=perfPose.head?.pitch??0;
      goal.yaw=perfPose.head?.yaw??0;
      goal.roll=perfPose.head?.roll??0;
    }else{
      if(previewPose){
        for(const [name,value] of Object.entries(previewPose.weights))out[ARKIT_INDEX[name as ArkitName]]+=value*expression;
        if(this.preview?.motion)goal.pitch=goal.yaw=goal.roll=0;
        goal.pitch+=(previewPose.head?.pitch??0)*posture;
        goal.yaw+=(previewPose.head?.yaw??0)*posture;
        goal.roll+=(previewPose.head?.roll??0)*posture;
      }
      // 吸气只在嘴确实闭着、下一句还没开口时张开嘴唇；开口那一刻嘴部归说话口型。
      const silentNow=opening<0.06&&speech?.until==='voice'&&speech.silentAhead>0.06;
      for(const item of this.active){
        if(item.clip.act){this.blendAct(item,now,out,expression*motion,speaking);continue;}
        if(item.owner&&(item.owner!==this.lastMode||item.owner==='social_gaze'&&focus!=='listen'))item.releaseAt??=now;
        const weight=item.gain*(item.releaseAt===undefined?1:1-smooth((now-item.releaseAt)/0.2));
        const pose=item.clip.pose(now-item.start);
        for(const [name,value] of Object.entries(pose.weights)){
          // Mouth articulation belongs to the voice. A laugh or surprised reaction can still lift
          // the cheeks and corners, but must not open a closed b/p/m or unround a vowel.
          if(speaking&&ARTICULATION.test(name)&&!(item.name==='inhale'&&silentNow))continue;
          const index=ARKIT_INDEX[name as ArkitName];
          const add=(value??0)*weight*(BLINK_CHANNELS.has(index)?1:expression);
          // 抬眉按剩余空间叠（说话帧里难过的眉已经很高时，语义情绪、开口抬眉只补一点），指令照常相加。
          out[index]=BLINK_CHANNELS.has(index)?Math.max(out[index],add):
            item.source!=='manual'&&BROW_RAISE_SET.has(index)?screen(out[index],add):out[index]+add;
        }
        const amplitude=weight*(item.name.startsWith('look_')?1:posture);
        goal.pitch+=(pose.head?.pitch??0)*amplitude;goal.yaw+=(pose.head?.yaw??0)*amplitude;
        goal.roll+=(pose.head?.roll??0)*amplitude;
        if(!item.name.startsWith('look_')){
          involuntary.pitch+=(pose.head?.pitch??0)*amplitude;
          involuntary.yaw+=(pose.head?.yaw??0)*amplitude;
        }
      }
      if(social&&!hasManual&&!previewPose){
        // 对方的脸带来的回应：说话时嘴部只让出嘴角（笑、撇嘴），开合和闭唇仍归说话口型。
        for(const [name,value] of Object.entries(social.weights)){
          if(speaking&&ARTICULATION.test(name))continue;
          const index=ARKIT_INDEX[name as ArkitName],add=(value??0)*motion;
          out[index]=SOCIAL_MAX.test(name)?Math.max(out[index],add):BROW_RAISE_SET.has(index)?screen(out[index],add):out[index]+add;
        }
        // 已经在点头（倾听点头、重音点头、动作点头）时不再叠一次跟随点头。
        const nodding=this.active.some(item=>/nod/.test(item.name));
        const head=social.head??{};
        const pitch=nodding?0:(head.pitch??0);
        goal.pitch+=pitch*posture;goal.yaw+=(head.yaw??0)*posture;goal.roll+=(head.roll??0)*posture;
        involuntary.pitch+=pitch*posture;involuntary.yaw+=(head.yaw??0)*posture;
      }
      if(restrained){
        // 上眼皮平时微微放松（睁大眼时让开）；说话时 A2F 的瞪眼收一些。
        for(const side of ['Left','Right'] as const){
          const wide=ARKIT_INDEX[`eyeWide${side}`],lid=ARKIT_INDEX[`eyeBlink${side}`];
          if(speaking)out[wide]*=0.6;
          out[lid]=Math.max(out[lid],LID_RELAX*(1-Math.min(1,out[wide]*2)));
        }
      }
      // 几层抬眉（说话、重音、对方惊讶、语义情绪）叠起来会顶到头，眉毛像卡通：超过 0.65 后软压缩。
      // 指令（「惊讶一下」）照原样做满。
      if(!hasManual)for(const index of BROW_RAISE)if(out[index]>0.65)out[index]=0.65+0.35*Math.tanh((out[index]-0.65)/0.35);
      // 真人的表情左右并不完全对称（多数人左半脸略强）：眼眉脸颊的表情肌左右差 4%，指令照原样。
      // 嘴部不动：说话帧自带左右差，嘴型也要和说话帧一致。
      if(!hasManual)for(const [left,right] of ASYMMETRIC_PAIRS){out[left]*=1.04;out[right]*=0.96;}
    }
    if(!perfPose){
      for(const [name,value] of Object.entries(nap.weights)){
        const index=ARKIT_INDEX[name as ArkitName];
        out[index]=SOCIAL_MAX.test(name)?Math.max(out[index],value):BROW_RAISE_SET.has(index)?screen(out[index],value):out[index]+value;
      }
      out[ARKIT_INDEX.eyeBlinkLeft]=Math.max(out[ARKIT_INDEX.eyeBlinkLeft],nap.lids.left);
      out[ARKIT_INDEX.eyeBlinkRight]=Math.max(out[ARKIT_INDEX.eyeBlinkRight],nap.lids.right);
    }
    // 眼皮不能又闭又睁大：眨眼时把睁大按闭合程度收掉。
    out[ARKIT_INDEX.eyeWideLeft]*=1-Math.min(1,Math.max(0,out[ARKIT_INDEX.eyeBlinkLeft]));
    out[ARKIT_INDEX.eyeWideRight]*=1-Math.min(1,Math.max(0,out[ARKIT_INDEX.eyeBlinkRight]));
    for(let i=0;i<ARKIT_COUNT;i++)out[i]=Math.min(1,Math.max(0,out[i]));
    // 52 维 ARKit 统一惯性化过渡：任何新动作切入、重触发、状态切变或打断均 C1 平滑衔接；
    // 稳态流式说话口型零延迟直通，实时拖动强度滑块直接跟手。
    const sig=`${this.lastMode}|${speaking?1:0}|${this.preview?.kind??''}|${this.active.map(a=>`${a.name}@${a.start}`).join(',')}`;
    const transition=this.transitionPending||(this.lastSig!==''&&sig!==this.lastSig);
    this.transitionPending=false;
    this.lastSig=sig;
    const filterDt=rawDt>0.25?rawDt:dt;
    this.inertializer.step(out,filterDt,out,{
      transition,
      speaking,
      base,
      bypass:this.preview?.kind==='gain',
    });
    // 减少动效也缩放目标，不直接缩放当前姿态，避免切换偏好时瞬移。
    // 写实克制的头颈慢一些、有分量；导入的 Reachy 头动与 GNM 捕捉按原轨迹回放。
    const directPreview=Boolean(this.preview?.motion||this.preview?.performance);
    const calm=restrained&&!directPreview?0.8:1;
    // 跟人时头稍快一点：眼睛先到，头约 0.3 s 内跟上（原来近 0.5 s，显得迟钝）。
    const omega=(directPreview?14:patrolling?(now<this.returningUntil?4:2.8):directedLayer?(natural?6.4:4.2)+waking*3.2:6.2)*calm;
    const maxSpeed=(patrolling?0.75:directedLayer?1.25:2.0)*(calm<1?0.7:1);
    stepSpring(this.vor.pitch,involuntary.pitch*motion,omega,dt,maxSpeed);
    stepSpring(this.vor.yaw,involuntary.yaw*motion,omega,dt,maxSpeed);
    // 演示按原轨迹回放，不叠别的头动。
    const free=perfPose||this.preview?.motion?0:1;
    return {
      pitch:stepSpring(this.headSpring.pitch,goal.pitch*motion,omega,dt,maxSpeed)+(swing.pitch+nap.head.pitch)*free,
      yaw:stepSpring(this.headSpring.yaw,goal.yaw*motion,omega,dt,maxSpeed)+(swing.yaw+nap.head.yaw)*free,
      roll:stepSpring(this.headSpring.roll,goal.roll*motion,omega,dt,maxSpeed)+(swing.roll+nap.head.roll)*free,
    };
  }

  private gesture(now:number,turn:HeadPose,scale:number):HeadPose{
    const sum={...turn};
    for(const item of this.active){
      if(!item.clip.act)continue;
      const k=item.releaseAt===undefined?1:1-smooth((now-item.releaseAt)/ACT_RELEASE_S);
      const head=item.clip.act.pose(now-item.start-item.stretch).head;
      sum.pitch+=head.pitch*k;sum.yaw+=head.yaw*k;sum.roll+=head.roll*k;
    }
    return {pitch:sum.pitch*scale,yaw:sum.yaw*scale,roll:sum.roll*scale};
  }

  /** 动作库的表情叠到脸上：说话时嘴只留嘴角；笑和说话的笑取大的，抬眉按剩余空间加，眼皮取大的。 */
  private blendAct(item:{clip:Clip;start:number;stretch:number;releaseAt?:number},now:number,out:Float32Array,
    gain:number,speaking:boolean){
    const since=item.releaseAt===undefined?-1:now-item.releaseAt;
    // 收掉时嘴先回来，眉眼慢一点。
    const upper=since<0?1:1-smooth(since/ACT_RELEASE_S),lower=since<0?1:1-smooth(since/ACT_MOUTH_RELEASE_S);
    for(const [name,value] of Object.entries(item.clip.act!.pose(now-item.start-item.stretch).weights)){
      if(speaking&&ARTICULATION.test(name))continue;
      const index=ARKIT_INDEX[name as ArkitName],lid=BLINK_CHANNELS.has(index);
      const add=(value??0)*(/^(jaw|mouth)/.test(name)?lower:upper)*(lid?1:gain);
      out[index]=lid||SOCIAL_MAX.test(name)?Math.max(out[index],add):BROW_RAISE_SET.has(index)?screen(out[index],add):out[index]+add;
    }
  }

  hasManualActive(now:number){return this.active.some(item=>item.source==='manual'&&now-item.start<=item.clip.duration);}
  hasCloudActive(now:number){return this.active.some(item=>item.source==='cloud'&&now-item.start<=item.clip.duration);}

  get activeNames(){return this.active.map(item=>item.name);}

  /** A phrase starting after a pause gets a beat. Within a phrase, the strongest syllables the timeline already
   * holds (`accents`) get a small nod or brow raise timed to land on them; without accents, the widest syllables. */
  private beats(jaw:number,now:number,dt:number,restrained=false,accents?:readonly SpeechAccent[]){
    const falling=jaw<this.jaw-0.01,peak=this.rising&&falling&&this.jaw>0.45;
    if(jaw<0.08)this.quiet+=dt;
    else if(this.quiet>0.25&&jaw>0.2){
      if(restrained){
        // 写实克制：不再每句点头挑眉，句头偶尔慢慢歪一点头、微扬下巴；方向多半换一边但不机械地左右交替，幅度有深有浅。
        if(now-this.lastBeat>1.6&&this.random()<0.35){
          if(this.random()<0.7)this.emphasisSide=-this.emphasisSide;
          this.trigger(this.emphasisSide>0?'emphasis_tilt_left':'emphasis_tilt_right',now,0.7+0.5*this.random(),'auto');
          this.lastBeat=now;
        }
      }else if(now-this.lastBeat>0.8&&this.random()<0.45){
        this.trigger(this.random()<0.7?'beat_nod':'brow_flash',now,1,'auto');this.lastBeat=now;
      }
      this.quiet=0;
    }
    if(accents){
      // 重读音节：比近两秒的音节开口大得多的那几个。写实克制门槛高、间隔长、幅度小。
      // 写实克制约每分钟 8–10 次、活泼约 14 次（首形说话时头很稳；人说话时的点头多落在最重的字上）。
      const gap=restrained?2.6:1.4,strong=restrained?1.5:1.3;
      // 重读音节的点头自有间隔，不被句头的歪头占掉；只是不和刚做的动作叠在一起。
      if(this.pendingBeat&&now>=this.pendingBeat.at-BEAT_LEAD_S[this.pendingBeat.clip]){
        if(now-this.lastBeat>0.35)this.trigger(this.pendingBeat.clip,now,this.pendingBeat.gain,'auto');
        this.lastBeat=this.lastAccentBeat=now;this.pendingBeat=null;
      }
      const next=accents.find(a=>a.inS>=0&&a.inS<=0.55&&a.strength>=strong);
      if(next&&!this.pendingBeat&&now+next.inS-this.lastAccentAt>0.3&&now-this.lastAccentBeat>gap){
        this.lastAccentAt=now+next.inS;
        const k=Math.min(1,0.5+(next.strength-strong)/0.6);
        const clip=this.random()<(restrained?0.9:0.7)?'speech_nod':'brow_flash';
        this.pendingBeat={at:now+next.inS,clip,gain:restrained?0.75+0.25*k:0.85+0.25*k};
      }
    }else if(peak&&now-this.lastBeat>(restrained?2.2:1.4)&&this.random()<(restrained?0.15:0.35)){
      this.trigger('brow_flash',now,restrained?0.55:0.8,'auto');this.lastBeat=now;
    }
    if(jaw>this.jaw+0.01)this.rising=true;else if(falling)this.rising=false;
    this.jaw=jaw;
  }

}

/** Small idle eye motion as eyeLook weights (x>0: her left, y>0: up). */
function addGaze(out:Float32Array,x:number,y:number){
  if(x>0){out[ARKIT_INDEX.eyeLookOutLeft]+=x;out[ARKIT_INDEX.eyeLookInRight]+=x;}
  else{out[ARKIT_INDEX.eyeLookInLeft]-=x;out[ARKIT_INDEX.eyeLookOutRight]-=x;}
  if(y>0){out[ARKIT_INDEX.eyeLookUpLeft]+=y;out[ARKIT_INDEX.eyeLookUpRight]+=y;}
  else{out[ARKIT_INDEX.eyeLookDownLeft]-=y;out[ARKIT_INDEX.eyeLookDownRight]-=y;}
}
