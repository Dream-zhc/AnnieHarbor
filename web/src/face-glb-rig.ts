// GLB / VRM 角色（如大肥鱼 BlueMaid 6.2）的 ARKit 52 -> 形态键投影、全身动作清单与 21 表面锚点坐标。
// 纯数据与映射函数，不依赖 DOM/Three.js，便于单元测试与多视图复用。
import {ARKIT_INDEX,ARKIT_NAMES,type ArkitName,type LipCue} from './face-frames.ts';
import type {AnchorSite} from './actuator-protocol.ts';
import type {ModelMorphAction} from './face-mmd-rig.ts';

const unit=(v:number)=>v<=0?0:v>=1?1:v;

const ARKIT_LOOKUP=new Map(ARKIT_NAMES.map((name,index)=>[name.toLowerCase(),index]));
/** 形态名对应的 ARKit 通道（忽略大小写、下划线和 "blendShape1." 这类前缀），不是 ARKit 形态返回 undefined。 */
export function arkitMorphIndex(name:string):number|undefined{
  return ARKIT_LOOKUP.get(name.replace(/^.*[.:]/,'').replace(/[^a-z0-9]/gi,'').toLowerCase());
}
/** 带 ARKit 52 形态（Perfect Sync）的模型：A2F 的 52 个通道逐个直接驱动，不压成几个元音。 */
export function isArkitRig(names:Iterable<string>){
  const seen=new Set<number>();
  for(const name of names){
    const index=arkitMorphIndex(name);
    if(index!==undefined)seen.add(index);
  }
  return seen.size>=40;
}

/** 嘴部形态的参考幅度：形态最大位移占脸高（眉到下巴）的比例，取自咬字清楚的模型。 */
export const MOUTH_REFERENCE={jaw:0.19,round:0.085} as const;
/**
 * 嘴部形态偏弱的 ARKit 模型按参考幅度补增益：张嘴连同闭唇一起放大（b/p/m 照样闭得上），圆唇单独放大，
 * 都在 1–1.7 倍之间；幅度够的模型保持 1。
 */
export function arkitMouthGains(jawRatio:number,roundRatio:number):Float32Array{
  const gains=new Float32Array(ARKIT_NAMES.length).fill(1);
  const gain=(ratio:number,reference:number)=>ratio>0?Math.min(1.7,Math.max(1,reference/ratio)):1;
  const jaw=gain(jawRatio,MOUTH_REFERENCE.jaw),round=gain(roundRatio,MOUTH_REFERENCE.round);
  gains[ARKIT_INDEX.jawOpen]=gains[ARKIT_INDEX.mouthClose]=jaw;
  gains[ARKIT_INDEX.mouthFunnel]=gains[ARKIT_INDEX.mouthPucker]=round;
  return gains;
}

const EYES=(['Left','Right'] as const).map(side=>({
  up:ARKIT_INDEX[`eyeLookUp${side}`],down:ARKIT_INDEX[`eyeLookDown${side}`],
  blink:ARKIT_INDEX[`eyeBlink${side}`],wide:ARKIT_INDEX[`eyeWide${side}`],squint:ARKIT_INDEX[`eyeSquint${side}`],
}));

/** Lily 试绑模型的眼睑和唇部校准。只写渲染缓冲，保留原始帧供舵机与监控回放。 */
export function projectLilyFace(weights:ArrayLike<number>,speaking:boolean,out:Float32Array){
  const i=ARKIT_INDEX;
  for(let k=0;k<out.length;k++)out[k]=weights[k]??0;
  // 上下视线先抵消，避免两个反向形态同时压扁眼球。垂眸只补足缺少的眼睑位移。
  for(const eye of EYES){
    const y=out[eye.up]-out[eye.down];
    const down=unit(-y),up=unit(y);
    out[eye.up]=up/(1+1.8*up);
    out[eye.down]=down/(1+0.45*down);
    const lid=Math.max(out[eye.blink],0.61*down);
    out[eye.blink]=lid;
    out[eye.wide]=out[eye.wide]/(1+0.55*out[eye.wide])*(1-lid);
    out[eye.squint]*=1-lid;
  }
  const jaw=unit(out[i.jawOpen]),close=unit(out[i.mouthClose]);
  // 小开度保留清晰度，张大嘴时逐渐减小增益。闭唇与下颌始终同倍率。
  const gain=1.36-0.24*jaw;
  out[i.jawOpen]=jaw*gain;
  out[i.mouthClose]=close*gain;
  const p=unit(out[i.mouthPucker]),f=unit(out[i.mouthFunnel]),total=p+f;
  if(!total)return out;
  // 两个形态都会向内拉嘴角。保留配比，限制总行程，避免内外唇交叉。
  const round=(speaking?1-(1-unit(total))**2.35:unit(total))*(1-0.20*unit((jaw-0.55)/0.45));
  out[i.mouthPucker]=round*p/total;
  out[i.mouthFunnel]=round*f/total;
  if(!speaking)return out;
  // “乌”常有圆唇而没有下颌信号。只在未闭唇且开度不足时留出气孔，手动嘟嘴不参与。
  const press=Math.max(out[i.mouthPressLeft],out[i.mouthPressRight],out[i.mouthRollLower],out[i.mouthRollUpper]);
  const sealed=close>0&&close>=jaw;
  const free=sealed?0:1-unit(close/0.04+Math.max(0,press-0.12)/0.18);
  const gap=(0.46+0.10*f/total)*round**1.2;
  const assist=free*Math.max(0,gap-out[i.jawOpen]);
  // 下牙随下颌多退一点，下唇补偿同等开度，避免小圆口露出下门牙。
  out[i.jawOpen]+=assist*1.35;
  out[i.mouthClose]+=assist*0.35;
  const spread=1-0.85*round;
  out[i.mouthStretchLeft]*=spread;
  out[i.mouthStretchRight]*=spread;
  out[i.mouthSmileLeft]*=spread;
  out[i.mouthSmileRight]*=spread;
  return out;
}

function ramp(x:number){
  const t=unit(x);
  return t*t*(3-2*t);
}

/** Humanoit Sora 05 的 51 个形态缺少 mouthClose。只在视图内消解闭唇与张嘴的冲突。 */
export function projectSoraFace(weights:ArrayLike<number>,speaking:boolean,out:Float32Array,cue?:LipCue){
  const i=ARKIT_INDEX;
  for(let k=0;k<out.length;k++)out[k]=unit(weights[k]??0);
  for(const eye of EYES){
    const y=out[eye.up]-out[eye.down];
    const open=1-out[eye.blink];
    // 导出时虹膜略向上。保留向上和向下的行程，闭眼时避免眼球穿过眼皮。
    const gaze=y-0.32*(1-Math.abs(y));
    out[eye.up]=unit(gaze)*open;
    out[eye.down]=unit(-gaze)*open;
    out[eye.wide]*=open;
    out[eye.squint]*=open;
  }
  const jaw=out[i.jawOpen],close=out[i.mouthClose];
  const p=out[i.mouthPucker],f=out[i.mouthFunnel];
  let gap=unit(jaw-close);
  let seal=close>0?unit(close/Math.max(0.001,jaw)):0;
  let rounding=speaking?1-(1-unit(p+f))**2.35:unit(p+f);
  // 短时双唇音收住唇缝。元音已经发声、闭唇信号消退时，松开 A2F 残留的压唇。
  const voiced=speaking&&cue&&Number.isFinite(cue.jaw)&&Number.isFinite(cue.round)&&Number.isFinite(cue.close);
  if(voiced){
    const shut=ramp((cue.close-0.36)/0.42)*ramp((0.40-cue.jaw)/0.27);
    const voice=ramp((cue.jaw-0.10)/0.24)*ramp((0.59-cue.close)/0.32);
    const rounded=ramp((cue.round-0.20)/0.47);
    const release=voice*Math.max(rounded,0.72*ramp((cue.jaw-0.08)/0.24));
    seal=Math.max(shut,seal*(1-release));
    rounding=Math.max(rounding,0.86*rounded*ramp((0.74-cue.close)/0.36));
    // 下颌大开时跟随音节强弱，避免放大后的 A2F 连续数帧卡在上限。
    gap=Math.max(Math.min(gap,0.08+0.91*unit(cue.jaw)),release*0.55*unit(cue.jaw))*(1-shut);
    for(const k of [i.mouthPressLeft,i.mouthPressRight,i.mouthRollUpper,i.mouthRollLower]){
      out[k]*=1-release;
    }
  }
  out[i.jawOpen]=gap*(1-0.34*gap);
  const round=rounding*(1-seal);
  // 原生 funnel 本身就会张嘴露齿；向前收拢交给 pucker，避免再叠一层大开口。
  out[i.mouthFunnel]=Math.min(round*0.32,f*0.52);
  out[i.mouthPucker]=round-out[i.mouthFunnel];
  if(speaking){
    const press=Math.max(out[i.mouthPressLeft],out[i.mouthPressRight],out[i.mouthRollLower],out[i.mouthRollUpper]);
    const assist=unit(1-Math.max(0,press-0.12)*6-close*15);
    out[i.jawOpen]=Math.max(out[i.jawOpen],0.25*round*assist);
    out[i.mouthShrugLower]*=1-0.65*round;
    const spread=(1-0.82*round)*(1-0.8*seal)*(1-0.45*gap);
    out[i.mouthStretchLeft]*=spread;
    out[i.mouthStretchRight]*=spread;
    // 合唇时保留嘴角的上扬，微笑不会跟着每个声母消失。圆唇仍优先收拢。
    const smile=voiced?(1-0.82*round)*(1-0.30*seal)*(1-0.45*gap):spread;
    out[i.mouthSmileLeft]*=smile;
    out[i.mouthSmileRight]*=smile;
  }
  const lift=speaking?0.16*gap*(1-round):0;
  out[i.mouthUpperUpLeft]=Math.max(lift,out[i.mouthUpperUpLeft]);
  out[i.mouthUpperUpRight]=Math.max(lift,out[i.mouthUpperUpRight]);
  out[i.mouthLowerDownLeft]*=1-seal;
  out[i.mouthLowerDownRight]*=1-seal;
  out[i.mouthUpperUpLeft]*=1-seal;
  out[i.mouthUpperUpRight]*=1-seal;
  return out;
}

export type GlbFaceMorphWeights={
  aa:number;ih:number;ou:number;ee:number;oh:number;
  happy:number;smile:number;
  blinkLeft:number;blinkRight:number;
  lookLeft:number;lookRight:number;lookUp:number;lookDown:number;
};

/** 哪些节点的形态键轨道应从身体骨骼动画里剥离，改由实时表情与口型管线独占。 */
export const GLB_FACE_MORPH_NODES:ReadonlySet<string>=new Set([
  'Face_Paint','Eyes','Eyes_Paint','Lips_Paint',
]);

export type GlbClipMeta={
  id:string;
  clipName:string;
  label:string;
  loop:boolean;
};

/** GLB 内置全身骨骼动画清单（兼容 BlueMaid 6.2 7 段与 Avatar Studio 13 段，按已加载模型自动筛选）。 */
export const GLB_BODY_CLIPS:readonly GlbClipMeta[]=[
  {id:'glb_body_idle',clipName:'Idle',label:'待机呼吸',loop:true},
  {id:'glb_body_wave',clipName:'Wave',label:'挥手打招呼',loop:false},
  {id:'glb_body_tailswing',clipName:'TailSwing',label:'甩鲸鱼尾',loop:false},
  {id:'glb_body_talk',clipName:'Talk',label:'说话手势',loop:true},
  {id:'glb_body_portrait',clipName:'Portrait',label:'歪头立绘姿',loop:true},
  {id:'glb_body_walk',clipName:'Walk',label:'轻快走路',loop:true},
  {id:'glb_body_run',clipName:'Run',label:'欢快跑步',loop:true},
  {id:'glb_body_confident',clipName:'Confident',label:'自信站姿',loop:true},
  {id:'glb_body_cheer',clipName:'Cheer',label:'欢呼雀跃',loop:false},
  {id:'glb_body_clap',clipName:'Clap',label:'鼓掌喝彩',loop:false},
  {id:'glb_body_laugh',clipName:'Laugh',label:'开怀大笑',loop:false},
  {id:'glb_body_think',clipName:'Think',label:'托腮思考',loop:true},
  {id:'glb_body_shrug',clipName:'Shrug',label:'耸肩摊手',loop:false},
  {id:'glb_body_argue',clipName:'Argue',label:'热烈讨论',loop:true},
  {id:'glb_body_drink',clipName:'Drink',label:'轻抿喝水',loop:false},
  {id:'glb_body_phone',clipName:'Phone',label:'接听电话',loop:true},
];

export const GLB_MORPH_ACTIONS:readonly ModelMorphAction[]=[
  {id:'glb_morph_happy',label:'开心笑眼',group:'eyes',morphs:['happy']},
  {id:'glb_morph_smile',label:'甜美微笑',group:'mouth',morphs:['smile']},
  {id:'glb_morph_foldpalm',label:'手掌收握',group:'fx',morphs:['foldPalm'],toggle:true},
];

/** 按已加载 GLB 实际拥有的动画名和形态键，构造工作台可点动作列表。 */
export function buildGlbModelActions(
  clipNames:readonly string[],
  morphNames:ReadonlySet<string>,
):ModelMorphAction[]{
  const clips=new Set(clipNames);
  const actions:ModelMorphAction[]=[];
  for(const item of GLB_BODY_CLIPS){
    if(!clips.has(item.clipName))continue;
    actions.push({
      id:item.id,
      label:item.label,
      group:'body',
      morphs:[],
      toggle:item.loop,
    });
  }
  for(const item of GLB_MORPH_ACTIONS){
    if(item.morphs.every(name=>morphNames.has(name)))actions.push(item);
  }
  return actions;
}

const HAPPY_MOODS=new Set(['excited','喜','乐','playful','mischievously']);
const HAPPY_SOUNDS=new Set(['laughing','giggles']);

/**
 * 将 52 维 ARKit 表情权重（叠加云端语义情绪）投影为标准 VRM/BlueMaid 形态键权重。
 * 保留五元音嘴型、独立左右眨眼、四向视线、微笑嘴角与开心笑眼；闭眼时自动压低视线防穿模。
 */
export function projectGlbFaceMorphs(
  weights:ArrayLike<number>,
  mood:string|null=null,
  sounds:readonly string[]=[],
):GlbFaceMorphWeights{
  const w=(name:ArkitName)=>unit(weights[ARKIT_INDEX[name]]??0);
  const gap=unit(w('jawOpen')-w('mouthClose'));
  const lower=(w('mouthLowerDownLeft')+w('mouthLowerDownRight'))*0.5;
  const open=unit(gap*1.12+lower*0.26);
  const round=unit(w('mouthFunnel')+w('mouthPucker'));
  const spread=unit((w('mouthStretchLeft')+w('mouthStretchRight'))*0.85);

  let aa=unit(open*(1-round*0.85)*(1-spread*(1-gap)*0.75)*0.96);
  let ih=unit(spread*0.65*(0.35+open*0.65)*(1-round));
  let ee=unit(open*spread*0.82*(1-round));
  let ou=unit(round*(0.52+0.48*open)*(1-gap*0.35));
  let oh=unit(open*round*0.92+gap*0.42*w('mouthFunnel'));
  const vowelSum=aa+ih+ou+ee+oh;
  if(vowelSum>1.15){
    const s=1.15/vowelSum;
    aa*=s;ih*=s;ou*=s;ee*=s;oh*=s;
  }

  const smileAmt=unit((w('mouthSmileLeft')+w('mouthSmileRight'))*0.5+(w('mouthDimpleLeft')+w('mouthDimpleRight'))*0.18);
  const cheekJoy=unit((w('cheekSquintLeft')+w('cheekSquintRight'))*0.5);
  const semanticHappy=(mood&&HAPPY_MOODS.has(mood))||sounds.some(tag=>HAPPY_SOUNDS.has(tag));
  const happyBase=smileAmt>0.32&&cheekJoy>0.30
    ?unit((smileAmt+cheekJoy-0.55)*1.35)
    :semanticHappy?0.55:0;
  // 说话大张嘴时让开心笑眼让出一部分，防止压扁元音口型
  const happy=unit(happyBase*(1-open*0.58));
  const smile=unit(smileAmt*(1-open*0.62)*(1-happy*0.72));

  const blinkLeft=unit(w('eyeBlinkLeft')/0.9);
  const blinkRight=unit(w('eyeBlinkRight')/0.9);
  const eyeVisible=1-Math.max(blinkLeft,blinkRight);
  const gazeX=((w('eyeLookOutLeft')-w('eyeLookInLeft'))+(w('eyeLookInRight')-w('eyeLookOutRight')))*0.5;
  const gazeY=((w('eyeLookUpLeft')-w('eyeLookDownLeft'))+(w('eyeLookUpRight')-w('eyeLookDownRight')))*0.5;

  return {
    aa,ih,ou,ee,oh,
    happy,smile,
    blinkLeft,blinkRight,
    lookLeft:unit(gazeX*1.35)*eyeVisible,
    lookRight:unit(-gazeX*1.35)*eyeVisible,
    lookUp:unit(gazeY*1.4)*eyeVisible,
    lookDown:unit(-gazeY*1.4)*eyeVisible,
  };
}

/**
 * BlueMaid 6.2 在 head/neck 骨骼局部坐标系下的全部 27 个解剖表面发力锚点（米，对齐 ANCHOR_SITES）。
 * 依据实测网格包围盒（head Y=1.390，neck Y=1.310，Eyes_Paint Y=1.448 Z=0.094，Lips_Paint Y=1.396 Z=0.102）。
 */
export const BLUEMAID_ANCHORS_LOCAL:Partial<Record<AnchorSite,{bone:'head'|'neck';pos:readonly [number,number,number]}>>={
  neck_yaw:{bone:'neck',pos:[0,0.020,0.044]},
  neck_pitch:{bone:'neck',pos:[-0.036,0.034,0.016]},
  neck_roll:{bone:'neck',pos:[0.036,0.034,0.016]},
  eye_l:{bone:'head',pos:[0.040,0.059,0.097]},
  eye_r:{bone:'head',pos:[-0.040,0.059,0.097]},
  eyelid_lu:{bone:'head',pos:[0.039,0.072,0.095]},
  eyelid_ld:{bone:'head',pos:[0.039,0.046,0.096]},
  eyelid_ru:{bone:'head',pos:[-0.039,0.072,0.095]},
  eyelid_rd:{bone:'head',pos:[-0.039,0.046,0.096]},
  brow_inner_l:{bone:'head',pos:[0.018,0.092,0.098]},
  brow_inner_r:{bone:'head',pos:[-0.018,0.092,0.098]},
  brow_outer_l:{bone:'head',pos:[0.056,0.094,0.084]},
  brow_outer_r:{bone:'head',pos:[-0.056,0.094,0.084]},
  cheek_l:{bone:'head',pos:[0.058,0.024,0.086]},
  cheek_r:{bone:'head',pos:[-0.058,0.024,0.086]},
  lip_ul:{bone:'head',pos:[0.011,0.011,0.102]},
  lip_um:{bone:'head',pos:[0,0.012,0.103]},
  lip_ur:{bone:'head',pos:[-0.011,0.011,0.102]},
  mouth_corner_l:{bone:'head',pos:[0.022,0.006,0.099]},
  mouth_corner_r:{bone:'head',pos:[-0.022,0.006,0.099]},
  lip_ll:{bone:'head',pos:[0.011,0.001,0.101]},
  lip_lm:{bone:'head',pos:[0,0.000,0.102]},
  lip_lr:{bone:'head',pos:[-0.011,0.001,0.101]},
  lip_pucker:{bone:'head',pos:[0,0.006,0.104]},
  tongue:{bone:'head',pos:[0,0.004,0.094]},
  jaw_open:{bone:'head',pos:[0,-0.026,0.084]},
  jaw_shift:{bone:'head',pos:[-0.028,-0.014,0.078]},
};
