"""MxlPy and mxlweb-core fit scenario conditions to the same optimum.

Both run the C op-tree fit on real green-sloth models (`e2e/fit_compare.py`):
converged θ within 1e-4 and residual norm within 1e-6 (relative).
"""

from __future__ import annotations

import pytest

from e2e import fit_compare


@pytest.mark.parametrize("case", list(fit_compare.CASES))
def test_mxlpy_and_mxlweb_core_fit_alike(case: str) -> None:
    if bad := fit_compare.failures(case):
        pytest.fail("\n".join(bad), pytrace=False)
