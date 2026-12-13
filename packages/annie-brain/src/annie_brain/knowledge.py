"""Pure local exhibition knowledge-card retrieval (BM25 + Chinese bigrams, 0 cloud calls).

Reuses ``annie_brain.memory_index.terms`` so booth资料 lookups return in a few
milliseconds with zero network latency. No HTTP, SQLite, Room or SDK dependencies.
"""

from __future__ import annotations

import math
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from annie_brain.memory_index import K1, B, terms

CARD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
TITLE_MAX_CHARS = 60
CATEGORY_MAX_CHARS = 24
FACTS_MAX_CHARS = 400
FOLLOW_UP_MAX_CHARS = 80
KEYWORD_MAX_CHARS = 32
MAX_KEYWORDS = 16
MAX_CARDS = 200

DEFAULT_MIN_SCORE = 0.65
STRONG_HIT_SCORE = 1.45

_STOP_TERMS = frozenset({
    "怎么", "什么", "多少", "哪里", "哪些", "可以", "有没有", "怎么样", "样的",
    "一下", "一个", "这个", "那个", "现在", "今天", "你们", "我们", "这里",
    "那里", "就是", "还是", "或者", "如果", "时候", "比较", "一下吗", "是不是",
    "请问", "帮我", "告诉", "知道", "一下呢",
})


@dataclass(frozen=True)
class KnowledgeCard:
    card_id: str
    title: str
    category: str
    keywords: tuple[str, ...]
    facts: str
    follow_up: str = ""
    enabled: bool = True
    source: str = "config"
    updated_ms: int = 0

    def to_dict(self) -> dict:
        return {
            "card_id": self.card_id,
            "title": self.title,
            "category": self.category,
            "keywords": list(self.keywords),
            "facts": self.facts,
            "follow_up": self.follow_up,
            "enabled": self.enabled,
            "source": self.source,
            "updated_ms": self.updated_ms,
        }


def _clean_line(value: object, *, limit: int, field_name: str, required: bool = False) -> str:
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = " ".join(value.split()).strip()
    else:
        raise ValueError(f"{field_name} must be a string")
    if required and not text:
        raise ValueError(f"{field_name} must not be blank")
    if len(text) > limit:
        raise ValueError(f"{field_name} exceeds {limit} characters")
    return text


def validate_card_fields(
    *,
    card_id: object,
    title: object,
    category: object = "问答",
    keywords: object = (),
    facts: object,
    follow_up: object = "",
    enabled: object = True,
    source: str = "user",
    updated_ms: int = 0,
) -> KnowledgeCard:
    cid = _clean_line(card_id, limit=64, field_name="card_id", required=True)
    if not CARD_ID_RE.fullmatch(cid):
        raise ValueError("card_id must match [A-Za-z0-9][A-Za-z0-9_-]{0,63}")
    clean_title = _clean_line(title, limit=TITLE_MAX_CHARS, field_name="title", required=True)
    clean_cat = _clean_line(category or "问答", limit=CATEGORY_MAX_CHARS, field_name="category", required=True)
    clean_facts = _clean_line(facts, limit=FACTS_MAX_CHARS, field_name="facts", required=True)
    clean_follow = _clean_line(follow_up, limit=FOLLOW_UP_MAX_CHARS, field_name="follow_up", required=False)
    if type(enabled) is not bool:
        raise ValueError("enabled must be a boolean")
    if isinstance(keywords, str):
        raw_kw = [part.strip() for part in re.split(r"[,，、;；\n]+", keywords) if part.strip()]
    elif isinstance(keywords, (list, tuple)):
        raw_kw = list(keywords)
    else:
        raise ValueError("keywords must be a list of strings")
    dedup_kw: list[str] = []
    for item in raw_kw[:MAX_KEYWORDS]:
        kw = _clean_line(item, limit=KEYWORD_MAX_CHARS, field_name="keyword", required=False)
        if kw and kw not in dedup_kw:
            dedup_kw.append(kw)
    return KnowledgeCard(
        card_id=cid,
        title=clean_title,
        category=clean_cat,
        keywords=tuple(dedup_kw),
        facts=clean_facts,
        follow_up=clean_follow,
        enabled=enabled,
        source=source if source in {"config", "user"} else "user",
        updated_ms=int(updated_ms or 0),
    )


def load_knowledge_cards(path: Path) -> list[KnowledgeCard]:
    """Load validated exhibition cards from ``config/knowledge_cards.toml``."""
    if not path.is_file():
        return []
    with path.open("rb") as stream:
        raw = tomllib.load(stream)
    items = raw.get("cards", [])
    if not isinstance(items, list):
        raise ValueError("knowledge_cards.toml must define [[cards]]")
    cards: list[KnowledgeCard] = []
    seen: set[str] = set()
    for item in items[:MAX_CARDS]:
        if not isinstance(item, dict):
            raise ValueError("each knowledge card must be a table")
        card = validate_card_fields(
            card_id=item.get("id") or item.get("card_id"),
            title=item.get("title"),
            category=item.get("category", "问答"),
            keywords=item.get("keywords", ()),
            facts=item.get("facts"),
            follow_up=item.get("follow_up", ""),
            enabled=item.get("enabled", True),
            source="config",
        )
        if card.card_id in seen:
            raise ValueError(f"duplicate knowledge card id: {card.card_id}")
        seen.add(card.card_id)
        cards.append(card)
    return cards


def _norm_sub(text: str) -> str:
    return re.sub(r"[\s，,。！？!?、：:；;“”\"'（）()【】\[\]]+", "", str(text or "").lower())


class KnowledgeIndex:
    """Weighted BM25 + exact-keyword matcher over enabled exhibition knowledge cards."""

    def __init__(self, cards: list[KnowledgeCard] | tuple[KnowledgeCard, ...]):
        self.cards = [card for card in cards if card.enabled]
        self.docs: list[tuple[KnowledgeCard, dict[str, float], set[str], float]] = []
        self.df: dict[str, int] = {}
        for card in self.cards:
            weighted: dict[str, float] = {}
            header_tokens: set[str] = set()
            for text, weight, is_header in (
                (card.title, 2.4, True),
                (" ".join(card.keywords), 2.8, True),
                (card.category, 1.2, True),
                (card.facts, 0.9, False),
            ):
                for token in terms(text):
                    if token in _STOP_TERMS:
                        continue
                    weighted[token] = weighted.get(token, 0.0) + weight
                    if is_header and len(token) > 1:
                        header_tokens.add(token)
            for token in weighted:
                self.df[token] = self.df.get(token, 0) + 1
            length = sum(weighted.values()) or 1.0
            self.docs.append((card, weighted, header_tokens, length))
        self.average = sum(doc[3] for doc in self.docs) / (len(self.docs) or 1)

    def search(self, query: str, *, limit: int = 3, min_score: float = DEFAULT_MIN_SCORE) -> dict:
        clean_q = str(query or "").strip()
        if not clean_q or not self.docs:
            return {"hits": [], "strong_hit": False}
        q_norm = _norm_sub(clean_q)
        q_words = {w for w in terms(clean_q) if w not in _STOP_TERMS}
        q_non_single_total = sum(1 for w in q_words if len(w) > 1)
        total = len(self.docs)
        hits = []
        for card, counts, header_tokens, length in self.docs:
            score = 0.0
            why: list[tuple[float, str]] = []
            header_hits = 0
            for word in q_words:
                freq = counts.get(word)
                if not freq:
                    continue
                seen = self.df.get(word, 0)
                idf = math.log(1 + (total - seen + 0.5) / (seen + 0.5))
                scale = 0.15 if len(word) == 1 else 1.0
                part = scale * idf * freq * (K1 + 1) / (freq + K1 * (1 - B + B * length / self.average))
                score += part
                why.append((part, word))
                if len(word) > 1 and word in header_tokens:
                    header_hits += 1
            # Exact title or keyword containment bonus for crisp exhibition queries.
            exact_hits: list[str] = []
            title_norm = _norm_sub(card.title)
            if len(title_norm) >= 2 and (title_norm in q_norm or (len(q_norm) >= 2 and q_norm in title_norm)):
                exact_hits.append(card.title)
                score += 2.0
            for kw in card.keywords:
                kw_norm = _norm_sub(kw)
                if len(kw_norm) >= 2 and (kw_norm in q_norm or (len(q_norm) >= 3 and q_norm in kw_norm)):
                    exact_hits.append(kw)
                    score += 1.6
            distinct_non_single = sum(1 for _p, w in why if len(w) > 1)
            # Single-character coincidences alone must never trigger a booth card hit.
            if not exact_hits and distinct_non_single == 0:
                continue
            if score < min_score:
                continue
            shown = [item for item in why if len(item[1]) > 1] or why
            matched_terms = [w for _p, w in sorted(shown, reverse=True)[:4]]
            for ex in exact_hits[:2]:
                if ex not in matched_terms:
                    matched_terms.insert(0, ex)
            coverage = distinct_non_single / max(1, q_non_single_total)
            strong = bool(exact_hits) or (
                score >= STRONG_HIT_SCORE
                and distinct_non_single >= 2
                and (header_hits >= 1 or (distinct_non_single >= 3 and coverage >= 0.35))
            )
            hits.append({
                "card": card.to_dict(),
                "score": round(score, 3),
                "matched": matched_terms[:4],
                "exact": bool(exact_hits),
                "strong": strong,
            })
        hits.sort(key=lambda item: (-int(item["strong"]), -item["score"], item["card"]["card_id"]))
        top = hits[:max(1, limit)]
        return {
            "hits": top,
            "strong_hit": bool(top and top[0]["strong"]),
        }


def search_cards(
    cards: list[KnowledgeCard] | tuple[KnowledgeCard, ...],
    query: str,
    *,
    limit: int = 3,
    min_score: float = DEFAULT_MIN_SCORE,
) -> dict:
    return KnowledgeIndex(cards).search(query, limit=limit, min_score=min_score)
