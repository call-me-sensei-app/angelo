# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo Foliage Studio specification, palette schema, and pure math (no Blender dependency).

Unifies Angelo's hybrid procedural+painted Scatter, Unreal Engine's Foliage Mode (6 core tools,
Z-offset sink, erase-to-target-density, per-species placement rules, single/fill/select/reapply),
and BRUSHWOOD's multi-species visual palette + mix percentages.
"""

import json
import math

import numpy as np

from . import scatter_spec
from .ui_text import n_

TOOLS = ("PAINT", "ERASE", "SINGLE", "FILL", "SELECT", "REAPPLY")
TOOL_ITEMS = (
    ("PAINT", n_("Paint"), n_("Paint checked species onto surfaces with collision spacing")),
    ("ERASE", n_("Erase"), n_("Remove painted instances, or thin down to target density")),
    ("SINGLE", n_("Single"), n_("Stamp one hero plant with live rotation and scale")),
    ("FILL", n_("Fill"), n_("Fill a surface or terrain mask with the checked species mix")),
    ("SELECT", n_("Select"), n_("Pick or lasso individual painted instances to move, rotate, scale or delete")),
    ("REAPPLY", n_("Reapply"), n_("Adjust scale, alignment, Z-offset or clump spacing on existing instances")),
)

SURFACE_FILTERS = (
    ("ALL_VISIBLE", n_("All Visible"), n_("Paint onto any visible mesh in the 3D view")),
    ("ACTIVE_ONLY", n_("Surface Only"), n_("Paint only onto the foliage system's primary surface")),
)

LAYER_GROUPS = (
    ("TREES", n_("Trees"), n_("Placed first; keeps shrubs and flowers clear")),
    ("SHRUBS", n_("Shrubs"), n_("Avoids trees; keeps ground cover clear")),
    ("GROUND", n_("Flowers & Grass"), n_("Fills spaces around trees and shrubs")),
)
GROUP_ORDER = {"TREES": 0, "SHRUBS": 1, "GROUND": 2}

PALETTE_PROPERTY = "angelo_foliage_palette"
MAX_SPECIES = scatter_spec.MAX_LAYERS
DEFAULT_SPECIES = {
    "name": "Plant",
    "objects": [],
    "asset_weights": [],
    "enabled": True,
    "mix_weight": 1.0,
    "density": 2.0,
    "spacing": 0.85,
    "scale_min": 0.8,
    "scale_max": 1.2,
    "z_offset": -0.02,
    "align": 0.35,
    "yaw": True,
    "tilt": 8.0,
    "slope_min": 0.0,
    "slope_max": 45.0,
    "use_height": False,
    "height_min": -1000.0,
    "height_max": 1000.0,
    "wind": 0.85,
    "group": "GROUND",
    "seed": 0,
    "asset_path": "",
}


def clamp_float(value, low, high, default):
    try:
        num = float(value)
    except (TypeError, ValueError):
        return float(default)
    if not math.isfinite(num):
        return float(default)
    return min(max(num, float(low)), float(high))


def normalize_species(raw, fallback_index=0):
    """Validate and fill defaults for one palette species dict."""
    src = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULT_SPECIES)
    name = str(src.get("name") or f"Plant {fallback_index + 1}").strip()[:64]  # i18n: fallback layer name
    out["name"] = name or f"Plant {fallback_index + 1}"  # i18n: fallback layer name
    objs = src.get("objects") or []
    if isinstance(objs, str):
        objs = [objs]
    out["objects"] = [str(o) for o in objs if isinstance(o, str) and o][:scatter_spec.MAX_ASSETS]
    raw_w = src.get("asset_weights") or []
    weights = []
    for i in range(len(out["objects"])):
        w = raw_w[i] if i < len(raw_w) else 1.0
        weights.append(clamp_float(w, 1e-4, 1e3, 1.0))
    out["asset_weights"] = weights
    out["enabled"] = bool(src.get("enabled", True))
    out["mix_weight"] = clamp_float(src.get("mix_weight", 1.0), 0.01, 100.0, 1.0)
    out["density"] = clamp_float(src.get("density", 2.0), 0.01, scatter_spec.MAX_DENSITY, 2.0)
    out["spacing"] = clamp_float(src.get("spacing", 0.85), 0.0, scatter_spec.MAX_SPACING, 0.85)
    s_min = clamp_float(src.get("scale_min", 0.8), 0.01, 100.0, 0.8)
    s_max = clamp_float(src.get("scale_max", 1.2), 0.01, 100.0, 1.2)
    out["scale_min"], out["scale_max"] = min(s_min, s_max), max(s_min, s_max)
    out["z_offset"] = clamp_float(src.get("z_offset", -0.02), -10.0, 10.0, -0.02)
    out["align"] = clamp_float(src.get("align", 0.35), 0.0, 1.0, 0.35)
    out["yaw"] = bool(src.get("yaw", True))
    out["tilt"] = clamp_float(src.get("tilt", 8.0), 0.0, 45.0, 8.0)
    sl_min = clamp_float(src.get("slope_min", 0.0), 0.0, 180.0, 0.0)
    sl_max = clamp_float(src.get("slope_max", 45.0), 0.0, 180.0, 45.0)
    out["slope_min"], out["slope_max"] = min(sl_min, sl_max), max(sl_min, sl_max)
    out["use_height"] = bool(src.get("use_height", False))
    h_min = clamp_float(src.get("height_min", -1000.0), -1e6, 1e6, -1000.0)
    h_max = clamp_float(src.get("height_max", 1000.0), -1e6, 1e6, 1000.0)
    out["height_min"], out["height_max"] = min(h_min, h_max), max(h_min, h_max)
    out["wind"] = clamp_float(src.get("wind", 0.85), 0.0, 1.0, 0.85)
    group = str(src.get("group", "GROUND")).upper()
    out["group"] = group if group in GROUP_ORDER else "GROUND"
    seed = src.get("seed", fallback_index * 7 + 1)
    if isinstance(seed, int) and not isinstance(seed, bool):
        out["seed"] = int(seed) % scatter_spec.SEED_RANGE
    elif isinstance(seed, float) and math.isfinite(seed):
        out["seed"] = int(round(seed)) % scatter_spec.SEED_RANGE
    else:
        out["seed"] = (fallback_index * 7 + 1) % scatter_spec.SEED_RANGE
    out["asset_path"] = str(src.get("asset_path", ""))[:512]
    return out


def unique_species_name(existing_names, base_name):
    """Return a case-insensitively unique layer name within 64 chars."""
    clean = (base_name or "Plant").strip()[:56] or "Plant"  # i18n: fallback layer name
    taken = {n.lower() for n in existing_names}
    if clean.lower() not in taken:
        return clean
    index = 2
    while f"{clean} {index}".lower() in taken:
        index += 1
    return f"{clean} {index}"[:64]


def resolve_species_index(palette, species=None, index=-1):
    """Resolve a species by name (case-insensitive) or integer index; returns -1 when not found."""
    if not palette:
        return -1
    if isinstance(species, int) and not isinstance(species, bool):
        return species if 0 <= species < len(palette) else -1
    if species is not None and str(species).strip():
        target = str(species).strip().lower()
        for i, sp in enumerate(palette):
            if str(sp.get("name", "")).strip().lower() == target:
                return i
        return -1
    if 0 <= int(index) < len(palette):
        return int(index)
    return -1


def sort_palette_by_group(palette):
    """Stably order species by ``GROUP_ORDER`` (TREES -> SHRUBS -> GROUND); return ``(sorted_list, old_to_new)``."""
    indexed = list(enumerate(palette))
    indexed.sort(key=lambda item: (GROUP_ORDER.get(item[1].get("group", "GROUND"), 2), item[0]))
    sorted_list = [item[1] for item in indexed]
    old_to_new = {old_idx: new_idx for new_idx, (old_idx, _sp) in enumerate(indexed)}
    return sorted_list, old_to_new


def species_from_scatter_layers(layers):
    """Convert existing ``angelo_scatter_layers`` JSON dicts into Foliage Palette species dicts."""
    out = []
    for idx, layer in enumerate(layers or ()):
        transform = layer.get("transform", {})
        scale = transform.get("scale", [0.8, 1.2])
        rules = layer.get("rules", {})
        slope = rules.get("slope", {})
        height = rules.get("height", {})
        objects, weights = [], []
        for a in layer.get("assets", ()):
            nm = a.get("object") or a.get("object_name")
            if nm:
                objects.append(nm)
                weights.append(float(a.get("weight", 1.0)))
        wind = float(layer.get("wind", 0.85))
        dens = float(layer.get("density", 1.0))
        group = "TREES" if wind <= 0.35 and dens < 0.3 else ("SHRUBS" if dens < 1.0 else "GROUND")
        out.append(normalize_species({
            "name": layer.get("name", f"Layer {idx + 1}"),  # i18n: fallback layer name
            "objects": objects,
            "asset_weights": weights,
            "enabled": True,
            "mix_weight": 1.0,
            "density": dens,
            "spacing": layer.get("spacing", scatter_spec.DEFAULT_SPACING),
            "scale_min": scale[0] if len(scale) == 2 else 0.8,
            "scale_max": scale[1] if len(scale) == 2 else 1.2,
            "z_offset": 0.0,
            "align": transform.get("align", 0.0),
            "yaw": transform.get("yaw", True),
            "tilt": transform.get("tilt", 0.0),
            "slope_min": slope.get("min", 0.0),
            "slope_max": slope.get("max", 180.0),
            "use_height": bool(height and not height.get("relative")),
            "height_min": height.get("min", -1000.0) if height and not height.get("relative") else -1000.0,
            "height_max": height.get("max", 1000.0) if height and not height.get("relative") else 1000.0,
            "wind": wind,
            "group": group,
            "seed": layer.get("seed", idx * 7 + 1),
        }, idx))
    return out


def palette_to_scatter_layers(species_list, keep_rules=None):
    """Convert normalized palette species dicts into validated ``scatter_spec`` layer dicts.

    ``keep_rules`` may map old integer indices or layer names to preserved rules (mask/distance/noise/relative height).
    Guarantees distinct layer names and non-colliding random stream seeds across all layers.
    """
    keep_rules = keep_rules or {}
    used_names, layers, used_offsets = [], [], set()
    for idx, raw in enumerate(species_list[:scatter_spec.MAX_LAYERS]):
        sp = normalize_species(raw, idx)
        if not sp["objects"]:
            continue
        name = unique_species_name(used_names, sp["name"])
        used_names.append(name)
        seed = sp["seed"]
        layer_idx = len(layers)
        while any(scatter_spec.offset(seed, layer_idx * 16 + use) in used_offsets for use in scatter_spec.USES):
            seed = (seed + 1) % scatter_spec.SEED_RANGE
        for use in scatter_spec.USES:
            used_offsets.add(scatter_spec.offset(seed, layer_idx * 16 + use))
        prior = keep_rules.get(idx) if idx in keep_rules else keep_rules.get(sp["name"], {})
        rules = dict(prior) if isinstance(prior, dict) else {}
        if sp["slope_min"] > 0.0 or sp["slope_max"] < 180.0:
            rules["slope"] = {"min": sp["slope_min"], "max": sp["slope_max"], "soft": 2.0}
        elif "slope" in rules:
            del rules["slope"]
        if sp["use_height"]:
            rules["height"] = {"min": sp["height_min"], "max": sp["height_max"], "soft": 0.5}
        elif "height" in rules and not rules["height"].get("relative"):
            del rules["height"]
        assets = [
            {"object_name": obj_name, "weight": sp["asset_weights"][j] if j < len(sp["asset_weights"]) else 1.0}
            for j, obj_name in enumerate(sp["objects"])
        ]
        layers.append({
            "name": name,
            "assets": assets,
            "density": sp["density"],
            "spacing": sp["spacing"],
            "rules": rules,
            "transform": {"scale": [sp["scale_min"], sp["scale_max"]], "align": sp["align"],
                          "yaw": sp["yaw"], "tilt": sp["tilt"]},
            "seed": seed,
            "wind": sp["wind"],
        })
    return scatter_spec.check_layers(layers) if layers else []


def mix_shares(species_list):
    """Return ``[(layer_index, normalized_share)]`` for every enabled species in ``species_list``."""
    active = [(i, max(float(sp.get("mix_weight", 1.0)), 0.0)) for i, sp in enumerate(species_list)
              if sp.get("enabled", True)]
    if not active:
        return []
    total = math.fsum(w for _, w in active)
    if total <= 0.0 or not math.isfinite(total):
        equal = 1.0 / len(active)
        return [(i, equal) for i, _ in active]
    return [(i, w / total) for i, w in active]


def mix_percentages(species_list):
    """Integer percentages (0..100) summing cleanly to 100 for UI display of enabled species."""
    shares = mix_shares(species_list)
    if not shares:
        return {}
    raw = [(idx, share * 100.0) for idx, share in shares]
    floors = {idx: int(math.floor(val)) for idx, val in raw}
    remainder = 100 - sum(floors.values())
    order = sorted(raw, key=lambda item: item[1] - math.floor(item[1]), reverse=True)
    for idx, _ in order[:max(0, remainder)]:
        floors[idx] += 1
    return floors


def allocate_samples(total_count, shares, rng):
    """Split ``total_count`` ray samples across ``shares`` ``[(layer_idx, prob)]`` using multinomial draw."""
    total_count = int(max(0, total_count))
    if total_count <= 0 or not shares:
        return []
    if len(shares) == 1:
        return [(shares[0][0], total_count)]
    probs = np.array([max(0.0, float(s)) for _, s in shares], dtype=np.float64)
    p_sum = float(probs.sum())
    probs = probs / p_sum if p_sum > 0.0 else np.full(len(shares), 1.0 / len(shares))
    counts = rng.multinomial(total_count, probs)
    return [(idx, int(c)) for (idx, _), c in zip(shares, counts) if int(c) > 0]


def species_sample_counts(palette, shares, area, density_override, use_brush_density, rng, max_total=4000):
    """Compute ``[(layer_idx, count)]`` ordered by ``GROUP_ORDER`` (TREES -> SHRUBS -> GROUND).

    When ``use_brush_density`` is True (or ``density_override`` given), splits ``density_override * area``
    by Mix % shares. Otherwise allocates each species independently at ``species['density'] * share * area``
    so mixing sparse trees with dense grass never over-spawns trees.
    """
    if not shares or area <= 0.0:
        return [], False, 0
    if use_brush_density and density_override is not None and float(density_override) > 0.0:
        expected = float(density_override) * float(area)
        requested = int(math.floor(expected)) + (1 if rng.random() < (expected - math.floor(expected)) else 0)
        capped = requested > int(max_total)
        alloc = allocate_samples(min(requested, int(max_total)), shares, rng)
    else:
        raw = []
        requested = 0
        for idx, share in shares:
            sp_dens = float(palette[idx].get("density", 1.0)) if idx < len(palette) else 1.0
            exp_i = max(0.0, sp_dens * share * float(area))
            cnt = int(math.floor(exp_i)) + (1 if rng.random() < (exp_i - math.floor(exp_i)) else 0)
            requested += cnt
            if cnt > 0:
                raw.append((idx, cnt))
        capped = requested > int(max_total)
        if capped and requested > 0:
            scale = float(max_total) / float(requested)
            alloc = [(idx, max(1, int(round(c * scale)))) for idx, c in raw]
        else:
            alloc = raw
    alloc.sort(key=lambda item: (GROUP_ORDER.get(palette[item[0]].get("group", "GROUND"), 2)
                                 if item[0] < len(palette) else 2, item[0]))
    return alloc, capped, requested


def effective_erase_strength(current_count, area, target_density, strength):
    """Unreal-style erase-to-target-density probability (0 = full erase, >0 = thin down to target)."""
    strength = clamp_float(strength, 0.0, 1.0, 0.5)
    target_density = max(0.0, float(target_density))
    if target_density <= 0.0:
        return strength
    area = max(float(area), 1e-9)
    current_density = float(current_count) / area
    if current_density <= target_density:
        return 0.0
    return min(1.0, max(0.0, ((current_density - target_density) / current_density) * strength))


def align_quaternion_np(normals, factor):
    """Vectorized Z-to-normal quaternion (w, x, y, z), matching ``GEO_scatter_paint.cc::align_to``."""
    nrm = np.asarray(normals, dtype=np.float64).reshape(-1, 3)
    n = len(nrm)
    out = np.zeros((n, 4), dtype=np.float64)
    out[:, 0] = 1.0
    factor = clamp_float(factor, 0.0, 1.0, 0.0)
    if n == 0 or factor <= 0.0:
        return out
    lengths = np.linalg.norm(nrm, axis=1, keepdims=True)
    valid = lengths[:, 0] > 1e-9
    if not valid.any():
        return out
    unit = np.zeros_like(nrm)
    unit[valid] = nrm[valid] / lengths[valid]
    angles = factor * np.arccos(np.clip(unit[:, 2], -1.0, 1.0))
    axis = np.zeros_like(nrm)
    axis[:, 0], axis[:, 1] = -unit[:, 1], unit[:, 0]
    ax_len = np.linalg.norm(axis, axis=1)
    degenerate = ax_len < 1e-9
    axis[degenerate] = np.array((0.0, 1.0, 0.0))
    axis /= np.where(degenerate, 1.0, ax_len)[:, None]
    half = angles * 0.5
    s = np.sin(half)
    out[valid, 0] = np.cos(half[valid])
    out[valid, 1] = axis[valid, 0] * s[valid]
    out[valid, 2] = axis[valid, 1] * s[valid]
    out[valid, 3] = axis[valid, 2] * s[valid]
    return out


def rotated_up_axis(quats):
    """Vectorized local +Z axis rotated by quaternions ``(w, x, y, z)``."""
    q = np.asarray(quats, dtype=np.float64).reshape(-1, 4)
    w, x, y, z = q[:, 0], q[:, 1], q[:, 2], q[:, 3]
    return np.stack([2.0 * (x * z + w * y), 2.0 * (y * z - w * x), 1.0 - 2.0 * (x * x + y * y)], axis=1)


def apply_z_offset(positions, normals, z_offset, align=0.0):
    """Shift positions along the exact surface-aligned Z axis (``align_quaternion_np`` -> +Z; negative sinks)."""
    pos = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    if pos.size == 0 or abs(float(z_offset)) < 1e-9:
        return pos.copy()
    q = align_quaternion_np(normals, align)
    return pos + rotated_up_axis(q) * float(z_offset)


def lasso_contains(points_2d, polygon_2d):
    """Vectorized even-odd ray-casting test: boolean mask of which 2D points lie inside ``polygon_2d``."""
    pts = np.asarray(points_2d, dtype=np.float64).reshape(-1, 2)
    poly = np.asarray(polygon_2d, dtype=np.float64).reshape(-1, 2)
    if len(pts) == 0 or len(poly) < 3:
        return np.zeros(len(pts), dtype=bool)
    px, py = pts[:, 0], pts[:, 1]
    inside = np.zeros(len(pts), dtype=bool)
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        cond = (y1 > py) != (y2 > py)
        denom = (y2 - y1) if abs(y2 - y1) > 1e-12 else 1e-12
        inside ^= cond & (px < (x1 + (py - y1) * (x2 - x1) / denom))
    return inside


def quat_mul_np(q1, q2):
    """Vectorized Hamilton quaternion product ``q1 * q2`` in (w, x, y, z) format."""
    w1, x1, y1, z1 = q1[:, 0], q1[:, 1], q1[:, 2], q1[:, 3]
    w2, x2, y2, z2 = q2[:, 0], q2[:, 1], q2[:, 2], q2[:, 3]
    return np.stack([
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
    ], axis=1)


def make_instance_rotations(normals, align, yaw_angles, tilt_x, tilt_y):
    """Compose surface alignment + local Z yaw + local X/Y tilt quaternions (w, x, y, z)."""
    q = align_quaternion_np(normals, align)
    n = len(q)
    if n == 0:
        return q
    half_y = np.asarray(yaw_angles, dtype=np.float64).reshape(n) * 0.5
    qy = np.zeros((n, 4), dtype=np.float64)
    qy[:, 0], qy[:, 3] = np.cos(half_y), np.sin(half_y)
    q = quat_mul_np(q, qy)
    tx = np.asarray(tilt_x, dtype=np.float64).reshape(n)
    ty = np.asarray(tilt_y, dtype=np.float64).reshape(n)
    if np.any(tx != 0.0) or np.any(ty != 0.0):
        cx, sx = np.cos(tx * 0.5), np.sin(tx * 0.5)
        cy, sy = np.cos(ty * 0.5), np.sin(ty * 0.5)
        q = quat_mul_np(q, np.stack([cy * cx, cy * sx, sy * cx, -sy * sx], axis=1))
    return q / np.maximum(np.linalg.norm(q, axis=1, keepdims=True), 1e-12)


def reapply_attributes(rotations, scales, indices, normals, spec, rng, do_scale=True, do_rotation=True, blend=1.0):
    """Non-destructively reapply scale and/or rotation rules onto selected painted point ``indices``."""
    rot_out = np.array(rotations, dtype=np.float64, copy=True)
    scl_out = np.array(scales, dtype=np.float64, copy=True)
    idx = np.asarray(indices, dtype=np.int64)
    if len(idx) == 0:
        return rot_out, scl_out
    b = clamp_float(blend, 0.0, 1.0, 1.0)
    if do_scale:
        target_s = rng.uniform(spec["scale_min"], spec["scale_max"], size=len(idx))
        scl_out[idx] = scl_out[idx] * (1.0 - b) + target_s * b
    if do_rotation:
        yaw = rng.uniform(0.0, 2.0 * math.pi, size=len(idx)) if spec.get("yaw", True) else np.zeros(len(idx))
        tilt_rad = math.radians(float(spec.get("tilt", 0.0)))
        tx = rng.uniform(-tilt_rad, tilt_rad, size=len(idx)) if tilt_rad > 0.0 else np.zeros(len(idx))
        ty = rng.uniform(-tilt_rad, tilt_rad, size=len(idx)) if tilt_rad > 0.0 else np.zeros(len(idx))
        target_q = make_instance_rotations(normals, spec.get("align", 0.0), yaw, tx, ty)
        if b >= 0.999:
            rot_out[idx] = target_q
        else:
            dots = np.einsum("ij,ij->i", rot_out[idx], target_q)  # i18n: numpy einsum subscript
            flip = np.where(dots < 0.0, -1.0, 1.0)[:, None]
            mixed = rot_out[idx] * (1.0 - b) + (target_q * flip) * b
            rot_out[idx] = mixed / np.maximum(np.linalg.norm(mixed, axis=1, keepdims=True), 1e-12)
    return rot_out, scl_out


def remap_layer_indices(layer_values, old_to_new):
    """Map painted point layer indices after removing/reordering species -> ``(remapped, keep_mask)``."""
    vals = np.asarray(layer_values, dtype=np.int32)
    keep = np.zeros(len(vals), dtype=bool)
    remapped = np.zeros_like(vals)
    for old_idx, new_idx in old_to_new.items():
        mask = vals == int(old_idx)
        keep |= mask
        remapped[mask] = int(new_idx)
    return remapped, keep


def dump_palette(species_list):
    return json.dumps([normalize_species(s, i) for i, s in enumerate(species_list)], sort_keys=True)


def load_palette(raw_json):
    if not raw_json:
        return []
    try:
        data = json.loads(raw_json)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [normalize_species(item, i) for i, item in enumerate(data)]
