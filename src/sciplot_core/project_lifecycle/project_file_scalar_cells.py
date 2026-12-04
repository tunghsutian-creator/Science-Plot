"""Exact retained XYZ observations for one previously admitted scalar field."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE, XYZ, heatmap_column_ids
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_engine.description_scope import SCALAR_CELLS_SCOPE, scalar_cell_window
from sciplot_core.plot_engine.managed_delivery_data import PlotData, capture_plot_data
from sciplot_core.plot_ir.figure_document import figure_spec, is_figure
from sciplot_core.project_store import locators, state
from sciplot_core.project_store.io import STORE
from sciplot_core.source_tables.heatmap_tables import project_heatmap_grid

from .context import digest, repository_scope
from .contracts import RevisionToken
from .errors import EngineError

if TYPE_CHECKING:
    from .attached_repository import AttachedProjectRepository
    from .project_file import ProjectFileSession

_GRID_FIELDS = ("x_values", "y_values", "z_values", "grid_shape")


def _mark(document: dict[str, Any], spec: dict[str, Any] | None = None
          ) -> tuple[dict[str, Any], dict[str, Any]] | None:
    science = document["scientific"]
    if (document.get("plot_type") != "ManagedPlot" or not is_figure(document)
            or science["provenance"]["managed"].get("rule_id") != BOUND_HEATMAP_RULE
            or science["transforms"] or len(science["data_sources"]) != 1):
        return None
    spec = figure_spec(document) if spec is None else spec
    views = spec["views"]
    if spec["composition"]["kind"] != "single" or len(views) != 1 or len(views[0]["layers"]) != 1:
        return None
    layer, = views[0]["layers"]
    if (layer["role"] != "measurement" or not layer.get("visible", True)
            or len(layer["marks"]) != 1 or layer["marks"][0]["type"] != "scalar_grid"):
        return None
    return layer, layer["marks"][0]


def scalar_cell_targets(document: dict[str, Any], spec: dict[str, Any] | None = None) -> dict[str, Any]:
    """Advertise only scalar shape and IDs; the omitted Z unit needs the sealed dataset."""
    selected = _mark(document, spec)
    if selected is None:
        return {}
    layer, mark = selected
    return {mark["id"]: {"layer_id": layer["id"], "label": layer["label"], "color_range": mark["color_range"],
                         "grid_shape": [len(mark["grid"]["y_values"]), len(mark["grid"]["x_values"])]}}


def scalar_cell_report(session: "ProjectFileSession", document: dict[str, Any], spec: dict[str, Any], *,
                       scalar_colors: dict[str, Any]) -> dict[str, Any]:
    targets = {mark_id: {**item, "z_unit": scalar_colors[mark_id]["unit"]}
               for mark_id, item in scalar_cell_targets(document, spec).items() if mark_id in scalar_colors}
    if not targets:
        return {}
    return {"scalar_cell_report": {"selector": {"scope": SCALAR_CELLS_SCOPE, "expected_project_id": session.project_id,
                                                "expected_revision": RevisionToken.of(document).to_payload()},
                                   "targets": targets}}


def _invalid(detail: str) -> EngineError:
    return EngineError("project_file_scalar_cells_unavailable", detail, action="inspect_project_file")


def _sealed_ir(session: "ProjectFileSession", owner: "AttachedProjectRepository", document: dict[str, Any],
               envelope: dict[str, Any], *, prepared_ir_hash: str | None = None) -> PlotData:
    binding = envelope["binding"]
    if (envelope["document"] != document or binding["kind"] != "sciplot_managed_binding"
            or binding["canonical_sha256"] != digest(document)):
        raise _invalid("The selected scalar field does not match its exact saved figure.")
    ir = Path(binding["ir_path"])
    if ir != owner.attachment.cache / "state" / "ir" / (binding["ir_hash"] + ".json"):
        raise _invalid("The scalar PlotIR is not in its selected figure's archive namespace.")
    sha = session.opened_member_hashes().get(ir.relative_to(session.store.root / STORE).as_posix())
    if sha is None and (prepared_ir_hash is None or prepared_ir_hash != binding["ir_hash"]):
        raise _invalid("The selected scalar revision has no retained exact PlotIR.")
    # A prospective checkpoint can pass only the exact IR hash already checked
    # by its private native comparison, not pretend it came from the old ZIP.
    return capture_plot_data(ir, sha256=sha, expected={"ir_hash": binding["ir_hash"],
        **{key: document[key] for key in ("scientific_hash", "presentation_hash")}})


def _bound_xyz(owner: "AttachedProjectRepository", document: dict[str, Any], layer: dict[str, Any],
               data: PlotData) -> tuple[dict[str, Any], dict[str, Any], dict[str, list[float | None]], list[int]]:
    science = document["scientific"]
    original, = science["data_sources"]
    reference = science["provenance"]["binding"][BOUND_HEATMAP_RULE]
    indices = reference["column_indices"]
    columns = heatmap_column_ids(indices)
    if (set(reference) != {"column_indices"} or set(indices) != set(XYZ) or len(set(indices.values())) != 3
            or any(type(index) is not int or index < 0 for index in indices.values())
            or layer["dataset_id"] != original["source_id"] or layer["mappings"] != columns
            or "metadata_confirmations" in original):
        raise _invalid("The saved scalar field does not bind three distinct physical XYZ columns.")
    datasets = resolve_provenance_value(owner.attachment.root, document, "datasets")
    if (set(datasets) != {layer["dataset_id"]}
            or canonical_json_sha256(datasets, allow_nan=False) != canonical_json_sha256(data.ir["datasets"], allow_nan=False)):
        raise _invalid("The plotted XYZ dataset no longer matches the sealed original observations.")
    dataset = datasets[layer["dataset_id"]]
    provenance = dataset["provenance"]
    source, = provenance["sources"]
    table = original["table_selection"]
    first, end = table["data_start_row"], table["data_end_row"]
    rows = source["rows"]
    if (provenance["transforms"] or source["source_id"] != original["source_id"] or source["sha256"] != original["sha256"]
            or source["table_selection"] != table or rows != list(range(first, end)) or set(dataset["columns"]) != set(columns.values())
            or source["column_indices"] != {columns[axis]: index for axis, index in indices.items()}):
        raise _invalid("The sealed XYZ values lack their exact original table, columns or physical row sequence.")
    physical = {}
    values = {}
    for axis, column_id in columns.items():
        column = dataset["columns"][column_id]
        physical[axis] = {"column_id": column_id, "column_index": indices[axis], "label": column["label"], "unit": column["unit"]}
        values[axis] = column["values"]
    return original, physical, values, rows


def _source(session: "ProjectFileSession", binding: dict[str, Any], original: dict[str, Any]) -> dict[str, Any]:
    literal, version, alias = (original[key] for key in ("path", "sha256", "source_id"))
    generation = binding.get("_semantic_project_generation")
    table = original["table_selection"]
    with session.store._checked_locked() as (io, current, checked):
        selected = state.reachable(io, current, generation, checked=checked) if generation is not None else current
        identity, _, _ = locators.source_entry(io, selected, literal, expected_sha256=version, source_id=alias)
        locators.admitted_source_view(current, selected, identity, version)
    return {"source_id": identity, "source_alias": alias, "sha256": version,
            "file_name": Path(literal).name, "sheet": table["sheet"], "table_selection": table}


@dataclass(frozen=True)
class ScalarWitness:
    data: PlotData
    layer_id: str
    mark_id: str
    source: dict[str, Any]
    columns: dict[str, Any]
    color_range: list[float]
    _grid: dict[str, Any]
    _values: dict[str, list[float | None]]
    _rows: list[int]

    def _raw(self, row: int) -> dict[str, float | None]:
        index = row - self._rows[0]
        return {axis: self._values[axis][index] for axis in XYZ}

    def _color(self, value: float | None) -> float | None:
        lo, hi = self.color_range
        return lo if value is not None and value < lo else hi if value is not None and value > hi else value

    @property
    def grid_shape(self) -> list[int]:
        shape = self._grid["grid_shape"]
        if not isinstance(shape, list) or len(shape) != 2 or any(type(size) is not int for size in shape):
            raise _invalid("The verified scalar grid requires two integer dimensions.")
        return shape

    def raw_rows(self) -> Iterator[tuple[int, dict[str, float | None], dict[str, float | None]]]:
        """Physical records in original row order, including explicit blanks."""
        xs, ys = ({item: item for item in self._grid[axis + "_values"]} for axis in ("x", "y"))
        for row in self._rows:
            raw = self._raw(row)
            yield row, raw, {"x": xs[raw["x"]], "y": ys[raw["y"]], "z": self._color(raw["z"])}

    def cell(self, row: int, column: int) -> dict[str, Any]:
        x, y = self._grid["x_values"][column], self._grid["y_values"][row]
        source_row = self._grid["source_rows"][row][column]
        raw = self._raw(source_row) if source_row is not None else None
        z = raw["z"] if raw is not None else None
        return {"row_index": row, "column_index": column, "x": x, "y": y, "source_row_index": source_row,
                "status": "unobserved" if raw is None else "blank_z" if z is None else "measured", "raw": raw,
                "display": {"x": x, "y": y, "z": self._color(z)}}


def read_scalar_witness(session: "ProjectFileSession", owner: "AttachedProjectRepository", document: dict[str, Any], *,
                        envelope: dict[str, Any] | None = None, prepared_ir_hash: str | None = None) -> ScalarWitness:
    """Use committed data and source seals, never parse a workbook or paint a chart."""
    selection = _mark(document)
    if selection is None or owner.attachment.store is not session.store:
        raise EngineError("project_file_scalar_cells_unsupported", "Select a saved original-table scalar heatmap in this project.")
    layer, mark = selection
    root = owner.attachment.root
    try:
        with session.store._validation_window(), repository_scope(owner), owner.query_scope(root):
            if envelope is None:
                envelope = owner.load_revision(root, document["revision"])
            data = _sealed_ir(session, owner, document, envelope, prepared_ir_hash=prepared_ir_hash)
            original, columns, values, rows = _bound_xyz(owner, document, layer, data)
            source = _source(session, envelope["binding"], original)
        projected = project_heatmap_grid(mark["grid"]["x_values"], mark["grid"]["y_values"], values, original_rows=rows)
        retained = data.ir["scalar_grids"][mark["id"]]
        if (canonical_json_sha256({key: projected[key] for key in _GRID_FIELDS}, allow_nan=False) !=
                canonical_json_sha256({key: retained[key] for key in _GRID_FIELDS}, allow_nan=False)
                or retained["z_unit"] != columns["z"]["unit"] or retained["z_label"] != columns["z"]["label"]
                or retained["color_range"] != mark["color_range"]):
            raise _invalid("The original XYZ rows or color interval do not match the retained scalar grid.")
    except EngineError:
        raise
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise _invalid("The exact retained XYZ source or scalar PlotIR cannot be verified.") from exc
    return ScalarWitness(data, layer["id"], mark["id"], source, columns, mark["color_range"], projected, values, rows)


def read_scalar_cells(session: "ProjectFileSession", owner: "AttachedProjectRepository", document: dict[str, Any],
                      selector: dict[str, Any], *, envelope: dict[str, Any] | None = None) -> dict[str, Any]:
    """Read one exact current or historical scalar mark, in a bounded physical grid window."""
    targets = scalar_cell_targets(document)
    if selector["target"] not in targets:
        raise EngineError("project_file_scalar_cells_unsupported", "Choose the exact saved scalar mark ID.", targets=list(targets))
    window = selector.get("cell_window")
    limits = None
    if window is not None:
        try:
            limits = scalar_cell_window(window)
            ny, nx = targets[selector["target"]]["grid_shape"]
            if limits[1] > ny or limits[3] > nx:
                raise ValueError("Window outside the saved grid.")
        except ValueError as exc:
            raise EngineError("project_file_scalar_cells_range_invalid",
                              "Choose a half-open window of at most 100 cells within this saved grid.") from exc
    selected = read_scalar_witness(session, owner, document, envelope=envelope)
    result = {"kind": "sciplot_project_file_scalar_cells", "version": 1, "read_only": True,
              "project_id": session.project_id, "generation": session.opened_generation,
              "plot_id": document["plot_id"], "revision": document["revision"],
              "revision_token": RevisionToken.of(document).to_payload(), "mark_id": selected.mark_id,
              "layer_id": selected.layer_id, "grid_shape": selected.grid_shape, "color_range": selected.color_range,
              "z_unit": selected.columns["z"]["unit"], "display_policy": "linear_color_clamp",
              "source": selected.source, "columns": selected.columns}
    if limits is not None:
        y0, y1, x0, x1 = limits
        result.update(cell_window=window, cells=[selected.cell(y, x) for y in range(y0, y1) for x in range(x0, x1)])
    return result
