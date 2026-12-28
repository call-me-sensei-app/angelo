# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host mesh, trajectory mesh, owned path curves, attribute writers, and keyed override table."""

from __future__ import annotations

import json
import math
import numpy as np

from .look import TEAM_COLORS, hash_keys_float01_vec, hash_keys_u32_vec, resolve_agent_colors
from .spec import (
    ATTR_ACTOR_IDX,
    ATTR_BANK,
    ATTR_BOTTOM,
    ATTR_CLIP_IDX,
    ATTR_FACE,
    ATTR_HIDDEN,
    ATTR_LANE,
    ATTR_LANE_CYCLIC,
    ATTR_LATERAL,
    ATTR_PACE,
    ATTR_PHASE,
    ATTR_POSES,
    ATTR_RATE,
    ATTR_REST_BANK,
    ATTR_REST_POSES,
    ATTR_REST_RATE,
    ATTR_ROT,
    ATTR_SCALE,
    ATTR_SEED,
    ATTR_SKIN,
    ATTR_SLOT,
    ATTR_STRIDE,
    ATTR_TDIST,
    ATTR_TEAM,
    ATTR_THIN,
    ATTR_TOP,
    ATTR_TREST,
    ATTR_TYAW,
    ATTR_U0,
    ATTR_YAW,
    CROWD_MAX_POSE_VERTS_PROP,
    CROWD_OVERRIDES_PROP,
    CROWD_SPEC_PROP,
)

_MOVING_FORMATIONS = frozenset({"FOLLOW_CURVE", "SIDEWALK", "MARCH", "RVO2_SIM"})


def _set_point_attr(mesh, name, data_type, values):
    attr = mesh.attributes.get(name)
    if attr is not None and (attr.data_type != data_type or attr.domain != "POINT"):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=name, type=data_type, domain="POINT")
    arr = np.ascontiguousarray(values)
    if data_type == "INT":
        attr.data.foreach_set("value", arr.astype(np.int32).ravel())
    elif data_type == "FLOAT":
        attr.data.foreach_set("value", arr.astype(np.float32).ravel())
    elif data_type == "BOOLEAN":
        attr.data.foreach_set("value", arr.astype(bool).ravel())
    elif data_type == "FLOAT_VECTOR":
        attr.data.foreach_set("vector", arr.astype(np.float32).ravel())
    elif data_type == "FLOAT_COLOR":
        attr.data.foreach_set("color", arr.astype(np.float32).ravel())
    return attr


def read_crowd_spec(obj):
    raw = obj.get(CROWD_SPEC_PROP) if (obj is not None and hasattr(obj, "get")) else None
    if not isinstance(raw, str) or not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (ValueError, TypeError):
        return None


def write_crowd_spec(obj, spec_dict):
    obj[CROWD_SPEC_PROP] = json.dumps(spec_dict, sort_keys=True, separators=(",", ":"))


def read_overrides(obj):
    raw = obj.get(CROWD_OVERRIDES_PROP) if (obj is not None and hasattr(obj, "get")) else None
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def write_overrides(obj, overrides_dict):
    obj[CROWD_OVERRIDES_PROP] = json.dumps(overrides_dict, sort_keys=True, separators=(",", ":"))


def build_agent_attributes(ids, bank_meta, params, overrides=None):
    """Resolve deterministic per-agent gait, bank offsets, scale, rotation, look, and keyed overrides."""
    ids_i32 = np.asarray(ids, dtype=np.int32)
    ids_u64 = ids_i32.astype(np.uint64)
    n = len(ids_i32)

    seed = int(params.get("seed", 42))
    n_actors = max(1, int(bank_meta["actor_count"]))
    clips = list(bank_meta["clips"])
    primary_clip = str(params.get("clip") or clips[0]).upper()
    if primary_clip not in clips:
        primary_clip = clips[0]
    accent_clip = str(params.get("accent_clip") or primary_clip).upper()
    if accent_clip not in clips:
        accent_clip = primary_clip
    rest_clip = "IDLE" if "IDLE" in clips else primary_clip
    accent_ratio = max(0.0, min(1.0, float(params.get("accent_ratio", 0.2))))
    phase_jitter = max(0.0, min(1.0, float(params.get("phase_jitter", 1.0))))
    scale_jitter = max(0.0, min(0.35, float(params.get("scale_jitter", 0.08))))

    # Build lookup (actor_idx, clip_name) -> entry
    entry_map = {(int(e["actor_idx"]), str(e["clip"]).upper()): e for e in bank_meta["entries"]}
    clip_to_idx = {c: i for i, c in enumerate(clips)}

    actor_idx = (hash_keys_u32_vec(seed, ids_u64, salt=31) % n_actors).astype(np.int32)
    use_accent = (hash_keys_float01_vec(seed, ids_u64, salt=32) < accent_ratio) & (accent_clip != primary_clip)
    # Never let a zero-stride accent clip glide along moving paths/marches/RVO2 when primary clip has real stride!
    fm_up = str(params.get("formation") or "").upper()
    e_prim0 = entry_map.get((0, primary_clip))
    e_acc0 = entry_map.get((0, accent_clip))
    if fm_up in _MOVING_FORMATIONS and e_prim0 and e_acc0 and float(e_acc0["stride_m"]) <= 0.0 < float(e_prim0["stride_m"]):
        use_accent[:] = False
    phase = (hash_keys_float01_vec(seed, ids_u64, salt=33) * phase_jitter).astype(np.float32)
    scale = (1.0 + (hash_keys_float01_vec(seed, ids_u64, salt=34) - 0.5) * 2.0 * scale_jitter).astype(np.float32)
    rate_jitter = (1.0 + (hash_keys_float01_vec(seed, ids_u64, salt=35) - 0.5) * 0.20 * max(0.15, phase_jitter)).astype(np.float32)
    thin_val = hash_keys_float01_vec(seed, ids_u64, salt=37).astype(np.float32)

    skin, top, bottom, team = resolve_agent_colors(
        ids_u64,
        seed=seed,
        palette=params.get("palette", "CASUAL"),
        teams=params.get("teams", 1),
        team_ratio=params.get("team_ratio", 0.65),
    )

    rot_delta = np.zeros((n, 3), dtype=np.float32)
    hidden = np.zeros(n, dtype=bool)
    seed_attr = hash_keys_u32_vec(seed, ids_u64, salt=36).astype(np.int32)

    # Apply keyed overrides (preserving dormant keys not currently in ids)
    ov_map = overrides or {}
    id_to_slot = {str(int(aid)): slot for slot, aid in enumerate(ids_i32)}
    active_overrides = 0
    dormant_overrides = 0
    for key_str, ov in ov_map.items():
        if not isinstance(ov, dict):
            continue
        slot = id_to_slot.get(str(key_str))
        if slot is None:
            dormant_overrides += 1
            continue
        active_overrides += 1
        if ov.get("actor_index") is not None:
            actor_idx[slot] = int(ov["actor_index"]) % n_actors
        if ov.get("rotation_deg") is not None and len(ov["rotation_deg"]) == 3:
            rot_delta[slot] = [math.radians(float(a)) for a in ov["rotation_deg"]]
        if ov.get("scale") is not None:
            scale[slot] = max(0.1, min(10.0, float(ov["scale"])))
        if ov.get("hidden") is not None:
            hidden[slot] = bool(ov["hidden"])
        if ov.get("team") is not None:
            tm_i = max(0, min(8, int(ov["team"])))
            team[slot] = tm_i
            if tm_i > 0 and ov.get("top_color") is None:
                tc = TEAM_COLORS[(tm_i - 1) % len(TEAM_COLORS)]
                top[slot] = [float(tc[0]), float(tc[1]), float(tc[2]), 1.0]
        if ov.get("top_color") is not None and len(ov["top_color"]) >= 3:
            c = ov["top_color"]
            top[slot] = [float(c[0]), float(c[1]), float(c[2]), float(c[3]) if len(c) >= 4 else 1.0]

    # Resolve bank offsets, pose counts, rates, rest rates, and scale-adjusted strides after overrides
    bank_off = np.empty(n, dtype=np.int32)
    poses_cnt = np.empty(n, dtype=np.int32)
    rest_bank = np.empty(n, dtype=np.int32)
    rest_poses = np.empty(n, dtype=np.int32)
    rest_rate = np.empty(n, dtype=np.float32)
    rate = np.empty(n, dtype=np.float32)
    stride = np.empty(n, dtype=np.float32)
    clip_idx = np.empty(n, dtype=np.int32)

    for i in range(n):
        ai = int(actor_idx[i])
        cname = accent_clip if bool(use_accent[i]) else primary_clip
        e = entry_map.get((ai, cname)) or entry_map[(ai, clips[0])]
        re = entry_map.get((ai, rest_clip)) or e
        bank_off[i] = int(e["bank_offset"])
        poses_cnt[i] = int(e["poses"])
        rest_bank[i] = int(re["bank_offset"])
        rest_poses[i] = int(re["poses"])
        rate[i] = float(e["rate_hz"]) * float(rate_jitter[i])
        rest_rate[i] = float(re["rate_hz"]) * float(rate_jitter[i])
        # Stride scales linearly with agent height scale so scaled agents never slide feet!
        stride[i] = float(e["stride_m"]) * float(scale[i])
        clip_idx[i] = int(clip_to_idx.get(cname, 0))

    return {
        "slot": np.arange(n, dtype=np.int32),
        "actor_idx": actor_idx,
        "clip_idx": clip_idx,
        "bank": bank_off,
        "poses": poses_cnt,
        "rest_bank": rest_bank,
        "rest_poses": rest_poses,
        "rest_rate": rest_rate,
        "phase": phase,
        "rate": rate,
        "stride": stride,
        "rot": rot_delta,
        "scale": scale,
        "hidden": hidden,
        "thin": thin_val,
        "team": team,
        "seed": seed_attr,
        "skin": skin,
        "top": top,
        "bottom": bottom,
        "active_overrides": active_overrides,
        "dormant_overrides": dormant_overrides,
    }


def populate_host_mesh(host_obj, layout, look_attrs, bank_meta):
    """Write ``N`` loose vertices and all ``angelo_crowd_*`` + built-in ``id`` attributes onto ``host_obj``."""
    me = host_obj.data
    positions = np.ascontiguousarray(layout["positions"], dtype=np.float32).reshape((-1, 3))
    n = len(positions)
    me.clear_geometry()
    if n > 0:
        me.vertices.add(n)
        me.vertices.foreach_set("co", positions.ravel())
    me.update()

    if n > 0:
        _set_point_attr(me, "id", "INT", layout["ids"])
        _set_point_attr(me, ATTR_SLOT, "INT", look_attrs["slot"])
        _set_point_attr(me, ATTR_LANE, "INT", layout["lane"])
        lane_cyc = layout.get("lane_cyclic")
        if lane_cyc is None:
            lane_cyc = np.ones(n, dtype=bool)
        _set_point_attr(me, ATTR_LANE_CYCLIC, "BOOLEAN", lane_cyc)
        _set_point_attr(me, ATTR_U0, "FLOAT", layout["u0"])
        _set_point_attr(me, ATTR_LATERAL, "FLOAT", layout["lateral"])
        _set_point_attr(me, ATTR_PACE, "FLOAT", layout["pace"])
        _set_point_attr(me, ATTR_YAW, "FLOAT", layout["yaws"])
        _set_point_attr(me, ATTR_FACE, "FLOAT", layout["face"])

        _set_point_attr(me, ATTR_ACTOR_IDX, "INT", look_attrs["actor_idx"])
        _set_point_attr(me, ATTR_CLIP_IDX, "INT", look_attrs["clip_idx"])
        _set_point_attr(me, ATTR_BANK, "INT", look_attrs["bank"])
        _set_point_attr(me, ATTR_POSES, "INT", look_attrs["poses"])
        _set_point_attr(me, ATTR_REST_BANK, "INT", look_attrs["rest_bank"])
        _set_point_attr(me, ATTR_REST_POSES, "INT", look_attrs["rest_poses"])
        _set_point_attr(me, ATTR_REST_RATE, "FLOAT", look_attrs["rest_rate"])
        _set_point_attr(me, ATTR_PHASE, "FLOAT", look_attrs["phase"])
        _set_point_attr(me, ATTR_RATE, "FLOAT", look_attrs["rate"])
        _set_point_attr(me, ATTR_STRIDE, "FLOAT", look_attrs["stride"])
        _set_point_attr(me, ATTR_ROT, "FLOAT_VECTOR", look_attrs["rot"])
        _set_point_attr(me, ATTR_SCALE, "FLOAT", look_attrs["scale"])
        _set_point_attr(me, ATTR_HIDDEN, "BOOLEAN", look_attrs["hidden"])
        _set_point_attr(me, ATTR_THIN, "FLOAT", look_attrs["thin"])
        _set_point_attr(me, ATTR_TEAM, "INT", look_attrs["team"])
        _set_point_attr(me, ATTR_SEED, "INT", look_attrs["seed"])
        _set_point_attr(me, ATTR_SKIN, "FLOAT_COLOR", look_attrs["skin"])
        _set_point_attr(me, ATTR_TOP, "FLOAT_COLOR", look_attrs["top"])
        _set_point_attr(me, ATTR_BOTTOM, "FLOAT_COLOR", look_attrs["bottom"])

    host_obj[CROWD_MAX_POSE_VERTS_PROP] = int(bank_meta.get("max_pose_verts", 512))
    me.update()


def update_look_attributes_only(host_obj, ids, look_attrs, bank_meta=None):
    """Fast LOOK-only update: rewrite color/gait/override attributes without rebuilding layout or simulation."""
    me = host_obj.data
    if len(me.vertices) != len(ids):
        return False
    _set_point_attr(me, ATTR_ACTOR_IDX, "INT", look_attrs["actor_idx"])
    _set_point_attr(me, ATTR_CLIP_IDX, "INT", look_attrs["clip_idx"])
    _set_point_attr(me, ATTR_BANK, "INT", look_attrs["bank"])
    _set_point_attr(me, ATTR_POSES, "INT", look_attrs["poses"])
    _set_point_attr(me, ATTR_REST_BANK, "INT", look_attrs["rest_bank"])
    _set_point_attr(me, ATTR_REST_POSES, "INT", look_attrs["rest_poses"])
    _set_point_attr(me, ATTR_REST_RATE, "FLOAT", look_attrs["rest_rate"])
    _set_point_attr(me, ATTR_PHASE, "FLOAT", look_attrs["phase"])
    _set_point_attr(me, ATTR_RATE, "FLOAT", look_attrs["rate"])
    _set_point_attr(me, ATTR_STRIDE, "FLOAT", look_attrs["stride"])
    _set_point_attr(me, ATTR_ROT, "FLOAT_VECTOR", look_attrs["rot"])
    _set_point_attr(me, ATTR_SCALE, "FLOAT", look_attrs["scale"])
    _set_point_attr(me, ATTR_HIDDEN, "BOOLEAN", look_attrs["hidden"])
    _set_point_attr(me, ATTR_THIN, "FLOAT", look_attrs["thin"])
    _set_point_attr(me, ATTR_TEAM, "INT", look_attrs["team"])
    _set_point_attr(me, ATTR_SEED, "INT", look_attrs["seed"])
    _set_point_attr(me, ATTR_SKIN, "FLOAT_COLOR", look_attrs["skin"])
    _set_point_attr(me, ATTR_TOP, "FLOAT_COLOR", look_attrs["top"])
    _set_point_attr(me, ATTR_BOTTOM, "FLOAT_COLOR", look_attrs["bottom"])
    if bank_meta is not None:
        host_obj[CROWD_MAX_POSE_VERTS_PROP] = int(bank_meta.get("max_pose_verts", 512))
    me.update()
    return True


def build_trajectory_object(name, traj_pos, traj_yaw, traj_dist, traj_rest, existing_obj=None):
    """Build or update an unlinked flat trajectory Mesh (`F * N` loose vertices) sampled via GN Sample Index."""
    import bpy

    n_f, n_a, _ = traj_pos.shape
    total = n_f * n_a
    flat_pos = np.ascontiguousarray(traj_pos.reshape((total, 3)), dtype=np.float32)
    flat_yaw = np.ascontiguousarray(traj_yaw.reshape((total,)), dtype=np.float32)
    flat_dist = np.ascontiguousarray(traj_dist.reshape((total,)), dtype=np.float32)
    flat_rest = np.ascontiguousarray(traj_rest.reshape((total,)), dtype=np.float32)

    if existing_obj is not None and existing_obj.type == "MESH":
        me = existing_obj.data
        ob = existing_obj
    else:
        me = bpy.data.meshes.new(name)
        ob = bpy.data.objects.new(name, me)
        ob["angelo_crowd_internal"] = "TRAJECTORY"
    me.clear_geometry()
    if total > 0:
        me.vertices.add(total)
        me.vertices.foreach_set("co", flat_pos.ravel())
        _set_point_attr(me, ATTR_TYAW, "FLOAT", flat_yaw)
        _set_point_attr(me, ATTR_TDIST, "FLOAT", flat_dist)
        _set_point_attr(me, ATTR_TREST, "FLOAT", flat_rest)
    me.update()
    return ob


def build_owned_path_curve(name, lanes, existing_obj=None):
    """Build or update an unlinked multi-spline Curve datablock holding owned sidewalk/path lanes."""
    import bpy

    if existing_obj is not None and existing_obj.type == "CURVE":
        cu = existing_obj.data
        cu.splines.clear()
        ob = existing_obj
    else:
        cu = bpy.data.curves.new(name, type="CURVE")
        cu.dimensions = "3D"
        ob = bpy.data.objects.new(name, cu)
        ob["angelo_crowd_internal"] = "PATH"

    for ln in lanes:
        pts = ln["points"]
        if len(pts) < 2:
            continue
        sp = cu.splines.new("POLY")
        sp.points.add(len(pts) - 1)
        for i, p in enumerate(pts):
            sp.points[i].co = (float(p[0]), float(p[1]), float(p[2]), 1.0)
        sp.use_cyclic_u = bool(ln.get("cyclic", False))
    return ob


def read_host_ids(host_obj):
    me = host_obj.data
    n = len(me.vertices)
    if n == 0:
        return np.zeros(0, dtype=np.int32)
    attr = me.attributes.get("id")
    if attr is None:
        return np.arange(n, dtype=np.int32)
    out = np.empty(n, dtype=np.int32)
    attr.data.foreach_get("value", out)
    return out


def pick_agent_at_location(host_obj, location_xyz, depsgraph, max_distance=1.5):
    """Find the closest evaluated instance on ``host_obj`` to ``location_xyz`` within ``max_distance``."""
    from mathutils import Vector

    target = Vector((float(location_xyz[0]), float(location_xyz[1]), float(location_xyz[2])))
    eval_obj = host_obj.evaluated_get(depsgraph)
    best_id = None
    best_dist = float(max_distance)

    # Read evaluated instance transforms and match back to host IDs cleanly
    ids = read_host_ids(host_obj)
    id_set = set(int(v) for v in ids)
    eval_pts = []
    for inst in depsgraph.object_instances:
        if inst.is_instance and inst.parent == eval_obj:
            pos = inst.matrix_world.translation
            d = (pos - target).length
            if d <= best_dist:
                pid = int(inst.persistent_id[0]) if len(inst.persistent_id) > 0 else -1
                eval_pts.append((d, pid, pos))
    if eval_pts:
        eval_pts.sort(key=lambda t: t[0])
        # persistent_id[0] matches the point id in Blender 5.3 Instance on Points!
        for d, pid, _pos in eval_pts:
            if pid in id_set:
                return int(pid), float(d)

    # Fallback: match against host vertex world positions (exact for static/formation modes)
    mw = host_obj.matrix_world
    me = host_obj.data
    for i, v in enumerate(me.vertices):
        d = (mw @ v.co - target).length
        if d <= best_dist and i < len(ids):
            best_dist = d
            best_id = int(ids[i])
    return best_id, (float(best_dist) if best_id is not None else None)
