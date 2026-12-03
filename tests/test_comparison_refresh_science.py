"""Focused rules separate new corrected provenance from unchanged measurements."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_comparison_refresh import (
    _literal_retest, _numerical, _verify_same_acquisitions,
)


def _receipt():
    reads = {side: [{"source_sha256": "a"*64,"sheet": side,"header_row":0,
                     "run_column":3,"record_column":4,"record_kind":"timestamp","protocol_column":6}]
             for side in ("reference","observed")}
    owners = {side: {"run_id":side,"record_kind":"timestamp","record":f"2026-12-03T0{i}:00:00Z",
                     "protocol_id":"same literal instrument method",
                     "regions":[{**reads[side][0],"measured_cell_count":5}]}
              for i,side in enumerate(reads)}
    return {"acquisition":reads,"acquisition_independence":owners}


def test_corrected_sha_cannot_inherit_old_run_proof_or_change_unchanged_operand_region():
    previous=_receipt()
    before={side: SimpleNamespace(scientific_hash=side) for side in ("reference","observed")}
    after={**before,"observed":SimpleNamespace(scientific_hash="corrected")}
    with pytest.raises(EngineError) as missing:
        _literal_retest(previous,after,before,{})
    assert missing.value.repair["comparison_reason"] == "new_acquisition_selection_required"
    attest=deepcopy(previous)
    attest["acquisition"]["observed"][0]["source_sha256"]="b"*64
    attest["acquisition_independence"]["observed"]["regions"][0]["source_sha256"]="b"*64
    assert _literal_retest(previous,after,before,attest) == attest["acquisition"]
    _verify_same_acquisitions(previous,attest,before,after)

    different_run=deepcopy(attest)
    different_run["acquisition_independence"]["observed"]["run_id"]="unrelated run"
    with pytest.raises(EngineError) as run:
        _verify_same_acquisitions(previous,different_run,before,after)
    assert run.value.repair["comparison_reason"] == "acquisition_identity_changed"

    wrong_reference=deepcopy(attest)
    wrong_reference["acquisition_independence"]["reference"]["regions"][0]["measured_cell_count"]=4
    with pytest.raises(EngineError) as footprint:
        _verify_same_acquisitions(previous,wrong_reference,before,after)
    assert footprint.value.repair["comparison_reason"] == "unchanged_operand_footprint_changed"


def test_numerical_equality_does_not_substitute_for_raw_provenance_or_ignore_group_statistic():
    left={"mean":19.75,"sd":.2,"n":3,"cells":["r0"]}
    right={"mean":21.0,"sd":.7,"n":4,"cells":["r1"]}
    group={"sample":"S01","condition":"Dry","reference":left,"observed":right,"delta":1.25}
    prior={"kind":"grouped","axes":{},"counts":{"matched":2},"pairs":[group,{**group,"sample":"S02"}],
           "unmatched":{"reference":[],"observed":[]}}
    revised=deepcopy(prior)
    revised["pairs"].reverse()
    revised["pairs"][0]["reference"]["cells"]=["new physical sha/row"]
    assert _numerical(prior)==_numerical(revised)
    revised["pairs"][0]["observed"]["sd"]+=.1
    assert _numerical(prior)!=_numerical(revised)
