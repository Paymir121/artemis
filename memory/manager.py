import os
from pathlib import Path


class MemoryWriteDenied(Exception):
    pass


class MemoryManager:
    def __init__(self, memory_dir: str | Path, writable_files: list[str]):
        self._dir = Path(memory_dir).resolve()
        self._writable = set(writable_files)

    def read_file(self, filename: str) -> str:
        path = self._resolve(filename)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_file(self, filename: str, content: str) -> None:
        if filename not in self._writable:
            raise MemoryWriteDenied(
                f"'{filename}' is not in WRITABLE_MEMORY_FILES"
            )
        path = self._resolve(filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, path)

    def _resolve(self, filename: str) -> Path:
        resolved = (self._dir / filename).resolve()
        try:
            resolved.relative_to(self._dir)
        except ValueError:
            raise MemoryWriteDenied(
                f"'{filename}' escapes memory directory"
            )
        return resolved
