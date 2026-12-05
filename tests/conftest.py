from __future__ import annotations

import fcntl
import warnings
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from mxlpy.meta import canonical_identifier_map

from e2e import greensloth, pipeline
from e2e.models import MODELS

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from mxlpy import Model


@dataclass
class RoundTrip:
    """A reference mxl-models model, the model to compare, and reference id -> its id."""

    reference: Model
    generated: Model
    name_map: dict[str, str]


def _fail_on_error_file(path: Path) -> None:
    if path.exists():
        pytest.fail(path.read_text(), pytrace=False)


def _load(out: Path) -> Model:
    _fail_on_error_file(out / "generate-error.txt")
    _fail_on_error_file(out / "export-error.txt")
    return pipeline.load_generated(out / "model-gen.py")


def _reference(name: str) -> tuple[Model, dict[str, str]]:
    model = MODELS[name]()
    with warnings.catch_warnings():
        # Collisions are expected (and deterministic); the exporter warns too.
        warnings.simplefilter("ignore")
        return model, canonical_identifier_map(model.ids)


@contextmanager
def build_once(
    name: str, tmp_path_factory: pytest.TempPathFactory, worker_id: str
) -> Iterator[bool]:
    """Yield whether this process has to build the shared artefact `name`.

    The session fixtures write into the one `build/` tree. Under `pytest -n`
    every worker runs them, so the first worker builds while holding a lock
    and the others wait for it, then reuse its files (yield False).
    """
    if worker_id == "master":
        yield True
        return
    root = tmp_path_factory.getbasetemp().parent
    with (root / f"{name}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        done = root / f"{name}.done"
        if done.exists():
            yield False
        else:
            yield True
            done.touch()


@pytest.fixture(scope="session")
def roundtrip_dirs(
    tmp_path_factory: pytest.TempPathFactory, worker_id: str
) -> dict[str, Path]:
    """Steps 1 and 2 for every mxl-models model, once per session."""
    dirs = {name: pipeline.BUILD / "roundtrip" / name for name in MODELS}
    with build_once("roundtrip", tmp_path_factory, worker_id) as build:
        if build:
            for name, factory in MODELS.items():
                pipeline.generate_ts(factory, dirs[name])
            pipeline.export_py(dirs.values())
    return dirs


@pytest.fixture(scope="session")
def greensloth_json(
    tmp_path_factory: pytest.TempPathFactory, worker_id: str
) -> dict[str, tuple[Path, Path]]:
    """`buildMxlJson` of green-sloth's committed and of the generated model.ts, per slug."""
    dirs = {
        slug: (greensloth.stage_dir(slug), greensloth.stage_dir(slug, generated=True))
        for slug in greensloth.SLUGS
    }
    with build_once("greensloth", tmp_path_factory, worker_id) as build:
        if build:
            for slug in greensloth.SLUGS:
                greensloth.stage(slug)
                greensloth.stage(slug, generated=True)
            pipeline.export_mxl_json(d for pair in dirs.values() for d in pair)
    return dirs


@pytest.fixture
def roundtrip(
    request: pytest.FixtureRequest, roundtrip_dirs: dict[str, Path]
) -> RoundTrip:
    name = request.param
    generated = _load(roundtrip_dirs[name])
    reference, name_map = _reference(name)
    return RoundTrip(reference, generated, name_map)
