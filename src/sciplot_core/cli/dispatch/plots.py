"""Semantic plot CLI transport; no independent plotting or recovery decisions."""

from pathlib import Path
from shlex import quote
import sys
from typing import Any

from sciplot_core.cli.value_io import _print_json
from sciplot_core.plot_protocol.client import call
from sciplot_core.plot_protocol.rpc import MAX_REQUEST_BYTES, ProtocolError, RemoteError, decode


def _request(path: Path) -> dict[str, Any]:
    path = path.expanduser().resolve()
    with path.open("rb") as stream:
        raw = stream.read(MAX_REQUEST_BYTES + 1)
    if len(raw) > MAX_REQUEST_BYTES:
        raise ProtocolError(-32602, "rpc_frame_too_large", "Request JSON file exceeds 1 MiB.")
    value = decode(raw)
    if not isinstance(value, dict):
        raise ProtocolError(-32602, "invalid_json_file", "Request file must contain a JSON object.",
                            issues=[{"path": "/", "constraint": "object"}])
    return value


def dispatch_plot(args: Any, argv: list[str] | None = None) -> int | None:
    if args.command != "plot":
        return None
    action = args.plot_action
    if action == "editor":
        from sciplot_core.studio_core.runtime import maybe_reexec_with_qt_runtime

        maybe_reexec_with_qt_runtime(sys.argv[1:] if argv is None else argv)
        from sciplot_core.plot_editor import run_editor

        return run_editor(args.plot, socket_path=args.socket, timeout=args.timeout, figure_id=args.figure)
    if action == "serve":
        from sciplot_core.plot_protocol.server import serve

        serve(args.socket, idle_timeout=args.idle_timeout, request_timeout=args.request_timeout)
        return 0
    selected_export = action == "export" and (args.tiff or args.tiff_only or args.plotted_csv
        or args.editable_vsz or args.source_data or args.saved_revision or any(value is not None for value in (
            args.output_dir, args.plot_id, args.revision, args.project_id, args.revision_token, args.saved_receipt)))
    params: dict[str, Any] = {}
    if action in {"open", "append", "add-series", "replace-series-source"}:
        params["target"] = str(args.target.expanduser().absolute())
        if action == "append":
            params["expected_generation"] = args.expected_generation
        elif action in {"add-series", "replace-series-source"} and args.request is not None:
            if args.apply or getattr(args, "review_native", False) or any(getattr(args, field, None) is not None for field in
                                 ("plot_id", "revision", "expected_generation", "sheet", "x_column", "y_column",
                                  "sample", "label", "block_id", "replace_layer", "plan_id", "source_sha256")):
                raise ValueError("Use either --request or individual curve flags.")
            params["request"] = _request(args.request)
        elif action in {"add-series", "replace-series-source"}:
            required = ("plot_id", "revision", "expected_generation", "x_column", "y_column",
                        "sample" if action == "add-series" else "replace_layer")
            if any(getattr(args, field) is None for field in required):
                raise ValueError("The individual source change requires the exact plot, revision, generation, "
                                 "physical columns and " + ("sample." if action == "add-series" else "layer."))
            if args.archived_source is None:
                source_locator: dict[str, str | dict[str, str]] = {"source": str(args.source.expanduser().resolve())}
            else:
                source_locator = {"archived_source": dict(zip(("source_id", "sha256"), args.archived_source, strict=True))}
            native = getattr(args, "review_native", False)
            if native and args.apply:
                raise ValueError("Approve a native comparison with its exact --request instead of --apply.")
            params["request"] = {"mode": "apply" if args.apply else "plan",
                **({"review_native": True} if native else {}),
                **source_locator, "plot_id": args.plot_id,
                "base_revision": args.revision, "expected_generation": args.expected_generation,
                **{key: getattr(args, key) for key in ("sheet", "x_column", "y_column", "sample", "label",
                        "block_id", "replace_layer", "plan_id", "source_sha256") if getattr(args, key, None) is not None}}
        elif args.figure_id is not None:
            params["figure_id"] = args.figure_id
    elif action not in {"create", "deliver"}:
        params["plot"] = str(args.plot.expanduser().absolute())
    if action in {"open", "describe"}:
        description = {key: value for key, value in (("scope", args.scope), ("target", args.target_id),
            ("property", args.property), ("point_start", getattr(args, "point_start", None)),
            ("point_end", getattr(args, "point_end", None)), ("expected_project_id", getattr(args, "project_id", None)),
            ("expected_generation", getattr(args, "expected_generation", None))) if value is not None}
        if action == "open" and args.revision_token is not None:
            description["expected_revision"] = _request(args.revision_token)
        if action == "open" and getattr(args, "mark_locator", None) is not None:
            description["mark_locator"] = _request(args.mark_locator)
        if action == "open":
            window = {key: getattr(args, flag) for key, flag in (
                ("min", "peak_min"), ("max", "peak_max"), ("unit", "peak_unit")) if getattr(args, flag) is not None}
            if window:
                description["window"] = window
            if args.cell_window is not None:
                description["cell_window"] = dict(zip(
                    ("row_start", "row_end", "column_start", "column_end"), args.cell_window, strict=True))
            if args.polarity is not None:
                description["polarity"] = args.polarity
        if description:
            params["description"] = description
    if action in {"create", "append", "patch", "resume", "intent", "rollback", "decide", "deliver"}:
        params["request"] = _request(args.request)
        if action == "create":
            if args.project is not None:
                params["project"] = str(args.project.expanduser().absolute())
            for field in ("source", "profile", "out"):
                value = params["request"].get(field)
                if isinstance(value, str) and value.strip():
                    params["request"][field] = str(Path(value).expanduser().resolve())
            binding = params["request"].get("data_binding")
            if isinstance(binding, dict) and isinstance(binding.get("data_sources"), list):
                for source in binding["data_sources"]:
                    if isinstance(source, dict) and isinstance(source.get("path"), str) and source["path"].strip():
                        source["path"] = str(Path(source["path"]).expanduser().resolve())
    if selected_export:
        destination = str(args.output_dir.expanduser().absolute()) if args.output_dir is not None else None
        if args.source_data:
            if args.tiff_only or args.plotted_csv or args.editable_vsz:
                raise ProtocolError(-32602, "figure_handoff_invalid_request",
                                    "Use --source-data for PDF and traced observations, optionally with --tiff.")
            formats = ["pdf", "tiff_300", "source_data"] if args.tiff else ["pdf", "source_data"]
        elif args.plotted_csv:
            formats = ["plotted_csv"]
        elif args.tiff_only:
            formats = ["tiff_300"]
        elif args.editable_vsz:
            formats = ["editable_vsz"]
        else:
            formats = ["pdf", "tiff_300"] if args.tiff else ["pdf"]
        params["handoff"] = {"output_dir": destination, "plot_id": args.plot_id, "revision": args.revision, "formats": formats}
        if args.saved_receipt is not None:
            if any(value is not None for value in (args.revision_token, args.plot_id, args.revision, args.project_id)):
                raise ProtocolError(-32602, "figure_handoff_conflicting_selection",
                                    "Use --saved-receipt without a second plot or revision selection.")
            receipt = _request(args.saved_receipt)
            if (receipt.get("kind") != "sciplot_project_file_intent" or receipt.get("saved") is not True
                    or not {"revision", "revision_token", "project_id", "plot_id"} <= receipt.keys()):
                raise ProtocolError(-32602, "figure_handoff_saved_receipt_required",
                                    "Use a confirmed saved edit receipt from plot intent or plot resume.")
            params["handoff"].update(saved_revision=True, expected_project_id=receipt["project_id"],
                                     expected_revision=receipt["revision_token"],
                                     plot_id=receipt["plot_id"], revision=receipt["revision"])
        else:
            if args.project_id is not None:
                params["handoff"]["expected_project_id"] = args.project_id
            if args.revision_token is not None:
                params["handoff"]["expected_revision"] = _request(args.revision_token)
            if args.saved_revision:
                params["handoff"]["saved_revision"] = True
    method = {"open": "project.open", "append": "project.file-append", "add-series": "project.file-add-series",
              "replace-series-source": "project.file-replace-series-source"}.get(action, f"plot.{action}")
    try:
        result = call(method, params, socket_path=args.socket, direct=args.direct, timeout=args.timeout)
    except RemoteError as exc:
        if (action != "open" or args.json or exc.reason_code not in
                {"project_file_figure_ambiguous", "project_file_figure_not_found"}):
            raise
        print(f"Error: {exc}", file=sys.stderr)
        for choice in (exc.repair or {}).get("figures", []):
            print(f"  {choice.get('label') or choice['figure_id']}  --figure {quote(choice['plot_id'])}", file=sys.stderr)
        return 1
    _print_json(result)
    return 1 if result.get("status") in {"error", "blocked", "partial"} else 0
