#!/usr/bin/env bash
# One command: sets up a virtualenv, installs deps, and runs a narrated demo. No API key, no permissions.
set -euo pipefail
cd "$(dirname "$0")"
PY=$(command -v python3.12 || command -v python3.11 || command -v python3.10 || true)
if [ -z "$PY" ]; then
  echo "Need Python 3.10 or newer. On a Mac:  brew install python@3.12   then run this again." >&2
  exit 1
fi
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install -q -r requirements.txt
echo
echo "Demo: a two-step menu task, three setups (normal loop / concurrent + guard / + screen index)"
.venv/bin/python -m skylark demo --task menu
cat <<'MSG'

Next:
  make test                                     the test suite (~4 min, no key)
  make bench                                    full ladder, latencies replayed from real model calls (~15 min)
  export ANTHROPIC_API_KEY=...                  then: make bench-claude   (Claude Haiku 5.5, ~$0.10)
  .venv/bin/python -m skylark live "click the apple menu" --provider anthropic   # your real screen, dry-run
MSG
