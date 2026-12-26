import json

import httpx
import pytest
import respx

from app.sarvam.client import (
    EMBED_PREFIX,
    OutOfCreditsError,
    RateLimitedError,
    SarvamAuthError,
    SarvamClient,
    SarvamError,
    _map_error,
    _parse_chat,
    _strip_code_fence,
    _with_retries,
)


def test_parse_chat_tool_calls():
    resp = {
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "gmail_search", "arguments": '{"query": "from:razorpay"}'},
                        }
                    ],
                },
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }
    r = _parse_chat(resp)
    assert r.finish_reason == "tool_calls"
    assert r.tool_calls[0].name == "gmail_search"
    assert r.tool_calls[0].arguments == {"query": "from:razorpay"}
    msg = r.assistant_message()
    assert msg["tool_calls"][0]["function"]["arguments"] == '{"query": "from:razorpay"}'


def test_parse_chat_invalid_tool_arguments_kept():
    resp = {
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "content": "",
                    "tool_calls": [{"id": "c", "function": {"name": "x", "arguments": "{bad"}}],
                },
            }
        ]
    }
    assert _parse_chat(resp).tool_calls[0].arguments == {"_invalid_json": "{bad"}


def test_structured_output_with_code_fence():
    r = _parse_chat(
        {"choices": [{"finish_reason": "stop", "message": {"content": '```json\n{"a": 1}\n```'}}]}
    )
    assert r.json() == {"a": 1}
    assert _strip_code_fence('{"b": 2}') == '{"b": 2}'


@pytest.mark.parametrize(
    ("status", "cls"),
    [(403, SarvamAuthError), (402, OutOfCreditsError), (429, RateLimitedError), (500, SarvamError)],
)
def test_error_mapping(status, cls):
    assert isinstance(_map_error(status, "x"), cls)


async def test_retries_on_429_then_succeeds(monkeypatch):
    monkeypatch.setattr("app.sarvam.client.asyncio.sleep", _no_sleep)
    calls = {"n": 0}

    async def fn():
        calls["n"] += 1
        if calls["n"] < 3:
            raise httpx.HTTPStatusError(
                "rate", request=httpx.Request("POST", "http://x"), response=httpx.Response(429)
            )
        return "ok"

    assert await _with_retries(fn) == "ok"
    assert calls["n"] == 3


async def test_no_retry_on_402(monkeypatch):
    monkeypatch.setattr("app.sarvam.client.asyncio.sleep", _no_sleep)
    calls = {"n": 0}

    async def fn():
        calls["n"] += 1
        raise httpx.HTTPStatusError(
            "credits", request=httpx.Request("POST", "http://x"), response=httpx.Response(402)
        )

    with pytest.raises(OutOfCreditsError):
        await _with_retries(fn)
    assert calls["n"] == 1


@respx.mock
async def test_embed_adds_prefix_and_orders_by_index():
    route = respx.post("https://api.sarvam.ai/v2/embeddings").mock(
        return_value=httpx.Response(
            200,
            json={"data": [{"index": 1, "embedding": [0.2]}, {"index": 0, "embedding": [0.1]}]},
        )
    )
    client = SarvamClient()
    vectors = await client.embed(["a", "b"], kind="query")
    sent = json.loads(route.calls[0].request.content)
    assert sent["input"] == [EMBED_PREFIX["query"] + "a", EMBED_PREFIX["query"] + "b"]
    assert vectors == [[0.1], [0.2]]
    await client.aclose()


async def _no_sleep(_seconds: float) -> None:
    return None
