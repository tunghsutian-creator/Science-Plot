"""OpenAI Responses assistant provider API and compatibility facade."""

from __future__ import annotations

from sciplot_core.openai_provider.contracts import (  # noqa: F401
    DEFAULT_OPENAI_MODEL,
    DEFAULT_OPENAI_BASE_URL,
    OPENAI_PROVIDER_ID,
    OPENAI_REASONING_EFFORTS,
    OPENAI_ASSISTANT_OUTPUT_SCHEMA,
)
from sciplot_core.openai_provider.errors import (  # noqa: F401
    OpenAIProviderError,
)
from sciplot_core.openai_provider.config import (  # noqa: F401
    OpenAIResponsesConfig,
)
from sciplot_core.openai_provider.provider import (  # noqa: F401
    OpenAIResponsesProvider,
    load_openai_provider_from_environment,
)

__all__ = [
    "DEFAULT_OPENAI_BASE_URL",
    "DEFAULT_OPENAI_MODEL",
    "OPENAI_ASSISTANT_OUTPUT_SCHEMA",
    "OPENAI_PROVIDER_ID",
    "OpenAIProviderError",
    "OpenAIResponsesConfig",
    "OpenAIResponsesProvider",
    "load_openai_provider_from_environment",
]
