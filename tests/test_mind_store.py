"""Owned and legacy facts share SQLite, never a recall audience or a tombstone."""

import asyncio
import json

import pytest
from annie_brain.memory import MemoryService, conversations, now_ms

from tests.test_memory_service import ROBOT, FakeChat, new_service, row, sql

ALICE, BOB = "person:小艾", "person:小白"
SCOPE = (ROBOT, "warm", "chat-1")
TEA = "用户喜欢喝绿茶"
CHAT = "用户今天只想喝绿茶"
SAID = "我喜欢喝绿茶，今天只想喝绿茶"
OPS = [
    {"op": "add", "kind": "semantic", "text": TEA, "said": "喜欢喝绿茶"},
    {"op": "add", "kind": "chat", "text": CHAT, "said": "今天只想喝绿茶"},
]


def spoken(service, n, owner, scope=SCOPE):
    robot, persona, chat = scope
    now = now_ms()
    source = {
        "turn_id": f"t{n}", "robot_id": robot, "room_id": "room", "chat_id": chat,
        "persona_id": persona, "persona_revision": 1, "session_epoch": 1, "generation": 1,
        "user_text": SAID, "turn_source": "user", "input_mode": "text" if owner == "text" else "audio",
        "status": "running", "created_ms": now, "updated_ms": now,
    }
    service.store.create_conversation_turn(source)
    service.store.finish_conversation_turn(robot, f"t{n}", status="completed", updated_ms=now,
                                            memory_owner=owner)
    return {**source, "status": "completed", "memory_owner": owner}


async def learn(service, n, owner, scope=SCOPE):
    source = spoken(service, n, owner, scope)
    await service._consolidate(*scope, [(source["created_ms"], SAID, "")], source)
    return service.consolidations[scope[0]][0]["results"]


def private_memory(tmp_path):
    _, memory = new_service(tmp_path, lambda *_: OPS)
    memory.scoped = True
    return memory


def test_worker_never_recycles_a_private_or_unbound_turn_into_the_other_mode():
    rows = [{**row(n), "memory_owner": owner, "input_mode": "audio"}
            for n, owner in enumerate((ALICE, "text", BOB, "forgotten", None, "", "person:", "invalid"))]
    rows[1]["input_mode"] = "text"
    rows += [{**rows[0], field: 1} for field in ("interrupted", "cancelled")]
    groups = conversations(rows, scoped=True)
    assert [(s["memory_owner"], turns) for _, _, turns, s in groups] == [
        (ALICE, [(0, "你好", "")]), ("text", [(0, "你好", "嗯")]), (BOB, [(0, "你好", "")])]
    assert [s["turn_id"] for *_, s in conversations(rows)] == ["t4"]


@pytest.mark.parametrize(("other", "scope"), [
    (BOB, SCOPE), ("text", SCOPE), (ALICE, (ROBOT, "warm", "chat-2")),
    (ALICE, (ROBOT, "cold", "chat-1")), (ALICE, ("annie-b", "warm", "chat-1")),
])
def test_same_fact_is_independent_in_each_scope_even_after_forgetting(tmp_path, other, scope):
    async def run():
        memory = private_memory(tmp_path)
        fact, chat = await learn(memory, 1, ALICE)
        assert await memory.scoped_recall(*scope, other, "绿茶") == []
        with pytest.raises(KeyError):
            await memory.change(*scope[:2], fact["id"], 1, owner=other, chat=scope[2])
        second, other_chat = await learn(memory, 2, other, scope)
        assert second["result"] == other_chat["result"] == "added"
        assert memory.chat.requests[-1]["已经记得的事"] == []
        assert second["id"] != fact["id"] and other_chat["id"] != chat["id"]
        await memory.change(*SCOPE[:2], fact["id"], 1, owner=ALICE, chat=SCOPE[2])
        assert (await learn(memory, 3, ALICE))[0]["result"] == "blocked"
        assert (await learn(memory, 4, other, scope))[0]["result"] == "known"
        hit, = await memory.scoped_recall(*scope, other, "绿茶", tool=True)
        assert hit["row"]["id"] == second["id"]

    asyncio.run(run())


def test_hits_and_corrections_keep_the_original_owner(tmp_path):
    async def run():
        memory = private_memory(tmp_path)
        fact, _ = await learn(memory, 1, ALICE)
        hits = await memory.scoped_recall(*SCOPE, ALICE, "绿茶")
        assert {h["row"]["text"] for h in hits} == {CHAT, TEA}
        assert "hits" not in next(h["row"] for h in hits if h["row"]["kind"] == "chat")
        hit, = await memory.scoped_recall(*SCOPE, ALICE, "绿茶", tool=True)
        assert (hit["row"]["hits"], hit["row"]["hit_days"]) == (2, 1)
        for kwargs in ({}, {"owner": "forgotten", "chat": SCOPE[2]}, {"owner": ALICE}):
            with pytest.raises(KeyError):
                await memory.change(*SCOPE[:2], fact["id"], 1, source_turn_id="running", **kwargs)
        await memory.change(*SCOPE[:2], fact["id"], 1, "用户喜欢咖啡", source_turn_id="running",
                            owner=ALICE, chat=SCOPE[2])
        changed, = await memory.scoped_recall(*SCOPE, ALICE, "咖啡", tool=True)
        assert (changed["row"]["source_turn_id"], changed["row"]["version"]) == ("t1", 2)
        memory.store.clear_mind_owner(ROBOT, ALICE)
        for owner in (ALICE, "forgotten", None):
            assert await memory.scoped_recall(*SCOPE, owner, "咖啡") == []
        with pytest.raises(KeyError):
            await memory.change(*SCOPE[:2], fact["id"], 2, owner=ALICE, chat=SCOPE[2])

    asyncio.run(run())


@pytest.mark.parametrize("during", ["edit", "unbind", "delete_chat"])
def test_delayed_result_cannot_relearn_after_a_change(tmp_path, during):
    async def run():
        memory = private_memory(tmp_path)
        fact, chat = await learn(memory, 1, ALICE)

        async def complete(_system, user, **_kwargs):
            related, = json.loads(user)["已经记得的事"]
            if during == "edit":
                await memory.change(*SCOPE[:2], fact["id"], 1, "用户改喝咖啡")
                await memory.chat_change(*SCOPE, chat["id"], 1)
            elif during == "unbind":
                memory.store.clear_mind_owner(ROBOT, ALICE)
            else:
                memory.store.delete_conversation(ROBOT, SCOPE[2], SCOPE[1])
            return json.dumps({"ops": [*OPS, {**OPS[0], "op": "update", "id": related["编号"]}]})

        memory.chat.complete = complete
        results = await learn(memory, 2, ALICE)
        assert all(item["result"] == "blocked" for item in results)
        remaining = memory._owned_rows(*SCOPE, ALICE)
        assert [r["text"] for r in remaining] == (["用户改喝咖啡"] if during == "edit" else [])
        assert not await memory.bootstrap(*SCOPE)

    asyncio.run(run())


def test_unquoted_or_assistant_only_text_does_not_become_a_private_fact(tmp_path):
    async def run():
        memory = private_memory(tmp_path)
        memory.chat.plan = lambda *_: [
            {"op": "add", "text": TEA}, {**OPS[1], "said": "爱喝咖啡"}]
        source = spoken(memory, 1, "text")
        await memory._consolidate(*SCOPE, [(source["created_ms"], SAID, "你爱喝咖啡？")], source)
        assert memory._owned_rows(*SCOPE, "text") == []

    asyncio.run(run())


def test_legacy_bootstrap_search_and_consolidation_ignore_private_rows_even_after_chat_delete(tmp_path):
    async def run():
        memory = private_memory(tmp_path)
        fact, _ = await learn(memory, 1, "text")
        spoken(memory, 2, ALICE)
        await memory.put(*SCOPE[:2], "semantic", "older", "用户喝龙井茶", source_turn_id="t2")
        await memory.chat_put(*SCOPE, "older", "用户点了龙井茶", source_turn_id="t2")
        await memory.put(*SCOPE[:2], "semantic", "public", "用户养了一只猫")
        for delete in (False, True):
            if delete:
                memory.store.delete_conversation(ROBOT, SCOPE[2], SCOPE[1])
            legacy = MemoryService(memory.store, FakeChat(lambda *_: OPS), (ROBOT,))
            opening = await legacy.bootstrap(*SCOPE)
            assert "猫" in opening and "茶" not in opening
            assert not await legacy.recall_hint(*SCOPE[:2], "喜欢喝绿茶")
            assert not (await legacy.recall(*SCOPE[:2], "龙井茶"))["evidence"]
            with pytest.raises(KeyError):
                await legacy.change(*SCOPE[:2], fact["id"], 1, "用户喜欢咖啡", source_turn_id="legacy")
        assert [r["result"] for r in await learn(legacy, 3, None)] == ["added", "added"]
        assert all("茶" not in r["内容"] for r in legacy.chat.requests[-1]["已经记得的事"])
        assert sql(memory.store, "SELECT version FROM long_term_memories WHERE id=?", (fact["id"],)) == [(1,)]

    asyncio.run(run())


@pytest.mark.parametrize("unbind", [False, True])
def test_recall_invalidated_during_hit_accounting_is_discarded(tmp_path, monkeypatch, unbind):
    async def run():
        memory = private_memory(tmp_path)
        fact, _ = await learn(memory, 1, ALICE)

        async def during_hit(robot, hits, now):
            assert [hit["row"]["kind"] for hit in hits] == ["semantic"]
            if unbind:
                memory.store.clear_mind_owner(ROBOT, ALICE)
            else:
                await memory.change(*SCOPE[:2], fact["id"], 1)

        monkeypatch.setattr(memory, "_hit", during_hit)
        assert await memory.scoped_recall(*SCOPE, ALICE, "绿茶") == []
        assert not memory.recalls[ROBOT]

    asyncio.run(run())


def test_keyed_put_cannot_move_a_fact_to_another_owner_or_detach_its_source(tmp_path):
    async def run():
        memory = private_memory(tmp_path)
        spoken(memory, 1, ALICE)
        spoken(memory, 2, BOB)
        await memory.put(*SCOPE[:2], "semantic", "drink", TEA, source_turn_id="t1")
        await memory.put(*SCOPE[:2], "semantic", "public", "用户养猫")
        newer = now_ms() + 100
        for key in ("drink", "public"):
            assert await memory.put(*SCOPE[:2], "semantic", key, "用户改喝咖啡",
                                    source_turn_id="t2", source_created_ms=newer) is None
        assert await memory.put(*SCOPE[:2], "semantic", "drink", "用户改喝咖啡",
                                expected_version=1, source_created_ms=newer) is None
        assert [r["text"] for r in memory._owned_rows(*SCOPE, ALICE)] == [TEA]
        assert not memory._owned_rows(*SCOPE, BOB)

    asyncio.run(run())


def test_each_fact_keeps_its_own_source_in_a_multi_turn_batch(tmp_path):
    async def run():
        memory = private_memory(tmp_path)
        first = spoken(memory, 1, ALICE)
        second = spoken(memory, 2, ALICE)
        second["user_text"] = "今天回家很晚。"
        sql(memory.store, "UPDATE conversation_turns SET user_text=? WHERE turn_id='t2'", (second["user_text"],))
        [(persona, chat, turns, source)] = conversations([first, second], scoped=True)
        await memory._consolidate(ROBOT, persona, chat, turns, source)
        rows = memory._owned_rows(*SCOPE, ALICE)
        assert {r["text"] for r in rows} == {TEA, CHAT}
        assert {r["source_turn_id"] for r in rows} == {"t1"}
    asyncio.run(run())
