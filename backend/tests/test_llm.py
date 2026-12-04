"""AnthropicLLM against a local stub of POST /v1/messages (streaming)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from llm import AnthropicLLM, LLMError, LLMRefusalError
from repair.diagnose import DIAGNOSIS_SCHEMA


class Stub:
    def __init__(self):
        self.requests = []
        self.mode = "ok"
        self.payload = {"root_cause": "x", "category": "authorization", "files": ["a.py"], "functions": ["f"], "recommended_fix": "y", "confidence": 0.9}


def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


def make_server(stub):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            stub.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
            if stub.mode == "auth":
                self.send_response(401)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}).encode())
                return
            stop = {"ok": "end_turn", "refusal": "refusal", "max_tokens": "max_tokens"}[stub.mode]
            text = json.dumps(stub.payload) if stub.mode == "ok" else ""
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            msg = {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 12, "output_tokens": 1}}
            self.wfile.write(sse("message_start", {"type": "message_start", "message": msg}))
            self.wfile.write(sse("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}))
            if text:
                self.wfile.write(sse("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}))
            self.wfile.write(sse("content_block_stop", {"type": "content_block_stop", "index": 0}))
            self.wfile.write(sse("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 20}}))
            self.wfile.write(sse("message_stop", {"type": "message_stop"}))

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def stub_llm(settings, monkeypatch):
    stub = Stub()
    server = make_server(stub)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-stub")
    settings.llm_provider = "anthropic"
    settings.llm_base_url = f"http://127.0.0.1:{server.server_address[1]}"
    llm = AnthropicLLM(settings)
    llm._client = llm._client.with_options(max_retries=0)
    yield stub, llm
    server.shutdown()


async def test_request_shape_and_json_parsing(stub_llm):
    stub, llm = stub_llm
    out = await llm.generate_json(task="diagnose", system="sys", prompt="hello", schema=DIAGNOSIS_SCHEMA)
    assert out == stub.payload
    req = stub.requests[0]
    body, headers = req["body"], {k.lower(): v for k, v in req["headers"].items()}
    assert req["path"].startswith("/v1/messages")
    assert body["model"] == "claude-opus-5-5"
    assert body["stream"] is True
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"]["effort"] == "high"
    assert body["output_config"]["format"] == {"type": "json_schema", "schema": DIAGNOSIS_SCHEMA}
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in headers.get("anthropic-beta", "")
    assert body["system"] == "sys" and body["messages"] == [{"role": "user", "content": "hello"}]
    assert "temperature" not in body and "budget_tokens" not in json.dumps(body)
    # SDK 2.x sends the key as a bearer token; older versions used x-api-key
    assert headers.get("x-api-key") == "sk-ant-test-stub" or headers.get("authorization") == "Bearer sk-ant-test-stub"


async def test_refusal_is_surfaced(stub_llm):
    stub, llm = stub_llm
    stub.mode = "refusal"
    with pytest.raises(LLMRefusalError):
        await llm.generate_json(task="patch", system="s", prompt="p", schema=DIAGNOSIS_SCHEMA)


async def test_max_tokens_is_surfaced(stub_llm):
    stub, llm = stub_llm
    stub.mode = "max_tokens"
    with pytest.raises(LLMError, match="DARWIN_LLM_MAX_TOKENS"):
        await llm.generate_json(task="patch", system="s", prompt="p", schema=DIAGNOSIS_SCHEMA)


async def test_auth_error_is_actionable(stub_llm):
    stub, llm = stub_llm
    stub.mode = "auth"
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        await llm.generate_json(task="diagnose", system="s", prompt="p", schema=DIAGNOSIS_SCHEMA)


async def test_fallbacks_can_be_disabled(stub_llm, settings):
    stub, _ = stub_llm
    settings.llm_fallbacks = False
    llm = AnthropicLLM(settings)
    await llm.generate_json(task="diagnose", system="s", prompt="p", schema=DIAGNOSIS_SCHEMA)
    assert "fallbacks" not in stub.requests[-1]["body"]
