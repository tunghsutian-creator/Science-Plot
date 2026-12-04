"""Re-attest a sealed comparison from exact operands in an already-held Store."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, TypedDict

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_document.measured_comparison import SIDES
from sciplot_core.source_inspection.acquisition_independence import acquisition_schema

from .contracts import RevisionToken
from .errors import EngineError
from .project_file_measured_comparison import MEASURED_KEYS, MEASURED_VALUES, compare_measured, scalar_coordinate


if TYPE_CHECKING:
    from sciplot_core.panel_assembly.archive_selection import PanelWitness
    from .project_file import ProjectFileSession

_KINDS = MEASURED_KEYS.keys()
_RUN_FIELDS = ("run_id","record_kind","record","protocol_id")


def comparison_refresh_acquisition_schema() -> dict[str, Any]:
    """The same closed literal original-location selectors as the existing operator."""
    return acquisition_schema()


def _incompatible(reason: str, text: str, **detail: Any) -> EngineError:
    return EngineError("project_file_comparison_refresh_incompatible",text,comparison_reason=reason,**detail)


def _operand_tokens(selections: Iterable[tuple[RevisionToken, RevisionToken]], witnesses: tuple[PanelWitness, PanelWitness]
                    ) -> tuple[dict[str, RevisionToken], dict[str, RevisionToken]]:
    frozen, prospective = {}, {}
    for side, (previous, stated), witness in zip(SIDES, selections, witnesses, strict=True):
        candidate = RevisionToken.of(witness.envelope["document"])
        if (previous.plot_id!=stated.plot_id or stated.plot_id!=candidate.plot_id
                or previous.authority!=stated.authority or stated.authority!=candidate.authority
                or stated.revision < previous.revision
                or (stated.revision == previous.revision and stated != previous)
                or (candidate != stated and candidate.revision != stated.revision+1)):
            raise _incompatible("exact_operand_mismatch",
                                "Select the two original operand identities and their exact current correction witnesses.",
                                side=side,expected_operand=stated.to_payload(),observed_operand=candidate.to_payload())
        frozen[side],prospective[side] = previous,candidate
    return frozen,prospective


def _literal_retest(old_evidence: Mapping[str, object], prospective: Mapping[str, RevisionToken],
                    frozen: Mapping[str, RevisionToken], update: Mapping[str, object]) -> object:
    old_acquisition = old_evidence.get("acquisition")
    old_proof = old_evidence.get("acquisition_independence")
    explicit = update.get("acquisition")
    if (old_acquisition is None) != (old_proof is None):
        raise _incompatible("previous_acquisition_proof_missing",
                            "The earlier comparison lacks its exact recorded acquisition evidence.")
    if old_acquisition is not None and explicit is None:
        if any(prospective[side].scientific_hash != frozen[side].scientific_hash for side in SIDES):
            raise _incompatible("new_acquisition_selection_required",
                                "Re-select literal acquisition fields in the exact corrected originals; the old file SHA grants no new run authority.",
                                previous_acquisition=old_acquisition)
        return old_acquisition
    return explicit


def _verify_same_acquisitions(old_evidence: Mapping[str, Any], evidence: Mapping[str, Any],
                              frozen: Mapping[str, RevisionToken], prospective: Mapping[str, RevisionToken]) -> None:
    previous, current = (packet.get("acquisition_independence") for packet in (old_evidence,evidence))
    if previous is None:
        return
    if current is None:
        raise _incompatible("new_acquisition_selection_required",
                            "The refreshed pair needs literal recorded acquisition metadata for both sides.")
    for side in SIDES:
        old, new = previous[side],current[side]
        different = [field for field in _RUN_FIELDS if old[field] != new[field]]
        if different:
            raise _incompatible("acquisition_identity_changed",
                                "The corrected original belongs to a different recorded run or protocol; keep the old comparison historical.",
                                side=side,fields=different,before={k:old[k] for k in _RUN_FIELDS},
                                after={k:new[k] for k in _RUN_FIELDS})
        if frozen[side].scientific_hash == prospective[side].scientific_hash and old["regions"] != new["regions"]:
            raise _incompatible("unchanged_operand_footprint_changed",
                                "The other acquired operand must keep its exact measured cells and recorded headers.",
                                side=side)


def _group_conditions(evidence: Mapping[str, Any], side: str) -> set[tuple[str, str]]:
    return {(row["sample"],row["condition"]) for row in (
        *(pair[side] for pair in evidence["pairs"]),*evidence["unmatched"][side])}


def _numerical(evidence: Mapping[str, Any]) -> dict[str, object]:
    kind = evidence["kind"]
    coordinate = MEASURED_KEYS[kind]
    values = MEASURED_VALUES[kind]
    pairs = [{**{key:pair[key] for key in coordinate}, "delta":pair["delta"],
              **{side:{key:pair[side][key] for key in values} for side in SIDES}}
             for pair in evidence["pairs"]]
    unmatched = {side:[{key:row[key] for key in ("sample","reason",*coordinate,*values) if key in row}
                       for row in evidence["unmatched"][side]] for side in SIDES}
    return {"axes":evidence["axes"],"counts":evidence["counts"],
            "pairs":sorted(pairs,key=canonical_json_sha256),
            "unmatched":{side:sorted(rows,key=canonical_json_sha256) for side,rows in unmatched.items()}}


def _scalar_delta_changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, object]:
    old_pairs = {scalar_coordinate(row): row for row in before["pairs"]}
    new_pairs = {scalar_coordinate(row): row for row in after["pairs"]}
    for side in SIDES:
        old_unpaired, new_unpaired = (packet["unmatched"][side] for packet in (before, after))
        if {(scalar_coordinate(row), row["reason"]) for row in old_unpaired} != {
                (scalar_coordinate(row), row["reason"]) for row in new_unpaired}:
            raise _incompatible("scalar_measured_coverage_changed",
                                "The exact measured and blank-Z locations must remain the same.")
    if old_pairs.keys() != new_pairs.keys():
        raise _incompatible("scalar_pairing_changed",
                            "The new source versions must reproduce the same discrete X/Y pairs.")
    changes: list[dict[str, object]] = []
    count = 0
    for point, prior in old_pairs.items():
        new = new_pairs[point]
        if ([prior[side]["z"] for side in SIDES] != [new[side]["z"] for side in SIDES]):
            count += 1
            if len(changes) < 4:
                changes.append({"x": point[0], "y": point[1],
                                "before": {**{side: prior[side]["z"] for side in SIDES}, "delta": prior["delta"]},
                                "after": {**{side: new[side]["z"] for side in SIDES}, "delta": new["delta"]}})
    return {"quantity": after["axes"]["z"], "changed_pairs": count, "examples": changes}


def _summary(evidence: Mapping[str, object]) -> dict[str, object]:
    # Include method and exact counts, not an extra full public copy of every
    # physical source row. The new model owns the complete sealed evidence.
    return {key:evidence[key] for key in ("kind","condition","axes","counts","measurement_scope",
                                         "reference_revision","observed_revision","acquisition_independence")
            if key in evidence}


class RefreshedComparison(TypedDict):
    evidence: dict[str, Any]
    before: dict[str, object]
    after: dict[str, object]


def prepare_comparison_refresh(session: ProjectFileSession, old_evidence: dict[str, Any], reference: PanelWitness,
                               observed: PanelWitness, update: dict[str, Any], *,
                               prepared_scalar_irs: Mapping[str, str] | None = None) -> RefreshedComparison:
    """Prepare exact grouped, DMA or scalar comparison evidence. Never amend source or layout."""
    if (update.get("action") != "refresh" or old_evidence.get("status") != "comparable"
            or old_evidence.get("kind") not in _KINDS):
        raise _incompatible("unsupported_or_different_measurement_family",
                            "Only existing exact grouped replicate, DMA and scalar comparison methods can be refreshed here.")
    selections = ((RevisionToken.from_payload(old_evidence[side + "_revision"]),
                   RevisionToken.from_payload(update["operands"][side])) for side in SIDES)
    frozen, prospective = _operand_tokens(selections, (reference, observed))
    acquisition = _literal_retest(old_evidence,prospective,frozen,update)
    evidence = compare_measured(session,reference,observed,specimens=old_evidence["specimens"],
                                condition=old_evidence["condition"],comparison="match",acquisition=acquisition,
                                prepared_scalar_irs=prepared_scalar_irs)
    if evidence["status"] != "comparable":
        raise _incompatible(evidence["reason"],
                            "The corrected originals cannot reproduce this exact measured method. Keep the older comparison historical or repair the evidence.",
                            counts=evidence["counts"],ambiguous_keys=evidence.get("ambiguous_keys",[])[:10])
    if (evidence["kind"] != old_evidence["kind"] or evidence["axes"] != old_evidence["axes"]
            or evidence["measurement_scope"] != old_evidence["measurement_scope"]):
        raise _incompatible("comparison_method_changed",
                            "The prospective result changes the recorded measured quantities, units or comparison method.")
    _verify_same_acquisitions(old_evidence,evidence,frozen,prospective)
    if evidence["kind"] == "grouped" and any(
            _group_conditions(old_evidence,side)!=_group_conditions(evidence,side) for side in SIDES):
        raise _incompatible("grouped_conditions_changed",
                            "A selected specimen has a changed measured condition; the earlier comparison is not directly reusable.")
    after = {**_summary(evidence), "numeric_result_changed": _numerical(old_evidence) != _numerical(evidence)}
    if evidence["kind"] == "scalar":
        after["scalar_values"] = _scalar_delta_changes(old_evidence, evidence)
    return {"evidence": evidence, "before": _summary(old_evidence), "after": after}
