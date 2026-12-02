"""The public request names an observed candidate, never its coordinates."""

from typing import Any

from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed

PEAK_EDIT = "annotation.peak"
_OFFSET = {"type": "array", "minItems": 2, "maxItems": 2,
           "items": {"type": "number", "minimum": -50, "maximum": 50}}
_TEXT = {"type": "string", "minLength": 1, "maxLength": 500}


def peak_edit_schema() -> dict[str, Any]:
    anchor = {"selector": closed({"target": IDENTIFIER,
                                  "window": closed({"min": {"type": "number"}, "max": {"type": "number"},
                                                    "unit": {"type": "string", "minLength": 1, "maxLength": 64}}),
                                  "polarity": {"enum": ["maximum", "minimum"]}}), "candidate_id": DIGEST}
    display = {"text": _TEXT, "offset_mm": _OFFSET}
    return {"oneOf": [
        closed({"op": {"const": "add"}, **anchor, **display}),
        {**closed({"op": {"const": "edit"}, **display}, ["op"]),
         "anyOf": [{"required": ["text"]}, {"required": ["offset_mm"]}]},
        closed({"op": {"const": "rebind"}, **anchor}),
        closed({"op": {"const": "remove"}}),
    ]}
