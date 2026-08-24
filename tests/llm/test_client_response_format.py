import io
import json
import urllib.error
import urllib.request

import pytest

from llm.client import LLMError, chat


class _FakeResp:
    def __init__(self, payload: dict):
        self._payload = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _ok_body(content: str) -> dict:
    return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}


def test_chat_includes_response_format_when_given(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["body"] = json.loads(req.data)
        return _FakeResp(_ok_body('{"ok":true}'))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    result = chat(
        [{"role": "user", "content": "hi"}],
        response_format={"type": "json_schema", "json_schema": {"name": "plan"}},
    )

    assert result == '{"ok":true}'
    assert captured["body"]["response_format"] == {"type": "json_schema", "json_schema": {"name": "plan"}}


def test_chat_omits_response_format_by_default(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["body"] = json.loads(req.data)
        return _FakeResp(_ok_body("{}"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    chat([{"role": "user", "content": "hi"}])

    assert "response_format" not in captured["body"]


def test_chat_http_error_preserves_body_for_rejection_detection(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(
            url="http://x", code=400, msg="Bad Request",
            hdrs=None, fp=io.BytesIO(b'{"error":"response_format not supported by this model"}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(LLMError, match="response_format"):
        chat([{"role": "user", "content": "hi"}], response_format={"type": "json_schema"})


def test_chat_connection_error_says_unreachable_not_http_error(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(LLMError, match="unreachable"):
        chat([{"role": "user", "content": "hi"}])
