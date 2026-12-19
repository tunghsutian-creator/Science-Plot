"""Process-local references to explicit panels, plans and proofs."""

from copy import deepcopy
from pathlib import Path
from secrets import token_urlsafe
from weakref import finalize

from sciplot_core.plot_backends.managed import Renderer

from .dialogue import handle
from . import project
from .scene import reference
from .snapshot import open_source


class Session:
    """Reuse a worker, reopening guarded project snapshots on every call."""

    def __init__(self, source):
        self.renderer = Renderer()
        self._finalize = finalize(self, self.renderer.close)
        self.source = source
        self.current_project_path = Path(source) if str(source) != "-" else None
        self.archived = set()
        self.refs = {}
        self.proofs = {}
        self.plans = {}

    def close(self):
        self._finalize()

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

    def _advance(self, before, path, latest):
        """Only advance aliases bound to the generation we actually edited."""
        original, doc, old_gen, _ = before
        after, gen = project.read(path)
        if after["project_id"] != doc["project_id"]:
            raise project.Conflict("Reopen the saved project. Its identity changed.")
        new = {f["plot_id"]: reference(path, gen, f) for f in after["figures"]}
        if latest not in new.values():
            raise project.Conflict("Reopen the saved project. Its generation changed.")
        moved = {
            reference(original, old_gen, f): new[f["plot_id"]] for f in doc["figures"]
        }
        for alias, (_, old) in self.refs.items():
            if old not in moved:
                continue
            if path != original and moved[old] == latest:
                # Explicit copies retain read access to the previous version
                # of the edited panel, but may not fork a stale edit.
                self.archived.add(alias)
            else:
                self.refs[alias] = (path, moved[old])
        if path != original:
            for alias, (source, _, _) in self.proofs.items():
                if Path(source).expanduser().resolve() == original:
                    self.archived.add(alias)

    def request(self, message):
        if not isinstance(message, dict):
            raise ValueError("A request must be a JSON object.")
        req = dict(message)
        path = self.source
        # An old copy can be inspected. It cannot mint writable handles
        # to a sibling on the abandoned branch by opening a different panel.
        if (
            req.get("op") in {"adjust", "commit", "refine", "try"}
            or req.get("op") == "open"
            and "panel" in req
        ) and any(
            isinstance(req.get(k), str) and req[k] in self.archived
            for k in ("ref", "proof")
        ):
            raise project.Conflict(
                "Use the latest saved panel or reopen the current project."
            )
        if "plan" in req:
            if req.get("op") != "draw" or set(req) != {"op", "plan", "out"}:
                raise ValueError(
                    "Supply only draw, plan and out. Replan to change inputs."
                )
            key = req["plan"]
            if not isinstance(key, str) or key not in self.plans:
                raise ValueError("Unknown session plan. Repeat the plan.")
            original, stamp, path = self.plans[key]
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
        editing = req["op"] in {"commit", "adjust"}
        if editing:
            before = open_source(path, allow_panel=True)
        reply = handle(path, req, renderer=self.renderer)
        if "plan" in reply:
            reply["plan"] = self._register(
                self.plans, (deepcopy(req), reply["plan"], path)
            )
        if editing or req["op"] in {"draw", "create"}:
            if "project" in reply:
                path = Path(req.get("out", ".")).expanduser() / reply["project"]
            path = project.project_path(path)
            if editing:
                self._advance(before, path, reply["ref"])
            self.current_project_path = self.source = path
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
