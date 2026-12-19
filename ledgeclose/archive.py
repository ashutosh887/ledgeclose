"""Archive a run's outputs to S3: s3://<bucket>/runs/<run_id>/.

Uploads the controller's exception list, the decisions, the close summary, the run meta and the
step-level trace, each with server-side encryption, then a manifest.json listing every object's key,
size and SHA-256. The manifest also names the exception list's key and hash, so anyone holding the
sealed exception list can check it against the archived copy.

Bucket: LEDGECLOSE_RUNS_BUCKET, else runs_bucket in out/aws_resources.json.
archive_run returns the s3:// URI of the run folder, or None when offline (LEDGECLOSE_OFFLINE=1),
unconfigured or on any error. It never raises: archiving is a record of the run, not part of the pay path.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

from . import aws_guards

ARCHIVED = ("exception_list.md", "decisions.csv", "exceptions.csv", "journal_entries.csv", "payments.jsonl",
            "intercompany.json", "close_summary.json", "run_meta.json")


def runs_bucket() -> str | None:
    return os.environ.get("LEDGECLOSE_RUNS_BUCKET", "").strip() or aws_guards.load_resources().get("runs_bucket") or None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _content_type(name: str) -> str:
    return {".md": "text/markdown", ".csv": "text/csv", ".json": "application/json", ".jsonl": "application/x-ndjson"}.get(
        Path(name).suffix, "application/octet-stream")


def archive_run(out_dir: Path | str, run_id: str, trace_path: Path | str | None = None, client=None, bucket: str | None = None) -> str | None:
    if aws_guards.offline():
        return None
    bucket = bucket or runs_bucket()
    if not bucket:
        return None
    try:
        out_dir = Path(out_dir)
        files = [(n, out_dir / n) for n in ARCHIVED if (out_dir / n).is_file()]
        if trace_path and Path(trace_path).is_file():
            files.append((f"trace/{Path(trace_path).name}", Path(trace_path)))
        if not files:
            return None
        s3 = client or aws_guards._client("s3")
        prefix = f"runs/{run_id}/"
        objects = []
        for name, path in files:
            key = prefix + name
            sha = _sha256(path)
            with path.open("rb") as body:
                s3.put_object(Bucket=bucket, Key=key, Body=body, ServerSideEncryption="AES256",
                              ContentType=_content_type(name), Metadata={"sha256": sha, "run-id": run_id})
            objects.append({"name": name, "key": key, "bytes": path.stat().st_size, "sha256": sha})
        ex = next((o for o in objects if o["name"] == "exception_list.md"), None)
        try:  # the close's own seal (over decisions and exceptions), printed inside exception_list.md
            seal = json.loads((out_dir / "close_summary.json").read_text()).get("exception_list_sha256")
        except Exception:
            seal = None
        manifest = {"run_id": run_id, "bucket": bucket, "archived_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "exception_list_key": ex["key"] if ex else None, "exception_list_sha256": ex["sha256"] if ex else None,
                    "close_seal_sha256": seal,
                    "objects": objects}
        body = json.dumps(manifest, indent=1).encode()
        (out_dir / "manifest.json").write_bytes(body)
        s3.put_object(Bucket=bucket, Key=prefix + "manifest.json", Body=body, ServerSideEncryption="AES256",
                      ContentType="application/json")
        return f"s3://{bucket}/{prefix}"
    except Exception as e:  # never break a run over its archive copy
        msg = re.sub(r"\b\d{12}\b", "<acct>", str(e))[:200]
        print(f"[archive] skipped: {type(e).__name__}: {msg}", file=sys.stderr)
        return None
