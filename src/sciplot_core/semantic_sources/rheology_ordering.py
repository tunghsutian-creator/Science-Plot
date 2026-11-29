"""Order rheology sweep samples deterministically."""

from __future__ import annotations

from sciplot_core.foundation.text_values import (
    token as _token,
)


from sciplot_core.semantic_sources.models import (
    RheologySweepSample,
)


class AmbiguousFrequencySeriesOrder(ValueError):
    """An original Test name identifies multiple ordered series."""


def _sweep_sample_order_key(sample: RheologySweepSample) -> tuple[float, str]:
    storage_points = [
        (row["x"], row["storage_modulus"])
        for row in sample.rows
        if "x" in row and "storage_modulus" in row
    ]
    if not storage_points:
        return (float("inf"), sample.sample.casefold())
    reference_x = max(x_value for x_value, _storage in storage_points)
    _x_value, storage = min(storage_points, key=lambda item: abs(item[0] - reference_x))
    return (storage, sample.sample.casefold())


def _ordered_sweep_samples(
    samples: list[RheologySweepSample],
    series_order: object = None,
    *,
    frequency_source_samples: list[RheologySweepSample] | None = None,
) -> list[RheologySweepSample]:
    if not isinstance(series_order, list | tuple):
        return samples
    requested = [
        (sample.strip(), index)
        for index, sample in enumerate(series_order)
        if isinstance(sample, str) and sample.strip()
    ]
    if not requested:
        return samples
    sources = frequency_source_samples or []
    condition_labels = {source.sample for source in sources if source.source_interval is not None}
    # The token drops signs and punctuation. An explicit complete condition
    # is an exact label, not an instruction to rank other token collisions.
    exact = {label: rank for label, rank in requested if label in condition_labels}
    order = {_token(label): rank for label, rank in requested if label not in exact}
    alias_ranks = _frequency_order_aliases(samples, sources, order)
    fallback = len(series_order) if condition_labels else len(order)

    def rank(sample: RheologySweepSample) -> tuple[int, str]:
        explicit = exact.get(sample.sample)
        if explicit is None:
            explicit = order.get(_token(sample.sample), alias_ranks.get(sample.sample, fallback))
        return (explicit, sample.sample.casefold())

    return sorted(samples, key=rank)


def _frequency_order_aliases(
    samples: list[RheologySweepSample], sources: list[RheologySweepSample], order: dict[str, int],
) -> dict[str, int]:
    if not sources:
        return {}
    # Old requests name the Test, while the current traces name its Result
    # condition. Use the original evidence, not a guessed suffix on the label.
    direct_labels = {_token(sample.sample) for sample in samples}
    aliases: dict[str, set[str]] = {}
    for source in sources:
        if source.source_interval is not None:
            alias = _token(source.source_interval["sample"])
            if alias in order and alias not in direct_labels:
                aliases.setdefault(alias, set()).add(source.sample)
    ranks: dict[str, int] = {}
    for alias, labels in aliases.items():
        if len(labels) > 1:
            choices = ", ".join(sorted(labels))
            raise AmbiguousFrequencySeriesOrder(
                f"Ambiguous frequency series_order; use the complete condition labels: {choices}."
            )
        label, = labels
        ranks[label] = order[alias]
    return ranks
