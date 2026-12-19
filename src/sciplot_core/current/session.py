"""Process-local references to explicit panels, plans and proofs."""

from copy import deepcopy
from pathlib import Path
from secrets import token_urlsafe

from .dialogue import handle


class Session:
    """Cache addresses and planning requests only. Reopen original files on every call."""

    def __init__(self, source):
        self.source = source
        self.refs = {}
        self.proofs = {}
        self.plans = {}

    def _register(self, table, value):
        while True:
            alias = token_urlsafe(6)
            if (
                alias not in self.refs
                and alias not in self.proofs
                and alias not in self.plans
            ):
                table[alias] = value
                return alias

    def request(self, message):
        if not isinstance(message, dict):
            raise ValueError("A request must be a JSON object.")
        req = dict(message)
        path = self.source
        if "plan" in req:
            if req.get("op") != "draw" or set(req) != {"op", "plan", "out"}:
                raise ValueError(
                    "Supply only draw, plan and out. Replan to change inputs."
                )
            key = req["plan"]
            if not isinstance(key, str) or key not in self.plans:
                raise ValueError("Unknown session plan. Repeat the plan.")
            original, stamp = self.plans[key]
            req = {**deepcopy(original), **req, "plan": stamp}
        elif "ref" in req:
            if not isinstance(req["ref"], str) or req["ref"] not in self.refs:
                raise ValueError("Unknown session reference. Reopen the panel.")
            path, req["ref"] = self.refs[req["ref"]]
        elif "proof" in req:
            if "dir" in req:
                raise ValueError(
                    "A stream proof already identifies its trial directory."
                )
            if not isinstance(req["proof"], str) or req["proof"] not in self.proofs:
                raise ValueError("Unknown session proof. Repeat the trial.")
            path, req["proof"], req["dir"] = self.proofs[req["proof"]]
        reply = handle(path, req)
        if "plan" in reply:
            reply["plan"] = self._register(self.plans, (deepcopy(req), reply["plan"]))
        if req["op"] in {"commit", "draw", "adjust"}:
            path = Path(req["out"]).expanduser() / reply["project"]
        if req["op"] == "draw":
            for row in reply["figures"]:
                if "ref" in row:
                    row["ref"] = self._register(self.refs, (path, row["ref"]))
        if "ref" in reply:
            reply["ref"] = (
                message["ref"]
                if req["op"] == "open" and req.get("ref") == reply["ref"]
                else self._register(self.refs, (path, reply["ref"]))
            )
        if "proof" in reply:
            reply["proof"] = self._register(
                self.proofs, (path, reply["proof"], req["out"])
            )
        return reply
