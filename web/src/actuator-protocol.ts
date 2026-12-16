// 主脑 ↔ 嵌入式舵机自描述、实时遥测与 3D 表面发力锚点协议层（独立频道 reb_servo）。
// 仅建模头部表情 + 视线 + 颈部 3 轴，忽略机身内部辅助传动细节；不硬编码具体机型舵机表。
import {ARKIT_INDEX,type ArkitName} from './face-frames.ts';
import type {HeadPose} from './face-rig.ts';

export const ANCHOR_SITES=[
  'neck_yaw','neck_pitch','neck_roll',
  'eye_l','eye_r',
  'eyelid_lu','eyelid_ld','eyelid_ru','eyelid_rd',
  'brow_inner_l','brow_inner_r','brow_outer_l','brow_outer_r',
  'lip_ul','lip_um','lip_ur',
  'mouth_corner_l','mouth_corner_r',
  'lip_ll','lip_lm','lip_lr',
  'jaw_open','jaw_shift',
  'lip_pucker','cheek_l','cheek_r','tongue',
  'custom',
] as const;
export type AnchorSite=typeof ANCHOR_SITES[number];
const ANCHOR_SITE_SET:ReadonlySet<string>=new Set(ANCHOR_SITES);

export type ActuatorGroup='neck'|'eye'|'eyelid'|'brow'|'mouth'|'other';
/** 显示分组顺序：始终把颈部放在最前面。 */
export const GROUP_ORDER:readonly ActuatorGroup[]=['neck','eye','eyelid','brow','mouth','other'];
export const GROUP_LABELS:Record<ActuatorGroup,string>={
  neck:'颈部 3 轴',eye:'眼球视线',eyelid:'眼睑',brow:'眉毛',mouth:'嘴部与下颌',other:'自定义执行器',
};
export const GROUP_COLORS:Record<ActuatorGroup,string>={
  neck:'#38bdf8',eye:'#2dd4bf',eyelid:'#60a5fa',brow:'#fbbf24',mouth:'#f87171',other:'#94a3b8',
};

export type FeedbackMode='commanded_shadow'|'sensor_measured';
export const FEEDBACK_MODE_LABELS:Record<FeedbackMode,string>={
  commanded_shadow:'指令影子位',
  sensor_measured:'传感器实测',
};

export type JointSpec={
  id:string;
  label:string;
  group:ActuatorGroup;
  site:AnchorSite;
  unit:'deg'|'norm';
  min:number;
  max:number;
  neutral:number;
};

export type ServoSpec={
  key:string;
  label:string;
  group:ActuatorGroup;
  site:AnchorSite;
  unit:'deg'|'norm';
  neutral:number;
  min:number;
  max:number;
  joint?:string;
  linkage_group?:string;
  role?:string;
  board?:string;
  hw_id?:string|number;
};

export type ActuatorManifest={
  schemaVersion:number;
  robotId:string;
  robotModel:string;
  firmwareRev:string;
  feedbackMode:FeedbackMode;
  acceptedStreams:string[];
  joints:JointSpec[];
  servos:ServoSpec[];
  receivedAt:number;
};

export type ActuatorFault={key:string;code:string;detail?:string};

export type ActuatorState={
  schemaVersion:number;
  robotId:string;
  seq:number;
  tsMs:number;
  feedbackMode:FeedbackMode;
  activeOwner:Record<string,string>;
  joints:Record<string,number>;
  servoAngles:number[];
  clamped:string[];
  servoTempC?:number[];
  servoLoad?:number[];
  faults?:ActuatorFault[];
  receivedAt:number;
};

export type HeadPoseTarget={
  robotId:string;
  mode:string;
  priority:string;
  yawDeg:number|null;
  pitchDeg:number|null;
  rollDeg:number|null;
  gazeX:number|null;
  gazeY:number|null;
  gazeMode:'hint'|'override';
  blendMs:number;
  ttlMs:number;
  receivedAt:number;
};

/** 3D 表面发力锚点在白模头部网格包围盒内的归一化局部坐标（+X=机器人左侧/屏幕右侧, +Y=上, +Z=前）。 */
export type SurfaceAnchorMeta={
  site:AnchorSite;
  label:string;
  group:ActuatorGroup;
  /** 相对头部包围盒中心的偏移比例 [-1..+1] */
  local:[number,number,number];
  /** 标注线外扩方向：left=画面左缘, right=画面右缘, bottom=画面下缘颈部弧 */
  rail:'left'|'right'|'bottom';
  /** 同侧垂直排序权重（越小越靠上） */
  order:number;
};

export const SURFACE_ANCHORS:Record<Exclude<AnchorSite,'custom'>,SurfaceAnchorMeta>={
  neck_yaw:{site:'neck_yaw',label:'颈左右',group:'neck',local:[0,-0.64,0.06],rail:'bottom',order:0},
  neck_pitch:{site:'neck_pitch',label:'颈俯仰',group:'neck',local:[-0.14,-0.56,0.14],rail:'bottom',order:1},
  neck_roll:{site:'neck_roll',label:'颈歪头',group:'neck',local:[0.14,-0.56,0.14],rail:'bottom',order:2},

  brow_outer_r:{site:'brow_outer_r',label:'右外眉',group:'brow',local:[-0.27,0.23,0.34],rail:'left',order:10},
  brow_inner_r:{site:'brow_inner_r',label:'右内眉',group:'brow',local:[-0.11,0.21,0.44],rail:'left',order:12},
  eyelid_ru:{site:'eyelid_ru',label:'右上眼睑',group:'eyelid',local:[-0.18,0.14,0.42],rail:'left',order:20},
  eye_r:{site:'eye_r',label:'右眼球',group:'eye',local:[-0.18,0.10,0.44],rail:'left',order:25},
  eyelid_rd:{site:'eyelid_rd',label:'右下眼睑',group:'eyelid',local:[-0.18,0.05,0.43],rail:'left',order:30},
  cheek_r:{site:'cheek_r',label:'右脸颊',group:'mouth',local:[-0.26,-0.06,0.38],rail:'left',order:38},
  lip_ur:{site:'lip_ur',label:'上唇右',group:'mouth',local:[-0.08,-0.17,0.47],rail:'left',order:45},
  mouth_corner_r:{site:'mouth_corner_r',label:'右嘴角',group:'mouth',local:[-0.16,-0.21,0.43],rail:'left',order:52},
  lip_lr:{site:'lip_lr',label:'下唇右',group:'mouth',local:[-0.08,-0.25,0.46],rail:'left',order:60},
  jaw_shift:{site:'jaw_shift',label:'下巴侧移',group:'mouth',local:[-0.10,-0.37,0.42],rail:'left',order:70},

  brow_outer_l:{site:'brow_outer_l',label:'左外眉',group:'brow',local:[0.27,0.23,0.34],rail:'right',order:10},
  brow_inner_l:{site:'brow_inner_l',label:'左内眉',group:'brow',local:[0.11,0.21,0.44],rail:'right',order:12},
  eyelid_lu:{site:'eyelid_lu',label:'左上眼睑',group:'eyelid',local:[0.18,0.14,0.42],rail:'right',order:20},
  eye_l:{site:'eye_l',label:'左眼球',group:'eye',local:[0.18,0.10,0.44],rail:'right',order:25},
  eyelid_ld:{site:'eyelid_ld',label:'左下眼睑',group:'eyelid',local:[0.18,0.05,0.43],rail:'right',order:30},
  cheek_l:{site:'cheek_l',label:'左脸颊',group:'mouth',local:[0.26,-0.06,0.38],rail:'right',order:38},
  lip_um:{site:'lip_um',label:'上唇中',group:'mouth',local:[0,-0.16,0.49],rail:'right',order:42},
  lip_ul:{site:'lip_ul',label:'上唇左',group:'mouth',local:[0.08,-0.17,0.47],rail:'right',order:47},
  mouth_corner_l:{site:'mouth_corner_l',label:'左嘴角',group:'mouth',local:[0.16,-0.21,0.43],rail:'right',order:54},
  lip_pucker:{site:'lip_pucker',label:'圆唇',group:'mouth',local:[0.05,-0.21,0.49],rail:'right',order:57},
  lip_ll:{site:'lip_ll',label:'下唇左',group:'mouth',local:[0.08,-0.25,0.46],rail:'right',order:62},
  lip_lm:{site:'lip_lm',label:'下唇中',group:'mouth',local:[0,-0.26,0.48],rail:'right',order:67},
  tongue:{site:'tongue',label:'舌',group:'mouth',local:[0,-0.22,0.44],rail:'right',order:69},
  jaw_open:{site:'jaw_open',label:'下巴开合',group:'mouth',local:[0,-0.39,0.43],rail:'right',order:74},
};

export const ANCHOR_SITE_LIST=Object.keys(SURFACE_ANCHORS) as Array<Exclude<AnchorSite,'custom'>>;

const RAD_TO_DEG=180/Math.PI;
const DEG_TO_RAD=Math.PI/180;
const clamp=(v:number,lo:number,hi:number)=>Math.min(hi,Math.max(lo,v));
const num=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)?v:null;
const str=(v:unknown)=>typeof v==='string'&&v.trim()?v.trim():null;

/** 将内部 3D HeadPose（弧度：pitch+=低头, yaw+=左转, roll+=向左肩歪）转为协议统一角度（yaw+=左转, pitch+=抬头, roll+=向右肩歪）。 */
export function headPoseToProtocolDeg(pose:HeadPose):{yawDeg:number;pitchDeg:number;rollDeg:number}{
  return {
    yawDeg:pose.yaw*RAD_TO_DEG,
    pitchDeg:-pose.pitch*RAD_TO_DEG,
    rollDeg:-pose.roll*RAD_TO_DEG,
  };
}

/** 将协议统一角度（deg）转回 3D HeadPose（弧度）。 */
export function protocolDegToHeadPose(deg:{yawDeg?:number;pitchDeg?:number;rollDeg?:number}):HeadPose{
  return {
    yaw:(deg.yawDeg??0)*DEG_TO_RAD,
    pitch:-(deg.pitchDeg??0)*DEG_TO_RAD,
    roll:-(deg.rollDeg??0)*DEG_TO_RAD,
  };
}

function normalizeGroup(value:unknown):ActuatorGroup{
  if(value==='neck'||value==='eye'||value==='eyelid'||value==='brow'||value==='mouth'||value==='other')return value;
  if(value==='eyes')return 'eye';
  if(value==='jaw'||value==='lips')return 'mouth';
  return 'other';
}

function normalizeSite(value:unknown):AnchorSite{
  if(typeof value==='string'&&ANCHOR_SITE_SET.has(value))return value as AnchorSite;
  return 'custom';
}

function normalizeFeedbackMode(value:unknown):FeedbackMode{
  return value==='sensor_measured'?'sensor_measured':'commanded_shadow';
}

function unwrapPayload(message:unknown,expectedType:string):Record<string,unknown>|null{
  if(!message||typeof message!=='object')return null;
  const m=message as Record<string,unknown>;
  if(m.type!==expectedType)return null;
  if(m.data&&typeof m.data==='object'&&!Array.isArray(m.data))return m.data as Record<string,unknown>;
  return m;
}

export function decodeActuatorManifest(message:unknown,robotId?:string,now=Date.now()):ActuatorManifest|null{
  const body=unwrapPayload(message,'robot.actuators.manifest');
  if(!body)return null;
  const rid=str(body.robot_id)??robotId??'';
  if(robotId&&rid&&rid!==robotId)return null;
  const joints:JointSpec[]=[];
  if(Array.isArray(body.joints)){
    for(const raw of body.joints){
      if(!raw||typeof raw!=='object')continue;
      const item=raw as Record<string,unknown>;
      const id=str(item.id);
      if(!id)continue;
      const min=num(item.min)??-1;
      const max=num(item.max)??1;
      const neutral=num(item.neutral)??0;
      joints.push({
        id,
        label:str(item.label)??id,
        group:normalizeGroup(item.group),
        site:normalizeSite(item.site),
        unit:item.unit==='deg'?'deg':'norm',
        min:Math.min(min,max),
        max:Math.max(min,max),
        neutral,
      });
    }
  }
  const servos:ServoSpec[]=[];
  if(Array.isArray(body.servos)){
    for(const raw of body.servos){
      if(!raw||typeof raw!=='object')continue;
      const item=raw as Record<string,unknown>;
      const key=str(item.key);
      if(!key)continue;
      const min=num(item.min)??0;
      const max=num(item.max)??180;
      const neutral=num(item.neutral)??(min+max)*0.5;
      servos.push({
        key,
        label:str(item.label)??key,
        group:normalizeGroup(item.group),
        site:normalizeSite(item.site),
        unit:item.unit==='norm'?'norm':'deg',
        neutral,
        min:Math.min(min,max),
        max:Math.max(min,max),
        joint:str(item.joint)??undefined,
        linkage_group:str(item.linkage_group)??undefined,
        role:str(item.role)??undefined,
        board:str(item.board)??undefined,
        hw_id:typeof item.hw_id==='number'||typeof item.hw_id==='string'?item.hw_id:undefined,
      });
    }
  }
  if(!joints.length&&!servos.length)return null;
  const accepted=Array.isArray(body.accepted_streams)
    ?body.accepted_streams.filter((x):x is string=>typeof x==='string'&&x.trim().length>0):[];
  return {
    schemaVersion:num(body.schema_version)??1,
    robotId:rid,
    robotModel:str(body.robot_model)??'unknown-robot',
    firmwareRev:str(body.firmware_rev)??'—',
    feedbackMode:normalizeFeedbackMode(body.feedback_mode),
    acceptedStreams:accepted,
    joints,
    servos,
    receivedAt:now,
  };
}

export function decodeActuatorState(message:unknown,robotId?:string,now=Date.now()):ActuatorState|null{
  const body=unwrapPayload(message,'robot.actuators.state');
  if(!body)return null;
  const rid=str(body.robot_id)??robotId??'';
  if(robotId&&rid&&rid!==robotId)return null;
  const joints:Record<string,number>={};
  if(body.joints&&typeof body.joints==='object'&&!Array.isArray(body.joints)){
    for(const [k,v] of Object.entries(body.joints as Record<string,unknown>)){
      const n=num(v);
      if(n!==null)joints[k]=n;
    }
  }
  const activeOwner:Record<string,string>={};
  if(body.active_owner&&typeof body.active_owner==='object'&&!Array.isArray(body.active_owner)){
    for(const [k,v] of Object.entries(body.active_owner as Record<string,unknown>)){
      const s=str(v);
      if(s)activeOwner[k]=s;
    }
  }
  const servoAngles=Array.isArray(body.servo_angles)
    ?body.servo_angles.map(v=>num(v)??Number.NaN):[];
  const clamped=Array.isArray(body.clamped)
    ?body.clamped.filter((x):x is string=>typeof x==='string'&&x.trim().length>0):[];
  const servoTempC=Array.isArray(body.servo_temp_c)?body.servo_temp_c.map(v=>num(v)??Number.NaN):undefined;
  const servoLoad=Array.isArray(body.servo_load)?body.servo_load.map(v=>num(v)??Number.NaN):undefined;
  const faults:ActuatorFault[]|undefined=Array.isArray(body.faults)
    ?body.faults.flatMap(raw=>{
      if(!raw||typeof raw!=='object')return [];
      const f=raw as Record<string,unknown>;
      const key=str(f.key),code=str(f.code);
      return key&&code?[{key,code,detail:str(f.detail)??undefined}]:[];
    }):undefined;
  return {
    schemaVersion:num(body.schema_version)??1,
    robotId:rid,
    seq:num(body.seq)??0,
    tsMs:num((message as Record<string,unknown>).ts)??num(body.ts_ms)??now,
    feedbackMode:normalizeFeedbackMode(body.feedback_mode),
    activeOwner,
    joints,
    servoAngles,
    clamped,
    servoTempC,
    servoLoad,
    faults,
    receivedAt:now,
  };
}

export function decodeHeadPoseTarget(message:unknown,robotId?:string,now=Date.now()):HeadPoseTarget|null{
  const body=unwrapPayload(message,'head.pose.target');
  if(!body)return null;
  const rid=str(body.robot_id)??robotId??'';
  if(robotId&&rid&&rid!==robotId)return null;
  const head=body.head&&typeof body.head==='object'?body.head as Record<string,unknown>:{};
  const gaze=body.gaze&&typeof body.gaze==='object'?body.gaze as Record<string,unknown>:{};
  return {
    robotId:rid,
    mode:str(body.mode)??'idle',
    priority:str(body.priority)??'normal',
    yawDeg:num(head.yaw_deg),
    pitchDeg:num(head.pitch_deg),
    rollDeg:num(head.roll_deg),
    gazeX:num(gaze.x),
    gazeY:num(gaze.y),
    gazeMode:gaze.mode==='override'?'override':'hint',
    blendMs:clamp(num(body.blend_ms)??200,16,4000),
    ttlMs:clamp(num(body.ttl_ms)??1500,100,15000),
    receivedAt:now,
  };
}

export function buildActuatorQuery(robotId:string,now=Date.now()){
  return {type:'robot.actuators.query',ts:now,data:{protocol_version:1,robot_id:robotId}};
}

export function buildTelemetryLease(robotId:string,hz:number,includeServos=true,ttlS=60,now=Date.now()){
  return {
    type:'robot.actuators.telemetry_set',
    ts:now,
    data:{protocol_version:1,robot_id:robotId,hz:clamp(Math.round(hz),0,30),include_servos:includeServos,ttl_s:clamp(Math.round(ttlS),5,300)},
  };
}

/** 计算每个舵机在安全软限位区间内的归一化位置 [0..1] 与限位裕度（单向机构在中立位停驻不算触限）。 */
export function servoLimitRatio(spec:ServoSpec,angle:number):{ratio:number;neutralRatio:number;nearLimit:boolean;clamped:boolean}{
  const span=Math.max(1e-4,spec.max-spec.min);
  const ratio=clamp((angle-spec.min)/span,0,1);
  const neutralRatio=clamp((spec.neutral-spec.min)/span,0,1);
  const lowActive=spec.neutral-spec.min>0.5;
  const highActive=spec.max-spec.neutral>0.5;
  const clamped=(lowActive&&angle<=spec.min+0.25)||(highActive&&angle>=spec.max-0.25);
  const nearLimit=!clamped&&(
    (lowActive&&(angle-spec.min)/Math.max(0.5,spec.neutral-spec.min)<=0.08)||
    (highActive&&(spec.max-angle)/Math.max(0.5,spec.max-spec.neutral)<=0.08)
  );
  return {ratio,neutralRatio,nearLimit,clamped};
}

/** 构造一套通用标准的头部+颈部自描述示例清单，用于无真机时的本地自测与演示（严格遵循仅头部+颈部约定）。 */
export function createDemoManifest(robotId:string,now=Date.now()):ActuatorManifest{
  return {
    schemaVersion:1,
    robotId,
    robotModel:'demo-head-rig-v1',
    firmwareRev:'sim-1.0',
    feedbackMode:'commanded_shadow',
    acceptedStreams:['face_frames.arkit52','head.pose.target','action_trigger'],
    joints:[
      {id:'neck_yaw',label:'颈左右',group:'neck',site:'neck_yaw',unit:'deg',min:-45,max:45,neutral:0},
      {id:'neck_pitch',label:'颈俯仰',group:'neck',site:'neck_pitch',unit:'deg',min:-20,max:25,neutral:0},
      {id:'neck_roll',label:'颈歪头',group:'neck',site:'neck_roll',unit:'deg',min:-18,max:18,neutral:0},
      {id:'eye_x',label:'眼左右',group:'eye',site:'eye_l',unit:'norm',min:-1,max:1,neutral:0},
      {id:'eye_y',label:'眼上下',group:'eye',site:'eye_l',unit:'norm',min:-1,max:1,neutral:0},
      {id:'eyelid_l',label:'左眼睑',group:'eyelid',site:'eyelid_lu',unit:'norm',min:0,max:1,neutral:0.75},
      {id:'eyelid_r',label:'右眼睑',group:'eyelid',site:'eyelid_ru',unit:'norm',min:0,max:1,neutral:0.75},
      {id:'brow_l',label:'左内眉',group:'brow',site:'brow_inner_l',unit:'norm',min:-1,max:1,neutral:0},
      {id:'brow_r',label:'右内眉',group:'brow',site:'brow_inner_r',unit:'norm',min:-1,max:1,neutral:0},
      {id:'jaw_open',label:'下巴开合',group:'mouth',site:'jaw_open',unit:'norm',min:0,max:1,neutral:0},
      {id:'mouth_smile',label:'嘴角上扬',group:'mouth',site:'mouth_corner_l',unit:'norm',min:-1,max:1,neutral:0},
    ],
    servos:[
      // 颈部优先放在最前
      {key:'neck_yaw_m',label:'颈水平',group:'neck',site:'neck_yaw',unit:'deg',neutral:90,min:45,max:135,joint:'neck_yaw',role:'primary'},
      {key:'neck_pitch_l',label:'颈俯仰左',group:'neck',site:'neck_pitch',unit:'deg',neutral:90,min:65,max:110,joint:'neck_pitch',linkage_group:'neck_dual'},
      {key:'neck_pitch_r',label:'颈俯仰右',group:'neck',site:'neck_roll',unit:'deg',neutral:90,min:70,max:115,joint:'neck_roll',linkage_group:'neck_dual'},
      // 眼球与眼睑
      {key:'eye_l_h',label:'左眼水平',group:'eye',site:'eye_l',unit:'deg',neutral:90,min:70,max:110,joint:'eye_x',linkage_group:'eye_gaze_h'},
      {key:'eye_r_h',label:'右眼水平',group:'eye',site:'eye_r',unit:'deg',neutral:90,min:70,max:110,joint:'eye_x',linkage_group:'eye_gaze_h'},
      {key:'eye_l_v',label:'左眼垂直',group:'eye',site:'eye_l',unit:'deg',neutral:90,min:70,max:110,joint:'eye_y',linkage_group:'eye_gaze_v'},
      {key:'eye_r_v',label:'右眼垂直',group:'eye',site:'eye_r',unit:'deg',neutral:90,min:70,max:110,joint:'eye_y',linkage_group:'eye_gaze_v'},
      {key:'eyelid_lu',label:'左上眼睑',group:'eyelid',site:'eyelid_lu',unit:'deg',neutral:85,min:60,max:110,joint:'eyelid_l'},
      {key:'eyelid_ld',label:'左下眼睑',group:'eyelid',site:'eyelid_ld',unit:'deg',neutral:90,min:70,max:110,joint:'eyelid_l'},
      {key:'eyelid_ru',label:'右上眼睑',group:'eyelid',site:'eyelid_ru',unit:'deg',neutral:95,min:70,max:120,joint:'eyelid_r'},
      {key:'eyelid_rd',label:'右下眼睑',group:'eyelid',site:'eyelid_rd',unit:'deg',neutral:90,min:70,max:110,joint:'eyelid_r'},
      // 眉毛
      {key:'brow_inner_l',label:'左内眉',group:'brow',site:'brow_inner_l',unit:'deg',neutral:90,min:75,max:105,joint:'brow_l'},
      {key:'brow_inner_r',label:'右内眉',group:'brow',site:'brow_inner_r',unit:'deg',neutral:90,min:75,max:105,joint:'brow_r'},
      // 嘴部与下巴
      {key:'jaw_l',label:'下巴左驱',group:'mouth',site:'jaw_open',unit:'deg',neutral:90,min:76,max:90,joint:'jaw_open',linkage_group:'jaw_sync'},
      {key:'jaw_r',label:'下巴右驱',group:'mouth',site:'jaw_open',unit:'deg',neutral:90,min:90,max:104,joint:'jaw_open',linkage_group:'jaw_sync'},
      {key:'jaw_shift',label:'下巴侧移',group:'mouth',site:'jaw_shift',unit:'deg',neutral:90,min:75,max:105},
      {key:'lip_ul',label:'上唇左',group:'mouth',site:'lip_ul',unit:'deg',neutral:90,min:72,max:108},
      {key:'lip_um',label:'上唇中',group:'mouth',site:'lip_um',unit:'deg',neutral:90,min:72,max:108},
      {key:'lip_ur',label:'上唇右',group:'mouth',site:'lip_ur',unit:'deg',neutral:90,min:72,max:108},
      {key:'corner_l',label:'左嘴角',group:'mouth',site:'mouth_corner_l',unit:'deg',neutral:90,min:72,max:108,joint:'mouth_smile'},
      {key:'corner_r',label:'右嘴角',group:'mouth',site:'mouth_corner_r',unit:'deg',neutral:90,min:72,max:108,joint:'mouth_smile'},
      {key:'lip_ll',label:'下唇左',group:'mouth',site:'lip_ll',unit:'deg',neutral:90,min:78,max:104},
      {key:'lip_lm',label:'下唇中',group:'mouth',site:'lip_lm',unit:'deg',neutral:90,min:78,max:104},
      {key:'lip_lr',label:'下唇右',group:'mouth',site:'lip_lr',unit:'deg',neutral:90,min:78,max:104},
    ],
    receivedAt:now,
  };
}

/** 本地嵌入式行为模拟器：模拟一阶阻尼滞后、限速与软限位钳制，便于无真机时完整联调目标/回传双轨曲线与 3D 表面锚点。 */
export class SimulatedActuatorDevice{
  readonly manifest:ActuatorManifest;
  private angles:Float32Array;
  private seq=0;

  constructor(robotId:string,now=Date.now()){
    this.manifest=createDemoManifest(robotId,now);
    this.angles=new Float32Array(this.manifest.servos.map(s=>s.neutral));
  }

  step(
    weights:ArrayLike<number>,
    head:HeadPose,
    dtSec:number,
    context:{speaking:boolean;mode:string},
    now=Date.now(),
  ):ActuatorState{
    const w=(name:ArkitName)=>clamp(weights[ARKIT_INDEX[name]]??0,0,1);
    const {yawDeg,pitchDeg,rollDeg}=headPoseToProtocolDeg(head);
    const eyeX=clamp(((w('eyeLookOutLeft')-w('eyeLookInLeft'))+(w('eyeLookInRight')-w('eyeLookOutRight')))*0.5,-1,1);
    const eyeY=clamp(((w('eyeLookUpLeft')-w('eyeLookDownLeft'))+(w('eyeLookUpRight')-w('eyeLookDownRight')))*0.5,-1,1);
    const lidL=clamp(0.75*(1-w('eyeBlinkLeft'))+0.25*w('eyeWideLeft')-0.25*w('eyeSquintLeft'),0,1);
    const lidR=clamp(0.75*(1-w('eyeBlinkRight'))+0.25*w('eyeWideRight')-0.25*w('eyeSquintRight'),0,1);
    const browL=clamp(Math.max(w('browInnerUp'),w('browOuterUpLeft'))-w('browDownLeft'),-1,1);
    const browR=clamp(Math.max(w('browInnerUp'),w('browOuterUpRight'))-w('browDownRight'),-1,1);
    const jawOpen=clamp(w('jawOpen')-w('mouthClose'),0,1);
    const jawLat=clamp(w('jawLeft')-w('jawRight'),-1,1);
    const smileL=clamp(w('mouthSmileLeft')-w('mouthFrownLeft'),-1,1);
    const smileR=clamp(w('mouthSmileRight')-w('mouthFrownRight'),-1,1);
    const ulL=w('mouthUpperUpLeft'),ulR=w('mouthUpperUpRight'),ulM=clamp((ulL+ulR)*0.5+w('mouthFunnel')*0.35,0,1);
    const llL=w('mouthLowerDownLeft'),llR=w('mouthLowerDownRight'),llM=clamp((llL+llR)*0.5+w('mouthFunnel')*0.25,0,1);

    const targets:Record<string,number>={
      neck_yaw_m:90+yawDeg,
      neck_pitch_l:90+pitchDeg-rollDeg*0.65,
      neck_pitch_r:90-pitchDeg-rollDeg*0.65,
      eye_l_h:90+eyeX*20,
      eye_r_h:90+eyeX*20,
      eye_l_v:90+eyeY*20,
      eye_r_v:90-eyeY*20,
      eyelid_lu:60+lidL*50,
      eyelid_ld:90-(1-lidL)*16+w('cheekSquintLeft')*14,
      eyelid_ru:120-lidR*50,
      eyelid_rd:90+(1-lidR)*16-w('cheekSquintRight')*14,
      brow_inner_l:90+browL*15,
      brow_inner_r:90-browR*15,
      jaw_l:90-jawOpen*14,
      jaw_r:90+jawOpen*14,
      jaw_shift:90-jawLat*15,
      lip_ul:90-ulL*18,
      lip_um:90-ulM*18,
      lip_ur:90+ulR*18,
      corner_l:90+smileL*18,
      corner_r:90-smileR*18,
      lip_ll:90+llL*14-w('mouthPressLeft')*10,
      lip_lm:90+llM*14,
      lip_lr:90-llR*14+w('mouthPressRight')*10,
    };

    const alphaNeck=1-Math.exp(-Math.max(0.005,dtSec)*9.5);
    const alphaFace=1-Math.exp(-Math.max(0.005,dtSec)*18);
    const clamped:string[]=[];
    const outAngles:number[]=[];

    this.manifest.servos.forEach((spec,i)=>{
      const raw=targets[spec.key]??spec.neutral;
      const bounded=clamp(raw,spec.min,spec.max);
      const alpha=spec.group==='neck'?alphaNeck:alphaFace;
      const next=this.angles[i]+(bounded-this.angles[i])*alpha;
      this.angles[i]=clamp(next,spec.min,spec.max);
      const rounded=Math.round(this.angles[i]*10)/10;
      outAngles.push(rounded);
      const lim=servoLimitRatio(spec,rounded);
      if(Math.abs(raw-bounded)>0.2||lim.clamped){
        clamped.push(spec.key);
      }
    });

    const a=(key:string)=>{
      const idx=this.manifest.servos.findIndex(s=>s.key===key);
      return idx>=0?outAngles[idx]:90;
    };
    const actualPitch=((a('neck_pitch_l')-90)-(a('neck_pitch_r')-90))*0.5;
    const actualRoll=-((a('neck_pitch_l')-90)+(a('neck_pitch_r')-90))/(2*0.65);

    this.seq++;
    return {
      schemaVersion:1,
      robotId:this.manifest.robotId,
      seq:this.seq,
      tsMs:now,
      feedbackMode:'commanded_shadow',
      activeOwner:{
        neck:context.mode==='speaking'||context.mode==='cloud'||context.mode==='manual'?'head.pose.target':
          context.mode==='social_gaze'?'local_face_track':'idle_patrol',
        eyes:context.mode==='social_gaze'?'local_face_track':'head.pose.target',
        eyelid:'local_blink',
        brow:context.speaking?'face_frames':'idle',
        mouth:context.speaking?'face_frames':'idle',
      },
      joints:{
        neck_yaw:Math.round((a('neck_yaw_m')-90)*10)/10,
        neck_pitch:Math.round(actualPitch*10)/10,
        neck_roll:Math.round(actualRoll*10)/10,
        eye_x:Math.round(((a('eye_l_h')-90)/20)*1000)/1000,
        eye_y:Math.round(((a('eye_l_v')-90)/20)*1000)/1000,
        eyelid_l:Math.round(((a('eyelid_lu')-60)/50)*1000)/1000,
        eyelid_r:Math.round(((120-a('eyelid_ru'))/50)*1000)/1000,
        brow_l:Math.round(((a('brow_inner_l')-90)/15)*1000)/1000,
        brow_r:Math.round(((90-a('brow_inner_r'))/15)*1000)/1000,
        jaw_open:Math.round(((90-a('jaw_l'))/14)*1000)/1000,
        mouth_smile:Math.round((((a('corner_l')-90)+(90-a('corner_r')))/36)*1000)/1000,
      },
      servoAngles:outAngles,
      clamped,
      receivedAt:now,
    };
  }
}
