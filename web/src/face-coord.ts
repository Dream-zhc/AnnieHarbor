// 嵌入式逐帧发来的人脸坐标（reb_anniefacecoord_v1，见 docs/规范/人脸坐标协议.md）：
// 像素框换成画面里的比例、她该看的方向和对方大概多远。只读。

/** 一张脸在画面里的位置：x、y 是框的中心，w、h 是宽高，都按画面大小算成 0–1；ratio 是画面的高宽比。 */
export type FaceBox={x:number;y:number;w:number;h:number;ratio:number;name:string};

const UNKNOWN_NAMES=new Set(['','未知','陌生人','unknown','none']);
/** 认出来的名字；没认出来（“未知”等）返回空串。 */
export const knownName=(value:unknown)=>{
  const name=typeof value==='string'?value.trim().slice(0,24):'';
  return UNKNOWN_NAMES.has(name.toLowerCase())?'':name;
};

const number=(value:unknown)=>typeof value==='number'?value:NaN;
const inside=(value:number)=>Math.min(1,Math.max(0,value));

/** 看见脸返回位置，没看见返回 null；不是这种消息，或数值不对，返回 undefined（不当成人走了）。 */
export function parseFaceBox(message:unknown):FaceBox|null|undefined{
  const m=message as {type?:unknown;kind?:unknown;detected?:unknown;name?:unknown;
    bbox?:Record<string,unknown>|null;frame?:Record<string,unknown>|null}|null|undefined;
  if(m?.type!=='vision.perception'||m.kind!=='face'||typeof m.detected!=='boolean')return undefined;
  if(!m.detected)return null;
  const width=number(m.frame?.width),height=number(m.frame?.height);
  const left=inside(number(m.bbox?.x1)/width),right=inside(number(m.bbox?.x2)/width);
  const top=inside(number(m.bbox?.y1)/height),bottom=inside(number(m.bbox?.y2)/height);
  if(!(width>0&&height>0&&right>left&&bottom>top))return undefined;  // 缺字段时是 NaN，比较都不成立
  return {x:(left+right)/2,y:(top+bottom)/2,w:right-left,h:bottom-top,ratio:height/width,name:knownName(m.name)};
}

const SPAN=0.68;  // 画面从左到右，她的朝向一共转这么多弧度；上下按画面高宽比折算
/** 她自己的左边、低头为正。画面没有左右翻转时，对方在画面左侧就是在她左边。 */
export const boxDirection=(box:FaceBox)=>({yaw:(0.5-box.x)*SPAN,pitch:(box.y-0.5)*SPAN*box.ratio});
/** 按脸宽约 16 厘米、镜头横向约 60° 估，误差一两成，够两眼会聚和看远近用。 */
export const boxDistance=(box:FaceBox)=>Math.min(3,Math.max(0.3,0.139/box.w));
/** 贴着画面边：接着看不见，多半是走出去了，不是转过脸。 */
export const atEdge=(box:FaceBox)=>box.x-box.w/2<0.02||box.x+box.w/2>0.98;

/** 给工作台显示：在哪、多远。左右按你面对屏幕时看到的说。 */
export function boxText(box:FaceBox){
  const {yaw,pitch}=boxDirection(box),side=Math.abs(yaw)<0.03?'正面':yaw>0?'右边':'左边';
  return (box.name?box.name+' · ':'')+side+(pitch<-0.05?'偏上':pitch>0.05?'偏下':'')+` · 约 ${boxDistance(box).toFixed(1)} 米`;
}

/** 最近一秒收到几次、从拍到到收到多久（两台机器的时钟对得上才有数）。 */
export class CoordMeter{
  private arrivals:number[]=[];
  private delays:number[]=[];
  box:FaceBox|null=null;

  note(box:FaceBox|null,message:Record<string,unknown>,now:number,wallMs=Date.now()){
    this.box=box;
    this.arrivals.push(now);
    const delay=wallMs-number(message.ts);
    this.delays=[...this.delays,delay>=0&&delay<2000?delay:NaN].slice(-15);
  }

  read(now:number):{fps:number;delayMs:number|null;box:FaceBox|null}|null{
    this.arrivals=this.arrivals.filter(at=>now-at<1000);
    if(!this.arrivals.length)return null;
    const delays=this.delays.filter(Number.isFinite).sort((a,b)=>a-b);
    return {fps:this.arrivals.length,box:this.box,
      delayMs:delays.length>this.delays.length/2?Math.round(delays[delays.length>>1]):null};
  }
}
