"""Internal Veusz worker API and compatibility facade."""

from __future__ import annotations

from sciplot_core.veusz_worker.operations import (  # noqa: F401
    export_request,
    export_document,
    audit_documents,
    inspect_document_state,
    migrate_unit_labels,
)
from sciplot_core.veusz_worker.numeric_evidence import (  # noqa: F401
    _text_dataset_values,
)
from sciplot_core.veusz_worker.widget_bindings import (  # noqa: F401
    _settings_snapshot,
)
from sciplot_core.veusz_worker.save import (  # noqa: F401
    save_spec,
)
from sciplot_core.veusz_worker.cli import (  # noqa: F401
    _split_formats,
    main,
)
from sciplot_core.veusz_worker.spec_audit import audit_spec_data

__all__ = [
    "audit_documents",
    "audit_spec_data",
    "export_document",
    "export_request",
    "inspect_document_state",
    "main",
    "migrate_unit_labels",
    "save_spec",
]
