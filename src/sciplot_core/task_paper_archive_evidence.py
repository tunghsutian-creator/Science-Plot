"""Select and stage native archive evidence without issuing a paper."""
from collections.abc import Sequence
from contextlib import closing, nullcontext
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Protocol

from sciplot_core.foundation.canonical_paths import paths_overlap
from sciplot_core.delivery import native_snapshot
from sciplot_core.panel_assembly.archive_selection import PanelWitness, SelectedPage, SelectedPanel
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.managed_application import ManagedPlotApplication, managed_task_application
from sciplot_core.project_lifecycle.project_file_handoff import prepare_project_file_handoff
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_paper_contract import archive_paper_artifact_name, paper_stem


FigureSelection = tuple[ProjectFileSession, AttachedProjectRepository, dict[str, Any]]
PortfolioItem = tuple[FigureSelection | SelectedPage | SelectedPanel, PanelWitness | None, dict[str, Any]]


class FigureStager(Protocol):
    def __call__(self, service: ManagedPlotApplication, selection: FigureSelection,
                 item: dict[str, Any], out: Path, project_id: str, stage: Path, *,
                 historical: PanelWitness | None = None) -> dict[str, Any]: ...


def stage_figure(service: ManagedPlotApplication, selection: FigureSelection, item: dict[str, Any],
                 out: Path, project_id: str, stage: Path, *, historical: PanelWitness | None = None) -> dict[str, Any]:
    stem, token, formats = item["stem"], item["revision_token"], item["formats"]
    handoff = prepare_project_file_handoff(service, selection,
        {"output_dir": str(out), "plot_id": token["plot_id"], "revision": token["revision"],
         "expected_project_id": project_id, "expected_revision": token, "formats": formats,
         **({"saved_revision": True} if historical is not None else {})}, stage,
        name_for=partial(archive_paper_artifact_name, stem), selected_witness=historical)
    exports = handoff["exports"]
    kinds = [record["format"] for record in exports]
    if (set(kinds) != set(formats) or any(kinds.count(kind) != 1 for kind in formats if kind != "plotted_csv")
            or any(Path(record["path"]).parent != out for record in exports)):
        raise TaskControlError("paper_export_incomplete", "The archive exporter did not prepare the exact selected formats.")
    result = {**item, "exports": [{**record, "relative_path": Path(record["path"]).name}
                                  for kind in formats for record in exports if record["format"] == kind]}
    if "source_data" in formats:
        result.update(data_rows=handoff["data_rows"], pdf_sha256=handoff["pdf_sha256"])
    if "data_authority" in handoff:
        result["data_authority"] = handoff["data_authority"]
    if handoff.get("physical_markers"):
        result["physical_markers"] = handoff["physical_markers"]
    if "editable_vsz" in formats:
        result.update({key: handoff[key] for key in ("mode", "managed_project_included", "native_state_sha256")})
    return result


def plot_inputs(document, root, out):
    sources = []
    for source in document["scientific"]["data_sources"]:
        if any(paths_overlap(path, Path(source["path"])) for path in (root, out)):
            raise TaskControlError("paper_source_overlap", "The paper locations overlap a selected original data locator.")
        sources.append({key: source[key] for key in ("source_id", "sha256")})
    return sources


def portfolio_selection(session, request, root, *, native_evidence=False):
    from sciplot_core.panel_assembly.archive import hold_selected_page, hold_selected_panel
    from sciplot_core.panel_assembly.archive_selection import PageFigureReader, selected_page_inputs, selected_panel_inputs

    if session.project_id != request["expected_project_id"]:
        raise TaskControlError("paper_selection_changed", "This file does not contain the selected paper project.")
    out = Path(request["out"])
    reader = PageFigureReader(session,authenticate_native=native_evidence)
    observed_reader = PageFigureReader(session,authenticate_native=False) if native_evidence else reader
    result = []
    for index, item in enumerate(request["items"], 1):
        selected_reader = observed_reader if "reuse_from" in item else reader
        common = {**item, "order": index, "stem": paper_stem(index, item)}
        if item["kind"] in {"page", "panel"}:
            if item["kind"] == "panel":
                proof = hold_selected_panel(session, item["expected_page"], panel_id=item["panel_id"],
                                            policy=item["policy"], reader=selected_reader)
                page, declared = proof.page, (proof.panel,)
                if not page.selected and "source_data" in item["formats"]:
                    raise TaskControlError("paper_panel_source_data_not_available",
                                           "A selected artwork panel has no bound original scientific measurements.")
                inputs = {"panel_occurrence": selected_panel_inputs(proof)}
            else:
                page = proof = hold_selected_page(session,item["expected_page"],policy=item["policy"],
                                                  reader=selected_reader)
                declared = page.document["panels"]
                inputs = {"selected_page_inputs": selected_page_inputs(page,item["expected_page"])}
            panels = [{"panel_id": panel_id, "revision_token": RevisionToken.of(witness.envelope["document"]).to_payload(),
                       "source_versions": plot_inputs(witness.envelope["document"], root, out)}
                      for panel_id, witness in page.selected.items()]
            art = [{"panel_id": panel["id"], "asset": panel["source"],
                    "source_data": "External artwork; no original measurements."}
                   for panel in declared if panel["source"]["kind"] != "archive_figure"]
            result.append((proof,None,{**common,"name":page.name,"panels":panels,"artwork":art,**inputs}))
        else:
            token = RevisionToken.from_payload(item["expected_revision"])
            observed = reader.selected_figure(token, policy=item["policy"])
            head = reader._head(token.plot_id)
            assert head is not None
            # Waiting for a legacy document export isn't part of a portfolio review.
            # Select the saved figure's exact retained IR even when it is currently the head.
            historical = None
            if native_evidence:
                historical = (reader.retained_witness(head.owner, head.envelope, token)
                              if observed is head else observed)
            sources = plot_inputs(observed.envelope["document"], root, out)
            result.append(((session, head.owner, head.envelope["document"]), historical,
                           {**common, "revision_token": token.to_payload(), "source_versions": sources}))
    from sciplot_core.task_paper_recovery import paper_recovery_selection

    correction = paper_recovery_selection(session,request,result,observed_reader)
    return result,correction


def stage_portfolio(stage, selected, out, session, adoptions, *, stage_figure):
    from sciplot_core.task_paper_prior_issue import copy_prior_item

    # Prove and stage all adopted bytes before dispatching a native request.
    adopted = {item["order"]:copy_prior_item(adoptions[item["order"]],item,stage,out)
               for _,_,item in selected if item["order"] in adoptions}
    fresh = [row for row in selected if row[2]["order"] not in adoptions]
    if fresh:
        adopted.update((row["order"],{**row,"artifact_origin":{"kind":"native"}})
                       for row in stage_fresh_portfolio(stage, fresh, out, session, stage_figure=stage_figure))
    return [adopted[item["order"]] for _,_,item in selected]


def stage_fresh_portfolio(stage: Path, selected: Sequence[PortfolioItem], out: Path,
                          session: ProjectFileSession, *, stage_figure: FigureStager,
                          quality: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    from sciplot_core.panel_assembly.archive_render import archive_native_scope
    from sciplot_core.panel_assembly.archive_source_data import prepare_saved_page, prepare_saved_panel

    result = []
    with closing(managed_task_application()) as service, (getattr(service.backend,"native_scope",nullcontext)()), archive_native_scope():
        for proof, historical, item in selected:
            if item["kind"] == "figure":
                assert not isinstance(proof, (SelectedPage, SelectedPanel))
                result.append(stage_figure(service, proof, item, out, session.project_id, stage, historical=historical))
                continue
            with TemporaryDirectory(prefix=".page-", dir=stage.parent) as folder:
                prepare = prepare_saved_panel if item["kind"] == "panel" else prepare_saved_page
                if quality is None:
                    if item["kind"] == "panel":
                        assert isinstance(proof, SelectedPanel)
                        exported = prepare_saved_panel(session, proof, Path(folder), formats=item["formats"])
                    else:
                        assert isinstance(proof, SelectedPage)
                        exported = prepare_saved_page(session, proof, Path(folder), formats=item["formats"])
                else:
                    from sciplot_core.task_paper_quality import assess_placement

                    exported = assess_placement(prepare, session, proof, Path(folder), item, quality)
                    if exported is None:
                        continue
                names = {"pdf": "pdf", "tiff_300": "tiff", "source_data": "source_data"}
                files = []
                for fmt in item["formats"]:
                    key = names[fmt]
                    name = archive_paper_artifact_name(item["stem"], fmt)
                    expected = exported[f"{key}_sha256"]
                    native_snapshot.copy_sealed_file(Path(exported[key]), stage / name, expected)
                    files.append({"format": fmt, "path": str(out / name), "relative_path": name, "sha256": expected})
                marker_panels = {panel["id"]: panel["evidence"]["physical_markers"]
                                 for panel in exported.get("panels", []) if "physical_markers" in panel["evidence"]}
                result.append({**item, "exports": files,
                               **({"placement_quality": quality["placements"].get(item["order"], [])}
                                  if quality is not None else {}),
                               **({"physical_markers": marker_panels} if marker_panels else {}),
                               **{k: exported[k] for k in ("pdf_sha256", "data_rows", "tiff_source_pdf_sha256", "dpi")
                                  if k in exported}})
    return result
