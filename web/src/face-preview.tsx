// 表情预览（分支 test/audio2face）：Windows 表情旁路把她的 TTS 变成 52 维 ARKit 表情，这里按扬声器的播放进度
// 驱动白模或本地 MMD 模型；不说话时自己眨眼、看看四周；按钮和她在对话里做的动作（reb_main action_trigger）都能让它做表情。
// 只读订阅 Room，不发送任何消息，不影响语音链。
import {useEffect,useRef,useState} from 'react';
import {api,robotPath} from './api';
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES,decodeFaceFrames,decodeFaceStop,emotionText,FaceTimeline,
  PlaybackClock,semanticEmotionText,streamKey,TTS_RATE} from './face-frames';
import {type Decision,type GroupId,type MomentKind} from './face-director';
import {ACTION_CLIPS,COMMAND_LABELS,CONTROL_MODE_LABELS,type ControlMode,type Demeanor,DEMEANOR_MOUTH,DEMEANORS,
  EMOTION_ONSET_CLIPS,ExpressionLayer,FACE_COMMANDS,restrainMouth,restrainSpeechSmile,saveDemeanor,savedDemeanor,SOUND_ONSET_CLIPS,
  type SpeechCue,type TriggerSource} from './face-rig';
import {AliveEngine,ATTENTION_LABELS,type BackchannelUse,IDLE_LABELS,type IdleMood,type MaaiStatus,maaiText,type PerceptionSnapshot,
  type SimPerceptionEvent,VIGIL_LABELS} from './face-perception';
import {VisionV3} from './face-vision-v3';
import {usePodReadout} from './annie-state-pod';
import {createFaceView,type FaceView} from './face-scene';
import {isGlbModel,modelCredit,modelLabel,useAnnaLibrary,type Selection,type Avatar} from './local-avatar';
import {type CameraPreset} from './face-camera';
import type {ModelActionGroup,ModelMorphAction} from './face-mmd-rig';
import {formatServoValue,sampleVirtualServos,SERVO_COUNT} from './face-servos';
import {headPoseToProtocolDeg} from './actuator-protocol';
import {createWorkbenchServoPublisher,servoMonitorUrl} from './servo-bridge';
import {subscribeRoom,type RoomState} from './face-room';
import {CoExpression,parseFaceUser,parseVisionFace,type CoExpressionReadout} from './face-coexpression';
import {boxText,CoordMeter,parseFaceBox} from './face-coord';
import {auditionCursor,AuditionJaw,liveAudition} from './audition-cursor';
import {readHeadMotion,type HeadMotion} from './face-motion';
import {CURATED_MOTIONS,getPoolMotion,MOTION_POOL_LABELS,type MotionPoolKey,
  pickAnyPoolMotion} from './face-motion-pool';
import {GNM_SAMPLE_CLIP} from './face-gnm-clip';
import './face-preview.css';

const PLAY_START_S=0.2;     // 第一包声音到了以后，扬声器大约这么久开始播
const RECEIPT_WAIT_MS=600;  // the speaker starts ~0.2 s after the first PCM; wait for its cursor first
const HEALTH_STALE_MS=6000;  // the sidecar beats every 2 s
const RELEASE_S=0.12;
const INTERRUPT_RELEASE_S=0.045;
// 语音的开口、闭唇、元音与视线保持原值，夸张程度只调情绪和姿态。
const KEEP_GAIN=new Set(ARKIT_NAMES.map((name,i)=>/^(eyeBlink|eyeLook|jaw|mouth(?!Smile|Frown|Dimple))/.test(name)?i:-1));
const CORE_CHANNELS=['sam','voice','main'] as const;
const SUB_CHANNELS=['sam','voice','main','visualdata','visualllm','facecoord'] as const;
const CAMERA_PRESETS:{id:CameraPreset;label:string}[]=[
  {id:'closeup',label:'特写'},{id:'half',label:'半身'},{id:'full',label:'全身'},
];
const CHANNEL_LABELS:Record<string,string>={
  sam:'表情帧',voice:'播放进度',main:'动作',visualdata:'感知传感',visualllm:'视觉观察',facecoord:'人脸坐标',
};
const SIM_PERCEPTION_BUTTONS:{id:SimPerceptionEvent;label:string}[]=[
  {id:'wave',label:'挥手打招呼'},{id:'touch_head',label:'轻摸头'},{id:'radar_close',label:'有人凑近'},
  {id:'gas',label:'闻到气味'},{id:'sound',label:'听到动静'},
  {id:'sleep',label:'叫她去睡'},{id:'hush',label:'叫她闭嘴'},{id:'doze',label:'没人理她'},{id:'wake',label:'喊小安妮'},
  {id:'user_speaking',label:'模拟倾听'},{id:'clear',label:'清空感知'},
];
const SIM_TALK_BUTTONS:{id:SimPerceptionEvent;label:string}[]=[
  {id:'friend',label:'熟人来了'},{id:'press',label:'用力按'},{id:'touch_nose',label:'碰鼻子'},{id:'pat_shoulder',label:'拍肩膀'},
  {id:'laugh',label:'对方大笑'},{id:'good_news',label:'说好消息'},{id:'sad_news',label:'说难过的事'},
  {id:'look',label:'对方看过来'},{id:'object',label:'举起东西'},{id:'praise',label:'夸她'},{id:'scold',label:'怼她'},{id:'thinking',label:'让她想一想'},{id:'asked',label:'她问完等你'},
];
// 服务端自己安排的动作（不是用户点名的）带固定前缀：倾听歪头、停顿点头、等待时抬眼、被碰、说完后的感受。
const AUTO_MOTION=/^(listen|keep|think|quiet|nod|inner)-/;
// 说完后决策模型按这轮的感受挑的动作 → 判断层的一件事，再由动作库挑变体来演。
const INNER_MOMENTS:Record<string,readonly [MomentKind,GroupId?]>={
  shy:['praise','bashful'],shy_retract:['praise','bashful'],proud:['praise','proud'],smirk:['praise','proud'],
  sigh_droop:['scold','helpless'],think_tilt:['sad','care'],
};
/** 最近一次决定，例：轻碰头脸 · 看见了 → 享受.轻.01；没做时写原因。 */
export function decisionText(row:Decision|null){
  if(!row)return '还没有';
  const facts=row.facts.filter(item=>item!==row.moment);
  return [row.moment,...facts].join(' · ')+(row.pick?' → '+row.pick:' → 没做：'+row.skip);
}
const SOURCE_LABELS:Record<string,string>={speaker:'机器人扬声器',browser_test:'网页试听',audition_jaw:'网页试听 · 音量补口型',estimate:'按到达时间估算'};

type Health={status:string;engine?:string;device?:string;reason?:string;inferMs?:number;latencyMs?:number;
  ttsConnected?:boolean;a2e?:boolean;lipCues?:boolean;at:number};
type View={speaking:boolean;source:string|null;frames:number;late:number;latencyMs:number|null;
  inferMs:number|null;health:Health|null;rooms:Record<string,RoomState>;active:string[];
  mode:ControlMode;servos:number[];activeModel:string[];alive:PerceptionSnapshot;
  previewLabel:string|null;previewKind:ExpressionLayer['previewKind'];poolLabel:string|null;
  top:{name:string;value:number}[];command:{label:string;from:string;at:number}|null;
  emotion:Record<string,number>|null;semanticMood:string|null;semanticSounds:string[];social:CoExpressionReadout;
  coord:ReturnType<CoordMeter['read']>};
type ActionTab='general'|ModelActionGroup;

/** 视觉旁路看到的对方表情和她的回应，例：对方笑 42%（预判 60%）· 一起笑 · 0.8 米。 */
export function socialText(social:CoExpressionReadout){
  const state={none:'',watching:'',co_smile:' · 一起笑',concern:' · 关切',nod:' · 回应点头'}[social.state];
  const smile=social.smile>=0.05?`对方笑 ${Math.round(social.smile*100)}%`+
    (social.predicted>social.smile+0.08?`（预判 ${Math.round(social.predicted*100)}%）`:''):'对方表情平静';
  return smile+state+(social.distance?` · ${social.distance.toFixed(1)} 米`:'');
}

export function healthText(health:Health|null,now:number,sora=false){
  if(!health||now-health.at>HEALTH_STALE_MS)return {text:'表情服务未接入',tone:'bad',
    title:'没收到 face_health：在 Windows 上运行 sidecars/annie-face/start_win.bat'};
  if(health.status==='loading')return {text:'表情服务加载模型',tone:'warn',title:'第一次启动要加载模型（Audio2Face-3D 约 1 秒）'};
  if(health.status==='error')return {text:'表情服务出错',tone:'bad',title:health.reason??'模型加载失败'};
  const parts=[health.a2e?'A2F + A2E':health.engine?.toUpperCase()??'LAM',health.device??'',
    sora?(health.lipCues?'咬字辅助就绪':'基础口型'):'',
    health.inferMs!=null?`推理 ${health.inferMs} ms`:''].filter(Boolean);
  return {text:'表情服务在线 · '+parts.join(' · '),tone:health.ttsConnected===false?'warn':'good',
    title:health.ttsConnected===false?'旁路没连上 reb_tts':'旁路在线，正在听 reb_tts'};
}

type FaceConfig={idle_patrol?:boolean;perception_alive?:boolean;semantic_emotion?:boolean;
  /** 多久没动静开始犯困（秒），0 是不自己打瞌睡；主程序有没有接 Vision V3。 */
  doze_after_seconds?:number;vision_v3?:boolean};

export function FacePreview({roomId,urls,onClose,onInterrupt,selection,faceConfig,maaiStatus,cloudEmotion=null,d3Ready,listeningSeq,
  robotId,generation,statusRevision,energyPct,personaId=null,valence=null,askingTurn=null}:{roomId?:string;urls?:Record<string,string>;onClose:()=>void;onInterrupt:()=>void;
  selection:{current:Selection};faceConfig?:FaceConfig;maaiStatus?:MaaiStatus;cloudEmotion?:string|null;
  d3Ready:boolean;listeningSeq:number|null;
  robotId:string;generation?:number;statusRevision:number;energyPct:number|null;
  /** 当前性格的 id、心情（−1～1）、最近一段以问句收尾的回复是哪一轮。 */
  personaId?:string|null;valence?:number|null;askingTurn?:string|null}){
  const {snapshot}=usePodReadout(robotId,generation,statusRevision);
  // File handles stay in the current workbench tab only. Never send the folder to the server.
  const [saved,setLocal]=useState(selection.current);
  const anna=useAnnaLibrary();
  const local=saved.chosen?saved:{...saved,model:anna?.[0]??null};
  const models=[...(anna??[]),...local.files.filter(file=>/\.(pmx|glb|vrm)$/i.test(file.name)).sort((a,b)=>a.name.localeCompare(b.name,'en'))];
  const picker=useRef<HTMLInputElement>(null);
  const motionPicker=useRef<HTMLInputElement>(null);
  const [move,setMove]=useState<{label:string;motion:HeadMotion}|null>(null);
  const [moveError,setMoveError]=useState('');
  const lastPoolPreview=useRef<string|null>(null);
  function playPoolMotion(id:string|null){
    const item=id?getPoolMotion(id):pickAnyPoolMotion(Math.random,lastPoolPreview.current);
    if(!item)return;
    lastPoolPreview.current=item.id;
    const label=`${item.label} (${item.id})`;
    setMove({label:item.label,motion:item.motion});
    setMoveError('');
    core.current!.layer.showMotion(performance.now()/1000,label,item.motion);
    core.current!.command={label,from:'Reachy 动作池',at:Date.now()};
  }
  async function openMotion(input:HTMLInputElement){
    const file=input.files?.[0];input.value='';
    if(!file)return;
    try{
      if(file.size>4*1024*1024)throw Error('动作文件过大，请选择 4 MB 以内的 JSON。');
      const motion=readHeadMotion(await file.text());
      const label=file.name.replace(/\.json$/i,'').slice(0,40);
      setMove({motion,label});setMoveError('');
      core.current!.layer.showMotion(performance.now()/1000,label,motion);
    }catch(reason){
      setMoveError(reason instanceof Error?reason.message:'读取动作失败');
    }
  }
  const [folderError,setFolderError]=useState('');
  function selectModel(model:Avatar,files=local.files){
    setFolderError('');
    if(model!==local.model){setLoaded(false);setError(null);}
    selection.current={files,model,chosen:true};
    setLocal(selection.current);
  }
  function openFolder(input:HTMLInputElement){
    const files=Array.from(input.files??[]).filter(file=>/\.(pmx|glb|vrm|png|jpe?g|webp)$/i.test(file.name));
    input.value='';
    const model=files.find(file=>/^anna\.pmx$/i.test(file.name))
      ??files.find(file=>/\.pmx$/i.test(file.name))
      ??files.find(file=>/\.(glb|vrm)$/i.test(file.name));
    if(!model){setFolderError('未找到 PMX 或 GLB/VRM，请选择含模型的文件夹');return;}
    selectModel(model,files);
  }
  const playback=(key:string,now:number)=>{
    const receipt=core.current!.clock.cursor(key,now);
    // A fresh physical speaker keeps priority. In this tab use actual worklet consumption,
    // including rebuffering, instead of extrapolating from a single network receipt.
    return receipt?.source==='speaker'||receipt?.state==='ended'?receipt:auditionCursor(roomId,key,now)??receipt;
  };
  const canvas=useRef<HTMLCanvasElement>(null);
  const stage=useRef<HTMLDivElement>(null);
  const faceRef=useRef<FaceView|null>(null);
  const servoPublisherRef=useRef<ReturnType<typeof createWorkbenchServoPublisher>|null>(null);
  const [error,setError]=useState<string|null>(null);
  const [loaded,setLoaded]=useState(false);
  const [hasBody,setHasBody]=useState(false);
  const [modelActions,setModelActions]=useState<readonly ModelMorphAction[]>([]);
  const [actionTab,setActionTab]=useState<ActionTab>('general');
  const [preset,setPresetState]=useState<CameraPreset>('closeup');
  const presetRef=useRef<CameraPreset>('closeup');
  presetRef.current=preset;
  const idlePatrolDefault=faceConfig?.idle_patrol??true;
  const perceptionDefault=faceConfig?.perception_alive??true;
  const semanticDefault=faceConfig?.semantic_emotion??true;
  const [gain,setGain]=useState(1.15);  // 用户：白模可以浮夸一点（旁路已经把下巴放大、闭唇对齐）
  const [demeanor,setDemeanor]=useState<Demeanor>(savedDemeanor);
  const [follow,setFollow]=useState(true);
  const [idlePatrol,setIdlePatrol]=useState(idlePatrolDefault);
  const [perceptionOn,setPerceptionOn]=useState(perceptionDefault);
  const [maai,setMaai]=useState(true);
  const [semanticListening,setSemanticListening]=useState(true);
  const [listenerLabel,setListenerLabel]=useState('');
  const nextListenRequest=useRef(0);
  const [personAngle,setPersonAngle]=useState<number|null>(null);
  const [previewMood,setPreviewMood]=useState<IdleMood|null>(null);
  const [semanticOn,setSemanticOn]=useState(semanticDefault);
  const edited=useRef({patrol:false,perception:false,semantic:false});
  const [view,setView]=useState<View|null>(null);
  const previewYaw=personAngle===null?null:personAngle*Math.PI/180;
  const currentSettings={gain,demeanor,follow,idlePatrol,perceptionOn,maai,semanticOn,cloudEmotion,previewYaw,previewMood,energyPct,
    personaId,valence,askingTurn,dozeAfter:faceConfig?.doze_after_seconds??60};
  const settings=useRef(currentSettings);
  settings.current=currentSettings;
  const core=useRef<{timeline:FaceTimeline;clock:PlaybackClock;layer:ExpressionLayer;alive:AliveEngine;
    rooms:Record<string,RoomState>;health:Health|null;command:View['command'];shown:Float32Array;
    servoFrame:Float32Array;neckDeg:{yawDeg:number;pitchDeg:number;rollDeg:number};
    activeMood:string|null;activeSounds:string[];
    lastMoodBeatKey:string|null;lastMoodBeatAt:number;speaking:boolean;source:string|null;
    social:CoExpression;coord:CoordMeter;uses:BackchannelUse[]}|null>(null);
  if(!core.current){
    const startSec=performance.now()/1000;
    core.current={timeline:new FaceTimeline(),clock:new PlaybackClock(),
      layer:new ExpressionLayer(startSec,Math.random,{idlePatrol:idlePatrolDefault,demeanor}),
      alive:new AliveEngine(startSec),rooms:{},health:null,command:null,shown:new Float32Array(ARKIT_COUNT),
      servoFrame:new Float32Array(SERVO_COUNT),neckDeg:{yawDeg:0,pitchDeg:0,rollDeg:0},
      activeMood:null,activeSounds:[],lastMoodBeatKey:null,lastMoodBeatAt:-Infinity,speaking:false,source:null,
      social:new CoExpression(),coord:new CoordMeter(),uses:[]};
  }

  useEffect(()=>{
    const pub=createWorkbenchServoPublisher(robotId);
    servoPublisherRef.current=pub;
    return ()=>{pub.close();if(servoPublisherRef.current===pub)servoPublisherRef.current=null;};
  },[robotId]);

  useEffect(()=>{
    if(!edited.current.patrol)setIdlePatrol(idlePatrolDefault);
    if(!edited.current.perception)setPerceptionOn(perceptionDefault);
    if(!edited.current.semantic)setSemanticOn(semanticDefault);
  },[idlePatrolDefault,perceptionDefault,semanticDefault]);

  useEffect(()=>{
    core.current!.layer.setDemeanor(demeanor);
  },[demeanor]);

  useEffect(()=>{
    core.current!.layer.setIdlePatrol(idlePatrol,performance.now()/1000);
    if(!idlePatrol)setPreviewMood(null);
  },[idlePatrol]);

  useEffect(()=>{
    if(!perceptionOn){setPreviewMood(null);setPersonAngle(null);}
  },[perceptionOn]);

  useEffect(()=>{
    core.current!.alive.syncRealtime(snapshot,performance.now()/1000);
  },[snapshot]);

  const trigger=(name:string,from:string,source:TriggerSource='manual')=>{
    const state=core.current!;
    if(!state.layer.trigger(name,performance.now()/1000,1,source))return;
    state.command={label:COMMAND_LABELS[name]??name,from,at:Date.now()};
  };

  const simulate=(btn:{id:SimPerceptionEvent;label:string})=>{
    const state=core.current!;
    state.layer.stopPreview();
    state.alive.simulate(btn.id,performance.now()/1000);
    if(btn.id==='asked')state.layer.askBack();
    state.command={label:btn.label,from:'感知模拟',at:Date.now()};
  };

  const triggerModel=(action:ModelMorphAction)=>{
    core.current!.layer.stopPreview();
    if(!faceRef.current?.triggerModelAction?.(action.id))return;
    core.current!.command={label:action.label,from:action.toggle?'模型叠加':'模型形态',at:Date.now()};
  };

  useEffect(()=>{
    const state=core.current!;
    if(window.matchMedia('(max-width: 1024px)').matches)stage.current?.parentElement?.scrollIntoView({block:'nearest'});
    const controller=new AbortController();
    const surface=canvas.current!,model=local.model;
    if(!saved.chosen&&anna===null)return;
    setLoaded(false);setError(null);
    let disposed=false,frame=0,face:FaceView|null=null;
    const base=new Float32Array(ARKIT_COUNT),sample=new Float32Array(ARKIT_COUNT);
    const jaw=new AuditionJaw();
    const motion=window.matchMedia('(prefers-reduced-motion: reduce)');
    let last=performance.now();
    let lastPreviewLabel:string|null=state.layer.previewLabel;
    const loop=()=>{
      if(disposed||!face)return;
      const now=performance.now(),dt=Math.min(0.1,(now-last)/1000);last=now;
      const timeline=state.timeline;
      let speaking=false,source:string|null=null,cursor:number|null=null;
      const live=liveAudition(roomId,now);
      const key=live?.key??timeline.key;
      if(key&&!timeline.isRetired(key)){
        const receipt=playback(key,now);
        if(receipt){cursor=receipt.state==='playing'?receipt.samples:null;source=receipt.source;}
        else if(key===timeline.key&&timeline.firstArrival!==null&&now-timeline.firstArrival>RECEIPT_WAIT_MS){
          cursor=(timeline.firstStart??0)+(now-timeline.firstArrival-RECEIPT_WAIT_MS)*TTS_RATE/1000;
          source='estimate';
        }
        if(cursor!==null){
          if(key===timeline.key&&timeline.sample(cursor,sample)==='active'){speaking=true;timeline.prune(cursor);}
          if(live&&source==='browser_test'){
            if(!speaking){sample.fill(0);source='audition_jaw';}
            sample[ARKIT_INDEX.jawOpen]=jaw.sample(key,live.meter,now,dt,speaking?sample[ARKIT_INDEX.jawOpen]:null);
            speaking=true;
          }
        }
      }
      const style=settings.current.demeanor;
      if(speaking){
        restrainMouth(sample,DEMEANOR_MOUTH[style]);
        if(source!=='audition_jaw')restrainSpeechSmile(sample,style,timeline.semanticEmotion??settings.current.cloudEmotion??null);
      }
      // 往后看表情帧：句间停顿有多长、这段是说完了还是被打断、这句的语义情绪，交给动作层安排神态。
      let speech:SpeechCue|undefined;
      if(key&&key===timeline.key){
        const ahead=speaking&&cursor!==null&&source!=='audition_jaw'?timeline.lookahead(cursor):null;
        const asking=settings.current.askingTurn!==null&&timeline.chunks.at(-1)?.conversationId===settings.current.askingTurn;
        speech={silentAhead:ahead?.silentS??0,
          until:ahead?.until??(timeline.final&&timeline.stoppedAt===null?'end':'unknown'),
          interrupted:timeline.stoppedAt!==null,mood:timeline.semanticEmotion??settings.current.cloudEmotion??null,
          accents:ahead&&cursor!==null?timeline.accents(cursor):undefined,asking};
        // 表情帧已到、声音还没开始播：按开头的静音算出还有多久能听见她，好在那之前看回来、吸口气。
        if(cursor===null&&timeline.firstArrival!==null&&timeline.stoppedAt===null){
          const lead=timeline.lookahead(timeline.firstStart??0);
          if(lead.until==='voice'){
            speech.until='voice';
            speech.silentAhead=lead.silentS+Math.max(0.05,PLAY_START_S-(now-timeline.firstArrival)/1000);
          }
        }
      }
      const release=1-Math.exp(-dt/(timeline.stoppedAt===null?RELEASE_S:INTERRUPT_RELEASE_S));
      const amount=settings.current.gain;
      for(let i=0;i<ARKIT_COUNT;i++){
        if(speaking)base[i]=Math.min(1,sample[i]*(KEEP_GAIN.has(i)?1:amount));
        else base[i]-=base[i]*release;
      }
      const nowSec=now/1000;
      state.alive.persona=settings.current.personaId;state.alive.valence=settings.current.valence;
      const directive=state.alive.step(nowSec,{
        speaking,
        hasManual:state.layer.hasManualActive(nowSec),
        hasCloud:state.layer.hasCloudActive(nowSec),
        idlePatrol:settings.current.idlePatrol,
        perceptionEnabled:settings.current.perceptionOn,
        maai:settings.current.maai,
        previewYaw:settings.current.previewYaw,
        previewMood:settings.current.previewMood,
        energyPct:settings.current.energyPct,
        dozeAfter:settings.current.dozeAfter,
        demo:state.layer.previewKind!==null||settings.current.previewMood!==null,
      });
      const social=settings.current.perceptionOn?state.social.step(nowSec,dt,speaking):null;
      state.alive.gloomy=(social?.weights.mouthFrownLeft??0)>0.01;
      for(const kind of state.social.takeEvents()){
        // 微笑和发愁由共情层直接跟着对方的脸走；大笑、凑近才另选一条表情。
        if(kind==='smile'||kind==='sad')state.alive.director.mirrored(kind,nowSec,speaking?'speak':'rest');
        else state.alive.sense(kind,nowSec,{seen:true});
      }
      const head=state.layer.apply(base,nowSec,speaking,state.shown,amount,{...directive,reducedMotion:motion.matches},
        speech,social);
      for(const {id,end} of state.layer.takeEnded())state.alive.director.ended(id,end);
      const use=state.alive.takeBackchannelUse();
      if(use){
        // 已经有点头在播时，动作层不会再叠一次。
        if(use.used&&!state.layer.activeNames.includes('listen_'+use.used)){delete use.used;use.skip='nodding';}
        state.uses.push(use);
      }
      let mood:string|null=null;
      let sounds:string[]=[];
      if(settings.current.semanticOn){
        if(speaking){
          mood=(source==='audition_jaw'?null:timeline.semanticEmotion)??settings.current.cloudEmotion??null;
          sounds=source==='audition_jaw'?[]:timeline.semanticSound;
          const soundClip=sounds.map(tag=>SOUND_ONSET_CLIPS[tag]).find(Boolean);
          const moodClip=soundClip??(mood?EMOTION_ONSET_CLIPS[mood]:undefined);
          const beatKey=moodClip?`${key??''}:${moodClip}`:null;
          if(moodClip&&beatKey&&beatKey!==state.lastMoodBeatKey&&nowSec-state.lastMoodBeatAt>=2.8){
            state.layer.trigger(moodClip,nowSec,1,'auto','speaking');
            state.lastMoodBeatKey=beatKey;
            state.lastMoodBeatAt=nowSec;
          }
        }else if(directive.moodHint){
          mood=directive.moodHint;
        }else if((directive.layer==='manual'||directive.layer==='cloud')&&state.layer.activeNames.includes('shy')){
          mood='shy';
        }
      }
      if(state.layer.previewKind==='showcase'&&state.layer.previewLabel===COMMAND_LABELS.shy)mood='shy';
      state.activeMood=mood;state.activeSounds=sounds;
      face.setSemanticMood?.(mood,sounds,nowSec);
      sampleVirtualServos(state.shown,head,state.servoFrame);
      state.neckDeg=headPoseToProtocolDeg(head);
      const lipCue=speaking&&source!=='audition_jaw'?timeline.lipCue:undefined;
      servoPublisherRef.current?.publish({
        lipCue,
        roomId:roomId??null,
        tsMs:Date.now(),
        mode:state.layer.mode,
        speaking,
        source,
        semanticEmotion:mood,
        breath:state.layer.breathLift,head,
        weights:state.shown as unknown as number[],
      });
      face.update(state.shown,head,amount,state.layer.breathLift,speaking,lipCue);face.render();
      state.speaking=speaking;state.source=source;
      if(state.layer.previewLabel!==lastPreviewLabel){
        lastPreviewLabel=state.layer.previewLabel;
        const nextKind=state.layer.previewKind;
        setView(prev=>prev?{...prev,previewLabel:lastPreviewLabel,previewKind:nextKind}:prev);
      }
      frame=requestAnimationFrame(loop);
    };
    const loading=model
      ?isGlbModel(model)
        ?import('./face-glb').then(({createGlbView})=>
          createGlbView(surface,model,controller.signal,presetRef.current,next=>setPresetState(next)))
        :import('./face-mmd').then(({createMmdView})=>
          createMmdView(surface,local.files,model,controller.signal,presetRef.current,next=>setPresetState(next)))
      :createFaceView(surface,undefined,next=>setPresetState(next));
    loading.then(created=>{
      if(disposed){created.dispose();return;}
      face=created;faceRef.current=created;
      setHasBody(Boolean(created.hasBody));
      const actions=created.modelActions??[];
      setModelActions(actions);
      setActionTab(prev=>prev==='general'||actions.some(item=>item.group===prev)?prev:'general');
      if(!created.hasBody)setPresetState('closeup');
      setLoaded(true);
      const box=stage.current?.getBoundingClientRect();
      face.resize(Math.max(1,box?.width??400),Math.max(1,box?.height??440));
      frame=requestAnimationFrame(loop);
    }).catch(reason=>{
      if(disposed)return;
      if(typeof model==='string'){
        selectModel(null);
        const detail=isGlbModel(model)?(reason instanceof Error?reason.message:'请检查本机 GLB / VRM 文件。'):'请检查本机 PMX 与贴图。';
        setFolderError(modelLabel(model)+'加载失败，已切换白模。'+detail);
      }else setError(modelLabel(model)+'加载失败，请检查模型和贴图。'+(reason instanceof Error?reason.message:String(reason)));
    });
    const resize=new ResizeObserver(entries=>{
      const box=entries[0]?.contentRect;
      if(face&&box)face.resize(Math.max(1,box.width),Math.max(1,box.height));
    });
    if(stage.current)resize.observe(stage.current);
    return ()=>{disposed=true;faceRef.current=null;controller.abort();cancelAnimationFrame(frame);resize.disconnect();face?.dispose();};
  },[local.model,roomId,anna===null&&!saved.chosen]);

  useEffect(()=>{
    const state=core.current!;
    if(!roomId||!urls)return;
    state.timeline.reset();state.clock=new PlaybackClock();state.health=null;state.rooms={};
    const subscriptions=SUB_CHANNELS.filter(channel=>urls[channel]).map(channel=>subscribeRoom(
      urls[channel],roomId,urls[channel].split('/').pop()!,message=>{
        const now=performance.now();
        if(channel==='sam'){
          if(message.type==='face_backchannel'){
            if(robotId)state.alive.observeBackchannel(message,roomId,robotId,now/1000);
            return;
          }
          if(message.type==='face_user'){
            const face=robotId?parseFaceUser(message,roomId,robotId,now/1000):undefined;
            if(face!==undefined)state.social.ingest(face);
            return;
          }
          try{
            const chunk=decodeFaceFrames(message);
            if(chunk){
              const receipt=playback(chunk.key,now);
              state.timeline.add(chunk,now,receipt?.samples??null);
              return;
            }
          }catch{return;}
          const stop=decodeFaceStop(message);
          if(stop){state.timeline.stop(stop.key,stop.atSample,stop.reason);return;}
          if(message.type==='face_health'){
            const m=message as Record<string,unknown>;
            state.health={status:String(m.status??'unknown'),engine:typeof m.engine==='string'?m.engine:undefined,
              device:typeof m.device==='string'?m.device:undefined,reason:typeof m.reason==='string'?m.reason:undefined,
              inferMs:typeof m.last_infer_ms==='number'?m.last_infer_ms:undefined,
              latencyMs:typeof m.last_latency_ms==='number'?m.last_latency_ms:undefined,
              a2e:m.a2e===true,lipCues:m.lip_cues===true,ttsConnected:typeof m.tts_connected==='boolean'?m.tts_connected:undefined,at:now};
          }
        }else if(channel==='voice'){
          state.clock.onReceipt(message,now);
          const data=message.data as Record<string,unknown>|undefined;
          if(message.type==='tts.playback.stop'&&data&&typeof data.conversation_id==='string'&&
            Number.isSafeInteger(data.stream_epoch))state.timeline.stop(streamKey(data.conversation_id,Number(data.stream_epoch)),null);
        }else if(channel==='main'){
          if(message.type==='action_trigger'&&settings.current.follow){
            const data=message.data as {script_id?:unknown;conversation_id?:unknown}|undefined;
            const script=typeof data?.script_id==='string'?data.script_id:'';
            const auto=AUTO_MOTION.exec(String(data?.conversation_id??''))?.[1];
            const felt=auto==='inner'?INNER_MOMENTS[script]:undefined;
            // 这些是给机器人本体发的。预览自己会倾听、思考和回应触摸，再照播一遍就重了，
            // 只借用两样：服务端听出对方停顿的那一刻，和说完后她这一轮的感受。
            if(settings.current.perceptionOn&&auto&&(auto!=='inner'||felt)){
              if(auto==='nod')state.alive.observePause(now/1000);
              if(felt)state.alive.sense(felt[0],now/1000,{hint:felt[1]});
            }else if(ACTION_CLIPS[script])trigger(ACTION_CLIPS[script],'对话动作 '+script,'cloud');
          }
        }
        if(channel==='facecoord'){
          const box=parseFaceBox(message);
          if(box!==undefined)state.coord.note(box,message,now);
        }
        if(channel==='visualdata'){
          // 视觉端直接给出人脸表情字段时（和 face_user 同名），共情回应直接用，不必再开旁路。
          const face=parseVisionFace(message,now/1000);
          if(face!==undefined)state.social.ingest(face);
        }
        if(channel!=='sam')state.alive.observeRoom(channel,message,now/1000);
      },roomState=>{
        if(channel==='sam'&&roomState!=='open')state.alive.resetBackchannel();
        state.rooms={...state.rooms,[channel]:roomState};
      }));
    return ()=>{for(const subscription of subscriptions)subscription.close();};
  },[roomId,robotId,urls?.sam,urls?.voice,urls?.main,urls?.visualdata,urls?.visualllm,urls?.facecoord]);

  // Vision V3 只连主程序，由主程序转过来：谁在、多远、是不是正对着她、举着什么、什么表情。
  useEffect(()=>{
    if(!faceConfig?.vision_v3)return;
    const eyes=new VisionV3(),source=new EventSource(robotPath(robotId)+'/face-preview/vision');
    source.onmessage=event=>{
      const state=core.current!,now=performance.now()/1000;
      const reading=eyes.read(JSON.parse(event.data),now);
      if(reading)state.alive.observeV3(reading,now,state.social.readout(now).present);
    };
    return ()=>source.close();
  },[robotId,faceConfig?.vision_v3]);

  // MaAI 每个时机最后做没做，交给主程序和分数存在一起，之后调门槛有据可查。
  useEffect(()=>{
    const view=Math.random().toString(36).slice(2,10)||'0';
    const send=()=>{
      const rows=core.current!.uses.splice(0).slice(-50);
      if(rows.length)void api(robotPath(robotId)+'/face-preview/backchannel','POST',{view,rows}).catch(()=>{});
      // 演出日志：每个决定一行，没做的也记。指出「这里不对」时，按时间就能查到是没收到、判断错还是没演好。
      const offset=Date.now()-performance.now();
      const acts=core.current!.alive.director.takeRows().slice(-50)
        .map(({at,...row})=>({ts_ms:Math.round(offset+at*1000),...row}));
      if(acts.length)void api(robotPath(robotId)+'/face-preview/performances','POST',{view,rows:acts}).catch(()=>{});
    };
    const timer=window.setInterval(send,2000);
    return ()=>{window.clearInterval(timer);send();};
  },[robotId]);

  useEffect(()=>{
    const timer=window.setInterval(()=>{
      const state=core.current!;
      const top=Array.from(state.shown,(value,index)=>({name:ARKIT_NAMES[index],value}))
        .filter(item=>item.value>0.04).sort((a,b)=>b.value-a.value).slice(0,6);
      setView({speaking:state.speaking,source:state.source,frames:state.timeline.frames,late:state.timeline.late,
        latencyMs:state.timeline.lastLatencyMs,inferMs:state.timeline.lastInferMs,health:state.health,
        rooms:state.rooms,active:state.layer.activeNames,mode:state.layer.mode,
        previewLabel:state.layer.previewLabel,previewKind:state.layer.previewKind,
        poolLabel:state.layer.activePoolLabel,
        servos:Array.from(state.servoFrame),activeModel:faceRef.current?.activeModelActions?.()??[],
        alive:state.alive.snapshot(performance.now()/1000,{
          idlePatrol:settings.current.idlePatrol,perceptionEnabled:settings.current.perceptionOn,
        }),
        top,command:state.command,emotion:state.speaking&&state.source!=='audition_jaw'?state.timeline.emotion:null,
        semanticMood:state.activeMood,semanticSounds:state.activeSounds,
        social:state.social.readout(performance.now()/1000),coord:state.coord.read(performance.now())});
    },200);
    return ()=>window.clearInterval(timer);
  },[]);

  const now=performance.now();
  const health=healthText(view?.health??null,now,local.model==='Sora05.glb');
  const roomsOpen=CORE_CHANNELS.every(channel=>view?.rooms[channel]==='open');
  const activeModelSet=new Set(view?.activeModel??[]);
  const modelByGroup={
    body:modelActions.filter(item=>item.group==='body'),
    eyes:modelActions.filter(item=>item.group==='eyes'),
    mouth:modelActions.filter(item=>item.group==='mouth'),
    fx:modelActions.filter(item=>item.group==='fx'),
  };
  const credit=modelCredit(local.model);
  const coord=view?.coord;
  const servos=view?.servos??[];
  const mode=view?.mode??(idlePatrol?'patrol':'idle');
  const attention=view?.alive.attention??'rest';
  const listening=semanticListening&&d3Ready&&perceptionOn&&loaded&&!!view?.alive.userSpeaking&&
    !view.alive.simulated&&mode==='social_gaze'&&attention==='listen';
  useEffect(()=>{
    if(!listening){setListenerLabel('');return;}
    if(!listeningSeq||generation===undefined)return;
    const controller=new AbortController();
    const timer=window.setTimeout(async()=>{
      if(performance.now()<nextListenRequest.current)return;
      const start=performance.now();
      try{
        const result=await api<{status:string;cue?:string;latency_ms?:number}>(
          robotPath(robotId)+'/realtime/listening-expression','POST',{generation,seq:listeningSeq},controller.signal);
        if(controller.signal.aborted)return;
        const state=core.current!;
        if(state.speaking||state.layer.mode!=='social_gaze')return;
        if(result.status!=='ok'){
          if(result.status==='unavailable')setListenerLabel('本次未收到判定');
          return;
        }
        const cue=result.cue;
        nextListenRequest.current=start+(cue==='wait'?1250:2500);
        if(cue==='joy'||cue==='care')state.alive.sense(cue==='joy'?'good_news':'sad',performance.now()/1000);
        setListenerLabel((cue==='joy'?'微笑':cue==='care'?'关切':'继续听')+' · '+result.latency_ms+' ms');
      }catch{if(!controller.signal.aborted)setListenerLabel('本次未收到判定');}
    },90);
    return ()=>{window.clearTimeout(timer);controller.abort();};
  },[listening,listeningSeq,generation,robotId]);
  const mood=view?.alive.idleMood;
  const bcMs=view?.alive.bcInferMs;
  const bcLabel=!perceptionOn?'感知已关闭':!maai?'按停顿点头':view?.alive.simulated?'模拟时不点头':
    bcMs==null?maaiText(maaiStatus):(view?.alive.bcGesture??'模型在线')+' · '+Math.round(bcMs)+' ms';
  const angleText=personAngle===null?'实时感知':personAngle===0?'正面':(personAngle<0?'左':'右')+Math.abs(personAngle)+'°';
  const simDisabled=!loaded||!perceptionOn;
  const playingDemo=view?.previewKind==='showcase'||view?.previewKind==='motion'||view?.previewKind==='performance';
  const busy=!loaded||attention!=='rest'||mode==='manual'||mode==='cloud'||mode==='reflex'||view?.speaking;
  const vigil=view?.alive.vigil,callHer=view?.alive.closed?' · 喊“小安妮”叫醒':'';
  const stateLabel=vigil==='asleep'||vigil==='drowsy'?VIGIL_LABELS[vigil]+callHer:attention==='answer'&&snapshot?.speech_output?.playback_source==='browser_test'?'网页试听中':
    view?.alive.simulated?'模拟 · '+ATTENTION_LABELS[attention]:
    view?.alive.localAttention||attention==='rest'&&view?.alive.hearingLabel==='听到动静'?'留意中':
    attention==='rest'&&mode==='social_gaze'?'注视中':
    attention==='rest'&&mode==='reflex'?'感知回应':
    attention==='rest'&&view?.alive.closed?VIGIL_LABELS.rest+' · 喊“小安妮”才听':ATTENTION_LABELS[attention];
  const semanticLabel=semanticEmotionText(view?.semanticMood??null,view?.semanticSounds??[]);
  return <section className="face-preview" aria-label="表情预览">
    <header className="face-preview-head">
      <div><strong>表情预览</strong><span className="face-preview-room">{roomId??'—'}</span></div>
      <button type="button" className="stop-button face-preview-interrupt" onClick={onInterrupt}>立即打断</button>
      <button type="button" className="dialog-close-btn face-preview-close" onClick={onClose} aria-label="关闭表情预览">×</button>
    </header>
    <div className="face-model-tools">
      <select aria-label="预览模型" value={local.model?models.indexOf(local.model):-1}
        onChange={event=>selectModel(models[Number(event.target.value)]??null)}>
        <option value={-1}>白模</option>
        {models.map((model,i)=><option key={i} value={i}>{modelLabel(model)}{typeof model!=='string'&&anna?.includes(model.name)?' · 手选':''}</option>)}
      </select>
      <button type="button" className="quiet-button" onClick={()=>picker.current?.click()}
        title="选择包含 PMX 和贴图的文件夹，仅在此标签页读取">{models.length?'更换文件夹':'选择本地模型文件夹'}</button>
      <input type="file" multiple hidden ref={picker} {...{webkitdirectory:''}} aria-label="本地 MMD 文件夹"
        onChange={event=>openFolder(event.target)}/>
    </div>
    {folderError&&<span role="alert">{folderError}</span>}
    <div className="face-preview-stage" ref={stage}>
      <canvas key={typeof local.model==='string'?local.model:local.model?'file:'+local.files.indexOf(local.model)+':'+local.model.name:'white'} ref={canvas}
        aria-label={'3D '+modelLabel(local.model)}
        title="滚轮无缝缩放 · 左键拖拽 3D 旋转 · 右键或 Shift 拖拽平移 · 双击复位"/>
      {loaded&&<div className="face-view-controls" role="group" aria-label="视角切换">
        {hasBody?CAMERA_PRESETS.map(item=><button key={item.id} type="button"
          className={'face-view-btn'+(preset===item.id?' active':'')}
          aria-pressed={preset===item.id}
          onClick={()=>{setPresetState(item.id);faceRef.current?.setPreset?.(item.id);}}>{item.label}</button>)
          :<button type="button" className="face-view-btn"
            onClick={()=>faceRef.current?.resetView?.()}>复位视角</button>}
      </div>}
      {credit&&<span className="face-credit" title={credit.title}>{credit.text}</span>}
      <span className={'face-preview-state '+(view?.speaking?'speaking':'')} role="status" data-attention={attention} data-vigil={vigil??undefined}>
        {error??(!loaded?(anna===null?'检查本机模型…':'加载'+modelLabel(local.model)+'…'):view?.speaking?'说话中 · '+(SOURCE_LABELS[view.source??'']??'—'):
          view?.previewLabel?'预览 · '+view.previewLabel:stateLabel)}
      </span>
    </div>
    <label className="face-preview-gain" title="实时调节眉眼、表情和动作幅度，保留说话发音和人物方位">
      夸张程度
      <input type="range" min="0.5" max="2.2" step="0.05" value={gain}
        onChange={event=>{
          setGain(event.currentTarget.valueAsNumber);
          if(!busy&&!previewMood&&!faceRef.current?.activeModelActions?.().length)
            core.current!.layer.previewGain(performance.now()/1000);
        }} aria-label="表情夸张程度"/>
      <output>{Number(gain.toFixed(2))}×</output>
    </label>
    <div className="face-demeanor" role="group" aria-label="神态风格">
      <span>神态</span>
      {DEMEANORS.map(item=><button key={item.id} type="button" className="face-sim-btn" title={item.title}
        aria-pressed={demeanor===item.id} onClick={()=>{setDemeanor(item.id);saveDemeanor(item.id);}}>{item.label}</button>)}
    </div>
    <div className="face-demo-tools" role="group" aria-label="本地动作演示">
      <button type="button" className="face-sim-btn" disabled={busy&&!playingDemo}
        onClick={()=>playingDemo?core.current!.layer.stopPreview():core.current!.layer.showExpressions(performance.now()/1000)}>
        {playingDemo?'停止演示':'表情演示'}</button>
      <button type="button" className="face-sim-btn" disabled={busy&&view?.previewKind!=='performance'}
        aria-pressed={view?.previewKind==='performance'}
        title="回放本机 Google GNM v4 示例的 10 秒面部（OpenXR 68 → ARKit 52）与头眼联动捕捉"
        onClick={()=>{
          const layer=core.current!.layer;
          if(layer.previewKind==='performance'){layer.stopPreview();return;}
          layer.showPerformance(performance.now()/1000,GNM_SAMPLE_CLIP);
          core.current!.command={label:GNM_SAMPLE_CLIP.label,from:'GNM 表情捕捉',at:Date.now()};
        }}>{view?.previewKind==='performance'?'停止 GNM':'GNM 表情'}</button>
      <button type="button" className="face-sim-btn" disabled={busy}
        title={`从 ${CURATED_MOTIONS.length} 条精选 Reachy Mini 动作中随机播一条，不连抽同一条`}
        onClick={()=>playPoolMotion(null)}>随机动作</button>
      <select className="face-pool-select" aria-label="Reachy 动作池" disabled={busy} value=""
        onChange={event=>{const id=event.target.value;if(id)playPoolMotion(id);}}>
        <option value="">动作池 ({CURATED_MOTIONS.length})</option>
        {(Object.keys(MOTION_POOL_LABELS) as MotionPoolKey[]).map(pool=>
          <optgroup key={pool} label={MOTION_POOL_LABELS[pool]}>
            {CURATED_MOTIONS.filter(item=>item.pool===pool).map(item=>
              <option key={item.id} value={item.id}>{item.label} · {item.duration.toFixed(1)}s</option>)}
          </optgroup>)}
      </select>
      <input type="file" accept=".json" hidden ref={motionPicker} aria-label="本地 Reachy 动作"
        onChange={event=>void openMotion(event.currentTarget)}/>
      <button type="button" className="face-sim-btn" disabled={busy} onClick={()=>motionPicker.current?.click()}
        title="只读本地 Reachy Mini JSON 头部旋转，最长 120 秒，不上传、不驱动硬件">导入头动</button>
      <a href="https://huggingface.co/datasets/pollen-robotics/reachy-mini-emotions-library/tree/main"
        target="_blank" rel="noreferrer">Reachy 库 ↗</a>
      {move&&<button type="button" className="face-sim-btn" disabled={busy}
        onClick={()=>core.current!.layer.showMotion(performance.now()/1000,move.label,move.motion)}>
        重播 {move.label} · {move.motion.duration.toFixed(1)} 秒</button>}
      {moveError&&<span role="alert">{moveError}</span>}
    </div>
    <details className="face-alive">
      <summary>
        <span>感知与待机</span>
        <span className="face-servo-summary">{personAngle!==null||previewMood?'模拟 · ':''}{mood?IDLE_LABELS[mood]:view?.alive.summary}{vigil&&vigil!=='awake'&&mood?' · '+VIGIL_LABELS[vigil]:''}
          {previewMood&&!mood?' · 待机后生效':!previewMood&&energyPct!=null&&` · 精力 ${energyPct}%`}
          {view?.social.present&&` · ${socialText(view.social)}`}</span>
      </summary>
      <div className="face-focus" role="group" aria-label="模拟人物方位">
        <div className="face-focus-title">
          <strong>模拟人物</strong><span>按正面画面拖动</span>
          <span className="face-focus-angle">{view?.active.includes('look_center')?'暂时回正':angleText}</span>
        </div>
        <div className="face-focus-track">
          <input type="range" min="-22" max="22" step="1" value={personAngle??0} disabled={simDisabled}
            aria-label="模拟人物位置" aria-valuetext={angleText}
            onChange={event=>setPersonAngle(event.currentTarget.valueAsNumber)}/>
        </div>
        <div className="face-positions">
          {([-22,0,22,null] as const).map((angle,index)=><button type="button" key={index}
            className="face-sim-btn" disabled={simDisabled} aria-pressed={angle===personAngle&&angle!==null}
            onClick={()=>setPersonAngle(angle)}>{['左侧有人','正面有人','右侧有人','人物离开'][index]}</button>)}
        </div>
        <div className="face-mood-controls">
          <label>待机
            <select aria-label="模拟待机状态" value={previewMood??''}
              onChange={event=>setPreviewMood((event.target.value||null) as IdleMood|null)}
              disabled={simDisabled||!idlePatrol}>
              <option value="">自动变化</option>
              {Object.entries(IDLE_LABELS).map(([id,label])=><option value={id} key={id}>{label}</option>)}
            </select>
          </label>
          <button type="button" className="face-sim-btn" disabled={simDisabled||mode==='cloud'||mode==='manual'}
            onClick={()=>core.current!.alive.simulate('passer',performance.now()/1000)}>路人经过</button>
          <button type="button" className="face-sim-btn" disabled={simDisabled}
            onClick={()=>trigger('look_center','感知模拟')}>回正 3 秒</button>
        </div>
      </div>
      {coord&&<div className="face-coord">
        <svg viewBox={`0 0 100 ${100*(coord.box?.ratio??0.5625)}`} role="img" aria-label="收到的人脸框，左右按你面对屏幕时看到的画">
          {coord.box&&<rect x={100*(1-coord.box.x-coord.box.w/2)} y={100*coord.box.ratio*(coord.box.y-coord.box.h/2)}
            width={100*coord.box.w} height={100*coord.box.ratio*coord.box.h} rx="1.5"/>}
        </svg>
        <span>收到的人脸框<br/>{coord.box?boxText(coord.box):'没看见脸'}</span>
      </div>}
      <div className="face-focus-title face-bc">
        <label><input type="checkbox" checked={maai} disabled={!perceptionOn}
          onChange={event=>setMaai(event.target.checked)}/>MaAI 中文倾听</label>
        <span title={['随主程序自动启动，只调节点头和抬眉时机。毫秒数为最近一次模型推理耗时。',
          maaiStatus?.reason&&'原因：'+maaiStatus.reason,maaiStatus?.log&&'日志：'+maaiStatus.log].filter(Boolean).join('\n')}
          className={maai&&perceptionOn&&bcMs!=null?'face-focus-angle':''}>{bcLabel}</span>
      </div>
      <div className="face-focus-title face-bc" title="只在真实倾听时，请在线 D3 判断当前稳定转写。仅在本页做表情，不出声或下发动作。">
        <label><input type="checkbox" checked={semanticListening} disabled={!perceptionOn}
          onChange={event=>setSemanticListening(event.target.checked)}/>D3 倾听表情</label>
        <span>{!perceptionOn?'感知已关闭':!d3Ready?'D3 离线':!semanticListening?'在线 · 未启用':
          !listening?'等用户说话':listenerLabel||'等稳定转写'}</span>
      </div>
      <div className="face-alive-grid">
        <span>视觉：<strong>{view?.alive.visionLabel??'未见人'}</strong></span>
        <span>听觉：<strong>{view?.alive.hearingLabel??'安静'}</strong></span>
        <span>触觉：<strong>{view?.alive.touchLabel??'无触碰'}</strong></span>
        <span>靠近/气味：<strong>{view?.alive.proximityLabel??'正常'}</strong></span>
      </div>
      <div className="face-alive-sim" role="group" aria-label="模拟感知输入">
        {SIM_PERCEPTION_BUTTONS.map(btn=><button key={btn.id} type="button" className="face-sim-btn"
          disabled={!loaded||!perceptionOn}
          onClick={()=>{
            if(btn.id==='clear'){setPersonAngle(null);setPreviewMood(null);}
            simulate(btn);
          }}>{btn.id==='user_speaking'&&view?.alive.simulated&&view.alive.userSpeaking?'结束模拟倾听':btn.label}</button>)}
      </div>
      <div className="face-alive-sim" role="group" aria-label="模拟对方的举动和对话阶段">
        {SIM_TALK_BUTTONS.map(btn=><button key={btn.id} type="button" className="face-sim-btn"
          disabled={!loaded||!perceptionOn} onClick={()=>simulate(btn)}>{btn.label}</button>)}
      </div>
      <div className="face-decision" role="status"
        title="判断层最近一次决定：发生了什么、现场怎样 → 选了哪组表情、哪一档、哪条变体。没做也写原因。每条都记在 var/logs/face">
        刚才：<strong>{decisionText(view?.alive.decision??null)}</strong></div>
    </details>
    <div className="face-preview-status">
      <span className={'face-pill tone-'+health.tone} title={health.title}>{health.text}</span>
      <span className={'face-pill tone-'+(roomsOpen?'good':'warn')}
        title={SUB_CHANNELS.filter(channel=>urls?.[channel]).map(channel=>`${CHANNEL_LABELS[channel]}（${urls?.[channel]?.split('/').pop()??'未配置'}）：${view?.rooms[channel]??'未连接'}`).join('\n')}>
        Room {roomsOpen?'已订阅':'连接中'}</span>
      <span className={'face-pill tone-'+(mode==='speaking'||mode==='cloud'||mode==='reflex'?'good':mode==='social_gaze'||mode==='patrol'?'warn':'neutral')}
        title="当前脖子与眼神的控制权来源（手动 > 云端 > 说话 > 感知反射 > 社交注视 > 待机巡视）">
        控制：{CONTROL_MODE_LABELS[mode]}</span>
      {coord&&<span className={'face-pill tone-'+(coord.box?'good':'warn')} role="status"
        title={`${urls?.facecoord?.split('/').pop()}：每秒收到 ${coord.fps} 次`+
          (coord.delayMs===null?'':`，从拍到到收到 ${coord.delayMs} 毫秒`)}>
        人脸坐标 {coord.box?boxText(coord.box):'没看见脸'} · 每秒 {coord.fps} 次</span>}
      {view?.poolLabel&&<span className="face-pill tone-good" title="当前由 Reachy Mini 动作池驱动的随机头动">
        头动 · {view.poolLabel}</span>}
      {view&&view.frames>0&&<span className="face-pill" title="这一句收到的表情帧；晚到 = 到达时这几帧的声音已经播过">
        本句 {view.frames} 帧{view.late?` · 晚到 ${view.late}`:''}{view.latencyMs!=null?` · 出帧 ${view.latencyMs} ms`:''}</span>}
      {semanticLabel&&<span className="face-pill tone-good" title="云端语义情绪 / 感知情绪，联动 Audio2Face 与安娜眉眼/脸红形态">
        语义情绪 {semanticLabel}</span>}
      {view?.emotion&&<span className="face-pill" title="Audio2Emotion 声学权重，与云端语义融合后驱动上脸">
        声学估计 {emotionText(view.emotion)}</span>}
    </div>
    <div className="face-preview-toggles">
      <label className="face-preview-follow"><input type="checkbox" checked={follow}
        onChange={event=>setFollow(event.target.checked)}/>跟随对话动作</label>
      <label className="face-preview-follow"
        title="默认值来自 config/runtime_defaults.toml [face_preview].idle_patrol">
        <input type="checkbox" checked={idlePatrol}
          onChange={event=>{edited.current.patrol=true;setIdlePatrol(event.target.checked);}}/>待机巡视</label>
      <label className="face-preview-follow"
        title="默认值来自 config/runtime_defaults.toml [face_preview].perception_alive（视觉注视/倾听/触摸反射）">
        <input type="checkbox" checked={perceptionOn}
          onChange={event=>{edited.current.perception=true;setPerceptionOn(event.target.checked);}}/>感知活人感</label>
      <label className="face-preview-follow"
        title="默认值来自 config/runtime_defaults.toml [face_preview].semantic_emotion（云端情绪联动安娜眉眼与脸红）">
        <input type="checkbox" checked={semanticOn}
          onChange={event=>{edited.current.semantic=true;setSemanticOn(event.target.checked);}}/>云端情绪联动</label>
    </div>
    <div className="face-servo-launch">
      <div className="face-servo-launch-info">
        <span className="face-servo-launch-title">颈部与舵机监控</span>
        <span className="face-servo-summary">
          颈 Y {formatServoValue(0,servos[0]??0)} · P {formatServoValue(1,-(servos[1]??0))} · R {formatServoValue(2,-(servos[2]??0))}
        </span>
      </div>
      <a className="face-servo-launch-btn"
        href={servoMonitorUrl(robotId,roomId,typeof local.model==='string'?local.model:local.model===null?'white':undefined)}
        target="_blank" rel="noopener noreferrer"
        title="在新网页打开 3D 表面发力锚点与 30 Hz 目标/回传舵机曲线监控页">
        打开监控页 ↗
      </a>
    </div>
    <div className="face-action-tabs" role="tablist" aria-label="动作分类">
      <button type="button" role="tab" aria-selected={actionTab==='general'}
        className={'face-tab-btn'+(actionTab==='general'?' active':'')}
        onClick={()=>setActionTab('general')}>通用 ({FACE_COMMANDS.length})</button>
      {modelByGroup.body.length>0&&<button type="button" role="tab" aria-selected={actionTab==='body'}
        className={'face-tab-btn'+(actionTab==='body'?' active':'')}
        onClick={()=>setActionTab('body')}>全身动作 ({modelByGroup.body.length})</button>}
      {modelByGroup.eyes.length>0&&<button type="button" role="tab" aria-selected={actionTab==='eyes'}
        className={'face-tab-btn'+(actionTab==='eyes'?' active':'')}
        onClick={()=>setActionTab('eyes')}>模型眉眼 ({modelByGroup.eyes.length})</button>}
      {modelByGroup.mouth.length>0&&<button type="button" role="tab" aria-selected={actionTab==='mouth'}
        className={'face-tab-btn'+(actionTab==='mouth'?' active':'')}
        onClick={()=>setActionTab('mouth')}>模型嘴颊 ({modelByGroup.mouth.length})</button>}
      {modelByGroup.fx.length>0&&<button type="button" role="tab" aria-selected={actionTab==='fx'}
        className={'face-tab-btn'+(actionTab==='fx'?' active':'')}
        onClick={()=>setActionTab('fx')}>模型特效 ({modelByGroup.fx.length})</button>}
      {activeModelSet.size>0&&<button type="button" className="face-tab-clear"
        onClick={()=>faceRef.current?.clearModelActions?.()}>清空叠加 ({activeModelSet.size})</button>}
    </div>
    <div className="face-preview-commands" role="group" aria-label="让模型做表情">
      {actionTab==='general'
        ?FACE_COMMANDS.map(command=><button key={command.id} type="button" className="quiet-button"
            disabled={!loaded} onClick={()=>trigger(command.id,'按钮','manual')}>{command.label}</button>)
        :modelByGroup[actionTab].map(action=><button key={action.id} type="button"
            className={'quiet-button'+(activeModelSet.has(action.id)?' active-morph':'')}
            aria-pressed={action.toggle?activeModelSet.has(action.id):undefined}
            disabled={!loaded} onClick={()=>triggerModel(action)}>{action.label}</button>)}
    </div>
    <div className="face-preview-foot">
      <span>{view?.command?`最近指令：${view.command.label}（${view.command.from}）`:'可以点按钮，或对她说“眨个眼”“摇摇头”'}</span>
      {view&&view.top.length>0&&<span className="face-preview-top" title="此刻最强的几个 ARKit 表情权重">
        {view.top.map(item=><span key={item.name}>{item.name} {Math.round(item.value*100)}</span>)}</span>}
    </div>
  </section>;
}
