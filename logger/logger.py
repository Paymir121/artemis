"""
Logger — adapted from ts_piot.
Writes to console (colored), daily rotating file, and broadcasts to WebSocket clients.
"""

import asyncio
import logging
import os
from collections import deque
from datetime import datetime
from pathlib import Path

from logger.broadcast import get_main_loop

# ── Module-level singletons shared with the API server ────────────────────
LOG_BUFFER: deque[str] = deque(maxlen=2000)
WS_CLIENTS: set = set()   # FastAPI WebSocket objects registered by /ws/logs

_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _get_log_dir() -> Path:
    log_dir = _PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir


def push_log(line: str) -> None:
    """Store line in buffer and broadcast to all connected WebSocket clients.

    push_log() is called from py_logger.* anywhere in the codebase, including
    from inside run_agent() — a worker thread with no running asyncio loop of
    its own. asyncio.get_running_loop() would raise RuntimeError there, so we
    dispatch onto the captured main loop via run_coroutine_threadsafe() instead.
    """
    line = line.rstrip()
    if not line:
        return
    LOG_BUFFER.append(line)
    loop = get_main_loop()
    if loop is None:
        return
    for ws in list(WS_CLIENTS):
        try:
            asyncio.run_coroutine_threadsafe(ws.send_text(line), loop)
        except Exception:
            pass


# ── Handlers ───────────────────────────────────────────────────────────────

class WebLogHandler(logging.Handler):
    """Capture log records and push to WebSocket clients."""
    def emit(self, record: logging.LogRecord) -> None:
        try:
            push_log(self.format(record))
        except Exception:
            pass


class ColoredFormatter(logging.Formatter):
    _COLORS: dict[str, str] = {
        "DEBUG":    "\033[35m",
        "INFO":     "\033[34m",
        "SUCCESS":  "\033[36m",
        "WARNING":  "\033[33m",
        "ERROR":    "\033[31m",
        "CRITICAL": "\033[31m",
        "COMPLETE": "\033[32m",
        "RESET":    "\033[0m",
    }

    def format(self, record: logging.LogRecord) -> str:
        msg = super().format(record)
        color = self._COLORS.get(record.levelname, "")
        if color:
            msg = f"{color}{msg}{self._COLORS['RESET']}"
        return msg


class DayRotatingFileHandler(logging.Handler):
    """One log file per calendar day: logs/YYYY-MM-DD.log"""

    def __init__(self, log_dir: Path) -> None:
        super().__init__()
        self.createLock()
        self._log_dir = log_dir
        self._current_date: str | None = None
        self._stream = None

    def _open(self) -> None:
        today = datetime.now().strftime("%Y-%m-%d")
        if self._stream and today == self._current_date:
            return
        if self._stream:
            try:
                self._stream.close()
            except Exception:
                pass
        self._current_date = today
        self._stream = open(self._log_dir / f"{today}.log", "a", encoding="utf-8")

    def emit(self, record: logging.LogRecord) -> None:
        try:
            with self.lock:
                self._open()
                self._stream.write(self.format(record) + "\n")
                self._stream.flush()
        except Exception:
            self.handleError(record)

    def close(self) -> None:
        with self.lock:
            if self._stream:
                try:
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
        super().close()


# ── Logger class ───────────────────────────────────────────────────────────

_FMT_FILE    = "%(asctime)s - %(levelname)s - %(message)s"
_FMT_CONSOLE = "|%(levelname)-8s|%(asctime)s|: %(message)s"

# Shared file handler — one per process so only one file opens per day
_file_handler: DayRotatingFileHandler | None = None


def _get_file_handler() -> DayRotatingFileHandler:
    global _file_handler
    if _file_handler is None:
        _file_handler = DayRotatingFileHandler(_get_log_dir())
        _file_handler.setFormatter(logging.Formatter(_FMT_FILE))
    return _file_handler


class Logger(logging.Logger):
    SUCCESS  = 25
    COMPLETE = 11
    logging.addLevelName(SUCCESS,  "SUCCESS")
    logging.addLevelName(COMPLETE, "COMPLETE")

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.setLevel(logging.DEBUG)

        self.addHandler(_get_file_handler())

        console = logging.StreamHandler()
        console.setFormatter(ColoredFormatter(_FMT_CONSOLE))
        self.addHandler(console)

        web = WebLogHandler()
        web.setFormatter(logging.Formatter(_FMT_CONSOLE))
        self.addHandler(web)

    def success(self, msg: str, *args, **kwargs) -> None:
        if self.isEnabledFor(self.SUCCESS):
            self._log(self.SUCCESS, msg, args, **kwargs)

    def complete(self, msg: str, *args, **kwargs) -> None:
        if self.isEnabledFor(self.COMPLETE):
            self._log(self.COMPLETE, msg, args, **kwargs)


py_logger: Logger = Logger("artemis")
