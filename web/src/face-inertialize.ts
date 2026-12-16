// 面部 52 维 ARKit 惯性化过渡层（基于 Orangeduck / UE5 临界阻尼弹簧 Inertialization 算法）。
// 稳态流式帧（如 A2F 说话口型、正常播放中的单条动画）零延迟直通；
// 一旦发生动作切换、打断、重触发或状态切入/切出，捕获位置与速度差值并按分通道半衰期 C1 平滑衰减到 0，
// 保证任意新动作切入都无瞬移、无抽搐、无过冲，且不拖慢嘴型与眨眼闭眼响应。
import {ARKIT_COUNT,ARKIT_NAMES} from './face-frames.ts';

// 临界阻尼弹簧精确半衰期系数：(1 + y*h) * exp(-y*h) = 0.5 => y*h = 1.67834699
const HALF_LIFE_K=1.67834699;
const MAX_OFFSET_VEL=3.2;  // 限制捕获初速度，保证有机惯性的同时不产生过冲振铃
const MAX_TRACKED_DT=0.25;  // 切后台回来或单元测试大步长跳转直接同步，不拖残影
const SNAP_POS=1e-4;
const SNAP_VEL=1e-3;

const SPEECH_ARTICULATION=new Uint8Array(ARKIT_COUNT);
const CHANNEL_HALF_LIFE=new Float32Array(ARKIT_COUNT);
const JUMP_THRESHOLD=new Float32Array(ARKIT_COUNT);

for(let i=0;i<ARKIT_COUNT;i++){
  const name=ARKIT_NAMES[i];
  const isBlink=/^eyeBlink/.test(name);
  const isEyeLook=/^eyeLook/.test(name);
  const isArticulation=/^(jaw|mouth(?!Smile|Frown|Dimple)|tongueOut)/.test(name);
  if(isArticulation)SPEECH_ARTICULATION[i]=1;
  if(isBlink){
    // 眼睑快响应：保留 70 ms 眨眼利落闭眼（正常 30/60 Hz 闭眼步进可达 0.45，不误拦截），仅平滑打断与硬切
    CHANNEL_HALF_LIFE[i]=0.026;
    JUMP_THRESHOLD[i]=0.72;
  }else if(isEyeLook){
    // 视线快扫视：保留真实弹道眼跳速度，消除 look_left <-> look_right 切换瞬移
    CHANNEL_HALF_LIFE[i]=0.030;
    JUMP_THRESHOLD[i]=0.38;
  }else if(isArticulation){
    // 非说话期口颌动作（如哈欠被打断、噘嘴切微笑）快速收口
    CHANNEL_HALF_LIFE[i]=0.034;
    JUMP_THRESHOLD[i]=0.35;
  }else{
    // 眉眼/脸颊/微笑/皱眉/鼻翼等表情肌：偏有机的肌肉松弛过渡（约 180 ms 融合完成）
    CHANNEL_HALF_LIFE[i]=0.072;
    JUMP_THRESHOLD[i]=0.35;
  }
}

export function isSpeechArticulationChannel(index:number):boolean{
  return SPEECH_ARTICULATION[index]===1;
}

export function channelHalfLife(index:number):number{
  return CHANNEL_HALF_LIFE[index];
}

/** 临界阻尼弹簧解析衰减一步（无数值发散，严格 C1 连续）。 */
export function decaySpringDamper(
  pos:number,
  vel:number,
  halfLife:number,
  dt:number,
):[number,number]{
  if(dt<=0)return [pos,vel];
  const y=HALF_LIFE_K/Math.max(1e-4,halfLife);
  const j1=vel+pos*y;
  const e=Math.exp(-y*dt);
  const nextPos=e*(pos+j1*dt);
  const nextVel=e*(vel-j1*y*dt);
  if(Math.abs(nextPos)<SNAP_POS&&Math.abs(nextVel)<SNAP_VEL)return [0,0];
  return [nextPos,nextVel];
}

export type InertializeOptions={
  /** 发生结构性切换（新动作触发、动作替换、模式切换、说话启停）时为 true。 */
  transition:boolean;
  /** 当前正由 A2F 等语音帧驱动说话：口颌发音通道保持零延迟直通，仅表情肌与眼动平滑。 */
  speaking:boolean;
  /** 语音帧基准权重（可选）：口颌发音通道只惯性化叠加动作增量，保证语音口型与外部释放曲线零失真。 */
  base?:Float32Array;
  /** 为 true 时直接跟手同步（例如实时拖动夸张强度滑块预览）。 */
  bypass?:boolean;
};

/** 52 维 ARKit 权重的惯性化过渡器。 */
export class FaceInertializer{
  private initialized=false;
  private outPos=new Float32Array(ARKIT_COUNT);
  private outVel=new Float32Array(ARKIT_COUNT);
  private prevRaw=new Float32Array(ARKIT_COUNT);
  private offPos=new Float32Array(ARKIT_COUNT);
  private offVel=new Float32Array(ARKIT_COUNT);

  reset(){
    this.initialized=false;
    this.outPos.fill(0);
    this.outVel.fill(0);
    this.prevRaw.fill(0);
    this.offPos.fill(0);
    this.offVel.fill(0);
  }

  /**
   * 对 rawTarget（长度 52）执行惯性化平滑，将结果写入 out（可与 rawTarget 为同一数组）。
   * 正常连续帧不引入额外相位滞后；切入新动作、打断或出现通道跳变时无缝衔接。
   */
  step(rawTarget:Float32Array,dt:number,out:Float32Array,options:InertializeOptions){
    const base=options.base;
    if(!this.initialized||dt<=0||dt>MAX_TRACKED_DT||options.bypass){
      for(let i=0;i<ARKIT_COUNT;i++){
        const full=clamp01(rawTarget[i]);
        const b=base?clamp01(base[i]):0;
        const tracked=SPEECH_ARTICULATION[i]===1&&base?clamp01(full-b):full;
        out[i]=full;
        this.outPos[i]=tracked;
        this.prevRaw[i]=tracked;
        this.outVel[i]=0;
        this.offPos[i]=0;
        this.offVel[i]=0;
      }
      this.initialized=true;
      return;
    }

    const invDt=1/dt;
    for(let i=0;i<ARKIT_COUNT;i++){
      const full=clamp01(rawTarget[i]);
      const isSpeechMouth=SPEECH_ARTICULATION[i]===1;
      const b=isSpeechMouth&&base?clamp01(base[i]):0;
      // 口颌发音通道只对“非 base 的动作叠加量”做惯性过渡，语音帧本身零延迟且不被二次拖尾。
      const target=isSpeechMouth&&base?clamp01(full-b):full;
      const prevRaw=this.prevRaw[i];

      if(options.speaking&&isSpeechMouth){
        out[i]=full;
        this.outPos[i]=target;
        this.outVel[i]=0;
        this.prevRaw[i]=target;
        this.offPos[i]=0;
        this.offVel[i]=0;
        continue;
      }

      const prevOut=this.outPos[i];
      const prevVel=this.outVel[i];
      let ox=this.offPos[i];
      let ov=this.offVel[i];

      const rawJump=Math.abs(target-prevRaw);
      // 发生显式切换或单帧阶跃突变时，prevRaw 属于旧动画而非新动画，
      // 因此只继承旧输出位置与阻尼速度，把新旧差值吸收进偏移弹簧，保证严格 C1 连续且不过冲。
      if((options.transition&&Math.abs(prevOut-target)>1e-3)||rawJump>JUMP_THRESHOLD[i]){
        ox=prevOut-target;
        let dv=prevVel;
        if(ox*dv>0)dv*=0.35;
        ov=Math.max(-MAX_OFFSET_VEL,Math.min(MAX_OFFSET_VEL,dv));
      }

      if(ox!==0||ov!==0){
        const [nx,nv]=decaySpringDamper(ox,ov,CHANNEL_HALF_LIFE[i],dt);
        ox=nx;
        ov=nv;
      }

      const nextTracked=clamp01(target+ox);
      const nextVel=(nextTracked-prevOut)*invDt;
      out[i]=isSpeechMouth&&base?clamp01(b+nextTracked):nextTracked;
      this.outPos[i]=nextTracked;
      this.outVel[i]=clampVel(nextVel);
      this.prevRaw[i]=target;
      this.offPos[i]=ox;
      this.offVel[i]=ov;
    }
  }
}

function clamp01(v:number){
  return v<=0?0:v>=1?1:v;
}

function clampVel(v:number){
  return v<-8?-8:v>8?8:v;
}
