"""A caption with a note can close a curve without offering a new curve."""

import pytest

from sciplot_core.study import curvebook, sheettrace
from test_study_curvebook import _PAIRED
from test_study_panelseries import setup

_NEXT = "Fig. S12d   Spatial distribution"
_NOTE = "Each color strip repeats the same profile vertically."
_CAPTION = [_NEXT, None, None, _NOTE]


@pytest.mark.parametrize("gap", [1, 2])
def test_caption_with_note_only_ends_previous_section(tmp_path, gap):
    # Even if the following rows look like XY data, the annotated title
    # is not a standalone header for a supported curve.
    args = setup(tmp_path, [*_PAIRED, *([[]] * gap), _CAPTION, *_PAIRED[1:]])
    sections = sheettrace.inspect(*args[:-1])
    assert set(sections) == {"b"}
    assert sections["b"]["range"] == "A1:D7"
    assert curvebook.read(*args[:-1], "d") is None
    a, b = curvebook.read(*args)["groups"]
    assert a["locator"] == "Figure S12!A4:B7"
    assert b["locator"] == "Figure S12!C4:D5"
    assert (a["x"], a["values"]) == ([0, 0, 4, 2], [2, 1, 3, -0.01])
    assert (b["x"], b["values"]) == ([0, 3], [4, 6])


@pytest.mark.parametrize(
    "boundary",
    [
        pytest.param([_CAPTION], id="no-blank-row"),
        pytest.param([[], [_NEXT, 42]], id="number"),
        pytest.param([[], ["Fig. S12a Earlier", _NOTE]], id="earlier"),
        pytest.param([[], ["Fig. S12d", _NOTE]], id="no-title"),
        pytest.param([[], [_NEXT, "=SUM(A1:A2)"]], id="formula"),
        pytest.param([[], ["Fig. S12d also Fig. S12e", _NOTE]], id="mixed"),
        pytest.param([[], [_NEXT, "42"]], id="numeric-text"),
        pytest.param([[], [_NEXT, "-1.2e-4"]], id="scientific-notation"),
        pytest.param([[], ["Fig. S13d   Another figure", _NOTE]], id="other-figure"),
        pytest.param([[], ["Fig. S12c and S12d", _NOTE]], id="shared-title"),
        pytest.param([[], [_NEXT, "Fig. S12e   Another panel"]], id="two-titles"),
        pytest.param([[], [_NEXT, _NOTE, "Other"]], id="extra-cell"),
        pytest.param([[], [1, 2], [], _CAPTION], id="resumed-data"),
        pytest.param(
            [[], [None, None, 9, 10], [], _CAPTION], id="resumed-second-group"
        ),
    ],
)
def test_ambiguous_boundary_never_truncates_curve(tmp_path, boundary):
    args = setup(tmp_path, [*_PAIRED, *boundary, *_PAIRED[1:]])
    with pytest.raises(ValueError):
        curvebook.read(*args)
