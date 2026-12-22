# mxl-e2e

[![mxl-e2e](https://img.shields.io/github/actions/workflow/status/Computational-Biology-Aachen/mxl-e2e/e2e.yml?branch=main&label=mxl-e2e&style=flat-square)](https://github.com/Computational-Biology-Aachen/mxl-e2e/actions/workflows/e2e.yml)

End-to-end tests of the codegen pipeline between [MxlPy](https://github.com/Computational-Biology-Aachen/MxlPy) and [mxlweb-core](https://github.com/Computational-Biology-Aachen/mxlweb-core), run against every model in [mxl-models](https://github.com/Computational-Biology-Aachen/mxl-models) and [green-sloth](https://github.com/Computational-Biology-Aachen/green-sloth).

## The pipeline

**Phase 1, round trip** (`tests/test_roundtrip.py`), for every model in `e2e/models.py`:

1. mxl-models model → `model.ts` (`mxlpy.meta.generate_model_code_mxlweb`)
2. `model.ts` → `model-gen.py` (mxlweb-core `buildMxlpy()`, `scripts/export-mxlpy.ts`)
3. compare `model-gen.py` against the original: same ids per kind, parameter values and initial conditions, `get_args` (readouts included) and right-hand side at the initial state plus seeded perturbations, and display names.

Besides the mxl-models models, `e2e/models.py` includes `array_intermediates`: mxl-schemas' shared array-model fixture (state-dependent array-valued derived quantities, ADR 0015), read with MxlPy's `.mxl.json` loader. That way both exporters are also checked on arrays that the right-hand side reduces.

`events` is a model of our own with every field of an event (`tests/test_roundtrip.py::test_events` compares them), and `tests/test_analysis.py::test_events` runs it on both sides: every column within the 1e-7 bound of phase 3b.

Both exporters map names through the same canonical identifier rules (mxl-schemas `v0/identifiers.json`), so the generated model's ids are `canonical_identifier_map(original.ids)`: `"CO2 (dissolved)"` becomes `CO2_dissolved`, with the original name kept as `display_name`.

**Phase 2, green-sloth** (`tests/test_greensloth.py`): for every model in both collections, green-sloth's `model.ts` is generated from mxl-models (`uv run python -m e2e.regenerate_greensloth [slug ...]`), so the two are the same model. mxl-models is the single source, including the display names, sliders and units green-sloth shows. The test checks that the committed `model.ts` is still exactly what the codegen produces, comparing mxlweb-core's `buildMxlJson` of both files: values, expressions, stoichiometry, units, display/LaTeX names and sliders.

`maps/<slug>.json` list the ids green-sloth's hand-written models used where the generated id differs (old id → generated id); only ebenhoeh2014, hahn1987, matuszynska2019 and saadat2021 have one. Regeneration uses them to move green-sloth's own id references (`meta.ts`) to the generated ids; every other id is the same on both sides.

**Phase 3, analyses** (`tests/test_analysis.py`): green-sloth exports each model's validations as an mxl-schemas analysis document (`scripts/export-analysis.ts`, green-sloth's `toAnalysisDocument`), and `mxlpy.analysis` executes it on the model's `model.mxl.json` and checks every golden series with `analysis.check` (max |sim − ref| / range(ref) within the series' tolerance, default 0.01). green-sloth's own engine is held to the same goldens, so both interpreters of the analysis language agree. The analyses run on MxlPy's Native integrator (`mxlpy[native]`, Radau/LSODA in C, Scipy where Native can't compile a model or fails a solve); on Scipy alone the phase took ~40 minutes instead of ~3. One model: `uv run python -m e2e.analysis <slug>`.

**Known differences** live in `xfails.toml` (phase → model → check → reason) and become strict xfails: a difference that disappears turns the suite red until its entry is removed. Fix differences in the codegen and regenerate, never by hand-editing models.

**Phase 3b, MxlPy == mxlweb-core** (`tests/test_analysis.py::test_mxlpy_equals_mxlweb_core`, `e2e/analysis_compare.py`): both run every analysis on the same C op-tree executor (mxl-solvers, MxlPy#296) with RADAU5 at solver rtol = atol = 1e-10, MxlPy through mxlpy-native, mxlweb-core through radau5.wasm (`scripts/run-analysis.ts`). Every scenario column must agree normwise, max |a − b| / max(max |b|, 1e-3) ≤ 1e-7 (differences below the solver atol always agree), at the grid points both compute. The two sides compile the right-hand side from different code, so their rounding differs and the solver carries that to about its tolerance; analyses where it grows further carry an entry in `OVERRIDES` with its bound, its reason and, for ill-conditioned fluxes, the columns it applies to. One model: `uv run python -m e2e.analysis_compare <slug>`.

**Phase 3c, fits** (`tests/test_fit.py`, `e2e/fit_compare.py`): MxlPy (`fit` with the native LM backend) and mxlweb-core (`buildTreeFit`, `scripts/run-fit.ts`) fit the same scenario conditions on real green-sloth models in the C op-tree fit from the same θ0. The data are MxlPy's predictions at θ_true with a fixed 2 % perturbation, and the residual scales are MxlPy's own. One case (`matuszynska2016-clamped`) fits an edit-only scenario, a structure edit on the root (MxlPy rejects stage chains as fit scenarios); `ebenhoeh2014-readd` has a stage chain as the `from` prefix, where one stage drops a fitted parameter and the next has it again; `ebenhoeh2014-moving-derived` observes a derived value in a condition with a moving switch time. The converged θ must agree within a max relative error of 1e-4, and the residual norm within 1e-6 (relative). One case: `uv run python -m e2e.fit_compare <case>`.

**Phase 3d, sensitivities** (`tests/test_sensitivities.py`, `e2e/sensitivity_compare.py`): mxlweb-core's internal forward and adjoint analyses (`src/analysis/sensitivities.ts`, imported from source by `scripts/run-sensitivities.ts`) against MxlPy, both on the C op tree with RADAU5 at rtol = atol = 1e-10, within max_i |a − b| / max(max |b|, 1e-12) ≤ 1e-6: a tree-adjoint gradient of a stage chain with structure edits, a second root and a `from` child (`adjointTree` + `rowCotangents` + `wrtGradient` vs `scenario_pullback`), and the forward sensitivities of a protocol whose step duration reads a θ parameter, continued by a `from` child (`forwardChain` vs `_conditions.sensitivities`; each node's end state and dx/dθ). One case: `uv run python -m e2e.sensitivity_compare <case>`.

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

`.github/workflows/e2e.yml` runs nightly, on its own pushes and PRs, and as a reusable workflow that MxlPy, mxl-models, mxlweb-core and green-sloth call on their PRs and pushes to main: the calling repo is checked out at the PR's commit, every other repo at main. It runs one job per test group, each with `pytest -n auto`: `codegen` (phases 1 and 2) and `analysis` (phase 3). mxl-models only runs `codegen` (the analyses execute green-sloth's `model.mxl.json`), green-sloth only phase 2 (its `tests` input). The check is advisory, not a required status check.
