import dataclasses
import json
import os
import sys
from pathlib import Path

from logger.logger import py_logger

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ARTEMIS_KB_MCP = _PROJECT_ROOT / "tools" / "artemis_kb_mcp.py"
_ARTEMIS_WEB_MCP = _PROJECT_ROOT / "tools" / "artemis_web_mcp.py"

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
        "error_recovery_retries": 2,
        "execution_mode": "auto",
        "run_command_timeout_seconds": 60,
    },
    "api": {
        "host": "127.0.0.1",
        "port": 8000,
    },
    "work_dir": "",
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
        "vault_path": "~/.artemis/vault",
        "max_index_bytes": 2000,
    },
    "permissions": {
        "always_allow": [],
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
    max_bytes: int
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
    repair_retries: int
    error_recovery_retries: int
    execution_mode: str
    run_command_timeout_seconds: float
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
    context_layers_vault_path: str
    context_layers_max_index_bytes: int
    # permissions (Cursor-style always-allow patterns)
    permissions_always_allow: tuple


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


def _llm_fields(llm: dict) -> dict:
    return dict(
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
    )


def _context_fields(ctx: dict) -> dict:
    ignored_patterns = ctx.get("ignored_patterns", [])
    if not isinstance(ignored_patterns, list):
        raise ConfigError(
            f"config.context.ignored_patterns: expected a list, got {type(ignored_patterns).__name__}"
        )
    return dict(
        max_bytes=_coerce("context", "max_bytes", ctx.get("max_bytes", 131072), int),
        max_file_bytes=_coerce("context", "max_file_bytes", ctx.get("max_file_bytes", 1500), int),
        max_context_bytes=_coerce(
            "context", "max_context_bytes", ctx.get("max_context_bytes", 7000), int
        ),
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
    )


def _agent_fields(agent: dict) -> dict:
    return dict(
        llm_retries=_coerce("agent", "llm_retries", agent.get("llm_retries", 3), int),
        repair_retries=_coerce("agent", "repair_retries", agent.get("repair_retries", 1), int),
        error_recovery_retries=_coerce(
            "agent", "error_recovery_retries", agent.get("error_recovery_retries", 2), int
        ),
        execution_mode=_coerce("agent", "execution_mode", agent.get("execution_mode", "auto"), str),
        run_command_timeout_seconds=_coerce(
            "agent", "run_command_timeout_seconds", agent.get("run_command_timeout_seconds", 60), float
        ),
    )


def _api_fields(api: dict) -> dict:
    return dict(
        api_host=_coerce("api", "host", api.get("host", "127.0.0.1"), str),
        api_port=_coerce("api", "port", api.get("port", 8000), int),
    )


def _prompts_fields(prompts: dict) -> dict:
    active_preset = _coerce("prompts", "active_preset", prompts.get("active_preset", "default"), str)
    presets = prompts.get("presets", {})
    if not isinstance(presets, dict):
        raise ConfigError(f"config.prompts.presets: expected an object, got {type(presets).__name__}")
    prompts_enabled = _coerce("prompts", "enabled", prompts.get("enabled", True), bool)
    system_prefix = (
        _coerce("prompts", f"presets.{active_preset}", presets.get(active_preset, ""), str)
        if prompts_enabled else ""
    )
    return dict(prompts_enabled=prompts_enabled, system_prefix=system_prefix)


def _routing_fields(routing: dict) -> dict:
    routing_models = routing.get("models", {})
    if not isinstance(routing_models, dict):
        raise ConfigError(f"config.routing.models: expected an object, got {type(routing_models).__name__}")
    return dict(
        routing_mode=_coerce("routing", "mode", routing.get("mode", "manual"), str),
        routing_easy=_coerce("routing", "models.easy", routing_models.get("easy", ""), str),
        routing_medium=_coerce("routing", "models.medium", routing_models.get("medium", ""), str),
        routing_hard=_coerce("routing", "models.hard", routing_models.get("hard", ""), str),
        routing_classifier=_coerce(
            "routing", "classifier_model", routing.get("classifier_model", ""), str
        ),
    )


def _mcp_fields(mcp: dict) -> dict:
    mcp_servers = mcp.get("servers", [])
    if not isinstance(mcp_servers, list):
        raise ConfigError(f"config.mcp.servers: expected a list, got {type(mcp_servers).__name__}")
    return dict(
        mcp_servers=tuple(mcp_servers),
        mcp_init_timeout_seconds=_coerce(
            "mcp", "init_timeout_seconds", mcp.get("init_timeout_seconds", 10), float
        ),
        mcp_call_timeout_seconds=_coerce(
            "mcp", "call_timeout_seconds", mcp.get("call_timeout_seconds", 30), float
        ),
    )


def _layers_fields(layers: dict) -> dict:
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
    return dict(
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
        context_layers_vault_path=_coerce(
            "context_layers", "vault_path", layers.get("vault_path", "~/.artemis/vault"), str
        ),
        context_layers_max_index_bytes=_coerce(
            "context_layers", "max_index_bytes", layers.get("max_index_bytes", 2000), int
        ),
    )


def _permissions_fields(perms: dict) -> dict:
    always_allow = perms.get("always_allow", [])
    if not isinstance(always_allow, list):
        raise ConfigError(
            f"config.permissions.always_allow: expected a list, got {type(always_allow).__name__}"
        )
    return dict(permissions_always_allow=tuple(r for r in always_allow if isinstance(r, dict)))


def _build_snapshot(merged: dict) -> ConfigSnapshot:
    """Coerce a defaults-merged raw config dict into a ConfigSnapshot, or
    raise ConfigError naming the exact offending config.<section>.<key>."""
    work_dir = merged.get("work_dir", "")
    if not isinstance(work_dir, str):
        raise ConfigError(f"config.work_dir: expected a string, got {type(work_dir).__name__}")
    return ConfigSnapshot(
        **_llm_fields(_require_dict(merged, "llm")),
        **_context_fields(_require_dict(merged, "context")),
        **_agent_fields(_require_dict(merged, "agent")),
        **_api_fields(_require_dict(merged, "api")),
        work_dir=work_dir,
        **_prompts_fields(_require_dict(merged, "prompts")),
        **_routing_fields(_require_dict(merged, "routing")),
        **_mcp_fields(_require_dict(merged, "mcp")),
        **_layers_fields(_require_dict(merged, "context_layers")),
        **_permissions_fields(_require_dict(merged, "permissions")),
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


def builtin_mcp_servers() -> list[dict]:
    """Built-in MCP servers shipped with Artemis."""
    return [
        {
            "name": "artemis-kb",
            "command": [sys.executable, str(_ARTEMIS_KB_MCP)],
            "env": {},
            "enabled": True,
        },
        {
            "name": "artemis-web",
            "command": [sys.executable, str(_ARTEMIS_WEB_MCP)],
            "env": {},
            "enabled": True,
        },
    ]


def builtin_mcp_spec(name: str) -> dict:
    for spec in builtin_mcp_servers():
        if spec["name"] == name:
            return spec
    raise KeyError(name)


def _merge_builtin_mcp(raw: dict) -> None:
    merge_mcp_servers(raw, builtin_mcp_servers())


def _patch_artemis_kb_env(merged: dict) -> None:
    """Point artemis-kb at the configured vault path."""
    layers = merged.get("context_layers")
    vault_path = "~/.artemis/vault"
    if isinstance(layers, dict) and layers.get("vault_path"):
        vault_path = layers["vault_path"]
    expanded = str(Path(str(vault_path)).expanduser())
    mcp = merged.get("mcp")
    if not isinstance(mcp, dict):
        return
    for srv in mcp.get("servers") or []:
        if isinstance(srv, dict) and srv.get("name") == "artemis-kb":
            env = dict(srv.get("env") or {})
            env["ARTEMIS_VAULT"] = expanded
            srv["env"] = env
            break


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
        _merge_builtin_mcp(merged)
        _patch_artemis_kb_env(merged)
        return _build_snapshot(merged)

    def read_raw(self) -> dict:
        """Return full config dict (defaults merged with file) for API responses."""
        merged = self._deep_merge(_DEFAULTS, self._read_file_or_empty())
        _merge_builtin_mcp(merged)
        _patch_artemis_kb_env(merged)
        return merged

    def ensure_builtin_mcp(self) -> bool:
        """Persist shipped MCP servers into config.json if the user file lacks them."""
        raw = self._read_file_or_empty()
        have = {
            s.get("name")
            for s in (raw.get("mcp") or {}).get("servers") or []
            if isinstance(s, dict)
        }
        missing = [s["name"] for s in builtin_mcp_servers() if s["name"] not in have]
        if not missing:
            return False
        updated = dict(raw)
        _merge_builtin_mcp(updated)
        try:
            self.write_raw(updated)
            py_logger.info("Seeded built-in MCP servers into config.json: %s", ", ".join(missing))
            return True
        except ValueError as exc:
            py_logger.warning("Could not seed built-in MCP servers: %s", exc)
            return False

    def ensure_context_layers_seeded(self) -> dict | None:
        """Copy missing ~/.artemis files from install templates. If config.json
        has no context_layers section yet, persist an empty import list — never
        Cursor/Claude paths. Never overwrites an existing context_layers
        section. Returns a dict if anything was copied or the section was
        created, else None. Never raises.

        Deliberately lives here, not in agent/runner.py: the agent is a
        read-only consumer of ConfigSnapshot (see ARCHITECTURE.md invariant
        1, "Агент не пишет config.json") — only the API/config layer writes.
        """
        from agent.env_detect import seed_user_profile
        copied = seed_user_profile()

        raw = self._read_file_or_empty()
        seeded_section = False
        if "context_layers" not in raw:
            new_raw = dict(raw)
            new_raw["context_layers"] = {
                "enabled": True,
                "import": {"canon_files": [], "skills_dirs": []},
                "vault_path": "~/.artemis/vault",
                "max_index_bytes": 2000,
            }
            try:
                self.write_raw(new_raw)
                seeded_section = True
            except ValueError as e:
                py_logger.warning(f"context_layers seed: failed to persist defaults: {e}")
                return {"copied": copied, "seeded_section": False} if copied else None

        if copied or seeded_section:
            return {"copied": copied, "seeded_section": seeded_section}
        return None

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
