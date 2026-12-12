"""Performance Veusz contract and compatibility facade."""

from __future__ import annotations

from sciplot_core.performance_veusz.geometry import (  # noqa: F401
    performance_series_records,
)
from sciplot_core.performance_veusz.spec_builder import (  # noqa: F401
    build_performance_veusz_spec,
)
from sciplot_core.performance_veusz.contracts import (  # noqa: F401
    performance_polygon_contracts,
    performance_line_contracts,
    performance_label_contracts,
)
from sciplot_core.performance_veusz.apply import (  # noqa: F401
    apply_performance_veusz_spec,
)
