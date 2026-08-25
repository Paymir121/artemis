import dataclasses
import json
import os
from pathlib import Path

from logger.logger import py_logger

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
        "use_structured_output": False,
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
        "repair_retries": 1,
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
        "init_timeout_seconds": 10,
        "call_timeout_seconds": 30,
    },
    "context_layers": {
        "enabled": True,
        "import": {
            "canon_files": [],
            "skills_dirs": [],
        },
        "max_canon_bytes": 8000,
        "max_skills_injected": 3,
        "max_skill_bytes": 2000,
    },
}

_TOP_LEVEL_KEYS = set(_DEFAULTS.keys())


class ConfigError(ValueError):
    """A config.json value failed to coerce to its expected type.

    Subclasses ValueError so existing `except ValueError` call sites (e.g.
    api/server.py's /config and /save_settings handlers) keep working
    unchanged; new call sites can catch ConfigError specifically for a
    precise, field-attributed message instead of a bare traceback.
    """
    pass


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
    use_structured_output: bool
    # context
    read_file_budget_bytes: int     # was context_max_bytes — feeds the read_file tool's ContextBudget
    max_file_bytes: int
    phase0_context_bytes: int       # was max_context_bytes — caps Phase-0 prompt-context assembly
    large_project_threshold: int
    mega_project_threshold: int
    strip_comments: bool
    use_symbol_index: bool
    ignored_patterns: tuple
    events_compress_threshold: int
    # agent
    llm_retries: int
    repair_retries: int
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
    mcp_init_timeout_seconds: float
    mcp_call_timeout_seconds: float
    # context layers (canon + skills + memory — agent/context_layers.py)
    context_layers_enabled: bool
    context_layers_import_canon: tuple
    context_layers_import_skills: tuple
    context_layers_max_canon_bytes: int
    context_layers_max_skills_injected: int
    context_layers_max_skill_bytes: int


def _coerce(section: str, key: str, value, caster):
    try:
        return caster(value)
    except (TypeError, ValueError) as e:
        raise ConfigError(f"config.{section}.{key}: {value!r} — {e}") from e


def _require_dict(merged: dict, section: str) -> dict:
    val = merged.get(section, {})
    if not isinstance(val, dict):
        raise ConfigError(f"config.{section}: expected an object, got {type(val).__name__}")
    return val


def _build_snapshot(merged: dict) -> ConfigSnapshot:
    """Coerce a defaults-merged raw config dict into a ConfigSnapshot, or
    raise ConfigError naming the exact offending config.<section>.<key>."""
    llm     = _require_dict(merged, "llm")
    ctx     = _require_dict(merged, "context")
    agent   = _require_dict(merged, "agent")
    api     = _require_dict(merged, "api")
    prompts = _require_dict(merged, "prompts")
    routing = _require_dict(merged, "routing")
    mcp     = _require_dict(merged, "mcp")
    layers  = _require_dict(merged, "context_layers")

    active_preset  = _coerce("prompts", "active_preset", prompts.get("active_preset", "default"), str)
    presets        = prompts.get("presets", {})
    if not isinstance(presets, dict):
        raise ConfigError(f"config.prompts.presets: expected an object, got {type(presets).__name__}")
    prompts_enabled = _coerce("prompts", "enabled", prompts.get("enabled", True), bool)
    system_prefix   = _coerce("prompts", f"presets.{active_preset}", presets.get(active_preset, ""), str) \
        if prompts_enabled else ""

    routing_models = routing.get("models", {})
    if not isinstance(routing_models, dict):
        raise ConfigError(f"config.routing.models: expected an object, got {type(routing_models).__name__}")

    ignored_patterns = ctx.get("ignored_patterns", [])
    if not isinstance(ignored_patterns, list):
        raise ConfigError(f"config.context.ignored_patterns: expected a list, got {type(ignored_patterns).__name__}")

    mcp_servers = mcp.get("servers", [])
    if not isinstance(mcp_servers, list):
        raise ConfigError(f"config.mcp.servers: expected a list, got {type(mcp_servers).__name__}")

    layers_import = layers.get("import", {})
    if not isinstance(layers_import, dict):
        raise ConfigError(f"config.context_layers.import: expected an object, got {type(layers_import).__name__}")
    layers_canon = layers_import.get("canon_files", [])
    if not isinstance(layers_canon, list):
        raise ConfigError(
            f"config.context_layers.import.canon_files: expected a list, got {type(layers_canon).__name__}"
        )
    layers_skills = layers_import.get("skills_dirs", [])
    if not isinstance(layers_skills, list):
        raise ConfigError(
            f"config.context_layers.import.skills_dirs: expected a list, got {type(layers_skills).__name__}"
        )

    return ConfigSnapshot(
        base_url=_coerce("llm", "base_url", llm.get("base_url", ""), str),
        model=_coerce("llm", "model", llm.get("model", ""), str),
        temperature=_coerce("llm", "temperature", llm.get("temperature", 0.1), float),
        max_tokens=_coerce("llm", "max_tokens", llm.get("max_tokens", 2048), int),
        plan_max_tokens=_coerce("llm", "plan_max_tokens", llm.get("plan_max_tokens", 8192), int),
        timeout=_coerce("llm", "timeout", llm.get("timeout", 300), int),
        enable_thinking=_coerce("llm", "enable_thinking", llm.get("enable_thinking", False), bool),
        use_structured_output=_coerce(
            "llm", "use_structured_output", llm.get("use_structured_output", False), bool
        ),
        read_file_budget_bytes=_coerce("context", "max_bytes", ctx.get("max_bytes", 131072), int),
        max_file_bytes=_coerce("context", "max_file_bytes", ctx.get("max_file_bytes", 1500), int),
        phase0_context_bytes=_coerce("context", "max_context_bytes", ctx.get("max_context_bytes", 7000), int),
        large_project_threshold=_coerce(
            "context", "large_project_threshold", ctx.get("large_project_threshold", 50), int
        ),
        mega_project_threshold=_coerce(
            "context", "mega_project_threshold", ctx.get("mega_project_threshold", 200), int
        ),
        strip_comments=_coerce("context", "strip_comments", ctx.get("strip_comments", True), bool),
        use_symbol_index=_coerce("context", "use_symbol_index", ctx.get("use_symbol_index", True), bool),
        ignored_patterns=tuple(ignored_patterns),
        events_compress_threshold=_coerce(
            "context", "events_compress_threshold", ctx.get("events_compress_threshold", 8000), int
        ),
        llm_retries=_coerce("agent", "llm_retries", agent.get("llm_retries", 3), int),
        repair_retries=_coerce("agent", "repair_retries", agent.get("repair_retries", 1), int),
        api_host=_coerce("api", "host", api.get("host", "127.0.0.1"), str),
        api_port=_coerce("api", "port", api.get("port", 8000), int),
        work_dir=_coerce("root", "work_dir", merged.get("work_dir", ""), str),
        prompts_enabled=prompts_enabled,
        system_prefix=system_prefix,
        routing_mode=_coerce("routing", "mode", routing.get("mode", "manual"), str),
        routing_easy=_coerce("routing", "models.easy", routing_models.get("easy", ""), str),
        routing_medium=_coerce("routing", "models.medium", routing_models.get("medium", ""), str),
        routing_hard=_coerce("routing", "models.hard", routing_models.get("hard", ""), str),
        routing_classifier=_coerce("routing", "classifier_model", routing.get("classifier_model", ""), str),
        mcp_servers=tuple(mcp_servers),
        mcp_init_timeout_seconds=_coerce(
            "mcp", "init_timeout_seconds", mcp.get("init_timeout_seconds", 10), float
        ),
        mcp_call_timeout_seconds=_coerce(
            "mcp", "call_timeout_seconds", mcp.get("call_timeout_seconds", 30), float
        ),
        context_layers_enabled=_coerce("context_layers", "enabled", layers.get("enabled", True), bool),
        context_layers_import_canon=tuple(layers_canon),
        context_layers_import_skills=tuple(layers_skills),
        context_layers_max_canon_bytes=_coerce(
            "context_layers", "max_canon_bytes", layers.get("max_canon_bytes", 8000), int
        ),
        context_layers_max_skills_injected=_coerce(
            "context_layers", "max_skills_injected", layers.get("max_skills_injected", 3), int
        ),
        context_layers_max_skill_bytes=_coerce(
            "context_layers", "max_skill_bytes", layers.get("max_skill_bytes", 2000), int
        ),
    )


def merge_mcp_servers(raw: dict, incoming: list) -> None:
    """Add newly detected MCP servers; never drop ones the user already configured."""
    if not incoming:
        return
    mcp = raw.setdefault("mcp", {})
    if not isinstance(mcp, dict):
        return
    servers = list(mcp.get("servers") or [])
    have = {s.get("name") for s in servers if isinstance(s, dict)}
    for spec in incoming:
        name = spec.get("name") if isinstance(spec, dict) else None
        if name and name not in have:
            servers.append(spec)
            have.add(name)
    mcp["servers"] = servers


class ConfigManager:
    DEFAULT_PATH = _PROJECT_ROOT / "config.json"

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or self.DEFAULT_PATH

    def load_snapshot(self) -> ConfigSnapshot:
        """Read config.json, merge with defaults, return frozen snapshot.

        Raises ConfigError (not a bare ValueError/TypeError) naming the exact
        offending config.<section>.<key> if a value can't be coerced.
        """
        merged = self._deep_merge(_DEFAULTS, self._read_file_or_empty())
        return _build_snapshot(merged)

    def read_raw(self) -> dict:
        """Return full config dict (defaults merged with file) for API responses."""
        return self._deep_merge(_DEFAULTS, self._read_file_or_empty())

    def ensure_context_layers_seeded(self) -> dict | None:
        """First-run-only: if config.json has no context_layers section yet,
        detect existing agent tooling on this machine (agent/env_detect.py)
        and persist the result as context_layers.import — a default the user
        can see and edit in Settings, not hidden in-process magic. Never
        overwrites a context_layers section that already exists, so a later
        manual edit is left alone forever. Returns the detection dict if it
        seeded anything, else None (including on failure — never raises).

        Deliberately lives here, not in agent/runner.py: the agent is a
        read-only consumer of ConfigSnapshot (see ARCHITECTURE.md invariant
        1, "Агент не пишет config.json") — only the API/config layer writes.
        """
        raw = self._read_file_or_empty()
        if "context_layers" in raw:
            return None

        from agent.env_detect import detect_agent_environment
        detection = detect_agent_environment()

        new_raw = dict(raw)
        new_raw["context_layers"] = {
            "enabled": True,
            "import": {
                "canon_files": detection["canon_files"],
                "skills_dirs": detection["skills_dirs"],
            },
        }
        merge_mcp_servers(new_raw, detection.get("mcp_servers") or [])
        try:
            self.write_raw(new_raw)
        except ValueError as e:
            py_logger.warning(f"context_layers auto-detect: failed to persist defaults: {e}")
            return None
        return detection

    def write_raw(self, data: dict) -> None:
        """Validate structure and atomically write config.json.

        Validates by attempting the same coercion load_snapshot() would do —
        a value a future run_agent() couldn't load is rejected here instead
        of silently persisted and only failing at the next run.
        """
        if not isinstance(data, dict):
            raise ValueError("Config must be a JSON object")
        unknown = set(data.keys()) - _TOP_LEVEL_KEYS
        if unknown:
            raise ValueError(f"Unknown config sections: {unknown}")

        merged = self._deep_merge(_DEFAULTS, data)
        _build_snapshot(merged)  # raises ConfigError (a ValueError) if invalid

        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._path)

    def _read_file_or_empty(self) -> dict:
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            py_logger.warning(f"config.json at {self._path} is not valid JSON ({e}) — using defaults")
            return {}

    def _deep_merge(self, base: dict, overrides: dict) -> dict:
        result = dict(base)
        for key, val in overrides.items():
            if key in result and isinstance(result[key], dict) and isinstance(val, dict):
                result[key] = self._deep_merge(result[key], val)
            else:
                result[key] = val
        return result
