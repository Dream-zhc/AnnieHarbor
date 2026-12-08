import type {RealtimeEvent} from './api';

export type FaceEmotionSummary={
  enabled:boolean;
  state:'active'|'idle'|'waiting'|'disabled'|string;
  person_present?:boolean;
  emotion?:string|null;
  emotion_label?:string|null;
  emoji?:string|null;
  output_mode?:string|null;
  output_mode_label?:string|null;
  perception_text?:string|null;
  output_text?:string|null;
  ts_ms?:number|null;
};

export type FaceEmotionRecord={
  cycle_id:string;
  robot_id:string;
  room_id:string;
  ts_ms:number;
  person_present:boolean;
  people_count:number;
  source:string;
  subject?:string|null;
  display_subject?:string|null;
  raw_expression?:string|null;
  emotion:string;
  emotion_label:string;
  emoji:string;
  intensity:string;
  intensity_label:string;
  confidence:number|null;
  has_image:boolean;
  frame_age_ms?:number|null;
  perception_text:string;
  display_perception_text?:string;
  thinking_text:string;
  display_thinking_text?:string;
  output_mode:string;
  output_mode_label:string;
  channels:string[];
  output_text:string;
  display_output_text?:string;
  action_script?:string|null;
  action_name?:string|null;
  action_status?:string|null;
  expression?:string|null;
  sound_cue?:string|null;
  speech_intent?:string|null;
  speech_status?:string|null;
  speech_reason?:string|null;
  speech_text?:string|null;
  turn_id?:string|null;
  gate_reason?:string|null;
  model?:string|null;
  decision_model?:string|null;
  llm_model?:string|null;
  decision_ms?:number|null;
  llm_ms?:number|null;
  latency_ms?:number|null;
  stage?:string;
};

export type DisplayEventMessage={
  type:'display.event';
  description:string;
  ts:number|null;
  data:Record<string,unknown>;
};

export type FaceEmotionSnapshot={
  robot_id:string;
  room_id:string;
  enabled:boolean;
  started:boolean;
  person_present:boolean;
  models:{decision_judge?:string|null;decision_model?:string|null;llm_model?:string|null};
  camera:{status?:string;room?:string;source?:string;frames?:number;frame_age_ms?:number|null}|null;
  actions_enabled:boolean;
  display_channel:string|null;
  latest:FaceEmotionRecord|null;
  history:FaceEmotionRecord[];
  display_messages:DisplayEventMessage[];
  stats:Record<string,unknown>;
  emotions:Array<{id:string;label:string;emoji:string}>;
};

const SOURCE_LABELS:Record<string,string>={
  observations_v1:'视觉观测',
  visualdata_face:'人脸轨迹',
  visualllm_description:'画面描述',
  livekit_camera:'摄像头直读',
  manual_test:'手动测试',
  no_person:'无人画面',
  visual_stale:'画面过期',
};

const ACTION_STATUS_LABELS:Record<string,string>={
  none:'未触发',
  not_configured:'动作未启用（仅规划）',
  published_unknown:'云端已下发',
  send_unknown:'已发送（未确认）',
  conflict_or_cooldown:'冷却中或冲突',
  cancelled_before_send:'已取消',
};

const SPEECH_STATUS_LABELS:Record<string,string>={
  none:'未开口',
  waiting:'等待空闲开口',
  submitting:'正在提交',
  submitted_unknown:'已提交主脑表达',
  speaking:'正在生成与播报',
  completed:'已说完',
  cancelled:'已被打断',
  dropped:'已跳过',
  expired:'等待超时已过期',
  failed:'提交失败',
  realtime_unavailable:'实时模型未连接',
};

const CHANNEL_META:Record<string,{icon:string;label:string;tone:string}>={
  action:{icon:'🎭',label:'动作表情',tone:'action'},
  sound:{icon:'🔊',label:'声音回应',tone:'sound'},
  speech:{icon:'💬',label:'言语回应',tone:'speech'},
};

export const isFaceEmotionEvent=(event:{kind:string})=>
  event.kind==='emotion.perceived'||event.kind==='emotion.output';

export const sourceLabel=(source?:string|null)=>
  (source&&SOURCE_LABELS[source])||source||'未知来源';

export const actionStatusText=(status?:string|null)=>
  (status&&ACTION_STATUS_LABELS[status])||status||'—';

export const speechStatusText=(status?:string|null)=>
  (status&&SPEECH_STATUS_LABELS[status])||status||'—';

export function channelBadges(channels?:string[]|null):Array<{key:string;icon:string;label:string;tone:string}>{
  if(!channels||!channels.length){
    return [{key:'observe',icon:'🫧',label:'静静陪伴',tone:'observe'}];
  }
  return channels.map(ch=>({
    key:ch,
    ...(CHANNEL_META[ch]??{icon:'✨',label:ch,tone:'other'}),
  }));
}

export function pillState(
  summary:FaceEmotionSummary|undefined,
  liveEvent:RealtimeEvent|null|undefined,
  error:boolean,
):{label:string;tone:'good'|'warn'|'bad'|'idle';title:string}{
  if(error){
    return {label:'离线',tone:'bad',title:'微表情感知 · 无法读取后端状态（点击查看）'};
  }
  if(summary&&!summary.enabled){
    return {label:'已关闭',tone:'idle',title:'微表情感知已关闭（点击查看配置说明）'};
  }
  const eventTs=liveEvent?.ts_ms??0;
  const sumTs=summary?.ts_ms??0;
  const useLive=!!liveEvent&&eventTs>=sumTs;

  const personPresent=useLive
    ?(liveEvent.kind==='emotion.output'?true:Boolean(liveEvent.person_present))
    :Boolean(summary?.person_present);
  const emotionLabel=(useLive?liveEvent.emotion_label:summary?.emotion_label)||null;
  const emoji=(useLive?liveEvent.emoji:summary?.emoji)||'';
  const modeLabel=(useLive?liveEvent.output_mode_label:summary?.output_mode_label)||null;
  const perception=(useLive?liveEvent.perception_text:summary?.perception_text)||null;
  const output=(useLive?liveEvent.output_text:summary?.output_text)||null;

  if(personPresent&&emotionLabel){
    const parts=[
      `微表情感知 · ${emoji?emoji+' ':''}${emotionLabel}`,
      perception?`识别：${perception}`:null,
      output?`输出：${output}`:modeLabel?`方式：${modeLabel}`:null,
      '（点击查看识别和输出文本及实时消息格式）',
    ].filter(Boolean);
    return {
      label:`${emoji?emoji+' ':''}${emotionLabel}`,
      tone:'good',
      title:parts.join('\n'),
    };
  }
  if(summary?.state==='idle'||(useLive&&liveEvent.kind==='emotion.perceived'&&!personPresent)){
    return {
      label:'无人画面',
      tone:'idle',
      title:'微表情感知 · 当前画面无人（点击查看记录或手动测试）',
    };
  }
  return {
    label:summary?'等待画面':'读取中',
    tone:'warn',
    title:'微表情感知 · 等待画面中出现访客（点击查看详情与消息格式）',
  };
}

export function buildDisplayMessages(
  record:FaceEmotionRecord|null|undefined,
  robotId:string,
  roomId:string,
):DisplayEventMessage[]{
  if(!record)return [];
  const messages:DisplayEventMessage[]=[{
    type:'display.event',
    description:'大脑情绪感知',
    ts:record.ts_ms??null,
    data:{
      sender:'brain',
      robot_id:robotId||record.robot_id,
      room_id:roomId||record.room_id,
      event:'emotion.perceived',
      cycle_id:record.cycle_id,
      person_present:record.person_present,
      people_count:record.people_count,
      subject:record.person_present?(record.display_subject||'面前这位朋友'):null,
      emotion:record.emotion,
      emotion_label:record.emotion_label,
      emoji:record.emoji,
      intensity:record.intensity,
      intensity_label:record.intensity_label,
      confidence:record.confidence,
      perception_text:record.display_perception_text||record.perception_text,
      source:record.source,
      has_image:record.has_image,
      model:record.model??null,
      latency_ms:record.latency_ms??null,
    },
  }];
  if(record.person_present){
    messages.push({
      type:'display.event',
      description:'大脑情绪输出',
      ts:record.ts_ms??null,
      data:{
        sender:'brain',
        robot_id:robotId||record.robot_id,
        room_id:roomId||record.room_id,
        event:'emotion.output',
        cycle_id:record.cycle_id,
        stage:record.stage||'executed',
        emotion:record.emotion,
        emotion_label:record.emotion_label,
        emoji:record.emoji,
        perception_text:record.display_perception_text||record.perception_text,
        thinking_text:record.display_thinking_text||record.thinking_text,
        output_mode:record.output_mode,
        output_mode_label:record.output_mode_label,
        channels:record.channels,
        output_text:record.display_output_text||record.output_text,
        action_script:record.action_script??null,
        action_name:record.action_name??null,
        action_status:record.action_status??null,
        expression:record.expression??null,
        sound_cue:record.sound_cue??null,
        speech_text:record.speech_text??null,
        speech_status:record.speech_status??null,
        turn_id:record.turn_id??null,
        model:record.model??null,
        latency_ms:record.latency_ms??null,
      },
    });
  }
  return messages;
}

export function mergeRealtimeEmotionEvents(
  snapshot:FaceEmotionSnapshot|null,
  events:RealtimeEvent[],
  robotId:string,
):FaceEmotionSnapshot|null{
  if(!snapshot)return null;
  const relevant=events.filter(event=>event.robot_id===robotId&&isFaceEmotionEvent(event)&&event.cycle_id);
  if(!relevant.length)return snapshot;

  const byCycle=new Map<string,FaceEmotionRecord>();
  const order:string[]=[];
  for(const row of snapshot.history){
    byCycle.set(row.cycle_id,{...row});
    order.push(row.cycle_id);
  }
  for(const event of relevant){
    const cycleId=String(event.cycle_id);
    const existing=byCycle.get(cycleId);
    if(event.kind==='emotion.perceived'){
      const merged:FaceEmotionRecord={
        cycle_id:cycleId,
        robot_id:snapshot.robot_id,
        room_id:snapshot.room_id,
        ts_ms:event.ts_ms??existing?.ts_ms??Date.now(),
        person_present:Boolean(event.person_present),
        people_count:event.people_count??existing?.people_count??0,
        source:event.source??existing?.source??'unknown',
        subject:event.subject??existing?.subject??null,
        display_subject:event.display_subject??existing?.display_subject??null,
        emotion:event.emotion??existing?.emotion??'neutral',
        emotion_label:event.emotion_label??existing?.emotion_label??'平静自然',
        emoji:event.emoji??existing?.emoji??'😌',
        intensity:event.intensity??existing?.intensity??'moderate',
        intensity_label:event.intensity_label??existing?.intensity_label??'明显',
        confidence:event.confidence??existing?.confidence??null,
        has_image:event.has_image??existing?.has_image??false,
        frame_age_ms:event.frame_age_ms??existing?.frame_age_ms??null,
        perception_text:event.perception_text??existing?.perception_text??'',
        display_perception_text:event.display_perception_text??existing?.display_perception_text,
        thinking_text:existing?.thinking_text??'正在思考怎么回应…',
        display_thinking_text:existing?.display_thinking_text,
        output_mode:existing?.output_mode??'observe',
        output_mode_label:existing?.output_mode_label??'思考中',
        channels:existing?.channels??[],
        output_text:existing?.output_text??'',
        display_output_text:existing?.display_output_text,
        action_script:existing?.action_script??null,
        action_name:existing?.action_name??null,
        action_status:existing?.action_status??'none',
        expression:existing?.expression??null,
        sound_cue:existing?.sound_cue??null,
        speech_intent:existing?.speech_intent??null,
        speech_status:existing?.speech_status??'none',
        speech_reason:existing?.speech_reason??null,
        speech_text:existing?.speech_text??null,
        turn_id:existing?.turn_id??null,
        gate_reason:existing?.gate_reason??null,
        model:event.model??existing?.model??null,
        latency_ms:event.latency_ms??existing?.latency_ms??null,
        stage:existing?.stage??'perceived',
      };
      byCycle.set(cycleId,merged);
      if(!order.includes(cycleId))order.unshift(cycleId);
    }else if(event.kind==='emotion.output'){
      const base:FaceEmotionRecord=existing??{
        cycle_id:cycleId,
        robot_id:snapshot.robot_id,
        room_id:snapshot.room_id,
        ts_ms:event.ts_ms??Date.now(),
        person_present:true,
        people_count:1,
        source:event.source??'unknown',
        emotion:event.emotion??'neutral',
        emotion_label:event.emotion_label??'平静自然',
        emoji:event.emoji??'😌',
        intensity:'moderate',
        intensity_label:'明显',
        confidence:null,
        has_image:false,
        perception_text:event.perception_text??'',
        thinking_text:'',
        output_mode:'observe',
        output_mode_label:'静静陪伴',
        channels:[],
        output_text:'',
      };
      const merged:FaceEmotionRecord={
        ...base,
        ts_ms:Math.max(base.ts_ms,event.ts_ms??base.ts_ms),
        emotion:event.emotion??base.emotion,
        emotion_label:event.emotion_label??base.emotion_label,
        emoji:event.emoji??base.emoji,
        perception_text:event.perception_text??base.perception_text,
        display_perception_text:event.display_perception_text??base.display_perception_text,
        thinking_text:event.thinking_text??base.thinking_text,
        display_thinking_text:event.display_thinking_text??base.display_thinking_text,
        output_mode:event.output_mode??base.output_mode,
        output_mode_label:event.output_mode_label??base.output_mode_label,
        channels:Array.isArray(event.channels)?event.channels:base.channels,
        output_text:event.output_text??base.output_text,
        display_output_text:event.display_output_text??base.display_output_text,
        action_script:event.action_script!==undefined?event.action_script:base.action_script,
        action_name:event.action_name!==undefined?event.action_name:base.action_name,
        action_status:event.action_status!==undefined?event.action_status:base.action_status,
        expression:event.expression!==undefined?event.expression:base.expression,
        sound_cue:event.sound_cue!==undefined?event.sound_cue:base.sound_cue,
        speech_intent:event.speech_intent!==undefined?event.speech_intent:base.speech_intent,
        speech_status:event.speech_status!==undefined?event.speech_status:base.speech_status,
        speech_reason:event.speech_reason!==undefined?event.speech_reason:base.speech_reason,
        speech_text:event.speech_text!==undefined?event.speech_text:base.speech_text,
        turn_id:event.turn_id!==undefined?event.turn_id:base.turn_id,
        gate_reason:event.gate_reason!==undefined?event.gate_reason:base.gate_reason,
        model:event.model??base.model,
        latency_ms:event.latency_ms??base.latency_ms,
        stage:event.stage??base.stage??'executed',
      };
      byCycle.set(cycleId,merged);
      if(!order.includes(cycleId))order.unshift(cycleId);
    }
  }

  const history=order.map(id=>byCycle.get(id)!).filter(Boolean)
    .sort((a,b)=>(b.ts_ms??0)-(a.ts_ms??0)).slice(0,30);
  const latest=history[0]??snapshot.latest;
  return {
    ...snapshot,
    person_present:latest?latest.person_present:snapshot.person_present,
    latest,
    history,
    display_messages:buildDisplayMessages(latest,snapshot.robot_id,snapshot.room_id),
  };
}
