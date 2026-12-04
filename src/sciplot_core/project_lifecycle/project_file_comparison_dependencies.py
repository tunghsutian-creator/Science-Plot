"""Exact measured operands and current impact from the existing sealed comparison."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

from sciplot_core.plot_document.measured_comparison import EVIDENCE, RULE, SIDES, descriptor
from sciplot_core.plot_engine.content_store import resolve_provenance_value

from .context import repository_scope
from .contracts import RevisionToken
from .errors import EngineError

PENDING = "project_file_measured_comparison_pending"
MESSAGE = "A measured operand has changed. Review the comparison again or select its exact historical revision."
if TYPE_CHECKING:
    from .attached_repository import AttachedProjectRepository
    from .project_file import ProjectFileSession


class _SavedOperand(Protocol):
    @property
    def owner(self) -> AttachedProjectRepository: ...

    @property
    def envelope(self) -> dict[str, Any]: ...


_Operand = TypeVar("_Operand", bound=_SavedOperand, covariant=True)


class _OperandReader(Protocol[_Operand]):
    @property
    def session(self) -> ProjectFileSession: ...

    def selected_figure(self, token: RevisionToken, policy: str) -> _Operand: ...
    def _head(self, plot_id: str) -> _Operand | None: ...


def _stored_descriptor(root: Path, document: dict[str, Any]) -> object:
    return resolve_provenance_value(root, document, "binding")[RULE]


def comparison_descriptor(witness: _SavedOperand) -> object:
    """Read the exact compact dependency declaration without opening other studies."""
    owner = witness.owner
    with repository_scope(owner), owner.query_scope(owner.attachment.root):
        return _stored_descriptor(owner.attachment.root, witness.envelope["document"])


def affected_operand(binding: object, replacements: Mapping[str, object]) -> bool:
    """Decide whether a stored comparison may be affected before opening its sealed operands."""
    if isinstance(binding, dict):
        for side in SIDES:
            revision = binding.get(side + "_revision")
            if not isinstance(revision, dict) or not isinstance(revision.get("plot_id"), str):
                break
            if revision["plot_id"] in replacements:
                return True
        else:
            return False
    raise _unready()


def _unready() -> EngineError:
    return EngineError("figure_handoff_source_data_unready",
                       "The saved comparison no longer proves both exact original measurement revisions.")


def comparison_evidence(reader: _OperandReader[_Operand], witness: _SavedOperand,
                        binding: object = None) -> tuple[dict[str, Any], tuple[_Operand, _Operand]]:
    """Open both retained exact operands without treating an older one as current."""
    owner = witness.owner
    document = witness.envelope["document"]
    if owner.attachment.store is not reader.session.store:
        raise EngineError("project_file_comparison_scope_invalid", "Read the exact comparison in its own archive.")
    try:
        root = owner.attachment.root
        with reader.session.store._validation_window(), repository_scope(owner), owner.query_scope(root):
            if binding is None:
                binding = _stored_descriptor(root, document)
            evidence = resolve_provenance_value(root, document, EVIDENCE)
        if descriptor(evidence) != binding or evidence["status"] != "comparable":
            raise ValueError("The sealed comparison descriptor and evidence differ.")
        reference, observed = (reader.selected_figure(RevisionToken.from_payload(evidence[side + "_revision"]), "exact")
                               for side in SIDES)
        return evidence, (reference, observed)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise _unready() from exc


def _source_shape(doc: dict[str, Any]) -> list[tuple[str, str, object]]:
    return [(source["source_id"], source["path"], source["table_selection"])
            for source in doc["scientific"]["data_sources"]]


def comparison_dependency_impact(reader: _OperandReader[_Operand], witness: _SavedOperand, *,
                                 replacements: Mapping[str, dict[str, Any]] | None = None,
                                 witnessed: tuple[dict[str, Any], tuple[_Operand, _Operand]] | None = None) -> list[dict[str, Any]]:
    """Disclose each changed measured operand; native/presentation revision alone is not science."""
    document = witness.envelope["document"]
    if document["scientific"]["provenance"]["managed"]["rule_id"] != RULE:
        return []
    evidence, operands = witnessed or comparison_evidence(reader, witness)
    result = []
    for side, saved in zip(SIDES, operands, strict=True):
        before = saved.envelope["document"]
        token = RevisionToken.of(before)
        current = reader._head(token.plot_id)
        after = (replacements or {}).get(token.plot_id)
        if after is None and current is not None:
            after = current.envelope["document"]
        if after is not None and after["scientific_hash"] == before["scientific_hash"]:
            continue
        if after is None:
            change = "operand_missing"
        elif _source_shape(after) != _source_shape(before):
            change = "original_or_physical_scope"
        elif ([row["sha256"] for row in after["scientific"]["data_sources"]] !=
              [row["sha256"] for row in before["scientific"]["data_sources"]]):
            change = "raw_source_version"
        else:
            change = "condition_or_measurement"
        result.append({"role": side, "expected_revision": evidence[side + "_revision"],
                       "current_revision": RevisionToken.of(after).to_payload() if after else None, "change": change})
    return result
