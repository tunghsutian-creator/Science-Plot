"""Single publication boundary for one plot, a selection, or a manuscript."""

from contextlib import ExitStack, contextmanager, nullcontext
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from sciplot_core.delivery.install import figure_stage, install_new_delivery
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.rendering_contract.registry import capabilities
from . import project
from .delivery_index import table
from .snapshot import writable
from .figure import compile_plot, summary


def destination(output_dir, baseline=None, *, portable=False):
    if not isinstance(output_dir, (str, Path)) or not str(output_dir).strip():
        raise ValueError("Select a fresh output directory.")
    path = Path(output_dir).expanduser().absolute()
    dest = path.parent.resolve() / path.name
    if portable and dest.suffix.lower() == ".sciplot":
        raise ValueError(
            "Select a directory for --publish-to. Use --project-file to create a single .sciplot."
        )
    if dest.exists() or dest.is_symlink():
        raise FileExistsError("Select a fresh output directory.")
    if baseline and dest.is_relative_to(Path(baseline).expanduser().resolve()):
        raise ValueError("Keep a new output outside its baseline delivery.")
    return writable(dest)


def recheck(files):
    for p, digest in files.items():
        actual = project.read(p)[1] if p.suffix.lower() == ".sciplot" else file_sha256(p)
        if actual != digest:
            raise project.Conflict(f"{p.name} changed during publication.")


def worker(renderer=None):
    """Borrow a stream worker or own a one-shot worker through shutdown."""
    return nullcontext(renderer) if renderer is not None else Renderer()


@contextmanager
def publish(output_dir, inputs, *, kind, baseline=None, renderer=None):
    """Release only after successful painting and the final under-lock input checks."""
    dest = destination(output_dir, baseline)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with figure_stage(dest, prefix=f".sciplot-{kind}-") as stage:
        with worker(renderer) as active:
            yield dest, stage, active
        with ExitStack() as locks:
            for directory in sorted({p.parent for p in inputs if p.suffix.lower() == ".sciplot"}):
                locks.enter_context(project.directory_lock(directory))
            recheck(inputs)
            install_new_delivery(stage, dest)


def sample_names(fig):
    return {s["dataset_id"]: s.get("sample_id", s["sample"]) for s in fig["sources"]}


def layout_warnings(ir, qa):
    """Native checks include structural findings already recorded by the compiler."""
    warnings = list(ir["layout_qa"]["soft"])
    warnings.extend(w for w in qa.get("soft", []) if w not in warnings)
    return warnings


def render(fig, workspace, tiff, renderer, *, watch=None, svg=False):
    try:
        ir = compile_plot(fig)
        result = renderer.paint(
            ir,
            workspace,
            tiff,
            **({"watch": watch} if watch else {}),
            **({"svg": sample_names(fig)} if svg else {}),
        )
    except Exception as exc:
        exc.panel = fig["name"]
        raise
    qa = result["publication_qa"]
    warnings = layout_warnings(ir, qa)
    counts = {k: v["counts"] for k, v in qa.get("physical_markers", {}).items()}
    observed = {}
    if watch is not None:
        from .scene import observed_layout
        from sciplot_core.plot_grammar.current_view import crossing_warnings

        observed["layout"] = observed_layout(ir, qa)
        warnings.extend(crossing_warnings(ir))
    return {
        key: result[key]
        for key in ("ir_hash", "scientific_hash", "pdf_sha256", "tiff_300_sha256", "svg_sha256")
        if key in result
    } | {
        "scientific_audit": result["scientific_audit"]["status"],
        "publication_qa": qa["status"],
        "warnings": warnings,
        **observed,
        **({"marker_counts": counts} if counts else {}),
        **(
            {
                "watched": qa["watched"],
                "observed_counts": qa["observed_counts"],
                "regions": qa["regions"],
            }
            if watch
            else {}
        ),
    }


def panel_data(panel, evidence, *, include_width=False):
    fig = panel.figure
    # Inspection can evolve. The serialized evidence must retain its bound schema.
    physical = capabilities(fig["spec"].get("rendering_contract")).ink_aware
    state = summary(fig, physical_width=physical or include_width)
    if evidence["scientific_hash"] != state["scientific_hash"]:
        raise ValueError("Render and submitted data differ.")
    return {
        "project_id": panel.project_id,
        "generation": panel.generation,
        "rule_id": fig["rule_id"],
        **{k: state[k] for k in ("recipe_origin", "style_origin") if k in state},
        **state["revision_token"],
        **evidence,
        "sources": fig["sources"],
        "script": fig["script"],
        "datasets": fig["datasets"],
        **{k: state[k] for k in ("panel_size", "reference_lines", "composition") if k in state},
        "series": state["series"],
        "axes": state["axes"],
    }


def panel_files(stem, tiff, *, manuscript=False, svg=True, with_data=True, csv=True):
    image = f"figures/{stem}" if manuscript else stem
    files = {"pdf": image + ".pdf"}
    if manuscript and svg:
        files["svg"] = f"figures_svg/{stem}.svg"
    if tiff:
        files["tiff_300"] = image + ".tiff"
    if with_data:
        files["json"] = f"data/{stem}.json" if manuscript else "figure.data.json"
    if csv:
        files["csv"] = f"data/{stem}.csv" if manuscript else "values.csv"
    return files


def source_files(panel, evidence, files):
    if "json" in files:
        yield files["json"], project.encode(panel_data(panel, evidence))
    if "csv" in files:
        yield files["csv"], table(panel.figure)


def expected_hashes(panel, evidence, files, *, recorded=None):
    result = {
        name: evidence[role + "_sha256"]
        for role, name in files.items()
        if role in ("pdf", "tiff_300", "svg")
    }
    for name, raw in source_files(panel, evidence, files):
        digest = sha256(raw).hexdigest()
        if (
            recorded
            and name == files.get("json")
            and recorded.get(name) != digest
            and not capabilities(panel.figure["spec"].get("rendering_contract")).ink_aware
        ):
            # An interim exporter included physical widths when re-exporting
            # older bars. Rebuild those exact bytes too, never trust supplied fields.
            extended = project.encode(panel_data(panel, evidence, include_width=True))
            digest = sha256(extended).hexdigest()
        result[name] = digest
    return result


def write_panel(panel, stage, files, renderer):
    with TemporaryDirectory(dir=stage) as tmp:
        pdf = Path(tmp) / "figure.pdf"
        evidence = render(
            panel.figure, pdf.parent, "tiff_300" in files, renderer, svg="svg" in files
        )
        for role in ("pdf", "tiff_300", "svg"):
            if role in files:
                target = stage / files[role]
                pdf.with_suffix(target.suffix).rename(target)
    for name, raw in source_files(panel, evidence, files):
        (stage / name).write_bytes(raw)
    return evidence
