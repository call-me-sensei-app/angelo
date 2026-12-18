# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Labels, choices, slider bounds & pure spec helpers for Jewelry Studio corner card (NO_NUMPY_OK)."""

from . import jewelry_math as jmath
from .ui_text import iface_, n_

KIND = "jewelry_studio"
WIDTH = 458

TITLE = n_("Jewelry Studio")
SUBTITLE = n_("Calibrated rings, gems, prongs/bezels/pave, engraving, casting preflight & BOM.")
CHIP_NONE = n_("No Selection")
CHIP_ACTIVE = n_("Active: {name}")
CHIP_RING = n_("Ring: {name}")
CHIP_GEM = n_("Gem: {name}")
CHIP_MM = n_("mm Scale")
CHIP_M = n_("m Scale")

TABS = (
    ("RING", n_("Ring")),
    ("GEM_SET", n_("Gem & Set")),
    ("CAST_SPEC", n_("Cast & Spec")),
)

SIZE_SYSTEMS = (
    ("US", n_("US")),
    ("EU", n_("EU")),
    ("UK", n_("UK")),
    ("JP", n_("JP")),
    ("DIAMETER_MM", n_("mm")),
)
GEM_UNITS = (("MM", n_("Millimeters (mm)")), ("CT", n_("Carats (ct)")))
PRONG_COUNTS = ((4, n_("4 Prongs")), (6, n_("6 Prongs")), (8, n_("8 Prongs")))
EXPORT_FORMATS = (("STL", n_("Casting STL")), ("3MF", n_("3MF Package")))

PROFILE_CHOICES = (
    ("COMFORT_FIT", n_("Comfort Fit (Court)")),
    ("D_SHAPE", n_("D-Shape")),
    ("FLAT", n_("Flat Band")),
    ("KNIFE_EDGE", n_("Knife-Edge")),
    ("EURO_SHANK", n_("Euro-Shank")),
    ("CATHEDRAL", n_("Cathedral")),
)

ALLOY_CHOICES = (
    ("GOLD_24K", n_("24K Yellow Gold (999)")),
    ("GOLD_22K", n_("22K Yellow Gold (916)")),
    ("GOLD_18K_YELLOW", n_("18K Yellow Gold (750)")),
    ("GOLD_18K_ROSE", n_("18K Rose Gold (750)")),
    ("GOLD_18K_WHITE", n_("18K White Gold (750)")),
    ("GOLD_14K_YELLOW", n_("14K Yellow Gold (585)")),
    ("GOLD_14K_ROSE", n_("14K Rose Gold (585)")),
    ("GOLD_14K_WHITE", n_("14K White Gold (585)")),
    ("GOLD_10K_YELLOW", n_("10K Yellow Gold (417)")),
    ("PLATINUM_950", n_("Platinum 950/Co (Pt950)")),
    ("PLATINUM_950_RU", n_("Platinum 950/Ru (Pt950)")),
    ("PALLADIUM_950", n_("Palladium 950 (Pd950)")),
    ("SILVER_925", n_("Sterling Silver (925)")),
    ("SILVER_999", n_("Fine Silver (999)")),
    ("BRASS", n_("Jeweler Brass")),
    ("CASTABLE_WAX", n_("Castable Wax")),
    ("CASTABLE_RESIN", n_("Castable Photopolymer Resin")),
)

CUT_CHOICES = (
    ("ROUND_BRILLIANT", n_("Round Brilliant (57)")),
    ("PRINCESS", n_("Princess")),
    ("OVAL", n_("Oval")),
    ("EMERALD", n_("Emerald Step")),
    ("CUSHION", n_("Cushion")),
    ("PEAR", n_("Pear")),
    ("MARQUISE", n_("Marquise")),
    ("ASSCHER", n_("Asscher")),
    ("BAGUETTE", n_("Baguette")),
    ("CABOCHON", n_("Cabochon")),
)

SPECIES_CHOICES = (
    ("DIAMOND", n_("Diamond")),
    ("MOISSANITE", n_("Moissanite")),
    ("RUBY", n_("Ruby")),
    ("SAPPHIRE", n_("Sapphire")),
    ("EMERALD", n_("Emerald")),
    ("AMETHYST", n_("Amethyst")),
    ("AQUAMARINE", n_("Aquamarine")),
    ("TOPAZ", n_("Topaz")),
    ("GARNET", n_("Garnet")),
    ("PEARL", n_("Pearl")),
)

PAVE_MODE_CHOICES = (
    ("AUTO", n_("Auto (Curve / Halo / Band)")),
    ("HALO_AROUND_GEM", n_("Halo Around Gem")),
    ("RING_SHOULDERS", n_("Ring Shoulders")),
    ("ETERNITY_BAND", n_("Full Eternity Band")),
    ("CURVE", n_("Active Curve Path")),
)

SIZE_SYS_LABEL = n_("Ring Size Standard")
SIZE_LABEL = n_("Ring Size (e.g. 7, 6.25, 54.5, N 1/2, 14)")
SIZE_PH = "7"  # i18n: numeric example ring size
PROFILE_LABEL = n_("Shank Profile")
ALLOY_LABEL = n_("Precious Metal / Wax Alloy")
SHANK_DISC = n_("Shank Dimensions (mm)")
GEM_CUT_LABEL = n_("Gemstone Cut")
GEM_SPECIES_LABEL = n_("Gemstone Species")
GEM_MM_LABEL = n_("Gem Width (mm)")
GEM_CT_LABEL = n_("Gem Weight (ct)")
GEM_PH = "6.5"  # i18n: numeric example millimeter width
PRONG_LABEL = n_("Prong Head Count")
SET_DISC = n_("Setting & Pave Options")
PAVE_MODE_LABEL = n_("Pave Placement Mode")
ENGRAVE_LABEL = n_("Hallmark / Engraving Text")
ENGRAVE_PH = n_("18K ANGELO")
ENGRAVE_IN_TOGGLE = n_("Engrave Inside Shank")
ENGRAVE_BOOL_TOGGLE = n_("Cut Boolean Into Ring")
OUT_LABEL = n_("Output Folder (Spec Sheet & Casting Export)")
OUT_PH = n_("Project Exports/Jewelry folder")
FMT_LABEL = n_("Casting Export Format")
UNION_TOGGLE = n_("Boolean Union Metal Parts On Export")

RING_SPEC_FMT = n_("US {us} · EU {eu} · UK {uk} · JP {jp} · {d} mm ID")
RING_SPEC_ERR = n_("Enter a valid size for the selected standard.")
GEM_SPEC_FMT = n_("{w} x {l} x {d} mm ≈ {ct} ct")
GEM_SPEC_ERR = n_("Enter a positive millimeter or carat size.")

SMALLER_BTN = n_("Size Down")
LARGER_BTN = n_("Size Up")
RING_BTN = n_("Build Ring")
RESIZE_BTN = n_("Resize Ring")
MM_BTN = n_("mm Scene")
STUDIO_BTN = n_("Macro Studio")
GEM_BTN = n_("Add Gem + Cutter")
SEAT_BTN = n_("Cut Seat")
PRONG_BTN = n_("Prong Head")
BEZEL_BTN = n_("Bezel")
PAVE_BTN = n_("Pave Row")
ENGRAVE_BTN = n_("Engrave")
PREFLIGHT_BTN = n_("Run Preflight")
HEATMAP_ON_BTN = n_("Show Heatmap")
HEATMAP_OFF_BTN = n_("Hide Heatmap")
THICKEN_BTN = n_("Thicken Walls")
SPEC_BTN = n_("Spec Sheet")
EXPORT_BTN = n_("Export Casting")
DONE = n_("Done")

SLIDER_SPECS = {
    "width_top_mm": ("width_top_mm", 1.2, 12.0, 0.2),
    "width_bottom_mm": ("width_bottom_mm", 1.0, 10.0, 0.2),
    "thickness_top_mm": ("thickness_top_mm", 1.0, 6.0, 0.1),
    "thickness_bottom_mm": ("thickness_bottom_mm", 0.8, 5.0, 0.1),
    "cathedral_rise_mm": ("cathedral_rise_mm", 0.0, 8.0, 0.2),
    "gem_mm": ("gem_mm", 1.0, 15.0, 0.1),
    "gem_ct": ("gem_ct", 0.05, 8.0, 0.05),
    "prong_dia_mm": ("prong_dia_mm", 0.60, 2.50, 0.05),
    "bezel_wall_mm": ("bezel_wall_mm", 0.50, 2.50, 0.05),
    "pave_stone_mm": ("pave_stone_mm", 0.80, 3.50, 0.10),
    "pave_gap_mm": ("pave_gap_mm", 0.10, 0.60, 0.05),
    "min_wall_mm": ("min_wall_mm", 0.40, 1.50, 0.05),
    "shrinkage_pct": ("shrinkage_pct", 0.0, 5.0, 0.25),
}

CHIP_DONE, CHIP_WARN, ERROR_KIND = "done", "needs_you", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def fmt_num(val, places=2):
    txt = f"{float(val):.{places}f}"
    return txt.rstrip("0").rstrip(".") if "." in txt else txt


def ring_spec_line(size_system, size_text):
    try:
        d = jmath.ring_inner_diameter_mm(size_system, size_text)
        eq = jmath.ring_size_equivalents(d)
        return True, iface_(RING_SPEC_FMT, us=fmt_num(eq["US"]), eu=fmt_num(eq["EU"], 1),
                            uk=eq["UK"], jp=fmt_num(eq["JP"], 1), d=f"{eq['diameter_mm']:.2f}")
    except ValueError:
        return False, iface_(RING_SPEC_ERR)


def gem_spec_line(cut, species, gem_unit, size_text):
    try:
        val = float(str(size_text).strip())
        if val <= 0.0:
            raise ValueError("non-positive")
        info = (jmath.gem_dimensions_and_carat(cut, species, carat=val)
                if gem_unit == "CT"
                else jmath.gem_dimensions_and_carat(cut, species, size_mm=val))
        return True, iface_(GEM_SPEC_FMT, w=f"{info['width_mm']:.2f}", l=f"{info['length_mm']:.2f}",
                            d=f"{info['depth_mm']:.2f}", ct=f"{info['carat']:.2f}")
    except (ValueError, KeyError):
        return False, iface_(GEM_SPEC_ERR)


def convert_ring_size_text(old_sys, old_text, new_sys):
    try:
        d = jmath.ring_inner_diameter_mm(old_sys, old_text)
    except ValueError:
        d = 17.32
    eq = jmath.ring_size_equivalents(d)
    if new_sys == "DIAMETER_MM":
        return f"{d:.2f}"
    if new_sys == "UK":
        return eq["UK"]
    return fmt_num(eq[new_sys], 2 if new_sys == "US" else 1)


def step_ring_size_text(size_system, size_text, direction):
    try:
        d = jmath.ring_inner_diameter_mm(size_system, size_text)
    except ValueError:
        d = 17.32
    eq = jmath.ring_size_equivalents(d)
    if size_system == "UK":
        sizes = jmath._UK_ALL_SIZES
        idx = min(range(len(sizes)), key=lambda i: abs(sizes[i][1] - d))
        return sizes[max(0, min(len(sizes) - 1, idx + direction))][0]
    if size_system == "US":
        return fmt_num(max(1.0, min(16.0, eq["US"] + 0.25 * direction)), 2)
    if size_system == "EU":
        return fmt_num(max(38.0, min(78.0, eq["EU"] + 0.5 * direction)), 1)
    if size_system == "JP":
        return fmt_num(max(1.0, min(35.0, eq["JP"] + 0.5 * direction)), 1)
    return f"{max(10.0, min(30.0, d + 0.2 * direction)):.2f}"


def convert_gem_unit(cut, species, old_unit, size_text, fallback_mm, fallback_ct, new_unit):
    try:
        val = max(0.01, float(str(size_text).strip()))
    except ValueError:
        val = fallback_mm if old_unit == "MM" else fallback_ct
    info = (jmath.gem_dimensions_and_carat(cut, species, carat=val)
            if old_unit == "CT"
            else jmath.gem_dimensions_and_carat(cut, species, size_mm=val))
    gm = round(max(1.0, min(15.0, info["width_mm"])), 2)
    gc = round(max(0.05, min(8.0, info["carat"])), 2)
    return gm, gc, fmt_num(gc if new_unit == "CT" else gm, 2)
