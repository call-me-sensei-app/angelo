# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed low-poly collider proxies (including per-digit rigged hand capsules) & motion analysis."""

import math

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from .math import collider_role_defaults, is_hair_collider_closed, required_substeps

# Max triangle count before a direct collider gets wrapped in a lightweight proxy to keep substep BVH builds fast.
DIRECT_COLLIDER_MAX_TRIS = 4000

_DIGIT_KEYWORDS = (
    ("thumb", 0.0095),
    ("index", 0.0080),
    ("middle", 0.0082),
    ("ring", 0.0078),
    ("pinky", 0.0070),
    ("little", 0.0070),
)
_PALM_KEYWORDS = ("hand", "wrist", "palm", "metacarp")


def make_closed_capsule_mesh(name, length, radius, *, segs=8, rings=2):
    """Build a closed low-poly capsule mesh along local +Z from 0 to ``length``."""
    length = max(1e-4, float(length))
    radius = max(0.002, float(radius))
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=int(segs), v_segments=int(rings) * 2, radius=radius)
    for v in bm.verts:
        if v.co.z > 0.0:
            v.co.z += length
    bm.normal_update()
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return me


def mesh_closure_stats(obj, depsgraph=None):
    """Return ``(is_closed, boundary_edges, non_manifold_edges, tri_count, min_dim_m)`` on evaluated mesh."""
    ev = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
    me = ev.to_mesh()
    try:
        if me is None or len(me.polygons) == 0:
            return False, 0, 0, 0, 0.0
        bm = bmesh.new()
        bm.from_mesh(me)
        boundary = sum(1 for e in bm.edges if e.is_boundary)
        non_man = sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary)
        tris = sum(max(0, len(f.verts) - 2) for f in bm.faces)
        mw = ev.matrix_world
        coords = np.array([tuple(mw @ v.co) for v in bm.verts], dtype=np.float64)
        bm.free()
        if len(coords) < 2:
            min_dim = 0.0
        else:
            ext = np.ptp(coords, axis=0)
            pos_ext = [float(x) for x in ext if x > 1e-5]
            min_dim = min(pos_ext) if pos_ext else 0.0
        return is_hair_collider_closed(boundary, non_man), int(boundary), int(non_man), int(tris), float(min_dim)
    finally:
        ev.to_mesh_clear()


def _find_collider_armature(obj):
    if obj is None:
        return None
    if obj.type == "ARMATURE":
        return obj
    for m in getattr(obj, "modifiers", ()):
        if m.type == "ARMATURE" and m.object is not None:
            return m.object
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        return obj.parent
    return None


def _is_deforming_mesh(obj):
    if obj is None or obj.type != "MESH":
        return False
    if obj.data is not None and obj.data.shape_keys is not None and len(obj.data.shape_keys.key_blocks) > 1:
        return True
    for m in getattr(obj, "modifiers", ()):
        if m.type in {"ARMATURE", "SURFACE_DEFORM", "MESH_DEFORM", "LATTICE", "CLOTH", "SOFT_BODY", "DISPLACE", "SIMPLE_DEFORM"}:
            return True
    return False


def _estimate_collider_motion(scene, obj, frame_start, frame_end, *, sample_count=9):
    """Estimate peak world speed (m/s) and topology constancy across ``[frame_start, frame_end]``.

    Restores ``scene.frame_current`` faithfully after sampling.
    """
    if scene is None or obj is None or frame_end <= frame_start:
        return 0.0, True
    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    saved_frame = scene.frame_current
    saved_sub = getattr(scene, "frame_subframe", 0.0)
    frames = sorted({
        int(round(frame_start + (frame_end - frame_start) * (i / float(max(1, sample_count - 1)))))
        for i in range(max(2, int(sample_count)))
    })
    prev_pts = None
    prev_f = None
    vcount_ref = None
    const_topo = True
    peak_speed = 0.0
    try:
        for f in frames:
            scene.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            ev = obj.evaluated_get(dg)
            if ev.type == "MESH":
                me = ev.to_mesh()
                try:
                    nv = len(me.vertices)
                    if vcount_ref is None:
                        vcount_ref = nv
                    elif nv != vcount_ref:
                        const_topo = False
                    if nv > 0:
                        step = max(1, nv // 128)
                        mw = np.array(ev.matrix_world, dtype=np.float64)
                        raw = np.empty(nv * 3, dtype=np.float32)
                        me.vertices.foreach_get("co", raw)
                        pts = raw.reshape(nv, 3)[::step].astype(np.float64) @ mw[:3, :3].T + mw[:3, 3][None, :]
                    else:
                        pts = np.zeros((0, 3), dtype=np.float64)
                finally:
                    ev.to_mesh_clear()
            else:
                pts = np.array([tuple(ev.matrix_world.translation)], dtype=np.float64)
            if prev_pts is not None and len(pts) == len(prev_pts) and len(pts) > 0 and prev_f is not None:
                dt = max(1e-4, float(f - prev_f) / fps)
                disp = float(np.linalg.norm(pts - prev_pts, axis=1).max())
                peak_speed = max(peak_speed, disp / dt)
            prev_pts = pts
            prev_f = f
    finally:
        scene.frame_set(saved_frame, subframe=saved_sub)
    return float(peak_speed), bool(const_topo)


def analyze_collider(obj, role="BODY", *, scene=None, frame_start=None, frame_end=None, sample_motion=False):
    """Inspect a collider object for closure, topology stability, radius, speed & required substeps."""
    defaults = collider_role_defaults(role)
    dg = None
    try:
        dg = bpy.context.evaluated_depsgraph_get()
    except Exception:
        dg = None
    if obj.type == "MESH":
        closed, b_edges, nm_edges, tris, min_dim = mesh_closure_stats(obj, depsgraph=dg)
        min_r = max(0.004, min(min_dim * 0.5, defaults["default_min_radius_m"])) if min_dim > 1e-4 else defaults["default_min_radius_m"]
    else:
        closed, b_edges, nm_edges, tris = False, 0, 0, 0
        min_r = defaults["default_min_radius_m"]

    peak_v = 0.0
    const_topo = True
    if sample_motion and scene is not None:
        fs = int(frame_start if frame_start is not None else scene.frame_start)
        fe = int(frame_end if frame_end is not None else scene.frame_end)
        peak_v, const_topo = _estimate_collider_motion(scene, obj, fs, fe)
    fps = (float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))) if scene is not None else 24.0
    req_sub = required_substeps(peak_v, min_r, fps=fps, floor=8, cap=64)
    return {
        "object": obj.name,
        "role": defaults["role"],
        "is_closed": bool(closed),
        "boundary_edges": int(b_edges),
        "non_manifold_edges": int(nm_edges),
        "tri_count": int(tris),
        "constant_topology": bool(const_topo),
        "min_radius_m": round(float(min_r), 5),
        "peak_speed_m_s": round(float(peak_v), 4),
        "required_substeps": int(req_sub),
        "is_deforming": bool(_is_deforming_mesh(obj)),
    }


def _find_hand_bones(arm_obj, *, side_hint=""):
    """Classify hand palm & finger bones on ``arm_obj`` into per-part bone lists."""
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None:
        return [], {}
    palms = []
    digits = {k: [] for k, _r in _DIGIT_KEYWORDS}
    side_l = side_hint.lower()
    for bone in arm_obj.data.bones:
        bn = bone.name.lower()
        if side_l and (side_l not in bn):
            continue
        matched_digit = False
        for dkey, _rad in _DIGIT_KEYWORDS:
            if dkey in bn:
                digits[dkey].append(bone)
                matched_digit = True
                break
        if matched_digit:
            continue
        if any(pk in bn for pk in _PALM_KEYWORDS):
            palms.append(bone)
    non_empty_digits = {k: v for k, v in digits.items() if v}
    return palms, non_empty_digits


def build_hand_digit_proxies(scene, hand_obj, eff_col, *, prefix="Angelo_HandProxy", created_objs=None):
    """Build separate closed low-poly capsule proxies per digit & palm for rigged hands.

    Solves Blender XPBD's one-closest-face-per-collider limit so hair passing between fingers
    interacts with each digit independently.
    """
    arm = _find_collider_armature(hand_obj)
    if arm is None:
        return []
    name_l = hand_obj.name.lower()
    side_hint = ".l" if (".l" in name_l or "_l" in name_l or "left" in name_l) else (
        ".r" if (".r" in name_l or "_r" in name_l or "right" in name_l) else ""
    )
    palms, digits = _find_hand_bones(arm, side_hint=side_hint)
    if not digits:
        palms, digits = _find_hand_bones(arm, side_hint="")
    if not digits:
        return []

    radius_map = dict(_DIGIT_KEYWORDS)
    proxies = []

    def _spawn_bone_capsule(tag, bone, radius):
        b_len = max(0.012, float((bone.tail_local - bone.head_local).length))
        me = make_closed_capsule_mesh(f"{prefix}_{tag}_Mesh", b_len, radius, segs=8, rings=2)
        pobj = bpy.data.objects.new(f"{prefix}_{tag}", me)
        pobj.display_type = "WIRE"
        pobj.hide_render = True
        pobj["angelo_hair_proxy_source"] = hand_obj.name
        pobj["angelo_hair_proxy_role"] = "HAND"
        pobj["angelo_hair_proxy_bone"] = bone.name
        eff_col.objects.link(pobj)
        # Parent directly to bone so capsule moves rigidly with zero per-vertex mesh deformation overhead!
        pobj.parent = arm
        pobj.parent_type = "BONE"
        pobj.parent_bone = bone.name
        # Blender bone parenting places origin at bone TAIL in bone local space (+Y along bone).
        # Offset back by -b_len along bone +Y and rotate capsule +Z onto bone +Y (-90 deg around X).
        pobj.matrix_parent_inverse.identity()
        pobj.location = (0.0, -b_len, 0.0)
        pobj.rotation_mode = "XYZ"
        pobj.rotation_euler = (-math.pi * 0.5, 0.0, 0.0)
        if created_objs is not None:
            created_objs.append(pobj)
        proxies.append((pobj, False, radius))  # Rigidly bone-parented -> Deforming=False (faster BVH!)

    # Prevent adjacent finger capsules from self-overlapping into pinch traps on narrow/stylized hands.
    first_mids = [0.5 * (bones[0].head_local + bones[0].tail_local) for bones in digits.values() if bones]
    min_digit_gap = 0.020
    for i in range(len(first_mids)):
        for j in range(i + 1, len(first_mids)):
            d_ij = float((first_mids[i] - first_mids[j]).length)
            if d_ij > 1e-4:
                min_digit_gap = min(min_digit_gap, d_ij)
    max_digit_rad = max(0.0045, min_digit_gap * 0.42)

    # One capsule per digit phalanx bone (or root-to-tip per digit if >3 bones)
    for dkey, bones in digits.items():
        rad = min(radius_map.get(dkey, 0.008), max_digit_rad)
        for bi, b in enumerate(bones[:4]):
            _spawn_bone_capsule(f"{dkey}_{bi}", b, rad)
    for pi, pb in enumerate(palms[:2]):
        _spawn_bone_capsule(f"palm_{pi}", pb, 0.018)
    return proxies


def _build_closed_mesh_proxy(scene, source_obj, role, eff_col, *, prefix="Angelo_HairProxy", created_objs=None):
    """Create a closed, lightweight local copy of ``source_obj`` without Subdivision modifiers.

    Fills open boundary loops (wrists/necks) so Blender 5.3's closed-surface XPBD inside/outside
    sign test never flips, and binds to the source's armature when rigged.
    """
    dg = bpy.context.evaluated_depsgraph_get()
    # Evaluate without Subsurf if possible by reading base mesh data directly
    src_me = source_obj.data
    bm = bmesh.new()
    bm.from_mesh(src_me)
    bm.edges.ensure_lookup_table()
    open_edges = [e for e in bm.edges if e.is_boundary]
    if open_edges:
        try:
            bmesh.ops.holes_fill(bm, edges=open_edges, sides=0)
        except Exception:
            pass
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{prefix}_{source_obj.name[:32]}_Mesh")
    bm.to_mesh(me)
    bm.free()

    pobj = bpy.data.objects.new(f"{prefix}_{source_obj.name[:32]}", me)
    pobj.matrix_world = source_obj.matrix_world.copy()
    pobj.display_type = "WIRE"
    pobj.hide_render = True
    pobj["angelo_hair_proxy_source"] = source_obj.name
    pobj["angelo_hair_proxy_role"] = str(role).upper()

    # Copy vertex groups & Armature modifier if rigged so the proxy deforms cleanly with constant topology!
    arm = _find_collider_armature(source_obj)
    deforming = False
    if arm is not None and len(source_obj.vertex_groups) > 0 and len(me.vertices) == len(src_me.vertices):
        for vg in source_obj.vertex_groups:
            pobj.vertex_groups.new(name=vg.name)
        for v in src_me.vertices:
            for g in v.groups:
                if g.group < len(source_obj.vertex_groups):
                    vg_name = source_obj.vertex_groups[g.group].name
                    pobj.vertex_groups[vg_name].add([v.index], float(g.weight), "REPLACE")
        am = pobj.modifiers.new("Armature", "ARMATURE")
        am.object = arm
        deforming = True
    elif source_obj.parent is not None:
        pobj.parent = source_obj.parent
        pobj.parent_type = source_obj.parent_type
        if source_obj.parent_type == "BONE":
            pobj.parent_bone = source_obj.parent_bone
        pobj.matrix_parent_inverse = source_obj.matrix_parent_inverse.copy()
        pobj.location = source_obj.location.copy()
        pobj.rotation_mode = source_obj.rotation_mode
        if source_obj.rotation_mode == "QUATERNION":
            pobj.rotation_quaternion = source_obj.rotation_quaternion.copy()
        else:
            pobj.rotation_euler = source_obj.rotation_euler.copy()
        pobj.scale = source_obj.scale.copy()
    else:
        # Follow rigid animated transforms of source_obj via native Copy Transforms constraint
        ct = pobj.constraints.new("COPY_TRANSFORMS")
        ct.target = source_obj
        pobj.matrix_world.identity()

    # Decimate if source was very high-poly and not deformed by vertex groups
    if not deforming and len(me.polygons) > DIRECT_COLLIDER_MAX_TRIS:
        dec = pobj.modifiers.new("ProxyDecimate", "DECIMATE")
        dec.ratio = max(0.08, min(0.5, float(DIRECT_COLLIDER_MAX_TRIS) / float(max(1, len(me.polygons)))))

    eff_col.objects.link(pobj)
    if created_objs is not None:
        created_objs.append(pobj)
    return pobj, deforming


def prepare_collider_targets(scene, collider_obj, role, eff_col, *, proxy_mode="AUTO", created_objs=None):
    """Return list of ``(target_obj, deforming_bool, is_proxy_bool)`` linked into ``eff_col``.

    - Rigged ``HAND`` in ``AUTO``/``PROXY`` mode -> split into closed per-digit + palm capsule proxies.
    - Linked, open, or high-poly (>4,000 tris) meshes -> lightweight closed local proxy copy.
    - Local closed low-poly meshes -> used directly (never duplicating unnecessary objects).
    """
    role_u = str(role or "BODY").upper()
    pmode = str(proxy_mode or "AUTO").upper()

    # 1. Rigged hand -> per-digit closed capsules!
    if role_u == "HAND" and pmode in {"AUTO", "PROXY"}:
        digit_proxies = build_hand_digit_proxies(
            scene, collider_obj, eff_col,
            prefix=f"Angelo_Hand_{collider_obj.name[:16]}",
            created_objs=created_objs,
        )
        if digit_proxies:
            return [(o, d, True) for o, d, _r in digit_proxies]

    if collider_obj.type != "MESH":
        return []

    is_linked = (
        collider_obj.library is not None
        or getattr(collider_obj, "override_library", None) is not None
        or (collider_obj.data is not None and collider_obj.data.library is not None)
    )
    dg = bpy.context.evaluated_depsgraph_get()
    closed, _b, _nm, tris, _md = mesh_closure_stats(collider_obj, depsgraph=dg)
    has_subsurf = any(m.type == "SUBSURF" for m in collider_obj.modifiers)

    need_proxy = (
        pmode == "PROXY"
        or is_linked
        or (pmode == "AUTO" and (not closed or tris > DIRECT_COLLIDER_MAX_TRIS or has_subsurf))
    )
    if need_proxy:
        pobj, deforming = _build_closed_mesh_proxy(scene, collider_obj, role_u, eff_col, created_objs=created_objs)
        return [(pobj, deforming, True)]

    if collider_obj.name not in eff_col.objects:
        eff_col.objects.link(collider_obj)
    return [(collider_obj, _is_deforming_mesh(collider_obj), False)]
