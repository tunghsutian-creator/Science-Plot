"""Build and verify a relocatable macOS .app without installing host software."""

from __future__ import annotations

import argparse
import json
from importlib.metadata import distribution
import platform
import shutil
import sys
import tomllib
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path
from packaging.version import Version

from distribution.macos.entrypoints import compile_finder_launcher, write_entrypoints
from distribution.macos.macho import Relocator, audit_runtime
from distribution.macos.identity import bundle_snapshot, content_digest, file_hash, packaged_entrypoint_hashes, source_snapshot
from distribution.macos.verification import verify_app
from distribution.macos.runtime_files import QT_MODULES, copy_runtime
from distribution.macos.source_payload import (
    SCOPES, active_payload_path, check_exact_payload, copy_payload, expected_payload, source_members,
)



def build_app(repo: Path, output: Path) -> Path:
    if sys.platform != "darwin":
        raise RuntimeError("This builder supports the current macOS architecture only")
    if output.suffix != ".app" or output.exists():
        raise ValueError("--out must name a new .app path; existing bundles are never overwritten")
    for tool in ("otool", "install_name_tool", "codesign"):
        if shutil.which(tool) is None:
            raise RuntimeError(f"Build tool unavailable: {tool}")
    helpers = repo / "third_party/veusz/veusz/helpers"
    missing = [
        name for name in ("qtloops", "qtmml", "recordpaint", "threed", "_nc_cntr")
        if not any((helpers / (name + suffix)).is_file() for suffix in EXTENSION_SUFFIXES)
    ]
    if missing:
        raise RuntimeError(
            f"Missing compiled Veusz helpers: {', '.join(missing)}. "
            f"Build them for this Python and Qt runtime before packaging: {helpers}"
        )
    project = tomllib.loads((repo / "pyproject.toml").read_text())["project"]
    installed = distribution(project["name"])
    if Version(installed.version) != Version(project["version"]):
        raise RuntimeError(
            f"Installed {project['name']} metadata is {installed.version}, "
            f"but the build source is {project['version']}. Use a matching build environment."
        )
    members = source_members(repo, require_complete=True)
    before = {relative: file_hash(repo / relative) for relative in members}
    resources = output / "Contents/Resources"
    resources.mkdir(parents=True)
    copy_payload(repo, resources, members)
    print("Copying the interpreter, application and installed runtime dependencies…", flush=True)
    roots, inventory = copy_runtime(repo, resources, installed=installed)
    if source_snapshot(repo) != before:
        raise RuntimeError("Application source changed while copying; build again from stable source")
    copied = {target: before[name] for name, (target, role) in members.items() if role == "copied"}
    native_inputs = {target: before[name] for name, (target, role) in members.items() if role == "relocated"}
    check_exact_payload({path: {"sha256": digest} for path, digest in (copied | native_inputs).items()},
                        bundle_snapshot(resources, subtrees=SCOPES))
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    write_entrypoints(output, version, app_version=project["version"])
    compile_finder_launcher(output, source=resources / "distribution-source/launcher.c")
    print("Closing and relocating native dependencies…", flush=True)
    relocator = Relocator(resources, roots)
    binaries = relocator.run()
    native = {binary["path"]: binary for binary in binaries}
    for path, digest in native_inputs.items():
        if native.get(path, {}).get("source_sha256") != digest:
            raise ValueError(f"Relocated application source did not match the copy plan: {path}")
    entrypoints = packaged_entrypoint_hashes(output)
    aliases = {path: target for path, target in relocator.generated_links.items() if active_payload_path(path)}
    expected = expected_payload(copied, native_inputs, native, entrypoints, aliases)
    check_exact_payload(expected, bundle_snapshot(resources, subtrees=SCOPES))
    manifest = {
        "kind": "sciplot_macos_distribution",
        "version": 4,
        "entrypoint_file_hashes": entrypoints,
        "app_version": project["version"],
        "source_snapshot_sha256": content_digest(before),
        "python": sys.version,
        "architecture": platform.machine(),
        "build_macos": platform.mac_ver()[0],
        "source_pyproject_sha256": file_hash(repo / "pyproject.toml"),
        "source_file_hashes": copied,
        "relocated_source_paths": sorted(native_inputs),
        "generated_source_links": aliases,
        "dependencies": inventory,
        "qt_module_scope": sorted(QT_MODULES),
        "native_binaries": binaries,
        "runtime_dependency_audit": audit_runtime(resources),
        "signing": "ad_hoc_native_binaries_only; no Developer ID or notarization",
        "distribution_channel": "candidate",
        "claims": {
            "self_contained_runtime_dependencies": True,
            "clean_machine_installation_verified": False,
            "novice_usability_verified": False,
            "other_architectures_or_macos_versions_verified": False,
            "bit_reproducible_build": False,
        },
    }
    (resources / "build-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(f"Built {output} ({len(binaries)} native binaries)", flush=True)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--out", type=Path, required=True, help="New SciPlot.app path")
    parser.add_argument("--verify", type=Path, help="New verification evidence directory")
    parser.add_argument("--smoke", action="store_true", help="Also run the existing synthetic runtime smoke")
    parser.add_argument("--verify-existing", action="store_true", help="Verify an existing, optionally moved app")
    args = parser.parse_args()
    if (args.verify_existing or args.smoke) and args.verify is None:
        parser.error("--verify-existing and --smoke require --verify")
    app = args.out.expanduser().resolve()
    if not args.verify_existing:
        build_app(args.repo.expanduser().resolve(), app)
    if args.verify:
        print(json.dumps(verify_app(app, args.verify.expanduser().resolve(), smoke=args.smoke), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
