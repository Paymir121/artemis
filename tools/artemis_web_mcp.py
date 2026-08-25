"""STDIO MCP server for public internet search and HTTP GET.

Exposed as server name ``artemis-web`` in config.json. Started as a
subprocess by ToolRegistry — not imported by the API process at runtime.
Private/loopback/link-local targets are rejected (SSRF guard).
"""

from __future__ import annotations

import gzip
import html as html_lib
import ipaddress
import json
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)
_FETCH_TIMEOUT = 20
_MAX_RAW_BYTES = 400_000
_MAX_TEXT_CHARS = 24_000
_DDG_URL = "https://html.duckduckgo.com/html/"
_BLOCKED_HOSTS = frozenset({"localhost", "localhost.", "metadata.google.internal"})
_BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".lan")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_repeats = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        err = validate_public_http_url(newurl)
        if err:
            raise urllib.error.URLError(f"redirect blocked: {err}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _ip_blocked(ip: ipaddress._BaseAddress) -> bool:
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _host_blocked(host: str) -> str:
    """Empty string if the host may be fetched, else an error."""
    host = (host or "").strip().strip("[]").lower().rstrip(".")
    if not host:
        return "missing host"
    if host in _BLOCKED_HOSTS:
        return f"blocked host: {host}"
    if any(host.endswith(suf) for suf in _BLOCKED_SUFFIXES):
        return f"blocked host: {host}"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if _ip_blocked(ip):
            return f"blocked address: {host}"
        return ""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        return f"cannot resolve host {host}: {e}"
    if not infos:
        return f"cannot resolve host {host}"
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if _ip_blocked(addr):
            return f"blocked address: {addr} (resolved from {host})"
    return ""


def validate_public_http_url(url: str) -> str:
    """Return empty string if *url* is a public http(s) URL, else an error."""
    raw = (url or "").strip()
    if not raw:
        return "missing url"
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return f"only http/https allowed, got {parsed.scheme or 'no scheme'!r}"
    if parsed.username or parsed.password:
        return "urls with userinfo are not allowed"
    return _host_blocked(parsed.hostname or "")


class _HtmlText(HTMLParser):
    _SKIP = frozenset({"script", "style", "noscript", "svg", "head"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        if tag in {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._chunks.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        if tag in {"p", "div", "li", "h1", "h2", "h3", "tr"}:
            self._chunks.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self._chunks.append(data)

    def text(self) -> str:
        lines = [" ".join(line.split()) for line in "".join(self._chunks).splitlines()]
        return "\n".join(line for line in lines if line)


def html_to_text(raw: str) -> str:
    parser = _HtmlText()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:
        return " ".join(raw.split())[:_MAX_TEXT_CHARS]
    return parser.text()


def unwrap_ddg_url(href: str) -> str:
    href = html_lib.unescape((href or "").strip())
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    qs = urllib.parse.parse_qs(parsed.query)
    if "uddg" in qs and qs["uddg"]:
        return qs["uddg"][0]
    return href


class _DdgParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._in_title = False
        self._in_snippet = False
        self._href = ""
        self._title: list[str] = []
        self._snippet: list[str] = []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        cls = d.get("class", "")
        if tag == "a" and "result__a" in cls.split():
            self._in_title = True
            self._href = d.get("href", "")
            self._title = []
        elif tag in {"a", "div"} and "result__snippet" in cls.split():
            self._in_snippet = True
            self._snippet = []

    def handle_endtag(self, tag):
        if tag == "a" and self._in_title:
            self._in_title = False
            url = unwrap_ddg_url(self._href)
            title = "".join(self._title).strip()
            if url.startswith("http") and title:
                self.results.append({"title": title, "url": url, "snippet": ""})
        if tag in {"a", "div"} and self._in_snippet:
            self._in_snippet = False
            snippet = " ".join("".join(self._snippet).split())
            if self.results and not self.results[-1].get("snippet"):
                self.results[-1]["snippet"] = snippet

    def handle_data(self, data):
        if self._in_title:
            self._title.append(data)
        elif self._in_snippet:
            self._snippet.append(data)


def parse_ddg_results(raw_html: str, max_results: int = 8) -> list[dict[str, str]]:
    parser = _DdgParser()
    try:
        parser.feed(raw_html)
        parser.close()
    except Exception:
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in parser.results:
        url = item["url"]
        if url in seen:
            continue
        seen.add(url)
        out.append(item)
        if len(out) >= max_results:
            break
    return out


def _decode_body(raw: bytes, content_type: str) -> str:
    charset = "utf-8"
    for part in (content_type or "").split(";"):
        part = part.strip().lower()
        if part.startswith("charset="):
            charset = part.split("=", 1)[1].strip().strip("\"'") or "utf-8"
            break
    return raw.decode(charset, errors="replace")


def _read_capped(resp, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while total < max_bytes:
        chunk = resp.read(min(65536, max_bytes - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)


def fetch_url(url: str, *, data: bytes | None = None, content_type: str = "") -> tuple[str, str, str]:
    """Return (body_text, content_type, error). error is empty on success."""
    err = validate_public_http_url(url)
    if err:
        return "", "", err
    headers = {"User-Agent": _UA, "Accept": "text/html,application/xhtml+xml,text/plain,*/*;q=0.8"}
    if data is not None:
        headers["Content-Type"] = content_type or "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    opener = urllib.request.build_opener(_SafeRedirectHandler)
    try:
        with opener.open(req, timeout=_FETCH_TIMEOUT) as resp:
            ctype = resp.headers.get("Content-Type", "")
            encoding = (resp.headers.get("Content-Encoding") or "").lower()
            raw = _read_capped(resp, _MAX_RAW_BYTES)
            if encoding == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
            if ctype.lower().startswith("image/") or ctype.lower().startswith("audio/"):
                return "", ctype, f"unsupported content-type: {ctype}"
            text = _decode_body(raw, ctype)
            return text, ctype, ""
    except urllib.error.HTTPError as e:
        return "", "", f"HTTP {e.code}: {e.reason}"
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return "", "", str(e.reason if isinstance(e, urllib.error.URLError) else e)


def http_get(url: str, max_chars: int = _MAX_TEXT_CHARS) -> str:
    cap = max(500, min(int(max_chars or _MAX_TEXT_CHARS), 60_000))
    body, ctype, err = fetch_url(url)
    if err:
        return f"error: {err}"
    if "html" in (ctype or "").lower() or body.lstrip()[:16].lower().startswith("<!doctype") or body.lstrip()[:6].lower().startswith("<html"):
        text = html_to_text(body)
    else:
        text = body
    text = text.strip()
    if len(text) > cap:
        text = text[:cap] + "\n...(truncated)"
    return text or "(empty response)"


def web_search(query: str, max_results: int = 8) -> str:
    q = (query or "").strip()
    if not q:
        return "error: empty query"
    n = max(1, min(int(max_results or 8), 12))
    payload = urllib.parse.urlencode({"q": q, "kl": "ru-ru"}).encode("utf-8")
    body, _, err = fetch_url(_DDG_URL, data=payload, content_type="application/x-www-form-urlencoded")
    if err:
        return f"error: search failed: {err}"
    results = parse_ddg_results(body, n)
    if not results:
        return "error: no search results (the search page was empty or blocked)"
    lines = [f"Search results for {q!r}:"]
    for i, item in enumerate(results, 1):
        snippet = item.get("snippet") or ""
        lines.append(f"{i}. {item['title']}\n   {item['url']}")
        if snippet:
            lines.append(f"   {snippet}")
    return "\n".join(lines)


def _respond(msg_id, result: dict) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
    sys.stdout.flush()


def _tool_text(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def _tools_list() -> list[dict]:
    return [
        {
            "name": "web_search",
            "description": (
                "Search the public internet. Use for live prices, products, news, "
                "docs, or anything not in local files or the knowledge base. "
                "Returns titles, URLs, and snippets. Follow interesting URLs with http_get."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "max_results": {"type": "integer", "description": "1–12, default 8"},
                },
                "required": ["query"],
            },
        },
        {
            "name": "http_get",
            "description": (
                "Fetch a public http(s) URL and return readable text (HTML stripped). "
                "Use after web_search to open a specific page. Not for localhost or private networks."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "http or https URL"},
                    "max_chars": {"type": "integer", "description": "Response cap, default 24000"},
                },
                "required": ["url"],
            },
        },
    ]


def _as_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _handle_call(name: str, args: dict) -> str:
    if name == "web_search":
        return web_search(str(args.get("query") or ""), _as_int(args.get("max_results"), 8))
    if name == "http_get":
        return http_get(str(args.get("url") or ""), _as_int(args.get("max_chars"), _MAX_TEXT_CHARS))
    return f"error: unknown tool {name!r}"


def main() -> None:
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "id" not in req:
            continue
        msg_id = req["id"]
        method = req.get("method", "")
        if method == "initialize":
            _respond(msg_id, {"protocolVersion": "2024-11-05", "capabilities": {}})
        elif method == "tools/list":
            _respond(msg_id, {"tools": _tools_list()})
        elif method == "tools/call":
            params = req.get("params") or {}
            tool_name = params.get("name", "")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                arguments = {}
            try:
                text = _handle_call(tool_name, arguments)
            except Exception as e:
                text = f"error: {e}"
            _respond(msg_id, _tool_text(text))
        else:
            _respond(msg_id, {})


if __name__ == "__main__":
    main()
