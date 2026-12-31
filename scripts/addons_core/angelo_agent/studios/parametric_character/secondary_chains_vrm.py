# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Track 4 — Humanoid Role Mapping, Collider Synthesis, VRM 1.0 Sync & Live Weight Helpers."""

import json

from .spec import SECONDARY_CHAIN_BONE_PREFIX, SECONDARY_SPRING_PRESETS

_ORIG_WEIGHTS_PROP = "_angelo_sec_orig_weights_v1"
_EXCLUDE_TOKENS = ("twist", "roll", "helper", "mch-", "org-", "wgt-", "ctrl", "ik_", "_ik")


def _is_clean_deform(bone):
    if bone is None or not getattr(bone, "use_deform", True):
        return False
    low = bone.name.lower()
    if bone.name.startswith(SECONDARY_CHAIN_BONE_PREFIX):
        return False
    return not any(t in low for t in _EXCLUDE_TOKENS)


def _humanoid_role_map(arm_obj):
    """Map canonical VRM humanoid roles onto ``arm_obj.data.bones`` (supports Rigify/VRoid/Mixamo/UE5/MMD)."""
    if arm_obj is None or arm_obj.data is None or not arm_obj.data.bones:
        return {}
    role_map = {}
    cfg = getattr(arm_obj.data, "angelo_vrm", None)
    hum = getattr(cfg, "humanoid", None) if cfg is not None else None
    if hum is not None:
        from ...vrm_spec import HUMANOID_BONE_NAMES
        for role in HUMANOID_BONE_NAMES:
            bn = getattr(hum, role, "")
            if isinstance(bn, str) and bn and bn in arm_obj.data.bones:
                role_map[role] = bn
    try:
        from ...vrm_mapping import auto_map_humanoid
        deform_names = [b.name for b in arm_obj.data.bones if _is_clean_deform(b)]
        all_names = [b.name for b in arm_obj.data.bones if not b.name.startswith(SECONDARY_CHAIN_BONE_PREFIX)]
        auto = auto_map_humanoid(deform_names or all_names)
        for k, v in auto.items():
            role_map.setdefault(k, v)
    except Exception:
        pass
    return role_map


def _resolve_humanoid_bone(arm_obj, role_candidates, fallback_tokens):
    rmap = _humanoid_role_map(arm_obj)
    for role in role_candidates:
        bn = rmap.get(role)
        if bn and bn in arm_obj.data.bones:
            return bn
    deforms = [b for b in arm_obj.data.bones if _is_clean_deform(b)]
    pool = deforms or [b for b in arm_obj.data.bones if not b.name.startswith(SECONDARY_CHAIN_BONE_PREFIX)]
    for tok in fallback_tokens:
        for b in pool:
            if tok in b.name.lower() or tok in b.name:
                return b.name
    return pool[0].name if pool else arm_obj.data.bones[0].name


def _find_parent_bone_name(arm_obj, layout):
    if arm_obj is None or arm_obj.data is None or not arm_obj.data.bones:
        return "Hips"
    if layout == "HAIR_PONYTAIL":
        return _resolve_humanoid_bone(arm_obj, ("head", "neck", "upperChest", "chest", "hips"), ("head", "頭", "neck", "首", "spine", "hips"))
    if layout == "RIBBON_TAILS":
        return _resolve_humanoid_bone(arm_obj, ("hips", "spine", "chest"), ("hips", "pelvis", "腰", "下半身", "spine", "chest"))
    return _resolve_humanoid_bone(arm_obj, ("hips", "spine"), ("hips", "pelvis", "下半身", "腰", "spine"))


def synthesize_body_colliders(arm_obj, body_obj, layout):
    """Synthesize limb-local capsule colliders in BOTH Blender and canonical VRM 1.0 Y-up meters."""
    import numpy as np
    from ...vrm_coords import blender_vec_to_vrm1

    if arm_obj is None or arm_obj.data is None or not arm_obj.data.bones:
        return []
    mw = np.asarray(arm_obj.matrix_world, dtype=np.float64)
    bv = None
    if body_obj is not None and body_obj.type == "MESH" and body_obj.data is not None and len(body_obj.data.vertices) >= 8:
        n_b = len(body_obj.data.vertices)
        co = np.empty(n_b * 3, dtype=np.float64)
        body_obj.data.vertices.foreach_get("co", co)
        bmw = np.asarray(body_obj.matrix_world, dtype=np.float64)
        bv = co.reshape(n_b, 3) @ bmw[:3, :3].T + bmw[:3, 3]

    rmap = _humanoid_role_map(arm_obj)
    if layout == "HAIR_PONYTAIL":
        specs = (
            ("head", ("head", "頭"), 0.095, "Head_Col"),
            ("neck", ("neck", "首"), 0.052, "Neck_Col"),
            ("chest", ("chest", "upperchest", "上半身"), 0.115, "Chest_Col"),
        )
    else:
        specs = (
            ("leftUpperLeg", ("leftupleg", "upperleg_l", "upperleg.l", "thigh_l", "thigh.l", "l_upperleg", "左足"), 0.068, "Thigh_Col"),
            ("rightUpperLeg", ("rightupleg", "upperleg_r", "upperleg.r", "thigh_r", "thigh.r", "r_upperleg", "右足"), 0.068, "Thigh_Col"),
            ("hips", ("hips", "pelvis", "下半身", "腰"), 0.102, "Pelvis_Col"),
        )

    deforms = [b for b in arm_obj.data.bones if _is_clean_deform(b)]
    pool = deforms or [b for b in arm_obj.data.bones if not b.name.startswith(SECONDARY_CHAIN_BONE_PREFIX)]
    colliders, seen = [], set()
    for role, toks, def_r, grp in specs:
        bname = rmap.get(role)
        b = arm_obj.data.bones.get(bname) if bname else None
        if b is None or not _is_clean_deform(b):
            b = next((cand for cand in pool if cand.name not in seen and any(t in cand.name.lower() or t in cand.name for t in toks)), None)
        if b is None or b.name in seen:
            continue
        seen.add(b.name)
        h_w = mw[:3, :3] @ np.array(b.head_local, dtype=np.float64) + mw[:3, 3]
        t_w = mw[:3, :3] @ np.array(b.tail_local, dtype=np.float64) + mw[:3, 3]
        seg = t_w - h_w
        seg_len = max(float(np.linalg.norm(seg)), 1e-4)
        rad = def_r
        if bv is not None:
            u_ax = seg / seg_len
            rel = bv - h_w[None, :]
            proj = rel @ u_ax
            in_seg = (proj >= 0.10 * seg_len) & (proj <= 0.85 * seg_len)
            if np.any(in_seg):
                perp = rel[in_seg] - proj[in_seg, None] * u_ax[None, :]
                d_perp = np.linalg.norm(perp, axis=1)
                local_limb = d_perp[d_perp <= max(0.18, def_r * 2.3)]
                if len(local_limb) >= 4:
                    rad = max(0.032, min(0.145, float(np.percentile(local_limb, 65))))
        tail_vrm1 = [round(float(x), 5) for x in blender_vec_to_vrm1(seg.tolist())]
        colliders.append({
            "bone": b.name,
            "group": grp,
            "shape": "CAPSULE",
            "offset_head": [0.0, 0.0, 0.0],
            "offset_tail": [round(float(x), 5) for x in seg.tolist()],
            "offset_vrm1": [0.0, 0.0, 0.0],
            "tail_vrm1": tail_vrm1,
            "radius_m": round(float(rad), 4),
        })
    return colliders


def _sync_angelo_vrm_springs(arm_obj, chains, colliders, spring_preset, *, remove_spring_names=(), remove_collider_groups=()):
    """Populate/update real ``arm_obj.data.angelo_vrm.springs`` & ``colliders`` for VRM 1.0 export & baking."""
    if arm_obj is None or not hasattr(arm_obj.data, "angelo_vrm"):
        return {"vrm_springs_written": 0, "vrm_colliders_written": 0}
    cfg = arm_obj.data.angelo_vrm
    rm_sp = set(remove_spring_names or ())
    rm_cg = set(remove_collider_groups or ())
    for idx in range(len(cfg.springs) - 1, -1, -1):
        if cfg.springs[idx].name in rm_sp:
            cfg.springs.remove(idx)
    for idx in range(len(cfg.colliders) - 1, -1, -1):
        if cfg.colliders[idx].group in rm_cg:
            cfg.colliders.remove(idx)

    c_written = 0
    group_names = []
    for c in colliders:
        gname = c["group"]
        if gname not in group_names:
            group_names.append(gname)
        idx = next((i for i, it in enumerate(cfg.colliders) if it.group == gname and it.bone == c["bone"]), None)
        item = cfg.colliders.add() if idx is None else cfg.colliders[idx]
        item.group = gname
        item.bone = c["bone"]
        item.shape = "capsule"
        item.offset = tuple(float(x) for x in c["offset_vrm1"][:3])
        item.tail = tuple(float(x) for x in c["tail_vrm1"][:3])
        item.radius = float(c["radius_m"])
        c_written += 1

    sp_cfg = SECONDARY_SPRING_PRESETS.get(str(spring_preset or "BOUNCY_IDOL").upper(), SECONDARY_SPRING_PRESETS["BOUNCY_IDOL"])
    cg_str = ",".join(group_names)
    s_written = 0
    for ch in chains:
        bones = ch.get("bones") or ()
        if not bones:
            continue
        idx = next((i for i, sp in enumerate(cfg.springs) if sp.name == ch["name"] or sp.root_bone == bones[0]), None)
        sp = cfg.springs.add() if idx is None else cfg.springs[idx]
        sp.name = ch["name"]
        sp.root_bone = bones[0]
        sp.stiffness = float(sp_cfg["stiffness"])
        sp.drag_force = float(sp_cfg["drag"])
        sp.gravity_power = float(sp_cfg["gravity_power"])
        sp.gravity_dir = (0.0, -1.0, 0.0)
        sp.hit_radius = float(sp_cfg["hit_radius_m"])
        sp.center_bone = ""
        sp.collider_groups = cg_str
        s_written += 1
    return {"vrm_springs_written": s_written, "vrm_colliders_written": c_written}


def _measure_live_mesh_weights(target_mesh, arm_obj):
    """Independently measure actual deform-bone influences and normalization directly on Blender mesh."""
    if target_mesh is None or target_mesh.type != "MESH" or arm_obj is None or arm_obj.data is None:
        return {"max_influences": 0, "normalized_ok": True, "max_norm_error": 0.0, "verified_on_mesh": False}
    deform_names = {b.name for b in arm_obj.data.bones if getattr(b, "use_deform", True)}
    deform_vg_ids = {vg.index for vg in target_mesh.vertex_groups if vg.name in deform_names}
    max_inf, max_err = 0, 0.0
    for v in target_mesh.data.vertices:
        ws = [float(g.weight) for g in v.groups if g.group in deform_vg_ids and g.weight > 1e-5]
        if not ws:
            continue
        max_inf = max(max_inf, len(ws))
        max_err = max(max_err, abs(sum(ws) - 1.0))
    return {
        "max_influences": int(max_inf),
        "normalized_ok": bool(max_inf <= 4 and max_err <= 1e-3),
        "max_norm_error": round(max_err, 6),
        "verified_on_mesh": True,
    }


def _snapshot_orig_deform_weights(target_mesh, arm_obj):
    """Save original unlocked deform weights on ``target_mesh.data`` once for exact restoration on REMOVE."""
    if target_mesh.data is None or _ORIG_WEIGHTS_PROP in target_mesh.data:
        return
    deform_names = {b.name for b in arm_obj.data.bones if getattr(b, "use_deform", True)}
    idx_to_name = {vg.index: vg.name for vg in target_mesh.vertex_groups if vg.name in deform_names}
    if not idx_to_name:
        target_mesh.data[_ORIG_WEIGHTS_PROP] = json.dumps({"had_weights": False, "groups": {}}, separators=(",", ":"))
        return
    if len(target_mesh.data.vertices) > 12000:
        return
    by_g = {}
    for v in target_mesh.data.vertices:
        for g in v.groups:
            gn = idx_to_name.get(g.group)
            if gn and g.weight > 1e-5:
                by_g.setdefault(gn, []).append([v.index, round(float(g.weight), 5)])
    target_mesh.data[_ORIG_WEIGHTS_PROP] = json.dumps({"had_weights": bool(by_g), "groups": by_g}, separators=(",", ":"))


def _restore_orig_deform_weights(target_mesh):
    if target_mesh is None or target_mesh.data is None or _ORIG_WEIGHTS_PROP not in target_mesh.data:
        return False
    raw = target_mesh.data.pop(_ORIG_WEIGHTS_PROP)
    try:
        snap = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        return False
    if not isinstance(snap, dict) or not snap.get("had_weights"):
        return False
    for gname, pairs in (snap.get("groups") or {}).items():
        vg = target_mesh.vertex_groups.get(gname) or target_mesh.vertex_groups.new(name=gname)
        for vi, wv in pairs:
            if 0 <= int(vi) < len(target_mesh.data.vertices):
                vg.add([int(vi)], float(wv), "REPLACE")
    return True
