"""The mxl-models models the round-trip pipeline covers.

An explicit list: a model is only covered once it is added here. Left out for
now: the steady-state models (bernacchi2013, fvcb1980 and nedbal2021 take
arguments, gu2023/johnson2021 return plain dicts).

Plus `array_intermediates`, the shared mxl-schemas fixture model with
state-dependent array-valued derived quantities (ADR 0015), which no
mxl-models model has yet, and `events`, a model of our own with every field of
an event, which no mxl-models model has either.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import mxlmodels
from mxlpy import Derived, KineticModelBuilder
from mxlpy.serialize import model_from_dict

if TYPE_CHECKING:
    from collections.abc import Callable

    from mxlpy import Model

ARRAY_FIXTURES = (
    Path(__file__).resolve().parents[2] / "mxl-schemas/tests/array-models.fixtures.json"
)


def get_array_intermediates() -> Model:
    """The mxl-schemas array-model fixture (ADR 0015), via MxlPy's .mxl.json reader."""
    fixtures = json.loads(ARRAY_FIXTURES.read_text())
    return model_from_dict(fixtures["model"], data_file=fixtures["data"])


def _decay(k: float, x: float) -> float:
    return k * x


def _minus(a: float, b: float) -> float:
    return a - b


def _add(a: float, b: float) -> float:
    return a + b


def _same(a: float) -> float:
    return a


def _half(a: float) -> float:
    return a / 2


def _below(a: float, b: float) -> bool:
    return a < b


def _inside(t: float, x: float, x_low: float) -> float:
    return min(t - 4.0, x - x_low)


def get_events() -> KineticModelBuilder:
    """A dose, a threshold reset, a delayed parameter change and a cancelled event."""
    return (
        KineticModelBuilder()
        .add_parameters(
            {"k": 0.5, "dose": 3.0, "t dose": 1.5, "x_low": 0.6, "lag": 0.7}
        )
        .add_variables({"x": 2.0, "peak": 0.0, "n": 0.0})
        .add_reaction("v", _decay, args=["k", "x"], stoichiometry={"x": -1})
        .add_event(
            "first dose",
            _minus,
            trigger_args=["time", "t dose"],
            # peak reads the x this event sets
            assignments={
                "x": Derived(fn=_add, args=["x", "dose"]),
                "peak": Derived(fn=_same, args=["x"]),
            },
            direction="rising",
            once=True,
        )
        .add_event(
            "reset",
            _minus,
            trigger_args=["x", "x_low"],
            assignments={
                "x": Derived(fn=_same, args=["dose"]),
                "n": Derived(fn=_add, args=["n", "k"]),
            },
            direction="falling",
            condition=Derived(fn=_below, args=["x", "x_low"]),
            priority=2.0,
        )
        .add_event(
            "slower",
            _inside,
            trigger_args=["time", "x", "x_low"],
            assignments={"k": Derived(fn=_half, args=["k"])},
            direction="rising",
            once=True,
            delay=Derived(fn=_same, args=["lag"]),
            values_at="execution",
            priority=Derived(fn=_same, args=["lag"]),
        )
        .add_event(
            "cancelled",
            _minus,
            trigger_args=["x_low", "x"],
            assignments={"n": Derived(fn=_same, args=["dose"])},
            delay=0.25,
            fire_at_initial_time=True,
            persistent_trigger=False,
            direction="rising",
        )
    )


MODELS: dict[str, Callable[[], Model]] = {
    "array_intermediates": get_array_intermediates,
    "bellasio2019": mxlmodels.get_bellasio_2019,
    "davis2017": mxlmodels.get_davis2017,
    "dynamic_enterobactin": mxlmodels.get_dynamic_enterobactin,
    "ebeling2026": mxlmodels.get_ebeling_2026,
    "ebenhoeh2014": mxlmodels.get_ebenhoeh2014,
    "elowitz2000_repressilator": mxlmodels.get_elowitz2000_repressilator,
    "events": get_events,
    "fuente2024": mxlmodels.get_fuente_2024,
    "hahn1987": mxlmodels.get_hahn1987,
    "lam2026": mxlmodels.get_lam2026,
    "lazar1997": mxlmodels.get_lazar1997,
    "li2021": mxlmodels.get_li_2021,
    "lotka_volterra_v1": mxlmodels.get_lotka_volterra_v1,
    "lotka_volterra_v2": mxlmodels.get_lotka_volterra_v2,
    "matuszynska2016_npq": mxlmodels.get_matuszynska2016_npq,
    "matuszynska2016_phd": mxlmodels.get_matuszynska2016_phd,
    "matuszynska2019": mxlmodels.get_matuszynska2019,
    "morales2018": mxlmodels.get_morales2018,
    "nguyen2026_tomato": mxlmodels.get_nguyen2026_tomato,
    "pfennig2024": mxlmodels.get_pfennig2024_synechocystis,
    "poolman2000": mxlmodels.get_poolman2000,
    "population_dynamics": mxlmodels.get_population_dynamics,
    "prigogine1968_brusselator": mxlmodels.get_prigogine1968_brusselator,
    "saadat2021": mxlmodels.get_saadat2021,
    "salvatori2022": mxlmodels.get_salvatori2022,
    "selkov1968_oscillator": mxlmodels.get_selkov1968_glycolysis_oscillator,
    "sir": mxlmodels.get_sir,
    "sird": mxlmodels.get_sird,
    "tripartite_dynamics": mxlmodels.get_tripartite_dynamics,
    "yokota1985": mxlmodels.get_yokota1985,
    "zaks2012": mxlmodels.get_zaks2012,
    "zhu2005": mxlmodels.get_zhu_2005,
    "zhu2009": mxlmodels.get_zhu_2009,
}
