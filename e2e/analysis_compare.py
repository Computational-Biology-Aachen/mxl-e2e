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
from mxlpy.integrators import Native

from e2e.greensloth import GREENSLOTH_MODELS
from e2e.pipeline import BUILD, ROOT

if TYPE_CHECKING:
    from pathlib import Path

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


def export(only: list[str] | None = None) -> Path:
    """mxlweb-core's run of every model's analyses, `<slug>/<analysis>.mxlweb.json` in `OUT`."""
    subprocess.run(  # noqa: S603
        [  # noqa: S607
            "npm",
            "run",
            "--silent",
            "run-analysis",
            "--",
            str(GREENSLOTH_MODELS),
            str(OUT),
            *(only or []),
        ],
        cwd=ROOT,
        check=True,
    )
    return OUT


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
