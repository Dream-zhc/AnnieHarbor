export type KnowledgeCard = {
  card_id: string;
  title: string;
  category: string;
  keywords: string[];
  facts: string;
  follow_up: string;
  enabled: boolean;
  source: 'config' | 'user' | string;
  updated_ms: number;
};

export type KnowledgeSearchHit = {
  card: KnowledgeCard;
  score: number;
  matched: string[];
  exact: boolean;
  strong: boolean;
};

export type KnowledgeCardsSnapshot = {
  enabled: boolean;
  web_search_enabled?: boolean;
  search_model?: string | null;
  cards: KnowledgeCard[];
  search?: { hits: KnowledgeSearchHit[]; strong_hit: boolean } | null;
};

export type LookupSource = { title: string; url: string };

export type LookupRecord = {
  task_id: string;
  query: string;
  intent?: string;
  state: 'running' | 'completed' | 'cancelled' | string;
  delivery: 'sync_card' | 'sync_web' | 'async_proactive' | 'sync_none' | 'pending' | string;
  origin: 'knowledge_card' | 'web_search' | 'none' | string;
  status: string;
  fact: string;
  sources: LookupSource[];
  follow_up?: string;
  elapsed_ms: number | null;
  proactive_status?: string | null;
};

export type RobotLookupSnapshot = {
  enabled: boolean;
  web_search_enabled: boolean;
  search_model?: string | null;
  fallback_model?: string | null;
  fast_window_ms?: number;
  cards_total: number;
  cards_enabled: number;
  running: LookupRecord[];
  recent: LookupRecord[];
};

export function lookupSummaryBadge(snap: RobotLookupSnapshot | null): { text: string; tone: 'ok' | 'busy' | 'off' } {
  if (!snap || !snap.enabled) return { text: '未开启', tone: 'off' };
  if (snap.running.length > 0) return { text: `查证中 ${snap.running.length}`, tone: 'busy' };
  const mode = snap.web_search_enabled ? '联网' : '本地';
  return { text: `${snap.cards_enabled}张卡·${mode}`, tone: 'ok' };
}

export function deliveryLabel(item: LookupRecord): { label: string; tone: 'card' | 'fast' | 'async' | 'warn' } {
  if (item.state === 'running') return { label: '后台查证中', tone: 'async' };
  if (item.delivery === 'sync_card') return { label: '本地卡直答', tone: 'card' };
  if (item.delivery === 'sync_web') return { label: '快窗直答', tone: 'fast' };
  if (item.delivery === 'async_proactive') {
    if (
      item.proactive_status === 'stale_session' ||
      item.proactive_status === 'expired' ||
      item.proactive_status === 'dropped' ||
      item.proactive_status === 'failed'
    ) {
      return { label: '已过期/切会话', tone: 'warn' };
    }
    if (item.proactive_status === 'submitted_unknown' || item.proactive_status === 'submitted') {
      return { label: '已主动回报', tone: 'async' };
    }
    return { label: '查完主动回报', tone: 'async' };
  }
  if (item.status === 'unavailable' || item.status === 'error') return { label: '未查到', tone: 'warn' };
  return { label: item.status || '已完成', tone: 'card' };
}
