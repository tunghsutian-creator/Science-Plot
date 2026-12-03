"""Discover both modes of the native transfer review without a second tool."""

from sciplot_core.plot_document.schema import closed, project_file_revision_schema
from sciplot_core.project_lifecycle.project_file_transfer_contract import transfer_request_schema


def transfer_review_schema():
    previous = transfer_request_schema()
    common = previous["properties"]
    donor = common["donors"]["items"]
    page, figure = donor["properties"]["items"]["items"]["oneOf"]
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
    panel = closed({"panel_id": {"type": "string", "minLength": 1}, "recipient_plot_id": {"type": "string", "minLength": 1}},
                   ["panel_id", "recipient_plot_id"])
    rebind = closed({"expected_page": page["properties"]["expected_page"],
                     "panels": {"type": "array", "minItems": 1, "items": panel}}, ["expected_page", "panels"])
    next_version = closed({
        **common, "version": {"type": "integer", "const": 2},
        "donors": {**common["donors"], "minItems": 1,
                   "items": {**donor, "properties": {**donor["properties"],
                             "items": {**donor["properties"]["items"], "items": figure}}}},
        "decisions": {"type": "array", "minItems": 1, "items": {"oneOf": actions}},
        "page_rebinds": {"type": "array", "items": rebind},
    }, [*previous["required"], "decisions", "page_rebinds"])
    return {"oneOf": [previous, next_version]}
