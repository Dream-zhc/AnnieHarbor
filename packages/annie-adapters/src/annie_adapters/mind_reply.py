"""The foreground text model owns its HTTP pool and never waits for a background job."""

import asyncio
import math
from collections.abc import AsyncGenerator
from contextlib import aclosing

import httpx

from annie_adapters.dialogue_bench import stream_deltas
from annie_adapters.net import cloud_proxy


class MindReply:
    def __init__(self, url: str, key: str, model: str, *, timeout_s: float = 8.0, transport=None):
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("timeout_s must be finite and positive")
        self.url, self.key, self.model = url, key, model
        self.timeout_s = timeout_s
        self.client = httpx.AsyncClient(
            timeout=timeout_s, trust_env=False, transport=transport,
            proxy=cloud_proxy() if transport is None else None,
        )

    async def stream(self, messages: list[dict]) -> AsyncGenerator[str, None]:
        """Yield provisional text. Callers only commit a turn on clean exhaustion."""
        deadline = asyncio.get_running_loop().time() + self.timeout_s
        chunks = stream_deltas(self.client, self.url, self.key, self.model, messages, thinking=False)
        async with aclosing(chunks):
            while True:
                # Use one deadline for the stream, without cancelling the caller mid-yield.
                async with asyncio.timeout_at(deadline):
                    text = await anext(chunks, None)
                if text is None:
                    return
                yield text

    async def close(self):
        await self.client.aclose()
