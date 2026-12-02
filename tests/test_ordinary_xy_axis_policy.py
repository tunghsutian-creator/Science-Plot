"""Native ordinary creation keeps numerical view policy separate from data values."""
from copy import deepcopy
import json
from pathlib import Path
import re

import pytest

from sciplot_core.cli import main
from sciplot_core.plot_grammar.current_view import resolve_current_view
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from test_current_view import current


@pytest.mark.focused
@pytest.mark.parametrize(("value", "new_bounds"), [
    (1e-8, [9.5e-9, 1.05e-8]), (-1e-8, [-1.05e-8, -9.5e-9]), (0.0, [-.05, .05]),
])
def test_constant_axis_policy_is_relative_only_for_new_version(value, new_bounds):
    old_spec, values = current()
    values["raw:A"]["columns"]["column:1"]["values"] = [value] * 3
    new_spec = {**deepcopy(old_spec), "domain_semantics": "current_view_v2"}
    old = resolve_current_view(old_spec, values)
    new = resolve_current_view(new_spec, values)
    assert old["scales"][1]["domain"] == pytest.approx([value - .05, value + .05])
    assert new["scales"][1]["domain"] == pytest.approx(new_bounds, rel=1e-12, abs=0)
    assert resolve_current_view(old, values) == old
    assert resolve_current_view(new, values) == new


@pytest.mark.comprehensive
def test_native_ordinary_xy_flags_and_json_share_zoom_and_preserve_source(tmp_path, capsys):
    raw = tmp_path / "constant.csv"
    raw.write_text("Time,Stress\ns,Pa\nE2,E2\n0,1e-8\n1,1e-8\n2,\n3,1e-8\n4,1e-8\n")
    original = raw.read_bytes()
    intent = {"x": {"quantity": "time", "minimum": 1.1, "maximum": 3.6, "direction": "descending"},
              "y": {"quantity": "stress"}}
    intent_file = tmp_path / "intent.json"
    intent_file.write_text(json.dumps(intent))

    def cli(*args, code=0):
        result = main([*map(str, args), "--json"])
        wire = json.loads(capsys.readouterr().out)
        assert result == code, wire
        return wire

    specs, original_points = [], []
    for entry, options in (
        ("flags", ["--x", "time", "--y", "stress", "--x-min", "1.1", "--x-max", "3.6", "--x-direction", "descending"]),
        ("json", ["--intent", intent_file]),
    ):
        project = tmp_path / (entry + ".sciplot")
        created = cli("task", "create", raw, *options, "--project-file", project, "--task-dir", tmp_path / entry)
        assert created["result"]["status"] == "saved"
        plot = created["result"]["plot_id"]
        with project_file_figure(project, plot) as (_, _, document):
            specs.append(figure_spec(document))
        reopened = cli("plot", "open", project, "--figure", plot, "--direct")
        trace = cli("plot", "open", project, "--figure", plot, "--scope", "curve_trace", "--target-id",
                    "layer:response:0", "--point-start", 0, "--point-end", 5, "--direct")
        original_points.append([p["mapped"] for p in trace["points"]])
        assert trace["coordinates"]["x"]["original"]["unit"] == "s"
        assert trace["coordinates"]["y"]["original"]["unit"] == "Pa"
        token = tmp_path / (entry + "-token.json")
        token.write_text(json.dumps(reopened["revision_token"]))
        initial = project.read_bytes()
        native = cli("plot", "export", project, "--plot-id", plot, "--revision", reopened["revision"],
                     "--revision-token", token, "--output-dir", tmp_path / (entry + "-native"),
                     "--editable-vsz", "--direct")
        script = Path(native["exports"][0]["path"]).read_text()
        axes = re.findall(r"Set\('min', ([^\)]+)\)\nSet\('max', ([^\)]+)\)", script)
        assert {(float(lo), float(hi)) for lo, hi in axes} == {(3.6, 1.1), (9.5e-9, 1.05e-8)}
        assert project.read_bytes() == initial

    assert specs[0] == specs[1]
    x_scale, y_scale = specs[0]["scales"]
    assert x_scale["domain"] == [1.1, 3.6] and x_scale["direction"] == "descending"
    assert y_scale["domain"] == [9.5e-9, 1.05e-8]
    assert original_points[0] == original_points[1] == [
        {"x": float(n), "y": None if n == 2 else 1e-8} for n in range(5)]
    blocked = tmp_path / "cannot-log-zero.sciplot"
    result = cli("task", "create", raw, "--x", "time", "--y", "stress", "--x-scale", "log", "--x-min", "1.1",
                 "--x-max", "3.6", "--project-file", blocked, "--task-dir", tmp_path / "log", code=1)
    assert "semantic_log_domain" in json.dumps(result) and not blocked.exists()
    assert raw.read_bytes() == original
