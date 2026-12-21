PY=.venv/bin/python
setup:
	/opt/homebrew/bin/python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
app:              # build Skylark.app into ~/Applications and open it (first time: ./install-app.sh does everything)
	$(PY) tools/build_app.py && open "$(HOME)/Applications/Skylark.app"
check:
	$(PY) -m skylark check
test:
	$(PY) -m pytest -q
demo:
	$(PY) -m skylark demo --task menu
bench:            # keyless, permissionless: full ladder with latencies replayed from real Gemini calls, ~15 min
	$(PY) -m skylark bench --provider replay:results/gemini-free-tier --runs 5 --tag replay-gemini
bench-zero:       # the pipeline's own overhead: a model that answers instantly
	$(PY) -m skylark bench --provider mock:zero --runs 5 --tag mock-zero
bench-claude:     # needs ANTHROPIC_API_KEY. Claude Haiku 5.5 by default (~$0.10 for the whole run)
	$(PY) -m skylark bench --provider anthropic --runs 6 --tag claude-haiku-5-5
bench-gemini:     # needs GEMINI_API_KEY (free). Rate-limited; stops cleanly if the daily quota runs out
	$(PY) -m skylark bench --provider gemini --runs 3 --tag gemini
idle:             # model calls while nobody speaks
	$(PY) -m skylark idle --seconds 30
docs:             # numbers -> BENCHMARKS.md, challenges .docx (needs node), video (needs requirements-video.txt)
	$(PY) tools/doc_numbers.py && $(PY) tools/render_benchmarks.py
	cd tools && npm install --silent docx@9 && node make_challenges_doc.js
voice-test:       # real streaming STT on recorded speech
	$(PY) -m pytest -q tests/test_voice_optional.py
quickstart:
	./quickstart.sh
