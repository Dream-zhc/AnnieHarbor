// 对方的脸（视觉旁路 annie-user-face 发到 reb_sam 的 face_user）带来的共情回应：
// 对方要笑时一起笑（看笑容起势提前判断，不等笑满）、挑眉时跟着挑一点、皱眉难过时露出关切、
// 点头时回应；再按脸的大小估计对方离多远，眼睛据此会聚。只出叠加量，不碰说话口型。
import type {MomentKind} from './face-director.ts';
import {envelope} from './face-curves.ts';
import type {SocialCue} from './face-rig.ts';

/** 画面里主要的那张脸（最大的那张），各项 0–1；头姿是弧度，低头为正。 */
export type UserFace={
  at:number;smile:number;cheek:number;jawOpen:number;browUp:number;browDown:number;frown:number;eyeWide:number;
  browInner:number;browOuter:number;
  pitch:number;yaw:number;roll:number;x:number;y:number;w:number;h:number;
};
export type CoExpressionReadout={
  present:boolean;smile:number;predicted:number;state:'none'|'watching'|'co_smile'|'concern'|'nod';
  distance:number|null;fps:number;
};

const unit=(value:unknown)=>typeof value==='number'&&Number.isFinite(value)?Math.min(1,Math.max(0,value)):null;
const inFrame=(value:unknown)=>typeof value==='number'&&value>=0&&value<=1?value:null;
const angle=(value:unknown)=>typeof value==='number'&&Number.isFinite(value)&&Math.abs(value)<=1.6?value:0;

/** 视觉端直接在 vision.perception 的人脸 track 里给出同样字段时（smile、brow_inner…），不用旁路也能用。
 * 没有表情字段（包括画面里没人）一律返回 undefined：人走了靠 0.7 s 没有新帧判断，不和旁路的结果互相打架。 */
export function parseVisionFace(message:unknown,at:number):UserFace|null|undefined{
  if(!message||typeof message!=='object')return undefined;
  const m=message as Record<string,unknown>;
  if(m.type!=='vision.perception'||m.kind!=='face'||!Array.isArray(m.tracks))return undefined;
  const tracks=m.tracks.filter(track=>track&&typeof track==='object'&&typeof (track as {smile?:unknown}).smile==='number');
  if(!tracks.length)return undefined;
  return parseFaceUser({type:'face_user',room_id:'',robot_id:'',faces:tracks.map(track=>({w:0.2,h:0.26,...track}))},'','',at);
}

/** face_user 里给这个机器人的那张主脸：不是 face_user 返回 undefined；对方离开画面（没有脸）返回 null。 */
export function parseFaceUser(message:unknown,roomId:string,robotId:string,at:number):UserFace|null|undefined{
  if(!message||typeof message!=='object')return undefined;
  const m=message as Record<string,unknown>;
  if(m.type!=='face_user'||m.room_id!==roomId||m.robot_id!==robotId)return undefined;
  const faces=Array.isArray(m.faces)?m.faces.filter(face=>face&&typeof face==='object') as Record<string,unknown>[]:[];
  let best:UserFace|null=null;
  for(const face of faces){
    const x=inFrame(face.x),y=inFrame(face.y),w=inFrame(face.w),h=inFrame(face.h),smile=unit(face.smile);
    if(x===null||y===null||w===null||h===null||smile===null||w<0.02)continue;
    const parsed:UserFace={at,smile,cheek:unit(face.cheek)??0,jawOpen:unit(face.jaw_open)??0,
      browUp:unit(face.brow_up)??0,browDown:unit(face.brow_down)??0,frown:unit(face.frown)??0,
      browInner:unit(face.brow_inner)??unit(face.brow_up)??0,browOuter:unit(face.brow_outer)??unit(face.brow_up)??0,
      eyeWide:unit(face.eye_wide)??0,pitch:angle(face.pitch),yaw:angle(face.yaw),roll:angle(face.roll),x,y,w,h};
    if(!best||parsed.w*parsed.h>best.w*best.h)best=parsed;
  }
  return best;
}

const STALE_S=0.7;         // 这么久没有新帧就当对方不在画面里
const SMILE_SPAN=0.55;     // 从本人平时的嘴角到明显笑容，大约差这么多
const PREDICT_S=0.4;       // 按笑容起势往前看这么远
const NOD_COOLDOWN_S=1.8;
const LEAN_IN_M=0.42;       // 从半米多外凑到这么近，算「凑近」

/** 平滑、去掉本人基线（有人天生嘴角上扬）、估计变化速度。 */
class Channel{
  value=0;velocity=0;private base=0;private seen=false;
  update(raw:number,dt:number){
    // 刚看到这个人时把当时的样子当作平常表情；之后往下跟得快、往上跟得慢。
    if(!this.seen){this.value=raw;this.seen=true;this.base=raw;return;}
    const previous=this.value;
    this.value+=(raw-this.value)*(1-Math.exp(-dt/0.05));
    const speed=(this.value-previous)/Math.max(dt,1e-3);
    this.velocity+=(speed-this.velocity)*(1-Math.exp(-dt/0.08));
    // 基线往下跟得快、往上跟得很慢：一直笑着也不会被当成平常表情。
    this.base+=(this.value-this.base)*(1-Math.exp(-dt/(this.value<this.base?0.4:25)));
  }
  relative(span:number){return Math.min(1,Math.max(0,(this.value-this.base)/span));}
  reset(){this.seen=false;this.value=0;this.velocity=0;this.base=0;}
}

export class CoExpression{
  private lastAt=-Infinity;
  private smile=new Channel();
  private brow=new Channel();
  private frown=new Channel();
  private co=0;
  private target=0;
  private smileGoneFor=0;
  private concernFor=0;
  private concern=0;
  private nodAt=-Infinity;
  private nodKind:'ack'|'mirror'|null=null;
  private pitchTrace:{at:number;pitch:number}[]=[];
  private distance:number|null=null;
  private frames:number[]=[];
  private latest:UserFace|null=null;
  private predicted=0;
  private events:MomentKind[]=[];
  private toldAt:Partial<Record<MomentKind,number>>={};
  private farAt=-Infinity;

  /** 一帧对方的脸（null：画面里没人了）。 */
  ingest(face:UserFace|null){
    if(!face){this.latest=null;this.lastAt=-Infinity;return;}
    const dt=Number.isFinite(this.lastAt)?Math.min(0.3,Math.max(0.01,face.at-this.lastAt)):0.05;
    if(face.at-this.lastAt>STALE_S){this.smile.reset();this.brow.reset();this.frown.reset();this.pitchTrace=[];}
    this.lastAt=face.at;this.latest=face;
    this.frames.push(face.at);
    while(this.frames.length&&face.at-this.frames[0]>1)this.frames.shift();
    this.smile.update(Math.max(face.smile,0.7*face.smile+0.3*face.cheek),dt);
    this.brow.update(face.browUp,dt);
    // 难过/发愁：皱眉、撇嘴，或者眉心比眉梢抬得多（惊讶时整条眉毛一起抬，不算）。
    this.frown.update(Math.max(face.frown,face.browDown*0.8,(face.browInner-face.browOuter-0.1)*1.2),dt);
    // 画面里脸宽约 16 cm；按 60° 水平视场换算距离。
    const metres=Math.min(3,Math.max(0.3,0.139/Math.max(face.w,0.02)));
    this.distance=this.distance===null?metres:this.distance+(metres-this.distance)*(1-Math.exp(-dt/0.4));
    this.detectNod(face);
  }

  /** 对方点了一下头：低头（俯仰增大）超过 0.05 rad 又在 0.8 s 内抬回来。 */
  private detectNod(face:UserFace){
    const trace=this.pitchTrace;
    trace.push({at:face.at,pitch:face.pitch});
    while(trace.length&&face.at-trace[0].at>0.9)trace.shift();
    if(trace.length<4||face.at-this.nodAt<NOD_COOLDOWN_S)return;
    let low=0;
    for(let i=1;i<trace.length;i++)if(trace[i].pitch>trace[low].pitch)low=i;
    const before=Math.min(...trace.slice(0,low+1).map(item=>item.pitch));
    const after=trace.at(-1)!.pitch;
    const depth=trace[low].pitch-before,back=trace[low].pitch-after;
    if(low>0&&low<trace.length-1&&depth>0.05&&back>0.035){
      this.nodAt=face.at;this.nodKind=null;this.pitchTrace=[];
    }
  }

  get present(){return this.latest!==null;}

  /** 对方脸上刚发生的明显变化（笑起来、大笑、发愁、凑近），只报一次。 */
  takeEvents(){return this.events.splice(0);}

  private tell(kind:MomentKind,now:number,again:number){
    if(now-(this.toldAt[kind]??-Infinity)<again)return;
    this.toldAt[kind]=now;this.events.push(kind);
  }

  readout(now:number):CoExpressionReadout{
    const present=this.latest!==null&&now-this.lastAt<=STALE_S;
    const state:CoExpressionReadout['state']=!present?'none':this.co>0.15?'co_smile':this.concern>0.2?'concern':
      now-this.nodAt<0.8?'nod':'watching';
    return {present,smile:this.smile.relative(SMILE_SPAN),predicted:this.predicted,state,
      distance:present?this.distance:null,fps:present?this.frames.length:0};
  }

  /** 这一帧要叠加的回应。`speaking`：她自己在说话，嘴角只轻轻跟。 */
  step(now:number,dt:number,speaking:boolean):SocialCue|null{
    const present=this.latest!==null&&now-this.lastAt<=STALE_S;
    if(!present){this.latest=null;this.target=0;this.concernFor=0;}
    const level=present?this.smile.relative(SMILE_SPAN):0;
    const rising=present?Math.max(0,this.smile.velocity/SMILE_SPAN):0;
    // 预测：笑容正在起来时按速度往前看 0.4 s；起势明显（预测过 0.3、速度够快）就先一起笑。
    this.predicted=Math.min(1,level+rising*PREDICT_S);
    const onset=this.predicted>=0.3&&rising>=0.6;
    if(level<0.12&&!onset)this.smileGoneFor+=dt;else this.smileGoneFor=0;
    const gain=speaking?0.45:0.85;
    if(onset)this.target=Math.max(this.target,gain*Math.min(1,this.predicted*1.15));
    else if(level>=0.12)this.target=gain*Math.min(1,level*1.1);
    else if(this.smileGoneFor>0.2)this.target=0;
    this.co+=(this.target-this.co)*(1-Math.exp(-dt/(this.target>this.co?0.12:0.3)));
    // 关切：对方皱眉、撇嘴超过 0.6 s 又没在笑；不去模仿生气，只是眉心上提、头轻轻一歪。
    const sad=present&&this.frown.relative(0.4)>0.3&&level<0.15;
    this.concernFor=sad?this.concernFor+dt:0;
    if(present){
      const open=this.latest!.jawOpen;
      if(level>0.72&&open>0.22)this.tell('laugh',now,8);
      else if(level>0.35)this.tell('smile',now,12);
      if(this.concernFor>0.6)this.tell('sad',now,15);
      if((this.distance??1)>0.55)this.farAt=now;
      else if((this.distance??1)<LEAN_IN_M&&now-this.farAt<1.5)this.tell('near',now,6);
    }
    const concernGoal=this.concernFor>0.6&&!speaking?1:0;
    this.concern+=(concernGoal-this.concern)*(1-Math.exp(-dt/(concernGoal?0.4:0.8)));
    const brow=present?this.brow.relative(0.45)*(speaking?0.12:0.3):0;
    // 对方点头：她在说话就回一点笑意和挑眉（我看到你同意了），在听就跟着轻轻点一下。
    let nodHead=0,ack=0;
    const sinceNod=now-this.nodAt;
    if(present&&sinceNod<1.2){
      this.nodKind??=speaking?'ack':'mirror';
      if(this.nodKind==='mirror')nodHead=0.05*envelope(sinceNod-0.15,0.2,0.05,0.25);
      else ack=envelope(sinceNod-0.05,0.18,0.12,0.4);
    }
    if(this.co<0.01&&this.concern<0.01&&brow<0.01&&nodHead===0&&ack===0&&!present)return null;
    const smile=this.co+0.18*ack;
    const weights:SocialCue['weights']={
      mouthSmileLeft:0.62*smile,mouthSmileRight:0.62*smile,
      cheekSquintLeft:0.45*this.co,cheekSquintRight:0.45*this.co,
      eyeSquintLeft:0.16*this.co,eyeSquintRight:0.16*this.co,
      mouthDimpleLeft:0.1*this.co,mouthDimpleRight:0.1*this.co,
      browInnerUp:brow+0.3*this.concern+0.12*ack,
      browOuterUpLeft:brow*0.8+0.1*ack,browOuterUpRight:brow*0.8+0.1*ack,
      mouthFrownLeft:0.07*this.concern,mouthFrownRight:0.07*this.concern,
    };
    return {weights,head:{pitch:nodHead+0.02*this.concern,roll:0.045*this.concern},distance:present?this.distance:null};
  }
}
