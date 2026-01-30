from __future__ import annotations

from bench.latency import pct, table
from bench.naturalness import bootstrap_ratio, top2


def test_percentiles_interpolate() -> None:
    assert pct([100, 200, 300, 400], 0.5) == 250
    assert pct([5], 0.95) == 5
    assert "p95" in table({"e2e": [1.0, 2.0]})


def test_naturalness_stats() -> None:
    assert top2([5, 4, 3, 1]) == 0.5
    lo, hi = bootstrap_ratio([5, 5, 4, 4], [3, 3, 2, 4], top2, n=500)
    assert 1.0 <= lo <= hi
