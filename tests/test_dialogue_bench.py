"""No network. Exercise provider framing, fail-closed samples and visible-text timing."""

import asyncio
import json

import httpx
import pytest
from annie_adapters import dialogue_bench as bench

MESSAGES = [
    {"role": "system", "content": "只说出口的话。"},
    {"role": "user", "content": "在吗？"},
    {"role": "assistant", "content": "在。"},
    {"role": "user", "content": "猜猜我是谁。"},
]


def _choice(text=None, reason=None, **extra):
    return {"choices": [{"finish_reason": reason, "delta": {"content": text, **extra}}]}


def _http(monkeypatch, events, thinking=True):
    clock = [0]
    monkeypatch.setattr(bench, "perf_counter", lambda: clock[0])

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b": heartbeat\n\n"
            for event in events:
                clock[0] += 0.1
                data = event if isinstance(event, str) else json.dumps(event, ensure_ascii=False)
                packet = f"data: {data}\r\n\r\n".encode()
                yield packet[:-5]
                yield packet[-5:]

    def respond(request):
        assert request.headers["Authorization"] == "Bearer fake"
        assert json.loads(request.content) == {
            "messages": MESSAGES, "model": "test", "stream": True, "enable_thinking": thinking,
            "max_tokens": 800, "temperature": 0.7,
        }
        return httpx.Response(200, stream=Stream())

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            return await bench.stream_text(
                client, "https://local.invalid/chat", "fake", "test", MESSAGES, thinking=thinking)

    return asyncio.run(run())


@pytest.mark.parametrize("thinking", [True, False])
def test_only_visible_text_counts(monkeypatch, thinking):
    events = [_choice(reasoning_content="不应保存"), _choice("  "), _choice("不"),
              _choice("猜。", "stop"), {"choices": [], "usage": {}}, "[DONE]"]
    assert _http(monkeypatch, events, thinking) == {"text": "不猜。", "first_ms": 300, "total_ms": 600}


@pytest.mark.parametrize("model", ["kimi-k3.1-pro", "kimi/kimi-k3.1-pro-highspeed"])
def test_kimi_omits_temperature(model):
    seen = {}

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield ("data: " + json.dumps(_choice("好。", "stop")) + "\n\ndata: [DONE]\n\n").encode()

    def respond(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, stream=Stream())

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            return await bench.stream_text(client, "https://local.invalid/chat", "fake", model, MESSAGES)

    assert asyncio.run(run())["text"] == "好。"
    assert "temperature" not in seen["body"] and seen["body"]["enable_thinking"] is False


@pytest.mark.parametrize("events", [
    [_choice("没说完", "length"), "[DONE]"],
    [_choice("没说完", "stop")],
    [_choice("没说完"), "[DONE]"],
    [_choice(" ", "stop", reasoning_content="不应保存"), "[DONE]"],
    [_choice("开头"), {"error": {"message": "不应保存"}}],
    [_choice("开头", tool_calls=[{}]), "[DONE]"],
    ["坏数据"],
])
def test_no_partial_or_failed_results(monkeypatch, events):
    with pytest.raises((ValueError, RuntimeError)) as exc:
        _http(monkeypatch, events)
    assert "不应保存" not in str(exc.value)


def _realtime(monkeypatch, events):
    recorded = []
    clock = [0]
    monkeypatch.setattr(bench, "perf_counter", lambda: clock[0])

    class Socket:
        async def open(self):
            clock[0] += 5

        async def send(self, event):
            recorded.append(event)

        async def recv(self):
            clock[0] += 0.1
            return events.pop(0)

        async def close(self):
            recorded.append("closed")

    monkeypatch.setattr(bench, "QwenRealtimeSocket", lambda url, key: Socket())
    try:
        return asyncio.run(bench.stream_realtime("wss://local.invalid", "fake", MESSAGES)), recorded
    finally:
        assert recorded[-1] == "closed"


def test_realtime_replays_history_without_tools_or_socket_setup_time(monkeypatch):
    result, recorded = _realtime(monkeypatch, [
        {"type": "session.updated"},
        {"type": "response.text.delta", "delta": " "},
        {"type": "response.text.delta", "delta": "不猜。"},
        {"type": "response.done", "response": {"status": "completed"}},
    ])
    assert result == {"text": "不猜。", "first_ms": 200, "total_ms": 300}
    assert not recorded[0]["session"].get("tools")
    assert recorded[0]["session"]["instructions"] == MESSAGES[0]["content"]
    assert [event["item"]["content"][0]["type"] for event in recorded[1:4]] == [
        "input_text", "output_text", "input_text"]
    assert [event["item"]["content"][0]["text"] for event in recorded[1:4]] == [
        message["content"] for message in MESSAGES[1:]]
    assert recorded[-2] == {"type": "response.create", "response": {"modalities": ["text"]}}


@pytest.mark.parametrize("event", [
    {"type": "response.done", "response": {"status": "incomplete"}},
    {"type": "response.function_call_arguments.done"},
    {"type": "error"},
])
def test_realtime_never_counts_failed_streams(monkeypatch, event):
    with pytest.raises((ValueError, RuntimeError)):
        _realtime(monkeypatch, [{"type": "session.updated"},
                                {"type": "response.text.delta", "delta": "没说完"}, event])
