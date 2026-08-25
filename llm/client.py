import json
import re
import time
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
    """Fetch model list from LM Studio native /api/v1/models. Returns [] on error.

    Handles both response shapes seen in the wild: v1 nests the list under
    "models", older/v0-style servers use "data".
    """
    url = f"{_native_base(base_url)}/models"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
        return data.get("models") or data.get("data") or []
    except Exception:
        return []


def _model_id(m: dict) -> str:
    """LM Studio keys the model by "key" (v1) or "id" (v0) depending on server version."""
    return str(m.get("key") or m.get("id") or "")


def _parse_model_info(m: dict) -> ModelInfo:
    loaded_ctx = m.get("loaded_context_length")
    if loaded_ctx is None:
        instances = m.get("loaded_instances") or []
        if instances:
            loaded_ctx = (instances[0].get("config") or {}).get("context_length")

    quant = m.get("quantization")
    quantization = quant.get("name", "") if isinstance(quant, dict) else str(quant or "")

    caps = m.get("capabilities")
    capabilities = [k for k, v in caps.items() if v is True] if isinstance(caps, dict) else list(caps or [])

    return ModelInfo(
        id=_model_id(m),
        architecture=str(m.get("architecture") or m.get("arch") or ""),
        quantization=quantization,
        parameter_count=str(m.get("params_string") or m.get("parameter_count") or ""),
        format=str(m.get("format") or m.get("compatibility_type") or ""),
        max_context_length=int(m["max_context_length"]) if m.get("max_context_length") else None,
        loaded_context_length=int(loaded_ctx) if loaded_ctx else None,
        capabilities=capabilities,
    )


def list_models(base_url: str = LM_STUDIO_BASE) -> list[str]:
    """Return model IDs available in LM Studio."""
    ids = [_model_id(m) for m in _fetch_native_models(base_url) if _model_id(m)]
    if ids:
        return ids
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
        if _model_id(m) == model:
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


_BENCH_PROMPT = (
    "Write a short story about a cat who writes Python code. "
    "About 200 words. Do not ask questions."
)
_BENCH_MAX_TOKENS_CAP = 1024
_BENCH_MAX_TOKENS_FLOOR = 64


def _iter_sse_json(resp):
    """Yield parsed JSON objects from an OpenAI-style SSE stream."""
    for raw in resp:
        line = raw.decode("utf-8", errors="replace").strip() if isinstance(raw, bytes) else str(raw).strip()
        if not line.startswith("data:"):
            continue
        chunk = line[5:].strip()
        if chunk == "[DONE]":
            return
        if not chunk:
            continue
        try:
            yield json.loads(chunk)
        except json.JSONDecodeError:
            continue


def benchmark_generation(
    model: str,
    *,
    base_url: str = LM_STUDIO_BASE,
    temperature: float = 0.1,
    max_tokens: int = 256,
    timeout: int = 300,
    enable_thinking: bool = False,
) -> dict:
    """Stream a short completion and return token-generation speed stats.

    Speed is measured two ways:
    - tokens_per_sec_wall: completion_tokens / total request time (includes TTFT)
    - tokens_per_sec_gen:  completion_tokens / time after the first token
    """
    model = (model or "").strip()
    if not model:
        raise LLMError("No model specified for benchmark")

    max_tokens = max(_BENCH_MAX_TOKENS_FLOOR, min(_BENCH_MAX_TOKENS_CAP, int(max_tokens)))

    body: dict = {
        "model": model,
        "messages": [{"role": "user", "content": _BENCH_PROMPT}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if not enable_thinking:
        body["reasoning_effort"] = "none"

    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    first_token_time = None
    chunk_count = 0
    usage: dict = {}

    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for obj in _iter_sse_json(resp):
                choices = obj.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    piece = delta.get("content") or delta.get("reasoning_content")
                    if piece:
                        if first_token_time is None:
                            first_token_time = time.perf_counter()
                        chunk_count += 1
                if obj.get("usage"):
                    usage = obj["usage"]
    except urllib.error.HTTPError as e:
        try:
            body_text = e.read().decode("utf-8", errors="replace")
        except Exception:
            body_text = ""
        raise LLMError(f"LM Studio HTTP {e.code}: {body_text or e.reason}") from e
    except urllib.error.URLError as e:
        raise LLMError(f"LM Studio unreachable at {base_url}: {e}") from e
    except Exception as e:
        raise LLMError(f"LLM benchmark failed: {e}") from e
    t_end = time.perf_counter()

    if first_token_time is None:
        raise LLMError(f"Model {model!r} returned no tokens")

    completion_tokens = int(usage.get("completion_tokens") or chunk_count)
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    details = usage.get("completion_tokens_details") or {}
    reasoning_tokens = int(details.get("reasoning_tokens") or 0)

    wall_s = max(t_end - t0, 1e-9)
    gen_s = max(t_end - first_token_time, 1e-9)

    info = get_model_info(model, base_url)

    return {
        "model": model,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "reasoning_tokens": reasoning_tokens,
        "time_to_first_token_s": round(first_token_time - t0, 3),
        "total_wall_s": round(wall_s, 3),
        "generation_s": round(gen_s, 3),
        "tokens_per_sec_wall": round(completion_tokens / wall_s, 2),
        "tokens_per_sec_gen": round(completion_tokens / gen_s, 2),
        "quantization": (info.quantization if info else "") or "",
        "loaded_context_length": info.loaded_context_length if info else None,
        "architecture": (info.architecture if info else "") or "",
    }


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
