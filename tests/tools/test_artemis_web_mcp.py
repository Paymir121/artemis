"""Tests for the built-in artemis-web MCP server (search + HTTP GET)."""

from io import BytesIO
from pathlib import Path

from config.manager import builtin_mcp_servers, builtin_mcp_spec
from tools.artemis_web_mcp import (
    html_to_text,
    http_get,
    parse_ddg_results,
    unwrap_ddg_url,
    validate_public_http_url,
    web_search,
)
from tools.mcp_client import McpClient

_DDG_HTML = """
<html><body>
  <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.ozon.ru%2Fchair">Ozon chair 12k</a>
  <div class="result__snippet">Office chair, 12 990 ₽</div>
  <a class="result__a" href="https://example.com/other">Other shop</a>
  <div class="result__snippet">Another listing</div>
</body></html>
"""


class _Hdr:
    def __init__(self, mapping: dict):
        self._d = {k.lower(): v for k, v in mapping.items()}

    def get(self, key, default=""):
        return self._d.get(str(key).lower(), default)


class _FakeResp:
    def __init__(self, body: bytes, content_type: str = "text/html"):
        self._buf = BytesIO(body)
        self.headers = _Hdr({"Content-Type": content_type, "Content-Encoding": ""})

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeOpener:
    def __init__(self, body: bytes, content_type: str = "text/html"):
        self.body = body
        self.content_type = content_type
        self.last_req = None

    def open(self, req, timeout=None):
        self.last_req = req
        return _FakeResp(self.body, self.content_type)


def test_builtin_includes_artemis_web():
    names = {s["name"] for s in builtin_mcp_servers()}
    assert "artemis-web" in names
    script = Path(builtin_mcp_spec("artemis-web")["command"][-1])
    assert script.is_file()


def test_validate_blocks_private_and_non_http():
    assert validate_public_http_url("") == "missing url"
    assert "only http/https" in validate_public_http_url("file:///etc/passwd")
    assert "only http/https" in validate_public_http_url("ftp://example.com/")
    assert "blocked" in validate_public_http_url("http://localhost/secret")
    assert "blocked" in validate_public_http_url("http://127.0.0.1/")
    assert "blocked" in validate_public_http_url("http://10.0.0.5/x")
    assert "blocked" in validate_public_http_url("http://192.168.1.1/")
    assert "blocked" in validate_public_http_url("http://169.254.169.254/latest")
    assert "blocked" in validate_public_http_url("http://[::1]/")
    assert validate_public_http_url("http://1.1.1.1/dns") == ""


def test_html_to_text_drops_script_and_collapses():
    text = html_to_text("<html><script>alert(1)</script><p>Hello   chair</p><div>12k</div></html>")
    assert "alert" not in text
    assert "Hello chair" in text
    assert "12k" in text


def test_unwrap_ddg_url_extracts_uddg():
    href = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.ozon.ru%2Fproduct%2F1"
    assert unwrap_ddg_url(href) == "https://www.ozon.ru/product/1"


def test_parse_ddg_results_reads_title_url_snippet():
    results = parse_ddg_results(_DDG_HTML, max_results=5)
    assert len(results) == 2
    assert results[0]["title"] == "Ozon chair 12k"
    assert results[0]["url"] == "https://www.ozon.ru/chair"
    assert "12 990" in results[0]["snippet"]
    assert results[1]["url"] == "https://example.com/other"


def test_http_get_rejects_localhost_without_network():
    out = http_get("http://127.0.0.1/")
    assert out.startswith("error:")
    assert "blocked" in out


def test_http_get_strips_html(monkeypatch):
    opener = _FakeOpener(b"<html><script>x</script><p>Office chair 19990</p></html>")
    monkeypatch.setattr("tools.artemis_web_mcp.urllib.request.build_opener", lambda *a, **k: opener)
    text = http_get("http://1.1.1.1/item")
    assert "Office chair 19990" in text
    assert "x" not in text


def test_web_search_formats_results(monkeypatch):
    opener = _FakeOpener(_DDG_HTML.encode("utf-8"))
    monkeypatch.setattr("tools.artemis_web_mcp.urllib.request.build_opener", lambda *a, **k: opener)
    monkeypatch.setattr("tools.artemis_web_mcp.validate_public_http_url", lambda url: "")
    text = web_search("кресло ozon 10000 30000")
    assert "Ozon chair 12k" in text
    assert "https://www.ozon.ru/chair" in text
    assert "12 990" in text


def test_web_search_empty_query():
    assert web_search("  ").startswith("error:")


def test_artemis_web_mcp_lists_tools():
    spec = dict(builtin_mcp_spec("artemis-web"))
    client = McpClient(spec, init_timeout=5, call_timeout=5)
    try:
        client.start()
        tools = client.list_tools()
        names = {t["name"] for t in tools}
        assert {"web_search", "http_get"} <= names
        descriptions = {t["name"]: t.get("description", "") for t in tools}
        assert "Search" in descriptions["web_search"]
        blocked = client.call_tool("http_get", {"url": "http://127.0.0.1/"})
        assert blocked.startswith("error:")
    finally:
        client.stop()


def test_unknown_tool_message():
    from tools.artemis_web_mcp import _handle_call
    assert "unknown tool" in _handle_call("nope", {})
