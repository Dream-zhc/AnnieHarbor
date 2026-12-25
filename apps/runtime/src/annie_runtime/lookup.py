"""Dual-speed exhibition knowledge-card & background web lookup orchestration.

1. Local booth knowledge cards (``annie_brain.knowledge``): 0ms BM25 lookup, zero cloud calls.
2. Live web lookup (``annie_brain.errand_graph`` + ``annie_adapters.web_search``):
   - Waits up to ``fast_window_ms`` (default 1.2s) for an instant in-turn answer.
   - If still running past the fast window, returns ``searching_in_background`` immediately so
     voice dialogue continues smoothly, and proactively reports back + asks a natural follow-up
     via ``EventService.route(..., kind="lookup.ready")`` once the bounded LangGraph finishes.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from annie_adapters.knowledge_store import KnowledgeStore
from annie_brain.errand_graph import (
    MAX_SECONDS,
    MAX_STEPS,
    build_errand_graph,
    build_proactive_report_prompt,
)
from annie_brain.knowledge import (
    KnowledgeCard,
    KnowledgeIndex,
    load_knowledge_cards,
    validate_card_fields,
)
from annie_brain.memory_index import BEIJING
from annie_core import NormalizedEvent

logger = logging.getLogger(__name__)

IDENTITY_KEYS = ("chat_id", "persona_id", "session_epoch", "generation")
DEFAULT_FAST_WINDOW_MS = 1200
DEFAULT_RESULT_TTL_MS = 60_000
DEFAULT_MAX_RUNNING = 2
MAX_JOB_AGE_SECONDS = 120.0
HISTORY_LIMIT = 24


_MARKET_QUERY_RE = re.compile(
    r"(上证|深证|创业板|科创板|沪深|恒生|A股|股市|大盘|收盘|开盘|金交所|黄金金价|现货黄金|今日金价|股票)",
    re.IGNORECASE,
)


def _beijing_today(now_ms: int) -> str:
    dt = datetime.fromtimestamp(now_ms / 1000, BEIJING)
    weekday = "一二三四五六日"[dt.weekday()]
    return f"{dt.year}年{dt.month}月{dt.day}日 星期{weekday}"


def _weekend_market_hint(query: str, now_ms: int) -> str:
    """Zero-cost local calendar hint when a visitor asks about live stock/gold markets on weekends."""
    dt = datetime.fromtimestamp(now_ms / 1000, BEIJING)
    if dt.weekday() < 5:
        return ""
    if not _MARKET_QUERY_RE.search(str(query or "")):
        return ""
    day_label = "周六" if dt.weekday() == 5 else "周日"
    friday = dt - timedelta(days=dt.weekday() - 4)
    return (
        f"注意：今天是{dt.year}年{dt.month}月{dt.day}日（{day_label}），A股与国内金交所周末休市，没有当日新收盘价；"
        f"最近一个交易日是{friday.year}年{friday.month}月{friday.day}日（周五），绝不可把周六当交易日。"
    )


def _norm_query(text: str) -> str:
    return " ".join(str(text or "").lower().split()).strip()


class LookupService:
    """Manages local exhibition cards and bounded dual-speed background lookups per robot."""

    def __init__(
        self,
        runtime,
        *,
        cards_path: Path | None = None,
        web_search=None,
        web_search_enabled: bool = True,
        fast_window_ms: int = DEFAULT_FAST_WINDOW_MS,
        max_steps: int = MAX_STEPS,
        max_seconds: float = MAX_SECONDS,
        max_running: int = DEFAULT_MAX_RUNNING,
        result_ttl_ms: int = DEFAULT_RESULT_TTL_MS,
        clock=None,
        monotonic=time.monotonic,
    ):
        self.runtime = runtime
        self.cards_path = cards_path
        self.store = KnowledgeStore(runtime.store.path)
        self.web_search = web_search if web_search_enabled else None
        self.web_search_enabled = bool(web_search_enabled and web_search is not None)
        self.fast_window_ms = max(50, int(fast_window_ms))
        self.max_steps = min(MAX_STEPS, max(1, int(max_steps)))
        self.max_seconds = max(3.0, float(max_seconds))
        self.max_running = max(1, int(max_running))
        self.result_ttl_ms = min(60_000, max(5_000, int(result_ttl_ms)))
        self.clock = clock or (lambda: time.time_ns() // 1_000_000)
        self.monotonic = monotonic

        self.cards: list[KnowledgeCard] = []
        self.index = KnowledgeIndex([])
        self.graph = build_errand_graph(
            search_fn=self.web_search.search if self.web_search is not None else None,
            clock=self.monotonic,
        )
        self.history: dict[str, deque[dict]] = {rid: deque(maxlen=HISTORY_LIMIT) for rid in runtime.robots}
        self.active: dict[str, dict] = {}
        self.tasks: set[asyncio.Task] = set()
        self.started = False

    async def start(self):
        await asyncio.to_thread(self.store.initialize)
        if self.cards_path is not None:
            seed_cards = await asyncio.to_thread(load_knowledge_cards, self.cards_path)
            if seed_cards:
                await asyncio.to_thread(self.store.sync_seed_cards, seed_cards)
        await self._reload_cards()
        self.started = True

    async def close(self):
        self.started = False
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
        self.active.clear()
        if self.web_search is not None and hasattr(self.web_search, "close"):
            await self.web_search.close()

    async def _reload_cards(self):
        self.cards = await asyncio.to_thread(self.store.list_cards, include_disabled=True)
        self.index = KnowledgeIndex(self.cards)

    # ---- Exhibition knowledge-card CRUD (workbench + HTTP API) -----------------------
    def list_cards(self) -> list[dict]:
        return [card.to_dict() for card in self.cards]

    def search_local_cards(self, query: str, *, limit: int = 3) -> dict:
        return self.index.search(query, limit=limit)

    async def create_card(self, payload: dict) -> dict:
        card_id = payload.get("card_id") or payload.get("id") or f"card_{uuid4().hex[:10]}"
        existing = await asyncio.to_thread(self.store.get_card, str(card_id))
        if existing is not None:
            raise ValueError(f"knowledge card already exists: {card_id}")
        card = validate_card_fields(
            card_id=card_id,
            title=payload.get("title"),
            category=payload.get("category", "问答"),
            keywords=payload.get("keywords", ()),
            facts=payload.get("facts"),
            follow_up=payload.get("follow_up", ""),
            enabled=payload.get("enabled", True),
            source="user",
        )
        saved = await asyncio.to_thread(self.store.upsert_card, card)
        await self._reload_cards()
        return saved.to_dict()

    async def update_card(self, card_id: str, patch: dict) -> dict:
        existing = await asyncio.to_thread(self.store.get_card, card_id)
        if existing is None:
            raise KeyError(card_id)
        card = validate_card_fields(
            card_id=card_id,
            title=patch["title"] if "title" in patch else existing.title,
            category=patch["category"] if "category" in patch else existing.category,
            keywords=patch["keywords"] if "keywords" in patch else list(existing.keywords),
            facts=patch["facts"] if "facts" in patch else existing.facts,
            follow_up=patch["follow_up"] if "follow_up" in patch else existing.follow_up,
            enabled=patch["enabled"] if "enabled" in patch else existing.enabled,
            source=existing.source,
        )
        saved = await asyncio.to_thread(self.store.upsert_card, card)
        await self._reload_cards()
        return saved.to_dict()

    async def delete_card(self, card_id: str) -> bool:
        deleted = await asyncio.to_thread(self.store.delete_card, card_id)
        if not deleted:
            raise KeyError(card_id)
        await self._reload_cards()
        return True

    # ---- Dual-speed lookup & proactive reporting -------------------------------------
    def has_active(self, robot_id: str) -> bool:
        return any(job["robot_id"] == robot_id and job["state"] == "running" for job in self.active.values())

    @staticmethod
    def _serialize_job(item: dict) -> dict:
        out = {k: v for k, v in item.items() if not k.startswith("_")}
        event_row = item.get("_event_row")
        if isinstance(event_row, dict) and event_row.get("status"):
            out["proactive_status"] = event_row.get("status")
            if event_row.get("turn_id"):
                out["proactive_turn_id"] = event_row.get("turn_id")
        return out

    def snapshot(self, robot_id: str) -> dict:
        identity = self.runtime.session_state(robot_id) if robot_id in self.runtime.robots else {}
        recent = [
            self._serialize_job(item)
            for item in self.history.get(robot_id, ())
            if not identity or all(item.get("identity", {}).get(k) == identity.get(k) for k in IDENTITY_KEYS)
        ]
        running = [
            self._serialize_job(job)
            for job in self.active.values()
            if job["robot_id"] == robot_id and job["state"] == "running"
        ]
        return {
            "enabled": self.started,
            "web_search_enabled": self.web_search_enabled,
            "search_model": getattr(self.web_search, "model", None),
            "fallback_model": getattr(self.web_search, "fallback_model", None),
            "fast_window_ms": self.fast_window_ms,
            "cards_total": len(self.cards),
            "cards_enabled": len(self.index.cards),
            "running": running,
            "recent": recent,
        }

    def _publish(self, robot_id: str, kind: str, **fields):
        client = self.runtime.realtime.get(robot_id)
        if client is not None:
            client.publish(kind, **fields)

    def _same_session(self, robot_id: str, identity: dict) -> bool:
        if robot_id not in self.runtime.robots:
            return False
        current = self.runtime.session_state(robot_id)
        return all(current.get(k) == identity.get(k) for k in IDENTITY_KEYS)

    def _robot_turn_counter(self, robot_id: str) -> int:
        robot = self.runtime.robots.get(robot_id)
        if robot is None:
            return 0
        return len(getattr(robot, "turn_cache", {}) or {})

    async def lookup(
        self,
        robot_id: str,
        query: str,
        *,
        intent: str = "auto",
        expected_identity: dict | None = None,
        context_note: str = "",
    ) -> dict:
        if not self.started or robot_id not in self.runtime.robots:
            raise ValueError("lookup service unavailable")
        clean_q = " ".join(str(query or "").split()).strip()
        if not 1 <= len(clean_q) <= 120:
            raise ValueError("query must be 1..120 characters")
        if intent not in {"auto", "exhibition", "realtime_web"}:
            intent = "auto"

        identity = dict(self.runtime.session_state(robot_id))
        if expected_identity is not None and any(
            identity.get(k) != expected_identity.get(k) for k in IDENTITY_KEYS
        ):
            raise ValueError("stale lookup session")

        started_mono = self.monotonic()
        now_ms = self.clock()
        calendar_hint = _weekend_market_hint(clean_q, now_ms)
        merged_note = "；".join(p for p in (calendar_hint, context_note[:160]) if p)[:240]
        local = self.index.search(clean_q, limit=3)

        # Fast synchronous path 1: high-confidence local exhibition knowledge card (~2ms, 0 cloud calls).
        if local["strong_hit"] and intent != "realtime_web":
            graph_out = await self.graph.ainvoke({
                "query": clean_q,
                "intent": intent,
                "today_text": _beijing_today(now_ms),
                "context_note": merged_note,
                "cards_hits": local["hits"],
                "cards_strong_hit": True,
                "allow_web_search": False,
                "max_steps": 0,
                "max_seconds": self.max_seconds,
                "started_monotonic": started_mono,
            })
            result = graph_out["result"]
            elapsed_ms = max(1, round((self.monotonic() - started_mono) * 1000))
            record = {
                "task_id": uuid4().hex[:12],
                "robot_id": robot_id,
                "identity": identity,
                "query": clean_q,
                "intent": intent,
                "state": "completed",
                "delivery": "sync_card",
                "origin": result["origin"],
                "status": result["status"],
                "as_of": result.get("as_of", ""),
                "fact": result["fact"],
                "sources": result["sources"],
                "follow_up": result["follow_up"],
                "card_ids": result["card_ids"],
                "injection_scrubbed": False,
                "rejected_urls": [],
                "elapsed_ms": elapsed_ms,
                "created_ms": now_ms,
                "completed_ms": self.clock(),
                "proactive_status": None,
            }
            self.history[robot_id].appendleft(record)
            self._publish(
                robot_id, "lookup.completed",
                task_id=record["task_id"], query=clean_q, origin="knowledge_card",
                delivery="sync_card", status=result["status"], elapsed_ms=elapsed_ms,
            )
            return {
                "status": result["status"],
                "origin": "knowledge_card",
                "delivery": "sync_card",
                "task_id": record["task_id"],
                "fact": result["fact"],
                "sources": result["sources"],
                "follow_up": result["follow_up"],
                "card_ids": result["card_ids"],
                "elapsed_ms": elapsed_ms,
            }

        # No strong card hit: if web search is unavailable, return weak card or explicit unavailable.
        if not self.web_search_enabled:
            if local["hits"] and intent != "realtime_web":
                top = local["hits"][0]["card"]
                return {
                    "status": "found",
                    "origin": "knowledge_card",
                    "delivery": "sync_card",
                    "fact": top["facts"][:260],
                    "sources": [{"title": f"展厅知识卡：{top['title']}", "url": ""}],
                    "follow_up": top.get("follow_up") or "",
                    "card_ids": [top["card_id"]],
                    "elapsed_ms": max(1, round((self.monotonic() - started_mono) * 1000)),
                }
            offline_payload = {
                "status": "unavailable",
                "origin": "none",
                "delivery": "sync_none",
                "query": clean_q,
                "fact": "",
                "sources": [],
                "follow_up": "",
                "reason": "web_search_disabled",
                "note": (
                    f"{calendar_hint} 眼下未联网，先自然点明周末休市及最近交易日日期，再坦白现在没联网查不到收盘数字；"
                    "绝不空口承诺连上网会自动补查，严禁说「去财经网站/股票软件看看」这类推走用户的话，也别提系统或开关。"
                    if calendar_hint
                    else "眼下未联网，直说现在没联网查不到最新消息，绝不空口承诺会自动补查，严禁说「去某某网站/软件看看」把人推走，也别提系统或开关。"
                ),
            }
            if calendar_hint:
                offline_payload["calendar_note"] = calendar_hint
            return offline_payload

        # Reuse an identical in-flight lookup for the same session.
        norm_q = _norm_query(clean_q)
        existing_job = next(
            (
                job for job in self.active.values()
                if job["robot_id"] == robot_id
                and job["state"] == "running"
                and job["norm_query"] == norm_q
                and all(job["identity"].get(k) == identity.get(k) for k in IDENTITY_KEYS)
            ),
            None,
        )
        if existing_job is not None:
            return await self._await_fast_window(existing_job)

        running_total = sum(1 for job in self.active.values() if job["state"] == "running")
        if running_total >= self.max_running:
            return {
                "status": "busy",
                "origin": "none",
                "delivery": "sync_none",
                "query": clean_q,
                "fact": "",
                "reason": "too_many_running_lookups",
            }

        task_id = uuid4().hex[:12]
        job = {
            "task_id": task_id,
            "robot_id": robot_id,
            "identity": identity,
            "query": clean_q,
            "norm_query": norm_q,
            "intent": intent,
            "state": "running",
            "delivery": "pending",
            "origin": "web_search",
            "status": "running",
            "as_of": _beijing_today(now_ms),
            "fact": "",
            "sources": [],
            "follow_up": "",
            "card_ids": [],
            "injection_scrubbed": False,
            "rejected_urls": [],
            "started_mono": started_mono,
            "created_ms": now_ms,
            "completed_ms": None,
            "elapsed_ms": None,
            "claimed": False,
            "fast_waiters": 0,
            "proactive_status": None,
            "turn_counter_at_start": self._robot_turn_counter(robot_id),
            "_done_event": asyncio.Event(),
            "_event_row": None,
            "_result": None,
            "_task": None,
        }
        self.active[task_id] = job
        self.history[robot_id].appendleft(job)
        self._publish(robot_id, "lookup.started", task_id=task_id, query=clean_q, intent=intent)

        bg_task = asyncio.create_task(
            self._run_background_job(job, local, merged_note),
            name=f"lookup:{robot_id}:{task_id}",
        )
        job["_task"] = bg_task
        self.tasks.add(bg_task)
        bg_task.add_done_callback(self.tasks.discard)

        return await self._await_fast_window(job)

    async def _await_fast_window(self, job: dict) -> dict:
        done_event: asyncio.Event | None = job.get("_done_event")
        if done_event is None:
            return {"status": "error", "task_id": job["task_id"], "query": job["query"]}
        job["fast_waiters"] = int(job.get("fast_waiters") or 0) + 1
        try:
            try:
                await asyncio.wait_for(done_event.wait(), timeout=self.fast_window_ms / 1000.0)
            except asyncio.TimeoutError:
                job["delivery"] = "async_proactive"
                return {
                    "status": "searching_in_background",
                    "origin": "web_search",
                    "delivery": "async_proactive",
                    "task_id": job["task_id"],
                    "query": job["query"],
                    "note": "正在联网核查，先按当前性格简短随口应下继续聊（不提后台、工具或系统），查完后会让你主动开口告诉对方。",
                }
            # Single-owner handoff: claim synchronous delivery within the fast window.
            if not job["claimed"]:
                job["claimed"] = True
                job["delivery"] = "sync_web"
                result = job["_result"] or {}
                self._publish(
                    job["robot_id"], "lookup.completed",
                    task_id=job["task_id"], query=job["query"], origin=job["origin"],
                    delivery="sync_web", status=job["status"], elapsed_ms=job["elapsed_ms"],
                )
                return {
                    "status": result.get("status", job["status"]),
                    "origin": result.get("origin", job["origin"]),
                    "delivery": "sync_web",
                    "task_id": job["task_id"],
                    "fact": result.get("fact", ""),
                    "sources": result.get("sources", []),
                    "follow_up": result.get("follow_up", ""),
                    "elapsed_ms": job["elapsed_ms"],
                }
            return {
                "status": "searching_in_background",
                "origin": "web_search",
                "delivery": "async_proactive",
                "task_id": job["task_id"],
                "query": job["query"],
                "note": "正在联网核查，查完马上主动告诉你（不提后台、工具或系统）。",
            }
        finally:
            job["fast_waiters"] = max(0, int(job.get("fast_waiters") or 1) - 1)
            # Handle the exact-tick edge where background finished just as the fast window timed out.
            if job["fast_waiters"] == 0 and job["state"] == "completed" and not job["claimed"]:
                self._dispatch_proactive(job)

    def _dispatch_proactive(self, job: dict) -> None:
        if job["claimed"]:
            return
        job["claimed"] = True
        job["delivery"] = "async_proactive"
        robot_id = job["robot_id"]
        task_id = job["task_id"]
        result = job.get("_result") or {}
        elapsed_s = max(0.001, float(job.get("elapsed_ms") or 1) / 1000.0)

        if not self.started:
            job["proactive_status"] = "dropped:stopped"
            return
        if elapsed_s > MAX_JOB_AGE_SECONDS:
            job["proactive_status"] = "expired"
            return
        if not self._same_session(robot_id, job["identity"]):
            job["proactive_status"] = "stale_session"
            self._publish(robot_id, "lookup.stale", task_id=task_id, query=job["query"])
            return

        events = getattr(self.runtime, "events", None)
        if events is None:
            job["proactive_status"] = "no_event_service"
            return

        topic_shifted = self._robot_turn_counter(robot_id) > job["turn_counter_at_start"]
        prompt = build_proactive_report_prompt(
            result,
            query=job["query"],
            elapsed_seconds=elapsed_s,
            topic_shifted=topic_shifted,
            persona_id=str(job["identity"].get("persona_id") or ""),
        )
        now_ms = self.clock()
        row = events.route(
            robot_id,
            NormalizedEvent(
                kind="lookup.ready",
                source="lookup",
                payload={"prompt": prompt, "task_id": task_id, "query": job["query"]},
                ts_ms=now_ms,
                ttl_ms=self.result_ttl_ms,
            ),
            f"lookup:{robot_id}",
        )
        job["_event_row"] = row
        job["proactive_status"] = row.get("status")
        self._publish(
            robot_id, "lookup.proactive_queued",
            task_id=task_id, query=job["query"], origin=job["origin"],
            status=job["status"], event_status=row.get("status"),
            elapsed_ms=job["elapsed_ms"],
        )

    async def _run_background_job(self, job: dict, local: dict, context_note: str) -> dict:
        robot_id = job["robot_id"]
        task_id = job["task_id"]
        try:
            graph_out = await self.graph.ainvoke({
                "query": job["query"],
                "intent": job["intent"],
                "today_text": _beijing_today(job["created_ms"]),
                "context_note": context_note[:240],
                "cards_hits": local["hits"],
                "cards_strong_hit": False,
                "allow_web_search": True,
                "max_steps": self.max_steps,
                "max_seconds": self.max_seconds,
                "started_monotonic": job["started_mono"],
            })
            result = graph_out["result"]
        except asyncio.CancelledError:
            job["state"] = "cancelled"
            job["status"] = "cancelled"
            self.active.pop(task_id, None)
            raise
        except Exception as exc:
            logger.warning("lookup graph failed robot=%s task=%s", robot_id, task_id, exc_info=True)
            result = {
                "status": "error",
                "origin": "web_search",
                "query": job["query"],
                "as_of": _beijing_today(job["created_ms"]),
                "fact": "",
                "sources": [],
                "follow_up": "",
                "card_ids": [],
                "injection_scrubbed": False,
                "rejected_urls": [],
                "steps": 0,
                "search_calls": 0,
                "reason": type(exc).__name__,
            }

        elapsed_s = max(0.001, self.monotonic() - job["started_mono"])
        job["elapsed_ms"] = round(elapsed_s * 1000)
        job["completed_ms"] = self.clock()
        job["origin"] = result.get("origin", "web_search")
        job["status"] = result.get("status", "not_found")
        job["as_of"] = result.get("as_of", job.get("as_of", ""))
        job["fact"] = result.get("fact", "")
        job["sources"] = result.get("sources", [])
        job["follow_up"] = result.get("follow_up", "")
        job["card_ids"] = result.get("card_ids", [])
        job["injection_scrubbed"] = bool(result.get("injection_scrubbed"))
        job["rejected_urls"] = list(result.get("rejected_urls") or [])
        job["_result"] = result
        job["state"] = "completed"
        self.active.pop(task_id, None)

        # Wake any fast-window waiter; only dispatch proactively when no fast waiter owns the result.
        job["_done_event"].set()
        if int(job.get("fast_waiters") or 0) == 0 and not job["claimed"]:
            self._dispatch_proactive(job)
        return result
