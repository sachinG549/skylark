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
echo "Demo: same task, three setups (normal loop / concurrent + guard / accessibility-tree hybrid)"
.venv/bin/python -m skylark demo --task shift_early
cat <<'MSG'

Next:
  make bench                                    full simulated benchmark (~4 min) -> results/mock-medium/
  make test                                     17 tests
  export GEMINI_API_KEY=...  (free key: https://aistudio.google.com/apikey)
  .venv/bin/python -m skylark live "click the apple menu" --provider gemini    # your real screen, dry-run
MSG
