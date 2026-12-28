// 3D 演播台右栏：舵机映射与实时姿态面板。
// 含颈部 3 轴精密半圆角度表盘、30 Hz 双轨示波器（仅可见时绘制）、动态舵机限位清单（与 3D 表面锚点双向联动）与 ARKit 52 活跃权重条。
import {useMemo,type RefObject} from 'react';
import {Pause,Play,RefreshCw} from 'lucide-react';
import {SpringSegmented} from './face-studio-controls';
import {
  FEEDBACK_MODE_LABELS,
  GROUP_COLORS,
  GROUP_LABELS,
  servoLimitRatio,
  type ActuatorManifest,
  type ActuatorState,
  type AnchorSite,
  type ServoSpec,
} from './actuator-protocol';
import {CONTROL_MODE_LABELS,type ControlMode} from './face-rig';
import {
  DualTrackHistory,
  NECK_LIMITS,
  SERVO_CHANNELS,
  formatServoValue,
} from './face-servos';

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

export type BandConfig={indices:readonly number[];invertPitchRoll?:boolean;unitText?:string};
export const STUDIO_NECK_BAND:BandConfig={indices:[0,1,2],invertPitchRoll:true,unitText:'±deg'};
export const STUDIO_EYE_BAND:BandConfig={indices:[3,4,5,6,7,8]};
export const STUDIO_MOUTH_BAND:BandConfig={indices:[9,10,11]};

/** 零分配 30 Hz 双轨波形绘制（目标虚线 vs 回传实线），调用方仅在舵机面板可见时触发。 */
export function drawStudioDualBand(
  canvas:HTMLCanvasElement|null,
  history:DualTrackHistory,
  band:BandConfig,
  hasActual:boolean,
){
  if(!canvas||canvas.offsetParent===null)return;
  const rect=canvas.getBoundingClientRect();
  const cssW=Math.max(180,Math.round(rect.width||canvas.clientWidth||360));
  const cssH=Math.max(72,Math.round(rect.height||canvas.clientHeight||96));
  const dpr=Math.min(window.devicePixelRatio||1,1.5);
  const targetW=Math.round(cssW*dpr),targetH=Math.round(cssH*dpr);
  if(canvas.width!==targetW||canvas.height!==targetH){canvas.width=targetW;canvas.height=targetH;}
  const ctx=canvas.getContext('2d');
  if(!ctx)return;
  ctx.save();
  ctx.scale(dpr,dpr);
  ctx.clearRect(0,0,cssW,cssH);

  const padX=8,padY=10,usableW=cssW-padX*2,usableH=cssH-padY*2;
  ctx.strokeStyle='rgba(148, 163, 184, 0.11)';
  ctx.lineWidth=1;
  for(const frac of [0.15,0.5,0.85]){
    const y=Math.round(padY+usableH*frac)+0.5;
    ctx.beginPath();
    ctx.setLineDash(frac===0.5?[4,4]:[]);
    ctx.moveTo(padX,y);ctx.lineTo(cssW-padX,y);ctx.stroke();
  }
  ctx.setLineDash([]);
  if(band.unitText){
    ctx.fillStyle='rgba(148, 163, 184, 0.45)';
    ctx.font='9.5px ui-monospace, SFMono-Regular, Menlo, monospace';
    ctx.fillText(`+${NECK_MAX_DEG.yaw.toFixed(0)}°`,padX+2,padY+usableH*0.15-2);
    ctx.fillText('0°',padX+2,padY+usableH*0.5-2);
    ctx.fillText(`-${NECK_MAX_DEG.yaw.toFixed(0)}°`,padX+2,padY+usableH*0.85-2);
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
    ctx.save();
    ctx.strokeStyle=meta.color;
    ctx.globalAlpha=hasActual?0.52:0.95;
    ctx.lineWidth=hasActual?1.35:1.9;
    if(hasActual)ctx.setLineDash([5,4]);
    ctx.beginPath();
    for(let i=0;i<count;i++){
      const x=startX+i*stepX,y=mapY(ch,history.targetAt(i,ch));
      if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y);
    }
    ctx.stroke();
    ctx.restore();

    if(hasActual){
      ctx.save();
      ctx.strokeStyle=meta.color;
      ctx.lineWidth=2.0;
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

/** DawnUI 风格精密半圆物理表盘：显示零点、目标弧与嵌入式回传指针。 */
function NeckArcDial({value,actual,maxDeg,color}:{value:number;actual:number|null;maxDeg:number;color:string}){
  const clampN=(v:number)=>Math.max(-1,Math.min(1,v/Math.max(1,maxDeg)));
  const tNorm=clampN(value);
  const aNorm=actual!==null&&Number.isFinite(actual)?clampN(actual):null;
  // 半圆从 180°(左) 到 0°(右)，90° 为正中 0°
  const polar=(norm:number,r:number)=>{
    const rad=((90-norm*78)*Math.PI)/180;
    return [44+Math.cos(rad)*r,44-Math.sin(rad)*r] as const;
  };
  const [tx,ty]=polar(tNorm,31);
  const [ax,ay]=aNorm!==null?polar(aNorm,27):[44,44];
  const [zx,zy]=polar(0,31);
  const arcPath=(fromN:number,toN:number,r:number)=>{
    if(Math.abs(toN-fromN)<0.004)return '';
    const lo=Math.min(fromN,toN),hi=Math.max(fromN,toN);
    const [x1,y1]=polar(lo,r),[x2,y2]=polar(hi,r);
    return `M ${x1.toFixed(1)} ${y1.toFixed(1)} A ${r} ${r} 0 0 1 ${x2.toFixed(1)} ${y2.toFixed(1)}`;
  };
  const activeArc=arcPath(0,aNorm??tNorm,31);
  return <svg className="fs-dial-svg" viewBox="0 0 88 50" aria-hidden="true">
    <path d={arcPath(-1,1,31)} fill="none" stroke="rgba(255,255,255,0.12)" strokeWidth="4" strokeLinecap="round"/>
    {activeArc&&<path d={activeArc} fill="none" stroke={color} strokeWidth="4" strokeLinecap="round" opacity="0.92"/>}
    <line x1={zx} y1={zy-4} x2={zx} y2={zy+4} stroke="rgba(255,255,255,0.45)" strokeWidth="1.2"/>
    <circle cx={tx} cy={ty} r="3.2" fill="#0a0a0c" stroke={color} strokeWidth="2"/>
    {aNorm!==null&&<circle cx={ax} cy={ay} r="2.3" fill="#fe4d00"/>}
  </svg>;
}

export type FaceStudioServoProps={
  manifest:ActuatorManifest|null;
  realState:ActuatorState|null;
  effectiveState:ActuatorState|null;
  simEnabled:boolean;
  onToggleSim:()=>void;
  echoMode:'target'|'actual';
  onChangeEcho:(mode:'target'|'actual')=>void;
  paused:boolean;
  onTogglePause:()=>void;
  onRequestManifest:()=>void;
  mode:ControlMode;
  targetDeg:{yawDeg:number;pitchDeg:number;rollDeg:number};
  targetChannels:number[];
  hasActual:boolean;
  topWeights:{name:string;value:number}[];
  activeSite:AnchorSite|null;
  onHoverSite:(site:AnchorSite|null)=>void;
  onSelectSite:(site:AnchorSite)=>void;
  neckCanvasRef:RefObject<HTMLCanvasElement|null>;
  eyeCanvasRef:RefObject<HTMLCanvasElement|null>;
  mouthCanvasRef:RefObject<HTMLCanvasElement|null>;
};

export function FaceStudioServoPanel({
  manifest,realState,effectiveState,simEnabled,onToggleSim,echoMode,onChangeEcho,
  paused,onTogglePause,onRequestManifest,mode,targetDeg,targetChannels,hasActual,
  topWeights,activeSite,onHoverSite,onSelectSite,neckCanvasRef,eyeCanvasRef,mouthCanvasRef,
}:FaceStudioServoProps){
  const clampedSet=useMemo(()=>new Set(effectiveState?.clamped??[]),[effectiveState]);
  const activeLinkageGroups=useMemo(()=>{
    const groups=new Set<string>();
    if(!activeSite||!manifest)return groups;
    for(const s of manifest.servos){
      if(s.site===activeSite&&s.linkage_group)groups.add(s.linkage_group);
    }
    return groups;
  },[activeSite,manifest]);

  const servosBySection=useMemo(()=>{
    const servos=manifest?.servos??[];
    const indexed=servos.map((spec,index)=>({spec,index}));
    return {
      neck:indexed.filter(item=>item.spec.group==='neck'),
      eyes:indexed.filter(item=>item.spec.group==='eye'||item.spec.group==='eyelid'||item.spec.group==='brow'),
      mouth:indexed.filter(item=>item.spec.group==='mouth'),
      other:indexed.filter(item=>item.spec.group==='other'),
    };
  },[manifest]);

  const neckAxes=[
    {
      id:'neck_yaw',site:'neck_yaw' as AnchorSite,label:'Yaw 左右',color:'#f5f5f7',
      target:targetDeg.yawDeg,maxDeg:NECK_MAX_DEG.yaw,
      actual:effectiveState&&Number.isFinite(effectiveState.joints.neck_yaw)?effectiveState.joints.neck_yaw:null,
    },
    {
      id:'neck_pitch',site:'neck_pitch' as AnchorSite,label:'Pitch 俯仰',color:'#d4d4d8',
      target:targetDeg.pitchDeg,maxDeg:NECK_MAX_DEG.pitch,
      actual:effectiveState&&Number.isFinite(effectiveState.joints.neck_pitch)?effectiveState.joints.neck_pitch:null,
    },
    {
      id:'neck_roll',site:'neck_roll' as AnchorSite,label:'Roll 歪头',color:'#fe4d00',
      target:targetDeg.rollDeg,maxDeg:NECK_MAX_DEG.roll,
      actual:effectiveState&&Number.isFinite(effectiveState.joints.neck_roll)?effectiveState.joints.neck_roll:null,
    },
  ];

  const renderServoCards=(items:Array<{spec:ServoSpec;index:number}>)=>{
    if(!items.length)return null;
    return <div className="fs-servo-grid">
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
        return <button key={spec.key} type="button" data-servo-site={spec.site}
          className={'fs-servo-card'+(isSelected?' active':'')+(isLinked?' linked':'')+(isClamped?' clamped':'')}
          onMouseEnter={()=>spec.site!=='custom'&&onHoverSite(spec.site)}
          onMouseLeave={()=>onHoverSite(null)}
          onClick={()=>spec.site!=='custom'&&onSelectSite(spec.site)}>
          <div className="fs-servo-top">
            <span className="fs-servo-name" title={`${spec.label} (${spec.key})`}>{spec.label}</span>
            <span className="fs-servo-val">{formatServoCardValue(spec,rawAngle)}</span>
          </div>
          <div className="fs-gauge" aria-hidden="true">
            <div className="fs-gauge-fill" style={{left:`${fillLeft}%`,width:`${Math.max(2,fillWidth)}%`,background:color}}/>
            <div className="fs-gauge-mid" style={{left:`${lim.neutralRatio*100}%`}}/>
            <div className="fs-gauge-dot" style={{left:`${lim.ratio*100}%`,background:color}}/>
          </div>
          <div className="fs-servo-foot">
            <span>{spec.min}°~{spec.max}°</span>
            {isClamped
              ?<span className="fs-badge danger">触限</span>
              :spec.linkage_group
                ?<span className="fs-badge">联动·{spec.linkage_group}</span>
                :<span>中位 {spec.neutral}°</span>}
          </div>
        </button>;
      })}
    </div>;
  };

  const feedbackText=realState
    ?`${FEEDBACK_MODE_LABELS[realState.feedbackMode]} · ${manifest?.robotModel??'真机'}`
    :simEnabled?'模拟真机 · 影子回传':'仅发往目标（待真机上报）';

  return <div className="fs-panel-scroll fs-servo-panel">
    {/* 精简徕卡风遥测工具条（替代传统 2×2 工程调试按钮阵） */}
    <div className="fs-servo-toolbar">
      <div className="fs-telemetry-bar">
        <button type="button" className={'fs-sim-pill'+(simEnabled&&!realState?' is-on':'')}
          onClick={onToggleSim}
          title="无真机上报时，在本地模拟一套完整头部+颈部物理舵机清单与阻尼回传，同时解锁 3D 表面锚点">
          <i aria-hidden="true"/>
          <span>{simEnabled&&!realState?'模拟中':'模拟真机'}</span>
        </button>
        <SpringSegmented
          ariaLabel="3D 舞台驱动源"
          compact
          value={echoMode}
          onChange={onChangeEcho}
          options={[
            {id:'target',label:'目标意图',title:'3D 舞台按主脑目标姿态转动'},
            {id:'actual',label:'回传姿态',disabled:!effectiveState,title:'3D 舞台按嵌入式舵机回传角度回显'},
          ]}
        />
        <div className="fs-icon-ops">
          <button type="button" className="fs-mini-icon-btn" onClick={onRequestManifest}
            title="向 reb_servo 请求嵌入式重新上报舵机清单" aria-label="拉取清单">
            <RefreshCw size={12}/>
          </button>
          <button type="button" className={'fs-mini-icon-btn'+(paused?' is-warn':'')} onClick={onTogglePause}
            title={paused?'继续实时采样':'暂停波形采样'} aria-label={paused?'继续':'暂停'}>
            {paused?<Play size={12}/>:<Pause size={12}/>}
          </button>
        </div>
      </div>
      <div className="fs-owner-strip">
        <span className={'fs-dot-tag '+(realState?'good':simEnabled?'sky':'warn')}><i/>{feedbackText}</span>
        <span className="fs-owner-pill">
          {effectiveState&&Object.keys(effectiveState.activeOwner).length>0
            ?Object.entries(effectiveState.activeOwner).slice(0,2).map(([region,owner])=>
              `${OWNER_REGION_LABELS[region]??region}:${OWNER_SOURCE_LABELS[owner]??owner}`).join(' · ')
            :`控制权：${CONTROL_MODE_LABELS[mode]}`}
        </span>
      </div>
    </div>

    {/* 颈部 3 轴核心表盘与 30Hz 波形 */}
    <article className="fs-card fs-neck-hero">
      <div className="fs-card-head">
        <div>
          <h3>颈部 3 轴姿态</h3>
          <span className="fs-sub-tag">30 Hz 主链路 · 点击联动 3D 锚点</span>
        </div>
        <div className="fs-legend">
          <span><i className={hasActual?'dash':'solid'}/>目标</span>
          {hasActual&&<span><i className="solid"/>回传</span>}
        </div>
      </div>
      <div className="fs-dial-grid">
        {neckAxes.map(axis=>{
          const delta=axis.actual!==null?Math.abs(axis.actual-axis.target):null;
          return <button key={axis.id} type="button"
            className={'fs-dial-card'+(activeSite===axis.site?' active':'')}
            onMouseEnter={()=>onHoverSite(axis.site)}
            onMouseLeave={()=>onHoverSite(null)}
            onClick={()=>onSelectSite(axis.site)}>
            <span className="fs-dial-title"><i style={{background:axis.color}}/>{axis.label}</span>
            <NeckArcDial value={axis.target} actual={axis.actual} maxDeg={axis.maxDeg} color={axis.color}/>
            <strong className="fs-dial-num">{formatSignedDeg(axis.target)}</strong>
            <small className="fs-dial-sub">
              {axis.actual!==null?`回传 ${formatSignedDeg(axis.actual)} · Δ${delta!.toFixed(1)}°`:`±${axis.maxDeg.toFixed(0)}°`}
            </small>
          </button>;
        })}
      </div>
      <div className="fs-plot-box">
        <canvas ref={neckCanvasRef} className="fs-plot-canvas" aria-label="颈部 3 轴 30 Hz 目标与回传波形"/>
      </div>
      {renderServoCards(servosBySection.neck)}
    </article>

    {/* 眉眼区域 */}
    <article className="fs-card">
      <div className="fs-card-head">
        <h3>眉眼区域</h3>
        <div className="fs-mini-channels">
          {STUDIO_EYE_BAND.indices.slice(0,4).map(idx=>{
            const ch=SERVO_CHANNELS[idx];
            return <span key={ch.id}><i style={{background:ch.color}}/>{ch.label} <b>{formatServoValue(idx,targetChannels[idx]??0)}</b></span>;
          })}
        </div>
      </div>
      <div className="fs-plot-box compact">
        <canvas ref={eyeCanvasRef} className="fs-plot-canvas compact" aria-label="眉眼 30 Hz 波形"/>
      </div>
      {renderServoCards(servosBySection.eyes)}
    </article>

    {/* 嘴部与下颌 */}
    <article className="fs-card">
      <div className="fs-card-head">
        <h3>嘴部与下颌</h3>
        <div className="fs-mini-channels">
          {STUDIO_MOUTH_BAND.indices.map(idx=>{
            const ch=SERVO_CHANNELS[idx];
            return <span key={ch.id}><i style={{background:ch.color}}/>{ch.label} <b>{formatServoValue(idx,targetChannels[idx]??0)}</b></span>;
          })}
        </div>
      </div>
      <div className="fs-plot-box compact">
        <canvas ref={mouthCanvasRef} className="fs-plot-canvas compact" aria-label="嘴部与下颌 30 Hz 波形"/>
      </div>
      {renderServoCards(servosBySection.mouth)}
    </article>

    {servosBySection.other.length>0&&<article className="fs-card">
      <div className="fs-card-head"><h3>{GROUP_LABELS.other}</h3></div>
      {renderServoCards(servosBySection.other)}
    </article>}

    {/* ARKit 52 实时 Top 活跃通道 */}
    <article className="fs-card">
      <div className="fs-card-head">
        <h3>ARKit 52 实时权重</h3>
        <span className="fs-sub-tag">Top {topWeights.length} 活跃通道</span>
      </div>
      {topWeights.length===0
        ?<p className="fs-empty-hint">当前处于中性放松姿态</p>
        :<div className="fs-arkit-bars">
          {topWeights.map(item=><div key={item.name} className="fs-arkit-row">
            <span className="fs-arkit-name">{item.name}</span>
            <div className="fs-arkit-track"><span style={{width:`${Math.min(100,Math.round(item.value*100))}%`}}/></div>
            <strong className="fs-arkit-pct">{Math.round(item.value*100)}%</strong>
          </div>)}
        </div>}
    </article>
  </div>;
}
