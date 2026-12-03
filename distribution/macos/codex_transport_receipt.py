"""Read a previously qualified synthetic edit without repeating its native workflow."""

from dataclasses import dataclass
import json
from pathlib import Path

from distribution.macos.identity import file_hash
from distribution.macos.mcp_probe import ToolCall, tool_contract_digest


@dataclass(frozen=True)
class TransportReceipt:
    project: Path
    request: dict
    figure: dict
    revision_token: dict
    published: dict[Path, str]
    tool_count: int
    tool_contract_sha256: str
    task_contract_sha256: str

    def verify_files(self) -> None:
        for path, digest in self.published.items():
            if path.resolve() != path or not path.is_file() or file_hash(path) != digest:
                raise RuntimeError("The qualified first-figure evidence no longer matches its recorded file seals")


def read_transport_receipt(mcp: dict, evidence: Path, command: Path) -> TransportReceipt:
    """Hold the exact build, advertised tool contract and read-only archive receipt."""
    try:
        first = mcp["first_figure"]
        qualified = first["read_only_transport_receipt"]
        saved = first["figure"]
        project = Path(first["project"])
        request = qualified["request"]
        root = evidence / "first-figure"
        if (mcp["status"], mcp["transport"], mcp["profile"], mcp["command_sha256"]) != (
                "passed", "mcp_stdio", "daily", file_hash(command)):
            raise ValueError("The qualified MCP receipt refers to a different official executable or profile")
        if (first["status"] != "passed" or first["recovery"]["status"] != "already_saved"
                or first["claim"] != "synthetic_first_figure_over_stdio_not_real_ai_client_acceptance"
                or first["recovery"]["transport_restart"]["claim"] != "closed_and_restarted_official_stdio_and_plot_engine"
                or saved["project_file"] != str(project) or project.parent != root / "reopened project"
                or project.name != "SciPlot-first-figure.sciplot"
                or set(request) != {"plot_id", "base_revision", "idempotency_key",
                                    "expected_project_id", "expected_revision"}
                or request["plot_id"] != saved["plot_id"] or request["expected_project_id"] != saved["project_id"]
                or request["expected_revision"] != first["recovery"]["previous_revision_token"]):
            raise ValueError("The candidate receipt does not identify the qualified saved synthetic edition")
        published = {project: qualified["project_sha256"]}
        for kind, folder in (("current", "current-r1-native"), ("historical", "saved-r0-native")):
            version = first["publication"][kind]
            if set(version["files"]) != {"pdf", "tiff_300", "source_data"}:
                raise ValueError("The candidate receipt lacks its native publication trios")
            for name, value in version["files"].items():
                path = Path(value)
                if path.parent != root / folder:
                    raise ValueError("Use the exact retained native first-figure evidence")
                if path in published:
                    raise ValueError("The qualified native publication trios must contain six distinct artifact paths")
                published[path] = version["hashes"][name]
        result = TransportReceipt(project, request, saved, first["recovery"]["revision_token"], published,
                                  mcp["tool_count"], mcp["tool_contract_sha256"], mcp["task_contract_sha256"])
    except (KeyError, TypeError, OSError) as exc:
        raise ValueError("The verification predates the exact read-only Codex transport receipt; qualify this candidate once") from exc
    result.verify_files()
    return result


async def qualify_codex_connection(call: ToolCall, server: dict, receipt: TransportReceipt) -> dict:
    """Inspect native receipt once via the fresh client, without reauthoring or export."""
    tools = server["tools"]
    if (server.get("toolsError") is not None or not isinstance(tools, dict) or len(tools) != receipt.tool_count
            or any(tool.get("name") != name for name, tool in tools.items())
            or tool_contract_digest(list(tools.values())) != receipt.tool_contract_sha256):
        raise RuntimeError("The fresh Codex client did not see the exact qualified Daily tool contracts")
    capabilities = await call("sciplot_capabilities", {})
    task = await call("sciplot_task_capabilities", {})
    if (capabilities.get("transport") != "mcp_stdio" or capabilities.get("model_configuration_required") is not False
            or task.get("kind") != "sciplot_task_capabilities"
            or task.get("contract_sha256") != receipt.task_contract_sha256):
        raise RuntimeError("The fresh Codex connection does not have the qualified Daily capabilities")
    reopened = await call("sciplot_plot_resume", {"plot": str(receipt.project), "request": receipt.request})
    if (reopened.get("status") != "already_saved" or reopened.get("saved") is not True
            or reopened.get("idempotency_key") != receipt.request["idempotency_key"]
            or reopened.get("revision_token") != receipt.revision_token
            or any(reopened.get(key) != value for key, value in receipt.figure.items() if key != "generation")):
        raise RuntimeError("The fresh Codex connection did not read the exact saved scientific receipt")
    # Resume identifies the saved edit, not today's archive generation.
    opened = await call("sciplot_project_open", {"target": str(receipt.project),
                        "figure_id": receipt.request["plot_id"], "description": {"scope": "summary"}})
    if (opened.get("kind") != "sciplot_project_file_summary" or opened.get("revision_token") != receipt.revision_token
            or any(opened.get(key) != value for key, value in receipt.figure.items())):
        raise RuntimeError("The fresh Codex read does not identify the same qualified project generation")
    receipt.verify_files()
    return {"status": "passed", "claim": "fresh_scripted_codex_transport_and_saved_receipt_not_real_model",
            "transport": "mcp_stdio", "task_contract_sha256": receipt.task_contract_sha256,
            "tool_contract_sha256": receipt.tool_contract_sha256, "tool_count": receipt.tool_count,
            "receipt_status": reopened["status"], "figure": receipt.figure,
            "project_sha256": receipt.published[receipt.project],
            "verified_publication_files": len(receipt.published)-1,
            "tool_calls": 4, "native_workflow_repeated": False, "model_calls": 0}


def verification_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Choose the candidate's verification.json object")
    return value
