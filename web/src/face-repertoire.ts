// 动作库的程序占位版：每组两三条手工曲线，按设计稿的规格写。嘴角先动、眼周后跟上；起势快、收回慢；
// 头只做相对动作；视线只提请求（往旁边躲、往下看），不自己转眼球。录好一组 GNM，就用录制片段替换同名的组。
import type {ArkitName} from './face-frames.ts';
import type {GroupId,Level} from './face-director.ts';
import type {HeadPose} from './face-rig.ts';

type Key=readonly [t:number,v:number];
type Keys=readonly Key[];
/** 同一条曲线写两侧时用 `*`：右边略弱一点，真人的脸不完全对称。 */
type Track=ArkitName|`${'mouthSmile'|'mouthFrown'|'mouthDimple'|'mouthPress'|'mouthStretch'|'mouthUpperUp'|'cheekSquint'|'eyeSquint'|'eyeWide'|'eyeBlink'|'browDown'|'browOuterUp'|'noseSneer'}*`;
type Recipe={
  seconds:number;
  /** 可以拉长的保持段：手一直放在头上、对方还在难过时停在这里。 */
  hold:readonly [from:number,to:number];
  face:Partial<Record<Track,Keys>>;
  pitch?:Keys;yaw?:Keys;roll?:Keys;
  /** 视线请求：从 t 起看对方脸旁边多远（0,0 是看回对方）。x 正是她自己的左边，y 正是往上。 */
  look?:readonly (readonly [t:number,x:number,y:number])[];
  /** 笑的时候一颤一颤：下巴和头一起，幅度渐小。 */
  chuckle?:{from:number;to:number;hz:number;jaw:number;head:number};
  /** 睁眼类：到这一刻之前不自动眨眼，免得最高点撞上眨眼像打瞌睡。 */
  open?:number;
  /** 眼皮由这条动作接管（享受时闭着眼）。 */
  lids?:boolean;
};

/** 起势 → 顶点 → 保持（略微松一点，不停死）→ 收回。 */
const rise=(peak:number,start:number,apex:number,holdEnd:number,end:number,sag=0.84):Keys=>
  [[start,0],[apex,peak],[holdEnd,peak*sag],[end,0]];

export const REPERTOIRE:Record<GroupId,readonly Recipe[]>={
  soft_smile:[
    {seconds:2.9,hold:[0.9,1.4],face:{'mouthSmile*':rise(0.5,0,0.55,1.5,2.75),'mouthDimple*':rise(0.12,0.1,0.6,1.4,2.4),
      'cheekSquint*':rise(0.30,0.22,0.86,1.55,2.55),'eyeSquint*':rise(0.17,0.3,0.95,1.5,2.4),'browOuterUp*':rise(0.08,0.05,0.5,1.1,2)},
      pitch:[[0,0],[0.6,0.03],[1.5,0.018],[2.85,0]],roll:[[0,0],[0.7,0.055],[1.6,0.042],[2.85,0]]},
    {seconds:2.7,hold:[0.9,1.3],face:{'mouthPress*':rise(0.2,0,0.35,1.2,2),'mouthSmile*':rise(0.44,0.08,0.56,1.4,2.6),
      'mouthDimple*':rise(0.24,0.1,0.55,1.3,2.3),'cheekSquint*':rise(0.25,0.25,0.8,1.4,2.4),'eyeSquint*':rise(0.15,0.32,0.9,1.4,2.3),
      browInnerUp:rise(0.1,0.1,0.5,1,1.8)},
      pitch:[[0,0],[0.45,0.045],[1.2,0.028],[2.6,0]],roll:[[0,0],[0.6,-0.065],[1.4,-0.05],[2.6,0]]},
    {seconds:2.8,hold:[1,1.4],face:{'cheekSquint*':rise(0.33,0,0.5,1.5,2.5),'eyeSquint*':rise(0.22,0.05,0.55,1.5,2.4),
      'mouthSmile*':rise(0.45,0.16,0.75,1.6,2.7),'browOuterUp*':rise(0.13,0,0.35,0.9,1.7)},
      pitch:[[0,0],[0.35,-0.03],[0.9,0.034],[1.7,0.012],[2.7,0]],yaw:[[0,0],[0.7,0.03],[1.6,0.02],[2.7,0]]},
  ],
  laugh:[
    {seconds:3.3,hold:[0.8,1.5],face:{'mouthSmile*':rise(0.78,0,0.38,1.6,3.1),'cheekSquint*':rise(0.62,0.12,0.6,1.6,2.85),
      'eyeSquint*':rise(0.46,0.2,0.7,1.6,2.75),'mouthUpperUp*':rise(0.18,0.05,0.45,1.3,2.2),jawOpen:rise(0.13,0.05,0.4,1.3,2),
      'mouthDimple*':rise(0.16,0.1,0.5,1.4,2.6)},
      pitch:[[0,0],[0.38,-0.085],[1.2,-0.055],[2,0.015],[3.2,0]],roll:[[0,0],[0.8,0.045],[1.8,0.03],[3.2,0]],
      chuckle:{from:0.25,to:1.75,hz:4.4,jaw:0.13,head:0.013}},
    {seconds:3.4,hold:[0.8,1.5],face:{'mouthSmile*':rise(0.72,0,0.42,1.7,3.2),'cheekSquint*':rise(0.6,0.1,0.6,1.7,3),
      'eyeSquint*':rise(0.5,0.15,0.65,1.7,2.9),'eyeBlink*':rise(0.42,0.25,0.62,1.35,1.95),jawOpen:rise(0.09,0.05,0.4,1.4,2.1),
      'mouthDimple*':rise(0.14,0.1,0.5,1.4,2.6)},
      pitch:[[0,0],[0.55,0.12],[1.5,0.085],[2.3,0],[3.3,0]],roll:[[0,0],[0.7,-0.05],[1.8,-0.03],[3.3,0]],
      look:[[0.32,0,-0.34],[1.6,0,0]],chuckle:{from:0.3,to:1.7,hz:4.8,jaw:0.09,head:0.011}},
  ],
  delight:[
    {seconds:3.1,hold:[1.2,1.7],open:0.75,face:{browInnerUp:rise(0.52,0,0.2,0.75,1.8,0.7),'browOuterUp*':rise(0.6,0,0.2,0.8,1.9,0.7),
      'eyeWide*':rise(0.36,0,0.18,0.6,1.3),jawOpen:rise(0.17,0,0.22,0.5,1.05),'mouthSmile*':rise(0.66,0.28,0.8,1.8,3),
      'cheekSquint*':rise(0.46,0.5,1.05,1.8,2.8),'eyeSquint*':rise(0.2,0.8,1.2,1.8,2.7)},
      pitch:[[0,0],[0.22,-0.07],[0.75,-0.02],[1.15,0.03],[3,0]],roll:[[0,0],[0.9,0.06],[1.9,0.045],[3,0]]},
    {seconds:3,hold:[1.1,1.6],open:0.75,face:{browInnerUp:rise(0.46,0,0.18,0.7,1.7,0.72),'browOuterUp*':rise(0.55,0,0.18,0.75,1.8,0.7),
      'eyeWide*':rise(0.32,0,0.17,0.6,1.25),'mouthSmile*':rise(0.7,0.16,0.62,1.7,2.9),jawOpen:rise(0.12,0.08,0.3,0.8,1.5),
      'cheekSquint*':rise(0.5,0.4,0.95,1.7,2.7),'eyeSquint*':rise(0.22,0.7,1.1,1.7,2.6)},
      pitch:[[0,0],[0.2,-0.06],[0.44,0.022],[0.68,-0.04],[1,0.018],[2.9,0]],yaw:[[0,0],[0.5,0.03],[1.6,0.02],[2.9,0]]},
  ],
  startle:[
    {seconds:2.1,hold:[0.4,0.6],open:0.9,face:{'eyeBlink*':[[0,0],[0.06,0.95],[0.1,0.9],[0.2,0]],browInnerUp:rise(0.6,0.06,0.24,0.6,1.7,0.7),
      'browOuterUp*':rise(0.55,0.06,0.24,0.55,1.6,0.7),'eyeWide*':rise(0.62,0.14,0.28,0.65,1.6,0.75),
      'mouthStretch*':rise(0.16,0.04,0.2,0.5,1.1),jawOpen:rise(0.1,0.04,0.2,0.5,1.1)},
      pitch:[[0,0],[0.16,-0.085],[0.42,-0.06],[1.2,-0.012],[2,0]],yaw:[[0,0],[0.2,0.03],[1.9,0]]},
    {seconds:2.2,hold:[0.45,0.65],open:0.9,face:{'eyeBlink*':[[0,0],[0.055,0.9],[0.09,0.88],[0.19,0]],browInnerUp:rise(0.66,0.06,0.26,0.6,1.8,0.7),
      'browOuterUp*':rise(0.42,0.06,0.26,0.55,1.6,0.7),'eyeWide*':rise(0.55,0.14,0.3,0.65,1.6,0.75),mouthFunnel:rise(0.12,0.05,0.24,0.5,1),
      jawOpen:rise(0.13,0.04,0.22,0.5,1.1)},
      pitch:[[0,0],[0.17,-0.06],[0.45,-0.045],[1.3,0],[2.1,0]],yaw:[[0,0],[0.2,0.075],[0.55,0.06],[2.1,0]],
      roll:[[0,0],[0.25,-0.035],[2.1,0]]},
  ],
  curious:[
    {seconds:2.7,hold:[0.8,1.3],open:0.55,face:{browInnerUp:rise(0.32,0,0.35,1.2,2.3),browOuterUpLeft:rise(0.44,0,0.35,1.2,2.3),
      browOuterUpRight:rise(0.18,0,0.4,1.1,2.1),'eyeWide*':rise(0.17,0,0.3,1.1,2),mouthPucker:rise(0.08,0.1,0.5,1.1,1.9)},
      roll:[[0,0],[0.55,0.115],[1.4,0.1],[2.6,0]],pitch:[[0,0],[0.5,-0.03],[1.4,-0.02],[2.6,0]]},
    {seconds:2.7,hold:[0.8,1.3],open:0.55,face:{browInnerUp:rise(0.38,0,0.32,1.2,2.2),'browOuterUp*':rise(0.32,0,0.35,1.2,2.2),
      'eyeWide*':rise(0.14,0,0.3,1.1,2),jawOpen:rise(0.045,0.05,0.4,1,1.7)},
      pitch:[[0,0],[0.5,0.055],[1.4,0.045],[2.6,0]],yaw:[[0,0],[0.55,0.045],[1.4,0.035],[2.6,0]],roll:[[0,0],[0.6,-0.05],[1.4,-0.04],[2.6,0]]},
  ],
  puzzled:[
    {seconds:2.7,hold:[0.8,1.4],face:{browDownLeft:rise(0.4,0,0.35,1.4,2.3),browOuterUpRight:rise(0.46,0.05,0.4,1.4,2.4),
      browInnerUp:rise(0.12,0.05,0.4,1.3,2.2),'eyeSquint*':rise(0.2,0.05,0.4,1.4,2.2),'mouthPress*':rise(0.17,0.1,0.5,1.3,2.1),
      mouthLeft:rise(0.12,0.15,0.55,1.3,2.1)},roll:[[0,0],[0.55,-0.11],[1.5,-0.095],[2.6,0]],pitch:[[0,0],[0.5,-0.022],[2.6,0]]},
    {seconds:2.6,hold:[0.8,1.3],face:{'browDown*':rise(0.34,0,0.32,1.3,2.2),browInnerUp:rise(0.2,0.1,0.45,1.2,2.1),
      'eyeSquint*':rise(0.24,0.05,0.4,1.3,2.1),mouthPucker:rise(0.12,0.1,0.5,1.2,2)},
      pitch:[[0,0],[0.4,-0.05],[1.2,-0.035],[2.5,0]],roll:[[0,0],[0.6,0.06],[1.4,0.05],[2.5,0]]},
  ],
  care:[
    {seconds:3.8,hold:[1,2],face:{browInnerUp:rise(0.6,0,0.65,2.1,3.5),'browDown*':rise(0.11,0.05,0.7,2,3.3),'mouthFrown*':rise(0.17,0.2,0.9,2.1,3.4),
      'mouthPress*':rise(0.1,0.15,0.8,1.9,3),'eyeSquint*':rise(0.1,0.2,0.85,2,3.2)},
      roll:[[0,0],[0.85,0.085],[2.2,0.074],[3.7,0]],pitch:[[0,0],[0.75,0.05],[2.2,0.04],[3.7,0]]},
    {seconds:3.6,hold:[1.2,2],face:{browInnerUp:rise(0.52,0,0.6,2.1,3.3),'mouthPress*':rise(0.2,0.1,0.6,1.9,3),'mouthFrown*':rise(0.1,0.2,0.8,2,3.1),
      'eyeSquint*':rise(0.12,0.2,0.8,2,3)},
      pitch:[[0,0],[0.55,0.085],[1.1,0.032],[1.7,0.072],[2.5,0.028],[3.5,0]],roll:[[0,0],[0.9,-0.05],[2.2,-0.042],[3.5,0]]},
  ],
  enjoy:[
    {seconds:3.7,hold:[1,1.9],lids:true,face:{'eyeBlink*':[[0,0],[0.5,0.97],[2.15,1],[2.8,0]],'mouthSmile*':rise(0.37,0.2,0.85,2.3,3.55),
      'cheekSquint*':rise(0.27,0.3,0.95,2.3,3.3),browInnerUp:rise(0.17,0,0.7,2.1,3.1)},
      roll:[[0,0],[0.8,0.1],[2.3,0.085],[3.6,0]],pitch:[[0,0],[0.7,0.06],[1.5,0.036],[2.3,0.055],[3.6,0]]},
    {seconds:3.4,hold:[0.9,1.7],lids:true,face:{'eyeBlink*':[[0,0],[0.45,0.62],[1.95,0.68],[2.6,0]],'eyeSquint*':rise(0.24,0.1,0.6,2,3),
      'mouthSmile*':rise(0.44,0.12,0.7,2.1,3.3),'cheekSquint*':rise(0.34,0.25,0.85,2.1,3.1)},
      pitch:[[0,0],[0.65,-0.04],[1.5,-0.026],[2.2,-0.034],[3.3,0]],roll:[[0,0],[0.75,-0.075],[2.1,-0.06],[3.3,0]]},
  ],
  bashful:[
    {seconds:3.3,hold:[1.5,1.9],face:{'mouthSmile*':rise(0.36,0.1,0.6,2,3.15),'mouthPress*':rise(0.24,0.05,0.4,1.3,2.1),
      'cheekSquint*':rise(0.36,0.2,0.75,2,3),browInnerUp:rise(0.25,0.05,0.45,1.6,2.6)},look:[[0.1,0.38,-0.38],[1.35,0,0]],
      pitch:[[0,0],[0.5,0.115],[1.3,0.1],[1.95,0.045],[3.2,0]],yaw:[[0,0],[0.5,0.065],[1.3,0.055],[2,0.01],[3.2,0]],
      roll:[[0,0],[0.6,-0.04],[1.8,-0.03],[3.2,0]]},
    {seconds:3.1,hold:[1.4,1.8],face:{'mouthSmile*':rise(0.42,0,0.5,1.9,3),'cheekSquint*':rise(0.4,0.15,0.65,1.9,2.9),
      'eyeSquint*':rise(0.22,0.2,0.7,1.8,2.8),'eyeBlink*':[[0.1,0],[0.3,0.9],[0.52,0.85],[0.85,0]],browInnerUp:rise(0.2,0.05,0.4,1.4,2.4)},
      look:[[0.55,-0.32,-0.34],[1.5,0,0]],pitch:[[0,0],[0.4,0.09],[1.4,0.075],[2.1,0.03],[3,0]],
      yaw:[[0,0],[0.35,-0.03],[0.62,0.03],[0.9,-0.025],[1.3,-0.03],[2.1,0],[3,0]]},
  ],
  proud:[
    {seconds:3,hold:[0.9,1.6],face:{mouthSmileLeft:rise(0.56,0,0.5,1.6,2.85),mouthSmileRight:rise(0.34,0.05,0.55,1.5,2.7),mouthDimpleLeft:rise(0.22,0.1,0.55,1.5,2.5),
      'cheekSquint*':rise(0.3,0.2,0.75,1.6,2.6),'eyeSquint*':rise(0.22,0.2,0.75,1.6,2.6),'browOuterUp*':rise(0.24,0,0.35,1.2,2.2)},
      pitch:[[0,0],[0.5,-0.095],[1.6,-0.078],[2.9,0]],roll:[[0,0],[0.7,0.045],[1.6,0.035],[2.9,0]]},
    {seconds:2.9,hold:[0.9,1.4],face:{'mouthSmile*':rise(0.48,0,0.5,1.5,2.75),'eyeSquint*':rise(0.27,0.1,0.6,1.5,2.5),'cheekSquint*':rise(0.32,0.15,0.7,1.5,2.6),
      browOuterUpLeft:rise(0.36,0,0.3,1,2),'mouthPress*':rise(0.1,0.1,0.5,1.2,2)},
      pitch:[[0,0],[0.45,-0.08],[1.2,-0.06],[1.6,0.03],[2,-0.012],[2.8,0]],yaw:[[0,0],[0.5,-0.045],[1.4,-0.035],[2.8,0]]},
  ],
  disgust:[
    {seconds:2.6,hold:[0.5,1],face:{'noseSneer*':rise(0.5,0,0.25,1,2),'browDown*':rise(0.34,0,0.3,1.1,2),'eyeSquint*':rise(0.34,0,0.3,1.1,2),
      'mouthUpperUp*':rise(0.24,0.03,0.3,0.95,1.8),'mouthFrown*':rise(0.2,0.05,0.4,1.1,2.1)},
      pitch:[[0,0],[0.3,-0.05],[1.1,-0.036],[2.5,0]],yaw:[[0,0],[0.35,0.075],[1.1,0.062],[2.5,0]]},
    {seconds:2.7,hold:[0.6,1.2],face:{browDownLeft:rise(0.28,0,0.35,1.2,2.2),browOuterUpRight:rise(0.3,0.05,0.4,1.2,2.2),'eyeBlink*':rise(0.24,0,0.35,1.2,1.9),
      'mouthPress*':rise(0.24,0.05,0.4,1.2,2.1),mouthRight:rise(0.14,0.1,0.45,1.2,2.1),'noseSneer*':rise(0.2,0,0.3,0.9,1.7)},
      yaw:[[0,0],[0.45,0.105],[1.3,0.09],[2.6,0]],roll:[[0,0],[0.5,0.04],[1.3,0.03],[2.6,0]]},
  ],
  helpless:[
    {seconds:3.1,hold:[1,1.6],face:{'eyeBlink*':[[0,0],[0.35,0.52],[0.95,0.42],[1.6,0]],browInnerUp:rise(0.36,0.1,0.6,1.7,2.8),'mouthPress*':rise(0.28,0,0.35,0.8,1.4),
      jawOpen:rise(0.06,0.6,0.92,1.15,1.7),'mouthFrown*':rise(0.13,0.2,0.8,1.7,2.8)},look:[[0.12,0.08,-0.42],[1.25,0,0]],
      pitch:[[0,0],[0.3,-0.022],[0.95,0.085],[1.8,0.055],[3,0]],roll:[[0,0],[1,0.045],[1.8,0.035],[3,0]]},
    {seconds:2.8,hold:[0.9,1.4],face:{'browOuterUp*':rise(0.17,0,0.3,0.9,1.8),browInnerUp:rise(0.2,0.05,0.4,1.4,2.4),'mouthPress*':rise(0.26,0.05,0.45,1.4,2.4),
      'eyeSquint*':rise(0.12,0.3,0.8,1.5,2.4)},look:[[0.08,0.34,0.4],[0.8,0,0]],
      yaw:[[0,0],[0.3,0.04],[0.68,-0.04],[1.05,0.02],[1.5,0],[2.7,0]],pitch:[[0,0],[0.35,-0.03],[1.1,0.03],[2.7,0]]},
  ],
};

export const variantCount=(group:GroupId)=>REPERTOIRE[group].length;

export type ActPose={weights:Partial<Record<ArkitName,number>>;head:HeadPose;look:{x:number;y:number}|null};
export type Act={duration:number;hold:readonly [number,number];openUntil:number;ownsLids:boolean;pose(t:number):ActPose};

/** 单调三次插值：过每个关键点、不过冲，两端速度为 0。 */
export function curve(keys:Keys):(t:number)=>number{
  const n=keys.length,slope:number[]=new Array(n).fill(0);
  for(let i=1;i<n-1;i++){
    const a=(keys[i][1]-keys[i-1][1])/(keys[i][0]-keys[i-1][0]),b=(keys[i+1][1]-keys[i][1])/(keys[i+1][0]-keys[i][0]);
    slope[i]=a*b<=0?0:2*a*b/(a+b);
  }
  return t=>{
    if(t<=keys[0][0])return keys[0][1];
    if(t>=keys[n-1][0])return keys[n-1][1];
    let i=0;
    while(t>keys[i+1][0])i++;
    const [t0,v0]=keys[i],[t1,v1]=keys[i+1],h=t1-t0,x=(t-t0)/h,x2=x*x,x3=x2*x;
    return v0*(2*x3-3*x2+1)+slope[i]*h*(x3-2*x2+x)+v1*(3*x2-2*x3)+slope[i+1]*h*(x3-x2);
  };
}

/** 幅度小的表情也更短，免得像慢动作。 */
const SHAPE:Record<Level,{amp:number;time:number}>={light:{amp:0.88,time:0.88},mid:{amp:1,time:1},strong:{amp:1.25,time:1.1}};
// 屏幕上的小幅头动容易看漏，整体放大一点；朝向仍由注视模块管，这里只是相对动作。
const HEAD_GAIN=1.35;
const SWAP:Record<string,string>={Left:'Right',Right:'Left'};
const mirrorName=(name:string)=>name.replace(/(Left|Right)$/,side=>SWAP[side]);

/** 取一条变体演一次。幅度、快慢、各部位先后每次略有出入，左右随机，同一条也不会一模一样。 */
export function perform(group:GroupId,level:Level,variant:number,random:()=>number,gain=1):Act{
  const recipe=REPERTOIRE[group][variant%REPERTOIRE[group].length];
  const jitter=(spread:number)=>1+(random()*2-1)*spread;
  const amp=SHAPE[level].amp*gain*jitter(0.1),pace=SHAPE[level].time*jitter(0.08),flip=random()<0.5;
  const late=(spread:number)=>random()*2*spread;  // 只会晚不会早：开头必须从 0 起
  const offset={brow:late(0.04),eye:late(0.03),cheek:late(0.04),mouth:late(0.03),jaw:0,nose:0,head:late(0.05)};
  const part=(name:string)=>offset[(/^(brow|eye|cheek|mouth|jaw|nose)/.exec(name)?.[1]??'mouth') as keyof typeof offset];
  const wave=random()*6.28;
  const tracks:{name:ArkitName;at:(t:number)=>number;scale:number;late:number;lid:boolean}[]=[];
  for(const [key,keys] of Object.entries(recipe.face) as [Track,Keys][]){
    const at=curve(keys),lid=key.startsWith('eyeBlink');
    const names=key.endsWith('*')?[key.slice(0,-1)+'Left',key.slice(0,-1)+'Right']:[key];
    names.forEach((raw,side)=>{
      const name=(flip?mirrorName(raw):raw) as ArkitName;
      // 眼皮照原样闭合；别的按这次的幅度，成对的右侧略弱。
      tracks.push({name,at,late:lid?0:part(raw),lid,scale:lid?1:amp*(names.length>1&&side?0.91:1)});
    });
  }
  const zero=()=>0;
  const axes={pitch:recipe.pitch?curve(recipe.pitch):zero,yaw:recipe.yaw?curve(recipe.yaw):zero,roll:recipe.roll?curve(recipe.roll):zero};
  const side=flip?-1:1,shake=recipe.chuckle;
  return {duration:recipe.seconds*pace,hold:[recipe.hold[0]*pace,recipe.hold[1]*pace],
    openUntil:(recipe.open??0)*pace,ownsLids:!!recipe.lids,
    pose(clock){
      const t=clock/pace,weights:ActPose['weights']={};
      // 保持段不停死：带一点很慢的起伏。
      const alive=1+0.035*Math.sin(clock*4.1+wave);
      for(const track of tracks){
        const value=track.at(t-track.late)*track.scale*(track.lid?1:alive);
        if(value>0)weights[track.name]=Math.min(1,value);
      }
      const h=t-offset.head;
      const move=amp*HEAD_GAIN;
      const head={pitch:axes.pitch(h)*move,yaw:axes.yaw(h)*move*side,roll:axes.roll(h)*move*side};
      if(shake&&t>shake.from&&t<shake.to){
        const fade=Math.sin(Math.PI*Math.min(1,(t-shake.from)/0.3)/2)*(1-(t-shake.from)/(shake.to-shake.from));
        const ha=Math.sin((t-shake.from)*Math.PI*2*shake.hz);
        weights.jawOpen=Math.max(0,(weights.jawOpen??0)+shake.jaw*fade*amp*Math.max(0,ha));
        head.pitch+=shake.head*fade*amp*ha;
      }
      let request:readonly [number,number,number]|null=null;
      for(const item of recipe.look??[])if(t>=item[0])request=item;
      return {weights,head,look:request&&(request[1]||request[2])?{x:request[1]*side,y:request[2]}:null};
    }};
}

/** 倾听时的点头：点几下、多深、多快、要不要先抬一下，都按真人的分布随机抽。幅度是弧度。 */
export function nodAct(random:()=>number,options:{count?:number;depth?:number;lift?:boolean}={}):Act{
  const u=random(),count=options.count??(u<0.51?1:u<0.84?2:3);
  // 平均约 4°，多数在 2.5°～6° 之间。
  const spread=Math.exp((random()+random()+random()-1.5)*0.55);
  const depth=options.depth??Math.min(0.125,Math.max(0.035,0.068*spread*(count>2?0.8:1)));
  const lift=(options.lift??random()<0.24)?0.18:0,step=0.40+0.12*random();
  const brow=random()<0.45?0.16:0.05,soften=0.10+0.10*random(),duration=lift+count*step+0.24;
  return {duration,hold:[duration,duration],openUntil:0,ownsLids:false,pose(t){
    let pitch=0;
    if(lift&&t<lift+0.1)pitch-=0.28*depth*Math.sin(Math.PI*Math.min(1,t/(lift+0.1)));
    for(let i=0;i<count;i++){
      const x=(t-lift-i*step)/step;
      // 往下快一点、抬回来慢一点；一下比一下浅。
      if(x>0&&x<1.3){const p=Math.pow(Math.min(1,x/1.3),0.82);pitch+=depth*Math.pow(0.68,i)*Math.pow(Math.sin(Math.PI*p),1.5);}
    }
    const k=Math.sin(Math.PI*Math.min(1,Math.max(0,t/duration)));
    return {weights:{browInnerUp:brow*k,eyeSquintLeft:soften*k,eyeSquintRight:soften*k},head:{pitch,yaw:0,roll:0},look:null};
  }};
}
