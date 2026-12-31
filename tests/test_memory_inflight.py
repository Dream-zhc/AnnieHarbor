"""A correction or deletion can land while SQLite, the consolidator or Realtime is waiting."""

import asyncio
import json
import threading

import pytest
from annie_brain.memory import now_ms

from tests.test_companion_tools import make_runtime
from tests.test_memory_service import ROBOT, new_service, say

TEA = "用户喜欢喝茶"
COFFEE = "用户改喝咖啡"


async def seed(memory):
    return await memory.put(ROBOT, "warm", "semantic", "drink", TEA,
                            source_turn_id="t0", source_created_ms=now_ms() - 10_000)


def test_invalidated_index_build_never_returns_old_rows(tmp_path, monkeypatch):
    async def run():
        _, memory = new_service(tmp_path)
        ident, version = await seed(memory)
        build = memory._build_index
        loop = asyncio.get_running_loop()
        started, release = asyncio.Event(), threading.Event()

        def delayed(*args):
            entry = build(*args)
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
            return entry

        monkeypatch.setattr(memory, "_build_index", delayed)
        pending = asyncio.create_task(memory._index(ROBOT, "warm"))
        try:
            await asyncio.wait_for(started.wait(), 2)
            await memory.change(ROBOT, "warm", ident, version, COFFEE)
        finally:
            release.set()
        index = await pending
        assert [row["text"] for row in index["live_rows"]] == [COFFEE]

    asyncio.run(run())


@pytest.mark.parametrize("tool", [False, True])
def test_forget_between_search_and_delivery_discards_hits(tmp_path, monkeypatch, tool):
    async def run():
        _, memory = new_service(tmp_path)
        ident, version = await seed(memory)

        async def during_hit(*_args):
            await memory.change(ROBOT, "warm", ident, version)

        monkeypatch.setattr(memory, "_hit", during_hit)
        if tool:
            assert (await memory.recall(ROBOT, "warm", "喝茶"))["evidence"] == []
        else:
            assert await memory.recall_hint(ROBOT, "warm", "喝茶") == ""

    asyncio.run(run())


@pytest.mark.parametrize("op", ["update", "outdated"])
@pytest.mark.parametrize("edit", ["forget", "correct", "new_version"])
def test_late_consolidation_cannot_recreate_a_changed_target(tmp_path, monkeypatch, op, edit):
    async def run():
        store, memory = new_service(tmp_path)
        ident, version = await seed(memory)
        now = now_ms()
        said = "我爱喝茶，也养猫"
        say(store, 2, said, now)

        async def complete(_system, user, **_kwargs):
            old, = json.loads(user)["已经记得的事"]
            if edit == "new_version":
                await memory.put(ROBOT, "warm", "semantic", "drink", COFFEE,
                                 source_turn_id="t1", source_created_ms=now - 1)
            else:
                await memory.change(ROBOT, "warm", ident, version, COFFEE if edit == "correct" else None)
            return json.dumps({"ops": [
                {"op": op, "id": old["编号"], "kind": "semantic",
                 "text": "用户平时爱喝茶", "said": "爱喝茶"},
                {"op": op, "id": old["编号"], "kind": "chat",
                 "text": "用户只想喝茶", "said": "爱喝茶"},
                {"op": "add", "kind": "semantic", "text": "用户养猫", "said": "养猫"},
            ]})

        monkeypatch.setattr(memory.chat, "complete", complete)
        await memory._consolidate(ROBOT, "warm", "chat-1", [(now, said, "")],
                                  {"turn_id": "t2", "created_ms": now})
        results = memory.consolidations[ROBOT][0]["results"]
        assert [item["result"] for item in results] == ["blocked", "added", "blocked"]
        assert await memory.chat_list(ROBOT, "warm", "chat-1") == []
        texts = {row["text"] for row in await memory.list(ROBOT, "warm")}
        assert texts == ({"用户养猫"} if edit == "forget" else {COFFEE, "用户养猫"})

    asyncio.run(run())


def test_stale_add_cannot_reintroduce_a_corrected_fact_or_merge_over_a_newer_one(tmp_path, monkeypatch):
    async def run():
        _, memory = new_service(tmp_path)
        ident, version = await seed(memory)
        now = now_ms()
        await memory.put(ROBOT, "warm", "semantic", "fruit", "用户喜欢吃苹果",
                         source_turn_id="t2", source_created_ms=now + 1000)

        async def complete(*_args, **_kwargs):
            await memory.change(ROBOT, "warm", ident, version, COFFEE)
            return json.dumps({"ops": [
                {"op": "add", "kind": "semantic", "text": TEA, "said": "喝茶"},
                {"op": "add", "kind": "semantic", "text": "用户不喜欢吃苹果", "said": "不喜欢吃苹果"},
            ]})

        monkeypatch.setattr(memory.chat, "complete", complete)
        await memory._consolidate(ROBOT, "warm", "chat-1", [(now, "我喜欢喝茶，不喜欢吃苹果", "")],
                                  {"turn_id": "t1", "created_ms": now})
        assert {row["text"] for row in await memory.list(ROBOT, "warm")} == {COFFEE, "用户喜欢吃苹果"}

    asyncio.run(run())


def test_blocked_replacement_does_not_retire_an_active_fact(tmp_path):
    async def run():
        _, memory = new_service(tmp_path)
        await seed(memory)
        ident, version = await memory.put(ROBOT, "warm", "semantic", "coffee", COFFEE)
        await memory.change(ROBOT, "warm", ident, version)
        memory.chat.plan = lambda _, aliases: [
            {"op": "outdated", "id": aliases[TEA], "text": COFFEE, "said": "改喝咖啡"}]
        now = now_ms()
        await memory._consolidate(ROBOT, "warm", "chat-1", [(now, "我不喝茶，改喝咖啡了", "")],
                                  {"turn_id": "t1", "created_ms": now})
        assert [row["text"] for row in await memory.list(ROBOT, "warm")] == [TEA]

    asyncio.run(run())


@pytest.mark.parametrize("invalidation", ["change", "next_turn"])
def test_late_realtime_hint_cannot_survive_invalidation_or_seed_the_next_session(
        tmp_path, monkeypatch, invalidation):
    async def run():
        runtime = make_runtime(tmp_path, memory=True)
        client = runtime.realtime["a"]
        started, release = asyncio.Event(), asyncio.Event()
        previous = []

        async def delayed(_robot, _persona, text, before):
            previous.append(before)
            if text != TEA:
                return text
            started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                await release.wait()  # A provider can still finish after cancellation.
            return text

        monkeypatch.setattr(runtime.memory, "recall_hint", delayed)
        client._recall_soon("t1", TEA)
        pending = client._recall_task
        await asyncio.wait_for(started.wait(), 2)
        if invalidation == "change":
            client.memory_changed()
        else:
            client._recall_soon("t2", COFFEE)
            await client._recall_task
        release.set()
        await pending
        if invalidation == "change":
            assert client._memory_recall == ""
            client._recall_soon("t2", COFFEE)
            await client._recall_task
        assert client._memory_recall == COFFEE
        client._last_reply_text = "你爱喝哪种咖啡？"
        await client._stop_memory_task()
        client._recall_soon("t3", "然后呢")
        await client._recall_task
        assert previous[-1] == ""

    asyncio.run(run())
