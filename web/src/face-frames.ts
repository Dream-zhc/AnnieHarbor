// 表情帧（sidecars/annie-face 旁路）：解码 reb_sam 的 face_frames，按播放进度取帧插值。
// 帧的时间轴就是 reb_tts 的 24 kHz 采样游标；播放进度只认扬声器/网页试听报到 reb_voice 的回执。

/** 52 个 ARKit 表情名，按字母排序；face_frames 的 layout=arkit52 就是这个顺序。 */
export const ARKIT_NAMES=[
  'browDownLeft','browDownRight','browInnerUp','browOuterUpLeft','browOuterUpRight','cheekPuff',
  'cheekSquintLeft','cheekSquintRight','eyeBlinkLeft','eyeBlinkRight','eyeLookDownLeft','eyeLookDownRight',
  'eyeLookInLeft','eyeLookInRight','eyeLookOutLeft','eyeLookOutRight','eyeLookUpLeft','eyeLookUpRight',
  'eyeSquintLeft','eyeSquintRight','eyeWideLeft','eyeWideRight','jawForward','jawLeft','jawOpen','jawRight',
  'mouthClose','mouthDimpleLeft','mouthDimpleRight','mouthFrownLeft','mouthFrownRight','mouthFunnel',
  'mouthLeft','mouthLowerDownLeft','mouthLowerDownRight','mouthPressLeft','mouthPressRight','mouthPucker',
  'mouthRight','mouthRollLower','mouthRollUpper','mouthShrugLower','mouthShrugUpper','mouthSmileLeft',
  'mouthSmileRight','mouthStretchLeft','mouthStretchRight','mouthUpperUpLeft','mouthUpperUpRight',
  'noseSneerLeft','noseSneerRight','tongueOut',
] as const;
export type ArkitName=typeof ARKIT_NAMES[number];
export const ARKIT_COUNT=ARKIT_NAMES.length;
export const ARKIT_INDEX=Object.fromEntries(ARKIT_NAMES.map((name,index)=>[name,index])) as Record<ArkitName,number>;
export const TTS_RATE=24000;

export type LipCue={jaw:number;round:number;close:number};
export type FaceChunk={
  lips?:Uint8Array; // 仅写实预览使用。每帧三个字节，顺序为张口、收圆、闭唇。
  key:string;conversationId:string;epoch:number;seq:number;startSample:number;
  samplesPerFrame:number;count:number;weights:Float32Array;final:boolean;
  latencyMs:number|null;inferMs:number|null;engine:string|null;
  emotionChanges:[number,Record<string,number>|null][];
  emotion:Record<string,number>|null;  // what Audio2Emotion hears in her voice, e.g. {joy:0.62}
  semanticEmotion:string|null;         // cloud semantic emotion from reb_tts, e.g. 'excited'
  semanticSound:string[];              // paralinguistic sound tags, e.g. ['laughing']
};
export type FaceStop={key:string;atSample:number|null;reason:string};
/** 从播放游标往后看，嘴还要闭多久：到下一次开口（voice）、整段回复结束（end）、
 * 已收到的帧用完还不知道（unknown），或超过前瞻窗口（horizon）。 */
export type SpeechLookahead={silentS:number;until:'voice'|'end'|'unknown'|'horizon'};
/** 前方一个重读音节：还有多少秒、开口比近两秒音节的平均开口大几倍。 */
export type SpeechAccent={inS:number;strength:number};

export const streamKey=(conversationId:string,epoch:number)=>conversationId+'\u0000'+epoch;
const MAX_FRAMES=90;
const number=(value:unknown)=>typeof value==='number'&&Number.isFinite(value)?value:null;

/** One face_frames message, or null for any other type; throws when a face_frames is malformed. */
export function decodeFaceFrames(message:unknown,robotId?:string):FaceChunk|null{
  if(!message||typeof message!=='object'||(message as {type?:unknown}).type!=='face_frames')return null;
  const m=message as Record<string,unknown>;
  if(robotId&&m.robot_id!==robotId)return null;
  const count=m.frame_count,epoch=m.stream_epoch,start=m.start_sample,seq=m.seq;
  if(typeof m.conversation_id!=='string'||!m.conversation_id||!Number.isSafeInteger(epoch)||
    !Number.isSafeInteger(start)||Number(start)<0||!Number.isSafeInteger(seq)||
    !Number.isSafeInteger(count)||Number(count)<1||Number(count)>MAX_FRAMES){
    throw Error('表情帧的会话、游标或帧数无效');
  }
  if(m.layout!=='arkit52'||m.encoding!=='u8'||m.sample_rate!==TTS_RATE||m.fps!==30||typeof m.weights!=='string'){
    throw Error('表情帧格式不是 arkit52 / u8 / 24 kHz / 30 fps');
  }
  let bytes:string;
  try{bytes=atob(m.weights);}catch{throw Error('表情帧 Base64 无效');}
  if(bytes.length!==Number(count)*ARKIT_COUNT)throw Error('表情帧长度和帧数不符');
  const weights=new Float32Array(bytes.length);
  for(let i=0;i<bytes.length;i++)weights[i]=bytes.charCodeAt(i)/255;
  let lips:Uint8Array|undefined;
  // Optional extension. A corrupt cue must not cost us an otherwise valid face packet.
  if(typeof m.lip_jrc_u8==='string'&&m.lip_jrc_u8.length===Number(count)*4){
    try{
      const raw=atob(m.lip_jrc_u8);
      if(raw.length===Number(count)*3)lips=Uint8Array.from(raw,c=>c.charCodeAt(0));
    }catch{/* use A2F alone */}
  }
  const emotionChanges:FaceChunk['emotionChanges']=[];
  if(Array.isArray(m.emotion_changes)){
    for(const change of m.emotion_changes.slice(0,Number(count))){
      if(Array.isArray(change)&&Number.isInteger(change[0])&&change[0]>(emotionChanges.at(-1)?.[0]??0)
        &&change[0]<Number(count))emotionChanges.push([change[0],decodeEmotion(change[1])]);
    }
  }
  const semanticEmotion=typeof m.semantic_emotion==='string'&&m.semantic_emotion.trim()?m.semantic_emotion.trim():null;
  const semanticSound=Array.isArray(m.semantic_sound)
    ?m.semantic_sound.filter((item):item is string=>typeof item==='string'&&item.trim().length>0):[];
  return {key:streamKey(m.conversation_id,Number(epoch)),emotionChanges,conversationId:m.conversation_id,epoch:Number(epoch),
    seq:Number(seq),startSample:Number(start),samplesPerFrame:TTS_RATE/30,count:Number(count),weights,lips,
    final:m.final===true,latencyMs:number(m.latency_ms),inferMs:number(m.infer_ms),
    engine:typeof m.engine==='string'?m.engine:null,emotion:decodeEmotion(m.emotion),
    semanticEmotion,semanticSound};
}

function decodeEmotion(value:unknown):Record<string,number>|null{
  if(!value||typeof value!=='object'||Array.isArray(value))return null;
  const entries=Object.entries(value as Record<string,unknown>)
    .filter((entry):entry is [string,number]=>typeof entry[1]==='number'&&Number.isFinite(entry[1]));
  return entries.length?Object.fromEntries(entries.map(([name,level])=>[name,Math.min(1,Math.max(0,level))])):null;
}

export function decodeFaceStop(message:unknown,robotId?:string):FaceStop|null{
  if(!message||typeof message!=='object'||(message as {type?:unknown}).type!=='face_stop')return null;
  const m=message as Record<string,unknown>;
  if(robotId&&m.robot_id!==robotId)return null;
  if(typeof m.conversation_id!=='string'||!Number.isSafeInteger(m.stream_epoch))return null;
  return {key:streamKey(m.conversation_id,Number(m.stream_epoch)),
    atSample:Number.isSafeInteger(m.at_sample)?Number(m.at_sample):null,
    reason:typeof m.reason==='string'?m.reason:'stop'};
}

// Audio2Face-3D 的 10 种情绪（Audio2Emotion 从她的声音里听出来）
const EMOTION_LABELS:Record<string,string>={amazement:'惊奇',anger:'生气',cheekiness:'调皮',disgust:'嫌弃',
  fear:'害怕',grief:'悲痛',joy:'开心',outofbreath:'喘气',pain:'痛苦',sadness:'难过'};
// 云端语义情绪与副语言标签（来自主脑 speech_style / speech_expression / 感知反射）
const SEMANTIC_LABELS:Record<string,string>={
  excited:'开心兴奋',warm:'温柔关切',playful:'俏皮',mischievously:'坏笑调皮',sarcastic:'打趣调侃',
  curious:'好奇',amazed:'惊喜',sad:'低落难过',empathetic:'共情安慰',serious:'认真稳重',
  calm:'平稳安抚',whispers:'轻声',angry:'生气',scornful:'嫌弃',tired:'疲惫',bored:'无聊',
  reluctantly:'勉强',shy:'害羞',喜:'喜悦',乐:'开心',怒:'生气',哀:'难过',中:'中性',
};
const SOUND_LABELS:Record<string,string>={
  laughing:'笑声',giggles:'轻笑',snorts:'轻哼',sighing:'叹气',gasp:'吸气惊讶',
};
/** 「开心 62 · 惊奇 15」：最强的两种。 */
export const emotionText=(emotion:Record<string,number>|null)=>emotion?Object.entries(emotion)
  .sort((a,b)=>b[1]-a[1]).slice(0,2).map(([name,level])=>`${EMOTION_LABELS[name]??name} ${Math.round(level*100)}`).join(' · '):'';
export const semanticEmotionText=(emotion:string|null,sounds:readonly string[]=[])=>{
  const parts:string[]=[];
  if(emotion&&emotion!=='neutral'&&emotion!=='中')parts.push(SEMANTIC_LABELS[emotion]??emotion);
  for(const tag of sounds){
    const label=SOUND_LABELS[tag];
    if(label&&!parts.includes(label))parts.push(label);
  }
  return parts.join(' · ');
};

export type TimelineSample='empty'|'before'|'active'|'after';

/** The frames of the stream being spoken; a new stream replaces the old one. */
export class FaceTimeline{
  key:string|null=null;
  chunks:FaceChunk[]=[];
  final=false;
  stoppedAt:number|null=null;
  firstArrival:number|null=null;
  firstStart:number|null=null;
  frames=0;
  late=0;
  lastLatencyMs:number|null=null;
  lastInferMs:number|null=null;
  engine:string|null=null;
  emotion:Record<string,number>|null=null;
  semanticEmotion:string|null=null;
  semanticSound:string[]=[];

  lipCue?:LipCue;
  private retired=new Set<string>();

  private retire(key:string){
    this.retired.add(key);
    if(this.retired.size>8)this.retired.delete(this.retired.values().next().value!);
  }

  reset(key:string|null=null){
    if(key===null)this.retired.clear();
    else if(this.key&&key!==this.key)this.retire(this.key);
    this.lipCue=undefined;
    this.key=key;this.chunks=[];this.final=false;this.stoppedAt=null;this.firstArrival=null;
    this.firstStart=null;this.frames=0;this.late=0;this.lastLatencyMs=null;this.lastInferMs=null;this.emotion=null;
    this.semanticEmotion=null;this.semanticSound=[];
  }

  /** `cursor`: the stream's played sample when the chunk arrived (null = unknown). */
  add(chunk:FaceChunk,now:number,cursor:number|null=null){
    if(this.retired.has(chunk.key))return;
    if(chunk.key!==this.key)this.reset(chunk.key);
    if(this.stoppedAt!==null)return;
    if(this.chunks.some(item=>item.seq===chunk.seq))return;
    if(this.firstArrival===null){this.firstArrival=now;this.firstStart=chunk.startSample;}
    this.chunks.push(chunk);this.chunks.sort((a,b)=>a.startSample-b.startSample);
    this.frames+=chunk.count;this.final||=chunk.final;
    this.lastLatencyMs=chunk.latencyMs;this.lastInferMs=chunk.inferMs;this.engine=chunk.engine??this.engine;
    if(cursor!==null&&cursor>chunk.startSample)this.late+=Math.min(chunk.count,
      Math.ceil((cursor-chunk.startSample)/chunk.samplesPerFrame));
  }

  stop(key:string,atSample:number|null,reason='stop'){
    // A large PCM gap can restart the same key. Only hard stops retire a key before its first frame.
    if(reason==='replaced'){
      if(key===this.key)this.reset(key);
      return;
    }
    this.retire(key);
    if(key!==this.key)return;
    // at_sample is a publication boundary, potentially seconds ahead of the actual speaker.
    this.stoppedAt=atSample??0;
    this.lipCue=undefined;
    this.emotion=null;
    this.semanticEmotion=null;
    this.semanticSound=[];
  }

  isRetired(key:string){return this.retired.has(key);}

  get endSample(){
    const last=this.chunks.at(-1);
    return last?last.startSample+last.count*last.samplesPerFrame:null;
  }

  /** Writes the interpolated 52 weights at `cursor` into `out`. */
  sample(cursor:number,out:Float32Array):TimelineSample{
    this.lipCue=undefined;
    if(!this.chunks.length)return 'empty';
    if(this.stoppedAt!==null)return 'after';
    const first=this.chunks[0];
    if(cursor<first.startSample)return 'before';
    for(let index=0;index<this.chunks.length;index++){
      const chunk=this.chunks[index];
      const position=(cursor-chunk.startSample)/chunk.samplesPerFrame;
      if(position<0||position>=chunk.count)continue;
      const frame=Math.floor(position),t=position-frame;
      this.emotion=chunk.emotion;
      this.semanticEmotion=chunk.semanticEmotion;
      this.semanticSound=chunk.semanticSound;
      for(const [at,value] of chunk.emotionChanges){
        if(at>frame)break;
        this.emotion=value;
      }
      const a=frame*ARKIT_COUNT;
      let next=chunk,b=(frame+1)*ARKIT_COUNT;
      if(frame+1>=chunk.count){
        const following=this.chunks[index+1];
        const contiguous=following&&following.startSample===chunk.startSample+chunk.count*chunk.samplesPerFrame;
        next=contiguous?following:chunk;b=contiguous?0:a;
      }
      for(let i=0;i<ARKIT_COUNT;i++)out[i]=chunk.weights[a+i]*(1-t)+next.weights[b+i]*t;
      if(chunk.lips){
        const left=chunk.lips,right=next.lips??left;
        const u=frame*3,v=next.lips?b/ARKIT_COUNT*3:u;
        const mix=(k:number)=>(left[u+k]*(1-t)+right[v+k]*t)/255;
        this.lipCue={jaw:mix(0),round:mix(1),close:mix(2)};
      }
      return 'active';
    }
    return 'after';
  }

  /** 帧通常比播放提前 0.2–1.3 秒到，所以句间停顿能在嘴刚闭上时就知道有多长。 */
  lookahead(cursor:number,horizon=TTS_RATE,threshold=0.08):SpeechLookahead{
    const limit=cursor+horizon;
    let at=cursor;
    if(this.stoppedAt===null)for(const chunk of this.chunks){
      const step=chunk.samplesPerFrame,end=chunk.startSample+chunk.count*step;
      if(end<=at)continue;
      if(chunk.startSample>at+step)break;
      for(let frame=Math.max(0,Math.floor((at-chunk.startSample)/step));frame<chunk.count;frame++){
        const start=chunk.startSample+frame*step;
        if(start>=limit)return {silentS:horizon/TTS_RATE,until:'horizon'};
        const offset=frame*ARKIT_COUNT;
        if(chunk.weights[offset+ARKIT_INDEX.jawOpen]-chunk.weights[offset+ARKIT_INDEX.mouthClose]>threshold){
          return {silentS:Math.max(0,start-cursor)/TTS_RATE,until:'voice'};
        }
      }
      at=end;
    }
    if(at>=limit)return {silentS:horizon/TTS_RATE,until:'horizon'};
    const ended=this.stoppedAt===null&&this.final&&at>=(this.endSample??Infinity);
    return {silentS:Math.max(0,at-cursor)/TTS_RATE,until:ended?'end':'unknown'};
  }

  /** 已到的帧里，游标往后 `horizon` 内的音节开口峰（下巴减闭唇的局部最大值），强度是它和
   * 前后约两秒内各音节峰平均值之比；重读、强调的字开得明显更大。 */
  accents(cursor:number,horizon=Math.round(TTS_RATE*0.7),floor=0.16):SpeechAccent[]{
    if(this.stoppedAt!==null||!this.chunks.length)return [];
    const from=cursor-2*TTS_RATE,to=cursor+horizon;
    const at:number[]=[],open:number[]=[];
    for(const chunk of this.chunks){
      const step=chunk.samplesPerFrame;
      if(chunk.startSample+chunk.count*step<from)continue;
      if(chunk.startSample>to)break;
      for(let frame=0;frame<chunk.count;frame++){
        const start=chunk.startSample+frame*step;
        if(start<from)continue;
        if(start>to)break;
        const offset=frame*ARKIT_COUNT;
        at.push(start);
        open.push(chunk.weights[offset+ARKIT_INDEX.jawOpen]-chunk.weights[offset+ARKIT_INDEX.mouthClose]);
      }
    }
    const peaks:{at:number;open:number}[]=[];
    for(let i=1;i+1<open.length;i++){
      if(open[i]>=floor&&open[i]>=open[i-1]&&open[i]>open[i+1])peaks.push({at:at[i],open:open[i]});
    }
    if(!peaks.length)return [];
    const mean=Math.max(0.2,peaks.reduce((sum,peak)=>sum+peak.open,0)/peaks.length);
    return peaks.filter(peak=>peak.at>cursor).map(peak=>({inS:(peak.at-cursor)/TTS_RATE,strength:peak.open/mean}));
  }

  /** Drops chunks that ended more than `keep` samples before the cursor. */
  prune(cursor:number,keep=TTS_RATE){
    while(this.chunks.length>1){
      const chunk=this.chunks[0];
      if(chunk.startSample+chunk.count*chunk.samplesPerFrame>=cursor-keep)break;
      this.chunks.shift();
    }
  }
}

type Receipt={played:number;at:number;state:'playing'|'held'|'ended';source:string;periodic:boolean};
const RECEIPT_TYPES:Record<string,Receipt['state']>={
  'tts.playback.started':'playing','tts.playback.progress':'playing','tts.playback.resumed':'playing',
  'tts.playback.held':'held','tts.playback.stopped':'ended','tts.playback.drained':'ended',
};
// The robot speaker reports progress every ~100 ms: half a second without one means it is stuck.
// The browser audition only reports started / held / resumed / drained, so it is followed freely.
const EXTRAPOLATE_MS=500;
const FRESH_MS=1500;

/** Where the speaker is in each stream, from reb_voice playback receipts (physical speaker first). */
export class PlaybackClock{
  private streams=new Map<string,Map<string,Receipt>>();

  /** Returns the stream key the receipt belongs to, or null if it is not a playback receipt. */
  onReceipt(message:unknown,now:number):string|null{
    if(!message||typeof message!=='object')return null;
    const state=RECEIPT_TYPES[String((message as {type?:unknown}).type)];
    const data=(message as {data?:unknown}).data as Record<string,unknown>|undefined;
    if(!state||!data||typeof data.conversation_id!=='string'||!Number.isSafeInteger(data.stream_epoch)||
      !Number.isSafeInteger(data.played_sample_count)||data.sample_rate!==TTS_RATE)return null;
    const source=data.source==='speaker'?'speaker':data.source==='browser_test'?'browser_test':null;
    if(!source)return null;
    const key=streamKey(data.conversation_id,Number(data.stream_epoch));
    let sources=this.streams.get(key);
    if(!sources){
      sources=new Map();this.streams.set(key,sources);
      if(this.streams.size>8)this.streams.delete(this.streams.keys().next().value!);
    }
    const previous=sources.get(source);
    if(previous?.state==='ended')return key;
    const played=Number(data.played_sample_count);
    const periodic=Boolean(previous?.periodic)||(message as {type?:unknown}).type==='tts.playback.progress';
    sources.set(source,{played:previous&&previous.played>played&&state==='playing'?previous.played:played,
      at:now,state,source,periodic});
    return key;
  }

  forget(key:string){this.streams.delete(key);}

  cursor(key:string,now:number):{samples:number;source:string;state:Receipt['state']}|null{
    const sources=this.streams.get(key);
    if(!sources)return null;
    const speaker=sources.get('speaker'),browser=sources.get('browser_test');
    const receipt=speaker&&(now-speaker.at<FRESH_MS||!browser)?speaker:browser??speaker;
    if(!receipt)return null;
    const elapsed=receipt.state!=='playing'?0:
      Math.min(Math.max(0,now-receipt.at),receipt.periodic?EXTRAPOLATE_MS:Infinity);
    // 进度心跳消失后保留最后的采样位置，但不能永远渲染同一个发音。新回执允许接续。
    const stalled=receipt.periodic&&receipt.state==='playing'&&now-receipt.at>=FRESH_MS;
    return {samples:receipt.played+elapsed*TTS_RATE/1000,source:receipt.source,state:stalled?'held':receipt.state};
  }
}
