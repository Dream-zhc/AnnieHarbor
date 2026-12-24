// GLB / VRM 角色（如大肥鱼 BlueMaid 6.2）的 ARKit 52 -> 形态键投影、全身动作清单与 21 表面锚点坐标。
// 纯数据与映射函数，不依赖 DOM/Three.js，便于单元测试与多视图复用。
import {ARKIT_INDEX,ARKIT_NAMES,type ArkitName} from './face-frames.ts';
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

/** BlueMaid 6.2 GLB 内置的 7 段全身骨骼动画（与工作台动作按钮一一对应）。 */
export const GLB_BODY_CLIPS:readonly GlbClipMeta[]=[
  {id:'glb_body_idle',clipName:'Idle',label:'待机呼吸',loop:true},
  {id:'glb_body_wave',clipName:'Wave',label:'挥手打招呼',loop:false},
  {id:'glb_body_tailswing',clipName:'TailSwing',label:'甩鲸鱼尾',loop:false},
  {id:'glb_body_talk',clipName:'Talk',label:'说话手势',loop:true},
  {id:'glb_body_portrait',clipName:'Portrait',label:'歪头立绘姿',loop:true},
  {id:'glb_body_walk',clipName:'Walk',label:'轻快走路',loop:true},
  {id:'glb_body_run',clipName:'Run',label:'欢快跑步',loop:true},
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
