import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {
  actionStatusText,
  buildDisplayMessages,
  channelBadges,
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
});

test('workbench retains face emotion SSE events and renders clickable tag and modal',async()=>{
  const wb=await readFile(path.join(web,'src','workbench.tsx'),'utf8');
  const bar=await readFile(path.join(web,'src','room-observations.tsx'),'utf8');
  assert.match(wb,/isFaceEmotionEvent\(item\)/);
  assert.match(wb,/<FaceEmotionPanel/);
  assert.match(bar,/感知微表情/);
  assert.match(bar,/onOpenFaceEmotion/);
});
