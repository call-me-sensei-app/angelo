# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Eye topology classifier, sphere fitter, GNM Tier-1/2/3 & VRoid detector, and drift audit."""

from __future__ import annotations

from collections import deque
import json
import math
import re

import numpy as np

from .mesh import CORNEA_META_PROP
from .nodes import CORNEA_MAT_TAG

_EXCLUDE_EYE_RE = re.compile(r"(lash|brow|lid|line|shadow|highlight|tear|caruncle|occlusion|socket|crease)", re.IGNORECASE)
_EYE_OBJ_RE = re.compile(r"(eye|eyeball|cornea|sclera|iris|pupil)", re.IGNORECASE)
_CORNEA_SLOT_RE = re.compile(r"(cornea|eye_ext|eyeball_complete|eye_outer|wet)", re.IGNORECASE)
_INTERIOR_SLOT_RE = re.compile(r"(iris|pupil|eye_int)", re.IGNORECASE)
_EYE_SLOT_RE = re.compile(r"(eye|cornea|sclera|iris|pupil)", re.IGNORECASE)

_LEFT_EYE_VGS = ("left_eye", "Eye.L", "eye.L", "Eye_L", "eye_L", "LeftEye")
_RIGHT_EYE_VGS = ("right_eye", "Eye.R", "eye.R", "Eye_R", "eye_R", "RightEye")


def _is_eye_name(name: str) -> bool:
    return bool(_EYE_OBJ_RE.search(name)) and not bool(_EXCLUDE_EYE_RE.search(name))


def _is_eye_slot_name(name: str) -> bool:
    return bool(_EYE_SLOT_RE.search(name)) and not bool(_EXCLUDE_EYE_RE.search(name))


def _is_non_uniform_scale(obj) -> bool:
    sx, sy, sz = (abs(float(c)) for c in getattr(obj, "scale", (1.0, 1.0, 1.0)))
    lo = min(sx, sy, sz)
    hi = max(sx, sy, sz)
    return hi > max(lo * 1.02, 1e-6)


def fit_sphere_kasa(points: np.ndarray) -> tuple[tuple[float, float, float], float]:
    """Algebraic Kasa least-squares sphere fit returning ``(center_xyz, radius)``."""
    pts = np.asarray(points, dtype=np.float64)
    if pts.ndim != 2 or len(pts) < 4:
        c = pts.mean(axis=0) if len(pts) else np.zeros(3)
        return (float(c[0]), float(c[1]), float(c[2])), 0.012
    a_mat = np.column_stack([2.0 * pts, np.ones(len(pts), dtype=np.float64)])
    b_vec = np.sum(pts * pts, axis=1)
    try:
        sol, *_ = np.linalg.lstsq(a_mat, b_vec, rcond=None)
        center = sol[:3]
        rad_sq = float(sol[3] + np.dot(center, center))
        radius = math.sqrt(max(1e-8, rad_sq))
        bb_rad = 0.5 * float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))
        if not math.isfinite(radius) or radius < 0.002 or radius > max(0.08, bb_rad * 2.5):
            center = 0.5 * (pts.min(axis=0) + pts.max(axis=0))
            radius = max(0.004, bb_rad)
        return (float(center[0]), float(center[1]), float(center[2])), float(radius)
    except np.linalg.LinAlgError:
        center = 0.5 * (pts.min(axis=0) + pts.max(axis=0))
        rad = max(0.004, 0.5 * float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0))))
        return (float(center[0]), float(center[1]), float(center[2])), rad


def _vgroup_vert_set(obj, vg_names: str | tuple[str, ...], threshold: float = 0.1) -> set[int]:
    names = (vg_names,) if isinstance(vg_names, str) else tuple(vg_names)
    idxs = {obj.vertex_groups[n].index for n in names if n in obj.vertex_groups}
    if not idxs:
        return set()
    out = set()
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group in idxs and g.weight >= threshold:
                out.add(v.index)
                break
    return out


def _measure_shell_coverage(ext_pts: np.ndarray, int_pts: np.ndarray, center: np.ndarray, gaze: np.ndarray) -> float:
    """Estimate fraction of interior eye vertices angularly covered by exterior shell along ``gaze``."""
    if len(ext_pts) < 4 or len(int_pts) < 1:
        return 1.0
    g = gaze / max(float(np.linalg.norm(gaze)), 1e-8)
    de = ext_pts - center[None, :]
    de_n = de / np.maximum(np.linalg.norm(de, axis=1, keepdims=True), 1e-8)
    di = int_pts - center[None, :]
    di_n = di / np.maximum(np.linalg.norm(di, axis=1, keepdims=True), 1e-8)
    ext_min_dot = float(np.min(de_n @ g))
    covered = np.sum((di_n @ g) >= ext_min_dot - 0.02)
    return float(covered) / float(len(int_pts))


def _connected_poly_islands(me, poly_indices: list[int]) -> list[list[int]]:
    """Split a polygon subset into vertex-connected islands (separates L/R eyes on VRoid/VRM single-mesh heads)."""
    if not poly_indices:
        return []
    vert_to_polys: dict[int, list[int]] = {}
    for pi in poly_indices:
        for vi in me.polygons[pi].vertices:
            vert_to_polys.setdefault(vi, []).append(pi)
    remaining = set(poly_indices)
    islands = []
    while remaining:
        seed = next(iter(remaining))
        comp = []
        q = deque([seed])
        remaining.remove(seed)
        while q:
            cur = q.popleft()
            comp.append(cur)
            for vi in me.polygons[cur].vertices:
                for nb in vert_to_polys.get(vi, ()):
                    if nb in remaining:
                        remaining.remove(nb)
                        q.append(nb)
        islands.append(sorted(comp))
    return islands


def _infer_side(name: str, center_x: float, idx: int) -> str:
    low = name.lower()
    if any(tok in low for tok in ("_r", ".r", "right")):
        return "R"
    if any(tok in low for tok in ("_l", ".l", "left")):
        return "L"
    if abs(center_x) > 1e-4:
        return "L" if center_x >= 0.0 else "R"
    return "L" if idx == 0 else "R"


def _mesh_eye_regions_from_gnm(obj) -> dict | None:
    """Detect real Google GNM v4.0 Tier-1 heads (``Eye.L``/``Eye.R`` + 8 slots) & explicit ``left_eye``/``eye_exteriors``."""
    vg_names = {vg.name for vg in obj.vertex_groups}
    has_l = bool(set(_LEFT_EYE_VGS) & vg_names)
    has_r = bool(set(_RIGHT_EYE_VGS) & vg_names)
    if not (has_l or has_r):
        return None

    me = obj.data
    nv = len(me.vertices)
    coords = np.empty(nv * 3, dtype=np.float64)
    me.vertices.foreach_get("co", coords)
    verts = coords.reshape(nv, 3)

    ext_vs = _vgroup_vert_set(obj, "eye_exteriors")
    int_vs = _vgroup_vert_set(obj, "eye_interiors")
    iris_vs = _vgroup_vert_set(obj, "irises")
    pupil_vs = _vgroup_vert_set(obj, "pupils")

    cornea_slots = [i for i, m in enumerate(me.materials) if m is not None and _CORNEA_SLOT_RE.search(m.name)]
    interior_slots = [i for i, m in enumerate(me.materials) if m is not None and _INTERIOR_SLOT_RE.search(m.name) and not _EXCLUDE_EYE_RE.search(m.name)]

    # Real Tier-1 GNM uses Eye.L/Eye.R vertex groups + material slots (Cornea vs Sclera/Iris/Pupil)
    if not ext_vs and cornea_slots:
        c_set = set(cornea_slots)
        ext_vs = {vi for p in me.polygons if p.material_index in c_set for vi in p.vertices}
    if not (iris_vs | pupil_vs) and interior_slots:
        i_set = set(interior_slots)
        iris_vs = {vi for p in me.polygons if p.material_index in i_set for vi in p.vertices}
        int_vs |= iris_vs

    regions = []
    target_slots = set()
    min_coverage = 1.0
    for side, vgs in (("L", _LEFT_EYE_VGS), ("R", _RIGHT_EYE_VGS)):
        side_vs = _vgroup_vert_set(obj, vgs)
        if len(side_vs) < 4:
            continue
        side_ext = side_vs & ext_vs if ext_vs else side_vs
        side_int = side_vs & (int_vs | iris_vs | pupil_vs)
        fit_vs = side_ext if len(side_ext) >= 4 else side_vs
        center, radius = fit_sphere_kasa(verts[list(fit_vs)])
        c_arr = np.array(center, dtype=np.float64)

        front_ref = side_vs & (iris_vs | pupil_vs)
        if front_ref:
            gaze_raw = verts[list(front_ref)].mean(axis=0) - c_arr
            gn = float(np.linalg.norm(gaze_raw))
            gaze = (gaze_raw / gn) if gn > 1e-6 else np.array([0.0, -1.0, 0.0])
        else:
            gaze = np.array([0.0, -1.0, 0.0])

        if side_ext and side_int:
            cov = _measure_shell_coverage(verts[list(side_ext)], verts[list(side_int)], c_arr, gaze)
            min_coverage = min(min_coverage, cov)

        poly_indices = []
        for poly in me.polygons:
            pv = set(poly.vertices)
            if pv <= side_ext or (not ext_vs and pv <= side_vs):
                poly_indices.append(poly.index)
                target_slots.add(poly.material_index)
        if not poly_indices:
            for poly in me.polygons:
                if set(poly.vertices) & side_vs:
                    poly_indices.append(poly.index)
                    target_slots.add(poly.material_index)

        regions.append({
            "object": obj.name,
            "side": side,
            "center": center,
            "radius": radius,
            "gaze": (float(gaze[0]), float(gaze[1]), float(gaze[2])),
            "poly_indices": poly_indices,
            "vert_count": len(fit_vs),
        })

    if not regions:
        return None
    topo = "DUAL_SHELL" if (ext_vs and (int_vs or iris_vs)) else ("SLOT_SPLIT" if len(me.materials) > 1 else "SINGLE_MESH")
    if cornea_slots and topo == "DUAL_SHELL":
        target_slots = set(cornea_slots)
    return {
        "found": True,
        "object": obj.name,
        "topology": topo,
        "recommended_frame": "UV",
        "skinned": any(m.type == "ARMATURE" for m in obj.modifiers),
        "non_uniform_scale": _is_non_uniform_scale(obj),
        "exterior_coverage": round(min_coverage, 4),
        "target_slots": sorted(target_slots),
        "regions": regions,
    }


def _find_head_child_eyes(scene, primary_mesh) -> list:
    """Find eyeball submeshes parented to ``primary_mesh`` OR to its shared Armature (GNM Tier-2/3)."""
    arm = primary_mesh.parent if (primary_mesh.parent and primary_mesh.parent.type == "ARMATURE") else None
    if arm is None:
        for mod in primary_mesh.modifiers:
            if mod.type == "ARMATURE" and mod.object is not None:
                arm = mod.object
                break
    out = []
    for o in scene.objects:
        if o.type != "MESH" or o == primary_mesh or not _is_eye_name(o.name):
            continue
        if o.parent == primary_mesh or o.name.startswith(primary_mesh.name) or (arm is not None and o.parent == arm):
            out.append(o)
    return out


def detect_eye_setup(scene, *, target_object=None, eye_objects=None, head_object=None) -> dict:
    """Inspect target/head/eye objects and classify topology, gaze axes, spheres & GNM drift."""
    import bpy

    explicit_eyes = []
    for name in (eye_objects or ()):
        o = bpy.data.objects.get(str(name))
        if o is not None and o.type == "MESH":
            explicit_eyes.append(o)

    head = bpy.data.objects.get(str(head_object)) if head_object else None
    target = bpy.data.objects.get(str(target_object)) if target_object else None

    primary_mesh = head or target
    if primary_mesh is not None and primary_mesh.type == "MESH" and not explicit_eyes:
        gnm_det = _mesh_eye_regions_from_gnm(primary_mesh)
        if gnm_det is not None:
            return gnm_det

    candidates = list(explicit_eyes)
    if not candidates and primary_mesh is not None:
        child_eyes = _find_head_child_eyes(scene, primary_mesh)
        if child_eyes:
            candidates = child_eyes
        elif primary_mesh.type == "MESH":
            candidates = [primary_mesh]
    if not candidates:
        candidates = [o for o in scene.objects if o.type == "MESH" and (CORNEA_META_PROP in o or _is_eye_name(o.name))]

    if not candidates:
        return {"found": False, "topology": "NONE", "regions": [], "target_slots": [], "recommended_frame": "UV"}

    regions = []
    skinned_any = False
    non_uniform_any = False
    for idx, ob in enumerate(candidates[:4]):
        me = ob.data
        nv = len(me.vertices)
        coords = np.empty(nv * 3, dtype=np.float64)
        me.vertices.foreach_get("co", coords)
        verts = coords.reshape(nv, 3)
        skinned = any(m.type == "ARMATURE" for m in ob.modifiers)
        skinned_any = skinned_any or skinned
        non_uniform_any = non_uniform_any or _is_non_uniform_scale(ob)

        eye_slots = [i for i, m in enumerate(me.materials) if m is not None and _is_eye_slot_name(m.name)]
        if not eye_slots:
            eye_slots = [0] if len(me.materials) else []
        eye_slot_set = set(eye_slots)
        all_eye_polys = [p.index for p in me.polygons if (not eye_slot_set or p.material_index in eye_slot_set)]

        # On single-mesh multi-material avatars (VRoid/VRM/VRChat), split eye polygons into per-eye connected islands!
        is_slot_split = len(candidates) == 1 and len(me.materials) > 1 and len(eye_slots) < len(me.materials)
        islands = _connected_poly_islands(me, all_eye_polys) if is_slot_split else ([all_eye_polys] if all_eye_polys else [])
        # Keep the 2 largest islands if multi-island single mesh (L and R eyeballs)
        if is_slot_split and len(islands) > 2:
            islands = sorted(islands, key=len, reverse=True)[:2]

        for j, poly_island in enumerate(islands):
            vi_set = {vi for pi in poly_island for vi in me.polygons[pi].vertices}
            pts = verts[list(vi_set)] if vi_set else verts
            center, radius = fit_sphere_kasa(pts)
            side = _infer_side(ob.name if not is_slot_split else "", center[0], idx + j)
            regions.append({
                "object": ob.name,
                "side": side,
                "center": center,
                "radius": radius,
                "gaze": (0.0, -1.0, 0.0),
                "poly_indices": poly_island,
                "target_slots": eye_slots,
                "vert_count": len(vi_set),
                "skinned": skinned,
            })

    topo = "SEPARATE_OBJECTS" if len(candidates) > 1 else ("SLOT_SPLIT" if len(candidates[0].data.materials) > 1 else "SINGLE_MESH")
    # Default to UV frame on upgraded/multi-slot/skinned meshes so fitted sphere centers & radii are preserved accurately.
    rec_frame = "UV" if (skinned_any or topo in ("SLOT_SPLIT", "DUAL_SHELL") or any(o.parent is not None for o in candidates)) else "OBJECT"
    return {
        "found": True,
        "object": candidates[0].name,
        "eye_objects": [o.name for o in candidates[:4]],
        "topology": topo,
        "recommended_frame": rec_frame,
        "skinned": skinned_any,
        "non_uniform_scale": non_uniform_any,
        "exterior_coverage": 1.0,
        "target_slots": regions[0]["target_slots"] if regions else [],
        "regions": regions,
    }


def summarize_detect_receipt(det: dict, *, full: bool = False) -> dict:
    """Strip large ``poly_indices`` arrays in ``SUMMARY`` mode to prevent agent context token bloat."""
    out = dict(det)
    regs = []
    for r in det.get("regions") or ():
        item = {k: v for k, v in r.items() if k != "poly_indices"}
        item["poly_count"] = len(r.get("poly_indices") or ())
        if full:
            item["poly_indices"] = list(r.get("poly_indices") or ())
        regs.append(item)
    out["regions"] = regs
    return out


def inspect_cornea_scene(scene, *, target_object=None) -> dict:
    """Read-only inspection of Cornea Eye objects, materials, UV maps, scale warnings & GNM material drift."""
    import bpy

    objs = [bpy.data.objects.get(str(target_object))] if target_object else list(scene.objects)
    entries = []
    for ob in objs:
        if ob is None or ob.type != "MESH":
            continue
        raw = ob.get(CORNEA_META_PROP)
        meta = None
        if isinstance(raw, str) and raw.startswith("{"):
            try:
                meta = json.loads(raw)
            except ValueError:
                meta = None
        cornea_mats = [m.name for m in ob.data.materials if m is not None and m.get(CORNEA_MAT_TAG)]
        if meta is None and not cornea_mats:
            continue
        drift = bool(meta and not cornea_mats)
        entries.append({
            "object": ob.name,
            "cornea_materials": cornea_mats,
            "uv_maps": [u.name for u in ob.data.uv_layers],
            "preset": (meta or {}).get("preset"),
            "frame": (meta or {}).get("frame"),
            "non_uniform_scale": _is_non_uniform_scale(ob),
            "has_restore_table": bool((meta or {}).get("restore_slots_recorded") or (meta or {}).get("restore_slots")),
            "material_drift": drift,
        })
    return {
        "cornea_objects": entries,
        "count": len(entries),
        "has_drift": any(e["material_drift"] for e in entries),
    }


__all__ = ("detect_eye_setup", "fit_sphere_kasa", "inspect_cornea_scene", "summarize_detect_receipt")
