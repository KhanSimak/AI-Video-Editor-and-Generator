"""File storage behind a tiny interface. Local disk now; S3/R2 later (same two methods)."""
from __future__ import annotations

from pathlib import Path


class LocalStorage:
    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, key: str, data: bytes) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def path_of(self, key: str, create_parent: bool = False) -> Path:
        """Real file path for a key (for tools like FFmpeg that need a path)."""
        path = self._path(key)
        if create_parent:
            path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:  # block "../" escapes
            raise ValueError("invalid storage key")
        return path
