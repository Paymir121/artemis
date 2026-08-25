"""Deterministic vault writeback when the LLM skips WRITE vault/ steps.

Live knowledge base is always ~/.artemis/vault (alias vault/), never the
install stub at {repo}/.artemis/vault.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from core.dispatch_result import DispatchResult
from core.path_sandbox import PathSandbox
from logger.logger import py_logger
from tools.write_file import write_file

_WRITEBACK_TASK_RE = re.compile(
    r"пополн|запис\w*\s+в\s+баз|запис\w*\s+баз|writeback|сохрани\w*\s+в\s+баз|"
    r"добав\w*\s+в\s+(баз|индекс|vault)|запомни|session\s*note|"
    r"баз[аы]\s+знан|obsidian|vault/",
    re.IGNORECASE,
)

_SLUG_RE = re.compile(r"[^a-zA-Zа-яА-ЯёЁ0-9]+")


def wants_writeback(task: str, skills_selected: list[str] | tuple = ()) -> bool:
    """True when this run should leave a vault note if the plan did not."""
    if "kb-writeback" in skills_selected:
        return True
    return bool(_WRITEBACK_TASK_RE.search(task or ""))


def plan_wrote_vault(written: list[str] | tuple) -> bool:
    for path in written or ():
        normalized = str(path).replace("\\", "/").lower()
        if normalized == "vault" or normalized.startswith("vault/"):
            return True
    return False


def slugify(text: str, max_len: int = 48) -> str:
    parts = [p for p in _SLUG_RE.split((text or "").strip().lower()) if p]
    slug = "-".join(parts)[:max_len].strip("-")
    return slug or "note"


def build_note_body(task: str, summary: str) -> str:
    today = date.today().isoformat()
    task_line = (task or "").strip() or "(no task)"
    summary_line = (summary or "").strip() or "(no summary)"
    return (
        f"# Session note — {today}\n\n"
        f"## Task\n{task_line}\n\n"
        f"## Summary\n{summary_line}\n"
    )


def append_index_line(index_text: str, line: str) -> str:
    """Insert a newest-first bullet after the header block."""
    text = (index_text or "").rstrip() + "\n"
    bullet = line if line.startswith("- ") else f"- {line}"
    # Drop the placeholder empty marker if present
    text = re.sub(
        r"(?m)^-\s*\(empty[^\n]*\)\s*\n?",
        "",
        text,
    )
    lines = text.splitlines(keepends=True)
    insert_at = 0
    for i, raw in enumerate(lines):
        if raw.startswith("#"):
            insert_at = i + 1
            continue
        if raw.strip() == "":
            insert_at = i + 1
            continue
        if raw.lstrip().startswith("-") or raw.strip():
            insert_at = i
            break
        insert_at = i + 1
    # Prefer right after first blank line following the title
    for i, raw in enumerate(lines):
        if raw.startswith("#"):
            # skip title + following blank/description lines until first bullet or end
            j = i + 1
            while j < len(lines) and not lines[j].lstrip().startswith("-"):
                if lines[j].strip() and not lines[j].startswith("#") and "Agents:" not in lines[j] and "Newest" not in lines[j]:
                    break
                j += 1
            insert_at = j
            break
    out = lines[:insert_at] + [bullet + "\n"] + lines[insert_at:]
    return "".join(out).rstrip() + "\n"


def ensure_vault_writeback(
    *,
    task: str,
    summary: str,
    written: list[str],
    skills_selected: list[str],
    sandbox: PathSandbox,
    cfg,
) -> list[str]:
    """WRITE vault/sessions/... + vault/INDEX.md when the plan skipped them.

    Returns paths written (vault/...), or [] if skipped / failed.
    """
    if not getattr(cfg, "context_layers_enabled", True):
        return []
    if not wants_writeback(task, skills_selected):
        return []
    if plan_wrote_vault(written):
        return []

    today = date.today().isoformat()
    title_slug = slugify(task)
    session_rel = f"vault/sessions/{today}-{title_slug}.md"
    index_rel = "vault/INDEX.md"
    note_body = build_note_body(task, summary)

    index_path = sandbox.validate(index_rel)
    try:
        old_index = index_path.read_text(encoding="utf-8") if index_path.is_file() else (
            "# Artemis knowledge index\n\nNewest first.\n\n"
        )
    except OSError as e:
        py_logger.warning(f"vault writeback: could not read INDEX: {e}")
        return []

    link_line = f"- [{today}] {task.strip()[:80] or title_slug} — {session_rel}"
    new_index = append_index_line(old_index, link_line)

    wrote: list[str] = []
    r1 = write_file(session_rel, note_body, sandbox)
    if not r1.ok:
        py_logger.warning(f"vault writeback: session note failed: {r1.content}")
        return []
    wrote.append(session_rel)

    r2 = write_file(index_rel, new_index, sandbox)
    if not r2.ok:
        py_logger.warning(f"vault writeback: INDEX failed: {r2.content}")
        return wrote

    wrote.append(index_rel)
    py_logger.info(f"vault writeback: wrote {wrote}")
    return wrote
