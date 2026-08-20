"""Content-addressed filesystem storage for local job artifacts."""

from __future__ import annotations

import os
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from translink.core.errors import ArtifactHashMismatch, ArtifactStorageError


@dataclass(frozen=True, slots=True)
class StoredArtifact:
    content_sha256: str
    byte_size: int
    path: Path


class ArtifactStore:
    """Stores immutable blobs by content hash; SQLite stores references, never bytes."""

    def __init__(self, runtime_root: Path) -> None:
        self.root = runtime_root / "artifacts"
        self.temp_root = runtime_root / "temp"
        self.root.mkdir(parents=True, exist_ok=True)
        self.temp_root.mkdir(parents=True, exist_ok=True)

    def import_file(self, source: Path) -> StoredArtifact:
        try:
            return self.store_bytes(source.read_bytes())
        except OSError as exc:
            raise ArtifactStorageError(f"cannot import artifact {source.name}: {exc}") from exc

    def store_bytes(self, data: bytes, *, fail_after_temp_write: bool = False) -> StoredArtifact:
        digest = sha256(data).hexdigest()
        destination = self.path_for(digest)
        if destination.is_file():
            self._verify(destination, digest, len(data))
            return StoredArtifact(digest, len(data), destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            with NamedTemporaryFile(dir=self.temp_root, prefix="artifact-", delete=False) as handle:
                temp_path = Path(handle.name)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            self._verify(temp_path, digest, len(data))
            if fail_after_temp_write:
                raise ArtifactStorageError("injected failure after temporary artifact write")
            try:
                os.link(temp_path, destination)
            except FileExistsError:
                pass
            except OSError as exc:
                if not destination.is_file():
                    raise ArtifactStorageError("cannot atomically publish artifact") from exc
            self._verify(destination, digest, len(data))
            return StoredArtifact(digest, len(data), destination)
        except OSError as exc:
            raise ArtifactStorageError(f"cannot store artifact: {exc}") from exc
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def path_for(self, digest: str) -> Path:
        return self.root / digest[:2] / digest

    def read_verified(self, digest: str, expected_size: int) -> bytes:
        path = self.path_for(digest)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ArtifactStorageError(f"artifact {digest} is unavailable: {exc}") from exc
        if sha256(data).hexdigest() != digest or len(data) != expected_size:
            raise ArtifactHashMismatch(f"artifact {digest} failed integrity verification")
        return data

    def exists_verified(self, digest: str, expected_size: int) -> bool:
        try:
            self.read_verified(digest, expected_size)
        except ArtifactStorageError:
            return False
        return True

    @staticmethod
    def _verify(path: Path, expected_digest: str, expected_size: int) -> None:
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ArtifactStorageError(f"cannot verify artifact: {exc}") from exc
        if len(data) != expected_size or sha256(data).hexdigest() != expected_digest:
            raise ArtifactHashMismatch("stored artifact hash does not match expected content")
