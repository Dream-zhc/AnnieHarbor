"""Shared chat stream and text-only benchmark transports. The caller sets a deadline."""

import json
from collections.abc import AsyncGenerator
from time import perf_counter

import httpx
from websockets.exceptions import WebSocketException

from annie_adapters.realtime import QwenRealtimeSocket, session_update


class _Reply:
    def __init__(self):
        self.parts = []
        self.first_ms = None
        self.start = perf_counter()

    def elapsed_ms(self):
        return round((perf_counter() - self.start) * 1000)

    def add(self, text):
        if not isinstance(text, str):
            raise ValueError("invalid text delta")
        if self.first_ms is None and text.strip():
            self.first_ms = self.elapsed_ms()
        self.parts.append(text)

    def result(self):
        if self.first_ms is None:
            raise ValueError("empty reply")
        return {"text": "".join(self.parts).strip(), "first_ms": self.first_ms,
                "total_ms": self.elapsed_ms()}


async def stream_text(client: httpx.AsyncClient, url: str, key: str, model: str,
                      messages: list[dict], *, thinking: bool = False,
                      max_tokens: int = 800, temperature: float = 0.7) -> dict:
    """Time the HTTP request through the final SSE marker. Count only visible content."""
    reply = _Reply()
    async for text in stream_deltas(client, url, key, model, messages, thinking=thinking,
                                    max_tokens=max_tokens, temperature=temperature):
        reply.add(text)
    return reply.result()


async def stream_deltas(client: httpx.AsyncClient, url: str, key: str, model: str,
                        messages: list[dict], *, thinking: bool = False,
                        max_tokens: int = 800, temperature: float | None = 0.7,
                        json_object: bool = False) -> AsyncGenerator[str, None]:
    """Yield visible deltas only. A turn succeeds only after both stop and [DONE]."""
    body = {"model": model, "messages": messages, "stream": True,
            "enable_thinking": thinking, "max_tokens": max_tokens}
    # DashScope Kimi endpoints reject a non-default temperature with HTTP 400.
    if temperature is not None and not model.lower().startswith(("kimi-", "kimi/")):
        body["temperature"] = temperature
    headers = {"Authorization": f"Bearer {key}"}
    if json_object:
        body["response_format"] = {"type": "json_object"}
    stopped = False
    visible = False
    async with client.stream("POST", url, headers=headers, json=body) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                if not stopped:
                    raise ValueError("missing finish_reason")
                if not visible:
                    raise ValueError("empty reply")
                return
            event = json.loads(data)
            if (not isinstance(event, dict) or event.get("error")
                    or not isinstance(event.get("choices"), list)):
                raise RuntimeError("chat stream error")
            if not event["choices"] and "usage" in event:
                continue
            if stopped or len(event["choices"]) != 1:
                raise ValueError("unexpected completion count")
            choice = event["choices"][0]
            if not isinstance(choice, dict):
                raise ValueError("invalid chat choice")
            delta = choice.get("delta") or {}
            if not isinstance(delta, dict):
                raise ValueError("invalid chat delta")
            if delta.get("tool_calls") or delta.get("function_call"):
                raise ValueError("unexpected tool call")
            finish = choice.get("finish_reason")
            if finish is not None:
                if finish != "stop":
                    raise ValueError("incomplete chat reply")
                stopped = True
            text = delta.get("content")
            if text is not None:
                if not isinstance(text, str):
                    raise ValueError("invalid text delta")
                if text and (visible or text.strip()):
                    visible = True
                    yield text
    raise ValueError("truncated chat stream")


async def stream_realtime(url: str, key: str, messages: list[dict]) -> dict:
    """Replay a fixed conversation in a fresh session. Time response.create to response.done."""
    if messages[0]["role"] != "system" or messages[-1]["role"] != "user":
        raise ValueError("expected instructions, history and a user turn")
    update = session_update(messages[0]["content"])
    update["session"].pop("tools", None)  # Even preview_action is outside this benchmark.
    socket = QwenRealtimeSocket(url, key)
    try:
        await socket.open()
        await socket.send(update)
        while True:
            event = await socket.recv()
            if event["type"] == "session.updated":
                break
            if event["type"] == "error":
                raise RuntimeError("realtime session error")
        for message in messages[1:]:
            role = message["role"]
            kind = {"user": "input_text", "assistant": "output_text"}[role]
            await socket.send({"type": "conversation.item.create", "item": {
                "type": "message", "role": role,
                "content": [{"type": kind, "text": message["content"]}]}})
        reply = _Reply()
        await socket.send({"type": "response.create", "response": {"modalities": ["text"]}})
        while True:
            event = await socket.recv()
            kind = event["type"]
            if kind == "response.text.delta":
                reply.add(event["delta"])
            elif kind == "response.done":
                response = event["response"]
                if response["status"] != "completed":
                    raise ValueError("incomplete realtime reply")
                if any(item.get("type") == "function_call" for item in response.get("output", [])):
                    raise ValueError("unexpected tool call")
                return reply.result()
            elif kind.startswith("response.function_call"):
                raise ValueError("unexpected tool call")
            elif kind == "error":
                raise RuntimeError("realtime stream error")
    except WebSocketException as exc:
        raise ConnectionError("realtime transport failed") from exc
    finally:
        await socket.close()


async def score_replies(client: httpx.AsyncClient, url: str, key: str, model: str,
                        system: str, user: str) -> dict:
    """One anonymous panel. Kimi K3 accepts JSON mode with its default temperature."""
    response = await client.post(
        url, headers={"Authorization": f"Bearer {key}"},
        json={"model": model, "max_tokens": 1500, "enable_thinking": False,
              "response_format": {"type": "json_object"},
              "messages": [{"role": "system", "content": system},
                           {"role": "user", "content": user}]},
    )
    response.raise_for_status()
    choice = response.json()["choices"][0]
    if choice["finish_reason"] != "stop":
        raise ValueError("incomplete judge response")
    return json.loads(choice["message"]["content"])
