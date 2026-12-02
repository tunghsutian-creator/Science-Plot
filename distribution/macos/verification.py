"""Fail-closed local application checks with durable failure evidence."""

from __future__ import annotations

import json
import os
import platform
import subprocess
from pathlib import Path

from distribution.macos.identity import bundle_snapshot, content_digest, file_hash
from distribution.macos.macho import audit_runtime
from distribution.macos.mcp_probe import verify_mcp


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


def verify_app(app: Path, evidence: Path, *, smoke: bool = False, candidate: bool = False) -> dict:
    app, evidence = app.resolve(), evidence.resolve()
    if evidence.is_relative_to(app):
        raise ValueError("Verification evidence must be outside the application")
    evidence.mkdir(parents=True, exist_ok=False)
    smoke_profile = "full" if smoke else "quick"
    connection_directory = evidence / "connection"
    report = {
        "kind": "sciplot_macos_verification", "version": 1, "status": "running",
        "app": str(app), "platform": {"system": platform.system(), "macos": platform.mac_ver()[0], "architecture": platform.machine()}, "checks": [],
        "launch_environment": "inherited Python/Qt/SciPlot paths removed; PATH contains system tools only",
        "runtime_smoke_requested": smoke, "runtime_smoke_profile": smoke_profile,
        "first_figure_required": candidate,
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
        manifest_path = app / "Contents/Resources/build-manifest.json"
        manifest = json.loads(manifest_path.read_text())
        report["build_manifest_sha256"] = file_hash(manifest_path)
        report["app_version"] = manifest.get("app_version")
        sources = manifest.get("source_file_hashes")
        if not isinstance(sources, dict) or not sources:
            raise ValueError("Missing build source identities")
        source_root = app / "Contents/Resources/app"
        for relative, expected in sources.items():
            path = (source_root / relative).resolve()
            if not path.is_relative_to(source_root) or not path.is_file() or file_hash(path) != expected:
                raise ValueError(f"Packaged source differs from build manifest: {relative}")
        # Check native closure before launching any bundled executable.
        report["native_dependencies"] = audit_runtime(app / "Contents/Resources")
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
        if bundle_snapshot(app) != before:
            raise RuntimeError("Application bytes or permissions changed during verification")
        report["status"] = "passed"
    except Exception as error:
        report.update(status="failed", error=f"{type(error).__name__}: {error}")
        raise
    finally:
        save()
    return report
