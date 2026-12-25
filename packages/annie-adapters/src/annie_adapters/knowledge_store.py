"""SQLite persistence for exhibition knowledge cards (reuses harbor SQLite database)."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from annie_brain.knowledge import KnowledgeCard


class KnowledgeStore:
    def __init__(self, path: Path):
        self.path = path

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path, timeout=5) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS knowledge_cards (
                card_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                keywords_json TEXT NOT NULL,
                facts TEXT NOT NULL,
                follow_up TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                source TEXT NOT NULL DEFAULT 'user',
                deleted INTEGER NOT NULL DEFAULT 0,
                updated_ms INTEGER NOT NULL
            )""")

    def sync_seed_cards(self, cards: list[KnowledgeCard]):
        """Insert config seed cards that have never been seen before (respects edits & deletes)."""
        if not cards:
            return
        now_ms = time.time_ns() // 1_000_000
        with sqlite3.connect(self.path, timeout=5) as db:
            for card in cards:
                db.execute(
                    """INSERT OR IGNORE INTO knowledge_cards
                       (card_id, title, category, keywords_json, facts, follow_up,
                        enabled, source, deleted, updated_ms)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 'config', 0, ?)""",
                    (
                        card.card_id,
                        card.title,
                        card.category,
                        json.dumps(list(card.keywords), ensure_ascii=False),
                        card.facts,
                        card.follow_up,
                        1 if card.enabled else 0,
                        now_ms,
                    ),
                )

    @staticmethod
    def _decode(row) -> KnowledgeCard:
        return KnowledgeCard(
            card_id=row[0],
            title=row[1],
            category=row[2],
            keywords=tuple(json.loads(row[3] or "[]")),
            facts=row[4],
            follow_up=row[5] or "",
            enabled=bool(row[6]),
            source=row[7] or "user",
            updated_ms=int(row[8] or 0),
        )

    def list_cards(self, *, include_disabled: bool = True) -> list[KnowledgeCard]:
        with sqlite3.connect(self.path, timeout=5) as db:
            sql = (
                "SELECT card_id, title, category, keywords_json, facts, follow_up, "
                "enabled, source, updated_ms FROM knowledge_cards WHERE deleted = 0"
            )
            if not include_disabled:
                sql += " AND enabled = 1"
            sql += " ORDER BY updated_ms DESC, card_id ASC"
            return [self._decode(row) for row in db.execute(sql).fetchall()]

    def get_card(self, card_id: str) -> KnowledgeCard | None:
        with sqlite3.connect(self.path, timeout=5) as db:
            row = db.execute(
                """SELECT card_id, title, category, keywords_json, facts, follow_up,
                          enabled, source, updated_ms
                   FROM knowledge_cards WHERE card_id = ? AND deleted = 0""",
                (card_id,),
            ).fetchone()
            return self._decode(row) if row is not None else None

    def upsert_card(self, card: KnowledgeCard) -> KnowledgeCard:
        now_ms = time.time_ns() // 1_000_000
        saved = KnowledgeCard(
            card_id=card.card_id,
            title=card.title,
            category=card.category,
            keywords=card.keywords,
            facts=card.facts,
            follow_up=card.follow_up,
            enabled=card.enabled,
            source=card.source,
            updated_ms=now_ms,
        )
        with sqlite3.connect(self.path, timeout=5) as db:
            db.execute(
                """INSERT INTO knowledge_cards
                   (card_id, title, category, keywords_json, facts, follow_up,
                    enabled, source, deleted, updated_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                   ON CONFLICT(card_id) DO UPDATE SET
                     title = excluded.title,
                     category = excluded.category,
                     keywords_json = excluded.keywords_json,
                     facts = excluded.facts,
                     follow_up = excluded.follow_up,
                     enabled = excluded.enabled,
                     source = excluded.source,
                     deleted = 0,
                     updated_ms = excluded.updated_ms""",
                (
                    saved.card_id,
                    saved.title,
                    saved.category,
                    json.dumps(list(saved.keywords), ensure_ascii=False),
                    saved.facts,
                    saved.follow_up,
                    1 if saved.enabled else 0,
                    saved.source,
                    saved.updated_ms,
                ),
            )
        return saved

    def delete_card(self, card_id: str) -> bool:
        now_ms = time.time_ns() // 1_000_000
        with sqlite3.connect(self.path, timeout=5) as db:
            cur = db.execute(
                "UPDATE knowledge_cards SET deleted = 1, updated_ms = ? WHERE card_id = ? AND deleted = 0",
                (now_ms, card_id),
            )
            return cur.rowcount > 0
