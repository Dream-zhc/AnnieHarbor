// 独立舵机与 3D 表面发力锚点监控页（/?view=servo-monitor&robot=...）。
// 订阅独立隔离频道 reb_servo（及 reb_sam/reb_voice/reb_main），同时经 BroadcastChannel 镜像主工作台实时目标，
// 颈部 3 轴置顶展示，支持目标值（虚线）vs 嵌入式回传（实线）双轨 30 Hz 曲线与 3D 表面锚点双向高亮。
import {useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {api,type Health} from './api';
import {isGlbModel,modelCredit,modelLabel,useAnnaLibrary} from './local-avatar';
import {
  FEEDBACK_MODE_LABELS,
  GROUP_COLORS,
  GROUP_LABELS,
  SimulatedActuatorDevice,
  buildActuatorQuery,
  buildTelemetryLease,
  decodeActuatorManifest,
  decodeActuatorState,
  decodeHeadPoseTarget,
  headPoseToProtocolDeg,
  protocolDegToHeadPose,
  servoLimitRatio,
  type ActuatorManifest,
  type ActuatorState,
  type AnchorSite,
  type HeadPoseTarget,
  type ServoSpec,
} from './actuator-protocol';
import {ARKIT_COUNT,FaceTimeline,PlaybackClock,decodeFaceFrames,decodeFaceStop} from './face-frames';
import {ACTION_CLIPS,CONTROL_MODE_LABELS,DEMEANOR_KEY,DEMEANOR_MOUTH,ExpressionLayer,restrainMouth,restrainSpeechSmile,savedDemeanor,
  type ControlMode,type HeadPose,type SpeechCue} from './face-rig';
import {connectRoomChannel,subscribeRoom,type RoomChannelClient,type RoomState} from './face-room';
import {createFaceView,type FaceView,type ProjectedAnchor} from './face-scene';
import {
  DualTrackHistory,
  NECK_LIMITS,
  SERVO_CHANNELS,
  SERVO_COUNT,
  formatServoValue,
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
import {subscribeWorkbenchServoMirror,type MonitorTargetSnapshot} from './servo-bridge';
import './servo-monitor.css';

type RoomRoute={robot_id:string;room_id:string;urls:Record<string,string>};
type EchoMode='target'|'actual';

const RAD_TO_DEG=180/Math.PI;
const NECK_MAX_DEG={
  yaw:NECK_LIMITS.yaw*RAD_TO_DEG,
  pitch:NECK_LIMITS.pitch*RAD_TO_DEG,
  roll:NECK_LIMITS.roll*RAD_TO_DEG,
};
const OWNER_REGION_LABELS:Record<string,string>={
  neck:'颈部',eyes:'视线',eyelid:'眼睑',brow:'眉毛',mouth:'嘴部',
};
const OWNER_SOURCE_LABELS:Record<string,string>={
  'head.pose.target':'云端姿态',
  face_frames:'A2F 表情流',
  action_trigger:'动作预设',
  local_face_track:'本地追脸',
  local_blink:'本地眨眼',
  idle_patrol:'待机巡视',
  idle:'待机',
  safety_override:'安全保护',
};

const QUICK_CMDS=[
  {id:'nod',label:'点头'},
  {id:'shake_head',label:'摇头'},
  {id:'look_left',label:'向左看'},
  {id:'look_right',label:'向右看'},
  {id:'look_up',label:'抬头看'},
  {id:'laugh',label:'大笑'},
  {id:'frown',label:'皱眉'},
] as const;

type BandConfig={indices:readonly number[];invertPitchRoll?:boolean;unitText?:string};
const NECK_BAND:BandConfig={indices:[0,1,2],invertPitchRoll:true,unitText:'±deg'};
const EYE_BAND:BandConfig={indices:[3,4,5,6,7,8]};
const MOUTH_BAND:BandConfig={indices:[9,10,11]};

function drawDualBandPlot(canvas:HTMLCanvasElement|null,history:DualTrackHistory,band:BandConfig,hasActual:boolean){
  if(!canvas)return;
  const rect=canvas.getBoundingClientRect();
  const cssW=Math.max(200,Math.round(rect.width||canvas.clientWidth||520));
  const cssH=Math.max(80,Math.round(rect.height||canvas.clientHeight||120));
  const dpr=Math.min(window.devicePixelRatio||1,2);
  const targetW=Math.round(cssW*dpr),targetH=Math.round(cssH*dpr);
  if(canvas.width!==targetW||canvas.height!==targetH){canvas.width=targetW;canvas.height=targetH;}
  const ctx=canvas.getContext('2d');
  if(!ctx)return;
  ctx.save();
  ctx.scale(dpr,dpr);
  ctx.clearRect(0,0,cssW,cssH);

  const padX=10,padY=12,usableW=cssW-padX*2,usableH=cssH-padY*2;
  // Horizontal calibration gridlines + quiet Y-axis scale ticks
  ctx.strokeStyle='rgba(148, 163, 184, 0.10)';
  ctx.lineWidth=1;
  for(const frac of [0.14,0.5,0.86]){
    const y=Math.round(padY+usableH*frac)+0.5;
    ctx.beginPath();
    if(frac===0.5)ctx.setLineDash([4,4]);
    else ctx.setLineDash([]);
    ctx.moveTo(padX,y);ctx.lineTo(cssW-padX,y);ctx.stroke();
  }
  ctx.setLineDash([]);
  if(band.unitText){
    ctx.fillStyle='rgba(148, 163, 184, 0.42)';
    ctx.font='10px ui-monospace, SFMono-Regular, Menlo, monospace';
    ctx.fillText(`+${NECK_MAX_DEG.yaw.toFixed(0)}°`,padX+2,padY+usableH*0.14-3);
    ctx.fillText('0°',padX+2,padY+usableH*0.5-3);
    ctx.fillText(`-${NECK_MAX_DEG.yaw.toFixed(0)}°`,padX+2,padY+usableH*0.86-3);
  }

  const count=history.length;
  if(count<2){ctx.restore();return;}
  const stepX=usableW/Math.max(1,history.capacity-1);
  const startX=padX+usableW-(count-1)*stepX;

  const mapY=(ch:number,rawValue:number)=>{
    const meta=SERVO_CHANNELS[ch];
    const v=band.invertPitchRoll&&(ch===1||ch===2)?-rawValue:rawValue;
    const norm=meta.bipolar?(1-v)*0.5:1-v;
    return padY+Math.max(0,Math.min(1,norm))*usableH;
  };

  for(const ch of band.indices){
    const meta=SERVO_CHANNELS[ch];
    // 1. Target curve (dashed when embedded feedback is active, solid luminous when target-only)
    ctx.save();
    ctx.strokeStyle=meta.color;
    ctx.globalAlpha=hasActual?0.58:0.95;
    ctx.lineWidth=hasActual?1.45:2.0;
    if(hasActual)ctx.setLineDash([5,4]);
    ctx.beginPath();
    for(let i=0;i<count;i++){
      const x=startX+i*stepX,y=mapY(ch,history.targetAt(i,ch));
      if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);
    }
    ctx.stroke();
    ctx.restore();

    // 2. Embedded actual/shadow feedback curve (solid crisp stroke)
    if(hasActual){
      ctx.save();
      ctx.strokeStyle=meta.color;
      ctx.lineWidth=2.15;
      ctx.shadowColor=meta.color;
      ctx.shadowBlur=6;
      ctx.beginPath();
      let started=false;
      for(let i=0;i<count;i++){
        const val=history.actualAt(i,ch);
        if(!Number.isFinite(val)){started=false;continue;}
        const x=startX+i*stepX,y=mapY(ch,val);
        if(!started){ctx.moveTo(x,y);started=true;}else ctx.lineTo(x,y);
      }
      ctx.stroke();
      ctx.restore();
    }
  }
  ctx.restore();
}

function formatSignedDeg(value:number|null){
  if(value===null||!Number.isFinite(value))return '—';
  return `${value>=0?'+':''}${value.toFixed(1)}°`;
}

function formatServoCardValue(spec:ServoSpec,angle:number|null){
  if(angle===null||!Number.isFinite(angle))return '—';
  return spec.unit==='deg'?`${angle.toFixed(1)}°`:`${Math.round(angle*100)}%`;
}

export function ServoMonitorPage(){
  const initialParams=useMemo(()=>new URLSearchParams(window.location.search),[]);
  const library=useAnnaLibrary();
  const [choice,setChoice]=useState(initialParams.get('model'));
  const avatar=choice==='white'?null:choice&&library?.includes(choice)?choice:library?.[0]??null;
  const [warning,setWarning]=useState('');
  const [routes,setRoutes]=useState<RoomRoute[]>([]);
  const [robotId,setRobotId]=useState<string>(initialParams.get('robot')??'');
  const [servoState,setServoState]=useState<RoomState>('closed');
  const [mirrorActive,setMirrorActive]=useState(false);
  const [simEnabled,setSimEnabled]=useState(false);
  const [paused,setPaused]=useState(false);
  const [echoMode,setEchoMode]=useState<EchoMode>('target');
  const [anchorFilter,setAnchorFilter]=useState<AnchorFilter>('all');
  const [selectedSite,setSelectedSite]=useState<AnchorSite|null>(null);
  const [hoverSite,setHoverSite]=useState<AnchorSite|null>(null);
  const [loaded,setLoaded]=useState(false);
  const [error,setError]=useState<string|null>(null);

  const [manifest,setManifest]=useState<ActuatorManifest|null>(null);
  const [realState,setRealState]=useState<ActuatorState|null>(null);
  const [simState,setSimState]=useState<ActuatorState|null>(null);

  const [uiSnap,setUiSnap]=useState<{
    mode:ControlMode;
    speaking:boolean;
    targetDeg:{yawDeg:number;pitchDeg:number;rollDeg:number};
    targetChannels:number[];
    actualChannels:number[];
    hasActual:boolean;
    anchors:SiteAggregate[];
    layouts:CalloutLayout[];
    stageSize:{w:number;h:number};
  }>({
    mode:'patrol',
    speaking:false,
    targetDeg:{yawDeg:0,pitchDeg:0,rollDeg:0},
    targetChannels:new Array(SERVO_COUNT).fill(0),
    actualChannels:new Array(SERVO_COUNT).fill(Number.NaN),
    hasActual:false,
    anchors:[],
    layouts:[],
    stageSize:{w:0,h:0},
  });

  const canvasRef=useRef<HTMLCanvasElement>(null);
  const stageRef=useRef<HTMLDivElement>(null);
  const faceRef=useRef<FaceView|null>(null);
  const neckCanvasRef=useRef<HTMLCanvasElement>(null);
  const eyeCanvasRef=useRef<HTMLCanvasElement>(null);
  const mouthCanvasRef=useRef<HTMLCanvasElement>(null);
  const servoClientRef=useRef<RoomChannelClient|null>(null);
  const simRef=useRef<SimulatedActuatorDevice|null>(null);

  const pausedRef=useRef(paused);pausedRef.current=paused;
  const echoRef=useRef(echoMode);echoRef.current=echoMode;
  const simEnabledRef=useRef(simEnabled);simEnabledRef.current=simEnabled;
  const demeanorRef=useRef(savedDemeanor());
  useEffect(()=>{
    const sync=(event:StorageEvent)=>{if(event.key===DEMEANOR_KEY)demeanorRef.current=savedDemeanor();};
    window.addEventListener('storage',sync);
    return ()=>window.removeEventListener('storage',sync);
  },[]);
  const filterRef=useRef(anchorFilter);filterRef.current=anchorFilter;

  const coreRef=useRef<{
    timeline:FaceTimeline;
    clock:PlaybackClock;
    layer:ExpressionLayer;
    history:DualTrackHistory;
    base:Float32Array;
    shown:Float32Array;
    targetBuf:Float32Array;
    actualBuf:Float32Array;
    mirror:MonitorTargetSnapshot|null;
    mirrorAt:number;
    poseTarget:HeadPoseTarget|null;
    manifest:ActuatorManifest|null;
    realState:ActuatorState|null;
  }|null>(null);
  if(!coreRef.current){
    const startSec=performance.now()/1000;
    coreRef.current={
      timeline:new FaceTimeline(),
      clock:new PlaybackClock(),
      layer:new ExpressionLayer(startSec,Math.random,{idlePatrol:true,demeanor:savedDemeanor()}),
      history:new DualTrackHistory(SERVO_COUNT,150),
      base:new Float32Array(ARKIT_COUNT),
      shown:new Float32Array(ARKIT_COUNT),
      targetBuf:new Float32Array(SERVO_COUNT),
      actualBuf:new Float32Array(SERVO_COUNT).fill(Number.NaN),
      mirror:null,
      mirrorAt:0,
      poseTarget:null,
      manifest:null,
      realState:null,
    };
  }

  // 1. Load robot list & Room URLs (including isolated reb_servo)
  useEffect(()=>{
    let alive=true;
    document.title='小安妮 · 舵机与 3D 锚点监控';
    void Promise.all([
      api<Health>('/health').catch(()=>null),
      api<RoomRoute[]>('/api/phase2/rooms').catch(()=>[]),
    ]).then(([health,roomRoutes])=>{
      if(!alive)return;
      const list=Array.isArray(roomRoutes)?roomRoutes:[];
      setRoutes(list);
      setRobotId(prev=>{
        if(prev&&list.some(r=>r.robot_id===prev))return prev;
        return list[0]?.robot_id??health?.robots?.[0]?.robot_id??prev??'annie-a';
      });
    });
    return ()=>{alive=false;};
  },[]);

  const currentRoute=useMemo(
    ()=>routes.find(r=>r.robot_id===robotId)??routes[0]??null,
    [routes,robotId],
  );
  const roomId=currentRoute?.room_id??initialParams.get('room')??'';
  const urls=currentRoute?.urls;

  // Keep URL query synced when switching robot
  useEffect(()=>{
    if(!robotId)return;
    const params=new URLSearchParams(window.location.search);
    params.set('view','servo-monitor');
    params.set('robot',robotId);
    if(roomId)params.set('room',roomId);
    window.history.replaceState(null,'',`/?${params.toString()}`);
  },[robotId,roomId]);

  // Reset simulator and buffers when switching robot
  useEffect(()=>{
    coreRef.current!.history.clear();
    coreRef.current!.manifest=null;
    coreRef.current!.realState=null;
    coreRef.current!.poseTarget=null;
    coreRef.current!.mirror=null;
    setManifest(null);
    setRealState(null);
    setSimState(null);
    setSelectedSite(null);
    simRef.current=new SimulatedActuatorDevice(robotId||'annie-a');
  },[robotId]);

  // 2. Subscribe to same-origin Workbench live target mirror
  useEffect(()=>{
    if(!robotId)return;
    const sub=subscribeWorkbenchServoMirror(robotId,frame=>{
      coreRef.current!.mirror=frame;
      coreRef.current!.mirrorAt=performance.now();
      setMirrorActive(true);
    });
    const staleTimer=window.setInterval(()=>{
      const age=performance.now()-coreRef.current!.mirrorAt;
      if(age>1800)setMirrorActive(false);
    },800);
    return ()=>{sub.close();window.clearInterval(staleTimer);setMirrorActive(false);};
  },[robotId]);

  // 3. Connect to isolated reb_servo channel + read-only fallback subscriptions to reb_sam/reb_voice/reb_main
  useEffect(()=>{
    if(!roomId||!urls)return;
    const subs:Array<{close():void}>=[];
    const core=coreRef.current!;

    if(urls.servo){
      const channelName=urls.servo.split('/').pop()??'reb_servo';
      const client=connectRoomChannel(urls.servo,roomId,channelName,msg=>{
        const m=decodeActuatorManifest(msg,robotId);
        if(m){core.manifest=m;setManifest(m);return;}
        const s=decodeActuatorState(msg,robotId);
        if(s){core.realState=s;setRealState(s);return;}
        const p=decodeHeadPoseTarget(msg,robotId);
        if(p){core.poseTarget=p;}
      },state=>{
        setServoState(state);
        if(state==='open'){
          client.send(buildActuatorQuery(robotId));
          client.send(buildTelemetryLease(robotId,20,true,60));
        }
      });
      servoClientRef.current=client;
      const leaseTimer=window.setInterval(()=>{
        client.send(buildTelemetryLease(robotId,20,true,60));
      },30000);
      subs.push({close(){
        window.clearInterval(leaseTimer);
        client.send(buildTelemetryLease(robotId,1,false,10));
        client.close();
        if(servoClientRef.current===client)servoClientRef.current=null;
      }});
    }else{
      setServoState('closed');
    }

    // Read-only fallback listeners so standalone monitor still sees live A2F & actions even without workbench open
    if(urls.sam){
      subs.push(subscribeRoom(urls.sam,roomId,urls.sam.split('/').pop()??'reb_sam',msg=>{
        const stop=decodeFaceStop(msg,robotId);
        if(stop){core.timeline.stop(stop.key,stop.atSample,stop.reason);return;}
        try{
          const chunk=decodeFaceFrames(msg,robotId);
          if(chunk)core.timeline.add(chunk,performance.now(),null);
        }catch{}
      },()=>{}));
    }
    if(urls.voice){
      subs.push(subscribeRoom(urls.voice,roomId,urls.voice.split('/').pop()??'reb_voice',msg=>{
        core.clock.onReceipt(msg,performance.now());
      },()=>{}));
    }
    if(urls.main){
      subs.push(subscribeRoom(urls.main,roomId,urls.main.split('/').pop()??'reb_main',msg=>{
        if(msg.type==='action_trigger'){
          const data=msg.data&&typeof msg.data==='object'?msg.data as Record<string,unknown>:msg;
          const sid=typeof data.script_id==='string'?data.script_id:'';
          const clip=sid?ACTION_CLIPS[sid]??sid:'';
          if(clip)core.layer.trigger(clip,performance.now()/1000,1,'cloud');
        }
      },()=>{}));
    }

    return ()=>{subs.forEach(s=>s.close());};
  },[roomId,robotId,urls?.servo,urls?.sam,urls?.voice,urls?.main]);

  // 4. Mount Three.js 3D white bust + 60fps render & 30Hz telemetry sampling loop
  useEffect(()=>{
    const surface=canvasRef.current;
    if(!surface||library===null)return;
    const controller=new AbortController();
    setLoaded(false);setError(null);
    let alive=true,raf=0,lastFrameMs=performance.now(),lastUiMs=0;
    const resize=()=>{
      const box=stageRef.current?.getBoundingClientRect();
      if(box&&box.width>10&&box.height>10)faceRef.current?.resize(box.width,box.height);
    };
    const observer=new ResizeObserver(resize);
    if(stageRef.current)observer.observe(stageRef.current);

    const loading=avatar
      ?isGlbModel(avatar)
        ?import('./face-glb').then(({createGlbView})=>
          createGlbView(surface,avatar,controller.signal,'closeup',undefined,true))
        :import('./face-mmd').then(({createMmdView})=>
          createMmdView(surface,[],avatar,controller.signal,'closeup',undefined,true))
      :createFaceView(surface,undefined,undefined,{framingScale:1.34,verticalBias:-0.02});
    void loading.then(view=>{
      if(!alive){view.dispose();return;}
      faceRef.current=view;
      setLoaded(true);
      setError(null);
      resize();

      const tick=(nowMs:number)=>{
        raf=requestAnimationFrame(tick);
        const dt=Math.min(0.1,Math.max(0.004,(nowMs-lastFrameMs)/1000));
        lastFrameMs=nowMs;
        const nowSec=nowMs/1000;
        const core=coreRef.current!;

        // Resolve target pose + ARKit 52 weights
        let head:HeadPose={pitch:0,yaw:0,roll:0};
        let mode:ControlMode='patrol';
        let speaking=false;
        const hasFreshMirror=core.mirror!==null&&(nowMs-core.mirrorAt)<1600;

        if(hasFreshMirror&&core.mirror){
          head={...core.mirror.head};
          mode=core.mirror.mode;
          speaking=core.mirror.speaking;
          for(let i=0;i<ARKIT_COUNT;i++)core.shown[i]=core.mirror.weights[i]??0;
        }else{
          core.base.fill(0);
          const key=core.timeline.key;
          let played:number|null=null;
          if(key&&!core.timeline.isRetired(key)){
            const cursor=core.clock.cursor(key,nowMs);
            if(cursor&&cursor.state==='playing'){
              played=cursor.samples;
              const st=core.timeline.sample(cursor.samples,core.base);
              if(st==='active')speaking=true;
            }
          }
          // 没开工作台时自己驱动，神态和工作台记住的选择一致。
          const style=demeanorRef.current;
          core.layer.setDemeanor(style);
          if(speaking){
            restrainMouth(core.base,DEMEANOR_MOUTH[style]);
            restrainSpeechSmile(core.base,style,core.timeline.semanticEmotion);
          }
          const ahead=speaking&&played!==null?core.timeline.lookahead(played):null;
          const speech:SpeechCue|undefined=key?{silentAhead:ahead?.silentS??0,
            until:ahead?.until??(core.timeline.final&&core.timeline.stoppedAt===null?'end':'unknown'),
            interrupted:core.timeline.stoppedAt!==null,mood:core.timeline.semanticEmotion,
            accents:ahead&&played!==null?core.timeline.accents(played):undefined}:undefined;
          head=core.layer.apply(core.base,nowSec,speaking,core.shown,1.15,undefined,speech);
          mode=core.layer.mode;
        }

        // Apply live reb_servo head.pose.target override if fresh
        if(core.poseTarget&&(Date.now()-core.poseTarget.receivedAt)<core.poseTarget.ttlMs){
          const pt=protocolDegToHeadPose({
            yawDeg:core.poseTarget.yawDeg??headPoseToProtocolDeg(head).yawDeg,
            pitchDeg:core.poseTarget.pitchDeg??headPoseToProtocolDeg(head).pitchDeg,
            rollDeg:core.poseTarget.rollDeg??headPoseToProtocolDeg(head).rollDeg,
          });
          head=pt;
        }

        // Resolve active manifest & embedded state (real reb_servo always takes priority over simulator)
        const activeManifest=core.manifest??(simEnabledRef.current?simRef.current?.manifest??null:null);
        let activeState:ActuatorState|null=core.realState;
        if(!activeState&&simEnabledRef.current&&simRef.current&&!pausedRef.current){
          activeState=simRef.current.step(core.shown,head,dt,{speaking,mode},Date.now());
        }

        // Choose which pose drives the 3D bust (Target Intent vs Embedded Reported Echo)
        let displayHead=head;
        if(echoRef.current==='actual'&&activeState){
          const j=activeState.joints;
          if(Number.isFinite(j.neck_yaw)||Number.isFinite(j.neck_pitch)||Number.isFinite(j.neck_roll)){
            displayHead=protocolDegToHeadPose({
              yawDeg:j.neck_yaw??0,
              pitchDeg:j.neck_pitch??0,
              rollDeg:j.neck_roll??0,
            });
          }
        }
        const breath=hasFreshMirror?core.mirror?.breath:core.layer.breathLift;
        const lipCue=hasFreshMirror?core.mirror?.lipCue:core.timeline.lipCue;
        view.update(core.shown,displayHead,1,Number.isFinite(breath)?breath:0,speaking,speaking?lipCue:undefined);
        view.render();

        // Sample 30 Hz dual-track curves
        sampleVirtualServos(core.shown,head,core.targetBuf);
        const hasActual=activeState!==null;
        if(activeState){
          sampleActualJointsToChannels(activeState.joints,core.actualBuf);
        }else{
          core.actualBuf.fill(Number.NaN);
        }

        if(!pausedRef.current&&core.history.record(core.targetBuf,hasActual?core.actualBuf:null,nowMs,33)){
          drawDualBandPlot(neckCanvasRef.current,core.history,NECK_BAND,hasActual);
          drawDualBandPlot(eyeCanvasRef.current,core.history,EYE_BAND,hasActual);
          drawDualBandPlot(mouthCanvasRef.current,core.history,MOUTH_BAND,hasActual);
        }

        // Refresh UI readouts & 3D surface anchor projections at ~18 Hz (smooth, low React overhead)
        if(nowMs-lastUiMs>=55){
          lastUiMs=nowMs;
          if(simEnabledRef.current&&!core.realState&&activeState)setSimState(activeState);
          const targetDeg=headPoseToProtocolDeg(head);
          const allAnchors=aggregateSiteAnchors(activeManifest,activeState,targetDeg);
          const visibleAnchors=filterSiteAnchors(allAnchors,filterRef.current);
          const box=stageRef.current?.getBoundingClientRect();
          const w=Math.round(box?.width??0),h=Math.round(box?.height??0);
          const projected:Partial<Record<AnchorSite,ProjectedAnchor>>=
            visibleAnchors.length&&view.projectAnchors
              ?view.projectAnchors(visibleAnchors.map(a=>a.site))
              :{};
          const layouts=layoutSurfaceCallouts(visibleAnchors,projected,w,h);
          setUiSnap({
            mode,
            speaking,
            targetDeg,
            targetChannels:Array.from(core.targetBuf),
            actualChannels:Array.from(core.actualBuf),
            hasActual,
            anchors:visibleAnchors,
            layouts,
            stageSize:{w,h},
          });
        }
      };
      raf=requestAnimationFrame(tick);
    }).catch(err=>{
      if(!alive)return;
      if(avatar){setWarning(modelLabel(avatar)+'加载失败，已切换白模');setChoice('white');}
      else setError(err instanceof Error?err.message:'3D 模型加载失败');
    });

    return ()=>{
      alive=false;
      controller.abort();
      cancelAnimationFrame(raf);
      observer.disconnect();
      faceRef.current?.dispose();
      faceRef.current=null;
    };
  },[avatar,library]);

  const effectiveManifest=manifest??(simEnabled?simRef.current?.manifest??null:null);
  const effectiveState=realState??(simEnabled?simState:null);
  const activeSite=hoverSite??selectedSite;

  // Find active linkage groups for cross-highlighting linked servos
  const activeLinkageGroups=useMemo(()=>{
    const groups=new Set<string>();
    if(!activeSite||!effectiveManifest)return groups;
    for(const s of effectiveManifest.servos){
      if(s.site===activeSite&&s.linkage_group)groups.add(s.linkage_group);
    }
    return groups;
  },[activeSite,effectiveManifest]);

  const clampedSet=useMemo(()=>new Set(effectiveState?.clamped??[]),[effectiveState]);

  const servosBySection=useMemo(()=>{
    const servos=effectiveManifest?.servos??[];
    const withIdx=servos.map((spec,index)=>({spec,index}));
    return {
      neck:withIdx.filter(item=>item.spec.group==='neck'),
      eyes:withIdx.filter(item=>item.spec.group==='eye'||item.spec.group==='eyelid'||item.spec.group==='brow'),
      mouth:withIdx.filter(item=>item.spec.group==='mouth'),
      other:withIdx.filter(item=>item.spec.group==='other'),
    };
  },[effectiveManifest]);

  const triggerLocalCmd=useCallback((cmdId:string)=>{
    coreRef.current!.layer.trigger(cmdId,performance.now()/1000,1,'manual');
  },[]);

  const requestManifestNow=useCallback(()=>{
    servoClientRef.current?.send(buildActuatorQuery(robotId));
    servoClientRef.current?.send(buildTelemetryLease(robotId,20,true,60));
  },[robotId]);

  const selectSiteAndScroll=useCallback((site:AnchorSite)=>{
    setSelectedSite(prev=>prev===site?null:site);
    const el=document.querySelector(`[data-servo-site="${site}"]`);
    el?.scrollIntoView({behavior:'smooth',block:'nearest'});
  },[]);

  const renderServoCards=(items:Array<{spec:ServoSpec;index:number}>)=>{
    if(!items.length)return null;
    return <div className="sm-servo-grid">
      {items.map(({spec,index})=>{
        const rawAngle=effectiveState&&Number.isFinite(effectiveState.servoAngles[index])
          ?effectiveState.servoAngles[index]:null;
        const lim=rawAngle!==null?servoLimitRatio(spec,rawAngle):{ratio:0.5,neutralRatio:0.5,nearLimit:false,clamped:false};
        const isClamped=clampedSet.has(spec.key)||lim.clamped;
        const isSelected=activeSite!==null&&spec.site===activeSite;
        const isLinked=!isSelected&&!!spec.linkage_group&&activeLinkageGroups.has(spec.linkage_group);
        const color=isClamped?'#f87171':lim.nearLimit?'#fbbf24':GROUP_COLORS[spec.group];
        const fillLeft=Math.min(lim.neutralRatio,lim.ratio)*100;
        const fillWidth=Math.abs(lim.ratio-lim.neutralRatio)*100;
        return <div key={spec.key} data-servo-site={spec.site}
          className={'sm-servo-card'+(isSelected?' active':'')+(isLinked?' linked':'')+(isClamped?' clamped':'')}
          onMouseEnter={()=>spec.site!=='custom'&&setHoverSite(spec.site)}
          onMouseLeave={()=>setHoverSite(null)}
          onClick={()=>spec.site!=='custom'&&setSelectedSite(prev=>prev===spec.site?null:spec.site)}>
          <div className="sm-servo-top">
            <span className="sm-servo-name" title={`${spec.label} (${spec.key})`}>{spec.label}</span>
            <span className="sm-servo-angle">{formatServoCardValue(spec,rawAngle)}</span>
          </div>
          <div className="sm-gauge" aria-hidden="true">
            <div className="sm-gauge-fill" style={{left:`${fillLeft}%`,width:`${Math.max(2,fillWidth)}%`,background:color}}/>
            <div className="sm-gauge-neutral" style={{left:`${lim.neutralRatio*100}%`}}/>
            <div className="sm-gauge-thumb" style={{left:`${lim.ratio*100}%`,background:color,color}}/>
          </div>
          <div className="sm-servo-meta">
            <span>{spec.min}° ~ {spec.max}°</span>
            {isClamped
              ?<span className="sm-servo-badge clamp">触限</span>
              :spec.linkage_group
                ?<span className="sm-servo-badge">联动 · {spec.linkage_group}</span>
                :<span>中位 {spec.neutral}°</span>}
          </div>
        </div>;
      })}
    </div>;
  };

  const neckAxes=[
    {
      id:'neck_yaw',site:'neck_yaw' as AnchorSite,label:'颈左右 Yaw',color:'#38bdf8',
      target:uiSnap.targetDeg.yawDeg,
      actual:effectiveState&&Number.isFinite(effectiveState.joints.neck_yaw)?effectiveState.joints.neck_yaw:null,
      limit:`±${NECK_MAX_DEG.yaw.toFixed(0)}°`,
    },
    {
      id:'neck_pitch',site:'neck_pitch' as AnchorSite,label:'颈俯仰 Pitch',color:'#a78bfa',
      target:uiSnap.targetDeg.pitchDeg,
      actual:effectiveState&&Number.isFinite(effectiveState.joints.neck_pitch)?effectiveState.joints.neck_pitch:null,
      limit:`±${NECK_MAX_DEG.pitch.toFixed(0)}°`,
    },
    {
      id:'neck_roll',site:'neck_roll' as AnchorSite,label:'颈歪头 Roll',color:'#f472b6',
      target:uiSnap.targetDeg.rollDeg,
      actual:effectiveState&&Number.isFinite(effectiveState.joints.neck_roll)?effectiveState.joints.neck_roll:null,
      limit:`±${NECK_MAX_DEG.roll.toFixed(0)}°`,
    },
  ];

  const feedbackLabel=realState
    ?`${FEEDBACK_MODE_LABELS[realState.feedbackMode]} · ${manifest?.robotModel??'真机'}`
    :simEnabled?'模拟真机 · 指令影子位':'仅目标曲线（待真机上报）';
  const feedbackTone=realState?'good':simEnabled?'sky':'warn';
  const anchorBySite=useMemo(()=>new Map(uiSnap.anchors.map(a=>[a.site,a])),[uiSnap.anchors]);

  const credit=modelCredit(avatar);
  return <div className="sm-shell">
    <header className="sm-header">
      <div className="sm-brand">
        <span className="sm-logo"><i className="sm-logo-dot"/>舵机与姿态实时监控</span>
        {routes.length>0&&<select className="sm-robot-select" aria-label="选择机器人" value={robotId}
          onChange={e=>setRobotId(e.target.value)}>
          {routes.map(r=><option key={r.robot_id} value={r.robot_id}>{r.robot_id} · {r.room_id}</option>)}
        </select>}
        <span className={'sm-pill '+(servoState==='open'?'good':servoState==='connecting'?'warn':'bad')}
          title={urls?.servo??'未配置 reb_servo 频道'}>
          <i/>reb_servo {servoState==='open'?'已连接':servoState==='connecting'?'连接中':'未连接'}
        </span>
        <span className={'sm-pill '+(mirrorActive?'sky':'')}
          title="主工作台开着表情预览时，经 BroadcastChannel 同步 30 Hz 目标曲线">
          <i/>{mirrorActive?'工作台 30Hz 镜像':'独立运行模式'}
        </span>
        <span className={'sm-pill '+feedbackTone}><i/>{feedbackLabel}</span>
      </div>
      <div className="sm-actions">
        <button type="button" className={'sm-btn'+(simEnabled&&!realState?' sim-active':'')}
          onClick={()=>setSimEnabled(v=>!v)}
          title="无真机上报时，在本地模拟一套标准头部+颈部舵机清单与阻尼滞后回传">
          {simEnabled&&!realState?'关闭模拟真机':'模拟真机回传'}
        </button>
        <button type="button" className={'sm-btn'+(echoMode==='actual'?' active':'')}
          disabled={!effectiveState}
          onClick={()=>setEchoMode(m=>m==='target'?'actual':'target')}
          title="切换 3D 白模按主脑目标转动还是按嵌入式回传姿态回显">
          3D 回显：{echoMode==='actual'?'嵌入式回传':'目标意图'}
        </button>
        <button type="button" className="sm-btn" onClick={requestManifestNow}
          title="向 reb_servo 发送 robot.actuators.query 请求真机重新上报舵机清单">拉取清单</button>
        <button type="button" className={'sm-btn'+(paused?' active':'')} onClick={()=>setPaused(p=>!p)}>
          {paused?'继续采样':'暂停波形'}
        </button>
      </div>
    </header>

    <main className="sm-main">
      {/* 左栏：3D 头部与颈部皮肤表面发力锚点舞台 */}
      <section className="sm-stage-col" aria-label="3D 表面发力锚点视图">
        <div className="sm-stage-card" ref={stageRef}>
          <canvas key={avatar??'white'} ref={canvasRef} className="sm-canvas"
            aria-label={'3D 头部与颈部发力锚点模型 · '+modelLabel(avatar)}
            title="左键旋转 · 滚轮缩放 · 右键平移 · 双击复位"/>
          <div className="sm-stage-bar">
            <div className="sm-seg" role="group" aria-label="3D 表面锚点筛选">
              {([['all','全部锚点'],['neck','仅看颈部'],['clamped','仅看触限'],['none','隐藏']] as const).map(([id,label])=>
                <button key={id} type="button" className={anchorFilter===id?'active':''}
                  onClick={()=>setAnchorFilter(id)}>{label}</button>)}
            </div>
            <div className="sm-seg">
              <button type="button" onClick={()=>faceRef.current?.resetView?.()}>复位视角</button>
            </div>
          </div>

          {!loaded&&<div style={{position:'absolute',inset:0,display:'grid',placeItems:'center',color:'#94a3b8',fontSize:12}}>
            {error??'加载'+modelLabel(avatar)+'…'}
          </div>}

          {/* 3D 表面锚点引导线与表面点 */}
          {loaded&&uiSnap.layouts.length>0&&<svg className="sm-anchor-svg"
            viewBox={`0 0 ${Math.max(1,uiSnap.stageSize.w)} ${Math.max(1,uiSnap.stageSize.h)}`}>
            {uiSnap.layouts.map(layout=>{
              const agg=anchorBySite.get(layout.site);
              if(!agg)return null;
              const isAct=activeSite===layout.site;
              const stroke=agg.clamped?'#f87171':isAct?'#38bdf8':agg.nearLimit?'#fbbf24':agg.color;
              const opacity=isAct||agg.clamped?0.92:0.42;
              return <g key={layout.site}>
                <polyline fill="none" stroke={stroke} strokeOpacity={opacity}
                  strokeWidth={isAct||agg.clamped?1.6:1}
                  points={`${layout.dotX},${layout.dotY} ${layout.elbowX},${layout.elbowY} ${layout.cardX},${layout.cardY}`}/>
                <circle cx={layout.dotX} cy={layout.dotY} r={isAct||agg.clamped?4.2:2.8}
                  fill={stroke} fillOpacity={isAct||agg.clamped?1:0.85}/>
              </g>;
            })}
          </svg>}

          {/* 3D 表面发力锚点玻璃标签 */}
          {loaded&&uiSnap.layouts.length>0&&<div className="sm-anchor-layer">
            {uiSnap.layouts.map(layout=>{
              const agg=anchorBySite.get(layout.site);
              if(!agg)return null;
              const isAct=activeSite===layout.site;
              return <button key={layout.site} type="button"
                className={'sm-anchor-pin align-'+layout.align+(isAct?' active':'')+(agg.clamped?' clamped':agg.nearLimit?' near':'')}
                style={{left:`${layout.cardX}px`,top:`${layout.cardY}px`}}
                onMouseEnter={()=>setHoverSite(layout.site)}
                onMouseLeave={()=>setHoverSite(null)}
                onClick={()=>selectSiteAndScroll(layout.site)}
                title={`${agg.label}${agg.servos.length?`（${agg.servos.map(s=>s.spec.key).join(' / ')}）`:''}`}>
                <i style={{background:agg.clamped?'#f87171':agg.color}}/>
                <span>{agg.label}</span>
                <strong>{agg.primaryValueText}</strong>
              </button>;
            })}
          </div>}
        </div>

        <div className="sm-stage-foot">
          <div className="sm-avatars">
            <div className="sm-seg" role="group" aria-label="监控模型">
              {[...(library??[]),'white'].map(name=><button type="button" key={name}
                className={name===(avatar??'white')?'active':''} aria-pressed={name===(avatar??'white')}
                onClick={()=>{setWarning('');setChoice(name);}}>
                {modelLabel(name==='white'?null:name)}</button>)}
            </div>
            {credit&&<span title={credit.title}>{credit.text}</span>}
            {warning&&<span role="status">{warning}</span>}
          </div>
          <div className="sm-owners">
            <span>当前控制权：</span>
            {effectiveState&&Object.keys(effectiveState.activeOwner).length>0
              ?Object.entries(effectiveState.activeOwner).map(([region,owner])=>
                <span key={region} className="sm-owner-chip">
                  {OWNER_REGION_LABELS[region]??region} <b>{OWNER_SOURCE_LABELS[owner]??owner}</b>
                </span>)
              :<span className="sm-owner-chip">目标层 <b>{CONTROL_MODE_LABELS[uiSnap.mode]}</b></span>}
          </div>
          {!mirrorActive&&<div className="sm-quick-row">
            <span>独立试跑动作：</span>
            {QUICK_CMDS.map(cmd=><button key={cmd.id} type="button" className="sm-mini-btn"
              onClick={()=>triggerLocalCmd(cmd.id)}>{cmd.label}</button>)}
          </div>}
        </div>
      </section>

      {/* 右栏：颈部优先的实时曲线与动态舵机限位控制台 */}
      <section className="sm-console" aria-label="舵机曲线与实时限位清单">
        {!effectiveManifest&&<div className="sm-banner">
          <span>
            当前正监控 <strong>发往嵌入式的 30 Hz 目标曲线</strong>。等待真机经 <code>reb_servo</code> 上报{' '}
            <code>robot.actuators.manifest</code> 后自动展开全部物理舵机与表面锚点。
          </span>
          <button type="button" className="sm-btn sim-active" onClick={()=>setSimEnabled(true)}>
            一键开启模拟真机
          </button>
        </div>}

        {/* Band 1（置顶）：颈部 3 轴 */}
        <article className="sm-band neck-hero">
          <div className="sm-band-head">
            <div className="sm-band-title">
              <h2>颈部 3 轴（优先监控）</h2>
              <span className="sm-tag">30 Hz · 头部姿态主链路</span>
              {servosBySection.neck.length>0&&<span className="sm-tag">{servosBySection.neck.length} 路执行器</span>}
            </div>
            <div className="sm-legend">
              <span className="sm-legend-item">
                <i className={uiSnap.hasActual?'sm-line-dash':'sm-line-solid'}/>发往嵌入式目标
              </span>
              {uiSnap.hasActual&&<span className="sm-legend-item"><i className="sm-line-solid"/>嵌入式回传</span>}
            </div>
          </div>

          <div className="sm-neck-kpis">
            {neckAxes.map(axis=>{
              const delta=axis.actual!==null?axis.actual-axis.target:null;
              return <div key={axis.id}
                className={'sm-kpi'+(activeSite===axis.site?' active':'')}
                onMouseEnter={()=>setHoverSite(axis.site)}
                onMouseLeave={()=>setHoverSite(null)}
                onClick={()=>selectSiteAndScroll(axis.site)}>
                <div className="sm-kpi-top">
                  <span><i style={{background:axis.color}}/>{axis.label}</span>
                  <span>{axis.limit}</span>
                </div>
                <div className="sm-kpi-nums">
                  <span className="sm-kpi-main">{formatSignedDeg(axis.target)}</span>
                  <span className="sm-kpi-sub">
                    {axis.actual!==null?`回传 ${formatSignedDeg(axis.actual)} · Δ${Math.abs(delta!).toFixed(1)}°`:'目标值'}
                  </span>
                </div>
              </div>;
            })}
          </div>

          <div className="sm-plot-wrap">
            <canvas ref={neckCanvasRef} className="sm-plot-canvas" aria-label="颈部 3 轴 30 Hz 目标与回传曲线"/>
          </div>

          {renderServoCards(servosBySection.neck)}
        </article>

        {/* Band 2：眉眼区域 */}
        <article className="sm-band">
          <div className="sm-band-head">
            <div className="sm-band-title">
              <h2>眉眼区域（视线 · 眼睑 · 眉毛）</h2>
              {servosBySection.eyes.length>0&&<span className="sm-tag">{servosBySection.eyes.length} 路执行器</span>}
            </div>
            <div className="sm-ch-row">
              {EYE_BAND.indices.map(idx=>{
                const ch=SERVO_CHANNELS[idx];
                return <span key={ch.id} className="sm-ch-item">
                  <i style={{background:ch.color}}/>{ch.label}
                  <strong>{formatServoValue(idx,uiSnap.targetChannels[idx]??0)}</strong>
                </span>;
              })}
            </div>
          </div>
          <div className="sm-plot-wrap">
            <canvas ref={eyeCanvasRef} className="sm-plot-canvas compact" aria-label="眉眼 30 Hz 目标与回传曲线"/>
          </div>
          {renderServoCards(servosBySection.eyes)}
        </article>

        {/* Band 3：嘴部与下颌 */}
        <article className="sm-band">
          <div className="sm-band-head">
            <div className="sm-band-title">
              <h2>嘴部与下颌（口型 · 嘴角 · 上下唇）</h2>
              {servosBySection.mouth.length>0&&<span className="sm-tag">{servosBySection.mouth.length} 路执行器</span>}
            </div>
            <div className="sm-ch-row">
              {MOUTH_BAND.indices.map(idx=>{
                const ch=SERVO_CHANNELS[idx];
                return <span key={ch.id} className="sm-ch-item">
                  <i style={{background:ch.color}}/>{ch.label}
                  <strong>{formatServoValue(idx,uiSnap.targetChannels[idx]??0)}</strong>
                </span>;
              })}
            </div>
          </div>
          <div className="sm-plot-wrap">
            <canvas ref={mouthCanvasRef} className="sm-plot-canvas compact" aria-label="嘴部 30 Hz 目标与回传曲线"/>
          </div>
          {renderServoCards(servosBySection.mouth)}
        </article>

        {/* Band 4（按需）：自定义执行器 */}
        {servosBySection.other.length>0&&<article className="sm-band">
          <div className="sm-band-head">
            <div className="sm-band-title">
              <h2>{GROUP_LABELS.other}</h2>
              <span className="sm-tag">{servosBySection.other.length} 路</span>
            </div>
          </div>
          {renderServoCards(servosBySection.other)}
        </article>}
      </section>
    </main>
  </div>;
}

export default ServoMonitorPage;
