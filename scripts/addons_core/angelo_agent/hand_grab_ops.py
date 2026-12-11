# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender execution for finger-to-prop collision grabs: staged kernel, read-only RIG solver
helper, multi-frame keyframe baker and ``ANGELO_OT_hand_grab_prop``.

Registered via ``__init__.py``'s post-first-frame deferred stages so cold GUI startup
imports nothing from this module. Geometry reading, animation preflight, key flushing
and rollback live in ``hand_grab_read``.
"""

import time
from types import SimpleNamespace

import bpy

from . import hand_grab_drive as HD, hand_grab_keys as K, hand_grab_read as R, hand_grab_spec as spec
from . import hand_grab_verify as HV, hand_prop_pose as HP
from .hand_grab_verdict import grab_refusal as _grab_refusal, person_reason
from .hand_grab_read import MAX_PROP_TRIANGLES, MAX_PROP_VERTICES, read_prop_surface  # noqa: F401
from .hand_math import Budget, HandError
from .hand_pose import MAX_SECONDS
from .refusal_codes import RefusalError
from .rig_read import Rig
from .ui_text import rpt_


def _rig_args(params):
    return {k: params[k] for k in ("hand", "thumb", "palm_normal") if params.get(k) is not None}


def _hand_entry(res):
    return {k: res[k] for k in HV.ENTRY_KEYS if k in res}


def _is_self_body_props(prop_objects, rig_mesh):
    return rig_mesh is not None and any(obj == rig_mesh for obj in prop_objects)


def solve_readonly(rig, args, window, references=None):
    """Read-only ``angelo_rig_hand_grab`` execution (zero scene mutation)."""
    from . import scene_queries
    mode = args.get("mode", "WRAP")
    prop_handles = args.get("props") or []
    prop_objects = [] if mode == "RELEASE" else [scene_queries.resolve_object(window, h) for h in prop_handles]
    try:
        spec.validate_prop_count(prop_objects, mode)
        selected_skins = spec.select_hands(rig.skins, args.get("side"))
        limits = spec.limits_map(args.get("limits")) if args.get("limits") is not None else None
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from None

    open_shell_r = args.get("shell_thickness")
    has_self = _is_self_body_props(prop_objects, rig.mesh)
    shared_prop = None
    if mode != "RELEASE" and prop_objects and not has_self:
        shared_prop, _ = read_prop_surface(
            window.view_layer.depsgraph, rig.armature, prop_objects, rig_mesh=rig.mesh, rig=rig)

    hands_out, operations, solved, refusals = [], [], [], []
    all_complete = True
    for hs in selected_skins:
        HD.refuse_read_only(rig, hs)
        rig.require_reproducible(hs)
        if mode == "RELEASE":
            prop_surf, is_self = None, False
        elif has_self:
            prop_surf, is_self = read_prop_surface(
                window.view_layer.depsgraph, rig.armature, prop_objects,
                rig_mesh=rig.mesh, hand_skin=hs, rig=rig,
            )
        else:
            prop_surf, is_self = shared_prop, False
        try:
            res = HP.solve_hand_grab(
                hs, prop_surf, mode=mode, grip_style=args.get("grip_style", "AUTO"),
                start_from=args.get("start_from", "REST"), digits=args.get("digits"),
                clearance=args.get("clearance", spec.DEFAULT_CLEARANCE),
                spread_to_fit=args.get("spread_to_fit", True), open_factor=args.get("open_factor", 1.0),
                limits=limits, exclude_rest_inside=is_self, budget=rig.budget,
                armature_handle=rig.handle, open_shell_thickness=open_shell_r,
            )
        except HandError as err:
            raise RefusalError(str(err), code="VALIDATION") from None
        if not res["complete"]:
            all_complete = False
        elif res["status"] != "clear":
            res["mm_per_unit"] = HV.mm_per_unit(window.scene.unit_settings.scale_length, rig.armature)
            refusals.append(_grab_refusal(res, args.get("clearance", spec.DEFAULT_CLEARANCE)))
        else:
            operations.extend(res["operations"])
        hands_out.append(_hand_entry(res))
        solved.append((hs, res))

    if all_complete and not refusals and mode != "RELEASE":
        refusals.extend(HD.read_only_withheld(rig, len(selected_skins), has_self, prop_objects))
    if not all_complete or refusals:
        operations = []
    apply_note = " ".join(map(str, refusals)) if all_complete and refusals else (
        "Apply operations unchanged in one angelo_scene_program (or run hand_grab_prop directly). "  # i18n: model-facing tool result
        "Nothing has changed yet."
        if all_complete else
        "Solve ran out of time before finishing all hands; unverified operations were omitted. "  # i18n: model-facing tool result
        "Solve one hand at a time or narrow digits."
    )
    result = {"hands": hands_out, "operations": operations, "props": list(prop_handles), "apply": apply_note}
    if not all_complete:
        result["complete"] = False
    if refusals:
        result["status"] = "not_applicable"
        result["refusals"] = [dict(e.details, code=e.code, message=str(e)) for e in refusals]
    if args.get("pictures"):
        from . import rig_views
        from .rig_spec import DEFAULT_VIEWS
        req_views = list(args.get("views") or DEFAULT_VIEWS)
        views, remaining = [], 6
        try:
            for _hs, out in solved:
                if remaining <= 0:
                    break
                drawn = rig_views.pose_views(rig, out["solver"], out["posed"],
                                             req_views[:remaining], references, label="grab")
                views.extend(drawn)
                remaining -= len(drawn)
        except Exception:
            if references is not None:
                for v in views:
                    references.discard_observation(v)
            raise
        result["views"] = views[:6]
    return result


def execute_grab(scene, view_layer, armature, mesh_obj, prop_objects, params,
                 *, staged_context=None, target_ref=None, budget=None):
    """Run single-frame or multi-frame hand grab on ``armature`` inside ``scene`` / ``view_layer``."""
    started = time.perf_counter()
    mode = params.get("mode", "WRAP")
    grip_style = params.get("grip_style", "AUTO")
    start_from = params.get("start_from", "REST")
    digits = params.get("digits")
    clearance = float(params.get("clearance", spec.DEFAULT_CLEARANCE))
    open_shell_r = params.get("shell_thickness")
    spread_to_fit = bool(params.get("spread_to_fit", True))
    open_factor = float(params.get("open_factor", 1.0))
    f_start, f_end, f_step = params.get("frame_start"), params.get("frame_end"), int(params.get("frame_step", 1))
    do_key = bool(params.get("keyframe") or f_start is not None)
    eff_props = [] if mode == "RELEASE" else list(prop_objects)

    try:
        spec.validate_prop_count(eff_props, mode)
        spec.validate_bake_range(f_start, f_end, f_step)
        limits = spec.limits_map(params.get("limits")) if params.get("limits") is not None else None
    except ValueError as err:
        raise RefusalError(str(err), code="VALIDATION") from None

    R.validate_skinned_mesh(armature, mesh_obj)
    if mode != "RELEASE" and f_start is None:   # what check_frame could not check is refused before solving (a bake:
        HV.require_checkable(mesh_obj, _is_self_body_props(eff_props, mesh_obj))   # on each of its frames instead)
    mesh_obj.data.calc_loop_triangles()

    if do_key:
        K.check_keying_preflight(armature, staged_context=staged_context, target_ref=target_ref)
        K.check_time_map(scene)
        if staged_context is not None:
            HD.check_live_time_map(K)
            staged_context.extras[K.KEYED_TIME_MAP] = True
    if f_start is not None:
        K.check_frame_safety(scene)

    rig_args = _rig_args(params)
    win_proxy = SimpleNamespace(scene=scene, view_layer=view_layer)
    exact_single_frame = float(scene.frame_current) + float(scene.frame_subframe)
    frames = list(range(f_start, f_end + 1, f_step)) if f_start is not None else [exact_single_frame]
    total_budget = budget or Budget(max(MAX_SECONDS, min(120.0, 2.0 * len(frames) + MAX_SECONDS)), started)

    live_snap = K.snapshot_live_armature(armature) if staged_context is None else None
    frame_guard = K.capture_frame_guard(scene, view_layer) if f_start is not None else None
    warm_cmc, prev_rot, key_buffer, all_written_channels, frame_reports = {}, {}, {}, {}, []
    worst_pen, last_hands, action = 0.0, [], None
    has_self = _is_self_body_props(eff_props, mesh_obj)
    keyed_paths_done = ()
    drives = {}
    from . import grant_guard
    agent = staged_context is not None or grant_guard.script_running()   # priced before probing a control rig

    try:
        for f_idx, frame in enumerate(frames):
            if total_budget.expired():
                raise RefusalError(
                    "Hand grab timed out before frame %s; widen frame_step or shorten the frame range" % frame,
                    code="LIMIT_EXCEEDED",
                )
            if f_start is not None:
                scene.frame_set(int(frame))
            view_layer.update()
            # Millimetres on this evaluated frame (an animated armature scale changes them): gaps and reports alike.
            unit_scale = params.get("unit_scale") or scene.unit_settings.scale_length
            per_unit = HV.mm_per_unit(unit_scale, armature)
            if mode != "RELEASE":   # each evaluated frame: a modifier animated on is refused before solving it
                HV.require_checkable(mesh_obj, has_self)
                if staged_context is not None:   # nor a stateful one the staged copy cannot replay
                    HD.require_replayable(mesh_obj, eff_props, frame)
            rig = Rig.of(win_proxy, armature, mesh_obj, rig_args)
            try:
                selected_skins = spec.select_hands(rig.skins, params.get("side"))
            except ValueError as err:
                raise RefusalError(str(err), code="VALIDATION") from None

            shared_prop = None
            if mode != "RELEASE" and eff_props and not has_self:
                shared_prop, _ = read_prop_surface(
                    view_layer.depsgraph, armature, eff_props, rig_mesh=mesh_obj, rig=rig)

            solved, before = [], HV.deform_matrices(armature)
            frames_left = len(frames) - f_idx
            for h_idx, hs in enumerate(selected_skins):
                if total_budget.expired():
                    raise RefusalError(
                        "Hand grab timed out before solving hand %r on frame %s" % (hs.hand.name[:64], frame),
                        code="LIMIT_EXCEEDED",
                    )
                if mode == "RELEASE":
                    prop_surf, is_self = None, False
                elif has_self:
                    if h_idx > 0:
                        view_layer.update()
                        rig = Rig.of(win_proxy, armature, mesh_obj, rig_args)
                        hs = next(s for s in rig.skins if s.hand.name == hs.hand.name)
                    prop_surf, is_self = read_prop_surface(
                        view_layer.depsgraph, armature, eff_props, rig_mesh=mesh_obj, hand_skin=hs, rig=rig)
                else:
                    prop_surf, is_self = shared_prop, False

                through = bool(rig.driven.get(hs.hand.name))   # a control rig: solve, write controls (hand_grab_drive)
                if through:
                    HD.prepare(rig, hs)
                rig.require_reproducible(hs, through_controls=through)
                remaining = max(0.0, total_budget.seconds - total_budget.spent())
                slice_sec = min(remaining, max(2.0, remaining / max(1, frames_left)))
                hand_budget = Budget(slice_sec, time.perf_counter())
                hand_clear = (clearance if mode == "RELEASE" else   # Release opens; no clearance is kept
                              HV.clearance_for(dict(params, unit_scale=unit_scale), hs, armature, clearance))
                res = HP.solve_hand_grab(
                    hs, prop_surf, mode=mode, grip_style=grip_style, start_from=start_from,
                    digits=digits, clearance=hand_clear, spread_to_fit=spread_to_fit,
                    open_factor=open_factor, limits=limits,
                    warm_cmc=warm_cmc.get(hs.hand.name),
                    exclude_rest_inside=is_self, budget=hand_budget,
                    open_shell_thickness=open_shell_r,
                )
                if not res["complete"]:
                    raise RefusalError(
                        "Hand grab timed out on hand %r at frame %s; widen frame_step or shorten the frame range"
                        % (hs.hand.name[:64], frame), code="LIMIT_EXCEEDED",
                    )
                res["clearance_used"], res["mm_per_unit"] = hand_clear, per_unit
                if res["status"] != "clear":
                    raise _grab_refusal(res, hand_clear, frame if f_start is not None else None)
                if hs.hand.thumb.joints:
                    warm_cmc[hs.hand.name] = tuple(res["angles"][hs.hand.thumb.joints[0]])
                target_bones = [rig.skeleton.names[j] for j in res["written_joints"]]
                drive = {}
                if through and target_bones:
                    if hs.hand.name not in drives:
                        drives[hs.hand.name] = HD.controls_for(
                            armature, target_bones, agent, HD.hand_scale(hs.hand), len(frames), len(selected_skins),
                            reads=0 if HV.displayed_reads_once(mesh_obj) else 2)
                    drive = drives[hs.hand.name]
                    target_bones = [drive.get(name, name) for name in target_bones]
                if do_key and target_bones:
                    K.check_keying_preflight(armature, target_bones, staged_context=staged_context,
                                             target_ref=target_ref)
                if through and target_bones:
                    written = HD.write(armature, rig.skeleton, res["posed"], res["written_joints"], drive)
                    res["controls"] = {name: drive[name] for name in sorted(drive)}
                    res["controls_off_degrees"] = round(max(HD.landed(
                        armature, rig.skeleton, res["posed"], res["written_joints"]).values(), default=0.0), 2)
                elif through:
                    written = {}
                else:
                    written = K.apply_pose_rotations(
                        armature, rig.skeleton, res["posed"], res["written_joints"], prev_rot=prev_rot)
                if not do_key and staged_context is not None:
                    from . import bone_state
                    for bname, rpath in written.items():
                        anim_hit = bone_state.animated(armature, bname, [rpath])
                        if anim_hit is not None:
                            raise RefusalError(
                                "BONE_ANIMATED: %s of bone %s is animated; set keyframe=true to key it"
                                % (anim_hit[:64], bname[:64]), code="UNSUPPORTED")
                all_written_channels.update(written)
                if do_key and written:
                    K.record_rotation_keys(armature, written, frame, key_buffer)
                solved.append((hs.hand.name, res))
            HV.check_frame(win_proxy, armature, mesh_obj, rig_args, solved, before, eff_props, has_self,
                           open_shell_r, clearance, frame if f_start is not None else None)
            frame_hands = [_hand_entry(res) for _name, res in solved]
            frame_pen = max((res["max_penetration_finger_radii"] for _name, res in solved), default=0.0)
            worst_pen = max(worst_pen, frame_pen)
            last_hands = frame_hands
            frame_reports.append({
                "frame": int(frame) if f_start is not None else round(float(frame), 4),
                "max_penetration_finger_radii": round(frame_pen, 4),
                "contacted_digits": {h["hand"]: h["contacted_digits"] for h in frame_hands},
            })
        if do_key and key_buffer:
            action = K.flush_rotation_keys(armature, key_buffer, staged_context, target_ref)
            keyed_paths_done = tuple({dp for dp, _i, _g in key_buffer})
            armature.update_tag(refresh={'TIME'})
    except Exception:
        if live_snap is not None:
            K.restore_live_armature(armature, live_snap)
        raise
    finally:
        if frame_guard is not None:
            K.restore_frame_guard(frame_guard, skip_owner=armature if keyed_paths_done else None,
                                  skip_paths=keyed_paths_done)
        else:
            view_layer.update()

    if staged_context is not None and target_ref is not None:
        posed_bones = staged_context.extras.setdefault("posed_bones", {}).setdefault(target_ref, [])
        posed_ch = staged_context.extras.setdefault("posed_channels", {}).setdefault(target_ref, {})
        for bname, rpath in all_written_channels.items():
            if bname not in posed_bones:
                posed_bones.append(bname)
            if posed_ch is not None and rpath not in posed_ch.setdefault(bname, []):
                posed_ch[bname].append(rpath)
        if do_key and key_buffer:
            K.register_followed_keys(staged_context, target_ref, key_buffer)

    out = {
        "mode": mode, "grip_style": grip_style, "hands": last_hands,
        "bones_written": sorted(all_written_channels), "frames_baked": len(frames),
        "keyframed": do_key, "worst_penetration_finger_radii": round(worst_pen, 4),
        "solve_ms": round((time.perf_counter() - started) * 1000.0, 2),
    }
    if len(frames) > 1:
        out["frames"] = frame_reports
    if action is not None:
        out["action"] = action.name
    return out


def apply_staged(context, obj, operation):
    """Staged ``hand_grab_prop`` kernel dispatched by ``action_kernels.apply_operation``."""
    from .action_context import _readback
    if obj.type != "ARMATURE":
        raise RefusalError("hand_grab_prop targets an armature object", code="VALIDATION")
    context.require_owned(obj.data)
    params = dict(operation["parameters"], unit_scale=HD.live_unit_scale())   # the person's scene, not the stage's
    prop_objects = [] if params["mode"] == "RELEASE" else [context.resolve(ref) for ref in params["props"]]
    mesh_obj = (R.validate_skinned_mesh(obj, context.resolve(params["mesh"]))
                if params["mesh"] is not None else R.find_skinned_mesh(context.view_layer, obj))
    HD.staged_preflight(context, params, mesh_obj, prop_objects, K)
    with bpy.context.temp_override(scene=context.scene, view_layer=context.view_layer):
        try:
            summary = execute_grab(
                context.scene, context.view_layer, obj, mesh_obj, prop_objects, params,
                staged_context=context, target_ref=operation["target"],
            )
        except HandError as err:
            raise RefusalError(str(err), code="VALIDATION") from None
    return _readback(obj, operation, **summary)


def _target_armature(context):
    active = getattr(context, "active_object", None)
    if active is not None and active.type == "ARMATURE":
        return active
    arms = [obj for obj in getattr(context, "selected_objects", ()) if obj.type == "ARMATURE"]
    return arms[0] if len(arms) == 1 else None


class ANGELO_OT_hand_grab_prop(bpy.types.Operator):
    """Wrap or resolve skinned hand fingers around selected prop meshes within the clearance asked for (to 0.05 finger
    radii), or pose nothing and say why (hand_grab_verdict); or release a grasp (no prop check)"""

    bl_idname = "angelo.hand_grab_prop"
    bl_label = "Angelo Hand Grab Prop"
    bl_description = ("Wrap or resolve skinned hand fingers around selected prop meshes within the clearance you "
                      "choose, or pose nothing and say why")
    bl_options = {'REGISTER', 'UNDO'}

    mode: bpy.props.EnumProperty(name="Mode", items=[(m, m.title(), "") for m in spec.MODES], default="WRAP")
    grip_style: bpy.props.EnumProperty(
        name="Grip Style", items=[(g, g.title(), "") for g in spec.GRIP_STYLES], default="AUTO")
    hand_side: bpy.props.EnumProperty(
        name="Hand Side", items=[("BOTH", "Both", ""), ("LEFT", "Left", ""), ("RIGHT", "Right", "")], default="BOTH")
    start_from: bpy.props.EnumProperty(
        name="Start From", items=[("REST", "Rest", ""), ("CURRENT", "Current", "")], default="REST")
    clearance: bpy.props.FloatProperty(
        name="Clearance (Finger Radii)", default=spec.DEFAULT_CLEARANCE,
        min=spec.MIN_CLEARANCE, max=spec.MAX_CLEARANCE)
    clearance_mm: bpy.props.FloatProperty(
        name="Clearance (mm)", default=-1.0, min=-1.0, max=50.0,
        description="When 0 or more, the clearance in millimetres, converted for each hand (replaces Clearance)")
    shell_thickness: bpy.props.FloatProperty(
        name="Open Shell Thickness (Finger Radii)", default=spec.DEFAULT_OPEN_SHELL_THICKNESS,
        min=spec.MIN_SHELL_THICKNESS, max=spec.MAX_SHELL_THICKNESS)
    spread_to_fit: bpy.props.BoolProperty(name="Spread to Fit", default=True)
    open_factor: bpy.props.FloatProperty(name="Open Factor", default=1.0, min=0.0, max=1.0)
    keyframe: bpy.props.BoolProperty(name="Insert Keyframes", default=False)
    bake_range: bpy.props.BoolProperty(name="Bake Frame Range", default=False)
    frame_start: bpy.props.IntProperty(name="Start Frame", default=1, min=-10000, max=100000)
    frame_end: bpy.props.IntProperty(name="End Frame", default=25, min=-10000, max=100000)
    frame_step: bpy.props.IntProperty(name="Frame Step", default=1, min=1, max=100)

    @classmethod
    def poll(cls, context):
        if getattr(context, "mode", None) not in {"OBJECT", "POSE"}:
            return False
        arm = _target_armature(context)
        return arm is not None and arm.library is None and getattr(arm, "override_library", None) is None

    def execute(self, context):
        armature = _target_armature(context)
        if armature is None or armature.library is not None or getattr(armature, "override_library", None) is not None:
            self.report({'ERROR'}, rpt_("Select a single local editable armature object in Object or Pose mode"))
            return {'CANCELLED'}
        try:
            mesh_obj = R.find_skinned_mesh(context.view_layer, armature)
        except RefusalError as err:
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}
        selected_meshes = [obj for obj in context.selected_objects if obj.type == "MESH"]
        props = [obj for obj in selected_meshes if obj != mesh_obj]
        if not props and mesh_obj in selected_meshes:
            props = [mesh_obj]
        if self.mode == "RELEASE":
            props = []
        try:
            spec.validate_prop_count(props, self.mode)
            if self.bake_range:
                spec.validate_bake_range(self.frame_start, self.frame_end, self.frame_step)
        except ValueError as err:
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}
        params = {
            "mode": self.mode, "grip_style": self.grip_style, "side": self.hand_side,
            "start_from": self.start_from, "clearance": self.clearance, "clearance_mm": self.clearance_mm,
            "unit_scale": context.scene.unit_settings.scale_length,
            "shell_thickness": self.shell_thickness,
            "spread_to_fit": self.spread_to_fit, "open_factor": self.open_factor,
            "keyframe": self.keyframe or self.bake_range,
            "frame_start": self.frame_start if self.bake_range else None,
            "frame_end": self.frame_end if self.bake_range else None, "frame_step": self.frame_step,
        }
        try:
            result = execute_grab(context.scene, context.view_layer, armature, mesh_obj, props, params)
        except (RefusalError, HandError, ValueError, RuntimeError) as err:
            self.report({'ERROR'}, person_reason(err))
            return {'CANCELLED'}
        contacted = sum(len(h["contacted_digits"]) for h in result["hands"])
        max_pen_mm = max(
            (float(d.get("depth_meters") or 0.0) * float(h["mm_per_unit"])
             for h in result["hands"] for d in h.get("digits", ()) if d.get("active")),
            default=0.0,
        )
        _LAST_RESULT.clear()
        _LAST_RESULT.update({
            "mode": result["mode"],
            "hands": len(result["hands"]),
            "contacted_digits": contacted,
            "max_penetration_mm": max(0.0, max_pen_mm),
            "worst_penetration_finger_radii": float(result["worst_penetration_finger_radii"]),
            "frames_baked": int(result["frames_baked"]),
            "solve_ms": float(result["solve_ms"]),
        })
        self.report({'INFO'}, rpt_(
            "Hand grab ({mode}): {hands} hands, {digits} contacted digits, max depth {depth} r, {ms} ms",
            mode=result["mode"], hands=len(result["hands"]), digits=contacted,
            depth="%.3f" % result["worst_penetration_finger_radii"], ms="%.1f" % result["solve_ms"]))
        return {'FINISHED'}


_LAST_RESULT = {}
_REGISTERED = False


def last_result():
    """Return a copy of the latest interactive ``ANGELO_OT_hand_grab_prop`` summary."""
    return dict(_LAST_RESULT)


def register():
    global _REGISTERED
    if not _REGISTERED:
        bpy.utils.register_class(ANGELO_OT_hand_grab_prop)
        _REGISTERED = True


def unregister():
    global _REGISTERED
    if _REGISTERED:
        bpy.utils.unregister_class(ANGELO_OT_hand_grab_prop)
        _REGISTERED = False
