"""MxlPy and mxlweb-core differentiate scenarios on the C op tree alike.

Both sides lower the same scenarios onto mxl-solvers' op tree and run it in C
with RADAU5 at solver rtol = atol = 1e-10: MxlPy through mxlpy-native (a
`Native` integrator), mxlweb-core through radau5.wasm
(`scripts/run-sensitivities.ts`, its internal drivers in
`src/analysis/sensitivities.ts`). With MxlPy as `a` and mxlweb-core as `b`,
each case meets

    max_i |a_i - b_i| / max(max_i |b_i|, 1e-12)  <=  1e-6

over its numbers. Cases (cpbl-admin#10):

- `adjoint`: a tree-adjoint gradient. A stage chain with structure edits (the
  middle stage clamps y, the last adds a parameter m), a second root and its
  `from` child setting a θ parameter, taped in one call (`adjointTree`),
  cotangents per scenario by (time x column) onto its rows
  (`rowCotangents`), one backward, pulled back through the roots'
  host-side starts onto names (`adjointGradient`), a third root setting
  `wrt` parameters itself (k to a number, d to `2 * param.r`); MxlPy's
  reference is `scenario_pullback` (its `discrete_adjoint` in C). The
  numbers: the gradient over `wrt`.
- `duration`: forward sensitivities of a protocol whose first step lasts
  `2 * param.k` (a moving step boundary read by a `wrt` parameter, `opTau`),
  continued by a `from` child. mxlweb-core's `forwardChain` (one call per node
  of the chain) against MxlPy's `_conditions.sensitivities`; the numbers:
  each node's end state x and dx/dθ (θ: k, u and the initial value of x).
  MxlPy's rows are derivatives at fixed output times, mxlweb-core's
  checkpoint the total derivative of the (moving) end state, so MxlPy's last
  row gets dx/dt · d t_end / dθ added.

    uv run python -m e2e.sensitivity_compare
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any

import mxlpy
import numpy as np
import pandas as pd
from mxlpy import analysis
from mxlpy.adjoint_sensitivities import scenario_pullback
from mxlpy.analysis import _conditions
from mxlpy.analysis._switch_times import bind_durations
from mxlpy.integrators import Native
from mxlpy.runners import KineticRunner

from e2e.pipeline import BUILD, ROOT, generate_ts

if TYPE_CHECKING:
    from collections.abc import Callable

OUT = BUILD / "sensitivity-compare"
MODELS = BUILD / "sensitivity-compare-models"
TOL = 1e-10
BOUND = 1e-6
TIMEOUT = 120


def _flux(k: float, x: float, r: float, y: float) -> float:
    return k * x - r * y


def _outflow(d: float, y: float) -> float:
    return d * y


def _inflow(u: float) -> float:
    return u


def isomer_model() -> mxlpy.Model:
    """An isomer pair x <-> y with a degradation of y."""
    m = mxlpy.Model()
    m.add_parameters({"k": 0.5, "r": 0.25, "d": 0.1})
    m.add_variables({"x": 4.0, "y": 0.0})
    m.add_reaction(
        "v", _flux, args=["k", "x", "r", "y"], stoichiometry={"x": -1, "y": 1}
    )
    m.add_reaction("w", _outflow, args=["d", "y"], stoichiometry={"y": -1})
    return m


def pulse_model() -> mxlpy.Model:
    """x fed by an input u and decaying at rate k."""
    m = mxlpy.Model()
    m.add_parameters({"k": 0.5, "u": 0.0})
    m.add_variables({"x": 4.0})
    m.add_reaction("v", _outflow, args=["k", "x"], stoichiometry={"x": -1})
    m.add_reaction("feed", _inflow, args=["u"], stoichiometry={"x": 1})
    return m


def _twice(name: str) -> dict[str, Any]:
    """mxl-schemas' expression tree (MxlPy) of `2 * name`; `_mxlweb` sends it
    in mxlweb-core's string syntax."""
    return {
        "type": "Mul",
        "children": [{"type": "Num", "value": 2.0}, {"type": "Name", "value": name}],
    }


DURATION = _twice("param.k")
TWICE_R = _twice("param.r")


def _text(node: dict[str, Any]) -> str:
    """`node` in mxlweb-core's string syntax (Num, Name, Mul are enough here)."""
    if node["type"] == "Mul":
        return " * ".join(f"({_text(c)})" for c in node["children"])
    return str(node["value"])


def _as_text(value: Any) -> Any:
    """`value` with every expression tree (a `type` key) in the string syntax."""
    if isinstance(value, dict):
        if "type" in value and "children" in value:
            return _text(value)
        return {k: _as_text(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_as_text(v) for v in value]
    return value


def _grid(t_end: float, n: int) -> list[float]:
    return [float(t) for t in np.linspace(0.0, t_end, n)]


@dataclass(frozen=True)
class Case:
    """One differentiated run: a model, its scenarios and the θ names."""

    model: Callable[[], mxlpy.Model]
    scenarios: dict[str, Any]
    wrt: list[str]
    mode: str
    # forward: the scenario whose `from` chain runs
    run: str | None = None
    columns: list[str] = field(default_factory=lambda: ["x", "y"])


CASES = {
    "adjoint": Case(
        model=isomer_model,
        scenarios={
            "chain": {
                "stages": [
                    {"simulate": {"kind": "timeCourse", "tEval": _grid(2.0, 5)}},
                    {
                        "edits": [{"clampVariable": "y", "to": 0.5}],
                        "simulate": {"kind": "timeCourse", "tEval": _grid(1.0, 3)},
                    },
                    {
                        "edits": [{"addParameter": "m", "value": 3.0}],
                        "simulate": {"kind": "timeCourse", "tEval": _grid(3.0, 7)},
                    },
                ],
            },
            "plain": {
                "initial": {"y": 1.0},
                "simulate": {"kind": "timeCourse", "tEval": _grid(4.0, 9)},
            },
            "child": {
                "from": "plain",
                "parameters": {"k": 0.9},
                "simulate": {"kind": "timeCourse", "tEval": _grid(2.0, 5)},
            },
            "set": {
                "parameters": {"k": 0.6, "d": TWICE_R},
                "simulate": {"kind": "timeCourse", "tEval": _grid(3.0, 7)},
            },
        },
        wrt=["k", "r", "d"],
        mode="adjoint",
    ),
    "duration": Case(
        model=pulse_model,
        scenarios={
            "pulse": {
                "simulate": {
                    "kind": "protocol",
                    "steps": [
                        {"duration": DURATION, "set": {"u": 1.0}},
                        {"duration": 1.0, "set": {"u": 0.0}},
                    ],
                },
            },
            "after": {
                "from": "pulse",
                "parameters": {"u": 0.5},
                "simulate": {"kind": "timeCourse", "tEval": _grid(2.0, 5)},
            },
        },
        wrt=["k", "u", "x"],
        mode="forward",
        run="after",
        columns=["x"],
    ),
}


def _scenarios(case: Case) -> dict[str, analysis.Scenario]:
    [a] = analysis.from_file(
        {"kind": "analysis", "analyses": [{"id": "s", "scenarios": case.scenarios}]}
    )
    return a.scenarios


def _integrator() -> Any:
    return partial(Native, method="Radau", rtol=TOL, atol=TOL)


def _cotangents(simulated: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Fixed weights 1 + sin(…) on every row and column; NaN where MxlPy has none."""
    out = {}
    for k, (name, frame) in enumerate(sorted(simulated.items())):
        n = frame.size
        w = 1 + np.sin(np.arange(n).reshape(frame.shape) + 2.0 * k)
        out[name] = pd.DataFrame(w, index=frame.index, columns=frame.columns).where(
            frame.notna()
        )
    return out


def _mxlweb(name: str, case: Case, spec: dict[str, Any]) -> dict[str, Any]:
    model_dir = MODELS / name
    generate_ts(case.model, model_dir)
    if (err := model_dir / "generate-error.txt").exists():
        return {"error": f"model.ts: {err.read_text()}"}
    OUT.mkdir(parents=True, exist_ok=True)
    spec_path, out_path = OUT / f"{name}.case.json", OUT / f"{name}.mxlweb.json"
    spec_path.write_text(
        json.dumps(
            {
                "slug": name,
                "mode": case.mode,
                "scenarios": _as_text(case.scenarios),
                "wrt": case.wrt,
                "solver": {"method": "radau5", "rtol": TOL, "atol": TOL},
            }
            | spec
        )
    )
    subprocess.run(  # noqa: S603
        [  # noqa: S607
            "npm",
            "run",
            "--silent",
            "run-sensitivities",
            "--",
            str(MODELS),
            str(spec_path),
            str(out_path),
        ],
        cwd=ROOT,
        check=True,
        timeout=TIMEOUT,
    )
    return json.loads(out_path.read_text())


def error(a: np.ndarray, b: np.ndarray) -> float:
    """max |a - b| / max(max |b|, 1e-12)."""
    if a.shape != b.shape:
        return np.inf
    return float(np.abs(a - b).max() / max(np.abs(b).max(), 1e-12))


def _adjoint(name: str, case: Case) -> tuple[np.ndarray, np.ndarray]:
    pullback = scenario_pullback(
        case.model(),
        _scenarios(case),
        dict.fromkeys(case.scenarios),
        case.wrt,
        columns=case.columns,
        integrator=_integrator(),
        method="discrete_adjoint",
    ).unwrap_or_err()
    if pullback.method != "discrete_adjoint" or pullback._native is None:  # noqa: SLF001
        msg = f"{name}: MxlPy's adjoint didn't run in C"
        raise RuntimeError(msg)
    cot = _cotangents(pullback.simulated)  # type: ignore[arg-type]
    grad = pullback(cot).unwrap_or_err().gradient
    ts = _mxlweb(
        name,
        case,
        {
            "cotangents": {
                s: {
                    "time": f.index.to_list(),
                    "values": {
                        c: [None if np.isnan(v) else v for v in f[c]] for c in f.columns
                    },
                }
                for s, f in cot.items()
            }
        },
    )
    if "error" in ts:
        msg = f"{name}: mxlweb-core: {ts['error']}"
        raise RuntimeError(msg)
    return grad.reindex(case.wrt).to_numpy(dtype=float), np.asarray(ts["gradient"])


def _end_time_rows(
    case: Case, scenario: analysis.Scenario, h: float = 1e-6
) -> np.ndarray:
    """d (the output time `scenario`'s run ends at) / dθ, by central differences.

    The end is a sum of step durations, each linear or smooth in θ, so the
    differences are exact to rounding for this case's `2 * param.k`.
    """
    model = case.model()
    values = model.get_parameter_values()
    rows = []
    for k in case.wrt:
        if k not in values:  # an initial value: durations read parameters
            rows.append(0.0)
            continue
        dk = h * max(abs(values[k]), 1.0)
        ends = []
        for step in (dk, -dk):
            m = case.model()
            m.update_parameters({k: values[k] + step})
            ends.append(_conditions._end_offset(bind_durations({"": scenario}, m)[""]))  # noqa: SLF001
        rows.append((ends[0] - ends[1]) / (2 * dk))
    return np.asarray(rows)


def _forward(name: str, case: Case) -> tuple[np.ndarray, np.ndarray]:
    """Each node's end x and dx/dθ: (MxlPy, mxlweb-core).

    MxlPy's rows are derivatives at fixed output times, mxlweb-core's
    checkpoint is the end state's total derivative, so its end moving with θ
    (`opTau`) counts: MxlPy's last row gets + dx/dt · d t_end / dθ.
    """
    scenarios = _scenarios(case)
    runner = KineticRunner(integrator=_integrator())
    ts = _mxlweb(name, case, {"run": case.run})
    if "error" in ts:
        msg = f"{name}: mxlweb-core: {ts['error']}"
        raise RuntimeError(msg)
    ours, theirs = [], []
    for call in ts["calls"]:
        scenario = scenarios[call["node"]]
        res = _conditions.sensitivities(
            case.model(), scenario, None, case.wrt, runner
        ).unwrap_or_err()
        if res.method != "forward":
            msg = f"{name}: MxlPy's sensitivities of {call['node']} aren't forward"
            raise RuntimeError(msg)
        rhs = (
            _conditions.simulate(case.model(), scenario, None, runner)
            .unwrap_or_err()
            .get_right_hand_side()
        )
        names = call["varNames"]
        f_end = rhs[names].iloc[-1].to_numpy(dtype=float)
        moved = _end_time_rows(case, scenario)
        ours += [
            res.simulated[names].iloc[-1].to_numpy(dtype=float),
            *(
                res.derivatives[k][names].iloc[-1].to_numpy(dtype=float) + f_end * d
                for k, d in zip(case.wrt, moved, strict=True)
            ),
        ]
        theirs += [np.asarray(call["x"]), *(np.asarray(s) for s in call["s"])]
    return np.concatenate(ours), np.concatenate(theirs)


def compared(name: str) -> tuple[float, np.ndarray, np.ndarray]:
    """Case `name`'s relative error and both sides' numbers (MxlPy, mxlweb-core)."""
    case = CASES[name]
    a, b = (_adjoint if case.mode == "adjoint" else _forward)(name, case)
    return error(a, b), a, b


if __name__ == "__main__":
    failed = False
    for name in sys.argv[1:] or list(CASES):
        e, a, b = compared(name)
        failed |= not e <= BOUND
        print(f"{name}: max relative error {e:.2e}\n  MxlPy {a}\n  mxlweb {b}")  # noqa: T201
    sys.exit(1 if failed else 0)
