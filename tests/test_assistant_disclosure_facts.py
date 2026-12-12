"""The historical usage reader retains the original field validation."""
from copy import deepcopy
from uuid import UUID

import pytest

from sciplot_core.assistant_history.facts import ProviderFacts


_EXTERNAL_ID = "resp_external.not-a-local-uuid"
_USAGE = {
    "input_tokens": 19,
    "output_tokens": 7,
    "total_tokens": 26,
    "input_tokens_details": {"cached_tokens": 3},
    "output_tokens_details": {"reasoning_tokens": 2},
}


def test_provider_facts_are_detached_and_external_identity_remains_external():
    supplied = deepcopy(_USAGE)
    facts = ProviderFacts.from_values(response_id=_EXTERNAL_ID, model="observed-model",
                                     usage=supplied, usage_status="reported", terminal_status="completed")
    expected = {"response_id": _EXTERNAL_ID, "model": "observed-model", "usage": _USAGE,
                "usage_status": "reported", "terminal_status": "completed"}
    assert facts.to_dict() == expected
    assert ProviderFacts.from_dict(facts.to_dict()) == facts
    supplied["input_tokens_details"]["cached_tokens"] = 999
    exported = facts.to_dict()
    exported["usage"]["output_tokens"] = 999
    observed = facts.usage
    observed["input_tokens"] = 999
    assert facts.to_dict() == expected
    with pytest.raises((AttributeError, TypeError)):
        facts.model = "mutated"
    with pytest.raises(ValueError):
        UUID(facts.response_id)
    with pytest.raises(ValueError):
        ProviderFacts.from_dict({**facts.to_dict(), "prompt": "never metadata"})


@pytest.mark.parametrize("usage,status", [
    (None, "not_reported"), ({"input_tokens": 13}, "reported"),
    ({"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}, "reported"),
    ({"input_tokens": 9, "output_tokens": 2, "total_tokens": 50}, "reported"),
    ({"input_tokens": True}, "invalid"), ({"input_tokens": -1}, "invalid"),
    ({"input_tokens": "19"}, "invalid"), ({"unknown": "prompt-or-image"}, "invalid"),
    ({"input_tokens_details": {"cached_tokens": -1}}, "invalid"),
], ids=["missing", "partial", "reported-zero", "reported-total", "boolean", "negative", "string", "unknown-string", "nested-negative"])
def test_usage_preserves_only_observed_counts_without_inventing_zero(usage, status):
    if status == "invalid":
        with pytest.raises(ValueError):
            ProviderFacts.from_values(response_id=_EXTERNAL_ID, model="observed-model",
                usage=usage, usage_status="reported", terminal_status="completed")
        return
    facts = ProviderFacts.from_values(response_id=_EXTERNAL_ID, model="observed-model",
                                     usage=usage, usage_status=status, terminal_status="completed")
    assert facts.usage_status == status
    assert facts.usage == (usage if status == "reported" else None)
    assert facts.response_id == _EXTERNAL_ID and facts.model == "observed-model"
