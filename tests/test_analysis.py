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


def test_stage_chain_with_edits(
    mxlweb_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """zhu2009 fig2 clamps RuBP in its middle stage: one C call per side, same numbers.

    The edit is a structure switch inside the op tree (OT_SWITCH) on both
    sides; MxlPy must not fall back to its Python executor for it.
    """
    from mxlpy.analysis import _ops  # noqa: PLC0415

    def python(*_: object, **__: object) -> None:
        msg = "the stage chain ran in MxlPy's Python executor"
        raise AssertionError(msg)

    monkeypatch.setattr(_ops.Executor, "_integrate", python)
    worst, bad = analysis_compare.compared("zhu2009", mxlweb_dir)["fig2"]
    assert not bad, bad
    assert worst <= analysis_compare.BOUND


def test_stage_chain_on_own_clocks(tmp_path: Path) -> None:
    """A stage chain with edits on a model reading time (cpbl-admin#10 case 1).

    MxlPy (`analysis.execute` and `_conditions.simulate`) and mxlweb-core return
    every stage's rows at the shifted output times, each stage on its own clock,
    the earlier stage's end row at each boundary: every column within BOUND.
    """
    worst, bad = analysis_compare.stage_chain_compared(tmp_path)
    assert not bad, bad
    assert worst <= analysis_compare.BOUND


def test_events(tmp_path: Path) -> None:
    """A model with events: MxlPy and mxlweb-core give the same rows, within BOUND."""
    worst, bad = analysis_compare.events_compared(tmp_path)
    assert not bad, bad
    assert worst <= analysis_compare.BOUND
