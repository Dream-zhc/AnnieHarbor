// 独立 3D 数字人演播台 v3（/?view=face-studio&robot=...）：
// 徕卡暗房影棚全出血 100vw × 100dvh 单 WebGL 舞台，专注头部微距、人像特写与半身肖像；
// 融合光学水平居中（抽屉开合时人物平滑移至开放画布中心）、交互式 2D 柔光箱布光盘（实时联动 3D 主光与虹膜眼神光）、
// 后台流式静默无感切模、航天级 3D 锚点聚焦隔离与 DawnUI `mode=hands` 流体磁吸触感控件。
import {useCallback,useEffect,useLayoutEffect,useMemo,useRef,useState} from 'react';
import {gsap} from 'gsap';
import {useGSAP} from '@gsap/react';
import {
  Camera,
  Cpu,
  Eye,
  MessageSquare,
  RotateCcw,
  Sliders,
  Sparkles,
  Square,
  Wand2,
} from 'lucide-react';
import {api,robotPath,type Health} from './api';
import {usePodReadout} from './annie-state-pod';
import {useInnerLife} from './inner-life';
import {
  ARKIT_COUNT,
  ARKIT_INDEX,
  ARKIT_NAMES,
  FaceTimeline,
  PlaybackClock,
  decodeFaceFrames,
  decodeFaceStop,
  emotionText,
  semanticEmotionText,
  streamKey,
  TTS_RATE,
} from './face-frames';
import {type GroupId,type Level,type MomentKind} from './face-director';
import {
  ACTION_CLIPS,
  COMMAND_LABELS,
  DEMEANOR_MOUTH,
  EMOTION_ONSET_CLIPS,
  ExpressionLayer,
  SOUND_ONSET_CLIPS,
  restrainMouth,
  restrainSpeechSmile,
  saveDemeanor,
  savedDemeanor,
  type ControlMode,
  type Demeanor,
  type HeadPose,
  type SpeechCue,
  type TriggerSource,
} from './face-rig';
import {
  ATTENTION_LABELS,
  AliveEngine,
  VIGIL_LABELS,
  type BackchannelUse,
  type IdleMood,
  type PerceptionSnapshot,
  type SimPerceptionEvent,
} from './face-perception';
import {VisionV3} from './face-vision-v3';
import {CoExpression,parseFaceUser,parseVisionFace,type CoExpressionReadout} from './face-coexpression';
import {CoordMeter,parseFaceBox} from './face-coord';
import {AuditionJaw,auditionCursor,liveAudition} from './audition-cursor';
import {readHeadMotion,type HeadMotion} from './face-motion';
import {getPoolMotion,pickAnyPoolMotion} from './face-motion-pool';
import {GNM_SAMPLE_CLIP} from './face-gnm-clip';
import {type CameraPreset} from './face-camera';
import type {ModelMorphAction} from './face-mmd-rig';
import {createFaceView,type FaceView,type ProjectedAnchor} from './face-scene';
import {
  type CustomLightOverride,
  type LightingPreset,
  type RenderQuality,
} from './face-lighting';
import {
  isGlbModel,
  isRealisticModel,
  modelCategory,
  modelCredit,
  modelLabel,
  pickStudioDefaultModel,
  readGlbBuffer,
  useAnnaLibrary,
  type Avatar,
  type ModelCategory,
} from './local-avatar';
import {
  SimulatedActuatorDevice,
  buildActuatorQuery,
  buildTelemetryLease,
  decodeActuatorManifest,
  decodeActuatorState,
  decodeHeadPoseTarget,
  headPoseToProtocolDeg,
  protocolDegToHeadPose,
  type ActuatorManifest,
  type ActuatorState,
  type AnchorSite,
  type HeadPoseTarget,
} from './actuator-protocol';
import {
  DualTrackHistory,
  SERVO_COUNT,
  sampleActualJointsToChannels,
  sampleVirtualServos,
} from './face-servos';
import {
  aggregateSiteAnchors,
  filterSiteAnchors,
  layoutSurfaceCallouts,
  type AnchorFilter,
  type CalloutLayout,
  type SiteAggregate,
} from './servo-anchors';
import {createWorkbenchServoPublisher} from './servo-bridge';
import {connectRoomChannel,subscribeRoom,type RoomChannelClient,type RoomState} from './face-room';
import {healthText} from './face-preview';
import {
  FaceStudioServoPanel,
  STUDIO_EYE_BAND,
  STUDIO_MOUTH_BAND,
  STUDIO_NECK_BAND,
  drawStudioDualBand,
} from './face-studio-servo';
import {FaceStudioActionsPanel,type LiveActionEvent} from './face-studio-actions';
import {FaceStudioAlivePanel,FaceStudioChatPanel,type ChatBridgeState} from './face-studio-chat';
import {
  FisheyeDock,
  LightStudioPopover,
  ModelGalleryPopover,
  SpringSegmented,
  type DockActionItem,
} from './face-studio-controls';
import './face-studio.css';

type RoomRoute={robot_id:string;room_id:string;mic_url:string;urls:Record<string,string>};
type RightTab='servo'|'actions'|'alive';
type LensMode='macro'|'closeup'|'half';
type EchoMode='target'|'actual';
type FaceHealth={status:string;engine?:string;device?:string;reason?:string;inferMs?:number;latencyMs?:number;
  ttsConnected?:boolean;a2e?:boolean;lipCues?:boolean;at:number};

const PLAY_START_S=0.2;
const RECEIPT_WAIT_MS=600;
const RELEASE_S=0.12;
const INTERRUPT_RELEASE_S=0.045;
const KEEP_GAIN=new Set(ARKIT_NAMES.map((name,i)=>/^(eyeBlink|eyeLook|jaw|mouth(?!Smile|Frown|Dimple))/.test(name)?i:-1));
const SUB_CHANNELS=['sam','voice','main','visualdata','visualllm','facecoord'] as const;
const CORE_CHANNELS=['sam','voice','main'] as const;
const AUTO_MOTION=/^(listen|keep|think|quiet|nod|inner)-/;
const INNER_MOMENTS:Record<string,readonly [MomentKind,GroupId?]>={
  shy:['praise','bashful'],shy_retract:['praise','bashful'],proud:['praise','proud'],smirk:['praise','proud'],
  sigh_droop:['scold','helpless'],think_tilt:['sad','care'],
};

const PRIMARY_DOCK_CMDS=[
  {id:'smile',label:'微笑'},
  {id:'laugh',label:'大笑'},
  {id:'surprise',label:'惊讶'},
  {id:'shy',label:'害羞'},
  {id:'nod',label:'点头'},
] as const;

const SECONDARY_DOCK_CMDS=[
  {id:'blink',label:'眨眼'},
  {id:'shake',label:'摇头'},
  {id:'look_left',label:'左看'},
  {id:'look_right',label:'右看'},
] as const;

const ANCHOR_OPTIONS:{id:AnchorFilter;label:string}[]=[
  {id:'none',label:'隐'},{id:'neck',label:'颈'},{id:'all',label:'全'},{id:'clamped',label:'限'},
];
const RIGHT_TABS:{id:RightTab;label:string}[]=[
  {id:'servo',label:'舵机映射'},{id:'actions',label:'动作库'},{id:'alive',label:'活人感知'},
];

function formatMb(bytes:number){return (bytes/(1024*1024)).toFixed(1);}

function computeStageShift(leftOpen:boolean,rightOpen:boolean,viewportW:number):number{
  if(viewportW<1024)return 0;
  if(!leftOpen&&rightOpen)return 0.115; // 右抽屉展开、左侧留白：人物光学居中于左开放画布
  if(leftOpen&&!rightOpen)return -0.092;
  if(leftOpen&&rightOpen)return 0.018;
  return 0;
}

export function FaceStudioPage(){
  const shellRef=useRef<HTMLDivElement>(null);
  const canvasHostRef=useRef<HTMLDivElement>(null);
  const stageRef=useRef<HTMLDivElement>(null);
  const leftDrawerRef=useRef<HTMLElement>(null);
  const rightDrawerRef=useRef<HTMLElement>(null);
  const rightBodyRef=useRef<HTMLDivElement>(null);
  const islandRef=useRef<HTMLDivElement>(null);
  const anchorLayerRef=useRef<HTMLDivElement>(null);

  useGSAP(()=>{
    const media=gsap.matchMedia();
    media.add('(prefers-reduced-motion: no-preference)',()=>{
      const tl=gsap.timeline({defaults:{ease:'power3.out'}});
      tl.from('.fs-top-float',{autoAlpha:0,y:-14,duration:0.44,clearProps:'transform,opacity'})
        .from('.du-dock',{autoAlpha:0,y:20,scale:0.95,duration:0.46,ease:'back.out(1.45)',clearProps:'transform,opacity'},'-=0.28');
    });
    return ()=>media.revert();
  },{scope:shellRef});

  const initialParams=useMemo(()=>new URLSearchParams(window.location.search),[]);
  const library=useAnnaLibrary();

  // 模型管理：后台静默流式下载，旧模型 60fps 在场呼吸，就绪后光学溶变入场
  const [manualFiles,setManualFiles]=useState<File[]>([]);
  const [requestedModel,setRequestedModel]=useState<Avatar|undefined>(()=>{
    const p=initialParams.get('model');
    if(!p)return undefined;
    return p==='white'?null:p;
  });
  const targetModel:Avatar=useMemo(()=>{
    if(requestedModel!==undefined){
      if(typeof requestedModel==='string'&&library!==null&&!library.includes(requestedModel)){
        return pickStudioDefaultModel(library);
      }
      return requestedModel;
    }
    return pickStudioDefaultModel(library);
  },[requestedModel,library]);

  const [renderedModel,setRenderedModel]=useState<Avatar>(null);
  const [hasRenderedOnce,setHasRenderedOnce]=useState(false);
  const [streamingProgress,setStreamingProgress]=useState<{model:Avatar;loaded:number;total:number|null}|null>(null);

  const allLocalModels=useMemo(()=>{
    const files=manualFiles.filter(f=>/\.(pmx|glb|vrm)$/i.test(f.name)).sort((a,b)=>a.name.localeCompare(b.name,'en'));
    return [...(library??[]),...files];
  },[library,manualFiles]);

  const groupedModels=useMemo(()=>{
    const groups:Record<ModelCategory,Avatar[]>={realistic:[],anime:[],mmd:[],white:[null]};
    for(const item of allLocalModels){groups[modelCategory(item)].push(item);}
    return groups;
  },[allLocalModels]);

  const orderedModels=useMemo<Avatar[]>(()=>[
    ...groupedModels.realistic,...groupedModels.anime,...groupedModels.mmd,...groupedModels.white,
  ],[groupedModels]);

  const cycleModel=useCallback((dir:-1|1)=>{
    if(orderedModels.length<=1)return;
    const idx=orderedModels.findIndex(item=>item===targetModel);
    const nextIdx=((idx<0?0:idx)+dir+orderedModels.length)%orderedModels.length;
    setNotice('');
    setRequestedModel(orderedModels[nextIdx]);
  },[orderedModels,targetModel]);

  // 机器人与路由状态
  const [health,setHealth]=useState<Health|null>(null);
  const [routes,setRoutes]=useState<RoomRoute[]>([]);
  const [robotId,setRobotId]=useState<string>(initialParams.get('robot')??'');
  const [chatBridge,setChatBridge]=useState<ChatBridgeState>({
    session:null,personaId:'annie',askingTurn:null,listeningSeq:null,d3Ready:false,cloudEmotion:null,
    statusRevision:0,liveUserCaption:'',liveBotCaption:'',
  });
  const [draftChat,setDraftChat]=useState('');
  const innerLife=useInnerLife(robotId);
  const {snapshot:podSnapshot}=usePodReadout(robotId,chatBridge.session?.generation,chatBridge.statusRevision);

  // 舞台优先默认构图：左侧保持纯净开放画布（点「对话」随时丝滑滑出），右侧呈现控制台，镜头自动光学居中
  const [leftOpen,setLeftOpen]=useState(false);
  const [rightOpen,setRightOpen]=useState(true);
  const [rightTab,setRightTab]=useState<RightTab>('servo');
  const [lightOpen,setLightOpen]=useState(false);
  const [lens,setLens]=useState<LensMode>('closeup');
  const lensRef=useRef<LensMode>('closeup');
  lensRef.current=lens;
  const [lighting,setLighting]=useState<LightingPreset>('studio');
  const lightingRef=useRef<LightingPreset>('studio');
  lightingRef.current=lighting;
  const [customLight,setCustomLight]=useState<CustomLightOverride|null>(null);
  const customLightRef=useRef<CustomLightOverride|null>(null);
  customLightRef.current=customLight;
  const [quality,setQuality]=useState<RenderQuality>('balanced');
  const qualityRef=useRef<RenderQuality>('balanced');
  qualityRef.current=quality;
  const [anchorFilter,setAnchorFilter]=useState<AnchorFilter>('none');
  const anchorFilterRef=useRef<AnchorFilter>('none');
  anchorFilterRef.current=anchorFilter;
  const [selectedSite,setSelectedSite]=useState<AnchorSite|null>(null);
  const [hoverSite,setHoverSite]=useState<AnchorSite|null>(null);
  const [islandFlash,setIslandFlash]=useState<string|null>(null);
  const islandTimer=useRef<number|null>(null);

  const [notice,setNotice]=useState('');
  const [hasBody,setHasBody]=useState(false);
  const [modelActions,setModelActions]=useState<readonly ModelMorphAction[]>([]);
  const [perfReadout,setPerfReadout]=useState<{fps:number;ms:number}>({fps:0,ms:0});

  // 舵机遥测
  const [servoState,setServoState]=useState<RoomState>('closed');
  const [simEnabled,setSimEnabled]=useState(false);
  const [paused,setPaused]=useState(false);
  const [echoMode,setEchoMode]=useState<EchoMode>('target');
  const [manifest,setManifest]=useState<ActuatorManifest|null>(null);
  const [realState,setRealState]=useState<ActuatorState|null>(null);
  const [simState,setSimState]=useState<ActuatorState|null>(null);

  // 表情与活人感控制
  const faceConfig=health?.face_preview as {idle_patrol?:boolean;perception_alive?:boolean;semantic_emotion?:boolean;doze_after_seconds?:number;vision_v3?:boolean}|undefined;
  const [gain,setGain]=useState(1.15);
  const [demeanor,setDemeanor]=useState<Demeanor>(savedDemeanor);
  const [follow,setFollow]=useState(true);
  const [idlePatrol,setIdlePatrol]=useState(true);
  const [perceptionOn,setPerceptionOn]=useState(true);
  const [semanticOn,setSemanticOn]=useState(true);
  const [maai,setMaai]=useState(true);
  const [semanticListening,setSemanticListening]=useState(true);
  const [listenerLabel,setListenerLabel]=useState('');
  const [personAngle,setPersonAngle]=useState<number|null>(null);
  const [previewMood,setPreviewMood]=useState<IdleMood|null>(null);
  const [recentEvents,setRecentEvents]=useState<LiveActionEvent[]>([]);
  const [importedMotion,setImportedMotion]=useState<{label:string;motion:HeadMotion}|null>(null);
  const [motionError,setMotionError]=useState('');
  const editedConfig=useRef({patrol:false,perception:false,semantic:false});
  const nextListenRequest=useRef(0);
  const lastPoolId=useRef<string|null>(null);

  // 低频 UI 快照
  const [snap,setSnap]=useState<{
    speaking:boolean;source:string|null;frames:number;late:number;latencyMs:number|null;
    health:FaceHealth|null;rooms:Record<string,RoomState>;mode:ControlMode;
    activeClips:string[];activeModel:string[];previewLabel:string|null;
    previewKind:ExpressionLayer['previewKind'];poolLabel:string|null;
    topWeights:{name:string;value:number}[];emotion:Record<string,number>|null;
    semanticMood:string|null;semanticSounds:string[];
    alive:PerceptionSnapshot|undefined;social:CoExpressionReadout|undefined;
    coord:ReturnType<CoordMeter['read']>|undefined;
    targetDeg:{yawDeg:number;pitchDeg:number;rollDeg:number};
    targetChannels:number[];hasActual:boolean;
    anchors:SiteAggregate[];layouts:CalloutLayout[];stageSize:{w:number;h:number};
  }>({
    speaking:false,source:null,frames:0,late:0,latencyMs:null,health:null,rooms:{},mode:'patrol',
    activeClips:[],activeModel:[],previewLabel:null,previewKind:null,poolLabel:null,topWeights:[],
    emotion:null,semanticMood:null,semanticSounds:[],alive:undefined,social:undefined,coord:undefined,
    targetDeg:{yawDeg:0,pitchDeg:0,rollDeg:0},targetChannels:new Array(SERVO_COUNT).fill(0),
    hasActual:false,anchors:[],layouts:[],stageSize:{w:0,h:0},
  });

  // Refs
  const folderInputRef=useRef<HTMLInputElement>(null);
  const faceRef=useRef<FaceView|null>(null);
  const neckCanvasRef=useRef<HTMLCanvasElement>(null);
  const eyeCanvasRef=useRef<HTMLCanvasElement>(null);
  const mouthCanvasRef=useRef<HTMLCanvasElement>(null);
  const servoClientRef=useRef<RoomChannelClient|null>(null);
  const simRef=useRef<SimulatedActuatorDevice|null>(null);
  const servoPubRef=useRef<ReturnType<typeof createWorkbenchServoPublisher>|null>(null);

  const pausedRef=useRef(paused);pausedRef.current=paused;
  const echoRef=useRef(echoMode);echoRef.current=echoMode;
  const simEnabledRef=useRef(simEnabled);simEnabledRef.current=simEnabled;
  const leftOpenRef=useRef(leftOpen);leftOpenRef.current=leftOpen;
  const rightOpenRef=useRef(rightOpen);rightOpenRef.current=rightOpen;
  const servoVisibleRef=useRef(true);servoVisibleRef.current=rightOpen&&rightTab==='servo';
  const roomIdRef=useRef('');

  const settingsRef=useRef({
    gain,demeanor,follow,idlePatrol,perceptionOn,maai,semanticOn,
    cloudEmotion:chatBridge.cloudEmotion,
    previewYaw:personAngle===null?null:personAngle*Math.PI/180,
    previewMood,
    energyPct:innerLife.energyPct,
    personaId:chatBridge.personaId,
    valence:innerLife.valencePct===null?null:innerLife.valencePct/50-1,
    askingTurn:chatBridge.askingTurn,
    dozeAfter:faceConfig?.doze_after_seconds??60,
  });
  settingsRef.current={
    gain,demeanor,follow,idlePatrol,perceptionOn,maai,semanticOn,
    cloudEmotion:chatBridge.cloudEmotion,
    previewYaw:personAngle===null?null:personAngle*Math.PI/180,
    previewMood,
    energyPct:innerLife.energyPct,
    personaId:chatBridge.personaId,
    valence:innerLife.valencePct===null?null:innerLife.valencePct/50-1,
    askingTurn:chatBridge.askingTurn,
    dozeAfter:faceConfig?.doze_after_seconds??60,
  };

  const coreRef=useRef<{
    timeline:FaceTimeline;clock:PlaybackClock;layer:ExpressionLayer;alive:AliveEngine;
    social:CoExpression;coord:CoordMeter;history:DualTrackHistory;
    base:Float32Array;sample:Float32Array;shown:Float32Array;targetBuf:Float32Array;actualBuf:Float32Array;
    rooms:Record<string,RoomState>;health:FaceHealth|null;
    activeMood:string|null;activeSounds:string[];lastMoodBeatKey:string|null;lastMoodBeatAt:number;
    speaking:boolean;source:string|null;poseTarget:HeadPoseTarget|null;
    manifest:ActuatorManifest|null;realState:ActuatorState|null;uses:BackchannelUse[];
  }|null>(null);
  if(!coreRef.current){
    const startSec=performance.now()/1000;
    coreRef.current={
      timeline:new FaceTimeline(),clock:new PlaybackClock(),
      layer:new ExpressionLayer(startSec,Math.random,{idlePatrol:true,demeanor:savedDemeanor()}),
      alive:new AliveEngine(startSec),social:new CoExpression(),coord:new CoordMeter(),
      history:new DualTrackHistory(SERVO_COUNT,150),
      base:new Float32Array(ARKIT_COUNT),sample:new Float32Array(ARKIT_COUNT),shown:new Float32Array(ARKIT_COUNT),
      targetBuf:new Float32Array(SERVO_COUNT),actualBuf:new Float32Array(SERVO_COUNT).fill(Number.NaN),
      rooms:{},health:null,activeMood:null,activeSounds:[],lastMoodBeatKey:null,lastMoodBeatAt:-Infinity,
      speaking:false,source:null,poseTarget:null,manifest:null,realState:null,uses:[],
    };
  }

  const pulseIsland=useCallback((label:string)=>{
    setIslandFlash(label);
    if(islandTimer.current)window.clearTimeout(islandTimer.current);
    islandTimer.current=window.setTimeout(()=>setIslandFlash(null),1900);
    if(islandRef.current&&!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches){
      gsap.fromTo(islandRef.current,{scale:0.955},{scale:1,duration:0.34,ease:'back.out(2.1)',clearProps:'scale'});
    }
  },[]);
  useEffect(()=>()=>{if(islandTimer.current)window.clearTimeout(islandTimer.current);},[]);

  const pushEvent=useCallback((label:string,from:string,kind:LiveActionEvent['kind'])=>{
    setRecentEvents(prev=>[{id:`${Date.now()}-${Math.random().toString(36).slice(2,7)}`,label,from,at:Date.now(),kind},...prev].slice(0,18));
    pulseIsland(label);
  },[pulseIsland]);

  // 光学水平居中：抽屉开合或视口缩放时平滑偏移投影中心，绝无镜头畸变
  const syncStageShift=useCallback((immediate=false)=>{
    const w=stageRef.current?.clientWidth??window.innerWidth;
    faceRef.current?.setStageShift?.(computeStageShift(leftOpenRef.current,rightOpenRef.current,w),immediate);
  },[]);
  useEffect(()=>{syncStageShift(false);},[leftOpen,rightOpen,syncStageShift]);

  // 真正的 GSAP 双向滑入 / 滑出物理动画（告别生硬 display: none 瞬移）
  const leftFirstMount=useRef(true);
  useLayoutEffect(()=>{
    const el=leftDrawerRef.current;
    if(!el)return;
    const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if(leftFirstMount.current){
      leftFirstMount.current=false;
      gsap.set(el,leftOpen?{autoAlpha:1,x:0,scale:1}:{autoAlpha:0,x:-28,scale:0.985});
      return;
    }
    gsap.killTweensOf(el);
    if(reduced){
      gsap.set(el,leftOpen?{autoAlpha:1,x:0,scale:1}:{autoAlpha:0,x:0,scale:1});
      return;
    }
    if(leftOpen){
      gsap.fromTo(el,{autoAlpha:0,x:-28,scale:0.985},{autoAlpha:1,x:0,scale:1,duration:0.36,ease:'power3.out',clearProps:'transform'});
    }else{
      gsap.to(el,{autoAlpha:0,x:-24,scale:0.985,duration:0.24,ease:'power2.in'});
    }
  },[leftOpen]);

  const rightFirstMount=useRef(true);
  useLayoutEffect(()=>{
    const el=rightDrawerRef.current;
    if(!el)return;
    const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if(rightFirstMount.current){
      rightFirstMount.current=false;
      if(rightOpen&&!reduced){
        gsap.fromTo(el,{autoAlpha:0,x:24,scale:0.985},{autoAlpha:1,x:0,scale:1,duration:0.44,delay:0.08,ease:'power3.out',clearProps:'transform'});
      }else{
        gsap.set(el,rightOpen?{autoAlpha:1,x:0,scale:1}:{autoAlpha:0,x:28,scale:0.985});
      }
      return;
    }
    gsap.killTweensOf(el);
    if(reduced){
      gsap.set(el,rightOpen?{autoAlpha:1,x:0,scale:1}:{autoAlpha:0,x:0,scale:1});
      return;
    }
    if(rightOpen){
      gsap.fromTo(el,{autoAlpha:0,x:28,scale:0.985},{autoAlpha:1,x:0,scale:1,duration:0.36,ease:'power3.out',clearProps:'transform'});
    }else{
      gsap.to(el,{autoAlpha:0,x:24,scale:0.985,duration:0.24,ease:'power2.in'});
    }
  },[rightOpen]);

  useLayoutEffect(()=>{
    if(!rightBodyRef.current)return;
    if(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)return;
    gsap.fromTo(rightBodyRef.current,{autoAlpha:0,y:8},{autoAlpha:1,y:0,duration:0.24,ease:'power2.out',clearProps:'transform,opacity'});
  },[rightTab]);

  // 3D 表面锚点开启时的光学锁定阶梯入场
  const prevAnchorFilter=useRef<AnchorFilter>('none');
  useLayoutEffect(()=>{
    const wasOff=prevAnchorFilter.current==='none';
    prevAnchorFilter.current=anchorFilter;
    if(!wasOff||anchorFilter==='none'||!anchorLayerRef.current)return;
    if(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)return;
    const pins=anchorLayerRef.current.querySelectorAll('.fs-anchor-pin');
    if(pins.length){
      gsap.fromTo(pins,{autoAlpha:0,scale:0.9},{autoAlpha:1,scale:1,duration:0.26,stagger:0.012,ease:'back.out(1.4)',clearProps:'opacity,scale'});
    }
  },[anchorFilter,snap.layouts.length>0]);

  // 快捷键支持：1/2/3 机位、[/] 切模、L 布光盘、A 锚点、P 纯净、R 复位镜头
  useEffect(()=>{
    const onKey=(e:KeyboardEvent)=>{
      const tag=(e.target as HTMLElement|null)?.tagName;
      if(tag==='INPUT'||tag==='TEXTAREA'||tag==='SELECT'||e.metaKey||e.ctrlKey||e.altKey)return;
      if(e.key==='1'){setLens('macro');faceRef.current?.setMacro?.();}
      else if(e.key==='2'){setLens('closeup');faceRef.current?.setPreset?.('closeup');}
      else if(e.key==='3'&&hasBody){setLens('half');faceRef.current?.setPreset?.('half');}
      else if(e.key==='['){cycleModel(-1);}
      else if(e.key===']'){cycleModel(1);}
      else if(e.key==='l'||e.key==='L'){setLightOpen(v=>!v);}
      else if(e.key==='a'||e.key==='A'){
        setAnchorFilter(prev=>{
          const next=prev==='none'?'all':'none';
          if(next!=='none'&&!coreRef.current!.manifest&&!simEnabledRef.current)setSimEnabled(true);
          return next;
        });
      }else if(e.key==='p'||e.key==='P'){
        const pure=!leftOpenRef.current&&!rightOpenRef.current;
        setLeftOpen(false);
        setRightOpen(pure);
      }else if(e.key==='r'||e.key==='R'){faceRef.current?.resetView?.();}
    };
    window.addEventListener('keydown',onKey);
    return ()=>window.removeEventListener('keydown',onKey);
  },[hasBody,cycleModel]);

  // 1. 拉取健康与 Room 路由
  useEffect(()=>{
    let active=true;
    document.title='小安妮 · 3D 演播台';
    const poll=()=>{
      void Promise.all([
        api<Health>('/health',undefined,undefined,undefined,[503]).catch(()=>null),
        api<RoomRoute[]>('/api/phase2/rooms').catch(()=>[]),
      ]).then(([h,r])=>{
        if(!active)return;
        if(h)setHealth(h);
        const list=Array.isArray(r)?r:[];
        if(list.length)setRoutes(list);
        setRobotId(prev=>{
          if(prev&&(list.some(x=>x.robot_id===prev)||h?.robots?.some(x=>x.robot_id===prev)))return prev;
          return list[0]?.robot_id??h?.robots?.[0]?.robot_id??prev??'annie-a';
        });
      });
    };
    poll();
    const timer=window.setInterval(poll,4000);
    return ()=>{active=false;window.clearInterval(timer);};
  },[]);

  const currentRoute=useMemo(()=>routes.find(r=>r.robot_id===robotId)??routes[0]??null,[routes,robotId]);
  const roomId=currentRoute?.room_id??initialParams.get('room')??'';
  roomIdRef.current=roomId;
  const urls=currentRoute?.urls;

  useEffect(()=>{
    if(!robotId)return;
    const params=new URLSearchParams(window.location.search);
    params.set('view','face-studio');
    params.set('robot',robotId);
    if(roomId)params.set('room',roomId);
    if(typeof targetModel==='string')params.set('model',targetModel);
    else if(targetModel===null&&requestedModel===null)params.set('model','white');
    window.history.replaceState(null,'',`/?${params.toString()}`);
  },[robotId,roomId,targetModel,requestedModel]);

  useEffect(()=>{
    if(!faceConfig)return;
    if(!editedConfig.current.patrol&&faceConfig.idle_patrol!==undefined)setIdlePatrol(faceConfig.idle_patrol);
    if(!editedConfig.current.perception&&faceConfig.perception_alive!==undefined)setPerceptionOn(faceConfig.perception_alive);
    if(!editedConfig.current.semantic&&faceConfig.semantic_emotion!==undefined)setSemanticOn(faceConfig.semantic_emotion);
  },[faceConfig?.idle_patrol,faceConfig?.perception_alive,faceConfig?.semantic_emotion]);

  useEffect(()=>{coreRef.current!.layer.setDemeanor(demeanor);saveDemeanor(demeanor);},[demeanor]);
  useEffect(()=>{
    coreRef.current!.layer.setIdlePatrol(idlePatrol,performance.now()/1000);
    if(!idlePatrol)setPreviewMood(null);
  },[idlePatrol]);
  useEffect(()=>{if(!perceptionOn){setPreviewMood(null);setPersonAngle(null);}},[perceptionOn]);
  useEffect(()=>{coreRef.current!.alive.syncRealtime(podSnapshot,performance.now()/1000);},[podSnapshot]);

  useEffect(()=>{
    if(!robotId)return;
    const core=coreRef.current!;
    core.history.clear();core.manifest=null;core.realState=null;core.poseTarget=null;
    setManifest(null);setRealState(null);setSimState(null);setSelectedSite(null);
    simRef.current=new SimulatedActuatorDevice(robotId);
    const pub=createWorkbenchServoPublisher(robotId);
    servoPubRef.current=pub;
    return ()=>{pub.close();if(servoPubRef.current===pub)servoPubRef.current=null;};
  },[robotId]);

  useEffect(()=>{faceRef.current?.setLighting?.(lighting);},[lighting]);
  useEffect(()=>{faceRef.current?.setCustomLight?.(customLight);},[customLight]);
  useEffect(()=>{faceRef.current?.setQuality?.(quality);},[quality]);

  const applyLens=useCallback((next:LensMode)=>{
    setLens(next);
    if(next==='macro')faceRef.current?.setMacro?.();
    else faceRef.current?.setPreset?.(next);
  },[]);

  const selectAnchorFilter=useCallback((next:AnchorFilter)=>{
    setAnchorFilter(next);
    if(next!=='none'&&!coreRef.current!.manifest&&!simEnabledRef.current){
      setSimEnabled(true);
    }
  },[]);

  // 2. 订阅 Room 通道与 reb_servo
  useEffect(()=>{
    if(!roomId||!urls)return;
    const state=coreRef.current!;
    state.timeline.reset();state.clock=new PlaybackClock();state.health=null;state.rooms={};
    const playback=(key:string,now:number)=>{
      const receipt=state.clock.cursor(key,now);
      return receipt?.source==='speaker'||receipt?.state==='ended'?receipt:auditionCursor(roomId,key,now)??receipt;
    };
    const subs:Array<{close():void}>=[];

    for(const channel of SUB_CHANNELS){
      const url=urls[channel];
      if(!url)continue;
      subs.push(subscribeRoom(url,roomId,url.split('/').pop()!,message=>{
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
            state.health={
              status:String(m.status??'unknown'),engine:typeof m.engine==='string'?m.engine:undefined,
              device:typeof m.device==='string'?m.device:undefined,reason:typeof m.reason==='string'?m.reason:undefined,
              inferMs:typeof m.last_infer_ms==='number'?m.last_infer_ms:undefined,
              latencyMs:typeof m.last_latency_ms==='number'?m.last_latency_ms:undefined,
              a2e:m.a2e===true,lipCues:m.lip_cues===true,
              ttsConnected:typeof m.tts_connected==='boolean'?m.tts_connected:undefined,at:now,
            };
          }
        }else if(channel==='voice'){
          state.clock.onReceipt(message,now);
          const data=message.data as Record<string,unknown>|undefined;
          if(message.type==='tts.playback.stop'&&data&&typeof data.conversation_id==='string'&&Number.isSafeInteger(data.stream_epoch)){
            state.timeline.stop(streamKey(data.conversation_id,Number(data.stream_epoch)),null);
          }
        }else if(channel==='main'){
          if(message.type==='action_trigger'&&settingsRef.current.follow){
            const data=message.data as {script_id?:unknown;conversation_id?:unknown}|undefined;
            const script=typeof data?.script_id==='string'?data.script_id:'';
            const auto=AUTO_MOTION.exec(String(data?.conversation_id??''))?.[1];
            const felt=auto==='inner'?INNER_MOMENTS[script]:undefined;
            if(settingsRef.current.perceptionOn&&auto&&(auto!=='inner'||felt)){
              if(auto==='nod')state.alive.observePause(now/1000);
              if(felt)state.alive.sense(felt[0],now/1000,{hint:felt[1]});
            }else if(ACTION_CLIPS[script]){
              const clip=ACTION_CLIPS[script];
              if(state.layer.trigger(clip,now/1000,1,'cloud')){
                pushEvent(COMMAND_LABELS[clip]??script,`云端动作 ${script}`,'cloud');
              }
            }
          }
        }
        if(channel==='facecoord'){
          const box=parseFaceBox(message);
          if(box!==undefined)state.coord.note(box,message,now);
        }
        if(channel==='visualdata'){
          const face=parseVisionFace(message,now/1000);
          if(face!==undefined)state.social.ingest(face);
        }
        if(channel!=='sam')state.alive.observeRoom(channel,message,now/1000);
      },roomState=>{
        if(channel==='sam'&&roomState!=='open')state.alive.resetBackchannel();
        state.rooms={...state.rooms,[channel]:roomState};
      }));
    }

    if(urls.servo){
      const channelName=urls.servo.split('/').pop()??'reb_servo';
      const client=connectRoomChannel(urls.servo,roomId,channelName,msg=>{
        const m=decodeActuatorManifest(msg,robotId);
        if(m){state.manifest=m;setManifest(m);return;}
        const s=decodeActuatorState(msg,robotId);
        if(s){state.realState=s;setRealState(s);return;}
        const p=decodeHeadPoseTarget(msg,robotId);
        if(p){state.poseTarget=p;}
      },st=>{
        setServoState(st);
        if(st==='open'){
          client.send(buildActuatorQuery(robotId));
          client.send(buildTelemetryLease(robotId,20,true,60));
        }
      });
      servoClientRef.current=client;
      const leaseTimer=window.setInterval(()=>{client.send(buildTelemetryLease(robotId,20,true,60));},30000);
      subs.push({close(){
        window.clearInterval(leaseTimer);
        client.send(buildTelemetryLease(robotId,1,false,10));
        client.close();
        if(servoClientRef.current===client)servoClientRef.current=null;
      }});
    }else{
      setServoState('closed');
    }

    return ()=>{subs.forEach(s=>s.close());};
  },[roomId,robotId,urls?.sam,urls?.voice,urls?.main,urls?.visualdata,urls?.visualllm,urls?.facecoord,urls?.servo,pushEvent]);

  // Vision V3 SSE + 演出日志上报 + D3 倾听
  useEffect(()=>{
    if(!robotId||!faceConfig?.vision_v3)return;
    const eyes=new VisionV3(),source=new EventSource(robotPath(robotId)+'/face-preview/vision');
    source.onmessage=event=>{
      const state=coreRef.current!,now=performance.now()/1000;
      const reading=eyes.read(JSON.parse(event.data),now);
      if(reading)state.alive.observeV3(reading,now,state.social.readout(now).present);
    };
    return ()=>source.close();
  },[robotId,faceConfig?.vision_v3]);

  useEffect(()=>{
    if(!robotId)return;
    const viewId=Math.random().toString(36).slice(2,10)||'0';
    const send=()=>{
      const rows=coreRef.current!.uses.splice(0).slice(-50);
      if(rows.length)void api(robotPath(robotId)+'/face-preview/backchannel','POST',{view:viewId,rows}).catch(()=>{});
      const offset=Date.now()-performance.now();
      const acts=coreRef.current!.alive.director.takeRows().slice(-50)
        .map(({at,...row})=>({ts_ms:Math.round(offset+at*1000),...row}));
      if(acts.length)void api(robotPath(robotId)+'/face-preview/performances','POST',{view:viewId,rows:acts}).catch(()=>{});
    };
    const timer=window.setInterval(send,2500);
    return ()=>{window.clearInterval(timer);send();};
  },[robotId]);

  const d3Listening=semanticListening&&chatBridge.d3Ready&&perceptionOn&&hasRenderedOnce&&!!snap.alive?.userSpeaking&&
    !snap.alive.simulated&&snap.mode==='social_gaze'&&snap.alive.attention==='listen';
  useEffect(()=>{
    if(!d3Listening){setListenerLabel('');return;}
    const seq=chatBridge.listeningSeq,gen=chatBridge.session?.generation;
    if(!seq||gen===undefined||!robotId)return;
    const controller=new AbortController();
    const timer=window.setTimeout(async()=>{
      if(performance.now()<nextListenRequest.current)return;
      const start=performance.now();
      try{
        const result=await api<{status:string;cue?:string;latency_ms?:number}>(
          robotPath(robotId)+'/realtime/listening-expression','POST',{generation:gen,seq},controller.signal);
        if(controller.signal.aborted)return;
        const state=coreRef.current!;
        if(state.speaking||state.layer.mode!=='social_gaze')return;
        if(result.status!=='ok')return;
        const cue=result.cue;
        nextListenRequest.current=start+(cue==='wait'?1250:2500);
        if(cue==='joy'||cue==='care')state.alive.sense(cue==='joy'?'good_news':'sad',performance.now()/1000);
        setListenerLabel((cue==='joy'?'微笑':cue==='care'?'关切':'继续听')+' · '+result.latency_ms+'ms');
      }catch{/* ignore */}
    },90);
    return ()=>{window.clearTimeout(timer);controller.abort();};
  },[d3Listening,chatBridge.listeningSeq,chatBridge.session?.generation,robotId]);

  // 3. 持久化 60fps 渲染循环（模型切换时不中断旧画布，直至新模型就绪光学溶入）
  useEffect(()=>{
    let alive=true,raf=0;
    const jaw=new AuditionJaw();
    const reducedMedia=window.matchMedia('(prefers-reduced-motion: reduce)');
    let lastFrameMs=performance.now(),lastUiMs=0;
    let fpsFrames=0,fpsWindowStart=performance.now(),frameTimeSum=0;

    const resize=()=>{
      const box=stageRef.current?.getBoundingClientRect();
      if(faceRef.current&&box&&box.width>10&&box.height>10){
        faceRef.current.resize(box.width,box.height);
        faceRef.current.setStageShift?.(computeStageShift(leftOpenRef.current,rightOpenRef.current,box.width),true);
      }
    };
    const resizeObs=new ResizeObserver(resize);
    if(stageRef.current)resizeObs.observe(stageRef.current);

    const onVisibility=()=>{
      if(document.visibilityState==='visible'&&alive){
        lastFrameMs=performance.now();
        fpsFrames=0;frameTimeSum=0;fpsWindowStart=performance.now();
        cancelAnimationFrame(raf);
        raf=requestAnimationFrame(tick);
      }
    };
    document.addEventListener('visibilitychange',onVisibility);

    const playback=(key:string,now:number)=>{
      const receipt=coreRef.current!.clock.cursor(key,now);
      return receipt?.source==='speaker'||receipt?.state==='ended'?receipt:auditionCursor(roomIdRef.current,key,now)??receipt;
    };

    const tick=(nowMs:number)=>{
      if(!alive)return;
      if(document.visibilityState==='hidden')return;
      raf=requestAnimationFrame(tick);
      const face=faceRef.current;
      if(!face)return;

      const tStart=performance.now();
      const dt=Math.min(0.1,Math.max(0.004,(nowMs-lastFrameMs)/1000));
      lastFrameMs=nowMs;
      const nowSec=nowMs/1000;
      const state=coreRef.current!;
      const cfg=settingsRef.current;
      const rid=roomIdRef.current;

      const timeline=state.timeline;
      let speaking=false,source:string|null=null,cursor:number|null=null;
      const live=liveAudition(rid,nowMs);
      const key=live?.key??timeline.key;
      if(key&&!timeline.isRetired(key)){
        const receipt=playback(key,nowMs);
        if(receipt){cursor=receipt.state==='playing'?receipt.samples:null;source=receipt.source;}
        else if(key===timeline.key&&timeline.firstArrival!==null&&nowMs-timeline.firstArrival>RECEIPT_WAIT_MS){
          cursor=(timeline.firstStart??0)+(nowMs-timeline.firstArrival-RECEIPT_WAIT_MS)*TTS_RATE/1000;
          source='estimate';
        }
        if(cursor!==null){
          if(key===timeline.key&&timeline.sample(cursor,state.sample)==='active'){speaking=true;timeline.prune(cursor);}
          if(live&&source==='browser_test'){
            if(!speaking){state.sample.fill(0);source='audition_jaw';}
            state.sample[ARKIT_INDEX.jawOpen]=jaw.sample(key,live.meter,nowMs,dt,speaking?state.sample[ARKIT_INDEX.jawOpen]:null);
            speaking=true;
          }
        }
      }
      if(speaking){
        restrainMouth(state.sample,DEMEANOR_MOUTH[cfg.demeanor]);
        if(source!=='audition_jaw')restrainSpeechSmile(state.sample,cfg.demeanor,timeline.semanticEmotion??cfg.cloudEmotion??null);
      }

      let speech:SpeechCue|undefined;
      if(key&&key===timeline.key){
        const ahead=speaking&&cursor!==null&&source!=='audition_jaw'?timeline.lookahead(cursor):null;
        const asking=cfg.askingTurn!==null&&timeline.chunks.at(-1)?.conversationId===cfg.askingTurn;
        speech={
          silentAhead:ahead?.silentS??0,
          until:ahead?.until??(timeline.final&&timeline.stoppedAt===null?'end':'unknown'),
          interrupted:timeline.stoppedAt!==null,
          mood:timeline.semanticEmotion??cfg.cloudEmotion??null,
          accents:ahead&&cursor!==null?timeline.accents(cursor):undefined,
          asking,
        };
        if(cursor===null&&timeline.firstArrival!==null&&timeline.stoppedAt===null){
          const lead=timeline.lookahead(timeline.firstStart??0);
          if(lead.until==='voice'){
            speech.until='voice';
            speech.silentAhead=lead.silentS+Math.max(0.05,PLAY_START_S-(nowMs-timeline.firstArrival)/1000);
          }
        }
      }

      const release=1-Math.exp(-dt/(timeline.stoppedAt===null?RELEASE_S:INTERRUPT_RELEASE_S));
      for(let i=0;i<ARKIT_COUNT;i++){
        if(speaking)state.base[i]=Math.min(1,state.sample[i]*(KEEP_GAIN.has(i)?1:cfg.gain));
        else state.base[i]-=state.base[i]*release;
      }

      state.alive.persona=cfg.personaId;state.alive.valence=cfg.valence;
      const directive=state.alive.step(nowSec,{
        speaking,
        hasManual:state.layer.hasManualActive(nowSec),
        hasCloud:state.layer.hasCloudActive(nowSec),
        idlePatrol:cfg.idlePatrol,
        perceptionEnabled:cfg.perceptionOn,
        maai:cfg.maai,
        previewYaw:cfg.previewYaw,
        previewMood:cfg.previewMood,
        energyPct:cfg.energyPct,
        dozeAfter:cfg.dozeAfter,
        demo:state.layer.previewKind!==null||cfg.previewMood!==null,
      });
      const social=cfg.perceptionOn?state.social.step(nowSec,dt,speaking):null;
      state.alive.gloomy=(social?.weights.mouthFrownLeft??0)>0.01;
      for(const kind of state.social.takeEvents()){
        if(kind==='smile'||kind==='sad')state.alive.director.mirrored(kind,nowSec,speaking?'speak':'rest');
        else state.alive.sense(kind,nowSec,{seen:true});
      }

      let head:HeadPose=state.layer.apply(
        state.base,nowSec,speaking,state.shown,cfg.gain,{...directive,reducedMotion:reducedMedia.matches},speech,social,
      );
      for(const {id,end} of state.layer.takeEnded())state.alive.director.ended(id,end);
      const use=state.alive.takeBackchannelUse();
      if(use){
        if(use.used&&!state.layer.activeNames.includes('listen_'+use.used)){delete use.used;use.skip='nodding';}
        state.uses.push(use);
      }

      if(state.poseTarget&&(Date.now()-state.poseTarget.receivedAt)<state.poseTarget.ttlMs){
        const baseDeg=headPoseToProtocolDeg(head);
        head=protocolDegToHeadPose({
          yawDeg:state.poseTarget.yawDeg??baseDeg.yawDeg,
          pitchDeg:state.poseTarget.pitchDeg??baseDeg.pitchDeg,
          rollDeg:state.poseTarget.rollDeg??baseDeg.rollDeg,
        });
      }

      let mood:string|null=null;
      let sounds:string[]=[];
      if(cfg.semanticOn){
        if(speaking){
          mood=(source==='audition_jaw'?null:timeline.semanticEmotion)??cfg.cloudEmotion??null;
          sounds=source==='audition_jaw'?[]:timeline.semanticSound;
          const soundClip=sounds.map(tag=>SOUND_ONSET_CLIPS[tag]).find(Boolean);
          const moodClip=soundClip??(mood?EMOTION_ONSET_CLIPS[mood]:undefined);
          const beatKey=moodClip?`${key??''}:${moodClip}`:null;
          if(moodClip&&beatKey&&beatKey!==state.lastMoodBeatKey&&nowSec-state.lastMoodBeatAt>=2.8){
            state.layer.trigger(moodClip,nowSec,1,'auto','speaking');
            state.lastMoodBeatKey=beatKey;state.lastMoodBeatAt=nowSec;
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

      const activeManifest=state.manifest??(simEnabledRef.current?simRef.current?.manifest??null:null);
      let activeState:ActuatorState|null=state.realState;
      if(!activeState&&simEnabledRef.current&&simRef.current&&!pausedRef.current){
        activeState=simRef.current.step(state.shown,head,dt,{speaking,mode:state.layer.mode},Date.now());
      }
      let displayHead=head;
      if(echoRef.current==='actual'&&activeState){
        const j=activeState.joints;
        if(Number.isFinite(j.neck_yaw)||Number.isFinite(j.neck_pitch)||Number.isFinite(j.neck_roll)){
          displayHead=protocolDegToHeadPose({
            yawDeg:j.neck_yaw??0,pitchDeg:j.neck_pitch??0,rollDeg:j.neck_roll??0,
          });
        }
      }
      const lipCue=speaking&&source!=='audition_jaw'?timeline.lipCue:undefined;
      servoPubRef.current?.publish({
        lipCue,roomId:rid||null,tsMs:Date.now(),mode:state.layer.mode,
        speaking,source,semanticEmotion:mood,breath:state.layer.breathLift,head,
        weights:state.shown as unknown as number[],
      });

      face.update(state.shown,displayHead,cfg.gain,state.layer.breathLift,speaking,lipCue);
      face.render();
      state.speaking=speaking;state.source=source;

      sampleVirtualServos(state.shown,head,state.targetBuf);
      const hasActual=activeState!==null;
      if(activeState)sampleActualJointsToChannels(activeState.joints,state.actualBuf);
      else state.actualBuf.fill(Number.NaN);

      if(!pausedRef.current&&state.history.record(state.targetBuf,hasActual?state.actualBuf:null,nowMs,33)){
        if(servoVisibleRef.current){
          drawStudioDualBand(neckCanvasRef.current,state.history,STUDIO_NECK_BAND,hasActual);
          drawStudioDualBand(eyeCanvasRef.current,state.history,STUDIO_EYE_BAND,hasActual);
          drawStudioDualBand(mouthCanvasRef.current,state.history,STUDIO_MOUTH_BAND,hasActual);
        }
      }

      fpsFrames++;
      frameTimeSum+=performance.now()-tStart;
      const elapsedMs=nowMs-fpsWindowStart;
      if(elapsedMs>=900&&fpsFrames>=8){
        setPerfReadout({
          fps:Math.round(fpsFrames/(elapsedMs/1000)),
          ms:Number((frameTimeSum/fpsFrames).toFixed(1)),
        });
        fpsFrames=0;frameTimeSum=0;fpsWindowStart=nowMs;
      }

      if(nowMs-lastUiMs>=75){
        lastUiMs=nowMs;
        if(simEnabledRef.current&&!state.realState&&activeState)setSimState(activeState);
        const targetDeg=headPoseToProtocolDeg(head);
        const filter=anchorFilterRef.current;
        let visibleAnchors:SiteAggregate[]=[];
        let layouts:CalloutLayout[]=[];
        let stageW=0,stageH=0;
        if(filter!=='none'){
          const allAnchors=aggregateSiteAnchors(activeManifest,activeState,targetDeg);
          visibleAnchors=filterSiteAnchors(allAnchors,filter);
          const box=stageRef.current?.getBoundingClientRect();
          stageW=Math.round(box?.width??0);stageH=Math.round(box?.height??0);
          const desktop=stageW>=1024;
          const safeLeft=desktop&&leftOpenRef.current?326:16;
          const safeRight=desktop&&rightOpenRef.current?stageW-396:stageW-16;
          const safeW=Math.max(260,safeRight-safeLeft);
          const projected:Partial<Record<AnchorSite,ProjectedAnchor>>=
            visibleAnchors.length&&face.projectAnchors
              ?face.projectAnchors(visibleAnchors.map(a=>a.site))
              :{};
          const shifted:Partial<Record<AnchorSite,ProjectedAnchor>>={};
          for(const [k,v] of Object.entries(projected) as Array<[AnchorSite,ProjectedAnchor]>){
            shifted[k]={...v,x:v.x-safeLeft};
          }
          layouts=layoutSurfaceCallouts(visibleAnchors,shifted,safeW,Math.max(300,stageH-92)).map(l=>({
            ...l,dotX:l.dotX+safeLeft,elbowX:l.elbowX+safeLeft,cardX:l.cardX+safeLeft,
          }));
        }
        const topWeights=Array.from(state.shown,(value,index)=>({name:ARKIT_NAMES[index],value}))
          .filter(item=>item.value>0.03).sort((a,b)=>b.value-a.value).slice(0,8);
        setSnap({
          speaking,source,frames:state.timeline.frames,late:state.timeline.late,
          latencyMs:state.timeline.lastLatencyMs,health:state.health,rooms:state.rooms,
          mode:state.layer.mode,activeClips:state.layer.activeNames,
          activeModel:face.activeModelActions?.()??[],
          previewLabel:state.layer.previewLabel,previewKind:state.layer.previewKind,
          poolLabel:state.layer.activePoolLabel,topWeights,
          emotion:speaking&&source!=='audition_jaw'?state.timeline.emotion:null,
          semanticMood:state.activeMood,semanticSounds:state.activeSounds,
          alive:state.alive.snapshot(nowSec,{idlePatrol:cfg.idlePatrol,perceptionEnabled:cfg.perceptionOn}),
          social:state.social.readout(nowSec),
          coord:state.coord.read(nowMs),
          targetDeg,
          targetChannels:Array.from(state.targetBuf),
          hasActual,
          anchors:visibleAnchors,
          layouts,
          stageSize:{w:stageW,h:stageH},
        });
      }
    };

    raf=requestAnimationFrame(tick);
    return ()=>{
      alive=false;
      cancelAnimationFrame(raf);
      document.removeEventListener('visibilitychange',onVisibility);
      resizeObs.disconnect();
      faceRef.current?.dispose();
      faceRef.current=null;
    };
  },[]);

  // 4. 静默后台流式加载新模型 + GSAP 光学景深交叉溶入（零生硬加载页！）
  useEffect(()=>{
    if(requestedModel===undefined&&library===null)return;
    const host=canvasHostRef.current;
    if(!host)return;
    const controller=new AbortController();
    let active=true;
    setNotice('');
    setStreamingProgress({model:targetModel,loaded:0,total:null});

    const loadAndSwap=async()=>{
      try{
        let prefetched:ArrayBuffer|undefined;
        if(targetModel&&isGlbModel(targetModel)){
          prefetched=await readGlbBuffer(targetModel,controller.signal,(loaded,total)=>{
            if(active)setStreamingProgress({model:targetModel,loaded,total});
          });
        }
        controller.signal.throwIfAborted();

        const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
        if(!reduced&&faceRef.current){
          await new Promise<void>(resolve=>{
            gsap.to(host,{autoAlpha:0.06,scale:0.992,duration:0.14,ease:'power2.in',onComplete:resolve});
          });
        }
        controller.signal.throwIfAborted();

        const nextCanvas=document.createElement('canvas');
        nextCanvas.className='fs-canvas';
        nextCanvas.setAttribute('aria-label','3D 仿生数字人 · '+modelLabel(targetModel));
        nextCanvas.title='左键旋转 · 滚轮无缝缩放 · 右键或 Shift 平移 · 双击复位';

        const initialCamPreset:CameraPreset=lensRef.current==='half'?'half':'closeup';
        const onCamPreset=(p:CameraPreset)=>setLens(p==='half'?'half':'closeup');

        const prevFace=faceRef.current;
        faceRef.current=null;
        prevFace?.dispose();
        host.replaceChildren(nextCanvas);

        let created:FaceView;
        if(targetModel){
          if(isGlbModel(targetModel)){
            const {createGlbView}=await import('./face-glb');
            created=await createGlbView(nextCanvas,targetModel,controller.signal,initialCamPreset,onCamPreset,false,{
              lighting:lightingRef.current,
              quality:qualityRef.current,
              realistic:isRealisticModel(targetModel),
              prefetchedBuffer:prefetched,
            });
          }else{
            const {createMmdView}=await import('./face-mmd');
            created=await createMmdView(nextCanvas,manualFiles,targetModel,controller.signal,initialCamPreset,onCamPreset,false,{
              lighting:lightingRef.current,
              quality:qualityRef.current,
            });
          }
        }else{
          created=await createFaceView(nextCanvas,undefined,onCamPreset,{
            lighting:lightingRef.current,
            quality:qualityRef.current,
          });
        }

        if(!active){created.dispose();return;}
        const box=stageRef.current?.getBoundingClientRect();
        const w=Math.max(1,box?.width??window.innerWidth);
        const h=Math.max(1,box?.height??window.innerHeight);
        created.setStageShift?.(computeStageShift(leftOpenRef.current,rightOpenRef.current,w),true);
        if(customLightRef.current)created.setCustomLight?.(customLightRef.current);
        created.resize(w,h);
        if(lensRef.current==='macro')created.setMacro?.();
        faceRef.current=created;
        setHasBody(Boolean(created.hasBody));
        setModelActions(created.modelActions??[]);
        if(!created.hasBody&&lensRef.current==='half')setLens('closeup');
        setRenderedModel(targetModel);
        setHasRenderedOnce(true);
        setStreamingProgress(null);

        if(!reduced){
          gsap.fromTo(host,
            {autoAlpha:0,scale:1.032},
            {autoAlpha:1,scale:1,duration:0.48,ease:'power3.out',clearProps:'transform,opacity'},
          );
        }else{
          gsap.set(host,{autoAlpha:1,scale:1});
        }
      }catch(err){
        if(!active||controller.signal.aborted)return;
        setStreamingProgress(null);
        gsap.set(host,{autoAlpha:1,scale:1});
        if(typeof targetModel==='string'){
          setNotice(`${modelLabel(targetModel)}加载失败，已自动回退白模`);
          setRequestedModel(null);
        }else{
          setNotice(err instanceof Error?err.message:'模型加载失败');
        }
      }
    };

    void loadAndSwap();
    return ()=>{active=false;controller.abort();};
  },[targetModel,library===null&&requestedModel===undefined]);

  // 动作触发回调
  const triggerCommand=useCallback((id:string,from='控制岛',source:TriggerSource='manual')=>{
    if(!coreRef.current!.layer.trigger(id,performance.now()/1000,1,source))return;
    pushEvent(COMMAND_LABELS[id]??id,from,source==='cloud'?'cloud':'manual');
  },[pushEvent]);

  const triggerRepertoire=useCallback((group:GroupId,level:Level)=>{
    if(!coreRef.current!.layer.triggerRepertoire(group,level,performance.now()/1000))return;
    pushEvent(`${group} (${level})`,'活人感表情库','repertoire');
  },[pushEvent]);

  const triggerModelAction=useCallback((action:ModelMorphAction)=>{
    coreRef.current!.layer.stopPreview();
    if(!faceRef.current?.triggerModelAction?.(action.id))return;
    pushEvent(action.label,action.group==='body'?'骨骼动作':'模型形态','model');
  },[pushEvent]);

  const playPool=useCallback((id:string|null)=>{
    const item=id?getPoolMotion(id):pickAnyPoolMotion(Math.random,lastPoolId.current);
    if(!item)return;
    lastPoolId.current=item.id;
    const label=`${item.label} (${item.id})`;
    setImportedMotion({label:item.label,motion:item.motion});
    setMotionError('');
    coreRef.current!.layer.showMotion(performance.now()/1000,label,item.motion);
    pushEvent(item.label,'Reachy 头动池','pool');
  },[pushEvent]);

  const importMotionFile=useCallback(async(file:File)=>{
    try{
      if(file.size>4*1024*1024)throw Error('动作文件需在 4 MB 以内');
      const motion=readHeadMotion(await file.text());
      const label=file.name.replace(/\.json$/i,'').slice(0,36);
      setImportedMotion({label,motion});setMotionError('');
      coreRef.current!.layer.showMotion(performance.now()/1000,label,motion);
      pushEvent(label,'导入 JSON 头动','pool');
    }catch(err){
      setMotionError(err instanceof Error?err.message:'读取动作 JSON 失败');
    }
  },[pushEvent]);

  const simulateEvent=useCallback((btn:{id:SimPerceptionEvent;label:string})=>{
    const state=coreRef.current!;
    if(btn.id==='clear'){setPersonAngle(null);setPreviewMood(null);}
    state.layer.stopPreview();
    state.alive.simulate(btn.id,performance.now()/1000);
    if(btn.id==='asked')state.layer.askBack();
    pushEvent(btn.label,'感知模拟','sim');
  },[pushEvent]);

  const cancelCurrent=useCallback(async()=>{
    coreRef.current!.layer.stopPreview();
    pulseIsland('已打断');
    if(!robotId)return;
    try{await api(robotPath(robotId)+'/cancel','POST');}catch{/* ignore */}
  },[robotId,pulseIsland]);

  const openLocalFolder=(input:HTMLInputElement)=>{
    const files=Array.from(input.files??[]).filter(f=>/\.(pmx|glb|vrm|png|jpe?g|webp)$/i.test(f.name));
    input.value='';
    const first=files.find(f=>/\.(glb|vrm)$/i.test(f.name))??files.find(f=>/\.pmx$/i.test(f.name));
    if(!first){setNotice('文件夹内未找到 GLB / VRM / PMX 模型');return;}
    setManualFiles(files);
    setRequestedModel(first);
  };

  const selectSiteAndScroll=useCallback((site:AnchorSite)=>{
    setSelectedSite(prev=>prev===site?null:site);
    setRightOpen(true);
    if(rightTab!=='servo')setRightTab('servo');
    window.setTimeout(()=>{
      document.querySelector(`[data-servo-site="${site}"]`)?.scrollIntoView({behavior:'smooth',block:'nearest'});
    },80);
  },[rightTab]);

  // 派生视图数据
  const effectiveManifest=manifest??(simEnabled?simRef.current?.manifest??null:null);
  const effectiveState=realState??(simEnabled?simState:null);
  const activeSite=hoverSite??selectedSite;
  const linkedSites=useMemo(()=>{
    const out=new Set<AnchorSite>();
    if(!activeSite||!effectiveManifest)return out;
    const groups=new Set<string>();
    for(const s of effectiveManifest.servos){
      if(s.site===activeSite&&s.linkage_group)groups.add(s.linkage_group);
    }
    if(!groups.size)return out;
    for(const s of effectiveManifest.servos){
      if(s.linkage_group&&groups.has(s.linkage_group)&&s.site!=='custom')out.add(s.site);
    }
    return out;
  },[activeSite,effectiveManifest]);

  const anchorBySite=useMemo(()=>new Map(snap.anchors.map(a=>[a.site,a])),[snap.anchors]);
  const faceHealth=healthText(snap.health,performance.now(),renderedModel==='Sora05.glb');
  const roomsOpen=CORE_CHANNELS.every(ch=>snap.rooms[ch]==='open');
  const credit=modelCredit(renderedModel);
  const playingDemo=snap.previewKind==='showcase'||snap.previewKind==='motion'||snap.previewKind==='performance';
  const attention=snap.alive?.attention??'rest';
  const busy=!hasRenderedOnce||attention!=='rest'||snap.mode==='manual'||snap.mode==='cloud'||snap.mode==='reflex'||snap.speaking;
  const vigil=snap.alive?.vigil;
  const semanticLabel=semanticEmotionText(snap.semanticMood,snap.semanticSounds);

  const lensOptions=useMemo(()=>[
    {id:'macro' as LensMode,label:'微距',title:'近距离观察五官、眼神光与嘴型细节（快捷键 1）'},
    {id:'closeup' as LensMode,label:'特写',title:'人像头肩标准取景（快捷键 2）'},
    ...(hasBody?[{id:'half' as LensMode,label:'半身',title:'展示上半身、肩颈呼吸与上肢姿态（快捷键 3）'}]:[]),
  ],[hasBody]);

  const progressPct=streamingProgress?.total
    ?Math.min(100,Math.round(streamingProgress.loaded*100/streamingProgress.total))
    :null;

  // 灵动岛状态文案
  const islandMode=streamingProgress?'loading':snap.speaking?'speaking':(islandFlash||snap.previewLabel)?'active':'idle';
  const islandText=streamingProgress
    ?(progressPct!==null
      ?`静默载入 ${modelLabel(streamingProgress.model)} · ${formatMb(streamingProgress.loaded)}/${formatMb(streamingProgress.total!)} MB`
      :`静默载入 ${modelLabel(streamingProgress.model)}…`)
    :snap.speaking?`说话中${semanticLabel?' · '+semanticLabel:''}`
    :snap.previewLabel?`演示 · ${snap.previewLabel}`
    :islandFlash?islandFlash
    :vigil==='asleep'||vigil==='drowsy'?VIGIL_LABELS[vigil]
    :`${ATTENTION_LABELS[attention]} · Y ${snap.targetDeg.yawDeg>=0?'+':''}${snap.targetDeg.yawDeg.toFixed(0)}° P ${snap.targetDeg.pitchDeg>=0?'+':''}${snap.targetDeg.pitchDeg.toFixed(0)}°`;

  const isPureView=!leftOpen&&!rightOpen;

  // 背景柔光晕坐标随 2D 柔光箱实时联动
  const backdropLightStyle=useMemo(()=>{
    const lx=customLight?50+customLight.azimuth*28:46;
    const ly=customLight?44-(customLight.elevation-0.3)*22:38;
    const warmAlpha=customLight?Math.max(0.04,0.11+customLight.warmth*0.06):0.11;
    const coolAlpha=customLight?Math.max(0.03,0.09-customLight.warmth*0.05):0.08;
    return {
      '--lx':`${lx.toFixed(1)}%`,
      '--ly':`${ly.toFixed(1)}%`,
      '--lwarm':warmAlpha.toFixed(3),
      '--lcool':coolAlpha.toFixed(3),
    } as React.CSSProperties;
  },[customLight]);

  const primaryDockItems:DockActionItem[]=[
    ...PRIMARY_DOCK_CMDS.map(cmd=>({
      id:cmd.id,label:cmd.label,disabled:!hasRenderedOnce,
      onClick:()=>triggerCommand(cmd.id,'控制岛'),
    })),
    {
      id:'showcase',label:playingDemo?'停播':'连播',accent:true,active:snap.previewKind==='showcase',
      disabled:!hasRenderedOnce||(busy&&!playingDemo),
      onClick:()=>{
        if(playingDemo)coreRef.current!.layer.stopPreview();
        else{coreRef.current!.layer.showExpressions(performance.now()/1000);pushEvent('表情连播','控制岛','manual');}
      },
    },
  ];

  const overflowDockItems:DockActionItem[]=[
    ...SECONDARY_DOCK_CMDS.map(cmd=>({
      id:cmd.id,label:cmd.label,disabled:!hasRenderedOnce,
      onClick:()=>triggerCommand(cmd.id,'控制岛'),
    })),
    {
      id:'gnm',label:snap.previewKind==='performance'?'停止 GNM':'GNM 10s',active:snap.previewKind==='performance',
      disabled:!hasRenderedOnce||(busy&&snap.previewKind!=='performance'),
      onClick:()=>{
        const layer=coreRef.current!.layer;
        if(layer.previewKind==='performance')layer.stopPreview();
        else{layer.showPerformance(performance.now()/1000,GNM_SAMPLE_CLIP);pushEvent(GNM_SAMPLE_CLIP.label,'GNM 面捕','manual');}
      },
    },
    {
      id:'pool',label:'随机头动',disabled:!hasRenderedOnce||busy,
      onClick:()=>playPool(null),
    },
  ];

  return <div className={'fs-shell'+(isPureView?' is-pure':'')} ref={shellRef} data-lighting={lighting}>
    {/* 顶部 2px Dawn-Orange 静默流式下载激光细条（零遮挡、无加载页） */}
    <div className={'fs-laser-bar'+(streamingProgress?' is-active':'')} aria-hidden="true">
      <span style={{transform:`scaleX(${progressPct!==null?Math.max(0.06,progressPct/100):0.35})`}}/>
    </div>

    {/* 全屏 100vw × 100dvh 暗房人像主舞台（含柔光晕联动 + 中画幅微胶片颗粒防色带） */}
    <div className="fs-stage-full" ref={stageRef} data-lighting={lighting} style={backdropLightStyle}>
      <div className="fs-stage-backdrop" aria-hidden="true"/>
      <div className="fs-film-grain" aria-hidden="true"/>
      <div className="fs-stage-vignette" aria-hidden="true"/>
      <div className="fs-canvas-host" ref={canvasHostRef}/>

      {/* 航天精工 3D 表面发力锚点：悬停/选中时其余锚点自动退暗聚焦，节点浮现脉冲准星 */}
      {hasRenderedOnce&&anchorFilter!=='none'&&snap.layouts.length>0&&<>
        <svg className="fs-anchor-svg" viewBox={`0 0 ${Math.max(1,snap.stageSize.w)} ${Math.max(1,snap.stageSize.h)}`}>
          {snap.layouts.map(layout=>{
            const agg=anchorBySite.get(layout.site);
            if(!agg)return null;
            const isAct=activeSite===layout.site;
            const isLinked=!isAct&&linkedSites.has(layout.site);
            const isDimmed=activeSite!==null&&!isAct&&!isLinked&&!agg.clamped;
            const stroke=agg.clamped?'#ef4444':isAct?'#fe4d00':isLinked?'#f5f5f7':agg.nearLimit?'#f59e0b':'rgba(245,245,247,0.48)';
            const opacity=isDimmed?0.12:isAct||agg.clamped?0.96:isLinked?0.78:0.38;
            return <g key={layout.site} className="fs-anchor-vec">
              <polyline fill="none" stroke={stroke} strokeOpacity={opacity}
                strokeWidth={isAct||agg.clamped?1.65:isLinked?1.25:0.95}
                strokeLinecap="round" strokeLinejoin="round"
                points={`${layout.dotX},${layout.dotY} ${layout.elbowX},${layout.elbowY} ${layout.cardX},${layout.cardY}`}/>
              {(isAct||agg.clamped)&&<circle cx={layout.dotX} cy={layout.dotY} r="7.5"
                className="fs-anchor-pulse"
                fill="none" stroke={agg.clamped?'#ef4444':'#fe4d00'} strokeWidth="1.2"/>}
              <circle cx={layout.dotX} cy={layout.dotY} r={isAct||agg.clamped?3.8:2.2}
                fill={isAct?'#fe4d00':agg.clamped?'#ef4444':'#f5f5f7'} fillOpacity={isDimmed?0.22:0.95}/>
            </g>;
          })}
        </svg>
        <div className="fs-anchor-layer" ref={anchorLayerRef}>
          {snap.layouts.map(layout=>{
            const agg=anchorBySite.get(layout.site);
            if(!agg)return null;
            const isAct=activeSite===layout.site;
            const isLinked=!isAct&&linkedSites.has(layout.site);
            const isDimmed=activeSite!==null&&!isAct&&!isLinked&&!agg.clamped;
            return <button key={layout.site} type="button"
              className={'fs-anchor-pin align-'+layout.align+(isAct?' active':'')+(isLinked?' linked':'')+(isDimmed?' dimmed':'')+(agg.clamped?' clamped':agg.nearLimit?' near':'')}
              style={{left:`${layout.cardX}px`,top:`${layout.cardY}px`}}
              onMouseEnter={()=>setHoverSite(layout.site)}
              onMouseLeave={()=>setHoverSite(null)}
              onClick={()=>selectSiteAndScroll(layout.site)}>
              <i style={{background:agg.clamped?'#ef4444':isAct?'#fe4d00':'#f5f5f7'}}/>
              <span>{agg.label}</span>
              <strong>{agg.primaryValueText}</strong>
            </button>;
          })}
        </div>
      </>}
    </div>

    {/* 顶部三段极简呼吸悬浮岛（右岛收拢为镜头 + 布光工坊，宽屏呼吸感极佳） */}
    <header className="fs-top-float">
      {/* 左岛：品牌 + 模型快切与画廊 + 机器人 */}
      <div className="fs-float-island fs-top-left">
        <a className="fs-brand" href="/" title="返回主工作台">
          <span className="fs-dawn-sun" aria-hidden="true"/>
          <strong>Annie Studio</strong>
        </a>
        <span className="fs-hairline-v" aria-hidden="true"/>
        <ModelGalleryPopover
          activeModel={targetModel}
          groupedModels={groupedModels}
          loadingModel={streamingProgress?.model??null}
          onSelect={m=>{setNotice('');setRequestedModel(m);}}
          onCycle={cycleModel}
          onOpenFolder={()=>folderInputRef.current?.click()}
        />
        <input type="file" multiple hidden ref={folderInputRef} {...{webkitdirectory:''}}
          onChange={e=>openLocalFolder(e.target)}/>
        {routes.length>0&&<select className="fs-robot-pill" aria-label="切换机器人" value={robotId}
          onChange={e=>setRobotId(e.target.value)}>
          {routes.map(r=><option key={r.robot_id} value={r.robot_id}>{r.robot_id} · {r.room_id}</option>)}
        </select>}
      </div>

      {/* 中岛：Dynamic Island 灵动状态胶囊（静默流式载入时自带圆形进度环） */}
      <div className={'fs-dynamic-island mode-'+islandMode} ref={islandRef} role="status" aria-live="polite">
        {islandMode==='loading'
          ?<svg className="fs-island-ring" viewBox="0 0 18 18" aria-hidden="true">
            <circle cx="9" cy="9" r="7" fill="none" stroke="rgba(255,255,255,0.16)" strokeWidth="2"/>
            <circle cx="9" cy="9" r="7" fill="none" stroke="#fe4d00" strokeWidth="2" strokeLinecap="round"
              strokeDasharray="44"
              strokeDashoffset={progressPct!==null?(44*(1-progressPct/100)).toFixed(1):'28'}
              transform="rotate(-90 9 9)"/>
          </svg>
          :islandMode==='speaking'
            ?<span className="fs-eq-bars" aria-hidden="true"><i/><i/><i/><i/></span>
            :<span className={'fs-island-dot mode-'+islandMode} aria-hidden="true"/>}
        <span className="fs-island-text">{islandText}</span>
        {snap.emotion&&!streamingProgress&&<span className="fs-island-sub">{emotionText(snap.emotion)}</span>}
        <span className="fs-island-meta" title={`${faceHealth.text} · Room ${roomsOpen?'在线':'连接中'} · 舵机 ${servoState==='open'?'已连':'待连'}`}>
          <i className={'fs-tiny-led '+(faceHealth.tone==='good'?'good':'warn')}/>
          <i className={'fs-tiny-led '+(roomsOpen?'good':'warn')}/>
          <i className={'fs-tiny-led '+(servoState==='open'||simEnabled?'good':'muted')}/>
        </span>
        {(snap.speaking||playingDemo)&&<button type="button" className="fs-island-stop" onClick={()=>void cancelCurrent()}
          title="立即打断当前语音或演示">
          <Square size={10}/>打断
        </button>}
      </div>

      {/* 右岛：肖像镜头（微距/特写/半身）+ 复位 + 互动影棚布光盘 */}
      <div className="fs-float-island fs-top-right">
        <SpringSegmented
          ariaLabel="肖像镜头"
          compact
          icon={<Camera size={12}/>}
          value={lens}
          onChange={applyLens}
          options={lensOptions}
        />
        <button type="button" className="fs-circle-icon" onClick={()=>faceRef.current?.resetView?.()}
          title="复位镜头视角（快捷键 R 或双击画布）" aria-label="复位镜头">
          <RotateCcw size={12}/>
        </button>
        <span className="fs-hairline-v" aria-hidden="true"/>
        <LightStudioPopover
          open={lightOpen}
          onOpenChange={setLightOpen}
          preset={lighting}
          onPresetChange={setLighting}
          customLight={customLight}
          onCustomLightChange={setCustomLight}
          quality={quality}
          onQualityChange={setQuality}
          fps={perfReadout.fps}
          frameMs={perfReadout.ms}
        />
      </div>
    </header>

    {notice&&<div className="fs-toast" role="status">
      <span>{notice}</span>
      <button type="button" onClick={()=>setNotice('')} aria-label="关闭提示">×</button>
    </div>}

    {/* 左侧悬浮毛玻璃对话抽屉（常驻挂载保持 SSE 不断线，GSAP 物理双向进出） */}
    <aside className={'fs-glass-drawer fs-drawer-left'+(leftOpen?' is-open':' is-closed')}
      ref={leftDrawerRef} aria-label="实时对话" aria-hidden={!leftOpen}>
      <FaceStudioChatPanel
        robotId={robotId}
        route={currentRoute}
        health={health}
        draftText={draftChat}
        onDraftChange={setDraftChat}
        onInterrupt={()=>void cancelCurrent()}
        onBridgeChange={setChatBridge}
        canInterrupt={snap.speaking||playingDemo}
        visible={leftOpen}
      />
    </aside>

    {/* 右侧悬浮毛玻璃控制台（舵机映射 / 动作库 / 活人感知 三合一弹性切换，GSAP 物理双向进出） */}
    <aside className={'fs-glass-drawer fs-drawer-right'+(rightOpen?' is-open':' is-closed')}
      ref={rightDrawerRef} aria-label="舵机与动作控制台" aria-hidden={!rightOpen}>
      <div className="fs-drawer-tabs">
        <SpringSegmented
          ariaLabel="控制台面板切换"
          fullWidth
          value={rightTab}
          onChange={setRightTab}
          options={RIGHT_TABS}
        />
      </div>

      {rightTab==='servo'&&<div className="fs-anchor-subbar">
        <span className="fs-subbar-label"><Sliders size={11}/>3D 表面锚点</span>
        <SpringSegmented
          ariaLabel="3D 表面发力锚点"
          compact
          value={anchorFilter}
          onChange={selectAnchorFilter}
          options={ANCHOR_OPTIONS}
        />
      </div>}

      <div className="fs-drawer-body" ref={rightBodyRef}>
        {rightTab==='servo'
          ?<FaceStudioServoPanel
            manifest={effectiveManifest}
            realState={realState}
            effectiveState={effectiveState}
            simEnabled={simEnabled}
            onToggleSim={()=>setSimEnabled(v=>!v)}
            echoMode={echoMode}
            onChangeEcho={setEchoMode}
            paused={paused}
            onTogglePause={()=>setPaused(p=>!p)}
            onRequestManifest={()=>{
              servoClientRef.current?.send(buildActuatorQuery(robotId));
              servoClientRef.current?.send(buildTelemetryLease(robotId,20,true,60));
            }}
            mode={snap.mode}
            targetDeg={snap.targetDeg}
            targetChannels={snap.targetChannels}
            hasActual={snap.hasActual}
            topWeights={snap.topWeights}
            activeSite={activeSite}
            onHoverSite={setHoverSite}
            onSelectSite={selectSiteAndScroll}
            neckCanvasRef={neckCanvasRef}
            eyeCanvasRef={eyeCanvasRef}
            mouthCanvasRef={mouthCanvasRef}
          />
          :rightTab==='actions'
            ?<FaceStudioActionsPanel
              robotId={robotId}
              loaded={hasRenderedOnce}
              busy={busy}
              mode={snap.mode}
              activeClips={snap.activeClips}
              poolLabel={snap.poolLabel}
              previewKind={snap.previewKind}
              previewLabel={snap.previewLabel}
              modelActions={modelActions}
              activeModelIds={snap.activeModel}
              recentEvents={recentEvents}
              importedMotion={importedMotion?{label:importedMotion.label,duration:importedMotion.motion.duration}:null}
              motionError={motionError}
              onTriggerCommand={(id,from)=>triggerCommand(id,from??'动作库','manual')}
              onTriggerRepertoire={triggerRepertoire}
              onTriggerModelAction={triggerModelAction}
              onClearModelActions={()=>faceRef.current?.clearModelActions?.()}
              onPlayPool={playPool}
              onToggleShowcase={()=>{
                const layer=coreRef.current!.layer;
                if(layer.previewKind==='showcase')layer.stopPreview();
                else{layer.showExpressions(performance.now()/1000);pushEvent('表情连播','动作库','manual');}
              }}
              onToggleGnm={()=>{
                const layer=coreRef.current!.layer;
                if(layer.previewKind==='performance')layer.stopPreview();
                else{layer.showPerformance(performance.now()/1000,GNM_SAMPLE_CLIP);pushEvent(GNM_SAMPLE_CLIP.label,'GNM 面捕','manual');}
              }}
              onImportMotion={file=>void importMotionFile(file)}
              onReplayImported={()=>{
                if(!importedMotion)return;
                coreRef.current!.layer.showMotion(performance.now()/1000,importedMotion.label,importedMotion.motion);
                pushEvent(importedMotion.label,'重播头动','pool');
              }}
              onFillChat={text=>{setDraftChat(text);setLeftOpen(true);}}
            />
            :<FaceStudioAlivePanel
              loaded={hasRenderedOnce}
              d3Ready={chatBridge.d3Ready}
              gain={gain}
              onGainChange={v=>{
                setGain(v);
                if(!busy&&!previewMood&&!faceRef.current?.activeModelActions?.().length){
                  coreRef.current!.layer.previewGain(performance.now()/1000);
                }
              }}
              demeanor={demeanor}
              onDemeanorChange={setDemeanor}
              follow={follow}
              onFollowChange={setFollow}
              idlePatrol={idlePatrol}
              onIdlePatrolChange={v=>{editedConfig.current.patrol=true;setIdlePatrol(v);}}
              perceptionOn={perceptionOn}
              onPerceptionOnChange={v=>{editedConfig.current.perception=true;setPerceptionOn(v);}}
              semanticOn={semanticOn}
              onSemanticOnChange={v=>{editedConfig.current.semantic=true;setSemanticOn(v);}}
              maai={maai}
              onMaaiChange={setMaai}
              semanticListening={semanticListening}
              onSemanticListeningChange={setSemanticListening}
              maaiStatus={health?.maai}
              listenerLabel={listenerLabel}
              personAngle={personAngle}
              onPersonAngleChange={setPersonAngle}
              previewMood={previewMood}
              onPreviewMoodChange={setPreviewMood}
              alive={snap.alive}
              social={snap.social}
              coord={snap.coord}
              onSimulate={simulateEvent}
              onPasser={()=>coreRef.current!.alive.simulate('passer',performance.now()/1000)}
              onLookCenter={()=>triggerCommand('look_center','感知模拟')}
            />}
      </div>
    </aside>

    {/* 沉浸模式悬浮电影字幕（左栏对话收起且正在对话时自动浮现） */}
    {!leftOpen&&(chatBridge.liveUserCaption||chatBridge.liveBotCaption)&&<div className="fs-cinema-subtitles" aria-live="polite">
      {chatBridge.liveUserCaption&&<div className="fs-sub-line user">{chatBridge.liveUserCaption}</div>}
      {chatBridge.liveBotCaption&&<div className="fs-sub-line bot">{chatBridge.liveBotCaption}</div>}
    </div>}

    {/* 极细版权与快捷键提示角标（左下角） */}
    {!leftOpen&&<div className="fs-corner-meta">
      {credit&&<span className="fs-corner-credit" title={credit.title}>{credit.text}</span>}
      <span className="fs-kbd-hint" aria-hidden="true">1/2/3 机位 · [/] 切模 · L 布光 · A 锚点 · P 纯净</span>
    </div>}

    {/* 底部居中悬浮液态磁吸鱼眼控制岛（6 项高频表情 + 折叠更多 + 5 项演播模式） */}
    <div className="fs-bottom-float">
      <FisheyeDock
        items={primaryDockItems}
        overflowItems={overflowDockItems}
        trailing={<div className="fs-dock-modes">
          <button type="button" className={'fs-mode-chip'+(leftOpen?' is-on':'')}
            onClick={()=>setLeftOpen(v=>!v)} title="展开/收起实时对话抽屉">
            <MessageSquare size={12}/><span>对话</span>
          </button>
          <button type="button" className={'fs-mode-chip'+(anchorFilter!=='none'?' is-orange':'')}
            onClick={()=>selectAnchorFilter(anchorFilter==='none'?'all':'none')} title="一键开启/隐藏 3D 表面舵机锚点（快捷键 A）">
            <Sliders size={12}/><span>锚点</span>
          </button>
          <button type="button" className={'fs-mode-chip'+(rightOpen&&rightTab==='servo'?' is-on':'')}
            onClick={()=>{setRightTab('servo');setRightOpen(v=>rightTab==='servo'?!v:true);}} title="展开/收起舵机映射">
            <Cpu size={12}/><span>舵机</span>
          </button>
          <button type="button" className={'fs-mode-chip'+(rightOpen&&rightTab==='actions'?' is-on':'')}
            onClick={()=>{setRightTab('actions');setRightOpen(v=>rightTab==='actions'?!v:true);}} title="展开/收起动作库">
            <Wand2 size={12}/><span>动作</span>
          </button>
          <button type="button" className={'fs-mode-chip'+(rightOpen&&rightTab==='alive'?' is-on':'')}
            onClick={()=>{setRightTab('alive');setRightOpen(v=>rightTab==='alive'?!v:true);}} title="展开/收起活人感知">
            <Sparkles size={12}/><span>活人</span>
          </button>
          <button type="button" className={'fs-mode-chip'+(isPureView?' is-invert':'')}
            onClick={()=>{
              if(isPureView){setRightOpen(true);}
              else{setLeftOpen(false);setRightOpen(false);}
            }} title="一键切换纯净全屏人像模式（快捷键 P）">
            <Eye size={12}/><span>{isPureView?'展开':'纯净'}</span>
          </button>
        </div>}
      />
    </div>
  </div>;
}

export default FaceStudioPage;
