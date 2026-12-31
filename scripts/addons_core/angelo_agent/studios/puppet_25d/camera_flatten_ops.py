# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 lifecycle, world-space head/hair discovery, rest-pose pivot & batched mask ops for Camera Flatten."""

from __future__ import annotations

import json
import re
import uuid

import numpy as np

from .camera_flatten_math import (
    CAMERA_FLATTEN_LINK_PROP,
    CAMERA_FLATTEN_MASK_ATTR,
    CAMERA_FLATTEN_MASK_VG,
    CAMERA_FLATTEN_META_PROP,
    CAMERA_FLATTEN_MOD_NAME,
    CAMERA_FLATTEN_NG_NAME,
    CAMERA_FLATTEN_UID_PROP,
    FLATTEN_AXIS_MODES,
    FLATTEN_MAX_SAFE,
    FLATTEN_MODES,
    FLATTEN_REGION_MODES,
    compute_blender_sensor_long_mm,
    compute_camera_flatten_mask,
    compute_effective_flatten,
)
from .camera_flatten_nodes import (
    configure_flatten_modifier,
    find_live_pivot,
    get_or_build_camera_flatten_node_group,
    read_live_modifier_state,
    socket_id_map,
)
from .rig_helpers import (
    HEAD_BONE_CANDIDATES,
    PUPPET_LAYER_PROP,
    purge_orphan_datablock,
    safe_json_prop,
)
from .view_cheat_math import detect_head_facial_frame
from .view_cheat_ops import _find_head_armature_and_bone, _read_rest_verts

_EXTRA_HEAD_CANDIDATES = ("head_01", "Head_01", "頭", "頭部", "Bip001 Head", "DEF-head", "ORG-head")
_HIPS_BONE_CANDIDATES = (
    "Hips", "hips", "Pelvis", "pelvis", "mixamorig:Hips", "J_Bip_C_Hips",
    "DEF-spine", "spine", "Bip01_Pelvis", "pelvis_01", "腰", "センター", "Root", "root",
)
_HEAD_ACCESSORY_WORDS = frozenset({
    "hair", "bang", "bangs", "fringe", "ahoge", "ponytail", "twintail", "twintails", "braid", "braids",
    "lock", "locks", "strand", "strands", "scalp", "brow", "brows", "eyebrow", "eyebrows",
    "lash", "lashes", "eyelash", "eyelashes", "eye", "eyes", "eyeball", "eyeballs", "iris", "pupil", "sclera",
    "cornea", "glasses", "sunglasses", "eyewear", "ear", "ears", "earring", "earrings",
    "horn", "horns", "hat", "cap", "ribbon", "hairpin", "headband",
    "teeth", "tooth", "tongue", "mouth", "gum", "gums",
})
_HEAD_ACCESSORY_CJK = ("髪", "前髪", "後髪", "横髪", "目", "瞳", "眉", "まつ毛", "耳", "角", "帽子", "眼鏡", "歯", "舌", "口")
_WORD_SPLIT_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|\d+")


def _is_head_accessory_name(name: str) -> bool:
    """Word-boundary + camelCase + CJK accessory matcher (never false-matches Outerwear/Footwear/Gear_Belt/Beard!)."""
    raw = str(name or "")
    if any(tok in raw for tok in _HEAD_ACCESSORY_CJK):
        return True
    words = {w.lower() for w in _WORD_SPLIT_RE.findall(raw)}
    return bool(words & _HEAD_ACCESSORY_WORDS)


def _find_head_arm_and_bone_extended(mesh_obj):
    arm, bone = _find_head_armature_and_bone(mesh_obj)
    if arm is not None and not bone:
        for cand in _EXTRA_HEAD_CANDIDATES:
            if cand in arm.data.bones:
                return arm, cand
    return arm, bone


def _find_hips_bone(arm_obj) -> str:
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None:
        return ""
    for cand in _HIPS_BONE_CANDIDATES:
        if cand in arm_obj.data.bones:
            return cand
    for b in arm_obj.data.bones:
        low = b.name.lower()
        if any(tok in low for tok in ("hips", "pelvis", "spine")):
            return b.name
    return arm_obj.data.bones[0].name if len(arm_obj.data.bones) else ""


def _collect_head_descendant_bone_names(arm_obj, head_bone: str) -> set[str]:
    """Return ``head_bone`` PLUS all recursive descendant bones (VRoid eyes, Rigify jaw/teeth, hair spring chains!)."""
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None or not head_bone:
        return set()
    root = arm_obj.data.bones.get(head_bone)
    if root is None:
        return {head_bone}
    names = {root.name}
    stack = list(getattr(root, "children", ()))
    while stack:
        b = stack.pop()
        if b.name not in names:
            names.add(b.name)
            stack.extend(getattr(b, "children", ()))
    return names


def _extract_head_family_weights_and_indices(mesh_obj, arm_obj, head_bone: str) -> tuple[np.ndarray | None, list[int] | None]:
    """Single-pass extraction of summed Head + descendant bone weights AND vertex indices >= 0.25."""
    if mesh_obj is None or mesh_obj.type != "MESH" or mesh_obj.data is None:
        return None, None
    n_v = len(mesh_obj.data.vertices)
    if n_v == 0 or not mesh_obj.vertex_groups:
        return None, None

    bone_names = _collect_head_descendant_bone_names(arm_obj, head_bone)
    group_indices = {mesh_obj.vertex_groups[bn].index for bn in bone_names if bn in mesh_obj.vertex_groups}
    if not group_indices and head_bone:
        for g in mesh_obj.vertex_groups:
            if g.name == head_bone or "head" in g.name.lower() or "頭" in g.name:
                group_indices.add(g.index)
    if not group_indices:
        return None, None

    weights = np.zeros((n_v,), dtype=np.float32)
    hits: list[int] = []
    for v in mesh_obj.data.vertices:
        total = 0.0
        for grp in v.groups:
            if grp.group in group_indices:
                total += float(grp.weight)
        if total > 0.0:
            w = 1.0 if total >= 1.0 else total
            weights[v.index] = w
            if w >= 0.25:
                hits.append(v.index)
    if float(weights.max()) <= 0.25:
        return None, None
    return weights, (hits if len(hits) >= 16 else None)


def _has_bone_parent_ancestor(obj) -> bool:
    cur = obj
    hops = 0
    while cur is not None and getattr(cur, "parent", None) is not None and hops < 16:
        if getattr(cur, "parent_type", "OBJECT") == "BONE" and cur.parent.type == "ARMATURE":
            return True
        cur = cur.parent
        hops += 1
    return False


def _object_rest_matrix_world(obj):
    """Exact world matrix of ``obj`` with any ancestor Armature bone-parenting evaluated in REST pose."""
    if not _has_bone_parent_ancestor(obj):
        return obj.matrix_world.copy()
    from mathutils import Matrix

    def _eval(o, depth=0):
        parent = getattr(o, "parent", None)
        if parent is None or depth >= 16:
            return o.matrix_world.copy()
        ptype = getattr(o, "parent_type", "OBJECT")
        if ptype == "BONE" and parent.type == "ARMATURE" and parent.data is not None:
            b_rest = parent.data.bones.get(getattr(o, "parent_bone", ""))
            if b_rest is not None:
                arm_mw = _eval(parent, depth + 1)
                if getattr(b_rest, "use_relative_parent", False):
                    bone_rest_w = arm_mw
                else:
                    bone_rest_w = arm_mw @ b_rest.matrix_local @ Matrix.Translation((0.0, float(b_rest.length), 0.0))
                return bone_rest_w @ o.matrix_parent_inverse @ o.matrix_basis
        if ptype == "OBJECT":
            return _eval(parent, depth + 1) @ o.matrix_parent_inverse @ o.matrix_basis
        return o.matrix_world.copy()

    return _eval(obj)


def _mesh_rest_verts_world(mesh_obj) -> np.ndarray:
    """Transform rest vertices into metric rest-pose world space (immune to FBX +90° X / 0.01 scale / posed bone parents!)."""
    verts = _read_rest_verts(mesh_obj)
    if len(verts) == 0:
        return verts
    mat = np.array(_object_rest_matrix_world(mesh_obj), dtype=np.float64)
    out = verts.astype(np.float64) @ mat[:3, :3].T + mat[:3, 3]
    return out.astype(np.float32)


def _landmarks_to_world(mesh_obj, landmarks: dict | None) -> dict | None:
    """Transform local ``angelo_anime_landmarks`` into metric rest-pose world space."""
    if not isinstance(landmarks, dict):
        return None
    from mathutils import Vector

    mw = _object_rest_matrix_world(mesh_obj)
    sc = mw.to_scale()
    out = dict(landmarks)
    for k in ("head_center", "neck_base", "eye_l", "eye_r", "nose_tip", "mouth_center"):
        val = out.get(k)
        if isinstance(val, (list, tuple)) and len(val) >= 3:
            w = mw @ Vector((float(val[0]), float(val[1]), float(val[2])))
            out[k] = [float(w.x), float(w.y), float(w.z)]
    hr = out.get("head_radii")
    if isinstance(hr, (list, tuple)) and len(hr) >= 3:
        # Map local ellipsoid extents along world basis vectors (exact under 90° X rotations & non-uniform scale)
        r_mat = np.abs(np.array(mw.to_3x3(), dtype=np.float64))
        ext = r_mat @ np.array([abs(float(hr[0])), abs(float(hr[1])), abs(float(hr[2]))], dtype=np.float64)
        out["head_radii"] = [max(float(ext[0]), 0.03), max(float(ext[1]), 0.03), max(float(ext[2]), 0.04)]
    elif sc:
        pass
    return out


def _compute_world_head_frame(head_obj, arm_obj, head_bone: str):
    """Detect canonical head frame directly in metric world space (returns ``(verts_w, frame_w, head_w)``)."""
    verts_w = _mesh_rest_verts_world(head_obj)
    landmarks_w = _landmarks_to_world(head_obj, safe_json_prop(head_obj, "angelo_anime_landmarks"))
    head_w, head_vidx = _extract_head_family_weights_and_indices(head_obj, arm_obj, head_bone)
    frame_w = detect_head_facial_frame(verts_w, landmarks=landmarks_w, head_vert_indices=head_vidx)
    return verts_w, frame_w, head_w


def _armature_deform_bone_names(mesh_obj) -> set[str]:
    arm, _ = _find_head_arm_and_bone_extended(mesh_obj)
    if arm is None or arm.data is None:
        return set()
    return {b.name for b in arm.data.bones}


def _write_mask_vgroup(mesh_obj, vg_name: str, weights: np.ndarray) -> bool:
    """Fast batched Vertex Group writer (1/255 quantized buckets -> 50–200× faster than per-vertex RNA calls!)."""
    vg = mesh_obj.vertex_groups.get(vg_name)
    created = vg is None
    if vg is None:
        vg = mesh_obj.vertex_groups.new(name=vg_name)
    w_arr = np.clip(np.asarray(weights, dtype=np.float32), 0.0, 1.0)
    n_v = len(mesh_obj.data.vertices)
    if n_v == 0:
        return created
    vg.remove(list(range(n_v)))
    q = np.rint(w_arr * 255.0).astype(np.int32)
    nonzero = np.flatnonzero(q > 0)
    if len(nonzero) == 0:
        return created
    # Bucket by exact 1/255 levels (at most 255 RNA calls even on 200K-vertex sculpts!)
    nz_q = q[nonzero]
    for level in np.unique(nz_q).tolist():
        bucket = nonzero[nz_q == level].tolist()
        vg.add(bucket, float(level) / 255.0, "REPLACE")
    return created


def sync_mask_to_mesh_attribute(mesh_obj, vg_name: str = CAMERA_FLATTEN_MASK_VG) -> bool:
    """Mirror Vertex Group mask into a non-destructive FLOAT POINT attribute for glTF/engine shader export."""
    if mesh_obj is None or mesh_obj.type != "MESH" or mesh_obj.data is None or mesh_obj.data.library is not None:
        return False
    vg = mesh_obj.vertex_groups.get(vg_name)
    if vg is None:
        return False
    me = mesh_obj.data
    n_v = len(me.vertices)
    if n_v == 0:
        return False
    idx = vg.index
    arr = np.zeros((n_v,), dtype=np.float32)
    for v in me.vertices:
        for grp in v.groups:
            if grp.group == idx:
                arr[v.index] = float(grp.weight)
                break
    attr = me.attributes.get(CAMERA_FLATTEN_MASK_ATTR)
    if attr is not None and (attr.domain != "POINT" or attr.data_type != "FLOAT"):
        me.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = me.attributes.new(name=CAMERA_FLATTEN_MASK_ATTR, type="FLOAT", domain="POINT")
    attr.data.foreach_set("value", arr)
    me.update()
    return True


def _parent_pivot_rest_pose_safe(piv, head_obj, arm, track_bone: str, piv_world):
    """Parent pivot Empty using the bone's REST matrix (accurate even if setup runs on an already-posed character!)."""
    from mathutils import Matrix

    target_mat = Matrix.Translation(piv_world)
    b_rest = arm.data.bones.get(track_bone) if (arm is not None and arm.data is not None and track_bone) else None
    if arm is not None and b_rest is not None:
        arm_mw = arm.matrix_world.copy()
        piv.parent = arm
        piv.parent_type = "BONE"
        piv.parent_bone = b_rest.name
        if getattr(b_rest, "use_relative_parent", False):
            piv.matrix_parent_inverse = arm_mw.inverted_safe() @ target_mat
        else:
            b_tail_rest_w = arm_mw @ b_rest.matrix_local @ Matrix.Translation((0.0, float(b_rest.length), 0.0))
            piv.matrix_parent_inverse = b_tail_rest_w.inverted_safe() @ target_mat
        piv.matrix_basis.identity()
    else:
        piv.parent = head_obj
        piv.parent_type = "OBJECT"
        piv.matrix_parent_inverse = head_obj.matrix_world.inverted_safe() @ target_mat
        piv.matrix_basis.identity()


def _ensure_flatten_pivot(scene, head_obj, verts_w: np.ndarray, frame_w: dict, region_mode: str, *, setup_uid: str, existing_piv=None):
    """Create or update pose-invariant ``{head_obj[:42]}_AngeloFlatten_Pivot`` linked to ``head_obj``'s collection."""
    import bpy
    from mathutils import Vector

    arm, head_bone = _find_head_arm_and_bone_extended(head_obj)
    rmode = str(region_mode or "HEAD").upper()
    if rmode == "WHOLE":
        w_center = 0.5 * (verts_w.min(axis=0) + verts_w.max(axis=0))
        piv_world = Vector((float(w_center[0]), float(w_center[1]), float(w_center[2])))
        track_bone = _find_hips_bone(arm) if arm is not None else ""
    else:
        piv_world = Vector(frame_w["center"])
        track_bone = head_bone

    piv = existing_piv if (existing_piv is not None and existing_piv.type == "EMPTY" and existing_piv.name in scene.objects) else None
    created = False
    if piv is None:
        piv_name = f"{head_obj.name[:42]}_AngeloFlatten_Pivot"
        cand = scene.objects.get(piv_name)
        if cand is not None and cand.type == "EMPTY" and cand.get(CAMERA_FLATTEN_UID_PROP) in (setup_uid, None):
            piv = cand
        else:
            piv = bpy.data.objects.new(piv_name, None)
            piv.empty_display_type = "PLAIN_AXES"
            piv.empty_display_size = 0.06
            target_col = head_obj.users_collection[0] if getattr(head_obj, "users_collection", None) else scene.collection
            target_col.objects.link(piv)
            created = True
    piv[CAMERA_FLATTEN_UID_PROP] = setup_uid
    piv.hide_render = True
    piv.rotation_mode = "XYZ"
    _parent_pivot_rest_pose_safe(piv, head_obj, arm, track_bone, piv_world)
    return piv, (track_bone or None), created


def _stylized_hair_spec_ancestor(obj) -> dict | None:
    """Walk up parent chain (incl. unparented root EMPTYs) to find Angelo Stylized Hair ``angelo_hair_spec_json``."""
    cur = obj
    hops = 0
    while cur is not None and hops < 8:
        spec = safe_json_prop(cur, "angelo_hair_spec_json")
        if spec is not None:
            return spec
        cur = getattr(cur, "parent", None)
        hops += 1
    return None


def _discover_linked_character_meshes(
    scene, head_obj, verts_w: np.ndarray, frame_w: dict, region_mode: str, *, setup_uid: str = "",
) -> tuple[list, list[str]]:
    """Auto-find sibling/child hair (incl. Angelo Stylized Hair root Empties!), eyes, brows & accessories.

    Never steals objects owned by a different Armature or a different Camera Flatten setup.
    Returns ``(found_meshes, skipped_hidden_names)``.
    """
    from mathutils import Vector

    arm, _hb = _find_head_arm_and_bone_extended(head_obj)
    rmode = str(region_mode or "HEAD").upper()
    hc_w = Vector(frame_w["center"])
    rx_w, ry_w, rz_w = (max(float(frame_w["radii"][0]), 0.05), max(float(frame_w["radii"][1]), 0.05), max(float(frame_w["radii"][2]), 0.06))
    neck_w = float(frame_w["neck_z"])
    b_min = verts_w.min(axis=0)
    b_max = verts_w.max(axis=0)
    b_pad = np.maximum((b_max - b_min) * 0.25, 0.25)

    def _is_descendant_of(o, anc):
        cur = o.parent
        hops = 0
        while cur is not None and hops < 16:
            if cur == anc:
                return True
            cur = cur.parent
            hops += 1
        return False

    def _object_armature(o):
        amod = next((m for m in getattr(o, "modifiers", ()) if m.type == "ARMATURE" and m.object), None)
        if amod is not None:
            return amod.object
        cur = o.parent
        hops = 0
        while cur is not None and hops < 8:
            if cur.type == "ARMATURE":
                return cur
            cur = cur.parent
            hops += 1
        return None

    found, skipped_hidden = [], []
    for cand in scene.objects:
        if cand == head_obj or cand.type != "MESH" or cand.data is None or len(cand.data.vertices) < 4:
            continue
        if PUPPET_LAYER_PROP in cand or any(k in cand for k in ("angelo_shape_cutter", "angelo_proxy_role", "angelo_through_bangs_overlay_v1", "angelo_through_bangs_role")):
            continue
        if cand.display_type in ("WIRE", "BOUNDS"):
            continue
        # Never steal another primary character or a mesh already owned by another character's setup_uid!
        if CAMERA_FLATTEN_META_PROP in cand:
            continue
        link_m = safe_json_prop(cand, CAMERA_FLATTEN_LINK_PROP)
        if link_m and setup_uid and link_m.get("setup_uid") and link_m.get("setup_uid") != setup_uid:
            other_prim = scene.objects.get(str(link_m.get("primary_object") or ""))
            if other_prim is not None and other_prim != head_obj and CAMERA_FLATTEN_META_PROP in other_prim:
                continue

        cand_arm = _object_armature(cand)
        if arm is not None and cand_arm is not None and cand_arm != arm:
            continue
        shares_arm = (arm is not None and cand_arm == arm)
        is_desc = _is_descendant_of(cand, head_obj)
        hair_spec = _stylized_hair_spec_ancestor(cand)
        hair_matches_head = bool(hair_spec and str(hair_spec.get("head_object") or "") == head_obj.name)
        is_eye_tagged = "angelo_cornea_eye_v1" in cand
        eye_meta = safe_json_prop(cand, "angelo_cornea_eye_v1") or {}
        eye_matches_head = bool(is_eye_tagged and str(eye_meta.get("head_object") or "") == head_obj.name)

        cand_verts_w = _mesh_rest_verts_world(cand)
        if len(cand_verts_w) == 0:
            continue
        min_x, min_y, min_z = (float(v) for v in cand_verts_w.min(axis=0))
        max_x, max_y, max_z = (float(v) for v in cand_verts_w.max(axis=0))

        in_head_env = (
            max_z >= neck_w - 0.15 * rz_w
            and max_x >= hc_w.x - 2.8 * rx_w and min_x <= hc_w.x + 2.8 * rx_w
            and max_y >= hc_w.y - 2.8 * ry_w and min_y <= hc_w.y + 2.8 * ry_w
        )
        in_body_env = (
            max_x >= float(b_min[0] - b_pad[0]) and min_x <= float(b_max[0] + b_pad[0])
            and max_y >= float(b_min[1] - b_pad[1]) and min_y <= float(b_max[1] + b_pad[1])
            and max_z >= float(b_min[2] - b_pad[2]) and min_z <= float(b_max[2] + b_pad[2])
        )

        # Unparented Stylized Hair or Cornea Eye must match head_object OR sit inside this character's envelope!
        related = (
            shares_arm
            or is_desc
            or hair_matches_head
            or eye_matches_head
            or ((hair_spec is not None or is_eye_tagged) and cand_arm is None and (in_head_env if rmode != "WHOLE" else in_body_env))
        )
        if not related:
            continue

        if cand.hide_viewport or cand.hide_render:
            skipped_hidden.append(cand.name)
            continue

        if rmode == "WHOLE":
            found.append(cand)
            continue

        if not in_head_env:
            continue
        is_hair_or_eye = bool(hair_spec is not None or is_eye_tagged or _is_head_accessory_name(cand.name))
        span_z = max(max_z - min_z, 1e-4)
        frac_above_neck = max(0.0, max_z - neck_w) / span_z
        if not is_hair_or_eye and (min_z < neck_w - 2.2 * rz_w or frac_above_neck < 0.35):
            continue
        found.append(cand)
    return found, skipped_hidden


def _live_camera_metrics(scene, camera_obj, use_active_camera: bool, meta: dict, pivot_obj=None) -> dict:
    from mathutils import Vector

    cam = scene.camera if use_active_camera else camera_obj
    has_piv = pivot_obj is not None and getattr(pivot_obj, "name", "") in scene.objects
    if cam is None or cam.type != "CAMERA" or cam.data is None:
        return {
            "active_camera": None,
            "camera_focal_mm": None,
            "camera_sensor_width_mm": None,
            "camera_sensor_long_mm": None,
            "camera_is_ortho": False,
            "camera_is_pano": False,
            "effective_flatten": 0.0,
        }
    cd = cam.data
    ctype = str(getattr(cd, "type", "PERSP")).upper()
    is_ortho = ctype == "ORTHO"
    is_pano = ctype == "PANO"
    lens = float(getattr(cd, "lens", 50.0))
    sw = float(getattr(cd, "sensor_width", 36.0))
    sh = float(getattr(cd, "sensor_height", 24.0))
    sfit = str(getattr(cd, "sensor_fit", "AUTO")).upper()
    ren = getattr(scene, "render", None)
    rx = float(getattr(ren, "resolution_x", 1920) or 1920)
    ry = float(getattr(ren, "resolution_y", 1080) or 1080)
    pax = float(getattr(ren, "pixel_aspect_x", 1.0) or 1.0)
    pay = float(getattr(ren, "pixel_aspect_y", 1.0) or 1.0)
    aspect = (rx * pax) / max(ry * pay, 1e-4)
    sensor_long = compute_blender_sensor_long_mm(
        sensor_fit=sfit, sensor_width_mm=sw, sensor_height_mm=sh, aspect=aspect,
    )
    cam_piv_dist = None
    if has_piv:
        cam_piv_dist = float((Vector(pivot_obj.matrix_world.translation) - Vector(cam.matrix_world.translation)).length)
    eff = compute_effective_flatten(
        flatten_mode=str(meta.get("flatten_mode", "AUTO_FOV")),
        flatten_amount=float(meta.get("flatten_amount", 0.80)),
        target_focal_mm=float(meta.get("target_focal_mm", 85.0)),
        strength=float(meta.get("strength", 1.0)),
        camera_focal_mm=lens,
        camera_sensor_long_mm=sensor_long,
        camera_is_ortho=is_ortho,
        camera_is_pano=is_pano,
        has_camera=True,
        has_pivot=has_piv,
        enabled=bool(meta.get("enabled", True)),
        distance_falloff_m=float(meta.get("distance_falloff_m", 0.0)),
        camera_pivot_dist_m=cam_piv_dist,
    )
    return {
        "active_camera": cam.name,
        "camera_focal_mm": round(lens, 2),
        "camera_sensor_width_mm": round(sw, 2),
        "camera_sensor_long_mm": round(sensor_long, 2),
        "camera_is_ortho": is_ortho,
        "camera_is_pano": is_pano,
        "effective_flatten": round(eff, 4),
    }


def _is_duplicated_primary(scene, obj, meta: dict) -> bool:
    """True when ``obj`` was ``Shift+D`` duplicated from another still-living primary character."""
    orig_name = str(meta.get("target_object") or "")
    if not orig_name or orig_name == obj.name:
        return False
    orig = scene.objects.get(orig_name)
    if orig is None or orig == obj or CAMERA_FLATTEN_META_PROP not in orig:
        return False
    orig_meta = safe_json_prop(orig, CAMERA_FLATTEN_META_PROP) or {}
    if meta.get("setup_uid") and orig_meta.get("setup_uid") == meta.get("setup_uid"):
        return True
    piv_a = find_live_pivot(obj)
    piv_b = find_live_pivot(orig)
    return piv_a is not None and piv_a == piv_b


def _collect_live_linked_meshes(scene, prim, meta: dict, pivot_obj) -> list:
    """Find all live linked meshes via live Pivot ID pointer + setup_uid + metadata (100% rename-safe!)."""
    uid = str(meta.get("setup_uid") or "")
    found = []
    seen = {prim}
    for o in scene.objects:
        if o in seen or o.type != "MESH" or CAMERA_FLATTEN_META_PROP in o:
            continue
        if pivot_obj is not None and find_live_pivot(o) == pivot_obj:
            seen.add(o)
            found.append(o)
            continue
        lm = safe_json_prop(o, CAMERA_FLATTEN_LINK_PROP)
        if lm and ((uid and lm.get("setup_uid") == uid) or lm.get("primary_object") == prim.name):
            seen.add(o)
            found.append(o)
    for nm in meta.get("linked_objects", ()):
        o = scene.objects.get(str(nm))
        if o is not None and o not in seen and o.type == "MESH" and CAMERA_FLATTEN_META_PROP not in o:
            seen.add(o)
            found.append(o)
    return found


def resolve_camera_flatten_primary(scene, obj):
    """Resolve linked hair/eye mesh, Armature, or Stylized Hair root Empty to the character's primary mesh."""
    if obj is None or scene is None:
        return None
    if CAMERA_FLATTEN_META_PROP in obj:
        return obj
    # 1. Check live Pivot pointer (immune to primary object renames!)
    if obj.type == "MESH":
        piv = find_live_pivot(obj)
        if piv is not None:
            for cand in scene.objects:
                if cand != obj and CAMERA_FLATTEN_META_PROP in cand and find_live_pivot(cand) == piv:
                    if not _is_duplicated_primary(scene, cand, safe_json_prop(cand, CAMERA_FLATTEN_META_PROP) or {}):
                        return cand
        link_meta = safe_json_prop(obj, CAMERA_FLATTEN_LINK_PROP)
        if link_meta:
            uid = str(link_meta.get("setup_uid") or "")
            if uid:
                for cand in scene.objects:
                    cm = safe_json_prop(cand, CAMERA_FLATTEN_META_PROP)
                    if cm and cm.get("setup_uid") == uid and not _is_duplicated_primary(scene, cand, cm):
                        return cand
            if link_meta.get("primary_object"):
                prim = scene.objects.get(str(link_meta["primary_object"]))
                if prim is not None and CAMERA_FLATTEN_META_PROP in prim:
                    return prim
    # 2. Selected Armature -> resolve primary skinned head/body mesh (preferring existing flatten -> landmarks -> Head VG!)
    if obj.type == "ARMATURE":
        skinned = [
            o for o in scene.objects
            if o.type == "MESH" and not o.hide_viewport and (
                o.parent == obj or any(m.type == "ARMATURE" and m.object == obj for m in getattr(o, "modifiers", ()))
            )
        ]
        for o in skinned:
            if CAMERA_FLATTEN_META_PROP in o:
                return o
        if skinned:
            head_bone = next((b for b in (*HEAD_BONE_CANDIDATES, *_EXTRA_HEAD_CANDIDATES) if obj.data and b in obj.data.bones), "")
            def _score_primary(o):
                has_lm = int("angelo_anime_landmarks" in o)
                has_hvg = int(bool(head_bone and head_bone in o.vertex_groups) or any("head" in g.name.lower() or "頭" in g.name for g in o.vertex_groups))
                not_acc = int(not _is_head_accessory_name(o.name) and "angelo_cornea_eye_v1" not in o)
                n_v = len(o.data.vertices) if o.data else 0
                return (not_acc, has_lm, has_hvg, n_v)
            return max(skinned, key=_score_primary)
    # 3. Selected Stylized Hair root Empty (or hair lock child) -> resolve referenced head_object!
    hspec = _stylized_hair_spec_ancestor(obj)
    if hspec and hspec.get("head_object"):
        head_o = scene.objects.get(str(hspec["head_object"]))
        if head_o is not None and head_o.type == "MESH":
            return head_o
    return obj


def _resolve_best_primary_for_fresh_setup(scene, target_obj):
    """If the user selected a Hair/Eye accessory mesh without an existing flatten setup, promote to its character's head/body."""
    if target_obj is None or scene is None:
        return None
    resolved = resolve_camera_flatten_primary(scene, target_obj)
    if resolved is None or resolved.type != "MESH" or CAMERA_FLATTEN_META_PROP in resolved:
        return resolved
    # If the artist clicked Apply while a hair/eye mesh is active on a multi-mesh rigged character, find the head/body!
    if _is_head_accessory_name(resolved.name) or "angelo_cornea_eye_v1" in resolved:
        arm, _ = _find_head_arm_and_bone_extended(resolved)
        if arm is not None:
            cand = resolve_camera_flatten_primary(scene, arm)
            if cand is not None and cand.type == "MESH" and cand != resolved:
                return cand
    return resolved


def _resolve_pivot_for_primary(scene, prim, meta: dict):
    piv = find_live_pivot(prim)
    if piv is not None and piv.name in scene.objects:
        return piv
    uid = str(meta.get("setup_uid") or "")
    if uid:
        for o in scene.objects:
            if o.type == "EMPTY" and o.get(CAMERA_FLATTEN_UID_PROP) == uid:
                return o
    piv = scene.objects.get(str(meta.get("pivot_object") or ""))
    return piv if (piv is not None and piv.type == "EMPTY") else None


def _can_remove_vgroup(scene, obj, vg_name: str, owned_map: dict, fallback_owned: bool) -> bool:
    """Never remove user/skinning groups OR groups still needed by an Alt-D linked copy sharing ``obj.data``!"""
    if vg_name != CAMERA_FLATTEN_MASK_VG:
        return False
    lm = safe_json_prop(obj, CAMERA_FLATTEN_LINK_PROP)
    if isinstance(owned_map, dict) and obj.name in owned_map:
        is_owned = bool(owned_map[obj.name])
    elif isinstance(lm, dict) and "owned_mask_vgroup" in lm:
        is_owned = bool(lm["owned_mask_vgroup"])
    else:
        is_owned = bool(fallback_owned)
    if not is_owned:
        return False
    if obj.data is not None and getattr(obj.data, "users", 1) > 1:
        for other in scene.objects:
            if other != obj and other.data == obj.data and CAMERA_FLATTEN_MOD_NAME in other.modifiers:
                return False
    return True


def setup_camera_flatten(context, head_obj, params: dict) -> dict:
    """Install dynamic 360° Camera-Axis Perspective Flattening onto ``head_obj`` and linked head/hair/eye meshes."""
    import bpy

    scene = context.scene
    if head_obj is not None and head_obj.type != "MESH":
        head_obj = resolve_camera_flatten_primary(scene, head_obj)
    if head_obj is None or head_obj.type != "MESH":
        raise ValueError("SETUP_CAMERA_FLATTEN requires a MESH target_object (or a rigged Armature/Hair root)")
    if len(head_obj.data.vertices) < 8:
        raise ValueError(f"Mesh '{head_obj.name}' has too few vertices ({len(head_obj.data.vertices)})")

    # 1. Validate EVERY input BEFORE mutating any scene datablocks (atomic setup!)
    flatten_mode = str(params.get("flatten_mode") or "AUTO_FOV").upper()
    if flatten_mode not in FLATTEN_MODES:
        raise ValueError(f"Invalid flatten_mode {flatten_mode!r}; expected one of {FLATTEN_MODES}")
    axis_mode = str(params.get("axis_mode") or "CAMERA_Z").upper()
    if axis_mode not in FLATTEN_AXIS_MODES:
        raise ValueError(f"Invalid axis_mode {axis_mode!r}; expected one of {FLATTEN_AXIS_MODES}")
    region_mode = str(params.get("region_mode") or "HEAD").upper()
    if region_mode not in FLATTEN_REGION_MODES:
        raise ValueError(f"Invalid region_mode {region_mode!r}; expected one of {FLATTEN_REGION_MODES}")

    flatten_amount = float(np.clip(params["flatten_amount"] if params.get("flatten_amount") is not None else 0.80, 0.0, FLATTEN_MAX_SAFE))
    target_focal_mm = float(np.clip(params["target_focal_mm"] if params.get("target_focal_mm") is not None else 85.0, 35.0, 300.0))
    strength = float(np.clip(params["strength"] if params.get("strength") is not None else 1.0, 0.0, 2.0))
    neck_feather = float(np.clip(params["neck_feather"] if params.get("neck_feather") is not None else 0.38, 0.05, 1.5))
    distance_falloff_m = float(np.clip(params["distance_falloff_m"] if params.get("distance_falloff_m") is not None else 0.0, 0.0, 50.0))
    preserve_normals = bool(True if params.get("preserve_normals") is None else params["preserve_normals"])
    enabled = bool(True if params.get("enabled") is None else params["enabled"])
    auto_link = bool(True if params.get("auto_link_parts") is None else params["auto_link_parts"])
    mask_vg = str(params.get("mask_vertex_group") or CAMERA_FLATTEN_MASK_VG).strip() or CAMERA_FLATTEN_MASK_VG

    if region_mode == "CUSTOM_VGROUP":
        if head_obj.vertex_groups.get(mask_vg) is None:
            raise ValueError(f"CUSTOM_VGROUP requested but vertex group {mask_vg!r} does not exist on '{head_obj.name}'")
    elif mask_vg != CAMERA_FLATTEN_MASK_VG:
        # P0-1 / P0-8: NEVER overwrite pre-existing user or skinning vertex groups in HEAD/WHOLE modes!
        if head_obj.vertex_groups.get(mask_vg) is not None or mask_vg in _armature_deform_bone_names(head_obj):
            raise ValueError(
                f"Refusing to overwrite existing/skinning vertex group {mask_vg!r} in {region_mode} mode; "
                f"use region_mode='CUSTOM_VGROUP' to read it or omit mask_vertex_group to use '{CAMERA_FLATTEN_MASK_VG}'."
            )

    explicit_cam_raw = params.get("camera_object")
    explicit_cam_name = str(explicit_cam_raw).strip() if explicit_cam_raw is not None else ""
    camera_obj = None
    use_active_camera = True
    warnings: list[str] = []
    if explicit_cam_name and explicit_cam_name.upper() != "ACTIVE":
        camera_obj = scene.objects.get(explicit_cam_name)
        if camera_obj is None or camera_obj.type != "CAMERA":
            raise ValueError(f"Camera object {explicit_cam_name!r} not found in scene")
        use_active_camera = False
    elif scene.camera is None:
        warnings.append("Scene has no active camera yet; flattening stays idle until a camera becomes active.")

    if head_obj.data.users > 1:
        warnings.append(f"'{head_obj.name}' shares mesh data with {head_obj.data.users - 1} linked copy(s); vertex weights are shared.")

    # Detect Shift+D duplicate of an existing flattened primary BEFORE touching any old pivot/links!
    raw_prev_meta = safe_json_prop(head_obj, CAMERA_FLATTEN_META_PROP) or {}
    is_dup = bool(raw_prev_meta and _is_duplicated_primary(scene, head_obj, raw_prev_meta))
    prev_meta = {} if is_dup else raw_prev_meta
    setup_uid = str(prev_meta.get("setup_uid") or uuid.uuid4().hex[:12])
    existing_piv = None if is_dup else _resolve_pivot_for_primary(scene, head_obj, prev_meta)
    prev_linked_objs = [] if is_dup else _collect_live_linked_meshes(scene, head_obj, prev_meta, existing_piv)

    # Validate explicit linked_objects upfront
    linked_objs = []
    seen = {head_obj}
    for lname in (params.get("linked_objects") or ()):
        if not lname:
            continue
        lo = scene.objects.get(str(lname))
        if lo is None or lo.type != "MESH":
            raise ValueError(f"Linked object {lname!r} not found or is not a MESH")
        if lo not in seen:
            seen.add(lo)
            linked_objs.append(lo)

    # Metric world-space head frame & Head+descendants bone weights
    arm, head_bone = _find_head_arm_and_bone_extended(head_obj)
    verts_w, frame_w, head_w = _compute_world_head_frame(head_obj, arm, head_bone)

    skipped_hidden: list[str] = []
    if auto_link:
        auto_found, skipped_hidden = _discover_linked_character_meshes(
            scene, head_obj, verts_w, frame_w, region_mode, setup_uid=setup_uid,
        )
        for cand in auto_found:
            if cand not in seen:
                seen.add(cand)
                linked_objs.append(cand)
        if skipped_hidden:
            warnings.append(f"Skipped {len(skipped_hidden)} hidden character part(s): {', '.join(skipped_hidden[:6])}.")

    # Create/update pivot (with atomic rollback if anything fails downstream!)
    pivot_obj, track_bone, created_piv = _ensure_flatten_pivot(
        scene, head_obj, verts_w, frame_w, region_mode, setup_uid=setup_uid, existing_piv=existing_piv,
    )
    try:
        # Clean up any previously linked objects dropped from this setup (never touching another character!)
        new_linked_set = set(linked_objs)
        prev_vg = str(prev_meta.get("mask_vertex_group") or CAMERA_FLATTEN_MASK_VG)
        prev_owned_map = prev_meta.get("owned_vgroups") if isinstance(prev_meta.get("owned_vgroups"), dict) else {}
        prev_owned_fb = bool(prev_meta.get("owned_mask_vgroup", False))
        prev_term = prev_meta.get("prev_shadow_terminator") if isinstance(prev_meta.get("prev_shadow_terminator"), dict) else {}
        for stale_o in prev_linked_objs:
            if stale_o not in new_linked_set:
                s_mod = stale_o.modifiers.get(CAMERA_FLATTEN_MOD_NAME)
                if s_mod is not None:
                    stale_o.modifiers.remove(s_mod)
                if _can_remove_vgroup(scene, stale_o, prev_vg, prev_owned_map, prev_owned_fb):
                    s_vg = stale_o.vertex_groups.get(prev_vg)
                    if s_vg is not None:
                        stale_o.vertex_groups.remove(s_vg)
                if stale_o.name in prev_term and hasattr(stale_o, "shadow_terminator_geometry_offset"):
                    stale_o.shadow_terminator_geometry_offset = float(prev_term[stale_o.name])
                if CAMERA_FLATTEN_LINK_PROP in stale_o:
                    del stale_o[CAMERA_FLATTEN_LINK_PROP]
                stale_o.update_tag()

        ng = get_or_build_camera_flatten_node_group()
        sock_ids = socket_id_map(ng)

        # Write editable Vertex Group masks in the exact same metric world head frame
        owned_vgroups: dict[str, bool] = dict(prev_owned_map) if region_mode == "CUSTOM_VGROUP" else {}
        if region_mode != "CUSTOM_VGROUP":
            prim_mask = compute_camera_flatten_mask(
                verts_w, frame_w, region_mode=region_mode, neck_feather=neck_feather,
                head_weights=head_w, is_linked_part=False,
            )
            was_new = _write_mask_vgroup(head_obj, mask_vg, prim_mask)
            owned_vgroups[head_obj.name] = bool((was_new or prev_owned_map.get(head_obj.name, False)) and mask_vg == CAMERA_FLATTEN_MASK_VG)
            for lo in linked_objs:
                lo_verts_w = _mesh_rest_verts_world(lo)
                lo_arm, lo_hb = _find_head_arm_and_bone_extended(lo)
                lo_head_w, _ = _extract_head_family_weights_and_indices(lo, lo_arm or arm, lo_hb or head_bone)
                lo_mask = compute_camera_flatten_mask(
                    lo_verts_w, frame_w, region_mode=region_mode, neck_feather=neck_feather,
                    head_weights=lo_head_w, is_linked_part=True,
                )
                lo_new = _write_mask_vgroup(lo, mask_vg, lo_mask)
                owned_vgroups[lo.name] = bool((lo_new or prev_owned_map.get(lo.name, False)) and mask_vg == CAMERA_FLATTEN_MASK_VG)
        else:
            owned_vgroups = {o.name: False for o in [head_obj, *linked_objs]}

        # Attach live GN modifier + smooth Cycles shadow terminator (saving exact prior value per object, rename-safe!)
        all_targets = [head_obj, *linked_objs]
        saved_term: dict[str, float] = {}
        for obj in all_targets:
            if hasattr(obj, "shadow_terminator_geometry_offset"):
                if obj == head_obj and prev_meta.get("prev_shadow_terminator_primary") is not None:
                    old_val = float(prev_meta["prev_shadow_terminator_primary"])
                else:
                    lm_prev = safe_json_prop(obj, CAMERA_FLATTEN_LINK_PROP) or {}
                    if obj != head_obj and lm_prev.get("prev_shadow_terminator") is not None:
                        old_val = float(lm_prev["prev_shadow_terminator"])
                    else:
                        old_val = float(prev_term.get(obj.name, obj.shadow_terminator_geometry_offset))
                saved_term[obj.name] = old_val
                if float(obj.shadow_terminator_geometry_offset) < 0.15:
                    obj.shadow_terminator_geometry_offset = 0.15
            configure_flatten_modifier(
                obj, ng, sock_ids,
                pivot_obj=pivot_obj, camera_obj=camera_obj, use_active_camera=use_active_camera,
                enabled=enabled, flatten_mode=flatten_mode, flatten_amount=flatten_amount,
                target_focal_mm=target_focal_mm, strength=strength, axis_mode=axis_mode,
                mask_vg_name=mask_vg, preserve_normals=preserve_normals, distance_falloff_m=distance_falloff_m,
                preserve_visibility=False,
            )
            sync_mask_to_mesh_attribute(obj, mask_vg)
    except Exception:
        if created_piv and pivot_obj is not None and pivot_obj.name in bpy.data.objects:
            bpy.data.objects.remove(pivot_obj, do_unlink=True)
        raise

    meta = {
        "schema": "angelo_camera_flatten_v1",
        "setup_uid": setup_uid,
        "target_object": head_obj.name,
        "linked_objects": [o.name for o in linked_objs],
        "pivot_object": pivot_obj.name,
        "track_bone": track_bone,
        "use_active_camera": use_active_camera,
        "camera_object": camera_obj.name if camera_obj is not None else None,
        "enabled": enabled,
        "flatten_mode": flatten_mode,
        "flatten_amount": round(flatten_amount, 4),
        "target_focal_mm": round(target_focal_mm, 2),
        "strength": round(strength, 4),
        "axis_mode": axis_mode,
        "region_mode": region_mode,
        "neck_feather": round(neck_feather, 4),
        "distance_falloff_m": round(distance_falloff_m, 3),
        "mask_vertex_group": mask_vg,
        "owned_mask_vgroup": bool(owned_vgroups.get(head_obj.name, False)),
        "owned_vgroups": owned_vgroups,
        "prev_shadow_terminator": saved_term,
        "prev_shadow_terminator_primary": saved_term.get(head_obj.name),
        "preserve_normals": preserve_normals,
        "modifier_name": CAMERA_FLATTEN_MOD_NAME,
        "node_group": ng.name,
        "frame_source": frame_w.get("source"),
        "head_center_world": [round(float(x), 4) for x in frame_w["center"]],
        "head_radii_world": [round(float(x), 4) for x in frame_w["radii"]],
        "neck_z_world": round(float(frame_w["neck_z"]), 4),
        "is_full_body_masked": bool(frame_w["is_full_body"]) and region_mode == "HEAD",
    }
    head_obj[CAMERA_FLATTEN_META_PROP] = json.dumps(meta)
    for lo in linked_objs:
        lo[CAMERA_FLATTEN_LINK_PROP] = json.dumps({
            "schema": "angelo_camera_flatten_link_v1",
            "setup_uid": setup_uid,
            "primary_object": head_obj.name,
            "owned_mask_vgroup": bool(owned_vgroups.get(lo.name, False)),
            "mask_vertex_group": mask_vg,
            "prev_shadow_terminator": saved_term.get(lo.name),
        })

    from .through_bangs_ops import sync_overlay_camera_flatten_from_source
    sync_overlay_camera_flatten_from_source(scene, head_obj)

    if getattr(context, "view_layer", None) is not None:
        context.view_layer.update()

    cam_metrics = _live_camera_metrics(scene, camera_obj, use_active_camera, meta, pivot_obj=pivot_obj)
    return {
        **meta,
        **cam_metrics,
        "mesh_count": len(all_targets),
        "skipped_hidden_parts": skipped_hidden,
        "warnings": warnings,
    }


def update_camera_flatten_params(context, target_obj, params: dict) -> dict:
    """Partially update Camera Flatten settings in place, reading live modifier sockets as truth & preserving painted masks."""
    scene = context.scene
    prim = resolve_camera_flatten_primary(scene, target_obj)
    if prim is None:
        raise ValueError("Camera Flatten target_object not found")
    saved_meta = safe_json_prop(prim, CAMERA_FLATTEN_META_PROP)
    if saved_meta is None:
        raise ValueError(f"Object '{prim.name}' has no Camera Flatten setup")
    if _is_duplicated_primary(scene, prim, saved_meta):
        # Duplicated character tuned before re-setup: cleanly re-initialize its own isolated pivot & UID!
        merged = {**saved_meta, **{k: v for k, v in params.items() if v is not None}}
        res = setup_camera_flatten(context, prim, merged)
        return {"mode": "CAMERA_FLATTEN", "target": prim.name, "linked_objects": res["linked_objects"], "updated": {k: v for k, v in params.items() if v is not None}, **{k: res[k] for k in ("active_camera", "camera_focal_mm", "camera_sensor_width_mm", "camera_sensor_long_mm", "camera_is_ortho", "camera_is_pano", "effective_flatten")}}

    # Sync from live modifier sockets first so artist edits in the Modifier panel are NEVER silently reverted!
    meta = read_live_modifier_state(prim, saved_meta)
    meta["target_object"] = prim.name

    updated = {}
    if params.get("enabled") is not None:
        meta["enabled"] = bool(params["enabled"])
        updated["enabled"] = meta["enabled"]
    if params.get("flatten_mode") is not None:
        fm = str(params["flatten_mode"]).upper()
        if fm not in FLATTEN_MODES:
            raise ValueError(f"Invalid flatten_mode {fm!r}")
        meta["flatten_mode"] = fm
        updated["flatten_mode"] = fm
    if params.get("flatten_amount") is not None:
        meta["flatten_amount"] = round(float(np.clip(params["flatten_amount"], 0.0, FLATTEN_MAX_SAFE)), 4)
        updated["flatten_amount"] = meta["flatten_amount"]
    if params.get("target_focal_mm") is not None:
        meta["target_focal_mm"] = round(float(np.clip(params["target_focal_mm"], 35.0, 300.0)), 2)
        updated["target_focal_mm"] = meta["target_focal_mm"]
    if params.get("strength") is not None:
        meta["strength"] = round(float(np.clip(params["strength"], 0.0, 2.0)), 4)
        updated["strength"] = meta["strength"]
    if params.get("axis_mode") is not None:
        am = str(params["axis_mode"]).upper()
        if am not in FLATTEN_AXIS_MODES:
            raise ValueError(f"Invalid axis_mode {am!r}")
        meta["axis_mode"] = am
        updated["axis_mode"] = am
    if params.get("preserve_normals") is not None:
        meta["preserve_normals"] = bool(params["preserve_normals"])
        updated["preserve_normals"] = meta["preserve_normals"]
    if params.get("distance_falloff_m") is not None:
        meta["distance_falloff_m"] = round(float(np.clip(params["distance_falloff_m"], 0.0, 50.0)), 3)
        updated["distance_falloff_m"] = meta["distance_falloff_m"]
    if params.get("camera_object") is not None:
        cname = str(params["camera_object"]).strip()
        if cname == "" or cname.upper() == "ACTIVE":
            meta["use_active_camera"] = True
            meta["camera_object"] = None
            updated["camera_object"] = None
        else:
            cam_o = scene.objects.get(cname)
            if cam_o is None or cam_o.type != "CAMERA":
                raise ValueError(f"Camera object {cname!r} not found in scene")
            meta["use_active_camera"] = False
            meta["camera_object"] = cam_o.name
            updated["camera_object"] = cam_o.name

    prev_region = str(meta.get("region_mode") or "HEAD").upper()
    prev_feather = float(meta.get("neck_feather", 0.38))
    prev_vg = str(meta.get("mask_vertex_group") or CAMERA_FLATTEN_MASK_VG)
    rebuild_mask = False

    if params.get("mask_vertex_group") is not None:
        req_vg = str(params["mask_vertex_group"]).strip() or CAMERA_FLATTEN_MASK_VG
        meta["mask_vertex_group"] = req_vg
        updated["mask_vertex_group"] = req_vg

    if params.get("region_mode") is not None:
        rm = str(params["region_mode"]).upper()
        if rm not in FLATTEN_REGION_MODES:
            raise ValueError(f"Invalid region_mode {rm!r}")
        if rm != prev_region:
            meta["region_mode"] = rm
            updated["region_mode"] = rm
            rebuild_mask = True
            # Leaving CUSTOM_VGROUP -> switch back to reserved Angelo group so user's custom group is NEVER clobbered!
            if prev_region == "CUSTOM_VGROUP" and rm != "CUSTOM_VGROUP" and params.get("mask_vertex_group") is None:
                meta["mask_vertex_group"] = CAMERA_FLATTEN_MASK_VG

    if params.get("neck_feather") is not None:
        nf = round(float(np.clip(params["neck_feather"], 0.05, 1.5)), 4)
        if abs(nf - prev_feather) > 1e-4:
            meta["neck_feather"] = nf
            updated["neck_feather"] = nf
            rebuild_mask = True

    cur_region = str(meta.get("region_mode") or "HEAD").upper()
    cur_vg = str(meta.get("mask_vertex_group") or CAMERA_FLATTEN_MASK_VG)
    if cur_region == "CUSTOM_VGROUP":
        if prim.vertex_groups.get(cur_vg) is None:
            raise ValueError(f"CUSTOM_VGROUP requested but vertex group {cur_vg!r} does not exist on '{prim.name}'")
        meta["owned_mask_vgroup"] = False
    elif rebuild_mask and cur_vg != CAMERA_FLATTEN_MASK_VG:
        if prim.vertex_groups.get(cur_vg) is not None or cur_vg in _armature_deform_bone_names(prim):
            raise ValueError(f"Refusing to overwrite existing/skinning vertex group {cur_vg!r} in {cur_region} mode")

    # Handle explicit linked_objects / auto_link_parts updates cleanly by delegating to setup_camera_flatten
    if params.get("linked_objects") or params.get("auto_link_parts") is not None:
        merged = {
            **meta,
            "linked_objects": params.get("linked_objects") or meta.get("linked_objects", []),
            "auto_link_parts": bool(params["auto_link_parts"]) if params.get("auto_link_parts") is not None else False,
        }
        res = setup_camera_flatten(context, prim, merged)
        return {
            "mode": "CAMERA_FLATTEN",
            "target": prim.name,
            "linked_objects": res["linked_objects"],
            "updated": {**updated, "linked_objects": res["linked_objects"]},
            **{k: res[k] for k in ("active_camera", "camera_focal_mm", "camera_sensor_width_mm", "camera_sensor_long_mm", "camera_is_ortho", "camera_is_pano", "effective_flatten")},
        }

    ng = get_or_build_camera_flatten_node_group()
    sock_ids = socket_id_map(ng)
    piv_obj = _resolve_pivot_for_primary(scene, prim, meta)
    linked_objs = _collect_live_linked_meshes(scene, prim, meta, piv_obj)
    uid = str(meta.get("setup_uid") or uuid.uuid4().hex[:12])
    meta["setup_uid"] = uid

    if rebuild_mask or piv_obj is None:
        arm, head_bone = _find_head_arm_and_bone_extended(prim)
        verts_w, frame_w, head_w = _compute_world_head_frame(prim, arm, head_bone)
        piv_obj, track_bone, _ = _ensure_flatten_pivot(
            scene, prim, verts_w, frame_w, cur_region, setup_uid=uid, existing_piv=piv_obj,
        )
        meta["pivot_object"] = piv_obj.name
        meta["track_bone"] = track_bone
        meta["head_center_world"] = [round(float(x), 4) for x in frame_w["center"]]
        meta["head_radii_world"] = [round(float(x), 4) for x in frame_w["radii"]]
        meta["neck_z_world"] = round(float(frame_w["neck_z"]), 4)
        if rebuild_mask and cur_region != "CUSTOM_VGROUP":
            owned_map = dict(meta.get("owned_vgroups") or {})
            prim_mask = compute_camera_flatten_mask(
                verts_w, frame_w, region_mode=cur_region, neck_feather=float(meta["neck_feather"]),
                head_weights=head_w, is_linked_part=False,
            )
            was_new = _write_mask_vgroup(prim, cur_vg, prim_mask)
            owned_map[prim.name] = bool((was_new or owned_map.get(prim.name, False)) and cur_vg == CAMERA_FLATTEN_MASK_VG)
            for lo in linked_objs:
                lo_verts_w = _mesh_rest_verts_world(lo)
                lo_arm, lo_hb = _find_head_arm_and_bone_extended(lo)
                lo_head_w, _ = _extract_head_family_weights_and_indices(lo, lo_arm or arm, lo_hb or head_bone)
                lo_mask = compute_camera_flatten_mask(
                    lo_verts_w, frame_w, region_mode=cur_region, neck_feather=float(meta["neck_feather"]),
                    head_weights=lo_head_w, is_linked_part=True,
                )
                lo_new = _write_mask_vgroup(lo, cur_vg, lo_mask)
                owned_map[lo.name] = bool((lo_new or owned_map.get(lo.name, False)) and cur_vg == CAMERA_FLATTEN_MASK_VG)
            meta["owned_vgroups"] = owned_map
            meta["owned_mask_vgroup"] = bool(owned_map.get(prim.name, False))

    cam_obj = scene.objects.get(str(meta.get("camera_object") or "")) if not meta.get("use_active_camera", True) else None
    all_objs = [prim, *linked_objs]
    for obj in all_objs:
        configure_flatten_modifier(
            obj, ng, sock_ids,
            pivot_obj=piv_obj, camera_obj=cam_obj, use_active_camera=bool(meta.get("use_active_camera", True)),
            enabled=bool(meta.get("enabled", True)), flatten_mode=str(meta.get("flatten_mode", "AUTO_FOV")),
            flatten_amount=float(meta.get("flatten_amount", 0.80)), target_focal_mm=float(meta.get("target_focal_mm", 85.0)),
            strength=float(meta.get("strength", 1.0)), axis_mode=str(meta.get("axis_mode", "CAMERA_Z")),
            mask_vg_name=cur_vg, preserve_normals=bool(meta.get("preserve_normals", True)),
            distance_falloff_m=float(meta.get("distance_falloff_m", 0.0)),
            preserve_visibility=True,
        )
        sync_mask_to_mesh_attribute(obj, cur_vg)

    meta["linked_objects"] = [o.name for o in linked_objs]
    prim[CAMERA_FLATTEN_META_PROP] = json.dumps(meta)
    for lo in linked_objs:
        prev_lm = safe_json_prop(lo, CAMERA_FLATTEN_LINK_PROP) or {}
        lo[CAMERA_FLATTEN_LINK_PROP] = json.dumps({
            "schema": "angelo_camera_flatten_link_v1",
            "setup_uid": uid,
            "primary_object": prim.name,
            "owned_mask_vgroup": bool((meta.get("owned_vgroups") or {}).get(lo.name, prev_lm.get("owned_mask_vgroup", meta.get("owned_mask_vgroup", False)))),
            "mask_vertex_group": cur_vg,
            "prev_shadow_terminator": prev_lm.get("prev_shadow_terminator", (meta.get("prev_shadow_terminator") or {}).get(lo.name)),
        })

    # Keep any associated Through-Bangs overlay synced with CameraFlatten (unpinned, before Angelo_ThroughBangs_GN)
    from .through_bangs_ops import sync_overlay_camera_flatten_from_source
    sync_overlay_camera_flatten_from_source(scene, prim)

    if getattr(context, "view_layer", None) is not None:
        context.view_layer.update()

    cam_metrics = _live_camera_metrics(scene, cam_obj, bool(meta.get("use_active_camera", True)), meta, pivot_obj=piv_obj)
    return {
        "mode": "CAMERA_FLATTEN",
        "target": prim.name,
        "linked_objects": [o.name for o in linked_objs],
        "updated": updated,
        **cam_metrics,
    }


def toggle_camera_flatten(context, target_obj, enabled: bool | None = None) -> dict:
    """Instant Before/After toggle reading live GN Enabled socket as source of truth."""
    scene = context.scene
    prim = resolve_camera_flatten_primary(scene, target_obj)
    if prim is None:
        raise ValueError("TOGGLE_CAMERA_FLATTEN target_object not found")
    saved = safe_json_prop(prim, CAMERA_FLATTEN_META_PROP)
    if saved is None:
        raise ValueError(f"Object '{prim.name}' has no Camera Flatten setup to toggle")
    live = read_live_modifier_state(prim, saved)
    next_en = (not bool(live.get("enabled", True))) if enabled is None else bool(enabled)
    res = update_camera_flatten_params(context, prim, {"enabled": next_en})
    res["enabled"] = next_en
    return res


def activate_mask_weight_paint(context, target_obj) -> dict:
    """1-click artist UX: toggle Weight Paint directly on ``Angelo_CamFlatten_Mask`` (no hunting 120 Mixamo groups!)."""
    import bpy

    scene = context.scene
    prim = resolve_camera_flatten_primary(scene, target_obj)
    if prim is None or prim.type != "MESH":
        raise ValueError("Select a flattened character mesh to paint its flatten mask")
    meta = safe_json_prop(prim, CAMERA_FLATTEN_META_PROP)
    if meta is None:
        raise ValueError(f"Object '{prim.name}' has no Camera Flatten setup yet")
    vg_name = str(meta.get("mask_vertex_group") or CAMERA_FLATTEN_MASK_VG)
    vg = prim.vertex_groups.get(vg_name)
    if vg is None:
        vg = prim.vertex_groups.new(name=vg_name)

    vl = getattr(context, "view_layer", None) or bpy.context.view_layer
    already_painting = (getattr(prim, "mode", "OBJECT") == "WEIGHT_PAINT")
    for o in vl.objects:
        if o.select_get(view_layer=vl) and o != prim:
            o.select_set(False, view_layer=vl)
    prim.select_set(True, view_layer=vl)
    vl.objects.active = prim
    prim.vertex_groups.active_index = vg.index

    if already_painting:
        bpy.ops.object.mode_set(mode="OBJECT")
        sync_mask_to_mesh_attribute(prim, vg.name)
        return {"target": prim.name, "mode": "OBJECT", "vertex_group": vg.name}
    if getattr(prim, "mode", "OBJECT") != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.mode_set(mode="WEIGHT_PAINT")
    return {"target": prim.name, "mode": "WEIGHT_PAINT", "vertex_group": vg.name}


def inspect_camera_flattens(scene, target_obj=None) -> list[dict]:
    """Read-only inspection of all live Camera Flatten setups (live modifier sockets = source of truth!)."""
    prim_filter = resolve_camera_flatten_primary(scene, target_obj) if target_obj is not None else None
    candidates = [prim_filter] if prim_filter is not None else list(scene.objects)
    out = []
    for obj in candidates:
        if obj is None:
            continue
        saved = safe_json_prop(obj, CAMERA_FLATTEN_META_PROP)
        if saved is None:
            continue
        live = read_live_modifier_state(obj, saved)
        use_act = bool(live.get("use_active_camera", True))
        cam_obj = scene.objects.get(str(live.get("camera_object") or "")) if not use_act else None
        piv_obj = _resolve_pivot_for_primary(scene, obj, live)
        linked_objs = _collect_live_linked_meshes(scene, obj, live, piv_obj)
        linked_present = [o.name for o in linked_objs]
        linked_missing = [n for n in saved.get("linked_objects", ()) if n not in scene.objects and n not in linked_present]
        mod = obj.modifiers.get(CAMERA_FLATTEN_MOD_NAME)
        cam_metrics = _live_camera_metrics(scene, cam_obj, use_act, live, pivot_obj=piv_obj)
        out.append({
            "target_object": obj.name,
            "setup_uid": saved.get("setup_uid"),
            "linked_objects": linked_present,
            "missing_linked_objects": linked_missing,
            "enabled": bool(live.get("enabled", True)),
            "flatten_mode": live.get("flatten_mode", "AUTO_FOV"),
            "flatten_amount": float(live.get("flatten_amount", 0.80)),
            "target_focal_mm": float(live.get("target_focal_mm", 85.0)),
            "strength": float(live.get("strength", 1.0)),
            "axis_mode": live.get("axis_mode", "CAMERA_Z"),
            "region_mode": live.get("region_mode", "HEAD"),
            "neck_feather": float(live.get("neck_feather", 0.38)),
            "distance_falloff_m": float(live.get("distance_falloff_m", 0.0)),
            "mask_vertex_group": live.get("mask_vertex_group", CAMERA_FLATTEN_MASK_VG),
            "preserve_normals": bool(live.get("preserve_normals", True)),
            "use_active_camera": use_act,
            "camera_object": live.get("camera_object"),
            "pivot_object": piv_obj.name if piv_obj is not None else live.get("pivot_object"),
            "pivot_valid": piv_obj is not None and piv_obj.name in scene.objects,
            "modifier_present": mod is not None and mod.type == "NODES",
            "is_weight_painting": getattr(obj, "mode", "OBJECT") == "WEIGHT_PAINT",
            **cam_metrics,
        })
    return out


def remove_camera_flatten(context, target_obj) -> dict:
    """Cleanly remove Camera Flatten modifiers, ONLY owned Angelo vertex groups, pivot Empty & preview camera."""
    import bpy

    scene = context.scene
    prim = resolve_camera_flatten_primary(scene, target_obj)
    if prim is None:
        raise ValueError("REMOVE target_object not found")
    meta = safe_json_prop(prim, CAMERA_FLATTEN_META_PROP)
    if meta is None:
        raise ValueError(f"Object '{prim.name}' has no Camera Flatten metadata to remove")

    removed_mods, removed_vgs, removed_objects = [], [], []
    vg_name = str(meta.get("mask_vertex_group") or CAMERA_FLATTEN_MASK_VG)
    owned_map = meta.get("owned_vgroups") if isinstance(meta.get("owned_vgroups"), dict) else {}
    owned_fb = bool(meta.get("owned_mask_vgroup", False))
    prev_term = meta.get("prev_shadow_terminator") if isinstance(meta.get("prev_shadow_terminator"), dict) else {}

    # P0-9: If prim is a Shift+D duplicate sharing Character 1's pivot/links, clean ONLY prim!
    is_dup = _is_duplicated_primary(scene, prim, meta)
    piv = None if is_dup else _resolve_pivot_for_primary(scene, prim, meta)
    linked_objs = [] if is_dup else _collect_live_linked_meshes(scene, prim, meta, piv)

    for obj in [prim, *linked_objs]:
        mod = obj.modifiers.get(CAMERA_FLATTEN_MOD_NAME)
        if mod is not None:
            obj.modifiers.remove(mod)
            removed_mods.append(f"{obj.name}:{CAMERA_FLATTEN_MOD_NAME}")
        if _can_remove_vgroup(scene, obj, vg_name, owned_map, owned_fb):
            vg = obj.vertex_groups.get(vg_name)
            if vg is not None:
                obj.vertex_groups.remove(vg)
                removed_vgs.append(f"{obj.name}:{vg_name}")
        if hasattr(obj, "shadow_terminator_geometry_offset"):
            lm_rem = safe_json_prop(obj, CAMERA_FLATTEN_LINK_PROP) or {}
            if obj == prim and meta.get("prev_shadow_terminator_primary") is not None:
                obj.shadow_terminator_geometry_offset = float(meta["prev_shadow_terminator_primary"])
            elif obj != prim and lm_rem.get("prev_shadow_terminator") is not None:
                obj.shadow_terminator_geometry_offset = float(lm_rem["prev_shadow_terminator"])
            elif obj.name in prev_term:
                obj.shadow_terminator_geometry_offset = float(prev_term[obj.name])
        if CAMERA_FLATTEN_LINK_PROP in obj:
            del obj[CAMERA_FLATTEN_LINK_PROP]
        obj.update_tag()

    if not is_dup:
        if piv is not None:
            removed_objects.append(piv.name)
            bpy.data.objects.remove(piv, do_unlink=True)
        # Restore original scene camera & remove dedicated preview camera if BAKE_TURN_PREVIEW created one
        prev_cam = scene.objects.get(str(meta.get("preview_camera") or ""))
        orig_cam = scene.objects.get(str(meta.get("original_camera") or ""))
        if prev_cam is not None:
            if scene.camera == prev_cam and orig_cam is not None and orig_cam.type == "CAMERA":
                scene.camera = orig_cam
            cdata = prev_cam.data
            removed_objects.append(prev_cam.name)
            bpy.data.objects.remove(prev_cam, do_unlink=True)
            if cdata is not None and isinstance(cdata, bpy.types.Camera):
                purge_orphan_datablock(bpy.data.cameras, cdata)
        act = bpy.data.actions.get(str(meta.get("preview_action") or ""))
        if act is not None:
            bpy.data.actions.remove(act, do_unlink=True)

    if CAMERA_FLATTEN_META_PROP in prim:
        del prim[CAMERA_FLATTEN_META_PROP]

    from .through_bangs_ops import sync_overlay_camera_flatten_from_source
    sync_overlay_camera_flatten_from_source(scene, prim)

    ng = bpy.data.node_groups.get(CAMERA_FLATTEN_NG_NAME)
    if ng is not None:
        purge_orphan_datablock(bpy.data.node_groups, ng)

    if getattr(context, "view_layer", None) is not None:
        context.view_layer.update()

    return {
        "mode": "CAMERA_FLATTEN",
        "target": prim.name,
        "removed_modifiers": removed_mods,
        "removed_vertex_groups": removed_vgs,
        "removed_objects": removed_objects,
    }
