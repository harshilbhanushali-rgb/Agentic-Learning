#!/usr/bin/env bash
# Daily refresh of the Cortex product-doc chunks that Ask Naren searches (ADR 0020).
#
#   1. ops/sync_cortex.py             pull what changed in Cortex since the last checkpoint
#   2. ops/chunk_cortex.py            re-chunk; only new or changed chunks cost a model call
#   3. ops/load_cortex_pgvector.py    reconcile Postgres (brain.cortex_chunks) to the chunks
#
# Stops at the first step that fails; a later step never runs on a failed earlier one. Every
# step is safe to repeat, so a failed day is fixed by the next run. Output goes to
# Brain/logs/cortex_daily_<date>.log (git-ignored), every line timestamped in UTC.
#
# Needs, in Brain/.env (git-ignored; NEVER on the command line or in this file):
#   CORTEX_KB_BASE, CORTEX_KB_TOKEN      step 1 (Cortex Knowledge API)
#   the LLM gateway settings             step 2 (shared/gateway.py)
#   ASK_NAREN_CORTEX_LOADER_URL          step 3 (the ask_naren_cortex_loader login, migration 0004)
#
# Python: $CORTEX_PYTHON if set, else the repo's .venv, else Brain/.venv, else python3.
#
# Scheduling (cron, as the user that owns the checkout). 02:30 UTC, outside India's working day:
#   30 2 * * * /path/to/CS-platform/Brain/ops/cortex_daily.sh >/dev/null 2>&1
# The script writes its own log; cron only needs to start it. A run still going when the next
# one starts makes the new one exit at once (flock), so two runs never overlap.
set -euo pipefail

BRAIN="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO="$(cd "$BRAIN/.." && pwd)"
LOG_DIR="$BRAIN/logs"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/cortex_daily_$(date -u +%Y-%m-%d).log"

if [[ -n "${CORTEX_PYTHON:-}" ]]; then
  PY="$CORTEX_PYTHON"
elif [[ -x "$REPO/.venv/bin/python" ]]; then
  PY="$REPO/.venv/bin/python"
elif [[ -x "$BRAIN/.venv/bin/python" ]]; then
  PY="$BRAIN/.venv/bin/python"
else
  PY="python3"
fi

log() {
  printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >>"$LOG"
}

# Prefix each line of a step's output with a timestamp as it arrives.
stamp() {
  while IFS= read -r line; do
    printf '%s   %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$line"
  done >>"$LOG"
}

# One run at a time. The lock is held until this shell exits.
exec 9>"$LOG_DIR/.cortex_daily.lock"
if ! flock -n 9; then
  log "another cortex_daily run is in progress; exiting"
  exit 0
fi

step() {
  local name="$1"
  shift
  log "START $name"
  local started=$SECONDS
  # pipefail makes the pipeline's status the step's own, not stamp's.
  if ! (cd "$BRAIN" && PYTHONUNBUFFERED=1 "$PY" "$@" 2>&1) | stamp; then
    log "FAILED $name after $((SECONDS - started))s -- stopping; later steps not run"
    exit 1
  fi
  log "DONE $name in $((SECONDS - started))s"
}

log "cortex_daily starting (python: $PY)"
step sync  ops/sync_cortex.py
step chunk ops/chunk_cortex.py
step load  ops/load_cortex_pgvector.py --apply
log "cortex_daily finished"
