import assert from 'node:assert/strict';
import test from 'node:test';
import {innerLifeView} from '../src/inner-life-state.ts';
import {OVERALL_LABEL, realtimeModelChip, shortModelLabel, STATUS_LABEL} from '../src/preflight-state.ts';

test('realtimeModelChip distinguishes normal, degraded and offline states', () => {
  assert.equal(shortModelLabel('qwen-audio-3.1-realtime-plus'), '3.1-plus');
  assert.equal(shortModelLabel('qwen-audio-3.1-realtime-flash'), '3.1-flash');

  const ok = realtimeModelChip({ready: true, state: 'connected', model: 'qwen-audio-3.1-realtime-plus'});
  assert.equal(ok?.label, '3.1-plus');
  assert.equal(ok?.tone, 'ok');

  const degraded = realtimeModelChip({
    ready: true,
    state: 'connected',
    model: 'qwen-audio-3.1-realtime-flash',
    primary_model: 'qwen-audio-3.1-realtime-plus',
    model_degraded: true,
    model_failover: {
      enabled: true, primary_model: 'qwen-audio-3.1-realtime-plus',
      fallback_model: 'qwen-audio-3.1-realtime-flash', active_model: 'qwen-audio-3.1-realtime-flash',
      degraded: true, probing: false, reason: 'quota_exceeded', consecutive_failures: 0,
      downgraded_at_ms: 1000, next_probe_in_s: 120, downgrade_count: 1, recovery_count: 0, probe_failures: 0,
    },
  });
  assert.equal(degraded?.label, '降级 · 3.1-flash');
  assert.equal(degraded?.tone, 'warn');
  assert.match(degraded?.title ?? '', /quota_exceeded/);
  assert.match(degraded?.title ?? '', /120s/);

  assert.equal(realtimeModelChip({ready: false, state: 'not_configured'}), null);
  assert.equal(STATUS_LABEL.warn, '提醒');
  assert.equal(OVERALL_LABEL.blocked, '暂不建议上台');
});

test('innerLifeView formats Alice thoughts, curiosities, attachment and echo mirror', () => {
  const AT = Date.UTC(2026, 11, 11, 2, 30);
  const view = innerLifeView({
    robot_id: 'annie-a', enabled: true, started: true,
    mood: {label: '心情不错', text: '心情不错；精神很好', valence: 0.4, energy: 0.8,
      energy_label: '精神很好', tone: 'happy', reason: '被夸了', reason_ms: AT},
    alice: {
      active: true, model: 'qwen3.8-flash', affect_valence: 0.42,
      thoughts: [{text: '嘴上谦虚一下，其实心里得意着呢', at_ms: AT, spent: false}],
      daily_mind: {
        day_key: '2026-12-11',
        ongoing: ['琢磨大家为什么爱戳我额头'],
        curiosities: [{topic: '咖啡香', hook: '谁带了手冲进来', spent: false}],
      },
      echo: {repeated_starters: [['其实', 2]], recent_count: 4},
      attachment: {person: '张三', bond: 0.62, scar: 0.1, proactive_missed: 0, fact: '和张三很熟'},
      tracked_people: 2, unanswered_proactive: 0,
      stats: {thoughts_generated: 3, thought_failures: 0, stale_thoughts_dropped: 0,
        daily_mind_runs: 1, daily_mind_failures: 0, last_nsv: {key: 'curiosity:1', nsv: 0.45, ts_ms: AT}},
    },
  }, '已同步');
  assert.equal(view.aliceThoughts.length, 1);
  assert.equal(view.aliceThoughts[0].text, '嘴上谦虚一下，其实心里得意着呢');
  assert.deepEqual(view.aliceOngoing, ['琢磨大家为什么爱戳我额头']);
  assert.equal(view.aliceCuriosities[0].topic, '咖啡香');
  assert.match(view.aliceEcho, /「其实」2次/);
  assert.match(view.aliceAttachment, /亲近 62%.*芥蒂 10%/);
  assert.match(view.aliceMeta, /NSV 0\.45/);
});
