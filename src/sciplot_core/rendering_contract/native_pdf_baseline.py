"""Read the native PDF DPI only through the verified export and painter call chain."""
from __future__ import annotations

import ast
from collections.abc import Callable
from typing import Any

PUBLIC_EXPORT = "src/sciplot_core/studio_core/export_execution.py"


def _binds_name(node: ast.AST, name: str) -> bool:
    return (isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, (ast.Store, ast.Del))
            or isinstance(node, ast.alias) and (node.asname or node.name.split(".")[0]) == name
            or isinstance(node, ast.arg) and node.arg == name
            or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name
            or isinstance(node, ast.ExceptHandler) and node.name == name
            or isinstance(node, (ast.Global, ast.Nonlocal)) and name in node.names
            or isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name == name
            or isinstance(node, ast.MatchMapping) and node.rest == name)


def _require_static_export_module(tree: ast.Module) -> None:
    """Support the current adapter composition, not arbitrary module execution.

    Imports remain source-closure dependencies. Deferred annotations and literal
    defaults keep function declarations free of executable expressions.
    """
    future = ast.parse("from __future__ import annotations").body[0]
    if len(tree.body) < 2 or ast.get_docstring(tree) is None or ast.dump(tree.body[1]) != ast.dump(future):
        raise ValueError("PDF native export baseline changed structure.")
    for node in tree.body[2:]:
        if isinstance(node, ast.Import):
            continue
        if isinstance(node, ast.ImportFrom) and all(alias.name != "*" for alias in node.names):
            continue
        if isinstance(node, ast.FunctionDef):
            defaults = list(node.args.defaults) + [value for value in node.args.kw_defaults if value is not None]
            if node.name in {"export_studio_document", "_export_studio_document"}:
                grid = [value for arg, value in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True)
                        if arg.arg == "exact_scalar_grid"]
                if len(grid) != 1 or not isinstance(grid[0], ast.Constant) or grid[0].value is not False:
                    raise ValueError("PDF native export baseline changed structure.")
                defaults.remove(grid[0])
            if (not node.decorator_list and not getattr(node, "type_params", [])
                    and all(isinstance(value, ast.Constant) and value.value is None for value in defaults)):
                continue
        raise ValueError("PDF native export baseline changed structure.")


def _observed_export_owner(read_tree: Callable[[str], ast.Module], filename: str, public: ast.FunctionDef) -> ast.FunctionDef:
    """Admit only the current same-file export edge inside its observation scope."""
    _require_static_export_module(read_tree(filename))
    expected = ast.parse('''
from sciplot_core.source_coverage.native_file_snapshots import observed_native_document
arguments = ["export-document", str(document_path), "--formats", ",".join(normalize_export_formats(formats, default=()))]
if output_dir is not None:
    arguments.extend(["--out", str(output_dir.expanduser().resolve())])
if audit_spec_path is not None:
    arguments.extend(["--audit-spec", str(audit_spec_path)])
if exact_scalar_grid:
    arguments.append("--exact-scalar-grid")
with observed_native_document(arguments, document_path):
    return _export_studio_document(document_path, formats=formats, output_dir=output_dir,
                                   audit_spec_path=audit_spec_path, exact_scalar_grid=exact_scalar_grid)
''')
    body = ast.Module(body=public.body, type_ignores=[])
    name = "_export_studio_document"
    implementations = [node for node in read_tree(filename).body
                       if isinstance(node, ast.FunctionDef) and node.name == name]
    if ast.dump(body) != ast.dump(expected) or len(implementations) != 1 or public.decorator_list:
        raise ValueError("PDF native export baseline changed structure.")
    implementation = implementations[0]
    if implementation.decorator_list or any(node is not implementation and _binds_name(node, name)
                                           for node in ast.walk(read_tree(filename))):
        raise ValueError("PDF native export baseline changed structure.")
    return implementation


def pdf_export_default(read_tree: Callable[[str], ast.Module]) -> Any:
    """Follow only the public export symbol's closed native adapter edge.

    v1 source_file/source_symbol identify the original public entry. Its current
    facade forwards that symbol through the observed native adapter to its
    same-file implementation. Keep this provenance identity; audit real bytes.
    """
    public_file = PUBLIC_EXPORT

    def owner(filename: str) -> ast.FunctionDef:
        functions = [node for node in read_tree(filename).body
                     if isinstance(node, ast.FunctionDef) and node.name == "export_studio_document"]
        if len(functions) != 1:
            raise ValueError("PDF native export baseline changed structure.")
        return functions[0]

    def assignments(function: ast.FunctionDef) -> list[ast.Assign]:
        result = []
        for node in ast.walk(function):
            if not isinstance(node, ast.Assign):
                continue
            targets = [target for target in node.targets if isinstance(target, ast.Subscript)
                       and isinstance(target.slice, ast.Constant) and target.slice.value == "pdfdpi"]
            if targets:
                if (len(node.targets) != 1 or len(targets) != 1
                        or not isinstance(targets[0].value, ast.Name) or targets[0].value.id != "kwargs"):
                    raise ValueError("PDF native export baseline changed structure.")
                result.append(node)
        return result

    public = owner(public_file)
    direct = assignments(public)
    imports = [node for node in ast.walk(public) if isinstance(node, ast.ImportFrom)
               and node.level == 0 and node.module == "sciplot_core.studio_core.native_export_adapter"]
    if direct:
        if len(direct) != 1 or imports:
            raise ValueError("PDF native export baseline changed structure.")
        return ast.literal_eval(direct[0].value)
    if (len(imports) != 1 or len(imports[0].names) != 1
            or imports[0].names[0].name != "export_studio_document"
            or imports[0].names[0].asname != "export_private"):
        raise ValueError("PDF native export baseline changed structure.")
    alias = "export_private"
    imported_aliases = [node for node in ast.walk(public) if isinstance(node, ast.alias)
                       and (node.asname or node.name.split(".")[0]) == alias]
    if imported_aliases != [imports[0].names[0]]:
        raise ValueError("PDF native export baseline changed structure.")
    for node in ast.walk(public):
        if node is not imports[0].names[0] and _binds_name(node, alias):
            raise ValueError("PDF native export baseline changed structure.")
    calls = [node for node in ast.walk(public) if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Name) and node.func.id == "export_private"]
    forwarded = ast.parse("""export_private(document_path, formats=formats, output_dir=output_dir,
        audit_spec_path=audit_spec_path, **({"exact_scalar_grid": True} if exact_scalar_grid else {}))""", mode="eval").body
    if (len(calls) != 1 or ast.dump(calls[0]) != ast.dump(forwarded)
            or not isinstance(public.body[-1], ast.Return) or public.body[-1].value is not calls[0]):
        raise ValueError("PDF native export baseline changed structure.")
    adapter_file = "src/sciplot_core/studio_core/native_export_adapter.py"
    implementation = _observed_export_owner(read_tree, adapter_file, owner(adapter_file))
    tree = read_tree(adapter_file)
    name = "paint_native_format"
    painters = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name]
    if len(painters) != 1 or any(node is not painters[0] and _binds_name(node, name) for node in ast.walk(tree)):
        raise ValueError("PDF native export baseline changed structure.")
    call = ast.parse("paint_native_format(interface, fmt, temporary_path)").body[0]
    loops = [node for node in ast.walk(implementation) if isinstance(node, ast.For)
             and isinstance(node.iter, ast.Name) and node.iter.id == "normalized_formats"
             and isinstance(node.target, ast.Name) and node.target.id == "fmt"]
    paint_calls = [node for node in ast.walk(implementation) if isinstance(node, ast.Name) and node.id == name]
    if (len(loops) != 1 or len(paint_calls) != 1 or not any(ast.dump(step) == ast.dump(call) for step in loops[0].body)):
        raise ValueError("PDF native export baseline changed structure.")
    painter = painters[0]
    actual = assignments(painter)
    if len(actual) != 1 or not isinstance(actual[0].value, ast.Constant) or type(actual[0].value.value) is not int:
        raise ValueError("PDF native export baseline changed structure.")
    # Verify the PDF-only write reaches the actual Export call with the same kwargs.
    expected = ast.parse(f"""
_, dpi = export_suffix(fmt)
kwargs: dict[str, Any] = {{"page": [0]}}
if dpi is not None:
    kwargs["dpi"] = dpi
if fmt == "pdf":
    kwargs["pdfdpi"] = {actual[0].value.value}
interface.Export(str(destination), **kwargs)
if not destination.is_file() or destination.stat().st_size <= 0:
    raise RuntimeError(f"Veusz did not create a non-empty {{fmt}} export.")
""")
    if ast.get_docstring(painter) is None or [ast.dump(step) for step in painter.body[1:]] != [ast.dump(step) for step in expected.body]:
        raise ValueError("PDF native export baseline changed structure.")
    return ast.literal_eval(actual[0].value)
