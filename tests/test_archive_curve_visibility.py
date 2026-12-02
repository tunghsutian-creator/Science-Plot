"""Visibility, bounds and ticks share the native-bound FigureSpec, not the source."""

from contextlib import closing
import json
from typing import Any

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
from sciplot_core.plot_engine.curve_visibility import SERIES_VISIBLE, series_visibility_targets
from sciplot_core.plot_engine.managed_state import resolved_ir
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_engine.typed_intent import compile_intent, validate_intent
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_store.runtime import project_runtime


def _physical_display(ir: dict[str, Any]) -> dict[str, dict[str, Any]]:
    # Only project already resolved IR. The existing current-view and legend
    # owners decide geometry, numeric endpoints, ticks, and effective entries.
    return {
        "layers": {layer["id"]: layer.get("visible", True)
                   for view in ir["views"] for layer in view["layers"]},
        "domains": {scale["id"]: scale["domain"] for scale in ir["scales"]},
        "ticks": {axis["id"]: axis["ticks"] for view in ir["views"] for axis in view["axes"]},
        "legends": {
            guide["id"]: {"location": guide["location"], "columns": guide["columns"],
                          "entries": [{key: entry[key] for key in ("layer_id", "label")}
                                      for entry in guide["entries"]] if guide["visible"] else []}
            for guide in ir["guides"]
        },
    }


def series_visibility_effects(before_ir: dict[str, Any], after_ir: dict[str, Any]) -> dict[str, Any]:
    """Project display effects from the exact native-approved pair, never raw data."""
    before, after = _physical_display(before_ir), _physical_display(after_ir)
    return {kind: {key: {"before": known[key], "after": value}
                   for key, value in after[kind].items() if value != known[key]}
            for kind, known in before.items()}


def _archive(tmp_path, capsys, count):
    archive = tmp_path / "Current measured display.sciplot"
    parameters = ["task", "create", "--x", "time", "--y", "force", "--project-file", str(archive)]
    files = []
    for index in range(count):
        path = tmp_path / f"measured-{index:02}.csv"
        label = f"Run {index:02}"
        x = 500 if index == count - 1 else 0
        y = 300 if index == count - 1 else index + 1
        path.write_text(f"Time,Force\ns,N\n{label},{label}\n{x},{y}\n{x+2},{y+3}\n{x+2},\n{x+3},{y+4}\n")
        parameters += ["--source", str(path)]
        files.append(path)
    assert main([*parameters, "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "complete", result
    for item in files:
        item.unlink()
    return archive, result["result"]["plot_id"]


def _edit(document, *edits):
    body = {"mode": "plan", "plot_id": document["plot_id"], "base_revision": document["revision"],
            "idempotency_key": "visibility-fixture"}
    edits = [{"target_id": target, "property": prop, "value": value} for target, prop, value in edits]
    return validate_intent({**body, **(edits[0] if len(edits) == 1 else {"edits": edits})}, standalone=True)


@pytest.mark.focused
@pytest.mark.parametrize("count", [3, 9], ids=["small", "scale"])
def test_exact_standalone_visibility_reprojects_or_preserves_current_axes(tmp_path, capsys, monkeypatch, count):
    archive, plot = _archive(tmp_path, capsys, count)
    initial_sha, inode = file_sha256(archive), archive.stat().st_ino

    def unexpected(*_args, **_kwargs):
        pytest.fail("Pure visibility preparation must reuse the already sealed figure, without a native subprocess.")

    monkeypatch.setattr("sciplot_core.native_process.session.PersistentWorker._start", unexpected)

    with project_file_figure(archive, plot) as (session, owner, document):
        root = owner.attachment.root
        old = figure_spec(document)
        [view] = old["views"]
        selected = next(layer["id"] for layer in view["layers"] if layer["label"] == f"Run {count-1:02}")
        targets = series_visibility_targets(document, old)
        assert len(targets) == count and all(item == {"visible": True, "view_id": view["id"]} for item in targets.values())
        axis = next(item for item in view["axes"] if item["scale_id"] == "scale:y")

        def prepare(current, *edits):
            typed = _edit(current, *edits)
            patch, plan = compile_intent(current, typed, reviewed_ordinary_appearance=True)
            expected = "scientific" if any(prop == "scale.domain" for _, prop, _ in edits) else "presentation"
            assert plan["effective_risk"] == expected
            candidate, changes, _, execute = prepare_current_update(root, current, patch)
            assert not execute and candidate["scientific_hash"] == document["scientific_hash"]
            return candidate, changes

        with project_runtime(session.store), repository_scope(owner, capabilities=COMPATIBILITY_CAPABILITIES), owner.query_scope(root):
            hide = (selected, SERIES_VISIBLE, False)
            before = resolved_ir(root, document)
            hidden, _ = prepare(document, hide)
            projected = resolved_ir(root, hidden)
            assert before["datasets"] == projected["datasets"]
            assert series_visibility_targets(hidden, figure_spec(hidden))[selected]["visible"] is False
            show = (selected, SERIES_VISIBLE, True)
            reactivated, _ = prepare(hidden, show)
            restored = resolved_ir(root, reactivated)
            # Saving an explicit True records presentation intent. The initial
            # view may have omitted True. Compare the actual geometry/data.
            assert all(not effects for effects in series_visibility_effects(before, restored).values())
            assert before["datasets"] == restored["datasets"]
            assert [[layer["marks"] for layer in view["layers"]] for view in before["views"]] == [
                [layer["marks"] for layer in view["layers"]] for view in restored["views"]]
            assert before["layout"] == restored["layout"]

            effects = series_visibility_effects(before, projected)
            assert effects["layers"] == {selected: {"before": True, "after": False}}
            for scale in ("scale:x", "scale:y"):
                bounds = effects["domains"][scale]
                assert bounds["after"][-1] < bounds["before"][-1]
            assert effects["ticks"][axis["id"]]["before"] != effects["ticks"][axis["id"]]["after"]
            assert any(selected in {item["layer_id"] for item in change["before"]["entries"]}
                       and selected not in {item["layer_id"] for item in change["after"]["entries"]}
                       for change in effects["legends"].values())

            original_y = next(item["domain"] for item in old["scales"] if item["id"] == "scale:y")
            pinned, _ = prepare(document, ("scale:y", "scale.domain", original_y))
            fixed_ticks, _ = prepare(pinned, (axis["id"], "axis.ticks", original_y))
            fixed_hidden, _ = prepare(fixed_ticks, hide)
            fixed = series_visibility_effects(resolved_ir(root, fixed_ticks), resolved_ir(root, fixed_hidden))
            assert "scale:y" not in fixed["domains"] and axis["id"] not in fixed["ticks"]
            assert fixed["layers"][selected]["after"] is False

            manual, _ = prepare(document, (axis["id"], "axis.ticks", original_y))
            with pytest.raises(DocumentError) as manual_refusal:
                prepare(manual, hide)
            assert manual_refusal.value.reason_code == "figure_fixed_ticks_domain_conflict"
            revised, _ = prepare(manual, hide, (axis["id"], "axis.ticks", {"mode": "automatic"}))
            assert next(item for item in figure_spec(revised)["views"][0]["axes"]
                        if item["id"] == axis["id"])["ticks_mode"] == "automatic"

            with pytest.raises(EngineError, match="At least one source curve"):
                prepare(document, *((target, SERIES_VISIBLE, False) for target in targets))
            with pytest.raises(EngineError) as unknown:
                prepare(document, ("axis:x", SERIES_VISIBLE, False))
            assert unknown.value.reason_code == "plot_intent_unknown_target"
            with pytest.raises(DocumentError) as bad_type:
                _edit(document, (selected, SERIES_VISIBLE, "false"))
            assert bad_type.value.reason_code == "plot_intent_invalid"

    with closing(PlotService()) as service:
        summary = service.open(archive, plot)
        assert summary["edit_targets"][selected]["series_visibility"] == targets[selected]
        assert SERIES_VISIBLE in summary["edit_targets"][selected]["properties"]
        trace = service.open(archive, plot, description={"scope": "curve_trace", "target": selected,
            "expected_project_id": summary["project_id"], "expected_revision": summary["revision_token"],
            "point_start": 0, "point_end": 4})
        assert trace["point_count"] == 4 and trace["points"][2]["original"]["y"]["value"] is None
        assert trace["points"][1]["original"]["x"]["value"] == trace["points"][2]["original"]["x"]["value"]
    assert file_sha256(archive) == initial_sha and archive.stat().st_ino == inode
