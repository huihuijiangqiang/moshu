"""Account-scoped usage aggregates from ledger metrics, without drafts or provider access."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event

from db.models_usage import UsageLog
from services.provider_usage import provider_usage_event, record_platform_usage
from services.usage import month_start, next_month_start

pytestmark = pytest.mark.asyncio


def _usage(
    *,
    owner="user_a",
    project="proj_a",
    model="model-a",
    feature="generate_chapter",
    status="completed",
    actual=1200,
    target=1000,
    source="reported",
    limit=500,
    output=505,
    timestamp=None,
    **data,
):
    return UsageLog(
        user_id=owner,
        project_id=project,
        model=model,
        feature=feature,
        status=status,
        prompt_tokens=700,
        completion_tokens=output,
        cached_tokens=80,
        credits=0,
        usage_estimated=source != "reported",
        timestamp=timestamp or datetime.now(UTC),
        detail={
            "usage_source": source,
            "target_words": target,
            "generated_words": actual,
            "output_limit": limit,
            "over_output_limit": source == "reported" and limit is not None and output > limit,
            "private_upstream": "private-configuration-field",
            **data,
        },
    )


async def test_completed_chapter_model_metrics_keep_zero_and_do_not_cancel_opposite_misses(
    app_client,
    async_db_session,
    seed_project,
    auth_headers,
):
    await seed_project()
    await seed_project(user_id="other", project_id="other_book", chapter_ids=("elsewhere",))
    now = datetime.now(UTC)
    async_db_session.add_all(
        [
            _usage(),
            _usage(actual=800, output=500, billing_mode="user_key"),
            _usage(actual=1000, source="estimated", output=10000, over_output_limit=True),
            _usage(model="another", actual=0, output=0, limit=None),
            _usage(model="unrelated", feature="generate_inline"),
            _usage(model="unrelated", feature="generate_long_segment"),
            _usage(model="unrelated", status="interrupted", interrupted=True),
            _usage(model="unrelated", status="released", interrupted=True),
            _usage(model="unrelated", status="reserved"),
            _usage(model="unrelated", interrupted=True),
            _usage(model="unrelated", actual=None),
            _usage(model="unrelated", target=0),
            _usage(model="unrelated", actual=-1),
            _usage(model="unrelated", actual="23"),
            _usage(model="unrelated", target=True),
            _usage(model="unrelated", timestamp=month_start(now) - timedelta(seconds=1)),
            _usage(model="unrelated", timestamp=next_month_start(now)),
            _usage(owner="other", project="other_book", model="another-user-model"),
        ]
    )
    await async_db_session.flush()
    result = await app_client.get("/usage/summary", headers=auth_headers("user_a"))
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    assert "private-configuration-field" not in result.text and "another-user-model" not in result.text
    assert result.json()["chapter_models"] == [
        {
            "model": "model-a",
            "count": 3,
            "target_words": 3000,
            "generated_words": 3000,
            "word_delta": 0,
            "absolute_word_error": 400,
            "reported_output_count": 2,
            "over_output_count": 1,
        },
        {
            "model": "another",
            "count": 1,
            "target_words": 1000,
            "generated_words": 0,
            "word_delta": -1000,
            "absolute_word_error": 1000,
            "reported_output_count": 0,
            "over_output_count": 0,
        },
    ]


async def test_model_metrics_cover_the_whole_period_without_old_or_private_values(
    app_client,
    async_db_session,
    seed_project,
    auth_headers,
):
    await seed_project()
    logs = [_usage(actual=1050, limit=1000) for _ in range(22)]
    logs.append(_usage(model="https://secret-host.invalid/v1?key=private-auth"))
    logs.append(_usage(model="sk-private-credential-123456789"))
    legacy = _usage(model="legacy")
    legacy.detail = {}
    async_db_session.add_all([*logs, legacy])
    await async_db_session.flush()
    result = await app_client.get("/usage/summary", headers=auth_headers("user_a"))
    data = result.json()
    assert len(data["recent"]) == 20
    assert data["items"][0]["count"] == 25
    (model,) = data["chapter_models"]
    assert model["count"] == 22 and model["word_delta"] == model["absolute_word_error"] == 1100
    assert "secret-host" not in result.text and "private-credential" not in result.text


async def test_platform_usage_is_separate_by_project_owner_feature_and_receipt_source(
    app_client,
    async_db_session,
    async_db_engine,
    seed_project,
    auth_headers,
):
    db = async_db_session
    await seed_project()
    await seed_project(user_id="other", project_id="other_book", chapter_ids=("elsewhere",))
    reported = provider_usage_event(
        model="private-background-model",
        usage={"prompt_tokens": 1000, "completion_tokens": 100, "cached_tokens": 300},
        prompt_text="",
        request_count=3,
        detail={"trace": "private-setup"},
    )
    estimate = provider_usage_event(
        model="private-background-model", usage=None, prompt_text="风", completion_text="雪"
    )
    await record_platform_usage(db, project_id="proj_a", feature="consistency_extract", events=[reported, estimate])
    await record_platform_usage(db, project_id="proj_a", feature="consistency_extract", events=[reported])
    await record_platform_usage(
        db,
        project_id="proj_a",
        feature="consistency_summary",
        events=[
            provider_usage_event(
                model="private-background-model", usage={"prompt_tokens": 6, "completion_tokens": 4}, prompt_text=""
            ),
        ],
    )
    for i, overrides in enumerate(
        (
            {"owner": "other"},
            {"project": "other_book"},
            {"project": None},
            {"status": "released"},
            {"billing_scope": "other"},
            {"timestamp": month_start(datetime.now(UTC)) - timedelta(days=1)},
        )
    ):
        row = _usage(
            feature="consistency_arbitration",
            model="private-background-model",
            **{"billing_scope": "platform", **overrides},
        )
        row.platform_event_id = f"event-{i}"
        db.add(row)
    await db.flush()
    queries = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement.lower())

    event.listen(async_db_engine.sync_engine, "before_cursor_execute", capture)
    try:
        result = await app_client.get("/usage/summary", headers=auth_headers("user_a"))
    finally:
        event.remove(async_db_engine.sync_engine, "before_cursor_execute", capture)
    assert result.status_code == 200
    data = result.json()
    assert data["spent"] == 0 and data["recent"] == data["items"] == data["chapter_models"] == []
    assert data["platform_usage"] == [
        {
            "feature": "consistency_extract",
            "label": "事实抽取",
            "count": 2,
            "requests": 4,
            "reported": 1,
            "estimated": 1,
            "prompt_tokens": 1000 + estimate["prompt_tokens"],
            "cached_tokens": 300,
            "completion_tokens": 100 + estimate["completion_tokens"],
        },
        {
            "feature": "consistency_summary",
            "label": "章节摘要",
            "count": 1,
            "requests": 1,
            "reported": 1,
            "estimated": 0,
            "prompt_tokens": 6,
            "cached_tokens": 0,
            "completion_tokens": 4,
        },
    ]
    assert all(key not in result.text for key in ("private-background", "private-setup", "private-configuration-field"))
    assert all(
        "generation_drafts" not in sql and "chapter_bodies" not in sql and "generation_runs" not in sql
        for sql in queries
    )
    assert (await app_client.get("/usage/summary")).status_code == 401
    other = await app_client.get("/usage/summary", headers=auth_headers("other"))
    assert other.json()["platform_usage"] == []
