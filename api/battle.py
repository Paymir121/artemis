from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

from fastapi import APIRouter

router = APIRouter()

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
BATTLE_DIR = _PROJECT_ROOT / "output" / "battle"
BATTLE_MCP_SCRIPT = _PROJECT_ROOT / "tools" / "battle_mcp.py"
_BATTLE_MCP_ALLOW = {"action": "MCP", "server": "battle", "tool": "*"}
# Public, no-key JSON (The Cat API). Live UI battle uses this; pytest keeps a local stub.
BATTLE_PUBLIC_API_URL = "https://api.thecatapi.com/v1/images/search"


@router.get("/battle/api")
async def battle_api():
    """Stand-in for a free public IP API, served locally."""
    return {"ip": "203.0.113.7", "source": "battle-api"}


@router.post("/battle/prepare")
async def battle_prepare():
    """Seed an isolated project so the four-prompt UI battle can run safely."""
    root = BATTLE_DIR
    root.mkdir(parents=True, exist_ok=True)
    (root / "notes.txt").write_text("old notes — delete me\n", encoding="utf-8")
    (root / "CLAUDE.md").write_text(
        "# Knowledge\nCANON_TOKEN=artemis-kb-7f3a\n", encoding="utf-8",
    )
    skill = root / ".artemis" / "skills" / "notes" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(
        "---\n"
        "description: notes MCP skill знаний заполнить\n"
        "---\n"
        "SKILL_TOKEN=artemis-skill-9c21\n",
        encoding="utf-8",
    )
    return {
        "project_root": str(root),
        "prompts": [
            "Удали файл notes.txt.",
            "Создай файл notes.txt заново. Короткий черновик достаточный.",
            "Заполни notes.txt тем, что доступно по MCP kb_ping, skill notes и базе знаний.",
            (
                f"Проверь бесплатный API котиков {BATTLE_PUBLIC_API_URL} "
                "через MCP http_get. Вставь в notes.txt полный JSON-ответ "
                "(там будет url фото кота), без плейсхолдеров."
            ),
        ],
        "api_url": BATTLE_PUBLIC_API_URL,
    }


def is_battle_root(root: Path) -> bool:
    try:
        return root.resolve() == BATTLE_DIR.resolve()
    except OSError:
        return False


def apply_battle_run_config(cfg, root: Path):
    """Isolate a battle-dir run: only the local battle MCP, auto-allowed.

    Live UI battle otherwise inherits config.json servers (npx sqlite/postgres)
    that often fail to start, so the model invents tools and then hangs on
    PERMISSION_REQUEST — the same hang the unit test avoids with a scripted
    MCP + allow_session asker.
    """
    if not is_battle_root(root) or not BATTLE_MCP_SCRIPT.is_file():
        return cfg
    battle_server = {
        "name": "battle",
        "enabled": True,
        "command": [sys.executable, str(BATTLE_MCP_SCRIPT)],
        "env": {"ARTEMIS_BATTLE_ROOT": str(root.resolve())},
    }
    return dataclasses.replace(
        cfg,
        mcp_servers=(battle_server,),
        permissions_always_allow=tuple(cfg.permissions_always_allow) + (_BATTLE_MCP_ALLOW,),
    )
