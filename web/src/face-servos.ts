// 脖子与面部 12 通道虚拟舵机映射与 30 Hz 环形历史缓存（实验分支 test/audio2face）。
// 目标量纲统一归一化并标出真机角度范围，方便肉眼检验阻尼丝滑度及后续对接嵌入式连续姿态通道。
import {ARKIT_INDEX,type ArkitName} from './face-frames.ts';
import type {HeadPose} from './face-rig.ts';

export type ServoGroup='neck'|'eyes'|'mouth';
export type ServoChannel={
  id:string;
  label:string;
  group:ServoGroup;
  bipolar:boolean;  // true: -1..+1, false: 0..1
  maxDeg?:number;   // physical degree span for neck axes
  color:string;
};

export const NECK_LIMITS={
  yaw:0.55,    // ±31.5°
  pitch:0.33,  // ±18.9°
  roll:0.30,   // ±17.2°
} as const;

const RAD_TO_DEG=180/Math.PI;

export const SERVO_CHANNELS:readonly ServoChannel[]=[
  {id:'neck_yaw',label:'颈左右',group:'neck',bipolar:true,maxDeg:NECK_LIMITS.yaw*RAD_TO_DEG,color:'#38bdf8'},
  {id:'neck_pitch',label:'颈俯仰',group:'neck',bipolar:true,maxDeg:NECK_LIMITS.pitch*RAD_TO_DEG,color:'#a78bfa'},
  {id:'neck_roll',label:'颈歪头',group:'neck',bipolar:true,maxDeg:NECK_LIMITS.roll*RAD_TO_DEG,color:'#f472b6'},
  {id:'eye_x',label:'眼左右',group:'eyes',bipolar:true,color:'#34d399'},
  {id:'eye_y',label:'眼上下',group:'eyes',bipolar:true,color:'#2dd4bf'},
  {id:'eyelid_l',label:'左眼睑',group:'eyes',bipolar:false,color:'#60a5fa'},
  {id:'eyelid_r',label:'右眼睑',group:'eyes',bipolar:false,color:'#818cf8'},
  {id:'brow_l',label:'左眉',group:'eyes',bipolar:true,color:'#fbbf24'},
  {id:'brow_r',label:'右眉',group:'eyes',bipolar:true,color:'#fb923c'},
  {id:'jaw',label:'下巴',group:'mouth',bipolar:false,color:'#f87171'},
  {id:'mouth_smile',label:'嘴角',group:'mouth',bipolar:true,color:'#4ade80'},
  {id:'mouth_pucker',label:'圆唇',group:'mouth',bipolar:false,color:'#e879f9'},
];

export const SERVO_COUNT=SERVO_CHANNELS.length;

const clamp=(v:number,min:number,max:number)=>Math.min(max,Math.max(min,v));
const unit=(v:number)=>clamp(v,0,1);

/** Projects ARKit 52 weights + HeadPose (rad) into 12 normalized virtual servo targets. */
export function sampleVirtualServos(
  weights:ArrayLike<number>,
  head:HeadPose,
  out:Float32Array=new Float32Array(SERVO_COUNT),
):Float32Array{
  const w=(name:ArkitName)=>unit(weights[ARKIT_INDEX[name]]??0);
  // 0..2: Neck 3-DOF normalized to [-1, +1] against physical joint limits
  out[0]=clamp(head.yaw/NECK_LIMITS.yaw,-1,1);
  out[1]=clamp(head.pitch/NECK_LIMITS.pitch,-1,1);
  out[2]=clamp(head.roll/NECK_LIMITS.roll,-1,1);
  // 3..4: Gaze horizontal (+her left) and vertical (+up)
  const eyeXL=w('eyeLookOutLeft')-w('eyeLookInLeft');
  const eyeXR=w('eyeLookInRight')-w('eyeLookOutRight');
  const eyeYL=w('eyeLookUpLeft')-w('eyeLookDownLeft');
  const eyeYR=w('eyeLookUpRight')-w('eyeLookDownRight');
  out[3]=clamp((eyeXL+eyeXR)*0.5,-1,1);
  out[4]=clamp((eyeYL+eyeYR)*0.5,-1,1);
  // 5..6: Eyelids (0 = closed, 1 = wide open; 0.75 = relaxed open)
  out[5]=unit(0.75*(1-w('eyeBlinkLeft'))+0.25*w('eyeWideLeft')-0.25*w('eyeSquintLeft'));
  out[6]=unit(0.75*(1-w('eyeBlinkRight'))+0.25*w('eyeWideRight')-0.25*w('eyeSquintRight'));
  // 7..8: Brows (-1 frown down .. +1 raised up)
  out[7]=clamp(Math.max(w('browInnerUp'),w('browOuterUpLeft'))-w('browDownLeft'),-1,1);
  out[8]=clamp(Math.max(w('browInnerUp'),w('browOuterUpRight'))-w('browDownRight'),-1,1);
  // 9..11: Mouth / jaw channels
  out[9]=unit(w('jawOpen')-w('mouthClose'));
  const smile=(w('mouthSmileLeft')+w('mouthSmileRight'))*0.5-(w('mouthFrownLeft')+w('mouthFrownRight'))*0.5;
  out[10]=clamp(smile,-1,1);
  out[11]=unit(Math.max(w('mouthPucker'),w('mouthFunnel')*0.85));
  return out;
}

/** Formats a virtual servo value for compact UI readout (degrees for neck, percentage for face). */
export function formatServoValue(index:number,value:number):string{
  const channel=SERVO_CHANNELS[index];
  if(!channel)return '—';
  if(channel.maxDeg!=null){
    const deg=value*channel.maxDeg;
    return `${deg>=0?'+':''}${deg.toFixed(1)}°`;
  }
  const pct=Math.round(value*100);
  return channel.bipolar?`${pct>=0?'+':''}${pct}%`:`${pct}%`;
}

/** Fixed-capacity 30 Hz ring buffer (default 120 samples = 4 s) for zero-allocation oscilloscope plots. */
export class ServoHistory{
  readonly capacity:number;
  private buffer:Float32Array;
  private head=0;
  private filled=0;
  private lastSampleMs=-Infinity;

  constructor(capacity=120){
    this.capacity=Math.max(16,capacity);
    this.buffer=new Float32Array(this.capacity*SERVO_COUNT);
  }

  get length(){return this.filled;}

  /** Records at most 30 Hz (`minStepMs` ≈ 33 ms) so plots match a 30 Hz servo bus. */
  record(values:ArrayLike<number>,nowMs:number,minStepMs=33):boolean{
    if(nowMs-this.lastSampleMs<minStepMs)return false;
    this.lastSampleMs=nowMs;
    const offset=this.head*SERVO_COUNT;
    for(let i=0;i<SERVO_COUNT;i++)this.buffer[offset+i]=values[i]??0;
    this.head=(this.head+1)%this.capacity;
    if(this.filled<this.capacity)this.filled++;
    return true;
  }

  /** Value of channel `channelIndex` at chronological offset `ageIndex` (0 = oldest, length-1 = newest). */
  at(ageIndex:number,channelIndex:number):number{
    if(ageIndex<0||ageIndex>=this.filled)return 0;
    const start=this.filled<this.capacity?0:this.head;
    const slot=(start+ageIndex)%this.capacity;
    return this.buffer[slot*SERVO_COUNT+channelIndex];
  }

  latest(out:Float32Array=new Float32Array(SERVO_COUNT)):Float32Array{
    if(!this.filled){out.fill(0);return out;}
    const slot=(this.head-1+this.capacity)%this.capacity;
    const offset=slot*SERVO_COUNT;
    for(let i=0;i<SERVO_COUNT;i++)out[i]=this.buffer[offset+i];
    return out;
  }

  clear(){this.head=0;this.filled=0;this.lastSampleMs=-Infinity;}
}

/** 30 Hz 双轨环形缓存：同时记录「发往嵌入式的目标值」与「嵌入式回传的实测/影子值」（NaN 表示当前无回传）。 */
export class DualTrackHistory{
  readonly capacity:number;
  readonly channels:number;
  private targets:Float32Array;
  private actuals:Float32Array;
  private head=0;
  private filled=0;
  private lastSampleMs=-Infinity;

  constructor(channels=SERVO_COUNT,capacity=150){
    this.channels=Math.max(1,channels);
    this.capacity=Math.max(16,capacity);
    this.targets=new Float32Array(this.capacity*this.channels);
    this.actuals=new Float32Array(this.capacity*this.channels);
    this.actuals.fill(Number.NaN);
  }

  get length(){return this.filled;}

  record(targetValues:ArrayLike<number>,actualValues:ArrayLike<number>|null,nowMs:number,minStepMs=33):boolean{
    if(nowMs-this.lastSampleMs<minStepMs)return false;
    this.lastSampleMs=nowMs;
    const offset=this.head*this.channels;
    for(let i=0;i<this.channels;i++){
      this.targets[offset+i]=targetValues[i]??0;
      this.actuals[offset+i]=actualValues&&Number.isFinite(actualValues[i])?actualValues[i]:Number.NaN;
    }
    this.head=(this.head+1)%this.capacity;
    if(this.filled<this.capacity)this.filled++;
    return true;
  }

  targetAt(ageIndex:number,channelIndex:number):number{
    if(ageIndex<0||ageIndex>=this.filled)return 0;
    const start=this.filled<this.capacity?0:this.head;
    const slot=(start+ageIndex)%this.capacity;
    return this.targets[slot*this.channels+channelIndex];
  }

  actualAt(ageIndex:number,channelIndex:number):number{
    if(ageIndex<0||ageIndex>=this.filled)return Number.NaN;
    const start=this.filled<this.capacity?0:this.head;
    const slot=(start+ageIndex)%this.capacity;
    return this.actuals[slot*this.channels+channelIndex];
  }

  clear(){
    this.head=0;this.filled=0;this.lastSampleMs=-Infinity;
    this.actuals.fill(Number.NaN);
  }
}

/** 将协议坐标系下的颈部角度与关节回传值投影到与 SERVO_CHANNELS 同序的归一化数组（供双轨示波器叠加对比）。 */
export function sampleActualJointsToChannels(
  joints:Record<string,number>,
  out:Float32Array=new Float32Array(SERVO_COUNT),
):Float32Array{
  out.fill(Number.NaN);
  const maxYawDeg=NECK_LIMITS.yaw*RAD_TO_DEG;
  const maxPitchDeg=NECK_LIMITS.pitch*RAD_TO_DEG;
  const maxRollDeg=NECK_LIMITS.roll*RAD_TO_DEG;
  if(Number.isFinite(joints.neck_yaw))out[0]=clamp(joints.neck_yaw/maxYawDeg,-1,1);
  // SERVO_CHANNELS[1] follows internal HeadPose.pitch (+down); protocol neck_pitch is (+up)
  if(Number.isFinite(joints.neck_pitch))out[1]=clamp(-joints.neck_pitch/maxPitchDeg,-1,1);
  // SERVO_CHANNELS[2] follows internal HeadPose.roll (+left shoulder); protocol neck_roll is (+right shoulder)
  if(Number.isFinite(joints.neck_roll))out[2]=clamp(-joints.neck_roll/maxRollDeg,-1,1);
  if(Number.isFinite(joints.eye_x))out[3]=clamp(joints.eye_x,-1,1);
  if(Number.isFinite(joints.eye_y))out[4]=clamp(joints.eye_y,-1,1);
  if(Number.isFinite(joints.eyelid_l))out[5]=unit(joints.eyelid_l);
  if(Number.isFinite(joints.eyelid_r))out[6]=unit(joints.eyelid_r);
  if(Number.isFinite(joints.brow_l))out[7]=clamp(joints.brow_l,-1,1);
  if(Number.isFinite(joints.brow_r))out[8]=clamp(joints.brow_r,-1,1);
  if(Number.isFinite(joints.jaw_open))out[9]=unit(joints.jaw_open);
  if(Number.isFinite(joints.mouth_smile))out[10]=clamp(joints.mouth_smile,-1,1);
  if(Number.isFinite(joints.lip_pucker))out[11]=unit(joints.lip_pucker);
  return out;
}
