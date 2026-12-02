"""One exact donor recipe, no sidecar, and no display-label matching."""

from copy import deepcopy
import json

import pytest

from sciplot_core.project_lifecycle.context import digest
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_style_recipe import resolve_style_recipe


def test_style_recipe_roles_and_sample_ids_are_exact(monkeypatch):
    from sciplot_core.project_lifecycle import project_file_style_recipe as owner

    def style(sample, layer_id, *, role="measurement", color="#112233", with_marker=True):
        return {"sample": sample, "layer_id": layer_id, "role": role,
                "properties": {"style.line.color": color, **({"style.point.marker": "diamond"} if with_marker else {})}}

    recipe = {"kind": "sciplot_archive_style_recipe", "version": 1, "project_id": "project-id",
              "donor": {"revision_token": {"plot_id": "plot:donor", "authority": "managed", "revision": 0,
                        "scientific_hash": "a" * 64, "presentation_hash": "b" * 64}, "saved_revision": False},
              "styles": [style("01", "donor:1"), style("1", "donor:2", color="#774422"),
                         style("E2", "donor:3", role="storage")]}

    def add_fingerprint(value):
        return {**value, "fingerprint": digest(value)}

    recipe_sealed = add_fingerprint(recipe)
    monkeypatch.setattr(owner, "_style_entries", lambda _: {
        item["layer_id"]: item for item in [
            style("1", "target:1", color="#222222", with_marker=False), style("01", "target:2", color="#333333"),
            style("E2", "target:3", color="#222222"), style("E02", "target:4")]})

    with pytest.raises(EngineError) as missing:
        resolve_style_recipe({}, recipe_sealed)
    assert missing.value.reason_code == "style_recipe_sample_missing"
    result = resolve_style_recipe({}, recipe_sealed, unmatched="skip")
    assert [(row["sample"], row["donor_layer_id"], row["target_layer_id"]) for row in result["matches"]] == [
        ("1", "donor:2", "target:1"), ("01", "donor:1", "target:2")]
    assert result["matches"][0]["unavailable_properties"] == ["style.point.marker"]
    assert result["edits"] == [{"target_id": "target:1", "property": "style.line.color", "value": "#774422"},
                               {"target_id": "target:2", "property": "style.line.color", "value": "#112233"}]
    assert [row["sample"] for row in result["skipped"]] == ["E2", "E02"]

    scope = [{"donor_layer_id": "donor:3", "target_layer_id": "target:3"}]
    scoped = resolve_style_recipe({}, recipe_sealed, selection=scope)
    assert scoped["matches"][0]["role"] == "storage"
    assert {row["reason"] for row in scoped["skipped"]} == {"not_selected"}
    with pytest.raises(EngineError) as alias:
        resolve_style_recipe({}, recipe_sealed, selection=[{**scope[0], "target_layer_id": "target:4"}], unmatched="skip")
    assert alias.value.reason_code == "style_recipe_pair_conflict"

    changed = deepcopy(recipe_sealed)
    changed["styles"][0]["properties"]["style.line.color"] = "#334455"
    with pytest.raises(EngineError) as fingerprint:
        resolve_style_recipe({}, changed)
    assert fingerprint.value.reason_code == "style_recipe_changed"
    duplicate = {**recipe, "styles": [*recipe["styles"], style("01", "donor:4")]}
    with pytest.raises(EngineError) as ambiguity:
        resolve_style_recipe({}, add_fingerprint(duplicate), unmatched="skip")
    assert ambiguity.value.reason_code == "style_recipe_ambiguous"


@pytest.mark.comprehensive
def test_archive_donor_style_cli_and_daily_mcp_read_the_same_offline_recipe(tmp_path, capfd):
    import anyio
    from mcp import Client
    from test_mcp_stdio import _parameters

    from sciplot_core.cli import main
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

    def cli(*argv, expected=0):
        status = main([*map(str, argv), "--json"])
        captured = capfd.readouterr()
        assert status == expected, captured.out + captured.err
        return json.loads(captured.out)

    def json_file(name, value):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(value))
        return path

    archive = tmp_path / "Sample figure set.sciplot"
    dsc = tmp_path / "cooling.csv"
    dsc.write_text("Temperature,Heat Flow,Temperature,Heat Flow,Temperature,Heat Flow\nC,W/g,C,W/g,C,W/g\n"
                   "E0,E0,E2,E2,E3,E3\n20,-0.2,20,-0.1,20,0.05\n35,0.1,35,0.12,35,0.15\n50,-0.1,50,-0.15,50,-0.17\n")
    ftir = tmp_path / "ftir.csv"
    ftir.write_text("Wavenumber,Absorbance,Wavenumber,Absorbance,Wavenumber,Absorbance\ncm^-1,a.u.,cm^-1,a.u.,cm^-1,a.u.\n"
                    "E3,E3,E0,E0,E2,E2\n3800,0.2,3800,0.1,3800,0.15\n2800,0.85,2800,0.55,2800,0.65\n1500,0.32,1500,0.28,1500,0.30\n")
    donor = cli("task", "create", dsc, "--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow",
                "--project-file", archive, "--task-dir", tmp_path / "DSC", "--full")["result"]
    target = cli("task", "create", ftir, "--rule", "ftir_spectrum", "--x", "wavenumber", "--x-direction", "descending",
                 "--y", "absorbance", "--append-to", archive, "--expected-generation", donor["generation"],
                 "--task-dir", tmp_path / "FTIR", "--full")["result"]
    donor_id, project_id = donor["plot_id"], donor["project_id"]
    target_id = target["plot_id"]
    assert target["project_id"] == project_id

    raw0 = archive.read_bytes()
    token0 = json_file("donor-r0", donor["revision_token"])
    base_flags = ["--project-id", project_id, "--revision-token", token0]
    captured = cli("project", "style-capture", archive, *base_flags)
    frozen = cli("project", "style-capture", archive, *base_flags, "--saved-revision")
    assert [row["sample"] for row in frozen["styles"]] == ["E0", "E2", "E3"]
    assert set(frozen["styles"][0]["properties"]) == {
        "style.line.color", "style.line.width_pt", "style.point.color", "style.point.marker"}
    assert archive.read_bytes() == raw0 and str(tmp_path) not in json.dumps(frozen)

    # A display-only series alias cannot alter B's source-authoritative sample.
    layer0 = frozen["styles"][0]["layer_id"]
    edit = json_file("rename", {"mode": "plan", "plot_id": donor_id, "base_revision": 0,
                        "idempotency_key": "visible-alias-only", "property": "series.display_label",
                        "target_id": layer0, "value": "Not the sample name"})
    preview = cli("plot", "intent", archive, "--request", edit, "--direct")
    edit.write_text(json.dumps(preview["apply_request"]))
    newer = cli("plot", "intent", archive, "--request", edit, "--direct")
    assert newer["saved"] and newer["revision"] == 1 and newer["scientific_hash"] == donor["scientific_hash"]
    raw1 = archive.read_bytes()
    assert raw1 != raw0
    moved = archive.rename(tmp_path / "Moved.sciplot")
    dsc.unlink()
    ftir.unlink()
    assert cli("project", "style-capture", moved, *base_flags, "--saved-revision") == frozen
    refused = cli("project", "style-capture", moved, *base_flags, expected=1)
    assert refused["reason_code"] == "style_recipe_revision_conflict"
    assert not captured["donor"]["saved_revision"] and frozen["donor"]["saved_revision"]
    new_token = json_file("donor-r1", newer["revision_token"])
    current = cli("project", "style-capture", moved, "--project-id", project_id, "--revision-token", new_token)
    assert current["fingerprint"] != frozen["fingerprint"] and current["styles"] == frozen["styles"]
    with project_file_figure(moved, target_id, exact_plot_id=True) as (_, _, document):
        resolved = resolve_style_recipe(document, frozen)
    assert [match["sample"] for match in resolved["matches"]] == ["E3", "E0", "E2"]
    assert {row["property"] for row in resolved["edits"]} <= set(frozen["styles"][0]["properties"])
    assert resolved["edits"] and all(row["target_id"] for row in resolved["edits"])

    dest = tmp_path / "No preset sidecar"
    illegal = cli("project", "style-capture", moved, *base_flags, "--saved-revision", "--out", dest, expected=1)
    assert illegal["reason_code"] == "style_recipe_invalid_request" and not dest.exists()
    selection = json_file("donor-selection", [{"wrong": "shape"}])  # CLI selection is a closed object, not array.
    invalid = cli("project", "style-capture", moved, *base_flags, "--saved-revision", "--selection", selection, expected=1)
    assert not invalid.get("styles")
    explicit = json_file("scoped", {"selection": [{"layer_id": layer0, "role": "storage"}]})
    scoped = cli("project", "style-capture", moved, *base_flags, "--saved-revision", "--selection", explicit)
    assert [(r["sample"], r["role"]) for r in scoped["styles"]] == [("E0", "storage")]

    async def mcp():
        request = {"project": str(moved), "archive": {"expected_project_id": project_id,
                   "expected_revision": donor["revision_token"], "saved_revision": True}}
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=60) as client:
            duties = {tool.name: tool for tool in (await client.list_tools()).tools}
            published = duties["sciplot_sample_style_capture"]
            assert published.annotations.read_only_hint is True
            same = await client.call_tool("sciplot_sample_style_capture", request)
            assert not same.is_error and same.structured_content == frozen
            legacy = await client.call_tool("sciplot_sample_style_capture", {"project": str(moved), "output_dir": str(dest)})
            assert legacy.is_error
            wrong = await client.call_tool("sciplot_sample_style_capture", {**request, "archive": {
                **request["archive"], "expected_project_id": "other-project"}})
            assert wrong.is_error and wrong.structured_content["error"]["code"] == "project_file_identity_conflict"

    anyio.run(mcp)
    assert moved.read_bytes() == raw1 and not dest.exists()
    assert list(tmp_path.glob("*.sciplot")) == [moved] and not list(tmp_path.rglob("sample-styles.json"))
    assert not dsc.exists() and not ftir.exists()
