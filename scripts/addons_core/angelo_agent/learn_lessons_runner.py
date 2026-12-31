# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender runtime for Angelo's Offline Interactive Guided Lessons.

Provides the "Watch, or take over at any moment" interactive tutorial mode across
macOS, Windows, and Linux with zero LLM/network dependency:
* Spawns session-scoped procedural starter scenes into ``Angelo_Lesson`` (preserving prior
  artist work and restoring original ``scene.camera`` on exit).
* Runs real native studio operators across all 6 lessons (Stylized Hair, Hair Salon,
  Flex Folds with real 2-bone sleeve rig, Level Blockout, Weighted Cine Camera, Winter Snow).
* Captures reversible per-step checkpoints (created UIDs, panel strands/vertices, modifiers,
  custom properties, pose bones, scene properties) so ``< Back`` restores exact prior state.
* Auto-opens and expands the spotlighted studio card section on step entry and transitions
  cleanly to ``TAKEOVER`` on first viewport or studio-card interaction.
* Registers all built-in lessons cleanly into ``learn_ui.add_rows(...)``.
"""

import json
import math
import time
from types import SimpleNamespace
import uuid

import bmesh
import bpy
from bpy.app.handlers import persistent
from mathutils import Vector

from . import (
    director_layout,
    edit_tool_hold,
    input_policy,
    learn_lessons_spec as lspec,
    learn_viewport_guide as vg,
)
from .ui_text import iface_, n_, rpt_

LESSON_COLLECTION = "Angelo_Lesson"
LESSON_OBJ_TAG = "angelo_lesson_object"
LESSON_SESSION_PROP = "angelo_lesson_session_id"
_SESSION = lspec.LessonSession()
_RUNTIME = {
    "session_id": "",
    "created_uids": {},       # step_index (-1 for starter) -> list[int]
    "checkpoints": {},        # step_index -> dict(objects=..., scene_props=...)
    "prev_camera_uid": None,
}
_MODAL_ACTIVE = {"running": False, "token": None, "window_uid": 0, "area_uid": 0, "region_uid": 0}
_TAKEOVER_KEYS = frozenset({"G", "R", "S", "E", "F", "D", "A", "T", "K", "B", "TAB"})
_TRACKED_SCENE_PROPS = ("angelo_snow_env_v1", "angelo_snow_tracks_stamped", "angelo_ld_last_traversal", "angelo_ld_metrics_v1")


def session():
    """Return the active ``LessonSession`` singleton."""
    return _SESSION


def status_snapshot():
    """Return the current interactive lesson status dict (safe headlessly)."""
    return _SESSION.snapshot()


def _lesson_collection(scene):
    col = bpy.data.collections.get(LESSON_COLLECTION)
    if col is None:
        col = bpy.data.collections.new(LESSON_COLLECTION)
        scene.collection.children.link(col)
    elif col.name not in scene.collection.children:
        scene.collection.children.link(col)
    return col


def _find_obj_by_uid(uid):
    if not uid:
        return None
    target = int(uid)
    for obj in bpy.data.objects:
        if int(obj.session_uid) == target:
            return obj
    return None


def _session_obj(name):
    """Find an object owned by the current lesson session first, else fallback to scene object by name."""
    sid = _RUNTIME["session_id"]
    if sid:
        for obj in bpy.data.objects:
            if obj.get(LESSON_SESSION_PROP) == sid and (obj.name == name or obj.name.startswith(f"{name}.")):
                return obj
    return bpy.data.objects.get(name)


def _tag_lesson_obj(obj, step_index=-1):
    sid = _RUNTIME["session_id"]
    obj[LESSON_OBJ_TAG] = True
    obj[LESSON_SESSION_PROP] = sid
    obj["angelo_lesson_step"] = int(step_index)
    uid = int(obj.session_uid)
    bucket = _RUNTIME["created_uids"].setdefault(int(step_index), [])
    if uid not in bucket:
        bucket.append(uid)
    return obj


def _detach_kept_work():
    """Promote current session's objects to permanent user work so future lessons never delete them."""
    sid = _RUNTIME["session_id"]
    if not sid:
        return
    for obj in bpy.data.objects:
        if obj.get(LESSON_SESSION_PROP) == sid:
            if LESSON_OBJ_TAG in obj:
                del obj[LESSON_OBJ_TAG]
            if LESSON_SESSION_PROP in obj:
                del obj[LESSON_SESSION_PROP]
            if "angelo_lesson_step" in obj:
                del obj["angelo_lesson_step"]


def _remove_object_safe(obj):
    if obj is None:
        return
    data = getattr(obj, "data", None)
    obj_type = getattr(obj, "type", "")
    if obj.name in bpy.data.objects:
        bpy.data.objects.remove(obj, do_unlink=True)
    if data is not None and getattr(data, "users", 1) == 0:
        if obj_type == "MESH" and data.name in bpy.data.meshes:
            bpy.data.meshes.remove(data)
        elif obj_type == "CURVE" and data.name in bpy.data.curves:
            bpy.data.curves.remove(data)
        elif obj_type == "ARMATURE" and data.name in bpy.data.armatures:
            bpy.data.armatures.remove(data)
        elif obj_type == "CAMERA" and data.name in bpy.data.cameras:
            bpy.data.cameras.remove(data)


def _snapshot_custom_props(id_block):
    out = {}
    if id_block is None:
        return out
    for k in list(id_block.keys()):
        if k == "_RNA_UI":
            continue
        val = id_block.get(k)
        if isinstance(val, (str, int, float, bool)):
            out[k] = val
    return out


def _restore_custom_props(id_block, saved):
    if id_block is None:
        return
    for k in list(id_block.keys()):
        if k == "_RNA_UI":
            continue
        if k not in saved:
            try:
                del id_block[k]
            except Exception:  # noqa: BLE001
                pass
    for k, v in saved.items():
        try:
            id_block[k] = v
        except Exception:  # noqa: BLE001
            pass


def _capture_checkpoint(context, step_index):
    """Capture reversible per-step state for all current session objects & tracked scene props."""
    scene = getattr(context, "scene", None)
    sid = _RUNTIME["session_id"]
    obj_snaps = {}
    if scene is not None and sid:
        for obj in scene.objects:
            if obj.get(LESSON_SESSION_PROP) != sid:
                continue
            uid = int(obj.session_uid)
            snap = {
                "props": _snapshot_custom_props(obj),
                "data_props": _snapshot_custom_props(getattr(obj, "data", None)),
                "modifiers": [m.name for m in getattr(obj, "modifiers", ())],
                "location": tuple(obj.location),
                "rotation_euler": tuple(obj.rotation_euler),
                "parent_uid": int(obj.parent.session_uid) if obj.parent is not None else 0,
                "verts": None,
                "pose_bones": None,
            }
            if obj.type == "MESH" and obj.data is not None and len(obj.data.vertices) <= 4096:
                snap["verts"] = [tuple(v.co) for v in obj.data.vertices]
            if obj.type == "ARMATURE" and getattr(obj, "pose", None) is not None:
                snap["pose_bones"] = {
                    pb.name: (pb.rotation_mode, tuple(pb.rotation_quaternion), tuple(pb.rotation_euler))
                    for pb in obj.pose.bones
                }
            obj_snaps[uid] = snap
    scene_props = {}
    if scene is not None:
        for k in _TRACKED_SCENE_PROPS:
            if k in scene:
                scene_props[k] = scene[k]
    cp = {"objects": obj_snaps, "scene_props": scene_props}
    _RUNTIME["checkpoints"][int(step_index)] = cp
    _SESSION.checkpoints[int(step_index)] = {"object_count": len(obj_snaps)}


def _rollback_to_checkpoint(context, step_index):
    """Restore session state back to ``step_index``, removing objects created in steps >= ``step_index``."""
    target = int(step_index)
    # 1. Remove objects created by steps >= target (strictly by session_uid!)
    for idx in sorted([k for k in _RUNTIME["created_uids"] if k >= target], reverse=True):
        uids = _RUNTIME["created_uids"].pop(idx, ())
        for uid in reversed(uids):
            obj = _find_obj_by_uid(uid)
            if obj is not None and obj.get(LESSON_SESSION_PROP) == _RUNTIME["session_id"]:
                _remove_object_safe(obj)

    # 2. Restore captured checkpoint snapshot for target step (or nearest earlier checkpoint)
    cp = _RUNTIME["checkpoints"].get(target)
    if cp is not None:
        for uid, snap in (cp.get("objects") or {}).items():
            obj = _find_obj_by_uid(uid)
            if obj is None:
                continue
            _restore_custom_props(obj, snap["props"])
            if getattr(obj, "data", None) is not None:
                _restore_custom_props(obj.data, snap["data_props"])
            keep_mods = set(snap["modifiers"])
            for mod in list(getattr(obj, "modifiers", ())):
                if mod.name not in keep_mods:
                    try:
                        obj.modifiers.remove(mod)
                    except Exception:  # noqa: BLE001
                        pass
            if snap["verts"] is not None and obj.type == "MESH" and obj.data is not None and len(obj.data.vertices) == len(snap["verts"]):
                for v, co in zip(obj.data.vertices, snap["verts"]):
                    v.co = co
                obj.data.update()
            if snap["pose_bones"] is not None and obj.type == "ARMATURE" and getattr(obj, "pose", None) is not None:
                for bname, (rmode, q, e) in snap["pose_bones"].items():
                    pb = obj.pose.bones.get(bname)
                    if pb is not None:
                        pb.rotation_mode = rmode
                        pb.rotation_quaternion = q
                        pb.rotation_euler = e
            p_uid = snap["parent_uid"]
            obj.parent = _find_obj_by_uid(p_uid) if p_uid else None
            obj.location = snap["location"]
            obj.rotation_euler = snap["rotation_euler"]
        scene = getattr(context, "scene", None)
        if scene is not None:
            saved_sp = cp.get("scene_props") or {}
            for k in _TRACKED_SCENE_PROPS:
                if k in saved_sp:
                    scene[k] = saved_sp[k]
                elif k in scene:
                    try:
                        del scene[k]
                    except Exception:  # noqa: BLE001
                        pass
    for idx in [k for k in list(_RUNTIME["checkpoints"]) if k > target]:
        _RUNTIME["checkpoints"].pop(idx, None)
        _SESSION.checkpoints.pop(idx, None)


def _restore_prev_camera(scene):
    prev_uid = _RUNTIME.get("prev_camera_uid")
    _RUNTIME["prev_camera_uid"] = None
    if scene is None:
        return
    if prev_uid is not None:
        cam = _find_obj_by_uid(prev_uid)
        if cam is not None and cam.type == "CAMERA" and cam.name in scene.objects:
            scene.camera = cam
            return
    if scene.camera is not None and scene.camera.get(LESSON_SESSION_PROP) == _RUNTIME["session_id"]:
        scene.camera = None


def _clear_session_objects(context=None):
    """Remove ONLY objects created by the current lesson session (never earlier artist-kept work)."""
    sid = _RUNTIME["session_id"]
    scene = getattr(context, "scene", None) if context is not None else getattr(bpy.context, "scene", None)
    _restore_prev_camera(scene)
    if sid:
        for obj in list(bpy.data.objects):
            if obj.get(LESSON_SESSION_PROP) == sid:
                _remove_object_safe(obj)
    _RUNTIME["created_uids"].clear()
    _RUNTIME["checkpoints"].clear()
    if scene is not None:
        for k in _TRACKED_SCENE_PROPS:
            if k in scene:
                try:
                    del scene[k]
                except Exception:  # noqa: BLE001
                    pass
    col = bpy.data.collections.get(LESSON_COLLECTION)
    if col is not None and len(col.objects) == 0 and len(col.children) == 0:
        try:
            bpy.data.collections.remove(col)
        except Exception:  # noqa: BLE001
            pass


def _make_stylized_head_mesh(name="Angelo_LessonHead"):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    try:
        bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=16, radius=0.105)
        for v in bm.verts:
            x, y, z = v.co.x, v.co.y, v.co.z
            if z < 0.0:
                chin = max(0.35, 1.0 + z * 3.8)
                x *= chin
                y *= (0.85 + 0.15 * chin)
            v.co = Vector((x * 0.94, y * 1.04, z * 1.14 + 1.54))
        bm.normal_update()
        bm.to_mesh(mesh)
    finally:
        bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj["angelo_char_landmarks"] = json.dumps({
        "head_center": [0.0, 0.0, 1.54],
        "head_radii": [0.098, 0.109, 0.120],
        "head_height": 0.24,
        "eye_l": [-0.032, -0.095, 1.53],
    })
    return obj


def _make_rigged_sleeve(context, col):
    """Build a real 2-bone rigged sleeve (UpperArm -> LowerArm) so real Flex Folds bends visibly."""
    mesh = bpy.data.meshes.new("Angelo_LessonSleeve")
    bm = bmesh.new()
    try:
        bmesh.ops.create_cone(
            bm, cap_ends=False, cap_tris=False, segments=20,
            radius1=0.065, radius2=0.052, depth=0.56,
        )
        bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=8, use_grid_fill=True)
        for v in bm.verts:
            v.co.z += 1.0
        bm.normal_update()
        bm.to_mesh(mesh)
    finally:
        bm.free()
    sleeve = bpy.data.objects.new("Angelo_LessonSleeve", mesh)
    col.objects.link(sleeve)
    _tag_lesson_obj(sleeve, -1)

    arm_data = bpy.data.armatures.new("Angelo_LessonArmature")
    arm = bpy.data.objects.new("Angelo_LessonArmature", arm_data)
    col.objects.link(arm)
    _tag_lesson_obj(arm, -1)

    # Populate real connected UpperArm -> LowerArm EditBones safely
    prev_active = context.view_layer.objects.active
    prev_mode = getattr(context, "mode", "OBJECT")
    try:
        context.view_layer.objects.active = arm
        for o in context.view_layer.objects:
            o.select_set(o == arm)
        bpy.ops.object.mode_set(mode="EDIT")
        up = arm_data.edit_bones.new("UpperArm")
        up.head = Vector((0.0, 0.0, 0.72))
        up.tail = Vector((0.0, 0.0, 1.00))
        lo = arm_data.edit_bones.new("LowerArm")
        lo.head = Vector((0.0, 0.0, 1.00))
        lo.tail = Vector((0.0, 0.0, 1.28))
        lo.parent = up
        lo.use_connect = True
    finally:
        if getattr(arm, "mode", "OBJECT") != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        if prev_active is not None and prev_active.name in context.view_layer.objects:
            context.view_layer.objects.active = prev_active
        if prev_mode == "OBJECT" and getattr(context, "mode", "OBJECT") != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")

    vg_up = sleeve.vertex_groups.new(name="UpperArm")
    vg_lo = sleeve.vertex_groups.new(name="LowerArm")
    for v in mesh.vertices:
        # Smooth bend transition centered at elbow Z=1.0
        t = max(0.0, min(1.0, (v.co.z - 0.88) / 0.24))
        w_lo = t * t * (3.0 - 2.0 * t)
        vg_up.add([v.index], 1.0 - w_lo, "REPLACE")
        vg_lo.add([v.index], w_lo, "REPLACE")
    mod = sleeve.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    return sleeve


def _spawn_starter_scene(context, starter_kind):
    scene = context.scene
    col = _lesson_collection(scene)
    if starter_kind == "STYLIZED_HEAD":
        head = _make_stylized_head_mesh("Angelo_LessonHead")
        col.objects.link(head)
        _tag_lesson_obj(head, -1)
        for o in context.view_layer.objects:
            o.select_set(o == head)
        context.view_layer.objects.active = head
        return head
    if starter_kind == "RIGGED_SLEEVE":
        sleeve = _make_rigged_sleeve(context, col)
        for o in context.view_layer.objects:
            o.select_set(o == sleeve)
        context.view_layer.objects.active = sleeve
        return sleeve
    if starter_kind == "BLOCKOUT_ARENA":
        mesh = bpy.data.meshes.new("Angelo_LessonFloor")
        bm = bmesh.new()
        try:
            bmesh.ops.create_cube(bm, size=1.0)
            for v in bm.verts:
                v.co = Vector((v.co.x * 12.0, v.co.y * 12.0, v.co.z * 0.25 - 0.125))
            bm.to_mesh(mesh)
        finally:
            bm.free()
        floor = bpy.data.objects.new("Angelo_LessonFloor", mesh)
        col.objects.link(floor)
        _tag_lesson_obj(floor, -1)
        for o in context.view_layer.objects:
            o.select_set(o == floor)
        context.view_layer.objects.active = floor
        return floor
    if starter_kind == "CAMERA_STAGE":
        cdata = bpy.data.cameras.new("Angelo_LessonCamera")
        cam = bpy.data.objects.new("Angelo_LessonCamera", cdata)
        cam.location = (0.0, -4.5, 1.55)
        cam.rotation_euler = (math.radians(88.0), 0.0, 0.0)
        col.objects.link(cam)
        _tag_lesson_obj(cam, -1)
        scene.camera = cam
        for o in context.view_layer.objects:
            o.select_set(o == cam)
        context.view_layer.objects.active = cam
        return cam
    if starter_kind == "SNOW_GROUND":
        mesh = bpy.data.meshes.new("Angelo_LessonGround")
        bm = bmesh.new()
        try:
            bmesh.ops.create_grid(bm, x_segments=24, y_segments=24, size=4.0)
            bm.to_mesh(mesh)
        finally:
            bm.free()
        grd = bpy.data.objects.new("Angelo_LessonGround", mesh)
        col.objects.link(grd)
        _tag_lesson_obj(grd, -1)
        for o in context.view_layer.objects:
            o.select_set(o == grd)
        context.view_layer.objects.active = grd
        return grd
    return None


def collect_scene_facts(scene):
    """Gather lightweight read-only facts from ``scene`` for distinct per-step verification."""
    if scene is None:
        return {
            "objects": [],
            "scene_props": set(),
            "panel_strand_counts": {},
            "snow_tracks_stamped": False,
            "snow_airborne_enabled": False,
        }
    objs = []
    strand_counts = {}
    for obj in scene.objects:
        props = set(obj.keys())
        prop_values = {k: str(obj.get(k)) for k in props if isinstance(obj.get(k), str)}
        mods = [m.name for m in getattr(obj, "modifiers", ())]
        data = getattr(obj, "data", None)
        data_props = set(data.keys()) if (data is not None and hasattr(data, "keys")) else set()
        mesh_attrs = set()
        if obj.type == "MESH" and data is not None:
            for attr_name in ("color_attributes", "attributes"):
                coll = getattr(data, attr_name, None)
                if coll is not None:
                    mesh_attrs.update(a.name for a in coll)
        objs.append({
            "name": obj.name,
            "props": props,
            "prop_values": prop_values,
            "modifiers": mods,
            "data_props": data_props,
            "mesh_attrs": mesh_attrs,
        })
        raw_strands = obj.get("angelo_hair_panel_strands")
        if isinstance(raw_strands, str) and raw_strands:
            try:
                parsed = json.loads(raw_strands)
                strand_counts[obj.name] = len(parsed.get("strands") or ())
            except (ValueError, TypeError):
                pass

    scene_props = set(scene.keys())
    snow_stamped = bool(scene.get("angelo_snow_tracks_stamped", False))
    snow_airborne = False
    raw_snow = scene.get("angelo_snow_env_v1")
    if isinstance(raw_snow, str) and raw_snow:
        try:
            sdata = json.loads(raw_snow)
            layers = sdata.get("layers") or {}
            snow_airborne = bool(layers.get("snowfall")) and bool(layers.get("spindrift"))
            if not snow_stamped:
                img_name = sdata.get("track_image")
                img = bpy.data.images.get(img_name) if img_name else None
                if img is not None and len(img.pixels) >= 4:
                    # Check red channel (depressed track depth) sample quickly
                    pix = img.pixels
                    step = max(4, (len(pix) // 256) * 4)
                    snow_stamped = any(abs(pix[i]) > 1e-4 or abs(pix[i + 1]) > 1e-4 for i in range(0, len(pix), step))
        except (ValueError, TypeError):
            pass

    return {
        "objects": objs,
        "scene_props": scene_props,
        "panel_strand_counts": strand_counts,
        "snow_tracks_stamped": snow_stamped,
        "snow_airborne_enabled": snow_airborne,
    }


def _resolve_step_shortcut(step):
    op_id = str(step.get("shortcut_operator") or "").strip()
    fallback = str(step.get("shortcut_fallback") or "").strip()
    if not op_id:
        return fallback
    try:
        from . import learn_resolver
        lookup = learn_resolver.Lookup()
        keys = lookup.keys(op_id, {}, "VIEW_3D", "OBJECT")
        if keys:
            return keys[0]
    except Exception:  # noqa: BLE001
        pass
    return fallback


def _localize_overlay(ov):
    """Translate ``n_()`` badge labels inside a frozen step's ``guide_overlay`` dict."""
    if not ov:
        return {}
    out = dict(ov)
    for key in ("curves", "arrows", "rings", "boxes", "spheres", "points"):
        items = ov.get(key)
        if items:
            out[key] = [
                ({**it, "label": iface_(it["label"])} if isinstance(it, dict) and it.get("label") else it)
                for it in items
            ]
    return out


def _reveal_step_card(context, lesson, step):
    """Open the step's owning studio card (GUI) and expand the section containing ``highlight_control``."""
    ctrl_spec = str(step.get("highlight_control") or "").strip()
    if not ctrl_spec:
        return
    parsed = lspec.parse_control_spotlight(ctrl_spec)
    if parsed is None:
        return
    try:
        from . import card_host
        card = card_host.active_card()
        if (card is None or card.kind != parsed["card_kind"]) and not bpy.app.background:
            op_id = str((lesson or {}).get("card_operator") or "")
            if op_id.startswith("angelo."):
                op_fn = getattr(bpy.ops.angelo, op_id.split(".", 1)[1], None)
                if op_fn is not None:
                    op_fn("EXEC_DEFAULT")
            card = card_host.active_card()
        if card is not None and card.kind == parsed["card_kind"] and hasattr(card, "reveal_control"):
            card.reveal_control(parsed["action"], parsed["value"])
            card_host.refresh(card.kind)
    except Exception:  # noqa: BLE001
        pass


def _sync_overlay(context, *, reveal_card=False):
    """Push current ``LessonSession`` step state into ``learn_viewport_guide``."""
    if not _SESSION.active:
        vg.clear()
        return
    snap = _SESSION.snapshot()
    lesson = _SESSION.current_lesson()
    step = _SESSION.current_step()
    if step is None:
        vg.clear()
        return
    if reveal_card:
        _reveal_step_card(context, lesson, step)
    ov = _localize_overlay(step.get("guide_overlay") or {})
    shortcut = _resolve_step_shortcut(step)
    hint_txt = iface_(snap["hint"]) if snap["hint"] else ""
    lesson_bar = {
        "lesson_title": iface_(snap["lesson_title"]) if snap["lesson_title"] else "",
        "step_title": iface_(snap["step_title"]) if snap["step_title"] else "",
        "body": iface_(snap["body"]) if snap["body"] else "",
        "hint": hint_txt,
        "shortcut": shortcut,
        "watch_prompt": iface_(snap["watch_prompt"]) if snap["watch_prompt"] else "",
        "state": snap["state"],
        "step_number": snap["step_number"],
        "step_count": snap["step_count"],
        "can_prev": snap["can_prev"],
        "can_next": snap["can_next"],
        "demo_progress": snap["demo_progress"],
        "verify_detail": snap["verify_detail"],
        "completed_steps": sorted(_SESSION.completed_steps),
    }
    scene_uid = getattr(getattr(context, "scene", None), "session_uid", 0)
    vg.show(
        title=lesson_bar["step_title"],
        hint=hint_txt,
        step_label=f"{snap['step_number']} / {snap['step_count']}",
        steps=[iface_(t) for t in snap["step_titles"]],
        current_step=max(1, snap["step_number"]),
        shortcut=shortcut,
        curves=ov.get("curves", ()),
        ribbons=ov.get("ribbons", ()),
        arrows=ov.get("arrows", ()),
        rings=ov.get("rings", ()),
        boxes=ov.get("boxes", ()),
        spheres=ov.get("spheres", ()),
        points=ov.get("points", ()),
        highlight_object=snap["highlight_object"],
        highlight_control=snap["highlight_control"],
        spotlight_hint=iface_(snap["spotlight_hint"]) if snap["spotlight_hint"] else "",
        demo_progress=snap["demo_progress"],
        lesson_bar=lesson_bar,
        color=ov.get("color", "TEAL"),
        scene_uid=scene_uid,
    )


def _execute_demo_action(context, step, step_index):
    """Execute the real native studio ``Show Me`` action for ``step`` inside ``Angelo_Lesson``."""
    scene = context.scene
    col = _lesson_collection(scene)
    action = step.get("demo_action") or {}
    kind = str(action.get("kind") or "noop")
    before_uids = {int(o.session_uid) for o in scene.objects}

    live_ctx = SimpleNamespace(
        scene=scene,
        view_layer=context.view_layer,
        active_object=getattr(context.view_layer.objects, "active", None) if context.view_layer else None,
        selected_objects=list(context.view_layer.objects.selected) if context.view_layer else [],
        is_live_card=True,
        objects={},
        aliases={},
    )

    if kind == "frame_head":
        head = _session_obj(action.get("target", "Angelo_LessonHead"))
        if head is not None:
            for o in context.view_layer.objects:
                o.select_set(o == head)
            context.view_layer.objects.active = head
            if not bpy.app.background:
                try:
                    bpy.ops.view3d.view_selected()
                except RuntimeError:
                    pass
    elif kind == "hair_sketch_plan":
        from . import hair_panel_workflow_ops as hpops
        head = _session_obj("Angelo_LessonHead") or context.active_object
        hpops.run_sketch_plan(context, head, preset=action.get("preset", "ANIME_BOB"), collection=col)
    elif kind == "hair_panel_create_and_shape":
        from . import hair_panel_workflow_ops as hpops
        head = _session_obj("Angelo_LessonHead") or context.active_object
        panel = hpops.create_panel_for_head(context, head, preset=action.get("preset", "FRONT_BANGS"), collection=col)
        delta = tuple(float(v) for v in action.get("pull_delta", (0.0, -0.012, -0.006)))
        hpops.shape_panel_soft(panel, head, vertex_index=None, delta_xyz=delta, soft_radius_m=0.055, mirror_x=True)
        if action.get("also_back"):
            hpops.create_panel_for_head(context, head, preset="BACK_SHELL", collection=col)
        context.view_layer.objects.active = panel
    elif kind == "hair_panel_paint_demo":
        from . import hair_panel_workflow_ops as hpops
        panels = [
            o for o in scene.objects
            if o.type == "MESH" and o.get("angelo_hair_panel") and o.get(LESSON_SESSION_PROP) == _RUNTIME["session_id"]
        ]
        if not panels:
            head = _session_obj("Angelo_LessonHead") or context.active_object
            panels = [hpops.create_panel_for_head(context, head, preset="FRONT_BANGS", collection=col)]
        # Paint onto the front bangs panel (first created panel)
        panel = panels[0]
        hpops.paint_strand_on_panel(
            panel, [(0.50, 0.06), (0.50, 0.52), (0.52, 0.94)],
            width_u=0.14, mirror_x=False, tier="TRUNK",
        )
        hpops.paint_strand_on_panel(
            panel, [(0.26, 0.08), (0.22, 0.50), (0.26, 0.90)],
            width_u=0.12, mirror_x=bool(action.get("mirror_x", True)), tier="BRANCH",
        )
    elif kind == "hair_panel_compile_demo":
        from . import hair_panel_workflow_ops as hpops
        head = _session_obj("Angelo_LessonHead")
        panels = [
            o for o in scene.objects
            if o.type == "MESH" and o.get("angelo_hair_panel") and o.get(LESSON_SESSION_PROP) == _RUNTIME["session_id"]
        ]
        if panels:
            hpops.compile_panel_strands(context, panels, head_obj=head, collection=col)
    elif kind == "hair_migrate_demo":
        from . import hair_panel_workflow_ops as hpops
        head = _session_obj("Angelo_LessonHead")
        _root, migrated, _r = hpops.migrate_subassembly(
            context, head_obj=head, preset=action.get("preset", "FLUFFY_TAIL"), collection=col,
        )
        if action.get("apply_highlight"):
            hair_walls = [
                o for o in scene.objects
                if o.type == "MESH" and o.get("angelo_hair_wall") and o.get(LESSON_SESSION_PROP) == _RUNTIME["session_id"]
            ] or list(migrated)
            if hair_walls:
                from . import hair_sculpt_ops as hops
                from .hair_sculpt_spec import HAIR_COLOR_PALETTE
                try:
                    for o in context.view_layer.objects:
                        o.select_set(o in hair_walls)
                    context.view_layer.objects.active = hair_walls[0]
                    bpy.ops.angelo.stylized_hair_highlight(
                        "EXEC_DEFAULT", preset="CRISP_COMB", hair_color=HAIR_COLOR_PALETTE["MIDNIGHT"],
                    )
                except (AttributeError, RuntimeError):
                    pass
    elif kind == "hair_salon_demo":
        from .studios.hair_salon import ops as salon_ops
        head = _session_obj("Angelo_LessonHead")
        res = salon_ops.apply_hair_salon_ops(live_ctx, {"parameters": {
            "operation": "COMPILE",
            "preset": action.get("preset", "HALF_UP_BUN"),
            "emit_target": "STYLIZED_HAIR",
            "head_object": head.name if head is not None else "",
            "root_name": "Angelo_HairSalon",
        }})
        if not res.get("ok"):
            raise RuntimeError(str(res.get("error") or "Hair Salon compile failed"))
    elif kind == "hair_salon_patch_demo":
        from .studios.hair_salon import ops as salon_ops, spec as salon_spec
        head = _session_obj("Angelo_LessonHead")
        salon_root = next((o for o in scene.objects if salon_spec.HAIR_SALON_PROP in o), None)
        if salon_root is None:
            raise RuntimeError("Compile a Hair Salon recipe first")
        res = salon_ops.apply_hair_salon_ops(live_ctx, {"parameters": {
            "operation": "PATCH_STEP",
            "target": salon_root.name,
            "head_object": head.name if head is not None else "",
            "patch_action": "ADD",
            "step": {
                "step_id": "lesson_braid", "kind": "braid", "zone": "back", "anchor": "half_up",
                "style": "HANGING", "weave": "OVERHAND", "looseness": 0.35, "fineness": 0.55, "braid_length": 0.72,
            },
        }})
        if not res.get("ok"):
            raise RuntimeError(str(res.get("error") or "Hair Salon patch failed"))
    elif kind == "hair_salon_dye_demo":
        from .studios.hair_salon import ops as salon_ops, spec as salon_spec
        salon_root = next((o for o in scene.objects if salon_spec.HAIR_SALON_PROP in o), None)
        if salon_root is None:
            raise RuntimeError("Compile a Hair Salon recipe first")
        res = salon_ops.apply_hair_salon_ops(live_ctx, {"parameters": {
            "operation": "ZONE_DYE",
            "target": salon_root.name,
            "dye_zone": "INNER",
            "dye_rgb": [0.92, 0.34, 0.58],
            "bleach_stage": 2,
        }})
        if not res.get("ok"):
            raise RuntimeError(str(res.get("error") or "Hair Salon zone dye failed"))
    elif kind == "flex_folds_setup_demo":
        from .studios.flex_folds import ops as ff_ops
        sleeve = _session_obj("Angelo_LessonSleeve")
        if sleeve is None:
            raise RuntimeError("Starter rigged sleeve missing")
        ff_ops.apply_flex_folds_ops(live_ctx, {
            "kind": "flex_folds_ops", "target": sleeve.name,
            "parameters": {
                "operation": "QUICK_SETUP",
                "target_object": sleeve.name,
                "fabric_preset": "STOCKINGS",
                "include_sheer_stretch": True,
                "spawn_gizmos": False,
            },
        })
    elif kind == "flex_folds_zone_demo":
        from .studios.flex_folds import ops as ff_ops
        sleeve = _session_obj("Angelo_LessonSleeve")
        if sleeve is None:
            raise RuntimeError("Starter rigged sleeve missing")
        ff_ops.apply_flex_folds_ops(live_ctx, {
            "kind": "flex_folds_ops", "target": sleeve.name,
            "parameters": {
                "operation": "ADD_ZONE",
                "target_object": sleeve.name,
                "zone": {
                    "zone_id": "lesson_elbow",
                    "joint": "OWN_BONES",
                    "moving_bone": "LowerArm",
                    "parent_bone": "UpperArm",
                    "center": [0.0, 0.0, 1.0],
                    "radius_m": 0.16,
                    "wrap": True,
                },
            },
        })
    elif kind == "flex_folds_bend_demo":
        from .studios.flex_folds import ops as ff_ops
        sleeve = _session_obj("Angelo_LessonSleeve")
        if sleeve is None:
            raise RuntimeError("Starter rigged sleeve missing")
        ff_ops.apply_flex_folds_ops(live_ctx, {
            "kind": "flex_folds_ops", "target": sleeve.name,
            "parameters": {
                "operation": "PREVIEW_BEND",
                "target_object": sleeve.name,
                "preview_mode": "SET",
                "preview_joint": "ELBOWS",
                "bend_deg": 70.0,
            },
        })
    elif kind == "level_blockout_dummy_demo":
        from .studios.level_blockout import ops as ld_ops
        ld_ops.apply_level_blockout_ops(live_ctx, {
            "kind": "level_blockout_ops",
            "parameters": {"action": "SET_PLAYER_METRICS", "player_profile": "FPS_STANDARD"},
        })
        ld_ops.apply_level_blockout_ops(live_ctx, {
            "kind": "level_blockout_ops",
            "parameters": {
                "action": "SPAWN_SCALE_DUMMY",
                "name": "Angelo_LD_ScaleDummy",
                "location": [0.0, 0.0, 0.0],
                "player_profile": "FPS_STANDARD",
            },
        })
    elif kind == "level_blockout_stairs_demo":
        from .studios.level_blockout import ops as ld_ops
        ld_ops.apply_level_blockout_ops(live_ctx, {
            "kind": "level_blockout_ops",
            "parameters": {
                "action": "CREATE_SHAPE",
                "shape": "STAIRS_STRAIGHT",
                "name": "Angelo_LD_Stairs",
                "location": [1.5, 0.0, 0.0],
                "player_profile": "FPS_STANDARD",
            },
        })
    elif kind == "level_blockout_audit_demo":
        from .studios.level_blockout import ops as ld_ops
        res = ld_ops.apply_level_blockout_ops(live_ctx, {
            "kind": "level_blockout_ops",
            "parameters": {
                "action": "CHECK_TRAVERSAL",
                "point_a": [1.5, 0.0, 0.0],
                "point_b": [1.5, 1.8, 1.08],
                "continuous_surface": True,
                "player_profile": "FPS_STANDARD",
            },
        })
        scene["angelo_ld_last_traversal"] = json.dumps({"verdict": res.get("verdict", "WALKABLE")})
    elif kind == "cine_camera_compile_demo":
        from .studios.cine_camera import ops as cine_ops
        cam = _session_obj("Angelo_LessonCamera")
        if cam is None:
            raise RuntimeError("Starter lesson camera missing")
        res = cine_ops.apply_cine_camera_ops(live_ctx, {
            "kind": "cine_camera_ops",
            "parameters": {
                "operation": "COMPILE_SHOT",
                "camera_object": cam.name,
                "preset": "SHOULDER_FOLLOW",
                "support": "SHOULDER",
                "frame_start": 1,
                "frame_end": 32,
            },
        })
        if not res.get("ok"):
            raise RuntimeError(str(res.get("message") or res.get("error") or "Cine camera compile failed"))
    elif kind == "cine_camera_lens_demo":
        from .studios.cine_camera import ops as cine_ops
        cam = _session_obj("Angelo_LessonCamera")
        if cam is None:
            raise RuntimeError("Starter lesson camera missing")
        res = cine_ops.apply_cine_camera_ops(live_ctx, {
            "kind": "cine_camera_ops",
            "parameters": {
                "operation": "APPLY_LENS_KIT",
                "camera_object": cam.name,
                "lens_kit": "CLASSIC_S35",
                "focal_mm": 35.0,
            },
        })
        if not res.get("ok"):
            raise RuntimeError(str(res.get("message") or res.get("error") or "Cinema lens kit failed"))
    elif kind == "cine_camera_audit_demo":
        from .studios.cine_camera import ops as cine_ops
        cam = _session_obj("Angelo_LessonCamera")
        if cam is None:
            raise RuntimeError("Starter lesson camera missing")
        res = cine_ops.apply_cine_camera_ops(live_ctx, {
            "kind": "cine_camera_ops",
            "parameters": {
                "operation": "AUDIT_CAMERA",
                "camera_object": cam.name,
                "support": "SHOULDER",
            },
        })
        if not res.get("ok"):
            raise RuntimeError(str(res.get("message") or res.get("error") or "Camera 96 Hz audit failed"))
    elif kind == "snow_env_setup_demo":
        from .studios.snow_env import ops as snow_ops
        grd = _session_obj("Angelo_LessonGround")
        snow_ops.apply_snow_env_ops(live_ctx, {
            "kind": "snow_env_ops",
            "parameters": {
                "operation": "SETUP",
                "preset": "ARCTIC_ICE_HALO",
                "terrain_object": grd.name if grd is not None else None,
                "track_resolution": 64,
                "layers": {"snowfall": False, "spindrift": False},
            },
        })
    elif kind == "snow_env_tracks_demo":
        from .studios.snow_env import ops as snow_ops
        grd = _session_obj("Angelo_LessonGround")
        snow_ops.apply_snow_env_ops(live_ctx, {
            "kind": "snow_env_ops",
            "parameters": {
                "operation": "STAMP_TRACKS",
                "terrain_object": grd.name if grd is not None else None,
                "stamps": [
                    {"kind": "BOOT_RIGHT", "start": [0.0, 0.0, -0.06], "yaw_deg": 12.0},
                    {"kind": "BOOT_LEFT", "start": [-0.22, 0.42, -0.06], "yaw_deg": 10.0},
                ],
                "slump_steps": 2,
            },
        })
        scene["angelo_snow_tracks_stamped"] = True
    elif kind == "snow_env_air_demo":
        from .studios.snow_env import ops as snow_ops
        snow_ops.apply_snow_env_ops(live_ctx, {
            "kind": "snow_env_ops",
            "parameters": {
                "operation": "TOGGLE_LAYERS",
                "layers": {"snowfall": True, "spindrift": True, "ice_halo": True},
            },
        })

    # Tag every newly created object to THIS session & step so < Back rolls them back by session_uid
    for obj in scene.objects:
        if int(obj.session_uid) not in before_uids and obj.get(LESSON_SESSION_PROP) != _RUNTIME["session_id"]:
            _tag_lesson_obj(obj, step_index)


def _run_step_demo_checked(context, step, step_index, *, complete_watch=False):
    """Run a step's demo transactionally; only award completion if execution AND verification succeed."""
    if step_index not in _RUNTIME["checkpoints"]:
        _capture_checkpoint(context, step_index)
    try:
        _execute_demo_action(context, step, step_index)
    except Exception as err:  # noqa: BLE001
        _SESSION.mark_demo_failed(str(err))
        return False, str(err)
    ok, detail = _SESSION.check_step_complete(collect_scene_facts(context.scene), complete_watch=complete_watch)
    if ok:
        _SESSION.mark_demo_applied(step_index, succeeded=True)
        return True, detail
    _SESSION.mark_demo_failed(detail or iface_("Step verification did not pass"))
    return False, detail


def notify_card_action(card_kind, action, value=None):
    """Called by ``card_host`` when an artist clicks a studio card button during an active lesson."""
    if not _SESSION.active:
        return
    if action in ("collapse", "expand", "choice_open", "choice_close", "move"):
        return
    changed = _SESSION.notify_user_takeover(f"card:{card_kind}:{action}")
    ctx = bpy.context
    if getattr(ctx, "scene", None) is not None:
        ok, _detail = _SESSION.check_step_complete(collect_scene_facts(ctx.scene))
        if changed or ok:
            _sync_overlay(ctx, reveal_card=False)


def start_lesson(context, lesson_id, *, spawn_starter=True, auto_watch=True, open_bar=True):
    """Start an interactive offline lesson (safe both interactively and headlessly)."""
    ls = lspec.get_lesson(lesson_id)
    director_layout.ensure_manual_for_learn()
    # Keep any previous session's retained work untouched; only reset runtime bookkeeping for a fresh session
    if _SESSION.active:
        _detach_kept_work()
    _RUNTIME["session_id"] = uuid.uuid4().hex[:10]
    _RUNTIME["created_uids"].clear()
    _RUNTIME["checkpoints"].clear()
    scene = getattr(context, "scene", None)
    _RUNTIME["prev_camera_uid"] = int(scene.camera.session_uid) if (scene is not None and scene.camera is not None) else None

    if spawn_starter and scene is not None:
        _spawn_starter_scene(context, ls.get("starter_scene", ""))
    _SESSION.start(ls["id"], auto_watch=bool(auto_watch))
    _capture_checkpoint(context, 0)
    _sync_overlay(context, reveal_card=True)
    if open_bar and not bpy.app.background and not _MODAL_ACTIVE["running"]:
        try:
            bpy.ops.angelo.learn_lesson_bar("INVOKE_DEFAULT")
        except RuntimeError:
            pass
    return _SESSION.snapshot()


def step_lesson(context, direction):
    """Control active lesson playback: ``NEXT|PREV|WATCH|PAUSE|APPLY|VERIFY|EXIT``."""
    cmd = str(direction or "").strip().upper()
    if cmd == "EXIT":
        _detach_kept_work()
        _restore_prev_camera(getattr(context, "scene", None))
        _SESSION.exit()
        vg.clear()
        return _SESSION.snapshot()
    if not _SESSION.active:
        return _SESSION.snapshot()
    reveal_card = False
    if cmd == "WATCH":
        _SESSION.toggle_watch()
    elif cmd == "PAUSE":
        _SESSION.notify_user_takeover("paused")
    elif cmd == "APPLY":
        st = _SESSION.current_step()
        if st is not None:
            _run_step_demo_checked(context, st, _SESSION.step_index, complete_watch=True)
    elif cmd == "VERIFY":
        _SESSION.check_step_complete(collect_scene_facts(context.scene))
    elif cmd == "PREV":
        target_rollback = max(0, _SESSION.step_index - 1)
        _rollback_to_checkpoint(context, target_rollback)
        _SESSION.prev_step(auto_watch=False)
        reveal_card = True
    elif cmd == "NEXT":
        st = _SESSION.current_step()
        was_watching = _SESSION.state == "WATCHING"
        # Fast-forward demo ONLY when in WATCHING mode (never overwrite unfinished artist TAKEOVER work!)
        if st is not None and was_watching and _SESSION.step_index not in _SESSION.demo_succeeded_steps:
            ok, _detail = lspec.evaluate_predicate(st.get("verify"), collect_scene_facts(context.scene))
            if not ok:
                ran_ok, _err = _run_step_demo_checked(context, st, _SESSION.step_index, complete_watch=True)
                if not ran_ok:
                    _sync_overlay(context, reveal_card=False)
                    return _SESSION.snapshot()
        _SESSION.next_step(auto_watch=was_watching)
        if _SESSION.state == "COMPLETED":
            _detach_kept_work()
            _restore_prev_camera(getattr(context, "scene", None))
            vg.clear()
            return _SESSION.snapshot()
        _capture_checkpoint(context, _SESSION.step_index)
        reveal_card = True
    _sync_overlay(context, reveal_card=reveal_card)
    return _SESSION.snapshot()


class ANGELO_OT_learn_lesson_start(bpy.types.Operator):
    bl_idname = "angelo.learn_lesson_start"
    bl_label = "Start Interactive Lesson"
    bl_description = "Launch a built-in offline interactive tutorial with live Watch-or-Take-Over playback"
    bl_options = {"REGISTER", "UNDO"}

    lesson_id: bpy.props.StringProperty(name="Lesson ID", default="stylized_hair_panels")
    spawn_starter: bpy.props.BoolProperty(name="Spawn Starter Scene", default=True)
    auto_watch: bpy.props.BoolProperty(name="Auto-Watch", default=True)

    def execute(self, context):
        try:
            snap = start_lesson(
                context, self.lesson_id, spawn_starter=self.spawn_starter, auto_watch=self.auto_watch,
            )
        except KeyError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Started interactive lesson: {title}", title=iface_(snap["lesson_title"])))
        return {"FINISHED"}


class ANGELO_OT_learn_lesson_step(bpy.types.Operator):
    bl_idname = "angelo.learn_lesson_step"
    bl_label = "Control Interactive Lesson"
    bl_description = "Advance, rewind, toggle Watch/Pause, verify, or exit the active interactive lesson"
    bl_options = {"REGISTER", "UNDO"}

    direction: bpy.props.EnumProperty(
        name="Action",
        items=(
            ("NEXT", "Next", ""),
            ("PREV", "Previous", ""),
            ("WATCH", "Toggle Watch", ""),
            ("PAUSE", "Take Over", ""),
            ("APPLY", "Show Step Result", ""),
            ("VERIFY", "Verify Step", ""),
            ("EXIT", "Exit Lesson", ""),
        ),
        default="NEXT",
    )

    def execute(self, context):
        step_lesson(context, self.direction)
        return {"FINISHED"}


class ANGELO_OT_learn_lesson_stop(bpy.types.Operator):
    bl_idname = "angelo.learn_lesson_stop"
    bl_label = "Exit Interactive Lesson"
    bl_description = "Exit the active interactive lesson and optionally discard practice objects from this session"
    bl_options = {"REGISTER", "UNDO"}

    cleanup_starter: bpy.props.BoolProperty(name="Discard Practice Objects", default=False)

    def execute(self, context):
        if self.cleanup_starter:
            _clear_session_objects(context)
        else:
            _detach_kept_work()
            _restore_prev_camera(getattr(context, "scene", None))
        _SESSION.exit()
        vg.clear()
        return {"FINISHED"}


class ANGELO_OT_learn_lesson_bar(bpy.types.Operator):
    """Non-blocking modal listener for the bottom-center interactive lesson bar & takeover detection."""

    bl_idname = "angelo.learn_lesson_bar"
    bl_label = "Interactive Lesson Bar"
    bl_options = {"INTERNAL"} | input_policy.modal_options(bl_idname)

    def invoke(self, context, event):
        if bpy.app.background or not _SESSION.active:
            return {"CANCELLED"}
        win = getattr(context, "window", None)
        area = getattr(context, "area", None)
        region = getattr(context, "region", None)
        self._token = object()
        self._window_uid = getattr(win, "session_uid", 0) if win is not None else 0
        self._area_uid = getattr(area, "session_uid", 0) if area is not None else 0
        self._region_uid = getattr(region, "session_uid", 0) if region is not None else 0
        self._last_t = time.monotonic()
        self._verify_t = self._last_t
        self._timer = context.window_manager.event_timer_add(0.08, window=win)
        _MODAL_ACTIVE.update(
            running=True, token=self._token,
            window_uid=self._window_uid, area_uid=self._area_uid, region_uid=self._region_uid,
        )
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _same_window_area_region(self, context):
        win = getattr(context, "window", None)
        area = getattr(context, "area", None)
        region = getattr(context, "region", None)
        if win is None or area is None or region is None:
            return False
        if area.type != "VIEW_3D" or region.type != "WINDOW":
            return False
        if self._window_uid and win.session_uid != self._window_uid:
            return False
        return True

    def modal(self, context, event):
        if not _SESSION.active or _MODAL_ACTIVE["token"] is not self._token:
            self._finish(context)
            return {"FINISHED"}
        if event.type == "TIMER":
            now = time.monotonic()
            dt = max(0.0, min(0.25, now - self._last_t))
            self._last_t = now
            if _SESSION.state == "WATCHING" and not edit_tool_hold.running(context.window_manager):
                should_apply = _SESSION.advance_demo_progress(dt, require_apply_ack=True)
                if should_apply:
                    st = _SESSION.current_step()
                    if st is not None:
                        _run_step_demo_checked(context, st, _SESSION.step_index, complete_watch=False)
                _sync_overlay(context, reveal_card=False)
            elif _SESSION.state == "TAKEOVER" and (now - self._verify_t) >= 0.45:
                self._verify_t = now
                ok, _detail = _SESSION.check_step_complete(collect_scene_facts(context.scene))
                if ok or _SESSION.verify_detail:
                    _sync_overlay(context, reveal_card=False)
            return {"PASS_THROUGH"}
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if not self._same_window_area_region(context):
            return {"PASS_THROUGH"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            win, area, region = context.window, context.area, context.region
            if not input_policy.over_region(event, area, region):
                return {"PASS_THROUGH"}
            reg_key = (win.session_uid, area.session_uid, region.session_uid)
            hit = vg.hit_test_lesson_bar(event.mouse_region_x, event.mouse_region_y, region_key=reg_key)
            if hit in ("prev", "watch", "next", "exit"):
                step_lesson(context, {"prev": "PREV", "watch": "WATCH", "next": "NEXT", "exit": "EXIT"}[hit])
                return {"RUNNING_MODAL"}
            if hit == "bar":
                return {"RUNNING_MODAL"}
            if _SESSION.notify_user_takeover("viewport_click"):
                _sync_overlay(context, reveal_card=False)
            return {"PASS_THROUGH"}
        if event.value == "PRESS" and event.type in _TAKEOVER_KEYS:
            if _SESSION.notify_user_takeover(f"hotkey:{event.type}"):
                _sync_overlay(context, reveal_card=False)
            return {"PASS_THROUGH"}
        return {"PASS_THROUGH"}

    def cancel(self, context):
        self._finish(context)

    def _finish(self, context):
        if getattr(self, "_timer", None) is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except (RuntimeError, ReferenceError, ValueError):
                pass
            self._timer = None
        if _MODAL_ACTIVE["token"] is getattr(self, "_token", None):
            _MODAL_ACTIVE.update(running=False, token=None, window_uid=0, area_uid=0, region_uid=0)


def _learn_card_lesson_rows(_chat_id):
    """Provider registered into ``learn_ui.add_rows`` so all 6 interactive lessons appear in the Learn card."""
    from . import chat_destinations
    rows = []
    for ls in lspec.BUILTIN_LESSONS:
        rows.append(chat_destinations.leaf(
            "learn",
            f"lesson_{ls['id']}",
            ls["title"],
            ls["subtitle"],
            glyph="learn",
            operator=ANGELO_OT_learn_lesson_start.bl_idname,
            properties=(("lesson_id", ls["id"]), ("spawn_starter", True), ("auto_watch", True)),
            opens="tool",
        ))
    return rows


@persistent
def _on_load_pre(*_args):
    _SESSION.exit()
    _RUNTIME["session_id"] = ""
    _RUNTIME["created_uids"].clear()
    _RUNTIME["checkpoints"].clear()
    _RUNTIME["prev_camera_uid"] = None
    _MODAL_ACTIVE.update(running=False, token=None, window_uid=0, area_uid=0, region_uid=0)


CLASSES = (
    ANGELO_OT_learn_lesson_start,
    ANGELO_OT_learn_lesson_step,
    ANGELO_OT_learn_lesson_stop,
    ANGELO_OT_learn_lesson_bar,
)


def register():
    from . import learn_ui
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    learn_ui.add_rows(_learn_card_lesson_rows)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    from . import learn_ui
    learn_ui.remove_rows(_learn_card_lesson_rows)
    _SESSION.exit()
    _RUNTIME["session_id"] = ""
    _RUNTIME["created_uids"].clear()
    _RUNTIME["checkpoints"].clear()
    _RUNTIME["prev_camera_uid"] = None
    vg.clear()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
