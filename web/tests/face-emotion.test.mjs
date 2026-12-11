import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {
  actionStatusText,
  buildDisplayMessages,
  channelBadges,
  decisionMatchSummary,
  faceSummaryChips,
  isFaceEmotionEvent,
  mergeRealtimeEmotionEvents,
  pillState,
  speechStatusText,
} from '../src/face-emotion-state.ts';

const web=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');

test('pillState reflects active emotion, idle room, disabled, and SSE live override',()=>{
  const waiting=pillState({enabled:true,state:'waiting'},null,false);
  assert.equal(waiting.label,'等待画面');
  assert.equal(waiting.tone,'warn');

  const disabled=pillState({enabled:false,state:'disabled'},null,false);
  assert.equal(disabled.label,'已关闭');
  assert.equal(disabled.tone,'idle');

  const active=pillState(
    {enabled:true,state:'active',person_present:true,emotion:'happy',emotion_label:'开心微笑',
      emoji:'😊',perception_text:'看到你笑了',output_text:'眨眨眼并打招呼',ts_ms:100},
    null,false,
  );
  assert.equal(active.tone,'good');
  assert.match(active.label,/开心微笑/);
  assert.match(active.title,/识别：看到你笑了/);

  // Newer SSE event supersedes older polling summary immediately
  const live=pillState(
    {enabled:true,state:'waiting',ts_ms:100},
    {seq:1,kind:'emotion.output',robot_id:'annie-a',chat_id:'c',persona_id:'p',
      session_epoch:1,generation:1,ts_ms:200,emotion:'surprised',
      emotion_label:'惊讶意外',emoji:'😮',perception_text:'看你眼睛睁大了',
      output_text:'做惊讶表情并轻声回应'},
    false,
  );
  assert.equal(live.tone,'good');
  assert.match(live.label,/惊讶意外/);
  assert.match(live.title,/输出：做惊讶表情并轻声回应/);
});

test('mergeRealtimeEmotionEvents merges perceived and output stages by cycle_id and updates display messages',()=>{
  const base={
    robot_id:'annie-a',room_id:'roomv2',enabled:true,started:true,person_present:false,
    models:{decision_model:'d3-NVFP4',llm_model:'qwen3.8-flash'},camera:null,
    actions_enabled:true,display_channel:'ws://192.168.1.47:8090/robot/roomv2/reb_display',
    latest:null,history:[],display_messages:[],stats:{},emotions:[],
  };
  const merged=mergeRealtimeEmotionEvents(base,[
    {seq:1,kind:'emotion.perceived',robot_id:'annie-a',chat_id:'c',persona_id:'p',
      session_epoch:1,generation:1,ts_ms:1000,cycle_id:'cy1',person_present:true,people_count:1,
      emotion:'happy',emotion_label:'开心微笑',emoji:'😊',intensity:'moderate',intensity_label:'明显',
      confidence:0.9,has_image:true,perception_text:'看到你嘴角一直带着笑',
      display_perception_text:'看到面前这位朋友嘴角一直带着笑',source:'observations_v1'},
    {seq:2,kind:'emotion.output',robot_id:'annie-a',chat_id:'c',persona_id:'p',
      session_epoch:1,generation:1,ts_ms:1500,cycle_id:'cy1',stage:'completed',
      emotion:'happy',emotion_label:'开心微笑',emoji:'😊',
      thinking_text:'对方心情不错，我眨下眼再说句话。',
      output_mode:'speech_and_action',output_mode_label:'言语 + 动作',
      channels:['speech','action'],output_text:'选择【言语 + 动作】',
      action_script:'wink_left',action_name:'左眼 Wink',action_status:'published_unknown',
      speech_text:'今天碰上啥好事啦？',speech_status:'completed'},
    // Another robot's event must never leak into annie-a
    {seq:3,kind:'emotion.perceived',robot_id:'annie-b',chat_id:'c',persona_id:'p',
      session_epoch:1,generation:1,ts_ms:2000,cycle_id:'cy-b',person_present:true,
      emotion:'sad',emotion_label:'低落难过',emoji:'😔',perception_text:'别的机器人'},
  ],'annie-a');

  assert.equal(merged.history.length,1);
  assert.equal(merged.latest.cycle_id,'cy1');
  assert.equal(merged.latest.speech_text,'今天碰上啥好事啦？');
  assert.equal(merged.display_messages.length,2);
  assert.equal(merged.display_messages[0].data.event,'emotion.perceived');
  assert.equal(merged.display_messages[1].data.event,'emotion.output');
  assert.equal(merged.display_messages[1].data.speech_text,'今天碰上啥好事啦？');
  assert.equal(isFaceEmotionEvent({kind:'emotion.output'}),true);
  assert.equal(isFaceEmotionEvent({kind:'text.delta'}),false);
});

test('channelBadges, status helpers and buildDisplayMessages produce clean labels',()=>{
  assert.equal(channelBadges([]).map(b=>b.label).join(','),'静静陪伴');
  assert.equal(channelBadges(['sound','action']).map(b=>b.label).join('+'),'声音回应+动作表情');
  assert.equal(actionStatusText('published_unknown'),'云端已下发');
  assert.equal(speechStatusText('completed'),'已说完');
  const msgs=buildDisplayMessages({
    cycle_id:'c2',robot_id:'annie-a',room_id:'roomv2',ts_ms:999,
    person_present:false,people_count:0,source:'no_person',emotion:'neutral',
    emotion_label:'无人画面',emoji:'👀',intensity:'subtle',intensity_label:'细微',
    confidence:null,has_image:false,perception_text:'当前画面没有人',
    thinking_text:'待命',output_mode:'observe',output_mode_label:'静静陪伴',
    channels:[],output_text:'暂不触发',
  },'annie-a','roomv2');
  assert.equal(msgs.length,1);
  assert.equal(msgs[0].data.person_present,false);
  assert.equal(msgs[0].data.emotion,null);
  assert.equal(msgs[0].data.intensity,null);
  assert.equal(msgs[0].data.emotion_label,'无人画面');
});

test('faceSummaryChips and decisionMatchSummary surface face info, matched emotion, no-person and errors',()=>{
  const chips=faceSummaryChips({
    cycle_id:'c1',robot_id:'annie-a',room_id:'roomv2',ts_ms:100,
    person_present:true,people_count:1,source:'observations_v1',
    emotion:'happy',emotion_label:'开心微笑',emoji:'😊',intensity:'moderate',intensity_label:'明显',
    confidence:0.89,has_image:true,perception_text:'看到你笑了',thinking_text:'回应一下',
    output_mode:'action',output_mode_label:'动作表情',channels:['action'],output_text:'眨眼',
    face_info:{
      people_count:1,subject:'张三',subject_known:true,identity_confidence:0.72,
      is_gaze_target:true,position:'在我面前',action:'看着我',holding:'手机',raw_expression:'微笑',
    },
  });
  assert.ok(chips.some(c=>c.label==='对象'&&c.value.includes('张三')&&c.value.includes('72%')));
  assert.ok(chips.some(c=>c.label==='视觉原标表情'&&c.value==='微笑'));

  const emptyChips=faceSummaryChips({
    cycle_id:'c0',robot_id:'annie-a',room_id:'roomv2',ts_ms:100,
    person_present:false,people_count:0,source:'livekit_camera',
    emotion:'neutral',emotion_label:'无人画面',emoji:'👀',intensity:'subtle',intensity_label:'无',
    confidence:null,has_image:true,perception_text:'无人',thinking_text:'静候',
    output_mode:'observe',output_mode_label:'无人待机',channels:[],output_text:'不输出',
  });
  assert.equal(emptyChips[0].value,'0 人（画面无人）');

  const matched=decisionMatchSummary({
    cycle_id:'c1',robot_id:'annie-a',room_id:'roomv2',ts_ms:100,person_present:true,
    people_count:1,source:'livekit_camera',emotion:'happy',emotion_label:'开心微笑',emoji:'😊',
    intensity:'moderate',intensity_label:'明显',confidence:0.89,has_image:true,
    perception_text:'',thinking_text:'',output_mode:'action',output_mode_label:'动作',channels:[],output_text:'',
    decision_detail:{
      model:'d3-NVFP4',used_image:true,latency_ms:280,
      has_person:{choice:'yes',confidence:0.95},
      emotion:{choice:'happy',label:'开心微笑',emoji:'😊',confidence:0.89,
        top:[{id:'happy',label:'开心微笑',emoji:'😊',prob:0.89}]},
    },
  });
  assert.equal(matched.status,'matched');
  assert.equal(matched.confidenceText,'89%');
  assert.equal(matched.usedImage,true);
  assert.equal(matched.top.length,1);

  const noPerson=decisionMatchSummary({
    cycle_id:'c2',robot_id:'annie-a',room_id:'roomv2',ts_ms:100,person_present:false,
    people_count:0,source:'livekit_camera',emotion:'neutral',emotion_label:'无人画面',emoji:'👀',
    intensity:'subtle',intensity_label:'无',confidence:null,has_image:true,
    perception_text:'',thinking_text:'',output_mode:'observe',output_mode_label:'无人待机',channels:[],output_text:'',
    decision_detail:{model:'d3-NVFP4',used_image:true,has_person:{choice:'no',confidence:0.93}},
  });
  assert.equal(noPerson.status,'no_person');
  assert.equal(noPerson.confidenceText,'93%');

  const failed=decisionMatchSummary({
    cycle_id:'c3',robot_id:'annie-a',room_id:'roomv2',ts_ms:100,person_present:false,
    people_count:0,source:'livekit_camera',emotion:'neutral',emotion_label:'无人画面',emoji:'👀',
    intensity:'subtle',intensity_label:'无',confidence:null,has_image:true,
    perception_text:'',thinking_text:'',output_mode:'observe',output_mode_label:'无人待机',channels:[],output_text:'',
    decision_detail:{model:'d3-NVFP4',error:'TimeoutError'},
  });
  assert.equal(failed.status,'error');
  assert.match(failed.text,/TimeoutError/);
});

test('streaming emotion.delta merges incrementally without regressing finished cycles and standby pill works',()=>{
  assert.equal(isFaceEmotionEvent({kind:'emotion.delta'}),true);
  const standby=pillState({
    enabled:true,state:'standby',person_present:false,
    routing:{mode:'auto_active',mode_label:'自动切流',stream_key:'livekit:robot-test:camera-a',
      shared_robots:['annie-a','annie-b'],active_robot_id:'annie-a',is_active:false,reason:'head_online'},
  },null,false);
  assert.equal(standby.tone,'idle');
  assert.match(standby.label,/待命 · annie-a/);

  const base={
    robot_id:'annie-a',room_id:'roomv2',enabled:true,started:true,person_present:false,
    models:{decision_model:'d3-NVFP4',llm_model:'qwen3.8-flash'},camera:null,
    actions_enabled:true,display_channel:null,latest:null,history:[],display_messages:[],stats:{},emotions:[],
  };
  const streaming=mergeRealtimeEmotionEvents(base,[
    {seq:1,kind:'emotion.delta',robot_id:'annie-a',chat_id:'c',persona_id:'p',
      session_epoch:1,generation:1,ts_ms:100,cycle_id:'cy-stream',field:'init',
      person_present:true,emotion:'happy',emotion_label:'开心微笑',emoji:'😊',
      frame_url:'/api/robots/annie-a/face-emotion/frame/cy-stream'},
    {seq:2,kind:'emotion.delta',robot_id:'annie-a',chat_id:'c',persona_id:'p',
      session_epoch:1,generation:1,ts_ms:120,cycle_id:'cy-stream',field:'perception',
      delta:'看到你',text:'看到你笑了',done:false},
    {seq:3,kind:'emotion.delta',robot_id:'annie-a',chat_id:'c',persona_id:'p',
      session_epoch:1,generation:1,ts_ms:150,cycle_id:'cy-stream',field:'thinking',
      delta:'点点头',text:'对方很开心，我点点头。',done:false},
    {seq:4,kind:'emotion.delta',robot_id:'annie-a',chat_id:'c',persona_id:'p',
      session_epoch:1,generation:1,ts_ms:180,cycle_id:'cy-stream',field:'output',
      delta:'轻轻点头',text:'轻轻点头回应。',done:true},
    {seq:5,kind:'emotion.delta',robot_id:'annie-a',chat_id:'c',persona_id:'p',
      session_epoch:1,generation:1,ts_ms:200,cycle_id:'cy-stream',field:'tone',
      delta:'轻快带笑',text:'语气轻快带笑，自然接话。',done:true},
  ],'annie-a');
  assert.equal(streaming.latest.stage,'streaming');
  assert.equal(streaming.latest.frame_url,'/api/robots/annie-a/face-emotion/frame/cy-stream');
  assert.equal(streaming.latest.perception_text,'看到你笑了');
  assert.equal(streaming.latest.thinking_text,'对方很开心，我点点头。');
  assert.equal(streaming.latest.output_text,'轻轻点头回应。');
  assert.equal(streaming.latest.reply_tone,'语气轻快带笑，自然接话。');

  // Replaying older emotion.delta on top of an already-executed HTTP snapshot must NOT regress it
  const doneSnap={
    ...base,
    person_present:true,
    latest:{...streaming.latest,stage:'executed',output_mode:'action',output_mode_label:'动作表情'},
    history:[{...streaming.latest,stage:'executed',output_mode:'action',output_mode_label:'动作表情'}],
  };
  const afterReplay=mergeRealtimeEmotionEvents(doneSnap,[
    {seq:2,kind:'emotion.delta',robot_id:'annie-a',chat_id:'c',persona_id:'p',
      session_epoch:1,generation:1,ts_ms:120,cycle_id:'cy-stream',field:'perception',
      delta:'看',text:'看',done:false},
  ],'annie-a');
  assert.equal(afterReplay.latest.stage,'executed');
  assert.equal(afterReplay.latest.perception_text,'看到你笑了');
});

test('workbench retains face emotion SSE events and renders photo, decision match, typewriter and detail view',async()=>{
  const wb=await readFile(path.join(web,'src','workbench.tsx'),'utf8');
  const bar=await readFile(path.join(web,'src','room-observations.tsx'),'utf8');
  const panel=await readFile(path.join(web,'src','face-emotion-panel.tsx'),'utf8');
  assert.match(wb,/isFaceEmotionEvent\(item\)/);
  assert.match(wb,/<FaceEmotionPanel/);
  assert.match(bar,/感知微表情/);
  assert.match(bar,/onOpenFaceEmotion/);
  assert.match(panel,/fe-photo-img/);
  assert.match(panel,/fe-decision-box/);
  assert.match(panel,/fe-type-cursor/);
  assert.match(panel,/fe-routing-banner/);
  assert.match(panel,/fe-tone-box/);
  assert.match(panel,/等会说话语气/);
  assert.match(panel,/查看识别与决策详情/);
});
