# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MikuMikuDance VMD/VPD coordinate math, Blender slotted-action writers, and bone/morph lookups."""

import json
import math

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import vmd_format
from .extra_exports_pmx_bin import VRM_TO_MMD_BONE

DEFAULT_SCALE = 0.08
VMD_FPS = 30.0
_TRUNK_COMPOSE_ORDER = ("全ての親", "root", "センター", "center", "グルーブ", "groove", "腰", "waist", "下半身", "lower body")
_TRUNK_ORDER_INDEX = {name: i for i, name in enumerate(_TRUNK_COMPOSE_ORDER)}

# Standard Japanese MMD morph names -> common English / VRM / ARKit shape-key fallbacks.
_MMD_MORPH_FALLBACKS = {
    "あ": ("aa", "jawOpen", "A", "Ah", "vrc.v_aa"),
    "い": ("ih", "I", "Ch", "vrc.v_ih"),
    "う": ("ou", "U", "funnel", "mouthFunnel", "vrc.v_ou"),
    "え": ("ee", "E", "vrc.v_ee"),
    "お": ("oh", "O", "vrc.v_oh"),
    "まばたき": ("blink", "Blink", "eyeBlink", "Fcl_EYE_Close"),
    "笑い": ("happy", "smile", "Joy", "Fcl_ALL_Joy"),
    "ウィンク": ("blinkLeft", "eyeBlinkLeft", "Wink", "Fcl_EYE_Close_L"),
    "ウィンク右": ("blinkRight", "eyeBlinkRight", "Wink_R", "Fcl_EYE_Close_R"),
    "怒り": ("angry", "Angry", "Fcl_ALL_Angry"),
    "困る": ("sad", "sorrow", "Sorrow", "Fcl_ALL_Sorrow"),
    "びっくり": ("surprised", "Surprised", "Fcl_ALL_Surprised"),
}

_MMD_TO_ROLE = {}
for _vrm_role, (_jp_name, _en_name) in VRM_TO_MMD_BONE.items():
    _MMD_TO_ROLE[_jp_name] = _vrm_role
    _MMD_TO_ROLE[_en_name.lower()] = _vrm_role
_MMD_TO_ROLE.update({
    "全ての親": "root",
    "センター": "hips",
    "グルーブ": "hips",
    "腰": "hips",
    "root": "root",
    "center": "hips",
})


class VmdImportError(RuntimeError):
    """Raised when a VMD/VPD file cannot be imported."""


def mmd_to_blender_vec(vec, scale=DEFAULT_SCALE):
    return Vector((float(vec[0]) * scale, float(vec[2]) * scale, float(vec[1]) * scale))


def blender_to_mmd_vec(vec, scale=DEFAULT_SCALE):
    inv = 1.0 / max(abs(float(scale)), 1e-8)
    return (float(vec[0]) * inv, float(vec[2]) * inv, float(vec[1]) * inv)


def mmd_to_blender_quat(xyzw):
    """Convert MMD left-handed XYZW quaternion to Blender right-handed WXYZ delta quaternion."""
    qx, qy, qz, qw = (float(xyzw[0]), float(xyzw[1]), float(xyzw[2]), float(xyzw[3]))
    q = Quaternion((qw, -qx, -qz, -qy))
    if q.magnitude < 1e-6:
        return Quaternion((1.0, 0.0, 0.0, 0.0))
    q.normalize()
    return q


def blender_to_mmd_quat(q_wxyz):
    """Convert Blender right-handed WXYZ delta quaternion to MMD left-handed XYZW tuple."""
    q = Quaternion(q_wxyz)
    if q.magnitude < 1e-6:
        return (0.0, 0.0, 0.0, 1.0)
    q.normalize()
    return (-float(q.x), -float(q.z), -float(q.y), float(q.w))


def _mmd_pose_to_bone_local(dbone, loc_mmd, rot_xyzw, scale):
    """Convert MMD bone delta (translation, quaternion) into Blender PoseBone local basis."""
    b_rot = dbone.matrix_local.to_3x3()
    b_inv = b_rot.inverted_safe()
    t_arm = mmd_to_blender_vec(loc_mmd, scale)
    t_local = b_inv @ t_arm
    q_arm = mmd_to_blender_quat(rot_xyzw)
    r_local = b_inv @ q_arm.to_matrix() @ b_rot
    q_local = r_local.to_quaternion()
    q_local.normalize()
    return t_local, q_local


def _precompute_bone_rest(arm_obj, export_bones):
    """Precompute per-bone rest rotations and relative rest inverses once for fast export baking."""
    info = {}
    for dbone in export_bones:
        rest = dbone.matrix_local.copy()
        b_rot = rest.to_3x3()
        b_inv = b_rot.inverted_safe()
        if dbone.parent is not None:
            parent_rest = dbone.parent.matrix_local
            rel_rest_inv = (parent_rest.inverted_safe() @ rest).inverted_safe()
            info[dbone.name] = (b_rot, b_inv, None, rel_rest_inv)
        else:
            info[dbone.name] = (b_rot, b_inv, rest.inverted_safe(), None)
    return info


def _bone_evaluated_to_mmd(pbone, scale, rest_cache=None):
    """Convert evaluated PoseBone matrix relative to its parent into MMD (loc, quat_xyzw)."""
    if rest_cache is not None and pbone.name in rest_cache:
        b_rot, b_inv, rest_inv, rel_rest_inv = rest_cache[pbone.name]
    else:
        dbone = pbone.bone
        rest = dbone.matrix_local
        b_rot = rest.to_3x3()
        b_inv = b_rot.inverted_safe()
        if pbone.parent is not None:
            rel_rest_inv = (pbone.parent.bone.matrix_local.inverted_safe() @ rest).inverted_safe()
            rest_inv = None
        else:
            rest_inv = rest.inverted_safe()
            rel_rest_inv = None
    if pbone.parent is not None and rel_rest_inv is not None:
        delta_local = rel_rest_inv @ (pbone.parent.matrix.inverted_safe() @ pbone.matrix)
    else:
        delta_local = rest_inv @ pbone.matrix
    loc_local, rot_local_q, _scale_local = delta_local.decompose()
    t_arm = b_rot @ loc_local
    r_arm = b_rot @ rot_local_q.to_matrix() @ b_inv
    q_arm = r_arm.to_quaternion()
    q_arm.normalize()
    return blender_to_mmd_vec(t_arm, scale), blender_to_mmd_quat(q_arm)


def _new_slotted_action_for_id(name, target_id, id_type="OBJECT"):
    """Create a Blender 5.3 Slotted Action (or legacy Action) and return (action, slot, fcurves)."""
    act = bpy.data.actions.new(name)
    if hasattr(act, "slots") and hasattr(act, "layers"):
        slot = act.slots.new(id_type=id_type, name=getattr(target_id, "name", name))
        layer = act.layers.new("Layer")
        strip = layer.strips.new(type="KEYFRAME")
        bag = strip.channelbag(slot, ensure=True)
        return act, slot, bag.fcurves
    return act, None, act.fcurves


def _add_slot_to_action(act, target_id, id_type):
    if hasattr(act, "slots") and hasattr(act, "layers") and act.layers and act.layers[0].strips:
        slot = act.slots.new(id_type=id_type, name=getattr(target_id, "name", id_type))
        bag = act.layers[0].strips[0].channelbag(slot, ensure=True)
        return slot, bag.fcurves
    return None, None


def _check_not_tweak_mode(target_id):
    if target_id is None:
        return
    ad = getattr(target_id, "animation_data", None)
    if ad is not None and getattr(ad, "use_tweak_mode", False):
        raise VmdImportError(f"'{target_id.name}' is currently in NLA tweak mode; exit tweak mode before importing VMD.")


def _adopt_action(target_id, id_kind, act, slot, *, rollback_records=None, stashed=None):
    """Assign ``act`` non-destructively, stashing any previous action onto a muted NLA track so nothing is orphaned."""
    _check_not_tweak_mode(target_id)
    had_ad = target_id.animation_data is not None
    ad = target_id.animation_data or target_id.animation_data_create()
    prev_act = ad.action
    prev_slot = getattr(ad, "action_slot", None)
    stash_track_name = None
    if prev_act is not None and prev_act != act:
        stashed_ok = False
        try:
            trk = ad.nla_tracks.new()
            trk.name = f"Angelo_Stashed_{prev_act.name}"[:60]
            trk.mute = True
            f0 = int(round(prev_act.frame_range[0])) if prev_act.frame_range else 1
            st = trk.strips.new(prev_act.name, f0, prev_act)
            st.blend_type = "REPLACE"
            stash_track_name = trk.name
            stashed_ok = True
        except RuntimeError:
            if stash_track_name:
                tr_fail = ad.nla_tracks.get(stash_track_name)
                if tr_fail is not None:
                    ad.nla_tracks.remove(tr_fail)
                stash_track_name = None
        if not stashed_ok:
            prev_act.use_fake_user = True
        if stashed is not None:
            stashed.append(prev_act.name)

    ad.action = act
    if slot is not None and hasattr(ad, "action_slot"):
        try:
            ad.action_slot = slot
        except Exception as exc:
            raise VmdImportError(f"Could not bind action slot '{slot.name}' on '{target_id.name}': {exc}") from exc

    if rollback_records is not None:
        rollback_records.append((
            id_kind,
            target_id.name,
            had_ad,
            prev_act.name if prev_act is not None else None,
            getattr(prev_slot, "identifier", None) if prev_slot is not None else None,
            stash_track_name,
        ))
    return ad


def _write_fcurve_bulk(fcs, data_path, index, points, curves=None, default_interp="LINEAR"):
    """Create one F-Curve and populate keyframes + VMD Bezier handles in bulk via ``foreach_set``."""
    if not points:
        return None
    fc = fcs.new(data_path=data_path, index=index)
    n = len(points)
    kps = fc.keyframe_points
    kps.add(n)
    co_flat = [0.0] * (n * 2)
    for k, (fr, val) in enumerate(points):
        co_flat[k * 2] = float(fr)
        co_flat[k * 2 + 1] = float(val)
    kps.foreach_set("co", co_flat)

    if curves is None or n < 2:
        for kp in kps:
            kp.interpolation = default_interp
        fc.update()
        return fc

    hl_flat = list(co_flat)
    hr_flat = list(co_flat)
    has_bezier = False
    for i in range(n - 1):
        c = curves[i + 1] if (i + 1) < len(curves) else vmd_format.LINEAR_BEZIER
        x1, y1, x2, y2 = c
        if (x1, y1, x2, y2) == vmd_format.LINEAR_BEZIER:
            kps[i].interpolation = "LINEAR"
            continue
        has_bezier = True
        kps[i].interpolation = "BEZIER"
        kps[i].handle_right_type = "FREE"
        kps[i + 1].handle_left_type = "FREE"
        f0, v0 = co_flat[i * 2], co_flat[i * 2 + 1]
        f1, v1 = co_flat[(i + 1) * 2], co_flat[(i + 1) * 2 + 1]
        df = f1 - f0
        dv = v1 - v0
        hr_flat[i * 2] = f0 + df * (x1 / 127.0)
        hr_flat[i * 2 + 1] = v0 + dv * (y1 / 127.0)
        hl_flat[(i + 1) * 2] = f0 + df * (x2 / 127.0)
        hl_flat[(i + 1) * 2 + 1] = v0 + dv * (y2 / 127.0)
    kps[n - 1].interpolation = default_interp
    if has_bezier:
        kps.foreach_set("handle_left", hl_flat)
        kps.foreach_set("handle_right", hr_flat)
    fc.update()
    return fc


def _build_bone_lookup(arm_obj, scene=None):
    """Map Japanese/English/15-byte-truncated MMD bone names to actual Blender bone names on ``arm_obj``."""
    lookup = {}

    def _reg(alias, target, overwrite=True):
        if not alias:
            return
        s = str(alias)
        for key in (s, s.lower()):
            if overwrite:
                lookup[key] = target
            else:
                lookup.setdefault(key, target)
        trunc = vmd_format.truncate_cp932_prefix(s, 15)
        if trunc and trunc != s:
            lookup.setdefault(trunc, target)
            lookup.setdefault(trunc.lower(), target)

    for b in arm_obj.data.bones:
        _reg(b.name, b.name, overwrite=True)
        jp = b.get("pmx_name_jp")
        if jp:
            _reg(jp, b.name, overwrite=True)
        en = b.get("pmx_name_en")
        if en:
            _reg(en, b.name, overwrite=False)

    # Role-based fallback so VMDs also play on non-MMD VRM/Mixamo/Rigify rigs.
    try:
        from . import skeleton_facts, skeleton_roles
        from .vrm_mapping import auto_map_humanoid_bones

        bnames = [b.name for b in arm_obj.data.bones]
        pmap = {b.name: (b.parent.name if b.parent else None) for b in arm_obj.data.bones}
        geo_roles = {}
        if scene is not None:
            try:
                rig = skeleton_facts.gather(scene, arm_obj)["rig"]
                mp = skeleton_roles.map_roles(rig)
                geo_roles = {r: rig.names[i] for r, i in mp.roles.items()}
            except Exception:
                pass
        hb = auto_map_humanoid_bones(bnames, pmap, geo_roles, {})
        for role, target_name in hb.items():
            jp_en = VRM_TO_MMD_BONE.get(role)
            if jp_en:
                _reg(jp_en[0], target_name, overwrite=False)
                _reg(jp_en[1], target_name, overwrite=False)
        if "hips" in hb:
            for trunk_alias in ("センター", "腰", "グルーブ", "center", "groove"):
                _reg(trunk_alias, hb["hips"], overwrite=False)
        roots = [b.name for b in arm_obj.data.bones if b.parent is None]
        if roots:
            _reg("全ての親", roots[0], overwrite=False)
            _reg("root", roots[0], overwrite=False)
    except Exception:
        pass
    return lookup


def _resolve_bound_mesh(scene, arm_obj, explicit_mesh=None, vmd_morph_names=None):
    """Find the target shape-key mesh; when multiple meshes bind to ``arm_obj``, rank by VMD morph hits."""
    if explicit_mesh is not None and explicit_mesh.type == "MESH":
        return explicit_mesh
    if arm_obj is None:
        return None
    candidates = []
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        if obj.parent == arm_obj or any(m.type == "ARMATURE" and m.object == arm_obj for m in obj.modifiers):
            if obj.data and obj.data.shape_keys and obj.data.shape_keys.key_blocks:
                candidates.append(obj)
    if not candidates:
        return None
    if len(candidates) == 1 or not vmd_morph_names:
        return candidates[0]
    wanted = set(vmd_morph_names)
    best_obj = candidates[0]
    best_hits = -1
    for obj in candidates:
        lkp = _build_morph_lookup(obj)
        hits = sum(1 for nm in wanted if nm in lkp or nm.lower() in lkp)
        if hits > best_hits:
            best_hits = hits
            best_obj = obj
    return best_obj


def _build_morph_lookup(mesh_obj):
    if mesh_obj is None or not mesh_obj.data or not mesh_obj.data.shape_keys:
        return {}
    sk = mesh_obj.data.shape_keys
    ref_key = getattr(sk, "reference_key", None)
    blocks = sk.key_blocks
    lookup = {}

    def _reg(alias, target, overwrite=False):
        if not alias:
            return
        s = str(alias)
        for key in (s, s.lower()):
            if overwrite:
                lookup[key] = target
            else:
                lookup.setdefault(key, target)
        trunc = vmd_format.truncate_cp932_prefix(s, 15)
        if trunc and trunc != s:
            lookup.setdefault(trunc, target)
            lookup.setdefault(trunc.lower(), target)

    for kb in blocks:
        if (ref_key is not None and kb == ref_key) or (ref_key is None and kb.name == "Basis"):
            continue
        _reg(kb.name, kb.name, overwrite=True)
    raw_map = mesh_obj.get("pmx_morph_map")
    if raw_map:
        try:
            parsed = json.loads(str(raw_map))
            if isinstance(parsed, dict):
                for alias, target in parsed.items():
                    if target in blocks:
                        _reg(alias, target, overwrite=False)
        except (ValueError, TypeError):
            pass
    for jp_name, fallbacks in _MMD_MORPH_FALLBACKS.items():
        if jp_name in lookup:
            continue
        for fb in fallbacks:
            if fb in blocks:
                _reg(jp_name, fb, overwrite=False)
                break
            if fb.lower() in lookup:
                _reg(jp_name, lookup[fb.lower()], overwrite=False)
                break
    return lookup


def _compose_aliased_tracks(by_source_name):
    """Compose multiple MMD source tracks (e.g. センター + グルーブ + 下半身) that map to one target bone."""
    # Sort tracks in MMD parent-to-child order so rotations compose properly.
    source_names = sorted(
        by_source_name.keys(),
        key=lambda nm: (_TRUNK_ORDER_INDEX.get(nm, _TRUNK_ORDER_INDEX.get(nm.lower(), 50)), nm),
    )
    per_source = []
    all_frames = set()
    for nm in source_names:
        dedup = {}
        for r in by_source_name[nm]:
            dedup[int(r["frame"])] = r
        frames_sorted = sorted(dedup)
        all_frames.update(frames_sorted)
        per_source.append((nm, frames_sorted, dedup))

    def _sample_track(frames_sorted, dedup, fr):
        if fr in dedup:
            rec = dedup[fr]
            return Vector(rec["location"]), mmd_to_blender_quat(rec["rotation"]), rec.get("interp")
        if fr <= frames_sorted[0]:
            rec = dedup[frames_sorted[0]]
            return Vector(rec["location"]), mmd_to_blender_quat(rec["rotation"]), None
        if fr >= frames_sorted[-1]:
            rec = dedup[frames_sorted[-1]]
            return Vector(rec["location"]), mmd_to_blender_quat(rec["rotation"]), None
        # Binary search surrounding frames and interpolate linearly/slerp.
        lo, hi = 0, len(frames_sorted) - 1
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if frames_sorted[mid] <= fr:
                lo = mid
            else:
                hi = mid
        f0, f1 = frames_sorted[lo], frames_sorted[hi]
        t = (fr - f0) / max(1.0, float(f1 - f0))
        r0, r1 = dedup[f0], dedup[f1]
        v0, v1 = Vector(r0["location"]), Vector(r1["location"])
        q0, q1 = mmd_to_blender_quat(r0["rotation"]), mmd_to_blender_quat(r1["rotation"])
        return v0.lerp(v1, t), q0.slerp(q1, t), None

    composed = []
    for fr in sorted(all_frames):
        loc_sum = Vector((0.0, 0.0, 0.0))
        q_total = Quaternion((1.0, 0.0, 0.0, 0.0))
        chosen_interp = vmd_format.DEFAULT_BONE_INTERP
        for _nm, f_list, d_map in per_source:
            loc_s, q_s, interp_s = _sample_track(f_list, d_map, fr)
            loc_sum += loc_s
            q_total = q_total @ q_s
            if interp_s is not None and interp_s != vmd_format.DEFAULT_BONE_INTERP:
                chosen_interp = interp_s
        q_total.normalize()
        composed.append({
            "frame": fr,
            "location": (float(loc_sum.x), float(loc_sum.y), float(loc_sum.z)),
            "rotation": blender_to_mmd_quat(q_total),
            "interp": chosen_interp,
        })
    return composed
