"""One JSON chat completion over DashScope's compatible API.

Used for her diary line (annie_brain.inner_life), memory consolidation and the
conversation recap (annie_brain.memory). Prompts and parsing live there; this
module only sends them. Never on the reply path.
"""

import json

import httpx

from annie_adapters.net import cloud_proxy

DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"


class DiarySummarizer:
    supports_images = True

    def __init__(self, key: str, *, model="qwen3.8-flash", base_url=DEFAULT_BASE_URL,
                 timeout_ms=4000, max_connections=1, client=None):
        self.key, self.model = key, model
        self.url = base_url.rstrip("/") + "/chat/completions"
        limit = max(1, int(max_connections))
        self.client = client or httpx.AsyncClient(
            timeout=timeout_ms / 1000, trust_env=False, proxy=cloud_proxy(),
            limits=httpx.Limits(max_connections=limit, max_keepalive_connections=limit))
        self.owns_client = client is None

    @staticmethod
    def _user_content(user: str, images: list[str] | tuple[str, ...] | None):
        if not images:
            return user
        return [
            *({"type": "image_url", "image_url": {"url": url}} for url in images if url),
            {"type": "text", "text": user},
        ]

    async def complete(self, system: str, user: str, *, max_tokens=240,
                       images: list[str] | tuple[str, ...] | None = None) -> str:
        body = {"model": self.model, "temperature": 0.2, "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": self._user_content(user, images)}]}
        if self.model.startswith("qwen3"):
            body["enable_thinking"] = False
        response = await self.client.post(self.url, json=body,
                                          headers={"Authorization": f"Bearer {self.key}"})
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]

    async def stream_complete(self, system: str, user: str, *, max_tokens=240,
                              temperature=0.35, json_mode=False,
                              images: list[str] | tuple[str, ...] | None = None):
        """Stream text deltas from DashScope's OpenAI-compatible chat completions API."""
        body = {
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": self._user_content(user, images)},
            ],
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if self.model.startswith("qwen3"):
            body["enable_thinking"] = False
        headers = {"Authorization": f"Bearer {self.key}"}
        async with self.client.stream("POST", self.url, json=body, headers=headers) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                text = line.strip()
                if not text or not text.startswith("data:"):
                    continue
                payload = text[5:].strip()
                if not payload or payload == "[DONE]":
                    continue
                try:
                    chunk = json.loads(payload)
                except ValueError:
                    continue
                choices = chunk.get("choices") or ()
                if not choices:
                    continue
                delta = (choices[0].get("delta") or {}).get("content")
                if isinstance(delta, str) and delta:
                    yield delta

    async def close(self):
        if self.owns_client:
            await self.client.aclose()
