"""green-sloth's validations as mxl-schemas analysis files, executed by MxlPy.

green-sloth exports each model's validations as an analysis document
(`scripts/export-analysis.ts`, green-sloth's `toAnalysisDocument`), and
`mxlpy.analysis` executes it on the model's `model.mxl.json` and checks the
goldens green-sloth's own engine is held to. So both interpreters of the
analysis language agree on every golden series.

Long scans are checked on a subset of their rows (`thin`): every scan point is
its own steady state or simulation, and a few dozen evenly spaced points catch
an interpreter difference just as well as hundreds. The goldens are compared
at the kept points only. green-sloth's validations (and its plots) keep the
full scans.

One model at a time, with limits:

    systemd-run --user --scope -p MemoryMax=8G -p RuntimeMaxSec=1800 \
        uv run python -m e2e.analysis zaks2012

`--full` checks every scan row (the nightly CI run sets `MXL_E2E_FULL=1`).
"""

from __future__ import annotations

import itertools
import json
import subprocess
import sys
from typing import TYPE_CHECKING

import mxlpy
import numpy as np
import pandas as pd
from mxlpy import analysis

from e2e.greensloth import GREENSLOTH_MODELS
from e2e.pipeline import BUILD, ROOT

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

OUT = BUILD / "analysis"
# Scans with more rows are checked at this many evenly spaced ones.
SCAN_POINTS = 25
# Expression nodes whose value depends on which rows a scan has.
ARRAY_NODES = {
    "Sum",
    "Mean",
    "Std",
    "MaxOf",
    "MinOf",
    "Index",
    "Slice",
    "At",
    "Simpson",
}


# The slowest models (pytest --durations, 2026-12-05), slowest first. `slugs`
# alternates them with the fast ones: `pytest -n` (xdist 3.8 `load`) starts
# every worker on two consecutive tests, so this way each worker starts one
# slow model, and no slow model is left for the end of the run.
SLOW = [
    "saadat2021",
    "li2021",
    "zaks2012",
    "morales2018",
    "ebenhoeh2014",
    "lazar1997",
    "pfennig2024",
    "davis2017",
    "matuszynska2016",
]


def slugs(shard: str | None = None) -> list[str]:
    """green-sloth models with validations and goldens, slow and fast alternating.

    `shard` "i/n" (1-based) keeps every n-th of them (slowest first) from the
    i-th on, so the slow models spread evenly over n CI jobs.
    """
    found = sorted(
        d.name
        for d in GREENSLOTH_MODELS.iterdir()
        if (d / "validation.ts").exists() and (d / "validation.golden.json").exists()
    )
    rank = {slug: i for i, slug in enumerate(SLOW)}
    ordered = sorted(found, key=lambda slug: rank.get(slug, len(SLOW)))
    if shard:
        i, n = (int(k) for k in shard.split("/"))
        ordered = ordered[i - 1 :: n]
    slow = [slug for slug in ordered if slug in rank]
    fast = [slug for slug in ordered if slug not in rank]
    pairs = itertools.zip_longest(slow, fast)
    return [slug for pair in pairs for slug in pair if slug is not None]


def export(only: list[str] | None = None) -> Path:
    """Write `<slug>.analysis.json` (or `.export-error.txt`) per model into `OUT`."""
    subprocess.run(  # noqa: S603
        [  # noqa: S607
            "npm",
            "run",
            "--silent",
            "export-analysis",
            "--",
            str(GREENSLOTH_MODELS),
            str(OUT),
            *(only or []),
        ],
        cwd=ROOT,
        check=True,
    )
    return OUT


def _scan_x(scan: dict[str, Any]) -> list[float] | None:
    """A scan's x values, as `mxlpy.analysis` derives them (None: no x)."""
    if (x := scan.get("x")) is not None:
        return list(x)
    return next((list(v) for v in scan["over"].values() if len(v) > 1), None)


def _reads(node: object, prefix: str, *, array: bool = False) -> bool:
    """Whether `node` reads a name `prefix...` (with `array`: inside an array node)."""
    if isinstance(node, list):
        return any(_reads(n, prefix, array=array) for n in node)
    if not isinstance(node, dict):
        return False
    if node.get("type") == "Name" and isinstance(node.get("value"), str):
        return node["value"].startswith(prefix) and not array
    if array and node.get("type") in ARRAY_NODES:
        return _reads(list(node.values()), prefix)
    return any(_reads(v, prefix, array=array) for v in node.values())


def _thinnable(a: dict[str, Any], name: str) -> bool:
    """Whether scan `name` of analysis `a` only feeds goldens over `name.x`, row by row.

    Anything else reading the scan (ops, collected or derived values, array
    nodes such as `nth`, goldens over another x) depends on which rows it has.
    """
    prefix = f"{name}."
    rest = {k: v for k, v in a.items() if k not in {"scans", "plots", "golden"}}
    if _reads(rest, prefix):
        return False
    for series in a.get("golden", {}).values():
        if not _reads(series, prefix):
            continue
        x = series["x"]
        if series.get("byIndex") or x != {"type": "Name", "value": f"{name}.x"}:
            return False
        if _reads(series, prefix, array=True):
            return False
    return True


def thin(
    doc: dict[str, Any], points: int = SCAN_POINTS
) -> dict[str, dict[str, list[float]]]:
    """Cut every scan of `doc` longer than `points` rows to `points` evenly spaced rows.

    Changes `doc` in place. Grid scans and scans whose rows are read other
    than point by point into goldens over the scan's x (`_thinnable`) stay as
    they are. Returns the kept x values per analysis id and scan name, for
    `thin_golden`.
    """
    kept: dict[str, dict[str, list[float]]] = {}
    for a in doc["analyses"]:
        for name, scan in a.get("scans", {}).items():
            if scan.get("grid") or not _thinnable(a, name):
                continue
            columns = [*scan["over"].values(), *scan.get("scale", {}).values()]
            n = max(len(v) for v in columns)
            if n <= points:
                continue
            rows = np.unique(np.linspace(0, n - 1, points).round().astype(int))
            for key in ("over", "scale"):
                for id_, values in scan.get(key, {}).items():
                    if len(values) == n:
                        scan[key][id_] = [values[i] for i in rows]
            if "x" in scan:
                scan["x"] = [scan["x"][i] for i in rows]
            if (x := _scan_x(scan)) is not None:
                kept.setdefault(a["id"], {})[name] = x
    return kept


def thin_golden(
    spec: dict[str, Any], golden: dict[str, Any], kept: dict[str, list[float]]
) -> dict[str, Any]:
    """`golden` of the analysis `spec` at the scan x values `thin` kept.

    Only series over a thinned scan's x (`<scan>.x`) are cut; a series left
    with fewer than two points raises.
    """
    series = dict(golden.get(spec["id"], {}))
    for key, s in spec.get("golden", {}).items():
        x = s["x"]
        value = x.get("value", "") if x.get("type") == "Name" else ""
        scan = value.removesuffix(".x")
        if not value.endswith(".x") or scan not in kept:
            continue
        if (want := series.get(key)) is None:
            continue  # `analysis.check` reports the missing golden
        gx = np.asarray(want["x"], dtype=float)
        sx = np.asarray(kept[scan], dtype=float)
        span = float(np.ptp(sx)) or 1.0
        mask = np.isclose(gx[:, None], sx[None, :], rtol=0, atol=1e-9 * span).any(1)
        if mask.sum() < 2:
            msg = f"{spec['id']}/{key}: thinning left {mask.sum()} golden points"
            raise ValueError(msg)
        series[key] = {
            **want,
            "x": gx[mask].tolist(),
            "y": np.asarray(want["y"], dtype=float)[mask].tolist(),
        }
    return {**golden, spec["id"]: series}


def checked(slug: str, out: Path = OUT, *, full: bool = False) -> pd.DataFrame:
    """`analysis.check` of every analysis of `slug` with goldens, one row per series.

    Long scans are thinned (`thin`) unless `full`.
    Raises if the export failed or an analysis can't be executed.
    """
    if (err := out / f"{slug}.export-error.txt").exists():
        raise RuntimeError(err.read_text())
    model_dir = GREENSLOTH_MODELS / slug
    golden = json.loads((model_dir / "validation.golden.json").read_text())
    model = mxlpy.load(model_dir / "model.mxl.json")
    doc = json.loads((out / f"{slug}.analysis.json").read_text())
    kept = {} if full else thin(doc)
    tables = {
        a.id: analysis.check(
            analysis.execute(model, a),
            thin_golden(a.spec, golden, kept[a.id]) if a.id in kept else golden,
        )
        for a in analysis.from_file(doc)
        if a.spec.get("golden")
    }
    return pd.concat(tables, names=["analysis"])


def failures(slug: str, out: Path = OUT, *, full: bool = False) -> list[str]:
    """Golden series of `slug` above their tolerance (NaN counts as failed)."""
    table = checked(slug, out, full=full)
    return [
        f"{a}/{series}: {row.error:.2e}"
        for (a, series), row in table[~table["passed"]].iterrows()
    ]


if __name__ == "__main__":
    full = "--full" in sys.argv
    chosen = [a for a in sys.argv[1:] if a != "--full"] or slugs()
    export(chosen)
    failed = False
    for slug in chosen:
        bad = failures(slug, full=full)
        failed |= bool(bad)
        print(f"{slug}: {'ok' if not bad else ', '.join(bad)}")  # noqa: T201
    sys.exit(1 if failed else 0)
