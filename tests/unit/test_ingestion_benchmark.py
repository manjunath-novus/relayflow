"""Timing math and failure handling should work without a database."""

import pytest
from httpx2 import AsyncClient, MockTransport, Response

from benchmarks.ingestion import Profile, percentile, submit


def test_nearest_rank_includes_the_tail_without_mutating_samples() -> None:
    samples = [100.0, *map(float, range(1, 100))]
    assert [percentile(samples, p) for p in (50, 95, 99, 100)] == [50, 95, 99, 100]
    assert samples[0] == 100
    assert percentile([3.5], 95) == 3.5
    with pytest.raises(ValueError):
        percentile([], 95)


@pytest.mark.parametrize("values", [(1, 1, 1), (5, 6, 1), (50, 33, 1), (50, 8, 0)])
def test_profile_bounds(values: tuple[int, int, int]) -> None:
    with pytest.raises(ValueError):
        Profile(*values)


def test_quota_covers_warmup_and_conflict_probe() -> None:
    assert Profile().quota == 120
    assert Profile(requests=500).quota == 509


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 503])
async def test_errors_cannot_inflate_throughput(status: int) -> None:
    transport = MockTransport(lambda request: Response(status))
    async with AsyncClient(transport=transport, base_url="http://localhost") as client:
        with pytest.raises(RuntimeError, match=f"HTTP {status}"):
            await submit(client, "event-0")
