"""Baseline vs tuned mouth-sync: analyse tester ratings.

Each session is assigned a ``mouth_sync`` arm (the app picks one at random
per session unless pinned). After the session the tester answers
"How natural did Sprout feel?" on a 1-5 scale; ratings land in the Redis
stream ``sprout:metrics:ratings``. See docs/NATURALNESS.md for the protocol.

Reports, per arm: n, mean, and the share of sessions rated "natural"
(4 or 5), plus tuned/baseline ratios with bootstrap 95% intervals. With small
samples the intervals are wide; read them before reading the ratios.

    uv run python bench/naturalness.py
    uv run python bench/naturalness.py --csv ratings.csv   # offline: columns mouth_sync,score
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import os
import random
import statistics
from collections.abc import Callable

from redis.asyncio import Redis

Ratings = dict[str, list[int]]


async def load_redis(url: str) -> Ratings:
    r = Redis.from_url(url, decode_responses=True)
    entries = await r.xrange("sprout:metrics:ratings")
    await r.aclose()
    out: Ratings = {"baseline": [], "tuned": []}
    for _, f in entries:
        out.setdefault(f["mouth_sync"], []).append(int(f["score"]))
    return out


def load_csv(path: str) -> Ratings:
    out: Ratings = {"baseline": [], "tuned": []}
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            out.setdefault(row["mouth_sync"], []).append(int(row["score"]))
    return out


def top2(xs: list[int]) -> float:
    return sum(x >= 4 for x in xs) / len(xs)


def bootstrap_ratio(
    a: list[int], b: list[int], stat: Callable[[list[int]], float], n: int = 10_000, seed: int = 7
) -> tuple[float, float]:
    rng = random.Random(seed)
    ratios = []
    for _ in range(n):
        sa = [rng.choice(a) for _ in a]
        sb = [rng.choice(b) for _ in b]
        denom = stat(sb)
        if denom > 0:
            ratios.append(stat(sa) / denom)
    ratios.sort()
    return ratios[int(0.025 * len(ratios))], ratios[int(0.975 * len(ratios)) - 1]


def report(ratings: Ratings) -> None:
    base, tuned = ratings.get("baseline", []), ratings.get("tuned", [])
    for arm, xs in (("baseline", base), ("tuned", tuned)):
        if xs:
            mean = statistics.fmean(xs)
            print(f"{arm:<9} n={len(xs):<4} mean={mean:.2f}  natural(4-5)={top2(xs):.0%}")
        else:
            print(f"{arm:<9} n=0")
    if len(base) < 2 or len(tuned) < 2:
        print("\nnot enough ratings in both arms to compare yet")
        return
    print()
    for name, stat in (("mean score", statistics.fmean), ("share rated natural", top2)):
        b = stat(base)
        if b == 0:
            print(f"{name}: baseline is zero, ratio undefined")
            continue
        lo, hi = bootstrap_ratio(tuned, base, stat)
        print(f"{name}: tuned/baseline = {stat(tuned) / b:.2f}x  (95% CI {lo:.2f}-{hi:.2f})")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument(
        "--redis", default=os.environ.get("SPROUT_REDIS_URL", "redis://localhost:6379/0")
    )
    ap.add_argument("--csv")
    args = ap.parse_args()
    report(load_csv(args.csv) if args.csv else asyncio.run(load_redis(args.redis)))


if __name__ == "__main__":
    main()
