import json
import re
import urllib.request
import urllib.error
from dataclasses import dataclass, field
from urllib.parse import urlparse

LM_STUDIO_BASE = "http://localhost:1234/v1"
DEFAULT_MODEL = "lmstudio-community/Qwen3.5-9B-GGUF/Qwen3.5-9B-Q6_K.gguf"


class LLMError(Exception):
    pass


@dataclass
class ModelInfo:
    id: str
    architecture: str = ""
    quantization: str = ""
    parameter_count: str = ""
    format: str = ""
    max_context_length: int | None = None   # model's rated maximum
    loaded_context_length: int | None = None  # actually loaded in this instance
    capabilities: list = field(default_factory=list)

    @property
    def effective_context(self) -> int | None:
        """Loaded context if available, else rated max."""
        return self.loaded_context_length or self.max_context_length


def _native_base(base_url: str) -> str:
    """http://localhost:1234/v1 → http://localhost:1234/api/v1"""
    parsed = urlparse(base_url)
    return f"{parsed.scheme}://{parsed.netloc}/api/v1"


def _fetch_native_models(base_url: str) -> list[dict]:
    """Fetch model list from LM Studio native /api/v1/models. Returns [] on error."""
    url = f"{_native_base(base_url)}/models"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
        return data.get("data", [])
    except Exception:
        return []


def _parse_model_info(m: dict) -> ModelInfo:
    instances = m.get("loaded_instances") or []
    loaded_ctx = None
    if instances:
        loaded_ctx = (instances[0].get("config") or {}).get("context_length")
        if loaded_ctx:
            loaded_ctx = int(loaded_ctx)

    return ModelInfo(
        id=str(m.get("id", "")),
        architecture=str(m.get("architecture", "")),
        quantization=str(m.get("quantization", "")),
        parameter_count=str(m.get("parameter_count", "")),
        format=str(m.get("format", "")),
        max_context_length=int(m["max_context_length"]) if m.get("max_context_length") else None,
        loaded_context_length=loaded_ctx,
        capabilities=list(m.get("capabilities") or []),
    )


def list_models(base_url: str = LM_STUDIO_BASE) -> list[str]:
    """Return model IDs available in LM Studio."""
    models = _fetch_native_models(base_url)
    if models:
        return [m["id"] for m in models if m.get("id")]
    # fallback to OpenAI-compatible endpoint
    req = urllib.request.Request(f"{base_url}/models", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
        return [m["id"] for m in data.get("data", [])]
    except Exception:
        return []


def get_model_info(model: str, base_url: str = LM_STUDIO_BASE) -> ModelInfo | None:
    """Return rich ModelInfo for *model* via LM Studio native API. None if not found."""
    for m in _fetch_native_models(base_url):
        if m.get("id") == model:
            return _parse_model_info(m)
    return None


def get_model_context_window(model: str, base_url: str = LM_STUDIO_BASE) -> int | None:
    """Return effective context window for *model*. Loaded context preferred over rated max."""
    info = get_model_info(model, base_url)
    if info:
        return info.effective_context
    # fallback: OpenAI-compat endpoint (older LM Studio)
    req = urllib.request.Request(f"{base_url}/models", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
        for m in data.get("data", []):
            if m.get("id") == model:
                ctx = m.get("context_length") or m.get("max_context_length")
                if ctx:
                    return int(ctx)
    except Exception:
        pass
    return None


def chat(
    messages: list[dict],
    model: str = DEFAULT_MODEL,
    temperature: float = 0.1,
    timeout: int = 300,
    max_tokens: int = 2048,
    enable_thinking: bool = False,
    base_url: str = LM_STUDIO_BASE,
    response_format: dict | None = None,
) -> str:
    body: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if not enable_thinking:
        body["reasoning_effort"] = "none"
    if response_format is not None:
        body["response_format"] = response_format
    payload = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        # A real HTTP error response (e.g. 400 for an unsupported
        # response_format) — distinct from "server unreachable" below, and
        # the body is what lets callers detect *why* it was rejected.
        try:
            body_text = e.read().decode("utf-8", errors="replace")
        except Exception:
            body_text = ""
        raise LLMError(f"LM Studio HTTP {e.code}: {body_text or e.reason}") from e
    except urllib.error.URLError as e:
        raise LLMError(f"LM Studio unreachable at {base_url}: {e}") from e
    except Exception as e:
        raise LLMError(f"LLM request failed: {e}") from e

    choice       = data["choices"][0]
    message      = choice["message"]
    finish_reason = choice.get("finish_reason", "")

    # Thinking models (qwen3) may put output only in reasoning_content when /nothink is ignored
    content = (message.get("content") or "").strip()
    if not content:
        content = (message.get("reasoning_content") or "").strip()

    if finish_reason == "length":
        raise LLMError(
            "Response truncated (finish_reason=length) — "
            "context window too small for this prompt+response. "
            "Increase context_length in LM Studio or reduce context settings."
        )

    return _clean(content)


def _clean(text: str) -> str:
    """Strip thinking blocks and markdown fences, return raw JSON string."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text
