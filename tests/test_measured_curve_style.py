"""Only represented measurement curves expose independent sealed line/point styles."""
from contextlib import closing
from copy import deepcopy
import json

import pytest


@pytest.mark.comprehensive
def test_archived_dsc_ftir_and_xy_expose_and_render_independent_native_mark_colors(tmp_path, monkeypatch, capsys):
    import pymupdf

    from sciplot_core.cli import main
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.plot_engine.typed_intent import LINE_COLOR, LINE_WIDTH, POINT_COLOR, POINT_MARKER, measured_curve_styles
    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
    from test_project_file_append import _coordinates

    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    archive = tmp_path / "Measured styles.sciplot"
    request_file = tmp_path / "reviewed edit.json"
    style = {LINE_COLOR: "#13579b", LINE_WIDTH: 1.2, POINT_COLOR: "#d15283", POINT_MARKER: "diamond"}
    dsc_raw = b"Temperature,Heat Flow\nC,W/g\nE 2,E 2\n35,-0.2\n30,0\n30,0.12\n25,\n20,-0.15\n"
    fixture = [
        ("dsc_curve", ["--x", "temperature", "--y", "heat_flow"], dsc_raw),
        ("ftir_spectrum", ["--x", "wavenumber", "--x-direction", "descending", "--y", "absorbance"],
         b"Wavenumber,Absorbance\ncm^-1,a.u.\nE 2,E 2\n3800,0.2\n2800,0.85\n1500,0.32\n"),
        ("ordinary_xy", ["--x", "time", "--y", "mass"], b"Time,Mass\ns,%\nE 2,E 2\n2,91\n4,78\n7,74\n"),
        ("ordinary_xy", ["--x", "time", "--y", "mass", "--line-only"], b"Time,Mass\ns,%\nE 3,E 3\n2,97\n4,83\n7,76\n"),
    ]

    def cli(*args, expected=0):
        code = main([*map(str, args), "--json"])
        result = json.loads(capsys.readouterr().out)
        assert code == expected, result
        return result

    def intent(request, *, expected=0):
        request_file.write_text(json.dumps(request))
        return cli("plot", "intent", archive, "--request", request_file, "--direct", expected=expected)

    def opened(plot):
        return cli("plot", "open", archive, "--figure", plot, "--direct")

    def address(summary, key, **extra):
        return {"mode": "plan", "plot_id": summary["plot_id"], "base_revision": summary["revision"],
                "idempotency_key": key, "expected_project_id": summary["project_id"],
                "expected_revision": summary["revision_token"], **extra}

    def export(service, selection, label):
        delivery = service.export(archive, handoff={
            "output_dir": str(tmp_path / label), "plot_id": selection["plot_id"],
            "revision": selection["revision"], "formats": ["pdf"], "expected_revision": selection["revision_token"],
            "expected_project_id": selection["project_id"],
        })
        return delivery["exports"][0]["path"]

    def rgb(css):
        return tuple(int(css[index:index + 2], 16) / 255 for index in (1, 3, 5))

    items = []
    for index, (rule, flags, raw) in enumerate(fixture):
        file = tmp_path / f"source {index}.csv"
        file.write_bytes(raw)
        dest = (["--project-file", archive] if not items else ["--append-to", archive, "--expected-generation", items[-1]["generation"]])
        result = cli("task", "create", file, "--rule", rule, *flags, *dest)["result"]
        assert result["status"] == "saved" and file.read_bytes() == raw
        file.unlink()
        items.append(result)

    with closing(PlotService()) as service:
        for index, saved in enumerate(items):
            plot = saved["plot_id"]
            base = opened(plot)
            [layer] = [key for key, item in base["edit_targets"].items() if LINE_COLOR in item["properties"]]
            before_styles = base["edit_targets"][layer]["style_values"]
            expected = {"series.display_label", *before_styles}
            if fixture[index][0] == "ordinary_xy":
                expected.add("series.visible")
                assert base["edit_targets"][layer]["series_visibility"]["visible"] is True
            assert set(base["edit_targets"][layer]["properties"]) == expected
            if index == 3:
                assert set(before_styles) == {LINE_COLOR, LINE_WIDTH}
                untouched = archive.read_bytes()
                absent = intent(address(base, "unrepresented-point", property=POINT_COLOR, target_id=layer, value=style[POINT_COLOR]), expected=1)
                assert absent["reason_code"] == "plot_intent_unknown_target" and archive.read_bytes() == untouched
                continue

            assert set(style) <= set(before_styles)
            with project_file_figure(archive, plot) as (_, owner, before):
                science = before["scientific"]
                spec = figure_spec(before)
                coords = _coordinates(owner, before)
                assert measured_curve_styles(before, spec)[layer] == before_styles
                assert before["scientific"]["mappings"][layer]["sample"] == "E 2"
                if index == 0:
                    assert coords == {"x": [35., 30., 30., 25., 20.], "y": [-.2, 0., .12, None, -.15]}
                if index == 1:
                    assert spec["scales"][0]["direction"] == "descending"
                # Scientific stack and independent per-point fill are not
                # represented by the standalone one-color curve contract.
                example = deepcopy(spec)
                selected = example["views"][0]["layers"][0]
                point = next(mark for mark in selected["marks"] if mark["type"] == "point")
                point["style"]["marker_fill_color"] = "#eeeeee"
                assert POINT_COLOR not in measured_curve_styles(before, example)[layer]
                example["views"][0]["display_stack"] = {}
                if index in (0, 1):
                    assert not measured_curve_styles(before, example)

            pdf_before = export(service, base, f"before-{index}")
            if index == 0:
                literal = address(base, "point-color-alone", property=POINT_COLOR, target_id=layer, value="#D15283")
                original = archive.read_bytes()
                point_plan = intent(literal)
                assert point_plan["before"] == before_styles[POINT_COLOR] and point_plan["after"] == style[POINT_COLOR]
                assert point_plan["target_context"]["mark_id"] == layer + ":points"
                assert archive.read_bytes() == original
                first = intent(point_plan["apply_request"])
                assert first["revision"] == 1 and first["scientific_hash"] == base["scientific_hash"]
                base = opened(plot)
                refreshed = base["edit_targets"][layer]["style_values"]
                assert refreshed == {**before_styles, POINT_COLOR: style[POINT_COLOR]}

            changes = [{"property": prop, "target_id": layer, "value": value} for prop, value in style.items()]
            untouched = archive.read_bytes()
            plan = intent(address(base, "sample-style-" + str(index), edits=changes))
            assert plan["status"] == "ready" and archive.read_bytes() == untouched
            assert len(plan["patch_request"]["changes"]) == 2  # One style delta per represented mark.
            applied = intent(plan["apply_request"])
            assert applied["revision"] == base["revision"] + 1 and applied["scientific_hash"] == base["scientific_hash"]
            assert applied["presentation_hash"] != base["presentation_hash"]
            archive_after_edit = archive.read_bytes()
            current = opened(plot)
            actual = current["edit_targets"][layer]["style_values"]
            assert all(actual[prop] == value for prop, value in style.items())
            assert all(actual[prop] == value for prop, value in before_styles.items() if prop not in style)
            pdf_after = export(service, current, f"after-{index}")
            with pymupdf.open(pdf_before) as old, pymupdf.open(pdf_after) as new:
                assert old[0].rect == new[0].rect
                assert not new[0].get_images()
                fills = [drawing["fill"] for drawing in new[0].get_drawings() if drawing["fill"]]
                for color in (style[LINE_COLOR], style[POINT_COLOR]):
                    assert any(fill == pytest.approx(rgb(color), abs=0.006) for fill in fills), (color, fills)
                assert new[0].get_pixmap().samples != old[0].get_pixmap().samples
            assert archive.read_bytes() == archive_after_edit
            with project_file_figure(archive, plot) as (session, owner, after):
                updated = figure_spec(after)
                assert after["scientific"] == science and _coordinates(owner, after) == coords
                assert updated["scales"] == spec["scales"] and updated["layout"] == spec["layout"]
                assert updated["views"][0]["axes"] == spec["views"][0]["axes"]
                assert updated["guides"] == spec["guides"]
                sources = session.store.snapshot()["sources"]
                assert {session.store.resolve_source(name, version).read_bytes()
                        for name, versions in sources.items() for version in versions} == {raw for _, _, raw in fixture}
