"""
Layered context "out of the box": a global canon (~/.artemis/ARTEMIS.md), a
project canon (reuses an existing AGENTS.md/CLAUDE.md if the project already
has one for other agents — no duplicate file required), optionally imported
external sources (config.json → context_layers.import), skills, and prior
session memory — assembled into one prefix folded into the plan prompt.

Read-only: nothing here ever writes to a canon/skill file or an imported path.
"""

import dataclasses
import re
from pathlib import Path

from logger.logger import py_logger

_PROJECT_CANON_NAMES = ("ARTEMIS.md", "AGENTS.md", "CLAUDE.md")
_WORD_RE = re.compile(r"[a-zA-Zа-яА-ЯёЁ0-9]+")


@dataclasses.dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str
    source_path: Path


def global_profile_dir() -> Path:
    return Path.home() / ".artemis"


# ── Canon ────────────────────────────────────────────────────────────────

def load_canon(project_root: str | Path, cfg, memory=None) -> str:
    """Assemble the layered canon text: global → project → imported → memory.
    Empty string if context_layers is disabled or nothing was found — never
    fabricates content, never raises on a missing/unreadable source."""
    if not cfg.context_layers_enabled:
        return ""

    root = Path(project_root)
    sections: list[str] = []

    _append_canon(sections, "Глобальный канон (~/.artemis/ARTEMIS.md)",
                  global_profile_dir() / "ARTEMIS.md", cfg)

    project_canon = _find_project_canon(root)
    if project_canon is not None:
        _append_canon(sections, f"Канон проекта ({project_canon.name})", project_canon, cfg)

    for raw in cfg.context_layers_import_canon:
        path = Path(raw).expanduser()
        _append_canon(sections, f"Импортировано ({path})", path, cfg)

    if memory is not None:
        mem_text = memory.read_file("session.md")
        if mem_text.strip():
            sections.append(
                f"## Память предыдущих сессий\n{_truncate(mem_text, cfg.context_layers_max_canon_bytes)}"
            )

    return "\n\n".join(sections)


def canon_sources(project_root: str | Path, cfg) -> list[str]:
    """Human-readable labels of every canon source that actually contributed
    — for the CONTEXT_LAYERS_LOADED event, not for building the prompt."""
    if not cfg.context_layers_enabled:
        return []
    root = Path(project_root)
    sources = []
    if (global_profile_dir() / "ARTEMIS.md").is_file():
        sources.append("~/.artemis/ARTEMIS.md")
    project_canon = _find_project_canon(root)
    if project_canon is not None:
        sources.append(project_canon.name)
    for raw in cfg.context_layers_import_canon:
        if Path(raw).expanduser().is_file():
            sources.append(str(raw))
    return sources


def _find_project_canon(project_root: Path) -> Path | None:
    for name in _PROJECT_CANON_NAMES:
        candidate = project_root / name
        if candidate.is_file():
            return candidate
    return None


def _append_canon(sections: list[str], label: str, path: Path, cfg) -> None:
    if not path.is_file():
        return
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        py_logger.warning(f"context_layers: could not read {path}: {e}")
        return
    if not text.strip():
        return
    sections.append(f"## {label}\n{_truncate(text, cfg.context_layers_max_canon_bytes)}")


def _truncate(text: str, max_bytes: int) -> str:
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return text
    return data[:max_bytes].decode("utf-8", errors="ignore") + "\n...(truncated)"


# ── Skills ───────────────────────────────────────────────────────────────

def select_skills(task: str, project_root: str | Path, cfg) -> list[Skill]:
    """Deterministic keyword-overlap match against each skill's description —
    no extra LLM call, so this can't hallucinate a skill and doesn't cost
    another round-trip. Empty list if nothing scores above zero overlap."""
    if not cfg.context_layers_enabled:
        return []

    candidates = discover_skills(_skill_dirs(project_root, cfg))
    if not candidates:
        return []

    task_words = _keywords(task)
    if not task_words:
        return []

    scored: list[tuple[int, Skill]] = []
    for skill in candidates:
        desc_words = _keywords(skill.description or "") | _keywords(skill.name)
        overlap = len(task_words & desc_words)
        if overlap > 0:
            scored.append((overlap, skill))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [skill for _, skill in scored[: max(0, cfg.context_layers_max_skills_injected)]]


def skills_catalog(project_root: str | Path, cfg) -> str:
    """Name + description of every discovered skill — cheap enough to always
    fold into the plan prefix so the model can *list* skills, not only use
    the three whose description happened to overlap the task."""
    if not cfg.context_layers_enabled:
        return ""
    skills = discover_skills(_skill_dirs(project_root, cfg))
    if not skills:
        return ""
    lines = [
        "## Каталог доступных skills",
        "Полные тела подставляются только при совпадении с задачей. "
        "Для вопроса «какие skills доступны» отвечай по этому списку, "
        "а не по .ai/skills текущего репозитория.",
    ]
    for s in skills:
        desc = (s.description or "").strip() or "(нет описания)"
        lines.append(f"- {s.name}: {desc}")
    return "\n".join(lines)


def skills_context(skills: list[Skill], cfg) -> str:
    if not skills:
        return ""
    blocks = [
        f"## Skill: {s.name}\n{_truncate(s.body, cfg.context_layers_max_skill_bytes)}"
        for s in skills
    ]
    return "\n\n".join(blocks)


def discover_skills(dirs: list[Path]) -> list[Skill]:
    skills: list[Skill] = []
    seen: set[Path] = set()
    for d in dirs:
        if not d.is_dir():
            continue
        for sub in sorted(d.iterdir()):
            if sub.is_dir():
                for skill_name in ("SKILL.md", "skill.md"):
                    candidate = sub / skill_name
                    if candidate.is_file():
                        _add_skill(skills, seen, candidate)
                        break
        for candidate in sorted(d.glob("*.md")):
            _add_skill(skills, seen, candidate)
    return skills


def _add_skill(skills: list[Skill], seen: set[Path], path: Path) -> None:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    if resolved in seen:
        return
    seen.add(resolved)
    skill = _parse_skill_file(path)
    if skill is not None:
        skills.append(skill)


def _parse_skill_file(path: Path) -> Skill | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    name = path.parent.name if path.name.upper() == "SKILL.MD" else path.stem
    description = ""
    body = text

    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            frontmatter = text[3:end].strip()
            body = text[end + 4:].lstrip("\n")
            for line in frontmatter.splitlines():
                if ":" not in line:
                    continue
                key, _, val = line.partition(":")
                key = key.strip().lower()
                val = val.strip()
                if key == "name" and val:
                    name = val
                elif key == "description":
                    description = val

    return Skill(name=name, description=description, body=body.strip(), source_path=path)


def _skill_dirs(project_root: str | Path, cfg) -> list[Path]:
    root = Path(project_root)
    dirs = [
        global_profile_dir() / "skills",
        root / ".artemis" / "skills",
        root / ".ai" / "skills",
        root / ".claude" / "skills",
    ]
    dirs.extend(Path(p).expanduser() for p in cfg.context_layers_import_skills)
    return dirs


_VAULT_ENTRY_NAMES = frozenset({"home.md", "00_home.md"})


def extra_read_roots(cfg) -> list[Path]:
    """Imported canon files (or the vault dir for Home.md) + skills dirs —
    READ-only sandbox extras. Regular canon stays a single file so importing
    C:\\dev\\CLAUDE.md does not open all of C:\\dev for READ."""
    if not cfg.context_layers_enabled:
        return []
    roots: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        key = str(p).lower()
        if key in seen:
            return
        seen.add(key)
        roots.append(p)

    for raw in cfg.context_layers_import_canon:
        p = Path(raw).expanduser()
        if p.name.lower() in _VAULT_ENTRY_NAMES:
            _add(p.parent)
        else:
            _add(p)
    for raw in cfg.context_layers_import_skills:
        _add(Path(raw).expanduser())
    return roots


def mcp_catalog(cfg) -> str:
    """Name + command of configured MCP servers — always cheap enough to
    fold into the plan/final prefix so 'какие MCP' is answered from here,
    not from this repository's source tree."""
    if not cfg.context_layers_enabled:
        return ""
    servers = getattr(cfg, "mcp_servers", ()) or ()
    if not servers:
        return ""
    lines = [
        "## MCP-серверы (config.json)",
        "Это машинные MCP, не репозиторий Artemis. "
        "Для вопроса «какие MCP» отвечай по этому списку.",
    ]
    for spec in servers:
        if not isinstance(spec, dict):
            continue
        name = spec.get("name") or "?"
        enabled = spec.get("enabled", True)
        cmd = spec.get("command") or []
        cmd_s = " ".join(str(c) for c in cmd) if isinstance(cmd, list) else str(cmd)
        flag = "вкл" if enabled else "выкл"
        lines.append(f"- {name} ({flag}): {cmd_s}")
    return "\n".join(lines)


def _keywords(text: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(text) if len(w) > 2}
