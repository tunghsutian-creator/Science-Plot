"""Fail-closed local application checks with durable failure evidence."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import subprocess
from pathlib import Path

from distribution.macos.identity import application_payload, bundle_snapshot, content_digest, file_hash, packaged_entrypoint_hashes
from distribution.macos.macho import audit_runtime
from distribution.macos.mcp_probe import verify_mcp
from distribution.macos.source_payload import FINDER, check_exact_payload, expected_payload


def isolated_environment() -> dict[str, str]:
    return {
        key: value for key, value in os.environ.items()
        if not key.startswith(("SCIPLOT_", "PYTHON", "QT_", "DYLD_", "QML"))
    } | {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}


def validate_command_result(name: str, result: subprocess.CompletedProcess) -> dict:
    if result.returncode:
        raise RuntimeError(f"{name} exited {result.returncode}; inspect its saved stdout/stderr")
    payload = json.loads(result.stdout)
    if not isinstance(payload, dict):
        raise ValueError(f"{name} returned a non-object JSON result")
    if name == "doctor":
        valid = payload.get("status") == "ready"
    elif name == "welcome":
        valid = payload.get("doctor_status") == "ready" and payload.get("mcp_available") is True
    elif name == "runtime_smoke":
        valid = payload.get("kind") == "sciplot_runtime_smoke" and payload.get("status") == "passed"
    else:
        raise ValueError(f"Unknown packaged verification check: {name}")
    if not valid:
        raise RuntimeError(f"{name} did not report successful checks")
    return payload


def _verify_finder_launch(app: Path, evidence: Path) -> dict:
    launcher = app / "Contents/MacOS/SciPlotLauncher"
    result = subprocess.run([str(launcher), "--verify-bundled-entrypoint"], cwd=evidence,
                            env=isolated_environment(), capture_output=True, text=True, timeout=60)
    (evidence / "finder_launch.stdout.json").write_text(result.stdout)
    (evidence / "finder_launch.stderr.log").write_text(result.stderr)
    if result.returncode:
        raise RuntimeError(f"finder_launch exited {result.returncode}; inspect its stdout/stderr")
    payload = json.loads(result.stdout)
    resources = app / "Contents/Resources"
    runtime = resources / "runtime"
    if (not isinstance(payload, dict) or payload.get("kind") != "sciplot_bundled_finder_entrypoint"
            or Path(payload.get("finder", "")) != resources / FINDER
            or Path(payload.get("python", "")) != (runtime / "bin/python3").resolve()):
        raise ValueError("Finder launcher did not execute this bundle's own Python and Finder entrypoint")
    qt_core = Path(payload.get("qt_core", ""))
    if (not qt_core.is_relative_to(runtime) or qt_core.resolve() != qt_core or not qt_core.is_file()
            or qt_core.parent.name != "PyQt6" or not qt_core.name.startswith("QtCore.")):
        raise ValueError("Finder launcher did not import this bundle's QtCore extension")
    return {"status": "passed", "launcher": str(launcher), **payload, "gui_created": False}


def verify_app(app: Path, evidence: Path, *, smoke: bool = False, candidate: bool = False,
               expected_bundle_sha256: str | None = None, codex: Path | None = None) -> dict:
    app, evidence = app.resolve(), evidence.resolve()
    if evidence.is_relative_to(app):
        raise ValueError("Verification evidence must be outside the application")
    if codex is not None and not candidate:
        raise ValueError("Scripted Codex evidence needs the existing full native candidate workflow")
    evidence.mkdir(parents=True, exist_ok=False)
    smoke_profile = "full" if smoke else "quick"
    connection_directory = evidence / "connection"
    report = {
        "kind": "sciplot_macos_verification", "version": 1, "status": "running",
        "app": str(app), "platform": {"system": platform.system(), "macos": platform.mac_ver()[0], "architecture": platform.machine()}, "checks": [],
        "launch_environment": "inherited Python/Qt/SciPlot paths removed; PATH contains system tools only",
        "runtime_smoke_requested": smoke, "runtime_smoke_profile": smoke_profile,
        "first_figure_required": candidate, "codex_transport_requested": codex is not None,
        "clean_machine_test": "not_performed", "novice_user_test": "not_performed",
        "signing_assessed": False, "developer_id_signed": None, "notarized": None,
    }
    report_path = evidence / "verification.json"

    def save() -> None:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    save()
    try:
        before = bundle_snapshot(app)
        report["bundle_sha256"] = content_digest(before)
        if expected_bundle_sha256 is not None and report["bundle_sha256"] != expected_bundle_sha256:
            raise ValueError("Archived application differs from the verified release input")
        manifest_path = app / "Contents/Resources/build-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        report["build_manifest_sha256"] = file_hash(manifest_path)
        report["app_version"] = manifest.get("app_version")
        sources = manifest.get("source_file_hashes")
        if not isinstance(sources, dict) or not sources:
            raise ValueError("Missing build source identities")
        complete = manifest.get("version") == 4
        claimed = manifest.get("entrypoint_file_hashes")
        if complete:
            natives = {record["path"]: record for record in manifest["native_binaries"]}
            expected = expected_payload(sources, manifest["relocated_source_paths"], natives,
                                        claimed, manifest["generated_source_links"])
            check_exact_payload(expected, application_payload(before))
            report["source_payload"] = {"status": "passed", "scope": "complete_packaged_application_sources",
                                        "members": len(expected)}
        else:
            prefix = "Contents/Resources/app/"
            for relative, expected in sources.items():
                path = Path(relative)
                if (path.is_absolute() or ".." in path.parts
                        or before.get(prefix + relative, {}).get("sha256") != expected):
                    raise ValueError(f"Packaged source differs from build manifest: {relative}")
            report["source_payload"] = {"status": "partial", "scope": "legacy_recorded_sources_only",
                                        "members": len(sources)}
        entrypoints = packaged_entrypoint_hashes(app, legacy_flat_welcome=not complete)
        if manifest.get("version") in (3, 4) or claimed is not None:
            if claimed != entrypoints:
                raise ValueError("Packaged entrypoint differs from the build manifest")
        elif candidate:
            raise ValueError("This build manifest predates concrete launch verification; rebuild the release candidate")
        else:
            report["finder_launch"] = {"status": "not_recorded", "reason": "legacy_manifest"}
        report["entrypoint_file_hashes"] = entrypoints
        # Check native closure before launching any bundled executable.
        report["native_dependencies"] = audit_runtime(app / "Contents/Resources")
        if claimed is not None:
            report["finder_launch"] = _verify_finder_launch(app, evidence)
        commands = [
            ("doctor", ["doctor", "--json"]),
            ("welcome", ["--welcome", "--out", str(connection_directory), "--no-open"]),
            # The quick profile actually exports with headless Qt. A requested
            # full smoke also covers that runtime; do not run both.
            ("runtime_smoke", ["smoke", "--profile", smoke_profile, "--out", str(evidence / "smoke"), "--json"]),
        ]
        command = app / "Contents/MacOS/sciplot"
        for name, arguments in commands:
            print(f"Verifying {name}…", flush=True)
            record = {"name": name, "status": "running"}
            report["checks"].append(record)
            save()
            try:
                result = subprocess.run(
                    [str(command), *arguments], cwd=evidence, env=isolated_environment(),
                    capture_output=True, text=True, timeout=900,
                )
                (evidence / f"{name}.stdout.json").write_text(result.stdout)
                (evidence / f"{name}.stderr.log").write_text(result.stderr)
                record["returncode"] = result.returncode
                payload = validate_command_result(name, result)
                if name == "runtime_smoke" and payload.get("profile", "full") != smoke_profile:
                    raise RuntimeError("The bundle ran a different native smoke profile")
                record["status"] = "passed"
            except Exception as error:
                if isinstance(error, subprocess.TimeoutExpired):
                    for suffix, value in (("stdout.json", error.stdout), ("stderr.log", error.stderr)):
                        path = evidence / f"{name}.{suffix}"
                        if isinstance(value, bytes):
                            path.write_bytes(value)
                        else:
                            path.write_text(value or "")
                record.update(status="failed", error=str(error))
                raise
            finally:
                save()
        print("Verifying bundled Daily first figure…" if candidate
              else "Verifying MCP stdio discovery and task capabilities…", flush=True)
        options = {"first_figure_directory": evidence / "first-figure"} if candidate else {}
        report["mcp"] = verify_mcp(command, isolated_environment(), connection_directory, **options)
        if report["mcp"].get("status") != "passed":
            raise RuntimeError("Bundled MCP verification failed")
        if candidate and report["mcp"].get("first_figure", {}).get("status") != "passed":
            raise RuntimeError("Bundled Daily first-figure workflow did not pass")
        if codex is not None:
            from distribution.macos.codex_probe import verify_codex
            from distribution.macos.codex_transport_receipt import read_transport_receipt

            print("Verifying fresh scripted Codex transport against the saved Daily receipt…", flush=True)
            receipt = read_transport_receipt(report["mcp"], evidence, command)
            report["codex_transport"] = asyncio.run(
                verify_codex(codex, connection_directory, command, evidence / "codex-transport", receipt=receipt))
            if report["codex_transport"]["status"] != "passed":
                raise RuntimeError("Fresh scripted Codex transport did not recover the exact native receipt")
        if bundle_snapshot(app) != before:
            raise RuntimeError("Application bytes or permissions changed during verification")
        report["status"] = "passed"
    except Exception as error:
        report.update(status="failed", error=f"{type(error).__name__}: {error}")
        raise
    finally:
        save()
    return report
