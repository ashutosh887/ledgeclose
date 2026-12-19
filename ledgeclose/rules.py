"""Tunables the post-deploy factory may change: ledgeclose/rules.json, or the file named by env LEDGECLOSE_RULES.
Read once at import; a process restart picks up an applied change."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("rules.json")
PATH = Path(os.environ.get("LEDGECLOSE_RULES") or DEFAULT_PATH)
RULES: dict = json.loads(PATH.read_text())


def patterns(key: str) -> list[re.Pattern]:
    return [re.compile(p) for p in RULES.get(key, [])]
