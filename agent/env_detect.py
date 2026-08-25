"""
Seed ~/.artemis from the install templates in {repo}/.artemis.

Artemis does not import Cursor, Claude Code, Goose, or toolkit.json.
Copy is file-level and never overwrites an existing dest file.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from logger.logger import py_logger


def seed_user_profile(
    install_dir: Path | None = None,
    dest_dir: Path | None = None,
) -> list[str]:
    """Copy missing template files into the live user profile. Never raises."""
    from agent import context_layers as cl
    src = Path(install_dir) if install_dir is not None else cl.install_profile_dir()
    dest = Path(dest_dir) if dest_dir is not None else cl.global_profile_dir()
    copied: list[str] = []
    if not src.is_dir():
        return copied
    try:
        for path in src.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(src)
            target = dest / rel
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            copied.append(rel.as_posix())
    except OSError as e:
        py_logger.warning(f"artemis profile seed: {e}")
        return copied
    if copied:
        py_logger.info(f"artemis profile seeded {len(copied)} file(s) into {dest}")
    return copied
