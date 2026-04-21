from pathlib import PurePosixPath, Path


def to_posix_relative(path: str | Path, root: str | Path) -> str:
    """Return POSIX-normalized path relative to root. Raises ValueError if escapes root."""
    resolved = Path(path).resolve()
    root_resolved = Path(root).resolve()
    rel = resolved.relative_to(root_resolved)  # raises ValueError if outside
    posix = PurePosixPath(rel).as_posix()
    if ".." in posix.split("/"):
        raise ValueError(f"Path '{path}' contains '..'")
    return posix
