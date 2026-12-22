#!/usr/bin/env bash
# Exports the committed content of a branch (default: main) as a zip WITHOUT Git history, for a new repository.
#   ./tools/export_clean_copy.sh            → dist/footprint-tool-<date>.zip
#   ./tools/export_clean_copy.sh my-branch
set -euo pipefail
cd "$(dirname "$0")/.."
REF="${1:-main}"
mkdir -p dist
OUT="dist/footprint-tool-$(date +%Y%m%d).zip"
git archive --format=zip --prefix=footprint-tool/ -o "$OUT" "$REF"
echo "Clean copy of '$REF' (no history): $OUT"
echo "Files: $(unzip -l "$OUT" | tail -1 | awk '{print $2}')"
