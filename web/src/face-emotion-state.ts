import type {RealtimeEvent} from './api';

export type CameraRoutingInfo={
  mode:'auto_active'|'one_to_one'|string;
  mode_label:string;
  stream_key:string;
  shared_robots:string[];
  active_robot_id:string|null;
  is_active:boolean;
  reason:string;
};

export type FaceEmotionSummary={
  enabled:boolean;
  state:'active'|'idle'|'waiting'|'standby'|'disabled'|string;
  person_present?:boolean;
  emotion?:string|null;
  emotion_label?:string|null;
  emoji?:string|null;
  output_mode?:string|null;
  output_mode_label?:string|null;
  perception_text?:string|null;
  output_text?:string|null;
  ts_ms?:number|null;
  routing?:CameraRoutingInfo|null;
};

export type FaceTrackInfo={
  label:string;
  known:boolean;
  identity_confidence?:number|null;
  gaze?:boolean;
  position?:string|null;
  action?:string|null;
  action_detail?:string|null;
  holding?:string|null;
  raw_expression?:string|null;
  bbox?:{x1:number;y1:number;x2:number;y2:number}|null;
};

export type FaceInfo={
  people_count:number;
  subject?:string|null;
  subject_known?:boolean;
  identity_confidence?:number|null;
  is_gaze_target?:boolean;
  position?:string|null;
  action?:string|null;
  action_detail?:string|null;
  holding?:string|null;
  raw_expression?:string|null;
  visual_source?:string;
  scene_summary?:string;
  faces?:FaceTrackInfo[];
};

export type DecisionTopEmotion={
  id:string;
  label:string;
  emoji:string;
  prob:number;
};

export type DecisionDetail={
  judge?:string|null;
  model?:string|null;
  latency_ms?:number|null;
  used_image?:boolean;
  error?:string|null;
  has_person?:{choice?:string|null;confidence?:number|null;probabilities?:Record<string,number>}|null;
  emotion?:{choice?:string|null;label?:string|null;emoji?:string|null;confidence?:number|null;top?:DecisionTopEmotion[]}|null;
  intensity?:{choice?:string|null;label?:string|null;confidence?:number|null}|null;
  output_mode?:{choice?:string|null;label?:string|null;confidence?:number|null}|null;
  action_script?:{choice?:string|null;name?:string|null;confidence?:number|null}|null;
  raw_answers?:Record<string,unknown>|null;
};

export type LlmDetail={
  model?:string|null;
  latency_ms?:number|null;
  ttft_ms?:number|null;
  streamed?:boolean;
  used_fallback?:boolean;
  error?:string|null;
  emotion?:string|null;
  emotion_label?:string|null;
  output_mode?:string|null;
  action_script?:string|null;
  sound_cue?:string|null;
  speech_intent?:string|null;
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
  frame_url?:string|null;
  frame_ts_ms?:number|null;
  face_info?:FaceInfo|null;
  decision_detail?:DecisionDetail|null;
  llm_detail?:LlmDetail|null;
  perception_text:string;
  display_perception_text?:string;
  thinking_text:string;
  display_thinking_text?:string;
  output_mode:string;
  output_mode_label:string;
  channels:string[];
  output_text:string;
  display_output_text?:string;
  reply_tone?:string|null;
  display_reply_tone?:string|null;
  dialogue_injected?:boolean;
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
  streaming_field?:'init'|'perception'|'thinking'|'output'|'tone'|null;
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
  camera_routing?:CameraRoutingInfo|null;
  dialogue_inject_enabled?:boolean;
  dialogue_hint_active?:boolean;
  dialogue_hint_preview?:string|null;
  models:{
    decision_judge?:string|null;
    decision_model?:string|null;
    llm_model?:string|null;
    vlm_fallback_enabled?:boolean;
    vlm_fallback_model?:string|null;
  };
  camera:{status?:string;room?:string;source?:string;frames?:number;frame_age_ms?:number|null}|null;
  latest_frame_url?:string|null;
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

const GATE_REASON_LABELS:Record<string,string>={
  no_person:'画面无人',
  low_confidence:'决策置信度低于门槛',
  calm_state:'对方平静/专注，不打扰',
  busy_talking:'正在对话中，不插话',
  sleep_quiet:'已退下待机，保持安静',
  voice_unavailable:'实时语音未连接',
  voice_cooldown:'语音冷却中',
  cooldown:'动作/语音冷却中',
  no_action:'无可用动作',
};

const CHANNEL_META:Record<string,{icon:string;label:string;tone:string}>={
  action:{icon:'🎭',label:'动作表情',tone:'action'},
  sound:{icon:'🔊',label:'声音回应',tone:'sound'},
  speech:{icon:'💬',label:'言语回应',tone:'speech'},
};

export const isFaceEmotionEvent=(event:{kind:string})=>
  event.kind==='emotion.perceived'||event.kind==='emotion.delta'||event.kind==='emotion.output';

export const sourceLabel=(source?:string|null)=>
  (source&&SOURCE_LABELS[source])||source||'未知来源';

export const actionStatusText=(status?:string|null)=>
  (status&&ACTION_STATUS_LABELS[status])||status||'—';

export const speechStatusText=(status?:string|null)=>
  (status&&SPEECH_STATUS_LABELS[status])||status||'—';

export const gateReasonText=(reason?:string|null)=>
  (reason&&GATE_REASON_LABELS[reason])||reason||'无';

export const formatPct=(value?:number|null)=>
  typeof value==='number'?`${Math.round(value*100)}%`:'—';

export function channelBadges(channels?:string[]|null):Array<{key:string;icon:string;label:string;tone:string}>{
  if(!channels||!channels.length){
    return [{key:'observe',icon:'🫧',label:'静静陪伴',tone:'observe'}];
  }
  return channels.map(ch=>({
    key:ch,
    ...(CHANNEL_META[ch]??{icon:'✨',label:ch,tone:'other'}),
  }));
}

export function faceSummaryChips(record:FaceEmotionRecord|null|undefined):Array<{label:string;value:string;tone?:'good'|'warn'|'muted'}>{
  if(!record)return [];
  const face=record.face_info;
  if(!record.person_present){
    return [{label:'人数',value:'0 人（画面无人）',tone:'muted'}];
  }
  const chips:Array<{label:string;value:string;tone?:'good'|'warn'|'muted'}>=[];
  chips.push({label:'人数',value:`${face?.people_count??record.people_count??1} 人`});
  const subject=face?.subject||record.subject;
  if(subject){
    const known=face?.subject_known
      ?`已认出${typeof face.identity_confidence==='number'?` ${formatPct(face.identity_confidence)}`:''}`
      :'未注册人脸';
    chips.push({label:'对象',value:`${subject}（${known}）`,tone:face?.subject_known?'good':'muted'});
  }
  if(face?.is_gaze_target){
    chips.push({label:'注视',value:'机器人正看着TA',tone:'good'});
  }
  if(face?.position){
    chips.push({label:'位置',value:face.position});
  }
  if(face?.action_detail||face?.action){
    chips.push({label:'神态/动作',value:face.action_detail||face.action||''});
  }
  if(face?.holding){
    chips.push({label:'手持',value:face.holding});
  }
  const rawExpr=face?.raw_expression||record.raw_expression;
  if(rawExpr){
    chips.push({label:'视觉原标表情',value:rawExpr,tone:'warn'});
  }
  return chips;
}

export function decisionMatchSummary(record:FaceEmotionRecord|null|undefined):{
  status:'matched'|'no_person'|'error'|'none';
  model:string;
  text:string;
  confidenceText:string|null;
  usedImage:boolean;
  latencyMs:number|null;
  top:DecisionTopEmotion[];
}{
  const dec=record?.decision_detail;
  if(!dec){
    return {status:'none',model:'未调用',text:'本轮未经过决策模型',confidenceText:null,usedImage:false,latencyMs:null,top:[]};
  }
  const model=dec.model||dec.judge||'决策模型';
  const usedImage=Boolean(dec.used_image);
  const latencyMs=typeof dec.latency_ms==='number'?dec.latency_ms:null;
  if(dec.error){
    return {
      status:'error',model,
      text:`未返回结果（${dec.error}）`,
      confidenceText:null,usedImage,latencyMs,top:[],
    };
  }
  if(dec.has_person?.choice==='no'||dec.emotion?.choice==='none'||(record&&!record.person_present)){
    const pConf=dec.has_person?.confidence;
    return {
      status:'no_person',model,
      text:'判定画面无人 / 看不清人脸',
      confidenceText:typeof pConf==='number'?formatPct(pConf):null,
      usedImage,latencyMs,top:dec.emotion?.top??[],
    };
  }
  const emo=dec.emotion;
  if(emo?.choice){
    const label=`${emo.emoji?emo.emoji+' ':''}${emo.label||emo.choice} (${emo.choice})`;
    return {
      status:'matched',model,
      text:label,
      confidenceText:typeof emo.confidence==='number'?formatPct(emo.confidence):null,
      usedImage,latencyMs,top:emo.top??[],
    };
  }
  return {status:'none',model,text:'无情绪匹配结果',confidenceText:null,usedImage,latencyMs,top:[]};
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

  if(summary?.state==='standby'&&summary.routing&&!summary.routing.is_active&&!useLive){
    const activeTarget=summary.routing.active_robot_id||'其他在线机器人';
    return {
      label:`待命 · ${activeTarget}`,
      tone:'idle',
      title:`微表情感知 · 自动切视频流待命中（共享流当前由绿点在线的 ${activeTarget} 激活；点击可查看或手动抓取）`,
    };
  }
  const personPresent=useLive
    ?(liveEvent.kind==='emotion.output'||liveEvent.kind==='emotion.delta'?true:Boolean(liveEvent.person_present))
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
      '（点击查看实拍画面、人脸详情、决策模型匹配与实时消息格式）',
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
      title:'微表情感知 · 当前画面无人（点击查看实拍画面或详情）',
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
  const face=record.face_info;
  const dec=record.decision_detail;
  const present=Boolean(record.person_present);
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
      person_present:present,
      people_count:present?record.people_count:0,
      subject:present?(record.display_subject||'面前这位朋友'):null,
      face_position:present?(face?.position??null):null,
      face_action:present?(face?.action_detail||face?.action||null):null,
      raw_expression:present?(face?.raw_expression||record.raw_expression||null):null,
      emotion:present?record.emotion:null,
      emotion_label:present?record.emotion_label:'无人画面',
      emoji:present?record.emoji:'👀',
      intensity:present?record.intensity:null,
      intensity_label:present?record.intensity_label:'无',
      confidence:present?record.confidence:null,
      decision_model:dec?.model??record.decision_model??null,
      decision_emotion:dec?.emotion?.choice??null,
      decision_emotion_label:dec?.emotion?.label??null,
      decision_confidence:dec?.emotion?.confidence??null,
      has_person_confidence:dec?.has_person?.confidence??null,
      decision_top_emotions:dec?.emotion?.top??[],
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
        decision_emotion:dec?.emotion?.choice??null,
        decision_emotion_label:dec?.emotion?.label??null,
        decision_confidence:dec?.emotion?.confidence??null,
        decision_output_mode:dec?.output_mode?.choice??null,
        perception_text:record.display_perception_text||record.perception_text,
        thinking_text:record.display_thinking_text||record.thinking_text,
        output_mode:record.output_mode,
        output_mode_label:record.output_mode_label,
        channels:record.channels,
        output_text:record.display_output_text||record.output_text,
        reply_tone:record.display_reply_tone||record.reply_tone||null,
        dialogue_injected:Boolean(record.dialogue_injected),
        action_script:record.action_script??null,
        action_name:record.action_name??null,
        action_status:record.action_status??null,
        expression:record.expression??null,
        sound_cue:record.sound_cue??null,
        speech_text:record.speech_text??null,
        speech_status:record.speech_status??null,
        turn_id:record.turn_id??null,
        gate_reason:record.gate_reason??null,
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
    const evFace=(event.face_info as FaceInfo|undefined)??existing?.face_info??null;
    const evDec=(event.decision_detail as DecisionDetail|undefined)??existing?.decision_detail??null;
    const evLlm=(event.llm_detail as LlmDetail|undefined)??existing?.llm_detail??null;
    if(event.kind==='emotion.delta'){
      if(existing?.stage==='executed'||existing?.stage==='completed')continue;
      const field=event.field;
      const base:FaceEmotionRecord=existing??{
        cycle_id:cycleId,
        robot_id:snapshot.robot_id,
        room_id:snapshot.room_id,
        ts_ms:event.ts_ms??Date.now(),
        person_present:true,
        people_count:event.people_count??1,
        source:event.source??'livekit_camera',
        subject:event.subject??'面前这位朋友',
        display_subject:event.display_subject??'面前这位朋友',
        raw_expression:event.raw_expression??null,
        emotion:event.emotion??'neutral',
        emotion_label:event.emotion_label??'平静自然',
        emoji:event.emoji??'😌',
        intensity:event.intensity??'moderate',
        intensity_label:event.intensity_label??'明显',
        confidence:event.confidence??null,
        has_image:event.has_image??Boolean(event.frame_url),
        frame_age_ms:event.frame_age_ms??null,
        frame_url:event.frame_url??null,
        frame_ts_ms:event.frame_ts_ms??null,
        face_info:evFace,
        decision_detail:evDec,
        llm_detail:evLlm,
        perception_text:'',
        thinking_text:'',
        output_mode:'observe',
        output_mode_label:'实时思考中',
        channels:[],
        output_text:'',
        model:event.model??event.decision_model??null,
        decision_model:event.decision_model??evDec?.model??null,
        latency_ms:event.latency_ms??null,
        stage:'streaming',
        streaming_field:'init',
      };
      const merged:FaceEmotionRecord={
        ...base,
        ts_ms:Math.max(base.ts_ms,event.ts_ms??base.ts_ms),
        emotion:event.emotion??base.emotion,
        emotion_label:event.emotion_label??base.emotion_label,
        emoji:event.emoji??base.emoji,
        frame_url:event.frame_url!==undefined?event.frame_url:base.frame_url,
        frame_ts_ms:event.frame_ts_ms!==undefined?event.frame_ts_ms:base.frame_ts_ms,
        face_info:evFace??base.face_info,
        decision_detail:evDec??base.decision_detail,
        llm_detail:evLlm??base.llm_detail,
        stage:'streaming',
      };
      if(field==='init'){
        merged.streaming_field='init';
        if(event.people_count!==undefined)merged.people_count=event.people_count;
        if(event.source)merged.source=event.source;
        if(event.intensity)merged.intensity=event.intensity;
        if(event.intensity_label)merged.intensity_label=event.intensity_label;
        if(event.confidence!==undefined)merged.confidence=event.confidence;
        if(event.has_image!==undefined)merged.has_image=event.has_image;
        if(event.frame_age_ms!==undefined)merged.frame_age_ms=event.frame_age_ms;
        if(event.latency_ms!==undefined)merged.latency_ms=event.latency_ms;
      }else if(field==='perception'){
        const nextText=event.text??(base.perception_text+(event.delta??''));
        if(nextText.length>=base.perception_text.length)merged.perception_text=nextText;
        if(event.display_text)merged.display_perception_text=event.display_text;
        merged.streaming_field=event.done?null:'perception';
      }else if(field==='thinking'){
        const nextText=event.text??(base.thinking_text+(event.delta??''));
        if(nextText.length>=base.thinking_text.length)merged.thinking_text=nextText;
        if(event.display_text)merged.display_thinking_text=event.display_text;
        merged.streaming_field=event.done?null:'thinking';
      }else if(field==='output'){
        const nextText=event.text??(base.output_text+(event.delta??''));
        if(nextText.length>=base.output_text.length)merged.output_text=nextText;
        if(event.display_text)merged.display_output_text=event.display_text;
        merged.streaming_field=event.done?null:'output';
      }else if(field==='tone'){
        const curTone=base.reply_tone??'';
        const nextText=event.text??(curTone+(event.delta??''));
        if(nextText.length>=curTone.length)merged.reply_tone=nextText;
        if(event.display_text)merged.display_reply_tone=event.display_text;
        merged.streaming_field=event.done?null:'tone';
      }
      byCycle.set(cycleId,merged);
      if(!order.includes(cycleId))order.unshift(cycleId);
    }else if(event.kind==='emotion.perceived'){
      if(existing?.stage==='executed'||existing?.stage==='completed')continue;
      const present=Boolean(event.person_present);
      const merged:FaceEmotionRecord={
        cycle_id:cycleId,
        robot_id:snapshot.robot_id,
        room_id:snapshot.room_id,
        ts_ms:Math.max(existing?.ts_ms??0,event.ts_ms??Date.now()),
        person_present:present,
        people_count:event.people_count??existing?.people_count??0,
        source:event.source??existing?.source??'unknown',
        subject:event.subject??existing?.subject??null,
        display_subject:event.display_subject??existing?.display_subject??null,
        raw_expression:event.raw_expression??existing?.raw_expression??null,
        emotion:event.emotion??existing?.emotion??'neutral',
        emotion_label:event.emotion_label??existing?.emotion_label??(present?'平静自然':'无人画面'),
        emoji:event.emoji??existing?.emoji??(present?'😌':'👀'),
        intensity:event.intensity??existing?.intensity??'moderate',
        intensity_label:event.intensity_label??existing?.intensity_label??(present?'明显':'无'),
        confidence:event.confidence??existing?.confidence??null,
        has_image:event.has_image??existing?.has_image??false,
        frame_age_ms:event.frame_age_ms??existing?.frame_age_ms??null,
        frame_url:event.frame_url!==undefined?event.frame_url:(existing?.frame_url??null),
        frame_ts_ms:event.frame_ts_ms!==undefined?event.frame_ts_ms:(existing?.frame_ts_ms??null),
        face_info:evFace,
        decision_detail:evDec,
        llm_detail:evLlm,
        perception_text:event.perception_text||existing?.perception_text||'',
        display_perception_text:event.display_perception_text??existing?.display_perception_text,
        thinking_text:existing?.thinking_text??(present?'':'画面里没有人，保持静候。'),
        display_thinking_text:existing?.display_thinking_text,
        output_mode:existing?.output_mode??'observe',
        output_mode_label:existing?.output_mode_label??(present?'实时思考中':'无人待机'),
        channels:existing?.channels??[],
        output_text:existing?.output_text??(present?'':'无人画面，不输出。'),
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
        gate_reason:existing?.gate_reason??(present?null:'no_person'),
        model:event.model??existing?.model??null,
        decision_model:event.decision_model??existing?.decision_model??evDec?.model??null,
        latency_ms:event.latency_ms??existing?.latency_ms??null,
        stage:existing?.stage??(present?'streaming':'idle'),
        streaming_field:existing?.streaming_field??null,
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
        frame_url:event.frame_url!==undefined?event.frame_url:base.frame_url,
        frame_ts_ms:event.frame_ts_ms!==undefined?event.frame_ts_ms:base.frame_ts_ms,
        face_info:evFace??base.face_info,
        decision_detail:evDec??base.decision_detail,
        llm_detail:evLlm??base.llm_detail,
        perception_text:event.perception_text??base.perception_text,
        display_perception_text:event.display_perception_text??base.display_perception_text,
        thinking_text:event.thinking_text??base.thinking_text,
        display_thinking_text:event.display_thinking_text??base.display_thinking_text,
        output_mode:event.output_mode??base.output_mode,
        output_mode_label:event.output_mode_label??base.output_mode_label,
        channels:Array.isArray(event.channels)?event.channels:base.channels,
        output_text:event.output_text??base.output_text,
        display_output_text:event.display_output_text??base.display_output_text,
        reply_tone:event.reply_tone!==undefined?event.reply_tone:base.reply_tone,
        display_reply_tone:event.display_reply_tone!==undefined?event.display_reply_tone:base.display_reply_tone,
        dialogue_injected:event.dialogue_injected!==undefined?event.dialogue_injected:base.dialogue_injected,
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
        streaming_field:null,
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
