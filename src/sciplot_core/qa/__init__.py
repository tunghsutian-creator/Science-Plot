"""Publication QA API and first-party compatibility facade."""

from __future__ import annotations

from sciplot_core.qa.pdf_text import (  # noqa: F401
    _span_text_role,
)
from sciplot_core.qa.audit_support import (  # noqa: F401
    _check,
    _run_veusz_audit,
)
from sciplot_core.qa.semantic_labels import (  # noqa: F401
    _normalized_label,
)
from sciplot_core.qa.run import (  # noqa: F401
    run_qa,
)
