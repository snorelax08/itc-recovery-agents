"""Talks to a small fake OpenAI-compatible server, to check the client itself."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from itc.llm import LLM, ModelUnavailable


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr("itc.llm.time.sleep", lambda s: None)
    got, queue = [], []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            status, body = queue.pop(0) if queue else (503, {})
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield LLM(f"http://127.0.0.1:{s.server_port}/v1", "m", seed=3), got, queue
    s.shutdown()


def answer(**message):
    return 200, {"id": "x", "object": "chat.completion", "created": 1, "model": "m",
                 "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", **message}}],
                 "usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}}  # fmt: skip


def tool(args):
    return {"content": None, "tool_calls": [{"id": "1", "type": "function", "function": {"name": "t", "arguments": args}}]}


def test_tool_call_and_retry_after_outage(server):
    llm, got, queue = server
    queue += [(503, {}), answer(**tool('{"a": 1}'))]
    r = llm.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function", "function": {"name": "t", "parameters": {}}}])
    assert r.tool_calls == [{"id": "1", "name": "t", "args": {"a": 1}}] and (r.tokens_in, r.tokens_out) == (7, 2)
    assert len(got) == 2 and (got[0]["seed"], got[1]["seed"]) == (3, 1003)


def test_broken_arguments_do_not_crash(server):
    llm, _, queue = server
    queue.append(answer(**tool('{"a": ')))
    assert llm.chat([{"role": "user", "content": "hi"}]).tool_calls[0]["args"] == {}


def test_schema_is_sent(server):
    llm, got, queue = server
    queue.append(answer(content="{}"))
    llm.chat([{"role": "user", "content": "hi"}], schema={"type": "object"})
    assert got[0]["response_format"]["type"] == "json_schema"


def test_gives_up_with_a_clear_error(server):
    with pytest.raises(ModelUnavailable, match="4 tries"):
        server[0].chat([{"role": "user", "content": "hi"}])
