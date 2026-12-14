// 表情预览（分支 test/audio2face）：Windows 表情旁路把她的 TTS 变成 52 维 ARKit 表情，这里按扬声器的播放进度
// 驱动白模或本地 MMD 模型；不说话时自己眨眼、看看四周；按钮和她在对话里做的动作（reb_main action_trigger）都能让它做表情。
// 只读订阅 Room，不发送任何消息，不影响语音链。
import {useEffect,useRef,useState} from 'react';
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES,decodeFaceFrames,decodeFaceStop,emotionText,FaceTimeline,
  PlaybackClock,streamKey,TTS_RATE} from './face-frames';
import {ACTION_CLIPS,COMMAND_LABELS,CONTROL_MODE_LABELS,type ControlMode,ExpressionLayer,FACE_COMMANDS,
  type TriggerSource} from './face-rig';
import {createFaceView,type FaceView} from './face-scene';
import {type CameraPreset} from './face-camera';
import type {ModelActionGroup,ModelMorphAction} from './face-mmd-rig';
import {formatServoValue,sampleVirtualServos,SERVO_CHANNELS,SERVO_COUNT,ServoHistory,
  type ServoGroup} from './face-servos';
import {subscribeRoom,type RoomState} from './face-room';
import {auditionCursor} from './audition-cursor';
import './face-preview.css';

const RECEIPT_WAIT_MS=600;  // the speaker starts ~0.2 s after the first PCM; wait for its cursor first
const HEALTH_STALE_MS=6000;  // the sidecar beats every 2 s
const RELEASE_S=0.12;
const INTERRUPT_RELEASE_S=0.045;
const KEEP_GAIN=new Set(['eyeBlinkLeft','eyeBlinkRight','eyeLookDownLeft','eyeLookDownRight','eyeLookInLeft',
  'eyeLookInRight','eyeLookOutLeft','eyeLookOutRight','eyeLookUpLeft','eyeLookUpRight'].map(name=>
  ARKIT_INDEX[name as keyof typeof ARKIT_INDEX]));
const CHANNELS=['sam','voice','main'] as const;
const CAMERA_PRESETS:{id:CameraPreset;label:string}[]=[
  {id:'closeup',label:'特写'},{id:'half',label:'半身'},{id:'full',label:'全身'},
];
const CHANNEL_LABELS:Record<string,string>={sam:'表情帧',voice:'播放进度',main:'动作'};
const SOURCE_LABELS:Record<string,string>={speaker:'机器人扬声器',browser_test:'网页试听',estimate:'按到达时间估算'};

type Health={status:string;engine?:string;device?:string;reason?:string;inferMs?:number;latencyMs?:number;
  ttsConnected?:boolean;a2e?:boolean;at:number};
type View={speaking:boolean;source:string|null;frames:number;late:number;latencyMs:number|null;
  inferMs:number|null;health:Health|null;rooms:Record<string,RoomState>;active:string[];
  mode:ControlMode;servos:number[];activeModel:string[];
  top:{name:string;value:number}[];command:{label:string;from:string;at:number}|null;
  emotion:Record<string,number>|null};
type ActionTab='general'|ModelActionGroup;
const SERVO_BANDS:{group:ServoGroup;label:string}[]=[
  {group:'neck',label:'脖子 3 轴'},{group:'eyes',label:'眉眼'},{group:'mouth',label:'口型'},
];

function drawServoPlot(surface:HTMLCanvasElement,history:ServoHistory){
  const ctx=surface.getContext('2d');
  if(!ctx)return;
  const w=surface.width,h=surface.height;
  ctx.clearRect(0,0,w,h);
  const bandH=h/SERVO_BANDS.length;
  for(let b=0;b<SERVO_BANDS.length;b++){
    const top=b*bandH,mid=top+bandH/2;
    if(b>0){
      ctx.strokeStyle='rgba(255,255,255,0.09)';
      ctx.lineWidth=1;
      ctx.beginPath();ctx.moveTo(0,top);ctx.lineTo(w,top);ctx.stroke();
    }
    ctx.strokeStyle='rgba(255,255,255,0.06)';
    ctx.setLineDash([3,3]);
    ctx.beginPath();ctx.moveTo(0,mid);ctx.lineTo(w,mid);ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle='rgba(203,213,225,0.58)';
    ctx.font='10px ui-sans-serif, system-ui, sans-serif';
    ctx.fillText(SERVO_BANDS[b].label,6,top+11);
  }
  const count=history.length;
  if(count<2)return;
  const stepX=w/Math.max(1,history.capacity-1);
  const startX=w-(count-1)*stepX;
  for(let ch=0;ch<SERVO_COUNT;ch++){
    const meta=SERVO_CHANNELS[ch];
    const b=meta.group==='neck'?0:meta.group==='eyes'?1:2;
    const top=b*bandH+13,usable=bandH-18;
    ctx.strokeStyle=meta.color;
    ctx.lineWidth=meta.group==='neck'?1.6:1.25;
    ctx.beginPath();
    for(let i=0;i<count;i++){
      const v=history.at(i,ch);
      const norm=meta.bipolar?(1-v)*0.5:1-v;
      const x=startX+i*stepX,y=top+Math.max(0,Math.min(1,norm))*usable;
      if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);
    }
    ctx.stroke();
  }
}

export function healthText(health:Health|null,now:number){
  if(!health||now-health.at>HEALTH_STALE_MS)return {text:'表情服务未接入',tone:'bad',
    title:'没收到 face_health：在 Windows 上运行 sidecars/annie-face/start_win.bat'};
  if(health.status==='loading')return {text:'表情服务加载模型',tone:'warn',title:'第一次启动要加载模型（Audio2Face-3D 约 1 秒）'};
  if(health.status==='error')return {text:'表情服务出错',tone:'bad',title:health.reason??'模型加载失败'};
  const parts=[health.a2e?'A2F + A2E':health.engine?.toUpperCase()??'LAM',health.device??'',
    health.inferMs!=null?`推理 ${health.inferMs} ms`:''].filter(Boolean);
  return {text:'表情服务在线 · '+parts.join(' · '),tone:health.ttsConnected===false?'warn':'good',
    title:health.ttsConnected===false?'旁路没连上 reb_tts':'旁路在线，正在听 reb_tts'};
}

type Selection={files:File[];model:File|null};
const modelLabel=(model:File|null)=>!model?'白模':/^anna(_二阶段)?\.pmx$/i.test(model.name)
  ?(model.name.includes('二阶段')?'安娜 · 二阶段':'安娜'):model.name;

export function FacePreview({roomId,urls,onClose,onInterrupt,selection,idlePatrolDefault=true}:{roomId?:string;
  urls?:Record<string,string>;onClose:()=>void;onInterrupt:()=>void;selection:{current:Selection};
  idlePatrolDefault?:boolean}){
  // File handles stay in the current workbench tab only. Never send the folder to the server.
  const [local,setLocal]=useState(selection.current);
  const models=local.files.filter(file=>/\.pmx$/i.test(file.name)).sort((a,b)=>a.name.localeCompare(b.name,'en'));
  const picker=useRef<HTMLInputElement>(null);
  const [folderError,setFolderError]=useState('');
  function selectModel(model:File|null,files=local.files){
    setFolderError('');
    if(model!==local.model){setLoaded(false);setError(null);}
    selection.current={files,model};
    setLocal(selection.current);
  }
  function openFolder(input:HTMLInputElement){
    const files=Array.from(input.files??[]).filter(file=>/\.(pmx|png|jpe?g|webp)$/i.test(file.name));
    input.value='';
    const model=files.find(file=>/^anna\.pmx$/i.test(file.name))??files.find(file=>/\.pmx$/i.test(file.name));
    if(!model){setFolderError('未找到 PMX，请选择含模型和贴图的文件夹');return;}
    selectModel(model,files);
  }
  const playback=(key:string,now:number)=>{
    const receipt=core.current!.clock.cursor(key,now);
    // A fresh physical speaker keeps priority. In this tab use actual worklet consumption,
    // including rebuffering, instead of extrapolating from a single network receipt.
    return receipt?.source==='speaker'||receipt?.state==='ended'?receipt:auditionCursor(roomId,key,now)??receipt;
  };
  const canvas=useRef<HTMLCanvasElement>(null);
  const servoCanvas=useRef<HTMLCanvasElement>(null);
  const stage=useRef<HTMLDivElement>(null);
  const faceRef=useRef<FaceView|null>(null);
  const [error,setError]=useState<string|null>(null);
  const [loaded,setLoaded]=useState(false);
  const [hasBody,setHasBody]=useState(false);
  const [modelActions,setModelActions]=useState<readonly ModelMorphAction[]>([]);
  const [actionTab,setActionTab]=useState<ActionTab>('general');
  const [servosOpen,setServosOpen]=useState(false);
  const servosOpenRef=useRef(false);
  servosOpenRef.current=servosOpen;
  const [preset,setPresetState]=useState<CameraPreset>('closeup');
  const presetRef=useRef<CameraPreset>('closeup');
  presetRef.current=preset;
  const [gain,setGain]=useState(1.15);  // 用户：白模可以浮夸一点（旁路已经把下巴放大、闭唇对齐）
  const [follow,setFollow]=useState(true);
  const [idlePatrol,setIdlePatrol]=useState(idlePatrolDefault);
  const patrolEdited=useRef(false);
  const [view,setView]=useState<View|null>(null);
  const settings=useRef({gain,follow});
  settings.current={gain,follow};
  const core=useRef<{timeline:FaceTimeline;clock:PlaybackClock;layer:ExpressionLayer;
    rooms:Record<string,RoomState>;health:Health|null;command:View['command'];shown:Float32Array;
    servoFrame:Float32Array;servoHistory:ServoHistory;
    speaking:boolean;source:string|null}|null>(null);
  if(!core.current)core.current={timeline:new FaceTimeline(),clock:new PlaybackClock(),
    layer:new ExpressionLayer(performance.now()/1000,Math.random,{idlePatrol:idlePatrolDefault}),
    rooms:{},health:null,command:null,shown:new Float32Array(ARKIT_COUNT),
    servoFrame:new Float32Array(SERVO_COUNT),servoHistory:new ServoHistory(120),
    speaking:false,source:null};

  useEffect(()=>{
    if(!patrolEdited.current)setIdlePatrol(idlePatrolDefault);
  },[idlePatrolDefault]);

  useEffect(()=>{
    core.current!.layer.setIdlePatrol(idlePatrol,performance.now()/1000);
  },[idlePatrol]);

  const trigger=(name:string,from:string,source:TriggerSource='manual')=>{
    const state=core.current!;
    if(!state.layer.trigger(name,performance.now()/1000,settings.current.gain,source))return;
    state.command={label:COMMAND_LABELS[name]??name,from,at:Date.now()};
  };

  const triggerModel=(action:ModelMorphAction)=>{
    if(!faceRef.current?.triggerModelAction?.(action.id))return;
    core.current!.command={label:action.label,from:action.toggle?'模型叠加':'模型形态',at:Date.now()};
  };

  useEffect(()=>{
    const state=core.current!;
    if(window.matchMedia('(max-width: 1024px)').matches)stage.current?.parentElement?.scrollIntoView({block:'nearest'});
    const controller=new AbortController();
    const surface=canvas.current!,model=local.model;
    let disposed=false,frame=0,face:FaceView|null=null;
    const base=new Float32Array(ARKIT_COUNT),sample=new Float32Array(ARKIT_COUNT);
    const reduced=window.matchMedia?.('(prefers-reduced-motion: reduce)').matches??false;
    let last=performance.now();
    const loop=()=>{
      if(disposed||!face)return;
      const now=performance.now(),dt=Math.min(0.1,(now-last)/1000);last=now;
      const timeline=state.timeline;
      let speaking=false,source:string|null=null;
      if(timeline.key){
        const receipt=playback(timeline.key,now);
        let cursor:number|null=null;
        if(receipt){cursor=receipt.state==='playing'?receipt.samples:null;source=receipt.source;}
        else if(timeline.firstArrival!==null&&now-timeline.firstArrival>RECEIPT_WAIT_MS){
          cursor=(timeline.firstStart??0)+(now-timeline.firstArrival-RECEIPT_WAIT_MS)*TTS_RATE/1000;
          source='estimate';
        }
        if(cursor!==null&&timeline.sample(cursor,sample)==='active'){speaking=true;timeline.prune(cursor);}
      }
      const release=1-Math.exp(-dt/(timeline.stoppedAt===null?RELEASE_S:INTERRUPT_RELEASE_S));
      const amount=settings.current.gain;
      for(let i=0;i<ARKIT_COUNT;i++){
        if(speaking)base[i]=Math.min(1,sample[i]*(KEEP_GAIN.has(i)?1:amount));
        else base[i]-=base[i]*release;
      }
      const head=state.layer.apply(base,now/1000,speaking,state.shown,amount);
      if(reduced){head.pitch*=0.3;head.yaw*=0.3;head.roll*=0.3;}
      sampleVirtualServos(state.shown,head,state.servoFrame);
      if(state.servoHistory.record(state.servoFrame,now)&&servosOpenRef.current&&servoCanvas.current){
        drawServoPlot(servoCanvas.current,state.servoHistory);
      }
      face.update(state.shown,head);face.render();
      state.speaking=speaking;state.source=source;
      frame=requestAnimationFrame(loop);
    };
    const loading=model?import('./face-mmd').then(({createMmdView})=>
      createMmdView(surface,local.files,model,controller.signal,presetRef.current,next=>setPresetState(next)))
      :createFaceView(surface,undefined,next=>setPresetState(next));
    loading.then(created=>{
      if(disposed){created.dispose();return;}
      face=created;faceRef.current=created;
      setHasBody(Boolean(created.hasBody));
      const actions=created.modelActions??[];
      setModelActions(actions);
      if(!actions.length)setActionTab('general');
      if(!created.hasBody)setPresetState('closeup');
      setLoaded(true);
      const box=stage.current?.getBoundingClientRect();
      face.resize(Math.max(1,box?.width??400),Math.max(1,box?.height??440));
      frame=requestAnimationFrame(loop);
    }).catch(reason=>{
      if(!disposed)setError(modelLabel(model)+'加载失败，请检查模型和贴图。'+(reason instanceof Error?reason.message:String(reason)));
    });
    const resize=new ResizeObserver(entries=>{
      const box=entries[0]?.contentRect;
      if(face&&box)face.resize(Math.max(1,box.width),Math.max(1,box.height));
    });
    if(stage.current)resize.observe(stage.current);
    return ()=>{disposed=true;faceRef.current=null;controller.abort();cancelAnimationFrame(frame);resize.disconnect();face?.dispose();};
  },[local.model,roomId]);

  useEffect(()=>{
    const state=core.current!;
    if(!roomId||!urls)return;
    state.timeline.reset();state.clock=new PlaybackClock();state.health=null;state.rooms={};
    const subscriptions=CHANNELS.filter(channel=>urls[channel]).map(channel=>subscribeRoom(
      urls[channel],roomId,urls[channel].split('/').pop()!,message=>{
        const now=performance.now();
        if(channel==='sam'){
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
              a2e:m.a2e===true,ttsConnected:typeof m.tts_connected==='boolean'?m.tts_connected:undefined,at:now};
          }
        }else if(channel==='voice'){
          state.clock.onReceipt(message,now);
          const data=message.data as Record<string,unknown>|undefined;
          if(message.type==='tts.playback.stop'&&data&&typeof data.conversation_id==='string'&&
            Number.isSafeInteger(data.stream_epoch))state.timeline.stop(streamKey(data.conversation_id,Number(data.stream_epoch)),null);
        }else if(message.type==='action_trigger'&&settings.current.follow){
          const script=(message.data as {script_id?:unknown}|undefined)?.script_id;
          const clip=typeof script==='string'?ACTION_CLIPS[script]:undefined;
          if(clip)trigger(clip,'对话动作 '+script,'cloud');
        }
      },roomState=>{state.rooms={...state.rooms,[channel]:roomState};}));
    return ()=>{for(const subscription of subscriptions)subscription.close();};
  },[roomId,urls?.sam,urls?.voice,urls?.main]);

  useEffect(()=>{
    const timer=window.setInterval(()=>{
      const state=core.current!;
      const top=Array.from(state.shown,(value,index)=>({name:ARKIT_NAMES[index],value}))
        .filter(item=>item.value>0.04).sort((a,b)=>b.value-a.value).slice(0,6);
      setView({speaking:state.speaking,source:state.source,frames:state.timeline.frames,late:state.timeline.late,
        latencyMs:state.timeline.lastLatencyMs,inferMs:state.timeline.lastInferMs,health:state.health,
        rooms:state.rooms,active:state.layer.activeNames,mode:state.layer.mode,
        servos:Array.from(state.servoFrame),activeModel:faceRef.current?.activeModelActions?.()??[],
        top,command:state.command,emotion:state.speaking?state.timeline.emotion:null});
    },200);
    return ()=>window.clearInterval(timer);
  },[]);

  const now=performance.now();
  const health=healthText(view?.health??null,now);
  const roomsOpen=CHANNELS.every(channel=>view?.rooms[channel]==='open');
  const activeModelSet=new Set(view?.activeModel??[]);
  const modelByGroup={
    eyes:modelActions.filter(item=>item.group==='eyes'),
    mouth:modelActions.filter(item=>item.group==='mouth'),
    fx:modelActions.filter(item=>item.group==='fx'),
  };
  const servos=view?.servos??[];
  const mode=view?.mode??(idlePatrol?'patrol':'idle');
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
        {models.map((model,i)=><option key={i} value={i}>{modelLabel(model)}</option>)}
      </select>
      <button type="button" className="quiet-button" onClick={()=>picker.current?.click()}
        title="选择包含 PMX 和贴图的文件夹，仅在此标签页读取">{models.length?'更换文件夹':'选择本地模型文件夹'}</button>
      <input type="file" multiple hidden ref={picker} {...{webkitdirectory:''}} aria-label="本地 MMD 文件夹"
        onChange={event=>openFolder(event.target)}/>
    </div>
    {folderError&&<span role="alert">{folderError}</span>}
    <div className="face-preview-stage" ref={stage}>
      <canvas key={local.model?local.files.indexOf(local.model)+':'+local.model.name:'white'} ref={canvas}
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
      {local.model&&/^anna(_二阶段)?\.pmx$/i.test(local.model.name)&&
        <span className="face-credit">模型　鸣潮 / 白泽</span>}
      <span className={'face-preview-state '+(view?.speaking?'speaking':'')} role="status">
        {error??(!loaded?'加载'+modelLabel(local.model)+'…':view?.speaking?'说话中 · '+(SOURCE_LABELS[view.source??'']??'—'):'待机')}
      </span>
    </div>
    <div className="face-preview-status">
      <span className={'face-pill tone-'+health.tone} title={health.title}>{health.text}</span>
      <span className={'face-pill tone-'+(roomsOpen?'good':'warn')}
        title={CHANNELS.map(channel=>`${CHANNEL_LABELS[channel]}（${urls?.[channel]?.split('/').pop()??'未配置'}）：${view?.rooms[channel]??'未连接'}`).join('\n')}>
        Room {roomsOpen?'已订阅':'连接中'}</span>
      <span className={'face-pill tone-'+(mode==='speaking'||mode==='cloud'?'good':mode==='patrol'?'warn':'neutral')}
        title="当前脖子与眼神的控制权来源（说话/云端动作会自动平滑接管待机巡视）">
        控制：{CONTROL_MODE_LABELS[mode]}</span>
      {view&&view.frames>0&&<span className="face-pill" title="这一句收到的表情帧；晚到 = 到达时这几帧的声音已经播过">
        本句 {view.frames} 帧{view.late?` · 晚到 ${view.late}`:''}{view.latencyMs!=null?` · 出帧 ${view.latencyMs} ms`:''}</span>}
      {view?.emotion&&<span className="face-pill" title="Audio2Emotion 声学权重，可能误判，不代表对话意图">
        语气估计 {emotionText(view.emotion)}</span>}
    </div>
    <label className="face-preview-gain">夸张程度
      <input type="range" min="0.8" max="2.2" step="0.05" value={gain}
        onChange={event=>setGain(Number(event.target.value))} aria-label="表情夸张程度"/>
      <output>{Number(gain.toFixed(2))}×</output>
    </label>
    <div className="face-preview-toggles">
      <label className="face-preview-follow"><input type="checkbox" checked={follow}
        onChange={event=>setFollow(event.target.checked)}/>跟随对话动作</label>
      <label className="face-preview-follow"
        title="默认值来自 config/runtime_defaults.toml [face_preview].idle_patrol（可用 .env 的 ANNIE_FACE_IDLE_PATROL_ENABLED 覆盖）">
        <input type="checkbox" checked={idlePatrol}
          onChange={event=>{patrolEdited.current=true;setIdlePatrol(event.target.checked);}}/>待机巡视</label>
    </div>
    <details className="face-servos" open={servosOpen}
      onToggle={event=>{
        const open=(event.currentTarget as HTMLDetailsElement).open;
        setServosOpen(open);
        if(open&&servoCanvas.current)drawServoPlot(servoCanvas.current,core.current!.servoHistory);
      }}>
      <summary>
        <span>虚拟舵机曲线（30 Hz）</span>
        <span className="face-servo-summary">
          颈 Y {formatServoValue(0,servos[0]??0)} · P {formatServoValue(1,servos[1]??0)} · R {formatServoValue(2,servos[2]??0)}
        </span>
      </summary>
      <canvas ref={servoCanvas} className="face-servo-canvas" width={320} height={156}
        aria-label="脖子与面部 30 Hz 虚拟舵机曲线"/>
      <div className="face-servo-grid">
        {SERVO_CHANNELS.map((channel,index)=><span key={channel.id} className="face-servo-cell">
          <i className="face-servo-dot" style={{background:channel.color}}/>
          <span>{channel.label}</span>
          <strong>{formatServoValue(index,servos[index]??0)}</strong>
        </span>)}
      </div>
    </details>
    <div className="face-action-tabs" role="tablist" aria-label="动作分类">
      <button type="button" role="tab" aria-selected={actionTab==='general'}
        className={'face-tab-btn'+(actionTab==='general'?' active':'')}
        onClick={()=>setActionTab('general')}>通用 ({FACE_COMMANDS.length})</button>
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
