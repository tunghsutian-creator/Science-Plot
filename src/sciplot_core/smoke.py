from __future__ import annotations

import copy
import csv
import json
import math
import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sciplot_core._paths import VENDORED_CORE_ROOT
from sciplot_core._utils import file_sha256, json_safe

RUNTIME_SMOKE_VERSION = 9
EXPECTED_RULE_ID = "ftir_spectrum"
MANUAL_EDIT_MARKER = "# SciPlot runtime smoke manual-edit preservation probe"


def _check(check_id: str, label: str, passed: bool, *, detail: Any = None) -> dict[str, Any]:
    return {
        "id": check_id,
        "label": label,
        "status": "passed" if passed else "failed",
        "detail": json_safe(detail),
    }


def _delivery_artifact(delivery: dict[str, Any], artifact_id: str) -> dict[str, Any]:
    artifacts = delivery.get("artifacts") if isinstance(delivery.get("artifacts"), list) else []
    for item in artifacts:
        if isinstance(item, dict) and item.get("id") == artifact_id:
            return item
    return {}


def _delivery_layout_probe(delivery: dict[str, Any]) -> dict[str, Any]:
    """Verify the small user-facing delivery surface and its CSV contract."""

    delivery_path = Path(str(delivery.get("path") or "")).expanduser().resolve()
    expected_entries = {"data", "pdf", "tiff", "project", "Open_in_Veusz.command"}
    actual_entries = {path.name for path in delivery_path.iterdir()} if delivery_path.is_dir() else set()
    forbidden_names = {
        "_sciplot_internal",
        "editable",
        "figures",
        "README.md",
        ".sciplot",
        "manifest.json",
        "raw",
        "tables",
    }
    forbidden_paths = [
        str(path)
        for path in delivery_path.rglob("*")
        if path.name in forbidden_names or path.suffix.casefold() in {".xlsx", ".xls", ".sciplot"}
    ] if delivery_path.is_dir() else []

    data_records = delivery.get("data_csvs") if isinstance(delivery.get("data_csvs"), list) else []
    data_checks: list[dict[str, Any]] = []
    for record in data_records:
        path = Path(str(record.get("path") or "")) if isinstance(record, dict) else Path()
        rows: list[list[str]] = []
        if path.is_file():
            with path.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))
        data_checks.append(
            {
                "path": str(path),
                "under_data": path.parent == delivery_path / "data",
                "row_count": len(rows),
                "four_row_header": len(rows) >= 4 and all(rows[index] for index in range(3)),
                "data_rows": max(len(rows) - 3, 0),
                "column_count": len(rows[0]) if rows else 0,
            }
        )

    figure_records = delivery.get("figures") if isinstance(delivery.get("figures"), list) else []
    figure_locations = [
        {
            "path": str(record.get("path")),
            "format": record.get("format"),
            "in_expected_folder": (
                Path(str(record.get("path") or "")).parent
                == delivery_path / ("pdf" if record.get("format") == "pdf" else "tiff")
            ),
        }
        for record in figure_records
        if isinstance(record, dict)
    ]
    project_records = delivery.get("project_documents")
    project_records = project_records if isinstance(project_records, list) else []
    project_locations = [
        {
            "path": str(record.get("path")),
            "in_project": Path(str(record.get("path") or "")).parent == delivery_path / "project",
            "exists": bool(record.get("exists")),
        }
        for record in project_records
        if isinstance(record, dict)
    ]

    launcher = delivery_path / "Open_in_Veusz.command"
    launcher_probe: dict[str, Any] = {"path": str(launcher), "exists": launcher.is_file()}
    if launcher.is_file():
        env = os.environ.copy()
        env["SCIPLOT_LAUNCH_DRY_RUN"] = "1"
        completed = subprocess.run(
            ["zsh", str(launcher)],
            text=True,
            capture_output=True,
            check=False,
            env=env,
        )
        launcher_probe.update(
            {
                "returncode": completed.returncode,
                "dry_run_path": completed.stdout.strip(),
                "stderr": completed.stderr.strip(),
            }
        )

    passed = (
        delivery_path.is_dir()
        and actual_entries == expected_entries
        and not forbidden_paths
        and bool(data_checks)
        and all(
            item["under_data"] and item["four_row_header"] and item["data_rows"] > 0 and item["column_count"] > 0
            for item in data_checks
        )
        and bool(figure_locations)
        and all(item["in_expected_folder"] for item in figure_locations)
        and bool(project_locations)
        and all(item["in_project"] and item["exists"] for item in project_locations)
        and launcher_probe.get("exists") is True
        and launcher_probe.get("returncode") == 0
        and Path(launcher_probe.get("dry_run_path") or "").is_file()
    )
    return {
        "passed": passed,
        "delivery_path": str(delivery_path),
        "expected_entries": sorted(expected_entries),
        "actual_entries": sorted(actual_entries),
        "forbidden_paths": forbidden_paths,
        "data": data_checks,
        "figures": figure_locations,
        "projects": project_locations,
        "launcher": launcher_probe,
    }


def _package_import_probe() -> dict[str, Any]:
    script = "\n".join(
        [
            "import json",
            "import sys",
            "before = list(sys.path)",
            "import sciplot_core",
            "after = list(sys.path)",
            "print(json.dumps({'added': [item for item in after if item not in before]}))",
        ]
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        return {
            "passed": False,
            "returncode": completed.returncode,
            "stderr": completed.stderr.strip(),
        }
    try:
        payload = json.loads(completed.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return {
            "passed": False,
            "returncode": completed.returncode,
            "stdout": completed.stdout.strip(),
        }
    added = [str(item) for item in payload.get("added", [])]
    vendor_root = VENDORED_CORE_ROOT.resolve()
    vendor_added = []
    for item in added:
        try:
            if Path(item).expanduser().resolve() == vendor_root:
                vendor_added.append(item)
        except (OSError, RuntimeError):
            continue
    return {
        "passed": not vendor_added,
        "added_paths": added,
        "vendor_paths_added": vendor_added,
    }


def _qt_mainwindow_probe(document_path: Path | None = None) -> dict[str, Any]:
    """Construct the complete Veusz editor without requiring an Aqua session."""
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    command = [sys.executable, "-m", "sciplot_core.cli", "studio"]
    if document_path is not None:
        command.append(str(document_path.expanduser().resolve()))
    command.append("--qt-smoke")
    completed = subprocess.run(
        command,
        text=True,
        capture_output=True,
        check=False,
        env=env,
        timeout=30,
    )
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        payload = {}
    settings_noise = "Error interpreting item" in completed.stderr
    passed = (
        completed.returncode == 0
        and payload.get("status") == "passed"
        and payload.get("window") == "MainWindow"
        and payload.get("main_window_constructed") is True
        and not settings_noise
    )
    if document_path is not None:
        passed = (
            passed
            and payload.get("document_loaded") is True
            and bool(payload.get("datasets"))
            and bool(payload.get("pages"))
        )
    return {
        "passed": passed,
        "returncode": completed.returncode,
        "window": payload.get("window"),
        "main_window_constructed": payload.get("main_window_constructed"),
        "document": payload.get("document"),
        "document_loaded": payload.get("document_loaded"),
        "datasets": payload.get("datasets"),
        "pages": payload.get("pages"),
        "settings_noise": settings_noise,
        "stderr": completed.stderr.strip(),
    }


def _write_synthetic_ftir(path: Path) -> dict[str, Any]:
    """Write a deterministic contract fixture; this is never real-data evidence."""

    path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[tuple[float, float]] = []
    for wavenumber in range(4000, 399, -50):
        transmittance = (
            97.5
            - 30.0 * math.exp(-((wavenumber - 3300.0) / 145.0) ** 2)
            - 18.0 * math.exp(-((wavenumber - 1715.0) / 75.0) ** 2)
            - 12.0 * math.exp(-((wavenumber - 1250.0) / 95.0) ** 2)
            - 8.0 * math.exp(-((wavenumber - 760.0) / 65.0) ** 2)
        )
        rows.append((float(wavenumber), transmittance))
    path.write_text(
        "\n".join(f"{x_value:.1f},{y_value:.6f}" for x_value, y_value in rows) + "\n",
        encoding="utf-8",
    )
    return {
        "kind": "sciplot_generated_contract_fixture",
        "semantic_family": EXPECTED_RULE_ID,
        "path": str(path),
        "sha256": file_sha256(path),
        "point_count": len(rows),
        "real_data_evidence": False,
        "evidence_tier": "generated_synthetic_contract_fixture",
    }


def _transform_parameters(result: dict[str, Any]) -> dict[str, Any]:
    steps = result.get("transform_steps") if isinstance(result.get("transform_steps"), list) else []
    first = steps[0] if steps and isinstance(steps[0], dict) else {}
    parameters = first.get("parameters")
    return parameters if isinstance(parameters, dict) else {}


def _semantic_parser_probe(run_root: Path) -> dict[str, Any]:
    """Exercise promoted real-data table shapes with generated contract data."""

    import pandas as pd

    from sciplot_core.semantic import classify_source, prepare_semantic_source
    from sciplot_core.studio import StudioSeries, _apply_series_options

    contracts = run_root / "semantic_contracts"

    saxs_source = contracts / "saxs_profile" / "paired_q_intensity.csv"
    saxs_source.parent.mkdir(parents=True, exist_ok=True)
    saxs_source.write_text(
        "HDPE,,2 wt% Modifier 3,\n"
        "q (nm-1),Log intensity (a.u.),q (nm-1),Log intensity (a.u.)\n"
        "0.01,1000,0.01,100000\n"
        "0.02,500,0.02,50000\n"
        "0.05,100,0.05,10000\n"
        "0.10,25,0.10,2500\n",
        encoding="utf-8",
    )
    saxs_semantic = classify_source(saxs_source)
    saxs_result = prepare_semantic_source(
        saxs_source,
        output_dir=contracts / "saxs_output",
        semantic=saxs_semantic,
    )
    saxs_parameters = _transform_parameters(saxs_result)

    gpc_dir = contracts / "gpc_sec_chromatogram"
    gpc_dir.mkdir(parents=True, exist_ok=True)
    gpc_source = gpc_dir / "8.xlsx"
    pd.DataFrame(
        [
            ["SampleName", "8"],
            ["DetectorType", "DetectorUnits"],
            ["RI", "mV"],
            ["RT (mins)", "RI"],
            [1.0, 10.0],
            [1.5, 25.0],
            [2.0, 12.0],
            [2.5, 4.0],
        ]
    ).to_excel(gpc_source, sheet_name="Slice Table", header=False, index=False)
    gpc_semantic = classify_source(gpc_dir)
    gpc_result = prepare_semantic_source(
        gpc_dir,
        output_dir=contracts / "gpc_output",
        semantic=gpc_semantic,
    )
    gpc_parameters = _transform_parameters(gpc_result)

    impact_dir = contracts / "impact_metric"
    impact_dir.mkdir(parents=True, exist_ok=True)
    impact_source = impact_dir / "impact strength.xlsx"
    with pd.ExcelWriter(impact_source) as writer:
        for thickness, offset in (("2 mm", 0.0), ("4 mm", 10.0)):
            pd.DataFrame(
                [
                    ["Re", "Re"],
                    ["kJ/m2", "kJ/m2"],
                    ["V-PA", "E-PA"],
                    [1.0 + offset, 2.0 + offset],
                    [1.2 + offset, 2.2 + offset],
                    [1.4 + offset, 2.4 + offset],
                ]
            ).to_excel(writer, sheet_name=thickness, header=False, index=False)
    impact_semantic = classify_source(impact_source)
    impact_result = prepare_semantic_source(
        impact_source,
        output_dir=contracts / "impact_output",
        semantic=impact_semantic,
    )
    impact_parameters = _transform_parameters(impact_result)

    swelling_source = contracts / "explicit_rule" / "parallel_blocks.csv"
    swelling_source.parent.mkdir(parents=True, exist_ok=True)
    swelling_rows: list[list[object]] = [
        [
            "Sample Name:",
            "Fig 3 (a): SH_DI water",
            "",
            "",
            "",
            "",
            "",
            "Fig 3 (b): SH_1000 mM NaCl",
            "",
            "",
            "",
            "",
            "",
            "Fig 3 (c): SH_0.1 wt% PAA",
            "",
            "",
            "",
            "",
            "",
        ],
        ["Data Set N°", 1, "", 2, "", 3, "", 1, "", 2, "", 3, "", 1, "", 2, "", 3, ""],
        ["Axis Cordinates:", *(["Time (s)", "Ai/A0 (unitless)"] * 9)],
    ]
    for point_index in range(5):
        row: list[object] = [""]
        for series_index in range(9):
            row.extend([point_index * 100 + series_index * 5, 1.0 + point_index * 0.03 + series_index * 0.001])
        swelling_rows.append(row)
    swelling_rows.extend(
        [
            [""] * 19,
            [""] * 19,
            ["", "", "", "", "", "", 72000, 72.6, "", "", "", "", "", "", "", "", "", "", ""],
            ["", "", "", "", "", "", 73000, 72.7, "", "", "", "", "", "", "", "", "", "", ""],
        ]
    )
    swelling_source.write_text(
        "\n".join(",".join(str(value) for value in row) for row in swelling_rows) + "\n",
        encoding="utf-8",
    )
    swelling_semantic = classify_source(swelling_source, requested_rule_id="swelling_curve")
    swelling_result = prepare_semantic_source(
        swelling_source,
        output_dir=contracts / "swelling_output",
        semantic=swelling_semantic,
    )
    swelling_parameters = _transform_parameters(swelling_result)
    styled_swelling_series = _apply_series_options(
        [
            StudioSeries(
                label=label,
                x_name=f"x_{index}",
                y_name=f"y_{index}",
                x_values=(0.0, 1.0),
                y_values=(1.0, 1.1),
                color="#000000",
            )
            for index, label in enumerate(swelling_parameters.get("series_order") or [], start=1)
        ],
        render_options=dict(swelling_semantic.get("render_options") or {}),
        request={"template": "point_line", "rule_id": "swelling_curve"},
    )
    swelling_non_color_signatures = [(item.line_style, str(item.marker)) for item in styled_swelling_series]

    expected_saxs_order = ["HDPE", "2 wt% Modifier 3"]
    expected_impact_order = ["V-PA (2 mm)", "E-PA (2 mm)", "V-PA (4 mm)", "E-PA (4 mm)"]
    expected_swelling_order = [
        f"{condition} replicate {replicate}"
        for condition in ("SH DI water", "SH 1000 mM NaCl", "SH 0.1 wt% PAA")
        for replicate in range(1, 4)
    ]
    swelling_selections = swelling_parameters.get("source_selections") or []
    first_swelling_selection = swelling_selections[0] if swelling_selections else {}
    first_swelling_block = first_swelling_selection.get("source_block") or {}
    first_time_conversion = first_swelling_selection.get("time_conversion") or {}
    passed = (
        saxs_semantic.get("rule_id") == "saxs_profile"
        and saxs_parameters.get("series_order") == expected_saxs_order
        and saxs_parameters.get("source_point_counts") == [4, 4]
        and (saxs_semantic.get("axis_plan") or {}).get("x", {}).get("scale") == "log"
        and (saxs_semantic.get("axis_plan") or {}).get("y", {}).get("scale") == "log"
        and gpc_semantic.get("rule_id") == "gpc_sec_chromatogram"
        and gpc_parameters.get("series_order") == ["Sample 8"]
        and gpc_parameters.get("source_point_counts") == [4]
        and (gpc_parameters.get("source_selections") or [{}])[0].get("detector_unit") == "mV"
        and impact_semantic.get("rule_id") == "impact_metric"
        and impact_parameters.get("sample_order") == expected_impact_order
        and impact_parameters.get("replicate_count_total") == 12
        and swelling_semantic.get("rule_id") == "swelling_curve"
        and swelling_semantic.get("confidence") == 100.0
        and swelling_parameters.get("series_order") == expected_swelling_order
        and swelling_parameters.get("source_point_counts") == [5] * 9
        and first_swelling_block.get("selection_policy") == "contiguous_labeled_swelling_block"
        and first_swelling_block.get("excluded_disconnected_rows") == 2
        and math.isclose(float(first_time_conversion.get("factor") or 0.0), 1.0 / 3600.0)
        and len(set(swelling_non_color_signatures)) == 9
    )
    return {
        "passed": passed,
        "saxs": {
            "rule_id": saxs_semantic.get("rule_id"),
            "series_order": saxs_parameters.get("series_order"),
            "point_counts": saxs_parameters.get("source_point_counts"),
            "xscale": (saxs_semantic.get("axis_plan") or {}).get("x", {}).get("scale"),
            "yscale": (saxs_semantic.get("axis_plan") or {}).get("y", {}).get("scale"),
        },
        "gpc": {
            "rule_id": gpc_semantic.get("rule_id"),
            "series_order": gpc_parameters.get("series_order"),
            "point_counts": gpc_parameters.get("source_point_counts"),
            "source_selections": gpc_parameters.get("source_selections"),
        },
        "impact": {
            "rule_id": impact_semantic.get("rule_id"),
            "sample_order": impact_parameters.get("sample_order"),
            "replicate_count_total": impact_parameters.get("replicate_count_total"),
        },
        "swelling": {
            "rule_id": swelling_semantic.get("rule_id"),
            "confidence": swelling_semantic.get("confidence"),
            "series_order": swelling_parameters.get("series_order"),
            "point_counts": swelling_parameters.get("source_point_counts"),
            "first_source_selection": first_swelling_selection,
            "non_color_signatures": swelling_non_color_signatures,
        },
    }


def _scalar_field_render_probe(run_root: Path) -> dict[str, Any]:
    """Exercise the public XYZ-to-Veusz scalar-field contract."""

    import pandas as pd

    from sciplot_core.render import render_to_dir

    source = run_root / "scalar_field_contract" / "field_xyz.csv"
    source.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {
            "thickness_mm": [-2.0, 0.0, 2.0, -2.0, 0.0, 2.0],
            "in_plane_mm": [0.0, 0.0, 0.0, 20.0, 20.0, 20.0],
            "temperature_C": [125.0, 265.0, 125.0, 125.0, 265.0, 125.0],
        }
    ).to_csv(source, index=False)
    rendered = render_to_dir(
        source,
        template="heatmap",
        output_dir=source.parent / "rendered",
        options={
            "size": "60x55",
            "data_variables": {
                "x": "thickness_mm",
                "y": "in_plane_mm",
                "z": "temperature_C",
            },
            "z_min": 125.0,
            "z_max": 265.0,
            "contour_levels": [160.0, 230.0],
            "highlight_contour_levels": [195.0],
            "show_colorbar": True,
        },
        export_formats=("pdf",),
    )
    outputs = [Path(str(path)) for path in rendered.get("outputs") or []]
    document = Path(str((rendered.get("veusz_documents") or [""])[0]))
    document_text = document.read_text(encoding="utf-8") if document.exists() else ""
    colorbar_index = document_text.find("Add('colorbar', name='field_colorbar'")
    contour_index = document_text.find("Add('contour', name='field_contours'")
    image_index = document_text.find("Add('image', name='field_image'")
    qa_reports = rendered.get("qa_reports") if isinstance(rendered.get("qa_reports"), list) else []
    passed = (
        rendered.get("render_engine") == "veusz"
        and outputs
        and all(path.exists() and path.stat().st_size > 0 for path in outputs)
        and document.exists()
        and 0 <= colorbar_index < image_index
        and 0 <= contour_index < image_index
        and "Set('widgetName', 'field_image')" in document_text
        and "Add('rect', name='page_export_background'" in document_text
        and all(not report.get("issues") for report in qa_reports if isinstance(report, dict))
    )
    return {
        "passed": bool(passed),
        "source": str(source),
        "grid_shape": [2, 3],
        "field_orientation": {
            "x": "thickness_mm",
            "y": "in_plane_mm",
            "z": "temperature_C",
        },
        "outputs": [str(path) for path in outputs],
        "document": str(document),
        "overlay_order": {
            "colorbar_before_image_in_object_tree": 0 <= colorbar_index < image_index,
            "contours_before_image_in_object_tree": 0 <= contour_index < image_index,
        },
        "opaque_page_background": "Add('rect', name='page_export_background'" in document_text,
        "real_data_evidence": False,
        "evidence_tier": "generated_synthetic_contract_fixture",
    }


def _run_hash_failure_probe(output_dir: Path, manifest: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    from sciplot_core.delivery import build_delivery_package

    mismatched_manifest = copy.deepcopy(manifest)
    mismatched_manifest["exported_document_hash"] = "0" * 64
    rejected = build_delivery_package(output_dir, manifest=mismatched_manifest)
    hash_gate = _delivery_artifact(rejected, "editable_vsz_hash_match")
    rejected_as_expected = rejected.get("complete") is False and hash_gate.get("exists") is False

    restored = build_delivery_package(output_dir, manifest=manifest)
    restored_successfully = restored.get("complete") is True
    return rejected_as_expected and restored_successfully, {
        "mismatched_delivery_complete": rejected.get("complete"),
        "mismatched_hash_gate": hash_gate,
        "restored_delivery_complete": restored.get("complete"),
    }


def run_runtime_smoke(*, output_root: Path) -> dict[str, Any]:
    """Run a fixture-free end-to-end Studio lifecycle and delivery failure probe."""

    resolved_output = output_root.expanduser().resolve()
    resolved_output.mkdir(parents=True, exist_ok=True)
    run_root = Path(tempfile.mkdtemp(prefix="runtime_smoke_", dir=resolved_output))
    summary_path = run_root / "runtime_smoke.json"
    checks: list[dict[str, Any]] = []
    fixture: dict[str, Any] | None = None
    manifest_path: Path | None = None
    project_dir: Path | None = None
    error: dict[str, str] | None = None

    try:
        import_probe = _package_import_probe()
        checks.append(
            _check(
                "package_import_isolated",
                "Importing sciplot_core does not activate the migrated compatibility path",
                import_probe.get("passed") is True,
                detail=import_probe,
            )
        )

        from sciplot_core.doctor import doctor_payload
        from sciplot_core.studio import (
            export_studio_document,
            prepare_studio_document,
            publish_studio_export_run,
        )

        doctor = doctor_payload()
        checks.append(
            _check(
                "runtime_ready",
                "Required runtime dependencies and rule registry are ready",
                doctor.get("status") == "ready",
                detail={
                    "status": doctor.get("status"),
                    "ready_rules": (doctor.get("rule_summary") or {}).get("ready"),
                },
            )
        )
        from sciplot_core.policy import (
            DEFAULT_LOG_MINOR_MULTIPLIERS,
            DEFAULT_LOG_MINOR_TICK_COUNT,
            RHEOLOGY_FREQUENCY_RENDER_OPTIONS,
            UNIFIED_AXIS_LINEWIDTH_PT,
            UNIFIED_FONT_FAMILY,
            UNIFIED_FONT_SIZE_PT,
            UNIFIED_LEGEND_FONT_SIZE_PT,
            UNIFIED_LINE_WIDTH_PT,
            UNIFIED_MARKER_SIZE_PT,
            UNIFIED_MINOR_TICK_WIDTH_PT,
            UNIFIED_PANEL_LABEL_SIZE_PT,
            UNIFIED_TICK_WIDTH_PT,
        )

        log_tick_policy = {
            "subdivisions_per_decade": DEFAULT_LOG_MINOR_TICK_COUNT,
            "visible_minor_multipliers": list(DEFAULT_LOG_MINOR_MULTIPLIERS),
            "rheology_frequency_minor_tick_count": (
                RHEOLOGY_FREQUENCY_RENDER_OPTIONS.get("minor_tick_count")
            ),
        }
        checks.append(
            _check(
                "sparse_log_minor_tick_policy",
                "Log modulus axes retain four visible minor ticks per decade",
                DEFAULT_LOG_MINOR_TICK_COUNT == 5
                and DEFAULT_LOG_MINOR_MULTIPLIERS == (2.0, 4.0, 6.0, 8.0)
                and RHEOLOGY_FREQUENCY_RENDER_OPTIONS.get("minor_tick_count")
                == DEFAULT_LOG_MINOR_TICK_COUNT,
                detail=log_tick_policy,
            )
        )
        unified_style = {
            "font_family": UNIFIED_FONT_FAMILY,
            "font_size_pt": UNIFIED_FONT_SIZE_PT,
            "legend_font_size_pt": UNIFIED_LEGEND_FONT_SIZE_PT,
            "panel_label_size_pt": UNIFIED_PANEL_LABEL_SIZE_PT,
            "line_width_pt": UNIFIED_LINE_WIDTH_PT,
            "axis_linewidth_pt": UNIFIED_AXIS_LINEWIDTH_PT,
            "tick_width_pt": UNIFIED_TICK_WIDTH_PT,
            "minor_tick_width_pt": UNIFIED_MINOR_TICK_WIDTH_PT,
            "marker_size_pt": UNIFIED_MARKER_SIZE_PT,
        }
        checks.append(
            _check(
                "unified_figure_style_contract",
                "All templates use the same SciPlot typography, strokes, and marker size",
                unified_style
                == {
                    "font_family": "Arial",
                    "font_size_pt": 7.0,
                    "legend_font_size_pt": 6.0,
                    "panel_label_size_pt": 7.0,
                    "line_width_pt": 1.2,
                    "axis_linewidth_pt": 0.8,
                    "tick_width_pt": 0.8,
                    "minor_tick_width_pt": 0.8,
                    "marker_size_pt": 2.0,
                },
                detail=unified_style,
            )
        )
        qt_mainwindow_probe = _qt_mainwindow_probe()
        checks.append(
            _check(
                "qt_mainwindow_constructs",
                "The complete Veusz editor constructs without optional examples or macOS settings noise",
                qt_mainwindow_probe.get("passed") is True,
                detail=qt_mainwindow_probe,
            )
        )
        normal_mode = doctor.get("normal_mode") if isinstance(doctor.get("normal_mode"), dict) else {}
        checks.append(
            _check(
                "independent_mode",
                "Normal plotting remains independent and Codex-optional",
                normal_mode.get("frontend_default") == "independent"
                and normal_mode.get("codex_required") is False
                and normal_mode.get("user_switch_required") is False,
                detail=normal_mode,
            )
        )

        parser_probe = _semantic_parser_probe(run_root)
        checks.append(
            _check(
                "promoted_semantic_parsers",
                "Generated SAXS, Agilent GPC, impact, and explicit-intent swelling contracts parse deterministically",
                parser_probe.get("passed") is True,
                detail=parser_probe,
            )
        )

        scalar_probe = _scalar_field_render_probe(run_root)
        checks.append(
            _check(
                "scalar_field_render",
                "Synthetic XYZ data render through Veusz with visible contours and colorbar",
                scalar_probe.get("passed") is True,
                detail=scalar_probe,
            )
        )
        scalar_document = Path(str(scalar_probe.get("document") or ""))
        qt_scalar_document_probe = _qt_mainwindow_probe(scalar_document)
        checks.append(
            _check(
                "qt_scalar_vsz_loads",
                "The Studio GUI runtime loads a saved 2D scalar-field VSZ with its dataset and page",
                qt_scalar_document_probe.get("passed") is True,
                detail=qt_scalar_document_probe,
            )
        )

        from sciplot_core.qa import _normalized_label

        qa_label_probe = {
            "veusz_label": r"LS\_5CRW\_20W\_t1",
            "pdf_label": "LS_5CRW_20W_t1",
        }
        qa_label_probe["normalized_veusz_label"] = _normalized_label(qa_label_probe["veusz_label"])
        qa_label_probe["normalized_pdf_label"] = _normalized_label(qa_label_probe["pdf_label"])
        checks.append(
            _check(
                "veusz_pdf_label_equivalence",
                "Escaped Veusz labels match their rendered PDF text",
                qa_label_probe["normalized_veusz_label"] == qa_label_probe["normalized_pdf_label"],
                detail=qa_label_probe,
            )
        )

        from sciplot_core.workbench_contract import apply_request_patch

        option_provenance_probe = apply_request_patch(
            {
                "exports": ["pdf", "tiff_300"],
                "render_options": {"size": "60x55", "legend_position": "auto"},
                "explicit_render_option_keys": [],
            },
            render_options={"size": "120x55"},
        )
        checks.append(
            _check(
                "explicit_render_option_provenance",
                "A user-selected render option becomes authoritative without promoting semantic defaults",
                option_provenance_probe.get("explicit_render_option_keys") == ["size"]
                and (option_provenance_probe.get("render_options") or {}).get("size") == "120x55"
                and (option_provenance_probe.get("render_options") or {}).get("legend_position") == "auto",
                detail=option_provenance_probe,
            )
        )

        from sciplot_core.materials_rules import get_rule
        from sciplot_core.studio import _apply_studio_request_overrides

        override_project = run_root / "explicit_rule_override"
        override_project.mkdir(parents=True, exist_ok=True)
        override_request_path = override_project / "plot_request.json"
        previous_rule = get_rule("swelling_curve")
        previous_options = {
            **previous_rule.render_options,
            "x_label_override": previous_rule.x_axis.display_label,
            "y_label_override": previous_rule.y_axis.display_label,
            "size": "180x55",
        }
        override_request_path.write_text(
            json.dumps(
                {
                    "recipe": "auto",
                    "rule_id": previous_rule.rule_id,
                    "template": previous_rule.template,
                    "render_options": previous_options,
                    "explicit_render_option_keys": ["size"],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        _apply_studio_request_overrides(
            override_project,
            request_path=override_request_path,
            rule_id="saxs_profile",
        )
        overridden_request = json.loads(override_request_path.read_text(encoding="utf-8"))
        overridden_options = overridden_request.get("render_options") or {}
        checks.append(
            _check(
                "existing_project_explicit_rule_override",
                "An explicit rule replaces prior semantic defaults while preserving user render choices",
                overridden_request.get("rule_id") == "saxs_profile"
                and overridden_request.get("template") == "curve"
                and overridden_request.get("explicit_render_option_keys") == ["size"]
                and overridden_options.get("size") == "180x55"
                and overridden_options.get("x_label_override") == r"q (nm$^{-1}$)"
                and overridden_options.get("y_label_override") == "Intensity (a.u.)"
                and overridden_options.get("xscale") == "log"
                and overridden_options.get("yscale") == "log"
                and "marker_sequence" not in overridden_options,
                detail=overridden_request,
            )
        )

        fixture_path = run_root / "fixture" / "ftir_runtime_smoke.csv"
        fixture = _write_synthetic_ftir(fixture_path)
        prepared = prepare_studio_document(
            fixture_path,
            output_root=run_root / "projects",
            project_name="Synthetic FTIR runtime smoke",
        )
        project_dir = Path(str(prepared["project_dir"]))
        request_path = Path(str(prepared["request"]))
        document_path = Path(str(prepared["document"]))
        with document_path.open("a", encoding="utf-8") as handle:
            handle.write(f"\n{MANUAL_EDIT_MARKER}\n")

        export_payload = export_studio_document(document_path, formats=["pdf", "tiff_300"])
        exports = export_payload.get("exports") if isinstance(export_payload.get("exports"), list) else []
        studio_run = publish_studio_export_run(
            project_dir=project_dir,
            request_path=request_path,
            document_path=document_path,
            exports=exports,
        )
        manifest_path = Path(str(studio_run["manifest"]))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        semantic = manifest.get("semantic") if isinstance(manifest.get("semantic"), dict) else {}
        transform = manifest.get("transform_ledger") if isinstance(manifest.get("transform_ledger"), dict) else {}
        publication_intent = (
            manifest.get("publication_intent") if isinstance(manifest.get("publication_intent"), dict) else {}
        )
        delivery = manifest.get("delivery_package") if isinstance(manifest.get("delivery_package"), dict) else {}
        editable_vsz = delivery.get("editable_vsz") if isinstance(delivery.get("editable_vsz"), dict) else {}
        editable_path = Path(str(editable_vsz["path"])) if editable_vsz.get("path") else None
        raw_archive_value = (manifest.get("raw_archive") or {}).get("path")
        raw_archive_path = Path(str(raw_archive_value)) if raw_archive_value else None
        exported_formats = {str(item.get("format")) for item in exports if isinstance(item, dict)}
        exports_exist = all(
            isinstance(item, dict) and item.get("exists") is True and int(item.get("size_bytes") or 0) > 0
            for item in exports
        )
        delivery_layout = _delivery_layout_probe(delivery)

        checks.extend(
            [
                _check(
                    "semantic_rule_selected",
                    "Synthetic FTIR input selects the ready FTIR rule",
                    semantic.get("rule_id") == EXPECTED_RULE_ID,
                    detail={"selected": semantic.get("rule_id"), "expected": EXPECTED_RULE_ID},
                ),
                _check(
                    "vsz_reopen_export",
                    "Veusz reopens the canonical VSZ and exports the canonical format pair",
                    document_path.exists()
                    and int(prepared.get("series_count") or 0) > 0
                    and {"pdf", "tiff_300"} <= exported_formats
                    and exports_exist,
                    detail={
                        "document": str(document_path),
                        "series_count": prepared.get("series_count"),
                        "formats": sorted(exported_formats),
                    },
                ),
                _check(
                    "manual_edit_preserved",
                    "A saved VSZ edit is preserved in the editable delivery copy",
                    manifest.get("manual_edit_detected") is True
                    and MANUAL_EDIT_MARKER in document_path.read_text(encoding="utf-8")
                    and editable_path is not None
                    and editable_path.exists()
                    and MANUAL_EDIT_MARKER in editable_path.read_text(encoding="utf-8"),
                    detail={
                        "manual_edit_detected": manifest.get("manual_edit_detected"),
                        "editable_vsz": str(editable_path) if editable_path is not None else None,
                    },
                ),
                _check(
                    "exact_current_vsz_hash",
                    "The current, exported, and delivered editable VSZ hashes match",
                    manifest.get("exported_document_hash") == file_sha256(document_path)
                    and editable_vsz.get("hash_matches_export") is True,
                    detail={
                        "exported_document_hash": manifest.get("exported_document_hash"),
                        "current_document_hash": file_sha256(document_path),
                        "delivery_document_hash": editable_vsz.get("actual_hash"),
                    },
                ),
                _check(
                    "canonical_pdf_tiff_pair",
                    "Delivery contains a canonical PDF and 300 dpi TIFF pair",
                    _delivery_artifact(delivery, "canonical_pdf_tiff_pairs").get("exists") is True,
                    detail=_delivery_artifact(delivery, "canonical_pdf_tiff_pairs"),
                ),
                _check(
                    "minimal_delivery_layout",
                    "The user-facing delivery contains only four artifact groups and its Veusz launcher",
                    delivery_layout.get("passed") is True,
                    detail=delivery_layout,
                ),
                _check(
                    "qa_and_delivery_hashes",
                    "Artifact QA passes and its hashes match the delivery copies",
                    (manifest.get("qa") or {}).get("status") == "passed"
                    and _delivery_artifact(delivery, "qa_artifact_hashes_match_delivery").get("exists") is True,
                    detail={
                        "qa_status": (manifest.get("qa") or {}).get("status"),
                        "hash_gate": _delivery_artifact(delivery, "qa_artifact_hashes_match_delivery"),
                    },
                ),
                _check(
                    "delivery_complete",
                    "The portable delivery package is complete",
                    delivery.get("complete") is True,
                    detail={"path": delivery.get("path"), "complete": delivery.get("complete")},
                ),
                _check(
                    "runtime_lineage_recorded",
                    "Runtime transform and publication contracts are recorded",
                    transform.get("status") == "runtime_recorded"
                    and publication_intent.get("kind") == "sciplot_publication_intent"
                    and raw_archive_path is not None
                    and raw_archive_path.exists(),
                    detail={
                        "transform_status": transform.get("status"),
                        "publication_kind": publication_intent.get("kind"),
                        "raw_archive": str(raw_archive_path) if raw_archive_path is not None else None,
                    },
                ),
            ]
        )

        failure_probe_passed, failure_probe = _run_hash_failure_probe(
            Path(str(manifest["output"])),
            manifest,
        )
        checks.append(
            _check(
                "delivery_hash_failure_rejected",
                "A mismatched exported VSZ hash makes delivery incomplete",
                failure_probe_passed,
                detail=failure_probe,
            )
        )
    except Exception as exc:
        error = {"type": type(exc).__name__, "message": str(exc)}
        checks.append(
            _check(
                "runtime_exception",
                "The runtime smoke completed without an exception",
                False,
                detail=error,
            )
        )

    status = "passed" if checks and all(item["status"] == "passed" for item in checks) else "failed"
    payload = {
        "kind": "sciplot_runtime_smoke",
        "version": RUNTIME_SMOKE_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "status": status,
        "state": "ready" if status == "passed" else "needs_rule_repair",
        "fixture": fixture,
        "checks": checks,
        "summary": {
            "check_count": len(checks),
            "passed_count": sum(item["status"] == "passed" for item in checks),
            "failed_ids": [item["id"] for item in checks if item["status"] != "passed"],
        },
        "artifacts": {
            "run_root": str(run_root),
            "project_dir": str(project_dir) if project_dir is not None else None,
            "manifest": str(manifest_path) if manifest_path is not None else None,
            "summary": str(summary_path),
        },
        "error": error,
        "limitations": [
            "The generated FTIR and scalar-field tables are synthetic contract fixtures, "
            "not real-data evidence.",
            "This smoke proves one representative Studio lifecycle and a delivery hash failure path; "
            "it does not replace the complete ready-rule acceptance matrix.",
            "Lifecycle success and artifact QA do not establish blanket journal compliance.",
        ],
    }
    summary_path.write_text(
        json.dumps(json_safe(payload), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return payload


__all__ = ["run_runtime_smoke"]
