// 借鉴 HTurlet15/reachy_alive（Apache-2.0）的四层活人感架构：
// 感知（Room 视觉/听觉/触摸/靠近/气味） -> 共享状态（带 TTL 衰减） -> 优先级仲裁 -> 动作/注视目标。
// 这里只管事实和现场：谁在、对话到哪、看向哪。要不要做表情、做哪个，交给判断层（face-director）。
// 说话、云端指令与手动按钮始终优先。
import {anniePodPhase,stalePlayback,type AnniePodPhase,type AnniePodReadout} from './annie-pod-state.ts';
import {clamp} from './face-curves.ts';
import {type Decision,Director,type DirectorCue,GROUPS,type GroupId,type MomentKind,MOMENTS,type Phase} from './face-director.ts';
import {NOISE,type SleepOrder,type Vigil,type VigilCue,Vigilance} from './face-vigilance.ts';
import type {V3Reading} from './face-vision-v3.ts';
import {atEdge,boxDirection,boxDistance,knownName,parseFaceBox} from './face-coord.ts';

export type AliveLayer='manual'|'cloud'|'speaking'|'reflex'|'social_gaze'|'patrol'|'idle';
export const ATTENTION_LABELS={
  rest:'待机',wake:'已唤醒',listen:'倾听中',think:'准备回答',answer:'播放中',followup:'等待追问',settle:'放松中',
};
export type Attention=keyof typeof ATTENTION_LABELS;
export const IDLE_LABELS={calm:'安静',curious:'好奇',company:'陪伴',dreamy:'放空',sleepy:'困倦'};
export type IdleMood=keyof typeof IDLE_LABELS;
export const VIGIL_LABELS:Record<Vigil,string>={awake:'醒着',rest:'歇着',drowsy:'打瞌睡',asleep:'睡着了'};
export type SimPerceptionEvent=
  |'person_left'|'person_center'|'person_right'|'passer'|'sound'|'wave'|'touch_head'|'radar_close'|'gas'|'wake'|'user_speaking'|'clear'
  |'press'|'touch_nose'|'pat_shoulder'|'friend'|'laugh'|'good_news'|'sad_news'|'praise'|'scold'|'thinking'|'asked'
  |'sleep'|'hush'|'doze'|'look'|'object';

export type PerceptionFact=
  |{kind:'vision';people:number;label:string;known:boolean;yaw:number;pitch:number;expression?:string;wave?:boolean;subject?:string;hasDirection?:boolean;
    /** 区分人形场景观察与纯人脸轨道，避免远距/侧身未检出人脸的空轨清零在场人数。 */
    source?:'visualllm'|'face_tracks';
    /** 只有逐帧的人脸坐标带：对方多远、是不是贴着画面边；null 是这一帧没看见脸。 */
    coord?:{distance:number;edge:boolean}|null;
    /** Vision V3 给的：只比文字方位可靠，逐帧坐标在时还听坐标的。 */
    v3?:{distance:number|null;facing:boolean;near:number}}
  |{kind:'wave'}
  |{kind:'touch';level:number;part?:string}
  |{kind:'radar';close:boolean}
  |{kind:'gas';level:number}
  |{kind:'hearing';speaking:boolean};

export type PerceptionSnapshot={
  layer:AliveLayer;
  attention:Attention;
  idleMood:IdleMood|null;
  simulated:boolean;
  summary:string;
  visionLabel:string;
  hearingLabel:string;
  bcInferMs:number|null;
  bcGesture:'轻点头'|'抬眉'|null;
  localAttention:boolean;
  touchLabel:string;
  proximityLabel:string;
  energy:number;
  faceInView:boolean;
  userSpeaking:boolean;
  /** 醒着、歇着、犯困、睡着；感知关着时是 null。`closed`：要喊名字才听。 */
  vigil:Vigil|null;
  closed:boolean;
  /** 判断层最近一次决定，做了或没做都有。 */
  decision:Decision|null;
  nextSpontaneousIn:number|null;
};

export type AliveDirective={
  layer:AliveLayer;
  attention:Attention;
  wakeAge:number;
  idleMood:IdleMood|null;
  /** 路人经过瞥一眼（`side`：往她哪边走，1 是她的左边，不知道就不给）；对方举起东西，先低头看东西，再看回人。 */
  response:{kind:'passer'|'object';age:number;side?:-1|1}|null;
  cue:DirectorCue;
  vigil:VigilCue|null;
  /** 听对方说话的窗口还有多久关（秒），没有窗口是 null。 */
  closingIn:number|null;
  facing:boolean;
  gazeTarget:{yaw:number;pitch:number;roll:number}|null;
  triggerClip:string|null;
  moodHint:string|null;
  energy:number;
  summary:string;
  /** 逐帧坐标估出的距离（米），两眼按它会聚；没有就是 null。 */
  distance?:number|null;
};

/** 一个 MaAI 时机最后怎样了：点头、抬眉，或者没做和原因。只给日志用，不影响动作。 */
export type BackchannelUse={audio_end_ms:number;p:number;used?:'nod'|'brow';skip?:string};

/** 主程序自动启动的 MaAI 现在怎样（/health 的 maai）。 */
export type MaaiStatus={state:string;reason?:string|null;log?:string|null};
const MAAI_STATES:Record<string,string>={
  starting:'正在启动',loading:'正在加载模型',ready:'已启动，等麦克风声音',busy:'已在别处运行，等麦克风声音',
  retrying:'启动失败，会自动重试',
};
/** 还没有收到分数时显示的状态；这时只在服务端听出对方停顿时点头。 */
export function maaiText(status?:MaaiStatus|null){
  return (MAAI_STATES[status?.state??'']??'没有自动启动')+' · 按停顿点头';
}

const FACE_HOLD_S=10.0;        // reachy_alive: hold social gaze for 10 s in silence
const FACE_SPEAK_HOLD_S=16.0;  // extended while user is speaking
const LOST_FACE_GRACE_S=0.55; // 躲开一帧、转脸或遮挡时，先守住原视线
const EXACT_FRESH_S=1.5;      // 逐帧坐标还新鲜时，方位只听它的
const EXACT_GAP_S=0.6;        // 逐帧坐标断了这么久就是没看见脸：有的设备没脸时干脆不发
// 从画面边上不见的是走了；在画面中间不见，多半是转过脸、低头或挡了一下，多等一会儿再收回目光。
const EXACT_LOST_S={edge:0.6,rest:2.5,engaged:5};
const SETTLE_S=0.9;
const READOUT_TTL_S=3.5;
const REACT_S=2.6;             // 没在对话时，做表情这段时间面板显示为感知反射
const KNOWN_AGAIN_S=60;        // 这么久以内又看到同一个熟人，不再当成「来了」
const ANYONE_AGAIN_S=20;
const GREET_S=1.7;
const PAUSE_CUE_TTL_S=0.45;
const BC_STREAM_TTL_S=1.25;
const BC_CUE_TTL_S=0.35;
const SPONTANEOUS_MIN_S=16.0;
const SPONTANEOUS_MAX_S=32.0;
const V3_FRESH_S=3;            // V3 每秒两条；断了这么久就不再当它的数
const VISUALLLM_FRESH_S=3.5;   // visualllm 约每秒一条，报的是人形在场；人脸检测空轨不能把它清零
const VISION_ALIVE_S=600;      // 有的设备没看见脸就不发消息：十分钟内来过数据，都算有眼睛
const FAREWELL_S=1.3;          // 陪了一会儿的人走出画面：再目送这么久
const LOOK_AGAIN_S=45;         // 对方反复看过来：这么久内只笑一次
const VOICE_GAP_S=4;           // 旁边静了这么久又有人开口，才算一次新的动静
/** 要睁眼看看的动静；别的（碰、气味）睡着时只动一下。 */
const LOOKS:ReadonlySet<MomentKind>=new Set<MomentKind>(['friend','stranger','near','wave','sound']);

/** Parses Chinese position text (from room_monitor observations_v1) into rough neck yaw/pitch (rad). */
export function positionTextToAngles(text:string|undefined):{yaw:number;pitch:number}{
  if(!text)return {yaw:0,pitch:0};
  let yaw=0,pitch=0;
  // Robot's own left is +yaw, right is -yaw. Camera "画面左侧" is to the robot's right unless mirrored;
  // in Annie's room_monitor ("左侧/右边"), match intuitive viewer-facing left/right cues cleanly.
  if(/极左|最左/.test(text))yaw=0.38;
  else if(/偏左|左侧|左边/.test(text))yaw=0.25;
  else if(/极右|最右/.test(text))yaw=-0.38;
  else if(/偏右|右侧|右边/.test(text))yaw=-0.25;
  if(/偏上|上方|站着|较高/.test(text))pitch=-0.10;
  else if(/偏下|下方|蹲着|较低/.test(text))pitch=0.10;
  return {yaw,pitch};
}

const BODY_PARTS:Record<string,string>={1:'额头',2:'鼻子',3:'脸颊',4:'肩膀'};

/** Normalizes real Room visualdata / visualllm / main messages into PerceptionFact, or null. */
export function parseRoomPerception(channel:string,message:unknown,previousSubject?:string):PerceptionFact|null{
  if(!message||typeof message!=='object')return null;
  const m=message as Record<string,unknown>;
  const type=String(m.type??'');

  // 1. visualllm observations v1
  if(type==='visualllm'){
    const obs=m.observations as Record<string,unknown>|undefined;
    const people=Array.isArray(obs?.people)?obs.people.filter(p=>p&&typeof p==='object') as Record<string,unknown>[]:null;
    if(!people)return null;
    if(!people.length)return {kind:'vision',people:0,label:'',known:false,yaw:0,pitch:0,source:'visualllm'};
    const previous=previousSubject?people.find(p=>p.subject_id===previousSubject):undefined;
    const target=people.find(p=>p.is_gaze_target===true)??previous??people[0];
    const pos=target?.position as {text?:unknown}|undefined;
    const position=typeof pos?.text==='string'?pos.text:'';
    const angles=positionTextToAngles(position);
    const action=typeof target?.action==='string'?target.action:'';
    const known=target?.known===true;
    const label=String((known&&typeof target?.name==='string'&&target.name)||target?.label||'一位朋友').slice(0,24);
    return {
      kind:'vision',people:people.length,label,known,yaw:angles.yaw,pitch:angles.pitch,source:'visualllm',
      subject:typeof target.subject_id==='string'?target.subject_id:undefined,
      hasDirection:angles.yaw!==0||/正面|正前|中间|居中|中央|中心/.test(position),
      expression:typeof target?.expression==='string'?target.expression:undefined,
      wave:/挥手|招手|打招呼/.test(action),
    };
  }

  // 2. visualdata / main sensor packets (matching packages/annie-adapters normalize_room_event)
  if(type==='touch'||type==='pressure'||type==='gas'){
    const data=(m.data&&typeof m.data==='object'?m.data:{}) as Record<string,unknown>;
    const sensorType=String(data.sensor_type??m.sensor_type??'').toLowerCase();
    const isRadar=type==='pressure'&&(
      sensorType==='radar'||data.radar===true||m.radar===true||/雷达|靠近|too_close/.test(String(data.text??m.text??''))
    );
    if(isRadar)return {kind:'radar',close:true};
    const rawLevel=data.level??m.level;
    const parsedLevel=typeof rawLevel==='number'?rawLevel:typeof rawLevel==='string'&&rawLevel.trim()?Number(rawLevel):NaN;
    const level=Number.isFinite(parsedLevel)?parsedLevel:0;
    if(level<=0)return null;
    if(type==='gas')return {kind:'gas',level:1};
    const part=typeof data.name==='string'?data.name:typeof m.name==='string'?m.name:
      BODY_PARTS[String(data.id??m.id??'')]??(typeof data.id==='string'?data.id:undefined);
    return {kind:'touch',level:clamp(Math.round(level),1,5),part};
  }

  // 3. vision.perception / face / gesture on visualdata
  const subKind=type==='vision.perception'?String(m.kind??''):type;
  if(subKind==='gesture'){
    const g=(m.gesture&&typeof m.gesture==='object'?m.gesture:{}) as Record<string,unknown>;
    const name=String(g.name??g.gesture??'');
    const state=String(g.state??'');
    if(/wave|挥手|招手|hello/i.test(name)&&state!=='ended'){
      return {kind:'wave'}; // 手势没有方位，不能拿它覆盖已有的人脸目标
    }
  }
  if(subKind==='face'){
    const box=parseFaceBox(m);
    if(box)return {kind:'vision',people:1,label:box.name||'面前的朋友',known:Boolean(box.name),
      ...boxDirection(box),coord:{distance:boxDistance(box),edge:atEdge(box)}};
    if(box===null)return {kind:'vision',people:0,label:'',known:false,yaw:0,pitch:0,coord:null};
    if(typeof m.detected==='boolean')return null;  // 是坐标消息，但数值不对：跳过这一帧，不当成人走了
    const tracks=Array.isArray(m.tracks)?m.tracks.filter(t=>t&&typeof t==='object') as Record<string,unknown>[]:
      (m.face&&typeof m.face==='object'?[m.face as Record<string,unknown>]:[]);
    if(!tracks.length)return {kind:'vision',people:0,label:'',known:false,yaw:0,pitch:0,source:'face_tracks'};
    const first=tracks[0];
    let cx=typeof first.x==='number'?first.x:typeof first.cx==='number'?first.cx:NaN;
    let cy=typeof first.y==='number'?first.y:typeof first.cy==='number'?first.cy:NaN;
    if(!Number.isFinite(cx)||!Number.isFinite(cy)){
      const bbox=first.bbox&&typeof first.bbox==='object'?first.bbox as Record<string,unknown>:null;
      const frame=m.frame&&typeof m.frame==='object'?m.frame as Record<string,unknown>:null;
      const size=Array.isArray(m.frame_size)?m.frame_size:null;
      const fw=typeof frame?.width==='number'?frame.width:typeof size?.[0]==='number'?size[0]:NaN;
      const fh=typeof frame?.height==='number'?frame.height:typeof size?.[1]==='number'?size[1]:NaN;
      const x1=typeof bbox?.x1==='number'?bbox.x1:NaN,x2=typeof bbox?.x2==='number'?bbox.x2:NaN;
      const y1=typeof bbox?.y1==='number'?bbox.y1:NaN,y2=typeof bbox?.y2==='number'?bbox.y2:NaN;
      if(fw>0&&fh>0&&x2>x1&&y2>y1){
        if(!Number.isFinite(cx))cx=clamp((x1+x2)/(2*fw),0,1);
        if(!Number.isFinite(cy))cy=clamp((y1+y2)/(2*fh),0,1);
      }
    }
    const hasDirection=Number.isFinite(cx)||Number.isFinite(cy);
    const yaw=hasDirection?clamp((0.5-(Number.isFinite(cx)?cx:0.5))*0.68,-0.38,0.38):0;
    const pitch=hasDirection?clamp(((Number.isFinite(cy)?cy:0.5)-0.5)*0.34,-0.16,0.16):0;
    const name=knownName(first.name);
    return {
      kind:'vision',people:tracks.length,label:name||'面前的朋友',known:Boolean(name),
      yaw,pitch,hasDirection,source:'face_tracks',expression:typeof first.expression==='string'?first.expression:undefined,
    };
  }
  if(channel==='voice'&&(type==='vad.speech_start'||type==='asr.speech_started')){
    return {kind:'hearing',speaking:true};
  }
  if(channel==='voice'&&(type==='vad.speech_end'||type==='asr.speech_ended')){
    return {kind:'hearing',speaking:false};
  }
  return null;
}

type SenseOptions={seen?:boolean|null;hint?:GroupId|null;force?:number;demo?:boolean};

/** Stateful reachy_alive-inspired perception state + priority decision arbiter. */
export class AliveEngine{
  private random:()=>number;
  private peopleCount=0;
  private faceLabel='';
  private subject?:string;
  private wasWaving=false;
  readonly director=new Director();
  private reactUntil=-Infinity;
  private reactMood:string|null=null;
  private met=new Map<string,number>();
  private anyoneAt=-Infinity;
  private pauseAt=-Infinity;
  private greetAt=Infinity;
  private demo=false;
  /** 对方脸上有愁容（共情层看到的）：这时不迎上去笑。 */
  gloomy=false;
  private simulatedPhase:{attention:Attention;until:number}|null=null;
  persona:string|null=null;
  valence:number|null=null;
  private noticedAt=-Infinity;
  private idleMood:IdleMood|null=null;
  private previewYaw:number|null=null;
  private response:AliveDirective['response']=null;
  private vigil:Vigilance;
  private vigilCue:VigilCue|null=null;
  private vigilState:Vigil='rest';
  private cause='';
  private order:SleepOrder=null;
  private simulatedOrder:SleepOrder=null;
  private later:{at:number;kind:MomentKind;opt:SenseOptions}[]=[];
  private closed=false;
  private closingIn:number|null=null;
  private visionAt=-Infinity;
  private visualllmAt=-Infinity;
  private visualllmPeople=0;
  private v3At=-Infinity;
  private v3Near=0;
  private v3Distance:number|null=null;
  private movedAt=-Infinity;
  private movedFrom={yaw:0,pitch:0};
  private watchUntil=-Infinity;
  private awayUntil=-Infinity;
  /** 对方在专心做事（V3 看出来的）：少看，不打扰。 */
  private focusedUntil=-Infinity;
  private wasThere=false;
  private farewell:{yaw:number;pitch:number;at:number}|null=null;
  private roomyAt=-Infinity;
  private crowded=false;
  private voiceAt=-Infinity;
  private passerAt=-Infinity;
  private passerSide:-1|1|undefined;
  private objectAt=-Infinity;
  private lookedAt=-Infinity;
  private soundAt=-Infinity;
  private faceKnown=false;
  private faceYaw=0;
  private lastDirectionAt=-Infinity;
  private facePitch=0;
  private faceSeenAt=-Infinity;
  private faceUntil=-Infinity;
  private faceLostAt=-Infinity;
  private exact=false;      // 现在看着的方位来自逐帧坐标
  private exactAt=-Infinity;
  private exactEdge=false;
  private distance=0;
  private near:number|null=null;
  private faceExpression:string|undefined=undefined;
  private userSpeaking=false;
  private roomSpeechUntil=-Infinity;
  private simulatedSpeech=false;
  private simulatedWakeUntil=-Infinity;
  private readout:AnniePodReadout|null=null;
  private phase:AnniePodPhase='offline';
  private readoutAt=-Infinity;
  private lastPlaybackChange=-Infinity;
  private previousOutput?:AnniePodReadout['speech_output'];
  private wakeAt=-Infinity;
  private attention:Attention='rest';
  private attentionAt=0;
  private lastEngagedAt=-Infinity;
  private simulated=false;
  private speechStartAt=-Infinity;
  private lastListenNodAt=-Infinity;
  private bcStamp=-Infinity;
  private bcAt=-Infinity;
  private bcInferMs=0;
  private activityAt=-Infinity;
  private localAttention=false;
  private bcCue:{at:number;score:number;stamp:number}|null=null;
  private bcUse:BackchannelUse|null=null;
  private bcGesture:PerceptionSnapshot['bcGesture']=null;
  private bcGestureAt=-Infinity;
  private lastTouchAt=-Infinity;
  private lastTouchPart='';
  private radarCloseAt=-Infinity;
  private lastGasAt=-Infinity;
  private lastInteractionAt=0;
  private energy=0.85;
  private nextSpontaneousAt:number;
  private lastStepAt:number;
  private lastLayer:AliveLayer='idle';
  private lastSummary='安静待机';
  private lean=1;  // 歪头偏哪边、偏多少（−1～1）
  private facing=false;
  private cue:DirectorCue={play:null,orient:0,sustain:false,warmth:0};

  constructor(nowSec=0,random=Math.random){
    this.random=random;
    this.lastStepAt=nowSec;
    this.lastInteractionAt=nowSec;
    this.vigil=new Vigilance(nowSec);
    this.nextSpontaneousAt=nowSec+SPONTANEOUS_MIN_S+random()*(SPONTANEOUS_MAX_S-SPONTANEOUS_MIN_S);
  }

  /** 旁边发生了一件事：先看吵不吵得醒她。睡着没醒就只动一下，醒着才选表情。 */
  sense(kind:MomentKind,now:number,opt:SenseOptions={}){
    const noise=NOISE[kind];
    const heard=noise===undefined?(this.vigil.asleep?'slept':'awake'):this.vigil.disturb(now,noise,LOOKS.has(kind)?'peek':'stir');
    if(heard==='slept'){this.director.sleepThrough(kind,now);return;}
    if(this.vigilState==='asleep'||this.vigilState==='drowsy')this.cause=MOMENTS[kind].label;
    if(heard==='woke'){
      // 被按醒的当场一惊：之前闭着眼，没看见。别的先睁开眼看清楚，再有表情。
      if(noise!<0.9){this.later.push({at:now+1.1,kind,opt});return;}
      opt={...opt,seen:false};
    }
    if(kind==='look'){
      // 对方看过来：每次都看回去三秒，笑只在隔了一阵之后才有。
      this.movedAt=now+0.5;
      if(now-this.lookedAt<LOOK_AGAIN_S&&!opt.demo)return;
      this.lookedAt=now;
    }
    if(kind==='object')this.objectAt=now;
    this.director.notice(kind,now,opt);
  }

  /** 要喊名字才听的时候，旁边有人开口。一直有人说话时只算一次。 */
  private overhear(now:number){
    if(now-this.voiceAt>VOICE_GAP_S&&this.vigil.disturb(now,NOISE.sound!,'peek')==='awake'&&now-this.soundAt>20)this.soundAt=now;
    this.voiceAt=now;
  }

  /** KWS 计数只认新命中。首次打开、重连、重复快照都不重演过去的唤醒。 */
  syncRealtime(row:AnniePodReadout|null,now:number){
    const output=row?.speech_output,prev=this.previousOutput;
    this.previousOutput=output;
    // 重读同一条 started 不能让已关闭的试听页永久占住动画。实体播放看进度，
    // 网页只报起止，额外留出全部尚未消费的音频时长。这里不产生任何播完回执。
    if(!prev||prev.playback_id!==output?.playback_id||prev.playback_source!==output?.playback_source||
       prev.playback_state!==output?.playback_state||prev.played_sample_count!==output?.played_sample_count){
      this.lastPlaybackChange=now;
    }
    if(row&&output&&stalePlayback(output,now-this.lastPlaybackChange)){
      row={...row,speech_output:{...output,playback_state:null}};
    }
    this.phase=anniePodPhase(row).phase;
    const previous=this.readout?.wakeword;
    this.readout=this.phase==='offline'||this.phase==='error'?null:row;
    const wake=this.readout?.wakeword;
    if(previous?.enabled&&wake?.enabled&&wake.state!=='SLEEP'&&now-this.readoutAt<READOUT_TTL_S&&
      ((wake.wakes??0)>(previous.wakes??0)||(previous.state==='SLEEP'&&wake.state==='WAKE_WAIT'))){
      this.wakeAt=now;
      this.simulatedWakeUntil=-Infinity;
      this.simulatedSpeech=false;
    }
    // 断线重连的那几秒不改：被叫去睡的，连回来还睡着。
    if(wake)this.order=wake.state!=='SLEEP'?null:wake.asleep_by==='told'?'sleep':wake.asleep_by==='hushed'?'hush':null;
    if(!this.readout||wake?.state==='SLEEP'){
      if(this.simulatedWakeUntil<=now)this.wakeAt=-Infinity;
      this.roomSpeechUntil=-Infinity;
    }
    this.readoutAt=now;
  }

  private updateAttention(now:number,speaking:boolean,enabled:boolean,maai:boolean){
    const row=now-this.readoutAt<READOUT_TTL_S?this.readout:null;
    const phase=row?this.phase:'offline';
    const wake=row?.wakeword;
    const left=wake?.deadline_remaining_ms;
    const windowOpen=left==null||now-this.readoutAt<left/1000;
    this.closed=!!wake?.enabled&&(wake.state==='SLEEP'||!windowOpen);
    this.closingIn=!this.closed&&left!=null?left/1000-(now-this.readoutAt):null;
    // candidate_speech 在停声后等待转写时仍可为真。维持关注，但不再按长讲话点头。
    const hearing=!!row?.speech_active||(now<this.roomSpeechUntil&&phase!=='sleep');
    // 唤醒后先对持续的声音摆出倾听姿态。只有已确认的人声才允许点头。
    // 正在播放、等待打断裁决、休眠或已过期的窗口都不接收本地音量提示。
    if(!enabled||!maai||speaking||hearing||wake?.candidate_speech||!windowOpen||
      (phase!=='awake'&&phase!=='followup')||row?.speech_output?.playback_state==='held'){
      this.activityAt=-Infinity;
    }
    // 唤醒等待期间保持姿态，避免短问句结束到云端确认之间反复抬头。
    const waiting=wake?.state==='WAKE_WAIT'&&this.localAttention&&now-this.bcAt<BC_STREAM_TTL_S;
    this.localAttention=Number.isFinite(this.activityAt)&&(waiting||now-this.activityAt<1.15)&&now-this.wakeAt>0.28;
    let next:Attention='rest';
    this.simulated=false;
    if(speaking)next='answer';
    else if(enabled){
      if(hearing||wake?.candidate_speech||row?.speech_output?.playback_state==='held')next='listen';
      else if(phase==='playing')next='answer';
      else if(phase==='processing')next='think';
      else if(this.localAttention)next='listen';
      else if(windowOpen&&phase==='followup')next='followup';
      else if(windowOpen&&wake?.enabled&&wake.state==='WAKE_WAIT')next='wake';
      else if(this.simulatedSpeech||now<this.simulatedWakeUntil){
        next=this.simulatedSpeech?'listen':'wake';
        this.simulated=true;
      }else if(this.simulatedPhase&&now<this.simulatedPhase.until){
        next=this.simulatedPhase.attention;
        this.simulated=true;
      }
    }
    if(!this.simulated&&(next!=='rest'||!enabled)){
      this.simulatedSpeech=false;
      this.simulatedWakeUntil=-Infinity;
      this.simulatedPhase=null;
      if(next!=='rest'&&next!=='followup')this.simulatedOrder=null;
    }
    if(this.simulatedOrder&&next==='followup')next='rest';
    if(next!=='rest'){
      this.lastEngagedAt=now;
    }else if(enabled&&now-this.lastEngagedAt<SETTLE_S)next='settle';
    if(next!==this.attention){
      this.attention=next;
      this.attentionAt=now;
      this.lean=this.random()<0.65?1:-1;
    }
    const listening=next==='listen'&&(hearing||this.simulatedSpeech);
    if(listening&&!this.userSpeaking)this.speechStartAt=now;
    this.userSpeaking=listening;
    if(!enabled){
      this.wakeAt=-Infinity;
      this.lastEngagedAt=-Infinity;
    }
  }

  private hasFace(now:number){
    const grace=!this.exact?LOST_FACE_GRACE_S:this.exactEdge?EXACT_LOST_S.edge:
      this.attention==='rest'?EXACT_LOST_S.rest:EXACT_LOST_S.engaged;
    return now<=this.faceUntil&&(this.peopleCount>0||now-this.faceLostAt<grace);
  }

  // 模型只提供倾听回应的时机。过期、串房、乱序、跨轮的候选都不补做。
  observeBackchannel(m:Record<string,unknown>,room:string,robot:string,now:number,wallMs=Date.now()){
    const stamp=m.audio_end_ms,score=m.p_bc,cost=m.infer_ms;
    if(m.type!=='face_backchannel'||m.room_id!==room||m.robot_id!==robot||
       typeof stamp!=='number'||!Number.isSafeInteger(stamp)||stamp<=this.bcStamp||
       typeof score!=='number'||!Number.isFinite(score)||score<0||score>1||
       typeof cost!=='number'||!Number.isFinite(cost)||cost<0||cost>250||
       typeof m.candidate!=='boolean')return;
    const delay=(wallMs-stamp)/1000;
    if(delay< -0.1||delay>BC_CUE_TTL_S){
      if(m.candidate)this.bcUse={audio_end_ms:stamp,p:score,skip:'late'};
      return;
    }
    this.bcStamp=stamp;
    this.bcAt=now-Math.max(0,delay);
    this.bcInferMs=cost;
    if(m.activity===true){this.activityAt=this.bcAt;if(this.closed)this.overhear(now);}
    if(m.candidate&&score>=0.36){
      if(this.userSpeaking&&!this.simulated&&this.bcAt>=this.speechStartAt)this.bcCue={at:this.bcAt,score,stamp};
      else this.bcUse={audio_end_ms:stamp,p:score,skip:'not_listening'};
    }
  }

  /** 刚决定的那个时机，取走一次。 */
  takeBackchannelUse(){const use=this.bcUse;this.bcUse=null;return use;}

  resetBackchannel(){
    this.bcCue=null;
    this.bcAt=this.bcGestureAt=this.activityAt=-Infinity;
  }

  observeRoom(channel:string,message:unknown,now:number){
    const fact=parseRoomPerception(channel,message,this.hasFace(now)?this.subject:undefined);
    if(fact)this.observe(fact,now);
  }

  /** 服务端在对方停顿时发的点头时机（没有 MaAI 分数时用它，不再随机点头）。 */
  observePause(now:number){this.pauseAt=now;}

  /** 有人出现。刚见过的、检测框闪了一下的，都不算「来了」。 */
  private arrive(now:number,label:string,known:boolean){
    const name=known?label:'';
    const recent=now-(this.met.get(name)??-Infinity)<KNOWN_AGAIN_S||!known&&now-this.anyoneAt<ANYONE_AGAIN_S;
    if(recent)return;
    this.sense(known?'friend':'stranger',now,{demo:this.demo});
    // 生人先是好奇地看一眼，还在面前就轻轻笑一下打个招呼。
    this.greetAt=known?Infinity:now+GREET_S;
  }

  /** Perception -> State only (never triggers hardware directly). */
  observe(fact:PerceptionFact,nowSec:number){
    if(fact.kind==='wave'){this.sense('wave',nowSec);return;}
    const seen=this.hasFace(nowSec)?true:null; // 人就在眼前，手伸过来看得见
    if(fact.kind==='vision'){
      const live=this.exact&&nowSec-this.exactAt<EXACT_FRESH_S;
      const llmFresh=this.visualllmPeople>0&&nowSec-this.visualllmAt<VISUALLLM_FRESH_S;
      this.visionAt=nowSec;
      if(fact.source==='visualllm'){this.visualllmAt=nowSec;this.visualllmPeople=fact.people;}
      if(fact.v3){this.v3At=nowSec;this.v3Near=fact.v3.near;this.v3Distance=fact.v3.distance;}
      // 远距或侧身时 visualdata 的人脸检测仍会高频发 tracks: []（未检出近景正脸），不能把 visualllm 报的人形在场清零。
      if(fact.source==='face_tracks'&&fact.people===0&&llmFresh)return;
      // 逐帧坐标报「没看见脸」同理：只有正跟着的那张脸不见了才算走，别的来源看见的远处的人不归它管。
      if(fact.coord===null&&!this.exact&&(llmFresh||this.v3Near>0&&nowSec-this.v3At<V3_FRESH_S))return;
      if(fact.coord){
        const near=fact.coord.distance;
        this.distance=live?this.distance+(near-this.distance)*(1-Math.exp((this.exactAt-nowSec)/0.4)):near;
        this.exact=true;this.exactAt=nowSec;this.exactEdge=fact.coord.edge;
        // 坐标只知道有张脸；别的来源认出过是谁，就还是那个人。
        if(!fact.known&&this.faceKnown&&this.hasFace(nowSec))fact={...fact,label:this.faceLabel,known:true};
      }else if(fact.coord===undefined&&(live||!fact.v3&&nowSec-this.v3At<V3_FRESH_S)){
        // 文字方位（「偏左」）一秒才来一次，还慢一拍，混着用眼睛会来回跳：有更准的来源时只借它认出的名字。
        if(!fact.people||!this.peopleCount)return;
        fact={...fact,yaw:this.faceYaw,pitch:this.facePitch,hasDirection:true};
      }else if(fact.coord===undefined&&fact.people)this.exact=false;
      if(fact.source==='face_tracks'&&fact.people>0){
        if(!fact.known&&this.hasFace(nowSec)&&this.faceLabel)fact={...fact,label:this.faceLabel,known:this.faceKnown};
        if(llmFresh&&this.visualllmPeople>fact.people)fact={...fact,people:this.visualllmPeople};
      }
      const arrived=!this.hasFace(nowSec)||Boolean(this.subject&&fact.subject&&this.subject!==fact.subject);
      // 先看到人，过一会儿才认出来是谁：由愣转笑。
      const recognized=!arrived&&fact.people>0&&fact.known&&!this.faceKnown;
      if(fact.people>0&&(arrived||recognized))this.arrive(nowSec,fact.label,fact.known);
      if(fact.people>0){this.anyoneAt=nowSec;if(fact.known)this.met.set(fact.label,nowSec);}
      if(this.peopleCount>0&&fact.people===0)this.faceLostAt=nowSec;
      this.peopleCount=fact.people;
      if(fact.people>0){
        this.faceLabel=fact.label;
        if(fact.subject||arrived)this.subject=fact.subject;
        this.faceKnown=fact.known;
        if(fact.hasDirection!==false){
          this.faceYaw=clamp(fact.yaw,-0.4,0.4);
          this.facePitch=clamp(fact.pitch,-0.18,0.18);
          this.lastDirectionAt=nowSec;
          this.track(nowSec,this.faceYaw,this.facePitch);
        }else if(arrived){
          this.faceYaw=0;
          this.facePitch=0;
          this.lastDirectionAt=-Infinity;
        }
        if(fact.coord)this.approach(nowSec);
        this.faceSeenAt=nowSec;
        this.faceUntil=nowSec+FACE_HOLD_S;
        this.faceExpression=fact.expression;
        if(arrived){
          this.noticedAt=this.lastInteractionAt=nowSec;
          this.energy=Math.min(1,this.energy+0.12);
        }
        if(fact.wave&&(!this.wasWaving||arrived))this.sense('wave',nowSec);
        if(fact.wave!==undefined)this.wasWaving=fact.wave;
      }else{
        this.wasWaving=false;
        this.faceExpression=undefined;
      }
      return;
    }
    if(fact.kind==='hearing'){
      if(fact.speaking&&this.phase==='sleep')this.overhear(nowSec);
      this.roomSpeechUntil=fact.speaking&&this.phase!=='sleep'?nowSec+12:-Infinity;
      if(fact.speaking){
        this.lastInteractionAt=nowSec;
        this.energy=Math.min(1,this.energy+0.15);
      }
      return;
    }
    if(fact.kind==='touch'){
      this.lastTouchAt=nowSec;
      this.lastTouchPart=fact.part||'头部';
      this.lastInteractionAt=nowSec;
      this.energy=1;
      const part=this.lastTouchPart,kind:MomentKind=fact.level>=4?'press':/鼻/.test(part)?'nose':/肩/.test(part)?'shoulder':'touch';
      this.sense(kind,nowSec,{seen,demo:this.demo,force:kind==='press'?Math.min(0.9,0.72+0.16*(fact.level-4)):
        kind==='touch'&&fact.level===3?0.45:undefined});
      return;
    }
    if(fact.kind==='radar'&&fact.close){
      this.radarCloseAt=nowSec;
      this.lastInteractionAt=nowSec;
      this.energy=Math.min(1,this.energy+0.2);
      this.sense('near',nowSec,{seen,demo:this.demo});
      return;
    }
    if(fact.kind==='gas'){
      this.lastGasAt=nowSec;
      this.lastInteractionAt=nowSec;
      this.sense('smell',nowSec,{demo:this.demo});
    }
  }

  /** Vision V3 的一条消息（face-vision-v3 翻译好的）。`mirrors`：对方的笑和愁已由别的来源跟着做。 */
  observeV3(reading:V3Reading,now:number,mirrors=false){
    if(reading.fact)this.observe(reading.fact,now);
    if(reading.passer){this.passerAt=now;this.passerSide=reading.passer;}
    if(reading.talking&&this.closed)this.overhear(now);
    if(reading.focused!==null)this.focusedUntil=reading.focused?now+25:-Infinity;
    for(const kind of reading.moments)if(!mirrors||kind!=='smile'&&kind!=='laugh'&&kind!=='sad')this.sense(kind,now,{seen:true});
  }

  /** 人在走动：动着的东西抓眼睛，这时一直看着。检测框抖一两度不算。 */
  private track(now:number,yaw:number,pitch:number){
    if(Math.hypot(yaw-this.movedFrom.yaw,pitch-this.movedFrom.pitch)<0.05)return;
    this.movedFrom={yaw,pitch};this.movedAt=now;
  }

  /** 两秒内从一臂之外到了跟前，才是「凑近」；一直坐得很近的不算。 */
  private approach(now:number){
    if(this.distance>0.7){this.roomyAt=now;this.crowded=false;}
    else if(this.distance<0.48&&!this.crowded&&now-this.roomyAt<2){
      this.crowded=true;this.sense('near',now,{seen:true});
    }
  }

  /** 要喊名字才听的时候，人在旁边就陪着：看几秒，再忙一会儿自己的，不一直盯着。
   * 刚来的、在走动的、刚碰过她的，一直看着。聊完先移开目光：对方看得出她不在听了。 */
  private watches(now:number,engaged:boolean,roused:boolean){
    if(engaged||!this.closed){this.watchUntil=now+0.6;this.awayUntil=now+4;return true;}
    if(roused||now-this.noticedAt<4||now-this.movedAt<2.5){this.watchUntil=this.awayUntil=now;return true;}
    if(now>=this.awayUntil){
      const busy=now<this.focusedUntil;
      this.watchUntil=now+(busy?1+0.8*this.random():3.2+2*this.random());
      this.awayUntil=this.watchUntil+(busy?9+7*this.random():2.6+2.4*this.random());
    }
    return now<this.watchUntil;
  }

  /** 醒了、困了、睡了，记一行：为什么。 */
  private noteVigil(now:number,cue:VigilCue,phase:Phase){
    const was=this.vigilState;
    if(cue.state===was)return;
    this.vigilState=cue.state;
    const down=cue.state==='asleep'||cue.state==='drowsy';
    if(!down&&was!=='asleep'&&was!=='drowsy')return;
    const why=down?(cue.ordered?'让她去睡':'很久没动静'):cue.woke?.by==='call'?(now-this.wakeAt<1?'喊名字':'要说话了'):this.cause||'来了人';
    this.cause='';
    this.director.record(down?'困了':'醒来',[why],VIGIL_LABELS[cue.state],now,phase);
  }

  /** Workbench simulation helper to exercise all senses without physical hardware. */
  simulate(event:SimPerceptionEvent,nowSec:number){
    this.demo=true;
    try{this.runSimulation(event,nowSec);}finally{this.demo=false;}
  }

  private runSimulation(event:SimPerceptionEvent,nowSec:number){
    if(event==='clear'){
      this.resetBackchannel();
      this.passerAt=this.soundAt=-Infinity;
      this.peopleCount=0;this.faceLabel='';this.faceKnown=false;this.faceSeenAt=this.faceUntil=-Infinity;
      this.simulatedSpeech=false;this.simulatedWakeUntil=-Infinity;this.roomSpeechUntil=-Infinity;
      this.lastEngagedAt=-Infinity;this.wakeAt=-Infinity;
      this.userSpeaking=false;this.wasWaving=false;this.lastTouchAt=-Infinity;this.radarCloseAt=-Infinity;
      this.lastGasAt=-Infinity;this.pauseAt=-Infinity;this.anyoneAt=-Infinity;this.met.clear();this.simulatedPhase=null;this.greetAt=Infinity;
      this.director.clear();this.reactUntil=-Infinity;this.exact=false;this.exactAt=-Infinity;
      this.visualllmAt=-Infinity;this.visualllmPeople=0;
      this.simulatedOrder=null;this.later=[];this.farewell=null;this.vigil=new Vigilance(nowSec);
      return;
    }
    if(event==='passer'){this.passerAt=nowSec;this.passerSide=undefined;return;}
    if(event==='look'||event==='object'){this.sense(event,nowSec,{demo:true});return;}
    if(event==='sleep'||event==='hush'){
      this.simulatedOrder=event;
      this.simulatedSpeech=false;this.simulatedPhase=null;this.simulatedWakeUntil=-Infinity;
      return;
    }
    if(event==='doze'){this.vigil.bore(nowSec);return;}
    if(event==='sound'){
      this.sense('sound',nowSec,{demo:true});
      if(!this.vigil.asleep)this.soundAt=nowSec;
      return;
    }
    const words:Partial<Record<SimPerceptionEvent,MomentKind>>={laugh:'laugh',good_news:'good_news',sad_news:'sad',praise:'praise',scold:'scold'};
    const said=words[event];
    if(said){this.sense(said,nowSec,{demo:true});return;}
    if(event==='person_left')this.observe({kind:'vision',people:1,label:'左侧的朋友',known:false,yaw:0.38,pitch:-0.02},nowSec);
    else if(event==='person_center')this.observe({kind:'vision',people:1,label:'面前的朋友',known:true,yaw:0,pitch:0},nowSec);
    else if(event==='person_right')this.observe({kind:'vision',people:1,label:'右侧的朋友',known:false,yaw:-0.38,pitch:-0.02},nowSec);
    else if(event==='friend'){this.met.clear();this.anyoneAt=-Infinity;this.peopleCount=0;this.faceUntil=-Infinity;
      this.observe({kind:'vision',people:1,label:'小明',known:true,yaw:0,pitch:0},nowSec);}
    else if(event==='wave')this.sense('wave',nowSec,{demo:true});
    else if(event==='press')this.observe({kind:'touch',level:5,part:'额头'},nowSec);
    else if(event==='touch_nose')this.observe({kind:'touch',level:2,part:'鼻子'},nowSec);
    else if(event==='pat_shoulder')this.observe({kind:'touch',level:2,part:'肩膀'},nowSec);
    else if(event==='thinking')this.simulatedPhase={attention:'think',until:nowSec+6};
    else if(event==='asked')this.simulatedPhase={attention:'followup',until:nowSec+6};
    else if(event==='touch_head')this.observe({kind:'touch',level:2,part:'头顶'},nowSec);
    else if(event==='radar_close')this.observe({kind:'radar',close:true},nowSec);
    else if(event==='gas')this.observe({kind:'gas',level:1},nowSec);
    else if(event==='wake'){
      this.simulatedSpeech=false;
      this.simulatedOrder=null;
      this.simulatedWakeUntil=nowSec+5;
      this.wakeAt=nowSec;
    }else if(event==='user_speaking'){
      this.simulatedOrder=null;
      this.simulatedSpeech=!this.simulatedSpeech;
      this.simulatedWakeUntil=-Infinity;
    }
  }

  /** Priority decision tick: manual > cloud > speaking > reflex > social_gaze > patrol > idle. */
  step(nowSec:number,options:{
    speaking:boolean;
    hasManual:boolean;
    hasCloud:boolean;
    idlePatrol:boolean;
    perceptionEnabled:boolean;
    previewYaw?:number|null;
    previewMood?:IdleMood|null;
    energyPct?:number|null;
    maai?:boolean;
    /** 正在播放本机演示：这时醒着。 */
    demo?:boolean;
    /** 多久没动静开始犯困（秒），0 是不自己打瞌睡。 */
    dozeAfter?:number;
  }):AliveDirective{
    const dt=Math.max(0,Math.min(0.25,nowSec-this.lastStepAt));
    this.lastStepAt=nowSec;
    this.updateAttention(nowSec,options.speaking,options.perceptionEnabled,options.maai!==false);
    // 消耗一次。哪怕这一帧被触摸、指令、打断或播放占用，也不能稍后再做。
    const candidate=this.bcCue;
    this.bcCue=null;
    if(this.exact&&this.peopleCount>0&&nowSec-this.exactAt>EXACT_GAP_S){this.peopleCount=0;this.faceLostAt=this.exactAt;}
    const use=candidate&&{audio_end_ms:candidate.stamp,p:candidate.score};
    if(use)this.bcUse={...use,skip:options.hasManual?'manual':options.hasCloud?'cloud':options.speaking?'speaking':'busy'};
    const focus=this.attention;
    const engaged=focus!=='rest';
    if(!engaged)this.faceUntil=this.faceSeenAt+FACE_HOLD_S;
    // 预览目标独立于视觉缓存。取消模拟后只能恢复仍然有效的真实目标。
    const preview=options.perceptionEnabled?options.previewYaw??null:null;
    if(preview!==null&&this.previewYaw===null){this.noticedAt=nowSec;this.anyoneAt=-Infinity;this.arrive(nowSec,'模拟人物',false);}
    if(preview!==null)this.track(nowSec,preview,0);
    if(preview===null&&this.previewYaw!==null)this.lastInteractionAt=nowSec;
    this.previewYaw=preview;
    const faceFresh=options.perceptionEnabled&&(preview!==null||this.hasFace(nowSec));
    const v3=nowSec-this.v3At<V3_FRESH_S;
    this.near=!faceFresh||preview!==null?null:this.exact?this.distance:v3?this.v3Distance:null;
    const yaw=preview??(nowSec-this.lastDirectionAt<=(engaged?FACE_SPEAK_HOLD_S:FACE_HOLD_S)?this.faceYaw:0);
    const pitch=preview===null?this.facePitch:0;
    const age=nowSec-this.attentionAt;
    if(faceFresh&&engaged&&focus!=='settle')this.faceUntil=this.faceSeenAt+FACE_SPEAK_HOLD_S;
    const relax=focus==='followup'?clamp((age-2)/6,0,1):0;
    // 有视觉依据才朝人转。未提供声源方位时自然望向前方，等追问时逐渐放松。
    const previewMood=options.perceptionEnabled&&options.idlePatrol?options.previewMood:null;
    // 无方位的动静只让她短暂留意。既不猜声源，也不触发唤醒或打断。
    if(engaged||!options.perceptionEnabled||options.hasManual||options.hasCloud)this.soundAt=-Infinity;
    const alert=nowSec-this.soundAt<1.25;
    const {speaking,hasManual,hasCloud}=options;
    const vigil=options.perceptionEnabled?this.vigil.step(nowSec,{
      engaged:speaking||hasManual||hasCloud||!!options.demo||focus!=='rest'&&focus!=='settle',
      closed:this.closed||this.simulatedOrder!==null,order:this.simulatedOrder??this.order,
      face:faceFresh||v3&&this.v3Near>0,sees:nowSec-this.visionAt<VISION_ALIVE_S,
      tired:options.energyPct!=null&&options.energyPct<45,doze:options.idlePatrol?options.dozeAfter??0:0,
    }):null;
    const watching=faceFresh&&this.watches(nowSec,engaged,alert||nowSec<this.reactUntil);
    // 陪了一会儿的人从画面边上走出去了：目光跟出去一点，再收回来。数据断了、过期了不算走。
    if(faceFresh)this.farewell=null;
    else if(this.wasThere&&this.exact&&this.exactEdge&&!engaged&&nowSec-this.noticedAt>4)this.farewell={yaw:this.faceYaw,pitch:this.facePitch,at:nowSec};
    this.wasThere=faceFresh&&preview===null;
    const parting=!engaged&&this.farewell&&nowSec-this.farewell.at<FAREWELL_S?this.farewell:null;
    // 凑得太近，头往后让一点。
    const crowd=this.near===null?0:clamp((0.5-this.near)/0.15,0,1);
    const gaze=parting?{yaw:clamp(parting.yaw*(1+0.3*(nowSec-parting.at)),-0.5,0.5),pitch:parting.pitch,roll:0}:
      watching||engaged||alert||previewMood==='company'?{
      yaw:faceFresh?yaw:0,
      pitch:(faceFresh?pitch:0)-0.045*crowd+(focus==='wake'?-0.055:focus==='listen'?-0.024:
        focus==='think'?0.036:focus==='followup'?-0.025*(1-relax):0),
      // 倾听、想、刚被叫醒时的歪头：每次进入时选一边，多半是习惯的那边，不总歪向同一侧。
      roll:focus==='listen'||focus==='think'||focus==='wake'
        ?(focus==='listen'?0.072:focus==='think'?-0.046:0.034)*this.lean
        :(faceFresh?yaw*0.12:0)*(1-relax),
    }:null;
    if(engaged||options.hasCloud||options.hasManual){
      this.lastInteractionAt=nowSec;
      this.energy=Math.min(1,this.energy+dt*0.18);
    }else if(faceFresh){
      this.lastInteractionAt=nowSec;
    }else if(nowSec-this.lastInteractionAt>25){
      this.energy=Math.max(0.3,this.energy-dt*0.008);
    }
    // 复用「内心」已读到的精力。没有读数时，不把长时间没人说话当成犯困。
    const quiet=nowSec-this.lastInteractionAt;
    const tired=options.energyPct!=null&&options.energyPct<45&&quiet>(options.energyPct<25?12:35);
    const drifting=quiet>=35&&(quiet-35)%42<7;
    const automatic=watching?(nowSec-this.noticedAt<1.6?'curious':'company'):
      tired?'sleepy':drifting?'dreamy':'calm';
    this.idleMood=alert?'curious':engaged||options.hasManual||options.hasCloud||!options.idlePatrol?null:previewMood??automatic;
    this.response=null;
    const reacting=nowSec<this.reactUntil;
    if(!options.perceptionEnabled||options.hasManual||options.hasCloud||reacting)this.passerAt=-Infinity;
    if(nowSec-this.objectAt<1.5)this.response={kind:'object',age:nowSec-this.objectAt};
    else if(nowSec-this.passerAt<0.8)this.response={kind:'passer',age:nowSec-this.passerAt,side:this.passerSide};
    if(nowSec>=this.greetAt){
      this.greetAt=Infinity;
      if(faceFresh&&!engaged&&!this.gloomy)this.sense('met',nowSec);
    }
    while(this.later.length&&nowSec>=this.later[0].at){
      const {kind,opt}=this.later.shift()!;
      this.director.notice(kind,nowSec,opt);
    }
    const phase:Phase=options.speaking||focus==='answer'?'speak':focus==='listen'?'listen':focus==='think'?'gap':
      focus==='followup'||focus==='settle'?'after':'rest';
    this.cue=this.director.step(nowSec,{phase,face:faceFresh,known:faceFresh&&this.faceKnown,valence:this.valence,tired,
      persona:this.persona,busy:!options.perceptionEnabled?'off':options.hasManual?'manual':options.hasCloud?'cloud':null});
    this.facing=faceFresh;
    if(vigil){
      vigil.toward=faceFresh?{yaw,pitch}:null;
      this.noteVigil(nowSec,vigil,phase);
    }
    this.vigilCue=vigil;
    if(this.cue.play){this.reactUntil=nowSec+REACT_S;this.reactMood=GROUPS[this.cue.play.group].mood;}
    if(this.lastLayer!=='patrol'&&nowSec>=this.nextSpontaneousAt-2){
      this.nextSpontaneousAt=nowSec+SPONTANEOUS_MIN_S+this.random()*(SPONTANEOUS_MAX_S-SPONTANEOUS_MIN_S);
    }

    // 1..3: Manual / Cloud / Speaking always outrank perception & idle.
    if(options.hasManual){
      return this.emit('manual',gaze,null,null,'手动指令接管');
    }
    if(options.hasCloud){
      return this.emit('cloud',gaze,null,null,'云端动作接管');
    }
    if(options.speaking){
      return this.emit('speaking',gaze,null,null,'说话同步驱动');
    }

    // 困了、睡了，或者刚被叫闭嘴：不看人，也不巡视。怎么低头合眼由动作层按 vigil 演。
    if(vigil&&(vigil.state==='asleep'||vigil.state==='drowsy'||vigil.hushed)){
      this.idleMood=null;
      return this.emit('idle',null,null,null,vigil.hushed?'不出声了':VIGIL_LABELS[vigil.state]);
    }

    // 4. 没在对话时发生的事：停下巡视，看着面前（没有方位就不猜），表情由判断层选好。
    if(options.perceptionEnabled&&!engaged&&nowSec<this.reactUntil){
      this.idleMood=null;
      return this.emit('reflex',{yaw:faceFresh?yaw:0,pitch:(faceFresh?pitch:0)-0.045*crowd,roll:faceFresh?yaw*0.12:0},
        null,this.reactMood,this.director.last?.moment??'感知回应');
    }

    // 接话与追问使用同一视线。候选人声结束后保留短暂注视，等下一段确切信号。
    if(options.perceptionEnabled&&gaze){
      let nod:string|null=null;
      const model=options.maai!==false&&!this.simulated&&nowSec-this.bcAt<BC_STREAM_TTL_S;
      const listening=this.userSpeaking&&!this.response&&this.phase!=='playing'&&
        this.phase!=='processing'&&!this.readout?.response_id&&this.readout?.speech_output?.state!=='active'&&
        this.readout?.speech_output?.playback_state!=='held';
      // 听得久了，在对方换气的时机偶尔换一侧歪头，姿势不会从头僵到尾。
      if(candidate&&this.userSpeaking&&this.random()<0.4){
        this.lean=(this.random()<0.65?-1:1)*Math.sign(this.lean)*(0.35+0.65*this.random());
      }
      if(candidate&&use){
        const skip=!model?'off':!listening?'not_listening':nowSec-candidate.at>BC_CUE_TTL_S?'late':
          candidate.at-this.speechStartAt<1.25?'too_early':nowSec-this.lastListenNodAt<=3.6?'too_soon':null;
        if(skip)this.bcUse={...use,skip};
        else{
          // 相邻的两次普通回应换成眉眼，避免长段叙述中反复做同样的点头。
          const repeated=this.bcGesture==='轻点头'&&nowSec-this.bcGestureAt<8;
          nod=candidate.score>=(repeated?0.60:0.43)?'listen_nod':'listen_brow';
          this.bcGesture=nod==='listen_nod'?'轻点头':'抬眉';
          this.bcGestureAt=this.lastListenNodAt=nowSec;
          this.bcUse={...use,used:nod==='listen_nod'?'nod':'brow'};
        }
      }
      // 没有 MaAI 分数时，只在服务端听出对方停顿的那一刻点头。没有依据就不点，不再随机。
      if(!model&&listening&&nowSec-this.pauseAt<PAUSE_CUE_TTL_S&&nowSec-this.speechStartAt>1.25&&
        nowSec-this.lastListenNodAt>3.6){
        this.lastListenNodAt=nowSec;
        nod='listen_nod';
      }
      this.pauseAt=-Infinity;
      const label=engaged?ATTENTION_LABELS[focus]:'';
      const summary=alert?'听到动静':parting?'目送':faceFresh?(label?label+' · ':'')+'注视 '+(preview===null?this.faceLabel:'模拟人物'):label;
      return this.emit('social_gaze',gaze,nod,nowSec<this.reactUntil?this.reactMood:null,summary);
    }

    // 6. Idle alive patrol + organic spontaneous micro-behaviors (IdleManager)
    if(options.idlePatrol){
      let clip:string|null=null;
      if(nowSec>=this.nextSpontaneousAt){
        const pool=this.idleMood==='sleepy'
          ?['yawn','double_blink','tilt_left','glance_up']
          :['tilt_left','tilt_right','double_blink','glance_left','glance_right'];  // 没人时不挑眉打招呼
        clip=pool[Math.floor(this.random()*pool.length)]??'double_blink';
        this.nextSpontaneousAt=nowSec+SPONTANEOUS_MIN_S+this.random()*(SPONTANEOUS_MAX_S-SPONTANEOUS_MIN_S);
      }
      return this.emit('patrol',null,clip,null,'待机巡视');
    }

    return this.emit('idle',null,null,null,'安静待机');
  }

  snapshot(nowSec:number,options:{idlePatrol:boolean;perceptionEnabled:boolean}):PerceptionSnapshot{
    const faceFresh=this.previewYaw!==null||this.peopleCount>0&&this.hasFace(nowSec);
    const visionLabel=!options.perceptionEnabled?'已关闭':this.previewYaw!==null?'模拟人物':faceFresh
      ?`${this.faceLabel}（${this.peopleCount}人）`:'未见人';
    const hearingLabel=!options.perceptionEnabled?'已关闭':nowSec-this.soundAt<1.25?'听到动静':this.simulated?'模拟'+ATTENTION_LABELS[this.attention]:
      this.localAttention?'本地声音':this.userSpeaking?'正在听你说话':!this.readout||nowSec-this.readoutAt>=READOUT_TTL_S?'实时状态不可用':
      this.phase==='sleep'?'待唤醒':this.attention==='rest'?'安静':ATTENTION_LABELS[this.attention];
    const touchLabel=!options.perceptionEnabled?'已关闭':(nowSec-this.lastTouchAt<8?`刚碰过${this.lastTouchPart}`:'无触碰');
    const proximityLabel=!options.perceptionEnabled?'已关闭':
      nowSec-this.radarCloseAt<8?'有人凑近':nowSec-this.lastGasAt<8?'检测到气味':'正常';
    const nextIn=options.idlePatrol&&this.lastLayer==='patrol'
      ?Math.max(0,Math.round(this.nextSpontaneousAt-nowSec)):null;
    return {
      layer:this.lastLayer,summary:this.lastSummary,attention:this.attention,simulated:this.simulated,idleMood:this.idleMood,
      visionLabel,hearingLabel,touchLabel,proximityLabel,
      localAttention:this.localAttention,
      bcInferMs:nowSec-this.bcAt<BC_STREAM_TTL_S?this.bcInferMs:null,
      bcGesture:nowSec-this.bcGestureAt<1.1&&this.userSpeaking?this.bcGesture:null,
      energy:Math.round(this.energy*100),
      faceInView:faceFresh,userSpeaking:this.userSpeaking,
      vigil:this.vigilCue?.state??null,closed:this.closed,
      decision:this.director.last,
      nextSpontaneousIn:nextIn,
    };
  }

  private emit(
    layer:AliveLayer,
    gazeTarget:{yaw:number;pitch:number;roll:number}|null,
    triggerClip:string|null,
    moodHint:string|null,
    summary:string,
  ):AliveDirective{
    this.lastLayer=layer;
    this.lastSummary=summary;
    return {layer,gazeTarget,triggerClip,moodHint,energy:this.energy,summary,idleMood:this.idleMood,response:this.response,
      cue:this.cue,vigil:this.vigilCue,closingIn:this.closingIn,facing:this.facing,distance:this.near,attention:this.attention,wakeAge:this.lastStepAt-this.wakeAt};
  }
}
