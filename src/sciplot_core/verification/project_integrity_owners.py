"""Focused owners for scientific metrics, current documents, and delivery."""

from __future__ import annotations

from sciplot_core.verification.owner_model import ChangedOwner


_INTAKE_PROJECT_TESTS = (
    "tests/test_curation_headless.py",
    "tests/test_curation_headless_native.py",
    "tests/test_intake_session_adapter.py",
    "tests/test_intake_session_publication.py",
    "tests/test_intake_confirmation_semantics.py",
    "tests/test_project_headless_export_command.py",
    "tests/test_intake_session_native.py",
    "tests/test_intake_path_safety.py",
    "tests/test_intake_atomic_packaging.py",
    "tests/test_intake_review_recovery.py",
    "tests/test_mechanical_intake_contract.py",
    "tests/test_source_recognition_contract.py",
)

_MATERIAL_METRIC_INTEGRITY_TESTS = (
    "tests/test_mechanical_source_facts.py",
    "tests/test_stress_relaxation_metrics.py",
    "tests/test_mechanical_figure_plan_activation.py",
    "tests/test_mechanical_facts_flow.py",
    "tests/test_mechanical_facts_flow_native.py",
    "tests/test_mechanical_task_options.py",
    "tests/test_curated_mechanical_workbooks.py",
    "tests/test_flexural_archive_creation.py",
    "tests/test_analysis_metric_observation.py",
)

_DELIVERY_PROJECT_INTEGRITY_TESTS = (
    "tests/test_plot_data_exports.py",
    "tests/test_delivery_identity.py",
    "tests/test_delivery_extra_formats.py",
    "tests/test_svg_canvas_units.py",
    "tests/test_delivery_output_identity.py",
    "tests/test_delivery_legacy_history_native.py",
    "tests/test_delivery_install.py",
    "tests/test_delivery_project_documents.py",
    "tests/test_delivery_editor_launcher.py",
    "tests/test_delivery_project_continuation.py",
    "tests/test_project_delivery_runtime.py",
    "tests/test_delivery_studio_lifecycle.py",
    "tests/test_project_export_use_case.py",
    "tests/test_project_publication_source_versions.py",
    "tests/test_saved_project_export_route.py",
    "tests/test_export_format_contract.py",
)

INTAKE_PROJECT_OWNER = ChangedOwner(
    owner_id="intake_project",
    path_prefixes=(
        "src/sciplot_core/intake/",
        'src/sciplot_core/intake_server/',
    ),
    exact_paths=frozenset({
        "src/sciplot_core/cli/parsers/intake.py", "src/sciplot_core/cli/dispatch/intake.py",
        "src/sciplot_core/acceptance/__init__.py",
        "src/sciplot_core/curate.py", "src/sciplot_core/acceptance/three_dpa_runs.py",
        "src/sciplot_core/cli/parsers/governance.py", "src/sciplot_core/cli/dispatch/governance.py",
        "tests/curation_fixture_helpers.py",
    }),
    owned_test_paths=frozenset({
                               *_INTAKE_PROJECT_TESTS,
                               "tests/test_maintenance_integrity.py",
                               "tests/test_browser_surface.py",
                           }),
    pytest_targets=(
                               *_INTAKE_PROJECT_TESTS,
                               "tests/test_torque_source_contract.py",
                               "tests/test_cli_surface.py",
                               "tests/test_readiness_registry_merge.py",
                               "tests/test_rule_certification.py",
                               "tests/test_rule_invocation_contract.py",
                               "tests/test_visual_review.py",
                               'tests/test_frontend_topology.py::test_headless_intake_domain_has_no_http_or_browser_adapter',
                           ),
    final_milestone_gates=("smoke",),
    release_gates=("acceptance_rules", "full_pytest"),
)


PROJECT_INTEGRITY_OWNERS = (
    ChangedOwner(
        owner_id="fixture_provenance_evidence",
        exact_paths=frozenset({
            "src/sciplot_core/evidence/__init__.py",
            "src/sciplot_core/evidence/provenance.py",
            "src/sciplot_core/evidence/evidence_status.py",
        }),
        owned_test_paths=frozenset({"tests/test_evidence_reports.py"}),
        pytest_targets=("tests/test_evidence_reports.py", "tests/test_rule_certification.py"),
        release_gates=("acceptance_rules", "full_pytest"),
    ),
    ChangedOwner(
        owner_id="assistant_history",
        exact_paths=frozenset({
            'src/sciplot_gui/studio_assistant_history/contracts.py',
            'src/sciplot_gui/studio_assistant_history/storage.py',
            'src/sciplot_gui/studio_assistant_history/validation.py',
            'src/sciplot_gui/studio_assistant_history/values.py',
            'src/sciplot_gui/studio_assistant_history/builder.py',
            'src/sciplot_gui/studio_assistant_history/operations.py',
        }),
        path_prefixes=("src/sciplot_core/assistant_history/", "tests/assistant_history_fixtures/"),
        owned_test_paths=frozenset({"tests/test_assistant_history.py"}),
        pytest_targets=(
            "tests/test_assistant_history.py", "tests/test_assistant_contract.py", "tests/test_ai_transport_lifecycle.py",
            "tests/test_assistant_disclosure_facts.py", "tests/test_iso_timestamps.py"),
        mypy_required=True,
        handoff_gates=("doctor",),
        final_milestone_gates=("smoke",),
        release_gates=("full_pytest",),
    ),
    ChangedOwner(
        owner_id="material_metric_integrity",
        exact_paths=frozenset(
            {
                "src/sciplot_core/materials_rules/metric_tables.py",
                "src/sciplot_core/materials_rules/curve_extrema_metrics.py",
                "src/sciplot_core/materials_rules/curve_peak_metrics.py",
                "src/sciplot_core/materials_rules/mechanical_metrics.py",
                "src/sciplot_core/materials_rules/stress_relaxation_metrics.py",
                "src/sciplot_core/materials_rules/mechanical_rules.py",
                "src/sciplot_core/semantic_sources/mechanical_fact_derivation.py",
                "src/sciplot_core/semantic_sources/mechanical_fact_models.py",
                "src/sciplot_core/semantic_sources/mechanical_materialization.py",
                "src/sciplot_core/mechanical_task_sources.py",
                "src/sciplot_core/semantic_sources/curated_mechanical_workbooks.py",
                "src/sciplot_core/semantic_sources/mechanical_sources.py",
                "src/sciplot_core/workflow/flexural_archive_figures.py",
                "src/sciplot_core/workflow/mechanical_summary_validation.py",
                "src/sciplot_core/task_flexural_archive.py",
            }
        ),
        owned_test_paths=frozenset(_MATERIAL_METRIC_INTEGRITY_TESTS),
        pytest_targets=(
            *_MATERIAL_METRIC_INTEGRITY_TESTS,
            "tests/test_tensile_workbook_directory.py",
            "tests/test_tga_scientific_transform.py",
            "tests/test_resolved_mechanical_figure_plan.py",
        ),
        final_milestone_gates=("smoke",),
        release_gates=("acceptance_rules", "full_pytest"),
    ),
    ChangedOwner(
        owner_id="delivery_project_integrity",
        path_prefixes=(
            "src/sciplot_core/delivery/",
            "src/sciplot_core/launchers/",
        ),
        exact_paths=frozenset({
            "src/sciplot_core/delivery_binding.py",
            "src/sciplot_core/output_contract.py",
            "src/sciplot_core/delivery_identity.py",
            "src/sciplot_core/policy/export_formats.py",
            "src/sciplot_core/qa/additional_exports.py",
            "src/sciplot_core/qa/raster_inspection.py",
            "tests/delivery_identity_helpers.py",
            "src/sciplot_core/studio_core/delivery_target.py",
            "src/sciplot_core/policy/__init__.py",
            "src/sciplot_core/policy/render_options.py",
            "src/sciplot_core/smoke/delivery.py",
            "src/sciplot_core/studio_core/project_export.py",
            "src/sciplot_core/studio_core/studio_command.py",
            "src/sciplot_core/cli/dispatch/interfaces.py",
            "src/sciplot_core/plot_data/exports.py",
            "src/sciplot_core/plot_data/spec_tables.py",
            "src/sciplot_core/plot_data/source_tables.py",
            'src/sciplot_core/qa/__init__.py',
            'src/sciplot_core/qa/format_pairing.py',
            'src/sciplot_core/qa/run.py',
            'src/sciplot_core/qa/tiff_inspection.py',
            'src/sciplot_core/studio_core/export_verification.py',
            'src/sciplot_core/studio_core/launchers.py',
            'src/sciplot_core/studio_core/publish_exports.py',
        }),
        owned_test_paths=frozenset(_DELIVERY_PROJECT_INTEGRITY_TESTS),
        pytest_targets=(
            *_DELIVERY_PROJECT_INTEGRITY_TESTS,
            "tests/test_mechanical_figure_plan_activation.py",
            "tests/test_managed_document_science.py",
            "tests/test_current_complete_tree_scope.py",
            "tests/test_project_root_identity.py",
            'tests/test_render_export_integrity.py',
            'tests/test_study_artifact_locations.py',
        ),
        handoff_gates=("doctor",),
        final_milestone_gates=("smoke",),
        release_gates=("acceptance_rules", "full_pytest"),
    ),
    ChangedOwner(
        owner_id="managed_document_science",
        path_prefixes=(
            "src/sciplot_core/source_coverage/",
            "src/sciplot_core/veusz_worker/spec_audit/",
        ),
        exact_paths=frozenset(
            {
                "src/sciplot_core/veusz_worker/cli.py",
                "src/sciplot_core/studio_core/publish_manifest.py",
                "src/sciplot_core/studio_core/guide_contracts.py",
                "src/sciplot_core/studio_core/qt_compat.py",
                "src/sciplot_core/studio_core/veusz_numeric_persistence.py",
                "src/sciplot_core/studio_core/veusz_spec_builder.py",
                "src/sciplot_core/studio_core/veusz_save.py",
                "src/sciplot_core/studio_core/veusz_data_import.py",
                "src/sciplot_core/performance_veusz/__init__.py",
                "src/sciplot_core/performance_veusz/spec_builder.py",
                "src/sciplot_core/performance_veusz/apply.py",
                "src/sciplot_core/veusz_worker/numeric_evidence.py",
                "src/sciplot_core/data_mapping_probe.py",
            }
        ),
        owned_test_paths=frozenset({"tests/test_source_replay_presentation.py", "tests/test_registered_mapping_task_sources.py", "tests/test_managed_document_science.py", "tests/test_document_audit_transport.py", "tests/test_native_numeric_precision.py",
        "tests/test_native_audit_source_versions.py",
        "tests/test_snapshot_consumer_source_versions.py",
    }),
        pytest_targets=("tests/test_source_replay_presentation.py", "tests/test_registered_mapping_task_sources.py", "tests/test_managed_document_science.py", "tests/test_document_audit_transport.py",
                        "tests/test_native_numeric_precision.py", "tests/test_table_ranges.py",
        "tests/test_native_audit_source_versions.py",
        "tests/test_snapshot_consumer_source_versions.py",
    ),
        handoff_gates=("doctor",),
        final_milestone_gates=("smoke",),
        release_gates=("acceptance_rules", "full_pytest"),
    ),
)


__all__ = ["INTAKE_PROJECT_OWNER", "PROJECT_INTEGRITY_OWNERS"]
