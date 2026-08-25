"""Folder picker for the local UI via PySide6.

Browsers never expose an absolute filesystem path from <input webkitdirectory>
or showDirectoryPicker() — only the top folder name. Artemis runs as a local
server and opens QFileDialog on a dedicated worker thread.
"""

from __future__ import annotations

from pathlib import Path

_qt_app = None


class BrowseUnavailable(Exception):
    """No GUI folder dialog could be opened on this process."""


def initial_dir(path: str | None) -> str | None:
    if not path or not str(path).strip():
        return None
    p = Path(path).expanduser()
    try:
        if p.is_dir():
            return str(p.resolve())
        if p.parent.is_dir():
            return str(p.parent.resolve())
    except OSError:
        return None
    return None


def pick_directory(initial: str | None = None) -> str | None:
    """Open a folder dialog. Returns an absolute path, or None if cancelled."""
    start = initial_dir(initial)
    try:
        return _pick_pyside(start)
    except (BrowseUnavailable, OSError):
        pass
    return _pick_tkinter(start)


def _ensure_qt_app():
    """QApplication must live on the browse worker (same thread every call)."""
    global _qt_app
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as e:
        raise BrowseUnavailable("PySide6 is not installed") from e

    app = QApplication.instance()
    if app is None:
        _qt_app = QApplication(["artemis-browse"])
        _qt_app.setQuitOnLastWindowClosed(False)
    else:
        _qt_app = app
    return _qt_app


def _pick_pyside(initial: str | None) -> str | None:
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QFileDialog
    except ImportError as e:
        raise BrowseUnavailable("PySide6 is not installed") from e

    _ensure_qt_app()
    dlg = QFileDialog(None, "Выберите папку", initial or "")
    dlg.setFileMode(QFileDialog.FileMode.Directory)
    dlg.setOption(QFileDialog.Option.ShowDirsOnly, True)
    dlg.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
    dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    try:
        accepted = dlg.exec() == QFileDialog.DialogCode.Accepted
        if not accepted:
            return None
        chosen = dlg.selectedFiles()
        if not chosen:
            return None
        return str(Path(chosen[0]).expanduser().resolve())
    except OSError as e:
        raise BrowseUnavailable(str(e)) from e
    finally:
        dlg.deleteLater()


def _pick_tkinter(initial: str | None) -> str | None:
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError as e:
        raise BrowseUnavailable("tkinter is not available") from e

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except tk.TclError:
        pass
    try:
        root.update()
        kwargs = {"mustexist": True}
        if initial:
            kwargs["initialdir"] = initial
        chosen = filedialog.askdirectory(**kwargs)
    except tk.TclError as e:
        raise BrowseUnavailable(str(e)) from e
    finally:
        root.destroy()
    if not chosen:
        return None
    return str(Path(chosen).resolve())
