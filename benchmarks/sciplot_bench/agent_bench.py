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

from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.study import Study, handle, mcp, proposals, invariance

from .agent_cases import NONLOCAL, PANEL, TASKS, seed, statistics, verify


def report(tasks):
    if not tasks:
        raise ValueError("No tasks executed.")
    local = [t for t in tasks if t["local"]]
    drift = sum(bool(t["unexpected_drift"]) for t in local)
    return dict(
        first_pass_rate=mean(int(bool(t["attempts"] and t["attempts"][0])) for t in tasks),
        mean_correction_turns=mean(t["attempts"].count(False) for t in tasks),
        unintended_change_rate=drift / len(local) if local else 0.0,
        local_tasks=len(local),
        token_and_latency_budget=dict(
            payload_tokens=sum(t["payload_tokens"] for t in tasks),
            median_latency_ms=round(median(t["latency_ms"] for t in tasks), 3),
        ),
        passed=not drift
        and all(t["completed"] and t["attempts"] and t["attempts"][-1] for t in tasks),
        tasks=tasks,
    )


class Trial:
    def __init__(self, root, worker, case):
        self.root, self.worker, self.case = root, worker, case
        self.events = set()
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
        if tool == "table_inspect":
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
            for pin in data.get("context", {}).get("panel_pins", {}).get(PANEL, []):
                if pin["resolved_target"]["target"] == "view:bar":
                    self.events.add("pin")

    def review(self, kind, data):
        entry = proposals.load(Study(self.root), data["proposal_id"])
        receipts = [p["receipt"] for p in entry["panels"].values()]
        clean = (
            data["layout_ok"]
            and receipts
            and all(
                r["publication_qa"] == "passed" and r["scientific_audit"] == "passed"
                for r in receipts
            )
        )
        self.row["attempts"][-1] = bool(clean)
        if kind == "adjust":
            proofs = entry["invariance_report"]
            assert proofs.keys() == entry["panels"].keys()
            assert data["invariance_report"] == {
                k: invariance.compact(v) for k, v in proofs.items()
            }
            for proof in proofs.values():
                self.row["unexpected_drift"].extend(proof["unexpected_drift"])
                if any(
                    m.get("delta_mm") == [-2, 0, 0, 0] and m["target"] == "view:bar"
                    for m in proof["modified"]
                ):
                    self.events.add("left_2mm")
                self.row["verified_reports"] += 1
        if clean and not self.row["unexpected_drift"]:
            self.row["audited_panels"] += len(receipts)
            handle(
                self.root, dict(op="accept", proposal_id=data["proposal_id"]), renderer=self.worker
            )

    def call(self, tool, **args):
        tool = tool.removeprefix("sciplot_")
        if "paper" in args or tool not in {
            "study_brief",
            "table_inspect",
            "panel_inspect",
            "study_propose",
            "study_impact",
            "study_rebuild",
            "rules_catalog",
        }:
            raise ValueError("Use the current synthetic study only.")
        if tool == "study_propose":
            self.row["attempts"].append(False)
            if self.row["local"] and args["kind"] != "adjust":
                raise ValueError("Local tasks require adjust.")
        params = dict(name="sciplot_" + tool, arguments=args)
        self.row["tools"].append(params["name"])
        reply = mcp.reply(
            self.root,
            self.worker,
            dict(jsonrpc="2.0", id=len(self.payloads) + 1, method="tools/call", params=params),
        )
        result = reply.get("result", reply.get("error"))
        self.payloads.extend([params, result])
        if "error" in reply or result["isError"]:
            raise ValueError(result.get("structuredContent", result))
        data = result["structuredContent"]
        self.observe(tool, data)
        if tool == "study_propose":
            self.review(args["kind"], data)
        return data

    def execute(self, agent, count):
        start = None
        elapsed = 0
        try:
            before = seed(self.root, self.worker, self.case)
            start = perf_counter()
            agent(TASKS[self.case], self.call)
            elapsed = perf_counter() - start
            assert len(self.row["tools"]) >= 2
            assert not self.row["local"] or self.row["verified_reports"]
            verify(self.case, self.root, before, self.events)
            self.row["completed"] = True
        except Exception:
            if start is not None and not elapsed:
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


def reference(prompt, call):
    """Reproducible scripted actions. Prompt interpretation by a model is a separate experiment."""
    case = next(k for k, v in TASKS.items() if prompt == v)
    brief = call("study_brief")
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
    with (
        TemporaryDirectory(dir=scratch) as directory,
        patch.dict(os.environ, HOME=directory),
        Renderer() as worker,
    ):
        rows = [
            Trial(Path(directory) / case, worker, case).execute(agent, counter) for case in TASKS
        ]
    result = report(rows)
    result["client"] = "scripted_reference" if agent is reference else "injected_agent"
    result["token_and_latency_budget"]["encoding"] = encoding
    if agent is reference and encoding == "o200k_base":
        costs = {r["case"]: r["payload_tokens"] for r in rows}
        result["passed"] &= (
            result["first_pass_rate"] == 1
            and sum(costs.values()) <= 22_000
            and max(costs["pin"], costs["toughness"]) <= 3_800
        )
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("scratch", type=Path)
    args = parser.parse_args()
    result = run(args.scratch)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)
