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



def specimen_positions(ir, layer, values):
    """Pack sampled heights in final millimetres. Only display x may move."""
    from math import hypot
    from .mark_geometry import fraction
    from sciplot_core.plot_layout.decorations import PT_MM

    panel=next(p for v in ir["views"] if layer in v["layers"]
               for p in ir["layout"]["panels"] if p["view_id"]==v["id"])
    _,_,w,h=panel["plot_mm"]
    sx,sy=[next(s for s in ir["scales"] if s["id"]==layer[d+"_scale"]) for d in "xy"]
    slot=w/(sx["domain"][1]-sx["domain"][0])
    style=next(m["style"] for m in layer["marks"] if m["type"]=="point")
    diameter=(2*style["marker_size_pt"]+style["marker_line_width_pt"])*PT_MM
    boxes={m["position"]:m for m in layer["marks"] if m["type"]=="boxplot"}
    xs=ir["datasets"][layer["dataset_id"]]["columns"][layer["mappings"]["x"]]["values"]
    result=list(xs)
    placed=[]
    for i in sorted(range(len(xs)),key=lambda i:(values[i],i)):
        x=xs[i]
        y=h*fraction(values[i],sy)
        box=boxes.get(x)
        near=False
        half=0
        if box:
            half=box["width_data"]*slot/2
            near=any(abs(h*fraction(box["summary"][key],sy)-y)<diameter*.7
                     for key in ("q1","median","q3"))
        limit=max(0,(slot-diameter)*.48-abs(x-round(x))*slot)
        side=1 if x>round(x) else -1
        options=[side*s*j*limit/32 for j in range(33) for s in ((1,-1) if box else (1,))]
        def penalty(delta, x=x,y=y,half=half,near=near,box=box):
            d=abs(delta)
            ink=abs(d-half) if box else d
            if near:
                ink=d-half
            gap=min((hypot(x*slot+delta-u,y-v) for u,v in placed if abs(v-y)<diameter*1.1),default=diameter*2)
            return max(0,diameter*1.08-gap)*4+max(0,.65*diameter-ink), d
        offset=min(options,key=penalty)
        placed.append((x*slot+offset,y))
        result[i]=x+offset/slot
    return result
