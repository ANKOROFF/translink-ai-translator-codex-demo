"""Bootstrap and update helpers for the Codex-oriented local workflow."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path


class UpdateAction(StrEnum):
    CONTINUE = "CONTINUE"
    FAST_FORWARD = "FAST_FORWARD"
    STOP_DIRTY_UPDATE = "STOP_DIRTY_UPDATE"
    STOP_DIVERGED = "STOP_DIVERGED"


@dataclass(frozen=True, slots=True)
class GitStatus:
    branch: str
    upstream: str | None
    ahead: int
    behind: int
    dirty: bool


STATUS_PREFIX = "## "
UPSTREAM_PATTERN = re.compile(
    r"^## (?P<branch>.+?)(?:\.\.\.(?P<upstream>[^ ]+))?(?: \[(?P<flags>.+)\])?$"
)


def parse_status_short_branch(output: str) -> GitStatus:
    lines = [line.rstrip() for line in output.splitlines() if line.strip()]
    if not lines or not lines[0].startswith(STATUS_PREFIX):
        raise ValueError("git status output must start with '## '")
    header = UPSTREAM_PATTERN.match(lines[0])
    if header is None:
        raise ValueError("unsupported git status header")
    flags = header.group("flags") or ""
    ahead = _parse_flag(flags, "ahead")
    behind = _parse_flag(flags, "behind")
    dirty = any(not line.startswith("## ") for line in lines)
    return GitStatus(
        branch=header.group("branch") or "HEAD",
        upstream=header.group("upstream"),
        ahead=ahead,
        behind=behind,
        dirty=dirty,
    )


def recommend_update(status: GitStatus) -> UpdateAction:
    if status.dirty and status.behind > 0:
        return UpdateAction.STOP_DIRTY_UPDATE
    if status.ahead > 0 and status.behind > 0:
        return UpdateAction.STOP_DIVERGED
    if status.behind > 0:
        return UpdateAction.FAST_FORWARD
    return UpdateAction.CONTINUE


def healthcheck(repo_root: Path) -> dict[str, object]:
    src_root = repo_root / "src"
    if str(src_root) not in sys.path:
        sys.path.insert(0, str(src_root))
    imports = {}
    for module in ("fastapi", "lxml", "openpyxl", "pypdf", "docx", "uvicorn"):
        try:
            __import__(module)
        except Exception as exc:  # pragma: no cover - exercised by script only
            imports[module] = str(exc)
        else:
            imports[module] = "ok"
    required_paths = {
        "TRANSLINK_RULES.md": repo_root / "TRANSLINK_RULES.md",
        "AGENTS.md": repo_root / "AGENTS.md",
        "prompts/case2_install_ru.md": repo_root / "prompts" / "case2_install_ru.md",
        "prompts/case2_run_ru.md": repo_root / "prompts" / "case2_run_ru.md",
        "prompts/case1_browser_universal.md": repo_root / "prompts" / "case1_browser_universal.md",
        "templates/customer_glossary_input_template.xlsx": repo_root
        / "templates"
        / "customer_glossary_input_template.xlsx",
    }
    missing = [name for name, path in required_paths.items() if not path.exists()]
    passed = not missing and all(result == "ok" for result in imports.values())
    return {
        "passed": passed,
        "missing_paths": missing,
        "imports": imports,
        "repo_root": str(repo_root),
    }


def _parse_flag(flags: str, name: str) -> int:
    match = re.search(rf"{name} (\d+)", flags)
    return int(match.group(1)) if match else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m translink.bootstrap")
    sub = parser.add_subparsers(dest="command", required=True)

    parse_cmd = sub.add_parser("parse-status")
    parse_cmd.add_argument("--output-file", type=Path, required=True)

    decide_cmd = sub.add_parser("recommend-update")
    decide_cmd.add_argument("--output-file", type=Path, required=True)

    health_cmd = sub.add_parser("healthcheck")
    health_cmd.add_argument("--repo-root", type=Path, default=Path.cwd())

    args = parser.parse_args(argv)
    if args.command == "parse-status":
        text = args.output_file.read_text(encoding="utf-8")
        print(json.dumps(asdict(parse_status_short_branch(text)), ensure_ascii=False, indent=2))
        return 0
    if args.command == "recommend-update":
        text = args.output_file.read_text(encoding="utf-8")
        print(recommend_update(parse_status_short_branch(text)))
        return 0
    result = healthcheck(args.repo_root)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":  # pragma: no cover - CLI glue
    raise SystemExit(main())
