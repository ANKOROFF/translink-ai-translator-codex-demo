"""Portable launcher used by the PyInstaller Windows entry point."""

from __future__ import annotations

import argparse
import threading
import webbrowser
from pathlib import Path

import uvicorn

from .web import create_app
from .workspace import MvpWorkspace


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    MvpWorkspace.initialize(args.root)
    address = f"http://127.0.0.1:{args.port}"
    threading.Timer(0.8, lambda: webbrowser.open(address)).start()
    uvicorn.run(create_app(args.root), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
