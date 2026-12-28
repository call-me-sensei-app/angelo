# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Armature role discovery, anatomical rest-frame math, twist-bone hierarchy & metadata tagging."""

from __future__ import annotations

import ast
import hashlib
import json
import math

import bpy
from mathutils import Matrix, Vector

from ... import rig_twist, rig_twist_read
from .ramp_math import node_positions, v_cross, v_dot, v_len, v_norm, v_sub

TC_VERSION = 1
TAG_ROLE = "angelo_tc_role"
TAG_META = "angelo_tc_meta"
TAG_WEIGHT_SNAP = "angelo_tc_weights"
TAG_TOPO_HASH = "angelo_tc_topo_hash"

LIMB_ROLE_MAP = {
    "FOREARM": ("UpperArm", "LowerArm", "Hand", "DISTAL"),
    "UPPER_ARM": ("Shoulder", "UpperArm", "LowerArm", "PROXIMAL"),
    "THIGH": ("Hips", "UpperLeg", "LowerLeg", "PROXIMAL"),
    "SHIN": ("UpperLeg", "LowerLeg", "Foot", "DISTAL"),
}

UE5_TWIST_PREFIX = {
    "FOREARM": "lowerarm_twist",
    "UPPER_ARM": "upperarm_twist",
    "THIGH": "thigh_twist",
    "SHIN": "calf_twist",
}


def driver_bone_name(data_path):
    """Safely extract PoseBone name from ``pose.bones["..."]...`` driver data_path (handles escaped quotes)."""
    prefix = "pose.bones["
    if not isinstance(data_path, str) or not data_path.startswith(prefix):
        return None
    end = data_path.find("]", len(prefix))
    if end == -1:
        return None
    try:
        val = ast.literal_eval(data_path[len(prefix):end])
        return val if isinstance(val, str) else None
    except Exception:
        return None


def insert_before_side_suffix(name, tag):
    """Insert ``tag`` (e.g. ``_tc``) BEFORE a ``.L/.R/_l/_r`` side token so X-mirroring stays intact."""
    for cand in (".L", ".R", ".l", ".r", "_L", "_R", "_l", "_r"):
        if name.endswith(cand):
            return f"{name[:-len(cand)]}{tag}{cand}"
    return f"{name}{tag}"


def resolve_armature_and_meshes(context, armature_ref=None, mesh_refs=()):
    """Resolve target Armature and its bound skin meshes from explicit refs or active/selected objects."""
    scene = getattr(context, "scene", None) or bpy.context.scene
    arm_obj = None
    if armature_ref:
        arm_obj = scene.objects.get(armature_ref) or bpy.data.objects.get(armature_ref)
        if arm_obj is not None and arm_obj.type != "ARMATURE":
            arm_obj = None

    active = getattr(context, "active_object", None)
    if active is None and getattr(context, "view_layer", None) is not None:
        active = context.view_layer.objects.active
    selected = list(getattr(context, "selected_objects", None) or ())

    if arm_obj is None:
        for cand in [active, *selected]:
            if cand is not None and cand.type == "ARMATURE":
                arm_obj = cand
                break
    if arm_obj is None:
        for cand in [active, *selected]:
            if cand is not None and cand.type == "MESH":
                mod = next((m for m in cand.modifiers if m.type == "ARMATURE" and m.object), None)
                if mod is not None:
                    arm_obj = mod.object
                    break
    if arm_obj is None:
        for obj in scene.objects:
            if obj.type == "ARMATURE":
                arm_obj = obj
                break

    meshes = []
    if mesh_refs:
        for mref in mesh_refs:
            mobj = scene.objects.get(mref) or bpy.data.objects.get(mref)
            if mobj is not None and mobj.type == "MESH" and mobj not in meshes:
                meshes.append(mobj)
    elif arm_obj is not None:
        for obj in scene.objects:
            if obj.type != "MESH":
                continue
            if any(m.type == "ARMATURE" and m.object == arm_obj for m in obj.modifiers):
                meshes.append(obj)
            elif obj.parent == arm_obj and obj not in meshes:
                meshes.append(obj)
    return arm_obj, meshes


def find_skinned_meshes(scene, arm_obj):
    """Return every MESH object in ``scene`` (or linked datablocks) deformed by or parented to ``arm_obj``."""
    if arm_obj is None:
        return []
    out = []
    seen = set()
    objs = list(scene.objects) if scene is not None else list(bpy.data.objects)
    for obj in objs:
        if obj.type != "MESH" or obj.name in seen:
            continue
        if any(m.type == "ARMATURE" and m.object == arm_obj for m in obj.modifiers) or obj.parent == arm_obj:
            out.append(obj)
            seen.add(obj.name)
    return out


def safe_role_map(arm_obj):
    """Return ``{role: bone_name}`` via Angelo's layout-based ``game_rig.role_map`` with graceful name fallback."""
    roles = {}
    try:
        from ...game_rig import role_map
        roles, _, _ = role_map(arm_obj)
    except Exception:
        roles = {}
    if roles:
        return dict(roles)

    # Lightweight name-based fallback for partial/test armatures (e.g. single arm or leg fixture)
    names = [b.name for b in arm_obj.data.bones]
    lower_map = {n.lower(): n for n in names}
    patterns = (
        ("Hips", ("hips", "pelvis", "def-spine", "mixamorig:hips")),
        ("Chest", ("chest", "spine_03", "spine2", "def-spine.003", "spine.003")),
        ("Neck", ("neck", "neck_01", "def-spine.004")),
        ("Head", ("head", "def-spine.006")),
    )
    for role, keys in patterns:
        for k in keys:
            if k in lower_map:
                roles[role] = lower_map[k]
                break
    for side_tag, s_short, s_ue in (("Left", ".l", "_l"), ("Right", ".r", "_r")):
        s_low = side_tag.lower()
        side_specs = (
            ("Shoulder", (f"def-shoulder{s_short}", f"shoulder{s_short}", f"clavicle{s_ue}", f"{s_low}shoulder")),
            ("UpperArm", (f"def-upper_arm{s_short}", f"upper_arm{s_short}", f"upperarm{s_ue}", f"upperarm{s_short}", f"{s_low}arm", f"{s_low}upperarm")),
            ("LowerArm", (f"def-forearm{s_short}", f"forearm{s_short}", f"lowerarm{s_ue}", f"lowerarm{s_short}", f"{s_low}forearm", f"{s_low}lowerarm")),
            ("Hand", (f"def-hand{s_short}", f"hand{s_short}", f"hand{s_ue}", f"{s_low}hand")),
            ("UpperLeg", (f"def-thigh{s_short}", f"thigh{s_short}", f"thigh{s_ue}", f"upperleg{s_short}", f"{s_low}upleg", f"{s_low}thigh")),
            ("LowerLeg", (f"def-shin{s_short}", f"shin{s_short}", f"calf{s_ue}", f"lowerleg{s_short}", f"{s_low}leg", f"{s_low}shin")),
            ("Foot", (f"def-foot{s_short}", f"foot{s_short}", f"foot{s_ue}", f"{s_low}foot")),
            ("Toes", (f"def-toe{s_short}", f"toe{s_short}", f"ball{s_ue}", f"toes{s_short}", f"{s_low}toebase")),
        )
        for suffix, candidates in side_specs:
            for c in candidates:
                if c in lower_map:
                    roles[side_tag + suffix] = lower_map[c]
                    break
                # Substring fallback for prefixed rigs (mixamorig:LeftForeArm)
                hit = next((orig for lo, orig in lower_map.items() if lo.endswith(":" + c) or lo == c), None)
                if hit:
                    roles[side_tag + suffix] = hit
                    break
    return roles


def rest_matrix_hash(arm_obj, bone_names):
    """Deterministic SHA256 digest of rest local matrices for ``bone_names`` (detects later bone edits/re-rolls)."""
    payload = []
    for bn in sorted(set(bone_names)):
        b = arm_obj.data.bones.get(bn)
        if b is None:
            payload.append([bn, None])
            continue
        m = b.matrix_local
        payload.append([bn, [round(float(m[r][c]), 6) for r in range(4) for c in range(4)]])
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def read_bone_meta(bone):
    """Read parsed ``angelo_tc_meta`` dict from an EditBone or Bone, or None."""
    if bone is None:
        return None
    raw = bone.get(TAG_META)
    if not raw:
        return None
    try:
        data = json.loads(str(raw))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_bone_meta(bone, role_tag, meta):
    bone[TAG_ROLE] = str(role_tag)
    bone[TAG_META] = json.dumps({**meta, "version": TC_VERSION}, separators=(",", ":"))


def is_rigify_armature(arm_obj):
    return rig_twist.reads_controls(arm_obj) or any(b.name.startswith("DEF-forearm.") for b in arm_obj.data.bones)


def _is_euler_donor_helper(arm_obj, bone_name):
    """Detect ``rig_transfer_studio_donor.py`` Euler-ZXY COPY_ROTATION twist helpers so ADOPT flags rather than reuses."""
    pb = arm_obj.pose.bones.get(bone_name) if arm_obj.pose else None
    if pb is None:
        return False
    for con in pb.constraints:
        if con.type == "COPY_ROTATION" and getattr(con, "name", "").startswith("Angelo_COR_"):
            if con.use_y and not con.use_x and not con.use_z:
                return True
    return False


def find_existing_twist_chain(arm_obj, seg_bone_name):
    """Find ordered deform twist chain for ``seg_bone_name``.

    Handles:
    1. Rigify segment chains (``DEF-forearm.L`` + ``DEF-forearm.L.001`` ...),
    2. Angelo-tagged twist children (``angelo_tc_role == 'twist'``),
    3. Existing UE5 / Mixamo / custom twist children (name contains ``twist`` or ``roll``) parented to ``seg_bone_name``.
    Returns ``{kind, bones, tagged, donor_euler_helpers, has_bbones}``.
    """
    bones = arm_obj.data.bones
    seg = bones.get(seg_bone_name)
    if seg is None:
        return {"kind": "NONE", "bones": [], "tagged": False, "donor_euler_helpers": [], "has_bbones": False}

    # 1. Rigify segmented DEF chain (same idiom as rig_auto_weights.py:184)
    if seg_bone_name.startswith("DEF-"):
        seg_members = [
            b.name for b in bones
            if b.use_deform and (b.name == seg_bone_name or b.name.startswith(seg_bone_name + "."))
        ]
        # Order along segment axis from seg.head toward seg.tail
        if len(seg_members) >= 2:
            axis = (seg.tail_local - seg.head_local)
            alen = max(axis.length, 1e-6)
            d_hat = axis / alen
            seg_members.sort(key=lambda nm: float((bones[nm].head_local - seg.head_local).dot(d_hat)))
            has_bb = any(int(getattr(bones[nm], "bbone_segments", 1)) > 1 for nm in seg_members)
            return {
                "kind": "RIGIFY_DEF", "bones": seg_members, "tagged": False,
                "donor_euler_helpers": [], "has_bbones": has_bb,
            }

    # 2. Tagged twist children or existing twist sibling children under seg_bone_name
    children = [b for b in bones if b.parent == seg and b.use_deform]
    tagged_twists = [b for b in children if b.get(TAG_ROLE) == "twist"]
    donor_euler = []
    other_twists = []
    for b in children:
        if b in tagged_twists:
            continue
        lo = b.name.lower()
        if "twist" in lo or "roll" in lo:
            if _is_euler_donor_helper(arm_obj, b.name):
                donor_euler.append(b.name)
            else:
                other_twists.append(b)

    axis = seg.tail_local - seg.head_local
    alen = max(axis.length, 1e-6)
    d_hat = axis / alen

    if tagged_twists:
        ordered = sorted(
            tagged_twists,
            key=lambda b: float((read_bone_meta(b) or {}).get("t", (b.head_local - seg.head_local).dot(d_hat) / alen)),
        )
        mode = str((read_bone_meta(ordered[0]) or {}).get("mode", "DISTAL")).upper()
        node_names = [b.name for b in ordered]
        if mode == "DISTAL":
            chain = [seg_bone_name, *node_names]
        elif mode == "PROXIMAL":
            chain = [*node_names, seg_bone_name]
        else:
            chain = node_names
        return {
            "kind": "ANGELO_TWIST", "bones": chain, "twist_children": node_names, "mode": mode,
            "tagged": True, "donor_euler_helpers": donor_euler, "has_bbones": False,
        }

    if other_twists:
        ordered = sorted(other_twists, key=lambda b: float((b.head_local - seg.head_local).dot(d_hat) / alen))
        # Determine whether existing twist bones live near proximal or distal end
        avg_t = sum((b.head_local - seg.head_local).dot(d_hat) / alen for b in ordered) / len(ordered)
        chain = ([b.name for b in ordered] + [seg_bone_name]) if avg_t < 0.5 else ([seg_bone_name] + [b.name for b in ordered])
        return {
            "kind": "EXISTING_CHILDREN", "bones": chain, "twist_children": [b.name for b in ordered],
            "tagged": False, "donor_euler_helpers": donor_euler, "has_bbones": False,
        }

    return {
        "kind": "SINGLE", "bones": [seg_bone_name], "twist_children": [],
        "tagged": False, "donor_euler_helpers": donor_euler, "has_bbones": int(getattr(seg, "bbone_segments", 1)) > 1,
    }


def resolve_org_or_role_bone(arm_obj, bone_name):
    """On Rigify armatures, map ``DEF-foo.L`` -> ``ORG-foo.L`` when present (avoids twist-split DEF parents)."""
    if bone_name and bone_name.startswith("DEF-"):
        org = "ORG-" + bone_name[4:]
        if org in arm_obj.data.bones:
            return org
    return bone_name


def discover_limbs(arm_obj, limbs=(), sides=()):
    """Discover requested humanoid limbs on ``arm_obj`` (Forearm, UpperArm, Thigh, Shin x L/R)."""
    roles = safe_role_map(arm_obj)
    want_limbs = [str(x).upper() for x in limbs] if limbs else ["FOREARM"]
    if "ALL" in want_limbs:
        want_limbs = ["FOREARM", "UPPER_ARM", "THIGH", "SHIN"]
    want_sides = [str(x).upper() for x in sides] if sides else ["BOTH"]
    if "BOTH" in want_sides:
        want_sides = ["L", "R"]

    entries = []
    for limb in want_limbs:
        if limb not in LIMB_ROLE_MAP:
            continue
        p_role_base, s_role_base, c_role_base, default_mode = LIMB_ROLE_MAP[limb]
        for sfx in want_sides:
            side_prefix = "Left" if sfx == "L" else "Right"
            p_role = p_role_base if p_role_base in ("Hips", "Chest", "UpperChest") else (side_prefix + p_role_base)
            s_role = side_prefix + s_role_base
            c_role = side_prefix + c_role_base
            s_bone = roles.get(s_role)
            if not s_bone or s_bone not in arm_obj.data.bones:
                continue
            p_bone = roles.get(p_role)
            if not p_bone:
                b_obj = arm_obj.data.bones[s_bone]
                p_bone = b_obj.parent.name if b_obj.parent else None
            c_bone = roles.get(c_role)
            existing = find_existing_twist_chain(arm_obj, s_bone)
            entries.append({
                "limb": limb,
                "side": sfx,
                "segment_role": s_role,
                "parent_bone": p_bone,
                "segment_bone": s_bone,
                "child_bone": c_bone,
                "org_parent_bone": resolve_org_or_role_bone(arm_obj, p_bone) if p_bone else None,
                "org_segment_bone": resolve_org_or_role_bone(arm_obj, s_bone),
                "org_child_bone": resolve_org_or_role_bone(arm_obj, c_bone) if c_bone else None,
                "default_mode": default_mode,
                "existing": existing,
            })
    return entries


def bone_has_keyframes(arm_obj, bone_name):
    """Return True if ``bone_name`` has any keyed pose F-Curves in the active action slot (Blender 5.3 channelbags)."""
    ad = getattr(arm_obj, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is None:
        return False
    needle = f'pose.bones["{bone_name}"]'
    slot = getattr(ad, "action_slot", None)
    slot_handle = getattr(slot, "handle", None) if slot is not None else None
    # Blender 5.3 layered actions / channelbags filtered to this armature's active slot when bound
    for layer in getattr(act, "layers", ()):
        for strip in getattr(layer, "strips", ()):
            for bag in getattr(strip, "channelbags", ()):
                if slot_handle is not None and getattr(bag, "slot_handle", None) != slot_handle:
                    continue
                for fc in getattr(bag, "fcurves", ()):
                    if fc.data_path.startswith(needle) and len(fc.keyframe_points) > 0:
                        return True
    # Legacy fallback if fcurves exists directly
    for fc in getattr(act, "fcurves", ()):
        if fc.data_path.startswith(needle) and len(fc.keyframe_points) > 0:
            return True
    return False


def resolve_twist_mode(arm_obj, entry, requested_mode="AUTO"):
    """Resolve ``AUTO`` -> ``DISTAL`` / ``PROXIMAL`` / ``BOTH`` using limb anatomy and optional action RMS."""
    req = str(requested_mode or "AUTO").upper()
    if req in ("DISTAL", "PROXIMAL", "BOTH"):
        return req
    limb = entry["limb"]
    if limb in ("UPPER_ARM", "THIGH"):
        return "PROXIMAL"
    if not entry.get("child_bone"):
        return "PROXIMAL"
    # Check active action: if segment itself is keyed while child isn't, mocap/Mixamo style -> PROXIMAL
    s_keyed = bone_has_keyframes(arm_obj, entry["segment_bone"])
    c_keyed = bone_has_keyframes(arm_obj, entry["child_bone"])
    if s_keyed and not c_keyed:
        return "PROXIMAL"
    return entry.get("default_mode", "DISTAL")


def make_twist_bone_name(arm_obj, seg_bone_name, limb, side, index_1based, naming="AUTO"):
    """Format twist bone name in UE5 Mannequin or parent-matching convention without colliding with existing bones."""
    mode = str(naming or "AUTO").upper()
    s_lo = side.lower()
    is_ue = seg_bone_name.lower() in (
        "lowerarm_l", "lowerarm_r", "upperarm_l", "upperarm_r", "thigh_l", "thigh_r", "calf_l", "calf_r",
    )
    if mode == "UE5" or (mode == "AUTO" and is_ue):
        prefix = UE5_TWIST_PREFIX.get(limb, f"{seg_bone_name}_twist")
        base = f"{prefix}_{index_1based:02d}_{s_lo}"
    else:
        # Preserve Blender .L/.R or _L/_R suffix style
        stem = seg_bone_name
        suffix = ""
        for cand in (".L", ".R", ".l", ".r", "_L", "_R", "_l", "_r"):
            if seg_bone_name.endswith(cand):
                stem = seg_bone_name[:-len(cand)]
                suffix = cand
                break
        if suffix.startswith("."):
            base = f"{stem}_twist.{index_1based:02d}{suffix}"
        else:
            base = f"{stem}_twist_{index_1based:02d}{suffix}"
    # Never silently take over an untagged user bone (or a twist bone owned by another segment);
    # place the _tc collision suffix BEFORE the .L/.R/_l/_r side token to preserve X-mirror conventions.
    existing = arm_obj.data.bones.get(base) if arm_obj is not None and getattr(arm_obj, "data", None) else None
    if existing is not None:
        meta = read_bone_meta(existing)
        owned_here = (existing.get(TAG_ROLE) == "twist" and meta is not None and meta.get("segment") == seg_bone_name)
        if not owned_here:
            cand = insert_before_side_suffix(base, "_tc")
            n_try = 2
            while arm_obj.data.bones.get(cand) is not None:
                c_b = arm_obj.data.bones[cand]
                c_meta = read_bone_meta(c_b)
                if c_b.get(TAG_ROLE) == "twist" and c_meta is not None and c_meta.get("segment") == seg_bone_name:
                    break
                cand = insert_before_side_suffix(base, f"_tc{n_try}")
                n_try += 1
            return cand
    return base


def compute_body_frame(arm_obj, roles=None):
    """Compute anatomical rest frame ``(up, lat_left, forward)`` in armature rest space.

    Uses fixed anatomical handedness ``forward = normalize(lat_left x up)`` and validates against toe direction
    when present (catching swapped L/R labels).
    """
    roles = roles if roles is not None else safe_role_map(arm_obj)
    bones = arm_obj.data.bones

    def _head(role):
        bn = roles.get(role)
        return tuple(bones[bn].head_local) if bn and bn in bones else None

    def _tail(role):
        bn = roles.get(role)
        return tuple(bones[bn].tail_local) if bn and bn in bones else None

    pelvis = _head("Hips")
    neck = _head("Neck") or _head("Head") or _tail("Chest")
    if pelvis is not None and neck is not None and v_len(v_sub(neck, pelvis)) > 1e-4:
        up = v_norm(v_sub(neck, pelvis), (0.0, 0.0, 1.0))
    else:
        up = (0.0, 0.0, 1.0)

    lat_accum = [0.0, 0.0, 0.0]
    for lr, rr in (("LeftShoulder", "RightShoulder"), ("LeftUpperArm", "RightUpperArm"), ("LeftUpperLeg", "RightUpperLeg")):
        lh, rh = _head(lr), _head(rr)
        if lh is not None and rh is not None:
            d = v_sub(lh, rh)
            lat_accum[0] += d[0]
            lat_accum[1] += d[1]
            lat_accum[2] += d[2]
    if v_len(lat_accum) > 1e-4:
        lat = v_norm(tuple(lat_accum), (1.0, 0.0, 0.0))
    else:
        lat = (1.0, 0.0, 0.0)

    # Orthogonalize lat against up
    lat_orth = v_sub(lat, (up[0] * v_dot(lat, up), up[1] * v_dot(lat, up), up[2] * v_dot(lat, up)))
    lat = v_norm(lat_orth, (1.0, 0.0, 0.0))
    forward = v_norm(v_cross(lat, up), (0.0, -1.0, 0.0))

    # Sanity check against feet/toes (if feet point opposite to forward, L/R labels are swapped)
    swapped_lr = False
    foot_dots = []
    for side in ("Left", "Right"):
        fh = _head(side + "Foot")
        tt = _tail(side + "Toes") or _head(side + "Toes") or _tail(side + "Foot")
        if fh is not None and tt is not None:
            fdir = v_sub(tt, fh)
            # Remove vertical component
            fdir = v_sub(fdir, (up[0] * v_dot(fdir, up), up[1] * v_dot(fdir, up), up[2] * v_dot(fdir, up)))
            if v_len(fdir) > 1e-4:
                foot_dots.append(v_dot(v_norm(fdir), forward))
    if foot_dots and (sum(foot_dots) / len(foot_dots)) < -0.25:
        swapped_lr = True

    return {"up": up, "lat": lat, "forward": forward, "swapped_lr": swapped_lr}


def detect_hinge_bend_direction(arm_obj, parent_bone_name, child_bone_name, anatomy_hint, body_frame):
    """Detect hinge flexion direction ``n`` (closing direction) and hinge axis ``k`` in armature rest space.

    Priority order:
    1. Rest bend >= 10 deg (``rig_twist.STRAIGHT``): ``k = normalize((C.head - P.head) x b_hat)``, ``n = k x b_hat``.
    2. IK pole target on child pose bone.
    3. IK rotation limits leaving exactly one free axis.
    4. Anatomical fallback (elbow -> forward, knee -> -forward, wrist -> palmar, hip -> forward).
    Returns ``(n_arm, k_arm, beta_rest_rad, source_tag)``.
    """
    bones = arm_obj.data.bones
    pb_data = bones.get(parent_bone_name)
    cb_data = bones.get(child_bone_name)
    if cb_data is None:
        raise ValueError(f"Bone {child_bone_name!r} not found in armature {arm_obj.name!r}")

    b_vec = v_sub(tuple(cb_data.tail_local), tuple(cb_data.head_local))
    b_hat = v_norm(b_vec, (0.0, 1.0, 0.0))

    # 1. Rest bend >= 10 deg
    beta_rest = 0.0
    if pb_data is not None:
        p_vec = v_sub(tuple(cb_data.head_local), tuple(pb_data.head_local))
        if v_len(p_vec) > 1e-5:
            p_hat = v_norm(p_vec)
            cos_b = max(-1.0, min(1.0, v_dot(p_hat, b_hat)))
            beta_rest = math.acos(cos_b)
            if beta_rest >= rig_twist.STRAIGHT:
                k_raw = v_cross(p_hat, b_hat)
                if v_len(k_raw) > 1e-5:
                    k_arm = v_norm(k_raw)
                    # Closing direction n moves child tip back toward parent head: n = k x b_hat
                    # Verify n points toward -p_hat (closing the interior angle)
                    n_cand = v_norm(v_cross(k_arm, b_hat))
                    if v_dot(n_cand, p_hat) > 0.0:
                        k_arm = (-k_arm[0], -k_arm[1], -k_arm[2])
                        n_cand = (-n_cand[0], -n_cand[1], -n_cand[2])
                    return n_cand, k_arm, beta_rest, "REST_BEND"

    # 2. IK pole target
    pb_pose = arm_obj.pose.bones.get(child_bone_name) if arm_obj.pose else None
    if pb_pose is not None:
        for con in pb_pose.constraints:
            if con.type == "IK" and con.pole_target is not None:
                pole_world = con.pole_target.matrix_world.translation
                if con.pole_subtarget and con.pole_target.type == "ARMATURE":
                    pbone = con.pole_target.pose.bones.get(con.pole_subtarget)
                    if pbone is not None:
                        pole_world = con.pole_target.matrix_world @ pbone.head
                pole_arm = tuple(arm_obj.matrix_world.inverted_safe() @ pole_world)
                po = v_sub(pole_arm, tuple(cb_data.head_local))
                # Pole sits on the OUTER bend side -> closing direction is opposite
                po_perp = v_sub(po, (b_hat[0] * v_dot(po, b_hat), b_hat[1] * v_dot(po, b_hat), b_hat[2] * v_dot(po, b_hat)))
                if v_len(po_perp) > 1e-4:
                    n_arm = v_norm((-po_perp[0], -po_perp[1], -po_perp[2]))
                    k_arm = v_norm(v_cross(b_hat, n_arm))
                    return n_arm, k_arm, beta_rest, "IK_POLE"

        # 3. IK locks leaving exactly one free axis
        locks = (bool(pb_pose.lock_ik_x), bool(pb_pose.lock_ik_y), bool(pb_pose.lock_ik_z))
        if locks.count(False) == 1:
            free_idx = locks.index(False)
            col = cb_data.matrix_local.to_3x3().col[free_idx].normalized()
            k_arm = tuple(col)
            n_arm = v_norm(v_cross(k_arm, b_hat))
            # Align sign with anatomy hint
            if anatomy_hint is not None and v_dot(n_arm, anatomy_hint) < 0.0:
                k_arm = (-k_arm[0], -k_arm[1], -k_arm[2])
                n_arm = (-n_arm[0], -n_arm[1], -n_arm[2])
            return n_arm, k_arm, beta_rest, "IK_LOCKS"

    # 4. Anatomical fallback
    hint = anatomy_hint if anatomy_hint is not None else body_frame["forward"]
    n_perp = v_sub(hint, (b_hat[0] * v_dot(hint, b_hat), b_hat[1] * v_dot(hint, b_hat), b_hat[2] * v_dot(hint, b_hat)))
    if v_len(n_perp) < 1e-5:
        alt = body_frame["up"] if abs(v_dot(body_frame["up"], b_hat)) < 0.8 else body_frame["lat"]
        n_perp = v_sub(alt, (b_hat[0] * v_dot(alt, b_hat), b_hat[1] * v_dot(alt, b_hat), b_hat[2] * v_dot(alt, b_hat)))
    n_arm = v_norm(n_perp)
    k_arm = v_norm(v_cross(b_hat, n_arm))
    return n_arm, k_arm, beta_rest, "ANATOMY"


def _enter_edit_mode(view_layer, arm_obj):
    if view_layer is not None and arm_obj.name not in view_layer.objects:
        raise ValueError(
            f"Armature {arm_obj.name!r} is not in the active view layer (excluded collection); enable its collection first."
        )
    prev_active = view_layer.objects.active if view_layer is not None else None
    prev_mode = getattr(prev_active, "mode", "OBJECT") if prev_active is not None else "OBJECT"
    prev_selected = [o for o in view_layer.objects if o.select_get()] if view_layer is not None else []
    prev_hide_vp = bool(arm_obj.hide_viewport)
    prev_hide_eye = bool(arm_obj.hide_get(view_layer=view_layer)) if view_layer is not None else False
    if prev_active is not None and prev_mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass
    arm_obj.hide_viewport = False
    if view_layer is not None:
        arm_obj.hide_set(False, view_layer=view_layer)
        view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    return prev_active, prev_mode, prev_selected, prev_hide_vp, prev_hide_eye


def _exit_edit_mode(view_layer, arm_obj, state):
    prev_active, prev_mode, prev_selected, prev_hide_vp, prev_hide_eye = state
    try:
        bpy.ops.object.mode_set(mode="OBJECT")
    except Exception:
        pass
    if view_layer is not None:
        try:
            for o in view_layer.objects:
                o.select_set(False)
            for o in prev_selected:
                try:
                    o.select_set(True)
                except Exception:
                    pass
            arm_obj.hide_set(prev_hide_eye, view_layer=view_layer)
        except Exception:
            pass
    arm_obj.hide_viewport = prev_hide_vp
    if view_layer is not None and prev_active is not None:
        try:
            view_layer.objects.active = prev_active
            if prev_mode and prev_mode != "OBJECT":
                bpy.ops.object.mode_set(mode=prev_mode)
        except Exception:
            pass


def ensure_reader_bone(view_layer, arm_obj, frame_parent_name, target_bone_name, reader_name, owner="twist"):
    """Create or update a non-deforming reader bone parented to ``frame_parent_name`` tracking ``target_bone_name``.

    The reader has ``target_bone_name``'s exact rest matrix and a ``COPY_TRANSFORMS`` (WORLD/WORLD, REPLACE)
    constraint from ``target_bone_name``, so its ``LOCAL_SPACE`` transform is ``target`` relative to ``frame_parent``.
    """
    # Ownership check: never hijack an untagged user bone (Opus P1-4)
    actual_name = reader_name
    existing = arm_obj.data.bones.get(actual_name)
    if existing is not None and existing.get(TAG_ROLE) != "reader":
        actual_name = insert_before_side_suffix(reader_name, "_tc")
        n_try = 2
        while arm_obj.data.bones.get(actual_name) is not None and arm_obj.data.bones[actual_name].get(TAG_ROLE) != "reader":
            actual_name = insert_before_side_suffix(reader_name, f"_tc{n_try}")
            n_try += 1

    state = _enter_edit_mode(view_layer, arm_obj)
    try:
        eb = arm_obj.data.edit_bones
        par = eb.get(frame_parent_name)
        tgt = eb.get(target_bone_name)
        if par is None or tgt is None:
            raise ValueError(f"Reader bones require both {frame_parent_name!r} and {target_bone_name!r}")
        rb = eb.get(actual_name) or eb.new(actual_name)
        rb.head = tgt.head.copy()
        rb.tail = tgt.tail.copy()
        rb.align_roll(tgt.z_axis)
        rb.parent = par
        rb.use_connect = False
        rb.use_deform = False
    finally:
        _exit_edit_mode(view_layer, arm_obj, state)

    r_deps = sorted({frame_parent_name, target_bone_name})
    data_b = arm_obj.data.bones[actual_name]
    write_bone_meta(
        data_b, "reader",
        {
            "owner": str(owner),
            "frame_parent": frame_parent_name,
            "target": target_bone_name,
            "rest_deps": r_deps,
            "rest_hash": rest_matrix_hash(arm_obj, r_deps),
        },
    )
    pb = arm_obj.pose.bones[actual_name]
    pb.rotation_mode = "QUATERNION"
    cname = "Angelo_TC_Reader"
    con = pb.constraints.get(cname)
    if con is None:
        con = pb.constraints.new("COPY_TRANSFORMS")
        con.name = cname
    con.target = arm_obj
    con.subtarget = target_bone_name
    con.target_space = "WORLD"
    con.owner_space = "WORLD"
    con.mix_mode = "REPLACE"
    con.influence = 1.0
    return actual_name


def build_twist_bones(view_layer, arm_obj, limb_entry, twist_count, mode, naming="AUTO", all_skinned_meshes=()):
    """Build or update sibling deform twist bones under segment ``S`` (preserving direct game-rig hierarchy).

    Cleans up stale twist bones (drivers, corrective parent/donor links, and vertex groups on all skinned meshes)
    when rebuilding with a different ``twist_count`` or ``mode``, and validates strict axis collinearity
    (< 1e-4 * L_S) and roll agreement (< 0.01 deg) without leaving untagged orphans on failure.
    Returns ``{mode, segment, child, parent, node_names, node_ts, twist_children, reader_bone, rest_hash, stale_bones}``.
    """
    seg_name = limb_entry["segment_bone"]
    child_name = limb_entry.get("child_bone")
    parent_name = limb_entry.get("parent_bone")
    limb = limb_entry["limb"]
    side = limb_entry["side"]
    all_ts, child_ts = node_positions(twist_count, mode)
    n_intervals = max(1, int(twist_count))

    # Pre-plan names & detect stale previously-owned twist bones for this segment BEFORE mutating EditBones
    wanted_pairs = []
    wanted_set = set()
    for idx, t_val in enumerate(child_ts, 1):
        tname = make_twist_bone_name(arm_obj, seg_name, limb, side, idx, naming=naming)
        wanted_pairs.append((tname, float(t_val)))
        wanted_set.add(tname)

    t_only_planned = [nm for nm, _ in wanted_pairs]
    if mode == "DISTAL":
        planned_nodes = [seg_name, *t_only_planned]
    elif mode == "PROXIMAL":
        planned_nodes = [*t_only_planned, seg_name]
    else:
        planned_nodes = t_only_planned
    new_prox_node = planned_nodes[0]
    new_dist_node = planned_nodes[-1]

    stale_names = []
    old_twist_t = {}
    for b in arm_obj.data.bones:
        meta = read_bone_meta(b)
        if b.get(TAG_ROLE) == "twist" and meta is not None and meta.get("segment") == seg_name:
            old_twist_t[b.name] = float(meta.get("t", 0.5))
            if b.name not in wanted_set:
                stale_names.append(b.name)

    # Check if a twist reader bone is stale (e.g. switched to PROXIMAL or child is now a direct child)
    need_twist_reader = False
    if mode in ("DISTAL", "BOTH") and child_name and child_name in arm_obj.data.bones:
        cb_chk = arm_obj.data.bones[child_name]
        need_twist_reader = (cb_chk.parent is None or cb_chk.parent.name != seg_name)
    stale_readers = []
    if not need_twist_reader:
        for b in arm_obj.data.bones:
            if b.get(TAG_ROLE) == "reader":
                rmeta = read_bone_meta(b) or {}
                if rmeta.get("owner") == "twist" and rmeta.get("frame_parent") == seg_name:
                    stale_readers.append(b.name)

    # Plan surviving corrective & corrective-reader retargeting (handles N shrink, N grow, mode switch, and BUILD_CORRECTIVES-before-BUILD_TWIST!)
    stale_set = set(stale_names)
    old_chain_set = set(old_twist_t.keys()) | stale_set
    retarget_corrs = []  # (corr_name, old_donor, new_donor)
    retarget_readers = []  # (reader_name, new_frame_parent)
    for b in arm_obj.data.bones:
        role = b.get(TAG_ROLE)
        if role == "corrective":
            cmeta = read_bone_meta(b) or {}
            old_d = cmeta.get("donor")
            par_n = b.parent.name if b.parent is not None else None
            c_end = str(cmeta.get("end") or "").upper()
            on_this_limb = (
                (old_d in old_chain_set)
                or (par_n in old_chain_set)
                or (old_d == seg_name and (mode == "BOTH" or c_end in ("PROXIMAL", "DISTAL")))
            )
            if on_this_limb:
                if c_end == "DISTAL":
                    new_d = new_dist_node
                elif c_end == "PROXIMAL":
                    new_d = new_prox_node
                elif old_d in old_twist_t:
                    new_d = new_dist_node if old_twist_t[old_d] >= 0.5 else new_prox_node
                else:
                    # Fallback by head projection along segment
                    seg_b0 = arm_obj.data.bones[seg_name]
                    sv0 = seg_b0.tail_local - seg_b0.head_local
                    t_c = ((b.head_local - seg_b0.head_local).dot(sv0) / max(sv0.length_squared, 1e-8))
                    new_d = new_dist_node if t_c >= 0.5 else new_prox_node
                if new_d != old_d or par_n != new_d:
                    retarget_corrs.append((b.name, old_d, new_d))
        elif role == "reader":
            rmeta = read_bone_meta(b) or {}
            if rmeta.get("owner") == "corrective" and rmeta.get("frame_parent") in stale_set:
                fp = rmeta.get("frame_parent")
                new_fp = new_dist_node if old_twist_t.get(fp, 0.5) >= 0.5 else new_prox_node
                retarget_readers.append((b.name, new_fp))

    existing_before = {b.name for b in arm_obj.data.bones}
    created_names = []
    newly_added = []
    state = _enter_edit_mode(view_layer, arm_obj)
    try:
        eb = arm_obj.data.edit_bones
        seg = eb.get(seg_name)
        if seg is None:
            raise ValueError(f"Segment bone {seg_name!r} not found")
        seg_head = seg.head.copy()
        seg_vec = seg.tail - seg.head
        seg_len = seg_vec.length
        if seg_len < 1e-5:
            raise ValueError(f"Segment bone {seg_name!r} has near-zero length")
        seg_dir = seg_vec / seg_len
        seg_z = seg.z_axis.copy()
        twist_len = max(seg_len / float(2 * n_intervals), 1e-3)

        for tname, t_val in wanted_pairs:
            tb = eb.get(tname)
            if tb is None:
                tb = eb.new(tname)
                newly_added.append(tname)
            tb.head = seg_head + seg_vec * float(t_val)
            tb.tail = tb.head + seg_dir * twist_len
            tb.align_roll(seg_z)
            tb.parent = seg
            tb.use_connect = False
            tb.use_deform = True
            tb.bbone_segments = 1
            created_names.append((tname, float(t_val)))

        for cname, _old_d, new_d in retarget_corrs:
            cb = eb.get(cname)
            pb_new = eb.get(new_d)
            if cb is not None and pb_new is not None:
                cb.parent = pb_new

        for rname, new_fp in retarget_readers:
            rb = eb.get(rname)
            pb_new = eb.get(new_fp)
            if rb is not None and pb_new is not None:
                rb.parent = pb_new

        for sname in stale_names + stale_readers:
            old_b = eb.get(sname)
            if old_b is not None:
                eb.remove(old_b)
    finally:
        _exit_edit_mode(view_layer, arm_obj, state)

    # Validate strict axis collinearity (< 1e-4 * L) and roll match (< 0.01 deg) BEFORE folding weights (Opus P2-4)
    seg_b = arm_obj.data.bones[seg_name]
    seg_h = seg_b.head_local
    seg_v = seg_b.tail_local - seg_b.head_local
    seg_l = seg_v.length
    seg_d = seg_v / seg_l
    seg_x = seg_b.matrix_local.to_3x3().col[0].normalized()

    dep_bones = sorted({b for b in (seg_name, child_name, parent_name) if b})
    rhash = rest_matrix_hash(arm_obj, dep_bones)

    try:
        for tname, t_val in created_names:
            tb = arm_obj.data.bones[tname]
            rel = tb.head_local - seg_h
            proj = rel.dot(seg_d)
            axis_err = (rel - seg_d * proj).length
            if axis_err > 1e-4 * seg_l:
                raise RuntimeError(f"Twist bone {tname!r} off segment axis by {axis_err:.6f}m (> 1e-4*L)")
            tx = tb.matrix_local.to_3x3().col[0].normalized()
            roll_err_deg = math.degrees(math.atan2(float(seg_x.cross(tx).length), float(seg_x.dot(tx))))
            if roll_err_deg > 0.01:
                raise RuntimeError(f"Twist bone {tname!r} roll mismatch {roll_err_deg:.4f} deg (> 0.01 deg)")
    except Exception:
        if newly_added:
            st_clean = _enter_edit_mode(view_layer, arm_obj)
            try:
                eb = arm_obj.data.edit_bones
                for nm in newly_added:
                    if nm not in existing_before and nm in eb:
                        eb.remove(eb[nm])
            finally:
                _exit_edit_mode(view_layer, arm_obj, st_clean)
        raise

    # Delete drivers targeting removed stale twist/reader bones (AFTER edit-mode + validation succeeded! Opus P2-1)
    if stale_names or stale_readers:
        rm_drv_set = stale_set | set(stale_readers)
        if arm_obj.animation_data and arm_obj.animation_data.drivers:
            for fc in list(arm_obj.animation_data.drivers):
                if driver_bone_name(fc.data_path) in rm_drv_set:
                    arm_obj.animation_data.drivers.remove(fc)

    # Update metadata on retargeted correctives & readers, and fold stale twist vertex groups across ALL skinned meshes
    retargeted_report = []
    for cname, old_d, new_d in retarget_corrs:
        cb = arm_obj.data.bones.get(cname)
        if cb is not None:
            cmeta = read_bone_meta(cb) or {}
            cmeta["donor"] = new_d
            if cmeta.get("proximal") in stale_set:
                cmeta["proximal"] = seg_name
            c_deps = sorted({x for x in (cmeta.get("donor"), cmeta.get("proximal"), cmeta.get("distal"), cmeta.get("reader")) if x})
            cmeta["rest_deps"] = c_deps
            cmeta["rest_hash"] = rest_matrix_hash(arm_obj, c_deps)
            write_bone_meta(cb, "corrective", cmeta)
            retargeted_report.append({"corrective": cname, "old_donor": old_d, "new_donor": new_d})
    for rname, new_fp in retarget_readers:
        rb = arm_obj.data.bones.get(rname)
        if rb is not None:
            rmeta = read_bone_meta(rb) or {}
            rmeta["frame_parent"] = new_fp
            r_deps = sorted({x for x in (new_fp, rmeta.get("target")) if x})
            rmeta["rest_deps"] = r_deps
            rmeta["rest_hash"] = rest_matrix_hash(arm_obj, r_deps)
            write_bone_meta(rb, "reader", rmeta)

    if stale_names:
        seen_mdata = set()
        for mobj in all_skinned_meshes or ():
            data_id = id(mobj.data) if mobj.data is not None else id(mobj)
            first_for_data = data_id not in seen_mdata
            seen_mdata.add(data_id)
            vg_seg = mobj.vertex_groups.get(seg_name) or mobj.vertex_groups.new(name=seg_name)
            seg_gid = vg_seg.index
            for sname in stale_names:
                vg_old = mobj.vertex_groups.get(sname)
                if vg_old is None:
                    continue
                if first_for_data:
                    old_gid = vg_old.index
                    for v in mobj.data.vertices:
                        sw = next((g.weight for g in v.groups if g.group == old_gid), 0.0)
                        if sw > 0.0:
                            dw = next((g.weight for g in v.groups if g.group == seg_gid), 0.0)
                            vg_seg.add([v.index], min(1.0, dw + sw), "REPLACE")
                mobj.vertex_groups.remove(vg_old)

    for tname, t_val in created_names:
        tb = arm_obj.data.bones[tname]
        write_bone_meta(
            tb, "twist",
            {
                "limb": limb,
                "side": side,
                "segment": seg_name,
                "donor": seg_name,
                "child": child_name,
                "parent": parent_name,
                "mode": mode,
                "t": round(float(t_val), 6),
                "rest_deps": dep_bones,
                "rest_hash": rhash,
            },
        )
        pb = arm_obj.pose.bones[tname]
        pb.rotation_mode = "XYZ"

    # If DISTAL/BOTH and child bone is not a direct Blender child of seg_name, create a lightweight reader bone
    reader_bone = None
    if need_twist_reader:
        reader_bone = ensure_reader_bone(
            view_layer, arm_obj, seg_name, child_name, f"TC_READ_{seg_name}_child", owner="twist",
        )

    return {
        "mode": mode,
        "segment": seg_name,
        "child": child_name,
        "parent": parent_name,
        "node_names": planned_nodes,
        "node_ts": list(all_ts),
        "twist_children": created_names,
        "reader_bone": reader_bone,
        "rest_hash": rhash,
        "stale_bones": stale_names,
        "retargeted_correctives": retargeted_report,
    }


def detect_stale_and_donor_warnings(arm_obj, meshes):
    """Detect rest-hash drift after bone edits, Euler donor helpers, and potential double-correction shape keys."""
    warnings = []
    stale_bones = []
    donor_euler = []
    for b in arm_obj.data.bones:
        role = b.get(TAG_ROLE)
        meta = read_bone_meta(b)
        if role and meta and meta.get("rest_hash"):
            deps = meta.get("rest_deps")
            if not deps:
                deps = [
                    x for x in (
                        meta.get("segment"), meta.get("child"), meta.get("parent"),
                        meta.get("donor"), meta.get("proximal"), meta.get("distal"),
                        meta.get("reader"), meta.get("frame_parent"), meta.get("target"),
                    )
                    if x
                ]
            if deps and rest_matrix_hash(arm_obj, deps) != meta["rest_hash"]:
                stale_bones.append(b.name)
        elif _is_euler_donor_helper(arm_obj, b.name):
            donor_euler.append(b.name)
    if stale_bones:
        warnings.append(
            f"Rest-pose matrices changed since build for {len(stale_bones)} tagged bone(s) ({', '.join(stale_bones[:4])}); re-run BUILD_TWIST/BUILD_CORRECTIVES."
        )
    if donor_euler:
        warnings.append(
            f"Found Euler-driven donor twist helper(s) ({', '.join(donor_euler[:4])}); ADOPT skips these to avoid gimbal flips."
        )
    donor_sk = []
    for mobj in meshes or ():
        sk = getattr(mobj.data, "shape_keys", None)
        if sk is not None:
            for kb in sk.key_blocks:
                if kb.name.startswith("Corr_") and not kb.mute:
                    donor_sk.append(f"{mobj.name}:{kb.name}")
    if donor_sk:
        warnings.append(
            f"Active corrective shape key(s) detected ({', '.join(donor_sk[:4])}); mute or scale down to avoid double correction."
        )
    return warnings, stale_bones, donor_euler, donor_sk


__all__ = (
    "LIMB_ROLE_MAP",
    "TAG_META",
    "TAG_ROLE",
    "TAG_TOPO_HASH",
    "TAG_WEIGHT_SNAP",
    "TC_VERSION",
    "UE5_TWIST_PREFIX",
    "bone_has_keyframes",
    "build_twist_bones",
    "compute_body_frame",
    "detect_hinge_bend_direction",
    "detect_stale_and_donor_warnings",
    "discover_limbs",
    "driver_bone_name",
    "ensure_reader_bone",
    "find_existing_twist_chain",
    "find_skinned_meshes",
    "insert_before_side_suffix",
    "is_rigify_armature",
    "make_twist_bone_name",
    "read_bone_meta",
    "resolve_armature_and_meshes",
    "resolve_org_or_role_bone",
    "resolve_twist_mode",
    "rest_matrix_hash",
    "safe_role_map",
    "write_bone_meta",
)
