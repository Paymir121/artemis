import json
import re
import urllib.request
import urllib.error

LM_STUDIO_BASE = "http://localhost:1234/v1"
DEFAULT_MODEL = "lmstudio-community/Qwen3.5-9B-GGUF/Qwen3.5-9B-Q6_K.gguf"


class LLMError(Exception):
    pass


def list_models(base_url: str = LM_STUDIO_BASE) -> list[str]:
    """Return model IDs available in LM Studio. Empty list if unreachable."""
    req = urllib.request.Request(f"{base_url}/models", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
        return [m["id"] for m in data.get("data", [])]
    except Exception:
        return []


def get_model_context_window(model: str, base_url: str = LM_STUDIO_BASE) -> int | None:
    """Return context window size (tokens) for *model* from LM Studio. None if unknown."""
    req = urllib.request.Request(f"{base_url}/models", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
        for m in data.get("data", []):
            if m.get("id") == model:
                # LM Studio exposes context_length at top level or in model_info
                ctx = m.get("context_length") or m.get("max_context_length")
                if ctx:
                    return int(ctx)
        return None
    except Exception:
        return None


def chat(
    messages: list[dict],
    model: str = DEFAULT_MODEL,
    temperature: float = 0.1,
    timeout: int = 300,
    max_tokens: int = 2048,
    enable_thinking: bool = False,
    base_url: str = LM_STUDIO_BASE,
) -> str:
    payload = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
        "enable_thinking": enable_thinking,
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
    except urllib.error.URLError as e:
        raise LLMError(f"LM Studio unreachable at {base_url}: {e}") from e
    except Exception as e:
        raise LLMError(f"LLM request failed: {e}") from e

    raw = data["choices"][0]["message"]["content"]
    return _clean(raw)


def _clean(text: str) -> str:
    """Strip thinking blocks and markdown fences, return raw JSON string."""
    # Qwen3 thinking tags
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = text.strip()
    # markdown code fences: ```json ... ``` or ``` ... ```
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    # bare JSON object
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text
