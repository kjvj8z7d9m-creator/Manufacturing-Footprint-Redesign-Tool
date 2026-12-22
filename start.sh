#!/usr/bin/env bash
# =============================================================================
# Footprint redesign tool — start everything in one command (macOS / Linux).
#
#   ./start.sh                 install, (re)build demo data if missing, open the dashboard
#   ./start.sh --update        also fetch the latest version of the code first (git pull, fast-forward only)
#   ./start.sh --port 8001     use another port
#
# Steps: 1) Python environment (conda env "footprint" if conda is installed, else a local .venv)
#        2) check that the port is free (nothing is ever killed)   3) optional git pull
#        4) install / update the packages   5) demo data + pipeline if there is no data yet
#        6) start the dashboard (Ctrl+C to stop)
#
# Data folder: <repo>/data by default. To use another folder (e.g. a OneDrive folder shared with the team):
#   export FOOTPRINT_DATA_DIR="$HOME/OneDrive - Firm/Client X/footprint-data"   (or data_dir: in config/project.yaml)
# Demo data is only generated in an EMPTY data folder: client files are never overwritten.
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")"
PORT=8000
UPDATE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --update) UPDATE=1 ;;
    --no-update) UPDATE=0 ;;   # kept for compatibility (no update is the default)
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
else
  if [ ! -f .venv/bin/activate ]; then
    echo "conda not found: creating a local virtual environment in .venv — first time only…"
    python3 -m venv .venv
  fi
  # shellcheck disable=SC1091
  . .venv/bin/activate
fi
python - <<'PY' || exit 1
import sys
if sys.version_info < (3, 11):
    sys.exit(f"Python {sys.version.split()[0]} found — Python 3.11 or newer is needed (install Miniconda, then re-run ./start.sh)")
print(f"Python {sys.version.split()[0]} ({sys.executable})")
PY

say "2/6 Checking that port $PORT is free"
if command -v lsof >/dev/null 2>&1 && lsof -ti :"$PORT" >/dev/null 2>&1; then
  echo "Port $PORT is already in use (a dashboard may still be running in another window)."
  echo "Stop it with Ctrl+C in that window, or start on another port:  ./start.sh --port $((PORT + 1))"
  exit 1
fi
echo "free"

if [ "$UPDATE" = 1 ] && git rev-parse --git-dir >/dev/null 2>&1; then
  say "3/6 Fetching the latest version"
  git pull --ff-only || echo "WARNING: could not update (local changes to the code?) — continuing with the current version"
else
  say "3/6 Code update skipped (use --update to fetch the latest version)"
fi

say "4/6 Packages"
python -m pip install -q -r requirements.txt

DATA_DIR="$(python -m backend.paths --dir)"
DATA_STATE="$(python -m backend.paths --state)"
echo "Data folder: $(python -m backend.paths)"
if [ "$DATA_STATE" = "empty" ]; then
  say "5/6 No data yet: generating the fictional demo data and running the pipeline (≈ 1 min)"
  python -m demo_data_generator.messy
  python -m demo_data_generator.client_answers
  python -m demo_data_generator.benchmarks --if-missing
  python -m backend.ingestion.run
  python -m backend.quality.run
  python -m backend.model.run
elif [ "$DATA_STATE" = "client_files" ]; then
  say "5/6 Client files found but no consolidated data: running the data pipeline (no demo data)"
  python -m backend.ingestion.run || echo "WARNING: the pipeline stopped (mapping to complete?) — fix it from the dashboard"
  python -m backend.quality.run || true
  python -m backend.model.run || true
else
  say "5/6 Data found ($DATA_DIR/consolidated)"
fi
if ! ls "$DATA_DIR"/scenarios/*/results.json >/dev/null 2>&1; then
  echo "No scenario computed yet: in the dashboard, Overview → Run optimisation (≈ 10 min for the 3 scenarios)."
fi

say "6/6 Dashboard — keep this window open, Ctrl+C to stop"
exec python -m backend.api.run --port "$PORT"
