"""green-sloth's validations, executed by `mxlpy.analysis`, match their goldens.

green-sloth's own engine is held to the same goldens, so MxlPy and mxlweb-core
agree on every analysis. See `e2e/analysis.py`.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest
from conftest import build_once

from e2e import analysis, xfails

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(scope="session")
def analysis_dir(tmp_path_factory: pytest.TempPathFactory, worker_id: str) -> Path:
    """Every green-sloth model's analysis document, exported once per session."""
    with build_once("analysis", tmp_path_factory, worker_id) as build:
        if build:
            analysis.export()
    return analysis.OUT


# MXL_E2E_SHARD="i/n" runs the i-th of n shards (CI); MXL_E2E_FULL=1 every scan row.
SLUGS = analysis.slugs(os.environ.get("MXL_E2E_SHARD"))


@pytest.mark.parametrize("slug", xfails.params("analysis", SLUGS, "golden"))
def test_goldens(slug: str, analysis_dir: Path) -> None:
    full = os.environ.get("MXL_E2E_FULL") == "1"
    if bad := analysis.failures(slug, analysis_dir, full=full):
        pytest.fail("\n".join(bad), pytrace=False)
