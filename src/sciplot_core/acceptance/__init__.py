"""Real-data acceptance API and compatibility facade."""

from __future__ import annotations

from sciplot_core.acceptance.fixtures import (  # noqa: F401
    DEFAULT_3DPA_FTIR_LABELS,
    DEFAULT_3DPA_TORQUE_DIRS,
    DEFAULT_DENSE_SERIES_COUNT,
    DEFAULT_REPRESENTATIVE_COUNT,
    RULE_ACCEPTANCE_VERSION,
    RULE_ACCEPTANCE_CHECK_IDS,
    SpectrumSeries,
)
from sciplot_core.acceptance.rule_matrix import (  # noqa: F401
    build_rule_acceptance_matrix,
)
from sciplot_core.acceptance.rule_suite import (  # noqa: F401
    run_rule_acceptance_suite,
)
from sciplot_core.acceptance.three_dpa_runs import (  # noqa: F401
    _manifest_summary,
    _run_torque_acceptance,
    run_3dpa_acceptance,
)

__all__ = [
    "DEFAULT_3DPA_FTIR_LABELS",
    "DEFAULT_3DPA_TORQUE_DIRS",
    "DEFAULT_DENSE_SERIES_COUNT",
    "DEFAULT_REPRESENTATIVE_COUNT",
    "RULE_ACCEPTANCE_CHECK_IDS",
    "RULE_ACCEPTANCE_VERSION",
    "build_rule_acceptance_matrix",
    "run_3dpa_acceptance",
    "run_rule_acceptance_suite",
]
