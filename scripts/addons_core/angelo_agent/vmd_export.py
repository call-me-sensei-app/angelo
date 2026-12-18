# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Evaluated Blender-to-VMD v2 motion exporter with lossless plateau pruning and read-back verification."""

import json

from . import vmd_format
from .extra_exports_common import atomic_write_and_verify, resolve_export_path
from .extra_exports_pmx_bin import VRM_TO_MMD_BONE
from .vmd_helpers import (
    DEFAULT_SCALE,
    VMD_FPS,
    _bone_evaluated_to_mmd,
    _precompute_bone_rest,
    _resolve_bound_mesh,
)


def _export_bone_name(dbone, role_to_jp, map_japanese_bones=True):
    if map_japanese_bones:
        jp = dbone.get("pmx_name_jp")
        if jp:
            return str(jp)
        return role_to_jp.get(dbone.name, dbone.name)
    return dbone.name


def _bone_sample_differs(a, b, loc_eps=1e-5, rot_dot_eps=1e-6):
    la, ra = a
    lb, rb = b
    if (abs(la[0] - lb[0]) > loc_eps or abs(la[1] - lb[1]) > loc_eps or abs(la[2] - lb[2]) > loc_eps):
        return True
    dot = abs(ra[0] * rb[0] + ra[1] * rb[1] + ra[2] * rb[2] + ra[3] * rb[3])
    return dot < (1.0 - rot_dot_eps)


def _prune_bone_samples(samples, loc_eps=1e-5, rot_dot_eps=1e-6):
    """Lossless plateau pruning: keep endpoints and every transition frame so holds & returns to rest never drift."""
    n = len(samples)
    if n <= 2:
        return samples
    # If every single frame is identically at rest pose, skip emitting redundant constant rest tracks completely.
    rest_loc = (0.0, 0.0, 0.0)
    rest_rot = (0.0, 0.0, 0.0, 1.0)
    if all(not _bone_sample_differs((loc, rot), (rest_loc, rest_rot), loc_eps, rot_dot_eps) for _f, loc, rot in samples):
        return []
    kept = [samples[0]]
    for i in range(1, n - 1):
        prev_v = (samples[i - 1][1], samples[i - 1][2])
        cur_v = (samples[i][1], samples[i][2])
        next_v = (samples[i + 1][1], samples[i + 1][2])
        if _bone_sample_differs(prev_v, cur_v, loc_eps, rot_dot_eps) or _bone_sample_differs(cur_v, next_v, loc_eps, rot_dot_eps):
            kept.append(samples[i])
    kept.append(samples[-1])
    return kept


def _prune_morph_samples(samples, eps=1e-5):
    """Lossless plateau pruning for morph weights (preserves holds, zero plateaus, and blink spikes)."""
    n = len(samples)
    if n == 0:
        return []
    if all(abs(val) <= eps for _f, val in samples):
        return []
    if n <= 2:
        return samples
    kept = [samples[0]]
    for i in range(1, n - 1):
        if abs(samples[i][1] - samples[i - 1][1]) > eps or abs(samples[i + 1][1] - samples[i][1]) > eps:
            kept.append(samples[i])
    kept.append(samples[-1])
    return kept


def _verify_vmd_file(filepath):
    try:
        parsed = vmd_format.read_file(filepath)
        return {
            "verified": True,
            "verdict": "clean",
            "stats": {
                "bone_keys": len(parsed["bones"]),
                "morph_keys": len(parsed["morphs"]),
                "camera_keys": len(parsed["cameras"]),
                "property_keys": len(parsed["properties"]),
            },
        }
    except Exception as exc:
        return {"verified": False, "verdict": "error", "error": str(exc), "issues": [str(exc)], "stats": {}}


def _pmx_model_name(arm_obj):
    raw = arm_obj.get("pmx_source")
    if raw:
        try:
            info = json.loads(str(raw))
            if isinstance(info, dict) and info.get("name"):
                return str(info["name"])
        except (ValueError, TypeError):
            pass
    return arm_obj.name


def export_vmd_file(
    context,
    filepath,
    *,
    armature=None,
    mesh=None,
    frame_start=None,
    frame_end=None,
    frame_step=1,
    scale=None,
    fps_mode="RAW_FRAMES",
    export_morphs=True,
    export_ik_states=True,
    map_japanese_bones=True,
):
    """Bake evaluated armature pose (incl. IK/layers/Time Editor), IK states & shape keys into a verified VMD v2 file."""
    filepath = resolve_export_path(filepath)
    scene = context.scene
    arm_obj = armature
    if arm_obj is None:
        active = context.view_layer.objects.active
        if active and active.type == "ARMATURE":
            arm_obj = active
        else:
            arm_obj = next((o for o in context.selected_objects if o.type == "ARMATURE"), None)
    if arm_obj is None:
        raise ValueError("Select an armature to export VMD motion.")

    mesh_obj = _resolve_bound_mesh(scene, arm_obj, explicit_mesh=mesh) if export_morphs else None
    if scale is None or float(scale) <= 0.0:
        inferred = arm_obj.get("pmx_scale")
        scale = float(inferred) if inferred else DEFAULT_SCALE
    else:
        scale = float(scale)

    f0 = int(scene.frame_start if frame_start is None else frame_start)
    f1 = int(scene.frame_end if frame_end is None else frame_end)
    if f1 < f0:
        f0, f1 = f1, f0
    step = max(1, int(frame_step))
    frames = list(range(f0, f1 + 1, step))
    if not frames or frames[-1] != f1:
        frames.append(f1)

    fps_choice = str(fps_mode or "RAW_FRAMES").upper()
    scene_fps = float(scene.render.fps) / max(float(scene.render.fps_base), 1e-6)
    vmd_frame_scale = (VMD_FPS / scene_fps) if fps_choice == "RESAMPLE" else 1.0

    # Build Japanese MMD bone name map when requested.
    role_to_jp = {}
    if map_japanese_bones:
        try:
            from . import skeleton_facts, skeleton_roles
            from .vrm_mapping import auto_map_humanoid_bones

            bnames = [b.name for b in arm_obj.data.bones]
            pmap = {b.name: (b.parent.name if b.parent else None) for b in arm_obj.data.bones}
            geo_roles = {}
            try:
                rig = skeleton_facts.gather(scene, arm_obj)["rig"]
                mp = skeleton_roles.map_roles(rig)
                geo_roles = {r: rig.names[i] for r, i in mp.roles.items()}
            except Exception:
                pass
            hb = auto_map_humanoid_bones(bnames, pmap, geo_roles, {})
            for role, bn in hb.items():
                jp_en = VRM_TO_MMD_BONE.get(role)
                if jp_en:
                    role_to_jp[bn] = jp_en[0]
        except Exception:
            pass

    morph_to_jp = {}
    if map_japanese_bones and mesh_obj is not None and mesh_obj.get("pmx_morph_map"):
        try:
            raw_m = json.loads(str(mesh_obj["pmx_morph_map"]))
            if isinstance(raw_m, dict):
                for alias, target in raw_m.items():
                    if any(ord(ch) > 127 for ch in str(alias)):
                        morph_to_jp.setdefault(str(target), str(alias))
        except (ValueError, TypeError):
            pass

    export_bones = [
        b for b in arm_obj.data.bones
        if not b.get("angelo_ik_control") and not b.get("angelo_ik_mechanism")
    ]
    export_names = {b.name: _export_bone_name(b, role_to_jp, map_japanese_bones=map_japanese_bones) for b in export_bones}
    rest_cache = _precompute_bone_rest(arm_obj, export_bones)

    # Identify IK constraints whose on/off state should be emitted in VMD property frames.
    ik_monitors = []
    if export_ik_states:
        for pb in arm_obj.pose.bones:
            for con in pb.constraints:
                if con.type == "IK" and con.target == arm_obj and con.subtarget:
                    sub_db = arm_obj.data.bones.get(con.subtarget)
                    if sub_db is not None and not sub_db.get("angelo_ik_control") and not sub_db.get("angelo_ik_mechanism"):
                        ik_monitors.append((export_names.get(sub_db.name, sub_db.name), pb.name, con.name))

    # Pre-check shape keys (skipping true reference_key rather than hardcoded "Basis").
    morph_keys_meta = []
    if mesh_obj is not None and mesh_obj.data.shape_keys is not None:
        sk = mesh_obj.data.shape_keys
        ref_key = getattr(sk, "reference_key", None)
        for kb in sk.key_blocks:
            if (ref_key is not None and kb == ref_key) or (ref_key is None and kb.name == "Basis"):
                continue
            out_mname = morph_to_jp.get(kb.name, kb.name) if map_japanese_bones else kb.name
            morph_keys_meta.append((kb.name, out_mname))

    per_bone_samples = {b.name: [] for b in export_bones}
    per_morph_samples = {kb_name: [] for kb_name, _ in morph_keys_meta}
    property_frames = []
    last_ik_tuple = None

    saved_frame = int(scene.frame_current)
    saved_subframe = float(scene.frame_subframe)
    try:
        for fr in frames:
            scene.frame_set(fr)
            vmd_frame = max(0, int(round((fr - f0) * vmd_frame_scale)))
            pb_map = arm_obj.pose.bones
            for dbone in export_bones:
                pb = pb_map.get(dbone.name)
                if pb is None:
                    continue
                loc_m, rot_m = _bone_evaluated_to_mmd(pb, scale, rest_cache=rest_cache)
                per_bone_samples[dbone.name].append((vmd_frame, loc_m, rot_m))
            if morph_keys_meta:
                blocks = mesh_obj.data.shape_keys.key_blocks
                for kb_name, _out_mname in morph_keys_meta:
                    per_morph_samples[kb_name].append((vmd_frame, float(blocks[kb_name].value)))
            if ik_monitors:
                cur_states = []
                for ik_out_name, owner_b, con_name in ik_monitors:
                    con = pb_map[owner_b].constraints.get(con_name)
                    enabled = bool(con is not None and not con.mute and con.influence > 0.5)
                    cur_states.append((ik_out_name, enabled))
                cur_tuple = tuple(cur_states)
                if last_ik_tuple is None or cur_tuple != last_ik_tuple:
                    property_frames.append({
                        "frame": vmd_frame,
                        "visible": True,
                        "ik_states": [{"name": nm, "enabled": en} for nm, en in cur_states],
                    })
                    last_ik_tuple = cur_tuple
    finally:
        scene.frame_set(saved_frame, subframe=saved_subframe)

    bone_keys = []
    for dbone in export_bones:
        pruned = _prune_bone_samples(per_bone_samples[dbone.name])
        out_name = export_names[dbone.name]
        for vmd_fr, loc_m, rot_m in pruned:
            bone_keys.append({
                "name": out_name,
                "frame": vmd_fr,
                "location": loc_m,
                "rotation": rot_m,
                "interp": vmd_format.DEFAULT_BONE_INTERP,
            })

    morph_keys = []
    for kb_name, out_mname in morph_keys_meta:
        pruned = _prune_morph_samples(per_morph_samples[kb_name])
        for vmd_fr, val in pruned:
            morph_keys.append({"name": out_mname, "frame": vmd_fr, "weight": val})

    # Pre-check serialized size against VMD MAX_FILE_BYTES before allocating full buffer.
    est_bytes = 50 + len(bone_keys) * 111 + len(morph_keys) * 23 + len(property_frames) * 64 + 64
    if est_bytes > vmd_format.MAX_FILE_BYTES:
        raise ValueError(
            f"Estimated VMD size ({est_bytes // (1024 * 1024)} MB) exceeds the "
            f"{vmd_format.MAX_FILE_BYTES // (1024 * 1024)} MB limit; increase frame_step or shorten the range."
        )

    payload = vmd_format.write_vmd_bytes({
        "model_name": _pmx_model_name(arm_obj),
        "bones": bone_keys,
        "morphs": morph_keys,
        "properties": property_frames,
    })

    def _write(tmp):
        with open(tmp, "wb") as fh:
            fh.write(payload)

    readback, size = atomic_write_and_verify(filepath, _write, _verify_vmd_file, label="VMD")
    return {
        "format": "VMD",
        "path": filepath,
        "bytes": size,
        "verified": readback["verified"],
        "verdict": readback["verdict"],
        "error": readback.get("error"),
        "stats": readback["stats"],
        "frames": len(frames),
        "fps_mode": fps_choice,
    }
