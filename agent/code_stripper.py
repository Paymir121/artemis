"""
Strip noise from source files before sending to LLM context.
Removes multi-line commented-out code blocks, docstrings, and legacy markers,
leaving imports, signatures, and meaningful single-line comments.
"""

import re
from pathlib import Path


def strip_for_context(text: str, suffix: str) -> str:
    """Return a stripped version of *text* suitable for LLM context."""
    if suffix == ".py":
        return _strip_python(text)
    return text


# ── Python stripper ────────────────────────────────────────────────────────

_LEGACY_MARKERS = re.compile(
    r"#\s*(OLD|LEGACY|FIXME|HACK|XXX|REMOVED|DEAD|UNUSED|DEPRECATED)\b",
    re.IGNORECASE,
)


def _strip_python(src: str) -> str:
    lines   = src.splitlines()
    result  = []
    i       = 0
    n       = len(lines)

    while i < n:
        line     = lines[i]
        stripped = line.lstrip()

        # Remove triple-quoted docstrings / multi-line strings at module/class/func level
        if stripped.startswith('"""') or stripped.startswith("'''"):
            quote = stripped[:3]
            # single-line triple string
            rest  = stripped[3:]
            if quote in rest:
                i += 1
                continue
            # multi-line — skip until closing quote
            i += 1
            while i < n and quote not in lines[i]:
                i += 1
            i += 1
            continue

        # Detect runs of commented-out code (≥3 consecutive lines starting with #)
        if stripped.startswith("#"):
            run_start = i
            run       = []
            while i < n and lines[i].lstrip().startswith("#"):
                run.append(lines[i])
                i += 1
            if len(run) >= 3:
                # Keep only if it looks like a real annotation, not dead code
                # A "real" comment block has short lines (≤72 chars) without indented code
                if _is_dead_code_block(run):
                    continue
            result.extend(run)
            continue

        result.append(line)
        i += 1

    return "\n".join(result)


def _is_dead_code_block(lines: list[str]) -> bool:
    """Return True if this comment block looks like commented-out code."""
    code_like = 0
    for line in lines:
        content = line.lstrip("#").lstrip()
        # Heuristic: looks like code if it has assignments, calls, def/class/if/for/return
        if re.search(r"\b(def |class |if |for |while |return |import |from |\w+\s*=|\w+\s*\()", content):
            code_like += 1
        if _LEGACY_MARKERS.search(line):
            return True
    return code_like >= len(lines) // 2
