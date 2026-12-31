# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Journal-before-mutate commit & rollback hooks for Angelo v3.3.0 Character Pillars 14-17."""

import os
import tempfile

try:
    import bpy
except ImportError:
    bpy = None

from .hand_motion_spec import HAND_TRACK_PREFIX, WRIST_TRACK_PREFIX
from .program_transfers import _set_settings, _settings
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path

_ANGELO_HAND_TRACKS = frozenset({
    f"{HAND_TRACK_PREFIX} L",
    f"{HAND_TRACK_PREFIX} R",
    f"{WRIST_TRACK_PREFIX} L",
    f"{WRIST_TRACK_PREFIX} R",
})


def _snapshot_strip(s):
    return {
        "name": s.name,
        "action": s.action,
        "action_slot": getattr(s, "action_slot", None),
        "frame_start": float(s.frame_start),
        "frame_end": float(s.frame_end),
        "action_frame_start": float(getattr(s, "action_frame_start", s.frame_start)),
        "action_frame_end": float(getattr(s, "action_frame_end", s.frame_end)),
        "scale": float(getattr(s, "scale", 1.0)),
        "repeat": float(getattr(s, "repeat", 1.0)),
        "use_reverse": bool(getattr(s, "use_reverse", False)),
        "blend_type": s.blend_type,
        "extrapolation": s.extrapolation,
        "use_auto_blend": bool(getattr(s, "use_auto_blend", False)),
        "blend_in": float(s.blend_in),
        "blend_out": float(s.blend_out),
        "influence": float(s.influence),
        "use_animated_influence": bool(s.use_animated_influence),
        "mute": bool(s.mute),
    }


def _restore_strip(tr, s_d):
    act = s_d["action"]
    if act is None:
        return
    st = tr.strips.new(s_d["name"], int(round(s_d["frame_start"])), act)
    st.frame_start = s_d["frame_start"]
    st.frame_end = s_d["frame_end"]
    if hasattr(st, "action_slot") and s_d.get("action_slot") is not None:
        st.action_slot = s_d["action_slot"]
    for attr in (
        "action_frame_start", "action_frame_end", "scale", "repeat", "use_reverse",
        "blend_type", "extrapolation", "use_auto_blend", "blend_in", "blend_out",
        "influence", "use_animated_influence", "mute",
    ):
        if hasattr(st, attr) and attr in s_d:
            setattr(st, attr, s_d[attr])


def _snapshot_hand_nla(arm):
    """Capture targeted undoable snapshot of ONLY Angelo-owned hand/wrist NLA tracks & active action."""
    rot_modes = {pb.name: pb.rotation_mode for pb in arm.pose.bones} if arm.pose else {}
    ad = getattr(arm, "animation_data", None)
    if ad is None:
        return {"had_ad": False, "rot_modes": rot_modes, "existing_tracks": {}}
    existing_tracks = {}
    for tr in ad.nla_tracks:
        if tr.name in _ANGELO_HAND_TRACKS:
            existing_tracks[tr.name] = {
                "mute": bool(tr.mute),
                "lock": bool(getattr(tr, "lock", False)),
                "is_solo": bool(getattr(tr, "is_solo", False)),
                "strips": [_snapshot_strip(s) for s in tr.strips],
            }
    return {
        "had_ad": True,
        "action": ad.action,
        "action_slot": getattr(ad, "action_slot", None),
        "use_nla": bool(getattr(ad, "use_nla", True)),
        "existing_tracks": existing_tracks,
        "rot_modes": rot_modes,
    }


def _restore_hand_nla(arm, snap, created_actions=()):
    """Non-destructive rollback: preserves ALL pre-existing user NLA tracks untouched."""
    if arm is None:
        return
    if arm.pose is not None:
        for bn, rm in (snap.get("rot_modes") or {}).items():
            pb = arm.pose.bones.get(bn)
            if pb is not None and pb.rotation_mode != rm:
                pb.rotation_mode = rm
    if not snap.get("had_ad"):
        if arm.animation_data is not None:
            arm.animation_data_clear()
    else:
        ad = arm.animation_data or arm.animation_data_create()
        ad.action = snap.get("action")
        if hasattr(ad, "action_slot") and ad.action is not None and snap.get("action_slot") is not None:
            ad.action_slot = snap.get("action_slot")
        ad.use_nla = bool(snap.get("use_nla", True))
        existing_map = snap.get("existing_tracks") or {}
        # Remove newly added Angelo tracks; restore pre-existing Angelo tracks' strips only.
        for tr in list(ad.nla_tracks):
            if tr.name not in _ANGELO_HAND_TRACKS:
                continue
            if tr.name not in existing_map:
                ad.nla_tracks.remove(tr)
            else:
                prev_tr = existing_map[tr.name]
                for st in list(tr.strips):
                    tr.strips.remove(st)
                for s_d in prev_tr["strips"]:
                    _restore_strip(tr, s_d)
                tr.mute = prev_tr["mute"]
                if hasattr(tr, "lock"):
                    tr.lock = prev_tr["lock"]
                if hasattr(tr, "is_solo"):
                    tr.is_solo = prev_tr["is_solo"]
        # Recreate any previously existing Angelo track that was removed.
        cur_names = {tr.name for tr in ad.nla_tracks}
        for tname, prev_tr in existing_map.items():
            if tname not in cur_names:
                tr = ad.nla_tracks.new()
                tr.name = tname
                tr.mute = prev_tr["mute"]
                for s_d in prev_tr["strips"]:
                    _restore_strip(tr, s_d)
    for act in list(created_actions):
        if act is not None and act.name in bpy.data.actions and act.users == 0:
            bpy.data.actions.remove(act)


def _snapshot_action_slot(owner):
    ad = getattr(owner, "animation_data", None)
    if ad is None:
        return {"had_ad": False}
    return {
        "had_ad": True,
        "action": ad.action,
        "action_slot": getattr(ad, "action_slot", None),
        "use_nla": bool(getattr(ad, "use_nla", True)),
    }


def _restore_action_slot(owner, snap):
    if owner is None or snap is None:
        return
    if not snap.get("had_ad"):
        if owner.animation_data is not None:
            owner.animation_data_clear()
        return
    ad = owner.animation_data or owner.animation_data_create()
    ad.action = snap.get("action")
    if hasattr(ad, "action_slot") and ad.action is not None and snap.get("action_slot") is not None:
        ad.action_slot = snap.get("action_slot")
    ad.use_nla = bool(snap.get("use_nla", True))


def _snapshot_eye_constraints(arm, bone_names):
    out = {}
    if arm is None or arm.pose is None:
        return out
    for bname in bone_names:
        pb = arm.pose.bones.get(bname)
        if pb is None:
            continue
        out[bname] = {
            "rotation_mode": pb.rotation_mode,
            "constraints": [(c.name, c.type, _settings(c)) for c in pb.constraints],
        }
    return out


def _restore_eye_constraints(arm, con_snap):
    if arm is None or arm.pose is None:
        return
    for bname, info in (con_snap or {}).items():
        pb = arm.pose.bones.get(bname)
        if pb is None:
            continue
        if pb.rotation_mode != info["rotation_mode"]:
            pb.rotation_mode = info["rotation_mode"]
        for c in list(pb.constraints):
            pb.constraints.remove(c)
        for cname, ctype, cset in info["constraints"]:
            nc = pb.constraints.new(ctype)
            nc.name = cname
            _set_settings(nc, cset, {})


def _find_by_uid(collection, uid):
    if uid is None:
        return None
    u = int(uid)
    for item in collection:
        if int(getattr(item, "session_uid", -1)) == u:
            return item
    return None


def _atomic_restore_bytes(path, data):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".angelo_rb_", dir=parent or None)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        from . import shared_replace
        shared_replace.replace(tmp, path)
        tmp = None
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


def commit_v330_character_effects(stage, live_scene, resolve_live, field_journal, undo_journal, keep_roots):
    """Apply journaled in-memory commits for Pillars 14-17 (registering rollback BEFORE mutating)."""
    if bpy is None:
        return
    items = (getattr(stage, "extras", None) or {}).get("v330_character_commits") or ()
    for item in items:
        kind = item.get("kind")

        if kind == "hand_motion_nla":
            live_arm = resolve_live(stage, live_scene, item.get("target"))
            if live_arm is None or live_arm.type != "ARMATURE":
                raise RefusalError(f"hand_motion_apply commit could not resolve live armature {item.get('target')!r}", code="STALE_DEPENDENCY")
            prop_live = resolve_live(stage, live_scene, item.get("settle_prop")) if item.get("settle_prop") else None
            snap = _snapshot_hand_nla(live_arm)
            created_actions = []
            if undo_journal is not None:
                undo_journal.append(lambda a=live_arm, s=snap, ca=created_actions: _restore_hand_nla(a, s, ca))
            from .hand_motion_ops import run_hand_motion_apply
            res = run_hand_motion_apply(
                live_scene, live_arm, item["params"],
                settle_prop_obj=prop_live, priced=False, created_actions_out=created_actions,
            )
            res.pop("_created_action_blocks", None)
            if keep_roots is not None:
                for act in created_actions:
                    if act not in keep_roots:
                        keep_roots.append(act)

        elif kind == "face_eye_motion":
            live_obj = resolve_live(stage, live_scene, item.get("obj_ref"))
            if live_obj is None:
                raise RefusalError(f"face_eye_motion commit could not resolve live target {item.get('obj_ref')!r}", code="STALE_DEPENDENCY")
            live_arm = resolve_live(stage, live_scene, item.get("arm_ref")) if item.get("arm_ref") else None
            if live_arm is None and live_obj.type == "ARMATURE":
                live_arm = live_obj
            if item.get("use_active_camera"):
                live_tgt = live_scene.camera
            elif item.get("target_ref"):
                live_tgt = resolve_live(stage, live_scene, item.get("target_ref"))
            else:
                live_tgt = None
            plan = item.get("plan") or {}
            topo = plan.get("topology") or {}
            eye_bones = [b for b in (topo.get("eye_l_bone"), topo.get("eye_r_bone")) if b]

            arm_snap = _snapshot_action_slot(live_arm) if live_arm is not None else None
            sk = live_obj.data.shape_keys if (live_obj.type == "MESH" and live_obj.data) else None
            sk_snap = _snapshot_action_slot(sk) if sk is not None else None
            con_snap = _snapshot_eye_constraints(live_arm, eye_bones)
            created_actions = []

            if undo_journal is not None:
                def _rb_eye(a=live_arm, sa=arm_snap, k=sk, sks=sk_snap, cs=con_snap, ca=created_actions):
                    _restore_action_slot(a, sa)
                    _restore_action_slot(k, sks)
                    _restore_eye_constraints(a, cs)
                    for act in list(ca):
                        if act is not None and act.name in bpy.data.actions and act.users == 0:
                            bpy.data.actions.remove(act)
                undo_journal.append(_rb_eye)

            from .face_eye_ops import apply_eye_motion_plan_live
            apply_eye_motion_plan_live(
                live_scene, live_obj, live_arm, plan,
                target_obj=live_tgt, copy_existing_actions=True, created_actions_out=created_actions,
            )
            if keep_roots is not None:
                for act in created_actions:
                    if act not in keep_roots:
                        keep_roots.append(act)

        elif kind == "char_lod_chain":
            target_name = str(item.get("target_collection") or item.get("collection") or "Angelo_LODs")
            stage_coll = _find_by_uid(bpy.data.collections, item.get("stage_coll_uid"))
            lod_objs = []
            for uid in item.get("object_uids") or ():
                o = _find_by_uid(bpy.data.objects, uid)
                if o is not None:
                    lod_objs.append(o)
            if not lod_objs:
                for nm in item.get("objects") or ():
                    o = bpy.data.objects.get(nm)
                    if o is not None:
                        lod_objs.append(o)
            if not lod_objs:
                continue

            live_coll = live_scene.collection.children.get(target_name) or bpy.data.collections.get(target_name)
            coll_created = False
            coll_linked_to_scene = False
            if live_coll is None or live_coll == stage_coll:
                live_coll = bpy.data.collections.new(target_name)
                coll_created = True
            if live_coll.name not in live_scene.collection.children:
                coll_linked_to_scene = True

            # Capture exact datablocks & register rollback BEFORE first mutation!
            lod_meshes = [o.data for o in lod_objs if o.data is not None]
            if undo_journal is not None:
                def _rb_lod(lc=live_coll, cc=coll_created, cls=coll_linked_to_scene,
                            ls=live_scene, objs=list(lod_objs), meshes=list(lod_meshes)):
                    for o in objs:
                        if o is not None and o.name in bpy.data.objects:
                            bpy.data.objects.remove(o, do_unlink=True)
                    for m in meshes:
                        if m is not None and m.name in bpy.data.meshes and m.users == 0:
                            bpy.data.meshes.remove(m)
                    if cls and lc.name in ls.collection.children:
                        ls.collection.children.unlink(lc)
                    if cc and lc.name in bpy.data.collections and lc.users == 0:
                        bpy.data.collections.remove(lc)
                undo_journal.append(_rb_lod)

            if coll_linked_to_scene:
                live_scene.collection.children.link(live_coll)
            for o in lod_objs:
                if o.name not in live_coll.objects:
                    live_coll.objects.link(o)
                if stage_coll is not None and o.name in stage_coll.objects:
                    stage_coll.objects.unlink(o)
            if keep_roots is not None:
                if live_coll not in keep_roots:
                    keep_roots.append(live_coll)
                for o in lod_objs:
                    if o not in keep_roots:
                        keep_roots.append(o)
                    if o.data is not None and o.data not in keep_roots:
                        keep_roots.append(o.data)
                    if o.data is not None and getattr(o.data, "shape_keys", None) is not None:
                        sk_id = o.data.shape_keys
                        if sk_id not in keep_roots:
                            keep_roots.append(sk_id)


def publish_character_exports(stage, live_scene, disk_journal):
    """Publish deferred UE5 Groom ``.abc`` & glTF sanitized ``.glb`` files strictly AFTER ``verify_live``."""
    ex = getattr(stage, "extras", None) or {}

    pending_abc = ex.get("v330_pending_groom_abcs") or ()
    if pending_abc and bpy is not None:
        from .groom_abc_export import export_groom_abc
        for item in pending_abc:
            uid = item.get("object_uid")
            obj = _find_by_uid(bpy.data.objects, uid) if (uid is not None and int(uid) >= 0) else bpy.data.objects.get(item.get("object_name") or "")
            raw_path = item.get("export_abc_path")
            if not raw_path:
                continue
            if obj is None or obj.type != "CURVES":
                raise RefusalError(
                    f"publish_character_exports: UE5 Groom .abc target '{item.get('object_name')}' is missing or not CURVES",
                    code="VALIDATION",
                )
            canon_path = str(require_write_path(raw_path, forbid_symlinks=True))
            existed = os.path.isfile(canon_path)
            from . import shared_replace
            prev_bytes = shared_replace.read_bytes(canon_path) if existed else None
            if disk_journal is not None:
                def _rb_abc(p=canon_path, had=existed, pb=prev_bytes):
                    if had and pb is not None:
                        _atomic_restore_bytes(p, pb)
                    elif os.path.exists(p):
                        os.remove(p)
                disk_journal.append(_rb_abc)
            export_groom_abc(
                obj,
                canon_path,
                coord_preset=item.get("export_abc_preset", "ALEMBIC_YUP_CM"),
                ue5_scale=float(item.get("ue5_scale", 1.0)),
                ue5_offset_cm=tuple(item.get("ue5_offset_cm", (0.0, 0.0, 0.0))),
                export_groups=item.get("export_groups"),
                cubic_bezier=bool(item.get("export_abc_cubic", False)),
                verify=True,
                enforce_path_guard=True,
            )

    pending_xg = ex.get("v330_pending_groom_xgens") or ()
    if pending_xg and bpy is not None:
        from .studios.anyhair.export_xgen import export_groom_xgen
        from .studios.anyhair.xgen_io import xgen_bundle_paths
        from . import shared_replace
        for item in pending_xg:
            uid = item.get("object_uid")
            # Require an exact UID match whenever a stable UID was recorded so a same-name replacement cannot be published.
            if uid is not None and int(uid) >= 0:
                obj = _find_by_uid(bpy.data.objects, uid)
            else:
                obj = bpy.data.objects.get(item.get("object_name") or "")
            raw_path = item.get("export_xgen_path") or item.get("filepath")
            if not raw_path:
                continue
            if obj is None or obj.type != "CURVES":
                raise RefusalError(
                    f"publish_v330_character_exports: Maya XGen target '{item.get('object_name')}' is missing or not CURVES",
                    code="VALIDATION",
                )
            canon_abc, canon_scalp, canon_py = xgen_bundle_paths(
                raw_path, include_scalp=True, include_script=True, enforce_path_guard=True,
            )
            sibs = [p for p in (canon_abc, canon_scalp, canon_py) if p]
            snaps = [(p, os.path.isfile(p), shared_replace.read_bytes(p) if os.path.isfile(p) else None) for p in sibs]
            if disk_journal is not None:
                def _rb_xg(sn=snaps):
                    for p, had, pb in sn:
                        if had and pb is not None:
                            _atomic_restore_bytes(p, pb)
                        elif os.path.exists(p):
                            os.remove(p)
                disk_journal.append(_rb_xg)
            export_groom_xgen(
                obj, canon_abc,
                profile=item.get("xgen_profile") or item.get("profile") or "GUIDES",
                scale_mode=item.get("xgen_scale_mode") or item.get("scale_mode") or "SCENE_METERS_TO_CM",
                custom_scale_cm=float(item.get("xgen_scale_cm") or item.get("custom_scale_cm") or 100.0),
                enforce_path_guard=True,
            )

    pending_glb = ex.get("v330_pending_gltf_sanitizes") or ()
    if pending_glb:
        from .gltf_sanitize import sanitize_glb_file
        for item in pending_glb:
            in_path = item.get("input_path")
            raw_out = item.get("output_path")
            if not in_path or not raw_out:
                continue
            canon_out = str(require_write_path(raw_out, forbid_symlinks=True))
            existed = os.path.isfile(canon_out)
            from . import shared_replace
            prev_bytes = shared_replace.read_bytes(canon_out) if existed else None
            if disk_journal is not None:
                def _rb_glb(p=canon_out, had=existed, pb=prev_bytes):
                    if had and pb is not None:
                        _atomic_restore_bytes(p, pb)
                    elif os.path.exists(p):
                        os.remove(p)
                disk_journal.append(_rb_glb)
            sanitize_glb_file(
                in_path,
                canon_out,
                profile=item.get("profile", "GAME_STANDARD"),
                enforce_path_guard=True,
            )
