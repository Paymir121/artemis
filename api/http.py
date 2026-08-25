from fastapi import HTTPException

from api.state import CurrentRun
from config.manager import ConfigError, ConfigManager, ConfigSnapshot


def require_idle(current_run: CurrentRun, message: str) -> None:
    if current_run.is_running():
        raise HTTPException(409, message)


def load_snapshot_or_500(mgr: ConfigManager) -> ConfigSnapshot:
    try:
        return mgr.load_snapshot()
    except ConfigError as e:
        raise HTTPException(500, f"Invalid config.json: {e}") from e


def write_raw_or_422(mgr: ConfigManager, data: dict) -> None:
    try:
        mgr.write_raw(data)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
