import test from 'node:test';
import assert from 'node:assert/strict';
import {authorLabel,replyNotes} from '../src/reply-author.ts';

const at=(kind,turn_id,more={})=>({kind,turn_id,...more});

test('每句回复标出真正说话的模型、首字耗时和她心里的那一句',()=>{
  const notes=replyNotes([
    at('llm.request_started','t1',{model:'qwen-audio-3.1-realtime-flash'}),
    at('thought',null,{mood:'心疼',text:'还没轮到她说',early:true}),
    at('reply.author','t1',{model:'qwen4-max'}),
    at('thought','t1',{mood:'心疼',text:'一晚没睡',early:false}),
    at('turn.done','t1',{first_text_ms:2890}),
    at('text.delta','t2',{delta:'哎'}),
  ]);
  assert.deepEqual(notes.get('t1'),{model:'qwen4-max',mood:'心疼',thought:'一晚没睡',firstTextMs:2890});
  assert.equal(notes.size,1);
});

test('事件乱序到达时，也以说出口的那一位为准',()=>{
  const notes=replyNotes([at('reply.author','t1',{model:'deepseek-v4.1-flash-1214'}),
    at('llm.request_started','t1',{model:'qwen-audio-3.1-realtime-flash'})]);
  assert.equal(notes.get('t1').model,'deepseek-v4.1-flash-1214');
});

test('名字写得让人看得懂，想过再说的单独标明',()=>{
  assert.equal(authorLabel('qwen4-max','qwen4-max'),'Qwen4-Max（想过再说）');
  assert.equal(authorLabel('qwen4-max'),'Qwen4-Max');
  assert.equal(authorLabel('deepseek-v4.1-flash-1214','qwen4-max'),'DeepSeek Flash');
  assert.equal(authorLabel('qwen-audio-3.1-realtime-flash','qwen4-max'),'Realtime');
  assert.equal(authorLabel('kimi-k3.1-pro'),'kimi-k3.1-pro');
});
