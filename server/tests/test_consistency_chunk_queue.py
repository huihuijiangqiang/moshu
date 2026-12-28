"""Worker queue behavior without a model, database, or network connection."""

import asyncio

import pytest

from config import settings
from providers.consistency import ConsistencyProvider, ProviderResponseError, _map_chunks


def _chunks(monkeypatch):
    monkeypatch.setattr(settings, "consistency_chunk_chars", 32)
    monkeypatch.setattr(settings, "consistency_chunk_overlap_chars", 0)
    monkeypatch.setattr(settings, "consistency_chunk_concurrency", 2)
    return "".join(f"<p>段落{i}。" + "风" * 20 + "</p>" for i in range(8))


@pytest.mark.parametrize("phase", ["extract", "summary"])
@pytest.mark.asyncio
async def test_first_failure_stops_unsubmitted_calls_and_drains_active_requests(monkeypatch, phase):
    html = _chunks(monkeypatch)
    provider = ConsistencyProvider(client=object())
    started = []
    stopped = []
    both_started = asyncio.Event()

    async def call(client, payload, *, context):
        number = len(started)
        started.append(number)
        if number == 0:
            await both_started.wait()
            raise ProviderResponseError("bad gateway response")
        both_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append(number)

    monkeypatch.setattr(provider, "_call_with_retry", call)
    assert len(provider.split_content(html)) == 8
    with pytest.raises(ProviderResponseError, match="bad gateway"):
        if phase == "extract":
            await provider.extract_claims(html, "project", "chapter")
        else:
            await provider.generate_summary(html)
    assert started == [0, 1]
    assert stopped == [1]


@pytest.mark.asyncio
async def test_normal_completion_keeps_order_and_parallelism_bound(monkeypatch):
    chunks = ConsistencyProvider().split_content(_chunks(monkeypatch))
    first_can_finish = asyncio.Event()
    active = peak = 0
    completions = []

    async def process(chunk):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        if chunk.index == 0:
            await first_can_finish.wait()
        else:
            first_can_finish.set()
        completions.append(chunk.index)
        active -= 1
        return chunk.index

    assert await _map_chunks(chunks, process) == list(range(8))
    assert completions[0] == 1 and peak == 2 and active == 0
