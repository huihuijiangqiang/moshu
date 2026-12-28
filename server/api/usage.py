"""Authenticated usage and quota reporting."""

import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Response
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import get_current_user
from db.models_core import Project, User
from db.models_usage import UsageLog
from db.session import get_db
from services.usage import ensure_current_quota, get_credit_rates, month_start, next_month_start

router = APIRouter()

FEATURE_LABELS = {
    "wizard_plan": "开书规划",
    "generate_chapter": "一键成章",
    "generate_inline": "行内续写与润色",
    "generate_long_segment": "长篇分段",
    "consistency": "一致性守卫",
    "style_extract": "风格档抽取",
    "embedding": "设定向量化",
}
PLAN_LABELS = {"free": "免费版", "author": "作者版", "studio": "工作室版"}
BACKGROUND_FEATURES = {
    "consistency_extract": "事实抽取",
    "consistency_summary": "章节摘要",
    "consistency_arbitration": "冲突复核",
    "embedding": "向量化",
}


def _model_label(value: str | None) -> str | None:
    """Suppress accidental credentials or URLs in historical model labels."""
    name = (value or "").strip()
    if not re.fullmatch(r"[\w .:+/()-]{1,100}", name):
        return None
    if re.search(r"://|(?:^|[\s/:])(?:sk-|ark-|bearer\s)|[a-f0-9]{32,}", name, re.IGNORECASE):
        return None
    return name


def _number_field(db: AsyncSession, key: str):
    field = UsageLog.detail[key]
    # SQLite's JSON_EXTRACT renders true as 1. Retain integer provenance and
    # skip malformed legacy values rather than coercing them into measurements.
    if db.get_bind().dialect.name == "sqlite":
        field = case((func.json_type(UsageLog.detail, f"$.{key}") == "integer", field.as_integer()))
    return field.label(key)


def _valid_count(value) -> bool:
    return type(value) is int and 0 <= value <= 2_147_483_647


def _chapter_models(rows) -> list[dict]:
    groups: dict[str, dict] = {}
    for row in rows:
        if row.feature != "generate_chapter" or row.interrupted:
            continue
        target, actual = row.target_words, row.generated_words
        if not _valid_count(target) or not target or not _valid_count(actual):
            continue
        model = _model_label(row.model)
        if not model:
            continue
        item = groups.setdefault(model, {
            "model": model, "count": 0, "target_words": 0, "generated_words": 0, "word_delta": 0,
            "absolute_word_error": 0, "reported_output_count": 0, "over_output_count": 0,
        })
        item["count"] += 1
        item["target_words"] += target
        item["generated_words"] += actual
        item["word_delta"] += actual - target
        item["absolute_word_error"] += abs(actual - target)
        if row.usage_source == "reported" and not row.usage_estimated and _valid_count(row.output_limit):
            item["reported_output_count"] += 1
            item["over_output_count"] += int(row.completion_tokens > row.output_limit)
    return sorted(groups.values(), key=lambda item: (-item["count"], item["model"]))


async def _platform_usage(db: AsyncSession, user_id: str, period_start: datetime) -> list[dict]:
    """Only current owned projects. No background model, job ID or raw metadata leaves the DB."""
    query = (
        select(
            UsageLog.feature, func.count().label("count"),
            func.sum(UsageLog.provider_requests).label("requests"),
            func.sum(case((UsageLog.usage_estimated.is_(True), 1), else_=0)).label("estimated"),
            func.sum(UsageLog.prompt_tokens).label("prompt_tokens"),
            func.sum(UsageLog.cached_tokens).label("cached_tokens"),
            func.sum(UsageLog.completion_tokens).label("completion_tokens"),
        )
        .join(Project, Project.id == UsageLog.project_id)
        .where(
            UsageLog.user_id == user_id, Project.owner_id == user_id,
            UsageLog.platform_event_id.is_not(None),
            UsageLog.detail["billing_scope"].as_string() == "platform",
            UsageLog.status == "completed", UsageLog.credits == 0,
            UsageLog.feature.in_(BACKGROUND_FEATURES),
            UsageLog.timestamp >= period_start, UsageLog.timestamp < next_month_start(period_start),
        )
        .group_by(UsageLog.feature)
        .order_by((func.sum(UsageLog.prompt_tokens) + func.sum(UsageLog.completion_tokens)).desc(), UsageLog.feature)
    )
    return [
        {**row, "label": BACKGROUND_FEATURES[row["feature"]], "reported": row["count"] - row["estimated"]}
        for row in (await db.execute(query)).mappings()
    ]


@router.get("/summary")
async def usage_summary(
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    current = await ensure_current_quota(db, user.id)
    now = datetime.now(UTC)
    period_start = month_start(now)
    events = (
        await db.execute(
            select(
                UsageLog.id, UsageLog.feature, UsageLog.model, UsageLog.status, UsageLog.timestamp,
                UsageLog.credits, UsageLog.prompt_tokens, UsageLog.completion_tokens, UsageLog.cached_tokens,
                UsageLog.provider_requests, UsageLog.usage_estimated,
                UsageLog.detail["billing_mode"].as_string().label("billing_mode"),
                UsageLog.detail["usage_source"].as_string().label("usage_source"),
                UsageLog.detail["interrupted"].label("interrupted"),
                UsageLog.detail["over_output_limit"].label("over_output_limit"),
                _number_field(db, "target_words"), _number_field(db, "generated_words"), _number_field(db, "output_limit"),
            )
            .where(
                UsageLog.user_id == user.id,
                UsageLog.platform_event_id.is_(None),
                UsageLog.status.in_(("completed", "interrupted", "released")),
                UsageLog.timestamp >= period_start,
                UsageLog.timestamp < next_month_start(period_start),
            )
            .order_by(UsageLog.timestamp.desc(), UsageLog.id.desc())
        )
    ).all()
    # Failed attempts can have provider usage but must never become platform
    # charges. Do not count unused or expired reservations as model calls.
    visible = [
        row for row in events if row.status == "completed" or row.interrupted
    ]
    rows = [row for row in visible if row.status == "completed"]
    interrupted = [row for row in visible if row.status != "completed"]
    by_feature: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "count": 0,
            "user_key_count": 0,
            "credits": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }
    )
    daily: dict[str, int] = defaultdict(int)
    for row in rows:
        item = by_feature[row.feature]
        item["count"] += 1
        if row.billing_mode == "user_key":
            item["user_key_count"] += 1
        item["credits"] += row.credits
        item["prompt_tokens"] += row.prompt_tokens
        item["completion_tokens"] += row.completion_tokens
        day = _iso_day(row.timestamp)
        daily[day] += row.credits
    first_day = (now - timedelta(days=13)).date()
    return {
        "plan": current.plan,
        "plan_label": PLAN_LABELS.get(current.plan, current.plan),
        "remaining": current.quota_remaining,
        "quota": current.quota_total,
        "purchased_remaining": current.purchased_credits_remaining,
        "available": current.quota_remaining + current.purchased_credits_remaining,
        "spent": sum(row.credits for row in rows),
        "chapter_models": _chapter_models(rows),
        "platform_usage": await _platform_usage(db, user.id, period_start),
        "interrupted": {
            "count": len(interrupted),
            "unknown": sum(row.usage_source == "unknown" for row in interrupted),
            "estimated": sum(row.usage_source == "estimated" for row in interrupted),
            "prompt_tokens": sum(row.prompt_tokens for row in interrupted),
            "completion_tokens": sum(row.completion_tokens for row in interrupted),
        },
        "period_start": period_start.isoformat(),
        "resets_at": current.quota_resets_at.isoformat() if current.quota_resets_at else None,
        "rates": await get_credit_rates(db),
        "items": [
            {"feature": key, "label": FEATURE_LABELS.get(key, key), **values}
            for key, values in sorted(by_feature.items(), key=lambda pair: (-pair[1]["credits"], pair[0]))
        ],
        "daily": [
            {"date": (first_day + timedelta(days=offset)).isoformat(), "credits": daily[(first_day + timedelta(days=offset)).isoformat()]}
            for offset in range(14)
        ],
        "recent": [
            {
                "id": row.id,
                "feature": row.feature,
                "label": FEATURE_LABELS.get(row.feature, row.feature),
                "model": _model_label(row.model),
                "credits": row.credits,
                "prompt_tokens": row.prompt_tokens,
                "cached_tokens": row.cached_tokens,
                "completion_tokens": row.completion_tokens,
                "billing_mode": row.billing_mode if row.billing_mode in ("user_key", "fixed_image") else "platform",
                "usage_source": row.usage_source if row.usage_source in ("reported", "estimated", "unknown")
                else ("estimated" if row.usage_estimated else "legacy"),
                "attempts": row.provider_requests,
                "interrupted": row.status != "completed",
                "output_limit": row.output_limit if _valid_count(row.output_limit) else None,
                "over_output_limit": bool(row.over_output_limit) and row.usage_source == "reported" and not row.usage_estimated,
                "timestamp": row.timestamp.isoformat(),
            }
            for row in visible[:20]
        ],
    }


def _iso_day(value: datetime) -> str:
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return aware.date().isoformat()
