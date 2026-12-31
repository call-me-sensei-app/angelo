# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live interactive Multi-Pivot session rig for Angelo Animator Pack.

Cycle-free helper chain:
    ``base (M0 baked, own Action) -> P1 -> P2 -> ... -> tip``
    ``out  (M0 baked, own Action) <- Copy Location + Copy Rotation from tip``
    ``target <- Copy Location + Copy Rotation from out (last in stack, influence 1)``

Static pivot offsets live in ``matrix_parent_inverse`` so ``Alt+R`` restores rest cleanly,
scale stays strictly on ``target`` (no Copy Transforms shear), Lock Object Modes is handled
by switching to Object Mode while posing pivots and restoring Pose Mode at Bake or Cancel.
"""

import hashlib
import json
import math

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import (
    anim_channels,
    anim_offset_layer as aol,
    anim_offset_math as om,
    animator_pivot_core as pcore,
    animator_pivot_math as pmath,
)
from .refusal_codes import RefusalError

SESSION_PROP = "angelo_pivot_session_v1"
PIVOT_NODE_PROP = "angelo_pivot_node_v1"
CON_LOC_NAME = "Angelo_MultiPivot_Loc"
CON_ROT_NAME = "Angelo_MultiPivot_Rot"
OUT_LOC_NAME = "Angelo_MultiPivot_OutLoc"
OUT_ROT_NAME = "Angelo_MultiPivot_OutRot"
COLLECTION_PREFIX = "Angelo_PivotSession_"
OWNER_TAG = "multipivot"


def _target_entity(target_obj, bone_name):
    if target_obj.type == "ARMATURE" and bone_name:
        return target_obj.pose.bones.get(bone_name)
    return target_obj


def _session_constraints(entity):
    if entity is None:
        return []
    return [c for c in entity.constraints if c.name in (CON_LOC_NAME, CON_ROT_NAME)]


def cleanup_orphaned_pivot_constraints(target_obj, bone_name="", *, scene=None):
    """Remove any leftover ``Angelo_MultiPivot_*`` constraints whose helper target or session base was manually deleted."""
    ent = _target_entity(target_obj, bone_name) if target_obj is not None else None
    if ent is None:
        return 0
    live_outs = set()
    if scene is not None:
        for base in list_active_pivot_sessions(scene):
            out_o = base.get("angelo_pivot_out")
            if out_o is not None:
                live_outs.add(out_o.name)
    removed = 0
    for c in list(_session_constraints(ent)):
        tgt = getattr(c, "target", None)
        orphaned = (tgt is None) or (tgt.name not in bpy.data.objects) or (scene is not None and tgt.name not in live_outs)
        if orphaned:
            ent.constraints.remove(c)
            removed += 1
    return removed


def _object_has_keyframes(obj):
    """Return True if ``obj`` has any keyframes on its assigned Action."""
    ad = getattr(obj, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is None:
        return False
    slot = getattr(ad, "action_slot", None)
    for layer in getattr(act, "layers", ()):
        if slot is not None:
            bag = anim_channels.layer_bag(layer, slot)
            if bag is not None and any(len(c.keyframe_points) for c in bag.fcurves):
                return True
        else:
            for strip in getattr(layer, "strips", ()):
                for bag in getattr(strip, "channelbags", ()):
                    if any(len(c.keyframe_points) for c in bag.fcurves):
                        return True
    return False


def _base_curve_fingerprint(target_obj, bone_name=""):
    """Deterministic digest of target's current base transform curves (detects stale session base)."""
    h = hashlib.sha256()
    ad = getattr(target_obj, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    slot = getattr(ad, "action_slot", None) if ad is not None else None
    esc = bpy.utils.escape_identifier(bone_name) if bone_name else ""
    prefix = f'pose.bones["{esc}"].' if bone_name else ""
    wanted = {
        prefix + "location",
        prefix + "rotation_euler",
        prefix + "rotation_quaternion",
        prefix + "rotation_axis_angle",
    }
    if act is not None and slot is not None:
        for layer in act.layers:
            bag = anim_channels.layer_bag(layer, slot)
            if bag is None:
                continue
            for c in sorted(bag.fcurves, key=lambda fc: (fc.data_path, fc.array_index)):
                if c.data_path not in wanted:
                    continue
                h.update(f"{layer.name}:{c.data_path}:{c.array_index}:".encode("utf-8"))
                for kp in c.keyframe_points:
                    h.update(f"{kp.co.x:.4f},{kp.co.y:.6f};".encode("utf-8"))
    return h.hexdigest()[:16]


def _bake_rigid_empty(empty_obj, m0_by_frame, frames):
    """Bake rigid ``(pos, quat)`` keyframes onto a helper Empty's own private Action."""
    act = bpy.data.actions.new(f"{empty_obj.name}_Action")
    ad = empty_obj.animation_data or empty_obj.animation_data_create()
    ad.action = act
    if hasattr(ad, "action_slot"):
        slot = act.slots.new(id_type="OBJECT", name=empty_obj.name)
        ad.action_slot = slot
    bag = anim_channels.channelbag(empty_obj, ensure=True)
    empty_obj.rotation_mode = "QUATERNION"
    prev_q = None
    loc_curves = [bag.fcurves.new("location", index=i, group_name="Object Transforms") for i in range(3)]
    rot_curves = [bag.fcurves.new("rotation_quaternion", index=i, group_name="Object Transforms") for i in range(4)]
    for f in frames:
        pos, q = m0_by_frame[f]
        if prev_q is not None and (prev_q[0] * q[0] + prev_q[1] * q[1] + prev_q[2] * q[2] + prev_q[3] * q[3]) < 0.0:
            q = (-q[0], -q[1], -q[2], -q[3])
        prev_q = q
        for i in range(3):
            kp = loc_curves[i].keyframe_points.insert(float(f), float(pos[i]), options={"FAST"})
            kp.interpolation = "LINEAR"
        for i in range(4):
            kp = rot_curves[i].keyframe_points.insert(float(f), float(q[i]), options={"FAST"})
            kp.interpolation = "LINEAR"
    for c in (*loc_curves, *rot_curves):
        c.extrapolation = "CONSTANT"
        c.update()
    return act


def _sample_target_m0(scene, target_obj, bone_name, frames, view_layer):
    """Sample target's rigid world transforms across ``frames`` with session constraints muted."""
    ent = _target_entity(target_obj, bone_name)
    cons = _session_constraints(ent)
    saved_mute = [(c, bool(c.mute)) for c in cons]
    orig_frame = int(scene.frame_current)
    orig_sub = float(getattr(scene, "frame_subframe", 0.0))
    m0 = {}
    try:
        for c, _ in saved_mute:
            c.mute = True
        for f in frames:
            scene.frame_set(f)
            view_layer.update()
            m0[f] = pcore._read_world_rigid(target_obj, bone_name=bone_name)
    finally:
        for c, was in saved_mute:
            c.mute = was
        scene.frame_set(orig_frame, subframe=orig_sub)
        view_layer.update()
    return m0


def _rigid_to_matrix(rigid):
    pos, q = rigid
    return Matrix.LocRotScale(Vector(pos), Quaternion(q), Vector((1.0, 1.0, 1.0)))


def _set_parent_keep_rest(child, parent, world_mat):
    """Parent ``child`` to ``parent`` placing static offset in ``matrix_parent_inverse`` so Alt-R restores rest."""
    child.parent = parent
    child.matrix_parent_inverse = parent.matrix_world.inverted_safe() @ world_mat
    child.location = (0.0, 0.0, 0.0)
    child.rotation_mode = "XYZ"
    child.rotation_euler = (0.0, 0.0, 0.0)
    child.scale = (1.0, 1.0, 1.0)


def list_active_pivot_sessions(scene):
    """Return list of live session base objects in ``scene``."""
    out = []
    for obj in getattr(scene, "objects", ()):
        if SESSION_PROP in obj:
            out.append(obj)
    return out


def find_active_pivot_session(scene, target_obj=None, bone_name="", active_obj=None):
    """Find an open live Multi-Pivot session base matching ``active_obj`` or ``(target_obj, bone_name)``."""
    if active_obj is not None:
        if SESSION_PROP in active_obj:
            return active_obj
        if PIVOT_NODE_PROP in active_obj:
            base = active_obj.get("angelo_pivot_session_base")
            if base is not None and SESSION_PROP in base:
                return base
    sessions = list_active_pivot_sessions(scene)
    if target_obj is None:
        return sessions[0] if sessions else None
    for base in sessions:
        tgt = base.get("angelo_pivot_target")
        bn = str(base.get("angelo_pivot_bone") or "")
        if tgt == target_obj and (not bone_name or not bn or bn == bone_name):
            return base
    return None


def assert_no_active_pivot_session(scene, target_obj=None, bone_name=""):
    """Refuse conflicting animator operations while a live Multi-Pivot session is open."""
    sess = find_active_pivot_session(scene, target_obj=target_obj, bone_name=bone_name)
    if sess is not None:
        raise RefusalError(
            f"PIVOT_SESSION_ACTIVE: Live Multi-Pivot session {sess.name!r} is open on "
            f"{getattr(sess.get('angelo_pivot_target'), 'name', '')!r}; bake or cancel it first",
            code="VALIDATION",
        )


def _session_pivots(base_obj):
    raw = json.loads(str(base_obj[SESSION_PROP]))
    out = []
    for key in raw.get("pivot_keys", ()):
        p = base_obj.get(key)
        if p is not None and p.name in bpy.data.objects:
            out.append(p)
    return out


def create_pivot_session(
    scene,
    target_obj,
    bone_name="",
    *,
    pivot_source="CURSOR",
    pivot_xyz=None,
    base_motion="HOLD",
    frame_start=None,
    frame_end=None,
    view_layer=None,
):
    """Start a cycle-free live Multi-Pivot session on ``target_obj`` (and optional pose ``bone_name``)."""
    cleanup_orphaned_pivot_constraints(target_obj, bone_name=bone_name, scene=scene)
    pcore._guard_pivot_target(target_obj, bone_name=bone_name)
    assert_no_active_pivot_session(scene, target_obj=target_obj, bone_name=bone_name)
    ad = getattr(target_obj, "animation_data", None)
    if ad is not None and getattr(ad, "use_tweak_mode", False):
        raise RefusalError("Exit NLA tweak mode before starting a Multi-Pivot session", code="VALIDATION")

    vl = view_layer or scene.view_layers[0]
    fs = int(scene.frame_start if frame_start is None else frame_start)
    fe = int(scene.frame_end if frame_end is None else frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    if (fe - fs + 1) > pmath.MAX_PIVOT_FRAMES:
        raise RefusalError(
            f"FRAME_BUDGET_EXCEEDED: Multi-Pivot session frame range ({fe - fs + 1}) exceeds {pmath.MAX_PIVOT_FRAMES} frames",
            code="LIMIT_EXCEEDED",
        )
    frames = list(range(fs, fe + 1))
    mode = str(base_motion or "HOLD").upper()
    if mode not in pmath.BASE_MOTION_MODES:
        raise ValueError(f"Unsupported base_motion {base_motion!r}")

    prev_mode = getattr(target_obj, "mode", "OBJECT")
    orig_frame = int(scene.frame_current)
    m0 = _sample_target_m0(scene, target_obj, bone_name, frames, vl)
    cur_f = max(fs, min(fe, orig_frame))
    m0_cur = m0.get(cur_f, m0[fs])
    m0_base = {f: (m0_cur if mode == "HOLD" else m0[f]) for f in frames}

    if pivot_xyz is not None:
        p1_pos = Vector((float(pivot_xyz[0]), float(pivot_xyz[1]), float(pivot_xyz[2])))
    elif str(pivot_source).upper() == "FLOOR":
        p1_pos = Vector((m0_cur[0][0], m0_cur[0][1], 0.0))
    elif str(pivot_source).upper() == "TARGET":
        p1_pos = Vector(m0_cur[0])
    else:
        p1_pos = scene.cursor.location.copy()

    suffix = f"{target_obj.name}_{bone_name}" if bone_name else target_obj.name
    created_objs = []
    created_cons = []
    col = None
    ent = _target_entity(target_obj, bone_name)
    try:
        col = bpy.data.collections.new(f"{COLLECTION_PREFIX}{suffix}")
        scene.collection.children.link(col)

        base = bpy.data.objects.new(f"Angelo_PivotBase_{suffix}", None)
        base.empty_display_type = "PLAIN_AXES"
        base.empty_display_size = 0.08
        base.hide_viewport = True
        col.objects.link(base)
        created_objs.append(base)
        _bake_rigid_empty(base, m0_base, frames)

        out = bpy.data.objects.new(f"Angelo_PivotOut_{suffix}", None)
        out.empty_display_type = "PLAIN_AXES"
        out.empty_display_size = 0.08
        out.hide_viewport = True
        col.objects.link(out)
        created_objs.append(out)
        _bake_rigid_empty(out, m0, frames)

        scene.frame_set(orig_frame)
        vl.update()

        p1 = bpy.data.objects.new(f"Angelo_Pivot1_{suffix}", None)
        p1.empty_display_type = "ARROWS"
        p1.empty_display_size = 0.25
        col.objects.link(p1)
        created_objs.append(p1)
        _set_parent_keep_rest(p1, base, Matrix.Translation(p1_pos))
        p1[PIVOT_NODE_PROP] = "1"
        p1["angelo_pivot_session_base"] = base

        tip = bpy.data.objects.new(f"Angelo_PivotTip_{suffix}", None)
        tip.empty_display_type = "PLAIN_AXES"
        tip.empty_display_size = 0.05
        tip.hide_viewport = True
        col.objects.link(tip)
        created_objs.append(tip)
        vl.update()
        _set_parent_keep_rest(tip, p1, _rigid_to_matrix(m0_cur))

        c_ol = out.constraints.new("COPY_LOCATION")
        c_ol.name = OUT_LOC_NAME
        c_ol.target = tip
        c_ol.influence = 1.0
        c_or = out.constraints.new("COPY_ROTATION")
        c_or.name = OUT_ROT_NAME
        c_or.target = tip
        c_or.influence = 1.0

        c_tl = ent.constraints.new("COPY_LOCATION")
        c_tl.name = CON_LOC_NAME
        c_tl.target = out
        c_tl.influence = 1.0
        created_cons.append(c_tl)
        c_tr = ent.constraints.new("COPY_ROTATION")
        c_tr.name = CON_ROT_NAME
        c_tr.target = out
        c_tr.influence = 1.0
        created_cons.append(c_tr)

        base["angelo_pivot_target"] = target_obj
        base["angelo_pivot_bone"] = bone_name or ""
        base["angelo_pivot_out"] = out
        base["angelo_pivot_tip"] = tip
        base["angelo_pivot_col"] = col
        base["angelo_pivot_p_1"] = p1
        base[SESSION_PROP] = json.dumps({
            "bone_name": bone_name or "",
            "base_motion": mode,
            "frame_start": fs,
            "frame_end": fe,
            "hold_frame": cur_f,
            "prev_mode": prev_mode,
            "fingerprint": _base_curve_fingerprint(target_obj, bone_name),
            "pivot_keys": ["angelo_pivot_p_1"],
            "next_pivot_id": 2,
        }, separators=(",", ":"))
    except Exception:
        for c in created_cons:
            try:
                ent.constraints.remove(c)
            except Exception:
                pass
        for o in reversed(created_objs):
            pcore._remove_object_and_own_action(o)
        if col is not None and col.name in bpy.data.collections:
            if col.name in scene.collection.children:
                scene.collection.children.unlink(col)
            if col.users == 0:
                bpy.data.collections.remove(col)
        raise

    # Switch out of Pose Mode so Lock Object Modes doesn't block selecting P1.
    try:
        if prev_mode != "OBJECT" and bpy.ops.object.mode_set.poll():
            bpy.ops.object.mode_set(mode="OBJECT")
        for o in vl.objects:
            o.select_set(False)
        p1.select_set(True)
        vl.objects.active = p1
    except Exception:
        pass
    vl.update()

    return {
        "session_base": base.name,
        "pivot_object": p1.name,
        "pivot_count": 1,
        "target_object": target_obj.name,
        "bone_name": bone_name or "",
        "base_motion": mode,
        "pivot_xyz": [round(float(c), 5) for c in p1_pos],
    }


def add_pivot_to_session(scene, session_base, *, pivot_source="CURSOR", pivot_xyz=None, name="", view_layer=None):
    """Append a new live rotation pivot to an open Multi-Pivot session with zero pop at current frame."""
    if session_base is None or SESSION_PROP not in session_base:
        raise ValueError("No open Multi-Pivot session found")
    meta = json.loads(str(session_base[SESSION_PROP]))
    pivots = _session_pivots(session_base)
    if len(pivots) >= pmath.MAX_MULTI_PIVOTS:
        raise RefusalError(f"Maximum {pmath.MAX_MULTI_PIVOTS} pivots per session reached", code="LIMIT_EXCEEDED")
    tip = session_base.get("angelo_pivot_tip")
    col = session_base.get("angelo_pivot_col") or scene.collection
    vl = view_layer or scene.view_layers[0]
    vl.update()
    last_p = pivots[-1] if pivots else session_base
    tip_world = tip.matrix_world.copy()

    if pivot_xyz is not None:
        pos = Vector((float(pivot_xyz[0]), float(pivot_xyz[1]), float(pivot_xyz[2])))
    elif str(pivot_source).upper() == "FLOOR":
        pos = Vector((tip_world.translation.x, tip_world.translation.y, 0.0))
    elif str(pivot_source).upper() == "TARGET":
        pos = tip_world.translation.copy()
    else:
        pos = scene.cursor.location.copy()

    next_id = max(int(meta.get("next_pivot_id", len(pivots) + 1)), len(pivots) + 1)
    while f"angelo_pivot_p_{next_id}" in session_base:
        next_id += 1
    label = str(name or "").strip() or f"Pivot{next_id}"
    new_p = bpy.data.objects.new(f"Angelo_{label}_{next_id}", None)
    new_p.empty_display_type = "ARROWS"
    new_p.empty_display_size = 0.25
    col.objects.link(new_p)
    _set_parent_keep_rest(new_p, last_p, Matrix.Translation(pos))
    new_p[PIVOT_NODE_PROP] = str(next_id)
    new_p["angelo_pivot_session_base"] = session_base
    vl.update()
    _set_parent_keep_rest(tip, new_p, tip_world)

    key = f"angelo_pivot_p_{next_id}"
    session_base[key] = new_p
    live_keys = [k for k in meta.get("pivot_keys", ()) if session_base.get(k) is not None and session_base.get(k).name in bpy.data.objects]
    meta["pivot_keys"] = live_keys + [key]
    meta["next_pivot_id"] = next_id + 1
    session_base[SESSION_PROP] = json.dumps(meta, separators=(",", ":"))
    try:
        for o in vl.objects:
            o.select_set(False)
        new_p.select_set(True)
        vl.objects.active = new_p
    except Exception:
        pass
    vl.update()
    return {
        "session_base": session_base.name,
        "pivot_object": new_p.name,
        "pivot_count": len(meta["pivot_keys"]),
        "pivot_xyz": [round(float(c), 5) for c in pos],
    }


def relocate_pivot(scene, pivot_obj, *, pivot_source="CURSOR", pivot_xyz=None, view_layer=None):
    """Move an unkeyed live session pivot to a new contact location and reset its rotation cleanly."""
    if pivot_obj is None or PIVOT_NODE_PROP not in pivot_obj:
        raise ValueError("Selected object is not an active Multi-Pivot handle")
    if _object_has_keyframes(pivot_obj):
        raise RefusalError(
            "PIVOT_ALREADY_KEYED: Cannot relocate a pivot handle that already has keyframes; "
            "use Add Pivot to chain a new contact pivot instead",
            code="VALIDATION",
        )
    base = pivot_obj.get("angelo_pivot_session_base")
    tip = base.get("angelo_pivot_tip") if base is not None else None
    vl = view_layer or scene.view_layers[0]
    vl.update()
    src = str(pivot_source or "CURSOR").upper()
    if pivot_xyz is not None:
        pos = Vector((float(pivot_xyz[0]), float(pivot_xyz[1]), float(pivot_xyz[2])))
    elif src == "FLOOR":
        ref = tip.matrix_world.translation if tip is not None else pivot_obj.matrix_world.translation
        pos = Vector((ref.x, ref.y, 0.0))
    elif src == "TARGET":
        pos = tip.matrix_world.translation.copy() if tip is not None else pivot_obj.matrix_world.translation.copy()
    else:
        pos = scene.cursor.location.copy()

    child_worlds = [(ch, ch.matrix_world.copy()) for ch in pivot_obj.children]
    parent = pivot_obj.parent
    if parent is not None:
        _set_parent_keep_rest(pivot_obj, parent, Matrix.Translation(pos))
    else:
        pivot_obj.location = pos
        pivot_obj.rotation_euler = (0.0, 0.0, 0.0)
    vl.update()
    for ch, mw in child_worlds:
        _set_parent_keep_rest(ch, pivot_obj, mw)
    vl.update()
    return {"pivot_object": pivot_obj.name, "pivot_xyz": [round(float(c), 5) for c in pos]}


def roll_and_key_pivot(scene, pivot_obj, delta_rot_deg, *, frame=None, key_start_frame=None, view_layer=None):
    """Apply an Euler rotation delta to a live pivot Empty and key it so rolls never vanish on scrub."""
    if pivot_obj is None or PIVOT_NODE_PROP not in pivot_obj:
        raise ValueError("Selected object is not an active Multi-Pivot handle")
    vl = view_layer or scene.view_layers[0]
    f = int(scene.frame_current if frame is None else frame)
    if key_start_frame is not None and int(key_start_frame) != f and not _object_has_keyframes(pivot_obj):
        pivot_obj.keyframe_insert(data_path="rotation_euler", frame=int(key_start_frame))
    pivot_obj.rotation_mode = "XYZ"
    cur = pivot_obj.rotation_euler
    pivot_obj.rotation_euler = Euler((
        cur.x + math.radians(float(delta_rot_deg[0])),
        cur.y + math.radians(float(delta_rot_deg[1])),
        cur.z + math.radians(float(delta_rot_deg[2])),
    ), "XYZ")
    pivot_obj.keyframe_insert(data_path="rotation_euler", frame=f)
    vl.update()
    return {
        "pivot_object": pivot_obj.name,
        "frame": f,
        "rotation_deg": [round(math.degrees(v), 3) for v in pivot_obj.rotation_euler],
    }


def _cleanup_session_objects(scene, session_base, view_layer):
    meta = json.loads(str(session_base[SESSION_PROP]))
    target_obj = session_base.get("angelo_pivot_target")
    bone_name = str(meta.get("bone_name") or "")
    prev_mode = str(meta.get("prev_mode") or "OBJECT")
    ent = _target_entity(target_obj, bone_name) if target_obj is not None else None
    if ent is not None:
        for c in list(_session_constraints(ent)):
            ent.constraints.remove(c)
    objs = list(_session_pivots(session_base))
    for k in ("angelo_pivot_tip", "angelo_pivot_out"):
        o = session_base.get(k)
        if o is not None:
            objs.append(o)
    col = session_base.get("angelo_pivot_col")
    objs.append(session_base)
    for o in objs:
        pcore._remove_object_and_own_action(o)
    if col is not None and col.name in bpy.data.collections:
        if col.name in scene.collection.children:
            scene.collection.children.unlink(col)
        if col.users == 0:
            bpy.data.collections.remove(col)
    if target_obj is not None and target_obj.name in bpy.data.objects:
        try:
            for o in view_layer.objects:
                o.select_set(False)
            target_obj.select_set(True)
            view_layer.objects.active = target_obj
            if prev_mode == "POSE" and target_obj.type == "ARMATURE" and bpy.ops.object.mode_set.poll():
                bpy.ops.object.mode_set(mode="POSE")
        except Exception:
            pass
    view_layer.update()


def cancel_pivot_session(scene, session_base, *, view_layer=None):
    """Abort an open Multi-Pivot session and remove all helper constraints, Empties, Actions & collection."""
    if session_base is None or SESSION_PROP not in session_base:
        raise ValueError("No open Multi-Pivot session found")
    vl = view_layer or scene.view_layers[0]
    name = session_base.name
    _cleanup_session_objects(scene, session_base, vl)
    return {"cancelled": True, "session_base": name}


def bake_pivot_session(
    scene,
    session_base,
    *,
    frame_start=None,
    frame_end=None,
    falloff_frames=0,
    output_mode="BASE",
    key_mode="DENSE",
    max_slip_mm=pmath.DEFAULT_SPARSE_SLIP_MM,
    layer_name="Multi-Pivot",
    cleanup=True,
    view_layer=None,
):
    """Bake a live Multi-Pivot session onto its target (BASE or OFFSET_LAYER), verify whole & half frames, and clean up."""
    if session_base is None or SESSION_PROP not in session_base:
        raise ValueError("No open Multi-Pivot session found")
    meta = json.loads(str(session_base[SESSION_PROP]))
    target_obj = session_base.get("angelo_pivot_target")
    if target_obj is None or target_obj.name not in bpy.data.objects:
        raise ValueError("Multi-Pivot session target object no longer exists")
    bone_name = str(meta.get("bone_name") or "")
    pcore._guard_pivot_target(target_obj, bone_name=bone_name, allow_constraints=(CON_LOC_NAME, CON_ROT_NAME))

    vl = view_layer or scene.view_layers[0]
    fs = int(meta["frame_start"] if frame_start is None else frame_start)
    fe = int(meta["frame_end"] if frame_end is None else frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")
    if (fe - fs + 1) > pmath.MAX_PIVOT_FRAMES:
        raise RefusalError(
            f"FRAME_BUDGET_EXCEEDED: Multi-Pivot bake range ({fe - fs + 1}) exceeds {pmath.MAX_PIVOT_FRAMES} frames",
            code="LIMIT_EXCEEDED",
        )
    frames = list(range(fs, fe + 1))

    # Mute owned offset layer BEFORE sampling m0 so re-baking onto OFFSET_LAYER replaces idempotently!
    omode = str(output_mode or "BASE").upper()
    target_layer = layer_name or "Multi-Pivot"
    pre_mute_token = None
    act_now = target_obj.animation_data.action if getattr(target_obj, "animation_data", None) else None
    slot_now = getattr(target_obj.animation_data, "action_slot", None) if getattr(target_obj, "animation_data", None) else None
    from . import animator_pivot_apply as papply
    try:
        if omode == "OFFSET_LAYER" and act_now is not None:
            aol.preflight_offset_layer(
                act_now, slot_now, target_obj, target_layer, OWNER_TAG,
                papply._all_transform_paths_for_target(bone_name=bone_name),
            )
            pre_mute_token = aol.mute_owned_layer_for_sampling(act_now, target_layer, OWNER_TAG)

        # Resample base helper if target curves changed OR requested bake range widened beyond creation bounds.
        cur_fp = _base_curve_fingerprint(target_obj, bone_name)
        range_widened = fs < int(meta["frame_start"]) or fe > int(meta["frame_end"])
        if cur_fp != meta.get("fingerprint") or range_widened:
            hold_f = int(meta.get("hold_frame", frames[0]))
            sample_fs = sorted(set(frames) | {hold_f}) if meta.get("base_motion") == "HOLD" else frames
            m0_fresh = _sample_target_m0(scene, target_obj, bone_name, sample_fs, vl)
            m0_base = {f: (m0_fresh[hold_f] if meta.get("base_motion") == "HOLD" else m0_fresh[f]) for f in frames}
            old_act = session_base.animation_data.action if session_base.animation_data else None
            _bake_rigid_empty(session_base, m0_base, frames)
            if old_act is not None and old_act.users == 0:
                bpy.data.actions.remove(old_act)
            if not cleanup:
                meta["fingerprint"] = cur_fp
                meta["frame_start"] = min(fs, int(meta["frame_start"]))
                meta["frame_end"] = max(fe, int(meta["frame_end"]))
                session_base[SESSION_PROP] = json.dumps(meta, separators=(",", ":"))

        out_obj = session_base.get("angelo_pivot_out")
        orig_frame = int(scene.frame_current)
        orig_sub = float(getattr(scene, "frame_subframe", 0.0))
        rel = max(0, int(falloff_frames or 0))
        m0 = _sample_target_m0(scene, target_obj, bone_name, frames, vl)

        # Sample driven goal world transforms from `out` across whole and half frames.
        goal_whole = {}
        goal_half = {}
        try:
            for f in frames:
                scene.frame_set(f)
                vl.update()
                loc, rot, _ = out_obj.matrix_world.decompose()
                g_rigid = ((float(loc.x), float(loc.y), float(loc.z)), (float(rot.w), float(rot.x), float(rot.y), float(rot.z)))
                if rel > 0 and f > fe - rel:
                    s = pmath._smoothstep((f - (fe - rel)) / float(rel))
                    g_rigid = pmath.rigid_lerp_slerp(g_rigid, m0[f], s)
                goal_whole[f] = g_rigid
            for idx in range(len(frames) - 1):
                f = frames[idx]
                scene.frame_set(f, subframe=0.5)
                vl.update()
                loc, rot, _ = out_obj.matrix_world.decompose()
                g_rigid = ((float(loc.x), float(loc.y), float(loc.z)), (float(rot.w), float(rot.x), float(rot.y), float(rot.z)))
                if rel > 0 and (f + 0.5) > fe - rel:
                    s = pmath._smoothstep(((f + 0.5) - (fe - rel)) / float(rel))
                    m0_h = pmath.rigid_lerp_slerp(m0[f], m0[f + 1], 0.5)
                    g_rigid = pmath.rigid_lerp_slerp(g_rigid, m0_h, s)
                goal_half[f] = g_rigid
        finally:
            scene.frame_set(orig_frame, subframe=orig_sub)
            vl.update()

        # Collect pivot keyframes as SPARSE_FIT knot seeds AND contact anchors inside the restoration guard.
        from . import animator_pivot_bank as pbank
        knot_fs = []
        session_contact_specs = []
        for p_obj in _session_pivots(session_base):
            p_fs = []
            ad_p = getattr(p_obj, "animation_data", None)
            act_p = getattr(ad_p, "action", None) if ad_p is not None else None
            if act_p is not None:
                slot_p = getattr(ad_p, "action_slot", None)
                for lyr in getattr(act_p, "layers", ()):
                    bag_p = anim_channels.layer_bag(lyr, slot_p) if slot_p is not None else None
                    if bag_p is not None:
                        for fc in bag_p.fcurves:
                            for kp in fc.keyframe_points:
                                p_fs.append(float(kp.co.x))
            knot_fs.extend(p_fs)
            t0_c = min(p_fs) if p_fs else float(fs)
            t1_c = max(p_fs) if p_fs else float(fe)
            sample_f = int(max(fs, min(fe, round(t0_c))))
            scene.frame_set(sample_f)
            vl.update()
            p_world = tuple(float(c) for c in p_obj.matrix_world.translation)
            p_local = pbank.world_to_local_pivot(goal_whole[sample_f], p_world)
            session_contact_specs.append((t0_c, t1_c, p_local))
        scene.frame_set(orig_frame, subframe=orig_sub)
        vl.update()
    except Exception:
        if pre_mute_token is not None and act_now is not None:
            aol.restore_layer_state(act_now, pre_mute_token)
        raise

    res = papply._write_and_verify_goals(
        scene, target_obj, bone_name, frames, goal_whole, goal_half,
        output_mode=omode, layer_name=target_layer,
        mute_constraints=(CON_LOC_NAME, CON_ROT_NAME), view_layer=vl,
        already_muted_token=pre_mute_token,
        key_mode=key_mode,
        knot_frames=knot_fs,
        max_slip_mm=max_slip_mm,
        contact_specs=session_contact_specs,
    )
    res.pop("_eval_w_by_time", None)
    # Preserve editable live session helpers unless verification fully succeeded (SOLVED).
    did_cleanup = bool(cleanup and res.get("verdict") == "SOLVED")
    if did_cleanup:
        _cleanup_session_objects(scene, session_base, vl)
    res["cleaned_up"] = did_cleanup
    res["pivot_count"] = len(meta.get("pivot_keys", ()))
    return res
