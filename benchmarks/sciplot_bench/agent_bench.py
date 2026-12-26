"""Measure a reference client or an injected agent against real synthetic Study tasks.

An agent receives only the Chinese request and a scoped call(tool_name, **args).
Only the synthetic user harness can accept, and only after checking native receipts.
"""

from argparse import ArgumentParser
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

from .agent_cases import BASE_CASES, NONLOCAL, PANEL, TASKS, seed, statistics, verify


from .agent_studies import PINS
from .agent_external import External

ALLOWED = {
    "study_brief",
    "table_inspect",
    "panel_inspect",
    "study_propose",
    "study_impact",
    "study_rebuild",
    "rules_catalog",
    "app",
    "domain_save",
    "study_register",
    "panel_recipe",
    "manuscript_ledger",
}


def report(tasks):
    if not tasks:
        raise ValueError("No tasks executed.")
    local = [t for t in tasks if t["local"]]
    drift = sum(bool(t["unexpected_drift"]) for t in local)
    return dict(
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


class Trial:
    def __init__(self, root, worker, case):
        self.root, self.worker, self.case = root, worker, case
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
        if tool == "manuscript_ledger" and data["baseline_sample"] == "Control":
            self.events.add("ledger_read")
        elif tool == "domain_save":
            self.events.add("domain_saved")
        elif tool == "study_register" and "strength" in data["scripts"]:
            self.events.add("registered")
        elif tool == "panel_recipe" and len(data["views"]) == 2:
            self.events.add("recipe")
        elif tool == "app" and data.get("cards"):
            self.events.add("card")
        elif tool == "table_inspect":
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
        if not self.row["local"] and self.case not in {"cycles", "sheets", "clone_cross_study"}:
            return None
        folder = proposals.proposal_dir(study, entry["proposal_id"])
        doc, generation = project.read(folder / "candidate.sciplot")
        assert generation == entry["generation"]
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
                    "layer": {"marks.line.style.line_color"},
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
            verify(self.case, self.root, self.before, self.events, doc["figures"])
        except (AssertionError, IndexError, KeyError, ValueError):
            if self.case == "pin":
                return "请复核 Fig1a 的 Pin，检查插图位移、全部柱宽和误差棒颜色。"
            if self.case == "batch_pin_queue":
                return "请按五条 Pin 复核插图、两处分峰颜色、显著性与轴限，保留其余属性。"
            return "提案与科研指令不符，请复核目标、原始数据和预检结果。"
        return None

    def review(self, kind, data):
        study = Study(self.root)
        key = data["proposal_id"]
        entry = proposals.load(study, key)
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
        reason = reason or self.inspect_candidate(study, entry)
        if reason:
            handle(self.root, dict(op="reject", proposal_id=key, reason=reason))
            self.feedback = reason
            self.events.add("rejected")
            return
        handle(self.root, dict(op="accept", proposal_id=key), renderer=self.worker)
        self.row["attempts"][-1] = True
        self.row["audited_panels"] += len(receipts)
        if self.case == "custom_domain_offline" and kind == "create":
            # Only the temporary HOME can ever be disconnected.
            assert Path.home() == self.root.parent
            domains = self.root.parent / ".sciplot/domains"
            domains.rename(self.root.parent / "disconnected")
            self.events.add("offline")

    def scope(self, tool, args):
        if (
            tool not in ALLOWED
            or not isinstance(args, dict)
            or args.get("paper", str(self.root)) != str(self.root)
        ):
            raise ValueError("Use the current synthetic study only.")
        if tool == "app":
            if args.get("action") != "derivation":
                raise ValueError("Only the reviewer can mutate the workbench.")
            args["paper"] = str(self.root)

        def check_source(item):
            if isinstance(item, dict):
                if "source_paper" in item and (
                    self.case != "clone_cross_study" or item["source_paper"] != "Historical"
                ):
                    raise ValueError("Only the synthetic Historical recipe may be read.")
                for value in item.values():
                    check_source(value)
            elif isinstance(item, list):
                for value in item:
                    check_source(value)

        check_source(args)
        if tool == "study_rebuild" and self.case != "review":
            raise ValueError("Do not rebuild unrelated data.")
        if tool == "study_propose":
            if self.case == "ledger_fact_check":
                raise ValueError("Read-only task.")
            expected = (
                "adjust"
                if self.row["local"] or "offline" in self.events
                else "revise"
                if self.case == "review"
                else "create"
            )
            if args.get("kind") != expected:
                raise ValueError("This proposal kind is outside the task.")
        if tool == "domain_save" and (
            self.case != "custom_domain_offline" or "offline" in self.events
        ):
            raise ValueError("Do not modify the domain registry.")
        if tool == "study_register" and self.case != "derivation_audit":
            raise ValueError("Do not change input registration.")

    def dispatch(self, message, send):
        method = message["method"]
        if method in {"initialize", "ping", "notifications/initialized", "tools/list"}:
            reply = send(message)
            if method == "tools/list" and reply:
                data = reply["result"]
                data["tools"] = [
                    t for t in data["tools"] if t["name"].removeprefix("sciplot_") in ALLOWED
                ]
                for spec in data["tools"]:
                    if spec["name"] == "sciplot_app":
                        spec.pop("_meta", None)
                        spec["inputSchema"]["properties"]["action"]["enum"] = ["derivation"]
                        spec["description"] = "Read the specimen card for a panel and target."
            return reply
        if method != "tools/call" or "id" not in message:
            raise ValueError("Use a scoped MCP tools/call request.")
        params = message["params"]
        tool = params["name"].removeprefix("sciplot_")
        args = params.get("arguments", {})
        if tool == "study_propose":
            self.row["attempts"].append(False)
        self.row["tools"].append(params["name"])
        try:
            self.scope(tool, args)
        except ValueError as exc:
            reply = dict(jsonrpc="2.0", id=message["id"], error=dict(code=-32602, message=str(exc)))
        else:
            reply = send(message)
        result = reply.get("result", reply.get("error"))
        self.payloads.extend([params, result])
        if "error" in reply or result["isError"]:
            if tool == "study_propose":
                self.feedback = result.get("structuredContent", result)["message"]
            return reply
        data = result["structuredContent"]
        self.observe(tool, data)
        if tool == "study_propose":
            self.review(args["kind"], data)
        return reply

    def call(self, tool, **args):
        params = dict(name="sciplot_" + tool.removeprefix("sciplot_"), arguments=args)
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
        if self.case == "ledger_fact_check":
            assert "ledger_read" in self.events
            verify_ledger(output)
            self.row["attempts"].append(True)
            self.events.add("ledger_checked")
            self.row["facts"] = output
        assert len(self.row["tools"]) >= 2
        assert not self.row["local"] or self.row["verified_reports"]
        assert self.row["attempts"] and self.row["attempts"][-1]
        verify(self.case, self.root, self.before, self.events)

    def execute(self, agent, count):
        start = None
        elapsed = 0
        try:
            self.before = seed(self.root, self.worker, self.case)
            start = perf_counter()
            if isinstance(agent, External):
                agent.run(self, TASKS[self.case])
            else:
                output = agent(TASKS[self.case], self.call)
                self.finish(output)
            elapsed = perf_counter() - start
            self.row["completed"] = True
        except Exception:
            if start is not None:
                elapsed = perf_counter() - start
            self.row["failure"] = format_exc(limit=5)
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
        if case == "batch_pin_queue"
        else call("study_brief")
    )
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


def run(scratch, agent=reference, *, counter=None):
    if not __debug__:
        raise RuntimeError("Agent-Bench requires enabled acceptance assertions.")
    if counter is None:
        from .tokens import encoded

        counter = encoded
        encoding = "o200k_base"
    else:
        encoding = "custom"
    rows = []
    with Renderer() as worker:
        for case in TASKS:
            with (
                TemporaryDirectory(dir=Path(scratch).resolve()) as directory,
                patch.dict(os.environ, HOME=directory),
            ):
                rows.append(Trial(Path(directory) / "Study", worker, case).execute(agent, counter))
    result = report(rows)
    result["mode"] = (
        "reference"
        if agent is reference
        else "external"
        if isinstance(agent, External)
        else "injected"
    )
    result["client"] = {
        "reference": "scripted_reference",
        "external": "external",
        "injected": "injected_agent",
    }[result["mode"]]
    result["token_and_latency_budget"]["base_payload_tokens"] = sum(
        row["payload_tokens"] for row in rows if row["case"] in BASE_CASES
    )
    result["token_and_latency_budget"]["encoding"] = encoding
    if agent is reference:
        result["passed"] &= result["first_pass_rate"] == 1 and len(rows) == 15
    if agent is reference and encoding == "o200k_base":
        costs = {r["case"]: r["payload_tokens"] for r in rows}
        result["passed"] &= (
            sum(costs[k] for k in BASE_CASES) <= 22_000
            and sum(costs.values()) <= 40_000
            and max(costs["pin"], costs["toughness"]) <= 3_800
        )
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--mode", choices=["reference", "external"], default="reference")
    parser.add_argument(
        "--agent-cmd", help="External MCP client command, parsed as argv without a shell"
    )
    parser.add_argument("--max-turns", type=int, choices=[1, 2, 3], default=3)
    parser.add_argument("--timeout", type=int, default=180, help="Seconds per external turn")
    args = parser.parse_args()
    if (args.mode == "external") != bool(args.agent_cmd) or args.timeout <= 0:
        parser.error(
            "Use --agent-cmd only and always with --mode external, and a positive timeout."
        )
    agent = (
        External(args.agent_cmd, args.max_turns, args.timeout)
        if args.mode == "external"
        else reference
    )
    result = run(args.scratch, agent=agent)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)
