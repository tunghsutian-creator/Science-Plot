"""Public performance-comparison API and compatibility facade."""

from __future__ import annotations

from sciplot_core.performance_comparison.models import (  # noqa: F401
    PERFORMANCE_COMPARISON_RULE_ID,
    PERFORMANCE_SCATTER_TEMPLATE_ID,
    PERFORMANCE_RADAR_TEMPLATE_ID,
    PerformanceComparisonError,
    PerformanceMetric,
    PerformanceMaterial,
    PerformanceComparison,
)
from sciplot_core.policy import (
    PERFORMANCE_PANEL_HEIGHT_MM as PERFORMANCE_PANEL_HEIGHT_MM,
    PERFORMANCE_PANEL_WIDTH_MM as PERFORMANCE_PANEL_WIDTH_MM,
)
from sciplot_core.performance_comparison.source_values import (  # noqa: F401
    _token,
)
from sciplot_core.performance_comparison.source_tables import (  # noqa: F401
    has_performance_headers,
    is_performance_comparison_source,
)
from sciplot_core.performance_comparison.source_loading import (  # noqa: F401
    load_performance_comparison,
)
from sciplot_core.performance_comparison.layout import (  # noqa: F401
    _deterministic_scatter_x_values,
)
from sciplot_core.performance_comparison.scatter import (  # noqa: F401
    build_performance_scatter_payload,
)
from sciplot_core.performance_comparison.radar import (  # noqa: F401
    build_performance_radar_payload,
)
from sciplot_core.performance_comparison.public_api import (  # noqa: F401
    prepare_performance_comparison,
    performance_transform_parameters,
)
from sciplot_core.performance_comparison.selection import (
    parse_performance_selection as parse_performance_selection,
    performance_selection_schema as performance_selection_schema,
)
from sciplot_core.performance_comparison.metadata import (
    inspect_performance_metadata as inspect_performance_metadata,
)

__all__ = [
    "PERFORMANCE_COMPARISON_RULE_ID",
    "PERFORMANCE_PANEL_HEIGHT_MM",
    "PERFORMANCE_PANEL_WIDTH_MM",
    "PERFORMANCE_RADAR_TEMPLATE_ID",
    "PERFORMANCE_SCATTER_TEMPLATE_ID",
    "PerformanceComparison",
    "PerformanceComparisonError",
    "PerformanceMaterial",
    "PerformanceMetric",
    "build_performance_radar_payload",
    "build_performance_scatter_payload",
    "is_performance_comparison_source",
    "inspect_performance_metadata",
    "load_performance_comparison",
    "performance_transform_parameters",
    "prepare_performance_comparison",
    "parse_performance_selection",
    "performance_selection_schema",
]
