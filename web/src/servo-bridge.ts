// 同源标签页实时镜像桥：主工作台「表情预览」仅在有独立「舵机监控」标签页监听时，
// 按 30 Hz 推送当前发往 3D/嵌入式的目标姿态与 ARKit 52 权重，无人监听时零开销。
import {ARKIT_COUNT,type LipCue} from './face-frames.ts';
import type {ControlMode,HeadPose} from './face-rig.ts';

export type MonitorTargetSnapshot={
  type:'target_frame';
  robotId:string;
  roomId:string|null;
  tsMs:number;
  mode:ControlMode;
  speaking:boolean;
  source:string|null;
  semanticEmotion:string|null;
  head:HeadPose;
  lipCue?:LipCue;
  breath?:number; // 仅同源网页渲染，不参与执行器映射
  weights:number[];
};

type BridgeMessage=
  |MonitorTargetSnapshot
  |{type:'monitor_hello';robotId:string;tsMs:number}
  |{type:'monitor_bye';robotId:string;tsMs:number};

const channelName=(robotId:string)=>`annie-servo-monitor:${robotId}`;
const LISTENER_LEASE_MS=8000;

export function createWorkbenchServoPublisher(robotId:string){
  if(typeof BroadcastChannel==='undefined'||!robotId){
    return {hasListener:()=>false,publish:(_snapshot:Omit<MonitorTargetSnapshot,'type'|'robotId'>)=>{},close(){}};
  }
  const channel=new BroadcastChannel(channelName(robotId));
  let listenerUntil=0;
  let lastPostMs=0;
  channel.onmessage=event=>{
    const msg=event.data as BridgeMessage|undefined;
    if(!msg||typeof msg!=='object'||msg.robotId!==robotId)return;
    if(msg.type==='monitor_hello')listenerUntil=performance.now()+LISTENER_LEASE_MS;
    else if(msg.type==='monitor_bye')listenerUntil=0;
  };
  return {
    hasListener(){return performance.now()<listenerUntil;},
    publish(snapshot:Omit<MonitorTargetSnapshot,'type'|'robotId'>){
      const now=performance.now();
      if(now>=listenerUntil||now-lastPostMs<30)return;
      lastPostMs=now;
      const weights=new Array<number>(ARKIT_COUNT);
      for(let i=0;i<ARKIT_COUNT;i++)weights[i]=snapshot.weights[i]??0;
      try{
        channel.postMessage({type:'target_frame',robotId,...snapshot,weights} satisfies MonitorTargetSnapshot);
      }catch{
        // Ignore closed channel races on page unload.
      }
    },
    close(){channel.close();},
  };
}

export function subscribeWorkbenchServoMirror(
  robotId:string,
  onFrame:(frame:MonitorTargetSnapshot)=>void,
){
  if(typeof BroadcastChannel==='undefined'||!robotId){
    return {close(){}};
  }
  const channel=new BroadcastChannel(channelName(robotId));
  const hello=()=>{
    try{channel.postMessage({type:'monitor_hello',robotId,tsMs:Date.now()} satisfies BridgeMessage);}catch{}
  };
  channel.onmessage=event=>{
    const msg=event.data as BridgeMessage|undefined;
    if(!msg||typeof msg!=='object'||msg.type!=='target_frame'||msg.robotId!==robotId)return;
    if(!Array.isArray(msg.weights)||msg.weights.length!==ARKIT_COUNT)return;
    onFrame(msg);
  };
  hello();
  const heartbeat=window.setInterval(hello,3000);
  return {
    close(){
      window.clearInterval(heartbeat);
      try{channel.postMessage({type:'monitor_bye',robotId,tsMs:Date.now()} satisfies BridgeMessage);}catch{}
      channel.close();
    },
  };
}

export function servoMonitorUrl(robotId:string,roomId?:string|null,model?:string){
  const params=new URLSearchParams({view:'servo-monitor'});
  if(robotId)params.set('robot',robotId);
  if(roomId)params.set('room',roomId);
  if(model)params.set('model',model);
  return `/?${params.toString()}`;
}

export function faceStudioUrl(robotId?:string|null,roomId?:string|null,model?:string){
  const params=new URLSearchParams({view:'face-studio'});
  if(robotId)params.set('robot',robotId);
  if(roomId)params.set('room',roomId);
  if(model)params.set('model',model);
  return `/?${params.toString()}`;
}
