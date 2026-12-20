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


def jitter(xs, width, ys=None, *, span=None):
    """Pack nearby heights in separate lanes without changing row order."""
    from collections import defaultdict, deque
    from heapq import heapify, heappush, heappop

    groups = defaultdict(list)
    for i, x in enumerate(xs):
        groups[x].append(i)
    result = list(xs)
    if ys is None:
        ys = [0] * len(xs)
    reach = (span or max(ys, default=0) - min(ys, default=0)) * 0.045 or 1
    for x, indices in groups.items():
        ordered = sorted(indices, key=ys.__getitem__)
        left, count = 0, 3
        for j, i in enumerate(ordered):
            while ys[i] - ys[ordered[left]] >= reach:
                left += 1
            count = max(count, j - left + 1)
        free = [(abs(lane - (count - 1) / 2), 0, lane) for lane in range(count)]
        heapify(free)
        busy = deque()
        for i in ordered:
            while busy and ys[i] - busy[0][0] >= reach:
                heappush(free, busy.popleft()[1])
            distance, uses, lane = heappop(free)
            result[i] = x + width * 0.78 * (lane / (count - 1) - 0.5)
            busy.append((ys[i], (distance, uses + 1, lane)))
    return result
