"""
Tests the Anthropic-format AI client and agent loop with a pretend AI service (no internet, no key).
Run from the OkuAssistServer folder:   python -m unittest discover -s tests -v
"""
import asyncio
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import httpx  # noqa: F401
except ImportError:
    stub = types.ModuleType("httpx")
    stub.HTTPError = type("HTTPError", (Exception,), {})
    stub.Response = type("Response", (), {})
    stub.AsyncClient = object
    sys.modules["httpx"] = stub
try:
    import pydantic_settings  # noqa: F401
except ImportError:
    cfg = types.ModuleType("app.config")
    cfg.settings = types.SimpleNamespace(
        llm_base_url="https://ai.example/anthropic", llm_api_key="test-key", llm_model="test-model",
        llm_timeout_seconds=5, llm_max_tokens=100, llm_provider="anthropic",
    )
    sys.modules["app.config"] = cfg

from app import llm_anthropic as L  # noqa: E402
from app.config import settings  # noqa: E402


class NetErr(Exception):
    pass


class Resp:
    def __init__(self, status, body):
        self.status_code, self._b = status, body

    def json(self):
        return self._b


def fake_http(script, calls):
    class Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            calls.append((url, json, headers))
            item = script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

    return types.SimpleNamespace(AsyncClient=Client, HTTPError=NetErr, Response=Resp)


TEXT = {"content": [{"type": "text", "text": "Hello"}], "stop_reason": "end_turn"}
TOOL = {
    "content": [
        {"type": "thinking", "thinking": "hmm"},
        {"type": "text", "text": "Let me look."},
        {"type": "tool_use", "id": "tu_1", "name": "search_places", "input": {"query": "clinic"}},
    ],
    "stop_reason": "tool_use",
}


class PureTests(unittest.TestCase):
    def test_tools_converted(self):
        out = L.to_anthropic_tools([{"type": "function", "function": {"name": "a", "description": "d", "parameters": {"type": "object", "properties": {"x": {}}}}}])
        self.assertEqual(out, [{"name": "a", "description": "d", "input_schema": {"type": "object", "properties": {"x": {}}}}])

    def test_messages_start_with_user_and_alternate(self):
        hist = [
            {"role": "assistant", "content": "old"},
            {"role": "user", "content": "a"},
            {"role": "user", "content": "b"},
            {"role": "assistant", "content": "c"},
        ]
        m = L.history_to_messages(hist, "new question")
        self.assertEqual([x["role"] for x in m], ["user", "assistant", "user"])
        self.assertEqual(m[0]["content"], "a\nb")
        self.assertEqual(m[-1]["content"], "new question")

    def test_empty_history_still_one_user_message(self):
        self.assertEqual(L.history_to_messages([], "hi"), [{"role": "user", "content": "hi"}])

    def test_split_drops_thinking_and_keeps_tool_use(self):
        text, uses, keep = L.split_content(TOOL["content"])
        self.assertEqual(text, "Let me look.")
        self.assertEqual(uses, [{"id": "tu_1", "name": "search_places", "input": {"query": "clinic"}}])
        self.assertEqual([b["type"] for b in keep], ["text", "tool_use"])


class CallTests(unittest.TestCase):
    def setUp(self):
        self._real = L.httpx
        settings.llm_api_key = "test-key"
        settings.llm_base_url = "https://ai.example/anthropic/"
        settings.llm_model = "test-model"
        settings.llm_max_tokens = 100
        settings.llm_timeout_seconds = 5

    def tearDown(self):
        L.httpx = self._real

    def call(self, script):
        calls = []
        L.httpx = fake_http(list(script), calls)
        try:
            return asyncio.run(L.create_message("sys", [{"role": "user", "content": "hi"}], [])), calls, None
        except L.LlmError as e:
            return None, calls, e

    def test_request_shape(self):
        r, calls, err = self.call([Resp(200, TEXT)])
        self.assertIsNone(err)
        url, body, headers = calls[0]
        self.assertEqual(url, "https://ai.example/anthropic/v1/messages")
        self.assertEqual(headers["x-api-key"], "test-key")
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertEqual(body["system"], "sys")
        self.assertEqual(body["model"], "test-model")
        self.assertEqual(body["max_tokens"], 100)
        self.assertEqual(r, TEXT)

    def test_friendly_errors(self):
        for status, expect_status, word in ((401, 502, "key"), (403, 502, "key"), (404, 502, "LLM_MODEL"), (429, 429, "busy"), (500, 502, "500")):
            _, _, err = self.call([Resp(status, {"error": {"message": "x"}})])
            self.assertEqual(err.status, expect_status, status)
            self.assertIn(word, err.message, status)

    def test_network_error_is_503(self):
        _, _, err = self.call([NetErr("down")])
        self.assertEqual(err.status, 503)

    def test_missing_key(self):
        settings.llm_api_key = ""
        _, calls, err = self.call([Resp(200, TEXT)])
        self.assertEqual(err.status, 503)
        self.assertEqual(calls, [])

    def test_key_never_in_error_text(self):
        _, _, err = self.call([Resp(401, {"error": {"message": "bad key test-key"}})])
        self.assertNotIn("test-key", err.message)


if __name__ == "__main__":
    unittest.main()
