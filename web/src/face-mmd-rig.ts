// 两个 PMX 版本的形态顺序不同。沿用播放游标插值后的 ARKit 权重，逐帧按日文名映射，
// 并支持直接驱动模型自带的专属眉眼/嘴颊/特效形态。
import {ARKIT_COUNT,ARKIT_INDEX,type ArkitName} from './face-frames.ts';
import {envelope} from './face-rig.ts';

export type ModelActionGroup='eyes'|'mouth'|'fx';
export type ModelMorphAction={
  id:string;
  label:string;
  group:ModelActionGroup;
  morphs:readonly string[];
  toggle?:boolean;
  hideOnBlink?:boolean;
};

/** Executable PMX-native expression & effect morphs (filtered at runtime to those present in the loaded PMX). */
export const MMD_MODEL_ACTIONS:readonly ModelMorphAction[]=[
  // 眉眼形态
  {id:'mmd_smile_eye',label:'笑眯眼',group:'eyes',morphs:['笑い目']},
  {id:'mmd_smile_eye_closed',label:'闭眼笑',group:'eyes',morphs:['笑い']},
  {id:'mmd_smile_eye_plus',label:'亮晶晶笑眼',group:'eyes',morphs:['笑い目+左','笑い目+右']},
  {id:'mmd_sharp_eye',label:'神气眼',group:'eyes',morphs:['キリッ']},
  {id:'mmd_gentle_eye',label:'温柔垂眼',group:'eyes',morphs:['たれ目']},
  {id:'mmd_stare_eye',label:'半眯盯',group:'eyes',morphs:['じと目']},
  {id:'mmd_wide_eye',label:'瞪大眼',group:'eyes',morphs:['びっくり']},
  {id:'mmd_sad_eye',label:'委屈眼',group:'eyes',morphs:['悲しい目']},
  {id:'mmd_small_pupil',label:'震惊缩瞳',group:'eyes',morphs:['瞳小'],hideOnBlink:true},
  {id:'mmd_shock_eye',label:'惊恐眼',group:'eyes',morphs:['恐ろしい子！'],hideOnBlink:true},
  {id:'mmd_dark_eye',label:'暗瞳黑化',group:'eyes',morphs:['ハイライト消し'],toggle:true,hideOnBlink:true},
  {id:'mmd_star_eye',label:'星星眼',group:'eyes',morphs:['星目'],toggle:true,hideOnBlink:true},
  {id:'mmd_star_eye2',label:'双星眼',group:'eyes',morphs:['星目2'],toggle:true,hideOnBlink:true},
  {id:'mmd_heart_eye',label:'爱心眼',group:'eyes',morphs:['はぁと'],toggle:true,hideOnBlink:true},
  {id:'mmd_heart_eye2',label:'双爱心眼',group:'eyes',morphs:['はぁと2'],toggle:true,hideOnBlink:true},
  {id:'mmd_brow_serious',label:'认真眉',group:'eyes',morphs:['真面目']},
  {id:'mmd_brow_troubled',label:'委屈眉',group:'eyes',morphs:['困る']},
  {id:'mmd_brow_happy',label:'弯眉笑',group:'eyes',morphs:['にこり']},
  {id:'mmd_brow_happy2',label:'柔弯眉',group:'eyes',morphs:['にこり２']},
  {id:'mmd_brow_angry',label:'怒眉',group:'eyes',morphs:['怒り']},
  {id:'mmd_brow_up',label:'高挑眉',group:'eyes',morphs:['上']},
  {id:'mmd_brow_down',label:'低沉眉',group:'eyes',morphs:['下']},
  {id:'mmd_brow_flat',label:'平眉',group:'eyes',morphs:['平行']},
  {id:'mmd_brow_in',label:'八字眉',group:'eyes',morphs:['入']},
  // 嘴颊形态
  {id:'mmd_cat_mouth',label:'猫嘴',group:'mouth',morphs:['ワ']},
  {id:'mmd_hmm_mouth',label:'抿嘴嗯',group:'mouth',morphs:['ん']},
  {id:'mmd_hmm_mouth2',label:'嘟抿嘴',group:'mouth',morphs:['ん２']},
  {id:'mmd_pout_mouth',label:'撇嘴',group:'mouth',morphs:['∧']},
  {id:'mmd_square_mouth',label:'方嘴呆住',group:'mouth',morphs:['□']},
  {id:'mmd_why_mouth',label:'嘟囔嘴',group:'mouth',morphs:['なんで']},
  {id:'mmd_puff_cheek',label:'鼓腮',group:'mouth',morphs:['頬を膨']},
  {id:'mmd_big_smile',label:'大扬嘴角',group:'mouth',morphs:['口角上げ2左','口角上げ2右']},
  {id:'mmd_wide_grin',label:'大咧嘴',group:'mouth',morphs:['口横広げ2左','口横広げ2右']},
  {id:'mmd_big_open',label:'大张嘴',group:'mouth',morphs:['ああ']},
  // 氛围 / 贴花特效（点击常驻切换，再点平滑取消）
  {id:'mmd_blush',label:'脸红',group:'fx',morphs:['照れ'],toggle:true},
  {id:'mmd_blush2',label:'深脸红',group:'fx',morphs:['照れ2'],toggle:true},
  {id:'mmd_face_red',label:'全脸泛红',group:'fx',morphs:['FaceRed'],toggle:true},
  {id:'mmd_tears',label:'含泪',group:'fx',morphs:['涙'],toggle:true},
  {id:'mmd_sweat',label:'流汗',group:'fx',morphs:['汗'],toggle:true},
  {id:'mmd_anger_mark',label:'青筋',group:'fx',morphs:['#'],toggle:true},
  {id:'mmd_anger_mark2',label:'大青筋',group:'fx',morphs:['#2'],toggle:true},
  {id:'mmd_question',label:'问号 ？',group:'fx',morphs:['？'],toggle:true},
  {id:'mmd_exclaim',label:'感叹 ！',group:'fx',morphs:['！'],toggle:true},
  {id:'mmd_zzz',label:'犯困 ZZZ',group:'fx',morphs:['ZZZ'],toggle:true},
  {id:'mmd_ellipsis',label:'无语 ……',group:'fx',morphs:['……'],toggle:true},
  {id:'mmd_shock_mark',label:'惊吓',group:'fx',morphs:['惊'],toggle:true},
  {id:'mmd_hachu',label:'晕眩贴花',group:'fx',morphs:['はちゅ'],toggle:true},
];

const unit=(v:number)=>Math.max(0,Math.min(1,v));

function project(weights:ArrayLike<number>):Record<string,number>{
  const w=(name:ArkitName)=>unit(weights[ARKIT_INDEX[name]]??0);

  // 每个元音已同时带动口线、舌头与牙齿。把同一个开度分给各元音，不能把它们分别加满。
  // 闭唇优先，圆唇和咧嘴只改变元音比例。あ２ 比 あ 宽且深，大开口时逐渐替换。
  const gap=unit(w('jawOpen')-w('mouthClose'));
  const open=gap*(1.8-0.85*gap);
  const round=unit(1.5*w('mouthPucker')+1.2*w('mouthFunnel'));
  const spread=unit(w('mouthStretchLeft')+w('mouthStretchRight'));
  const flat=spread*(1-gap);
  const a=open*(1-round)*(1-flat),ie=open*(1-round)*flat,uo=open*round;
  const wide=unit(0.18+gap+0.2*spread);
  const e=unit(gap*2),o=unit(gap*1.5+0.35*w('mouthFunnel'));

  // 口角上げ2 会额外抬动下眼睑，改用只动嘴角的形态。保留坏笑等左右不对称动作。
  const cornerL=w('mouthSmileLeft')+0.15*w('mouthDimpleLeft')-w('mouthFrownLeft');
  const cornerR=w('mouthSmileRight')+0.15*w('mouthDimpleRight')-w('mouthFrownRight');
  const corners=(1-0.65*round)*(1-0.5*open);
  const lateral=w('mouthLeft')-w('mouthRight');
  const inner=w('browInnerUp'),outerL=w('browOuterUpLeft'),outerR=w('browOuterUpRight');
  const sadL=unit(-cornerL)*inner,sadR=unit(-cornerR)*inner;
  const smileL=unit(0.7*w('cheekSquintLeft')+0.4*unit(cornerL));
  const smileR=unit(0.7*w('cheekSquintRight')+0.4*unit(cornerR));

  // まばたき 的顶点偏移恰等于两侧 ウィンク２ 之和。公共部分只算一次，闭眼时让
  // 其他眼形和视线让位，避免睫毛、虹膜穿出眼皮。模型瞳孔向外、向下的位移更大。
  const blinkL=unit(w('eyeBlinkLeft')/0.9),blinkR=unit(w('eyeBlinkRight')/0.9);
  const blink=Math.min(blinkL,blinkR),visibleL=1-blinkL,visibleR=1-blinkR;
  const xL=w('eyeLookOutLeft')-w('eyeLookInLeft'),xR=w('eyeLookOutRight')-w('eyeLookInRight');
  const yL=w('eyeLookUpLeft')-w('eyeLookDownLeft'),yR=w('eyeLookUpRight')-w('eyeLookDownRight');
  const lidL=w('eyeWideLeft')-w('eyeSquintLeft'),lidR=w('eyeWideRight')-w('eyeSquintRight');

  return {
    あ:a*(1-wide),あ２:a*wide,い:ie*(1-e),え:ie*e,う:uo*(1-o),お:uo*o,
    口横狭げ:0.64*round*(1-open),口角前:0.3*w('mouthPucker')*(1-open),
    口横広げ左:0.65*w('mouthStretchLeft')*corners,口横広げ右:0.65*w('mouthStretchRight')*corners,
    口角上げ左:unit(cornerL)*corners,口角上げ右:unit(cornerR)*corners,
    口角下げ左:unit(-cornerL)*corners,口角下げ右:unit(-cornerR)*corners,
    口左:0.45*unit(lateral),口右:0.45*unit(-lateral),頬を膨:0.55*w('cheekPuff'),
    鼻上:0.18*(w('noseSneerLeft')+w('noseSneerRight')),
    怒り左:0.8*w('browDownLeft'),怒り右:0.8*w('browDownRight'),
    上左:Math.min(inner,outerL),上右:Math.min(inner,outerR),
    真面目左:unit(outerL-inner),真面目右:unit(outerR-inner),
    にこり２左:0.6*unit(inner-outerL)*(1-sadL),にこり２右:0.6*unit(inner-outerR)*(1-sadR),
    困る左:sadL,困る右:sadR,
    まばたき:blink,ウィンク２:blinkL-blink,ウィンク２右:blinkR-blink,
    びっくり左:unit(lidL)*visibleL,びっくり右:unit(lidR)*visibleR,
    じと目左:unit(-lidL)*(1-smileL)*visibleL,じと目右:unit(-lidR)*(1-smileR)*visibleR,
    悲しい目左:sadL*visibleL,悲しい目右:sadR*visibleR,
    // ウィンク 是笑着闭眼，取部分幅度使下眼睑跟着脸颊抬起。
    ウィンク:0.42*smileL*visibleL,ウィンク右:0.42*smileR*visibleR,
    Out_L:0.58*unit(xL)*visibleL,In_L:0.72*unit(-xL)*visibleL,
    Out_R:0.58*unit(xR)*visibleR,In_R:0.72*unit(-xR)*visibleR,
    Up_L:0.9*unit(yL)*visibleL,Down_L:0.6*unit(-yL)*visibleL,
    Up_R:0.9*unit(yR)*visibleR,Down_R:0.6*unit(-yR)*visibleR,
  };
}

export const MMD_MORPHS:ReadonlySet<string>=new Set(Object.keys(project(new Float32Array(ARKIT_COUNT))));
export const MMD_PACK_MORPHS:ReadonlySet<string>=new Set([
  ...MMD_MORPHS,
  ...MMD_MODEL_ACTIONS.flatMap(action=>action.morphs),
]);

export function availableModelActions(shapeNames:readonly string[]):ModelMorphAction[]{
  const present=new Set(shapeNames);
  return MMD_MODEL_ACTIONS.filter(action=>action.morphs.every(name=>present.has(name)));
}

export function writeMmdMorphs(names:readonly string[],weights:ArrayLike<number>,out:Float32Array){
  const frame=project(weights);
  for(let i=0;i<names.length;i++)out[i]=Object.hasOwn(frame,names[i])?frame[names[i]]:0;
}

const ACTION_BY_ID=new Map(MMD_MODEL_ACTIONS.map(action=>[action.id,action]));
const TIMED_ATTACK=0.16,TIMED_HOLD=1.9,TIMED_RELEASE=0.44;
const TIMED_DURATION=TIMED_ATTACK+TIMED_HOLD+TIMED_RELEASE;

/** Drives model-native PMX morph buttons: timed one-shots + smooth on/off toggles. */
export class ModelMorphController{
  private timed=new Map<string,number>();
  private toggled=new Set<string>();
  private toggleLevel=new Map<string,number>();
  private last=0;

  trigger(id:string,now:number):boolean{
    const action=ACTION_BY_ID.get(id);
    if(!action)return false;
    if(action.toggle){
      if(this.toggled.has(id))this.toggled.delete(id);
      else this.toggled.add(id);
      if(!this.toggleLevel.has(id))this.toggleLevel.set(id,0);
    }else{
      this.timed.set(id,now);
    }
    return true;
  }

  clear(){
    this.timed.clear();
    this.toggled.clear();
  }

  activeIds(now:number):string[]{
    const ids:string[]=[];
    for(const id of this.toggled)ids.push(id);
    for(const [id,start] of this.timed){
      if(now-start<=TIMED_DURATION)ids.push(id);
    }
    return ids;
  }

  apply(names:readonly string[],weights:ArrayLike<number>,out:Float32Array,now:number){
    const dt=this.last>0?Math.min(0.1,Math.max(0,now-this.last)):0.016;
    this.last=now;
    const blink=Math.max(
      unit((weights[ARKIT_INDEX.eyeBlinkLeft]??0)/0.9),
      unit((weights[ARKIT_INDEX.eyeBlinkRight]??0)/0.9),
    );
    const eyeVisible=1-blink;
    const overlay=new Map<string,number>();
    const add=(action:ModelMorphAction,level:number)=>{
      const scaled=action.hideOnBlink?level*eyeVisible:level;
      if(scaled<=1e-4)return;
      for(const morph of action.morphs){
        overlay.set(morph,Math.max(overlay.get(morph)??0,scaled));
      }
    };
    for(const [id,start] of [...this.timed.entries()]){
      const elapsed=now-start;
      if(elapsed>TIMED_DURATION){this.timed.delete(id);continue;}
      const action=ACTION_BY_ID.get(id);
      if(action)add(action,envelope(elapsed,TIMED_ATTACK,TIMED_HOLD,TIMED_RELEASE));
    }
    const alpha=1-Math.exp(-dt/0.12);
    for(const [id,level] of [...this.toggleLevel.entries()]){
      const target=this.toggled.has(id)?1:0;
      const next=Math.abs(target-level)<1e-3?target:level+(target-level)*alpha;
      if(next===0&&target===0){this.toggleLevel.delete(id);continue;}
      this.toggleLevel.set(id,next);
      const action=ACTION_BY_ID.get(id);
      if(action)add(action,next);
    }
    if(!overlay.size)return;
    for(let i=0;i<names.length;i++){
      const extra=overlay.get(names[i]);
      if(extra!==undefined)out[i]=Math.min(1,Math.max(out[i],extra));
    }
  }
}
