"""Runtime readiness diagnostic API."""

from __future__ import annotations

from sciplot_core.doctor.runtime_checks import (  # noqa: F401
    _check,
    _module_available,
    _veusz_qt_runtime_status,
    _vsz_lifecycle_available,
    _publication_foundation_available,
)
from sciplot_core.doctor.readiness_checks import (  # noqa: F401
    _ready_rule_fixtures_exist,
)
from sciplot_core.doctor.payload import (  # noqa: F401
    doctor_payload,
)
from sciplot_core.doctor.actions import (  # noqa: F401
    _next_actions,
)

__all__ = ["doctor_payload"]
