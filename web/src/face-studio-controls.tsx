// DawnUI `mode=hands` 物理阻尼与光学触感控件集合（纯 CSS 弹簧 + Pointer Capture + GSAP，不引入额外动画库）：
// 1. SpringSegmented：真实移动的反白弹性滑块分段器（overshoot spring）
// 2. VernierSlider：精密游标刻度尺擦洗滑块 + Dawn-Orange 指针 + Reset-Dot 一键复位点
// 3. LightStudioPopover：互动式 2D 柔光箱轨道布光盘（实时拖动 3D 主光与虹膜眼神光）+ 色温/轮廓光游标尺 + 画质档位
// 4. FisheyeDock：底部悬浮液态磁吸鱼眼控制岛（rAF 弹簧插值、无顶边裁切、静止零开销）
// 5. ModelGalleryPopover：带分类筛选、左右快切与 GSAP 阶梯入场的悬浮毛玻璃模型画廊
import {useEffect,useLayoutEffect,useMemo,useRef,useState,type ReactNode} from 'react';
import {gsap} from 'gsap';
import {
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  FolderOpen,
  Gauge,
  MoreHorizontal,
  Sparkles,
  Sun,
} from 'lucide-react';
import {
  LIGHTING_PRESETS,
  RENDER_QUALITIES,
  type CustomLightOverride,
  type LightingPreset,
  type RenderQuality,
} from './face-lighting';
import {
  MODEL_CATEGORY_LABELS,
  modelLabel,
  modelTags,
  type Avatar,
  type ModelCategory,
} from './local-avatar';

export type SegOption<T extends string>={
  id:T;
  label:string;
  title?:string;
  disabled?:boolean;
};

/** 真实弹性移动滑块分段控件：纯白高对比胶囊在底轨中带弹性过冲平滑滑向激活项。 */
export function SpringSegmented<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  icon,
  compact=false,
  fullWidth=false,
  className='',
}:{
  options:readonly SegOption<T>[];
  value:T;
  onChange:(id:T)=>void;
  ariaLabel:string;
  icon?:ReactNode;
  compact?:boolean;
  fullWidth?:boolean;
  className?:string;
}){
  const trackRef=useRef<HTMLDivElement>(null);
  const btnRefs=useRef<Map<T,HTMLButtonElement>>(new Map());
  const [thumb,setThumb]=useState<{x:number;w:number;ready:boolean}>({x:0,w:0,ready:false});

  const measure=()=>{
    const track=trackRef.current;
    const btn=btnRefs.current.get(value);
    if(!track||!btn)return;
    const tRect=track.getBoundingClientRect();
    const bRect=btn.getBoundingClientRect();
    setThumb({x:bRect.left-tRect.left,w:bRect.width,ready:bRect.width>0});
  };

  useLayoutEffect(()=>{measure();},[value,options.length,compact,fullWidth]);
  useEffect(()=>{
    const track=trackRef.current;
    if(!track)return;
    const obs=new ResizeObserver(measure);
    obs.observe(track);
    return ()=>obs.disconnect();
  },[value,options.length]);

  return <div
    ref={trackRef}
    className={'du-seg'+(compact?' is-compact':'')+(fullWidth?' is-full':'')+(className?' '+className:'')}
    role="group"
    aria-label={ariaLabel}
  >
    {icon&&<span className="du-seg-icon" aria-hidden="true">{icon}</span>}
    <span
      className={'du-seg-thumb'+(thumb.ready?' is-ready':'')}
      aria-hidden="true"
      style={{transform:`translate3d(${thumb.x.toFixed(1)}px,0,0)`,width:`${thumb.w.toFixed(1)}px`}}
    />
    {options.map(opt=><button
      key={opt.id}
      ref={el=>{if(el)btnRefs.current.set(opt.id,el);else btnRefs.current.delete(opt.id);}}
      type="button"
      disabled={opt.disabled}
      title={opt.title}
      aria-pressed={value===opt.id}
      className={'du-seg-btn'+(value===opt.id?' is-active':'')}
      onClick={()=>onChange(opt.id)}
    >{opt.label}</button>)}
  </div>;
}

/** DawnUI `vernier-slider` + `reset-dot` 精密游标刻度擦洗尺：按住拖动丝滑调节，双击或点亮橙原点瞬时复位。 */
export function VernierSlider({
  label,
  value,
  defaultValue,
  min,
  max,
  step,
  format,
  onChange,
  onReset,
  isModified,
  disabled=false,
  ticks=25,
}:{
  label:string;
  value:number;
  defaultValue:number;
  min:number;
  max:number;
  step:number;
  format:(v:number)=>string;
  onChange:(v:number)=>void;
  onReset?:()=>void;
  isModified?:boolean;
  disabled?:boolean;
  ticks?:number;
}){
  const railRef=useRef<HTMLDivElement>(null);
  const [dragging,setDragging]=useState(false);
  const ratio=Math.max(0,Math.min(1,(value-min)/Math.max(1e-6,max-min)));
  const modified=isModified??Math.abs(value-defaultValue)>step*0.4;

  const updateFromClientX=(clientX:number)=>{
    const rail=railRef.current;
    if(!rail||disabled)return;
    const rect=rail.getBoundingClientRect();
    const frac=Math.max(0,Math.min(1,(clientX-rect.left)/Math.max(1,rect.width)));
    const raw=min+frac*(max-min);
    const snapped=Math.round(raw/step)*step;
    const clamped=Math.max(min,Math.min(max,Number(snapped.toFixed(4))));
    onChange(clamped);
  };

  return <div className={'du-vernier'+(dragging?' is-dragging':'')+(disabled?' is-disabled':'')}>
    <div className="du-vernier-head">
      <span className="du-vernier-label">{label}</span>
      <div className="du-vernier-readout">
        <output>{format(value)}</output>
        {modified&&!disabled&&<button
          type="button"
          className="du-reset-dot"
          title={`点击复位至默认（${format(defaultValue)}）`}
          aria-label={`复位${label}`}
          onClick={()=>{if(onReset)onReset();else onChange(defaultValue);}}
        />}
      </div>
    </div>
    <div
      ref={railRef}
      className="du-vernier-rail"
      role="slider"
      tabIndex={disabled?-1:0}
      aria-label={label}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuenow={value}
      aria-valuetext={format(value)}
      aria-disabled={disabled}
      onDoubleClick={()=>{if(!disabled){if(onReset)onReset();else onChange(defaultValue);}}}
      onPointerDown={e=>{
        if(disabled)return;
        e.currentTarget.setPointerCapture(e.pointerId);
        setDragging(true);
        updateFromClientX(e.clientX);
      }}
      onPointerMove={e=>{if(dragging)updateFromClientX(e.clientX);}}
      onPointerUp={e=>{
        if(!dragging)return;
        setDragging(false);
        try{e.currentTarget.releasePointerCapture(e.pointerId);}catch{}
      }}
      onPointerCancel={()=>setDragging(false)}
      onKeyDown={e=>{
        if(disabled)return;
        if(e.key==='ArrowLeft'||e.key==='ArrowDown'){e.preventDefault();onChange(Math.max(min,Number((value-step).toFixed(4))));}
        else if(e.key==='ArrowRight'||e.key==='ArrowUp'){e.preventDefault();onChange(Math.min(max,Number((value+step).toFixed(4))));}
        else if(e.key==='Home'){e.preventDefault();if(onReset)onReset();else onChange(defaultValue);}
      }}
    >
      <div className="du-vernier-ticks" aria-hidden="true">
        {Array.from({length:ticks},(_,i)=>{
          const tRatio=i/(ticks-1);
          const near=Math.abs(tRatio-ratio)<0.09;
          const major=i===0||i===ticks-1||i===Math.floor(ticks/2)||i%4===0;
          return <span key={i} className={'du-tick'+(major?' major':'')+(near?' near':'')}/>;
        })}
      </div>
      <div className="du-vernier-fill" style={{width:`${ratio*100}%`}} aria-hidden="true"/>
      <div className="du-vernier-needle" style={{left:`${ratio*100}%`}} aria-hidden="true"/>
    </div>
  </div>;
}

const DEFAULT_CUSTOM_LIGHT:CustomLightOverride={
  azimuth:-0.48,
  elevation:0.46,
  warmth:0,
  rimBoost:1,
};

function formatKelvin(warmth:number){
  // warmth -1 -> 7200K 冷清窗光，0 -> 5500K 标准影棚，+1 -> 3800K 暖金人像
  const k=Math.round(5500-warmth*1700);
  return `${k}K`;
}

/** 交互式 2D 影棚柔光箱布光盘 + 色温/轮廓光游标尺 + 画质档位悬浮工坊。 */
export function LightStudioPopover({
  open,
  onOpenChange,
  preset,
  onPresetChange,
  customLight,
  onCustomLightChange,
  quality,
  onQualityChange,
  fps,
  frameMs,
}:{
  open:boolean;
  onOpenChange:(open:boolean)=>void;
  preset:LightingPreset;
  onPresetChange:(p:LightingPreset)=>void;
  customLight:CustomLightOverride|null;
  onCustomLightChange:(c:CustomLightOverride|null)=>void;
  quality:RenderQuality;
  onQualityChange:(q:RenderQuality)=>void;
  fps:number;
  frameMs:number;
}){
  const wrapRef=useRef<HTMLDivElement>(null);
  const panelRef=useRef<HTMLDivElement>(null);
  const padRef=useRef<HTMLDivElement>(null);
  const [draggingPad,setDraggingPad]=useState(false);

  useEffect(()=>{
    if(!open)return;
    const onDown=(e:MouseEvent)=>{if(wrapRef.current&&!wrapRef.current.contains(e.target as Node))onOpenChange(false);};
    const onKey=(e:KeyboardEvent)=>{if(e.key==='Escape')onOpenChange(false);};
    window.addEventListener('mousedown',onDown);
    window.addEventListener('keydown',onKey);
    return ()=>{window.removeEventListener('mousedown',onDown);window.removeEventListener('keydown',onKey);};
  },[open,onOpenChange]);

  useLayoutEffect(()=>{
    if(!open||!panelRef.current)return;
    if(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)return;
    gsap.fromTo(panelRef.current,
      {autoAlpha:0,y:-10,scale:0.96},
      {autoAlpha:1,y:0,scale:1,duration:0.28,ease:'back.out(1.45)',clearProps:'transform,opacity'},
    );
  },[open]);

  const active=customLight??DEFAULT_CUSTOM_LIGHT;
  const presetMeta=LIGHTING_PRESETS.find(p=>p.id===preset)??LIGHTING_PRESETS[0];
  const isCustomized=customLight!==null;

  // 将 (azimuth -1..1, elevation -0.35..1) 映射到圆形轨道盘坐标 [12%..88%]
  const orbX=50+active.azimuth*38;
  const orbY=50-((active.elevation-0.325)/0.675)*36;
  const azDeg=Math.round(active.azimuth*78);
  const elDeg=Math.round(active.elevation*56);

  const updatePad=(clientX:number,clientY:number)=>{
    const el=padRef.current;
    if(!el)return;
    const rect=el.getBoundingClientRect();
    const nx=Math.max(-1,Math.min(1,((clientX-rect.left)/Math.max(1,rect.width)-0.5)/0.38));
    const ny=Math.max(-1,Math.min(1,(((rect.height-(clientY-rect.top))/Math.max(1,rect.height))-0.5)/0.36));
    const elevation=Math.max(-0.35,Math.min(1,0.325+ny*0.675));
    onCustomLightChange({
      ...(customLight??DEFAULT_CUSTOM_LIGHT),
      azimuth:Number(nx.toFixed(3)),
      elevation:Number(elevation.toFixed(3)),
    });
  };

  return <div className="du-light-wrap" ref={wrapRef}>
    <button
      type="button"
      className={'du-light-trigger'+(open?' is-open':'')+(isCustomized?' is-custom':'')}
      aria-haspopup="dialog"
      aria-expanded={open}
      title="打开交互式影棚布光盘与画质工坊（快捷键 L）"
      onClick={()=>onOpenChange(!open)}
    >
      <Sun size={13} className="du-light-icon" aria-hidden="true"/>
      <span>{isCustomized?'自定义光位':presetMeta.shortLabel}</span>
      {isCustomized&&<i className="du-light-dot" aria-hidden="true"/>}
      <ChevronDown size={12} className={'du-model-chev'+(open?' rotated':'')} aria-hidden="true"/>
    </button>

    {open&&<div className="du-light-popover" ref={panelRef} role="dialog" aria-label="影棚布光与画质工坊">
      <div className="du-light-head">
        <div>
          <strong>影棚布光工坊</strong>
          <small>拖动柔光箱实时雕塑面部光影与虹膜眼神光</small>
        </div>
        {isCustomized&&<button
          type="button"
          className="du-mini-pill-btn is-accent"
          onClick={()=>onCustomLightChange(null)}
          title="复位到预设标准灯位"
        >复位光位</button>}
      </div>

      <SpringSegmented
        ariaLabel="布光配方"
        fullWidth
        compact
        value={preset}
        onChange={p=>{onPresetChange(p);onCustomLightChange(null);}}
        options={LIGHTING_PRESETS.map(p=>({id:p.id,label:p.shortLabel,title:p.title}))}
      />

      {/* 交互式 2D 柔光箱轨道盘 */}
      <div className="du-pad-section">
        <div className="du-vernier-head">
          <span className="du-vernier-label">主柔光箱 3D 轨道</span>
          <div className="du-vernier-readout">
            <output>AZ {azDeg>=0?'+':''}{azDeg}° · EL {elDeg>=0?'+':''}{elDeg}°</output>
            {isCustomized&&<button
              type="button"
              className="du-reset-dot"
              title="复位灯位到预设"
              aria-label="复位主柔光箱灯位"
              onClick={()=>onCustomLightChange(null)}
            />}
          </div>
        </div>
        <div
          ref={padRef}
          className={'du-orbit-pad'+(draggingPad?' is-dragging':'')}
          role="application"
          aria-label="拖动调节 3D 主光柔光箱角度"
          onDoubleClick={()=>onCustomLightChange(null)}
          onPointerDown={e=>{
            e.currentTarget.setPointerCapture(e.pointerId);
            setDraggingPad(true);
            updatePad(e.clientX,e.clientY);
          }}
          onPointerMove={e=>{if(draggingPad)updatePad(e.clientX,e.clientY);}}
          onPointerUp={e=>{
            if(!draggingPad)return;
            setDraggingPad(false);
            try{e.currentTarget.releasePointerCapture(e.pointerId);}catch{}
          }}
          onPointerCancel={()=>setDraggingPad(false)}
        >
          {/* 实时光束指向人像中心 */}
          <div
            className="du-orbit-glow"
            style={{
              background:`radial-gradient(circle at ${orbX}% ${orbY}%, ${active.warmth>0.15?'rgba(255,198,142,0.28)':active.warmth<-0.15?'rgba(170,210,255,0.28)':'rgba(255,244,230,0.24)'} 0%, transparent 62%)`,
            }}
            aria-hidden="true"
          />
          <svg className="du-orbit-grid" viewBox="0 0 200 128" aria-hidden="true">
            <circle cx="100" cy="64" r="24" fill="none" stroke="rgba(255,255,255,0.08)" strokeDasharray="2 3"/>
            <circle cx="100" cy="64" r="48" fill="none" stroke="rgba(255,255,255,0.08)"/>
            <line x1="16" y1="64" x2="184" y2="64" stroke="rgba(255,255,255,0.06)"/>
            <line x1="100" y1="12" x2="100" y2="116" stroke="rgba(255,255,255,0.06)"/>
            <line x1={orbX*2} y1={orbY*1.28} x2="100" y2="64" stroke="rgba(254,77,0,0.45)" strokeWidth="1.2" strokeDasharray="3 3"/>
            <circle cx="100" cy="64" r="5" fill="rgba(255,255,255,0.12)" stroke="rgba(255,255,255,0.42)" strokeWidth="1"/>
          </svg>
          <span className="du-orbit-label top">高位蝴蝶光</span>
          <span className="du-orbit-label left">左 45°</span>
          <span className="du-orbit-label right">右 45°</span>
          <span
            className="du-orbit-orb"
            style={{left:`${orbX}%`,top:`${orbY}%`}}
            aria-hidden="true"
          />
        </div>
      </div>

      <div className="du-light-sliders">
        <VernierSlider
          label="色温调色"
          value={active.warmth}
          defaultValue={0}
          min={-1}
          max={1}
          step={0.05}
          isModified={Math.abs(active.warmth)>0.02}
          format={formatKelvin}
          onChange={v=>onCustomLightChange({...(customLight??DEFAULT_CUSTOM_LIGHT),warmth:v})}
          onReset={()=>onCustomLightChange({...(customLight??DEFAULT_CUSTOM_LIGHT),warmth:0})}
        />
        <VernierSlider
          label="发丝轮廓光"
          value={active.rimBoost}
          defaultValue={1}
          min={0.35}
          max={2.0}
          step={0.05}
          isModified={Math.abs(active.rimBoost-1)>0.02}
          format={v=>`${v.toFixed(2)}×`}
          onChange={v=>onCustomLightChange({...(customLight??DEFAULT_CUSTOM_LIGHT),rimBoost:v})}
          onReset={()=>onCustomLightChange({...(customLight??DEFAULT_CUSTOM_LIGHT),rimBoost:1})}
        />
      </div>

      <div className="du-light-quality">
        <div className="du-quality-head">
          <span className="du-vernier-label"><Gauge size={11}/>渲染画质</span>
          <span className="du-quality-fps">
            {fps>0?`${fps} fps · ${frameMs.toFixed(1)} ms`:'测算帧率…'}
          </span>
        </div>
        <SpringSegmented
          ariaLabel="渲染画质档位"
          fullWidth
          compact
          value={quality}
          onChange={onQualityChange}
          options={RENDER_QUALITIES.map(q=>({id:q.id,label:q.label,title:q.title}))}
        />
      </div>
    </div>}
  </div>;
}

export type DockActionItem={
  id:string;
  label:string;
  active?:boolean;
  accent?:boolean;
  disabled?:boolean;
  title?:string;
  onClick:()=>void;
};

/** 底部悬浮液态磁吸鱼眼控制岛：rAF 阻尼弹簧驱动邻近按钮平滑抬升与缩放，零顶边裁切、静止零开销。 */
export function FisheyeDock({
  items,
  overflowItems,
  trailing,
}:{
  items:readonly DockActionItem[];
  overflowItems?:readonly DockActionItem[];
  trailing?:ReactNode;
}){
  const itemRefs=useRef<Array<HTMLButtonElement|null>>([]);
  const pointerXRef=useRef<number|null>(null);
  const currentScales=useRef<number[]>([]);
  const rafRef=useRef<number>(0);
  const [moreOpen,setMoreOpen]=useState(false);
  const moreWrapRef=useRef<HTMLDivElement>(null);
  const morePopRef=useRef<HTMLDivElement>(null);

  const reduced=typeof window!=='undefined'&&window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

  useEffect(()=>{
    if(!moreOpen)return;
    const onDown=(e:MouseEvent)=>{if(moreWrapRef.current&&!moreWrapRef.current.contains(e.target as Node))setMoreOpen(false);};
    const onKey=(e:KeyboardEvent)=>{if(e.key==='Escape')setMoreOpen(false);};
    window.addEventListener('mousedown',onDown);
    window.addEventListener('keydown',onKey);
    return ()=>{window.removeEventListener('mousedown',onDown);window.removeEventListener('keydown',onKey);};
  },[moreOpen]);

  useLayoutEffect(()=>{
    if(!moreOpen||!morePopRef.current||reduced)return;
    gsap.fromTo(morePopRef.current,
      {autoAlpha:0,y:8,scale:0.95},
      {autoAlpha:1,y:0,scale:1,duration:0.24,ease:'back.out(1.6)',clearProps:'transform,opacity'},
    );
  },[moreOpen,reduced]);

  useEffect(()=>()=>{if(rafRef.current)cancelAnimationFrame(rafRef.current);},[]);

  const startWaveLoop=()=>{
    if(reduced||rafRef.current)return;
    const step=()=>{
      let moving=false;
      const px=pointerXRef.current;
      const list=itemRefs.current;
      if(currentScales.current.length!==list.length){
        currentScales.current=new Array(list.length).fill(0);
      }
      for(let i=0;i<list.length;i++){
        const el=list[i];
        if(!el)continue;
        let target=0;
        if(px!==null){
          const rect=el.getBoundingClientRect();
          const dist=Math.abs(px-(rect.left+rect.width*0.5));
          target=Math.exp(-(dist*dist)/(2*58*58));
        }
        const cur=currentScales.current[i]??0;
        const next=cur+(target-cur)*0.24;
        const settled=Math.abs(target-next)<0.004;
        const val=settled?target:next;
        currentScales.current[i]=val;
        if(!settled)moving=true;
        el.style.setProperty('--du-s',(1+0.17*val).toFixed(3));
        el.style.setProperty('--du-y',`${(-6.5*val).toFixed(2)}px`);
      }
      if(moving||px!==null){
        rafRef.current=requestAnimationFrame(step);
      }else{
        rafRef.current=0;
      }
    };
    rafRef.current=requestAnimationFrame(step);
  };

  const triggerBounce=(el:HTMLButtonElement|null)=>{
    if(!el||reduced)return;
    gsap.fromTo(el,{scale:0.88},{scale:1,duration:0.34,ease:'back.out(2.3)',clearProps:'scale'});
  };

  return <div
    className="du-dock"
    role="toolbar"
    aria-label="演播台悬浮控制岛"
    onPointerMove={e=>{if(e.pointerType==='mouse'){pointerXRef.current=e.clientX;startWaveLoop();}}}
    onPointerLeave={()=>{pointerXRef.current=null;startWaveLoop();}}
  >
    <div className="du-dock-group">
      {items.map((item,idx)=><button
        key={item.id}
        ref={el=>{itemRefs.current[idx]=el;}}
        type="button"
        disabled={item.disabled}
        title={item.title}
        aria-pressed={item.active}
        className={'du-dock-btn'+(item.active?' is-active':'')+(item.accent?' is-accent':'')}
        onClick={e=>{triggerBounce(e.currentTarget);item.onClick();}}
      >
        <span>{item.label}</span>
      </button>)}

      {overflowItems&&overflowItems.length>0&&<div className="du-dock-more-wrap" ref={moreWrapRef}>
        <button
          type="button"
          className={'du-dock-btn du-dock-more-btn'+(moreOpen?' is-active':'')}
          aria-expanded={moreOpen}
          title="更多快捷表情与面捕演示"
          onClick={()=>setMoreOpen(v=>!v)}
        >
          <MoreHorizontal size={14}/>
        </button>
        {moreOpen&&<div className="du-dock-more-pop" ref={morePopRef}>
          {overflowItems.map(item=><button
            key={item.id}
            type="button"
            disabled={item.disabled}
            title={item.title}
            className={'du-more-item'+(item.active?' is-active':'')+(item.accent?' is-accent':'')}
            onClick={()=>{item.onClick();setMoreOpen(false);}}
          >{item.label}</button>)}
        </div>}
      </div>}
    </div>
    {trailing&&<>
      <span className="du-dock-divider" aria-hidden="true"/>
      <div className="du-dock-trailing">{trailing}</div>
    </>}
  </div>;
}

const GALLERY_ORDER:readonly ModelCategory[]=['realistic','anime','mmd','white'];

/** 悬浮毛玻璃模型画廊选择器：支持分类标签过滤、GSAP 阶梯卡片入场与左右一键快切。 */
export function ModelGalleryPopover({
  activeModel,
  groupedModels,
  loadingModel,
  onSelect,
  onCycle,
  onOpenFolder,
}:{
  activeModel:Avatar;
  groupedModels:Record<ModelCategory,Avatar[]>;
  loadingModel:Avatar|null;
  onSelect:(model:Avatar)=>void;
  onCycle:(dir:-1|1)=>void;
  onOpenFolder:()=>void;
}){
  const [open,setOpen]=useState(false);
  const [catFilter,setCatFilter]=useState<'all'|ModelCategory>('all');
  const wrapRef=useRef<HTMLDivElement>(null);
  const panelRef=useRef<HTMLDivElement>(null);

  useEffect(()=>{
    if(!open)return;
    const onDown=(e:MouseEvent)=>{if(wrapRef.current&&!wrapRef.current.contains(e.target as Node))setOpen(false);};
    const onKey=(e:KeyboardEvent)=>{if(e.key==='Escape')setOpen(false);};
    window.addEventListener('mousedown',onDown);
    window.addEventListener('keydown',onKey);
    return ()=>{window.removeEventListener('mousedown',onDown);window.removeEventListener('keydown',onKey);};
  },[open]);

  useLayoutEffect(()=>{
    if(!open||!panelRef.current)return;
    if(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)return;
    const ctx=gsap.context(()=>{
      gsap.fromTo(panelRef.current,
        {autoAlpha:0,y:-10,scale:0.96},
        {autoAlpha:1,y:0,scale:1,duration:0.26,ease:'back.out(1.45)',clearProps:'transform,opacity'},
      );
      gsap.from('.du-model-card',{
        autoAlpha:0,y:6,duration:0.22,stagger:0.018,ease:'power2.out',clearProps:'transform,opacity',
      });
    },panelRef);
    return ()=>ctx.revert();
  },[open,catFilter]);

  const totalCount=useMemo(
    ()=>GALLERY_ORDER.reduce((sum,cat)=>sum+groupedModels[cat].length,0),
    [groupedModels],
  );
  const visibleCats=catFilter==='all'?GALLERY_ORDER:[catFilter];
  const same=(a:Avatar,b:Avatar)=>a===b;

  return <div className="du-model-wrap" ref={wrapRef}>
    <div className="du-model-stepper">
      <button type="button" className="du-step-arrow" onClick={()=>onCycle(-1)} title="上一个模型（快捷键 [ ）" aria-label="上一个模型">
        <ChevronLeft size={13}/>
      </button>
      <button
        type="button"
        className={'du-model-trigger'+(open?' is-open':'')}
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={()=>setOpen(v=>!v)}
      >
        <Sparkles size={13} className="du-model-spark" aria-hidden="true"/>
        <span className="du-model-name">{modelLabel(activeModel)}</span>
        <ChevronDown size={13} className={'du-model-chev'+(open?' rotated':'')} aria-hidden="true"/>
      </button>
      <button type="button" className="du-step-arrow" onClick={()=>onCycle(1)} title="下一个模型（快捷键 ] ）" aria-label="下一个模型">
        <ChevronRight size={13}/>
      </button>
    </div>

    {open&&<div className="du-model-popover" ref={panelRef} role="listbox" aria-label="选择 3D 模型">
      <div className="du-model-pop-head">
        <div>
          <strong>数字人模型库 · {totalCount} 款</strong>
          <small>局域网同源缓存 · 后台流式静默无感切模</small>
        </div>
        <button type="button" className="du-mini-pill-btn" onClick={()=>{setOpen(false);onOpenFolder();}}>
          <FolderOpen size={12}/>本地目录
        </button>
      </div>
      <div className="du-model-filter-bar">
        {([
          ['all',`全部 ${totalCount}`],
          ['realistic',`写实 ${groupedModels.realistic.length}`],
          ['anime',`二次元 ${groupedModels.anime.length}`],
          ['mmd',`MMD ${groupedModels.mmd.length}`],
          ['white','白模'],
        ] as const).map(([id,label])=><button
          key={id}
          type="button"
          className={'fs-chip-tab'+(catFilter===id?' active':'')}
          onClick={()=>setCatFilter(id)}
        >{label}</button>)}
      </div>
      <div className="du-model-pop-body">
        {visibleCats.map(cat=>{
          const list=groupedModels[cat];
          if(!list.length)return null;
          return <div key={cat} className="du-model-group">
            <span className="du-model-cat">{MODEL_CATEGORY_LABELS[cat]}</span>
            <div className="du-model-grid">
              {list.map((item,idx)=>{
                const isAct=same(item,activeModel);
                const isLoading=loadingModel!==null&&same(item,loadingModel);
                const tag=modelTags(item);
                return <button
                  key={`${cat}-${idx}-${typeof item==='string'?item:item?.name??'white'}`}
                  type="button"
                  role="option"
                  aria-selected={isAct}
                  className={'du-model-card'+(isAct?' is-active':'')+(isLoading?' is-loading':'')}
                  onClick={()=>{onSelect(item);setOpen(false);}}
                >
                  <div className="du-model-card-top">
                    <span className="du-model-card-label">{modelLabel(item)}</span>
                    {isAct&&<Check size={12} className="du-model-check"/>}
                  </div>
                  {tag&&<small className="du-model-card-tag">{tag}</small>}
                </button>;
              })}
            </div>
          </div>;
        })}
      </div>
    </div>}
  </div>;
}
