"""Bounded assistant provider contract API and compatibility facade."""

from __future__ import annotations

from sciplot_core.assistant_provider.contracts import (  # noqa: F401
    ASSISTANT_PROVIDER_DESCRIPTOR_KIND,
    ASSISTANT_PROVIDER_DESCRIPTOR_VERSION,
    ASSISTANT_REQUEST_KIND,
    ASSISTANT_REQUEST_VERSION,
    ASSISTANT_PROGRESS_KIND,
    ASSISTANT_PROGRESS_VERSION,
    ASSISTANT_RESPONSE_KIND,
    ASSISTANT_RESPONSE_VERSION,
    ASSISTANT_PROPOSAL_KINDS,
    ASSISTANT_PROVIDER_CAPABILITIES,
    ASSISTANT_PROGRESS_STAGES,
    ASSISTANT_RESPONSE_STATUSES,
    ASSISTANT_CONTEXT_KIND,
    ASSISTANT_CONTEXT_VERSION,
    ASSISTANT_CONTEXT_COMPATIBLE_VERSIONS,
    ASSISTANT_DATA_POLICY,
    ASSISTANT_VISUAL_PREVIEW_MAX_BYTES,
    ASSISTANT_EDITABLE_FIELD_EDITORS,
    ASSISTANT_MAX_INTENT_LENGTH,
)
from sciplot_core.assistant_provider.text_validation import (  # noqa: F401
    _now,
    _timestamp,
    _sha256,
    canonical_payload_sha256,
)
from sciplot_core.assistant_provider.descriptor import (  # noqa: F401
    AssistantProviderDescriptor,
)
from sciplot_core.assistant_provider.request import (  # noqa: F401
    AssistantRequest,
)
from sciplot_core.assistant_provider.progress import (  # noqa: F401
    AssistantProgressEvent,
)
from sciplot_core.assistant_provider.response import (  # noqa: F401
    AssistantResponse,
)
from sciplot_core.assistant_provider.provider import (  # noqa: F401
    AssistantProviderFailure,
    AssistantCancelled,
    AssistantCancellationToken,
    AssistantProgressCallback,
    AssistantProvider,
)
from sciplot_core.assistant_provider.facts import ProviderFacts
from sciplot_core.assistant_provider.disclosure import require_disclosure_support

__all__ = [
    "ASSISTANT_CONTEXT_KIND",
    "ASSISTANT_CONTEXT_VERSION",
    "ASSISTANT_DATA_POLICY",
    "ASSISTANT_MAX_INTENT_LENGTH",
    "ASSISTANT_PROGRESS_STAGES",
    "ASSISTANT_PROPOSAL_KINDS",
    "ASSISTANT_PROVIDER_CAPABILITIES",
    "ASSISTANT_RESPONSE_STATUSES",
    "ASSISTANT_VISUAL_PREVIEW_MAX_BYTES",
    "AssistantCancellationToken",
    "AssistantCancelled",
    "AssistantProgressCallback",
    "AssistantProgressEvent",
    "AssistantProvider",
    "AssistantProviderFailure",
    "ProviderFacts",
    "require_disclosure_support",
    "AssistantProviderDescriptor",
    "AssistantRequest",
    "AssistantResponse",
    "canonical_payload_sha256",
]
