"""green-sloth's validations as mxl-schemas analysis files, executed by MxlPy.

green-sloth exports each model's validations as an analysis document
(`scripts/export-analysis.ts`, green-sloth's `toAnalysisDocument`), and
`mxlpy.analysis` executes it on the model's `model.mxl.json` and checks the
goldens green-sloth's own engine is held to. So both interpreters of the
analysis language agree on every golden series.

One model at a time, with limits:

    systemd-run --user --scope -p MemoryMax=8G -p RuntimeMaxSec=1800 \
        uv run python -m e2e.analysis zaks2012
"""

from __future__ import annotations

import itertools
import json
import subprocess
import sys
from typing import TYPE_CHECKING

import mxlpy
import pandas as pd
from mxlpy import analysis

from e2e.greensloth import GREENSLOTH_MODELS
from e2e.pipeline import BUILD, ROOT

if TYPE_CHECKING:
    from pathlib import Path

OUT = BUILD / "analysis"


# The slowest models on Native (pytest --durations, 2026-12-05), slowest first.
# `slugs` alternates them with the fast ones: `pytest -n` (xdist 3.8 `load`)
# starts every worker on two consecutive tests, so this way each worker starts
# one slow model, and no slow model is left for the end of the run.
SLOW = [
    "morales2018",
    "lazar1997",
    "davis2017",
    "saadat2021",
    "zaks2012",
    "salvatori2022",
    "farquhar2017",
    "li2021",
]


def slugs() -> list[str]:
    """green-sloth models with validations and goldens, slow and fast alternating."""
    found = sorted(
        d.name
        for d in GREENSLOTH_MODELS.iterdir()
        if (d / "validation.ts").exists() and (d / "validation.golden.json").exists()
    )
    slow = [slug for slug in SLOW if slug in found]
    fast = [slug for slug in found if slug not in SLOW]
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


def checked(slug: str, out: Path = OUT) -> pd.DataFrame:
    """`analysis.check` of every analysis of `slug` with goldens, one row per series.

    Raises if the export failed or an analysis can't be executed.
    """
    if (err := out / f"{slug}.export-error.txt").exists():
        raise RuntimeError(err.read_text())
    model_dir = GREENSLOTH_MODELS / slug
    golden = json.loads((model_dir / "validation.golden.json").read_text())
    model = mxlpy.load(model_dir / "model.mxl.json")
    tables = {
        a.id: analysis.check(analysis.execute(model, a), golden)
        for a in analysis.from_file(out / f"{slug}.analysis.json")
        if a.spec.get("golden")
    }
    return pd.concat(tables, names=["analysis"])


def failures(slug: str, out: Path = OUT) -> list[str]:
    """Golden series of `slug` above their tolerance (NaN counts as failed)."""
    table = checked(slug, out)
    return [
        f"{a}/{series}: {row.error:.2e}"
        for (a, series), row in table[~table["passed"]].iterrows()
    ]


if __name__ == "__main__":
    chosen = sys.argv[1:] or slugs()
    export(chosen)
    failed = False
    for slug in chosen:
        bad = failures(slug)
        failed |= bool(bad)
        print(f"{slug}: {'ok' if not bad else ', '.join(bad)}")  # noqa: T201
    sys.exit(1 if failed else 0)
