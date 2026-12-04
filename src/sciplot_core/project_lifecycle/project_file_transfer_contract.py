"""Closed request for an in-place, explicitly selected archive transfer."""
import math
from pathlib import Path
import re

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.panel_assembly.schema import PAGE_ID, PAGE_NAME
from sciplot_core.plot_grammar.styles import POINT_MARKER_DENSITY

from .contracts import RevisionToken
from .errors import EngineError


RECOVERY_COMMAND_PREFIX = "archive-selected-recovery:"


def transfer_command_key(key: str, *, version: int = 1) -> str:
    """Version 3 compensations have a distinct namespace; other versions share transfer history."""
    return (RECOVERY_COMMAND_PREFIX if version == 3 else "archive-selected-transfer:") + key


def _fields(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys.split()):
        raise ValueError("Unexpected or missing transfer fields.")


def _matches(value, pattern):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("Invalid transfer identity.")


def archive_path(value):
    if not isinstance(value, str) or not Path(value).is_absolute() or Path(value).suffix != ".sciplot":
        raise ValueError("Select an explicit absolute .sciplot path.")
    return Path(value)


def _page_token(token, identity):
    _fields(token, "project_id generation page_id revision member_sha256")
    if token["project_id"] != identity or type(token["revision"]) is not int or token["revision"] < 0:
        raise ValueError("The page token does not identify the selected project.")
    _matches(token["generation"], r"[A-Za-z0-9_.:-]{1,128}")
    _matches(token["page_id"], PAGE_ID["pattern"])
    _matches(token["member_sha256"], r"[a-f0-9]{64}")


def _reconciliation(request):
    decisions, pages = request["decisions"], request["page_rebinds"]
    if not isinstance(decisions, list) or not decisions or len(decisions) > 128:
        raise ValueError("Select each explicit incoming decision.")
    for value in decisions:
        action = value.get("action")
        fields = "action donor_project_id donor_revision"
        if action in ("advance", "keep"):
            fields += " base_transfer_key recipient_revision"
        if action == "advance":
            fields += " preserve_local_presentation"
        _fields(value, fields)
        _matches(value["donor_project_id"], r"[a-f0-9]{32}")
        RevisionToken.from_payload(value["donor_revision"])
        if action in ("advance","keep"):
            _matches(value["base_transfer_key"],r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
            RevisionToken.from_payload(value["recipient_revision"])
        if action not in ("advance","keep","import") or action == "advance" and value["preserve_local_presentation"] is not True:
            raise ValueError("Choose keep, independent import, or advance with exact local presentation kept.")
    _page_rebinds(request, pages)


def _page_rebinds(request, pages):
    if not isinstance(pages,list) or len(pages) > 16:
        raise ValueError("Select up to sixteen exact local pages.")
    for page in pages:
        _fields(page,"expected_page panels")
        _page_token(page["expected_page"],request["expected_project_id"])
        if not isinstance(page["panels"],list) or not 1 <= len(page["panels"]) <= 64:
            raise ValueError("Select the exact local panel IDs to rebind.")
        for panel in page["panels"]:
            _fields(panel,"panel_id recipient_plot_id")
            _matches(panel["panel_id"],r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
            _matches(panel["recipient_plot_id"],r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")

def _return_selection(request):
    returns = request["returns"]
    if not isinstance(returns, list) or not 1 <= len(returns) <= 128:
        raise ValueError("Choose the exact branches and fields to return.")
    seen = set()
    for row in returns:
        _fields(row, "donor_project_id handoff_id donor_revision recipient_revision edits")
        _matches(row["donor_project_id"], r"[a-f0-9]{32}")
        _matches(row["handoff_id"], r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
        donor = RevisionToken.from_payload(row["donor_revision"])
        RevisionToken.from_payload(row["recipient_revision"])
        key = row["donor_project_id"], donor
        if key in seen:
            raise ValueError("Choose one return selection per exact branch figure.")
        seen.add(key)
        edits = row["edits"]
        if not isinstance(edits, list) or not 1 <= len(edits) <= 64:
            raise ValueError("Choose the typed fields this return proposes.")
        edit_keys = set()
        for edit in edits:
            _fields(edit, "property target_id value")
            _matches(edit["property"], r"[a-z][a-z0-9_.]{0,63}")
            _matches(edit["target_id"], r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
            key = edit["property"], edit["target_id"]
            if key in edit_keys:
                raise ValueError("Choose each typed target at most once.")
            edit_keys.add(key)
    resolutions = request["resolutions"]
    if not isinstance(resolutions, list) or len(resolutions) > 128:
        raise ValueError("Resolve each displayed conflict explicitly.")
    keys = set()
    for row in resolutions:
        _fields(row, "conflict_id choice")
        _matches(row["conflict_id"], r"[a-f0-9]{64}")
        if row["choice"] not in ("keep_parent", "take_return", "set_aside") or row["conflict_id"] in keys:
            raise ValueError("Choose exactly one valid resolution for each conflict.")
        keys.add(row["conflict_id"])
    _page_rebinds(request, request["page_rebinds"])


def _recovery(request):
    common = "version recipient expected_project_id expected_generation transfer_key figures pages"
    keys = set(common.split()) | (request.keys() & {"trusted_issue","superseded_issue"})
    _fields(request," ".join(keys))
    figures,pages=request["figures"],request["pages"]
    if (not isinstance(figures,list) or not isinstance(pages,list) or not figures and not pages
            or len(figures)>16 or len(pages)>16):
        raise ValueError("Select one or more exact historical figure or page restorations.")
    labels = set()
    for item in figures:
        _fields(item,"label current restore appearance")
        label = item["label"]
        _matches(label,r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
        if label.casefold() in labels:
            raise ValueError("Name each compensation figure proof distinctly.")
        labels.add(label.casefold())
        current,restore=(RevisionToken.from_payload(item[k]) for k in ("current","restore"))
        if (current.plot_id!=restore.plot_id or current.authority!=restore.authority
                or current.revision<=restore.revision or item["appearance"] not in ("keep_current","exact_old")):
            raise ValueError("Choose a strictly earlier exact figure from the same lineage and an explicit appearance policy.")
    for item in pages:
        _fields(item,"current rebinds restore" if "restore" in item else "current rebinds")
        _page_token(item["current"],request["expected_project_id"])
        if "restore" in item:
            _page_token(item["restore"],request["expected_project_id"])
            if (item["restore"]["page_id"]!=item["current"]["page_id"]
                    or item["restore"]["revision"]>=item["current"]["revision"]):
                raise ValueError("Restore an earlier exact layout of the same named page.")
        rebinds=item["rebinds"]
        if not isinstance(rebinds,list) or len(rebinds)>64 or not rebinds and "restore" not in item:
            raise ValueError("Select an old layout or explicit stable panel rebinds.")
        for target in rebinds:
            _fields(target,"panel_id plot_id")
            _matches(target["panel_id"],r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
            _matches(target["plot_id"],r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
    for name in ("trusted_issue","superseded_issue"):
        if name in request:
            value=request[name]
            _fields(value,"paper_dir review_id")
            if not isinstance(value["paper_dir"],str) or not Path(value["paper_dir"]).is_absolute():
                raise ValueError("Select an explicit completed paper review folder.")
            _matches(value["review_id"],r"[a-f0-9]{64}")



def _local_figure_review(request):
    is_window = request["version"] == 6
    common = "version recipient expected_project_id expected_generation transfer_key figures page_rebinds"
    _fields(request, common + (" window" if is_window else ""))
    figures = request["figures"]
    if not isinstance(figures, list) or not (2 if is_window else 1) <= len(figures) <= 12:
        raise ValueError("Choose two to twelve physical comparison figures." if is_window else
                         "Choose one or more exact point–line figures.")
    labels, plots = set(), set()
    for row in figures:
        _fields(row, "expected_revision label scale_id" if is_window else "expected_revision label edits")
        token = RevisionToken.from_payload(row["expected_revision"])
        _matches(row["label"], r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
        if token.plot_id in plots or row["label"].casefold() in labels:
            raise ValueError("Choose each figure once and give it a distinct proof label.")
        plots.add(token.plot_id)
        labels.add(row["label"].casefold())
        if is_window:
            _matches(row["scale_id"], r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
            continue
        edits = row["edits"]
        if not isinstance(edits, list) or not 1 <= len(edits) <= 32:
            raise ValueError("Choose the represented marker targets to review.")
        targets = set()
        for edit in edits:
            _fields(edit, "property target_id value")
            _matches(edit["target_id"], r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
            if (edit["property"] != POINT_MARKER_DENSITY or edit["value"] not in ("manual", "physical")
                    or edit["target_id"] in targets):
                raise ValueError("Select each represented marker density policy once.")
            targets.add(edit["target_id"])
    if is_window:
        _window(request["window"])
    _page_rebinds(request, request["page_rebinds"])


def _window(window):
    _fields(window, "quantity dimension unit domain ticks out_of_range")
    _matches(window["quantity"], r"[a-z][a-z0-9_]{0,63}")
    if (window["dimension"] not in ("x", "y") or window["out_of_range"] not in ("refuse", "crop")
            or not isinstance(window["unit"], str) or not 1 <= len(window["unit"].strip()) <= 64):
        raise ValueError("Choose one measured quantity, axis, explicit unit and crop decision.")
    domain, ticks = window["domain"], window["ticks"]
    if (not isinstance(domain, list) or len(domain) != 2 or not isinstance(ticks, list) or not 2 <= len(ticks) <= 12
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in (*domain, *ticks))
            or not domain[0] < domain[1] or ticks != sorted(set(ticks))
            or not domain[0] <= ticks[0] < ticks[-1] <= domain[1]):
        raise ValueError("Choose finite increasing bounds and two to twelve distinct increasing in-range physical ticks.")


def parse_request(request):
    try:
        version = request.get("version")
        if type(version) is not int or version not in (1,2,3,4,5,6):
            raise ValueError("Expected transfer request 1 (copy), 2 (reconcile), 3 (compensate), 4 (return), 5 (marker layout) or 6 (physical window).")
        if version in (3,5,6):
            archive_path(request["recipient"])
            _matches(request["expected_project_id"], r"[a-f0-9]{32}")
            _matches(request["expected_generation"], r"[A-Za-z0-9_.:-]{1,128}")
            _matches(request["transfer_key"], r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
            (_recovery if version == 3 else _local_figure_review)(request)
            return request
        common = "version recipient expected_project_id expected_generation transfer_key include_whole_originals donors"
        _fields(request, common + {1: "", 2: " decisions page_rebinds",
                                   4: " returns page_rebinds resolutions"}[version])
        if request["include_whole_originals"] is not True:
            raise ValueError("An editable transfer needs explicit permission to copy whole selected originals and cropped assets.")
        archive_path(request["recipient"])
        _matches(request["expected_project_id"], r"[a-f0-9]{32}")
        _matches(request["expected_generation"], r"[A-Za-z0-9_.:-]{1,128}")
        _matches(request["transfer_key"], r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
        donors = request["donors"]
        if not isinstance(donors, list) or not (2 if version == 1 else 1) <= len(donors) <= 8:
            raise ValueError("Copy requires two to eight donors; reconcile allows one to eight.")
        identities = {request["expected_project_id"]}
        labels = set()
        for donor in donors:
            _fields(donor, "project_file expected_project_id items")
            archive_path(donor["project_file"])
            identity = donor["expected_project_id"]
            _matches(identity, r"[a-f0-9]{32}")
            if identity in identities:
                raise ValueError("Recipient and donors must have independent project identities.")
            identities.add(identity)
            items = donor["items"]
            if not isinstance(items, list) or not 1 <= len(items) <= 16:
                raise ValueError("Select between one and sixteen views from each donor.")
            for item in items:
                if not isinstance(item, dict) or item.get("policy") not in ("current", "exact"):
                    raise ValueError("Select current or exact saved donor evidence.")
                if item.get("kind") == "page" and version == 1:
                    _fields(item, "kind policy expected_page destination_page_id destination_name")
                    label = item["destination_page_id"]
                    _matches(label, PAGE_ID["pattern"])
                    if label == "default":
                        raise ValueError("Assign imported pages an explicit named recipient identity.")
                    name = item["destination_name"]
                    _matches(name, PAGE_NAME["pattern"])
                    if not name.strip() or len(name) > PAGE_NAME["maxLength"]:
                        raise ValueError("Give the recipient page a nonempty name.")
                    _page_token(item["expected_page"],identity)
                elif item.get("kind") == "figure":
                    _fields(item, "kind policy plot_id expected_revision label")
                    label = item["label"]
                    _matches(label, r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
                    if RevisionToken.from_payload(item["expected_revision"]).plot_id != item["plot_id"]:
                        raise ValueError("The figure token does not identify the selected figure.")
                else:
                    raise ValueError("Select an existing plot or page.")
                if label.casefold() in labels:
                    raise ValueError("Imported views need distinct labels.")
                labels.add(label.casefold())
        if version == 2:
            _reconciliation(request)
        elif version == 4:
            _return_selection(request)
        return request
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as exc:
        raise EngineError("project_file_transfer_invalid", str(exc)) from exc


def request_digest(request):
    return canonical_json_sha256(request, allow_nan=False)


def transfer_request_schema():
    """Describe the closed transfer form; parse_request also binds identities across fields."""
    from sciplot_core.plot_document.schema import closed, project_file_revision_schema

    path = {"type": "string", "pattern": r"^/.*\.sciplot$"}
    project_id = {"type": "string", "pattern": "^[a-f0-9]{32}$"}
    generation = {"type": "string", "pattern": "^[A-Za-z0-9_.:-]{1,128}$"}
    policy = {"enum": ["current", "exact"]}
    page_token = closed({"project_id": project_id, "generation": generation, "page_id": PAGE_ID,
                         "revision": {"type": "integer", "minimum": 0},
                         "member_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"}},
                        ["project_id", "generation", "page_id", "revision", "member_sha256"])
    page = closed({"kind": {"const": "page"}, "policy": policy, "expected_page": page_token,
                   "destination_page_id": {**PAGE_ID, "not": {"const": "default"}}, "destination_name": PAGE_NAME},
                  ["kind", "policy", "expected_page", "destination_page_id", "destination_name"])
    figure = closed({"kind": {"const": "figure"}, "policy": policy, "plot_id": {"type": "string"},
                     "expected_revision": project_file_revision_schema(),
                     "label": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$"}},
                    ["kind", "policy", "plot_id", "expected_revision", "label"])
    donor = closed({"project_file": path, "expected_project_id": project_id,
                    "items": {"type": "array", "minItems": 1, "maxItems": 16, "items": {"oneOf": [page, figure]}}},
                   ["project_file", "expected_project_id", "items"])
    previous = closed({"version": {"type": "integer", "const": 1}, "recipient": path, "expected_project_id": project_id,
                   "expected_generation": generation, "include_whole_originals": {"const": True},
                   "transfer_key": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"},
                   "donors": {"type": "array", "minItems": 2, "maxItems": 8, "items": donor}},
                  ["version", "recipient", "expected_project_id", "expected_generation", "include_whole_originals",
                   "transfer_key", "donors"])
    common = previous["properties"]
    token = project_file_revision_schema()
    decision = {
        "donor_project_id": common["expected_project_id"], "donor_revision": token,
    }
    local = {**decision, "base_transfer_key": common["transfer_key"], "recipient_revision": token}
    actions = [
        closed({"action": {"const": "advance"}, **local, "preserve_local_presentation": {"const": True}},
               ["action", *local, "preserve_local_presentation"]),
        closed({"action": {"const": "keep"}, **local}, ["action", *local]),
        closed({"action": {"const": "import"}, **decision}, ["action", *decision]),
    ]
    panel_id = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"}
    panel = closed({"panel_id": panel_id, "recipient_plot_id": panel_id},
                   ["panel_id", "recipient_plot_id"])
    rebind = closed({"expected_page": page["properties"]["expected_page"],
                     "panels": {"type": "array", "minItems": 1, "maxItems": 64, "items": panel}}, ["expected_page", "panels"])
    next_version = closed({
        **common, "version": {"type": "integer", "const": 2},
        "donors": {**common["donors"], "minItems": 1,
                   "items": {**donor, "properties": {**donor["properties"],
                             "items": {**donor["properties"]["items"], "items": figure}}}},
        "decisions": {"type": "array", "minItems": 1, "maxItems": 128, "items": {"oneOf": actions}},
        "page_rebinds": {"type": "array", "maxItems": 16, "items": rebind},
    }, [*previous["required"], "decisions", "page_rebinds"])
    history_figure = closed({"label": figure["properties"]["label"], "current": token, "restore": token,
                             "appearance": {"enum": ["keep_current", "exact_old"]}},
                            ["label", "current", "restore", "appearance"])
    pin = closed({"panel_id": panel_id, "plot_id": panel_id}, ["panel_id", "plot_id"])
    history_page = closed({"current": page_token, "restore": page_token,
                           "rebinds": {"type": "array", "maxItems": 64, "items": pin}},
                          ["current", "rebinds"])
    history_page.update({"if": {"not": {"required": ["restore"]}},
                         "then": {"properties": {"rebinds": {"minItems": 1}}}})
    issue = closed({"paper_dir": {"type": "string", "pattern": "^/"},
                    "review_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}, ["paper_dir", "review_id"])
    retained = closed({
        **{key: common[key] for key in ("recipient", "expected_project_id", "expected_generation", "transfer_key")},
        "version": {"type": "integer", "const": 3},
        "figures": {"type": "array", "maxItems": 16, "items": history_figure},
        "pages": {"type": "array", "maxItems": 16, "items": history_page},
        "trusted_issue": issue, "superseded_issue": issue,
    }, ["version", "recipient", "expected_project_id", "expected_generation", "transfer_key", "figures", "pages"])
    retained["anyOf"] = [{"properties": {key: {"minItems": 1}}} for key in ("figures", "pages")]
    typed_edit = closed({"property": {"type": "string", "pattern": "^[a-z][a-z0-9_.]{0,63}$"},
                         "target_id": panel_id, "value": {}}, ["property", "target_id", "value"])
    incoming = closed({**decision, "handoff_id": common["transfer_key"], "recipient_revision": token,
                       "edits": {"type": "array", "minItems": 1, "maxItems": 64, "items": typed_edit}},
                      [*decision, "handoff_id", "recipient_revision", "edits"])
    resolution = closed({"conflict_id": issue["properties"]["review_id"],
                         "choice": {"enum": ["keep_parent", "take_return", "set_aside"]}},
                        ["conflict_id", "choice"])
    returned = closed({**next_version["properties"], "version": {"type": "integer", "const": 4},
                       "returns": {"type": "array", "minItems": 1, "maxItems": 128, "items": incoming},
                       "resolutions": {"type": "array", "maxItems": 128, "items": resolution}},
                      [*previous["required"], "returns", "resolutions", "page_rebinds"])
    del returned["properties"]["decisions"]
    marker_edit = closed({"property": {"const": POINT_MARKER_DENSITY}, "target_id": panel_id,
                          "value": {"enum": ["manual", "physical"]}})
    marker_figure = closed({"expected_revision": token, "label": figure["properties"]["label"],
                            "edits": {"type": "array", "minItems": 1, "maxItems": 32, "items": marker_edit}})
    markers = closed({
        **{key: common[key] for key in ("recipient", "expected_project_id", "expected_generation", "transfer_key")},
        "version": {"type": "integer", "const": 5},
        "figures": {"type": "array", "minItems": 1, "maxItems": 12, "items": marker_figure},
        "page_rebinds": next_version["properties"]["page_rebinds"],
    })
    window = closed({"quantity": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,63}$"},
                     "dimension": {"enum": ["x", "y"]},
                     "unit": {"type": "string", "minLength": 1, "maxLength": 64},
                     "domain": {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "number"}},
                     "ticks": {"type": "array", "minItems": 2, "maxItems": 12, "uniqueItems": True,
                               "items": {"type": "number"}},
                     "out_of_range": {"enum": ["refuse", "crop"]}})
    window_figure = closed({"expected_revision": token, "label": figure["properties"]["label"], "scale_id": panel_id})
    windows = closed({**markers["properties"], "version": {"type": "integer", "const": 6}, "window": window,
                      "figures": {"type": "array", "minItems": 2, "maxItems": 12, "items": window_figure}})
    return {"oneOf": [previous, next_version, retained, returned, markers, windows]}
