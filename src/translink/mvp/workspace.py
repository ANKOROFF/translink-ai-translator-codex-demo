"""Application-owned directories for the portable local MVP."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class MvpWorkspace:
    root: Path
    input: Path
    output: Path
    data: Path
    logs: Path

    @classmethod
    def initialize(cls, root: Path) -> MvpWorkspace:
        workspace = cls(root, root / "input", root / "output", root / "data", root / "logs")
        for path in (
            workspace.root,
            workspace.input,
            workspace.output,
            workspace.data,
            workspace.logs,
        ):
            path.mkdir(parents=True, exist_ok=True)
        return workspace
