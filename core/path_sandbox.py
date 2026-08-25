from pathlib import Path


class PathSandboxError(Exception):
    pass


class PathSandbox:
    def __init__(self, project_root: str | Path, extra_read_roots: list[Path] | tuple = ()):
        self._root = Path(project_root).resolve()
        extras: list[Path] = []
        for raw in extra_read_roots:
            try:
                extras.append(Path(raw).expanduser().resolve())
            except OSError:
                extras.append(Path(raw).expanduser())
        self._extra_read = tuple(extras)

    def validate(self, path: str | Path, *, write: bool = False) -> Path:
        p = Path(path)
        if p.is_absolute():
            resolved = p.resolve()
        else:
            resolved = (self._root / p).resolve()
        if _is_inside(resolved, self._root):
            return resolved
        if not write:
            for extra in self._extra_read:
                if extra.is_file() and resolved == extra:
                    return resolved
                if extra.is_dir() and _is_inside(resolved, extra):
                    return resolved
        raise PathSandboxError(
            f"Path '{path}' escapes project root '{self._root}'"
        )


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False
