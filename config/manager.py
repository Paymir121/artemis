import dataclasses
import json
import os
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

_DEFAULTS: dict = {
    "llm": {
        "base_url": "http://localhost:1234/v1",
        "model": "lmstudio-community/Qwen3.5-9B-GGUF/Qwen3.5-9B-Q6_K.gguf",
        "temperature": 0.1,
        "max_tokens": 2048,
        "timeout": 300,
        "enable_thinking": False,
    },
    "context": {
        "max_bytes": 131072,
        "max_file_bytes": 1500,
        "max_context_bytes": 7000,
        "large_project_threshold": 50,
    },
    "agent": {
        "llm_retries": 3,
    },
    "api": {
        "host": "127.0.0.1",
        "port": 8000,
    },
}

_TOP_LEVEL_KEYS = set(_DEFAULTS.keys())


@dataclasses.dataclass(frozen=True)
class ConfigSnapshot:
    # llm
    base_url: str
    model: str
    temperature: float
    max_tokens: int
    timeout: int
    enable_thinking: bool
    # context
    context_max_bytes: int
    max_file_bytes: int
    max_context_bytes: int
    large_project_threshold: int
    # agent
    llm_retries: int
    # api
    api_host: str
    api_port: int


class ConfigManager:
    DEFAULT_PATH = _PROJECT_ROOT / "config.json"

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or self.DEFAULT_PATH

    def load_snapshot(self) -> ConfigSnapshot:
        """Read config.json, merge with defaults, return frozen snapshot."""
        merged = self._deep_merge(_DEFAULTS, self._read_file_or_empty())
        llm = merged["llm"]
        ctx = merged["context"]
        agent = merged["agent"]
        api = merged["api"]
        return ConfigSnapshot(
            base_url=str(llm["base_url"]),
            model=str(llm["model"]),
            temperature=float(llm["temperature"]),
            max_tokens=int(llm["max_tokens"]),
            timeout=int(llm["timeout"]),
            enable_thinking=bool(llm["enable_thinking"]),
            context_max_bytes=int(ctx["max_bytes"]),
            max_file_bytes=int(ctx["max_file_bytes"]),
            max_context_bytes=int(ctx["max_context_bytes"]),
            large_project_threshold=int(ctx["large_project_threshold"]),
            llm_retries=int(agent["llm_retries"]),
            api_host=str(api["host"]),
            api_port=int(api["port"]),
        )

    def read_raw(self) -> dict:
        """Return full config dict (defaults merged with file) for API responses."""
        return self._deep_merge(_DEFAULTS, self._read_file_or_empty())

    def write_raw(self, data: dict) -> None:
        """Validate structure and atomically write config.json."""
        if not isinstance(data, dict):
            raise ValueError("Config must be a JSON object")
        unknown = set(data.keys()) - _TOP_LEVEL_KEYS
        if unknown:
            raise ValueError(f"Unknown config sections: {unknown}")
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)

    def _read_file_or_empty(self) -> dict:
        try:
            text = self._path.read_text(encoding="utf-8")
            return json.loads(text)
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _deep_merge(self, base: dict, overrides: dict) -> dict:
        result = dict(base)
        for key, val in overrides.items():
            if key in result and isinstance(result[key], dict) and isinstance(val, dict):
                result[key] = self._deep_merge(result[key], val)
            else:
                result[key] = val
        return result
