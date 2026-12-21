#!/usr/bin/env bash
# One command: virtualenv + packages (incl. on-device speech-to-text) + Skylark.app in ~/Applications, then opens it.
set -euo pipefail
cd "$(dirname "$0")"
PY=$(command -v python3.12 || command -v python3.11 || command -v python3.10 || true)
if [ -z "$PY" ]; then
  echo "Need Python 3.10 or newer. On a Mac:  brew install python@3.12   then run this again." >&2
  exit 1
fi
command -v clang >/dev/null || { echo "Need the Command Line Tools:  xcode-select --install" >&2; exit 1; }
[ -d .venv ] || "$PY" -m venv .venv
echo "Installing packages (first time: a few minutes) ..."
.venv/bin/pip install -q -r requirements.txt -r requirements-mic.txt
echo "Downloading the on-device speech model (~75 MB, once) ..."
.venv/bin/python -c "from faster_whisper import WhisperModel; WhisperModel('tiny.en', device='cpu', compute_type='int8')" >/dev/null
.venv/bin/python tools/build_app.py
open "$HOME/Applications/Skylark.app"
cat <<'MSG'

Skylark is running: look for its icon in the menu bar and the panel at the top right.
First time: grant Screen Recording (then quit and reopen Skylark), Accessibility, and paste your API key
(menu bar icon > API keys). Then press Control+Space and talk, or type a command in the panel.
Next time, open it from Finder > Applications or Spotlight ("Skylark").
MSG
