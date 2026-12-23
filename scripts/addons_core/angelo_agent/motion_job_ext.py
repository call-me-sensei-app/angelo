# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Universal motion engine selection, live captured start/end pose helpers, and receipt enrichment.

Kept separate from ``job_motion.py`` (500-line module rule). Tracks IDs by ``session_uid``.
"""

from dataclasses import replace

from . import motion_capability, motion_ggml, motion_install, motion_models, motion_runtime


def any_kimodo_installed(base):
    """True when either the CUDA ``kimodo`` pack+runtime OR a verified ``kimodo_ggml`` bundle is ready."""
    if base is None:
        return False
    cuda_ready = motion_install.installed(base, "kimodo") and motion_runtime.installed(base, "kimodo")
    return cuda_ready or motion_ggml.ggml_installed(base)


def resolve_launch_engine(base, facts, preferred=None):
    """Return ``(engine_name, verdict)`` for ``MotionRunner._launch`` using one consistent readiness rule."""
    sizes = {p: motion_models.pack_size(p) / 1e9 for p in motion_models.PACKS}
    sizes["kimodo_ggml"] = motion_ggml.GGML_PACK_GB
    if preferred == "kimodo_ggml":
        ready = base is not None and motion_ggml.ggml_installed(base)
        verdict = motion_capability.assess("kimodo_ggml", facts, sizes, already_installed=ready)
        if not ready:
            return "kimodo_ggml", motion_capability.Verdict("kimodo_ggml", False, (("not_installed", {}),))
        return "kimodo_ggml", verdict
    if preferred == "kimodo":
        ready = base is not None and motion_install.installed(base, "kimodo") and motion_runtime.installed(base, "kimodo")
        return "kimodo", motion_capability.assess("kimodo", facts, sizes, already_installed=ready)
    return motion_capability.choose_motion_engine(base, facts, sizes)


def check_segment_seed_support(engine, request):
    """Return an error string if distinct per-segment seeds were requested on PyTorch CUDA, else ``""``."""
    if engine != "kimodo":
        return ""
    segs = request.get("segments") or ()
    explicit = [int(s["seed"]) for s in segs if "seed" in s and s["seed"] is not None]
    if len(set(explicit)) > 1 or (len(segs) > 1 and explicit and any(s != int(request.get("seed", 0)) for s in explicit)):
        return ("Per-segment seeds require the local GGML engine or Pose Connector's Prompt Timeline "
                "(PyTorch CUDA runs multi-segment prompts under one global seed)")
    return ""


def _key_snapshot_channels(reader, frame):
    """Key location, rotation, scale, custom numeric props, and constraint influences on ``reader``."""
    for bone in reader.pose.bones:
        rot_prop = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(
            bone.rotation_mode, "rotation_euler")
        bone.keyframe_insert("location", frame=frame)
        bone.keyframe_insert(rot_prop, frame=frame)
        bone.keyframe_insert("scale", frame=frame)
        for key in list(bone.keys()):
            val = bone.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                try:
                    bone.keyframe_insert('["%s"]' % str(key).replace('"', '\\"'), frame=frame)
                except (RuntimeError, TypeError, ValueError):
                    pass
        for con in bone.constraints:
            try:
                con.keyframe_insert("influence", frame=frame)
            except (RuntimeError, TypeError, ValueError):
                pass
    reader.keyframe_insert("location", frame=frame)
    obj_rot = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(
        reader.rotation_mode, "rotation_euler")
    reader.keyframe_insert(obj_rot, frame=frame)
    reader.keyframe_insert("scale", frame=frame)


def captured_pose_constraints(runner, skeleton):
    """Build ``fullbody`` constraints from live captured Start/End snapshots using an isolated reader copy."""
    start_snap = getattr(runner, "start_snapshot", None)
    end_snap = getattr(runner, "end_snapshot", None)
    if start_snap is None and end_snap is None:
        return []
    import bpy
    from . import motion_combo as poses, motion_poses
    model_fps = float(skeleton.get("fps", 30.0))
    total_model = sum(max(2, int(round(s["seconds"] * model_fps))) for s in runner.request["segments"])
    # Validate snapshot space against the live rig (parented rigs have a different carrier on work copies).
    live_space = poses.parent_space(runner.target)
    targets = []
    if start_snap is not None:
        if start_snap.space != live_space:
            raise ValueError("Captured Start Pose no longer matches the character's parent or scale; capture it again")
        targets.append((0, int(runner.start_frame), start_snap))
    if end_snap is not None and total_model >= 2:
        if end_snap.space != live_space:
            raise ValueError("Captured End Pose no longer matches the character's parent or scale; capture it again")
        targets.append((total_model - 1, int(runner.start_frame) + 10, end_snap))
    if not targets:
        return []

    # Separate disposable reader copy so runner.reader() (used by Keep My Key Poses) is never mutated.
    with runner.work.override():
        snap_reader = runner.work.copy_reader_rig(runner.target)
        reader_space = poses.parent_space(snap_reader)
        ad = snap_reader.animation_data_create()
        ad.use_nla = False
        temp_action = runner.work.adopt(bpy.data.actions.new("Angelo captured poses"))
        ad.action = temp_action
        try:
            ad.action_slot = temp_action.slots.new(id_type="OBJECT", name=snap_reader.name)
        except (AttributeError, RuntimeError, TypeError):
            pass
        sample_frames = []
        model_indices = []
        for model_idx, sample_f, snap in targets:
            runner.work.scene.frame_set(sample_f)
            adapted = replace(snap, space=reader_space)
            poses.recall(snap_reader, adapted)
            runner.work.scene.view_layers[0].update()
            _key_snapshot_channels(snap_reader, sample_f)
            sample_frames.append(sample_f)
            model_indices.append(model_idx)
        built = motion_poses.constraints_from_poses(
            snap_reader, skeleton, sample_frames, ["fullbody"], runner.work.scene, runner.start_frame
        )
        # Assign exact endpoint model frame indices (0 and T-1) directly so 24 fps rounding never drops T-1.
        for item in built:
            if item.get("type") == "fullbody" and len(item.get("frame_indices", ())) == len(model_indices):
                item["frame_indices"] = list(model_indices)
        return built


def merge_pose_constraints(captured, keyed):
    """Combine captured endpoint constraints with Keep My Key Poses; explicit captures win on duplicate frames."""
    if not captured:
        return list(keyed or ())
    if not keyed:
        return list(captured)
    captured_full = set()
    for c in captured:
        if c.get("type") == "fullbody":
            captured_full.update(int(f) for f in c.get("frame_indices", ()))
    merged = list(captured)
    for c in keyed:
        if c.get("type") != "fullbody" or not captured_full:
            merged.append(c)
            continue
        indices = list(c.get("frame_indices", ()))
        keep = [i for i, f in enumerate(indices) if int(f) not in captured_full]
        if not keep:
            continue
        item = dict(c)
        item["frame_indices"] = [indices[i] for i in keep]
        for key in ("local_joints_rot", "root_positions", "joint_positions"):
            if isinstance(c.get(key), list) and len(c[key]) == len(indices):
                item[key] = [c[key][i] for i in keep]
        merged.append(item)
    return merged


def build_pose_constraints(runner, skeleton):
    """Build merged pose constraints from captured snapshots and Keep My Key Poses."""
    from . import motion_poses
    from .job_motion import refuse_rest_position
    kinds = {"body": "fullbody", "left_hand": "left-hand", "right_hand": "right-hand",
             "left_foot": "left-foot", "right_foot": "right-foot"}
    captured = captured_pose_constraints(runner, skeleton)
    if not runner.request.get("poses"):
        return captured
    refuse_rest_position(runner.target, runner.target.name)
    reader = runner.reader()
    keyed = []
    with runner.work.override():
        for keep, kind in kinds.items():
            frames = [p["frame"] for p in runner.request["poses"] if p["keep"] == keep]
            if frames:
                keyed += motion_poses.constraints_from_poses(
                    reader, skeleton, frames, [kind], runner.work.scene, runner.pose_start)
    return merge_pose_constraints(captured, keyed)


def record_handover_receipt(runner, receipt, target, action, slot, prev_action, prev_slot):
    """Attach structured action/previous-action UIDs, slots, and active engine/backend provenance to receipt."""
    receipt["action_uid"] = int(action.session_uid) if action is not None else 0
    receipt["action_slot_handle"] = int(getattr(slot, "handle", 0)) if slot is not None else 0
    receipt["engine"] = getattr(runner, "active_engine", "kimodo")
    receipt["backend"] = getattr(runner, "encoder_on", "cpu") or "cpu"
    if prev_action is not None:
        receipt["previous_action"] = prev_action.name
        receipt["previous_action_uid"] = int(prev_action.session_uid)
        receipt["previous_action_slot_handle"] = int(getattr(prev_slot, "handle", 0)) if prev_slot is not None else 0
    else:
        receipt.setdefault("previous_action", "")
        receipt.setdefault("previous_action_uid", 0)
        receipt.setdefault("previous_action_slot_handle", 0)
    del target
