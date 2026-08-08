#!/bin/bash
# Devout Research Engine — install on VPS (no git auth needed)
set -euo pipefail

HIVE="${HIVE_ROOT:-/opt/hive}"
WORKDIR=/tmp/devout-research-engine-$$
BASE="${DEVOUT_RESEARCH_BASE:-https://raw.githubusercontent.com/zorbon24/devout-research-engine/main}"

echo "=== Devout Research Engine install ==="
echo "hive=$HIVE"

if [[ ! -d "$HIVE/hive" ]]; then
  echo "ERROR: $HIVE/hive not found — run on Devout VPS" >&2
  exit 1
fi

mkdir -p "$WORKDIR/hive_patch"
cd "$WORKDIR"

echo "Downloading package…"
curl -fsSL -o hive_patch/research_engine.py "$BASE/hive_patch/research_engine.py"
curl -fsSL -o hive_patch/install_research_engine.py "$BASE/hive_patch/install_research_engine.py"

# disk guard
FREE_KB=$(df -Pk "$HIVE" | awk 'NR==2{print $4}')
if [[ "${FREE_KB:-0}" -lt 200000 ]]; then
  echo "WARN: low disk (${FREE_KB}KB free). Continuing with stdlib-only engine."
fi

python3 hive_patch/install_research_engine.py

echo ""
echo "=== Smoke: research-run ==="
python3 - <<'PY' || true
import sys
sys.path.insert(0, "/opt/hive")
from hive.research_engine import run_research
out = run_research(
    "Perplexity AI product overview",
    slug="devout",
    topic="engine-install-smoke",
    max_queries=2,
    max_pages=3,
    fetch=True,
    save=True,
)
print("ok=", out.get("ok"), "mode=", out.get("mode"), "results=", out.get("result_count"), "path=", out.get("path"))
PY

rm -rf "$WORKDIR"
echo "=== Install complete ==="
echo "CLI:  python3 -m hive.cli research-run --slug devout 'your question'"
echo "API:  POST /devout/api/research/run  {\"question\":\"...\",\"slug\":\"devout\"}"
echo "Desk: Research packs card → Run research"
