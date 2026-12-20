"""Display externally supplied statistics. No statistical estimator runs here."""
from dataclasses import dataclass

@dataclass(frozen=True)
class BoxSummary:
    whisker_low: float
    q1: float
    median: float
    q3: float
    whisker_high: float
    mean: float


def box_summary(mark):
    box = BoxSummary(**mark["summary"])
    if not box.whisker_low <= box.q1 <= box.median <= box.q3 <= box.whisker_high:
        raise ValueError("Box whiskers and quartiles must be supplied in order.")
    return box


def jitter(xs, width):
    """Center each set of specimens in source order, with 15% clearance per side."""
    from collections import Counter
    counts, seen = Counter(xs), Counter()
    result = []
    for x in xs:
        n = counts[x]
        result.append(x + .7 * width * (seen[x] - (n - 1) / 2) / max(1, n - 1))
        seen[x] += 1
    return result
