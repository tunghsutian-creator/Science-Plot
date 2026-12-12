"""Public declarative data-mapping contract API."""

from __future__ import annotations

from sciplot_core.mapping_contract.constants import (  # noqa: F401
    DATA_MAPPING_PROPOSAL_KIND,
    DATA_MAPPING_PROPOSAL_VERSION,
    DATA_MAPPING_CONFIRMATION_KIND,
    DATA_MAPPING_CONFIRMATION_LEGACY_VERSION,
    DATA_MAPPING_CONFIRMATION_VERSION,
    DECLARATIVE_TRANSFORMATIONS,
    DATA_COLUMN_ROLES,
    DATA_MAPPING_REQUEST_PATCH_KEYS,
)
from sciplot_core.mapping_contract.values import (  # noqa: F401
    _now,
    _timestamp,
    _sha256,
)
from sciplot_core.mapping_contract.source_reference import (  # noqa: F401
    DataSourceReference,
)
from sciplot_core.mapping_contract.column_mapping import (  # noqa: F401
    DataColumnMapping,
)
from sciplot_core.mapping_contract.transformation import (  # noqa: F401
    DeclarativeTransformation,
)
from sciplot_core.mapping_contract.proposal import (  # noqa: F401
    DataMappingProposal,
)
from sciplot_core.mapping_contract.confirmation import (  # noqa: F401
    LegacyDataMappingConfirmation,
    DataMappingConfirmation,
)

__all__ = [
    "DATA_COLUMN_ROLES",
    "DATA_MAPPING_CONFIRMATION_KIND",
    "DATA_MAPPING_CONFIRMATION_LEGACY_VERSION",
    "DATA_MAPPING_CONFIRMATION_VERSION",
    "DATA_MAPPING_PROPOSAL_KIND",
    "DATA_MAPPING_PROPOSAL_VERSION",
    "DATA_MAPPING_REQUEST_PATCH_KEYS",
    "DECLARATIVE_TRANSFORMATIONS",
    "DataColumnMapping",
    "DataMappingConfirmation",
    "DataMappingProposal",
    "DataSourceReference",
    "DeclarativeTransformation",
    "LegacyDataMappingConfirmation",
]
