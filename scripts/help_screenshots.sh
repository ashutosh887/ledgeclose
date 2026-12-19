#!/usr/bin/env bash
# Regenerate the screenshots on the in-app Help page (web/public/help/<screen>.webp).
# Needs a running server with a fresh build: BASE defaults to http://localhost:8011.
# Usage: scripts/help_screenshots.sh [BASE] [screen ...]
set -euo pipefail
cd "$(dirname "$0")/.."
BASE="${1:-http://localhost:8011}"; shift || true
SCREENS=("$@")
[ ${#SCREENS[@]} -gt 0 ] || SCREENS=(home overview checklist ask exceptions signoff guard cash recon intercompany run policy flow rubric)
CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
OUT=web/public/help
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$OUT"
for s in "${SCREENS[@]}"; do
  # a throwaway profile per shot, so no state leaks between screens; Chrome exits after the shot
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --no-first-run --no-default-browser-check \
    --user-data-dir="$TMP/profile-$s" --force-prefers-reduced-motion \
    --window-size=1440,900 --virtual-time-budget=8000 \
    --screenshot="$TMP/$s.png" "$BASE/#/app/$s" >/dev/null 2>&1
  echo "captured $s"
done
uv run --quiet python - "$TMP" "$OUT" "${SCREENS[@]}" <<'PY'
import sys
from pathlib import Path
from PIL import Image
tmp, out, names = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
total = 0
for n in names:
    im = Image.open(tmp / f"{n}.png").convert("RGB")
    w = 1200
    im = im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)
    p = out / f"{n}.webp"
    im.save(p, "WEBP", quality=74, method=6)
    total += p.stat().st_size
print(f"{len(names)} screenshots, {total / 1024:.0f} KB written to {out}")
PY
