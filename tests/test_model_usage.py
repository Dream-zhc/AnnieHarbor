"""Usage counts are from the provider. Offline only, including missing and interrupted streams."""

import asyncio
import json
import logging

import httpx
import pytest
from annie_adapters.addressee import AddresseeJudge
from annie_adapters.chat_stream import ChatStream


def test_one_private_usage_row_per_request(caplog):
    caplog.set_level(logging.INFO, logger="annie.usage")
    usage = {"prompt_tokens": 1080, "prompt_tokens_details": {"cached_tokens": 900},
             "completion_tokens": 43, "irrelevant": "private-field"}

    def reply(request):
        body = json.loads(request.content)
        if body.get("stream"):
            assert body["stream_options"] == {"include_usage": True}
            chunks = [{"id": "stub-42", "choices": [{"delta": {"content": "private-reply"}}]},
                      {"id": "stub-42", "choices": [], "usage": usage}]
            return httpx.Response(200, text="".join(f"data: {json.dumps(c)}\n\n" for c in chunks)
                                  + "data: [DONE]\n\n")
        return httpx.Response(200, headers={"x-request-id": "stub-43"}, json={
            "choices": [{"message": {"content": '{"to":"robot"}'}}],
            "usage": {"prompt_tokens": 32, "completion_tokens": 0}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            stream = ChatStream("private-key", model="test", client=client)
            assert [v async for v in stream.stream([{"content": "private-message"}])] == ["private-reply"]
            judge = AddresseeJudge("private-key", client=client)
            assert await judge.judge("private-message", "private-message") == ("robot", None)
    asyncio.run(run())
    rows = [r.getMessage() for r in caplog.records if r.name == "annie.usage"]
    assert len(rows) == 2 and "private-" not in str(rows)
    assert "source=speaking" in rows[0] and "request_id=stub-42 input=1080 cached=900 output=43" in rows[0]
    assert "source=addressee" in rows[1] and "request_id=stub-43 input=32 cached=? output=0" in rows[1]


@pytest.mark.parametrize("status", [200, 400])
def test_a_partial_stream_or_billing_error_is_not_reported_as_free(caplog, status):
    caplog.set_level(logging.INFO, logger="annie.usage")

    async def run():
        def reply(request):
            if status == 400:
                return httpx.Response(400, json={"error": {"code": "Arrearage"}})
            return httpx.Response(200, text='data: {"id":"partial","choices":[{"delta":{"content":"ok"}}]}\n\n')
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            stream = ChatStream("private-key", model="test", client=client).stream([])
            if status == 400:
                with pytest.raises(RuntimeError, match="Arrearage"):
                    await anext(stream)
            else:
                assert await anext(stream) == "ok"
                await stream.aclose()
    asyncio.run(run())
    rows = [r.getMessage() for r in caplog.records if r.name == "annie.usage"]
    assert len(rows) == 1 and f"status={status}" in rows[0] and "input=? cached=? output=?" in rows[0]
