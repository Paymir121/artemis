from pathlib import Path, PurePosixPath


def to_posix_relative(path: str | Path, root: str | Path) -> str:
    """POSIX-normalized path relative to root. Raises ValueError if it escapes."""
    resolved = Path(path).resolve()
    root_resolved = Path(root).resolve()
    rel = resolved.relative_to(root_resolved)
    posix = PurePosixPath(rel).as_posix()
    if ".." in posix.split("/"):
        raise ValueError(f"Path '{path}' contains '..'")
    return posix



class PathSandboxError(Exception):
    pass


class PathSandbox:
    def __init__(
        self,
        project_root: str | Path,
        extra_read_roots: list[Path] | tuple = (),
        extra_write_roots: list[Path] | tuple = (),
        vault_root: str | Path | None = None,
    ):
        self._root = Path(project_root).resolve()
        self._extra_read = tuple(_normalize_roots(extra_read_roots))
        self._extra_write = tuple(_normalize_roots(extra_write_roots))
        self._vault_root = Path(vault_root).expanduser().resolve() if vault_root else None
        # Runtime grants from the interactive permission UI. Separate from
        # _extra_read (and from each other) so an allowed READ cannot leak
        # into VALIDATE/compile_check, and an allowed WRITE cannot satisfy
        # a later READ of a different file — see allow_read / allow_write.
        self._permitted_reads: set[Path] = set()
        self._permitted_writes: set[Path] = set()

    @property
    def root(self) -> Path:
        return self._root

    def _resolve(self, path: str | Path) -> Path:
        mapped = self._map_vault_alias(path)
        if mapped is not None:
            return mapped
        p = Path(path)
        if p.is_absolute():
            return p.resolve()
        return (self._root / p).resolve()

    def _map_vault_alias(self, path: str | Path) -> Path | None:
        if self._vault_root is None:
            return None
        raw = str(path).replace("\\", "/").strip()
        if raw != "vault" and not raw.startswith("vault/"):
            return None
        rest = raw[len("vault"):].lstrip("/")
        candidate = (self._vault_root / rest).resolve() if rest else self._vault_root
        if candidate != self._vault_root and not _is_inside(candidate, self._vault_root):
            raise PathSandboxError(
                f"Path '{path}' escapes knowledge vault '{self._vault_root}'"
            )
        return candidate

    def validate(self, path: str | Path, *, write: bool = False) -> Path:
        resolved = self._resolve(path)
        if _is_inside(resolved, self._root):
            return resolved
        if self._vault_root is not None and (
            resolved == self._vault_root or _is_inside(resolved, self._vault_root)
        ):
            return resolved
        extras = self._extra_write if write else self._extra_read
        for extra in extras:
            if extra.is_file() and resolved == extra:
                return resolved
            if extra.is_dir() and _is_inside(resolved, extra):
                return resolved
        raise PathSandboxError(
            f"Path '{path}' escapes project root '{self._root}'"
        )

    def allow_read(self, path: str | Path) -> Path:
        resolved = self._resolve(path)
        self._permitted_reads.add(resolved)
        return resolved

    def revoke_read(self, resolved: Path) -> None:
        self._permitted_reads.discard(resolved)

    def permitted_read(self, path: str | Path) -> Path | None:
        resolved = self._resolve(path)
        if resolved in self._permitted_reads:
            return resolved
        return None

    def allow_write(self, path: str | Path) -> Path:
        resolved = self._resolve(path)
        self._permitted_writes.add(resolved)
        return resolved

    def revoke_write(self, resolved: Path) -> None:
        self._permitted_writes.discard(resolved)

    def permitted_write(self, path: str | Path) -> Path | None:
        resolved = self._resolve(path)
        if resolved in self._permitted_writes:
            return resolved
        return None


def _normalize_roots(raws: list[Path] | tuple) -> list[Path]:
    extras: list[Path] = []
    for raw in raws:
        try:
            extras.append(Path(raw).expanduser().resolve())
        except OSError:
            extras.append(Path(raw).expanduser())
    return extras


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False
