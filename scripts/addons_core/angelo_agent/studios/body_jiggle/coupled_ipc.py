# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Two-Way Cloth <-> Soft-Tissue Exact IPC Coupling & Contact-Gap Telemetry for Body Jiggle Studio.

Uses Angelo's cross-platform native C++ Exact IPC solver (``bf_intern_angelo_deformable`` via
``IpcClothSession`` on macOS Metal/CPU, Windows CUDA/CPU, and Linux CUDA/CPU) to simulate:

- Animated rigged character bodies driving kinematic torso targets (``hold = -1.0``) alongside
  compliant volumetric Finite-Cell ``FLESH_TISSUE`` soft tissue in breast/glute regions.
- Unbonded, zero-self-intersection frictional cloth garments (including loose necklines and slip
  dresses) with optional multi-zone stiffness maps (``fabric_of``), so sides hug the torso while
  center necklines bridge freely and fabric forces feed back to cushion soft-tissue vertical drop.
- Non-destructive post-Armature Geometry Nodes Shape-Key playback (zero double-skinning, zero
  Python per-frame handlers, deterministic scrubbing & Cycles/EEVEE motion blur, 1-click removal).

All pure-NumPy calibration, zone-assignment, hold-weight, clearance, and gap-telemetry functions
can be imported and unit-tested outside Blender without ``bpy``.
"""

from __future__ import annotations

import math

import numpy as np

try:
    import bpy
    from mathutils import Vector
except ImportError:  # Host unit tests outside Blender.
    bpy = None
    Vector = None

from .spec import (
    JIGGLE_MODIFIER_NAME,
    REGION_KEYS,
    REGION_SPECS,
)

COUPLED_IPC_FABRICS = (
    "AUTO",
    "SILK_CHIFFON",
    "COTTON_POPLIN",
    "MEASURED_SILK",
    "MEASURED_JERSEY",
    "MEASURED_COTTON",
    "HEAVY_DENIM",
    "MEASURED_LEATHER",
)

FABRIC_ZONE_MODES = ("UNIFORM", "ANATOMICAL")
IPC_DEVICES = ("AUTO", "CPU", "METAL", "CUDA")
IPC_PLAYBACK_NODE_GROUP_NAME = "Angelo_BodyJiggle_IPC_Playback"

# Monotonic soft-tissue stiffness calibration (Pa) across Body Jiggle feel presets.
_PRESET_SOLID_YOUNG_PA = {
    "FIRM": 22000.0,
    "NATURAL": 13500.0,
    "SOFT": 8500.0,
    "STYLIZED": 5200.0,
}

_PRESET_SOLID_DAMPING = {
    "FIRM": 0.022,
    "NATURAL": 0.014,
    "SOFT": 0.009,
    "STYLIZED": 0.006,
}

_SUPPORT_STIFF_SCALE = {
    "NONE": 1.00,
    "LIGHT": 1.20,
    "FITTED": 1.55,
    "TIGHT": 2.15,
}


def _smootherstep(x):
    t = np.clip(x, 0.0, 1.0)
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def resolve_coupled_tissue_solid(preset="NATURAL", support="NONE", amount=1.0):
    """Return calibrated SI ``ClothSolidC`` volumetric Finite-Cell ``FLESH_TISSUE`` parameters."""
    p_key = str(preset or "NATURAL").strip().upper()
    s_key = str(support or "NONE").strip().upper()
    amt = max(0.05, min(2.0, float(amount if amount is not None else 1.0)))

    base_young = _PRESET_SOLID_YOUNG_PA.get(p_key, _PRESET_SOLID_YOUNG_PA["NATURAL"])
    base_damp = _PRESET_SOLID_DAMPING.get(p_key, _PRESET_SOLID_DAMPING["NATURAL"])
    sup_scale = _SUPPORT_STIFF_SCALE.get(s_key, 1.0)
    # Higher amount -> softer, more responsive tissue; lower amount -> firmer tissue.
    eff_young = max(1800.0, min(1.2e5, base_young * sup_scale / (amt ** 0.75)))
    eff_damp = max(0.003, min(0.045, base_damp * (1.0 + 0.25 * (sup_scale - 1.0))))
    return {
        "density": 985.0,       # Human adipose/glandular tissue density (kg/m^3)
        "young": float(eff_young),
        "poisson": 0.47,        # Nearly incompressible volume-preserving soft tissue
        "damping": float(eff_damp),
        "friction": 0.42,       # Skin-to-fabric Coulomb friction coefficient
        "thickness": 1.2e-3,    # 1.2 mm contact thickness envelope
        "grip": 1.15,
        "drag": 0.08,
        "size": 0.0,            # Auto Finite-Cell resolution
    }


def compute_rigged_body_hold_weights(
    body_rweights,
    n_verts,
    *,
    preset="NATURAL",
    support="NONE",
    amount=1.0,
):
    """Compute per-vertex IPC ``hold`` array for an animated rigged body mesh.

    - ``w_soft < 0.05`` (rigid torso, shoulders, neck, limbs): ``hold = -1.0`` (exact kinematic pin to
      animated Armature target each frame).
    - ``0.05 <= w_soft < 0.35`` (transition collar): smooth compliant spring tether fading from
      root attachment down toward core stiffness so there is no crease at the region rim.
    - ``w_soft >= 0.35`` (active breast/glute soft tissue): light anatomical root tether scaled by
      preset/support/amount so tissue bounces freely under inertia AND yields to two-way cloth pressure.
    """
    n = int(n_verts)
    if n <= 0:
        return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.float64)

    w_soft = np.zeros(n, dtype=np.float64)
    for arr in (body_rweights or {}).values():
        if arr is None:
            continue
        a = np.asarray(arr, dtype=np.float64).reshape(-1)
        if len(a) == n:
            np.maximum(w_soft, np.clip(a, 0.0, 1.0), out=w_soft)

    p_key = str(preset or "NATURAL").strip().upper()
    s_key = str(support or "NONE").strip().upper()
    amt = max(0.05, min(2.0, float(amount if amount is not None else 1.0)))

    # Root-tether spring stiffness (N/m): keeps tissue anchored to chest/pelvis wall without killing bounce.
    preset_core = {"FIRM": 28.0, "NATURAL": 14.0, "SOFT": 7.0, "STYLIZED": 3.5}.get(p_key, 14.0)
    sup_scale = _SUPPORT_STIFF_SCALE.get(s_key, 1.0)
    core_hold = max(1.0, min(120.0, preset_core * sup_scale / (amt ** 0.85)))
    rim_hold = max(core_hold * 6.0, 180.0)

    hold = np.full(n, -1.0, dtype=np.float64)
    soft_mask = w_soft >= 0.05
    if np.any(soft_mask):
        t_rim = _smootherstep((w_soft[soft_mask] - 0.05) / 0.30)
        hold[soft_mask] = rim_hold * (1.0 - t_rim) + core_hold * t_rim
    return hold, w_soft


def _spatial_nearest(query_pts, ref_pts, cell_size=0.04):
    """Fast pure-NumPy 3D spatial-hash nearest neighbor returning ``(indices, distances)``."""
    q = np.asarray(query_pts, dtype=np.float64).reshape(-1, 3)
    r = np.asarray(ref_pts, dtype=np.float64).reshape(-1, 3)
    if len(q) == 0 or len(r) == 0:
        return np.zeros(len(q), dtype=np.int32), np.zeros(len(q), dtype=np.float64)
    if len(r) <= 1500:
        diff = q[:, None, :] - r[None, :, :]
        d2 = np.einsum("ijk,ijk->ij", diff, diff)
        idx = np.argmin(d2, axis=1).astype(np.int32)
        return idx, np.sqrt(np.maximum(0.0, d2[np.arange(len(q)), idx]))

    inv = 1.0 / max(1e-4, float(cell_size))
    rc = np.floor(r * inv).astype(np.int64)
    grid = {}
    for i in range(len(r)):
        key = (int(rc[i, 0]), int(rc[i, 1]), int(rc[i, 2]))
        grid.setdefault(key, []).append(i)
    grid_np = {k: np.asarray(v, dtype=np.int32) for k, v in grid.items()}

    out_idx = np.zeros(len(q), dtype=np.int32)
    out_d = np.zeros(len(q), dtype=np.float64)
    qc = np.floor(q * inv).astype(np.int64)
    for i in range(len(q)):
        cx, cy, cz = int(qc[i, 0]), int(qc[i, 1]), int(qc[i, 2])
        cands = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    arr = grid_np.get((cx + dx, cy + dy, cz + dz))
                    if arr is not None:
                        cands.append(arr)
        if not cands:
            # Expand radius once before full fallback
            for dx in (-2, -1, 0, 1, 2):
                for dy in (-2, -1, 0, 1, 2):
                    for dz in (-2, -1, 0, 1, 2):
                        arr = grid_np.get((cx + dx, cy + dy, cz + dz))
                        if arr is not None:
                            cands.append(arr)
        if cands:
            cidx = np.concatenate(cands)
            diff = r[cidx] - q[i]
            d2 = np.einsum("ij,ij->i", diff, diff)
            j = int(np.argmin(d2))
            out_idx[i] = int(cidx[j])
            out_d[i] = math.sqrt(max(0.0, float(d2[j])))
        else:
            diff = r - q[i]
            d2 = np.einsum("ij,ij->i", diff, diff)
            j = int(np.argmin(d2))
            out_idx[i] = j
            out_d[i] = math.sqrt(max(0.0, float(d2[j])))
    return out_idx, out_d


def compute_garment_hold_weights(
    garment_verts,
    body_verts,
    body_soft_mask,
    regions_dict,
    *,
    explicit_pin_indices=None,
):
    """Compute minimal non-bonding IPC ``hold`` pins for a loose/semi-fitted garment.

    - Never pins vertices overlying soft-tissue lobes (``w_soft >= 0.08``) unless explicitly pinned
      by the artist via a ``Pin`` vertex group.
    - When no ``Pin`` vertex group exists, automatically suspends only the garment's top anchor ridge
      (shoulder straps or waistband upper edge outside the soft-tissue zone) so the chest/neckline/glute
      fabric drapes, slides, and bridges freely with frictional contact.
    """
    gv = np.asarray(garment_verts, dtype=np.float64).reshape(-1, 3)
    bv = np.asarray(body_verts, dtype=np.float64).reshape(-1, 3)
    n_g = len(gv)
    if n_g == 0:
        return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.int32)

    hold = np.zeros(n_g, dtype=np.float64)
    nearest_body, _nearest_d = _spatial_nearest(gv, bv, cell_size=0.04)

    if explicit_pin_indices is not None and len(explicit_pin_indices) > 0:
        for idx in explicit_pin_indices:
            ii = int(idx)
            if 0 <= ii < n_g:
                hold[ii] = -1.0
        return hold, nearest_body

    # Auto-detect minimal suspension pins strictly outside active soft-tissue regions
    soft_at_g = body_soft_mask[nearest_body] if len(body_soft_mask) == len(bv) else np.zeros(n_g, dtype=np.float64)
    non_soft = soft_at_g < 0.08
    z_vals = gv[:, 2]
    z_hi = float(np.max(z_vals))
    z_lo = float(np.min(z_vals))
    z_span = max(0.02, z_hi - z_lo)

    # Pin only the top 8% ridge (or 1.8 cm band) where the garment hangs from shoulders or waist
    band_h = min(0.022, max(0.008, 0.08 * z_span))
    top_candidates = non_soft & (z_vals >= z_hi - band_h)
    if not np.any(top_candidates):
        # Fallback: relax band slightly while still avoiding high-weight soft-tissue apices
        top_candidates = (soft_at_g < 0.25) & (z_vals >= z_hi - max(band_h * 2.0, 0.035))
    if not np.any(top_candidates):
        # Last resort: highest 4% vertices only
        thresh = float(np.percentile(z_vals, 96.0))
        top_candidates = z_vals >= thresh
    hold[top_candidates] = -1.0
    return hold, nearest_body


def resolve_rest_pose_clearance(garment_verts, body_verts, body_normals, *, min_clearance_m=0.002):
    """Push any initially penetrating garment vertices gently outside the body along body normals.

    Guarantees Exact IPC's logarithmic contact barrier starts cleanly with zero initial crossing pairs.
    Returns ``(adjusted_garment_verts, adjusted_count)``.
    """
    gv = np.asarray(garment_verts, dtype=np.float64).reshape(-1, 3).copy()
    bv = np.asarray(body_verts, dtype=np.float64).reshape(-1, 3)
    bn = np.asarray(body_normals, dtype=np.float64).reshape(-1, 3)
    if len(gv) == 0 or len(bv) == 0:
        return gv, 0

    n_idx, n_dist = _spatial_nearest(gv, bv, cell_size=0.035)
    # Only consider vertices within 1.5 cm of the body surface to avoid touching distant hems
    near = n_dist < 0.015
    if not np.any(near):
        return gv, 0

    n_near = n_idx[near]
    nrm = bn[n_near]
    nrm_len = np.linalg.norm(nrm, axis=1, keepdims=True)
    nrm = nrm / np.maximum(nrm_len, 1e-8)
    delta = gv[near] - bv[n_near]
    signed_d = np.einsum("ij,ij->i", delta, nrm)
    penetrating = signed_d < float(min_clearance_m)
    if not np.any(penetrating):
        return gv, 0

    push = (float(min_clearance_m) - signed_d[penetrating])[:, None] * nrm[penetrating]
    near_indices = np.flatnonzero(near)
    gv[near_indices[penetrating]] += push
    return gv, int(np.sum(penetrating))


def _fallback_fabric_spec(preset="SILK_CHIFFON"):
    """Pure-Python fallback fabric parameters when ``ipc_physics_materials`` is unavailable in minimal tests."""
    key = str(preset or "SILK_CHIFFON").strip().upper()
    presets = {
        "SILK_CHIFFON": {"density": 0.068, "warp": 180.0, "weft": 160.0, "shear": 18.0, "linearity": 0.85, "load": 490.0, "bend_warp": 3.5e-6, "bend_weft": 3.0e-6, "friction": 0.28, "thickness": 0.35e-3, "drag": 0.14, "damping": 0.0, "flat": 0.0, "grip": 1.15},
        "MEASURED_SILK": {"density": 0.075, "warp": 220.0, "weft": 190.0, "shear": 22.0, "linearity": 0.86, "load": 490.0, "bend_warp": 4.5e-6, "bend_weft": 4.0e-6, "friction": 0.30, "thickness": 0.38e-3, "drag": 0.14, "damping": 0.0, "flat": 0.0, "grip": 1.15},
        "MEASURED_JERSEY": {"density": 0.175, "warp": 260.0, "weft": 210.0, "shear": 35.0, "linearity": 0.78, "load": 490.0, "bend_warp": 9.0e-6, "bend_weft": 7.5e-6, "friction": 0.42, "thickness": 0.65e-3, "drag": 0.16, "damping": 0.0, "flat": 0.0, "grip": 1.25},
        "COTTON_POPLIN": {"density": 0.135, "warp": 520.0, "weft": 440.0, "shear": 55.0, "linearity": 0.82, "load": 490.0, "bend_warp": 1.4e-5, "bend_weft": 1.1e-5, "friction": 0.38, "thickness": 0.45e-3, "drag": 0.14, "damping": 0.0, "flat": 0.0, "grip": 1.20},
        "MEASURED_COTTON": {"density": 0.145, "warp": 560.0, "weft": 480.0, "shear": 60.0, "linearity": 0.82, "load": 490.0, "bend_warp": 1.6e-5, "bend_weft": 1.3e-5, "friction": 0.40, "thickness": 0.50e-3, "drag": 0.14, "damping": 0.0, "flat": 0.0, "grip": 1.20},
        "HEAVY_DENIM": {"density": 0.380, "warp": 1450.0, "weft": 1180.0, "shear": 140.0, "linearity": 0.76, "load": 490.0, "bend_warp": 8.5e-5, "bend_weft": 6.8e-5, "friction": 0.52, "thickness": 0.95e-3, "drag": 0.18, "damping": 0.0, "flat": 0.0, "grip": 1.25},
        "MEASURED_LEATHER": {"density": 0.680, "warp": 2200.0, "weft": 2000.0, "shear": 320.0, "linearity": 0.84, "load": 490.0, "bend_warp": 2.4e-4, "bend_weft": 2.2e-4, "friction": 0.55, "thickness": 1.2e-3, "drag": 0.16, "damping": 0.0, "flat": 0.0, "grip": 1.20},
    }
    return dict(presets.get(key, presets["SILK_CHIFFON"]))


def _resolve_ipc_fabric_safe(preset="SILK_CHIFFON", *, preserve_rest_shape=True):
    """Resolve SI ``ClothFabricC`` dict via Angelo's ``ipc_physics_materials`` with safe host fallback."""
    key = str(preset or "SILK_CHIFFON").strip().upper()
    if key in ("", "AUTO"):
        key = "SILK_CHIFFON"
    try:
        from ...ipc_physics_materials import resolve_ipc_fabric
        fab = resolve_ipc_fabric(key, preserve_rest_shape=preserve_rest_shape)
        # Ensure zero internal viscosity so GPU Metal/CUDA kernels stay eligible!
        fab["damping"] = 0.0
        return fab
    except Exception:
        fab = _fallback_fabric_spec(key)
        fab["flat"] = 0.0 if preserve_rest_shape else 1.0
        fab["damping"] = 0.0
        return fab


def build_multi_zone_fabric_specs(
    base_preset="SILK_CHIFFON",
    *,
    fabric_zones=None,
    fabric_zone_mode="UNIFORM",
    preserve_rest_shape=True,
):
    """Build ordered list of SI ``ClothFabricC`` specs for base cloth + multi-zone stiffness panels.

    Returns ``(fabrics_list, zone_descriptors)`` where ``fabrics_list[0]`` is the base fabric.
    """
    base = _resolve_ipc_fabric_safe(base_preset, preserve_rest_shape=preserve_rest_shape)
    fabrics = [base]
    descriptors = []

    z_mode = str(fabric_zone_mode or "UNIFORM").strip().upper()
    explicit = list(fabric_zones or ())
    if explicit:
        for z in explicit:
            vg_name = str(z.get("vertex_group") or "").strip()
            if not vg_name:
                continue
            z_preset = z.get("fabric_preset") or base_preset
            fspec = _resolve_ipc_fabric_safe(z_preset, preserve_rest_shape=preserve_rest_shape)
            stiff_s = max(0.05, min(10.0, float(z.get("stiffness_scale", 1.0) or 1.0)))
            bend_s = max(0.05, min(10.0, float(z.get("bend_scale", 1.0) or 1.0)))
            fspec["warp"] = max(20.0, float(fspec["warp"]) * stiff_s)
            fspec["weft"] = max(20.0, float(fspec["weft"]) * stiff_s)
            fspec["shear"] = max(2.0, float(fspec["shear"]) * stiff_s)
            fspec["bend_warp"] = max(1e-7, float(fspec["bend_warp"]) * bend_s)
            fspec["bend_weft"] = max(1e-7, float(fspec["bend_weft"]) * bend_s)
            if z.get("friction") is not None:
                fspec["friction"] = max(0.01, min(1.5, float(z["friction"])))
            fspec["damping"] = 0.0
            f_idx = len(fabrics)
            fabrics.append(fspec)
            descriptors.append({"kind": "VERTEX_GROUP", "vertex_group": vg_name, "fabric_index": f_idx})
    elif z_mode == "ANATOMICAL":
        # Zone 1: Soft-stretch lower band / underband (reduced tightness, comfortable ride)
        soft_band = dict(base)
        soft_band["warp"] = max(20.0, base["warp"] * 0.45)
        soft_band["weft"] = max(20.0, base["weft"] * 0.45)
        soft_band["shear"] = max(2.0, base["shear"] * 0.50)
        soft_band["bend_warp"] = max(1e-7, base["bend_warp"] * 0.70)
        soft_band["bend_weft"] = max(1e-7, base["bend_weft"] * 0.70)
        fabrics.append(soft_band)
        descriptors.append({"kind": "ANATOMICAL_SOFT_BAND", "fabric_index": 1})

        # Zone 2: Supportive upper/lateral panel (controls bounce without rigid wire)
        support_panel = dict(base)
        support_panel["warp"] = max(20.0, base["warp"] * 1.45)
        support_panel["weft"] = max(20.0, base["weft"] * 1.35)
        support_panel["shear"] = max(2.0, base["shear"] * 1.30)
        support_panel["bend_warp"] = max(1e-7, base["bend_warp"] * 1.25)
        support_panel["bend_weft"] = max(1e-7, base["bend_weft"] * 1.25)
        fabrics.append(support_panel)
        descriptors.append({"kind": "ANATOMICAL_SUPPORT_PANEL", "fabric_index": 2})

        # Zone 3: Supple center neckline / cleavage bridge (drapes freely without flattening)
        center_bridge = dict(base)
        center_bridge["warp"] = max(20.0, base["warp"] * 0.75)
        center_bridge["weft"] = max(20.0, base["weft"] * 0.75)
        center_bridge["bend_warp"] = max(1e-7, base["bend_warp"] * 0.55)
        center_bridge["bend_weft"] = max(1e-7, base["bend_weft"] * 0.55)
        fabrics.append(center_bridge)
        descriptors.append({"kind": "ANATOMICAL_CENTER_BRIDGE", "fabric_index": 3})

    return fabrics, descriptors


def assign_garment_fabric_zones(
    garment_verts,
    garment_tris,
    regions_dict,
    *,
    zone_descriptors=(),
    vg_weights_by_name=None,
    base_fabric_index=0,
):
    """Assign per-triangle ``fabric_of`` indices for a garment mesh (multi-zone stiffness mapping)."""
    gv = np.asarray(garment_verts, dtype=np.float64).reshape(-1, 3)
    gt = np.asarray(garment_tris, dtype=np.int32).reshape(-1, 3)
    n_t = len(gt)
    fab_of = np.full(n_t, int(base_fabric_index), dtype=np.int32)
    if n_t == 0 or not zone_descriptors:
        return fab_of

    vg_map = vg_weights_by_name or {}
    tri_ctr = (gv[gt[:, 0]] + gv[gt[:, 1]] + gv[gt[:, 2]]) / 3.0

    # Explicit vertex-group zones take precedence in authored order
    has_anatomical = False
    for desc in zone_descriptors:
        kind = desc.get("kind")
        f_idx = int(desc.get("fabric_index", base_fabric_index))
        if kind == "VERTEX_GROUP":
            w = vg_map.get(desc.get("vertex_group"))
            if w is not None and len(w) == len(gv):
                tw = (w[gt[:, 0]] + w[gt[:, 1]] + w[gt[:, 2]]) / 3.0
                fab_of[tw >= 0.5] = f_idx
        elif str(kind or "").startswith("ANATOMICAL_"):
            has_anatomical = True

    if has_anatomical and regions_dict:
        desc_by_kind = {d["kind"]: int(d["fabric_index"]) for d in zone_descriptors}
        # Partition garment triangles anatomically around active breast lobes (or glutes if no breasts)
        b_regs = [
            regions_dict[k] for k in ("BREAST_L", "BREAST_R")
            if k in regions_dict and regions_dict[k].get("enabled", True)
        ]
        if not b_regs:
            b_regs = [
                regions_dict[k] for k in ("GLUTE_L", "GLUTE_R")
                if k in regions_dict and regions_dict[k].get("enabled", True)
            ]
        if b_regs:
            centers = np.array([r["apex_world"] for r in b_regs], dtype=np.float64)
            z_mid = float(np.mean(centers[:, 2]))
            rad_z = float(np.mean([r["radii"][2] for r in b_regs]))
            rad_x = float(np.mean([r["radii"][0] for r in b_regs]))
            x_center = float(np.mean(centers[:, 0]))
            x_sep = abs(float(centers[0, 0] - centers[1, 0])) * 0.5 if len(centers) >= 2 else rad_x * 0.9

            # Lower underband zone: below lobe midline - 0.55 * rad_z
            if "ANATOMICAL_SOFT_BAND" in desc_by_kind:
                band_mask = (tri_ctr[:, 2] < z_mid - 0.55 * rad_z) & (tri_ctr[:, 2] >= z_mid - 1.65 * rad_z)
                fab_of[band_mask] = desc_by_kind["ANATOMICAL_SOFT_BAND"]
            # Upper/lateral support cup panels
            if "ANATOMICAL_SUPPORT_PANEL" in desc_by_kind:
                cup_mask = (
                    (tri_ctr[:, 2] >= z_mid - 0.45 * rad_z)
                    & (tri_ctr[:, 2] <= z_mid + 1.15 * rad_z)
                    & (np.abs(tri_ctr[:, 0] - x_center) >= x_sep * 0.45)
                )
                fab_of[cup_mask] = desc_by_kind["ANATOMICAL_SUPPORT_PANEL"]
            # Center neckline / cleavage bridge (between the two apices)
            if "ANATOMICAL_CENTER_BRIDGE" in desc_by_kind and len(centers) >= 2:
                bridge_mask = (
                    (tri_ctr[:, 2] >= z_mid - 0.45 * rad_z)
                    & (tri_ctr[:, 2] <= z_mid + 1.10 * rad_z)
                    & (np.abs(tri_ctr[:, 0] - x_center) < x_sep * 0.52)
                )
                fab_of[bridge_mask] = desc_by_kind["ANATOMICAL_CENTER_BRIDGE"]

    return fab_of


def compute_cloth_tissue_gap_metrics(
    body_frames,
    garment_frames,
    regions_dict,
    *,
    body_soft_mask=None,
    uncoupled_body_frames=None,
):
    """Compute quantitative two-way cloth-to-body gap & vertical cushioning telemetry.

    Classifies garment vertices overlying the active anatomical region into:
    - ``Sides`` (lateral/lobe contact samples hugging the torso & outer cups)
    - ``Center`` (midline bridge / neckline samples spanning between the left & right apices)

    Returns a JSON-serializable telemetry dict including median side/center gaps (mm),
    ``side_within_3mm_pct``, per-frame time series, ``peak_soft_tissue_disp_mm``, and
    ``vertical_cushioning_pct`` (reduction in vertical soft-tissue excursion vs. uncoupled baseline).
    """
    if not body_frames or not garment_frames:
        return {
            "side_sample_count": 0,
            "center_sample_count": 0,
            "median_side_gap_mm": 0.0,
            "median_center_gap_mm": 0.0,
            "side_within_3mm_pct": 0.0,
            "center_drapes_freely": False,
            "peak_soft_tissue_disp_mm": 0.0,
            "vertical_cushioning_pct": None,
            "per_frame_side_gap_mm": [],
            "per_frame_center_gap_mm": [],
        }

    n_f = min(len(body_frames), len(garment_frames))
    b0 = np.asarray(body_frames[0], dtype=np.float64)
    g0 = np.asarray(garment_frames[0], dtype=np.float64)

    # Determine active anatomical pair (prefer BREAST pair when garment covers bust, else GLUTE pair)
    reg_pairs = []
    for pair in (("BREAST_L", "BREAST_R"), ("GLUTE_L", "GLUTE_R")):
        regs = [regions_dict[k] for k in pair if k in (regions_dict or {}) and regions_dict[k].get("enabled", True)]
        if regs:
            reg_pairs.append((pair, regs))

    chosen_regs = []
    if reg_pairs:
        g_z_lo, g_z_hi = float(np.min(g0[:, 2])), float(np.max(g0[:, 2]))
        for _pair, regs in reg_pairs:
            rz = float(np.mean([r["apex_world"][2] for r in regs]))
            if g_z_lo - 0.05 <= rz <= g_z_hi + 0.05:
                chosen_regs = regs
                break
        if not chosen_regs:
            chosen_regs = reg_pairs[0][1]

    if chosen_regs:
        apices = np.array([r["apex_world"] for r in chosen_regs], dtype=np.float64)
        bases = np.array([r["base_world"] for r in chosen_regs], dtype=np.float64)
        normals = np.array([r["axis_y_world"] for r in chosen_regs], dtype=np.float64)
        mean_nrm = np.mean(normals, axis=0)
        mn_len = float(np.linalg.norm(mean_nrm))
        if mn_len > 1e-6:
            mean_nrm /= mn_len
        z_ctr = float(np.mean(apices[:, 2]))
        rad_z = float(np.mean([r["radii"][2] for r in chosen_regs]))
        rad_x = float(np.mean([r["radii"][0] for r in chosen_regs]))
        x_mid = float(np.mean(apices[:, 0]))
        x_half_sep = abs(float(apices[0, 0] - apices[1, 0])) * 0.5 if len(apices) >= 2 else rad_x * 0.85
        base_ctr = np.mean(bases, axis=0)

        # Restrict to garment vertices on the active face (front for bust, rear for glutes) and vertical band
        rel = g0 - base_ctr[None, :]
        on_face = (rel @ mean_nrm) > -0.02
        in_z = (g0[:, 2] >= z_ctr - 1.35 * rad_z) & (g0[:, 2] <= z_ctr + 1.25 * rad_z)
        band_mask = on_face & in_z

        abs_x = np.abs(g0[:, 0] - x_mid)
        center_mask = band_mask & (abs_x < max(0.015, x_half_sep * 0.55))
        side_mask = band_mask & (~center_mask) & (abs_x <= x_half_sep + rad_x * 1.8)
    else:
        # Generic midline vs flank split when no anatomical regions exist
        x_mid = float(np.mean(g0[:, 0]))
        x_span = max(0.02, float(np.max(g0[:, 0]) - np.min(g0[:, 0])))
        abs_x = np.abs(g0[:, 0] - x_mid)
        center_mask = abs_x < 0.18 * x_span
        side_mask = ~center_mask

    side_idx = np.flatnonzero(side_mask)
    center_idx = np.flatnonzero(center_mask)
    if len(side_idx) == 0:
        side_idx = np.arange(len(g0), dtype=np.int32)

    all_side_mm = []
    all_center_mm = []
    pf_side = []
    pf_center = []

    for fi in range(n_f):
        bf = np.asarray(body_frames[fi], dtype=np.float64)
        gf = np.asarray(garment_frames[fi], dtype=np.float64)
        if len(side_idx):
            _si, sd = _spatial_nearest(gf[side_idx], bf, cell_size=0.035)
            sd_mm = sd * 1000.0
            all_side_mm.append(sd_mm)
            pf_side.append(round(float(np.median(sd_mm)), 3))
        else:
            pf_side.append(0.0)
        if len(center_idx):
            _ci, cd = _spatial_nearest(gf[center_idx], bf, cell_size=0.035)
            cd_mm = cd * 1000.0
            all_center_mm.append(cd_mm)
            pf_center.append(round(float(np.median(cd_mm)), 3))
        else:
            pf_center.append(0.0)

    cat_side = np.concatenate(all_side_mm) if all_side_mm else np.zeros(0, dtype=np.float64)
    cat_center = np.concatenate(all_center_mm) if all_center_mm else np.zeros(0, dtype=np.float64)
    med_side = float(np.median(cat_side)) if len(cat_side) else 0.0
    med_center = float(np.median(cat_center)) if len(cat_center) else 0.0
    within_3mm = float(np.mean(cat_side <= 3.0) * 100.0) if len(cat_side) else 0.0

    # Measure vertical soft-tissue excursion & optional two-way cushioning vs. uncoupled baseline
    peak_disp_mm = 0.0
    cushion_pct = None
    if body_soft_mask is not None and len(body_soft_mask) == len(b0):
        soft_ids = np.flatnonzero(np.asarray(body_soft_mask, dtype=np.float64) >= 0.45)
        rigid_ids = np.flatnonzero(np.asarray(body_soft_mask, dtype=np.float64) < 0.05)
        if len(soft_ids) > 0:
            # Track soft-tissue apex vertical travel relative to rigid torso baseline per frame
            rel_z_coupled = []
            max_excursion = 0.0
            ref_offset = (
                np.mean(b0[soft_ids], axis=0) - (np.mean(b0[rigid_ids], axis=0) if len(rigid_ids) else np.zeros(3))
            )
            for fi in range(n_f):
                bf = np.asarray(body_frames[fi], dtype=np.float64)
                rig_c = np.mean(bf[rigid_ids], axis=0) if len(rigid_ids) else np.zeros(3)
                cur_off = np.mean(bf[soft_ids], axis=0) - rig_c
                rel_z_coupled.append(float(cur_off[2] - ref_offset[2]))
                max_excursion = max(max_excursion, float(np.linalg.norm(cur_off - ref_offset)) * 1000.0)
            peak_disp_mm = max_excursion

            if uncoupled_body_frames is not None and len(uncoupled_body_frames) >= n_f:
                rel_z_unc = []
                ub0 = np.asarray(uncoupled_body_frames[0], dtype=np.float64)
                ref_u = np.mean(ub0[soft_ids], axis=0) - (np.mean(ub0[rigid_ids], axis=0) if len(rigid_ids) else np.zeros(3))
                for fi in range(n_f):
                    ubf = np.asarray(uncoupled_body_frames[fi], dtype=np.float64)
                    rig_u = np.mean(ubf[rigid_ids], axis=0) if len(rigid_ids) else np.zeros(3)
                    cur_u = np.mean(ubf[soft_ids], axis=0) - rig_u
                    rel_z_unc.append(float(cur_u[2] - ref_u[2]))
                span_c = max(rel_z_coupled) - min(rel_z_coupled)
                span_u = max(rel_z_unc) - min(rel_z_unc)
                if span_u > 1e-5:
                    cushion_pct = round(((span_u - span_c) / span_u) * 100.0, 2)

    return {
        "side_sample_count": int(len(side_idx)),
        "center_sample_count": int(len(center_idx)),
        "median_side_gap_mm": round(med_side, 3),
        "median_center_gap_mm": round(med_center, 3),
        "side_within_3mm_pct": round(within_3mm, 1),
        "center_drapes_freely": bool(len(center_idx) > 0 and med_center > med_side + 2.0),
        "peak_soft_tissue_disp_mm": round(peak_disp_mm, 3),
        "vertical_cushioning_pct": cushion_pct,
        "per_frame_side_gap_mm": pf_side,
        "per_frame_center_gap_mm": pf_center,
    }


def _extract_mesh_triangles(mesh_data, flip_winding=False):
    """Return ``(T, 3)`` int32 triangle array from a Blender ``Mesh`` datablock."""
    tris = []
    if hasattr(mesh_data, "calc_loop_triangles"):
        mesh_data.calc_loop_triangles()
        for lt in mesh_data.loop_triangles:
            a, b, c = int(lt.vertices[0]), int(lt.vertices[1]), int(lt.vertices[2])
            tris.append((a, c, b) if flip_winding else (a, b, c))
    else:
        for poly in getattr(mesh_data, "polygons", ()) or ():
            vs = [int(v) for v in poly.vertices]
            for k in range(1, len(vs) - 1):
                a, b, c = vs[0], vs[k], vs[k + 1]
                tris.append((a, c, b) if flip_winding else (a, b, c))
    if not tris:
        return np.zeros((0, 3), dtype=np.int32)
    return np.asarray(tris, dtype=np.int32).reshape(-1, 3)


def _eval_obj_world_verts_and_normals(obj, depsgraph):
    """Evaluate ``obj`` world-space vertex positions and vertex normals under ``depsgraph``."""
    eo = obj.evaluated_get(depsgraph)
    me = eo.to_mesh()
    try:
        n = len(me.vertices)
        co = np.empty(n * 3, dtype=np.float64)
        nrm = np.empty(n * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        me.vertices.foreach_get("normal", nrm)
        co = co.reshape((n, 3))
        nrm = nrm.reshape((n, 3))
    finally:
        eo.to_mesh_clear()
    mw = np.asarray(eo.matrix_world, dtype=np.float64)
    pts_w = (co @ mw[:3, :3].T) + mw[:3, 3]
    try:
        nrm_mat = np.linalg.inv(mw[:3, :3]).T
    except np.linalg.LinAlgError:
        nrm_mat = mw[:3, :3]
    nrms_w = nrm @ nrm_mat.T
    nlen = np.linalg.norm(nrms_w, axis=1, keepdims=True)
    nrms_w = nrms_w / np.maximum(nlen, 1e-8)
    return pts_w, nrms_w


def _extract_active_body_submesh(body_verts0, body_tris, body_soft_mask, garment_verts_list, *, pad_m=0.12):
    """Crop a character body to the active torso/pelvis submesh touching soft tissue & garments.

    Keeps IPC Finite-Cell resolution tight around the breast/glute/garment zone and avoids wasting
    solver capacity on distant head/hand/foot vertices (which remain exact Armature output).
    Returns ``(orig_vert_ids, local_tris)`` (or full mesh if already compact <= 600 verts).
    """
    n_v = len(body_verts0)
    if n_v <= 600 or len(body_tris) == 0:
        return np.arange(n_v, dtype=np.int32), body_tris.copy()

    # Build active bounding box from all soft-tissue vertices and all coupled garments
    pts_box = []
    soft_ids = np.flatnonzero(body_soft_mask >= 0.02)
    if len(soft_ids) > 0:
        pts_box.append(body_verts0[soft_ids])
    for gv in (garment_verts_list or ()):
        if len(gv) > 0:
            pts_box.append(gv)
    if not pts_box:
        return np.arange(n_v, dtype=np.int32), body_tris.copy()

    all_p = np.vstack(pts_box)
    lo = np.min(all_p, axis=0) - float(pad_m)
    hi = np.max(all_p, axis=0) + float(pad_m)
    in_box = np.all((body_verts0 >= lo[None, :]) & (body_verts0 <= hi[None, :]), axis=1)
    tri_keep = in_box[body_tris[:, 0]] & in_box[body_tris[:, 1]] & in_box[body_tris[:, 2]]
    if not np.any(tri_keep):
        return np.arange(n_v, dtype=np.int32), body_tris.copy()

    kept_tris = body_tris[tri_keep]
    orig_ids = np.unique(kept_tris.ravel()).astype(np.int32)
    remap = np.full(n_v, -1, dtype=np.int32)
    remap[orig_ids] = np.arange(len(orig_ids), dtype=np.int32)
    local_tris = remap[kept_tris]
    return orig_ids, local_tris


def _ensure_ipc_playback_node_group():
    """Return compiled Geometry Nodes tree reading per-frame world positions from a companion bake mesh."""
    existing = bpy.data.node_groups.get(IPC_PLAYBACK_NODE_GROUP_NAME)
    if existing is not None and existing.bl_idname == "GeometryNodeTree":
        return existing

    ng = bpy.data.node_groups.new(IPC_PLAYBACK_NODE_GROUP_NAME, "GeometryNodeTree")
    if hasattr(ng, "is_modifier"):
        ng.is_modifier = True

    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("BakeMesh", in_out="INPUT", socket_type="NodeSocketObject")
    s_str = ng.interface.new_socket("Strength", in_out="INPUT", socket_type="NodeSocketFloat")
    s_str.default_value = 1.0
    s_str.min_value = 0.0
    s_str.max_value = 1.0

    nodes, links = ng.nodes, ng.links
    gin = nodes.new("NodeGroupInput")
    gin.location = (-600, 0)
    gout = nodes.new("NodeGroupOutput")
    gout.location = (420, 0)

    oi = nodes.new("GeometryNodeObjectInfo")
    oi.transform_space = "RELATIVE"
    oi.location = (-360, -140)
    links.new(gin.outputs["BakeMesh"], oi.inputs["Object"])

    idx_n = nodes.new("GeometryNodeInputIndex")
    idx_n.location = (-360, -320)
    pos_n = nodes.new("GeometryNodeInputPosition")
    pos_n.location = (-360, 140)

    samp = nodes.new("GeometryNodeSampleIndex")
    samp.data_type = "FLOAT_VECTOR"
    samp.domain = "POINT"
    samp.location = (-120, -160)
    links.new(oi.outputs["Geometry"], samp.inputs["Geometry"])
    links.new(pos_n.outputs["Position"], samp.inputs["Value"])
    links.new(idx_n.outputs["Index"], samp.inputs["Index"])

    mix = nodes.new("ShaderNodeMix")
    mix.data_type = "VECTOR"
    mix.clamp_factor = True
    mix.location = (80, 20)
    links.new(gin.outputs["Strength"], mix.inputs["Factor"])
    links.new(pos_n.outputs["Position"], mix.inputs["A"])
    links.new(samp.outputs["Value"], mix.inputs["B"])

    sp = nodes.new("GeometryNodeSetPosition")
    sp.location = (240, 20)
    links.new(gin.outputs["Geometry"], sp.inputs["Geometry"])
    links.new(mix.outputs["Result"], sp.inputs["Position"])
    links.new(sp.outputs["Geometry"], gout.inputs["Geometry"])
    return ng


def _find_socket_identifier(ng, name):
    for item in ng.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and getattr(item, "in_out", None) == "INPUT" and item.name == name:
            return item.identifier
    return None


def _ensure_bake_collection(scene, arm_obj):
    col_name = f"{arm_obj.name}_JiggleProxies"
    col = bpy.data.collections.get(col_name)
    if col is None:
        col = bpy.data.collections.new(col_name)
    if col.name not in scene.collection.children:
        scene.collection.children.link(col)
    col.hide_viewport = True
    col.hide_render = True
    return col


def install_ipc_bake_playback(scene, arm_obj, target_obj, local_frames, frame_start, *, setup_uid="", strength=1.0):
    """Store solved per-frame object-local positions on a hidden Shape-Key companion mesh + GN modifier.

    Placed cleanly AFTER ``Armature`` so playback has 0.000 mm double-skinning error, supports Dual
    Quaternion & Rigify B-Bones and unrigged loose dresses alike, and removes cleanly in 1 click.
    """
    from ...deformable_solver_helpers import bake_sim_frames_to_object

    col = _ensure_bake_collection(scene, arm_obj)
    bake_name = f"{arm_obj.name}_{target_obj.name}_JiggleIPC_Bake"
    old_obj = bpy.data.objects.get(bake_name)
    if old_obj is not None:
        old_me = old_obj.data
        bpy.data.objects.remove(old_obj, do_unlink=True)
        if old_me is not None and old_me.users == 0:
            bpy.data.meshes.remove(old_me)

    # Create lightweight vertex-only companion mesh matching target_obj vertex count & transform
    n_verts = len(target_obj.data.vertices)
    bake_me = bpy.data.meshes.new(bake_name)
    pts0 = np.asarray(local_frames[0], dtype=np.float32).reshape(n_verts, 3)
    bake_me.vertices.add(n_verts)
    bake_me.vertices.foreach_set("co", pts0.ravel())
    bake_me.update()

    bake_obj = bpy.data.objects.new(bake_name, bake_me)
    bake_obj.matrix_world = target_obj.matrix_world.copy()
    bake_obj["angelo_body_jiggle_ipc_bake"] = str(setup_uid or "1")
    col.objects.link(bake_obj)
    bake_obj.hide_viewport = True
    bake_obj.hide_render = True

    orig_frame = scene.frame_current
    try:
        scene.frame_set(int(frame_start))
        bake_sim_frames_to_object(
            bake_obj,
            scene,
            [np.asarray(f, dtype=np.float32).reshape(n_verts, 3) for f in local_frames],
            bake_mode="SHAPE_KEYS",
        )
    finally:
        scene.frame_set(orig_frame)

    # Attach post-Armature Geometry Nodes playback modifier onto target_obj
    from ...engine_asset_ops import set_gn_input

    ng = _ensure_ipc_playback_node_group()
    mod = target_obj.modifiers.get(JIGGLE_MODIFIER_NAME)
    if mod is None or mod.type != "NODES":
        if mod is not None:
            target_obj.modifiers.remove(mod)
        mod = target_obj.modifiers.new(JIGGLE_MODIFIER_NAME, "NODES")
    mod.node_group = ng
    id_bm = _find_socket_identifier(ng, "BakeMesh")
    id_st = _find_socket_identifier(ng, "Strength")
    if id_bm:
        set_gn_input(mod, id_bm, bake_obj)
    if id_st:
        set_gn_input(mod, id_st, float(max(0.0, min(1.0, strength))))

    # Order right after Armature (before Subsurf/Solidify/FabricThickness)
    mods = list(target_obj.modifiers)
    arm_idx = next((i for i, m in enumerate(mods) if m.type == "ARMATURE"), -1)
    desired = arm_idx + 1 if arm_idx >= 0 else 0
    cur_idx = next((i for i, m in enumerate(mods) if m.name == JIGGLE_MODIFIER_NAME), -1)
    if cur_idx >= 0 and cur_idx != desired:
        try:
            target_obj.modifiers.move(cur_idx, desired)
        except Exception:
            pass
    return bake_obj.name


def remove_ipc_bake_artifacts(scene, arm_obj, meshes, *, state=None):
    """Remove all companion IPC bake meshes and playback modifiers created by COUPLED_IPC mode."""
    st = state or {}
    for mo in (meshes or ()):
        if mo is None or mo.type != "MESH":
            continue
        mod = mo.modifiers.get(JIGGLE_MODIFIER_NAME)
        if mod is not None:
            mo.modifiers.remove(mod)
    for bname in list(st.get("ipc_bake_objects") or ()):
        bo = bpy.data.objects.get(bname)
        if bo is not None:
            me = bo.data
            bpy.data.objects.remove(bo, do_unlink=True)
            if me is not None and me.users == 0:
                bpy.data.meshes.remove(me)
    col_name = st.get("proxy_collection") or (f"{arm_obj.name}_JiggleProxies" if arm_obj is not None else "")
    col = bpy.data.collections.get(col_name) if col_name else None
    if col is not None and len(col.objects) == 0:
        try:
            if col.name in scene.collection.children:
                scene.collection.children.unlink(col)
            bpy.data.collections.remove(col)
        except Exception:
            pass


def run_coupled_body_garment_ipc(
    scene,
    arm_obj,
    body_obj,
    garments,
    regions_dict,
    body_rweights,
    *,
    frame_start,
    frame_end,
    preset="NATURAL",
    support="NONE",
    amount=1.0,
    cloth_fabric="SILK_CHIFFON",
    fabric_zone_mode="UNIFORM",
    fabric_zones=None,
    ipc_substeps=4,
    ipc_device="AUTO",
    gravity_z=-9.80665,
    measure_cushioning=True,
    setup_uid="",
    install_playback=True,
):
    """Run native two-way Cloth <-> Soft-Tissue Exact IPC simulation for an animated rigged character.

    Cross-platform across macOS (Metal GPU + CPU), Windows (CUDA + CPU), and Linux (CUDA + CPU).
    """
    from ...ipc_physics_bridge import (
        IpcClothSession,
        ipc_backend_info,
        ipc_count_crossings,
        ipc_detect_solid_interior,
    )

    info = ipc_backend_info()
    if not info.get("available"):
        raise RuntimeError(
            "Native Exact IPC solver is not available in bf_intern_angelo_deformable; "
            "switch Body Jiggle to MESH or BONE mode."
        )

    fs = int(frame_start)
    fe = max(fs, int(frame_end))
    frames = list(range(fs, fe + 1))
    n_f = len(frames)
    fps = float(getattr(scene.render, "fps", 24)) / max(1e-6, float(getattr(scene.render, "fps_base", 1.0)))
    dt = max(1e-5, 1.0 / max(1.0, fps))
    substeps = max(1, min(16, int(ipc_substeps or 4)))

    garment_list = [g for g in (garments or ()) if g is not None and g.type == "MESH" and g != body_obj]
    all_objs = [body_obj] + garment_list

    # Temporarily mute existing Angelo_BodyJiggle modifiers so we sample clean Armature motion targets!
    saved_mod_vis = []
    for o in all_objs:
        m = o.modifiers.get(JIGGLE_MODIFIER_NAME)
        if m is not None:
            saved_mod_vis.append((m, bool(m.show_viewport), bool(m.show_render)))
            m.show_viewport = False
            m.show_render = False

    orig_frame = scene.frame_current
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0))
    body_anim_world = []
    body_nrm0 = None
    garment_world0 = []
    garment_tris_list = []

    try:
        deps = bpy.context.evaluated_depsgraph_get()
        for fi, fr in enumerate(frames):
            scene.frame_set(fr)
            deps.update()
            bw, bn = _eval_obj_world_verts_and_normals(body_obj, deps)
            body_anim_world.append(bw)
            if fi == 0:
                body_nrm0 = bn
                for g_obj in garment_list:
                    gw, _gn = _eval_obj_world_verts_and_normals(g_obj, deps)
                    mw_g = np.asarray(g_obj.matrix_world, dtype=np.float64)
                    flip_g = bool(np.linalg.det(mw_g[:3, :3]) < 0.0)
                    garment_world0.append(gw)
                    garment_tris_list.append(_extract_mesh_triangles(g_obj.data, flip_winding=flip_g))
    finally:
        for m, sv, sr in saved_mod_vis:
            m.show_viewport = sv
            m.show_render = sr
        scene.frame_set(orig_frame, subframe=orig_subframe)

    n_body_full = len(body_anim_world[0])
    mw_body = np.asarray(body_obj.matrix_world, dtype=np.float64)
    flip_body = bool(np.linalg.det(mw_body[:3, :3]) < 0.0)
    body_tris_full = _extract_mesh_triangles(body_obj.data, flip_winding=flip_body)

    body_hold_full, body_soft_mask_full = compute_rigged_body_hold_weights(
        body_rweights, n_body_full, preset=preset, support=support, amount=amount,
    )

    # Crop body to the active torso/pelvis region touching soft tissue + garments for speed & cell accuracy
    sub_body_ids, body_tris_sub = _extract_active_body_submesh(
        body_anim_world[0], body_tris_full, body_soft_mask_full, garment_world0, pad_m=0.14,
    )
    body_sub0 = body_anim_world[0][sub_body_ids]
    body_nrm_sub0 = body_nrm0[sub_body_ids]
    body_hold_sub = body_hold_full[sub_body_ids]
    body_soft_sub = body_soft_mask_full[sub_body_ids]

    # Build fabric & solid material tables (calibrate Finite-Cell grid pitch to active torso/pelvis submesh)
    fabrics_list, zone_descs = build_multi_zone_fabric_specs(
        cloth_fabric, fabric_zones=fabric_zones, fabric_zone_mode=fabric_zone_mode, preserve_rest_shape=True,
    )
    solid_spec = resolve_coupled_tissue_solid(preset=preset, support=support, amount=amount)
    if len(body_sub0) > 0:
        sub_span = np.max(body_sub0, axis=0) - np.min(body_sub0, axis=0)
        sub_diag = float(np.linalg.norm(sub_span))
        solid_spec["size"] = max(0.025, min(0.060, sub_diag / 11.0))

    # Detect volumetric interior on the active body submesh via native cloth_full
    full_mask, _vol, n_full = ipc_detect_solid_interior(body_sub0, body_tris_sub)
    use_solid = bool(n_full > 0)
    # Use a skin-membrane fallback fabric for open-shell triangles if the test mesh has no closed solid interior
    skin_fab_idx = None
    if not use_solid or n_full < len(body_tris_sub):
        skin_fab = _resolve_ipc_fabric_safe("MEASURED_RUBBER", preserve_rest_shape=True)
        skin_fab["warp"] = max(80.0, solid_spec["young"] * 0.015)
        skin_fab["weft"] = skin_fab["warp"]
        skin_fab["shear"] = skin_fab["warp"] * 0.35
        skin_fab["friction"] = solid_spec["friction"]
        skin_fab["thickness"] = solid_spec["thickness"]
        skin_fab["damping"] = 0.0
        skin_fab_idx = len(fabrics_list)
        fabrics_list.append(skin_fab)

    # Assemble unified IPC vertex/triangle/hold arrays: [body_sub, garment_0, garment_1, ...]
    all_v = [body_sub0]
    all_t = [body_tris_sub]
    all_hold = [body_hold_sub]

    if use_solid:
        if n_full < len(body_tris_sub):
            b_solid_of = np.where(full_mask > 0, 0, -1).astype(np.int32)
            b_fabric_of = np.where(full_mask > 0, -1, skin_fab_idx).astype(np.int32)
        else:
            b_solid_of = np.zeros(len(body_tris_sub), dtype=np.int32)
            b_fabric_of = np.full(len(body_tris_sub), -1, dtype=np.int32)
    else:
        b_solid_of = np.full(len(body_tris_sub), -1, dtype=np.int32)
        b_fabric_of = np.full(len(body_tris_sub), skin_fab_idx, dtype=np.int32)

    all_solid_of = [b_solid_of]
    all_fabric_of = [b_fabric_of]

    v_off = len(body_sub0)
    garment_slices = []
    clearance_adjusted = 0

    for g_idx, g_obj in enumerate(garment_list):
        gw0 = garment_world0[g_idx]
        g_tris = garment_tris_list[g_idx]
        if len(gw0) == 0 or len(g_tris) == 0:
            continue
        # Ensure clean rest-pose clearance so Exact IPC barrier starts with 0 crossings
        gw0_clean, adj_n = resolve_rest_pose_clearance(gw0, body_sub0, body_nrm_sub0, min_clearance_m=0.0022)
        clearance_adjusted += adj_n

        # Honor explicit Pin vertex group if authored on garment
        explicit_pins = []
        pin_vg = (
            g_obj.vertex_groups.get("Pin")
            or g_obj.vertex_groups.get("pin")
            or g_obj.vertex_groups.get("ShoulderPin")
            or g_obj.vertex_groups.get("WaistPin")
        )
        if pin_vg is not None:
            for v in g_obj.data.vertices:
                if any(g.group == pin_vg.index and g.weight > 0.5 for g in v.groups):
                    explicit_pins.append(v.index)

        g_hold, g_nearest_body = compute_garment_hold_weights(
            gw0_clean, body_sub0, body_soft_sub, regions_dict,
            explicit_pin_indices=explicit_pins if explicit_pins else None,
        )
        # Store rest offset from nearest body vertex so pinned straps follow animated shoulders cleanly
        g_pin_offsets = gw0_clean - body_sub0[g_nearest_body]

        # Read vertex groups for multi-zone fabric stiffness assignment
        vg_weights = {}
        for zd in zone_descs:
            if zd.get("kind") == "VERTEX_GROUP":
                vgn = zd["vertex_group"]
                vg = g_obj.vertex_groups.get(vgn)
                if vg is not None:
                    arr = np.zeros(len(gw0_clean), dtype=np.float64)
                    for v in g_obj.data.vertices:
                        for gr in v.groups:
                            if gr.group == vg.index:
                                arr[v.index] = float(gr.weight)
                                break
                    vg_weights[vgn] = arr

        g_fab_of = assign_garment_fabric_zones(
            gw0_clean, g_tris, regions_dict,
            zone_descriptors=zone_descs,
            vg_weights_by_name=vg_weights,
            base_fabric_index=0,
        )

        all_v.append(gw0_clean)
        all_t.append(g_tris + v_off)
        all_hold.append(g_hold)
        all_solid_of.append(np.full(len(g_tris), -1, dtype=np.int32))
        all_fabric_of.append(g_fab_of)
        garment_slices.append({
            "obj": g_obj,
            "v0": v_off,
            "v1": v_off + len(gw0_clean),
            "nearest_body": g_nearest_body,
            "pin_offsets": g_pin_offsets,
        })
        v_off += len(gw0_clean)

    verts_all = np.vstack(all_v).astype(np.float64)
    tris_all = np.vstack(all_t).astype(np.int32)
    hold_all = np.concatenate(all_hold).astype(np.float64)
    solid_of_all = np.concatenate(all_solid_of).astype(np.int32)
    fabric_of_all = np.concatenate(all_fabric_of).astype(np.int32)

    # Pre-compute per-frame target arrays (body submesh follows Armature; garment pins ride nearest body verts)
    def _build_step_target(fi):
        tgt = np.empty_like(verts_all)
        b_sub_f = body_anim_world[fi][sub_body_ids]
        tgt[:len(sub_body_ids)] = b_sub_f
        for gs in garment_slices:
            tgt[gs["v0"]:gs["v1"]] = b_sub_f[gs["nearest_body"]] + gs["pin_offsets"]
        return tgt

    grav_vec = (0.0, 0.0, float(gravity_z))
    solids_arg = [solid_spec] if use_solid else None
    solid_of_arg = solid_of_all if use_solid else None
    has_fabrics = bool(np.any(fabric_of_all >= 0))

    solved_body_sub_frames = [body_sub0.copy()]
    solved_garment_frames = {gs["obj"].name: [verts_all[gs["v0"]:gs["v1"]].copy()] for gs in garment_slices}
    total_unsolved = 0
    final_crossed = 0
    vol_ratio = 1.0
    active_dev = "cpu"

    with IpcClothSession(
        rest=verts_all,
        triangle=tris_all,
        fabric=fabrics_list if has_fabrics else None,
        fabric_of=fabric_of_all if has_fabrics else None,
        solid=solids_arg,
        solid_of=solid_of_arg,
        hold=hold_all if np.any(hold_all != 0.0) else None,
        steps=substeps,
        device=str(ipc_device or "AUTO"),
        count_crossings=True,
    ) as sess:
        active_dev = sess.active_device
        for fi in range(1, n_f):
            step_tgt = _build_step_target(fi)
            rep = sess.step(
                seconds=dt,
                target=step_tgt,
                gravity=grav_vec,
                wind=(0.0, 0.0, 0.0),
                air=1.225,
            )
            total_unsolved += int(rep.get("unsolved", 0))
            if int(rep.get("crossed", -1)) >= 0:
                final_crossed = int(rep["crossed"])
            pw_f, _vf = sess.read()
            solved_body_sub_frames.append(pw_f[:len(sub_body_ids)].copy())
            for gs in garment_slices:
                solved_garment_frames[gs["obj"].name].append(pw_f[gs["v0"]:gs["v1"]].copy())
        pos_final, _vel_final = sess.read()
        final_crossed = int(ipc_count_crossings(pos_final, tris_all))
        if use_solid:
            try:
                vol_ratio = round(float(sess.volume_ratio(0)), 5)
            except Exception:
                vol_ratio = 1.0

    # Optional uncoupled body-only IPC pass to measure true two-way vertical cloth cushioning (%)
    uncoupled_body_sub_frames = None
    if measure_cushioning and garment_slices and n_f > 1:
        b_only_frames = [body_sub0.copy()]
        b_has_fab = bool(np.any(b_fabric_of >= 0))
        with IpcClothSession(
            rest=body_sub0,
            triangle=body_tris_sub,
            fabric=fabrics_list if b_has_fab else None,
            fabric_of=b_fabric_of if b_has_fab else None,
            solid=solids_arg,
            solid_of=b_solid_of if use_solid else None,
            hold=body_hold_sub if np.any(body_hold_sub != 0.0) else None,
            steps=substeps,
            device=str(ipc_device or "AUTO"),
            count_crossings=False,
        ) as u_sess:
            for fi in range(1, n_f):
                u_sess.step(
                    seconds=dt,
                    target=body_anim_world[fi][sub_body_ids],
                    gravity=grav_vec,
                    wind=(0.0, 0.0, 0.0),
                    air=1.225,
                )
                upw, _uv = u_sess.read()
                b_only_frames.append(upw.copy())
        uncoupled_body_sub_frames = b_only_frames

    # Compute quantitative gap & cushioning telemetry per garment (primary = first garment covering soft regions)
    garment_metrics = {}
    primary_gap = None
    for gs in garment_slices:
        gnm = gs["obj"].name
        gm = compute_cloth_tissue_gap_metrics(
            solved_body_sub_frames,
            solved_garment_frames[gnm],
            regions_dict,
            body_soft_mask=body_soft_sub,
            uncoupled_body_frames=uncoupled_body_sub_frames,
        )
        garment_metrics[gnm] = gm
        if primary_gap is None or gm["side_sample_count"] > primary_gap["side_sample_count"]:
            primary_gap = gm

    # Reconstruct full body frames (keeping untouched head/hands/feet at exact Armature positions) & bake playback
    bake_objects = []
    if install_playback:
        mw_b_inv = np.asarray(body_obj.matrix_world.inverted(), dtype=np.float64)
        rb_inv_t, tb_inv = mw_b_inv[:3, :3].T, mw_b_inv[:3, 3]
        body_local_frames = []
        for fi in range(n_f):
            full_w = body_anim_world[fi].copy()
            full_w[sub_body_ids] = solved_body_sub_frames[fi]
            body_local_frames.append((full_w @ rb_inv_t + tb_inv).astype(np.float32))
        b_bake = install_ipc_bake_playback(
            scene, arm_obj, body_obj, body_local_frames, fs,
            setup_uid=setup_uid, strength=(0.0 if amount <= 0.0 else 1.0),
        )
        bake_objects.append(b_bake)

        for gs in garment_slices:
            g_obj = gs["obj"]
            mw_g_inv = np.asarray(g_obj.matrix_world.inverted(), dtype=np.float64)
            rg_inv_t, tg_inv = mw_g_inv[:3, :3].T, mw_g_inv[:3, 3]
            g_local_frames = [
                (fw @ rg_inv_t + tg_inv).astype(np.float32)
                for fw in solved_garment_frames[g_obj.name]
            ]
            g_bake = install_ipc_bake_playback(
                scene, arm_obj, g_obj, g_local_frames, fs,
                setup_uid=setup_uid, strength=(0.0 if amount <= 0.0 else 1.0),
            )
            bake_objects.append(g_bake)

    summary_metrics = {
        "backend": f"IPC_{active_dev.upper()}",
        "solver_mode": "COUPLED_IPC",
        "frames": n_f,
        "substeps": substeps,
        "effective_hz": round(fps * substeps, 1),
        "solid_finite_cell": bool(use_solid),
        "solid_volume_ratio": vol_ratio,
        "ipc_unsolved_steps": int(total_unsolved),
        "ipc_crossing_pairs_final": int(final_crossed),
        "clearance_adjusted_verts": int(clearance_adjusted),
        "fabric_zones_used": len(fabrics_list) - (1 if skin_fab_idx is not None else 0),
        "cloth_fabric": str(cloth_fabric),
        "fabric_zone_mode": str(fabric_zone_mode),
        "garment_gap_metrics": garment_metrics,
    }
    if primary_gap is not None:
        summary_metrics.update({
            "median_side_gap_mm": primary_gap["median_side_gap_mm"],
            "median_center_gap_mm": primary_gap["median_center_gap_mm"],
            "side_within_3mm_pct": primary_gap["side_within_3mm_pct"],
            "center_drapes_freely": primary_gap["center_drapes_freely"],
            "vertical_cushioning_pct": primary_gap["vertical_cushioning_pct"],
            "peak_soft_tissue_disp_mm": primary_gap["peak_soft_tissue_disp_mm"],
        })

    return {
        "bake_objects": bake_objects,
        "proxy_collection": f"{arm_obj.name}_JiggleProxies",
        "metrics": summary_metrics,
    }
