"""Resolve a project root from a typed path or a folder *name*.

Browsers' <input webkitdirectory> only expose the top folder name
(e.g. "dsinvent"), never C:\\dev\\dsinvent. Absolute paths pass through;
a bare name is matched against siblings of work_dir / default_root and
already-known session roots.
"""

from __future__ import annotations

import os
from pathlib import Path


def _folder_name(path: Path) -> str:
    return path.name.rstrip("\\/") or str(path)


def _try_dir(path: Path, out: list[Path]) -> None:
    try:
        if path.is_dir():
            out.append(path.resolve())
    except OSError:
        return


def _fingerprint_score(root: Path, files: list[str]) -> int:
    score = 0
    for rel in files[:40]:
        rel = str(rel).replace("\\", "/").lstrip("/")
        if not rel or rel.startswith(".."):
            continue
        try:
            if (root / rel).exists():
                score += 1
        except OSError:
            continue
    return score


def resolve_project_root(
    hint: str,
    *,
    work_dir: str = "",
    default_root: str | Path | None = None,
    extra_roots: list[str] | None = None,
    files: list[str] | None = None,
) -> Path:
    """Return the best existing directory for *hint*, or hint.resolve() if none."""
    raw = (hint or "").strip()
    if not raw:
        raise ValueError("empty project_root")
    typed = Path(raw).expanduser()
    if typed.is_absolute():
        try:
            return typed.resolve()
        except OSError:
            return typed

    candidates: list[Path] = []
    _try_dir(typed, candidates)

    bases: list[Path] = []
    if work_dir and str(work_dir).strip():
        wd = Path(work_dir).expanduser()
        bases.append(wd)
        bases.append(wd.parent)
    if default_root is not None:
        dr = Path(default_root)
        bases.append(dr)
        bases.append(dr.parent)
    for extra in extra_roots or []:
        if extra and str(extra).strip():
            bases.append(Path(extra).expanduser())

    seen_bases: set[str] = set()
    for base in bases:
        key = os.path.normcase(os.path.normpath(str(base)))
        if key in seen_bases:
            continue
        seen_bases.add(key)
        _try_dir(base / raw, candidates)
        try:
            resolved_base = base.resolve() if base.exists() else base
        except OSError:
            resolved_base = base
        if _folder_name(resolved_base).lower() == typed.name.lower():
            _try_dir(resolved_base, candidates)

    unique: list[Path] = []
    seen: set[str] = set()
    for cand in candidates:
        key = os.path.normcase(str(cand))
        if key not in seen:
            seen.add(key)
            unique.append(cand)

    if not unique:
        try:
            return typed.resolve()
        except OSError:
            return typed

    marks = [str(f) for f in (files or []) if f]
    if marks and len(unique) > 1:
        unique.sort(key=lambda p: _fingerprint_score(p, marks), reverse=True)
        if _fingerprint_score(unique[0], marks) > 0:
            return unique[0]

    known: list[Path] = []
    for extra in extra_roots or []:
        if not extra or not str(extra).strip():
            continue
        try:
            extra_key = os.path.normcase(str(Path(extra).expanduser().resolve()))
        except OSError:
            extra_key = os.path.normcase(os.path.normpath(str(extra)))
        for cand in unique:
            if os.path.normcase(str(cand)) == extra_key:
                known.append(cand)
                break
    if len(known) == 1:
        return known[0]
    if len(known) > 1:
        unique = known

    if len(unique) > 1:
        gitty = [p for p in unique if (p / ".git").exists()]
        if len(gitty) == 1:
            return gitty[0]
    return unique[0]
