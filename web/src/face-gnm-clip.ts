// Google GNM Head v4（OpenXR 68 + 4 骨骼旋转）到项目统一 ARKit 52 + HeadPose 的纯数据映射与回放。
// 纯计算模块，不依赖 DOM / Three.js，供表情预览工作台和单元测试共用。
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES,type ArkitName} from './face-frames.ts';
import type {HeadPose} from './face-rig.ts';
import {GNM_SAMPLE_RAW} from './face-gnm-sample.ts';

export type FacePerformanceRaw={
  id:string;
  label:string;
  fps:number;
  frames:number;
  duration:number;
  weightsU8B64:string;
  headMradI16B64:string;
};

export type FacePerformanceClip={
  id:string;
  label:string;
  fps:number;
  frames:number;
  duration:number;
  sample:(t:number,outWeights:Float32Array)=>HeadPose;
};

const clamp01=(v:number)=>v<=0?0:v>=1?1:v;
const smooth=(x:number)=>{const t=clamp01(x);return t*t*(3-2*t);};

/** 眼睛视线权重与角度的换算基准（弧度），与 face-scene.ts 保持一致。 */
export const GNM_EYE_YAW_RAD=0.45;
export const GNM_EYE_PITCH_RAD=0.32;

/**
 * 将单帧 OpenXR 68 通道（经 GNM 官方眨眼校准后）映射为标准 ARKit 52 权重。
 * 眼球视线优先采用 GNM 骨骼共轭视线（`eyeYawRad` 向她左为正，`eyePitchRad` 向下为正）；
 * 未提供骨骼视线时回退到 OpenXR `eyes_look_*` 通道，并自动完成左右方向到 In/Out 的解剖换算。
 */
export function openxr68ToArkit52(
  openxr:Readonly<Record<string,number>>,
  out:Float32Array=new Float32Array(ARKIT_COUNT),
  eyeAngles?:{yawRad:number;pitchRad:number}|null,
):Float32Array{
  out.fill(0);
  const g=(name:string)=>clamp01(openxr[name]??0);
  const set=(name:ArkitName,value:number)=>{out[ARKIT_INDEX[name]]=clamp01(value);};

  set('browDownLeft',g('brow_lowerer_l'));
  set('browDownRight',g('brow_lowerer_r'));
  set('browInnerUp',0.5*(g('inner_brow_raiser_l')+g('inner_brow_raiser_r')));
  set('browOuterUpLeft',g('outer_brow_raiser_l'));
  set('browOuterUpRight',g('outer_brow_raiser_r'));

  set('cheekPuff',0.5*(g('cheek_puff_l')+g('cheek_puff_r')));
  set('cheekSquintLeft',g('cheek_raiser_l')+0.35*g('lid_tightener_l'));
  set('cheekSquintRight',g('cheek_raiser_r')+0.35*g('lid_tightener_r'));

  set('eyeBlinkLeft',g('eyes_closed_l'));
  set('eyeBlinkRight',g('eyes_closed_r'));

  if(eyeAngles){
    const yaw=eyeAngles.yawRad/GNM_EYE_YAW_RAD;
    const pitch=eyeAngles.pitchRad/GNM_EYE_PITCH_RAD;
    set('eyeLookOutLeft',yaw);
    set('eyeLookInRight',yaw);
    set('eyeLookInLeft',-yaw);
    set('eyeLookOutRight',-yaw);
    set('eyeLookDownLeft',pitch);
    set('eyeLookDownRight',pitch);
    set('eyeLookUpLeft',-pitch);
    set('eyeLookUpRight',-pitch);
  }else{
    set('eyeLookDownLeft',g('eyes_look_down_l'));
    set('eyeLookDownRight',g('eyes_look_down_r'));
    set('eyeLookUpLeft',g('eyes_look_up_l'));
    set('eyeLookUpRight',g('eyes_look_up_r'));
    // OpenXR 左/右是空间方向，ARKit In/Out 是鼻侧/耳侧：左眼向左看=Out，右眼向左看=In。
    set('eyeLookOutLeft',g('eyes_look_left_l'));
    set('eyeLookInRight',g('eyes_look_left_r'));
    set('eyeLookInLeft',g('eyes_look_right_l'));
    set('eyeLookOutRight',g('eyes_look_right_r'));
  }

  set('eyeSquintLeft',g('lid_tightener_l'));
  set('eyeSquintRight',g('lid_tightener_r'));
  set('eyeWideLeft',g('upper_lid_raiser_l'));
  set('eyeWideRight',g('upper_lid_raiser_r'));

  set('jawForward',g('jaw_thrust'));
  set('jawLeft',g('jaw_sideways_left')*0.55);
  set('jawOpen',g('jaw_drop'));
  set('jawRight',g('jaw_sideways_right')*0.55);
  set('mouthClose',g('lips_toward'));

  const smileL=clamp01(g('lip_corner_puller_l')+0.32*Math.max(0,g('dimpler_l')-0.22));
  const smileR=clamp01(g('lip_corner_puller_r')+0.32*Math.max(0,g('dimpler_r')-0.22));
  set('mouthSmileLeft',smileL);
  set('mouthSmileRight',smileR);
  set('mouthDimpleLeft',g('dimpler_l')*0.55);
  set('mouthDimpleRight',g('dimpler_r')*0.55);
  set('mouthFrownLeft',g('lip_corner_depressor_l'));
  set('mouthFrownRight',g('lip_corner_depressor_r'));
  set('mouthFunnel',0.25*(g('lip_funneler_lb')+g('lip_funneler_lt')+g('lip_funneler_rb')+g('lip_funneler_rt')));
  set('mouthLeft',g('mouth_left'));
  set('mouthRight',g('mouth_right'));
  set('mouthLowerDownLeft',g('lower_lip_depressor_l')*0.75);
  set('mouthLowerDownRight',g('lower_lip_depressor_r')*0.75);
  // OpenXR 静息闭唇时 lip_pressor 基线偏高（~0.55），剥离静息偏置并在大笑时让位，防止 MMD「ん」把笑容压平。
  set('mouthPressLeft',Math.max(0,g('lip_pressor_l')-0.58)/0.42*0.3*(1-0.65*smileL));
  set('mouthPressRight',Math.max(0,g('lip_pressor_r')-0.58)/0.42*0.3*(1-0.65*smileR));
  set('mouthPucker',0.5*(g('lip_pucker_l')+g('lip_pucker_r')));
  set('mouthRollLower',0.5*(g('lip_suck_lb')+g('lip_suck_rb')));
  set('mouthRollUpper',0.5*(g('lip_suck_lt')+g('lip_suck_rt')));
  set('mouthShrugLower',g('chin_raiser_b'));
  set('mouthShrugUpper',g('chin_raiser_t'));
  set('mouthStretchLeft',g('lip_stretcher_l'));
  set('mouthStretchRight',g('lip_stretcher_r'));
  set('mouthUpperUpLeft',g('upper_lip_raiser_l')*0.75);
  set('mouthUpperUpRight',g('upper_lip_raiser_r')*0.75);
  set('noseSneerLeft',g('nose_wrinkler_l'));
  set('noseSneerRight',g('nose_wrinkler_r'));
  set('tongueOut',g('tongue_out'));
  return out;
}

function decodeBase64Bytes(b64:string):Uint8Array{
  const binary=atob(b64);
  const bytes=new Uint8Array(binary.length);
  for(let i=0;i<binary.length;i++)bytes[i]=binary.charCodeAt(i);
  return bytes;
}

/** 解码压缩后的 GNM 表演片段（u8 ARKit 52 权重 + i16 mrad 头部三轴），支持任意时间点平滑插值与首尾淡入淡出。 */
export function decodePerformanceClip(raw:FacePerformanceRaw):FacePerformanceClip{
  const weightBytes=decodeBase64Bytes(raw.weightsU8B64);
  if(weightBytes.length!==raw.frames*ARKIT_COUNT){
    throw Error(`GNM 表情权重长度不符：期望 ${raw.frames*ARKIT_COUNT}，实际 ${weightBytes.length}`);
  }
  const headBytes=decodeBase64Bytes(raw.headMradI16B64);
  if(headBytes.length!==raw.frames*6){
    throw Error(`GNM 头部姿态长度不符：期望 ${raw.frames*6}，实际 ${headBytes.length}`);
  }
  const weights=new Float32Array(weightBytes.length);
  for(let i=0;i<weightBytes.length;i++)weights[i]=weightBytes[i]/255;
  const view=new DataView(headBytes.buffer,headBytes.byteOffset,headBytes.byteLength);
  const head=new Float32Array(raw.frames*3);
  for(let i=0;i<raw.frames*3;i++)head[i]=view.getInt16(i*2,true)*0.001;

  const {frames,duration,fps}=raw;
  const fadeIn=Math.min(0.20,duration/4);
  const fadeOut=Math.min(0.35,duration/3);

  return {
    id:raw.id,
    label:raw.label,
    fps,
    frames,
    duration,
    sample(t:number,outWeights:Float32Array):HeadPose{
      if(t<=0||t>=duration){
        outWeights.fill(0);
        return {yaw:0,pitch:0,roll:0};
      }
      const pos=Math.min(frames-1,Math.max(0,t*fps));
      const lo=Math.min(frames-2,Math.max(0,Math.floor(pos)));
      const f=pos-lo;
      const edge=Math.min(smooth(t/fadeIn),smooth((duration-t)/fadeOut));
      const w0=lo*ARKIT_COUNT,w1=(lo+1)*ARKIT_COUNT;
      for(let i=0;i<ARKIT_COUNT;i++){
        outWeights[i]=(weights[w0+i]*(1-f)+weights[w1+i]*f)*edge;
      }
      const h0=lo*3,h1=(lo+1)*3;
      return {
        yaw:(head[h0]*(1-f)+head[h1]*f)*edge,
        pitch:(head[h0+1]*(1-f)+head[h1+1]*f)*edge,
        roll:(head[h0+2]*(1-f)+head[h1+2]*f)*edge,
      };
    },
  };
}

/** ARKit 通道名校验引用，确保导出表与 face-frames 顺序一致。 */
export const PERFORMANCE_CHANNEL_COUNT=ARKIT_NAMES.length;

/** 本机 Google GNM Head v4 示例片段（10.0 秒，10 fps，完整面部 + 头眼联动）。 */
export const GNM_SAMPLE_CLIP:FacePerformanceClip=decodePerformanceClip(GNM_SAMPLE_RAW);
