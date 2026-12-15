import type {HeadPose} from './face-rig.ts';

export type HeadMotion={duration:number;sample:(t:number)=>HeadPose};
const clamp=(x:number,limit:number)=>Math.max(-limit,Math.min(limit,x));
const invalid=()=>new Error('请选择 Reachy Mini 的动作 JSON，需包含时间和头部姿态矩阵。');

/** 只采集头部旋转。忽略脚本、音频、平移、底座及天线；与硬件指令完全隔离。 */
export function readHeadMotion(text:string):HeadMotion{
  let raw;
  try{raw=JSON.parse(text);}catch{throw invalid();}
  const times=raw?.time,frames=raw?.set_target_data;
  if(!Array.isArray(times)||!Array.isArray(frames)||times.length!==frames.length||
    times.length<2||times.length>6001||times[0]!==0)throw invalid();
  const duration=times[times.length-1];
  if(duration<0.1||duration>120)throw invalid();
  const poses=frames.map((frame,i)=>{
    const m=frame?.head;
    if(!Number.isFinite(times[i])||(i>0&&times[i]<=times[i-1])||!Array.isArray(m)||m.length!==4||
      !m.every(row=>Array.isArray(row)&&row.length===4&&row.every(Number.isFinite)))throw invalid();
    // Reachy 前/左/上坐标系，提取 ZYX 欧拉角。限制到当前模型舒适范围。
    for(let a=0;a<3;a++)for(let b=a;b<3;b++){
      const dot=m[a][0]*m[b][0]+m[a][1]*m[b][1]+m[a][2]*m[b][2];
      if(Math.abs(dot-(a===b?1:0))>0.02)throw invalid();
    }
    return {yaw:clamp(Math.atan2(m[1][0],m[0][0]),0.43),
      pitch:clamp(Math.asin(clamp(-m[2][0],1)),0.25),roll:clamp(-Math.atan2(m[2][1],m[2][2]),0.22)};
  });
  return {duration,sample(t){
    let lo=0,hi=times.length-1;
    while(hi-lo>1){
      const mid=(lo+hi)>>1;
      if(times[mid]>t)hi=mid;else lo=mid;
    }
    const f=Math.min(1,Math.max(0,(t-times[lo])/(times[hi]-times[lo])));
    const edge=Math.min(1,Math.max(0,Math.min(t,duration-t)/Math.min(0.22,duration/3)));
    const lerp=(axis:keyof HeadPose)=>(poses[lo][axis]*(1-f)+poses[hi][axis]*f)*edge*edge*(3-2*edge);
    return {yaw:lerp('yaw'),pitch:lerp('pitch'),roll:lerp('roll')};
  }};
}
