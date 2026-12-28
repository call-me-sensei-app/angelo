# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Orthotropic directional & KES-inspired non-linear textile profiles and per-panel fabric maps.

Pure Python (``NO_NUMPY_OK``, no ``bpy``) so bare-Python host tests, schemas, and UI cards stay
dependency-free. Extends the 16 cited presets in ``cloth_fabric_library`` with directional tensile
and shear stiffness (N/m), directional bending (Warp / Weft / Bias in uN*m), Kawabata-inspired
non-linear strain-stiffening / buckling, per-fabric strain limits, seam puckering defaults, and
per-panel multi-fabric storage on a single garment mesh.
"""

from dataclasses import dataclass
import json
import math

from . import read_only
from .cloth_fabric_library import FABRIC_LIBRARY, FABRIC_PRESETS, flexural_rigidity_unm, get_fabric_spec
from .ui_text import n_

FABRIC_BEHAVIORS = ("LINEAR", "NON_LINEAR")
FABRIC_BEHAVIOR_CHOICES = (
    ("LINEAR", n_("Linear")),
    ("NON_LINEAR", n_("Non-Linear (KES)")),
)
PANEL_FABRICS_PROP = "angelo_panel_fabrics"

# Exact SI conversion factors for Kawabata Evaluation System (KES-FB) lab measurements:
#   Tensile / shear rigidity: 1 gf/cm == 0.980665 N/m
#   Bending rigidity B:       1 gf*cm^2/cm == 98.0665 uN*m
KES_GF_CM_TO_NM = 0.980665
KES_GF_CM2_CM_TO_UNM = 98.0665

DIRECTIONAL_BOUNDS = read_only.frozen({
    "gsm": (25.0, 950.0),
    "thickness_mm": (0.08, 6.0),
    "friction_skin": (0.05, 0.98),
    "friction_cloth": (0.05, 0.98),
    "damping": (0.01, 0.95),
    "clearance_mm": (0.5, 25.0),
    "stretch_warp_nm": (10.0, 12000.0),
    "stretch_weft_nm": (10.0, 12000.0),
    "shear_nm": (2.0, 6000.0),
    "bend_warp_unm": (0.2, 1500.0),
    "bend_weft_unm": (0.2, 1500.0),
    "bend_bias_unm": (0.2, 1500.0),
    "nonlinear_beta": (0.0, 8.0),
    "bend_nonlinear": (0.0, 6.0),
    "puckering": (0.0, 1.0),
    "puckering_wavelength_mm": (6.0, 80.0),
    "elastic_shrink": (0.5, 1.25),
    "strain_limit": (1.02, 1.50),
})


@dataclass(frozen=True)
class KesFabricProfile:
    """Directional shear, bending ratios, KES-inspired non-linear gain, strain limits, measured test range, and swatch."""

    shear_ratio: float          # Shear / mean tensile ratio (low for knits/bias wovens, high for coated/leather)
    bend_warp_ratio: float      # Multiplier vs Peirce isotropic flexural rigidity
    bend_weft_ratio: float
    bend_bias_ratio: float
    kes_beta: float             # Non-linear tensile toe-to-lockup gain when behavior == NON_LINEAR
    kes_bend_nl: float          # Non-linear bending stiffening gain when behavior == NON_LINEAR
    default_behavior: str       # Recommended default ("LINEAR" or "NON_LINEAR")
    swatch: tuple               # Default RGBA color swatch for pattern editor / multi-fabric preview
    strain_limit: float = 1.10  # Max elastic stretch ratio before strain-limiting projection
    measured_extension_warp_pct: float = 8.0   # KES-FB EMT upper test extension in warp (%)
    measured_extension_weft_pct: float = 10.0  # KES-FB EMT upper test extension in weft (%)
    test_load_gf_cm: float = 500.0             # Standard KES-FB tensile test peak load (gf/cm)


FABRIC_UNITS = read_only.frozen({
    "gsm": "g/m^2",
    "thickness_mm": "mm",
    "stretch_warp_nm": "N/m",
    "stretch_weft_nm": "N/m",
    "shear_nm": "N/m",
    "bend_warp_unm": "uN*m",
    "bend_weft_unm": "uN*m",
    "bend_bias_unm": "uN*m",
    "measured_extension_warp_pct": "%",
    "measured_extension_weft_pct": "%",
    "test_load_gf_cm": "gf/cm",
})


_KES_PROFILES = read_only.frozen({
    "COTTON_JERSEY": KesFabricProfile(0.28, 1.15, 0.72, 0.88, 2.4, 0.55, "LINEAR", (0.43, 0.58, 0.49, 1.0), 1.22, 18.8, 20.2, 500.0),
    "COTTON_FLEECE": KesFabricProfile(0.32, 1.12, 0.82, 0.94, 2.6, 0.65, "LINEAR", (0.36, 0.50, 0.43, 1.0), 1.14, 14.0, 16.5, 500.0),
    "COTTON_POPLIN": KesFabricProfile(0.18, 1.18, 0.92, 0.64, 1.9, 0.45, "LINEAR", (0.86, 0.88, 0.91, 1.0), 1.06, 6.5, 8.2, 500.0),
    "PLEATED_POLY_TWILL": KesFabricProfile(0.22, 1.22, 0.96, 0.72, 2.1, 0.75, "LINEAR", (0.24, 0.30, 0.44, 1.0), 1.07, 7.0, 9.0, 500.0),
    "HEAVY_DENIM": KesFabricProfile(0.24, 1.25, 0.90, 0.74, 2.8, 0.85, "NON_LINEAR", (0.19, 0.28, 0.44, 1.0), 1.05, 5.0, 7.5, 500.0),
    "WOOL_GABARDINE": KesFabricProfile(0.20, 1.18, 0.94, 0.68, 2.0, 0.55, "LINEAR", (0.26, 0.27, 0.31, 1.0), 1.06, 6.0, 8.0, 500.0),
    "TECHNICAL_NYLON": KesFabricProfile(0.26, 1.10, 1.02, 0.82, 2.2, 0.60, "LINEAR", (0.25, 0.33, 0.39, 1.0), 1.06, 6.0, 7.0, 500.0),
    "SILK_CHIFFON": KesFabricProfile(0.12, 1.08, 0.94, 0.55, 1.4, 0.30, "LINEAR", (0.88, 0.78, 0.84, 1.0), 1.08, 7.5, 9.5, 100.0),
    "FAUX_LEATHER": KesFabricProfile(0.42, 1.08, 1.00, 0.92, 3.4, 1.05, "NON_LINEAR", (0.22, 0.16, 0.14, 1.0), 1.06, 6.0, 6.5, 500.0),
    "SATIN_WEAVE": KesFabricProfile(0.14, 1.12, 0.86, 0.58, 1.6, 0.35, "LINEAR", (0.76, 0.72, 0.82, 1.0), 1.07, 6.5, 8.5, 100.0),
    "FRENCH_TERRY": KesFabricProfile(0.30, 1.14, 0.78, 0.90, 2.5, 0.60, "LINEAR", (0.48, 0.55, 0.58, 1.0), 1.16, 15.0, 18.0, 500.0),
    "RIB_KNIT": KesFabricProfile(0.34, 1.26, 0.62, 0.84, 3.0, 0.70, "LINEAR", (0.29, 0.42, 0.36, 1.0), 1.28, 20.0, 23.88, 500.0),
    "LEATHER_SOFT": KesFabricProfile(0.46, 1.04, 0.98, 0.94, 3.6, 1.10, "NON_LINEAR", (0.34, 0.21, 0.15, 1.0), 1.05, 5.0, 5.5, 500.0),
    "JACKET_LEATHER": KesFabricProfile(0.48, 1.04, 1.00, 0.96, 4.0, 1.25, "NON_LINEAR", (0.18, 0.13, 0.11, 1.0), 1.04, 4.0, 4.5, 500.0),
    "LEATHER_HEAVY": KesFabricProfile(0.50, 1.04, 1.00, 0.98, 4.4, 1.40, "NON_LINEAR", (0.14, 0.10, 0.09, 1.0), 1.04, 3.5, 4.0, 500.0),
    "SILK_SATIN_88": KesFabricProfile(0.14, 1.14, 0.84, 0.56, 1.5, 0.35, "LINEAR", (0.85, 0.81, 0.86, 1.0), 1.07, 6.5, 8.5, 100.0),
})


def kes_gf_cm_to_nm(val_gf_cm):
    return float(val_gf_cm) * KES_GF_CM_TO_NM


def kes_gf_cm2_to_unm(val_gf_cm2_per_cm):
    return float(val_gf_cm2_per_cm) * KES_GF_CM2_CM_TO_UNM


def _clamp_finite(name, val):
    v = float(val)
    if not math.isfinite(v):
        raise ValueError("Non-finite directional fabric parameter %r" % name)
    lo, hi = DIRECTIONAL_BOUNDS[name]
    return max(lo, min(hi, v))


def resolve_directional_fabric(preset=None, *, behavior=None, overrides=None):
    """Resolve orthotropic + KES-inspired fabric properties for a preset and optional overrides."""
    spec = get_fabric_spec(preset) if preset else FABRIC_LIBRARY["COTTON_POPLIN"]
    prof = _KES_PROFILES[spec.key]
    beh = str(behavior or (overrides or {}).get("behavior") or prof.default_behavior).strip().upper()
    if beh not in FABRIC_BEHAVIORS:
        raise ValueError("Unknown fabric behavior %r (expected LINEAR or NON_LINEAR)" % (beh,))

    flex = max(0.4, flexural_rigidity_unm(spec.gsm, spec.bending_length_cm))
    mean_t = 0.5 * (spec.warp_stiffness_nm + spec.weft_stiffness_nm)
    out = {
        "fabric_preset": spec.key,
        "label": spec.label,
        "behavior": beh,
        "gsm": spec.gsm,
        "thickness_mm": spec.thickness_mm,
        "friction_skin": spec.friction_skin,
        "friction_cloth": spec.friction_cloth,
        "damping": spec.damping,
        "clearance_mm": spec.clearance_mm,
        "thicken_collision_only": False,
        "stretch_warp_nm": round(spec.warp_stiffness_nm, 2),
        "stretch_weft_nm": round(spec.weft_stiffness_nm, 2),
        "shear_nm": round(max(2.0, mean_t * prof.shear_ratio), 2),
        "bend_warp_unm": round(max(0.4, flex * prof.bend_warp_ratio), 3),
        "bend_weft_unm": round(max(0.4, flex * prof.bend_weft_ratio), 3),
        "bend_bias_unm": round(max(0.4, flex * prof.bend_bias_ratio), 3),
        "nonlinear_beta": round(prof.kes_beta if beh == "NON_LINEAR" else 0.0, 3),
        "bend_nonlinear": round(prof.kes_bend_nl if beh == "NON_LINEAR" else 0.0, 3),
        "puckering": 0.0,
        "puckering_wavelength_mm": 22.0,
        "elastic_shrink": 1.0,
        "strain_limit": prof.strain_limit,
        "measured_extension_warp_pct": prof.measured_extension_warp_pct,
        "measured_extension_weft_pct": prof.measured_extension_weft_pct,
        "test_load_gf_cm": prof.test_load_gf_cm,
        "citation": spec.citation,
        "units": dict(FABRIC_UNITS),
        "grain_direction": {"u": "weft", "v": "warp", "angle_deg": 0.0},
        "color": list(prof.swatch),
    }
    if overrides:
        for k, v in overrides.items():
            if v is None:
                continue
            if k == "thicken_collision_only":
                out[k] = bool(v)
            elif k == "citation":
                out["citation"] = str(v)[:240]
            elif k == "grain_direction" and isinstance(v, dict):
                out["grain_direction"] = {
                    "u": str(v.get("u", "weft")),
                    "v": str(v.get("v", "warp")),
                    "angle_deg": float(v.get("angle_deg", 0.0)),
                }
            elif k in ("measured_extension_warp_pct", "measured_extension_weft_pct", "test_load_gf_cm"):
                fv = float(v)
                if math.isfinite(fv) and fv > 0.0:
                    out[k] = round(fv, 4)
            elif k == "color" and isinstance(v, (list, tuple)) and len(v) in (3, 4):
                rgba = [max(0.0, min(1.0, float(c))) for c in v[:3]]
                rgba.append(max(0.0, min(1.0, float(v[3]))) if len(v) == 4 else 1.0)
                out["color"] = rgba
            elif k in DIRECTIONAL_BOUNDS:
                out[k] = round(_clamp_finite(k, v), 4)
        if beh == "LINEAR":
            out["nonlinear_beta"] = 0.0
            out["bend_nonlinear"] = 0.0
    return out


def check_strain_vs_measured_range(panel_fabric, warp_ext_pct, weft_ext_pct):
    """Flag simulated warp/weft extensions that extrapolate past the panel fabric's measured KES test range."""
    lim_w = max(1e-4, float(panel_fabric.get("measured_extension_warp_pct", 8.0)))
    lim_f = max(1e-4, float(panel_fabric.get("measured_extension_weft_pct", 10.0)))
    rw = max(0.0, float(warp_ext_pct)) / lim_w
    rf = max(0.0, float(weft_ext_pct)) / lim_f
    return {
        "ok": rw <= 1.0 and rf <= 1.0,
        "warp_ratio": round(rw, 4),
        "weft_ratio": round(rf, 4),
        "extrapolated_warp": rw > 1.0,
        "extrapolated_weft": rf > 1.0,
        "measured_extension_warp_pct": lim_w,
        "measured_extension_weft_pct": lim_f,
        "citation": panel_fabric.get("citation", ""),
    }


def _map_nm_to_solver_k(stiff_nm, *, floor_nm=2.0):
    """Map real tensile/shear N/m monotonically into stable GPU incremental-potential stiffness."""
    v = max(float(floor_nm), float(stiff_nm))
    lo = math.log10(max(1.0, float(floor_nm)))
    hi = math.log10(12000.0)
    norm = max(0.0, min(1.05, (math.log10(v) - lo) / max(hi - lo, 1e-6)))
    return round(24.0 + 360.0 * (norm ** 1.35), 3)


def solver_ortho_tuple(dir_phys):
    """Return ``(k_weft_u, k_warp_v, k_shear, nonlinear_beta)`` preserving linear Warp/Weft/Shear ratios."""
    weft = max(2.0, float(dir_phys["stretch_weft_nm"]))
    warp = max(2.0, float(dir_phys["stretch_warp_nm"]))
    shear = max(2.0, float(dir_phys["shear_nm"]))
    geo_mean = math.sqrt(weft * warp)
    k_mean = _map_nm_to_solver_k(geo_mean, floor_nm=10.0)
    # Preserve genuine linear anisotropy ratio (clamped to [0.15, 6.0] for numerical stability).
    aniso = max(0.15, min(6.0, math.sqrt(warp / weft)))
    ku = max(8.0, min(900.0, k_mean / aniso))
    kv = max(8.0, min(900.0, k_mean * aniso))
    # Preserve shear-to-tensile ratio linearly down to 2 N/m (no dead zone below 10 N/m).
    shear_ratio = max(0.02, min(1.5, shear / max(geo_mean, 2.0)))
    ks = max(2.5, min(550.0, k_mean * shear_ratio * 0.72))
    nl = max(0.0, float(dir_phys["nonlinear_beta"])) if dir_phys.get("behavior") == "NON_LINEAR" else 0.0
    return (round(float(ku), 3), round(float(kv), 3), round(float(ks), 3), float(nl))


def solver_bend_base_gain(dir_phys):
    """Return single absolute Peirce flexural rigidity multiplier (applied once per vertex)."""
    bw = max(0.2, float(dir_phys["bend_warp_unm"]))
    bf = max(0.2, float(dir_phys["bend_weft_unm"]))
    bb = max(0.2, float(dir_phys["bend_bias_unm"]))
    mean_b = max(0.2, (bw + bf + bb) / 3.0)
    return max(0.15, min(60.0, (mean_b / 18.0) ** 0.72))


def solver_bend_ratios(dir_phys):
    """Return pure normalized directional bending ratios ``(warp_r, weft_r, bias_r)`` (mean == 1.0)."""
    bw = max(0.2, float(dir_phys["bend_warp_unm"]))
    bf = max(0.2, float(dir_phys["bend_weft_unm"]))
    bb = max(0.2, float(dir_phys["bend_bias_unm"]))
    mean_b = max(0.2, (bw + bf + bb) / 3.0)
    return (bw / mean_b, bf / mean_b, bb / mean_b)


def validate_panel_fabric_entry(entry):
    """Validate and normalize one per-panel fabric assignment dictionary."""
    if not isinstance(entry, dict):
        raise ValueError("Panel fabric entry must be a JSON object")
    preset = str(entry.get("fabric_preset") or "COTTON_POPLIN").strip().upper()
    if preset not in FABRIC_PRESETS:
        raise ValueError("Unknown panel fabric_preset %r" % (preset,))
    beh = entry.get("behavior")
    overrides = {k: v for k, v in entry.items() if k not in ("fabric_preset", "behavior", "name")}
    resolved = resolve_directional_fabric(preset, behavior=beh, overrides=overrides)
    if entry.get("name"):
        resolved["name"] = str(entry["name"])[:48]
    return resolved


def read_panel_fabrics(mesh_data):
    """Read per-panel fabric assignments stored in ``angelo_panel_fabrics`` custom property."""
    raw = mesh_data.get(PANEL_FABRICS_PROP) if mesh_data is not None else None
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
    except (ValueError, TypeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    out = {}
    for key, val in parsed.items():
        if isinstance(val, dict):
            try:
                out[str(key)] = validate_panel_fabric_entry(val)
            except ValueError:
                pass
    return out


def write_panel_fabrics(mesh_data, panel_fabrics):
    """Persist validated per-panel fabric assignments to ``angelo_panel_fabrics``."""
    clean = {str(k): validate_panel_fabric_entry(v) for k, v in (panel_fabrics or {}).items()}
    mesh_data[PANEL_FABRICS_PROP] = json.dumps(clean, sort_keys=True)
    return clean
