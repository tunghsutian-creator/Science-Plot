"""Daily XY creation saves a named editable file without silently guessing science."""
import json
from pathlib import Path

import anyio
import pytest

from sciplot_core.cli import main
from sciplot_core.mcp_server.server import Adapter
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure


def _mcp(request, task_dir):
    async def run():
        result = await Adapter("daily").call("sciplot_task_start", {
            "request": request, "task_dir": str(task_dir),
        })
        return result.is_error, json.loads(result.content[0].text)
    return anyio.run(run)


@pytest.mark.focused
def test_raw_file_target_without_xy_preserves_path_and_requests_coordinates(tmp_path, capsys):
    orig, archive, task = (tmp_path / name for name in ("raw.csv", "New Figure.sciplot", "existing-route"))
    orig.write_text("Time (s),Stress (Pa)\n1,2\n2,3\n")
    original = orig.read_bytes()
    code = main(["task", "create", str(orig), "--project-file", str(archive), "--task-dir", str(task), "--json"])
    cli = json.loads(capsys.readouterr().out)
    assert code == 1 and cli["reason_code"] == "project_file_coordinates_required"
    mcp_error, mcp = _mcp({"version": 1, "action": "create", "source": str(orig),
                           "project_file": str(archive)}, task)
    assert mcp_error and mcp["error"]["code"] == "project_file_coordinates_required"
    assert cli["repair"] == mcp["repair"]
    assert [issue["path"] for issue in cli["repair"]["issues"]] == ["/intent/x/quantity", "/intent/y/quantity"]
    assert cli["repair"]["request_template"] == {"version": 1, "action": "create", "sources": [str(orig)],
        "project_file": str(archive), "intent": {"x": {}, "y": {}}}
    assert orig.read_bytes() == original and set(tmp_path.iterdir()) == {orig}


@pytest.mark.comprehensive
def test_ordinary_cli_and_daily_mcp_share_explicit_archive_separate_from_delivery(tmp_path, capsys):
    raw = tmp_path / "original.csv"
    raw.write_text("Time,Stress\ns,Pa\nControl,Control\n1,1e-8\n2,1.5e-8\n3,2e-8\n4,1.2e-8\n")
    original = raw.read_bytes()
    cli_file, mcp_file = tmp_path / "human.sciplot", tmp_path / "agent.sciplot"
    request = {"version": 1, "action": "create", "sources": [str(raw)],
               "intent": {"x": {"quantity": "time"}, "y": {"quantity": "stress"}}}
    def cli(*args):
        code = main([*map(str, args), "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert code == 0, payload
        return payload

    first = cli("task", "create", raw, "--x", "time", "--y", "stress", "--project-file", cli_file,
                "--task-dir", tmp_path / "human-task")
    failed, other = _mcp({**request, "project_file": str(mcp_file)}, tmp_path / "agent-task")
    assert not failed, other
    assert set(tmp_path.iterdir()) - {tmp_path / ".sciplot_session_locks"} == {raw, cli_file, mcp_file, tmp_path / "human-task", tmp_path / "agent-task"}
    snapshots = {}
    specs = []
    for file, receipt in ((cli_file, first), (mcp_file, other)):
        assert receipt["result"]["status"] == "saved"
        snapshots[file] = file.read_bytes()
        with project_file_figure(file, receipt["result"]["plot_id"]) as (_, _, document):
            spec = figure_spec(document)
            assert spec["domain_semantics"] == "current_view_v2"
            assert [axis["unit"] for axis in spec["scales"]] == ["s", "Pa"]
            specs.append(spec)
    assert specs[0] == specs[1]

    directory = tmp_path / "explicit-delivery"
    packaged = cli("task", "create", raw, "--x", "time", "--y", "stress", "--out", directory,
                   "--task-dir", tmp_path / "packaged-task")
    assert packaged["status"] == "complete" and Path(packaged["project"]).is_dir()
    assert directory.is_dir() and list(directory.rglob("*.zip")) and list(directory.rglob("*.pdf"))
    selected = tmp_path / "selected-delivery"
    failed, formats = _mcp({**request, "out": str(selected), "formats": ["pdf"]}, tmp_path / "selected-task")
    assert not failed and formats["status"] == "complete", formats
    assert [p.suffix for p in selected.iterdir()] == [".pdf"]
    assert raw.read_bytes() == original and {p: p.read_bytes() for p in snapshots} == snapshots


@pytest.mark.focused
def test_frequency_requires_a_rule_before_saving_and_resumes_the_same_draft(tmp_path):
    from sciplot_core.task_control import resume_task

    table, archive, task = (tmp_path / name for name in ("measurements.csv", "curve.sciplot", "draft"))
    data = b"Angular Frequency,Storage Modulus\nrad/s,Pa\n0.1,10\n1,20\n10,200\n100,2000\n"
    table.write_bytes(data)
    intent = {"x": {"quantity": "angular_frequency"}, "y": {"quantity": "storage_modulus"}}
    request = {"version": 1, "action": "create", "sources": [str(table)], "intent": intent, "project_file": str(archive)}
    _, blocked = _mcp(request, task)
    assert blocked["status"] == "blocked" and blocked["blocker"]["reason_code"] == "semantic_rule_required"
    assert "scientific_presentation" not in blocked and not archive.exists()
    draft = blocked["next_step"]["draft_revision_template"]
    assert draft == {"expected_intent_revision": 1, "revise_intent": intent}
    invalid = resume_task(task, {**draft, "revise_intent": {**intent, "rule_id": "tensile_curve"}})
    assert invalid["blocker"]["reason_code"] == "invalid_task_fields"
    assert invalid["intent_revision"] == 1 and not archive.exists()
    rule = "rheology_frequency_sweep"
    saved = resume_task(task, {**draft, "revise_intent": {**intent, "rule_id": rule}})
    assert saved["scientific_presentation"]["rule_id"] == rule
    with project_file_figure(archive, saved["result"]["plot_id"]) as (_, _, document):
        spec = figure_spec(document)
        assert [s["transform"] for s in spec["scales"]] == ["log", "log"]
        assert [a["ticks"] for a in spec["views"][0]["axes"]] == [[0.1, 1, 10, 100], [10, 100, 1000]]
    ordinary = tmp_path / "raw.sciplot"
    failed, raw = _mcp({**request, "project_file": str(ordinary), "intent": {**intent, "rule_id": "ordinary_xy"}},
                       tmp_path / "raw-task")
    assert not failed and raw["scientific_presentation"]["rule_id"] == "ordinary_xy"
    with project_file_figure(ordinary, raw["result"]["plot_id"]) as (_, _, document):
        assert [s["transform"] for s in figure_spec(document)["scales"]] == ["linear", "linear"]
    assert table.read_bytes() == data


@pytest.mark.focused
def test_mechanical_xy_cannot_claim_an_experiment_suite(tmp_path, capsys):
    table, out = tmp_path / "measured.csv", tmp_path / "suite"
    data = b"Strain,Stress\n%,MPa\n0,0\n1,10\n2,18\n3,21\n4,8\n"
    table.write_bytes(data)
    for rule in (None, "tensile_curve", "compression_curve", "flexural_curve", "impact_metric", "performance_comparison"):
        command = ["task", "create", str(table), "--x", "strain", "--y", "stress", "--x-header", "Strain",
                   "--y-header", "Stress", "--out", str(out), "--task-dir", str(tmp_path / str(rule)), "--json"]
        assert main(command + (["--rule", rule] if rule else [])) == 1
        result = json.loads(capsys.readouterr().out)
        code = "semantic_rule_requires_source" if rule else "semantic_rule_required"
        assert result["status"] == "blocked" and result["blocker"]["reason_code"] == code
        assert "result" not in result and not out.exists() and table.read_bytes() == data


@pytest.mark.focused
def test_registered_coordinates_follow_the_catalog_without_overriding_explicit_axes():
    from sciplot_core.materials_rules.catalog import iter_rules
    from sciplot_core.task_errors import TaskControlError
    from sciplot_core.task_scientific_presentation import _require_curve_rule
    from sciplot_core.task_semantic_axes import resolve_coordinate

    # Figure wording is reviewed separately from source metadata. The
    # measured DMA temperature adapter converts Pa to MPa before display.
    titles = {
        "dsc_curve": ("Temperature (°C)", "Heat flow (W g⁻¹)"),
        "dtg_curve": ("Temperature (°C)", "DTG (% °C⁻¹)"),
        "tga_curve": ("Temperature (°C)", "Mass (%)"),
        "dma_temperature_sweep": ("Temperature (°C)", "E′ (Pa)"),
        "dma_frequency_sweep": ("ω (rad s⁻¹)", "E′ (Pa)"),
        "rheology_temperature_sweep": ("Temperature (°C)", "G′ (Pa)"),
        "rheology_frequency_sweep": ("ω (rad s⁻¹)", "G′ (Pa)"),
        "rheology_stress_relaxation": ("Time (s)", "σ/σ₀"),
        "rheology_strain_sweep": ("Strain (%)", "G′ (Pa)"),
        "rheology_stress_sweep": ("Stress (Pa)", "G′ (Pa)"),
        "rheology_time_sweep": ("Time (s)", "|G*| (Pa)"),
        "rheology_creep": ("Time (s)", "Shear strain (%)"),
        "compression_curve": ("Strain (%)", "Compressive stress (MPa)"),
        "flexural_curve": ("Strain (%)", "Flexural stress (MPa)"),
        "tensile_curve": ("Strain (%)", "Tensile stress (MPa)"),
        "uvvis_spectrum": ("Wavelength (nm)", "Absorbance (a.u.)"),
        "torque_curve": ("Time (s)", "Screw torque (N·m)"),
        "xrd_pattern": ("Diffraction angle (°)", "Intensity (a.u.)"),
        "saxs_profile": ("q (nm⁻¹)", "Intensity (a.u.)"),
        "gpc_sec_chromatogram": ("Molar mass (g mol⁻¹)", "dW/dlog M"),
        "ftir_spectrum": ("Wavenumber (cm⁻¹)", "Spectral response"),
        "swelling_curve": ("Time (h)", "Swelling ratio"),
        "impact_metric": ("Sample", "Impact strength (kJ m⁻²)"),
    }
    for rule in iter_rules():
        pair = {}
        for role, axis in (("x", rule.x_axis), ("y", rule.y_axis)):
            coordinate = {"quantity": axis.canonical_label.casefold().replace(" ", "_")}
            pair[role] = coordinate
            resolved = resolve_coordinate(rule.rule_id, role, coordinate, axis.canonical_unit)
            if rule.rule_id != "performance_comparison":  # Metrics selected at creation.
                assert resolved["label"] == titles[rule.rule_id][role == "y"], rule.rule_id
            assert resolved["scale"] == axis.scale, rule.rule_id
            assert resolved["direction"] == ("descending" if axis.reverse else "ascending"), rule.rule_id
            explicit = dict(coordinate, direction="ascending", scale="linear")
            kept = resolve_coordinate(rule.rule_id, role, explicit, axis.canonical_unit)
            assert kept["scale"] == "linear" and kept["direction"] == "ascending"
        if rule.x_axis.reverse or "log" in (rule.x_axis.scale, rule.y_axis.scale):
            with pytest.raises(TaskControlError):
                _require_curve_rule(pair)
            _require_curve_rule(dict(pair, rule_id="ordinary_xy"))
    assert resolve_coordinate("ftir_spectrum", "x", {"quantity": "time"}, "s")["direction"] == "ascending"
    other = resolve_coordinate("dma_frequency_sweep", "secondary_y", {"quantity": "temperature"}, "C")
    assert other["scale"] == "linear"

    from sciplot_core.studio_render.domain_defaults import _apply_domain_render_defaults

    for rule_id, expected in (("dma_temperature_sweep", "E′ (MPa)"), ("dma_frequency_sweep", "E′ (Pa)"),
                              ("saxs_profile", "Intensity (a.u.)"), ("rheology_time_sweep", r"|\italic{G}^{*}| (Pa)")):
        options = {"y_label_override": "Author title"}
        request = {"rule_id": rule_id, "template": "curve" if rule_id == "saxs_profile" else "point_line",
                   "render_options": options}
        for keys in (None, ["y_label_override"], []):
            if keys is not None:
                request["explicit_render_option_keys"] = keys
            result = _apply_domain_render_defaults(options, request=request, axis_info={})
            assert result["y_label_override"] == (expected if keys == [] else "Author title")
