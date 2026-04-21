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
        "plan_max_tokens": 8192,
        "timeout": 300,
        "enable_thinking": False,
    },
    "context": {
        "max_bytes": 131072,
        "max_file_bytes": 1500,
        "max_context_bytes": 7000,
        "large_project_threshold": 50,
        "mega_project_threshold": 200,
        "strip_comments": True,
        "use_symbol_index": True,
        "ignored_patterns": [],
        "events_compress_threshold": 8000,
    },
    "agent": {
        "llm_retries": 3,
    },
    "api": {
        "host": "127.0.0.1",
        "port": 8000,
    },
    "work_dir": "C:\\dev\\artemis",
    "prompts": {
        "enabled": True,
        "active_preset": "default",
        "presets": {
            "default": "",
            "python_complex": (
                "You are working on a large, complex Python project. "
                "Prefer small focused modules with clear responsibilities. "
                "Always use type hints and dataclasses. "
                "Never mix I/O with business logic. "
                "Validate all paths through PathSandbox. "
                "Write atomic file operations (tmp + os.replace). "
                "Avoid touching legacy/commented-out code unless the task explicitly requires it."
            ),
        },
    },
    "routing": {
        "mode": "manual",
        "models": {
            "easy":   "",
            "medium": "",
            "hard":   "",
        },
        "classifier_model": "",
    },
    "mcp": {
        "servers": [],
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
    plan_max_tokens: int
    timeout: int
    enable_thinking: bool
    # context
    context_max_bytes: int
    max_file_bytes: int
    max_context_bytes: int
    large_project_threshold: int
    mega_project_threshold: int
    strip_comments: bool
    use_symbol_index: bool
    ignored_patterns: tuple
    events_compress_threshold: int
    # agent
    llm_retries: int
    # api
    api_host: str
    api_port: int
    # work dir
    work_dir: str
    # prompts
    prompts_enabled: bool
    system_prefix: str
    # routing
    routing_mode: str
    routing_easy: str
    routing_medium: str
    routing_hard: str
    routing_classifier: str
    # mcp
    mcp_servers: tuple


class ConfigManager:
    DEFAULT_PATH = _PROJECT_ROOT / "config.json"

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or self.DEFAULT_PATH

    def load_snapshot(self) -> ConfigSnapshot:
        """Read config.json, merge with defaults, return frozen snapshot."""
        merged  = self._deep_merge(_DEFAULTS, self._read_file_or_empty())
        llm     = merged["llm"]
        ctx     = merged["context"]
        agent   = merged["agent"]
        api     = merged["api"]
        prompts = merged.get("prompts", {})
        routing = merged.get("routing", {})
        mcp     = merged.get("mcp", {})

        active_preset  = str(prompts.get("active_preset", "default"))
        presets        = prompts.get("presets", {})
        system_prefix  = str(presets.get(active_preset, "")) if bool(prompts.get("enabled", True)) else ""

        routing_models = routing.get("models", {})

        return ConfigSnapshot(
            base_url=str(llm["base_url"]),
            model=str(llm["model"]),
            temperature=float(llm["temperature"]),
            max_tokens=int(llm["max_tokens"]),
            plan_max_tokens=int(llm.get("plan_max_tokens", 8192)),
            timeout=int(llm["timeout"]),
            enable_thinking=bool(llm["enable_thinking"]),
            context_max_bytes=int(ctx["max_bytes"]),
            max_file_bytes=int(ctx["max_file_bytes"]),
            max_context_bytes=int(ctx["max_context_bytes"]),
            large_project_threshold=int(ctx["large_project_threshold"]),
            mega_project_threshold=int(ctx.get("mega_project_threshold", 200)),
            strip_comments=bool(ctx.get("strip_comments", True)),
            use_symbol_index=bool(ctx.get("use_symbol_index", True)),
            ignored_patterns=tuple(ctx.get("ignored_patterns", [])),
            events_compress_threshold=int(ctx.get("events_compress_threshold", 8000)),
            llm_retries=int(agent["llm_retries"]),
            api_host=str(api["host"]),
            api_port=int(api["port"]),
            work_dir=str(merged.get("work_dir", "")),
            prompts_enabled=bool(prompts.get("enabled", True)),
            system_prefix=system_prefix,
            routing_mode=str(routing.get("mode", "manual")),
            routing_easy=str(routing_models.get("easy", "")),
            routing_medium=str(routing_models.get("medium", "")),
            routing_hard=str(routing_models.get("hard", "")),
            routing_classifier=str(routing.get("classifier_model", "")),
            mcp_servers=tuple(mcp.get("servers", [])),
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
