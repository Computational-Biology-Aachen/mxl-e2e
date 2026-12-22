"""MxlPy and mxlweb-core run every green-sloth analysis to the same numbers.

Both sides run the C op-tree executor with the same solver (RADAU5) at solver
rtol = atol = 1e-10: MxlPy through mxlpy-native (`analysis.execute` with an
explicit `Native` integrator), mxlweb-core through radau5.wasm
(`scripts/run-analysis.ts`). Each scenario's columns are compared at the grid
points each side computes (no resampling), per column (normwise)

    max |a - b| / max(max |b|, 1e-10 / 1e-7)  <=  1e-7

with MxlPy as `a` and mxlweb-core as `b`. Normwise, not pointwise: the two
sides compile the right-hand side from different code, so the solver
amplifies rounding differences to about its tolerance, and a pointwise
relative error explodes wherever a column passes through zero. Columns that
differ by less than the solver atol (1e-10) agree. An analysis that can't meet
it gets an explicit entry in `OVERRIDES` with its reason (MxlPy #296).

One model at a time, with limits:

    systemd-run --user --scope -p MemoryMax=8G -p RuntimeMaxSec=1800 \
        uv run python -m e2e.analysis_compare zhu2009

Besides green-sloth's analyses, `stage_chain_compared` runs one stage chain
(cpbl-admin#10 case 1) on a model of its own whose right-hand side reads
time, with structure edits: every stage is returned, each integrating on its
own clock from 0 with its output times shifted by the previous stages' ends,
and the earlier stage's end row kept at each boundary (the later stage's
first row dropped). Both MxlPy's `analysis.execute` and its fit-condition
path (`_conditions.simulate`) are compared with mxlweb-core, all rows.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from fnmatch import fnmatch
from functools import partial
from typing import TYPE_CHECKING

import mxlpy
import numpy as np
from mxlpy import analysis
from mxlpy.analysis import _conditions
from mxlpy.integrators import Native
from mxlpy.meta import canonical_identifier_map
from mxlpy.runners import KineticRunner

from e2e.greensloth import GREENSLOTH_MODELS
from e2e.models import get_events
from e2e.pipeline import BUILD, ROOT, generate_ts

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pandas as pd

OUT = BUILD / "analysis-compare"
TOL = 1e-10
BOUND = 1e-7

# Measured 2026-12-11 (MxlPy #296); bounds are 3x the measured error.
LONG_STIFF = (
    "long or stiff run: the solver carries the two right-hand sides' rounding "
    "differences to its global error, above 1e-7"
)
NEAR_EQUILIBRIUM = (
    "flux of a near-equilibrium reaction, k (S - P / K) with a large k: it "
    "amplifies the states' ~1e-8 difference by k; the states themselves meet BOUND"
)
ZEROED_BRANCH = (
    "scenario f4 sets a branch's rate constants to 0: its states stay at solver "
    "noise below atol, and the fluxes and states reading them follow it"
)
CBB_FAST = (
    "phosphoglycerate_kinase",
    "aldolase_*",
    "transketolase_*",
    "g6pi",
    "phosphoglucomutase",
)


@dataclass(frozen=True)
class Override:
    """A bound above BOUND for some columns of one analysis, and why."""

    bound: float
    reason: str
    # fnmatch patterns of the columns it applies to, `column` or
    # `scenario.column`; () = all columns
    columns: tuple[str, ...] = ()

    def applies(self, scenario: str, column: str) -> bool:
        """Whether `scenario`'s `column` gets this bound."""
        return not self.columns or any(
            fnmatch(column, p) or fnmatch(f"{scenario}.{column}", p)
            for p in self.columns
        )


# "<slug>/<analysis>": its overrides, the first that applies to a column wins.
# Only for analyses measured not to meet BOUND for a reason that isn't a bug.
OVERRIDES: dict[str, tuple[Override, ...]] = {
    "davis2017/fig4": (Override(5e-6, LONG_STIFF),),
    "fuente2024/fig2": (Override(4e-7, LONG_STIFF),),
    "fuente2024/fig4": (Override(5e-5, LONG_STIFF),),
    "fuente2024/fig5": (Override(5e-5, LONG_STIFF),),
    "lam2026/fig5": (Override(4e-7, LONG_STIFF),),
    "lazar1997/fig5": (Override(3e-3, ZEROED_BRANCH, ("f4.*",)),),
    "li2021/fig5b": (Override(3e-5, LONG_STIFF),),
    "matuszynska2016/fig4": (Override(6e-7, LONG_STIFF),),
    "matuszynska2016/fig5": (Override(3e-6, LONG_STIFF),),
    "matuszynska2019/fig2": (
        Override(3e0, NEAR_EQUILIBRIUM, CBB_FAST),
        Override(6e-6, LONG_STIFF),
    ),
    "morales2018/fig6": (Override(4e-6, LONG_STIFF),),
    "pfennig2024/fig4e": (Override(6e-7, LONG_STIFF),),
    "poolman2000/fig3": (Override(4e-4, NEAR_EQUILIBRIUM, CBB_FAST),),
    "poolman2000/timecourse": (Override(3e-4, NEAR_EQUILIBRIUM, CBB_FAST),),
    "saadat2021/fig2": (Override(4e-1, NEAR_EQUILIBRIUM, CBB_FAST),),
    "saadat2021/fig3": (Override(2e-5, NEAR_EQUILIBRIUM, CBB_FAST),),
    "saadat2021/fig4": (Override(2e-5, NEAR_EQUILIBRIUM, CBB_FAST),),
    "saadat2021/fig5": (Override(9e-1, NEAR_EQUILIBRIUM, CBB_FAST),),
    "saadat2021/fig6": (Override(2e-5, NEAR_EQUILIBRIUM, CBB_FAST),),
    "zaks2012/fig6": (Override(8e-7, LONG_STIFF),),
}


def export(
    only: list[str] | None = None,
    models: Path = GREENSLOTH_MODELS,
    out: Path = OUT,
) -> Path:
    """mxlweb-core's run of every model's analyses, `<slug>/<analysis>.mxlweb.json` in `out`."""
    subprocess.run(  # noqa: S603
        [  # noqa: S607
            "npm",
            "run",
            "--silent",
            "run-analysis",
            "--",
            str(models),
            str(out),
            *(only or []),
        ],
        cwd=ROOT,
        check=True,
    )
    return out


def error(a: np.ndarray, b: np.ndarray) -> float:
    """max |a - b| / max(max |b|, TOL / BOUND); NaN in the same places counts as equal."""
    if a.shape != b.shape:
        return np.inf
    nan_a, nan_b = np.isnan(a), np.isnan(b)
    if (nan_a != nan_b).any():
        return np.inf
    ok = ~nan_a
    if not ok.any():
        return 0.0
    a, b = a[ok], b[ok]
    with np.errstate(invalid="ignore"):
        diff = np.where(a == b, 0.0, np.abs(a - b))  # equal infinities
    return float(diff.max() / max(np.abs(b).max(), TOL / BOUND))


def compared(slug: str, out: Path = OUT) -> dict[str, tuple[float, list[str]]]:
    """Per analysis: the max error over its columns and the columns above the bound."""
    model_dir = GREENSLOTH_MODELS / slug
    model = mxlpy.load(model_dir / "model.mxl.json")
    integrator = partial(Native, method="Radau", rtol=TOL, atol=TOL)
    doc = json.loads((BUILD / "analysis" / f"{slug}.analysis.json").read_text())
    report: dict[str, tuple[float, list[str]]] = {}
    for a in analysis.from_file(doc):
        path = out / slug / f"{a.id}.mxlweb.json"
        other = json.loads(path.read_text()) if path.exists() else None
        if other is None or "error" in other:
            msg = other["error"] if other else "not run"
            report[a.id] = (np.inf, [f"mxlweb-core: {msg}"])
            continue
        try:
            res = analysis.execute(model, a, integrator=integrator)
        except Exception as e:  # noqa: BLE001
            report[a.id] = (np.inf, [f"MxlPy: {type(e).__name__}: {e}"])
            continue
        overrides = OVERRIDES.get(f"{slug}/{a.id}", ())
        worst, bad = 0.0, []
        for name, frame in res.scenarios.items():
            cols = other.get(name)
            if cols is None:
                bad.append(f"{name}: missing in mxlweb-core")
                continue
            ours = {"time": frame.index.to_numpy(dtype=float)} | {
                c: frame[c].to_numpy(dtype=float) for c in frame.columns
            }
            if not cols:
                bad.append(f"{name}: no columns in mxlweb-core")
                continue
            for c, values in ours.items():
                if c not in cols:
                    bad.append(f"{name}.{c}: missing in mxlweb-core")
                    continue
                b = np.array([np.nan if v is None else v for v in cols[c]], dtype=float)
                e = error(values, b)
                worst = max(worst, e)
                bound = next((o.bound for o in overrides if o.applies(name, c)), BOUND)
                if not e <= bound:
                    bad.append(f"{name}.{c}: {e:.2e}")
        report[a.id] = (worst, bad)
    return report


def _frame_errors(
    name: str, frame: pd.DataFrame, cols: dict[str, list[float | None]]
) -> tuple[float, list[str]]:
    """`frame` (time = its index) against mxlweb-core's columns: max error, misses."""
    worst, bad = 0.0, []
    ours = {"time": frame.index.to_numpy(dtype=float)} | {
        c: frame[c].to_numpy(dtype=float) for c in frame.columns
    }
    for c, values in ours.items():
        if c not in cols:
            bad.append(f"{name}.{c}: missing in mxlweb-core")
            continue
        b = np.array([np.nan if v is None else v for v in cols[c]], dtype=float)
        e = error(values, b)
        worst = max(worst, e)
        if not e <= BOUND:
            bad.append(f"{name}.{c}: {e:.2e}")
    return worst, bad


# cpbl-admin#10 case 1: a stage chain on a model reading time, with edits
STAGES_SLUG = "stage-chain"
STAGES_MODELS = BUILD / "analysis-compare-models"


def _forcing(a: float, t: float) -> float:
    return a * t


def _flux(k: float, x: float, r: float, y: float) -> float:
    return k * x - r * y


def stage_model() -> mxlpy.Model:
    """An isomer pair y <-> x with an input a * time on x (its stages' clocks matter)."""
    m = mxlpy.Model()
    m.add_parameters({"r": 0.25, "k": 0.5, "a": 0.4})
    m.add_variables({"y": 0.0, "x": 4.0})
    m.add_reaction(
        "v", _flux, args=["k", "x", "r", "y"], stoichiometry={"x": -1, "y": 1}
    )
    m.add_reaction("u", _forcing, args=["a", "time"], stoichiometry={"x": 1})
    return m


def _grid(t_end: float, n: int) -> list[float]:
    return [float(t) for t in np.linspace(0.0, t_end, n)]


# The middle stage clamps y (a variable becomes a parameter), the last adds
# y back and a parameter m
STAGE_ENDS = (2.0, 1.0, 3.0)
STAGES: dict[str, object] = {
    "id": "stages",
    "title": "A stage chain with edits on a model reading time",
    "scenarios": {
        "chain": {
            "parameters": {"k": 0.6},
            "stages": [
                {"simulate": {"kind": "timeCourse", "tEval": _grid(2.0, 11)}},
                {
                    "edits": [{"clampVariable": "y", "to": 0.5}],
                    "simulate": {"kind": "timeCourse", "tEval": _grid(1.0, 6)},
                },
                {
                    "edits": [{"addParameter": "m", "value": 3.0}],
                    "simulate": {"kind": "timeCourse", "tEval": _grid(3.0, 16)},
                },
            ],
        }
    },
    "plots": [],
}


def _stage_times() -> list[float]:
    """The chain's output times: each stage's shifted, later stages' first dropped."""
    times: list[float] = []
    offset = 0.0
    for i, stage in enumerate(STAGES["scenarios"]["chain"]["stages"]):  # type: ignore[index]
        grid = [t + offset for t in stage["simulate"]["tEval"]]
        times += grid if i == 0 else grid[1:]
        offset = grid[-1]
    return times


def _same_times(got: object, want: list[float]) -> bool:
    t = np.asarray(got, dtype=float)
    return t.shape == (len(want),) and bool(np.allclose(t, want, rtol=0, atol=1e-12))


def _run_own(
    slug: str, factory: Callable[[], mxlpy.Model], doc: dict[str, object], out: Path
) -> dict[str, dict[str, list[float | None]]] | str:
    """mxlweb-core's columns of `doc` on a model of our own, or what failed."""
    model_dir = STAGES_MODELS / slug
    generate_ts(factory, model_dir)
    if (err := model_dir / "generate-error.txt").exists():
        return f"model.ts: {err.read_text()}"
    (model_dir / "validation.ts").write_text(
        'import type { Validation } from "@computational-biology-aachen/mxlweb-core/analysis";\n\n'
        f"export const validations: Validation[] = [{json.dumps(doc, indent=1)}];\n"
    )
    export([slug], models=STAGES_MODELS, out=out)
    other = json.loads((out / slug / f"{doc['id']}.mxlweb.json").read_text())
    return f"mxlweb-core: {other['error']}" if "error" in other else other


def stage_chain_compared(out: Path = OUT) -> tuple[float, list[str]]:
    """`STAGES` on both sides: the max error over its columns and what misses.

    MxlPy runs it twice (`analysis.execute`, `_conditions.simulate`); both must
    have every stage's rows at the shifted output times and meet `BOUND`
    against mxlweb-core in every column, the boundary rows included.
    """
    other = _run_own(STAGES_SLUG, stage_model, STAGES, out)
    if isinstance(other, str):
        return np.inf, [other]
    cols = other["chain"]

    doc = {k: v for k, v in STAGES.items() if k != "plots"}
    [a] = analysis.from_file({"kind": "analysis", "analyses": [doc]})
    integrator = partial(Native, method="Radau", rtol=TOL, atol=TOL)
    executed = analysis.execute(stage_model(), a, integrator=integrator).scenarios
    condition = _conditions.simulate(
        stage_model(), a.scenarios["chain"], None, KineticRunner(integrator=integrator)
    ).unwrap_or_err()
    want = _stage_times()
    worst, bad = 0.0, []
    for side, frame in (
        ("execute", executed["chain"]),
        ("simulate", condition.get_combined()),
    ):
        if frame is None:
            bad.append(f"{side}: failed")
            continue
        if not _same_times(frame.index, want):
            bad.append(f"{side}: output times {frame.index.tolist()} != {want}")
        w, b = _frame_errors(f"{side}.chain", frame, cols)
        worst, bad = max(worst, w), bad + b
    if not _same_times(cols.get("time", []), want):
        bad.append(f"mxlweb-core: output times {cols.get('time')} != {want}")
    return worst, bad


EVENTS_SLUG = "events"
EVENTS: dict[str, object] = {
    "id": "events",
    "title": "A model with events",
    "scenarios": {
        "run": {"simulate": {"kind": "timeCourse", "tEval": _grid(12.0, 49)}},
        "fast": {
            "parameters": {"k": 0.9, "x_low": 0.8},
            "simulate": {"kind": "timeCourse", "tEval": _grid(12.0, 49)},
        },
    },
    "plots": [],
}


def events_compared(out: Path = OUT) -> tuple[float, list[str]]:
    """`EVENTS` on both sides: the max error over its columns and what misses."""
    other = _run_own(EVENTS_SLUG, get_events, EVENTS, out)
    if isinstance(other, str):
        return np.inf, [other]
    doc = {k: v for k, v in EVENTS.items() if k != "plots"}
    [a] = analysis.from_file({"kind": "analysis", "analyses": [doc]})
    integrator = partial(Native, method="Radau", rtol=TOL, atol=TOL)
    names = canonical_identifier_map(get_events().ids)
    worst, bad = 0.0, []
    for name, frame in analysis.execute(
        get_events(), a, integrator=integrator
    ).scenarios.items():
        w, b = _frame_errors(name, frame.rename(columns=names), other[name])
        worst, bad = max(worst, w), bad + b
    return worst, bad


def failures(slug: str, out: Path = OUT) -> list[str]:
    """Analyses of `slug` above their bound, with the columns that are."""
    return [
        f"{a}: max {worst:.2e} ({', '.join(bad[:5])}{', ...' if len(bad) > 5 else ''})"
        for a, (worst, bad) in compared(slug, out).items()
        if bad
    ]


if __name__ == "__main__":
    from e2e import analysis as golden

    chosen = sys.argv[1:] or golden.slugs()
    golden.export(chosen)
    export(chosen)
    failed = False
    for slug in chosen:
        for a, (worst, bad) in compared(slug).items():
            failed |= bool(bad)
            print(f"{slug}/{a}: max rel. error {worst:.2e}{' FAIL' if bad else ''}")  # noqa: T201
            for line in bad[:10]:
                print(f"    {line}")  # noqa: T201
    sys.exit(1 if failed else 0)
