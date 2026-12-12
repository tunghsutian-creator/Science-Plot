"""Public semantic rules, scientific units, and analysis metrics API."""

from __future__ import annotations

from sciplot_core.materials_rules.tokens import (  # noqa: F401
    normalize_token,
)
from sciplot_core.materials_rules.unit_data import (  # noqa: F401
    NORMALIZED_STRESS_RATIO_DISPLAY_LABEL,
    UnitRule,
)
from sciplot_core.materials_rules.unit_formatting import (  # noqa: F401
    _split_unit_factor_exponent,
    _format_unit_factor,
    _format_existing_unit_product,
    _is_known_unit_symbol,
    _looks_like_unit_solidus_expression,
    format_unit_label,
)
from sciplot_core.materials_rules.unit_scanning import (  # noqa: F401
    format_plot_text_units,
    unit_solidus_violations,
    scientific_unit_expression_contract,
)
from sciplot_core.materials_rules.unit_conversion import (  # noqa: F401
    convert_value,
)
from sciplot_core.materials_rules.models import (  # noqa: F401
    ELONGATION_AT_BREAK_METRIC,
    LEGACY_STRAIN_AT_BREAK_METRIC,
    ELONGATION_AT_BREAK_IQR_METRIC,
    ELONGATION_AT_BREAK_LABEL,
    AxisSpec,
    AnalysisSpec,
    SemanticRule,
)
from sciplot_core.materials_rules.catalog_axes import (  # noqa: F401
    RHEOLOGY_X_FREQUENCY,
    RHEOLOGY_X_TEMPERATURE,
    TIME_AXIS,
    TENSILE_STRAIN_AXIS,
    TENSILE_STRESS_AXIS,
    COMPRESSION_STRAIN_AXIS,
    COMPRESSION_STRESS_AXIS,
    FLEXURAL_STRAIN_AXIS,
    FLEXURAL_STRESS_AXIS,
    TORQUE_AXIS,
)
from sciplot_core.materials_rules.catalog_data import (  # noqa: F401
    RULES,
)
from sciplot_core.materials_rules.catalog import (  # noqa: F401
    iter_rules,
    get_rule,
    resolve_rule_template,
    iter_public_rules,
    list_rules_payload,
    show_rule_payload,
    match_rule,
    semantic_payload_from_rule,
)
from sciplot_core.materials_rules.metric_tables import (  # noqa: F401
    _metric,
    tensile_curve_metric_values,
)
from sciplot_core.materials_rules.mechanical_metrics import (  # noqa: F401
    _stress_relaxation_metrics,
)
from sciplot_core.materials_rules.curve_extrema_metrics import (  # noqa: F401
    _paired_extreme_position_metrics,
)
from sciplot_core.materials_rules.curve_peak_metrics import (  # noqa: F401
    _ftir_peak_position_metrics,
    _interior_local_peak_position_metrics,
)
from sciplot_core.materials_rules.impact_metrics import (  # noqa: F401
    _impact_metrics,
)
from sciplot_core.materials_rules.analysis import (  # noqa: F401
    compute_analysis_metrics,
)

__all__ = [
    "AnalysisSpec",
    "AxisSpec",
    "NORMALIZED_STRESS_RATIO_DISPLAY_LABEL",
    "ELONGATION_AT_BREAK_IQR_METRIC",
    "ELONGATION_AT_BREAK_LABEL",
    "ELONGATION_AT_BREAK_METRIC",
    "LEGACY_STRAIN_AT_BREAK_METRIC",
    "SemanticRule",
    "UnitRule",
    "compute_analysis_metrics",
    "convert_value",
    "format_plot_text_units",
    "format_unit_label",
    "get_rule",
    "iter_public_rules",
    "iter_rules",
    "list_rules_payload",
    "match_rule",
    "normalize_token",
    "semantic_payload_from_rule",
    "scientific_unit_expression_contract",
    "show_rule_payload",
    "tensile_curve_metric_values",
    "unit_solidus_violations",
]
