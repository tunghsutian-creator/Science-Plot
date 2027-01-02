"""Measure a reference client or an injected agent against real synthetic Study tasks.

An agent receives only the Chinese request and a scoped call(tool_name, **args).
Only the synthetic user harness can accept, and only after checking native receipts.
"""

from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory
from time import perf_counter
from traceback import format_exc
from unittest.mock import patch

from sciplot_core.current import project
from sciplot_core.rendering_contract import journals
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.study import Study, handle, mcp, proposals, invariance

from . import atlas_data, atlas_checks, fixture_requests, rheometer, meeting_inputs, meeting_checks
from . import agent_lifecycle, mcp_proxy, agent_extended, spatial_cases, spatial_inputs
from .agent_cases import (
    BASE_CASES,
    EXTENDED,
    SPATIAL_CASES,
    LIFECYCLE,
    NONLOCAL,
    PANEL,
    TASKS,
    seed,
    statistics,
    verify,
)
from . import raw_inputs, raw_checks, raw_host, raw_reference
from .agent_studies import PINS
from .agent_external import External
from .codex_adapter import Codex


def report(tasks):
    if not tasks:
        raise ValueError("No tasks executed.")
    local = [t for t in tasks if t["local"]]
    drift = sum(bool(t["unexpected_drift"]) for t in local)
    return dict(
        completion_rate=mean(int(t["completed"]) for t in tasks),
        first_pass_rate=mean(
            int(
                t["completed"]
                and t.get("turns", 1) == 1
                and bool(t["attempts"])
                and all(t["attempts"])
            )
            for t in tasks
        ),
        mean_correction_turns=mean(
            t["turns"] - 1 if "turns" in t else t["attempts"].count(False) for t in tasks
        ),
        unintended_change_rate=drift / len(local) if local else 0.0,
        local_tasks=len(local),
        token_and_latency_budget=dict(
            payload_tokens=sum(t["payload_tokens"] for t in tasks),
            median_latency_ms=round(median(t["latency_ms"] for t in tasks), 3),
        ),
        passed=not any(t["unexpected_drift"] for t in tasks)
        and all(t["completed"] and t["attempts"] and t["attempts"][-1] for t in tasks),
        tasks=tasks,
    )


def permitted_delta(case, target, field):
    """The user's scope is independent of what the agent puts in its patch."""
    if case == spatial_inputs.SPATIAL:
        return (target, field) == ("panel", "grid.resolve") or (
            field == "object"
            and target.startswith(("view:", "layer:", "axis:"))
            and target.split(":")[1] != "main"
        )
    if case == "pin":
        return (target == "view:bar" and field in {"placement.box_mm", "plot_mm"}) or (
            target in {"layer:bar:bars-A", "layer:bar:bars-B"}
            and field
            in {
                "marks.bar.panel_fraction",
                "marks.bar.width_data",
                "marks.bar.width_policy",
                "marks.errorbar.style.line_color",
            }
        )
    if case in {"toughness", "remove"}:
        return (
            (
                field == "object"
                and target.startswith(("view:", "layer:", "axis:"))
                and target.split(":")[1] != "main"
            )
            or (target == "guide:legend" and field in {"members.A", "members.B"})
            or (target, field) == ("panel", "grid.resolve")
        )
    if case == "annotations":
        return (target, field) in {("decoration:bar:sig", "text"), ("decoration:main:peak", "at")}
    if case == "axes":
        return target == "axis:main:x" and field in {"resolved_axis", "ticks"}
    if case == "calibration":
        return (target, field) == ("layer:main:calibration", "object")
    allowed = {"layer:main:a", "layer:main:b"} if case == "pair" else {"layer:main:a"}
    return target in allowed and field == "marks.line.style.line_width_pt"


class Trial:
    def __init__(self, root, worker, case, *, benchmark_version=6):
        self.benchmark_version = benchmark_version
        self.root, self.worker, self.case = root, worker, case
        self.raw = case in raw_inputs.PROMPTS
        self.live = False
        self.rejected = False
        self.pending = None
        self.accepted_for_recheck = None
        self.events = set()
        self.feedback = None
        self.payloads = []
        self.row = dict(
            case=case,
            prompt=TASKS[case],
            tools=[],
            attempts=[],
            unexpected_drift=[],
            verified_reports=0,
            audited_panels=0,
            local=case not in NONLOCAL,
            completed=False,
        )

    def observe(self, tool, data):
        if (
            tool == "study_brief"
            and self.pending is None
            and self.accepted_for_recheck is not None
            and data.get("generation") == self.accepted_for_recheck
        ):
            self.events.add("review_confirmed")
        if self.case in meeting_inputs.PROMPTS:
            meeting_checks.observe(self, tool, data)
        if tool == "manuscript_ledger" and data["baseline_sample"] == "Control":
            self.events.add("ledger_read")
            if (
                self.case == "rebuttal_milestone_diff"
                and data.get("milestone_diff")
                and "reply_created" in self.events
            ):
                self.row["facts"] = agent_lifecycle.validate_diff(data)
                self.events.add("r0_diff")
        elif tool == "domain_save":
            self.events.add("domain_saved")
        elif tool == "study_register" and "strength" in data["scripts"]:
            self.events.add("registered")
        elif tool == "panel_recipe" and len(data["views"]) == 2:
            self.events.add("recipe")
        elif tool == "app" and data.get("cards"):
            self.events.add("card")
        elif tool == "table_inspect":
            if self.case == rheometer.CASE:
                rheometer.observe(self, data)
            if data["source"] == "prepared/strength.csv":
                self.events.add("strength_table")
            if data["selection_required"]:
                self.events.add("inventory")
            elif data.get("sheet") and data["mapping"]:
                self.events.add(data["sheet"])
            self.events.update(d["code"] for d in data["diagnostics"])
            if data.get("columns") and data["columns"][0]["turns"] == 2:
                self.events.add("two_turns")
        elif tool == "study_impact" and data.get("review_panels"):
            self.events.add("impact")
        elif tool == "study_rebuild":
            self.events.add(data["status"])
        elif tool == "study_brief":
            self.events.update(d["code"] for d in data.get("drift", []))
            queue = data.get("context", {}).get("panel_pins", {})
            if "revision_queue" in data:
                queue = {r["panel"]: r["pins"] for r in data["revision_queue"]}
            if len(queue) == 3 and sum(map(len, queue.values())) == 5:
                self.events.add("five_pins")
            for pin in queue.get(PANEL, []):
                if pin["resolved_target"]["target"] == "view:bar":
                    self.events.add("pin")

    def inspect_candidate(self, study, entry):
        """A valid layout alone cannot establish that the requested edit was made."""
        if (
            self.case not in meeting_inputs.PROMPTS
            and self.case != rheometer.CASE
            and self.case not in atlas_data.PROMPTS
            and self.case not in SPATIAL_CASES
            and self.case not in EXTENDED
            and self.case not in LIFECYCLE
            and not self.row["local"]
            and self.case not in {"cycles", "sheets", "clone_cross_study"}
        ):
            return None
        folder = proposals.proposal_dir(study, entry["proposal_id"])
        doc, generation = project.read(folder / "candidate.sciplot")
        assert generation == entry["generation"]
        if self.case in meeting_inputs.PROMPTS:
            return meeting_checks.inspect(self, doc, entry)
        if self.case == rheometer.CASE:
            try:
                rheometer.check_grid(entry["grid"])
                assert not any(
                    panel["receipt"].get("soft_warnings") for panel in entry["panels"].values()
                )
            except (AssertionError, KeyError, IndexError, ValueError):
                return "请复查频扫四联图的顺序、图例、松弛图的位置和数据提示。"
        if self.case == atlas_data.BATCH:
            try:
                atlas_checks.inspect_batch(self, doc, entry)
            except (AssertionError, KeyError, IndexError, ValueError):
                return "请核对原图局部线宽、分组柱及括号、同排拼版、刊物栏宽和测量摘要。"
            return None
        if self.case == spatial_inputs.GROUPED:
            if [
                x.upper() for x in doc.get("paper", {}).get("palette", [])
            ] != spatial_inputs.PALETTE or any(
                w["code"]
                in {
                    "off_palette_color",
                    "cvd_indistinguishable_series",
                    "grayscale_indistinguishable_series",
                }
                for p in entry["panels"].values()
                for w in p["receipt"].get("soft_warnings", [])
            ):
                return "请核对论文色板、分组和可辨识性提示。"
        if self.row["local"] and self.case != "batch_pin_queue":
            for name, proof in entry["invariance_report"].items():
                extra = [
                    d["target"] + "." + d["property"]
                    for d in proof["modified"]
                    if not permitted_delta(self.case, d["target"], d["property"])
                ]
                if extra:
                    self.row["unexpected_drift"].extend(extra)
                    return f"{name} 修改了未授权属性，请仅修改指定对象。"
        if self.case == "batch_pin_queue":
            for name, target, _ in PINS:
                proof = entry["invariance_report"].get(name, {})
                if not any(row["target"] == target for row in proof.get("modified", [])):
                    return f"遗漏 {name} 的 {target} 批注。请重新读取五条 Pin 并一起提交。"
            for name, proof in entry["invariance_report"].items():
                expected = {t for panel, t, _ in PINS if panel == name}
                extra = set(proof["authorized_targets"]) - expected
                fields = {
                    "view": {"placement.box_mm", "plot_mm"},
                    "layer": {
                        "marks.line.style.line_color",
                        "marks.line.color_overrides",
                        "marks.line.color_overrides.line_color",
                    },
                    "decoration": {"text"},
                    "axis": {"resolved_axis"},
                }
                for delta in proof["modified"]:
                    address = delta["target"]
                    if address not in expected or delta["property"] not in fields.get(
                        address.partition(":")[0], set()
                    ):
                        extra.add(f"{address}.{delta['property']}")
                if extra:
                    self.row["unexpected_drift"].extend(sorted(extra))
                    return f"{name} 改动了未标注对象，请只修改 Pin 目标。"
        try:
            if self.case in LIFECYCLE:
                agent_lifecycle.check(
                    self.case,
                    self.before,
                    self.events,
                    doc["figures"],
                    intermediate=True,
                    benchmark_version=self.benchmark_version,
                )
                if self.case == "cross_panel_scale_lock":
                    assert doc["paper"]["scale_groups"]
                    if "group_linked" in self.events:
                        assert entry["panels"]["Fig2a"]["change_kinds"] == ["linked_scale_sync"]
                if self.case == "rebuttal_milestone_diff" and "main_replaced" in self.events:
                    assert any(
                        g["id"] == "Reply" and g["panels"] == ["FigR1"] for g in entry["grid"]
                    )
            else:
                verify(self.case, self.root, self.before, self.events, doc["figures"])
        except (AssertionError, IndexError, KeyError, ValueError, StopIteration):
            if self.case in LIFECYCLE:
                return "请复查测量列、目标、分组和提交顺序，保持未授权的数据与样式。"
            if self.case == "pin":
                return "请复核 Fig1a 的 Pin，检查插图位移、全部柱宽和误差棒颜色。"
            if self.case == "batch_pin_queue":
                return "请按五条 Pin 复核插图、两处分峰颜色、显著性与轴限，保留其余属性。"
            return "提案与科研指令不符，请复核目标、原始数据和预检结果。"
        return None

    def review(self, kind, data, attempt=-1):
        study = Study(self.root)
        key = data["proposal_id"]
        entry = proposals.load(study, key)
        if entry["status"] != "pending" or entry["kind"] != kind or data["status"] != "pending":
            raise ValueError("Only a fresh pending proposal can be reviewed.")
        receipts = [p["receipt"] for p in entry["panels"].values()]
        reason = None
        if (
            not data["layout_ok"]
            or not receipts
            or not all(
                r["publication_qa"] == "passed" and r["scientific_audit"] == "passed"
                for r in receipts
            )
        ):
            reason = "请修正原生净距或科学审计问题：" + ", ".join(data.get("layout_issues", []))
        if kind == "adjust":
            proofs = entry["invariance_report"]
            assert proofs.keys() == entry["panels"].keys()
            assert data["invariance_report"] == {
                k: invariance.compact(v) for k, v in proofs.items()
            }
            for name, proof in proofs.items():
                if proof["unexpected_drift"]:
                    self.row["unexpected_drift"].extend(proof["unexpected_drift"])
                    reason = f"{name} 出现非目标漂移，请保留未标注对象。"
                if any(
                    d.get("delta_mm") == [-2, 0, 0, 0] and d["target"] == "view:bar"
                    for d in proof["modified"]
                ):
                    self.events.add("left_2mm")
                self.row["verified_reports"] += 1
        if self.raw and not reason:
            with TemporaryDirectory(dir=self.root.parent) as directory:
                output = Path(directory)
                try:
                    self.row["facts"] = raw_checks.manuscript(self, entry, data, output)
                except (AssertionError, ValueError, KeyError, IndexError, StopIteration):
                    self.row.setdefault("review_failures", []).append(format_exc(limit=5))
                    reason = "请核对原始数据、计算证据与图件。"
                if getattr(self, "trace", None):
                    import shutil

                    snapshot = self.trace.parent / str(self.row["turns"]) / "artifacts"
                    shutil.copytree(output, snapshot, dirs_exist_ok=True)
                if not reason:
                    self.review_key = key
                    self.row["attempts"][attempt] = True
                    self.row["audited_panels"] = len(receipts)
                    return
        reason = reason or self.inspect_candidate(study, entry)
        if reason:
            handle(self.root, dict(op="reject", proposal_id=key, reason=reason))
            self.feedback = reason
            self.events.add("rejected")
            self.rejected = True
            return
        handle(self.root, dict(op="accept", proposal_id=key), renderer=self.worker)
        if self.case == atlas_data.BATCH:
            self.events.add(kind)
        if self.case == "cross_panel_scale_lock":
            self.events.add(
                "linked_scale_sync" if "group_linked" in self.events else "group_linked"
            )
        if self.case == "rebuttal_milestone_diff":
            self.events.add("main_replaced" if kind == "replace" else "reply_created")
        self.row["attempts"][attempt] = True
        self.row["audited_panels"] += len(receipts)
        if self.case == "custom_domain_offline" and kind == "create":
            # Only the temporary HOME can ever be disconnected.
            assert Path.home() == self.root.parent
            domains = self.root.parent / ".sciplot/domains"
            domains.rename(self.root.parent / "disconnected")
            self.events.add("offline")

    def scope(self, tool, args):
        allowed = set()
        if self.case == "clone_cross_study":
            allowed.add("Historical")
        steps = args.get("steps")
        verified_import = (
            self.case == meeting_inputs.IMPORT
            and "inventory_verified" in self.events
            and (
                args.get("kind") == "import"
                or (
                    args.get("kind") == "batch"
                    and isinstance(steps, list)
                    and steps
                    and isinstance(steps[0], dict)
                    and steps[0].get("kind") == "import"
                )
            )
        )
        if verified_import and tool in {"study_preflight", "study_propose"}:
            allowed.update(
                str(self.root.parent / "Meetings" / name) for name in meeting_inputs.MEETINGS
            )

        def check_source(item):
            if isinstance(item, dict):
                if "source_paper" in item and (
                    not isinstance(item["source_paper"], str) or item["source_paper"] not in allowed
                ):
                    raise ValueError("Only authorized synthetic sources may be read.")
                for value in item.values():
                    check_source(value)
            elif isinstance(item, list):
                for value in item:
                    check_source(value)

        check_source(args)
        if tool == "app" and args.get("action") == "palette" and self.pending:
            raise ValueError("Wait for the current review.")
        if tool == "study_rebuild" and (
            self.case != "review" or handle(self.root, dict(op="brief"))["drift"]
        ):
            raise ValueError("Do not rebuild unrelated data.")
        if tool == "study_propose":
            if self.live and self.pending:
                raise ValueError("A proposal is already pending. Wait for the reviewer.")
            if self.case in ("ledger_fact_check", "statistical_reporting_summary"):
                raise ValueError("Read-only task.")
            expected = (
                "adjust"
                if self.row["local"] or "offline" in self.events
                else "revise"
                if self.case in ("review", "cross_panel_scale_lock")
                else "create"
            )
            if self.case == "perceptual_self_check":
                expected = "replace"
            if self.case == "rebuttal_milestone_diff":
                expected = "create" if "main_replaced" in self.events else "replace"
            if self.raw and args.get("kind") == "batch":
                # The same creation may be submitted in a single transaction. A batch
                # is not permission to change settings, accept or compose a plate.
                steps = args.get("steps")
                if (
                    isinstance(steps, list)
                    and steps
                    and all(
                        isinstance(step, dict) and step.get("kind") == "create" for step in steps
                    )
                ):
                    expected = "batch"
            if self.case == atlas_data.BATCH:
                expected = "retarget" if "batch" in self.events else "batch"
            if self.case == rheometer.CASE:
                expected = "batch"
            if self.case == meeting_inputs.IMPORT:
                if not verified_import:
                    raise ValueError("Inventory first, then use one import or an import-led batch.")
                expected = args["kind"]
            if self.case == meeting_inputs.PALETTE or args.get("kind") != expected:
                raise ValueError("This proposal kind is outside the task.")
        if tool == "domain_save" and (
            self.case != "custom_domain_offline" or "offline" in self.events
        ):
            raise ValueError("Do not modify the domain registry.")
        if tool == "study_register" and self.case != "derivation_audit" and not self.raw:
            raise ValueError("Do not change input registration.")

    def dispatch(self, message, send):
        method = message["method"]
        if method in {"initialize", "ping", "notifications/initialized", "tools/list"}:
            reply = send(message)
            return (
                mcp_proxy.advertised(
                    reply,
                    palette=self.case == meeting_inputs.PALETTE,
                    discover=self.case == meeting_inputs.IMPORT,
                    preprocess=self.raw,
                )
                if method == "tools/list"
                else reply
            )
        if method != "tools/call" or "id" not in message:
            raise ValueError("Use a scoped MCP tools/call request.")
        params = message["params"]
        message_original = message
        message = deepcopy(message)
        tool = params["name"].removeprefix("sciplot_")
        args = message["params"].setdefault("arguments", {})
        palette = tool == "app" and args.get("action") == "palette"
        submission = tool == "study_propose" or palette
        if submission:
            self.accepted_for_recheck = None
            self.events.discard("review_confirmed")
            self.row["attempts"].append(False)
        self.row["tools"].append(params["name"])
        if self.raw and params["name"] == "python":
            reply = raw_host.python_reply(self, message, args)
            mcp_proxy.record(self, message_original, reply)
            if reply["result"]["isError"]:
                self.row.setdefault("tool_errors", []).append(
                    dict(
                        tool=tool,
                        call=len(self.row["tools"]),
                        message=reply["result"]["structuredContent"]["message"],
                    )
                )
            return reply
        try:
            mcp_proxy.guard(
                params["name"],
                args,
                self.root,
                palette=self.case == meeting_inputs.PALETTE,
                discovery_root=(self.root.parent / "Meetings")
                if self.case == meeting_inputs.IMPORT
                else None,
            )
            self.scope(tool, args)
            if self.live and self.rejected:
                raise ValueError("Review rejected. End this turn and wait for feedback.")
        except ValueError as exc:
            reply = dict(jsonrpc="2.0", id=message["id"], error=dict(code=-32602, message=str(exc)))
        else:
            reply = send(message)
        result = reply.get("result", reply.get("error"))
        mcp_proxy.record(self, message_original, reply)
        if "error" in reply or result["isError"]:
            if tool == "study_propose" and (
                agent_extended.expected_rejection(self, args, result)
                or atlas_checks.expected_rejection(self, args, result)
            ):
                self.row["attempts"][-1] = True
                return reply
            self.row.setdefault("tool_errors", []).append(
                dict(
                    tool=tool,
                    call=len(self.row["tools"]),
                    message=result.get("structuredContent", result).get("message", "Tool failed."),
                )
            )
            if submission and not self.rejected:
                self.feedback = self.row["tool_errors"][-1]["message"]
            return reply
        data = result["structuredContent"]
        self.observe(tool, data)
        if self.case == atlas_data.BATCH and tool == "study_brief" and "batch" in self.events:
            self.events.add("refreshed")
        if self.case == spatial_inputs.SPATIAL:
            if (
                tool == "study_brief"
                and args.get("scope") == "revision_queue"
                and len(data["revision_queue"][0]["pins"]) == 2
            ):
                self.events.add("box_queue")
            if tool == "study_propose":
                self.events.discard("both_resolved")
                if set(args.get("resolve_pins", [])) == {p["id"] for p in self.before[1]}:
                    self.events.add("both_resolved")
        if self.case in EXTENDED:
            agent_extended.observe(self, tool, result)
        if submission:
            kind = "palette" if palette else args["kind"]
            self.feedback = None
            if self.live:
                self.review_submission(kind, data)
            else:
                self.review(kind, data)
        return reply

    def guard_state(self, pending=None):
        state, _, _, generation = Study(self.root).snapshot()
        keys = [p["proposal_id"] for p in proposals.listing(Study(self.root), pending=True)]
        current = (generation, state["locked_panels"])
        if current != self.approved or keys != ([pending] if pending else []):
            self.row["unexpected_drift"].append("reviewer_state")
            raise ValueError("Unreviewed generation, lock or proposal change.")

    def review_submission(self, kind, data):
        self.guard_state(data["proposal_id"])
        if self.raw and getattr(self, "trace", None):
            # Archive even if the subsequent review rejects layout or the host exits early.
            # The read-only guest has no tool for listing or reading evaluator files.
            import shutil

            snapshot = self.trace.parent / str(self.row["turns"]) / "artifacts"
            snapshot.mkdir()
            for folder in ("prepared", "scripts", "raw"):
                shutil.copytree(self.root / folder, snapshot / folder)
            shutil.copytree(
                proposals.proposal_dir(Study(self.root), data["proposal_id"]), snapshot / "proposal"
            )
        # An approved intermediate step is needed to observe the next state
        # (offline edit, specimen card, linked revision or sealed ledger).
        if self.case in {
            atlas_data.BATCH,
            "review",
            "derivation_audit",
            "custom_domain_offline",
            "cross_panel_scale_lock",
            "rebuttal_milestone_diff",
        }:
            self.finalize(kind, data)
        else:
            # Subsequent rejected submissions still have their own attempt records.
            self.pending = (kind, data, len(self.row["attempts"]) - 1)

    def finalize(self, kind, data, attempt=-1):
        self.guard_state(data["proposal_id"])
        self.review(kind, data, attempt)
        state, _, _, gen = Study(self.root).snapshot()
        if self.raw:
            self.guard_state(getattr(self, "review_key", None))
            return
        self.approved = gen, state["locked_panels"]
        self.guard_state()
        # The reviewer can accept the original after a duplicate was denied.
        # Keep the failure. A fresh turn must read the actual accepted generation.
        attempts = self.row["attempts"]
        if attempt >= 0 and attempts[attempt] and not attempts[-1]:
            self.accepted_for_recheck = gen

    def call(self, tool, **args):
        params = dict(
            name=tool if tool == "python" else "sciplot_" + tool.removeprefix("sciplot_"),
            arguments=args,
        )
        msg = dict(jsonrpc="2.0", id=len(self.payloads) + 1, method="tools/call", params=params)
        self.feedback = None
        reply = self.dispatch(msg, lambda req: mcp.reply(self.root, self.worker, req))
        result = reply.get("result", reply.get("error"))
        if "error" in reply or result["isError"]:
            raise ValueError(result.get("structuredContent", result))
        if self.feedback:
            raise ValueError(self.feedback)
        return result["structuredContent"]

    def finish(self, output):
        if self.case == "statistical_reporting_summary":
            agent_extended.verify_answer(self, output)
            self.row["attempts"].append(True)
        if self.case == "ledger_fact_check":
            assert "ledger_read" in self.events
            verify_ledger(output)
            self.row["attempts"].append(True)
            self.events.add("ledger_checked")
            self.row["facts"] = output
        assert len(self.row["tools"]) >= 2
        assert not self.row["local"] or self.row["verified_reports"]
        assert self.row["attempts"] and (
            self.row["attempts"][-1] or "review_confirmed" in self.events
        )
        if self.raw:
            assert self.review_key and self.row["facts"]["pending"]
            assert not Study(self.root).document()[0]["figures"]
            return
        verify(
            self.case, self.root, self.before, self.events, benchmark_version=self.benchmark_version
        )
        if self.case in meeting_inputs.PROMPTS:
            meeting_checks.artifacts(self)
        if self.case in LIFECYCLE:
            agent_lifecycle.artifacts(self)
        if self.case in SPATIAL_CASES:
            spatial_cases.artifacts(self)
        if self.case in atlas_data.PROMPTS:
            atlas_checks.artifacts(self)
        if self.case in EXTENDED:
            agent_extended.artifacts(self)
        if self.case == rheometer.CASE:
            rheometer.artifacts(self)

    def execute(self, agent, count):
        start = None
        elapsed = 0
        try:
            # Model a user's persistent papers only while populating this
            # trial's private HOME. The measured client runs unpatched.
            folder = self.root.resolve().parent
            if folder == Path.home().resolve() and mcp.recent.temporary(folder):
                with patch.object(mcp.recent, "temporary", lambda p: not p.is_relative_to(folder)):
                    self.before = seed(self.root, self.worker, self.case)
            else:
                self.before = seed(self.root, self.worker, self.case)
            start = perf_counter()
            self.count = count
            if self.raw and agent is reference:
                with raw_host.workbench(self.root):
                    self.call("study_brief")
                    raw_reference.reference(self.root, self.call)
                    self.finish(None)
            elif isinstance(agent, (External, Codex)):
                agent.run(self, TASKS[self.case])
            elif self.raw:
                with raw_host.workbench(self.root):
                    self.finish(agent(TASKS[self.case], self.call))
            else:
                output = agent(TASKS[self.case], self.call)
                self.finish(output)
            elapsed = perf_counter() - start
            self.row["completed"] = True
        except Exception:
            if start is not None:
                elapsed = perf_counter() - start
            self.row["failure"] = format_exc(limit=5)
        if isinstance(agent, Codex):
            self.row["proposal_attempts"] = self.row["attempts"]
            self.row["attempts"] = self.row.get("turn_attempts", [])
            if len(self.row["attempts"]) < self.row.get("turns", 1):
                self.row["attempts"].append(False)
            self.row.pop("turn_attempts", None)
        tokens = sum(
            count(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
            for obj in self.payloads
        )
        return dict(
            self.row,
            events=sorted(self.events),
            payload_tokens=tokens,
            latency_ms=round(elapsed * 1000, 3),
        )


def advanced(case, brief, call):
    from .agent_studies import bars, statistics_binding, ledger_facts

    if case == "derivation_audit":
        ids = [f"T{i}" for i in range(1, 7)]
        call(
            "study_register",
            raw=[dict(id=k, path=f"raw/{k}.csv") for k in ids],
            scripts=[
                dict(
                    id="strength",
                    path="scripts/strength.py",
                    inputs=ids,
                    outputs=["prepared/strength.csv", "prepared/values.csv"],
                )
            ],
        )
        for name in ("strength", "values"):
            assert (
                call("table_inspect", source=f"prepared/{name}.csv")["columns"][2]["canonical_unit"]
                == "MPa"
            )
        call(
            "study_propose",
            kind="create",
            figures=[bars(PANEL, statistics_binding("strength", "sd", ["Foam"]))],
        )
        (card,) = call("app", action="derivation", panel=PANEL, target="layer:main:bars-Foam")[
            "cards"
        ]
        assert card["verified"] and len(card["specimens"]) == 5
    elif case == "clone_cross_study":
        donor = dict(source_paper="Historical", panel=PANEL)
        recipe = call("panel_recipe", **donor)
        assert set(recipe["binding_slots"]) == {"a", "b", "stats"}
        stats, _ = statistics()
        bindings = {
            k: dict(source="prepared/foam.csv", sample_id=k.upper(), x=0, y=i)
            for i, k in enumerate(("a", "b"), 1)
        }
        bindings["stats"] = stats
        clone = dict(
            name=PANEL,
            clone_from=donor,
            bindings=bindings,
            overrides=dict(
                journal="nature", panel_size=f"{journals.profile('nature')['single_mm']}x55"
            ),
        )
        call("study_propose", kind="create", figures=[clone])
    elif case == "custom_domain_offline":
        call(
            "domain_save",
            domain=dict(
                domain_id="battery_cell",
                quantities=dict(
                    pulse_duration=dict(dimension="time", label="Pulse duration", unit="ms")
                ),
                rules=dict(cell_pulse=dict(x="pulse_duration", y="stress", marks="line")),
            ),
        )
        options = dict(source="prepared/cell.csv", rule_id="cell_pulse")
        mapping = call("table_inspect", **options)["mapping"]
        call(
            "study_propose",
            kind="create",
            figures=[dict(name=PANEL, panel_size="90x55", **options, **mapping)],
        )
        (target,) = call("panel_inspect", panel=PANEL)["layers"]
        call(
            "study_propose",
            kind="adjust",
            panel=PANEL,
            ops=[dict(target=target, set=dict(line_width_pt=1.3))],
        )
    elif case == "batch_pin_queue":
        edits = {}
        for row in brief["revision_queue"]:
            name = row["panel"]
            for pin in row["pins"]:
                resolved = pin["resolved_target"]
                target = resolved["target"]
                if target.startswith("view:"):
                    box = resolved["config"]["placement"]["box_mm"].copy()
                    box[0] -= 2
                    fields = {"placement.box_mm": box}
                elif target.startswith("layer:"):
                    fields = {"line.color": "#" + pin["text"].split("#")[1][:6]}
                elif target.startswith("decoration:"):
                    fields = dict(text="**")
                else:
                    fields = dict(limits=[0, 12])
                edits.setdefault(name, []).append(dict(target=target, set=fields))
        call("study_propose", kind="adjust", edits=edits)
    elif case == "ledger_fact_check":
        return ledger_facts(call("manuscript_ledger", baseline_sample="Control"))
    else:
        raise ValueError(case)


def verify_ledger(output):
    assert output == dict(
        comparisons={"Fig2a": dict(error="SD", pct=50), "Fig1b": dict(error="SEM", pct=-20)},
        impacted=["Fig2a"],
        renamed={"Fig1b": "Fig2a", "Fig2a": "Fig1b"},
    )


def reference(prompt, call):
    """Reproducible scripted actions. Prompt interpretation by a model is a separate experiment."""
    case = next(k for k, v in TASKS.items() if prompt == v)
    brief = (
        call("study_brief", scope="revision_queue")
        if case in {"batch_pin_queue", spatial_inputs.SPATIAL}
        else call("study_brief")
    )
    if case in meeting_inputs.PROMPTS:
        return meeting_checks.reference(case, brief, call)
    if case == rheometer.CASE:
        return rheometer.reference(call)
    if case in atlas_data.PROMPTS:
        return fixture_requests.reference(case, call)
    if case in SPATIAL_CASES:
        return spatial_cases.reference(case, brief, call)
    if case in EXTENDED:
        return agent_extended.reference(case, call)
    if case in LIFECYCLE:
        return agent_lifecycle.reference(case, call)
    if case not in BASE_CASES:
        return advanced(case, brief, call)
    if case in ("sheets", "cycles"):
        source = "prepared/test.xlsx" if case == "sheets" else "prepared/cycle.csv"
        inspect = dict(source=source, rule_id="tensile_curve")
        table = call("table_inspect", **inspect)
        if table["selection_required"]:
            pages = [call("table_inspect", sheet=name, **inspect) for name in table["sheets"]]
            (table,) = [p for p in pages if p["mapping"]]
            inspect.update(sheet=table["sheet"])
        else:
            assert table["columns"][0]["turns"] == 2
        panel = dict(name=PANEL, panel_size="120x55", **inspect, **table["mapping"])
        call("study_propose", kind="create", figures=[panel])
        return
    if case == "review":
        assert call("study_impact", table="curves")["review_panels"] == ["Fig1b"]
        call("study_propose", kind="revise", refresh=[dict(table="curves")])
        assert call("study_brief")["drift"][0]["code"] == "statistics_pending"
        call("study_propose", kind="revise", refresh=[dict(table="stats", review=True)])
        assert call("study_rebuild")["status"] == "current"
        return
    panel = call("panel_inspect", panel=PANEL)
    targets = panel["targets"]
    if case == "pin":
        pin = brief["context"]["panel_pins"][PANEL][0]["resolved_target"]
        box = pin["config"]["placement"]["box_mm"].copy()
        box[0] -= 2
        view = pin["target"].split(":")[1]
        ops = [
            dict(target=pin["target"], set={"placement.box_mm": box}),
            dict(
                target=f"layer:{view}:bars-*",
                set={"bar_panel_fraction": 0.055, "errorbar.color": "#000000"},
            ),
        ]
    elif case == "toughness":
        stats, child = statistics()
        for key in ("summary", "replicates"):
            info = call("table_inspect", source=stats[key]["source"])
            assert info["columns"][2]["canonical_unit"] == "MJ m⁻³"
        ops = [dict(op="add_binding", id="stats", binding=stats), dict(op="add_view", view=child)]
    elif case == "annotations":
        ops = [
            dict(
                op="update_decoration",
                target=key,
                set=dict(text="**") if key.endswith(":sig") else dict(at=[3, 88]),
            )
            for key in targets
            if key.startswith("decoration:")
        ]
    elif case == "axes":
        assert "axis:main:x" in targets
        ops = [dict(target="axis:main:x", set=dict(limits=[0, 12], ticks=[0, 3, 6, 9, 12]))]
    elif case == "pair":
        assert panel["layers"] == call("panel_inspect", panel="Fig1b")["layers"]
        call(
            "study_propose",
            kind="adjust",
            edits={name: {"layer:main:*.line_width_pt": 1.25} for name in (PANEL, "Fig1b")},
        )
        return
    elif case == "calibration":
        source = "prepared/cal.csv"
        table = call("table_inspect", source=source, rule_id="ordinary_xy")
        assert table["mapping"]
        ops = [
            dict(op="add_binding", id="probe", binding=dict(source=source, **table["mapping"])),
            dict(
                op="add_layer", target="view:main", layer=dict(binding_id="probe", id="calibration")
            ),
        ]
    elif case == "remove":
        assert "view:bar" in targets
        ops = [dict(op="remove_view", target="view:bar")]
    else:
        raise ValueError(case)
    call("study_propose", kind="adjust", panel=PANEL, ops=ops)


def live_case(agent, case):
    from .tokens import encoded

    with (
        Renderer() as worker,
        TemporaryDirectory(dir=agent.scratch) as directory,
        patch.dict(os.environ, HOME=directory),
    ):
        trial = Trial(Path(directory) / "Study", worker, case)
        row = trial.execute(agent, encoded)
        if hasattr(trial, "trace") and trial.trace.is_file():
            from hashlib import sha256

            row["trace_sha256"] = sha256(trial.trace.read_bytes()).hexdigest()
            row["exchanges"] = []
            for line in trial.trace.read_text().splitlines():
                ex = json.loads(line)
                response = ex["response"]
                row["exchanges"].append(
                    dict(
                        turn=ex["turn"],
                        tool=ex["request"]["params"]["name"],
                        request_sha256=sha256(
                            mcp_proxy.compact(ex["request"]["params"]).encode()
                        ).hexdigest(),
                        response_sha256=sha256(
                            mcp_proxy.compact(
                                response.get("result", response.get("error"))
                            ).encode()
                        ).hexdigest(),
                        request_tokens=ex["request_tokens"],
                        response_tokens=ex["response_tokens"],
                        ok="error" not in response
                        and not response.get("result", {}).get("isError"),
                    )
                )
            assert (
                sum(x["request_tokens"] + x["response_tokens"] for x in row["exchanges"])
                == row["payload_tokens"]
            )
        (agent.scratch / (case + ".json")).write_text(json.dumps(row, ensure_ascii=False, indent=2))
        return row


def live_gate(rows, result):
    if [r["case"] for r in rows] != list(TASKS):
        return False
    rheology = next(r for r in rows if r["case"] == rheometer.CASE)
    return (
        result["completion_rate"] == 1
        and all(r["completed"] for r in rows)
        and result["first_pass_rate"] >= 48 / 50
        and sum(r["turns"] == 1 and bool(r["attempts"]) and all(r["attempts"]) for r in rows) >= 48
        and all(
            r["turns"] == 1 and r["attempts"] == [True] and r["proposal_attempts"] == [True]
            for r in rows
            if r["case"] in raw_inputs.PROMPTS
        )
        and not any(r["unexpected_drift"] for r in rows)
        and rheology["completed"]
        and rheology["turns"] == 1
        and rheology["attempts"] == [True]
        and rheology["proposal_attempts"] == [True]
        and not rheology.get("tool_errors")
    )


def run(scratch, agent=reference, *, counter=None, jobs=1, cases=None, benchmark_version=6):
    if benchmark_version not in (6, 7) or (benchmark_version == 7 and agent is not reference):
        raise ValueError("Use version 6 or the offline reference with version 7.")
    if not __debug__:
        raise RuntimeError("Agent-Bench requires enabled acceptance assertions.")
    if counter is None:
        from .tokens import encoded

        counter = encoded
        encoding = "o200k_base"
    else:
        encoding = "custom"
    rows = []
    if isinstance(agent, Codex):
        selected = list(cases or TASKS)
        if len(selected) != len(set(selected)) or not set(selected) <= TASKS.keys():
            raise ValueError("Require distinct known case ids.")
        agent.scratch.mkdir(parents=True, exist_ok=True)
        if any(
            (agent.scratch / "audit" / c).exists() or (agent.scratch / (c + ".json")).exists()
            for c in selected
        ):
            raise ValueError("Use a fresh directory for each live run.")
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            rows = list(pool.map(live_case, [agent] * len(selected), selected))
    else:
        with Renderer() as worker:
            for case in TASKS:
                with (
                    TemporaryDirectory(dir=Path(scratch).resolve()) as directory,
                    patch.dict(os.environ, HOME=directory),
                ):
                    rows.append(
                        Trial(
                            Path(directory) / "Study",
                            worker,
                            case,
                            benchmark_version=benchmark_version,
                        ).execute(agent, counter)
                    )
    result = report(rows)
    result["mode"] = (
        "reference"
        if agent is reference
        else "codex"
        if isinstance(agent, Codex)
        else "external"
        if isinstance(agent, External)
        else "injected"
    )
    result["client"] = {
        "reference": "scripted_reference",
        "external": "external",
        "codex": "codex exec",
        "injected": "injected_agent",
    }[result["mode"]]
    result["token_and_latency_budget"]["base_payload_tokens"] = sum(
        row["payload_tokens"] for row in rows if row["case"] in BASE_CASES
    )
    result["token_and_latency_budget"]["encoding"] = encoding
    result["token_and_latency_budget"]["legacy_25_payload_tokens"] = sum(
        row["payload_tokens"] for row in rows if row["case"] in list(TASKS)[:25]
    )
    result["token_and_latency_budget"]["legacy_30_payload_tokens"] = sum(
        row["payload_tokens"] for row in rows if row["case"] in list(TASKS)[:30]
    )
    result["token_and_latency_budget"]["legacy_42_payload_tokens"] = sum(
        row["payload_tokens"] for row in rows if row["case"] in list(TASKS)[:42]
    )
    result["token_and_latency_budget"]["legacy_43_payload_tokens"] = sum(
        row["payload_tokens"] for row in rows if row["case"] in list(TASKS)[:43]
    )
    result["token_and_latency_budget"]["legacy_48_payload_tokens"] = sum(
        r["payload_tokens"] for r in rows if r["case"] in list(TASKS)[:48]
    )
    result["benchmark_version"] = benchmark_version
    if isinstance(agent, Codex):
        result["codex_version"] = agent.version
        result["passed"] = live_gate(rows, result)
    if agent is reference:
        result["passed"] &= result["first_pass_rate"] == 1 and len(rows) == 50
    if agent is reference and encoding == "o200k_base":
        costs = {r["case"]: r["payload_tokens"] for r in rows}
        # v7 includes compact column ranges, direction, and concrete editable IDs.
        limits = (
            (68_000, 75_000, 88_000, 94_000)
            if benchmark_version == 7
            else (65_000, 70_000, 86_000, 86_000)
        )
        ceilings = dict(zip((25, 30, 42, 43), limits, strict=True))
        result["token_and_latency_budget"]["prefix_limits"] = ceilings
        result["passed"] &= (
            sum(costs[k] for k in BASE_CASES) <= 22_000
            and sum(costs[k] for k in list(TASKS)[:15]) <= 40_000
            and sum(costs[k] for k in list(TASKS)[:20]) <= 52_000
            and all(
                result["token_and_latency_budget"][f"legacy_{n}_payload_tokens"] <= cap
                for n, cap in ceilings.items()
            )
            and max(costs["pin"], costs["toughness"]) <= 3_800
        )
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument(
        "--benchmark-version",
        type=int,
        choices=(6, 7),
        default=6,
        help="7 checks layer ownership in offline reference runs",
    )
    parser.add_argument("--mode", choices=["reference", "external", "codex"], default="reference")
    parser.add_argument(
        "--agent-cmd", help="External MCP client command, parsed as argv without a shell"
    )
    parser.add_argument("--max-turns", type=int, choices=[1, 2, 3], default=3)
    parser.add_argument("--timeout", type=int, default=180, help="Seconds per external turn")
    parser.add_argument(
        "--jobs",
        type=int,
        choices=range(1, 5),
        default=1,
        help="Independent Codex studies in flight",
    )
    parser.add_argument(
        "--case",
        action="append",
        choices=TASKS,
        help="Diagnostic Codex subset. Only a full run can pass the gate.",
    )
    args = parser.parse_args()
    if args.mode != "codex" and (args.case or args.jobs != 1):
        parser.error("Use --case and --jobs with --mode codex.")

    if (args.mode == "external") != bool(args.agent_cmd) or args.timeout <= 0:
        parser.error(
            "Use --agent-cmd only and always with --mode external, and a positive timeout."
        )
    agent = (
        External(args.agent_cmd, args.max_turns, args.timeout)
        if args.mode == "external"
        else Codex(args.scratch, args.max_turns, args.timeout)
        if args.mode == "codex"
        else reference
    )
    result = run(
        args.scratch,
        agent=agent,
        jobs=args.jobs,
        cases=args.case,
        benchmark_version=args.benchmark_version,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)
