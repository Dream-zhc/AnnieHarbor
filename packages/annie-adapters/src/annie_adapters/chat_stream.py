"""Streaming chat completions over DashScope's compatible API: the text model that writes what she says.

Only the wire: the prompt and its parsing live in annie_brain.saying. One warm connection is kept,
because its handshake would otherwise sit in front of her first word.
"""

import json

import httpx

from annie_adapters.model_usage import record_usage
from annie_adapters.net import cloud_proxy

DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"


class ChatStream:
    def __init__(self, key: str, *, model: str, base_url=DEFAULT_BASE_URL, temperature=0.7,
                 max_tokens=400, timeout_s=8.0, thinking_budget=0, client=None):
        if not key or not model:
            raise ValueError("the speaking model needs a key and a model name")
        self.key, self.model = key, model
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.temperature, self.max_tokens = temperature, max_tokens
        self.thinking_budget = thinking_budget  # tokens to reason with before the first word; 0: none
        # Direct like every Aliyun call (annie_adapters.net). Several thoughts may overlap while
        # the user is still talking, and the pool must not make the last one queue.
        self.client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_s, connect=3.0), trust_env=False, proxy=cloud_proxy(),
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8, keepalive_expiry=90))
        self.owns_client = client is None

    async def warm(self):
        """Have a connection open before it is needed."""
        await self.client.get(self.url.rsplit("/", 2)[0] + "/models",
                              headers={"Authorization": f"Bearer {self.key}"})

    async def stream(self, messages, *, thinking_budget=None):
        """Text as it is written, without the reasoning. Raises on any HTTP error: the caller has
        something else to say."""
        budget = self.thinking_budget if thinking_budget is None else thinking_budget
        body = {"model": self.model, "messages": messages, "stream": True,
                "stream_options": {"include_usage": True},
                "max_tokens": self.max_tokens + budget, "enable_thinking": bool(budget)}
        if budget:
            body["thinking_budget"] = budget
        if not self.model.startswith(("kimi-", "kimi/")):  # Bailian's Kimi refuses one with HTTP 400
            body["temperature"] = self.temperature
        request_id = usage = None
        status = "no_response"
        try:
            async with self.client.stream("POST", self.url, json=body,
                                          headers={"Authorization": f"Bearer {self.key}"}) as response:
                status = response.status_code
                request_id = response.headers.get("x-request-id")
                if status != 200:
                    raise RuntimeError(f"HTTP {status}: {_reason(await response.aread())}")
                async for line in response.aiter_lines():
                    if not line.startswith("data:") or line.endswith("[DONE]"):
                        continue
                    packet = json.loads(line[5:])
                    request_id = request_id or packet.get("id")
                    usage = packet.get("usage") or usage
                    for choice in packet.get("choices") or ():
                        delta = (choice.get("delta") or {}).get("content")
                        if delta:
                            yield delta
        finally:
            record_usage("speaking", self.model, status, request_id, usage)

    async def close(self):
        if self.owns_client:
            await self.client.aclose()


def _reason(raw):
    """The provider's error code, never its echo of the request."""
    try:
        error = json.loads(raw).get("error") or {}
        return str(error.get("code") or error.get("type") or "unknown")[:60]
    except (ValueError, AttributeError):
        return "unreadable"
