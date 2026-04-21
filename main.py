"""
Artemis — точка входа.
Запускает FastAPI-сервер через uvicorn.
"""

import uvicorn

from config.manager import ConfigManager


def main() -> None:
    cfg = ConfigManager().load_snapshot()
    uvicorn.run(
        "api.server:app",
        host=cfg.api_host,
        port=cfg.api_port,
        reload=False,
        access_log=False,
    )


if __name__ == "__main__":
    main()
