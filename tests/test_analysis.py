"""green-sloth's validations, executed by `mxlpy.analysis`, match their goldens.

green-sloth's own engine is held to the same goldens, so MxlPy and mxlweb-core
agree on every analysis. See `e2e/analysis.py`.
"""

from __future__ import annotations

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


@pytest.mark.parametrize("slug", xfails.params("analysis", analysis.slugs(), "golden"))
def test_goldens(slug: str, analysis_dir: Path) -> None:
    if bad := analysis.failures(slug, analysis_dir):
        pytest.fail("\n".join(bad), pytrace=False)
