import json

import pytest
from sqlalchemy import select

from api.generate import get_generation_gateway
from db.models_core import ChapterBody
from db.models_usage import UsageLog
from main import app
from services.generation import StreamEvent
from services.prose_length import ParagraphStop, chapter_length_report, count_generated_words


def test_count_han_zero_latin_and_astral_symbols():
    assert count_generated_words("二〇二六年，𠮷！ A-17 don't  68 🕔") == 9
    assert count_generated_words("……。，　《》") == 0


@pytest.mark.parametrize("size", [1, 3, 11, 1000])
def test_stop_only_at_completed_paragraph_with_split_tokens_and_crlf(size):
    text = "A-17 已就位，\r\n“二〇三。”\n"
    state = ParagraphStop(4)
    for start in range(0, len(text), size):
        ready = state.feed(text[start:start + size])
        assert ready == (start + size >= len(text))
    assert state.words == 7
    assert not ParagraphStop(4).feed("没写完" * 800 + "，\n未结")


def test_length_review_respects_manual_decisions_and_never_splits_a_sentence():
    rows = [
        {"id": "p1", "text": "走" * 180 + "。", "decision": "pending"},
        {"id": "p2", "text": "到" * 20 + "。", "decision": "pending"},
        {"id": "p3", "text": "停" * 95 + "。", "decision": "pending"},
    ]
    report = chapter_length_report(rows, 200)
    assert report["state"] == "long" and report["words"] == 295
    assert report["suggestion"]["throughId"] == "p2"
    rows[2]["decision"] = "accepted"
    assert "suggestion" not in chapter_length_report(rows, 200)
    rows[2]["decision"] = "rejected"
    assert chapter_length_report(rows, 200)["state"] == "within"
    rows[1]["decision"] = "rejected"
    assert chapter_length_report(rows, 200)["words"] == 180
    rows[0]["text"] = "走" * 240 + "，"
    assert "suggestion" not in chapter_length_report(rows, 200)


@pytest.mark.parametrize("enabled", [True, False])
async def test_bounded_stream_closes_provider_retains_final_packet_and_requires_review(
    enabled, app_client, async_db_session, seed_project, auth_headers,
):
    await seed_project()
    headers = auth_headers("user_a")
    prefix = "她" * 197 + "。\n"
    final_delta = "“到站了。”\n车门"

    class Gateway:
        reached_tail = closed = False

        async def stream(self, package):
            try:
                yield StreamEvent("chunk", text=prefix)
                yield StreamEvent("chunk", text=final_delta)
                self.reached_tail = True
                yield StreamEvent("chunk", text="关上。" + "雨" * 150)
                yield StreamEvent("usage", usage={"prompt_tokens": 570, "completion_tokens": 340})
            finally:
                self.closed = True

    gateway = Gateway()
    app.dependency_overrides[get_generation_gateway] = lambda: gateway
    try:
        result = await app_client.post("/generate/chapter", headers=headers, json={
            "chapterId": "ch_a", "targetWords": 200, "stopAtParagraph": enabled,
        })
    finally:
        app.dependency_overrides.pop(get_generation_gateway, None)
    frames = [json.loads(frame[6:]) for frame in result.text.split("\n\n") if frame and "[DONE]" not in frame]
    assert frames[-1]["type"] == "done" and frames[-1]["paragraphStop"] is enabled
    assert gateway.closed and gateway.reached_tail is not enabled
    path = "/generate/drafts/" + frames[-1]["draftId"]
    detail = (await app_client.get(path, headers=headers)).json()
    assert detail["content"].startswith(prefix + final_delta)
    assert detail["length"]["suggestion"]["throughId"] == "p2"
    assert detail["length"]["suggestion"]["words"] == 200
    log = (await async_db_session.scalars(select(UsageLog))).one()
    assert log.status == "completed" and log.usage_estimated is enabled
    assert log.detail["target_words"] == 200
    assert log.detail["generated_words"] == count_generated_words(detail["content"])
    if enabled:
        assert frames[-1]["quality"]["requiresReview"]
        assert (await app_client.post(path + "/accept", headers=headers)).status_code == 409
    reviewed = (await app_client.patch(path + "/review", headers=headers, json={
        "baseVersion": 0, "segmentIds": ["p3"], "decision": "rejected",
    })).json()
    assert reviewed["length"]["words"] == 200 and "suggestion" not in reviewed["length"]
    assert reviewed["content"] == detail["content"] and reviewed["review"]["pending"] == 2
    assert not (await async_db_session.scalars(select(ChapterBody))).all()
