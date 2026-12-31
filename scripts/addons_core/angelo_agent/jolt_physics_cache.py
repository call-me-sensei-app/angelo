# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 Rigid-Body `.bphys` point-cache writer, non-destructive rest-pose & action management (NO_NUMPY_OK)."""

import hashlib
import json
from pathlib import Path
import shutil
import struct
import tempfile
import time

from .jolt_physics_ctypes import JoltPhysicsError

_PTCACHE_TYPE_RIGIDBODY = 6
_PTCACHE_TYPEFLAG_COMPRESS = 1 << 16
_BPHYS_DATA_LOCATION = 1 << 1
_BPHYS_DATA_ROTATION = 1 << 3

JOLT_META_PROP = "_angelo_jolt_meta_v1"
JOLT_REST_PROP = "_angelo_jolt_rest_v1"
JOLT_PREV_CACHE_PROP = "_angelo_jolt_prev_cache_v1"
JOLT_OWNED_CACHE_PROP = "_angelo_jolt_owned_cache_v1"


def write_blender_rigidbody_bphys_cache(
    cache_dir,
    cache_name,
    frames_pos_world,
    frames_rot_wxyz,
    *,
    start_frame=1,
    index=0,
    write_info_frame=True,
    clean_stale=False,
):
    """Write native Blender 5.3 ``BPHYSICS`` ``.bphys`` files for ``RigidBodyWorld.point_cache``.

    Matches ``BKE_ptcache_id_from_rigidbody`` (``PTCACHE_TYPE_RIGIDBODY = 6``,
    ``BPHYS_DATA_LOCATION | BPHYS_DATA_ROTATION``) byte-for-byte across macOS, Windows, and Linux.
    """
    import numpy as np

    sf = int(start_frame)
    if sf < 1:
        raise JoltPhysicsError(
            f"Rigid Body Point Cache (.bphys) requires frame_start >= 1 (got {sf}; frame 0 is reserved for the "
            "external cache info header). Use bake_mode='KEYFRAMES' or set frame_start >= 1."
        )

    pos_arr = np.asarray(frames_pos_world, dtype="<f4")
    rot_arr = np.asarray(frames_rot_wxyz, dtype="<f4")
    if pos_arr.size > 0 and not np.isfinite(pos_arr).all():
        raise JoltPhysicsError("Refusing to write non-finite body positions into .bphys cache.")
    if rot_arr.size > 0 and not np.isfinite(rot_arr).all():
        raise JoltPhysicsError("Refusing to write non-finite body rotations into .bphys cache.")

    out_dir = Path(cache_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    data_mask = _BPHYS_DATA_LOCATION | _BPHYS_DATA_ROTATION
    typeflag = _PTCACHE_TYPE_RIGIDBODY | _PTCACHE_TYPEFLAG_COMPRESS
    idx_int = int(index)
    ext_suffix = f"_{idx_int:02d}.bphys" if idx_int >= 0 else ".bphys"

    if clean_stale:
        prefix = f"{cache_name}_"
        for old in list(out_dir.glob(f"{prefix}*{ext_suffix}")):
            try:
                old.unlink()
            except OSError:
                pass

    n_bodies_info = 0
    written = []
    n_frames = int(pos_arr.shape[0]) if pos_arr.ndim >= 2 else 0
    for fi in range(n_frames):
        frame = sf + fi
        p_f32 = np.ascontiguousarray(pos_arr[fi], dtype="<f4").reshape(-1, 3)
        r_f32 = np.ascontiguousarray(rot_arr[fi], dtype="<f4").reshape(-1, 4)
        n_bodies = len(p_f32)
        if fi == 0:
            n_bodies_info = n_bodies
        header = struct.pack("<8sIII", b"BPHYSICS", typeflag, n_bodies, data_mask)
        payload = header + b"\x00" + p_f32.tobytes() + b"\x00" + r_f32.tobytes()
        fpath = out_dir / f"{cache_name}_{frame:06d}{ext_suffix}"
        fpath.write_bytes(payload)
        written.append(str(fpath))

    if write_info_frame and n_bodies_info > 0:
        info_hdr = struct.pack("<8sIII", b"BPHYSICS", _PTCACHE_TYPE_RIGIDBODY, n_bodies_info, 0)
        (out_dir / f"{cache_name}_000000{ext_suffix}").write_bytes(info_hdr)

    return str(out_dir), len(written)


def safe_jolt_cache_dir(cache_dir, scene_name):
    """Resolve and authorize a Jolt-owned cache directory respecting server confinement & Windows reserved stems."""
    import bpy
    from .v300_path_guard import current_server_scope, require_write_path, safe_filename

    safe = safe_filename(scene_name or "scene", fallback="rbw", max_len=24)
    raw_sig = f"{getattr(bpy.data, 'filepath', '')}|{scene_name}|{time.time_ns()}"
    gen = "g" + hashlib.blake2b(raw_sig.encode("utf-8", "replace"), digest_size=4).hexdigest()
    scope = current_server_scope()
    if scope is not None:
        job_dir, _roots = scope
        if cache_dir:
            base = Path(str(cache_dir))
            base = base if base.is_absolute() else (job_dir / base)
            out_dir = base / f"blendcache_{safe}_{gen}"
        else:
            out_dir = job_dir / "blendcache_jolt" / f"blendcache_{safe}_{gen}"
    elif cache_dir:
        raw_cd = str(cache_dir)
        if raw_cd.startswith("//"):
            raw_cd = bpy.path.abspath(raw_cd)
        base = Path(raw_cd).expanduser()
        if not base.is_absolute():
            blend_fp = getattr(bpy.data, "filepath", "")
            base = (Path(blend_fp).resolve().parent / base) if blend_fp else (Path(tempfile.gettempdir()) / "angelo-jolt-cache" / base)
        out_dir = base / f"blendcache_{safe}_{gen}"
    else:
        blend_fp = getattr(bpy.data, "filepath", "")
        if blend_fp:
            bp = Path(blend_fp).resolve()
            out_dir = bp.parent / f"blendcache_{bp.stem}_jolt" / f"blendcache_{safe}_{gen}"
        else:
            out_dir = Path(tempfile.gettempdir()) / "angelo-jolt-cache" / f"blendcache_{safe}_{gen}"
    authorized_probe = require_write_path(str(out_dir / f"{safe}_000001_00.bphys"), forbid_symlinks=True)
    return authorized_probe.parent, safe


def _cleanup_owned_cache_dir(path_str, *, keep_path=None):
    """Safely remove a Jolt-owned generated ``blendcache_*`` directory (never touches arbitrary user dirs)."""
    if not path_str:
        return False
    try:
        p = Path(str(path_str)).resolve()
        if keep_path is not None and p == Path(str(keep_path)).resolve():
            return False
        if not p.is_dir() or not p.name.startswith("blendcache_"):
            return False
        shutil.rmtree(p, ignore_errors=True)
        return True
    except OSError:
        return False


def bind_point_cache_on_scene(scene, rbw, cache_written_dir, cname, start_frame, n_frames):
    """Bind external Jolt `.bphys` cache onto ``rbw.point_cache`` in safe RNA load order with owned-dir tracking."""
    import bpy

    pc = rbw.point_cache
    if JOLT_PREV_CACHE_PROP not in scene:
        scene[JOLT_PREV_CACHE_PROP] = json.dumps({
            "use_external": bool(pc.use_external),
            "filepath": str(pc.filepath or ""),
            "name": str(pc.name or ""),
            "frame_start": int(pc.frame_start),
            "frame_end": int(pc.frame_end),
            "index": int(pc.index),
        })
    prev_owned = str(scene.get(JOLT_OWNED_CACHE_PROP, "") or "")
    if prev_owned:
        _cleanup_owned_cache_dir(prev_owned, keep_path=cache_written_dir)

    blend_fp = getattr(bpy.data, "filepath", "")
    rel_fp = bpy.path.relpath(cache_written_dir) if blend_fp else cache_written_dir
    # Set frame bounds and filepath BEFORE toggling use_external & setting name so BKE_ptcache_load_external
    # loads the exact new range and directory on the name change callback.
    pc.frame_start = int(start_frame)
    pc.frame_end = int(start_frame) + int(n_frames) - 1
    pc.filepath = rel_fp
    pc.use_external = True
    pc.name = cname
    scene[JOLT_OWNED_CACHE_PROP] = str(Path(cache_written_dir).resolve())


def save_rest_pose(obj):
    """Capture pre-bake transform, animation action/slot, and rigid-body playback state non-destructively."""
    if JOLT_REST_PROP in obj:
        return
    ad = getattr(obj, "animation_data", None)
    orig_act = ad.action if ad is not None else None
    rbo = getattr(obj, "rigid_body", None)
    obj[JOLT_REST_PROP] = json.dumps({
        "loc": [float(v) for v in obj.location],
        "rot_mode": str(obj.rotation_mode),
        "rot_euler": [float(v) for v in obj.rotation_euler],
        "rot_quat": [float(v) for v in obj.rotation_quaternion],
        "rot_axis_angle": [float(v) for v in obj.rotation_axis_angle],
        "scale": [float(v) for v in obj.scale],
        "had_anim_data": bool(ad is not None),
        "orig_action_name": orig_act.name if orig_act is not None else "",
        "orig_slot_handle": int(getattr(ad, "action_slot_handle", 0) or 0) if ad is not None else 0,
        "has_rbo": bool(rbo is not None),
        "orig_kinematic": bool(getattr(rbo, "kinematic", False)) if rbo is not None else False,
        "orig_enabled": bool(getattr(rbo, "enabled", True)) if rbo is not None else True,
        "jolt_action_name": "",
    })


def prepare_jolt_action(obj):
    """Allocate a fresh copy-on-write Action for Jolt keyframes so existing user Actions/drivers/NLA stay intact."""
    import bpy

    save_rest_pose(obj)
    raw = obj.get(JOLT_REST_PROP)
    data = json.loads(str(raw)) if raw else {}
    old_jolt_act_name = data.get("jolt_action_name", "")

    ad = obj.animation_data or obj.animation_data_create()
    new_act = bpy.data.actions.new(f"Angelo_Jolt_{obj.name[:32]}")
    ad.action = new_act

    if old_jolt_act_name and old_jolt_act_name != data.get("orig_action_name", ""):
        old_act = bpy.data.actions.get(old_jolt_act_name)
        if old_act is not None and old_act.users == 0:
            bpy.data.actions.remove(old_act)

    data["jolt_action_name"] = new_act.name
    obj[JOLT_REST_PROP] = json.dumps(data)
    return new_act


def world_pose_to_local(obj, world_pos, world_quat_wxyz, *, parent_matrix_world=None):
    """Convert world-space ``(pos, quat_wxyz)`` into ``obj``'s local ``(Vector, Quaternion)``."""
    from mathutils import Matrix, Quaternion, Vector

    w_rot = Quaternion((float(world_quat_wxyz[0]), float(world_quat_wxyz[1]), float(world_quat_wxyz[2]), float(world_quat_wxyz[3])))
    w_rot.normalize()
    w_loc = Vector((float(world_pos[0]), float(world_pos[1]), float(world_pos[2])))
    pmw = parent_matrix_world if parent_matrix_world is not None else (obj.parent.matrix_world if obj.parent is not None else None)
    if pmw is not None and abs(pmw.determinant()) > 1e-12:
        par_inv = pmw.inverted()
        mpi = getattr(obj, "matrix_parent_inverse", None)
        basis_inv = (mpi.inverted() @ par_inv) if (mpi is not None and abs(mpi.determinant()) > 1e-12) else par_inv
        local_mat = basis_inv @ (Matrix.Translation(w_loc) @ w_rot.to_matrix().to_4x4())
        l_loc, l_rot, _ = local_mat.decompose()
        return l_loc, l_rot
    return w_loc, w_rot


def world_traj_to_local(obj, world_pos_traj, world_rot_traj, *, parent_worlds=None):
    """Convert world-space trajectory arrays into ``(orig_local_loc, local_deltas, local_quats_wxyz)``."""
    n = len(world_pos_traj)
    if n == 0:
        return tuple(float(v) for v in obj.location), [], []
    p0 = parent_worlds[0] if (parent_worlds is not None and len(parent_worlds) > 0) else None
    l0, q0 = world_pose_to_local(obj, world_pos_traj[0], world_rot_traj[0], parent_matrix_world=p0)
    orig_loc = (float(l0.x), float(l0.y), float(l0.z))
    deltas = [(0.0, 0.0, 0.0)]
    quats = [(float(q0.w), float(q0.x), float(q0.y), float(q0.z))]
    for fi in range(1, n):
        pf = parent_worlds[fi] if (parent_worlds is not None and fi < len(parent_worlds)) else None
        lf, qf = world_pose_to_local(obj, world_pos_traj[fi], world_rot_traj[fi], parent_matrix_world=pf)
        deltas.append((float(lf.x - l0.x), float(lf.y - l0.y), float(lf.z - l0.z)))
        quats.append((float(qf.w), float(qf.x), float(qf.y), float(qf.z)))
    return orig_loc, deltas, quats


def apply_world_pose_to_object(obj, world_pos, world_quat_wxyz, *, keyframe_frame=None, parent_matrix_world=None):
    """Apply world-space ``(pos, quat_wxyz)`` onto ``obj``, preserving scale & parent hierarchy."""
    cur_scale = obj.scale.copy()
    l_loc, l_rot = world_pose_to_local(obj, world_pos, world_quat_wxyz, parent_matrix_world=parent_matrix_world)
    obj.location = l_loc
    if obj.rotation_mode == "QUATERNION":
        obj.rotation_quaternion = l_rot
        rot_prop = "rotation_quaternion"
    elif obj.rotation_mode == "AXIS_ANGLE":
        axis, angle = l_rot.to_axis_angle()
        obj.rotation_axis_angle = (angle, axis.x, axis.y, axis.z)
        rot_prop = "rotation_axis_angle"
    else:
        obj.rotation_euler = l_rot.to_euler(obj.rotation_mode)
        rot_prop = "rotation_euler"
    obj.scale = cur_scale
    if keyframe_frame is not None:
        obj.keyframe_insert("location", frame=int(keyframe_frame))
        obj.keyframe_insert(rot_prop, frame=int(keyframe_frame))


def free_jolt_cache(scene, *, delete_files=False):
    rbw = getattr(scene, "rigidbody_world", None)
    if rbw is None:
        raise JoltPhysicsError("Scene has no Rigid Body World.")
    pc = rbw.point_cache
    pc.use_external = False
    pc.filepath = ""
    pc.name = ""
    deleted = False
    if delete_files:
        owned = str(scene.get(JOLT_OWNED_CACHE_PROP, "") or "")
        if owned:
            deleted = _cleanup_owned_cache_dir(owned)
            scene.pop(JOLT_OWNED_CACHE_PROP, None)
    return {"freed": True, "deleted_files": deleted}


def restore_jolt_cache(scene):
    rbw = getattr(scene, "rigidbody_world", None)
    if rbw is None or JOLT_PREV_CACHE_PROP not in scene:
        raise JoltPhysicsError("No saved previous Rigid Body cache on scene.")
    prev = json.loads(str(scene[JOLT_PREV_CACHE_PROP]))
    pc = rbw.point_cache
    pc.frame_start = int(prev.get("frame_start", pc.frame_start))
    pc.frame_end = int(prev.get("frame_end", pc.frame_end))
    if "index" in prev:
        pc.index = int(prev["index"])
    pc.filepath = str(prev.get("filepath", ""))
    pc.use_external = bool(prev.get("use_external", False))
    pc.name = str(prev.get("name", ""))
    del scene[JOLT_PREV_CACHE_PROP]
    return {"restored": True}


def _restore_action_slot(ad, act, slot_handle):
    if act is not None and slot_handle and hasattr(ad, "action_slot"):
        for sl in getattr(act, "slots", ()):
            if getattr(sl, "handle", 0) == slot_handle:
                try:
                    ad.action_slot = sl
                except Exception:
                    pass
                break


def reset_jolt_rest_poses(scene, objects=None):
    """Restore pre-bake transforms, RB playback flags, and original Actions without destroying drivers or NLA."""
    import bpy
    from mathutils import Euler, Quaternion, Vector

    targets = list(objects) if objects is not None else list(getattr(scene, "objects", ()))
    restored = 0
    for ob in targets:
        raw = ob.get(JOLT_REST_PROP)
        if not raw:
            continue
        data = json.loads(str(raw))
        ad = ob.animation_data
        orig_act_name = str(data.get("orig_action_name", "") or "")
        jolt_act_name = str(data.get("jolt_action_name", "") or "")
        had_ad = bool(data.get("had_anim_data", False))
        if ad is not None:
            orig_act = bpy.data.actions.get(orig_act_name) if orig_act_name else None
            ad.action = orig_act
            _restore_action_slot(ad, orig_act, int(data.get("orig_slot_handle", 0) or 0))
            if not had_ad and orig_act is None and not getattr(ad, "drivers", ()) and not getattr(ad, "nla_tracks", ()):
                ob.animation_data_clear()
        if jolt_act_name and jolt_act_name != orig_act_name:
            jact = bpy.data.actions.get(jolt_act_name)
            if jact is not None and jact.users == 0:
                bpy.data.actions.remove(jact)

        ob.location = Vector(data["loc"])
        ob.rotation_mode = str(data.get("rot_mode", ob.rotation_mode))
        ob.rotation_euler = Euler(data["rot_euler"])
        ob.rotation_quaternion = Quaternion(data["rot_quat"])
        ob.rotation_axis_angle = tuple(data["rot_axis_angle"])
        ob.scale = Vector(data["scale"])
        rbo = getattr(ob, "rigid_body", None)
        if data.get("has_rbo") and rbo is not None:
            rbo.kinematic = bool(data.get("orig_kinematic", False))
            rbo.enabled = bool(data.get("orig_enabled", True))
        del ob[JOLT_REST_PROP]
        restored += 1
    return {"restored_objects": restored}


def commit_staged_jolt_point_cache(live_scene, pc_item, undo_journal=None, receipts=None, record_receipt_fn=None):
    """Commit a staged Jolt RigidBodyWorld `.bphys` point-cache bake onto ``live_scene`` with atomic Undo."""
    import bpy

    rbw = getattr(live_scene, "rigidbody_world", None)
    if rbw is None:
        return
    pc = rbw.point_cache
    prev_pc = (
        bool(pc.use_external), str(pc.filepath or ""), str(pc.name or ""),
        int(pc.frame_start), int(pc.frame_end), int(pc.index),
    )
    prev_props = {
        k: (k in live_scene, live_scene.get(k))
        for k in (JOLT_META_PROP, JOLT_PREV_CACHE_PROP, JOLT_OWNED_CACHE_PROP)
    }
    written_dir_box = [None]
    if undo_journal is not None:
        sc_name = live_scene.name
        def _rb_jpc(sn=sc_name, ppc=prev_pc, ppr=prev_props, wbox=written_dir_box):
            sc = bpy.data.scenes.get(sn)
            if sc is not None:
                rbw_l = getattr(sc, "rigidbody_world", None)
                if rbw_l is not None:
                    pcl = rbw_l.point_cache
                    pcl.frame_start, pcl.frame_end, pcl.index = ppc[3], ppc[4], ppc[5]
                    pcl.filepath = ppc[1]
                    pcl.use_external = ppc[0]
                    pcl.name = ppc[2]
                for k, (had_k, old_k) in ppr.items():
                    if had_k:
                        sc[k] = old_k
                    else:
                        sc.pop(k, None)
            if wbox[0]:
                _cleanup_owned_cache_dir(wbox[0])
        undo_journal.append(_rb_jpc)
    out_dir, cname = safe_jolt_cache_dir(pc_item.get("cache_dir"), live_scene.name)
    written_dir, n_files = write_blender_rigidbody_bphys_cache(
        out_dir, cname, pc_item["pos_traj"], pc_item["rot_traj"],
        start_frame=int(pc_item["start_frame"]), index=int(pc.index), clean_stale=True,
    )
    written_dir_box[0] = written_dir
    bind_point_cache_on_scene(
        live_scene, rbw, written_dir, cname, int(pc_item["start_frame"]), int(pc_item["n_frames"]),
    )
    meta_out = dict(pc_item.get("meta") or {})
    meta_out["cache_dir"] = written_dir
    meta_out["cache_files"] = n_files
    meta_out.pop("staged_point_cache_pending", None)
    live_scene[JOLT_META_PROP] = json.dumps(meta_out)
    if record_receipt_fn is not None and receipts is not None:
        record_receipt_fn(receipts, "v410_jolt_point_cache_commits", {
            "cache_dir": written_dir, "cache_files": n_files, "name": cname,
        })


def commit_staged_rigid_record(live, rec, undo_journal=None):
    """Apply one staged rigid-body trajectory onto ``live`` with copy-on-write Action and atomic Undo."""
    import bpy

    if isinstance(rec, dict):
        new_loc, traj, bake_kf = rec["new_loc"], rec.get("traj") or (), bool(rec.get("bake_kf"))
        base_loc, new_rot, rot_traj = rec.get("base_loc"), rec.get("new_rot"), rec.get("rot_traj")
        sf, set_kin, save_rest = int(rec.get("frame_start", 1)), bool(rec.get("set_kinematic_playback")), bool(rec.get("save_jolt_rest"))
    else:
        _, new_loc, traj, bake_kf = rec[:4]
        base_loc, new_rot, rot_traj = (rec[4] if len(rec) > 4 else None), (rec[5] if len(rec) > 5 else None), (rec[6] if len(rec) > 6 else None)
        sf, set_kin, save_rest = 1, False, False

    old_loc, old_rm = tuple(live.location), str(live.rotation_mode)
    old_re, old_rq, old_ra = tuple(live.rotation_euler), tuple(live.rotation_quaternion), tuple(live.rotation_axis_angle)
    orig_loc = tuple(base_loc) if base_loc is not None else old_loc
    had_ad = live.animation_data is not None
    old_act = live.animation_data.action.name if (had_ad and live.animation_data.action) else None
    old_slot = int(getattr(live.animation_data, "action_slot_handle", 0) or 0) if had_ad else 0
    rbo = getattr(live, "rigid_body", None)
    has_rbo, old_kin = (rbo is not None), (bool(getattr(rbo, "kinematic", False)) if rbo is not None else False)
    had_rest, old_rest = (JOLT_REST_PROP in live), (live.get(JOLT_REST_PROP) if JOLT_REST_PROP in live else None)
    act_box = [None]
    if undo_journal is not None:
        oname = live.name
        def _rb(nm=oname, ol=old_loc, rm=old_rm, re=old_re, rq=old_rq, ra=old_ra, had=had_ad,
                oa=old_act, osh=old_slot, cbox=act_box, hrb=has_rbo, ok=old_kin, hr=had_rest, orv=old_rest):
            o = bpy.data.objects.get(nm)
            if o is not None:
                ad = o.animation_data
                if ad is not None:
                    a0 = bpy.data.actions.get(oa) if oa else None
                    ad.action = a0
                    _restore_action_slot(ad, a0, osh)
                    if not had and a0 is None and not getattr(ad, "drivers", ()) and not getattr(ad, "nla_tracks", ()):
                        o.animation_data_clear()
                o.location, o.rotation_mode, o.rotation_euler, o.rotation_quaternion, o.rotation_axis_angle = ol, rm, re, rq, ra
                if hrb and getattr(o, "rigid_body", None) is not None:
                    o.rigid_body.kinematic = ok
                if hr:
                    o[JOLT_REST_PROP] = orv
                else:
                    o.pop(JOLT_REST_PROP, None)
            if cbox[0] and cbox[0] != oa and (na := bpy.data.actions.get(cbox[0])) is not None and na.users == 0:
                bpy.data.actions.remove(na)
        undo_journal.append(_rb)
    if save_rest:
        save_rest_pose(live)
    if bake_kf and traj:
        if save_rest:
            fresh_act = prepare_jolt_action(live)
        else:
            ad = live.animation_data or live.animation_data_create()
            fresh_act = bpy.data.actions.new(f"Angelo_Sim_{live.name[:32]}")
            ad.action = fresh_act
        act_box[0] = fresh_act.name
        if rot_traj and len(rot_traj) == len(traj):
            live.rotation_mode = "QUATERNION"
            for k, (d, rq) in enumerate(zip(traj, rot_traj)):
                live.location = (orig_loc[0] + d[0], orig_loc[1] + d[1], orig_loc[2] + d[2])
                live.rotation_quaternion = rq
                live.keyframe_insert("location", frame=sf + k)
                live.keyframe_insert("rotation_quaternion", frame=sf + k)
        else:
            for k, d in enumerate(traj):
                live.location = (orig_loc[0] + d[0], orig_loc[1] + d[1], orig_loc[2] + d[2])
                live.keyframe_insert("location", frame=sf + k)
        if set_kin and rbo is not None and rbo.type == "ACTIVE":
            rbo.kinematic = True
    live.location = new_loc
    if new_rot is not None:
        live.rotation_mode = "QUATERNION"
        live.rotation_quaternion = new_rot
