# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""SI textile, volumetric soft-body, pneumatic inflatable & Cosserat hair material library for Exact IPC (NO_NUMPY_OK).

Translates Angelo's 16 cited Kawabata (KES-FB) cloth presets, 4+4 volumetric elastomer/flesh presets,
closed-shell ideal-gas inflatable presets, and 8 measured keratin hair/fur fibre profiles into exact
SI structs for ``physika_cloth.h`` and ``physika_hair.h``.
"""

from dataclasses import dataclass
import math

from . import read_only
from .cloth_fabric_kes import resolve_directional_fabric
from .cloth_fabric_library import FABRIC_PRESETS
from .deformable_solver_spec import SOFT_BODY_SPECS
from .ui_text import n_


# Directly measured laboratory textile presets (SI: kg/m^2, N/m, N*m, m) from Physika's MIT/Apache-2.0 table.
MEASURED_IPC_FABRICS = read_only.frozen({
    "MEASURED_COTTON": {
        "label": n_("Measured Cotton (81 gsm)"),
        "density": 0.081, "warp": 3726.0, "weft": 1557.0, "shear": 31.538,
        "linearity": 1.0, "load": 490.0, "bend_warp": 5.492e-6, "bend_weft": 2.158e-6,
        "friction": 0.45, "thickness": 0.285e-3, "drag": 0.0, "damping": 0.0, "flat": 1.0, "grip": 1.0,
        "citation": "Kuijpers 2017, Univ. Manchester thesis sample C5 (KES-FB)",
    },
    "MEASURED_DENIM": {
        "label": n_("Measured Denim (354 gsm)"),
        "density": 0.3536, "warp": 5810.0, "weft": 5810.0, "shear": 197.2,
        "linearity": 0.749, "load": 490.3, "bend_warp": 26.77e-6, "bend_weft": 26.77e-6,
        "friction": 0.207, "thickness": 0.803e-3, "drag": 0.0, "damping": 0.0, "flat": 1.0, "grip": 1.0,
        "citation": "Soni, Kolhatkar & Laddha, Fiber Fabric & Fashion Res. J. 1(2), 2021",
    },
    "MEASURED_JERSEY": {
        "label": n_("Measured Cotton Jersey (126 gsm)"),
        "density": 0.1255, "warp": 2363.0, "weft": 2363.0, "shear": 26.4,
        "linearity": 0.632, "load": 490.3, "bend_warp": 0.6472e-6, "bend_weft": 0.6472e-6,
        "friction": 0.205, "thickness": 0.919e-3, "drag": 0.0, "damping": 0.0, "flat": 1.0, "grip": 1.0,
        "citation": "Ramaiah, Radhalakshmi & Nachane, fibre2fashion 5963 sample A",
    },
    "MEASURED_SILK": {
        "label": n_("Measured Silk (88 gsm)"),
        "density": 0.088, "warp": 2582.0, "weft": 1762.0, "shear": 13.717,
        "linearity": 1.0, "load": 490.0, "bend_warp": 3.432e-6, "bend_weft": 1.177e-6,
        "friction": 0.22, "thickness": 0.223e-3, "drag": 0.0, "damping": 0.0, "flat": 1.0, "grip": 1.0,
        "citation": "Kuijpers 2017, Univ. Manchester thesis sample S2 (KES-FB)",
    },
    "MEASURED_LEATHER": {
        "label": n_("Measured Garment Leather (650 gsm)"),
        "density": 0.65, "warp": 5000.0, "weft": 5000.0, "shear": 1700.0,
        "linearity": 1.0, "load": 490.0, "bend_warp": 124.55e-6, "bend_weft": 124.55e-6,
        "friction": 0.40, "thickness": 0.96e-3, "drag": 0.0, "damping": 0.0, "flat": 1.0, "grip": 1.0,
        "citation": "Materials 14, 4553 (2021), sheep garment leather sample L4",
    },
    "MEASURED_RUBBER": {
        "label": n_("Soft Rubber Sheet (1 mm)"),
        "density": 1.10, "warp": 2000.0, "weft": 2000.0, "shear": 667.0,
        "linearity": 1.0, "load": 490.0, "bend_warp": 222.0e-6, "bend_weft": 222.0e-6,
        "friction": 0.80, "thickness": 1.0e-3, "drag": 0.0, "damping": 0.0, "flat": 1.0, "grip": 1.0,
        "citation": "Calculated 1 mm soft rubber sheet (E=2 MPa, nu=0.5, 1100 kg/m^3)",
    },
})

# Volumetric Finite-Cell soft-body presets extending SOFT_BODY_SPECS.
IPC_EXTRA_SOLID_SPECS = read_only.frozen({
    "GUMMY_BEAR": {
        "label": n_("Gummy Bear / Gelatin"),
        "density": 1180.0, "young": 2.2e4, "poisson": 0.485, "damping": 0.008,
        "friction": 0.55, "thickness": 1.0e-3, "grip": 1.0, "drag": 0.15, "size": 0.0,
        "citation": "Confectionery gelatin elastomer (E ~22 kPa, nearly incompressible)",
    },
    "FLESH_TISSUE": {
        "label": n_("Soft Flesh / Adipose"),
        "density": 1020.0, "young": 1.5e4, "poisson": 0.48, "damping": 0.015,
        "friction": 0.42, "thickness": 1.0e-3, "grip": 1.0, "drag": 0.12, "size": 0.0,
        "citation": "Human subcutaneous soft tissue analog (E ~15 kPa, nu=0.48)",
    },
    "PLUSH_CUSHION": {
        "label": n_("Plush Cushion Foam"),
        "density": 65.0, "young": 9.0e3, "poisson": 0.22, "damping": 0.025,
        "friction": 0.50, "thickness": 1.5e-3, "grip": 1.0, "drag": 0.35, "size": 0.0,
        "citation": "Low-density open-cell upholstery foam (ASTM D3574)",
    },
    "BOUNCY_BALL": {
        "label": n_("Bouncy Elastomer Ball"),
        "density": 1150.0, "young": 1.2e6, "poisson": 0.47, "damping": 0.002,
        "friction": 0.65, "thickness": 1.0e-3, "grip": 1.0, "drag": 0.05, "size": 0.0,
        "citation": "High-resilience polybutadiene rubber (E ~1.2 MPa)",
    },
})

IPC_SOLID_PRESETS = tuple(dict.fromkeys((*SOFT_BODY_SPECS.keys(), *IPC_EXTRA_SOLID_SPECS.keys())))

IPC_PRESSURE_PRESETS = read_only.frozen({
    "NONE": {"pressure": 0.0, "gas": 0.0, "filling": 0.0, "more": 0.0},
    "CUSHION_SOFT": {"pressure": 80.0, "gas": 2500.0, "filling": 0.0, "more": 0.0},
    "PILLOW_PLUMP": {"pressure": 240.0, "gas": 8000.0, "filling": 0.0, "more": 0.0},
    "BALLOON_LATEX": {"pressure": 1800.0, "gas": 103125.0, "filling": 0.0, "more": 0.0},
    "INFLATABLE_MATTRESS": {"pressure": 650.0, "gas": 35000.0, "filling": 0.0, "more": 0.0},
})

# Real-world keratin hair & fur fibre profiles (SI: m, Pa, kg/m^3).
IPC_HAIR_FIBRES = read_only.frozen({
    "HUMAN_HAIR": {
        "label": n_("Human Hair (74 um)"),
        "diameter": 74e-6, "young": 4.0e9, "density": 1320.0,
        "twist": 0.71, "damping": 0.003, "friction": 0.30, "grip": 0.30, "cling": 2.0, "air": 1.0,
    },
    "FINE_HAIR": {
        "label": n_("Fine Hair (55 um)"),
        "diameter": 55e-6, "young": 4.0e9, "density": 1320.0,
        "twist": 0.71, "damping": 0.003, "friction": 0.25, "grip": 0.28, "cling": 1.5, "air": 1.0,
    },
    "COARSE_HAIR": {
        "label": n_("Coarse Hair (100 um)"),
        "diameter": 100e-6, "young": 4.0e9, "density": 1320.0,
        "twist": 0.71, "damping": 0.003, "friction": 0.35, "grip": 0.32, "cling": 2.2, "air": 1.0,
    },
    "FUR": {
        "label": n_("Animal Fur (28 um)"),
        "diameter": 28e-6, "young": 4.0e9, "density": 1320.0,
        "twist": 0.71, "damping": 0.003, "friction": 0.32, "grip": 0.30, "cling": 2.5, "air": 1.0,
    },
    "UNDERFUR": {
        "label": n_("Soft Underfur (15 um)"),
        "diameter": 15e-6, "young": 4.0e9, "density": 1320.0,
        "twist": 0.71, "damping": 0.004, "friction": 0.35, "grip": 0.30, "cling": 3.0, "air": 1.0,
    },
    "GUARD_HAIR": {
        "label": n_("Guard Hair (55 um)"),
        "diameter": 55e-6, "young": 4.0e9, "density": 1320.0,
        "twist": 0.71, "damping": 0.003, "friction": 0.28, "grip": 0.30, "cling": 1.8, "air": 1.0,
    },
    "MANE_TAIL": {
        "label": n_("Mane & Tail (150 um)"),
        "diameter": 150e-6, "young": 4.0e9, "density": 1320.0,
        "twist": 0.71, "damping": 0.0025, "friction": 0.30, "grip": 0.30, "cling": 1.5, "air": 1.0,
    },
    "BRISTLE": {
        "label": n_("Stiff Bristle (250 um)"),
        "diameter": 250e-6, "young": 4.0e9, "density": 1320.0,
        "twist": 0.71, "damping": 0.002, "friction": 0.35, "grip": 0.35, "cling": 0.8, "air": 1.0,
    },
})

IPC_HAIR_FIBRE_PRESETS = tuple(IPC_HAIR_FIBRES.keys())

# Map Hair Dynamics feel presets -> Cosserat fibre defaults.
HAIR_FEEL_TO_FIBRE = read_only.frozen({
    "SILK": ("FINE_HAIR", {"friction": 0.15, "cling": 0.8, "damping": 0.002, "hold": 0.35}),
    "NATURAL": ("HUMAN_HAIR", {"friction": 0.28, "cling": 1.8, "damping": 0.003, "hold": 0.65}),
    "COARSE": ("COARSE_HAIR", {"friction": 0.36, "cling": 2.4, "damping": 0.004, "hold": 0.78}),
    "STYLED": ("COARSE_HAIR", {"friction": 0.42, "cling": 4.0, "damping": 0.006, "hold": 0.95}),
})


def _finite_pos(val, default, lo=0.0, hi=1e12):
    try:
        v = float(val)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(v):
        return float(default)
    return max(lo, min(hi, v))


def resolve_ipc_fabric(preset=None, *, preserve_rest_shape=False, air_damping=None, overrides=None):
    """Return an SI ``cloth_fabric`` parameter dict suitable for ``IpcClothSession``.

    Accepts any Angelo KES preset (``COTTON_POPLIN``, ``HEAVY_DENIM``, ``SILK_CHIFFON``, ...),
    any ``MEASURED_*`` lab preset, or ``None``/``"AUTO"`` (defaults to ``COTTON_POPLIN``).
    """
    key = str(preset or "COTTON_POPLIN").strip().upper()
    if key in ("", "AUTO"):
        key = "COTTON_POPLIN"
    if key in MEASURED_IPC_FABRICS:
        base = dict(MEASURED_IPC_FABRICS[key])
        base.pop("label", None)
        base.pop("citation", None)
        base["flat"] = 0.0 if preserve_rest_shape else 1.0
    else:
        kes = resolve_directional_fabric(key if key in FABRIC_PRESETS else "COTTON_POPLIN", overrides=overrides)
        density = max(0.025, float(kes["gsm"]) * 0.001)
        warp = max(20.0, float(kes["stretch_warp_nm"]))
        weft = max(20.0, float(kes["stretch_weft_nm"]))
        shear = max(2.0, float(kes["shear_nm"]))
        bend_warp = max(1e-7, float(kes["bend_warp_unm"]) * 1e-6)
        bend_weft = max(1e-7, float(kes["bend_weft_unm"]) * 1e-6)
        thickness = max(0.15e-3, float(kes["thickness_mm"]) * 0.001)
        # Convert KES non-linear beta into Kawabata LT linearity in (0.55..1.0].
        beta = float(kes.get("nonlinear_beta", 0.0))
        linearity = max(0.58, min(1.0, 1.0 - 0.08 * beta)) if beta > 0.0 else 1.0
        load_nm = max(50.0, float(kes.get("test_load_gf_cm", 500.0)) * 0.980665)
        base = {
            "density": density,
            "warp": warp,
            "weft": weft,
            "shear": shear,
            "linearity": linearity,
            "load": load_nm,
            "bend_warp": bend_warp,
            "bend_weft": bend_weft,
            "friction": _finite_pos(kes.get("friction_cloth", 0.30), 0.30, 0.01, 1.5),
            "thickness": thickness,
            "drag": _finite_pos(air_damping if air_damping is not None else kes.get("damping", 0.12), 0.12, 0.0, 20.0),
            "damping": 0.0,
            "flat": 0.0 if preserve_rest_shape else 1.0,
            "grip": _finite_pos(kes.get("friction_skin", 0.40) / max(0.15, float(kes.get("friction_cloth", 0.30))), 1.0, 0.2, 3.0),
        }
    if air_damping is not None and key in MEASURED_IPC_FABRICS:
        base["drag"] = _finite_pos(air_damping, base["drag"], 0.0, 20.0)
    if overrides:
        # Translate garment_studio / cloth_fabric_settings override keys cleanly into SI cloth_fabric fields.
        # Keep XPBD dimensionless `damping` separate from Physika internal viscosity (`damping` in seconds,
        # which GPU kernels reject via `viscous`): map garment `damping` -> air `drag` unless explicit
        # `ipc_viscosity` / `viscosity` is requested.
        if overrides.get("warp_stiffness_nm") is not None:
            base["warp"] = _finite_pos(overrides["warp_stiffness_nm"], base["warp"], 20.0, 1e8)
        if overrides.get("weft_stiffness_nm") is not None:
            base["weft"] = _finite_pos(overrides["weft_stiffness_nm"], base["weft"], 20.0, 1e8)
        if overrides.get("bending_length_cm") is not None:
            c_m = _finite_pos(overrides["bending_length_cm"], 2.0, 0.05, 50.0) * 0.01
            b_mean = max(1e-7, base["density"] * 9.80665 * (c_m ** 3))
            cur_mean = max(1e-9, 0.5 * (base["bend_warp"] + base["bend_weft"]))
            ratio = b_mean / cur_mean
            base["bend_warp"] = max(1e-7, base["bend_warp"] * ratio)
            base["bend_weft"] = max(1e-7, base["bend_weft"] * ratio)
        if overrides.get("friction_cloth") is not None:
            base["friction"] = _finite_pos(overrides["friction_cloth"], base["friction"], 0.01, 1.5)
        if overrides.get("friction_skin") is not None:
            f_cloth = max(0.15, float(base["friction"]))
            base["grip"] = _finite_pos(float(overrides["friction_skin"]) / f_cloth, base["grip"], 0.2, 3.0)
        if overrides.get("damping") is not None and air_damping is None:
            base["drag"] = _finite_pos(overrides["damping"], base["drag"], 0.0, 20.0)
        for field in ("density", "warp", "weft", "shear", "linearity", "load", "bend_warp",
                      "bend_weft", "friction", "thickness", "drag", "flat", "grip"):
            if field in overrides and overrides[field] is not None:
                base[field] = _finite_pos(overrides[field], base[field], 0.0, 1e8)
        visc = overrides.get("ipc_viscosity", overrides.get("viscosity"))
        if visc is not None:
            base["damping"] = _finite_pos(visc, 0.0, 0.0, 1.0)
    return base


def resolve_ipc_solid(preset="SQUISHY_RUBBER", *, cell_size_m=0.0, overrides=None):
    """Return an SI ``cloth_solid`` parameter dict for Finite-Cell volumetric soft-body simulation."""
    key = str(preset or "SQUISHY_RUBBER").strip().upper()
    if key in IPC_EXTRA_SOLID_SPECS:
        base = {k: v for k, v in IPC_EXTRA_SOLID_SPECS[key].items() if k not in ("label", "citation")}
    else:
        spec = SOFT_BODY_SPECS.get(key, SOFT_BODY_SPECS["SQUISHY_RUBBER"])
        base = {
            "density": float(spec.density_kg_m3),
            "young": float(spec.youngs_modulus_pa),
            "poisson": min(0.492, max(0.05, float(spec.poisson_ratio))),
            "damping": max(0.0, min(0.05, float(spec.damping) * 0.04)),
            "friction": 0.45,
            "thickness": 1.0e-3,
            "grip": 1.0,
            "drag": max(0.0, min(5.0, float(spec.damping))),
            "size": 0.0,
        }
    if cell_size_m and float(cell_size_m) > 0.0:
        base["size"] = _finite_pos(cell_size_m, 0.0, 0.002, 2.0)
    if overrides:
        for field in ("density", "young", "poisson", "damping", "friction", "thickness", "grip", "drag", "size"):
            if field in overrides and overrides[field] is not None:
                base[field] = _finite_pos(overrides[field], base[field], 0.0, 1e9)
        base["poisson"] = min(0.495, max(0.0, base["poisson"]))
    return base


def resolve_ipc_hair_fibre(preset="HUMAN_HAIR", *, overrides=None):
    """Return an SI ``hair_fibre`` parameter dict for the banded O(N) Cosserat rod hair solver."""
    key = str(preset or "HUMAN_HAIR").strip().upper()
    if key in HAIR_FEEL_TO_FIBRE:
        fkey, extra = HAIR_FEEL_TO_FIBRE[key]
        base = {k: v for k, v in IPC_HAIR_FIBRES[fkey].items() if k != "label"}
        for k in ("friction", "cling", "damping"):
            if k in extra:
                base[k] = extra[k]
    else:
        spec = IPC_HAIR_FIBRES.get(key, IPC_HAIR_FIBRES["HUMAN_HAIR"])
        base = {k: v for k, v in spec.items() if k != "label"}
    if overrides:
        for field in ("diameter", "young", "density", "twist", "damping", "friction", "grip", "cling", "air"):
            if field in overrides and overrides[field] is not None:
                base[field] = _finite_pos(overrides[field], base[field], 0.0, 1e12)
    return base


def translate_blender_cloth_pressure(cloth_settings):
    """Translate Blender Cloth modifier pressure settings to Physika SI ``(pressure_pa, gas_stiffness_pa)``.

    Matches Blender ``SIM_mass_spring.cc``: ``p = (V_target / V - 1 + u) * P_scale`` where
    ``P_scale = pressure_factor * 1000.0`` Pa (kPa -> Pa). When ``pressure_factor <= 0`` Blender
    produces zero net pressure regardless of ``uniform_pressure_force``.
    """
    if not bool(getattr(cloth_settings, "use_pressure", False)):
        return None, None
    p_scale_pa = max(0.0, float(getattr(cloth_settings, "pressure_factor", 1.0))) * 1000.0
    if p_scale_pa <= 0.0:
        return 0.0, 0.0
    u = float(getattr(cloth_settings, "uniform_pressure_force", 0.0))
    use_vol = bool(getattr(cloth_settings, "use_pressure_volume", False))
    pressure_pa = u * p_scale_pa
    gas_pa = p_scale_pa if use_vol or abs(u) < 1e-9 else max(0.0, p_scale_pa)
    return pressure_pa, gas_pa


def resolve_ipc_pressure(preset="NONE", *, pressure_pa=None, gas_stiffness_pa=None, filling_kg_m3=0.0):
    """Return a ``cloth_press`` dict for closed-shell ideal-gas inflatables or directional push."""
    key = str(preset or "NONE").strip().upper()
    base = dict(IPC_PRESSURE_PRESETS.get(key, IPC_PRESSURE_PRESETS["NONE"]))
    if pressure_pa is not None:
        base["pressure"] = float(pressure_pa)
    if gas_stiffness_pa is not None:
        base["gas"] = max(0.0, float(gas_stiffness_pa))
    if filling_kg_m3:
        base["filling"] = float(filling_kg_m3)
    return base


def catalog_summary():
    """Return read-only catalog metadata of all IPC cloth, solid, pressure, and hair presets (NO_NUMPY_OK)."""
    return {
        "cloth_presets": list(FABRIC_PRESETS) + list(MEASURED_IPC_FABRICS.keys()),
        "soft_body_presets": list(IPC_SOLID_PRESETS),
        "pressure_presets": list(IPC_PRESSURE_PRESETS.keys()),
        "hair_fibre_presets": list(IPC_HAIR_FIBRE_PRESETS),
    }
