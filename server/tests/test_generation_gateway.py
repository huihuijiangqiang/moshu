import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from services.generation import (
    GenerationGateway,
    GenerationProviderError,
    GenerationRoute,
    retryable_stream,
)


def package():
    return SimpleNamespace(
        route=GenerationRoute(
            source="platform",
            endpoint="https://gateway.invalid/v1/chat/completions",
            model_id="test-model",
            model_tier="main",
            api_key="test-key",
        ),
        model_id="test-model",
        model_tier="main",
        messages=[{"role": "user", "content": "continue"}],
        target_words=1000,
    )


@pytest.mark.asyncio
async def test_http_error_detail_is_not_reflected_from_provider_json():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            530,
            request=request,
            json={"error": {"message": "upstream timeout"}},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(
            GenerationProviderError,
            match=r"HTTP 530: 上游服务暂时不可用",
        ):
            _ = [event async for event in GenerationGateway(client).stream(package())]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_html_error_page_is_not_reflected_to_the_browser():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            530,
            request=request,
            headers={"content-type": "text/html"},
            text="<!doctype html><title>private upstream diagnostics</title>",
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(GenerationProviderError) as captured:
            _ = [event async for event in GenerationGateway(client).stream(package())]
    finally:
        await client.aclose()

    assert str(captured.value) == "模型网关返回 HTTP 530: 上游服务暂时不可用"
    assert "private upstream diagnostics" not in str(captured.value)


@pytest.mark.asyncio
async def test_successful_sse_stream_still_yields_text_and_usage():
    frames = [
        {"choices": [{"delta": {"content": "第一段"}}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3}},
    ]
    body = "".join(f"data: {json.dumps(frame)}\n\n" for frame in frames)
    body += "data: [DONE]\n\n"

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://gateway.invalid/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-key"
        assert json.loads(request.content)["max_tokens"] == 1800
        return httpx.Response(200, request=request, text=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        events = [event async for event in GenerationGateway(client).stream(package())]
    finally:
        await client.aclose()

    assert [(event.type, event.text) for event in events] == [
        ("chunk", "第一段"),
        ("usage", ""),
    ]
    assert events[-1].usage == {"prompt_tokens": 10, "completion_tokens": 3}


@pytest.mark.asyncio
async def test_incomplete_sse_stream_has_recoverable_error_code():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            request=request,
            text='data: {"choices":[{"delta":{"content":"半截"}}]}\n\n',
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(GenerationProviderError) as captured:
            _ = [event async for event in GenerationGateway(client).stream(package())]
    finally:
        await client.aclose()

    assert captured.value.code == "STREAM_INTERRUPTED"


@pytest.mark.asyncio
async def test_http_error_is_retried_only_before_visible_output(monkeypatch):
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(530, request=request, text="temporary tunnel error")

    sleep = AsyncMock()
    monkeypatch.setattr("services.generation.asyncio.sleep", sleep)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(GenerationProviderError, match="HTTP 530"):
            _ = [
                event
                async for event in retryable_stream(
                    GenerationGateway(client), package(), retries=2
                )
            ]
    finally:
        await client.aclose()

    assert attempts == 3
    assert sleep.await_count == 2


@pytest.mark.parametrize("status", [301, 400, 401, 403, 404, 413, 422])
async def test_deterministic_failures_never_repeat_a_model_call(status):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(status, json={"error": {"message": "private response"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(GenerationProviderError) as error:
            _ = [event async for event in retryable_stream(GenerationGateway(client), package())]
    assert calls == ["/v1/chat/completions"]
    assert "private response" not in str(error.value)


async def test_response_wire_uses_terminal_usage_and_does_not_request_storage():
    from dataclasses import replace

    async def handler(request):
        data = json.loads(request.content)
        assert data["store"] is False and data["stream"] is True
        assert data["input"][0]["content"] == "continue"
        assert data["max_output_tokens"] == 1800
        assert not {"messages", "stream_options", "max_tokens"} & data.keys()
        return httpx.Response(200, text=(
            'data: {"type":"response.output_text.delta","delta":"续写。"}\n\n'
            'data: {"type":"response.completed","response":{"status":"completed",'
            '"usage":{"input_tokens":1040,"output_tokens":53}}}\n\n'
        ))

    data = package()
    data.route = replace(data.route, endpoint="https://gateway.invalid/v1/responses")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events = [event async for event in GenerationGateway(client).stream(data)]
    assert events[0].text == "续写。"
    assert events[1].usage == {"prompt_tokens": 1040, "completion_tokens": 53}


@pytest.mark.parametrize("end,code", [
    ('data: {"choices":[{"finish_reason":"length","delta":{}}]}\n\ndata: [DONE]\n\n', "length"),
    ('data: {"error":{"message":"upstream timeout"}}\n\n', "upstream"),
    ("", "STREAM_INTERRUPTED"),
])
async def test_partial_text_is_never_retried_or_silently_accepted(end, code):
    calls = []

    async def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"半章"}}]}\n\n' + end)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        text = []
        with pytest.raises(GenerationProviderError) as error:
            async for event in retryable_stream(GenerationGateway(client), package()):
                text.append(event.text)
    assert error.value.code == code
    assert text == ["半章"] and len(calls) == 1
