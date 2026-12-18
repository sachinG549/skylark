PY=.venv/bin/python
setup:
	/opt/homebrew/bin/python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
check:
	$(PY) -m skylark check
test:
	$(PY) -m pytest -q
demo:
	$(PY) -m skylark demo --task shift_early
bench:            # keyless, permissionless, ~4 min
	$(PY) -m skylark bench --provider mock:medium --runs 5
bench-gemini:     # needs GEMINI_API_KEY (free). ~60 calls, rate-limited; stops cleanly if the daily quota runs out
	$(PY) -m skylark bench --provider gemini --runs 2 --tag gemini
voice-test:       # real streaming STT on synthesized speech
	$(PY) -m pytest -q tests/test_voice_optional.py
quickstart:
	./quickstart.sh
