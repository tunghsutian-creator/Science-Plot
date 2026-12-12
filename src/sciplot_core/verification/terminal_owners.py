"""Changed-owner evidence for terminal preparation and Studio registry seams."""

from __future__ import annotations

from sciplot_core.verification.owner_model import ChangedOwner


_GENERIC_TERMINAL_PREPARATION_TESTS = (
    "tests/test_render_export_integrity.py",
    "tests/test_render_worksheet_selection.py",
    "tests/test_workflow_route_intent.py",
    "tests/test_render_worker_rejection.py",
    "tests/test_generic_prepared_terminal_source.py",
    "tests/test_artifact_raster_visibility.py",
    "tests/test_publication_visual_artifact_ownership.py",
    "tests/test_generic_single_task_plan.py",
    "tests/test_dsc_figure_plan_activation.py",
    "tests/test_dma_temperature_figure_plan_activation.py",
    "tests/test_impact_condition_figure_set.py",
    "tests/test_impact_terminal_data_contract.py",
    "tests/test_performance_workflow_activation.py",
    "tests/test_performance_terminal_worker_activation.py",
    "tests/test_studio_publish_inventory.py",
    "tests/test_studio_rule_contract_prepare.py",
    "tests/test_studio_snapshot_binding.py",
    "tests/test_rheology_workbook_stability.py",
    "tests/test_terminal_source_roles.py",
    "tests/test_terminal_request_literals.py",
    "tests/test_preparation_source_attestation.py",
)

GENERIC_TERMINAL_PREPARATION_OWNER = ChangedOwner(
    owner_id="generic_terminal_preparation",
    exact_paths=frozenset(
        {
            "src/sciplot_core/data_mapping/request_rebinding.py",
            "src/sciplot_core/render/__init__.py",
            "src/sciplot_core/render/export_files.py",
            "src/sciplot_core/render/panel_render.py",
            "src/sciplot_core/render/public_api.py",
            "src/sciplot_core/batch/run.py",
            "src/sciplot_recipes/__init__.py",
            "src/sciplot_core/studio_core/standalone_receipt.py",
            "src/sciplot_core/render/target_paths.py",
            "src/sciplot_core/veusz_worker/__main__.py",
            "src/sciplot_core/studio_core/prepare_generated.py",
            "src/sciplot_core/studio_core/publish_finalize.py",
            "src/sciplot_core/studio_core/publish_inventory.py",
            "src/sciplot_core/studio_core/publish_run.py",
            "src/sciplot_core/studio_core/publish_sources.py",
            "src/sciplot_core/studio_core/prepare_generated_transaction.py",
            "src/sciplot_core/studio_core/prepare_existing.py",
            "src/sciplot_core/studio_core/presentation_evidence.py",
            "src/sciplot_core/studio_core/figure_task_evidence.py",
            "src/sciplot_core/studio_core/registry_state.py",
            "src/sciplot_core/studio_core/series_request.py",
            "src/sciplot_core/studio_render/terminal_contract.py",
            "src/sciplot_core/studio_core/studio_prepare.py",
            "src/sciplot_core/preparation_source_attestation.py",
            "src/sciplot_core/terminal_source_attestation.py",
            "src/sciplot_core/terminal_request.py",
            "src/sciplot_core/terminal_source_binding.py",
            "src/sciplot_core/terminal_source_binding_wire.py",
            "src/sciplot_core/veusz_worker/operations.py",
            "src/sciplot_core/veusz_worker/cli.py",
            "src/sciplot_core/workflow/auto_split.py",
            "src/sciplot_core/workflow/request_rendering.py",
            "src/sciplot_core/workflow/rheology_terminal_validation.py",
            "src/sciplot_core/workflow/single_task_bundle.py",
            "src/sciplot_core/veusz_audit/series.py",
            "src/sciplot_core/qa/accessibility.py",
            "src/sciplot_core/qa/accessibility_checks.py",
            "src/sciplot_core/qa/artifacts.py",
            "src/sciplot_core/qa/publication_qa.py",
            "src/sciplot_core/qa/audit_support.py",
            "src/sciplot_core/qa/semantic_labels.py",
            "src/sciplot_core/semantic_sources/rheology_workbooks.py",
        }
    ),
    owned_test_paths=frozenset({
                                             *_GENERIC_TERMINAL_PREPARATION_TESTS,
                                             "tests/test_temperature_terminal_source_binding.py",
                                         }),
    pytest_targets=(
                                             *_GENERIC_TERMINAL_PREPARATION_TESTS,
                                             "tests/test_research_destination.py",
                                             'tests/test_native_setting_admission.py',
                                             "tests/test_performance_figure_plan_activation.py",
                                             "tests/test_studio_figure_task_chain.py",
                                             "tests/test_managed_document_science.py",
                                             "tests/test_temperature_terminal_source_binding.py::test_public_request_cannot_claim_prepared_terminal_source",
                                             "tests/test_temperature_terminal_source_binding.py::test_worker_binding_is_verified_once_at_worker_entry",
                                             "tests/test_temperature_terminal_source_binding.py::test_panel_seal_owns_single_parent_binding_validation",
                                             "tests/test_architecture_boundaries.py::test_terminal_source_binding_wire_has_only_two_runtime_importers",
                                             "tests/test_architecture_boundaries.py::test_veusz_worker_does_not_depend_on_the_studio_compatibility_facade",
                                             "tests/test_architecture_boundaries.py::test_veusz_worker_uses_named_studio_core_ports",
                                         ),
    final_milestone_gates=("smoke",),
    release_gates=("acceptance_rules", "full_pytest"),
)


__all__ = ["GENERIC_TERMINAL_PREPARATION_OWNER"]
