// 表情预览的动作层：眨眼、皱眉、点头这些不用录，按曲线实时算，叠加在旁路给的嘴型表情上。
// 对话里她做的动作（reb_main 的 action_trigger）和面板按钮都走这里。
import {ARKIT_COUNT,ARKIT_INDEX,type ArkitName} from './face-frames.ts';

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
};
type Weights=Partial<Record<ArkitName,number>>;
type Pose={weights:Weights;head?:Partial<HeadPose>};
type Clip={duration:number;pose:(t:number)=>Pose};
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

const smooth=(x:number)=>{const t=Math.min(1,Math.max(0,x));return t*t*(3-2*t);};
/** 0→1→0: rise in `attack`, hold, fall in `release` (seconds). */
export function envelope(t:number,attack:number,hold:number,release:number){
  if(t<0||t>attack+hold+release)return 0;
  if(t<attack)return smooth(t/attack);
  if(t<attack+hold)return 1;
  return 1-smooth((t-attack-hold)/release);
}
/** A real blink: closes in ~70 ms, opens slower (~160 ms). */
export function blinkCurve(t:number){
  if(t<0||t>0.27)return 0;
  if(t<0.07)return Math.pow(t/0.07,1.6);
  if(t<0.11)return 1;
  return 1-smooth((t-0.11)/0.16);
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
  look_up:held(1.3,{...both('eyeLookUp',0.6),browInnerUp:0.2},{pitch:-0.3},0.25,0.4),
  look_down:held(1.3,{...both('eyeLookDown',0.6)},{pitch:0.3},0.25,0.4),
  glance_left:held(0.72,{eyeLookOutLeft:0.75,eyeLookInRight:0.75},{},0.08,0.2),
  glance_right:held(0.72,{eyeLookInLeft:0.75,eyeLookOutRight:0.75},{},0.08,0.2),
  glance_up:held(0.72,{...both('eyeLookUp',0.75)},{},0.08,0.2),
  glance_down:held(0.72,{...both('eyeLookDown',0.75)},{},0.08,0.2),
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
  // 说话节拍：一句开头、重读的字上眉毛一挑、头轻点一下（像真人说话那样）
  beat_nod:{duration:0.45,pose:t=>{
    const k=Math.sin(Math.PI*Math.min(1,t/0.45));
    return {weights:{browInnerUp:0.3*k,...both('browOuterUp',0.25*k)},head:{pitch:0.07*k}};
  }},
  brow_flash:held(0.6,{browInnerUp:0.55,...both('browOuterUp',0.5),...both('eyeWide',0.15)},{},0.12,0.3),
  // 语义情绪起势微姿态（只动眉眼与轻度头颈，绝不改动说话嘴型）
  mood_angry:held(1.5,{...both('browDown',0.55),...both('noseSneer',0.35),...both('eyeSquint',0.3)},{pitch:0.09,roll:-0.06},0.16,0.42),
  mood_empathy:held(1.8,{browInnerUp:0.55,...both('eyeLookDown',0.12)},{pitch:0.08,roll:0.13},0.22,0.5),
  mood_sad:held(2.0,{browInnerUp:0.65,...both('eyeLookDown',0.22)},{pitch:0.13,roll:0.09},0.25,0.55),
  mood_excited:held(1.3,{...both('cheekSquint',0.45),...both('browOuterUp',0.35)},{pitch:-0.07,roll:0.06},0.14,0.38),
  mood_mischief:held(1.5,{browDownLeft:0.22,browOuterUpRight:0.48,...both('cheekSquint',0.35)},{roll:0.11,yaw:-0.08},0.18,0.42),
  mood_amazed:held(1.3,{browInnerUp:0.7,...both('browOuterUp',0.65),...both('eyeWide',0.55)},{pitch:-0.09},0.12,0.4),
  mood_sigh:held(1.7,{browInnerUp:0.5,...both('eyeLookDown',0.25)},{pitch:0.14},0.25,0.55),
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
  {id:'look_left',label:'看左边'},{id:'look_right',label:'看右边'},{id:'look_up',label:'往上看'},{id:'look_down',label:'往下看'},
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
const FRAMES_BLINK_S=6;  // speech frames that blinked within this long blink by themselves
const MAX_ACTIVE=6;

/** Mixes speech frames, commanded/cloud actions and smooth idle neck patrol. Times are in seconds. */
export class ExpressionLayer{
  private active:{name:string;clip:Clip;start:number;gain:number;source:TriggerSource}[]=[];
  private nextBlink:number;
  private nextGaze:number;
  private gaze={x:0,y:0,tx:0,ty:0};
  private random:()=>number;
  private last:number;
  private quiet=0;
  private lastBeat=-Infinity;
  private framesBlinkAt=-Infinity;
  private jaw=0;
  private rising=false;
  private idlePatrol=false;
  private patrolGoal={pitch:0,yaw:0,roll:0};
  private patrolStart=0;
  private nextPatrol=0;
  private headSpring={
    pitch:{pos:0,vel:0},
    yaw:{pos:0,vel:0},
    roll:{pos:0,vel:0},
  };
  private lastMode:ControlMode='idle';

  constructor(now=0,random=Math.random,options?:{idlePatrol?:boolean}){
    this.random=random;this.last=now;
    this.nextBlink=now+2+random()*2;this.nextGaze=now+1.5+random()*2;
    this.idlePatrol=Boolean(options?.idlePatrol);
    this.nextPatrol=now+1.2+random()*1.8;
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

  get mode():ControlMode{return this.lastMode;}

  trigger(name:string,now:number,gain=1,source:TriggerSource='manual'){
    const clip=CLIPS[name];
    if(!clip)return false;
    this.active=this.active.filter(item=>item.name!==name).slice(-(MAX_ACTIVE-1));
    this.active.push({name,clip,start:now,gain,source});
    return true;
  }

  clear(){this.active=[];}

  /** `speaking`: speech frames are driving the face; `gain` makes her own beats as exaggerated as the
   * speech. Optional `directive` connects the reachy_alive perception & idle arbiter cleanly. */
  apply(base:Float32Array,now:number,speaking:boolean,out:Float32Array,gain=1,
    directive?:ExternalAliveDirective):HeadPose{
    const dt=Math.max(0,now-this.last);
    out.set(base);
    if(speaking)this.beats(base[ARKIT_INDEX.jawOpen]-base[ARKIT_INDEX.mouthClose],now,dt,gain);
    else{this.quiet=0;this.jaw=0;this.rising=false;}
    if(speaking&&Math.max(base[ARKIT_INDEX.eyeBlinkLeft],base[ARKIT_INDEX.eyeBlinkRight])>0.5)this.framesBlinkAt=now;
    if(now>=this.nextBlink&&(!speaking||now-this.framesBlinkAt>FRAMES_BLINK_S)){
      this.trigger(this.random()<0.15?'double_blink':'blink',now,0.9+this.random()*0.1,'auto');
      this.nextBlink=now+2.5+this.random()*2.5;
    }
    if(directive?.triggerClip&&!speaking){
      this.trigger(directive.triggerClip,now,Math.min(1.15,gain),'auto');
    }
    this.active=this.active.filter(item=>now-item.start<=item.clip.duration);
    const hasManual=this.active.some(item=>item.source==='manual');
    const hasCloud=this.active.some(item=>item.source==='cloud');
    const directedTarget=!speaking&&!hasManual&&!hasCloud&&directive?.gazeTarget?directive.gazeTarget:null;
    const directedLayer=directedTarget&&(directive?.layer==='reflex'||directive?.layer==='social_gaze')
      ?directive.layer:null;
    const patrolling=!directedLayer&&this.idlePatrol&&!speaking&&!hasManual&&!hasCloud;
    this.lastMode=hasManual?'manual':hasCloud?'cloud':speaking?'speaking':directedLayer??(patrolling?'patrol':'idle');

    // Idle neck & eye patrol or reachy_alive social gaze / reflex tracking.
    let basePitch=0,baseYaw=0,baseRoll=0;
    if(directedTarget){
      baseYaw=directedTarget.yaw;
      basePitch=directedTarget.pitch;
      baseRoll=directedTarget.roll;
      // Eyes lead smoothly toward the tracked face/reflex target, relaxing as the neck aligns.
      const residualYaw=baseYaw-this.headSpring.yaw.pos;
      const residualPitch=basePitch-this.headSpring.pitch.pos;
      this.gaze.tx=Math.max(-0.42,Math.min(0.42,residualYaw*1.25+baseYaw*0.16));
      this.gaze.ty=Math.max(-0.28,Math.min(0.28,-residualPitch*1.25-basePitch*0.14));
      this.nextGaze=now+1.4;
    }else if(patrolling){
      if(now>=this.nextPatrol){
        const center=this.random()<0.3;
        this.patrolGoal=center
          ?{yaw:(this.random()*2-1)*0.05,pitch:(this.random()*2-1)*0.03,roll:(this.random()*2-1)*0.03}
          :{yaw:(this.random()*2-1)*0.36,pitch:-0.14+this.random()*0.24,roll:(this.random()*2-1)*0.09};
        this.patrolStart=now;
        this.nextPatrol=now+2.2+this.random()*2.6;
        // Eyes immediately glance toward the new patrol direction (eye-lead, neck-follow).
        this.gaze.tx=Math.max(-0.42,Math.min(0.42,this.patrolGoal.yaw*1.15));
        this.gaze.ty=Math.max(-0.28,Math.min(0.28,-this.patrolGoal.pitch*1.15));
        this.nextGaze=this.nextPatrol;
      }
      if(now-this.patrolStart>=0.14){
        basePitch=this.patrolGoal.pitch;
        baseYaw=this.patrolGoal.yaw;
        baseRoll=this.patrolGoal.roll;
        // As the neck catches up, eyes relax smoothly toward a small residual offset.
        const residualYaw=this.patrolGoal.yaw-this.headSpring.yaw.pos;
        const residualPitch=this.patrolGoal.pitch-this.headSpring.pitch.pos;
        this.gaze.tx=Math.max(-0.35,Math.min(0.35,residualYaw*1.2+this.patrolGoal.yaw*0.18));
        this.gaze.ty=Math.max(-0.24,Math.min(0.24,-residualPitch*1.2-this.patrolGoal.pitch*0.15));
      }
    }else if(now>=this.nextGaze){
      const range=speaking?0.12:0.22;
      this.gaze.tx=(this.random()*2-1)*range;this.gaze.ty=(this.random()*2-1)*range*0.6;
      this.nextGaze=now+1.2+this.random()*2.8;
    }

    const follow=1-Math.exp(-dt/0.06);  // a saccade settles in ~0.15 s
    this.last=now;
    this.gaze.x+=(this.gaze.tx-this.gaze.x)*follow;this.gaze.y+=(this.gaze.ty-this.gaze.y)*follow;
    addGaze(out,this.gaze.x,this.gaze.y);
    const breathScale=0.85+0.3*(directive?.energy??0.85);
    const goal:HeadPose={
      pitch:(Math.sin(now*0.53)*0.015+Math.sin(now*1.31)*0.006)*breathScale+basePitch,
      yaw:Math.sin(now*0.37+1.1)*0.025*breathScale+baseYaw,
      roll:Math.sin(now*0.29+2.3)*0.012*breathScale+baseRoll,
    };
    for(const item of this.active){
      const pose=item.clip.pose(now-item.start);
      for(const [name,value] of Object.entries(pose.weights)){
        // Mouth articulation belongs to the voice. A laugh or surprised reaction can still lift
        // the cheeks and corners, but must not open a closed b/p/m or unround a vowel.
        if(speaking&&/^(jaw|mouth(?!Smile|Frown|Dimple))/.test(name))continue;
        const index=ARKIT_INDEX[name as ArkitName];
        const add=(value??0)*item.gain;
        out[index]=BLINK_CHANNELS.has(index)?Math.max(out[index],add):out[index]+add;
      }
      goal.pitch+=(pose.head?.pitch??0)*item.gain;goal.yaw+=(pose.head?.yaw??0)*item.gain;
      goal.roll+=(pose.head?.roll??0)*item.gain;
    }
    for(let i=0;i<ARKIT_COUNT;i++)out[i]=Math.min(1,Math.max(0,out[i]));
    // Critically-damped 2nd-order spring guarantees smooth, servo-safe handoff across all priority layers.
    const omega=patrolling?2.4:directedLayer==='social_gaze'?3.6:6.2;
    const maxSpeed=patrolling?0.75:directedLayer==='social_gaze'?1.25:2.0;
    return {
      pitch:stepSpring(this.headSpring.pitch,goal.pitch,omega,dt,maxSpeed),
      yaw:stepSpring(this.headSpring.yaw,goal.yaw,omega,dt,maxSpeed),
      roll:stepSpring(this.headSpring.roll,goal.roll,omega,dt,maxSpeed),
    };
  }

  hasManualActive(now:number){return this.active.some(item=>item.source==='manual'&&now-item.start<=item.clip.duration);}
  hasCloudActive(now:number){return this.active.some(item=>item.source==='cloud'&&now-item.start<=item.clip.duration);}

  get activeNames(){return this.active.map(item=>item.name);}

  /** A phrase starting after a pause, or a stressed (wide open) syllable, gets a beat. */
  private beats(jaw:number,now:number,dt:number,gain:number){
    const falling=jaw<this.jaw-0.01,peak=this.rising&&falling&&this.jaw>0.45;
    if(jaw<0.08)this.quiet+=dt;
    else if(this.quiet>0.25&&jaw>0.2){
      if(now-this.lastBeat>0.8&&this.random()<0.7){
        this.trigger(this.random()<0.5?'beat_nod':'brow_flash',now,gain,'auto');this.lastBeat=now;
      }
      this.quiet=0;
    }
    if(peak&&now-this.lastBeat>1.4&&this.random()<0.35){this.trigger('brow_flash',now,gain*0.8,'auto');this.lastBeat=now;}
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
