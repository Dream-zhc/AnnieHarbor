import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { deliveryLabel, lookupSummaryBadge } from '../src/knowledge-state.ts';

test('lookupSummaryBadge reflects disabled, running, web and local-only modes truthfully', () => {
  assert.deepEqual(lookupSummaryBadge(null), { text: '未开启', tone: 'off' });
  assert.deepEqual(
    lookupSummaryBadge({
      enabled: true, web_search_enabled: true, cards_total: 5, cards_enabled: 5,
      running: [{ task_id: 't1', query: '新闻', state: 'running', delivery: 'pending', origin: 'web_search', status: 'running', fact: '', sources: [], elapsed_ms: null }],
      recent: [],
    }),
    { text: '查证中 1', tone: 'busy' },
  );
  assert.deepEqual(
    lookupSummaryBadge({ enabled: true, web_search_enabled: true, cards_total: 5, cards_enabled: 4, running: [], recent: [] }),
    { text: '4张卡·联网', tone: 'ok' },
  );
  assert.deepEqual(
    lookupSummaryBadge({ enabled: true, web_search_enabled: false, cards_total: 5, cards_enabled: 5, running: [], recent: [] }),
    { text: '5张卡·本地', tone: 'ok' },
  );
});

test('deliveryLabel distinguishes local card, fast window, async proactive report, and stale session', () => {
  const base = { task_id: '1', query: 'q', origin: 'web_search', status: 'found', fact: 'f', sources: [], elapsed_ms: 100 };
  assert.equal(deliveryLabel({ ...base, state: 'completed', delivery: 'sync_card' }).label, '本地卡直答');
  assert.equal(deliveryLabel({ ...base, state: 'completed', delivery: 'sync_web' }).label, '快窗直答');
  assert.equal(deliveryLabel({ ...base, state: 'completed', delivery: 'async_proactive', proactive_status: 'waiting' }).label, '查完主动回报');
  assert.equal(deliveryLabel({ ...base, state: 'completed', delivery: 'async_proactive', proactive_status: 'submitted_unknown' }).label, '已主动回报');
  assert.equal(deliveryLabel({ ...base, state: 'completed', delivery: 'async_proactive', proactive_status: 'stale_session' }).label, '已过期/切会话');
  assert.equal(deliveryLabel({ ...base, state: 'running', delivery: 'pending' }).label, '后台查证中');
});

test('KnowledgePanel is mounted in workbench HUD after audio-debug-panel without altering layout order', () => {
  const src = readFileSync(new URL('../src/workbench.tsx', import.meta.url), 'utf8');
  const hud = src.slice(src.indexOf('<aside className="inspector cockpit-hud"'));
  assert.ok(hud.includes('<KnowledgePanel'));
  assert.ok(hud.indexOf('audio-debug-panel') < hud.indexOf('<KnowledgePanel'));
});
