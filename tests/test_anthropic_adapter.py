"""No API key needed: a local fake of the streaming Messages endpoint drives the real Anthropic SDK adapter."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from skylark.env.sim import SimEnv
from skylark.pipeline.parser import JsonlStream

SEEN = {}


def sse(kind, data):
    return f"event: {kind}\ndata: {json.dumps(data)}\n\n".encode()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_POST(self):
        SEEN["path"] = self.path
        SEEN["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        w = self.wfile.write
        w(sse("message_start", {"type": "message_start", "message": {
            "id": "msg_1", "type": "message", "role": "assistant", "model": SEEN["body"]["model"], "content": [],
            "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 812, "output_tokens": 1}}}))
        w(sse("content_block_start", {"type": "content_block_start", "index": 0,
                                      "content_block": {"type": "text", "text": ""}}))
        for piece in ['{"action":"click","x":500,', '"y":250,"target":"Save"}\n{"action":', '"done"}']:
            w(sse("content_block_delta", {"type": "content_block_delta", "index": 0,
                                          "delta": {"type": "text_delta", "text": piece}}))
            self.wfile.flush()
        w(sse("content_block_stop", {"type": "content_block_stop", "index": 0}))
        w(sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                                "usage": {"output_tokens": 24}}))
        w(sse("message_stop", {"type": "message_stop"}))


@pytest.fixture
def server(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    yield srv
    srv.shutdown()


async def test_adapter_streams_parses_and_counts_tokens(server):
    from skylark.providers.anthropic import AnthropicProvider
    p = AnthropicProvider(rpm=100)
    assert p.model == "claude-haiku-5-5"
    parser, out = JsonlStream(), []
    async for chunk in p.stream(SimEnv().capture(), "click save", [], limit=1, scale=0.5):
        out += parser.feed(chunk)
    assert [o["action"] for o in out] == ["click", "done"]
    body = SEEN["body"]
    assert SEEN["path"].startswith("/v1/messages")
    assert body["thinking"] == {"type": "disabled"} and body["output_config"] == {"effort": "low"}
    assert body["messages"][0]["content"][0]["type"] == "image"
    assert p.in_tokens == 812 and p.out_tokens == 24 and p.cost_usd() > 0
    await p.aclose()


async def test_model_is_selectable_and_fresh_connection_mode_works(server):
    from skylark.providers.base import make_provider
    p = make_provider("anthropic:claude-sonnet-5-5")
    assert p.model == "claude-sonnet-5-5"
    out = [c async for c in p.stream(SimEnv().capture(), "click save", [], persistent=False)]
    assert out and SEEN["body"]["model"] == "claude-sonnet-5-5"
    await p.aclose()


def test_missing_key_gives_actionable_error(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    from skylark.providers.anthropic import AnthropicProvider
    with pytest.raises(RuntimeError, match="console.anthropic.com"):
        AnthropicProvider()
