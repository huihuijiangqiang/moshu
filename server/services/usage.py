"""Transactional credit reservations, settlement, and monthly summaries."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models_admin import SystemSetting
from db.models_core import User
from db.models_usage import CreditGrant, UsageLog
from services.generation_meter import GenerationUsage

DEFAULT_CREDIT_RATES = {
    "basic_input": 1,
    "basic_output": 2,
    "advanced_input": 4,
    "advanced_output": 8,
    "cached_percent": 20,
}


class InsufficientCreditsError(Exception):
    def __init__(self, *, required: int, remaining: int):
        self.required = required
        self.remaining = remaining
        super().__init__(f"requires {required} credits, only {remaining} remaining")


class GenerationPriceChanged(Exception):
    """The current server price or required hold exceeds the author's confirmation."""


def generation_rate_id(rates: dict[str, int], price_class: str) -> str:
    # Equality marker only. All rates and all credit calculations stay server-side.
    values = (price_class, rates[f"{price_class}_input"], rates[f"{price_class}_output"], rates["cached_percent"])
    return hashlib.sha256("|".join(map(str, values)).encode()).hexdigest()


class PlatformQuote(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid", frozen=True)

    mode: Literal["platform"] = "platform"
    rate_id: str = Field(alias="rateId", pattern="^[0-9a-f]{64}$")
    estimated_reserved_credits: int = Field(alias="estimatedReservedCredits", ge=0, strict=True)


@dataclass(frozen=True)
class UsageReservation:
    log_id: int
    reserved_credits: int


def month_start(value: datetime) -> datetime:
    return datetime(value.year, value.month, 1, tzinfo=UTC)


def next_month_start(value: datetime) -> datetime:
    year = value.year + (1 if value.month == 12 else 0)
    month = 1 if value.month == 12 else value.month + 1
    return datetime(year, month, 1, tzinfo=UTC)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _validated_rates(value: dict | None) -> dict[str, int]:
    raw = value if isinstance(value, dict) else {}
    rates = {}
    for key, fallback in DEFAULT_CREDIT_RATES.items():
        candidate = raw.get(key, fallback)
        rates[key] = candidate if type(candidate) is int and 0 <= candidate <= 100_000 else fallback
    rates["cached_percent"] = min(rates["cached_percent"], 100)
    return rates


async def get_credit_rates(db: AsyncSession) -> dict[str, int]:
    value = await db.scalar(select(SystemSetting.value).where(SystemSetting.key == "credit_rates"))
    return _validated_rates(value)


def calculate_credits(
    rates: dict[str, int],
    price_class: str,
    *,
    prompt_tokens: int,
    cached_tokens: int,
    completion_tokens: int,
) -> int:
    prefix = "advanced" if price_class == "advanced" else "basic"
    prompt = max(0, prompt_tokens)
    cached = min(prompt, max(0, cached_tokens))
    uncached = prompt - cached
    input_units = uncached * rates[f"{prefix}_input"]
    cached_units = cached * rates[f"{prefix}_input"] * rates["cached_percent"] / 100
    output_units = max(0, completion_tokens) * rates[f"{prefix}_output"]
    total = input_units + cached_units + output_units
    return math.ceil(total / 1000) if total > 0 else 0


def _reset_quota_if_due(user: User, now: datetime) -> None:
    reset_at = _as_utc(user.quota_resets_at) if user.quota_resets_at else None
    if reset_at is not None and reset_at <= now:
        user.quota_remaining = user.quota_total
    if reset_at is None or reset_at <= now:
        user.quota_resets_at = next_month_start(now)


def _same_billing_month(log: UsageLog, now: datetime) -> bool:
    return month_start(_as_utc(log.timestamp)) == month_start(now)


def _reservation_split(log: UsageLog) -> tuple[int, int]:
    """Return (monthly, purchased) reservation portions.

    Older rows predate purchased credits and are treated as monthly quota rows.
    """
    detail = log.detail if isinstance(log.detail, dict) else {}
    split = detail.get("reserved_split") if isinstance(detail.get("reserved_split"), dict) else {}
    monthly = max(0, int(split.get("monthly", log.reserved_credits) or 0))
    purchased = max(0, int(split.get("purchased", 0) or 0))
    total = monthly + purchased
    if total != log.reserved_credits:
        monthly = min(max(0, log.reserved_credits), monthly)
        purchased = max(0, log.reserved_credits - monthly)
    return monthly, purchased


def _restore_reservation(user: User, log: UsageLog, *, restore_monthly: bool) -> tuple[int, int]:
    monthly, purchased = _reservation_split(log)
    if restore_monthly:
        user.quota_remaining += monthly
    user.purchased_credits_remaining += purchased
    return monthly if restore_monthly else 0, purchased


async def _lock_account(db: AsyncSession, user_id: str) -> User | None:
    # A request can already have a User in its identity map from authentication.
    # The lock must also refresh the snapshot after waiting for another writer.
    return await db.scalar(
        select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
    )


async def _lock_reservation(
    db: AsyncSession, reservation: UsageReservation,
) -> tuple[User | None, UsageLog | None]:
    # All debit, refund and expiry paths take the account lock before any
    # ledger row. A stale attempt may already be finalized by another request.
    account_id = await db.scalar(select(UsageLog.user_id).where(UsageLog.id == reservation.log_id))
    if account_id is None:
        return None, None
    account = await _lock_account(db, account_id)
    log = await db.scalar(
        select(UsageLog).where(UsageLog.id == reservation.log_id, UsageLog.user_id == account_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    return account, log


async def _consume_purchased_grants(db: AsyncSession, user_id: str, amount: int) -> int:
    """Consume oldest purchased grants so order-level balances remain auditable."""
    remaining = max(0, amount)
    if not remaining:
        return 0
    grants = (
        await db.execute(
            select(CreditGrant)
            .where(
                CreditGrant.user_id == user_id,
                CreditGrant.remaining_credits > 0,
                CreditGrant.kind.in_(["purchase", "manual", "refund"]),
            )
            .order_by(CreditGrant.created_at, CreditGrant.id)
            .with_for_update().execution_options(populate_existing=True)
        )
    ).scalars().all()
    consumed = 0
    for grant in grants:
        take = min(remaining, grant.remaining_credits)
        grant.remaining_credits -= take
        consumed += take
        remaining -= take
        if not remaining:
            break
    return consumed


async def _charge_current_balance(db: AsyncSession, user: User, amount: int) -> tuple[int, int]:
    """Consume monthly allowance first, then purchased credits."""
    amount = max(0, amount)
    from_monthly = min(amount, max(0, user.quota_remaining))
    user.quota_remaining -= from_monthly
    remaining = amount - from_monthly
    from_purchased = min(remaining, max(0, user.purchased_credits_remaining))
    user.purchased_credits_remaining -= from_purchased
    consumed = await _consume_purchased_grants(db, user.id, from_purchased)
    if consumed < from_purchased:
        # The aggregate balance is the serialization point. A short grant
        # ledger can only happen after manual database edits; keep the user
        # balance conservative rather than minting an untraceable debit.
        user.purchased_credits_remaining += from_purchased - consumed
        from_purchased = consumed
    return from_monthly + from_purchased, from_purchased


async def _release_expired_reservations(
    db: AsyncSession,
    user: User,
    now: datetime,
) -> bool:
    rows = (
        await db.execute(
            select(UsageLog)
            .where(
                UsageLog.user_id == user.id,
                UsageLog.status == "reserved",
                UsageLog.reservation_expires_at <= now,
            )
            .with_for_update().execution_options(populate_existing=True)
        )
    ).scalars().all()
    for log in rows:
        _restore_reservation(user, log, restore_monthly=_same_billing_month(log, now))
        log.status = "released"
        log.credits = 0
        log.finalized_at = now
        log.reservation_expires_at = None
        log.detail = {**(log.detail or {}), "release_reason": "reservation_expired"}
    return bool(rows)


def generation_price_class(model_tier: str) -> str:
    return "advanced" if model_tier == "premium" else "basic"


def generation_reservation_quote(
    rates: dict[str, int], *, model_tier: str, prompt_tokens: int, target_words: int
) -> tuple[str, int]:
    """Return the class and maximum credit hold, without consuming any balance."""
    price_class = generation_price_class(model_tier)
    max_completion_tokens = min(32_000, max(800, int(target_words * 1.8)))
    return price_class, calculate_credits(
        rates,
        price_class,
        prompt_tokens=prompt_tokens,
        cached_tokens=0,
        completion_tokens=max_completion_tokens,
    )


async def reserve_generation(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str | None,
    feature: str,
    model: str,
    model_tier: str,
    prompt_tokens: int,
    target_words: int,
    expected_quote: PlatformQuote | None = None,
    expected_rate_id: str | None = None,
) -> UsageReservation:
    user = await _lock_account(db, user_id)
    if user is None:
        raise ValueError("user not found")
    now = datetime.now(UTC)
    _reset_quota_if_due(user, now)
    await _release_expired_reservations(db, user, now)
    rates = await get_credit_rates(db)
    price_class, reserved = generation_reservation_quote(
        rates, model_tier=model_tier, prompt_tokens=prompt_tokens, target_words=target_words
    )
    rate_id = generation_rate_id(rates, price_class)
    if (
        (expected_rate_id is not None and expected_rate_id != rate_id)
        or (expected_quote is not None and (
            expected_quote.rate_id != rate_id or reserved > expected_quote.estimated_reserved_credits
        ))
    ):
        await db.rollback()
        raise GenerationPriceChanged()
    available = user.quota_remaining + user.purchased_credits_remaining
    if reserved > available:
        remaining = available
        await db.rollback()
        raise InsufficientCreditsError(required=reserved, remaining=remaining)
    monthly_reserved = min(reserved, user.quota_remaining)
    purchased_reserved = reserved - monthly_reserved
    user.quota_remaining -= monthly_reserved
    user.purchased_credits_remaining -= purchased_reserved
    log = UsageLog(
        user_id=user.id,
        project_id=project_id,
        feature=feature,
        model=model,
        prompt_tokens=prompt_tokens,
        reserved_credits=reserved,
        credits=0,
        status="reserved",
        detail={
            "price_class": price_class,
            "rates": rates,
            **({"quoted": True} if expected_quote is not None else {}),
            "reserved_split": {"monthly": monthly_reserved, "purchased": purchased_reserved},
        },
        timestamp=now,
        reservation_expires_at=now + timedelta(hours=1),
    )
    db.add(log)
    await db.commit()
    await db.refresh(log)
    return UsageReservation(log_id=log.id, reserved_credits=reserved)


async def reserve_fixed_credits(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str,
    feature: str,
    model: str,
    credits: int,
    commit: bool = True,
) -> UsageReservation:
    """Reserve a configured per-operation price without token-based estimation."""
    if credits <= 0:
        raise ValueError("fixed credit price must be positive")
    user = await _lock_account(db, user_id)
    if user is None:
        raise ValueError("user not found")
    now = datetime.now(UTC)
    _reset_quota_if_due(user, now)
    await _release_expired_reservations(db, user, now)
    available = user.quota_remaining + user.purchased_credits_remaining
    if credits > available:
        await db.rollback()
        raise InsufficientCreditsError(required=credits, remaining=available)
    monthly_reserved = min(credits, user.quota_remaining)
    purchased_reserved = credits - monthly_reserved
    user.quota_remaining -= monthly_reserved
    user.purchased_credits_remaining -= purchased_reserved
    log = UsageLog(
        user_id=user.id,
        project_id=project_id,
        feature=feature,
        model=model,
        prompt_tokens=0,
        reserved_credits=credits,
        credits=0,
        status="reserved",
        detail={
            "billing_mode": "fixed_image",
            "unit_price_credits": credits,
            "reserved_split": {"monthly": monthly_reserved, "purchased": purchased_reserved},
        },
        timestamp=now,
        reservation_expires_at=now + timedelta(hours=1),
    )
    db.add(log)
    if commit:
        await db.commit()
        await db.refresh(log)
    else:
        await db.flush()
    return UsageReservation(log_id=log.id, reserved_credits=credits)


async def _settle_reserved_balance(db: AsyncSession, log: UsageLog, user: User, actual: int) -> int:
    same_month = _same_billing_month(log, datetime.now(UTC))
    if same_month:
        _restore_reservation(user, log, restore_monthly=True)
        charged, _ = await _charge_current_balance(db, user, actual)
    else:
        monthly_reserved, purchased_reserved = _reservation_split(log)
        user.purchased_credits_remaining += purchased_reserved
        purchased_charge = min(max(0, actual - monthly_reserved), purchased_reserved)
        purchased_charge = await _consume_purchased_grants(db, user.id, purchased_charge)
        user.purchased_credits_remaining -= purchased_charge
        charged = min(actual, monthly_reserved + purchased_reserved)
    return charged


async def settle_fixed_credits(db: AsyncSession, reservation: UsageReservation) -> int:
    user, log = await _lock_reservation(db, reservation)
    if log is None or log.status != "reserved":
        return log.credits if log else 0
    if (log.detail or {}).get("billing_mode") != "fixed_image":
        raise ValueError("reservation is not fixed-price image usage")
    if user is None:
        raise ValueError("usage user not found")
    actual = log.reserved_credits
    charged = await _settle_reserved_balance(db, log, user, actual)
    log.credits = charged
    log.status = "completed"
    log.reservation_expires_at = None
    log.finalized_at = datetime.now(UTC)
    log.detail = {**(log.detail or {}), "calculated_credits": actual, "unbilled_credits": actual - charged}
    return charged


def _attach_usage(log: UsageLog, measurement: GenerationUsage, *, interrupted: bool = False) -> None:
    log.provider_requests = measurement.attempts
    log.usage_estimated = measurement.source != "reported"
    log.detail = {**(log.detail or {}), **measurement.detail, "interrupted": interrupted}
    if interrupted:
        log.prompt_tokens = measurement.prompt_tokens
        log.cached_tokens = measurement.cached_tokens
        log.completion_tokens = measurement.completion_tokens


async def settle_generation(
    db: AsyncSession,
    reservation: UsageReservation,
    *,
    run_id: str | None,
    prompt_tokens: int,
    cached_tokens: int,
    completion_tokens: int,
    measurement: GenerationUsage | None = None,
) -> int:
    user, log = await _lock_reservation(db, reservation)
    if log is None or log.status != "reserved":
        return log.credits if log else 0
    if user is None:
        raise ValueError("usage user not found")
    rates = _validated_rates((log.detail or {}).get("rates"))
    actual = calculate_credits(
        rates,
        (log.detail or {}).get("price_class", "basic"),
        prompt_tokens=prompt_tokens,
        cached_tokens=cached_tokens,
        completion_tokens=completion_tokens,
    )
    # A provider can report more tokens than requested. A confirmed ceiling
    # applies to the station credits only, never to an external personal key.
    billable = min(actual, log.reserved_credits) if (log.detail or {}).get("quoted") else actual
    charged = await _settle_reserved_balance(db, log, user, billable)
    log.run_id = run_id
    if measurement is not None:
        _attach_usage(log, measurement)
    log.prompt_tokens = max(0, prompt_tokens)
    log.cached_tokens = min(log.prompt_tokens, max(0, cached_tokens))
    log.completion_tokens = max(0, completion_tokens)
    log.credits = charged
    log.status = "completed"
    log.reservation_expires_at = None
    log.finalized_at = datetime.now(UTC)
    log.detail = {**(log.detail or {}), "calculated_credits": actual, "unbilled_credits": actual - charged}
    return charged


async def release_reservation(
    db: AsyncSession, reservation: UsageReservation, *, reason: str,
    measurement: GenerationUsage | None = None, run_id: str | None = None,
) -> None:
    user, log = await _lock_reservation(db, reservation)
    if log is None or log.status != "reserved":
        return
    now = datetime.now(UTC)
    if user is not None:
        _restore_reservation(user, log, restore_monthly=_same_billing_month(log, now))
    log.status = "released"
    log.reservation_expires_at = None
    log.credits = 0
    log.finalized_at = now
    log.detail = {**(log.detail or {}), "release_reason": reason[:100]}
    if measurement is not None:
        log.run_id = run_id
        _attach_usage(log, measurement, interrupted=True)


async def record_user_key_generation(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: str | None,
    feature: str,
    model: str,
    run_id: str | None,
    config_id: str,
    prompt_tokens: int,
    cached_tokens: int,
    completion_tokens: int,
    estimated: bool = False,
    measurement: GenerationUsage | None = None,
    interrupted: bool = False,
) -> UsageLog:
    """Record externally billed token use without touching the platform quota."""
    now = datetime.now(UTC)
    log = UsageLog(
        user_id=user_id,
        project_id=project_id,
        run_id=run_id,
        feature=feature,
        model=model[:100],
        usage_estimated=estimated,
        prompt_tokens=max(0, prompt_tokens),
        cached_tokens=min(max(0, prompt_tokens), max(0, cached_tokens)),
        completion_tokens=max(0, completion_tokens),
        reserved_credits=0,
        credits=0,
        status="interrupted" if interrupted else "completed",
        detail={"billing_mode": "user_key", "model_config_id": config_id},
        timestamp=now,
        finalized_at=now,
    )
    if measurement is not None:
        _attach_usage(log, measurement, interrupted=interrupted)
    db.add(log)
    await db.flush()
    return log


async def ensure_current_quota(db: AsyncSession, user_id: str) -> User:
    user = await _lock_account(db, user_id)
    if user is None:
        raise ValueError("user not found")
    before = (user.quota_remaining, user.quota_resets_at)
    now = datetime.now(UTC)
    _reset_quota_if_due(user, now)
    released = await _release_expired_reservations(db, user, now)
    if released or before != (user.quota_remaining, user.quota_resets_at):
        await db.commit()
    return user
