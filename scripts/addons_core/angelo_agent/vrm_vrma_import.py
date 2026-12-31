# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native VRM Animation 1.0 (``.vrma`` / ``VRMC_vrm_animation``) parser, retargeting math, and transactional importer.

Pure-Python parser and VRMC_vrm_animation 1.0 normalized-pose retargeting math are ``NO_NUMPY_OK`` and
run without Blender for fast host verification. The Blender importer writes keys transactionally into
Blender 5.3 layered Actions / ChannelBags without destroying existing Actions on unmatched or failed clips.
"""

from __future__ import annotations

import math
from pathlib import Path

from . import vrm_coords
from .vrm_glb_io import parse_glb, read_accessor_floats
from .vrm_math import compute_world_matrices, decompose_mat4, mat3_to_quat, node_local_mat4, quat_to_mat3
from .vrm_spec import HUMANOID_PARENT
from .vrm_vrma import VRMA_EXCLUDED_BONES

_MAT3_IDENT = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))

# Exact glTF (+X left, +Y up, +Z forward) -> Blender (-Y forward, +Z up, +X left):
# (gx, gy, gz) -> (gx, -gz, gy), det = +1.
_GLTF_TO_BLENDER_NEG_Y = (
    (1.0, 0.0, 0.0),
    (0.0, 0.0, -1.0),
    (0.0, 1.0, 0.0),
)
# Target facing +Y (180 deg around Blender Z): (gx, gy, gz) -> (-gx, gz, gy), det = +1.
_GLTF_TO_BLENDER_POS_Y = (
    (-1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0),
    (0.0, 1.0, 0.0),
)


def _m3_mul(a, b):
    return [
        [a[r][0] * b[0][c] + a[r][1] * b[1][c] + a[r][2] * b[2][c] for c in range(3)]
        for r in range(3)
    ]


def _m3_transpose(m):
    return [[m[c][r] for c in range(3)] for r in range(3)]


def _m3_vec(m, v):
    x, y, z = float(v[0]), float(v[1]), float(v[2])
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z,
        m[1][0] * x + m[1][1] * y + m[1][2] * z,
        m[2][0] * x + m[2][1] * y + m[2][2] * z,
    )


def _normalize_quat_xyzw(q):
    x, y, z, w = float(q[0]), float(q[1]), float(q[2]), float(q[3])
    n = math.sqrt(x * x + y * y + z * z + w * w)
    if n < 1e-12:
        return (0.0, 0.0, 0.0, 1.0)
    return (x / n, y / n, z / n, w / n)


def _rot3_from_mat4(m):
    """Extract pure orthonormal 3x3 rotation matrix from a 4x4 transform."""
    _, q_xyzw, _ = decompose_mat4(m)
    return quat_to_mat3(q_xyzw)


def _lin3_from_mat4(m):
    """Extract the complete 3x3 linear submatrix (rotation + scale/shear) from a 4x4 transform."""
    return [
        [float(m[0][0]), float(m[0][1]), float(m[0][2])],
        [float(m[1][0]), float(m[1][1]), float(m[1][2])],
        [float(m[2][0]), float(m[2][1]), float(m[2][2])],
    ]


def compute_vrma_normalized_rotation(parent_rest_rot_gltf, local_anim_quat_xyzw, node_rest_rot_gltf):
    """Compute canonical VRMC_vrm_animation 1.0 normalized rotation ``R_parent_rest * R_local * R_node_rest^T``."""
    r_loc = quat_to_mat3(_normalize_quat_xyzw(local_anim_quat_xyzw))
    return _m3_mul(_m3_mul(parent_rest_rot_gltf, r_loc), _m3_transpose(node_rest_rot_gltf))


def gltf_rot_to_blender_rot(rot_gltf, *, target_facing_plus_y=False, basis_local=None):
    """Convert a 3x3 rotation matrix from VRM 1.0 glTF space (+Z fwd, +Y up) to Blender armature space."""
    c_mat = basis_local if basis_local is not None else (
        _GLTF_TO_BLENDER_POS_Y if target_facing_plus_y else _GLTF_TO_BLENDER_NEG_Y
    )
    return _m3_mul(_m3_mul(c_mat, rot_gltf), _m3_transpose(c_mat))


def gltf_vec_to_blender_vec(vec_gltf, *, target_facing_plus_y=False, basis_local=None):
    """Convert a 3D vector from VRM 1.0 glTF space (+Z fwd, +Y up) to Blender armature space."""
    c_mat = basis_local if basis_local is not None else (
        _GLTF_TO_BLENDER_POS_Y if target_facing_plus_y else _GLTF_TO_BLENDER_NEG_Y
    )
    return _m3_vec(c_mat, vec_gltf)


def target_bone_basis_quat_wxyz(norm_rot_bl, target_bone_rest_rot_3x3):
    """Convert a Blender-space canonical delta rotation to ``pb.rotation_quaternion`` ``(w, x, y, z)``.

    Satisfies ``R_rest * R_basis * R_rest^T = norm_rot_bl`` so arbitrary target bone rolls and rest
    orientations reproduce the exact armature-space pose change.
    """
    r_basis = _m3_mul(_m3_mul(_m3_transpose(target_bone_rest_rot_3x3), norm_rot_bl), target_bone_rest_rot_3x3)
    qx, qy, qz, qw = mat3_to_quat(r_basis)
    return (float(qw), float(qx), float(qy), float(qz))


def target_hips_basis_loc(
    hips_local_pos_gltf,
    hips_rest_local_pos_gltf,
    hips_parent_rest_lin_gltf,
    target_hips_rest_rot_3x3,
    *,
    height_scale=1.0,
    target_facing_plus_y=False,
    basis_local=None,
):
    """Convert a VRMA hips local translation keyframe into Blender ``pb.location`` in the hips bone's rest frame.

    ``hips_parent_rest_lin_gltf`` MUST be the full 3x3 linear submatrix (including parent scale) so
    scaled source rigs (e.g. cm-space ``0.01`` parent) produce exact meter displacements.
    """
    delta_local = (
        float(hips_local_pos_gltf[0]) - float(hips_rest_local_pos_gltf[0]),
        float(hips_local_pos_gltf[1]) - float(hips_rest_local_pos_gltf[1]),
        float(hips_local_pos_gltf[2]) - float(hips_rest_local_pos_gltf[2]),
    )
    delta_gltf_world = _m3_vec(hips_parent_rest_lin_gltf, delta_local)
    bx, by, bz = gltf_vec_to_blender_vec(
        delta_gltf_world, target_facing_plus_y=target_facing_plus_y, basis_local=basis_local,
    )
    s = float(height_scale)
    delta_bl = (bx * s, by * s, bz * s)
    return _m3_vec(_m3_transpose(target_hips_rest_rot_3x3), delta_bl)


def ensure_quat_continuity(quats_wxyz):
    """Flip quaternion signs across consecutive keys so interpolation always takes the shortest arc."""
    out = []
    prev = None
    for q in quats_wxyz:
        qw, qx, qy, qz = float(q[0]), float(q[1]), float(q[2]), float(q[3])
        if prev is not None and (qw * prev[0] + qx * prev[1] + qy * prev[2] + qz * prev[3]) < 0.0:
            qw, qx, qy, qz = -qw, -qx, -qy, -qz
        cur = (qw, qx, qy, qz)
        out.append(cur)
        prev = cur
    return out


def _slerp_xyzw(q0, q1, u):
    x0, y0, z0, w0 = _normalize_quat_xyzw(q0)
    x1, y1, z1, w1 = _normalize_quat_xyzw(q1)
    dot = x0 * x1 + y0 * y1 + z0 * z1 + w0 * w1
    if dot < 0.0:
        x1, y1, z1, w1, dot = -x1, -y1, -z1, -w1, -dot
    if dot > 0.9995:
        return _normalize_quat_xyzw((
            x0 + u * (x1 - x0), y0 + u * (y1 - y0), z0 + u * (z1 - z0), w0 + u * (w1 - w0),
        ))
    theta = math.acos(max(-1.0, min(1.0, dot)))
    sin_t = math.sin(theta)
    a = math.sin((1.0 - u) * theta) / sin_t
    b = math.sin(u * theta) / sin_t
    return _normalize_quat_xyzw((a * x0 + b * x1, a * y0 + b * y1, a * z0 + b * z1, a * w0 + b * w1))


def evaluate_sampler_track(times, raw_vals, interp, t_query, *, is_quat=False):
    """Evaluate a validated glTF ``LINEAR``, ``STEP``, or ``CUBICSPLINE`` sampler at arbitrary time ``t_query``."""
    n = len(times)
    if n == 0:
        return (0.0, 0.0, 0.0, 1.0) if is_quat else (0.0, 0.0, 0.0)
    interp = str(interp or "LINEAR").upper()
    if n == 1 or t_query <= times[0]:
        v = raw_vals[1] if interp == "CUBICSPLINE" else raw_vals[0]
        return _normalize_quat_xyzw(v) if is_quat else tuple(float(c) for c in v)
    if t_query >= times[-1]:
        v = raw_vals[3 * (n - 1) + 1] if interp == "CUBICSPLINE" else raw_vals[n - 1]
        return _normalize_quat_xyzw(v) if is_quat else tuple(float(c) for c in v)

    # Binary search for interval [times[lo], times[lo+1]].
    lo, hi = 0, n - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if times[mid] <= t_query:
            lo = mid
        else:
            hi = mid
    t0, t1 = times[lo], times[lo + 1]
    dt = t1 - t0
    if dt <= 1e-12 or interp == "STEP":
        v = raw_vals[3 * lo + 1] if interp == "CUBICSPLINE" else raw_vals[lo]
        return _normalize_quat_xyzw(v) if is_quat else tuple(float(c) for c in v)
    s = (t_query - t0) / dt

    if interp == "CUBICSPLINE":
        v0 = raw_vals[3 * lo + 1]
        b0 = raw_vals[3 * lo + 2]  # out-tangent of key lo
        a1 = raw_vals[3 * (lo + 1) + 0]  # in-tangent of key lo+1
        v1 = raw_vals[3 * (lo + 1) + 1]
        s2 = s * s
        s3 = s2 * s
        h00 = 2.0 * s3 - 3.0 * s2 + 1.0
        h10 = s3 - 2.0 * s2 + s
        h01 = -2.0 * s3 + 3.0 * s2
        h11 = s3 - s2
        res = tuple(
            h00 * float(v0[c]) + dt * h10 * float(b0[c]) + h01 * float(v1[c]) + dt * h11 * float(a1[c])
            for c in range(len(v0))
        )
        return _normalize_quat_xyzw(res) if is_quat else res

    # LINEAR (spherical SLERP for quaternions per glTF 2.0 spec).
    v0, v1 = raw_vals[lo], raw_vals[lo + 1]
    if is_quat:
        return _slerp_xyzw(v0, v1, s)
    return tuple(float(v0[c]) + s * (float(v1[c]) - float(v0[c])) for c in range(len(v0)))


def _sample_values(rows, count, interpolation):
    """Extract strictly validated per-keyframe value tuples for ``LINEAR``, ``STEP``, or ``CUBICSPLINE``."""
    interp = str(interpolation or "LINEAR").upper()
    if interp == "CUBICSPLINE":
        if len(rows) != 3 * count:
            raise ValueError(f"CUBICSPLINE sampler expected {3 * count} output rows for {count} timestamps, got {len(rows)}.")
        return [rows[3 * k + 1] for k in range(count)]
    if len(rows) != count:
        raise ValueError(f"{interp} sampler expected {count} output rows for {count} timestamps, got {len(rows)}.")
    return list(rows)


def _needs_dense_resample(times, raw_vals, interp, *, is_quat=False):
    """Return True if a track needs adaptive dense resampling (non-zero CUBICSPLINE tangents or wide quaternion arcs)."""
    if len(times) < 2:
        return False
    interp_u = str(interp or "LINEAR").upper()
    if interp_u == "CUBICSPLINE":
        for k in range(len(times)):
            in_t, out_t = raw_vals[3 * k], raw_vals[3 * k + 2]
            if any(abs(float(c)) > 1e-6 for c in in_t) or any(abs(float(c)) > 1e-6 for c in out_t):
                return True
    if is_quat and interp_u != "STEP":
        vals = [raw_vals[3 * k + 1] for k in range(len(times))] if interp_u == "CUBICSPLINE" else raw_vals
        for k in range(len(times) - 1):
            q0 = _normalize_quat_xyzw(vals[k])
            q1 = _normalize_quat_xyzw(vals[k + 1])
            dot = abs(q0[0] * q1[0] + q0[1] * q1[1] + q0[2] * q1[2] + q0[3] * q1[3])
            # Component-wise linear F-Curve deviates noticeably above ~25 deg across multi-frame spans.
            if dot < 0.976 and (times[k + 1] - times[k]) > 0.045:
                return True
    return False


def _dense_sample_times(times, fps):
    """Build sorted sample timestamps preserving every original keyframe and filling spans at scene ``fps``."""
    if len(times) < 2:
        return list(times)
    step = 1.0 / max(24.0, float(fps))
    out = [float(times[0])]
    for i in range(len(times) - 1):
        t0, t1 = float(times[i]), float(times[i + 1])
        dt = t1 - t0
        if dt > step * 1.25:
            n_sub = max(2, int(math.ceil(dt / step)))
            for s in range(1, n_sub):
                out.append(t0 + dt * (s / n_sub))
        if t1 > out[-1] + 1e-7:
            out.append(t1)
    return out


def parse_vrma_bytes(glb_bytes):
    """Strictly parse a ``.vrma`` (``VRMC_vrm_animation`` 1.0) GLB into structured rest poses and animation tracks."""
    doc, bin_data = parse_glb(glb_bytes)
    exts = doc.get("extensions") or {}
    vrma = exts.get("VRMC_vrm_animation")
    if not isinstance(vrma, dict):
        raise ValueError("File does not contain a VRMC_vrm_animation extension.")
    if str(vrma.get("specVersion") or "") != "1.0":
        raise ValueError(f"Unsupported VRMC_vrm_animation specVersion: {vrma.get('specVersion')!r}")

    nodes = doc.get("nodes") or []
    world_mats, parent_of = compute_world_matrices(doc)

    node_world_rot = {}
    node_parent_rot = {}
    node_parent_lin = {}
    node_rest_local_t = {}
    for idx, nd in enumerate(nodes):
        node_world_rot[idx] = _rot3_from_mat4(world_mats[idx])
        if "matrix" in nd:
            t_loc, _, _ = decompose_mat4(node_local_mat4(nd))
            node_rest_local_t[idx] = (float(t_loc[0]), float(t_loc[1]), float(t_loc[2]))
        else:
            t_raw = nd.get("translation") or (0.0, 0.0, 0.0)
            node_rest_local_t[idx] = (float(t_raw[0]), float(t_raw[1]), float(t_raw[2]))
    for idx in range(len(nodes)):
        pi = parent_of[idx]
        if 0 <= pi < len(nodes):
            node_parent_rot[idx] = node_world_rot[pi]
            node_parent_lin[idx] = _lin3_from_mat4(world_mats[pi])
        else:
            node_parent_rot[idx] = _MAT3_IDENT
            node_parent_lin[idx] = _MAT3_IDENT

    human_bones = {}
    node_to_bone = {}
    hb_raw = (vrma.get("humanoid") or {}).get("humanBones") or {}
    for bname, rec in hb_raw.items():
        if bname in VRMA_EXCLUDED_BONES or bname not in HUMANOID_PARENT:
            continue
        ni = (rec or {}).get("node")
        if isinstance(ni, int) and 0 <= ni < len(nodes):
            human_bones[str(bname)] = ni
            node_to_bone[ni] = str(bname)

    expressions = {}
    node_to_expr = {}
    expr_raw = vrma.get("expressions") or {}
    for group_key in ("preset", "custom"):
        for ename, rec in (expr_raw.get(group_key) or {}).items():
            ni = (rec or {}).get("node")
            if isinstance(ni, int) and 0 <= ni < len(nodes):
                expressions[str(ename)] = ni
                node_to_expr[ni] = str(ename)

    look_at_node = (vrma.get("lookAt") or {}).get("node")
    if not (isinstance(look_at_node, int) and 0 <= look_at_node < len(nodes)):
        look_at_node = None

    hips_ni = human_bones.get("hips")
    hips_rest_height = float(world_mats[hips_ni][1][3]) if hips_ni is not None else 0.0

    animations = []
    for ai, anim in enumerate(doc.get("animations") or ()):
        samplers = anim.get("samplers") or []
        bone_tracks = {}
        expr_tracks = {}
        look_at_track = None
        max_time = 0.0

        for ch in anim.get("channels") or ():
            tgt = ch.get("target") or {}
            ni, path = tgt.get("node"), tgt.get("path")
            si = ch.get("sampler")
            if not (isinstance(ni, int) and isinstance(si, int) and 0 <= si < len(samplers)):
                continue
            samp = samplers[si]
            in_acc, out_acc = samp.get("input"), samp.get("output")
            if not (isinstance(in_acc, int) and isinstance(out_acc, int)):
                continue
            interp = str(samp.get("interpolation") or "LINEAR").upper()
            if interp not in ("LINEAR", "STEP", "CUBICSPLINE"):
                raise ValueError(f"Unsupported glTF interpolation mode: {interp!r}")
            in_rows = read_accessor_floats(doc, bin_data, in_acc)
            if not in_rows:
                continue
            times = [float(r[0]) for r in in_rows]
            if any(not math.isfinite(t) for t in times):
                raise ValueError("VRMA animation sampler contains non-finite timestamps.")
            for k in range(len(times) - 1):
                if times[k + 1] < times[k] - 1e-7:
                    raise ValueError(f"VRMA animation timestamps are not monotonic at index {k}: {times[k]} -> {times[k + 1]}.")
            raw_vals = read_accessor_floats(doc, bin_data, out_acc)
            vals = _sample_values(raw_vals, len(times), interp)
            if any(any(not math.isfinite(c) for c in row) for row in raw_vals):
                raise ValueError("VRMA animation sampler contains non-finite values.")
            if times[-1] > max_time:
                max_time = times[-1]

            if ni in node_to_bone:
                bname = node_to_bone[ni]
                if path == "rotation":
                    if len(vals[0]) != 4:
                        raise ValueError(f"VRMA rotation track on '{bname}' must be VEC4.")
                    bt = bone_tracks.setdefault(bname, {})
                    bt["rotation"] = list(zip(times, vals))
                    bt["rotation_times"] = times
                    bt["rotation_raw"] = raw_vals
                    bt["rotation_interpolation"] = interp
                elif path == "translation" and bname == "hips":
                    if len(vals[0]) != 3:
                        raise ValueError("VRMA hips translation track must be VEC3.")
                    bt = bone_tracks.setdefault(bname, {})
                    bt["translation"] = list(zip(times, vals))
                    bt["translation_times"] = times
                    bt["translation_raw"] = raw_vals
                    bt["translation_interpolation"] = interp
            elif ni in node_to_expr and path == "translation":
                if len(vals[0]) != 3:
                    raise ValueError(f"VRMA expression track on '{node_to_expr[ni]}' must be VEC3.")
                ename = node_to_expr[ni]
                expr_tracks[ename] = {
                    "keys": [(t, max(0.0, min(1.0, float(v[0])))) for t, v in zip(times, vals)],
                    "times": times,
                    "raw": raw_vals,
                    "interpolation": interp,
                }
            elif look_at_node is not None and ni == look_at_node and path == "rotation":
                # Per VRMC_vrm_animation 1.0 spec, lookAt uses node local quaternion rotation!
                if len(vals[0]) != 4:
                    raise ValueError("VRMA lookAt rotation track must be VEC4.")
                look_at_track = {
                    "keys": list(zip(times, vals)),
                    "times": times,
                    "raw": raw_vals,
                    "interpolation": interp,
                }

        animations.append({
            "name": str(anim.get("name") or f"VRMA_{ai}"),
            "duration_s": max_time,
            "bone_tracks": bone_tracks,
            "expression_tracks": expr_tracks,
            "look_at_track": look_at_track,
        })

    if not animations:
        raise ValueError("VRMA file contains no animations.")

    return {
        "spec_version": "1.0",
        "human_bones": human_bones,
        "expressions": expressions,
        "look_at_node": look_at_node,
        "node_world_rot": node_world_rot,
        "node_parent_rot": node_parent_rot,
        "node_parent_lin": node_parent_lin,
        "node_rest_local_t": node_rest_local_t,
        "hips_rest_height": hips_rest_height,
        "animations": animations,
    }


def _create_unattached_channelbag_action(owner_name, action_name, id_type):
    """Build a Blender 5.3 layered Action + Slot + ChannelBag WITHOUT mutating ``owner.animation_data``."""
    import bpy

    action = bpy.data.actions.new(name=action_name)
    slot = action.slots.new(id_type=id_type, name=owner_name)
    layer = action.layers.new("Layer")
    strip = layer.strips.new(type="KEYFRAME")
    bag = strip.channelbag(slot, ensure=True)
    return action, slot, bag


def _commit_action_to_owner(owner, action, slot, *, action_mode="STASH"):
    """Bind ``(action, slot)`` to ``owner`` honoring ``STASH``, ``REPLACE``, or ``NEW_LAYER`` semantics."""
    ad = owner.animation_data or owner.animation_data_create()
    mode = str(action_mode or "STASH").upper()
    if mode == "STASH" and ad.action is not None and ad.action != action:
        prev_act = ad.action
        try:
            track = ad.nla_tracks.new()
            track.name = f"Stashed_{prev_act.name[:32]}"
            start_f = int(round(prev_act.frame_range[0])) if prev_act.frame_range else 1
            strip = track.strips.new(prev_act.name, start_f, prev_act)
            if getattr(ad, "action_slot", None) is not None and hasattr(strip, "action_slot"):
                strip.action_slot = ad.action_slot
            track.mute = True
        except Exception:
            prev_act.use_fake_user = True
    ad.action = action
    ad.action_slot = slot


def _write_fcurve(bag, data_path, index, frame_values, interp="LINEAR"):
    if not frame_values:
        return None
    fc = bag.fcurves.new(data_path=data_path, index=int(index))
    fc.keyframe_points.add(len(frame_values))
    kp_interp = "CONSTANT" if str(interp).upper() == "STEP" else "LINEAR"
    for i, (frame, val) in enumerate(frame_values):
        kp = fc.keyframe_points[i]
        kp.co = (float(frame), float(val))
        kp.interpolation = kp_interp
    fc.update()
    return fc


def _armature_shape_key_meshes(arm):
    import bpy

    out = []
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.data is None or obj.data.shape_keys is None:
            continue
        if obj.parent == arm or any(m.type == "ARMATURE" and getattr(m, "object", None) == arm for m in obj.modifiers):
            out.append(obj)
    return out


def _resolve_expression_binds(arm, expr_name, meshes):
    """Resolve ``expr_name`` to list of ``(mesh_obj, shape_key_name, weight)`` via ``angelo_vrm`` or direct name match."""
    binds = []
    by_name = {m.name: m for m in meshes}
    cfg = getattr(arm.data, "angelo_vrm", None)
    if cfg is not None:
        for ex in cfg.expressions:
            if ex.name.lower() == expr_name.lower():
                for b in ex.binds:
                    m = by_name.get(b.mesh_name)
                    if m is not None and b.shape_key in m.data.shape_keys.key_blocks:
                        binds.append((m, b.shape_key, float(b.weight)))
                if binds:
                    return binds
    target_l = expr_name.lower()
    for m in meshes:
        for kb in m.data.shape_keys.key_blocks[1:]:
            if kb.name.lower() == target_l:
                binds.append((m, kb.name, 1.0))
    return binds


def _unmapped_ancestor_chain(vrm_bone, target_humanoid, anim_bone_tracks):
    """Return ordered list [highest_unmapped_anc, ..., immediate_unmapped_parent] between target's parent and ``vrm_bone``."""
    skipped = []
    cur = HUMANOID_PARENT.get(vrm_bone)
    while cur is not None:
        if target_humanoid.get(cur):
            break
        if cur in anim_bone_tracks and anim_bone_tracks[cur].get("rotation"):
            skipped.append(cur)
        cur = HUMANOID_PARENT.get(cur)
    skipped.reverse()
    return skipped


def import_vrma_file(
    filepath,
    context=None,
    *,
    armature=None,
    action_name=None,
    frame_start=1,
    create_armature_if_missing=True,
    apply_expressions=True,
    apply_look_at=True,
    update_frame_range=True,
    animation_index=0,
    action_mode="STASH",
):
    """Transactionally import a ``.vrma`` (VRM Animation 1.0) clip and retarget it onto ``armature``."""
    import bpy
    from . import v300_path_guard, vrm_gather, vrm_humanoid

    ctx = context or bpy.context
    p = v300_path_guard.require_read_path(filepath)
    if not p.is_file():
        raise FileNotFoundError(f"VRMA file not found: {p.name}")
    parsed = parse_vrma_bytes(p.read_bytes())

    idx = max(0, min(len(parsed["animations"]) - 1, int(animation_index)))
    anim = parsed["animations"][idx]

    arm = armature or vrm_gather.find_target_armature(ctx)
    created_armature = False
    if arm is None:
        if not create_armature_if_missing:
            raise ValueError("No humanoid armature found in the scene to apply VRMA animation.")
        res_arm = vrm_humanoid.create_vrm_humanoid_armature(ctx, name=f"{p.stem}_Armature")
        arm = res_arm["armature"]
        created_armature = True

    def _cleanup_created_armature():
        if not created_armature or arm is None:
            return
        arm_d = arm.data
        try:
            bpy.data.objects.remove(arm, do_unlink=True)
        except Exception:
            pass
        if arm_d is not None:
            try:
                bpy.data.armatures.remove(arm_d, do_unlink=True)
            except Exception:
                pass

    try:
        arm, target_humanoid, _facing_y_world = vrm_gather.gather_vrm_humanoid(ctx, armature=arm, auto_map=True)
        if not target_humanoid and not anim["expression_tracks"] and not anim["look_at_track"]:
            raise ValueError(f"Armature '{arm.name}' has no mapped VRM humanoid bones.")

        # Compute armature-local canonical basis (immune to Object Mode rotation & handles Mixamo rot_x=90/scale=0.01!).
        basis_local = vrm_coords.infer_armature_local_basis(arm, humanoid=target_humanoid)
        up_local = (basis_local[0][1], basis_local[1][1], basis_local[2][1])

        scene = ctx.scene
        fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
        f0 = float(frame_start)

        # Project hips rest position onto armature-local up axis (works for Z-up AND Mixamo Y-up cm rigs!).
        hips_bname = target_humanoid.get("hips")
        target_hips_h = 0.0
        if hips_bname and hips_bname in arm.data.bones:
            hb = arm.data.bones[hips_bname]
            target_hips_h = abs(
                float(hb.head_local.x) * up_local[0]
                + float(hb.head_local.y) * up_local[1]
                + float(hb.head_local.z) * up_local[2]
            )
        src_hips_h = abs(float(parsed.get("hips_rest_height") or 0.0))
        height_scale = (target_hips_h / src_hips_h) if (src_hips_h > 1e-4 and target_hips_h > 1e-4) else 1.0

        # PHASE A: Resolve all writable bone, lookAt, and expression tracks BEFORE touching ANY Action!
        planned_bone_curves = []  # [(bname, rot_frames, quats, rot_interp, loc_frames, locs, loc_interp)]
        max_frame = f0

        def _tgt_rest_rot3(bone):
            r_mat = bone.matrix_local.to_3x3().normalized()
            return [
                [float(r_mat[0][0]), float(r_mat[0][1]), float(r_mat[0][2])],
                [float(r_mat[1][0]), float(r_mat[1][1]), float(r_mat[1][2])],
                [float(r_mat[2][0]), float(r_mat[2][1]), float(r_mat[2][2])],
            ]

        # Include target bones that have their own track OR inherit folded rotation from an unmapped ancestor.
        candidate_vrm_bones = []
        for vrm_bone in target_humanoid:
            if vrm_bone in VRMA_EXCLUDED_BONES:
                continue
            own = anim["bone_tracks"].get(vrm_bone)
            skipped_ancs = _unmapped_ancestor_chain(vrm_bone, target_humanoid, anim["bone_tracks"])
            if own or skipped_ancs:
                candidate_vrm_bones.append((vrm_bone, own or {}, skipped_ancs))

        for vrm_bone, tracks, skipped_ancs in candidate_vrm_bones:
            bname = target_humanoid.get(vrm_bone)
            if not bname or bname not in arm.data.bones or arm.pose is None or bname not in arm.pose.bones:
                continue
            bone = arm.data.bones[bname]
            tgt_rest_rot = _tgt_rest_rot3(bone)

            rot_frames, quats, rot_interp = None, None, "LINEAR"
            has_own_rot = bool(tracks.get("rotation") and vrm_bone in parsed["human_bones"])
            if has_own_rot or skipped_ancs:
                # Build sample timestamps (dense resample if CUBICSPLINE tangents, large arcs, or folded ancestors).
                time_set = set()
                needs_dense = bool(skipped_ancs)
                if has_own_rot:
                    own_t = tracks["rotation_times"]
                    own_raw = tracks["rotation_raw"]
                    own_interp = tracks.get("rotation_interpolation", "LINEAR")
                    time_set.update(own_t)
                    if _needs_dense_resample(own_t, own_raw, own_interp, is_quat=True):
                        needs_dense = True
                for anc in skipped_ancs:
                    at = anim["bone_tracks"][anc]["rotation_times"]
                    ar = anim["bone_tracks"][anc]["rotation_raw"]
                    ai = anim["bone_tracks"][anc].get("rotation_interpolation", "LINEAR")
                    time_set.update(at)
                    if _needs_dense_resample(at, ar, ai, is_quat=True):
                        needs_dense = True
                base_times = sorted(time_set)
                sample_t = _dense_sample_times(base_times, fps) if needs_dense else base_times
                rot_interp = "STEP" if (not needs_dense and has_own_rot and tracks.get("rotation_interpolation") == "STEP") else "LINEAR"
                rot_frames = [f0 + float(t) * fps for t in sample_t]
                quats = []
                for t in sample_t:
                    r_norm = _MAT3_IDENT
                    for anc in skipped_ancs:
                        anc_ni = parsed["human_bones"].get(anc)
                        if anc_ni is None:
                            continue
                        atrk = anim["bone_tracks"][anc]
                        q_anc = evaluate_sampler_track(
                            atrk["rotation_times"], atrk["rotation_raw"], atrk.get("rotation_interpolation", "LINEAR"),
                            t, is_quat=True,
                        )
                        r_anc = compute_vrma_normalized_rotation(
                            parsed["node_parent_rot"][anc_ni], q_anc, parsed["node_world_rot"][anc_ni],
                        )
                        r_norm = _m3_mul(r_norm, r_anc)
                    if has_own_rot:
                        src_ni = parsed["human_bones"][vrm_bone]
                        q_own = evaluate_sampler_track(
                            tracks["rotation_times"], tracks["rotation_raw"], tracks.get("rotation_interpolation", "LINEAR"),
                            t, is_quat=True,
                        )
                        r_own = compute_vrma_normalized_rotation(
                            parsed["node_parent_rot"][src_ni], q_own, parsed["node_world_rot"][src_ni],
                        )
                        r_norm = _m3_mul(r_norm, r_own)
                    r_bl = gltf_rot_to_blender_rot(r_norm, basis_local=basis_local)
                    quats.append(target_bone_basis_quat_wxyz(r_bl, tgt_rest_rot))
                quats = ensure_quat_continuity(quats)
                if rot_frames and rot_frames[-1] > max_frame:
                    max_frame = rot_frames[-1]

            loc_frames, locs, loc_interp = None, None, "LINEAR"
            if tracks.get("translation") and vrm_bone == "hips" and vrm_bone in parsed["human_bones"]:
                src_ni = parsed["human_bones"][vrm_bone]
                t_times = tracks["translation_times"]
                t_raw = tracks["translation_raw"]
                t_interp = tracks.get("translation_interpolation", "LINEAR")
                needs_dense_t = _needs_dense_resample(t_times, t_raw, t_interp, is_quat=False)
                sample_t = _dense_sample_times(t_times, fps) if needs_dense_t else t_times
                loc_interp = "STEP" if (not needs_dense_t and t_interp == "STEP") else "LINEAR"
                loc_frames = [f0 + float(t) * fps for t in sample_t]
                rest_t = parsed["node_rest_local_t"][src_ni]
                src_parent_lin = parsed["node_parent_lin"][src_ni]
                locs = []
                for t in sample_t:
                    pos = evaluate_sampler_track(t_times, t_raw, t_interp, t, is_quat=False)
                    locs.append(target_hips_basis_loc(
                        pos, rest_t, src_parent_lin, tgt_rest_rot,
                        height_scale=height_scale, basis_local=basis_local,
                    ))
                if loc_frames and loc_frames[-1] > max_frame:
                    max_frame = loc_frames[-1]

            if rot_frames or loc_frames:
                planned_bone_curves.append((bname, rot_frames, quats, rot_interp, loc_frames, locs, loc_interp))

        # LookAt quaternion track -> leftEye & rightEye bones (when mapped).
        look_at_keyed = False
        la_trk = anim.get("look_at_track")
        la_ni = parsed.get("look_at_node")
        if apply_look_at and la_trk and la_ni is not None and arm.pose is not None:
            eye_bones = [target_humanoid[k] for k in ("leftEye", "rightEye")
                         if target_humanoid.get(k) and target_humanoid[k] in arm.data.bones and target_humanoid[k] in arm.pose.bones]
            if eye_bones:
                la_t = la_trk["times"]
                la_raw = la_trk["raw"]
                la_interp = la_trk.get("interpolation", "LINEAR")
                needs_dense_la = _needs_dense_resample(la_t, la_raw, la_interp, is_quat=True)
                sample_t = _dense_sample_times(la_t, fps) if needs_dense_la else la_t
                out_interp = "STEP" if (not needs_dense_la and la_interp == "STEP") else "LINEAR"
                la_frames = [f0 + float(t) * fps for t in sample_t]
                for ebname in eye_bones:
                    tgt_rest_rot = _tgt_rest_rot3(arm.data.bones[ebname])
                    la_quats = []
                    for t in sample_t:
                        q_la = evaluate_sampler_track(la_t, la_raw, la_interp, t, is_quat=True)
                        r_norm = compute_vrma_normalized_rotation(
                            parsed["node_parent_rot"][la_ni], q_la, parsed["node_world_rot"][la_ni],
                        )
                        r_bl = gltf_rot_to_blender_rot(r_norm, basis_local=basis_local)
                        la_quats.append(target_bone_basis_quat_wxyz(r_bl, tgt_rest_rot))
                    la_quats = ensure_quat_continuity(la_quats)
                    planned_bone_curves.append((ebname, la_frames, la_quats, out_interp, None, None, "LINEAR"))
                if la_frames and la_frames[-1] > max_frame:
                    max_frame = la_frames[-1]
                look_at_keyed = True

        # Expression tracks: group strictly by Key datablock & evaluate EVERY contributing track on union of timestamps!
        planned_key_curves = {}  # Key datablock -> [(sk_name, [(frame, val), ...], interp)]
        expressions_keyed = 0
        if apply_expressions and anim["expression_tracks"]:
            meshes = _armature_shape_key_meshes(arm)
            if meshes:
                # Collect (Key_id, sk_name) -> list of (etrack, bind_weight)
                contributors = {}
                for ename, etrack in anim["expression_tracks"].items():
                    binds = _resolve_expression_binds(arm, ename, meshes)
                    if not binds:
                        continue
                    expressions_keyed += 1
                    seen_key_sk = set()
                    for m_obj, sk_name, bind_w in binds:
                        sk_id = m_obj.data.shape_keys
                        dedup = (sk_id.as_pointer(), sk_name)
                        if dedup in seen_key_sk:
                            continue
                        seen_key_sk.add(dedup)
                        contributors.setdefault((sk_id, sk_name), []).append((etrack, float(bind_w)))

                for (sk_id, sk_name), contribs in contributors.items():
                    # Union of timestamps across ALL contributing expressions (prevents staggered strobing!).
                    union_t = sorted({t for trk, _bw in contribs for t in trk["times"]})
                    needs_dense_e = any(
                        _needs_dense_resample(trk["times"], trk["raw"], trk.get("interpolation", "LINEAR"), is_quat=False)
                        for trk, _bw in contribs
                    )
                    if needs_dense_e:
                        union_t = _dense_sample_times(union_t, fps)
                    all_step = all(str(trk.get("interpolation", "LINEAR")).upper() == "STEP" for trk, _bw in contribs)
                    out_interp = "STEP" if (all_step and not needs_dense_e) else "LINEAR"

                    fv = []
                    for t in union_t:
                        total = 0.0
                        for trk, bw in contribs:
                            val_v = evaluate_sampler_track(
                                trk["times"], trk["raw"], trk.get("interpolation", "LINEAR"), t, is_quat=False,
                            )
                            w = max(0.0, min(1.0, float(val_v[0])))
                            total += w * bw
                        fr = round(f0 + float(t) * fps, 4)
                        fv.append((fr, max(0.0, min(1.0, total))))
                        if fr > max_frame:
                            max_frame = fr
                    planned_key_curves.setdefault(sk_id, []).append((sk_name, fv, out_interp))

        if not planned_bone_curves and not planned_key_curves:
            raise ValueError(
                f"VRMA clip '{anim['name']}' contains no bone, lookAt, or expression tracks matching '{arm.name}'."
            )

        # PHASE B: Build unattached Actions first, write all F-Curves, then commit atomically.
        act_title = str(action_name or p.stem or anim["name"]).strip() or "VRMA_Animation"
        created_actions = []
        arm_action_name = ""
        bones_keyed = 0
        try:
            arm_act = arm_slot = None
            if planned_bone_curves:
                if str(action_mode or "STASH").upper() == "NEW_LAYER" and arm.animation_data and arm.animation_data.action:
                    arm_act = arm.animation_data.action
                    arm_slot = arm.animation_data.action_slot or arm_act.slots.new(id_type="OBJECT", name=arm.name)
                    layer = arm_act.layers.new(f"VRMA_{act_title[:32]}")
                    strip = layer.strips.new(type="KEYFRAME")
                    bag = strip.channelbag(arm_slot, ensure=True)
                else:
                    arm_act, arm_slot, bag = _create_unattached_channelbag_action(arm.name, act_title, "OBJECT")
                    created_actions.append(arm_act)
                for bname, rot_frames, quats, rot_interp, loc_frames, locs, loc_interp in planned_bone_curves:
                    pb = arm.pose.bones[bname]
                    dp_prefix = f'pose.bones["{bpy.utils.escape_identifier(bname)}"]'
                    if rot_frames and quats:
                        pb.rotation_mode = "QUATERNION"
                        for ci in range(4):
                            _write_fcurve(bag, f"{dp_prefix}.rotation_quaternion", ci,
                                          [(fr, q[ci]) for fr, q in zip(rot_frames, quats)], rot_interp)
                    if loc_frames and locs:
                        for ci in range(3):
                            _write_fcurve(bag, f"{dp_prefix}.location", ci,
                                          [(fr, loc[ci]) for fr, loc in zip(loc_frames, locs)], loc_interp)
                    bones_keyed += 1

            key_commits = []
            for sk_id, items in planned_key_curves.items():
                sk_act, sk_slot, sk_bag = _create_unattached_channelbag_action(
                    sk_id.name, f"{act_title}_{sk_id.name}_Expr", "KEY",
                )
                created_actions.append(sk_act)
                for sk_name, sorted_fv, interp in items:
                    _write_fcurve(
                        sk_bag, f'key_blocks["{bpy.utils.escape_identifier(sk_name)}"].value', 0, sorted_fv, interp,
                    )
                key_commits.append((sk_id, sk_act, sk_slot))

            # Commit bindings only after every curve succeeded.
            if arm_act is not None:
                if str(action_mode or "STASH").upper() != "NEW_LAYER":
                    _commit_action_to_owner(arm, arm_act, arm_slot, action_mode=action_mode)
                arm_action_name = arm_act.name
            for sk_id, sk_act, sk_slot in key_commits:
                _commit_action_to_owner(sk_id, sk_act, sk_slot, action_mode=action_mode)
        except Exception:
            for act in created_actions:
                try:
                    bpy.data.actions.remove(act, do_unlink=True)
                except Exception:
                    pass
            raise

        end_frame = max(int(math.ceil(f0)), int(math.ceil(max_frame)))
        if update_frame_range:
            scene.frame_start = int(round(f0))
            scene.frame_end = end_frame
        scene.frame_set(int(round(f0)))
        ctx.view_layer.update()

        return {
            "ok": True,
            "armature": arm.name,
            "created_armature": created_armature,
            "action": arm_action_name or (key_commits[0][1].name if planned_key_curves else ""),
            "bones_keyed": bones_keyed,
            "expressions_keyed": expressions_keyed,
            "look_at_keyed": look_at_keyed,
            "frame_start": int(round(f0)),
            "frame_end": end_frame,
            "duration_s": float(anim["duration_s"]),
            "height_scale": float(height_scale),
        }
    except Exception:
        _cleanup_created_armature()
        raise
