"""Latency under load on the live service: N requests at concurrency C per endpoint; p50 / p95 / p99 / errors.

Usage: uv run python eval/load_test.py [BASE_URL] [--n 400] [--c 40]
Writes eval/load_test.json. Read-only endpoints only; nothing is paid or changed.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ENDPOINTS = ["/api/summary", "/api/exceptions", "/api/cash/summary", "/api/policy", "/api/steps"]


def hit(url: str) -> tuple[float, int]:
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ledgeclose-load-test"}), timeout=30) as r:
            r.read()
            code = r.status
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", 0) or 0
    return (time.perf_counter() - t) * 1000, code


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(p * len(xs)))], 1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default="https://d2z5tyti3w84fc.cloudfront.net")
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--c", type=int, default=40)
    a = ap.parse_args()
    for ep in ENDPOINTS:  # warm
        hit(a.base + ep)
    rows = []
    for ep in ENDPOINTS:
        t0 = time.perf_counter()
        with ThreadPoolExecutor(a.c) as ex:
            res = list(ex.map(hit, [a.base + ep] * a.n))
        wall = time.perf_counter() - t0
        lat = [ms for ms, _ in res]
        ok = sum(200 <= c < 300 for _, c in res)
        rows.append({"endpoint": ep, "requests": a.n, "concurrency": a.c, "ok": ok, "errors": a.n - ok,
                     "p50_ms": pct(lat, .5), "p95_ms": pct(lat, .95), "p99_ms": pct(lat, .99),
                     "mean_ms": round(statistics.mean(lat), 1), "rps": round(a.n / wall, 1)})
        print(json.dumps(rows[-1]))
    Path("eval/load_test.json").write_text(json.dumps({"base": a.base, "at": time.strftime("%Y-%m-%d %H:%M"), "rows": rows}, indent=1))


if __name__ == "__main__":
    main()
