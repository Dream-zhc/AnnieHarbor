"""A separate connection pool for optional, preemptible background requests."""

import httpx

from annie_adapters.dialogue_bench import stream_deltas
from annie_adapters.net import cloud_proxy


class MindBackground:
    def __init__(self, url, key, model, *, transport=None):
        self.url, self.key, self.model = url, key, model
        self.client = httpx.AsyncClient(
            trust_env=False, transport=transport, proxy=cloud_proxy() if transport is None else None,
            timeout=15, limits=httpx.Limits(max_connections=1, max_keepalive_connections=1))

    async def complete(self, messages, *, thinking):
        chunks = stream_deltas(self.client, self.url, self.key, self.model, messages,
                               thinking=thinking, max_tokens=1024, temperature=0.2, json_object=not thinking)
        return "".join([piece async for piece in chunks])

    async def close(self):
        await self.client.aclose()
