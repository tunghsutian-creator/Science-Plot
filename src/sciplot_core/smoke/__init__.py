"""Runtime smoke gate API and compatibility facade."""

from __future__ import annotations

from sciplot_core.smoke.contracts import (  # noqa: F401
    RUNTIME_SMOKE_VERSION,
    EXPECTED_RULE_ID,
    MANUAL_EDIT_MARKER,
    EXPECTED_SCALAR_VISUAL_ATTACK_IDS,
    _check,
    _inspect_veusz_document_state,
)
from sciplot_core.smoke.runtime_environment import (  # noqa: F401
    _native_document_probe,
    _project_native_probe,
    _relocated_delivery_native_probe,
)
from sciplot_core.smoke.scalar_field import (  # noqa: F401
    _scalar_field_render_probe,
)
from sciplot_core.smoke.runtime import (  # noqa: F401
    run_runtime_smoke,
)

__all__ = ["run_runtime_smoke"]
