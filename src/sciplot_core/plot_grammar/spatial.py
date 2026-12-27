"""Scientific XYZ scales and the same pinhole camera used by Veusz Scene3D."""

from itertools import product
from math import asin, atan2, cos, degrees, hypot, log10, radians, sin

from .continuous import increasing, numeric

PRESETS = {
    "isometric": (-45, 32, 14),
    "front_left": (-57, 19, 10),
    "spectra_oblique": (-66, 31, 12),
}
CORNERS = tuple(product((0, 1), repeat=3))


def camera(coord):
    aspect = coord["box_aspect"]
    if (
        not isinstance(aspect, list)
        or len(aspect) != 3
        or any(not numeric(a) or a <= 0 for a in aspect)
        or min(aspect) < max(aspect) * 0.01
    ):
        raise ValueError("Use three positive box_aspect lengths with ratio at most 100.")
    cam = coord["camera"]
    if isinstance(cam, str) and cam in PRESETS:
        return PRESETS[cam]
    if (
        not isinstance(cam, dict)
        or cam.keys() != {"azimuth_deg", "elevation_deg", "distance"}
        or not all(map(numeric, cam.values()))
    ):
        raise ValueError(
            "Choose a camera preset or supply azimuth_deg, elevation_deg and distance."
        )
    az, el, d = cam["azimuth_deg"], cam["elevation_deg"], cam["distance"]
    if not -90 < el < 90 or not 1 <= d <= 50:
        raise ValueError("Use a nonpolar camera with distance 1 to 50.")
    return az, el, d


def domains(coord, datasets):
    result = {}
    for d, axis in coord["axes"].items():
        cols = [ds["columns"][d] for ds in datasets]
        if any(c["unit"] != axis["unit"] for c in cols):
            raise ValueError(f"3D {d} axis units must match every source.")
        values = [v for c in cols for v in c["values"]]
        if not values or not all(map(numeric, values)):
            raise ValueError("Supply a complete finite XYZ triple for every row.")
        lo, hi = min(values), max(values)
        log = axis["scale"] == "log"
        if log and lo <= 0:
            raise ValueError(f"Log {d} requires positive measurements.")
        if "limits" in axis:
            a, b = increasing(axis["limits"], d + " limits")
            if a > lo or b < hi:
                raise ValueError(f"3D {d} limits must contain every observation.")
        elif log:
            delta = 10 ** (0.08 * (log10(hi) - log10(lo) or 1))
            a, b = lo / delta, hi * delta
        else:
            pad = 0.08 * (hi - lo or abs(lo) or 1)
            a, b = lo - pad, hi + pad
        if (
            log
            and (a < 1e-99 or b > 1e99)
            or not numeric(b - a)
            or b - a < (abs(a) + abs(b)) * 1e-8
        ):
            raise ValueError(f"Choose representable {d} limits for the native axis.")
        result[d] = [a, b]
    return result


def fraction(axis, domain, value):
    a, b = domain
    if axis["scale"] == "log":
        a, b, value = map(log10, (a, b, value))
    t = (value - a) / (b - a)
    return 1 - t if axis["direction"] == "descending" else t


class Camera:
    """Match rotate3M4 (Rz Ry Rx), camera pointing along +z and auto-fit box."""

    def __init__(self, coord):
        az, el, self.distance = camera(coord)
        c, s = cos(radians(-90 - az)), sin(radians(-90 - az))
        u, v = cos(radians(el)), sin(radians(el))
        self.matrix = ((c, -s, 0), (-v * s, -v * c, u), (-u * s, -u * c, -v))
        self.rotation = list(map(degrees, (atan2(-u * c, -v), asin(u * s), atan2(-v * s, c))))
        aspect = coord["box_aspect"]
        self.aspect = [n / max(aspect) for n in aspect]
        xs, ys = zip(*(self.project(p) for p in CORNERS), strict=True)
        self.center = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
        self.extent = (max(xs) - min(xs), max(ys) - min(ys))

    def project(self, p):
        xyz = [(p[i] - 0.5) * a for i, a in enumerate(self.aspect)]
        x, y, z = (sum(a * b for a, b in zip(r, xyz, strict=True)) for r in self.matrix)
        return x / (self.distance + z), y / (self.distance + z)

    def screen(self, p, box):
        x, y = self.project(p)
        left, t, w, h = box
        k = min(w / self.extent[0], h / self.extent[1])
        return left + w / 2 + (x - self.center[0]) * k, t + h / 2 - (y - self.center[1]) * k

    def edge(self, index, box):
        # Choose a silhouette edge with bottom-facing normal (left for Z).
        options = []
        for p in CORNERS:
            if p[index]:
                continue
            end = list(p)
            end[index] = 1
            x, y = self.screen(p, box)
            x1, y1 = self.screen(end, box)
            length = hypot(x1 - x, y1 - y)
            if length < 1:
                continue
            nx, ny = (y1 - y) / length, (x - x1) / length
            for sign in (1, -1):
                a, b = sign * nx, sign * ny
                if all(
                    (px - x) * a + (py - y) * b < 1e-7
                    for px, py in (self.screen(c, box) for c in CORNERS)
                ):
                    options.append((-a if index == 2 else b, p, a, b))
        if not options:
            raise ValueError("Camera hides an axis. Use a less foreshortened view.")
        return max(options)[1:]


def projection(view, data):
    coord = view["coordinate"]
    cam = Camera(coord)
    limits = domains(coord, [data[layer["dataset_id"]] for layer in view["layers"]])
    for layer in view["layers"]:
        cols = data[layer["dataset_id"]]["columns"]
        points = zip(*(cols[d]["values"] for d in "xyz"), strict=True)
        yield (
            layer,
            [
                cam.screen(
                    [
                        fraction(coord["axes"][d], limits[d], v)
                        for d, v in zip("xyz", p, strict=True)
                    ],
                    [-1, -1, 2, 2],
                )
                for p in points
            ],
        )
