"""Cross-panel house-style assignments from synthetic, pinned study labels."""

from copy import deepcopy
from hashlib import sha256
from itertools import product

import pytest

from sciplot_core.current import linked
from sciplot_core.rendering_contract import resolved_style_defaults
from sciplot_core.rendering_contract.registry import writer_binding
from sciplot_core.study import appearance as art


SAMPLES = ("E0", "E2", "E3", "E4")
SLOTS = {s: i for i, s in enumerate(SAMPLES)}


def study(*rosters):
    topics, links, files = {}, {}, {}
    for i, roster in enumerate(rosters or [SAMPLES]):
        pins = {}
        for s in roster:
            key = f"{i}/{s}.csv"
            digest = sha256(key.encode()).hexdigest()
            pins[key] = digest
            links[key] = dict(sample=s, pins={key: digest})
            files[key] = dict(sha256=digest)
        topics[str(i)] = dict(sources=list(pins), pins=pins)
    return dict(topics=topics, links=links), files


def curve(names):
    return dict(kind="curve", groups=[dict(name=n) for n in names])


def points(name, labels):
    return dict(name=name, labels=labels, values=list(range(len(labels))))


def test_omitted_first_material_retains_house_ordinals_and_paper_profiles():
    config, files = study(SAMPLES[::-1])
    data = curve(["E4", "E2", "E3"])
    original = deepcopy((data, config, files))
    bound = art.bind(data, config, files)
    assert (data, config, files) == original
    assert bound["sample_indices"] == {"E2": 1, "E3": 2, "E4": 3}
    assert bound["rendering_contract"] == writer_binding()
    art.check(bound)
    profiles = art.profiles(bound["sample_indices"])
    assert linked.profiles({"samples": profiles}) == profiles
    assert set(profiles) == {"E2", "E3", "E4"}
    for sample, index in bound["sample_indices"].items():
        point = resolved_style_defaults("point", index, binding=writer_binding())
        assert profiles[sample] == dict(
            color=point["marker_color"], marker=point["marker"]
        )
        for kind in ("line", "point", "errorbar"):
            assert art.defaults(kind, index) == resolved_style_defaults(
                kind, index, binding=writer_binding()
            )
    bound["rendering_contract"]["content_hash"] = "0" * 64
    with pytest.raises(ValueError):
        art.check(bound)


@pytest.mark.parametrize("separator", [None, ", ", " · "])
def test_two_levels_follow_values_in_grouped_observations_and_curves(separator):
    pairs = list(product(("50%", "33%"), SAMPLES[::-1]))
    if separator is None:
        names = [f"{sample} · {level}" for level, sample in pairs]
        data = dict(groups=[dict(name=n) for n in names], condition="Weight reduction")
        grid = art.paired(names)
    else:
        names = [
            f"{sample}{separator}{level} weight reduction" for level, sample in pairs
        ]
        data = curve(names)
        grid = art.factor(names)
    assert art.indices(data, *study()) == SLOTS
    samples, levels, order = grid
    assert levels == ["33%", "50%"]
    assert [(levels[j], samples[i]) for i, j in order] == pairs
    data["groups"].pop()
    assert art.indices(data, *study()) == {}


def test_scatter_levels_are_independent_of_row_and_group_order():
    groups = [
        points("50% weight reduction", list(SAMPLES)),
        points("33% weight reduction", list(reversed(SAMPLES))),
    ]
    assert art.indices(dict(kind="scatter", groups=groups), *study()) == SLOTS
    samples, levels, order = art.scatter(groups)
    assert levels == ["33%", "50%"]
    assert [(samples[i], j) for i, j in order] == [
        (s, level) for g, level in zip(groups, (1, 0), strict=True) for s in g["labels"]
    ]


def test_mixed_scatter_literature_rows_do_not_become_study_samples():
    pairs = list(product(SAMPLES[::-1], ("50%", "33%")))
    own = points("This work", [f"{s} ({level})" for s, level in pairs])
    groups = [
        points("Sandwich foam", ["E0", "E0"]),
        own,
        points("Bulk polymer", ["Other"]),
    ]
    data = dict(kind="scatter", groups=groups)
    before = deepcopy(data)
    assert art.indices(data, *study()) == SLOTS
    samples, levels, order = art.scatter(groups)
    assert [(samples[i], levels[j]) for i, j in order] == pairs
    assert data == before
    own["labels"][1] = own["labels"][0]
    assert art.indices(data, *study()) == {}


def test_conflicting_topics_unknown_labels_and_unmatched_conditions_stay_local():
    assert art.indices(curve(["E2", "E3"]), *study(SAMPLES, ("Q", "E2", "E3"))) == {}
    assert art.indices(curve(["E2", "e3"]), *study()) == {}
    assert art.indices(curve(["Measured", "Total fit", "Baseline"]), *study()) == {}
    assert art.paired(["E2 · 50%", "E2 · 50.0%"]) is None
    assert art.profiles({}) == {}


@pytest.mark.parametrize("changed", ["E0", "E2"])
def test_one_stale_source_does_not_renumber_surviving_subset(changed):
    config, files = study()
    files[f"0/{changed}.csv"]["sha256"] = "0" * 64
    assert art.indices(curve(["E2", "E3", "E4"]), config, files) == {}
