"""Offline extraction contract, using only synthetic facts and an in-process transport."""

import json

import httpx
import pytest

from config import settings
from memory.tokenizer import tokenizer
from providers.consistency import ClaimOutput, ConsistencyProvider, ProviderResponseError, _extraction_budget
from providers.text_stream import wire_request


def _row(subject="姚莹", predicate="alive", value=True, *, anchor="P0", kind="scalar", **optional):
    return {"s": subject, "p": predicate, "t": kind, "v": value, "at": anchor, **optional}


async def _extract(monkeypatch, lines, rows, *, stop="stop"):
    monkeypatch.setattr(settings, "consistency_chunk_chars", 24000)
    monkeypatch.setattr(settings, "consistency_chunk_overlap_chars", 400)
    monkeypatch.setattr(ConsistencyProvider, "gateway_url", "https://test.invalid/v1/chat/completions")
    monkeypatch.setattr(ConsistencyProvider, "gateway_headers", {})
    payloads = []

    def respond(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": stop,
                        "message": {"content": json.dumps({"claims": rows})},
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = ConsistencyProvider(client=client)
        html = "".join(f"<p>{text}</p>" for text in lines)
        claims = await provider.extract_claims(html, "p", "c")
    assert len(payloads) == 1
    return claims, payloads[0]


def test_compact_output_keeps_full_schema_and_reduces_serialized_token_load():
    compact = [
        _row(predicate="alias", value="阿莹"),
        _row(predicate="age", value=23),
        _row(predicate="injury", value="右肩骨折"),
        _row(predicate="acquires_knowledge", value="西门已关"),
        _row("鲁文", "knows_fact", "西门已关", polarity="negative"),
        _row("鲁文", "custody", "锦盒", kind="entity"),
        _row("鲁文", "owns", "渡船", kind="entity"),
        _row(predicate="alive", value=False),
    ]
    # Compare identical facts; do not project synthetic token counts onto real billing.
    legacy = []
    for row in compact:
        full = {
            "subject_text": row["s"],
            "predicate": row["p"],
            "object_type": row["t"],
            "object_value": row["v"],
            "source_anchor": row["at"],
            "polarity": row.get("polarity", "positive"),
            "confidence": 0.9,
            "certainty": "explicit",
            "timeline_id": None,
            "temporal_anchor_text": None,
            "temporal_anchor_value": None,
            "temporal_event_ref": None,
            "temporal_relation": None,
            "temporal_relation_ref": None,
            "order_basis": None,
            "order_confidence": None,
        }
        assert ClaimOutput.model_validate(row).model_dump() == ClaimOutput.model_validate(full).model_dump()
        legacy.append(full)

    def tokens(rows):
        return tokenizer.count(json.dumps({"claims": rows}, ensure_ascii=False, separators=(",", ":")))

    assert tokens(compact) * 2 < tokens(legacy)
    # The plain-text instructions previously took over 1,400 cl100k tokens.
    prompt = ConsistencyProvider()._build_extraction_prompt("[P0] 风。")
    assert tokenizer.count(prompt) < 920


@pytest.mark.asyncio
async def test_dense_excerpt_retains_more_than_guidance_and_keeps_both_sides_of_a_reversal(monkeypatch):
    lines = [
        "2026-03-10，姚莹出发。",
        "姚莹本名姚芳。",
        "姚莹右肩骨折。",
        "姚莹得知西门已关。",
        "鲁文并不知道西门已关。",
        "姚莹把锦盒交给鲁文保管。",
        "姚莹活了下来。",
        "姚莹身亡。",
    ]
    rows = [
        _row(
            predicate="located_at",
            kind="location",
            value="渡口",
            temporal_anchor_text="2026-03-10",
            temporal_anchor_value="2026-03-10",
            order_basis="absolute_datetime",
            temporal_event_ref="姚莹出发",
        ),
        _row(predicate="identity", value="姚芳", anchor="P1"),
        _row(predicate="injury", value="右肩骨折", anchor="P2"),
        _row(predicate="acquires_knowledge", value="西门已关", anchor="P3"),
        _row("鲁文", "knows_fact", "西门已关", polarity="negative", anchor="P4"),
        _row("鲁文", "custody", "锦盒", kind="entity", anchor="P5"),
        _row(anchor="P6"),
        {
            "subject_text": "姚莹",
            "predicate": "alive",
            "object_type": "scalar",
            "object_value": False,
            "source_anchor": "P7",
        },
    ]
    # The same evidence in the legacy format must not be charged a second identity.
    rows.append(
        {
            "subject_text": "姚莹",
            "predicate": "injury",
            "object_type": "scalar",
            "object_value": "右肩骨折",
            "source_anchor": "P2",
            "confidence": 0.97,
        }
    )
    claims, payload = await _extract(monkeypatch, lines, rows)
    assert [c["source_anchor"] for c in claims] == [f"P{i}" for i in range(8)]
    assert claims[0]["temporal_event_ref"] == "姚莹出发"
    assert claims[0]["temporal_anchor_value"] == "2026-03-10"
    assert claims[2]["confidence"] == 0.97 and claims[4]["polarity"] == "negative"
    assert [c["object_value"] for c in claims[-2:]] == ["true", "false"]
    target, limit = _extraction_budget("\n\n".join(lines))
    assert len(claims) > target and limit == payload["max_tokens"]
    assert wire_request("https://test.invalid/v1/responses", payload)["max_output_tokens"] == limit
    prompt = payload["messages"][-1]["content"]
    for key in ("alias", "pronoun", "injury", "knows_fact", "custody", "other", "at=source_anchor"):
        assert key in prompt


def test_budget_expands_for_dense_long_content_and_remains_bounded(monkeypatch):
    monkeypatch.setattr(settings, "consistency_reasoning_effort", "low")
    _, small = _extraction_budget("窗外下雪。")
    text = "她受伤了，却把信交给别人。" * 480
    _, ordinary = _extraction_budget("雪" * len(text))
    _, dense = _extraction_budget(text)
    assert 2048 <= small <= ordinary < dense <= 16384
    assert _extraction_budget(text * 10)[1] == 16384


@pytest.mark.asyncio
async def test_only_unqualified_other_motions_are_discarded(monkeypatch):
    lines = [
        "姚莹伸了个懒腰。",
        "她走到床边。",
        "清嗓子是两人约好的暗号。",
        "姚莹清了清嗓子。",
        "窗外有风。",
        "姚莹抿了抿嘴。",
        "姚莹打了个哈欠。",
        "姚莹没有揉眼睛。",
        "姚莹抬了抬眼皮，雪光刺眼。",
        "姚莹点了点头。",
        "她欠下未清的债。",
        "姚莹伸了个懒腰。",
        "外面下着雨。",
        "姚莹伸了个懒腰。",
        "外面下着雪。",
        "姚莹伸了个懒腰。",
    ]
    rows = [
        _row(predicate="other", value="伸了个懒腰"),
        _row(predicate="other", value="清了清嗓子", anchor="P3"),
        _row(predicate="other", value="抿了抿嘴", anchor="P5", temporal_event_ref="抿了抿嘴"),
        _row(predicate="other", value="打了个哈欠", anchor="P6", certainty="uncertain"),
        _row(predicate="other", value="揉了揉眼睛", anchor="P7", polarity="negative"),
        _row(predicate="other", value="抬了抬眼皮", anchor="P8"),
        _row(predicate="other", value="点了点头", anchor="P9"),
        _row(predicate="other", value="欠款待还", anchor="P10"),
        _row(predicate="other", value="伸了个懒腰", anchor="P11"),
        _row(predicate="other", value="伸了个懒腰", anchor="P13"),
        _row(predicate="other", value="伸了个懒腰", anchor="P15"),
    ]
    claims, _ = await _extract(monkeypatch, lines, rows)
    assert [row["source_anchor"] for row in claims] == [r["at"] for r in rows if r["at"] != "P13"]


@pytest.mark.asyncio
async def test_short_rows_cannot_invent_time_evidence_or_overwrite_a_different_field(monkeypatch):
    claims, _ = await _extract(
        monkeypatch,
        ["一切照旧。"],
        [
            _row(temporal_anchor_value="2026-01-01", order_basis="absolute_datetime", story_order=42),
        ],
    )
    assert claims[0]["temporal_anchor_value"] is None and claims[0]["story_order"] is None
    with pytest.raises(ProviderResponseError, match="malformed claims") as caught:
        await _extract(monkeypatch, ["一切照旧。"], [_row(subject_text="私有名字")])
    assert "私有名字" not in str(caught.value)


@pytest.mark.asyncio
async def test_truncated_extraction_never_commits_an_apparently_valid_prefix(monkeypatch):
    with pytest.raises(ProviderResponseError):
        await _extract(monkeypatch, ["船正靠岸。"], [_row()], stop="length")
