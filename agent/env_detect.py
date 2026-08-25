"""
Read-only detection of agent tooling already configured on this machine
(Claude Code, Cursor, Goose, etc.), so Artemis's own layered-context import
list (config.json → context_layers.import) can default to it instead of
requiring the user to hand-edit JSON. Never writes anything — the caller
(config/manager.py's ensure_context_layers_seeded) decides what to persist.
"""

import json
import os
from pathlib import Path


def detect_agent_environment() -> dict:
    """Return canon files, skills dirs, MCP servers, and whether toolkit.json was used.

    Only paths that actually exist on disk are returned. Never raises — a
    detection failure (unreadable toolkit.json, nothing found) just yields
    an emptier result, not an error.
    """
    toolkit_path = _find_toolkit_path()
    if toolkit_path is not None:
        from_toolkit = _from_toolkit(toolkit_path)
        if from_toolkit["canon_files"] or from_toolkit["skills_dirs"] or from_toolkit["mcp_servers"]:
            found = [
                str(toolkit_path),
                *from_toolkit["canon_files"],
                *from_toolkit["skills_dirs"],
                *(s["name"] for s in from_toolkit["mcp_servers"]),
            ]
            return {
                "canon_files": from_toolkit["canon_files"],
                "skills_dirs": from_toolkit["skills_dirs"],
                "mcp_servers": from_toolkit["mcp_servers"],
                "used_toolkit": True,
                "found": found,
            }

    direct = _from_direct_candidates()
    mcp = _mcp_from_cursor_config()
    return {
        "canon_files": direct["canon_files"],
        "skills_dirs": direct["skills_dirs"],
        "mcp_servers": mcp,
        "used_toolkit": False,
        "found": [*direct["canon_files"], *direct["skills_dirs"], *(s["name"] for s in mcp)],
    }


def _find_toolkit_path() -> Path | None:
    env_path = os.environ.get("AGENT_TOOLKIT")
    if env_path:
        p = Path(env_path).expanduser()
        if p.is_file():
            return p
    candidate = Path.home() / ".claude" / "toolkit.json"
    if candidate.is_file():
        return candidate
    return None


def _from_toolkit(toolkit_path: Path) -> dict:
    """Parse a toolkit.json — tolerant of the exact shape, since this is a
    convention, not a spec. Handles a top-level {"toolkit": {...}} wrapper
    (seen in the wild) as well as a flat object. Collects every usable
    canon / skills / MCP entry, not just the first key that happens to match."""
    empty = {"canon_files": [], "skills_dirs": [], "mcp_servers": []}
    try:
        data = json.loads(toolkit_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty

    if isinstance(data.get("toolkit"), dict):
        data = data["toolkit"]
    if not isinstance(data, dict):
        return empty

    canon_files = _unique_existing_files([
        data.get(k) for k in (
            "canon", "user_canon", "user_canon", "pointer",
            "canon_path", "claude_md", "global_canon",
        )
    ])
    _add_vault_homes(canon_files, data.get("knowledge_vaults"))

    workspace = data.get("workspace_root")
    if isinstance(workspace, str):
        ws = Path(workspace).expanduser()
        _add_if_file(canon_files, ws / "CLAUDE.md")
        _add_if_file(canon_files, ws / "AGENTS.md")
        _add_if_file(canon_files, ws / "obsidian-vault" / "Home.md")

    skills_dirs = _skills_dirs_from_toolkit(data.get("skills"))
    mcp_servers = _mcp_from_mapping(data.get("mcp_servers"))
    if not mcp_servers:
        mcp_servers = _mcp_from_cursor_config()

    return {
        "canon_files": canon_files,
        "skills_dirs": skills_dirs,
        "mcp_servers": mcp_servers,
    }


def _skills_dirs_from_toolkit(skills) -> list[str]:
    candidates: list[str] = []
    if isinstance(skills, str):
        candidates = [skills]
    elif isinstance(skills, dict):
        for k in ("machine", "root", "dir", "path", "cursor_junction", "goose_junction"):
            val = skills.get(k)
            if isinstance(val, str):
                candidates.append(val)
    return _unique_existing_dirs(candidates)


def _from_direct_candidates() -> dict:
    home = Path.home()
    canon_files = _unique_existing_files([
        str(home / ".claude" / "CLAUDE.md"),
    ])
    skills_dirs = _unique_existing_dirs([
        str(home / ".claude" / "skills"),
        str(home / ".cursor" / "skills"),
        str(home / ".agents" / "skills"),
    ])
    return {"canon_files": canon_files, "skills_dirs": skills_dirs}


def _add_vault_homes(canon_files: list[str], vaults) -> None:
    if not isinstance(vaults, dict):
        return
    primary = vaults.get("primary")
    if isinstance(primary, str):
        _add_if_file(canon_files, Path(primary).expanduser() / "Home.md")
    # Project-specific vaults (dsconfig/veles/…) stay reachable via Home.md;
    # injecting every 00_Home.md here would blow the canon budget.


def _mcp_from_mapping(raw) -> list[dict]:
    if not isinstance(raw, dict):
        return []
    servers: list[dict] = []
    seen: set[str] = set()
    for name, spec in raw.items():
        converted = _mcp_spec_to_server(str(name), spec)
        if converted and converted["name"] not in seen:
            seen.add(converted["name"])
            servers.append(converted)
    return servers


def _mcp_from_cursor_config() -> list[dict]:
    path = Path.home() / ".cursor" / "mcp.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    mapping = data.get("mcpServers") if isinstance(data, dict) else None
    return _mcp_from_mapping(mapping)


def _mcp_spec_to_server(name: str, spec) -> dict | None:
    if not isinstance(spec, dict):
        return None
    cmd = spec.get("command")
    args = spec.get("args") or []
    if isinstance(cmd, str):
        command = [cmd, *(args if isinstance(args, list) else [])]
    elif isinstance(cmd, list) and cmd:
        command = [str(c) for c in cmd]
    else:
        return None
    env = spec.get("env") if isinstance(spec.get("env"), dict) else {}
    return {"name": name, "command": command, "env": env, "enabled": True}


def _unique_existing_files(values: list) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values:
        if not isinstance(raw, str) or not raw.strip():
            continue
        p = Path(raw).expanduser()
        if not p.is_file():
            continue
        key = str(p).lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(str(p))
    return out


def _unique_existing_dirs(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[Path] = set()
    for raw in values:
        p = Path(raw).expanduser()
        if not p.is_dir():
            continue
        try:
            resolved = p.resolve()
        except OSError:
            resolved = p
        if resolved in seen:
            continue
        seen.add(resolved)
        out.append(str(p))
    return out


def _add_if_file(canon_files: list[str], path: Path) -> None:
    if not path.is_file():
        return
    key = str(path).lower()
    if any(existing.lower() == key for existing in canon_files):
        return
    canon_files.append(str(path))
