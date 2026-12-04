"""A real editable issue authorizes original fields, not the child's claims."""

from contextlib import closing
from pathlib import Path

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_handoff_scope import handoff_scope
from sciplot_core.project_lifecycle.project_file_handoff_return import resolve_handoff_return
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session, saved_project_file_figure
from sciplot_core.project_lifecycle.project_file_transfer_contract import parse_request
from sciplot_core.project_lifecycle.project_file_transfer_selection import select_donors
from test_measured_peak_native import _original_plot


def _head(path: Path):
    with project_file_read_session(path, logical=True) as session:
        _, document = saved_project_file_figure(session, None, logical=True)
        return session.project_id, session.opened_generation, RevisionToken.of(document).to_payload()


def _label(path, axis, value, key):
    project, _, token = _head(path)
    with closing(PlotService()) as service:
        prepared = service.intent(path, {"mode": "plan", "plot_id": token["plot_id"],
            "base_revision": token["revision"], "idempotency_key": key, "expected_project_id": project,
            "expected_revision": token, "target_id": "axis:"+axis, "property": "axis.label", "value": value})
        return service.intent(path, prepared["apply_request"])["revision_token"]


@pytest.mark.comprehensive
def test_original_scope_observes_real_typed_values_without_return_side_effects(tmp_path):
    archive, *_ = _original_plot(tmp_path, descending=False)
    parent, generation, base = _head(archive)
    child = tmp_path / "Issued copy.sciplot"
    plan = handoff_scope(archive, {"mode": "plan", "output_file": str(child), "expected_project_id": parent,
        "expected_generation": generation, "selection": {"revisions": [base]},
        "allowed_edits": [{"kind": "appearance","plot_id":base["plot_id"],"property":"axis.label","target_id":"axis:x"}]})
    grant = handoff_scope(archive, plan["apply_request"])
    assert grant["status"] == "saved"
    _label(child,"x","Explicit measured thermal history","child-authorized")
    incoming = _label(child,"y","Independently edited heat flow","child-ungranted")
    token = _label(archive,"x","Parent retained same-axis edit","parent-local")
    child = child.rename(tmp_path / "Relocated copy.sciplot")
    _, generation, _ = _head(archive)
    originals = {path: (file_sha256(path),path.stat().st_ino) for path in (archive,child)}
    sender = grant["child_project_id"]
    edits = [{"property":"axis.label","target_id":"axis:x","value":"Explicit measured thermal history"},
             {"property":"axis.label","target_id":"axis:y","value":"Independently edited heat flow"}]
    returns = [{"handoff_id":grant["handoff_id"],"donor_project_id":sender,
                "donor_revision":incoming,"recipient_revision":token,"edits":edits}]
    req = {"version": 4, "transfer_key": "review-return-scope", "recipient": str(archive), "expected_project_id":parent,"expected_generation":generation,
           "include_whole_originals":True,"donors":[{"project_file":str(child),"expected_project_id":sender,
              "items":[{"kind":"figure","policy":"current","plot_id":incoming["plot_id"],
                        "expected_revision":incoming,"label":"Edited-publication-curve"}]}],
           "returns":returns,"resolutions":[],"page_rebinds":[]}

    def assess(req):
        req = parse_request(req)
        with project_file_read_session(archive,logical=True) as session, select_donors(req,seal_only=True) as donors:
            return resolve_handoff_return(session,req,donors)

    paused = assess(req)
    assert paused.unresolved
    x,y = paused.comparisons
    assert x["status"] == "conflict" and x["reason"] == "overlapping_field"
    assert x["current"] == "Parent retained same-axis edit" and x["proposed"] == edits[0]["value"]
    assert y["status"] == "unsupported" and y["reason"] == "outside_original_grant"
    assert x["can_take_return"] is True and y["can_take_return"] is False
    assert paused.report == {"comparisons": [x, y], "impact": paused.impact}
    assert not paused.decisions
    claimed = assess({**req,"returns":[{**returns[0],"edits":[{**edits[0],"value":"Invented by user, not child"}]}]})
    assert claimed.comparisons[0]["reason"] == "not_saved_on_branch" and not claimed.decisions
    assert claimed.comparisons[0]["can_take_return"] is False
    with pytest.raises(EngineError, match="cannot be overridden"):
        assess({**req, "resolutions":[{"conflict_id":y["id"],"choice":"take_return"}]})
    resolved = assess({**req,"resolutions":[{"conflict_id":x["id"],"choice":"take_return"},
                                      {"conflict_id":y["id"],"choice":"set_aside"}]})
    assert not resolved.unresolved
    assert resolved.decisions[0].edits == (edits[0],) and resolved.decisions[0].science is None
    assert {path: (file_sha256(path),path.stat().st_ino) for path in originals} == originals
