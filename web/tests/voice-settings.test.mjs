import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const source=readFileSync(new URL('../src/voice-settings.tsx',import.meta.url),'utf8');
const workbench=readFileSync(new URL('../src/workbench.tsx',import.meta.url),'utf8');

test('settings integrates voice cloning, persistent Chat selection and preview playback',()=>{
  assert.match(workbench,/<VoiceSettings/);
  assert.match(workbench,/机器人设定/);
  assert.match(source,/\/voices\/clone\?/);
  assert.match(source,/voice_id:voiceId,scope/);
  assert.match(source,/session_epoch:session\.session_epoch/);
  assert.match(source,/generation:session\.generation/);
  assert.match(source,/\.wav,\.mp3,\.m4a/);
  assert.match(source,/15组试听/);
  assert.match(source,/<audio controls preload="none"/);
  assert.match(source,/恢复本 Chat 默认/);
  assert.match(source,/select\(SYSTEM,'chat'\)/);
  assert.match(source,/恢复性格原声/);
  assert.match(source,/active_voice_id===data\.default_voice_id/);
  assert.match(source,/设为机器人默认/);
  // 12-03: the robot default beats the personality's voice, and clearing it says so.
  assert.match(source,/清除机器人默认/);
  assert.doesNotMatch(source,/恢复机器人默认/);
  assert.match(source,/disabled=\{!session\|\|!!busy\|\|data\.robot_voice_id===DEFAULT\}/);
  assert.match(source,/data\.robot_voice_id!==DEFAULT\?'跟随机器人默认'/);
  assert.match(source,/本 Chat 自己选过音色，这里仍用本 Chat 的/);
  assert.match(source,/声纹注册/);
  assert.match(source,/SYSTEM_VOICE_NAME='小安妮声音'/);  // the system default voice is named
  assert.match(source,/<strong>\{SYSTEM_VOICE_NAME\}<\/strong>/);
  assert.match(source,/\/api\/speakers/);
  assert.match(source,/getUserMedia/);
  assert.match(source,/上传音频/);
  assert.match(source,/decodeAudioData/);
  assert.match(source,/所有机器人都会认识这个名字/);
  assert.doesNotMatch(source,/embedding|voiceprint_audio_urls/);
});

test('toolbar always shows the active voice and opens the voice settings',()=>{
  assert.match(workbench,/<ActiveVoiceTag robotId=\{robotId\} session=\{session\} onOpen=\{\(\)=>setPreferenceOpen\(true\)\}/);
  assert.match(source,/export function ActiveVoiceTag/);
  assert.match(source,/当前音色/);
  assert.match(source,/robotPath\(robotId\)\+'\/voices'/);
  assert.match(source,/window\.setInterval\(load,3000\)/);
  assert.match(source,/本会话自选 > 机器人默认 > 性格原声 > 系统默认/);
  assert.match(source,/chat_voice_id!==DEFAULT\?'本会话'/);
  assert.match(source,/aria-haspopup="dialog"/);
});

test('voice preview is separate from Room playback',()=>{
  assert.doesNotMatch(source,/RoomSpeakerPanel|reb_tts|new WebSocket/);
  assert.match(source,/试听独立播放|独立试听/);
});
