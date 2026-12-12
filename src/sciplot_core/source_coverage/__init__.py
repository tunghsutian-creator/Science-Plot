"""Public audit operations. File readers do not initialize scientific audits."""

import subprocess as subprocess
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .evaluate import evaluate_mapping_source_coverage
    from .verify import verify_rendered_mapping_source_coverage


def __getattr__(name: str) -> Any:
    if name == "evaluate_mapping_source_coverage":
        from .evaluate import evaluate_mapping_source_coverage

        return evaluate_mapping_source_coverage
    if name == "verify_rendered_mapping_source_coverage":
        from .verify import verify_rendered_mapping_source_coverage

        return verify_rendered_mapping_source_coverage
    raise AttributeError(name)


__all__ = ["evaluate_mapping_source_coverage", "verify_rendered_mapping_source_coverage"]
