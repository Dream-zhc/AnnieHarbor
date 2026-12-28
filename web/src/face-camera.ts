// 表情预览的 3D 镜头控制：特写 / 半身 / 全身平滑切换，滚轮无缝缩放，左键拖拽 3D 旋转，右键/Shift 平移，双击复位。
export type CameraPreset='closeup'|'half'|'full';

export type Framing={
  /** Vertical world-space half-span visible at distance (in model units). */
  closeupHalf:number;
  closeupY:number;
  halfHalf:number;
  halfY:number;
  fullHalf:number;
  fullY:number;
  minHalf:number;
  maxHalf:number;
  centerX:number;
  centerZ:number;
  hasBody:boolean;
};

export type CameraPose={
  targetX:number;
  targetY:number;
  targetZ:number;
  halfHeight:number;
  yaw:number;
  pitch:number;
};

const clamp=(v:number,min:number,max:number)=>Math.min(max,Math.max(min,v));
const YAW_LIMIT=Math.PI;
const PITCH_LIMIT=0.65;
const DAMP_S=0.11;

export class FaceCamera{
  readonly framing:Framing;
  current:CameraPose;
  target:CameraPose;
  preset:CameraPreset='closeup';
  /** 光学水平取景偏移比例（-0.25..0.25，正值使人物平滑左移以避让右侧悬浮抽屉，零视角畸变）。 */
  stageShift=0;
  targetStageShift=0;
  private customPan=false;

  constructor(framing:Framing,initial:CameraPreset='closeup'){
    this.framing=framing;
    const pose=this.poseFor(initial);
    this.preset=framing.hasBody?initial:'closeup';
    this.current={...pose};
    this.target={...pose};
  }

  poseFor(preset:CameraPreset):CameraPose{
    const f=this.framing;
    const effective=f.hasBody?preset:'closeup';
    const halfHeight=effective==='full'?f.fullHalf:effective==='half'?f.halfHalf:f.closeupHalf;
    const targetY=effective==='full'?f.fullY:effective==='half'?f.halfY:f.closeupY;
    return {targetX:f.centerX,targetY,targetZ:f.centerZ,halfHeight,yaw:0,pitch:0};
  }

  /** Smoothly switch to a framing preset and re-center orbit/pan. */
  setPreset(preset:CameraPreset,immediate=false){
    this.preset=this.framing.hasBody?preset:'closeup';
    this.customPan=false;
    this.target=this.poseFor(this.preset);
    if(immediate)this.current={...this.target};
  }

  /** Intimate macro face framing (eyes + mouth micro-expressions) without breaking standard presets. */
  setMacro(immediate=false){
    const f=this.framing;
    this.preset='closeup';
    this.customPan=false;
    this.target={
      targetX:f.centerX,
      targetY:f.closeupY-f.closeupHalf*0.04,
      targetZ:f.centerZ,
      halfHeight:clamp(f.closeupHalf*0.66,f.minHalf,f.maxHalf),
      yaw:0,
      pitch:0,
    };
    if(immediate)this.current={...this.target};
  }

  /** Seamless zoom from wheel deltaY (>0 zooms out, <0 zooms in). */
  zoomBy(deltaY:number){
    const f=this.framing;
    const factor=Math.exp(clamp(deltaY,-240,240)*0.0016);
    const next=clamp(this.target.halfHeight*factor,f.minHalf,f.maxHalf);
    this.target.halfHeight=next;
    if(!this.customPan&&f.hasBody){
      this.target.targetY=this.autoTargetY(next);
    }
    this.preset=this.nearestPreset(next);
  }

  /** Orbit around the current target (dx/dy in CSS pixels). */
  orbitBy(dx:number,dy:number){
    this.target.yaw=clamp(this.target.yaw-dx*0.0085,-YAW_LIMIT,YAW_LIMIT);
    this.target.pitch=clamp(this.target.pitch+dy*0.0065,-PITCH_LIMIT,PITCH_LIMIT);
  }

  /** Pan the target in screen-aligned XY (dx/dy in CSS pixels, viewportHeight in CSS pixels). */
  panBy(dx:number,dy:number,viewportHeight:number){
    const f=this.framing;
    const scale=(this.current.halfHeight*2)/Math.max(120,viewportHeight);
    const spanX=Math.max(f.fullHalf*0.6,f.closeupHalf*1.2);
    const minY=Math.min(f.fullY-f.fullHalf*0.5,f.closeupY-f.closeupHalf);
    const maxY=Math.max(f.closeupY+f.closeupHalf*0.6,f.fullY+f.fullHalf*0.5);
    this.customPan=true;
    this.target.targetX=clamp(this.target.targetX-dx*scale,f.centerX-spanX,f.centerX+spanX);
    this.target.targetY=clamp(this.target.targetY+dy*scale,minY,maxY);
  }

  /** Smoothly offset the projection center horizontally when side drawers open/close. */
  setStageShift(ratio:number,immediate=false){
    this.targetStageShift=clamp(ratio,-0.25,0.25);
    if(immediate)this.stageShift=this.targetStageShift;
  }

  /** Reset orbit, pan and zoom to the active preset. */
  reset(){this.setPreset(this.preset);}

  /** Advance smooth damping by `dt` seconds; returns true while still moving. */
  step(dt:number,reducedMotion=false):boolean{
    const alpha=reducedMotion?1:1-Math.exp(-Math.max(0,Math.min(0.1,dt))/DAMP_S);
    let moving=false;
    for(const key of ['targetX','targetY','targetZ','halfHeight','yaw','pitch'] as const){
      const diff=this.target[key]-this.current[key];
      if(Math.abs(diff)>1e-4){
        this.current[key]+=diff*alpha;
        moving=true;
      }else{
        this.current[key]=this.target[key];
      }
    }
    const shiftDiff=this.targetStageShift-this.stageShift;
    if(Math.abs(shiftDiff)>1e-4){
      this.stageShift+=shiftDiff*alpha;
      moving=true;
    }else{
      this.stageShift=this.targetStageShift;
    }
    return moving;
  }

  /** Computes camera eye position for a PerspectiveCamera with vertical FOV in degrees. */
  eye(fovDeg:number,aspect:number){
    const halfRad=(fovDeg*Math.PI/180)/2;
    const effectiveHalf=this.current.halfHeight*Math.max(1,0.78/Math.max(0.4,aspect));
    const distance=effectiveHalf/Math.tan(halfRad);
    const cosPitch=Math.cos(this.current.pitch);
    return {
      x:this.current.targetX+Math.sin(this.current.yaw)*cosPitch*distance,
      y:this.current.targetY+Math.sin(this.current.pitch)*distance,
      z:this.current.targetZ+Math.cos(this.current.yaw)*cosPitch*distance,
      distance,
    };
  }

  private autoTargetY(halfHeight:number){
    const f=this.framing;
    if(halfHeight<=f.closeupHalf)return f.closeupY;
    if(halfHeight<=f.halfHalf){
      const t=(halfHeight-f.closeupHalf)/Math.max(1e-4,f.halfHalf-f.closeupHalf);
      return f.closeupY+(f.halfY-f.closeupY)*t;
    }
    const t=clamp((halfHeight-f.halfHalf)/Math.max(1e-4,f.fullHalf-f.halfHalf),0,1);
    return f.halfY+(f.fullY-f.halfY)*t;
  }

  private nearestPreset(halfHeight:number):CameraPreset{
    const f=this.framing;
    if(!f.hasBody)return 'closeup';
    const dClose=Math.abs(Math.log(halfHeight/f.closeupHalf));
    const dHalf=Math.abs(Math.log(halfHeight/f.halfHalf));
    const dFull=Math.abs(Math.log(halfHeight/f.fullHalf));
    if(dFull<=dHalf&&dFull<=dClose)return 'full';
    if(dHalf<=dClose)return 'half';
    return 'closeup';
  }
}

/** Attaches mouse-wheel zoom, drag orbit/pan and double-click reset to a canvas. */
export function bindCanvasCamera(
  canvas:HTMLCanvasElement,
  camera:FaceCamera,
  onChange?:(preset:CameraPreset)=>void,
){
  let mode:'none'|'orbit'|'pan'='none';
  let pointerId=-1,lastX=0,lastY=0;
  const notify=()=>onChange?.(camera.preset);
  const onWheel=(event:WheelEvent)=>{
    event.preventDefault();
    const scale=event.deltaMode===1?28:event.deltaMode===2?240:1;
    camera.zoomBy(event.deltaY*scale);
    notify();
  };
  const onPointerDown=(event:PointerEvent)=>{
    if(event.button!==0&&event.button!==2&&event.button!==1)return;
    event.preventDefault();
    mode=event.button===2||event.button===1||event.shiftKey?'pan':'orbit';
    pointerId=event.pointerId;
    lastX=event.clientX;lastY=event.clientY;
    canvas.setPointerCapture?.(event.pointerId);
  };
  const onPointerMove=(event:PointerEvent)=>{
    if(mode==='none'||event.pointerId!==pointerId)return;
    const dx=event.clientX-lastX,dy=event.clientY-lastY;
    lastX=event.clientX;lastY=event.clientY;
    if(mode==='orbit')camera.orbitBy(dx,dy);
    else camera.panBy(dx,dy,canvas.clientHeight||320);
  };
  const endDrag=(event:PointerEvent)=>{
    if(event.pointerId!==pointerId)return;
    mode='none';pointerId=-1;
    try{canvas.releasePointerCapture?.(event.pointerId);}catch{}
  };
  const onDoubleClick=()=>{camera.reset();notify();};
  const onContextMenu=(event:MouseEvent)=>{event.preventDefault();};
  canvas.addEventListener('wheel',onWheel,{passive:false});
  canvas.addEventListener('pointerdown',onPointerDown);
  canvas.addEventListener('pointermove',onPointerMove);
  canvas.addEventListener('pointerup',endDrag);
  canvas.addEventListener('pointercancel',endDrag);
  canvas.addEventListener('dblclick',onDoubleClick);
  canvas.addEventListener('contextmenu',onContextMenu);
  return ()=>{
    canvas.removeEventListener('wheel',onWheel);
    canvas.removeEventListener('pointerdown',onPointerDown);
    canvas.removeEventListener('pointermove',onPointerMove);
    canvas.removeEventListener('pointerup',endDrag);
    canvas.removeEventListener('pointercancel',endDrag);
    canvas.removeEventListener('dblclick',onDoubleClick);
    canvas.removeEventListener('contextmenu',onContextMenu);
  };
}
