"""No API key needed: spin up a local fake of the Gemini SSE endpoint and drive the real adapter against it."""
import json, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from skylark.env.sim import SimEnv
from skylark.nlu import Step
from skylark.pipeline.parser import JsonlStream

SEEN = {}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        body = json.dumps({"models": [
            {"name": "models/gemini-x-pro", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-x-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-x-flash-lite", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-x-flash-tts", "supportedGenerationMethods": ["generateContent"]}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        SEEN["path"] = self.path
        SEEN["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        for piece in ['```json\n{"action":"click","x":500,', '"y":250,"target":"Save"}\n{"action":', '"done"}\n```']:
            ev = {"candidates": [{"content": {"parts": [{"text": piece}]}}]}
            self.wfile.write(f"data: {json.dumps(ev)}\r\n\r\n".encode()); self.wfile.flush()


@pytest.fixture
def server(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr("skylark.providers.gemini.BASE", f"http://127.0.0.1:{srv.server_port}")
    yield srv
    srv.shutdown()


async def test_adapter_streams_parses_and_autoselects_model(server):
    from skylark.providers.gemini import GeminiProvider
    p = GeminiProvider(api_key="test", rpm=100)
    p.client.base_url = f"http://127.0.0.1:{server.server_port}"
    frame = SimEnv().capture()
    parser, out = JsonlStream(), []
    async for chunk in p.stream(frame, "click save", [], limit=1):
        out += parser.feed(chunk)
    assert [o["action"] for o in out] == ["click", "done"]
    assert p.model == "gemini-x-flash-lite"                       # lite flash preferred; tts/pro excluded
    assert SEEN["path"].startswith("/v1beta/models/gemini-x-flash-lite:streamGenerateContent")
    parts = SEEN["body"]["contents"][0]["parts"]
    assert "inlineData" in parts[1] and "Emit ONLY the next 1 action" in parts[0]["text"]
    await p.aclose()


async def test_rate_limiter_waits_before_timed_region():
    from skylark.providers.gemini import RateLimiter
    rl = RateLimiter(2)
    assert await rl.acquire() == 0 and await rl.acquire() == 0
    assert len(rl.win) == 2


def test_missing_key_gives_actionable_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False); monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    from skylark.providers.gemini import GeminiProvider
    with pytest.raises(RuntimeError, match="aistudio.google.com"):
        GeminiProvider()
