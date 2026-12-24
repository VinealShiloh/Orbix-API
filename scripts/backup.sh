#!/usr/bin/env bash
# scripts/backup.sh — take a compressed pg_dump of the platform DB.
#
# Usage:
#   DATABASE_URL=postgresql://... ./scripts/backup.sh [output_dir]
#
# Default output_dir is ./backups/. The file is named orbix_YYYYMMDD_HHMMSS.sql.gz.
#
# Used by the weekly GitHub Actions backup workflow (TODO) and by the
# quarterly restore drill (see tasks/BACKUPS.md). Do not pipe to anything
# clever — keep the dump command boring and inspectable.
set -euo pipefail

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "error: DATABASE_URL is not set" >&2
  exit 2
fi

OUT_DIR="${1:-./backups}"
mkdir -p "$OUT_DIR"

STAMP=$(date -u +%Y%m%d_%H%M%S)
OUT_FILE="$OUT_DIR/orbix_${STAMP}.sql.gz"

echo "→ dumping platform DB to $OUT_FILE"

# --no-owner / --no-acl: dump restores cleanly into any Postgres (no
#   role assumptions). Critical for the drill — and for a future buyer
#   who restores into their own infra.
# --format=plain: human-inspectable .sql under the gzip. Slightly larger
#   than custom format, but if something is wrong with the dump we can
#   zcat | less it. Drill-friendly.
pg_dump \
  --format=plain \
  --no-owner \
  --no-acl \
  "$DATABASE_URL" | gzip -9 > "$OUT_FILE"

SIZE=$(ls -lh "$OUT_FILE" | awk '{print $5}')
echo "→ done: $OUT_FILE ($SIZE)"

# Smoke-check the dump isn't empty / truncated. A real corrupt dump
# usually means a network blip mid-stream against a remote DB.
if [[ $(gzip -t "$OUT_FILE" 2>&1 || echo bad) ]]; then
  echo "warning: gzip integrity check produced output (may indicate truncation)" >&2
fi

# Print last few lines so a CI log shows the dump ended where pg_dump
# expects ('-- PostgreSQL database dump complete').
echo "→ tail of dump (sanity):"
gunzip -c "$OUT_FILE" | tail -3
