// 两个 PMX 版本的形态顺序不同。沿用播放游标插值后的 ARKit 权重，逐帧按日文名映射，
// 并支持直接驱动模型自带的专属眉眼/嘴颊/特效形态。
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES,type ArkitName} from './face-frames.ts';
import {envelope} from './face-curves.ts';

export type ModelActionGroup='eyes'|'mouth'|'fx'|'body';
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
    // b/p/m 闭唇时用「ん」把嘴唇抿实，张嘴后立即让开。
    ん:unit(0.75*(w('mouthPressLeft')+w('mouthPressRight')))*(1-unit(gap*10)),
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

// 只有不分左右的合并形态时，用左右两份的平均值驱动它（有左右分开的形态就不动它，免得叠加）。
const SPLIT_FALLBACK:Record<string,readonly [string,string]>={
  怒り:['怒り左','怒り右'],上:['上左','上右'],真面目:['真面目左','真面目右'],困る:['困る左','困る右'],
  口角上げ:['口角上げ左','口角上げ右'],口角下げ:['口角下げ左','口角下げ右'],口横広げ:['口横広げ左','口横広げ右'],
  びっくり:['びっくり左','びっくり右'],じと目:['じと目左','じと目右'],悲しい目:['悲しい目左','悲しい目右'],
  にこり:['にこり２左','にこり２右'],
};
export const MMD_MORPHS:ReadonlySet<string>=new Set(Object.keys(project(new Float32Array(ARKIT_COUNT))));
export const MMD_PACK_MORPHS:ReadonlySet<string>=new Set([
  ...MMD_MORPHS,
  ...ARKIT_NAMES,
  ...MMD_MODEL_ACTIONS.flatMap(action=>action.morphs),
  ...Object.keys(SPLIT_FALLBACK),
]);
const norm=(name:string)=>name.normalize('NFKC');
const CANONICAL=new Map([...MMD_PACK_MORPHS].map(name=>[norm(name),name]));
const ARKIT_BY_NAME=new Map(ARKIT_NAMES.map((name,index)=>[name.toLowerCase(),index]));
const arkitChannel=(name:string)=>ARKIT_BY_NAME.get(name.replace(/[^a-z0-9]/gi,'').toLowerCase());
// 带 ARKit 形态的 PMX（面捕改模）由 A2F 的通道直接驱动；日文形态里同一部位的整组让给 ARKit，
// 免得同一处被驱动两次。模型缺的部位（如只有「まばたき」没有 eyeBlink）仍走日文映射。
const COVERED_BY:readonly (readonly [RegExp,readonly ArkitName[]])[]=[
  [/^(?:あ|あ２|い|う|え|お|ん|ワ|口.*|頬を膨|鼻上)$/,['jawOpen']],
  [/^(?:まばたき|ウィンク２|ウィンク２右)$/,['eyeBlinkLeft','eyeBlinkRight']],
  [/^(?:びっくり.*|じと目.*|悲しい目.*|ウィンク|ウィンク右)$/,['eyeWideLeft','eyeSquintLeft']],
  [/^(?:Out|In|Up|Down)_[LR]$/,['eyeLookOutLeft','eyeLookUpLeft']],
  [/^(?:怒り.*|上.*|真面目.*|にこり.*|困る.*)$/,['browDownLeft','browOuterUpLeft']],
];
type MorphPlan={keys:(string|null)[];pairs:(readonly [string,string]|null)[];arkit:(number|null)[];covered:boolean[]};
const plans=new WeakMap<readonly string[],MorphPlan>();
/** Model morph i is driven by `keys[i]` (same name up to NFKC) or by the average of `pairs[i]`. */
function planFor(names:readonly string[]):MorphPlan{
  let plan=plans.get(names);
  if(!plan){
    const present=new Set(names.map(norm));
    const channels=names.map(arkitChannel);
    const arkitRig=new Set(channels.filter(channel=>channel!==undefined)).size>=40;
    const has=new Set(arkitRig?channels.filter(channel=>channel!==undefined):[]);
    plan={keys:names.map(name=>CANONICAL.get(norm(name))??null),pairs:names.map(name=>{
      const key=norm(name),pair=Object.hasOwn(SPLIT_FALLBACK,key)?SPLIT_FALLBACK[key]:null;
      return pair&&!pair.some(part=>present.has(norm(part)))?pair:null;
    }),arkit:channels.map(channel=>arkitRig&&channel!==undefined?channel:null),
    covered:names.map(name=>COVERED_BY.some(([pattern,needs])=>
      pattern.test(norm(name))&&needs.every(need=>has.has(ARKIT_INDEX[need]))))};
    plans.set(names,plan);
  }
  return plan;
}

export function availableModelActions(shapeNames:readonly string[]):ModelMorphAction[]{
  const present=new Set(shapeNames.map(norm));
  return MMD_MODEL_ACTIONS.filter(action=>action.morphs.every(name=>present.has(norm(name))));
}

/** 大张嘴放在哪个形态：多数模型是比「あ」开得更大的「あ２」；有的模型「あ２」和「あ」一样，
 * 更大的是「ワ」；两个都没有就并回「あ」。按形态里嘴唇往下的最大位移判断。 */
export type MouthProfile={open2:'あ２'|'ワ'|'あ'};
export function mouthProfile(drop:(name:string)=>number):MouthProfile{
  const a=drop('あ');
  return {open2:drop('あ２')>=a*1.4?'あ２':drop('ワ')>=a*1.4?'ワ':'あ'};
}

/** Models without gaze morphs turn the eyeball bones instead. */
export const hasGazeMorphs=(names:readonly string[])=>
  names.some(name=>/^(?:Out|In|Up|Down)_[LR]$/.test(name)||/^eyeLookOut(?:Left|Right)$/i.test(name));

export function writeMmdMorphs(names:readonly string[],weights:ArrayLike<number>,out:Float32Array,
  mouth:MouthProfile={open2:'あ２'}){
  const frame=project(weights);
  if(mouth.open2!=='あ２'){
    frame[mouth.open2]=(mouth.open2==='あ'?frame.あ:0)+frame.あ２;
    frame.あ２=0;
  }
  const {keys,pairs,arkit,covered}=planFor(names);
  for(let i=0;i<names.length;i++){
    const key=keys[i],pair=pairs[i],channel=arkit[i];
    out[i]=channel!==null?unit(weights[channel]??0):covered[i]?0:
      key!==null&&Object.hasOwn(frame,key)?frame[key]:pair?((frame[pair[0]]??0)+(frame[pair[1]]??0))/2:0;
  }
}

const ACTION_BY_ID=new Map(MMD_MODEL_ACTIONS.map(action=>[action.id,action]));
const TIMED_ATTACK=0.16,TIMED_HOLD=1.9,TIMED_RELEASE=0.44;
const TIMED_DURATION=TIMED_ATTACK+TIMED_HOLD+TIMED_RELEASE;
const BLINK_SENSITIVE_MORPHS=new Set([
  '星目','星目2','はぁと','はぁと2','瞳小','恐ろしい子！','ハイライト消し',
  'びっくり','びっくり左','びっくり右','笑い目+左','笑い目+右','笑い目',
]);
// MMD sticker planes (照れ/涙/星目) sit deep inside the skull at weight=0 and emerge cleanly near 1.0.
// Never hold them at 0.2~0.5 where they stay invisible or clip awkwardly through the cheek mesh.
const STICKER_MORPHS=new Set(['照れ','照れ2','涙','星目','星目2']);

/** Tier 1 — Subtle sustained brow/eye posture using split morphs (zero vertex double-stacking with ARKit).
 *  Routine baseline never attaches skull-hidden stickers (照れ/涙); those are gated in Tier 3. */
export const SEMANTIC_MMD_PROFILES:Record<string,Record<string,number>>={
  excited:{にこり２左:0.38,にこり２右:0.38,'笑い目+左':0.40,'笑い目+右':0.40},
  warm:{たれ目:0.34,にこり２左:0.28,にこり２右:0.28},
  playful:{キリッ:0.34,にこり２左:0.34,にこり２右:0.34},
  mischievously:{キリッ:0.42,にこり２左:0.38,にこり２右:0.38},
  sarcastic:{キリッ:0.36,じと目左:0.30,じと目右:0.30},
  curious:{上左:0.36,上右:0.36,びっくり左:0.24,びっくり右:0.24},
  amazed:{びっくり左:0.52,びっくり右:0.52,上左:0.52,上右:0.52},
  sad:{困る左:0.68,困る右:0.68,悲しい目左:0.56,悲しい目右:0.56,たれ目:0.36},
  empathetic:{困る左:0.56,困る右:0.56,たれ目:0.48,悲しい目左:0.28,悲しい目右:0.28},
  serious:{真面目左:0.50,真面目右:0.50,キリッ:0.32},
  calm:{たれ目:0.24,にこり２左:0.18,にこり２右:0.18},
  whispers:{たれ目:0.28},
  angry:{怒り左:0.74,怒り右:0.74,キリッ:0.48,下:0.26},
  scornful:{じと目左:0.54,じと目右:0.54,怒り左:0.40,怒り右:0.40},
  tired:{じと目左:0.40,じと目右:0.40,困る左:0.24,困る右:0.24},
  bored:{じと目左:0.46,じと目右:0.46},
  reluctantly:{困る左:0.36,困る右:0.36,じと目左:0.22,じと目右:0.22},
  shy:{たれ目:0.38,困る左:0.22,困る右:0.22},
  喜:{にこり２左:0.36,にこり２右:0.36,'笑い目+左':0.36,'笑い目+右':0.36},
  乐:{にこり２左:0.42,にこり２右:0.42,'笑い目+左':0.46,'笑い目+右':0.46},
  怒:{怒り左:0.78,怒り右:0.78,キリッ:0.52,下:0.28},
  哀:{困る左:0.72,困る右:0.72,悲しい目左:0.60,悲しい目右:0.60,たれ目:0.38},
};

/** Tier 2 — Envelope-shaped phrasal accent pulses fired on mood onset, sound tags, or rare vocal peaks. */
type MoodPulseSpec={morphs:Record<string,number>;hold:number};
export const MOOD_ACCENT_PULSES:Record<string,MoodPulseSpec>={
  angry:{morphs:{怒り左:0.96,怒り右:0.96,キリッ:0.74,じと目左:0.28,じと目右:0.28},hold:0.95},
  怒:{morphs:{怒り左:0.96,怒り右:0.96,キリッ:0.74,じと目左:0.28,じと目右:0.28},hold:0.95},
  scornful:{morphs:{じと目左:0.78,じと目右:0.78,怒り左:0.60,怒り右:0.60},hold:0.85},
  empathetic:{morphs:{困る左:0.80,困る右:0.80,たれ目:0.66,悲しい目左:0.46,悲しい目右:0.46},hold:0.90},
  sad:{morphs:{困る左:0.90,困る右:0.90,悲しい目左:0.78,悲しい目右:0.78},hold:0.95},
  哀:{morphs:{困る左:0.90,困る右:0.90,悲しい目左:0.78,悲しい目右:0.78},hold:0.95},
  excited:{morphs:{'笑い目+左':0.78,'笑い目+右':0.78,にこり:0.54},hold:0.75},
  喜:{morphs:{'笑い目+左':0.74,'笑い目+右':0.74,にこり:0.50},hold:0.75},
  乐:{morphs:{'笑い目+左':0.84,'笑い目+右':0.84,にこり:0.58},hold:0.80},
  amazed:{morphs:{びっくり左:0.80,びっくり右:0.80,上左:0.76,上右:0.76,瞳小:0.44},hold:0.70},
  mischievously:{morphs:{キリッ:0.68,にこり２左:0.58,にこり２右:0.58},hold:0.75},
  playful:{morphs:{'笑い目+左':0.62,'笑い目+右':0.62,キリッ:0.52},hold:0.70},
};

export const SOUND_MMD_BOOSTS:Record<string,Record<string,number>>={
  laughing:{'笑い目+左':0.88,'笑い目+右':0.88,にこり:0.64},
  giggles:{'笑い目+左':0.74,'笑い目+右':0.74,にこり２左:0.56,にこり２右:0.56},
  sighing:{困る左:0.76,困る右:0.76,たれ目:0.60,悲しい目左:0.40,悲しい目右:0.40},
  gasp:{びっくり左:0.82,びっくり右:0.82,上左:0.78,上右:0.78,瞳小:0.46},
};

type ActivePulse={morphs:Record<string,number>;start:number;attack:number;hold:number;release:number};
const PULSE_ATTACK=0.16,PULSE_RELEASE=0.46;
const MOOD_PULSE_COOLDOWN_S=3.4;
const PEAK_PULSE_COOLDOWN_S=4.2;
const BLUSH_COOLDOWN_S=8.0;
const TEAR_HOLD_DELAY_S=1.4;
const TEAR_COOLDOWN_S=12.0;

/** Drives model-native PMX morph buttons plus 3-tier organic semantic mood rhythm (base + phrasal pulses + rare stickers). */
export class ModelMorphController{
  private timed=new Map<string,number>();
  private toggled=new Set<string>();
  private toggleLevel=new Map<string,number>();
  private moodTarget=new Map<string,number>();
  private moodLevel=new Map<string,number>();
  private pulses:ActivePulse[]=[];
  private currentEmotion:string|null=null;
  private currentSounds=new Set<string>();
  private moodSince=0;
  private lastMoodPulse=new Map<string,number>();
  private lastPeakPulse=-Infinity;
  private blushUntil=-Infinity;
  private lastBlushAt=-Infinity;
  private tearUntil=-Infinity;
  private lastTearAt=-Infinity;
  private last=0;

  setMood(emotion:string|null,sounds:readonly string[]=[],now?:number){
    const t=now??this.last;
    const prevEmotion=this.currentEmotion;
    this.currentEmotion=emotion;
    this.moodTarget.clear();
    const profile=emotion?SEMANTIC_MMD_PROFILES[emotion]:undefined;
    if(profile){
      for(const [name,val] of Object.entries(profile)){
        this.moodTarget.set(name,val);
        if(!this.moodLevel.has(name))this.moodLevel.set(name,0);
      }
    }
    if(emotion!==prevEmotion){
      this.moodSince=t;
      if(emotion!=='shy')this.blushUntil=-Infinity;
      if(emotion){
        const pulse=MOOD_ACCENT_PULSES[emotion];
        const lastAt=this.lastMoodPulse.get(emotion)??-Infinity;
        if(pulse&&t-lastAt>=MOOD_PULSE_COOLDOWN_S){
          this.pulses.push({morphs:pulse.morphs,start:t,attack:PULSE_ATTACK,hold:pulse.hold,release:PULSE_RELEASE});
          this.lastMoodPulse.set(emotion,t);
        }
      }else if(this.pulses.length){
        // On interrupt or speech end, smoothly fast-release lingering pulses (~0.18 s) instead of holding scowls.
        for(const p of this.pulses){
          const elapsed=t-p.start;
          const releaseEnd=p.attack+p.hold+p.release;
          if(elapsed<releaseEnd-0.18){
            p.hold=Math.max(0,elapsed-p.attack);
            p.release=Math.min(p.release,0.18);
          }
        }
      }
    }
    // Tier 3 blush: active while emotion is shy (cleared immediately upon leaving shy), or briefly on new giggles.
    if(emotion==='shy'){
      this.lastBlushAt=t;
    }
    const nextSounds=new Set(sounds);
    for(const tag of nextSounds){
      if(!this.currentSounds.has(tag)){
        const boost=SOUND_MMD_BOOSTS[tag];
        if(boost){
          this.pulses.push({morphs:boost,start:t,attack:0.14,hold:0.90,release:0.46});
        }
        if(tag==='giggles'&&t-this.lastBlushAt>=BLUSH_COOLDOWN_S){
          this.blushUntil=Math.max(this.blushUntil,t+1.8);
          this.lastBlushAt=t;
        }
      }
    }
    this.currentSounds=nextSounds;
    if(this.pulses.length>6)this.pulses.splice(0,this.pulses.length-6);
  }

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
    this.pulses=[];
    this.blushUntil=-Infinity;
    this.tearUntil=-Infinity;
  }

  activeIds(now:number):string[]{
    const ids:string[]=[];
    for(const id of this.toggled)ids.push(id);
    for(const [id,start] of this.timed){
      if(now-start<=TIMED_DURATION)ids.push(id);
    }
    return ids;
  }

  apply(names:readonly string[],weights:ArrayLike<number>,out:Float32Array,now:number,gain=1){
    const dt=this.last>0?Math.min(0.1,Math.max(0,now-this.last)):0.016;
    this.last=now;
    const blink=Math.max(
      unit((weights[ARKIT_INDEX.eyeBlinkLeft]??0)/0.9),
      unit((weights[ARKIT_INDEX.eyeBlinkRight]??0)/0.9),
    );
    const eyeVisible=1-blink;
    const overlay=new Map<string,number>();
    const put=(morph:string,level:number,hideOnBlink=false)=>{
      const strength=STICKER_MORPHS.has(morph)?level:unit(level*gain);
      let scaled=hideOnBlink||BLINK_SENSITIVE_MORPHS.has(morph)?strength*eyeVisible:strength;
      // Sticker planes buried inside the skull must pop cleanly (0 or 1), never hover half-clipped.
      if(STICKER_MORPHS.has(morph))scaled=scaled>=0.5?1:0;
      if(scaled<=1e-4)return;
      overlay.set(morph,Math.max(overlay.get(morph)??0,scaled));
    };
    const add=(action:ModelMorphAction,level:number)=>{
      for(const morph of action.morphs)put(morph,level,Boolean(action.hideOnBlink));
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
    // Tier 1: smooth baseline semantic posture
    const moodAlpha=1-Math.exp(-dt/0.26);
    for(const [morph,level] of [...this.moodLevel.entries()]){
      const target=this.moodTarget.get(morph)??0;
      const next=Math.abs(target-level)<1e-3?target:level+(target-level)*moodAlpha;
      if(next===0&&target===0){this.moodLevel.delete(morph);continue;}
      this.moodLevel.set(morph,next);
      put(morph,next);
    }
    // Tier 2: occasional vocal stress emphasis during long emotional replies
    const open=unit((weights[ARKIT_INDEX.jawOpen]??0)-(weights[ARKIT_INDEX.mouthClose]??0));
    if(this.currentEmotion&&open>0.48&&now-this.lastPeakPulse>=PEAK_PULSE_COOLDOWN_S){
      const spec=MOOD_ACCENT_PULSES[this.currentEmotion];
      if(spec){
        this.pulses.push({morphs:spec.morphs,start:now,attack:0.14,hold:0.42,release:0.40});
        this.lastPeakPulse=now;
      }
    }
    this.pulses=this.pulses.filter(p=>now-p.start<=p.attack+p.hold+p.release);
    for(const p of this.pulses){
      const k=envelope(now-p.start,p.attack,p.hold,p.release);
      if(k<=1e-4)continue;
      for(const [morph,peak] of Object.entries(p.morphs))put(morph,peak*k);
    }
    // Tier 3: rare, geometrically clean sticker accents (照れ for shy/giggles, 涙 only for sustained sad)
    if(this.currentEmotion==='shy'||now<=this.blushUntil){
      put('照れ',1);
    }
    if((this.currentEmotion==='sad'||this.currentEmotion==='哀')
      &&now-this.moodSince>=TEAR_HOLD_DELAY_S&&now-this.lastTearAt>=TEAR_COOLDOWN_S){
      this.tearUntil=now+3.2;
      this.lastTearAt=now;
    }
    if(now<=this.tearUntil&&(this.currentEmotion==='sad'||this.currentEmotion==='哀')){
      put('涙',1);
    }
    if(!overlay.size)return;
    const {keys,pairs}=planFor(names);
    for(let i=0;i<names.length;i++){
      const pair=pairs[i];
      const extra=Math.max(overlay.get(keys[i]??names[i])??0,pair?Math.max(overlay.get(pair[0])??0,overlay.get(pair[1])??0):0);
      if(extra>0)out[i]=Math.min(1,Math.max(out[i],extra));
    }
  }
}
