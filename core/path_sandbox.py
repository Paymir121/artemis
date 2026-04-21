from pathlib import Path


class PathSandboxError(Exception):
    pass


class PathSandbox:
    def __init__(self, project_root: str | Path):
        self._root = Path(project_root).resolve()

    def validate(self, path: str | Path) -> Path:
        p = Path(path)
        # Absolute paths are resolved directly; relative paths are anchored to root.
        if p.is_absolute():
            resolved = p.resolve()
        else:
            resolved = (self._root / p).resolve()
        try:
            resolved.relative_to(self._root)
        except ValueError:
            raise PathSandboxError(
                f"Path '{path}' escapes project root '{self._root}'"
            )
        return resolved
