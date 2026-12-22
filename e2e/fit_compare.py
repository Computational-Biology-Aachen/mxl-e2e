"""MxlPy and mxlweb-core fit the same scenario conditions to the same optimum.

Both sides run the C op-tree fit (mxl-solvers `jacobian_init_tree`,
Levenberg-Marquardt with forward sensitivities): MxlPy through mxlpy-native
(`fit` with `LeastSquaresMinimizer(method="lm", backend="native")` and a
`Native` RADAU5 runner), mxlweb-core through radau5.wasm (`buildTreeFit`,
`scripts/run-fit.ts`). Each case is a real green-sloth / mxl-models model with
scenarios sharing a `from` prefix and a steady pre-run; its data are MxlPy's
predictions at θ_true with a fixed multiplicative perturbation (so the optimum
has a nonzero residual). `matuszynska2016-clamped` fits an edit-only
scenario (a structure edit on the root; MxlPy rejects stage chains as fit
scenarios), whose edits MxlPy's condition path expects in the model it gets
(`apply_edits`, as its fit does). Both start from the same θ0, and

    max_r |θ_py - θ_ts| / |θ_ts|                   <=  1e-4
    |‖r‖_py - ‖r‖_ts| / ‖r‖_ts                     <=  1e-6

with ‖r‖ the 2-norm of the scaled residuals at the converged θ: mxlweb-core's
from C, MxlPy's from its Python executor at its θ (the same rows, data and
scales). The residual scales are the ones MxlPy's tree fit uses
(`TreeFit.target_scale`, a joint fit's weights; for a host condition the
scale its residual rows carry), handed to mxlweb-core, so both minimise the
same sum of squares. `ebenhoeh2014-moving` has a moving switch time (a step
duration over a fitted parameter, crossing an observation during the fit):
a host experiment both sides re-lower at every θ and run on the C executor;
`ebenhoeh2014-moving-derived` observes a derived value there. In
`ebenhoeh2014-readd` the prefix drops a fitted parameter for one stage.

    systemd-run --user --scope -p MemoryMax=8G -p RuntimeMaxSec=600 \
        uv run python -m e2e.fit_compare
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from functools import partial
from typing import Any

import mxlpy
import numpy as np
from mxlpy import analysis, fit
from mxlpy.analysis import _conditions
from mxlpy.analysis._model import apply_edits
from mxlpy.fit import _native
from mxlpy.fit._problem import setup_problem
from mxlpy.integrators import Native
from mxlpy.runners import KineticRunner

from e2e.greensloth import GREENSLOTH_MODELS
from e2e.pipeline import BUILD, ROOT

OUT = BUILD / "fit-compare"
THETA_BOUND = 1e-4
NORM_BOUND = 1e-6
RTOL = 1e-10
ATOL = 1e-12
SS_TOL = 1e-10
MAX_NFEV = 200
TIMEOUT = 120


@dataclass(frozen=True)
class Case:
    """One fit: a model, its scenarios and the conditions observed in them."""

    slug: str
    scenarios: dict[str, Any]
    # (scenario id, output times, observed columns)
    conditions: list[tuple[str, list[float], list[str]]]
    theta: list[str]
    # θ_true and θ0 as factors of the model's values
    true_factor: float = 1.3
    log: bool = True


TIMES = [1.0, 2.0, 5.0, 10.0, 20.0, 40.0, 60.0]
KCAT_FNR_FIXED = 350.0
# the first step lasts 18 kf_cyclic_electron_flow
_MOVING: dict[str, Any] = {
    "ref": {
        "pre": [{"kind": "steadyState", "tol": SS_TOL, "set": {"PPFD": 100}}],
        "parameters": {"PPFD": 300},
        "simulate": {"kind": "timeCourse", "tEval": [5, 10, 20, 30]},
    },
    "switch": {
        "pre": [{"kind": "steadyState", "tol": SS_TOL, "set": {"PPFD": 100}}],
        "simulate": {
            "kind": "protocol",
            "steps": [
                {
                    "duration": {
                        "type": "Mul",
                        "children": [
                            {"type": "Num", "value": 18},
                            {
                                "type": "Name",
                                "value": "param.kf_cyclic_electron_flow",
                            },
                        ],
                    },
                    "set": {"PPFD": 300},
                },
                {"duration": 20, "set": {"PPFD": 1000}},
            ],
        },
    },
}
CASES = {
    "matuszynska2016": Case(
        slug="matuszynska2016",
        scenarios={
            "light": {
                "parameters": {"PPFD": 500},
                "pre": [{"kind": "steadyState", "tol": SS_TOL, "set": {"PPFD": 0}}],
                "simulate": {"kind": "timeCourse", "tEval": TIMES},
            },
            "high": {
                "from": "light",
                "parameters": {"PPFD": 1500},
                "simulate": {"kind": "timeCourse", "tEval": TIMES},
            },
        },
        conditions=[
            ("light", TIMES, ["pq_red", "atp"]),
            ("high", [t + 60 for t in TIMES], ["pq_red", "atp"]),
        ],
        theta=["k_Cytb6f", "k_ATPsynth", "k_deprot"],
    ),
    # an edit-only scenario (cpbl-admin#10 case 2; MxlPy fits reject stage
    # chains): PsbS clamped (a variable becomes a parameter), continued in
    # high light
    "matuszynska2016-clamped": Case(
        slug="matuszynska2016",
        scenarios={
            "clamped": {
                "edits": [{"clampVariable": "psbs_de", "to": 0.5}],
                "parameters": {"PPFD": 500},
                "pre": [{"kind": "steadyState", "tol": SS_TOL, "set": {"PPFD": 0}}],
                "simulate": {"kind": "timeCourse", "tEval": TIMES},
            },
            "high": {
                "from": "clamped",
                "parameters": {"PPFD": 1500},
                "simulate": {"kind": "timeCourse", "tEval": TIMES},
            },
        },
        conditions=[
            ("clamped", TIMES, ["pq_red", "atp"]),
            ("high", [t + 60 for t in TIMES], ["pq_red", "atp"]),
        ],
        theta=["k_Cytb6f", "k_ATPsynth", "k_leak"],
    ),
    # a light protocol (SETs inside the run), continued in dim light;
    # kf_atp_synthase is left out: the residual norm is the same to 8 digits
    # for any value of it from 15 to 1e5
    "ebenhoeh2014": Case(
        slug="ebenhoeh2014",
        scenarios={
            "low": {
                "pre": [{"kind": "steadyState", "tol": SS_TOL, "set": {"PPFD": 100}}],
                "simulate": {
                    "kind": "protocol",
                    "steps": [
                        {"duration": 20, "set": {"PPFD": 300}},
                        {"duration": 20, "set": {"PPFD": 1000}},
                    ],
                },
            },
            "dim": {
                "from": "low",
                "parameters": {"PPFD": 50},
                "simulate": {"kind": "timeCourse", "tEval": [5, 10, 20, 30]},
            },
        },
        conditions=[
            ("low", [5.0, 10.0, 20.0, 25.0, 30.0, 40.0], ["ATP", "NADPH"]),
            ("dim", [45.0, 50.0, 60.0, 70.0], ["ATP", "Plastoquinone_oxidised"]),
        ],
        theta=["kcat_fnr", "kf_cyclic_electron_flow"],
        true_factor=1.2,
    ),
    # a moving switch time: the first step lasts 18 kf_cyclic_electron_flow
    # (18 at θ0, 21.6 at θ_true), so the boundary crosses the observation at
    # 20 during the fit; MxlPy and mxlweb-core re-lower it at every θ (a
    # host experiment run on the C executor), next to a tree condition;
    # kf_atp_synthase is left out as above
    "ebenhoeh2014-moving": Case(
        slug="ebenhoeh2014",
        scenarios=_MOVING,
        conditions=[
            ("ref", [5.0, 10.0, 20.0, 30.0], ["ATP", "NADPH"]),
            ("switch", [5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0], ["ATP", "NADPH"]),
        ],
        theta=["kcat_fnr", "kf_cyclic_electron_flow"],
        true_factor=1.2,
    ),
    # the moving condition observes a derived value: its derivative on the
    # re-lowered run comes from compiled partials on both sides (NADPH or NADP
    # instead of ATP don't determine θ under the perturbation)
    "ebenhoeh2014-moving-derived": Case(
        slug="ebenhoeh2014",
        scenarios=_MOVING,
        conditions=[
            ("ref", [5.0, 10.0, 20.0, 30.0], ["ATP", "NADPH"]),
            (
                "switch",
                [5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 35.0],
                ["ATP", "Plastoquinone_reduced"],
            ),
        ],
        theta=["kcat_fnr", "kf_cyclic_electron_flow"],
        true_factor=1.2,
    ),
    # a fitted parameter an edit of the prefix drops (a constant 30 % below
    # its value) and the next stage has again: C writes θ into the switch
    # back, so it is a tree condition on both sides
    "ebenhoeh2014-readd": Case(
        slug="ebenhoeh2014",
        scenarios={
            "staged": {
                "pre": [{"kind": "steadyState", "tol": SS_TOL, "set": {"PPFD": 100}}],
                "parameters": {"PPFD": 300},
                "stages": [
                    {"simulate": {"kind": "timeCourse", "tEval": [0, 10]}},
                    {
                        "edits": [
                            {
                                "parameterToAssignment": "kcat_fnr",
                                "to": {"type": "Num", "value": KCAT_FNR_FIXED},
                            }
                        ],
                        "simulate": {"kind": "timeCourse", "tEval": [0, 10]},
                    },
                    {"simulate": {"kind": "timeCourse", "tEval": [0, 2]}},
                ],
            },
            "after": {
                "from": "staged",
                "parameters": {"PPFD": 1000},
                "simulate": {"kind": "timeCourse", "tEval": [1, 2, 5, 10, 20]},
            },
        },
        conditions=[
            ("after", [23.0, 24.0, 27.0, 32.0, 42.0], ["ATP", "NADPH"]),
        ],
        theta=["kcat_fnr", "kf_cyclic_electron_flow"],
        true_factor=1.2,
    ),
}


def _scenarios(case: Case) -> dict[str, analysis.Scenario]:
    [a] = analysis.from_file(
        {"kind": "analysis", "analyses": [{"id": "fit", "scenarios": case.scenarios}]}
    )
    return a.scenarios


def _runner() -> KineticRunner:
    return KineticRunner(integrator=partial(Native, rtol=RTOL, atol=ATOL))


def _model(case: Case) -> Any:
    return mxlpy.load(GREENSLOTH_MODELS / case.slug / "model.mxl.json")


def _observed(case: Case, model: Any, scenarios: dict[str, Any]) -> list[Any]:
    """Each condition's columns of `model` at its output times."""
    out = []
    for sid, times, columns in case.conditions:
        # the condition path runs on the fit's model, the root's edits applied
        root = scenarios[sid].chain()[0]
        edited = apply_edits(model, root.edits, root.data)
        res = _conditions.simulate(edited, scenarios[sid], np.asarray(times), _runner())
        # the run's frame starts at its first output time; the data rows only
        out.append(res.unwrap_or_err().get_combined().loc[times, columns])
    return out


def _perturbed(frame: Any, k: int) -> Any:
    """`frame` times 1 + 2 % sin(…): fixed, so the optimum isn't an exact fit."""
    n = frame.size
    wobble = 1 + 0.02 * np.sin(np.arange(n).reshape(frame.shape) + 3.0 * k)
    return frame * wobble


def _fit_mxlpy(
    case: Case, data: list[Any], theta0: dict[str, float]
) -> tuple[dict[str, float], list[float]]:
    """MxlPy's tree fit: θ and its targets' residual scales, in condition order."""
    scenarios = _scenarios(case)
    conditions = {
        f"c{k}": fit.Condition(frame, scenario=scenarios[sid])
        for k, ((sid, _, _), frame) in enumerate(
            zip(case.conditions, data, strict=True)
        )
    }
    seen: list[Any] = []
    original = _native._run_tree  # noqa: SLF001

    parts: list[Any] = []

    def spy(tree: Any, *args: Any, **kwargs: Any) -> Any:
        seen.append(tree)
        parts.append(args[1])
        return original(tree, *args, **kwargs)

    _native._run_tree = spy  # noqa: SLF001
    try:
        problem = setup_problem(
            _model(case),
            conditions,
            theta0,
            loss_fn=fit.mean_squared,
            minimizer=fit.LeastSquaresMinimizer(
                method="lm", backend="native", max_nfev=MAX_NFEV
            ),
            y0=None,
            protocol=None,
            runner=_runner(),
            bounds=None,
            prior=None,
            penalty=None,
            transform=dict.fromkeys(case.theta, "log") if case.log else None,
            postprocess_fn=None,
            standard_scale=False,
        )
        res = problem.fit(problem.model, {}, theta0)
    finally:
        _native._run_tree = original  # noqa: SLF001
    if res is None:
        msg = f"{case.slug}: MxlPy's fit failed"
        raise RuntimeError(msg)
    # moving conditions are native hosts (re-lowered at every θ, run in C);
    # any other host would run in Python
    if len(seen) != 1 or any(not h.native for h in seen[0].hosts):
        msg = f"{case.slug}: MxlPy didn't fit in the compiled tree and native hosts"
        raise RuntimeError(msg)
    tree = seen[0]
    theta = {k: float(res[1][k]) for k in case.theta}
    scale = dict(zip(tree.targets, tree.target_scale, strict=True))
    for h in tree.hosts:
        scale |= _host_scales(case, h.index, parts[0][h.index], theta, data[h.index])
    scales = [
        float(scale[k, c])
        for k, (_, _, columns) in enumerate(case.conditions)
        for c in columns
    ]
    return theta, scales


def _host_scales(
    case: Case, k: int, part: Any, theta: dict[str, float], data: Any
) -> dict[tuple[int, str], float]:
    """A host condition's residual scales: (model - data) / its rows at θ.

    The rows are its residuals in the fit (`sqrt(factor) * residuals`, the
    loss's own scaling, e.g. sqrt(n) for mean_squared), time-major.
    """
    residual, _, factor = part
    rows = np.sqrt(factor) * np.asarray(residual.residuals(theta), dtype=float)
    model = _model(case)
    model.update_parameters(theta)
    [pred] = _observed(
        Case(case.slug, case.scenarios, [case.conditions[k]], case.theta),
        model,
        _scenarios(case),
    )
    out = {}
    n_cols = len(data.columns)
    for j, c in enumerate(data.columns):
        diff = pred[c].to_numpy() - data[c].to_numpy()
        r = rows[j::n_cols]
        out[k, c] = float(np.linalg.norm(diff) / np.linalg.norm(r))
    return out


def _residual_norm(
    case: Case, theta: dict[str, float], data: list[Any], scales: list[float]
) -> float:
    model = _model(case)
    model.update_parameters(theta)
    pred = _observed(case, model, _scenarios(case))
    sq = 0.0
    t = 0
    for p, d in zip(pred, data, strict=True):
        for col in d.columns:
            r = (p[col].to_numpy() - d[col].to_numpy()) / scales[t]
            sq += float(np.sum(r**2))
            t += 1
    return float(np.sqrt(sq))


_OPS = {"Add": " + ", "Sub": " - ", "Mul": " * ", "Div": " / "}


def _text(node: Any) -> Any:
    """An mxl-schemas expression (JSON AST) as mxlweb-core's string; numbers stay."""
    if not isinstance(node, dict):
        return node
    match node["type"]:
        case "Num":
            return repr(node["value"])
        case "Name":
            return node["value"]
        case op if op in _OPS:
            return "(" + _OPS[op].join(str(_text(c)) for c in node["children"]) + ")"
    msg = f"no text for {node['type']}"
    raise ValueError(msg)


def _ts_scenarios(scenarios: dict[str, Any]) -> dict[str, Any]:
    """`scenarios` with mxlweb-core's string step durations and edit expressions."""
    out = {}
    for k, s in scenarios.items():
        sim = s.get("simulate")
        if sim is not None and sim["kind"] == "protocol":
            steps = [st | {"duration": _text(st["duration"])} for st in sim["steps"]]
            s = s | {"simulate": sim | {"steps": steps}}  # noqa: PLW2901
        if "stages" in s:
            stages = [
                st
                | {
                    "edits": [
                        e | ({"to": _text(e["to"])} if "to" in e else {})
                        for e in st.get("edits", [])
                    ]
                }
                for st in s["stages"]
            ]
            s = s | {"stages": stages}  # noqa: PLW2901
        out[k] = s
    return out


def _fit_mxlweb(
    name: str,
    case: Case,
    data: list[Any],
    theta0: dict[str, float],
    scales: list[float],
) -> dict[str, Any]:
    OUT.mkdir(parents=True, exist_ok=True)
    spec_path = OUT / f"{name}.case.json"
    out_path = OUT / f"{name}.mxlweb.json"
    t = iter(scales)
    spec = {
        "slug": case.slug,
        "scenarios": _ts_scenarios(case.scenarios),
        "conditions": [
            {
                "name": f"c{k}",
                "scenario": sid,
                "time": times,
                "values": {c: frame[c].tolist() for c in frame.columns},
                "scale": {c: next(t) for c in frame.columns},
            }
            for k, ((sid, times, _), frame) in enumerate(
                zip(case.conditions, data, strict=True)
            )
        ],
        "theta": case.theta,
        "theta0": [theta0[k] for k in case.theta],
        "log": [case.log] * len(case.theta),
        "solver": {"method": "radau5", "rtol": RTOL, "atol": ATOL},
        "ssTol": SS_TOL,
        "maxIterations": MAX_NFEV,
    }
    spec_path.write_text(json.dumps(spec))
    subprocess.run(  # noqa: S603
        [  # noqa: S607
            "npm",
            "run",
            "--silent",
            "run-fit",
            "--",
            str(GREENSLOTH_MODELS),
            str(spec_path),
            str(out_path),
        ],
        cwd=ROOT,
        check=True,
        timeout=TIMEOUT,
    )
    return json.loads(out_path.read_text())


def compared(name: str) -> dict[str, Any]:
    """Both sides' fits of case `name` and their relative differences."""
    case = CASES[name]
    model = _model(case)
    values = {k: float(model.get_parameter_values()[k]) for k in case.theta}
    truth = {k: v * case.true_factor for k, v in values.items()}
    at_truth = _model(case)
    at_truth.update_parameters(truth)
    data = [
        _perturbed(f, k)
        for k, f in enumerate(_observed(case, at_truth, _scenarios(case)))
    ]
    theta_py, scales = _fit_mxlpy(case, data, values)
    ts = _fit_mxlweb(name, case, data, values, scales)
    if "error" in ts:
        msg = f"{name}: mxlweb-core: {ts['error']}"
        raise RuntimeError(msg)
    theta_ts = dict(zip(case.theta, ts["theta"], strict=True))
    norm_py = _residual_norm(case, theta_py, data, scales)
    return {
        "theta_py": theta_py,
        "theta_ts": theta_ts,
        "theta_error": max(
            abs(theta_py[k] - theta_ts[k]) / abs(theta_ts[k]) for k in case.theta
        ),
        "norm_py": norm_py,
        "norm_ts": ts["residualNorm"],
        "norm_error": abs(norm_py - ts["residualNorm"]) / ts["residualNorm"],
        "nfev_ts": ts["nfev"],
        "seconds_ts": ts["seconds"],
    }


def failures(name: str) -> list[str]:
    """The bounds case `name` misses, with the measured relative errors."""
    c = compared(name)
    bad = []
    if not c["theta_error"] <= THETA_BOUND:
        bad.append(f"θ: max relative error {c['theta_error']:.2e} > {THETA_BOUND:g}")
    if not c["norm_error"] <= NORM_BOUND:
        bad.append(
            f"residual norm: relative error {c['norm_error']:.2e} > {NORM_BOUND:g}"
        )
    return bad


if __name__ == "__main__":
    failed = False
    for case in sys.argv[1:] or list(CASES):
        c = compared(case)
        print(  # noqa: T201
            f"{case}: θ max relative error {c['theta_error']:.2e}, residual norm "
            f"relative error {c['norm_error']:.2e} (‖r‖ {c['norm_ts']:.4e}; "
            f"mxlweb-core nfev {c['nfev_ts']}, {c['seconds_ts']:.2f} s)"
        )
        failed |= not (
            c["theta_error"] <= THETA_BOUND and c["norm_error"] <= NORM_BOUND
        )
    sys.exit(1 if failed else 0)
