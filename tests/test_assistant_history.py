"""Read synthetic historical records emitted by the former 9d62f760 writer."""
import json
from pathlib import Path

import pytest

from sciplot_core.assistant_history.facts import ProviderFacts
from sciplot_core.assistant_history import read_assistant_history, validate_assistant_history_event


FIXTURE = Path(__file__).with_name("assistant_history_fixtures") / "legacy.jsonl"


def _event(status):
    return next(row for row in map(json.loads, FIXTURE.read_text().splitlines()) if row["status"] == status)


@pytest.mark.parametrize('status', [
    'proposal_ready', 'apply_started', 'applied', 'applied_unverified', 'rejected',
    'cancelled', 'needs_human_confirmation', 'needs_rule_repair', 'failed',
])
def test_history_retains_observed_facts_through_each_terminal_and_edit_state(status, tmp_path):
    event = _event(status)
    assert event["disclosure"] == "properties"
    facts = event["provider_facts"]
    assert facts["response_id"] == "resp_external_123" and facts["response_id"] != event["response_id"]
    assert facts["usage"] == {"input_tokens": 17, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 2}}
    path = tmp_path / "history.jsonl"
    path.write_text(json.dumps(event) + "\n")
    before = path.read_bytes()
    assert read_assistant_history(path) == [event]
    assert path.read_bytes() == before
    assert all(key not in before for key in (b'"api_key"', b'"visual_preview"', b'"understanding"', b'offline GUI'))


def test_legacy_history_is_unchanged_and_optional_fields_are_not_synthesized(tmp_path):
    original = FIXTURE.read_bytes()
    events = read_assistant_history(FIXTURE)
    assert len(events) == 10
    assert events == list(map(json.loads, original.splitlines()))
    submitted = events[-1]
    assert submitted["status"] == "submitted"
    assert "disclosure" not in submitted and "provider_facts" not in submitted
    assert FIXTURE.read_bytes() == original


@pytest.mark.parametrize('bad', ['disclosure', 'secret', 'submitted_facts'])
def test_history_uses_shared_facts_validation_and_refuses_new_invalid_fields(bad):
    event = _event("submitted")
    if bad == 'disclosure':
        event['disclosure'] = 'infer-from-prompt'
    else:
        event['provider_facts'] = _event('applied')['provider_facts']
        if bad == 'secret':
            event['provider_facts']['api_key'] = 'not-a-history-field'
    with pytest.raises(ValueError):
        validate_assistant_history_event(event)


@pytest.mark.parametrize('usage_status', ['not_reported', 'not_observed', 'invalid'])
def test_unknown_usage_is_not_persisted_as_zero(usage_status):
    facts = ProviderFacts.from_values(usage_status=usage_status)
    event = _event('failed')
    event['provider_facts'] = facts.to_dict()
    validate_assistant_history_event(event)
    assert event['provider_facts']['usage'] is None
    assert event['provider_facts']['usage_status'] == usage_status
