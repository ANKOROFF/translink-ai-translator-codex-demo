from __future__ import annotations

from translink.bootstrap import GitStatus, UpdateAction, parse_status_short_branch, recommend_update


def test_parse_status_short_branch_detects_clean_ff_case() -> None:
    status = parse_status_short_branch("## main...origin/main [behind 2]\n")
    assert status == GitStatus("main", "origin/main", 0, 2, False)


def test_parse_status_short_branch_detects_dirty_state() -> None:
    status = parse_status_short_branch("## main...origin/main\n M AGENTS.md\n?? prompts/\n")
    assert status.dirty is True
    assert status.behind == 0
    assert status.ahead == 0


def test_recommend_update_prefers_safe_stop_for_dirty_repo_with_updates() -> None:
    status = GitStatus("main", "origin/main", 0, 3, True)
    assert recommend_update(status) is UpdateAction.STOP_DIRTY_UPDATE


def test_recommend_update_stops_diverged_branch() -> None:
    status = GitStatus("main", "origin/main", 1, 1, False)
    assert recommend_update(status) is UpdateAction.STOP_DIVERGED


def test_recommend_update_fast_forwards_clean_behind_branch() -> None:
    status = GitStatus("main", "origin/main", 0, 1, False)
    assert recommend_update(status) is UpdateAction.FAST_FORWARD
