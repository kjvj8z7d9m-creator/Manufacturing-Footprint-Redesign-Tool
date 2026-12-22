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
# secrets never leave the machine: .env (LLM key) is git-ignored; refuse the export if one was committed anyway
if unzip -Z1 "$OUT" | grep -E '(^|/)\.env(\..+)?$' | grep -v '\.env\.example$' >/dev/null; then
  rm -f "$OUT"; echo "ERROR: a .env file is committed on '$REF' — remove it (it may hold an API key)" >&2; exit 1
fi
echo "Clean copy of '$REF' (no history): $OUT"
echo "Files: $(unzip -l "$OUT" | tail -1 | awk '{print $2}')"
