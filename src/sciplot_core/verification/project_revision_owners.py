"""Verification ownership for reviewed native project continuation."""

from sciplot_core.verification.owner_model import ChangedOwner


_REVIEWED_PROJECT_REVISION_TESTS = (
    "tests/test_delivery_recovery.py",
    "tests/test_delivery_recovery_native.py",
    "tests/test_document_style_transfer.py",
    "tests/test_style_transfer_projection.py",
    "tests/test_project_source_update.py",
    "tests/test_project_change_core_native.py",
    "tests/test_project_source_update_transaction.py",
    "tests/test_project_source_update_native.py",
    "tests/test_project_revision_cli.py",
    "tests/test_veusz_worker_thread_boundary.py",
)

PROJECT_REVISION_OWNERS = (
    ChangedOwner(
        owner_id="reviewed_project_revision",
        exact_paths=frozenset(
            {
                "src/sciplot_core/studio_core/delivery_recovery.py",
                "src/sciplot_core/studio_core/delivery_recovery_state.py",
                "src/sciplot_core/studio_core/source_update.py",
                "src/sciplot_core/studio_core/source_update_commit.py",
                "src/sciplot_core/studio_core/source_update_recovery.py",
                "src/sciplot_core/studio_core/source_update_review.py",
                "src/sciplot_core/studio_core/source_update_staging.py",
                "src/sciplot_core/studio_core/source_update_annotations.py",
                "src/sciplot_core/veusz_worker/style_transfer.py",
                "src/sciplot_core/veusz_worker/style_projection.py",
                "src/sciplot_core/studio_core/style_transfer_storage.py",
                "src/sciplot_core/studio_core/axis_presentation.py",
                "src/sciplot_core/studio_core/series_encoding_contract.py",
                "src/sciplot_core/veusz_runtime.py",
                "src/sciplot_core/cli/dispatch/project_revision.py",
                "src/sciplot_core/cli/parsers/interfaces.py",
            }
        ),
        owned_test_paths=frozenset(_REVIEWED_PROJECT_REVISION_TESTS),
        pytest_targets=(
            *_REVIEWED_PROJECT_REVISION_TESTS,
            "tests/test_task_source_update.py",
            "tests/test_annotation_operations.py",
            "tests/test_current_preparation_sources_native.py",
            "tests/test_mapping_execution_portability.py",
            "tests/test_source_pending_native.py",
            "tests/test_source_preview_replay.py",
            "tests/test_task_raw_replicate_source_update.py",
            "tests/test_task_source_control.py",
            "tests/test_current_complete_tree_scope.py",
            "tests/test_project_root_identity.py",
            "tests/test_architecture_boundaries.py",
            "tests/test_cli_surface.py",
        ),
        mypy_required=True,
        handoff_gates=("doctor",),
        final_milestone_gates=("smoke",),
        release_gates=("acceptance_rules", "full_pytest"),
    ),
    ChangedOwner(
        owner_id="bound_pdf_review",
        exact_paths=frozenset({
            "src/sciplot_core/visual_review/pdf_review_binding.py",
            "src/sciplot_core/visual_review/pdf_review_content.py",
            "src/sciplot_core/visual_review/pdf_review_files.py",
            "src/sciplot_core/cli/dispatch/pdf_review.py",
            "src/sciplot_core/cli/parsers/project.py",
            "src/sciplot_core/cli/dispatch/project.py",
            "src/sciplot_core/mcp_server/schemas.py",
            "src/sciplot_core/mcp_server/services.py",
        }),
        owned_test_paths=frozenset({"tests/test_pdf_review_binding.py", "tests/test_pdf_review_binding_native.py",
                                    "tests/test_pdf_review_interfaces.py", "tests/test_pdf_review_host_binding.py"}),
        pytest_targets=(
            "tests/test_pdf_review_annotations.py",
            "tests/test_pdf_review_binding.py",
            "tests/test_pdf_review_binding_native.py",
            "tests/test_pdf_review_interfaces.py",
            "tests/test_pdf_review_host_binding.py",
            "tests/test_project_control_cli.py::test_pdf_review_cli_routes_only_explicit_reference_arguments",
            "tests/test_project_control_cli.py::test_pdf_review_read_does_not_accept_an_unbound_pdf_path_option",
            "tests/test_mcp_server.py::test_pdf_review_mcp_adapter_reaches_same_local_owner_without_a_model",
            "tests/test_mcp_server.py::test_tool_discovery_uses_closed_shared_operation_schema",
        ),
        mypy_required=True,
        handoff_gates=("doctor",),
        final_milestone_gates=("smoke",),
        release_gates=("full_pytest",),
    ),
    ChangedOwner(
        owner_id="pymupdf_import_compatibility",
        exact_paths=frozenset(
            {
                "src/sciplot_core/qa/pdf_text.py",
                "src/sciplot_core/qa/pdf_inspection.py",
                "src/sciplot_core/qa/pdf_graphics.py",
                "src/sciplot_core/visual_review/__init__.py",
                "src/sciplot_core/visual_review/artifact_records.py",
                "src/sciplot_core/visual_review/pdf_annotations.py",
            }
        ),
        pytest_targets=(
            "tests/test_pdf_review_annotations.py",
            "tests/test_pdf_review_binding.py",
            "tests/test_pdf_review_binding_native.py",
            "tests/test_visual_review.py",
            "tests/test_artifact_raster_visibility.py",
            "tests/test_delivery_studio_lifecycle.py",
        ),
        handoff_gates=("doctor",),
        final_milestone_gates=("smoke",),
        owned_test_paths=frozenset({"tests/test_pdf_review_annotations.py"}),
        mypy_required=True,
    ),
)
