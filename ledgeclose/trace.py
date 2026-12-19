"""Step-level trace: one JSONL line per step per invoice (inputs, output, latency, cost, model)."""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from pathlib import Path


class Trace:
    def __init__(self, path: Path, run_id: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(path, "w")
        self.run_id = run_id
        self.cost_usd = 0.0

    def step(self, subject: str, step: str, inputs: dict, output: dict, latency_ms: float, cost_usd: float = 0.0, model: str | None = None) -> None:
        self.cost_usd += cost_usd
        self.f.write(json.dumps({"run_id": self.run_id, "subject": subject, "step": step, "inputs": inputs, "output": output,
                                 "latency_ms": round(latency_ms, 3), "cost_usd": round(cost_usd, 6), "model": model}, default=str) + "\n")

    @contextmanager
    def timed(self):
        t = time.perf_counter()
        box = {}
        yield box
        box["ms"] = (time.perf_counter() - t) * 1000

    def close(self) -> None:
        self.f.close()
