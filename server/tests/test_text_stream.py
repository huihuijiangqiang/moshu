import json

import httpx
import pytest

from providers.text_stream import (
    StreamFailure, normalized_usage, read_text_stream, retry_after_seconds, uses_responses, wire_request,
)


def reply(*frames):
    def line(frame):
        return frame if isinstance(frame, str) else json.dumps(frame, ensure_ascii=False)
    return httpx.Response(200, text=": heartbeat\n\n" + "".join(f"data: {line(f)}\n\n" for f in frames))


def test_responses_translates_payload_without_mutating_the_chat_request():
    messages = [{"role": "system", "content": "生成大纲"}, {"role": "user", "content": "海潮"}]
    payload = {
        "messages": messages, "model": "story", "max_tokens": 123, "temperature": 0.8,
        "reasoning_effort": "low", "response_format": {"type": "json_object"},
    }
    assert uses_responses("https://example.org/prefix/v1/responses/")
    assert not uses_responses("https://example.org/responses/v1/chat/completions")
    assert wire_request("https://example.org/v1/responses", payload) == {
        "input": messages, "model": "story", "store": False, "max_output_tokens": 123,
        "stream": True, "reasoning": {"effort": "low"}, "text": {"format": {"type": "json_object"}},
    }
    assert "stream" not in payload
    assert wire_request("/chat/completions", payload)["stream_options"] == {"include_usage": True}


async def test_responses_returns_only_prose_once_and_preserves_real_cached_usage():
    result = {
        "status": "completed",
        "output": [
            {"type": "reasoning", "summary": [{"text": "不要展示"}]},
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "海潮。"}]},
        ],
        "usage": {
            "input_tokens": 4016, "input_tokens_details": {"cached_tokens": 2048},
            "output_tokens": 52, "output_tokens_details": {"reasoning_tokens": 42},
            "total_tokens": 4068,
        },
    }
    terminal = {"type": "response.completed", "response": result}
    for response in [reply(terminal), reply(
        {"type": "response.reasoning_summary_text.delta", "delta": "不要展示"},
        {"type": "response.output_text.delta", "delta": "海"},
        {"type": "response.output_text.delta", "delta": "潮。"},
        {"type": "response.output_text.done", "text": "海潮。"}, terminal, "[DONE]",
    )]:
        events = [frame async for frame in read_text_stream(response, responses=True)]
        assert "".join(frame.text for frame in events) == "海潮。"
        assert events[-1].usage == {
            "prompt_tokens": 4016, "prompt_tokens_details": {"cached_tokens": 2048},
            "completion_tokens": 52, "completion_tokens_details": {"reasoning_tokens": 42},
            "total_tokens": 4068,
        }


@pytest.mark.parametrize("responses,frames,code", [
    (False, [{"choices": [{"delta": {"content": "未完"}, "finish_reason": "length"}]}, "[DONE]"], "length"),
    (False, [{"choices": [{"delta": {}, "finish_reason": "content_filter"}]}, "[DONE]"], "rejected"),
    (False, ["[DONE]"], "empty"),
    (False, ["[]"], "invalid_json"),
    (False, [{"error": {"code": "invalid_api_key", "message": "私有输入"}}], "denied"),
    (True, [{"type": "response.output_text.delta", "delta": "未完"}, "[DONE]"], "interrupted"),
    (True, [{"type": "response.incomplete", "response": {
        "incomplete_details": {"reason": "max_output_tokens"}
    }}], "length"),
    (True, [{"type": "response.failed", "response": {"error": {"message": "私有输入"}}}], "rejected"),
    (True, [{"type": "response.completed", "response": {"status": "completed"}}], "empty"),
])
async def test_invalid_or_truncated_stream_cannot_be_marked_complete(responses, frames, code):
    with pytest.raises(StreamFailure) as error:
        _ = [item async for item in read_text_stream(reply(*frames), responses=responses)]
    assert error.value.code == code
    assert "私有输入" not in str(error.value)


async def test_complete_json_is_not_a_streaming_probe():
    response = httpx.Response(200, json={"choices": [{"message": {"content": "好"}}]})
    with pytest.raises(StreamFailure, match="not_streaming"):
        _ = [item async for item in read_text_stream(response, responses=False)]
    result = [item async for item in read_text_stream(response, responses=False, allow_json=True)]
    assert result[0].text == "好"


def test_untrusted_usage_and_retry_delay_are_bounded():
    assert normalized_usage({"input_tokens": 20, "input_tokens_details": {"cached_tokens": 1000}}) == {
        "prompt_tokens": 20, "prompt_tokens_details": {"cached_tokens": 20}
    }
    assert retry_after_seconds(httpx.Response(429, headers={"Retry-After": "300"})) == 30
    assert retry_after_seconds(httpx.Response(429, headers={"Retry-After": "nan"})) is None
