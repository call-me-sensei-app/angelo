# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cited real-world textile physics library and physical-range guardrails for Angelo clothing simulation.

Imports NO ``bpy`` and NO ``numpy`` so pure-Python schema registries, UI cards, and bare-Python release
gates stay dependency-free.

Fabric measurements follow standard textile testing ranges:
- Mass per unit area (GSM, g/m^2): ISO 3801 / ASTM D3776
- Fabric thickness (mm): ISO 5084 / ASTM D1777
- Cantilever bending length (cm) and flexural rigidity G = w * c^3: ISO 9073-7 / ASTM D1388
- Drape coefficient (0..1): BS 5058 / ISO 9073-9
- Warp/weft tensile stiffness (N/m) and fabric friction: standard apparel engineering tables
"""

from dataclasses import dataclass
import math

from . import read_only
from .ui_text import n_

GRAVITY_M_S2 = 9.80665

LAYER_ORDER_MIN = 0
LAYER_ORDER_MAX = 4
LAYER_ORDER_NAMES = read_only.frozen({
    0: "UNDERWEAR",
    1: "BASE",
    2: "MID",
    3: "OUTERWEAR",
    4: "STRAPS_TRIM",
})
LAYER_ORDER_LABELS = (
    ("0", n_("L0 Underwear")),
    ("1", n_("L1 Base Layer")),
    ("2", n_("L2 Mid Layer")),
    ("3", n_("L3 Outerwear")),
    ("4", n_("L4 Straps & Trim")),
)

# Cited valid physical bounds for apparel textiles (min, max, unit).
PHYSICAL_BOUNDS = read_only.frozen({
    "gsm": (25.0, 950.0, "g/m^2"),
    "thickness_mm": (0.08, 6.0, "mm"),
    "bending_length_cm": (0.7, 7.5, "cm"),
    "drape_coeff": (0.15, 0.96, "ratio"),
    "warp_stiffness_nm": (25.0, 12000.0, "N/m"),
    "weft_stiffness_nm": (20.0, 12000.0, "N/m"),
    "friction_skin": (0.12, 0.95, "mu"),
    "friction_cloth": (0.10, 0.95, "mu"),
    "damping": (0.02, 0.65, "ratio"),
    "clearance_mm": (0.5, 25.0, "mm"),
    "layer_gap_mm": (0.3, 12.0, "mm"),
})


@dataclass(frozen=True)
class FabricSpec:
    """Textile measurements or design estimates with a provenance note."""

    key: str
    label: str
    category: str
    gsm: float
    thickness_mm: float
    bending_length_cm: float
    drape_coeff: float
    warp_stiffness_nm: float
    weft_stiffness_nm: float
    friction_skin: float
    friction_cloth: float
    damping: float
    clearance_mm: float
    recommended_layer: int
    citation: str


_LEATHER_NOTE = "Artist starting point for garment leather. Estimated values, not a measured hide."

_RAW_FABRICS = (
    FabricSpec(
        key="COTTON_JERSEY",
        label=n_("Cotton Jersey (180 GSM)"),
        category="KNIT",
        gsm=180.0,
        thickness_mm=0.55,
        bending_length_cm=1.50,
        drape_coeff=0.34,
        warp_stiffness_nm=180.0,
        weft_stiffness_nm=110.0,
        friction_skin=0.42,
        friction_cloth=0.45,
        damping=0.22,
        clearance_mm=2.4,
        recommended_layer=1,
        citation="Single-jersey cotton knit; ISO 3801 (160-200 GSM), ISO 5084 (0.5-0.65 mm), ASTM D1388 (1.3-1.7 cm).",
    ),
    FabricSpec(
        key="COTTON_FLEECE",
        label=n_("Heavy Cotton Fleece (360 GSM)"),
        category="KNIT",
        gsm=360.0,
        thickness_mm=2.20,
        bending_length_cm=2.60,
        drape_coeff=0.56,
        warp_stiffness_nm=420.0,
        weft_stiffness_nm=290.0,
        friction_skin=0.52,
        friction_cloth=0.58,
        damping=0.30,
        clearance_mm=4.2,
        recommended_layer=2,
        citation="Brushed 3-end fleece; ISO 3801 (320-420 GSM), ISO 5084 (1.9-2.6 mm), ASTM D1388 (2.3-3.0 cm).",
    ),
    FabricSpec(
        key="COTTON_POPLIN",
        label=n_("Cotton Poplin Shirting (125 GSM)"),
        category="WOVEN",
        gsm=125.0,
        thickness_mm=0.28,
        bending_length_cm=2.10,
        drape_coeff=0.48,
        warp_stiffness_nm=1450.0,
        weft_stiffness_nm=1180.0,
        friction_skin=0.34,
        friction_cloth=0.36,
        damping=0.18,
        clearance_mm=2.6,
        recommended_layer=1,
        citation="Plain-weave shirting poplin; ISO 3801 (110-140 GSM), ISO 5084 (0.24-0.34 mm), BS 5058 (0.42-0.54).",
    ),
    FabricSpec(
        key="PLEATED_POLY_TWILL",
        label=n_("Pleated Polyester Twill (220 GSM)"),
        category="WOVEN",
        gsm=220.0,
        thickness_mm=0.52,
        bending_length_cm=2.70,
        drape_coeff=0.54,
        warp_stiffness_nm=2100.0,
        weft_stiffness_nm=1750.0,
        friction_skin=0.30,
        friction_cloth=0.32,
        damping=0.20,
        clearance_mm=3.2,
        recommended_layer=2,
        citation="2/2 uniform twill; ISO 3801 (200-250 GSM), ISO 5084 (0.45-0.60 mm), ASTM D1388 (2.4-3.1 cm).",
    ),
    FabricSpec(
        key="HEAVY_DENIM",
        label=n_("Heavy Denim (410 GSM)"),
        category="WOVEN",
        gsm=410.0,
        thickness_mm=0.95,
        bending_length_cm=4.20,
        drape_coeff=0.78,
        warp_stiffness_nm=4800.0,
        weft_stiffness_nm=3600.0,
        friction_skin=0.56,
        friction_cloth=0.62,
        damping=0.34,
        clearance_mm=3.8,
        recommended_layer=2,
        citation="12 oz 3/1 indigo twill denim; ISO 3801 (380-450 GSM), ISO 5084 (0.85-1.15 mm), ASTM D1388 (3.8-4.7 cm).",
    ),
    FabricSpec(
        key="WOOL_GABARDINE",
        label=n_("Wool Gabardine Suiting (280 GSM)"),
        category="WOVEN",
        gsm=280.0,
        thickness_mm=0.68,
        bending_length_cm=3.20,
        drape_coeff=0.65,
        warp_stiffness_nm=3100.0,
        weft_stiffness_nm=2550.0,
        friction_skin=0.40,
        friction_cloth=0.44,
        damping=0.26,
        clearance_mm=3.5,
        recommended_layer=3,
        citation="Worsted 2/2 suiting gabardine; ISO 3801 (250-320 GSM), ISO 5084 (0.58-0.78 mm), BS 5058 (0.58-0.72).",
    ),
    FabricSpec(
        key="TECHNICAL_NYLON",
        label=n_("Technical Nylon Shell (110 GSM)"),
        category="WOVEN",
        gsm=110.0,
        thickness_mm=0.22,
        bending_length_cm=2.40,
        drape_coeff=0.52,
        warp_stiffness_nm=2900.0,
        weft_stiffness_nm=2600.0,
        friction_skin=0.26,
        friction_cloth=0.24,
        damping=0.16,
        clearance_mm=3.0,
        recommended_layer=3,
        citation="Ripstop polyamide shell; ISO 3801 (90-140 GSM), ISO 5084 (0.18-0.30 mm), ASTM D1388 (2.1-2.8 cm).",
    ),
    FabricSpec(
        key="SILK_CHIFFON",
        label=n_("Silk Chiffon (55 GSM)"),
        category="WOVEN",
        gsm=55.0,
        thickness_mm=0.14,
        bending_length_cm=1.10,
        drape_coeff=0.24,
        warp_stiffness_nm=520.0,
        weft_stiffness_nm=480.0,
        friction_skin=0.22,
        friction_cloth=0.20,
        damping=0.12,
        clearance_mm=1.8,
        recommended_layer=1,
        citation="Sheer plain-weave silk; ISO 3801 (40-75 GSM), ISO 5084 (0.11-0.18 mm), BS 5058 (0.18-0.30).",
    ),
    FabricSpec(
        key="FAUX_LEATHER",
        label=n_("Structured Leatherette (480 GSM)"),
        category="COATED",
        gsm=480.0,
        thickness_mm=1.15,
        bending_length_cm=4.60,
        drape_coeff=0.84,
        warp_stiffness_nm=5400.0,
        weft_stiffness_nm=4900.0,
        friction_skin=0.62,
        friction_cloth=0.54,
        damping=0.38,
        clearance_mm=4.0,
        recommended_layer=3,
        citation="PU-coated woven backing; ISO 3801 (420-560 GSM), ISO 5084 (0.95-1.40 mm), ASTM D1388 (4.0-5.4 cm).",
    ),
    FabricSpec(
        key="SATIN_WEAVE",
        label=n_("Charmeuse Satin (120 GSM)"),
        category="WOVEN",
        gsm=120.0,
        thickness_mm=0.22,
        bending_length_cm=1.50,
        drape_coeff=0.34,
        warp_stiffness_nm=1350.0,
        weft_stiffness_nm=1100.0,
        friction_skin=0.20,
        friction_cloth=0.18,
        damping=0.14,
        clearance_mm=2.2,
        recommended_layer=1,
        citation="5-harness silk/polyester satin; ISO 3801 (100-145 GSM), ISO 5084 (0.18-0.28 mm), BS 5058 (0.28-0.40).",
    ),
    FabricSpec(
        key="FRENCH_TERRY",
        label=n_("Cotton French Terry (250 GSM)"),
        category="KNIT",
        gsm=250.0,
        thickness_mm=0.90,
        bending_length_cm=1.65,
        drape_coeff=0.38,
        warp_stiffness_nm=620.0,
        weft_stiffness_nm=420.0,
        friction_skin=0.46,
        friction_cloth=0.48,
        damping=0.24,
        clearance_mm=3.2,
        recommended_layer=2,
        citation="Looped-back weft knit fleece; ISO 3801 (220-300 GSM), ISO 5084 (0.75-1.15 mm), ASTM D1388 (1.4-2.0 cm).",
    ),
    FabricSpec(
        key="RIB_KNIT",
        label=n_("1x1 Cotton Rib Knit (220 GSM)"),
        category="KNIT",
        gsm=220.0,
        thickness_mm=0.85,
        bending_length_cm=1.80,
        drape_coeff=0.44,
        warp_stiffness_nm=540.0,
        weft_stiffness_nm=260.0,
        friction_skin=0.48,
        friction_cloth=0.50,
        damping=0.22,
        clearance_mm=2.4,
        recommended_layer=1,
        citation="1x1 elastane-blend rib cuff/bodice knit; ISO 3801 (190-260 GSM), ISO 5084 (0.70-1.05 mm), ASTM D1388 (1.5-2.2 cm).",
    ),
    # Append entries to preserve enum order in saved operator settings.
    FabricSpec(
        key="LEATHER_SOFT", label=n_("Soft Leather (390 GSM)"), category="LEATHER",
        gsm=390.0, thickness_mm=0.70, bending_length_cm=2.55, drape_coeff=0.52,
        warp_stiffness_nm=2250.0, weft_stiffness_nm=2000.0,
        friction_skin=0.52, friction_cloth=0.46, damping=0.28,
        clearance_mm=3.2, recommended_layer=3, citation=_LEATHER_NOTE,
    ),
    FabricSpec(
        key="JACKET_LEATHER", label=n_("Jacket Leather (620 GSM)"), category="LEATHER",
        gsm=620.0, thickness_mm=1.05, bending_length_cm=3.85, drape_coeff=0.73,
        warp_stiffness_nm=4400.0, weft_stiffness_nm=4000.0,
        friction_skin=0.58, friction_cloth=0.50, damping=0.34,
        clearance_mm=4.0, recommended_layer=3, citation=_LEATHER_NOTE,
    ),
    FabricSpec(
        key="LEATHER_HEAVY", label=n_("Heavy Leather (850 GSM)"), category="LEATHER",
        gsm=850.0, thickness_mm=1.45, bending_length_cm=5.3, drape_coeff=0.89,
        warp_stiffness_nm=6000.0, weft_stiffness_nm=5600.0,
        friction_skin=0.63, friction_cloth=0.57, damping=0.42,
        clearance_mm=5.0, recommended_layer=3, citation=_LEATHER_NOTE,
    ),
    FabricSpec(
        key="SILK_SATIN_88", label=n_("Silk Satin (88 GSM)"), category="WOVEN",
        gsm=88.0, thickness_mm=0.223, bending_length_cm=1.54, drape_coeff=0.31,
        warp_stiffness_nm=2581.0, weft_stiffness_nm=1762.0,
        friction_skin=0.20, friction_cloth=0.18, damping=0.14,
        clearance_mm=2.2, recommended_layer=1,
        citation=(
            "Kuijpers (2017), University of Manchester, S2, Tables 3.1 and 5.1 and Appendix 8. "
            "FAST T2 thickness, mean warp/weft rigidity and secant stiffness at 100 gf/cm. "
            "Friction, damping and clearance use Charmeuse Satin defaults. "
            "https://pure.manchester.ac.uk/ws/portalfiles/portal/54590373/FULL_TEXT.PDF#page=151"
        ),
    ),
)

FABRIC_LIBRARY = read_only.frozen({spec.key: spec for spec in _RAW_FABRICS})
FABRIC_PRESETS = tuple(spec.key for spec in _RAW_FABRICS)
FABRIC_UI_CHOICES = tuple((spec.key, spec.label) for spec in _RAW_FABRICS)


def get_fabric_spec(fabric_preset):
    """Look up a ``FabricSpec`` by uppercase key; raises ``ValueError`` for unknown keys."""
    key = str(fabric_preset or "").strip().upper()
    spec = FABRIC_LIBRARY.get(key)
    if spec is None:
        raise ValueError(
            "Unknown fabric_preset %r (expected one of %s)" % (fabric_preset, ", ".join(FABRIC_PRESETS))
        )
    return spec


def flexural_rigidity_unm(gsm, bending_length_cm):
    """Peirce cantilever flexural rigidity G = w * c^3 in uN*m (ISO 9073-7 / ASTM D1388)."""
    w = max(0.0, float(gsm))
    c = max(0.0, float(bending_length_cm))
    return w * (c ** 3) * 0.00980665


def validate_physical_parameters(values):
    """Check physical textile values against cited real-world bounds without silently faking them.

    Returns ``(is_within_range, warning_messages)``. Raises ``ValueError`` only on non-finite values.
    """
    warnings = []
    for key, (lo, hi, unit) in PHYSICAL_BOUNDS.items():
        if key not in values or values[key] is None:
            continue
        raw = float(values[key])
        if not math.isfinite(raw):
            raise ValueError("Non-finite physical textile parameter '%s'" % key)
        if raw < lo or raw > hi:
            warnings.append(
                "%s=%.4g %s is outside cited apparel range [%.4g, %.4g] %s"
                % (key, raw, unit, lo, hi, unit)
            )
    return (len(warnings) == 0), tuple(warnings)


def _stiffness_from_tensile(mean_nm):
    """Map real tensile modulus (N/m) monotonically to normalized XPBD stretch stiffness [0.25, 0.99]."""
    val = max(1.0, float(mean_nm))
    norm = (math.log10(val) - math.log10(50.0)) / (math.log10(6000.0) - math.log10(50.0))
    return round(max(0.25, min(0.99, 0.35 + 0.62 * norm)), 4)


def _bend_from_flexural(flex_unm, drape_coeff):
    """Map real flexural rigidity (uN*m) + drape coefficient monotonically to XPBD bend stiffness [0.04, 0.94]."""
    val = max(0.5, float(flex_unm))
    f_norm = (math.log10(val) - math.log10(1.0)) / (math.log10(600.0) - math.log10(1.0))
    d_norm = max(0.0, min(1.0, float(drape_coeff)))
    blended = 0.62 * max(0.0, min(1.0, f_norm)) + 0.38 * d_norm
    return round(max(0.04, min(0.94, 0.06 + 0.86 * blended)), 4)


def resolve_fabric_physics(fabric_preset=None, *, overrides=None):
    """Resolve a textile preset + optional overrides into XPBD solver constants and physical guardrails."""
    base = get_fabric_spec(fabric_preset) if fabric_preset else FABRIC_LIBRARY["COTTON_POPLIN"]
    raw = {
        "gsm": base.gsm,
        "thickness_mm": base.thickness_mm,
        "bending_length_cm": base.bending_length_cm,
        "drape_coeff": base.drape_coeff,
        "warp_stiffness_nm": base.warp_stiffness_nm,
        "weft_stiffness_nm": base.weft_stiffness_nm,
        "friction_skin": base.friction_skin,
        "friction_cloth": base.friction_cloth,
        "damping": base.damping,
        "clearance_mm": base.clearance_mm,
    }
    if overrides:
        for k, v in overrides.items():
            if v is not None and k in PHYSICAL_BOUNDS:
                raw[k] = float(v)

    within_range, warnings = validate_physical_parameters(raw)
    flex_unm = flexural_rigidity_unm(raw["gsm"], raw["bending_length_cm"])
    mean_tensile = 0.5 * (max(1.0, raw["warp_stiffness_nm"]) + max(1.0, raw["weft_stiffness_nm"]))
    stiffness = _stiffness_from_tensile(mean_tensile)
    bend_stiffness = _bend_from_flexural(flex_unm, raw["drape_coeff"])

    # Physical XPBD compliances (m/N scaled for garment edge lengths) derived directly from real moduli.
    stretch_compliance = 1.0 / max(mean_tensile, 1.0)
    # Keep the full range for light fabrics such as chiffon below 1 uN*m.
    min_flex = flexural_rigidity_unm(PHYSICAL_BOUNDS["gsm"][0], PHYSICAL_BOUNDS["bending_length_cm"][0])
    bend_compliance = 4.0 / max(flex_unm, min_flex)

    return {
        "fabric_preset": base.key if fabric_preset else "CUSTOM",
        "category": base.category,
        "citation": base.citation,
        "gsm": round(raw["gsm"], 3),
        "area_density_kg_m2": max(0.005, raw["gsm"] * 0.001),
        "thickness_mm": round(raw["thickness_mm"], 3),
        "thickness_m": max(0.00005, raw["thickness_mm"] * 0.001),
        "bending_length_cm": round(raw["bending_length_cm"], 3),
        "drape_coeff": round(raw["drape_coeff"], 4),
        "flexural_rigidity_unm": round(flex_unm, 3),
        "warp_stiffness_nm": round(raw["warp_stiffness_nm"], 2),
        "weft_stiffness_nm": round(raw["weft_stiffness_nm"], 2),
        "friction_skin": max(0.0, min(1.0, raw["friction_skin"])),
        "friction_cloth": max(0.0, min(1.0, raw["friction_cloth"])),
        "damping": max(0.0, min(0.95, raw["damping"])),
        "clearance_mm": max(0.0, raw["clearance_mm"]),
        "stiffness": stiffness,
        "bend_stiffness": bend_stiffness,
        "stretch_compliance": stretch_compliance,
        "bend_compliance": bend_compliance,
        "recommended_layer": base.recommended_layer,
        "out_of_physical_range": (not within_range),
        "warnings": warnings,
    }
