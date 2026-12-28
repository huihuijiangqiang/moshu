"""Exercise real account locking with independent, already-authenticated sessions."""
import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from db.models_core import Project, User
from db.models_usage import CreditGrant, UsageLog
from services.usage import (
    InsufficientCreditsError, ensure_current_quota, month_start,
    release_reservation, reserve_fixed_credits, reserve_generation,
    settle_fixed_credits, settle_generation,
)
from tests.integration.conftest import requires_postgres

pytestmark = [pytest.mark.postgres, requires_postgres]


@asynccontextmanager
async def account_session(pg_engine):
    engine, schema = pg_engine
    async with engine.connect() as conn:
        await conn.execute(text(f'SET search_path TO "{schema}", public'))
        await conn.execute(text("SET lock_timeout = '5s'"))
        await conn.commit()
        async with AsyncSession(conn, expire_on_commit=False) as session:
            yield session


async def seed_balance(pg_engine, monthly, purchased=0):
    async with account_session(pg_engine) as db:
        db.add(User(
            id="author", name="author", quota_total=monthly, quota_remaining=monthly,
            purchased_credits_remaining=purchased,
        ))
        await db.flush()
        db.add(Project(id="book", owner_id="author", title="book"))
        if purchased:
            db.add(CreditGrant(
                id="grant", user_id="author", kind="purchase",
                credits=purchased, remaining_credits=purchased,
            ))
        await db.commit()


async def hold(db, fixed):
    common = dict(user_id="author", project_id="book", feature="test", model="writer")
    if fixed:
        return await reserve_fixed_credits(db, **common, credits=5)
    return await reserve_generation(db, **common, model_tier="main", prompt_tokens=123, target_words=1200)


@pytest.mark.parametrize("fixed", [True, False])
async def test_prior_user_read_does_not_stale_concurrent_authorizations(pg_engine, fixed):
    await seed_balance(pg_engine, 7)
    async with account_session(pg_engine) as first, account_session(pg_engine) as second:
        # Authentication loaded a User in each identity map before either hold.
        readers = [await db.get(User, "author") for db in (first, second)]
        assert [row.quota_remaining for row in readers] == [7, 7]
        results = await asyncio.gather(hold(first, fixed), hold(second, fixed), return_exceptions=True)
        refused = [err for err in results if isinstance(err, InsufficientCreditsError)]
        assert len(refused) == 1 and refused[0].remaining == 2
    async with account_session(pg_engine) as db:
        assert (await db.get(User, "author")).quota_remaining == 2
        assert (await db.scalars(select(UsageLog.reserved_credits))).all() == [5]


@pytest.mark.parametrize("fixed", [True, False])
async def test_delayed_release_after_settlement_is_a_noop(pg_engine, fixed):
    await seed_balance(pg_engine, 2, 8)
    async with account_session(pg_engine) as writer, account_session(pg_engine) as other:
        reservation = await hold(writer, fixed)
        cached_log = await other.get(UsageLog, reservation.log_id)
        assert cached_log.status == "reserved"
        if fixed:
            assert await settle_fixed_credits(writer, reservation) == 5
        else:
            assert await settle_generation(
                writer, reservation, run_id=None, prompt_tokens=123, cached_tokens=0, completion_tokens=2000
            ) == 5
        await writer.commit()
        await release_reservation(other, reservation, reason="late_cleanup")
        await other.commit()
    async with account_session(pg_engine) as db:
        user = await db.get(User, "author")
        assert (user.quota_remaining, user.purchased_credits_remaining) == (0, 5)
        assert (await db.get(CreditGrant, "grant")).remaining_credits == 5
        log = await db.get(UsageLog, reservation.log_id)
        assert (log.status, log.credits) == ("completed", 5)


async def test_previous_month_expiry_commits_only_purchased_refund(pg_engine):
    await seed_balance(pg_engine, 2, 8)
    async with account_session(pg_engine) as db:
        reservation = await hold(db, True)
        cached = await db.get(UsageLog, reservation.log_id)
        cached.timestamp = month_start(datetime.now(UTC)) - timedelta(hours=2)
        cached.reservation_expires_at = cached.timestamp + timedelta(hours=1)
        user = await db.get(User, "author")
        user.quota_remaining = user.quota_total
        await db.commit()
    # The reader closes without any subsequent application write or commit.
    async with account_session(pg_engine) as db:
        user = await ensure_current_quota(db, "author")
        assert (user.quota_remaining, user.purchased_credits_remaining) == (2, 8)
    async with account_session(pg_engine) as db:
        assert (await db.get(UsageLog, reservation.log_id)).status == "released"
        user = await db.get(User, "author")
        assert (user.quota_remaining, user.purchased_credits_remaining) == (2, 8)
        assert (await db.get(CreditGrant, "grant")).remaining_credits == 8
