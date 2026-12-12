"""Study-model API and first-party compatibility facade."""

from __future__ import annotations

from sciplot_core.study_model.experiment_plans import (  # noqa: F401
    STUDY_MODEL_KIND,
    STUDY_MODEL_VERSION,
    REPLICATE_MODES,
)
from sciplot_core.study_model.recommendations import (  # noqa: F401
    normalize_replicate_mode,
    _token,
    experiment_recommendation_payload,
)
from sciplot_core.study_model.normalization import (  # noqa: F401
    normalize_study_model,
    build_study_model,
)
from sciplot_core.study_model.request_sync import (  # noqa: F401
    study_model_from_request,
    sync_study_model_samples,
)
from sciplot_core.study_model.run_artifacts import (  # noqa: F401
    attach_run_artifacts_to_study_model,
)
from sciplot_core.study_model.package_contract import (  # noqa: F401
    build_output_package_contract,
    verify_output_package_contract,
)

__all__ = [
    "REPLICATE_MODES",
    "STUDY_MODEL_KIND",
    "STUDY_MODEL_VERSION",
    "attach_run_artifacts_to_study_model",
    "build_output_package_contract",
    "verify_output_package_contract",
    "build_study_model",
    "experiment_recommendation_payload",
    "normalize_replicate_mode",
    "normalize_study_model",
    "study_model_from_request",
    "sync_study_model_samples",
]
