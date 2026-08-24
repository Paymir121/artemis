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
    """Return {"canon_files": [...], "skills_dirs": [...], "used_toolkit": bool, "found": [...]}.

    Only paths that actually exist on disk are returned. Never raises — a
    detection failure (unreadable toolkit.json, nothing found) just yields
    an emptier result, not an error.
    """
    toolkit_path = _find_toolkit_path()
    if toolkit_path is not None:
        from_toolkit = _from_toolkit(toolkit_path)
        if from_toolkit["canon_files"] or from_toolkit["skills_dirs"]:
            return {
                "canon_files": from_toolkit["canon_files"],
                "skills_dirs": from_toolkit["skills_dirs"],
                "used_toolkit": True,
                "found": [str(toolkit_path), *from_toolkit["canon_files"], *from_toolkit["skills_dirs"]],
            }

    direct = _from_direct_candidates()
    return {
        "canon_files": direct["canon_files"],
        "skills_dirs": direct["skills_dirs"],
        "used_toolkit": False,
        "found": [*direct["canon_files"], *direct["skills_dirs"]],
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
    (seen in the wild) as well as a flat object."""
    try:
        data = json.loads(toolkit_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"canon_files": [], "skills_dirs": []}

    if isinstance(data.get("toolkit"), dict):
        data = data["toolkit"]

    canon_files: list[str] = []
    for key in ("user_canon", "canon", "canon_path", "claude_md", "global_canon"):
        val = data.get(key)
        if isinstance(val, str) and Path(val).expanduser().is_file():
            canon_files.append(val)
            break

    skills_dirs: list[str] = []
    skills = data.get("skills")
    candidates: list[str] = []
    if isinstance(skills, str):
        candidates = [skills]
    elif isinstance(skills, dict):
        candidates = [
            skills[k] for k in ("machine", "root", "dir", "path") if isinstance(skills.get(k), str)
        ]
    for val in candidates:
        if val and Path(val).expanduser().is_dir():
            skills_dirs.append(val)
            break

    return {"canon_files": canon_files, "skills_dirs": skills_dirs}


def _from_direct_candidates() -> dict:
    home = Path.home()
    canon_candidates = [home / ".claude" / "CLAUDE.md"]
    skills_candidates = [
        home / ".claude" / "skills",
        home / ".cursor" / "skills",
        home / ".agents" / "skills",
    ]

    canon_files = [str(p) for p in canon_candidates if p.is_file()]

    skills_dirs: list[str] = []
    seen_resolved: set[Path] = set()
    for p in skills_candidates:
        if not p.is_dir():
            continue
        try:
            resolved = p.resolve()
        except OSError:
            resolved = p
        if resolved in seen_resolved:
            continue  # e.g. ~/.cursor/skills is often a junction to ~/.claude/skills
        seen_resolved.add(resolved)
        skills_dirs.append(str(p))

    return {"canon_files": canon_files, "skills_dirs": skills_dirs}
