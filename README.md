# mxl-e2e

[![mxl-e2e](https://img.shields.io/github/actions/workflow/status/Computational-Biology-Aachen/mxl-e2e/e2e.yml?branch=main&label=mxl-e2e&style=flat-square)](https://github.com/Computational-Biology-Aachen/mxl-e2e/actions/workflows/e2e.yml)

End-to-end tests of the codegen pipeline between [MxlPy](https://github.com/Computational-Biology-Aachen/MxlPy) and [mxlweb-core](https://github.com/Computational-Biology-Aachen/mxlweb-core), run against every model in [mxl-models](https://github.com/Computational-Biology-Aachen/mxl-models) and [green-sloth](https://github.com/Computational-Biology-Aachen/green-sloth).

## The pipeline

**Phase 1, round trip** (`tests/test_roundtrip.py`), for every model in `e2e/models.py`:

1. mxl-models model → `model.ts` (`mxlpy.meta.generate_model_code_mxlweb`)
2. `model.ts` → `model-gen.py` (mxlweb-core `buildMxlpy()`, `scripts/export-mxlpy.ts`)
3. compare `model-gen.py` against the original: same ids per kind, parameter values and initial conditions, `get_args` (readouts included) and right-hand side at the initial state plus seeded perturbations, and display names.

Besides the mxl-models models, `e2e/models.py` includes `array_intermediates`: mxl-schemas' shared array-model fixture (state-dependent array-valued derived quantities, ADR 0015), read with MxlPy's `.mxl.json` loader. That way both exporters are also checked on arrays that the right-hand side reduces.

Both exporters map names through the same canonical identifier rules (mxl-schemas `v0/identifiers.json`), so the generated model's ids are `canonical_identifier_map(original.ids)`: `"CO2 (dissolved)"` becomes `CO2_dissolved`, with the original name kept as `display_name`.

**Phase 2, green-sloth** (`tests/test_greensloth.py`): for every model in both collections, green-sloth's `model.ts` is generated from mxl-models (`uv run python -m e2e.regenerate_greensloth [slug ...]`), so the two are the same model. mxl-models is the single source, including the display names, sliders and units green-sloth shows. The test checks that the committed `model.ts` is still exactly what the codegen produces, comparing mxlweb-core's `buildMxlJson` of both files: values, expressions, stoichiometry, units, display/LaTeX names and sliders.

`maps/<slug>.json` list the ids green-sloth's hand-written models used where the generated id differs (old id → generated id); only ebenhoeh2014, hahn1987, matuszynska2019 and saadat2021 have one. Regeneration uses them to move green-sloth's own id references (`meta.ts`) to the generated ids; every other id is the same on both sides.

**Phase 3, analyses** (`tests/test_analysis.py`): green-sloth exports each model's validations as an mxl-schemas analysis document (`scripts/export-analysis.ts`, green-sloth's `toAnalysisDocument`), and `mxlpy.analysis` executes it on the model's `model.mxl.json` and checks every golden series with `analysis.check` (max |sim − ref| / range(ref) within the series' tolerance, default 0.01). green-sloth's own engine is held to the same goldens, so both interpreters of the analysis language agree. Scans longer than 25 rows are checked at 25 evenly spaced rows (endpoints included), and their goldens at the same x: every scan point is its own steady state or simulation (saadat2021's two light/PGR5 scans alone took 23 minutes), and a few dozen points catch an interpreter difference as well as hundreds. green-sloth's validations keep the full scans; `MXL_E2E_FULL=1` (the nightly CI run) checks every row. One model: `uv run python -m e2e.analysis <slug> [--full]`.

**Known differences** live in `xfails.toml` (phase → model → check → reason) and become strict xfails: a difference that disappears turns the suite red until its entry is removed. Fix differences in the codegen and regenerate, never by hand-editing models.

## Running

The repo expects the [0-admin](https://github.com/Computational-Biology-Aachen) meta-repo layout and tests the sibling working trees directly (`../../pkg-py/MxlPy`, `../../pkg-py/mxl-models`, `../../pkg-js/mxlweb-core`, `../../pages/green-sloth`), uncommitted changes included:

```bash
npm ci --prefix ../../pkg-js/mxlweb-core   # mxlweb-core's own deps
npm ci
uv sync
uv run pytest -n auto --dist load --maxschedchunk 1
```

The session fixtures build `build/` once, in the first worker, so `-n` is safe. The slowest analyses (`e2e/analysis.py` `SLOW`) alternate with fast ones, so every worker starts on one of them.

Generated files land in `build/` (`build/roundtrip/<model>/{model.ts,model-gen.py}`, `build/greensloth/<slug>/{committed,generated}/…`).

## CI

`.github/workflows/e2e.yml` runs nightly, on its own pushes and PRs, and as a reusable workflow that MxlPy, mxl-models, mxlweb-core and green-sloth call on their PRs and pushes to main: the calling repo is checked out at the PR's commit, every other repo at main. It runs one job per test group, each with `pytest -n auto`: `codegen` (phases 1 and 2) and two `analysis` shards (phase 3, `MXL_E2E_SHARD=i/2`, the slow models spread over both). mxl-models only runs `codegen` (the analyses execute green-sloth's `model.mxl.json`), green-sloth only phase 2 (its `tests` input). The check is advisory, not a required status check.
