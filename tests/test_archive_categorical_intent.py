"""Presentation never mutates raw identities, condition membership, or statistics."""
from copy import deepcopy
import pytest
from sciplot_core.plot_engine.categorical_intent import categorical_change, categorical_edit_targets
from sciplot_core.project_lifecycle.errors import EngineError


def _bars():
    groups = [{"dataset_id": f"data:{i}", "condition": condition, "sample": sample, "n": 3,
               "mean": 7.0, "sample_sd": 2.0} for i, (sample, condition) in
              enumerate((("A", "wet"), ("A", "dry"), ("B", "wet"), ("B", "dry")))]
    doc = {"scientific": {"provenance": {"managed": {"rule_id": "categorical_replicates"},
                                        "replicate_evidence": {"groups": groups}}}}
    layers = [{"dataset_id": g["dataset_id"], "label": g["condition"], "legend": {"visible": i < 2, "label": g["condition"]},
               "marks": [{"style": {"fill_color": "#123456"}}, {"style": {}}]}
              for i, g in enumerate(groups)]
    view = {"layers": layers, "axes": [{"tick_labels": ["Alpha", "Beta"]}]}
    return doc, {"id": "figure:main", "views": [view], "guides": [{"visible": True, "location": "top-left", "columns": 1}]}


def test_condition_styles_and_aliases_apply_to_every_member_with_exact_science():
    doc, spec = _bars()
    science = deepcopy(doc)
    before, after = categorical_change(doc, spec, "figure:main", {"category_aliases": {"A": "Control"},
          "series_styles": {"condition:wet": {"color": "#102030", "label": "Wet state"}}, "legend": {"columns": 2}})
    assert doc == science
    assert before["category_aliases"] == {"A": "Alpha", "B": "Beta"}
    assert after == categorical_edit_targets(doc, spec)["figure:main"]["current"]
    assert [l["marks"][0]["style"]["fill_color"] for l in spec["views"][0]["layers"]] == ["#102030", "#123456"] * 2
    assert [l["legend"]["label"] for l in spec["views"][0]["layers"]] == ["Wet state","dry"] * 2


@pytest.mark.parametrize("delta", [
    {"series_styles": {"condition:wet": {"marker": "triangle"}}},
    {"category_aliases": {"Alpha": "Edited"}},
    {"category_aliases": {"A": "Beta"}},
    {"series_styles": {"condition:wet": {"label": "dry"}}},
])
def test_reject_unsupported_or_ambiguous_display_binding(delta):
    doc, spec = _bars()
    with pytest.raises(EngineError):
        categorical_change(doc, spec, spec["id"], delta)
