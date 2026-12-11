"""green-sloth's validations: MxlPy matches their goldens and mxlweb-core.

`mxlpy.analysis` executes every exported analysis against its goldens
(`e2e/analysis.py`), and MxlPy and mxlweb-core's `./analysis` run each one to
the same numbers on the shared C op-tree executor (`e2e/analysis_compare.py`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from conftest import build_once

from e2e import analysis, analysis_compare, xfails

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


@pytest.fixture(scope="session")
def mxlweb_dir(
    tmp_path_factory: pytest.TempPathFactory, worker_id: str, analysis_dir: Path
) -> Path:
    """Every green-sloth model's analyses run by mxlweb-core, once per session."""
    del analysis_dir  # the analysis documents MxlPy executes
    with build_once("analysis-compare", tmp_path_factory, worker_id) as build:
        if build:
            analysis_compare.export()
    return analysis_compare.OUT


@pytest.mark.parametrize("slug", xfails.params("analysis", analysis.slugs(), "mxlweb"))
def test_mxlpy_equals_mxlweb_core(slug: str, mxlweb_dir: Path) -> None:
    """Same C executor and solver on both sides: every column within 1e-7 (normwise)."""
    if bad := analysis_compare.failures(slug, mxlweb_dir):
        pytest.fail("\n".join(bad), pytrace=False)
