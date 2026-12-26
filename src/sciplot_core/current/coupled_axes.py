"""Physical coordinates derived from one measured x scale, with no data binding."""

from dataclasses import dataclass
import math

DUAL_Y = "Use two stacked views sharing the x axis (stack.share='x') instead of dual y-axes."
TRANSFORMS = (
    "arrhenius_celsius",
    "arrhenius_kelvin",
    "scattering_d_spacing",
    "photon_energy_ev",
    "wavenumber_wavelength_um",
    "affine",
)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


@dataclass(frozen=True)
class Conversion:
    factor: float
    offset: float
    reciprocal: bool
    title: str

    def forward(self, x):
        if self.reciprocal and x <= 0:
            raise ValueError("coupled_x requires a strictly positive primary domain.")
        return (self.factor / x if self.reciprocal else self.factor * x) + self.offset

    def inverse(self, u):
        delta = u - self.offset
        if self.reciprocal and delta <= 0:
            raise ValueError("coupled_x tick is outside the physical domain.")
        return self.factor / delta if self.reciprocal else delta / self.factor


def conversion(scale, config):
    if not isinstance(config, dict) or config.get("transform") not in TRANSFORMS:
        raise ValueError(f"Specify a coupled_x transform from {TRANSFORMS}.")
    kind = config["transform"]
    affine = kind == "affine"
    if config.keys() - (
        {"transform", "ticks", "label"} | ({"scale", "offset"} if affine else set())
    ):
        raise ValueError("Unsupported coupled_x option.")
    q, unit = scale["quantity"], scale["unit"]
    if scale["dimension"] != "x" or q == "category" or "quantity_members" in scale:
        raise ValueError("coupled_x requires one continuous physical x axis.")
    label = config.get("label")
    if ("label" in config or affine) and (not isinstance(label, str) or not label.strip()):
        raise ValueError("Supply an explicit coupled_x label.")
    if affine:
        a, b = config.get("scale"), config.get("offset")
        if not finite(a) or not a or not finite(b):
            raise ValueError("coupled_x needs finite scale != 0 and finite offset.")
        return Conversion(a, b, False, label)
    if kind.startswith("arrhenius_"):
        valid = q in {"1000/t", "1/t"} and unit in {"K⁻¹", "K^-1", "1/K"}
        factor = 1000 if q == "1000/t" else 1
        target = "°C" if kind == "arrhenius_celsius" else "K"
        name = "Temperature"
    elif kind == "scattering_d_spacing":
        units = {"Å⁻¹": "Å", "nm⁻¹": "nm", "Å^-1": "Å", "1/Å": "Å"}
        valid = q == "q" and unit in units
        factor, name, target = 2 * math.pi, "d", units.get(unit)
    elif kind == "photon_energy_ev":
        valid = q == "wavelength" and unit == "nm"
        factor, name, target = 1239.84193, "Photon energy", "eV"
    else:
        valid = q == "wavenumber" and unit == "cm⁻¹"
        factor, name, target = 10000, "Wavelength", "µm"
    if not valid:
        raise ValueError(f"coupled_x {kind} is incompatible with {q} ({unit}).")
    if label and "(" in label and not label.replace("μ", "µ").endswith(f"({target})"):
        raise ValueError(f"coupled_x {kind} requires {target}.")
    return Conversion(factor, -273.15 if target == "°C" else 0, True, label or f"{name} ({target})")


def add_axis(view, scales, config):
    if "coordinate" in view or "media" in view:
        raise ValueError("coupled_x requires Cartesian coordinates.")
    bottom = next(a for a in view["axes"] if a["side"] == "bottom")
    scale = next(s for s in scales if s["id"] == bottom["scale_id"])
    model = conversion(scale, config)
    view["axes"].append(
        dict(
            id=view["id"].replace("view:", "axis:") + ":top",
            side="top",
            scale_id=scale["id"],
            label=model.title,
            visible=True,
            label_visible=True,
            coupled_x=config,
            ticks=[],
            ticks_mode="fixed",
            style={},
        )
    )


def automatic(scale, model, width):
    """Search clean, equally spaced physical ticks subject to actual screen separation."""
    from sciplot_core.plot_grammar.mark_geometry import fraction

    lo, hi = sorted(model.forward(x) for x in scale["domain"])
    span = hi - lo
    if not math.isfinite(span) or span <= 0:
        raise ValueError("Invalid coupled_x range.")
    best = None
    for exponent in range(-1, 12):
        power = 10.0 ** (math.floor(math.log10(span)) - exponent)
        if power == 0 or not math.isfinite(power):
            continue
        for factor in (1, 2, 2.5, 5):
            step = factor * power
            start = math.ceil(lo / step - 1e-10)
            for shift in (0, 1):
                values = []
                positions = []
                for i in range(6):
                    u = float(format((start + shift + i) * step, ".12g"))
                    if u > hi + span * 1e-10 or u < lo - span * 1e-10:
                        break
                    x = model.inverse(u)
                    pos = width * fraction(x, scale)
                    if positions and abs(pos - positions[-1]) < 8 - 1e-8:
                        break
                    values.append(u)
                    positions.append(pos)
                    if len(values) >= 3:
                        score = abs(positions[-1] - positions[0]) / width + 0.1 * len(values)
                        if best is None or score > best[0]:
                            best = score, values.copy()
        if best and exponent >= 2:
            break
    if best is None:
        raise ValueError(
            "Widen the panel or set coupled_x.ticks. Automatic ticks need 8 mm separation."
        )
    return best[1]


def project(axis, scale, width):
    config = axis["coupled_x"]
    model = conversion(scale, config)
    lo, hi = scale["domain"]
    bounds = [model.forward(lo), model.forward(hi)]
    if not all(map(finite, bounds)) or bounds[0] == bounds[1]:
        raise ValueError("Non-invertible coupled_x domain.")
    ticks = config["ticks"] if "ticks" in config else automatic(scale, model, width)
    if (
        not isinstance(ticks, list)
        or not ticks
        or not all(map(finite, ticks))
        or len(set(ticks)) != len(ticks)
    ):
        raise ValueError("Use distinct finite coupled_x ticks.")
    pairs = []
    for u in ticks:
        x = model.inverse(u)
        if not finite(x) or not lo - (hi - lo) * 1e-10 <= x <= hi + (hi - lo) * 1e-10:
            raise ValueError(f"coupled_x tick {u} falls outside the primary domain.")
        pairs.append((min(hi, max(lo, x)), format(u, ".12g")))
    pairs.sort()
    axis.update(ticks=[p[0] for p in pairs], tick_labels=[p[1] for p in pairs])
    if model.reciprocal:
        axis["style"]["minor_ticks_visible"] = False
