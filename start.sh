#!/usr/bin/env bash
# =============================================================================
# Footprint redesign tool — start everything in one command (macOS / Linux).
#
#   ./start.sh                 update, install, (re)build demo data if missing, open the dashboard
#   ./start.sh --no-update     do not fetch the latest version from GitHub
#   ./start.sh --port 8001     use another port
#
# Steps: 1) Python environment (conda env "footprint", created with Python 3.12 if missing; else .venv)
#        2) stop a dashboard still running on the port   3) git pull (fast-forward only)
#        4) install / update the packages   5) demo data + pipeline if there is no data yet
#        6) start the dashboard (Ctrl+C to stop)
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")"
PORT=8000
UPDATE=1
while [ $# -gt 0 ]; do
  case "$1" in
    --no-update) UPDATE=0 ;;
    --port) PORT="$2"; shift ;;
    *) echo "Unknown option: $1"; exit 2 ;;
  esac
  shift
done
say() { printf "\n\033[1m▸ %s\033[0m\n" "$1"; }

say "1/6 Python environment"
if command -v conda >/dev/null 2>&1; then
  eval "$(conda shell.bash hook)"
  if ! conda activate footprint 2>/dev/null; then
    echo "Creating the conda environment 'footprint' (Python 3.12) — first time only…"
    conda create -y -q -n footprint python=3.12
    conda activate footprint
  fi
elif [ -f .venv/bin/activate ]; then
  # shellcheck disable=SC1091
  . .venv/bin/activate
fi
python - <<'PY' || exit 1
import sys
if sys.version_info < (3, 11):
    sys.exit(f"Python {sys.version.split()[0]} found — Python 3.11 or newer is needed (install Miniconda, then re-run ./start.sh)")
print(f"Python {sys.version.split()[0]} ({sys.executable})")
PY

say "2/6 Stopping a dashboard still running on port $PORT (if any)"
PIDS=$(lsof -ti :"$PORT" 2>/dev/null || true)
if [ -n "$PIDS" ]; then kill -9 $PIDS && echo "stopped"; else echo "none"; fi

if [ "$UPDATE" = 1 ] && git rev-parse --git-dir >/dev/null 2>&1; then
  say "3/6 Fetching the latest version"
  git pull --ff-only || echo "WARNING: could not update (local changes to the code?) — continuing with the current version"
else
  say "3/6 Update skipped"
fi

say "4/6 Packages"
python -m pip install -q -r requirements.txt

if [ ! -f data/consolidated/consolidated.xlsx ]; then
  say "5/6 No data yet: generating the fictional demo data and running the pipeline (≈ 1 min)"
  python -m demo_data_generator.messy
  python -m demo_data_generator.client_answers
  python -m backend.ingestion.run
  python -m backend.quality.run
  python -m backend.model.run
else
  say "5/6 Data found (data/consolidated)"
fi
if ! ls data/scenarios/*/results.json >/dev/null 2>&1; then
  echo "No scenario computed yet: in the dashboard, Overview → Run optimisation (≈ 10 min for the 3 scenarios)."
fi

say "6/6 Dashboard — keep this window open, Ctrl+C to stop"
exec python -m backend.api.run --port "$PORT"
