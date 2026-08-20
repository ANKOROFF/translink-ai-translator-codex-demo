from __future__ import annotations

import gc
import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def release_large_xml_trees() -> None:
    """Golden MQXLIFF tests allocate large lxml trees; keep the full suite bounded."""
    yield
    gc.collect()


@pytest.fixture()
def fixture_dir() -> Path:
    return Path(__file__).parent / "fixtures" / "mqxliff"


@pytest.fixture()
def basic_path(fixture_dir: Path) -> Path:
    return fixture_dir / "basic.mqxliff"


@pytest.fixture()
def golden_path() -> Path:
    configured = os.environ.get("TRANSLINK_GOLDEN_MQXLIFF")
    path = Path(configured) if configured else Path(__file__).parents[1] / "samples/raw/private-golden.mqxliff"
    if not path.is_file():
        pytest.skip(
            "private MQXLIFF golden is unavailable; synthetic suite still covers the adapter"
        )
    return path
