"""MxlPy and mxlweb-core differentiate scenarios on the C op tree alike.

`e2e/sensitivity_compare.py`: a tree-adjoint gradient (a stage chain with
structure edits) against MxlPy's `scenario_pullback`, and forward
sensitivities of a scenario with an expression step duration against
`_conditions.sensitivities`, both within 1e-6 (max_i |a - b| / max(|b|, 1e-12)).
"""

from __future__ import annotations

import pytest

from e2e import sensitivity_compare


@pytest.mark.parametrize("case", list(sensitivity_compare.CASES))
def test_mxlpy_and_mxlweb_core_differentiate_alike(case: str) -> None:
    e, a, b = sensitivity_compare.compared(case)
    assert e <= sensitivity_compare.BOUND, f"{e:.2e}: MxlPy {a}, mxlweb-core {b}"
