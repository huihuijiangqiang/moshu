"""The two OpenAI text protocols share one strict stream reader and usage schema."""

from __future__ import annotations

import json
import math
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx


@dataclass(frozen=True)
class StreamEvent:
    type: str
    text: str = ""
    usage: dict[str, Any] | None = None


class StreamFailure(RuntimeError):
    """Only app-defined error codes may cross the provider boundary."""

    def __init__(self, code: str, *, temporary: bool = False):
        super().__init__(code)
        self.code = code
        self.temporary = temporary


def uses_responses(endpoint: str) -> bool:
    return urlsplit(endpoint).path.rstrip("/").endswith("/responses")


def wire_request(endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not uses_responses(endpoint):
        return {**payload, "stream": True, "stream_options": {"include_usage": True}}
    data = {
        "model": payload["model"],
        "input": payload["messages"],
        "stream": True,
        "store": False,
    }
    maximum = payload.get("max_completion_tokens", payload.get("max_tokens"))
    if maximum is not None:
        data["max_output_tokens"] = maximum
    if effort := payload.get("reasoning_effort"):
        data["reasoning"] = {"effort": effort}
    fmt = payload.get("response_format")
    if isinstance(fmt, dict) and fmt.get("type") in {"json_object", "json_schema"}:
        data["text"] = {"format": {"type": fmt["type"], **(fmt.get("json_schema") or {})}}
    return data


def retry_after_seconds(response: httpx.Response) -> float | None:
    try:
        value = float(response.headers.get("Retry-After", ""))
    except ValueError:
        return None
    return min(value, 30.0) if math.isfinite(value) and value >= 0 else None


def _tokens(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2_147_483_647:
        return value
    return 0


def normalized_usage(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    usage: dict[str, Any] = {}
    for old, new in (("prompt", "input"), ("completion", "output")):
        value = raw.get(old + "_tokens", raw.get(new + "_tokens"))
        if value is None:
            continue
        total = _tokens(value)
        usage[old + "_tokens"] = total
        details = raw.get(old + "_tokens_details", raw.get(new + "_tokens_details"))
        key = "cached_tokens" if old == "prompt" else "reasoning_tokens"
        if isinstance(details, dict) and key in details:
            usage[old + "_tokens_details"] = {key: min(total, _tokens(details[key]))}
    if "total_tokens" in raw:
        usage["total_tokens"] = _tokens(raw["total_tokens"])
    return usage or None


def _error(value: object) -> StreamFailure:
    # Use provider text for classification only. It may contain request data.
    if isinstance(value, dict):
        value = " ".join(str(value.get(k) or "")[:300] for k in ("code", "type", "message"))
    text = str(value)[:1024].lower()
    if any(word in text for word in ("context_length", "context length", "context window")):
        return StreamFailure("context_limit")
    if any(word in text for word in ("invalid_api_key", "authentication", "permission_denied", "insufficient_quota")):
        return StreamFailure("denied")
    transient = any(word in text for word in (
        "stream_read_error", "timeout", "timed out", "server_error", "upstream",
        "overload", "rate_limit", "rate limit", "concurrency limit", "too many requests",
    ))
    return StreamFailure("upstream" if transient else "rejected", temporary=transient)


def _finished_text(response: dict) -> str:
    """Only assistant response text belongs in a manuscript, never reasoning."""
    parts = []
    for item in response.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message" or item.get("role") != "assistant":
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "output_text" and isinstance(part.get("text"), str):
                parts.append(part["text"])
    return "".join(parts)


async def read_text_stream(
    response: httpx.Response,
    *,
    responses: bool,
    allow_json: bool = False,
) -> AsyncIterator[StreamEvent]:
    """Require the protocol's own terminal event, with non-empty visible text.

    Some providers send a complete JSON response for structured tasks. Never
    accept one as proof that a writer's streaming connection works.
    """
    if "application/json" in response.headers.get("content-type", "").lower():
        if not allow_json:
            raise StreamFailure("not_streaming")
        try:
            data = json.loads(await response.aread())
            if not isinstance(data, dict):
                raise StreamFailure("invalid_json")
            if data.get("error"):
                raise _error(data["error"])
            if responses:
                if data.get("status") != "completed":
                    raise StreamFailure("incomplete")
                text = _finished_text(data)
            else:
                first = data["choices"][0]
                if first.get("finish_reason") not in (None, "stop"):
                    raise StreamFailure("incomplete")
                text = first["message"]["content"]
        except (ValueError, TypeError, AttributeError, IndexError, KeyError) as exc:
            raise StreamFailure("invalid_json") from exc
        if not isinstance(text, str) or not text.strip():
            raise StreamFailure("empty")
        yield StreamEvent("chunk", text=text)
        if usage := normalized_usage(data.get("usage")):
            yield StreamEvent("usage", usage=usage)
        return

    completed = False
    visible = False
    text_seen = False
    reason = None
    event_name = ""
    async for line in response.aiter_lines():
        if not line.strip():
            event_name = ""
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
            continue
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data:
            continue
        if data == "[DONE]":
            completed = not responses
            break
        try:
            frame = json.loads(data)
        except ValueError as exc:
            raise StreamFailure("invalid_json") from exc
        if not isinstance(frame, dict):
            raise StreamFailure("invalid_json")
        kind = frame.get("type") or event_name
        if frame.get("error") or kind == "error":
            raise _error(frame.get("error") or frame)
        chunk = None
        usage = None
        if responses:
            if kind == "response.output_text.delta":
                chunk = frame.get("delta")
            elif kind in {"response.refusal.delta", "response.refusal.done"}:
                raise StreamFailure("rejected")
            elif kind in {"response.failed", "response.completed", "response.incomplete"}:
                result = frame.get("response")
                if not isinstance(result, dict):
                    raise StreamFailure("invalid_json")
                if result.get("error") or kind == "response.failed":
                    raise _error(result.get("error"))
                usage = normalized_usage(result.get("usage"))
                if kind == "response.incomplete" or result.get("status") == "incomplete":
                    details = result.get("incomplete_details") or {}
                    reason = "length" if isinstance(details, dict) and details.get("reason") == "max_output_tokens" else "incomplete"
                elif result.get("status") not in (None, "completed"):
                    raise StreamFailure("incomplete")
                if not text_seen:
                    chunk = _finished_text(result)
                completed = True
        else:
            usage = normalized_usage(frame.get("usage"))
            choices = frame.get("choices")
            if choices:
                if not isinstance(choices, list) or not isinstance(choices[0], dict):
                    raise StreamFailure("invalid_json")
                choice = choices[0]
                delta = choice.get("delta") or {}
                if not isinstance(delta, dict):
                    raise StreamFailure("invalid_json")
                if delta.get("refusal"):
                    raise StreamFailure("rejected")
                chunk = delta.get("content")
                finish = choice.get("finish_reason")
                if finish is not None and finish != "stop":
                    reason = "length" if finish == "length" else "rejected"
        if chunk:
            if not isinstance(chunk, str):
                raise StreamFailure("invalid_json")
            text_seen = True
            visible = visible or bool(chunk.strip())
            yield StreamEvent("chunk", text=chunk)
        if usage:
            yield StreamEvent("usage", usage=usage)
        if completed:
            break
    if reason:
        raise StreamFailure(reason)
    if not completed:
        raise StreamFailure("interrupted", temporary=True)
    if not visible:
        raise StreamFailure("empty")


async def structured_text(
    client: httpx.AsyncClient,
    endpoint: str,
    headers: dict[str, str],
    payload: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Buffer a complete, bounded structured reply before parsing its domain schema."""
    async with client.stream(
        "POST", endpoint, json=wire_request(endpoint, payload),
        headers=headers, follow_redirects=False,
    ) as response:
        if not response.is_success:
            raise httpx.HTTPStatusError(
                f"Model service returned HTTP {response.status_code}",
                request=response.request, response=response,
            )
        chunks: list[str] = []
        usage: dict[str, Any] = {}
        size = 0
        async for event in read_text_stream(response, responses=uses_responses(endpoint), allow_json=True):
            if event.type == "chunk":
                size += len(event.text)
                if size > 2_000_000:
                    raise StreamFailure("length")
                chunks.append(event.text)
            elif event.usage:
                usage.update(event.usage)
        return "".join(chunks), usage
