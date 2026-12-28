# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Engine-ready Crowd Export (glTF + UV2 VAT + binary tracks) and Single-Undo Realize."""

from __future__ import annotations

import csv
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import time
import numpy as np

from ...refusal_codes import RefusalError
from ...v300_path_guard import require_write_path, safe_filename
from ..vat_livelink.ops import _save_rgba_image
from ..vat_livelink.shaders import (
    GODOT4_VAT_GDSHADER,
    THREEJS_VAT_GLSL,
    UNREAL_UNITY_VAT_HLSL,
)
from .host import read_crowd_spec, read_host_ids, read_overrides, write_overrides
from .nodes import set_crowd_modifier_inputs
from .spec import (
    ATTR_ACTOR_IDX,
    ATTR_BOTTOM,
    ATTR_CLIP_IDX,
    ATTR_FACE,
    ATTR_HIDDEN,
    ATTR_LANE,
    ATTR_LATERAL,
    ATTR_PACE,
    ATTR_PHASE,
    ATTR_RATE,
    ATTR_REST_RATE,
    ATTR_ROT,
    ATTR_SCALE,
    ATTR_SKIN,
    ATTR_STRIDE,
    ATTR_TDIST,
    ATTR_TEAM,
    ATTR_TOP,
    ATTR_TREST,
    ATTR_TYAW,
    ATTR_U0,
    ATTR_YAW,
    CROWD_BANK_META_PROP,
    CROWD_EXPORT_MANIFEST,
    CROWD_MODIFIER_NAME,
    MAX_REALIZE_OBJECTS,
    MOTION_LINEAR,
    MOTION_PATH,
    MOTION_STATIC,
    MOTION_TRAJECTORY,
)

MAX_VAT_VERTS = 8192
_MANIFEST_SCHEMA = "angelo-crowd-export/1"

# Blender Z-up (+Y forward, right-handed) -> glTF Y-up (-Z forward, right-handed): (x, y, z) -> (x, z, -y)
_ENGINE_CONVERSIONS = {
    "GLTF": {
        "up": "+Y",
        "forward": "-Z",
        "handedness": "RIGHT",
        "unit_m": 1.0,
        "pos_matrix_from_blender": [[1, 0, 0], [0, 0, 1], [0, -1, 0]],
        "yaw_sign": 1,
    },
    "UNREAL": {
        "up": "+Z",
        "forward": "+X",
        "handedness": "LEFT",
        "unit_m": 0.01,
        "scale_from_gltf": 100.0,
        "pos_matrix_from_gltf": [[0, 0, -100], [100, 0, 0], [0, 100, 0]],
        "yaw_sign": -1,
    },
    "UNITY": {
        "up": "+Y",
        "forward": "-Z",
        "handedness": "LEFT",
        "unit_m": 1.0,
        "pos_matrix_from_gltf": [[-1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "flip_x_from_gltf": True,
        "yaw_sign": -1,
    },
    "GODOT": {
        "up": "+Y",
        "forward": "-Z",
        "handedness": "RIGHT",
        "unit_m": 1.0,
        "pos_matrix_from_gltf": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "native_gltf": True,
        "yaw_sign": 1,
    },
    "THREEJS": {
        "up": "+Y",
        "forward": "-Z",
        "handedness": "RIGHT",
        "unit_m": 1.0,
        "pos_matrix_from_gltf": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "native_gltf": True,
        "yaw_sign": 1,
    },
}


def _read_attr_array(mesh, name, dtype, width=1):
    n = len(mesh.vertices)
    attr = mesh.attributes.get(name)
    if attr is None or n == 0:
        return np.zeros((n, width) if width > 1 else (n,), dtype=dtype)
    if width == 4 and attr.data_type == "FLOAT_COLOR":
        buf = np.empty(n * 4, dtype=np.float32)
        attr.data.foreach_get("color", buf)
        return buf.reshape((n, 4))
    if width == 3 and attr.data_type == "FLOAT_VECTOR":
        buf = np.empty(n * 3, dtype=np.float32)
        attr.data.foreach_get("vector", buf)
        return buf.reshape((n, 3))
    buf = np.empty(n, dtype=dtype)
    attr.data.foreach_get("value", buf)
    return buf


def _eval_nurbs_spline(sp, xform):
    """Evaluate a Blender NURBS spline (open or cyclic) into a dense polyline matching Blender's curve evaluator."""
    pts = list(sp.points)
    n = len(pts)
    if n < 2:
        return []
    order = max(2, min(int(getattr(sp, "order_u", 4) or 4), n))
    res = max(4, int(getattr(sp, "resolution_u", 12) or 12))
    cyclic = bool(sp.use_cyclic_u)
    ctrl = [xform @ p.co.xyz for p in pts]
    w = [float(p.co.w) if abs(float(p.co.w)) > 1e-6 else 1.0 for p in pts]
    if cyclic:
        ctrl = ctrl + ctrl[:order - 1]
        w = w + w[:order - 1]
    m = len(ctrl)
    k = order - 1
    # Uniform (cyclic) or clamped (open endpoint-interpolating) knot vector
    if cyclic or not bool(getattr(sp, "use_endpoint_u", True)):
        knots = [float(i) for i in range(m + order)]
    else:
        n_int = max(0, m - order)
        knots = [0.0] * order + [float(i + 1) / float(n_int + 1) for i in range(n_int)] + [1.0] * order
    u_min, u_max = knots[k], knots[m]
    n_samples = max(4, (n if cyclic else n - 1) * res)
    out = []

    def _basis(i, deg, u):
        if deg == 0:
            if i == m - 1 and abs(u - u_max) < 1e-9:
                return 1.0 if knots[i] <= u <= knots[i + 1] else 0.0
            return 1.0 if knots[i] <= u < knots[i + 1] else 0.0
        d1 = knots[i + deg] - knots[i]
        d2 = knots[i + deg + 1] - knots[i + 1]
        v = 0.0
        if d1 > 1e-12:
            v += ((u - knots[i]) / d1) * _basis(i, deg - 1, u)
        if d2 > 1e-12:
            v += ((knots[i + deg + 1] - u) / d2) * _basis(i + 1, deg - 1, u)
        return v

    steps = n_samples if cyclic else n_samples + 1
    for si in range(steps):
        frac = float(si) / float(n_samples)
        u = u_min + (u_max - u_min) * frac
        px = py = pz = ws = 0.0
        for i in range(m):
            b = _basis(i, k, u) * w[i]
            if b > 0.0:
                px += b * ctrl[i].x
                py += b * ctrl[i].y
                pz += b * ctrl[i].z
                ws += b
        if ws > 1e-12:
            out.append((px / ws, py / ws, pz / ws))
    return out


def extract_curve_lanes(path_obj, *, target_matrix_inv=None):
    """Extract POLY, BEZIER, or NURBS splines from ``path_obj`` in world space or ``target_matrix_inv`` space."""
    if path_obj is None or path_obj.type != "CURVE":
        return []
    xform = (target_matrix_inv @ path_obj.matrix_world) if target_matrix_inv is not None else path_obj.matrix_world
    lanes = []
    for sp in path_obj.data.splines:
        pts = []
        if sp.type == "BEZIER" and len(sp.bezier_points) >= 2:
            bpts = list(sp.bezier_points)
            segs = len(bpts) if sp.use_cyclic_u else len(bpts) - 1
            res = max(4, int(sp.resolution_u))
            for si in range(segs):
                p0 = bpts[si]
                p1 = bpts[(si + 1) % len(bpts)]
                a = xform @ p0.co
                b = xform @ p0.handle_right
                c = xform @ p1.handle_left
                d = xform @ p1.co
                for kk in range(res):
                    t = kk / float(res)
                    mt = 1.0 - t
                    q = (mt ** 3) * a + 3 * (mt ** 2) * t * b + 3 * mt * (t ** 2) * c + (t ** 3) * d
                    pts.append((float(q.x), float(q.y), float(q.z)))
            if not sp.use_cyclic_u:
                last = xform @ bpts[-1].co
                pts.append((float(last.x), float(last.y), float(last.z)))
        elif sp.type == "NURBS" and len(sp.points) >= 2:
            pts = _eval_nurbs_spline(sp, xform)
        else:
            for p in sp.points:
                w = xform @ p.co.xyz
                pts.append((float(w.x), float(w.y), float(w.z)))
        if len(pts) >= 2:
            lanes.append({"points": pts, "cyclic": bool(sp.use_cyclic_u), "user_live": True})
    return lanes


def _mesh_coords_gltf(mesh_data):
    """Return vertex coordinates of ``mesh_data`` converted to glTF Y-up space ``(V, 3)``."""
    n_verts = len(mesh_data.vertices)
    if n_verts == 0:
        return np.zeros((0, 3), dtype=np.float32)
    co = np.empty(n_verts * 3, dtype=np.float32)
    mesh_data.vertices.foreach_get("co", co)
    c3 = co.reshape((n_verts, 3))
    out = np.empty_like(c3)
    out[:, 0] = c3[:, 0]
    out[:, 1] = c3[:, 2]
    out[:, 2] = -c3[:, 1]
    return out


def _encode_uv2_and_export_glb(src_obj, out_glb_path):
    """Export one rest actor mesh to ``.glb`` with UV2 encoding exact VAT vertex-row U coordinates."""
    import bpy

    tmp_me = src_obj.data.copy()
    tmp_obj = bpy.data.objects.new(f"_CrowdExportTmp_{src_obj.name[:24]}", tmp_me)
    try:
        n_verts = max(1, len(tmp_me.vertices))
        uv2 = tmp_me.uv_layers.new(name="AngeloCrowdVAT_UV2")
        loop_uv = np.empty(len(tmp_me.loops) * 2, dtype=np.float32)
        for li, lp in enumerate(tmp_me.loops):
            loop_uv[li * 2 + 0] = (float(lp.vertex_index) + 0.5) / float(n_verts)
            loop_uv[li * 2 + 1] = 0.5
        uv2.data.foreach_set("uv", loop_uv)
        tmp_me.update()

        bpy.context.scene.collection.objects.link(tmp_obj)
        prev_sel = list(bpy.context.selected_objects)
        prev_act = bpy.context.view_layer.objects.active
        try:
            for o in prev_sel:
                o.select_set(False)
            tmp_obj.select_set(True)
            bpy.context.view_layer.objects.active = tmp_obj
            bpy.ops.export_scene.gltf(
                filepath=str(out_glb_path),
                export_format="GLB",
                use_selection=True,
                export_yup=True,
                export_texcoords=True,
                export_normals=True,
                export_materials="EXPORT",
            )
        finally:
            for o in prev_sel:
                if o.name in bpy.data.objects:
                    o.select_set(True)
            bpy.context.view_layer.objects.active = prev_act
    finally:
        if tmp_obj.name in bpy.data.objects:
            bpy.data.objects.remove(tmp_obj, do_unlink=True)
        if tmp_me.name in bpy.data.meshes and tmp_me.users == 0:
            bpy.data.meshes.remove(tmp_me)


def _bake_clip_vat_from_bank(bank_col, entry, base_co_gltf, out_dir, actor_stem):
    """Bake VAT displacement + normal EXR textures relative to the exported GLB rest pose ``base_co_gltf``."""
    if not entry.get("constant_topology", True):
        raise RefusalError(
            f"EXPORT_CROWD VAT refused for actor '{entry['name']}' clip '{entry['clip']}': non-constant vertex topology.",
            code="VALIDATION",
        )
    objs = sorted(bank_col.objects, key=lambda o: o.name)
    start = int(entry["bank_offset"])
    k_poses = int(entry["poses"])
    pose_objs = objs[start:start + k_poses]
    if not pose_objs:
        return None
    n_verts = len(pose_objs[0].data.vertices)
    if n_verts == 0:
        return None
    if n_verts > MAX_VAT_VERTS:
        raise RefusalError(
            f"EXPORT_CROWD VAT refused: actor '{entry['name']}' has {n_verts} vertices (max {MAX_VAT_VERTS} for single-row VAT). "
            "Decimate custom actors or pass include_vat=False.",
            code="LIMIT_EXCEEDED",
        )
    if base_co_gltf is not None and len(base_co_gltf) != n_verts:
        raise RefusalError(
            f"EXPORT_CROWD VAT refused: actor '{entry['name']}' clip '{entry['clip']}' vertex count {n_verts} "
            f"differs from base GLB mesh ({len(base_co_gltf)}).",
            code="VALIDATION",
        )

    pos_arr = np.empty((k_poses, n_verts, 3), dtype=np.float32)
    nrm_arr = np.empty((k_poses, n_verts, 3), dtype=np.float32)
    for pi, po in enumerate(pose_objs):
        me = po.data
        if len(me.vertices) != n_verts:
            raise RefusalError(
                f"EXPORT_CROWD VAT refused: pose {pi} vertex count {len(me.vertices)} != {n_verts}.",
                code="VALIDATION",
            )
        co = np.empty(n_verts * 3, dtype=np.float32)
        no = np.empty(n_verts * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        me.vertices.foreach_get("normal", no)
        c3 = co.reshape((n_verts, 3))
        n3 = no.reshape((n_verts, 3))
        pos_arr[pi, :, 0] = c3[:, 0]
        pos_arr[pi, :, 1] = c3[:, 2]
        pos_arr[pi, :, 2] = -c3[:, 1]
        nrm_arr[pi, :, 0] = n3[:, 0]
        nrm_arr[pi, :, 1] = n3[:, 2]
        nrm_arr[pi, :, 2] = -n3[:, 1]

    ref_base = base_co_gltf[None, :, :] if base_co_gltf is not None else pos_arr[0:1]
    delta = pos_arr - ref_base
    bmin = delta.min(axis=(0, 1))
    bmax = delta.max(axis=(0, 1))
    rgba_pos = np.ones((k_poses, n_verts, 4), dtype=np.float32)
    rgba_pos[:, :, :3] = delta
    rgba_nrm = np.ones((k_poses, n_verts, 4), dtype=np.float32)
    rgba_nrm[:, :, :3] = nrm_arr * 0.5 + 0.5

    clip_slug = safe_filename(str(entry["clip"]).lower())
    pos_file = f"{actor_stem}_{clip_slug}_pos.exr"
    nrm_file = f"{actor_stem}_{clip_slug}_nrm.exr"
    _save_rgba_image(out_dir / pos_file, rgba_pos, use_exr=True)
    _save_rgba_image(out_dir / nrm_file, rgba_nrm, use_exr=True)
    return {
        "clip": entry["clip"],
        "poses": k_poses,
        "verts": n_verts,
        "stride_m": float(entry["stride_m"]),
        "rate_hz": float(entry["rate_hz"]),
        "pos_texture": f"actors/{pos_file}",
        "nrm_texture": f"actors/{nrm_file}",
        "bounds_min": [round(float(v), 5) for v in bmin],
        "bounds_max": [round(float(v), 5) for v in bmax],
    }


def _evaluate_tracks(host_obj, spec, bank_meta, traj_obj, path_obj, focus_obj, frame_start, frame_end, fps):
    """Compute exact per-frame glTF tracks ``float32 [F, N, 6]`` = ``(x, y, z, yaw, cycle, clip)`` matching GN 1:1."""
    me = host_obj.data
    n = len(me.vertices)
    f0, f1 = int(frame_start), max(int(frame_start) + 1, int(frame_end))
    n_f = f1 - f0 + 1
    dt = 1.0 / max(1.0, float(fps))
    tracks = np.zeros((n_f, n, 6), dtype=np.float32)
    if n == 0:
        return tracks

    pos0 = np.empty(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", pos0)
    pos0 = pos0.reshape((n, 3))
    mw_bl = host_obj.matrix_world
    mw = np.array(mw_bl, dtype=np.float64)
    mw_inv = mw_bl.inverted()
    host_yaw = float(mw_bl.to_euler("XYZ").z)

    yaw0 = _read_attr_array(me, ATTR_YAW, np.float32)
    pace = _read_attr_array(me, ATTR_PACE, np.float32)
    phase = _read_attr_array(me, ATTR_PHASE, np.float32)
    rate = _read_attr_array(me, ATTR_RATE, np.float32)
    rest_rate = _read_attr_array(me, ATTR_REST_RATE, np.float32)
    if not np.any(rest_rate):
        rest_rate = rate
    stride = _read_attr_array(me, ATTR_STRIDE, np.float32)
    clip_idx = _read_attr_array(me, ATTR_CLIP_IDX, np.int32).astype(np.float32)
    lane = _read_attr_array(me, ATTR_LANE, np.int32)
    u0 = _read_attr_array(me, ATTR_U0, np.float32)
    lateral = _read_attr_array(me, ATTR_LATERAL, np.float32)
    face_w = _read_attr_array(me, ATTR_FACE, np.float32)
    rot_delta = _read_attr_array(me, ATTR_ROT, np.float32, width=3)

    clips = list(bank_meta.get("clips") or ())
    rest_clip_idx = float(clips.index("IDLE")) if "IDLE" in clips else 0.0
    focus_loc_local = None
    if focus_obj is not None:
        fl = mw_inv @ focus_obj.matrix_world.translation
        focus_loc_local = np.array([float(fl.x), float(fl.y), float(fl.z)], dtype=np.float64)

    mm = int(spec.get("motion_mode", MOTION_STATIC))
    march_axis = np.asarray(spec.get("march_axis", (0.0, 1.0, 0.0)), dtype=np.float32)
    march_axis /= max(1e-6, float(np.linalg.norm(march_axis)))

    t_pos = t_yaw = t_dist = t_rest = None
    t_frames = 0
    t_step = max(1, int(spec.get("frame_step", 1)))
    if mm == MOTION_TRAJECTORY and traj_obj is not None and len(traj_obj.data.vertices) >= n:
        t_frames = len(traj_obj.data.vertices) // n
        buf = np.empty(t_frames * n * 3, dtype=np.float32)
        traj_obj.data.vertices.foreach_get("co", buf)
        t_pos = buf.reshape((t_frames, n, 3))
        t_yaw = _read_attr_array(traj_obj.data, ATTR_TYAW, np.float32)[:t_frames * n].reshape((t_frames, n))
        t_dist = _read_attr_array(traj_obj.data, ATTR_TDIST, np.float32)[:t_frames * n].reshape((t_frames, n))
        t_rest = _read_attr_array(traj_obj.data, ATTR_TREST, np.float32)[:t_frames * n].reshape((t_frames, n))

    # Sample curve lanes in host-local space (matching GN Path ObjectInfo RELATIVE space!)
    splines = []
    if mm == MOTION_PATH and path_obj is not None and path_obj.type == "CURVE":
        for ln in extract_curve_lanes(path_obj, target_matrix_inv=mw_inv):
            pts = np.asarray(ln["points"], dtype=np.float64)
            if len(pts) >= 2:
                if ln["cyclic"]:
                    pts = np.vstack((pts, pts[0:1]))
                ds = np.linalg.norm(np.diff(pts, axis=0), axis=1)
                cs = np.concatenate(([0.0], np.cumsum(ds)))
                splines.append((pts, cs, float(cs[-1])))

    path_stop = str(spec.get("params", {}).get("path_end", "WRAP")).upper() == "STOP"

    for fi in range(n_f):
        t = fi * dt
        if mm == MOTION_TRAJECTORY and t_pos is not None and t_frames > 0:
            rf = min(float(t_frames - 1), max(0.0, float(fi) / float(t_step)))
            i0 = int(math.floor(rf))
            i1 = min(t_frames - 1, i0 + 1)
            fr = rf - i0
            p_loc = (1.0 - fr) * t_pos[i0] + fr * t_pos[i1]
            y_cur = (1.0 - fr) * t_yaw[i0] + fr * t_yaw[i1]
            d_cur = (1.0 - fr) * t_dist[i0] + fr * t_dist[i1]
            rest_mask = t_rest[i0] > 0.5
        elif mm == MOTION_LINEAR:
            p_loc = pos0 + (pace[:, None] * t) * march_axis[None, :]
            y_cur = yaw0.copy()
            d_cur = pace * t
            rest_mask = pace < 0.05
        elif mm == MOTION_PATH and splines:
            p_loc = pos0.copy()
            y_cur = yaw0.copy()
            d_cur = pace * t
            rest_mask = pace < 0.05
            for ai in range(n):
                pts, cs, tot = splines[int(lane[ai]) % len(splines)]
                raw_u = float(u0[ai]) + float(pace[ai]) * t / max(0.01, tot)
                if path_stop:
                    u = min(1.0, max(0.0, raw_u))
                    d_cur[ai] = u * tot
                    if raw_u >= 0.999:
                        rest_mask[ai] = True
                else:
                    u = raw_u % 1.0
                s_val = u * tot
                si = max(0, min(len(pts) - 2, int(np.searchsorted(cs, s_val, side="right")) - 1))
                frac = (s_val - cs[si]) / max(1e-6, cs[si + 1] - cs[si])
                pt = pts[si] + (pts[si + 1] - pts[si]) * frac
                seg = pts[si + 1] - pts[si]
                sl = float(np.linalg.norm(seg)) or 1.0
                tx, ty = float(seg[0] / sl), float(seg[1] / sl)
                rl = math.hypot(tx, ty) or 1.0
                lat = float(lateral[ai])
                p_loc[ai] = (pt[0] + (ty / rl) * lat, pt[1] + (-tx / rl) * lat, pt[2])
                y_cur[ai] = math.atan2(-tx, ty)
        else:
            p_loc = pos0
            y_cur = yaw0.copy()
            d_cur = np.zeros(n, dtype=np.float32)
            # STATIC formation plays its assigned clip/accent_clip (not resting!)
            rest_mask = np.zeros(n, dtype=bool)

        # Focus Look-At mixing in host-local space (matches GN RELATIVE Focus ObjectInfo 1:1)
        if focus_loc_local is not None:
            to_f = focus_loc_local[None, :] - p_loc.astype(np.float64)
            y_foc = np.arctan2(-to_f[:, 0], to_f[:, 1])
            dy = y_foc - y_cur
            dy_wrap = np.arctan2(np.sin(dy), np.cos(dy))
            y_cur = (y_cur + dy_wrap * face_w).astype(np.float32)

        # Apply per-instance rotation_deg Z override and host object's world yaw
        y_world = y_cur + rot_delta[:, 2] + host_yaw

        p_w = (p_loc.astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]).astype(np.float32)
        is_static = (mm == MOTION_STATIC)
        use_stride = (~rest_mask) & (not is_static) & (stride > 0.001)
        eff_rate = np.where(rest_mask, rest_rate, rate)
        cyc = (phase + np.where(use_stride, d_cur / np.maximum(stride, 0.01), eff_rate * t)) % 1.0
        eff_clip = np.where(rest_mask, rest_clip_idx, clip_idx)

        tracks[fi, :, 0] = p_w[:, 0]
        tracks[fi, :, 1] = p_w[:, 2]
        tracks[fi, :, 2] = -p_w[:, 1]
        tracks[fi, :, 3] = y_world
        tracks[fi, :, 4] = cyc
        tracks[fi, :, 5] = eff_clip
    return tracks


def _rename_retry(src, dst, tries=8):
    """Cross-platform rename with exponential backoff for transient Windows AV/Explorer PermissionError."""
    for i in range(tries):
        try:
            os.rename(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.05 * (2 ** i))


def _verify_safe_overwrite_dir(target_dir):
    """Refuse overwriting any non-empty directory that isn't a pure Angelo crowd export bundle."""
    if target_dir.is_symlink():
        raise RefusalError(f"EXPORT_CROWD refused: '{target_dir}' is a symbolic link.", code="VALIDATION")
    man_path = target_dir / CROWD_EXPORT_MANIFEST
    if not man_path.is_file() or man_path.is_symlink():
        raise RefusalError(
            f"EXPORT_CROWD refused: '{target_dir}' is non-empty and does not contain an Angelo '{CROWD_EXPORT_MANIFEST}' manifest.",
            code="VALIDATION",
        )
    try:
        data = json.loads(man_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RefusalError(
            f"EXPORT_CROWD refused: '{man_path}' is not valid JSON ({exc}).",
            code="VALIDATION",
        ) from exc
    if not isinstance(data, dict) or data.get("schema") != _MANIFEST_SCHEMA:
        raise RefusalError(
            f"EXPORT_CROWD refused: '{man_path}' schema does not match '{_MANIFEST_SCHEMA}'.",
            code="VALIDATION",
        )
    listed = data.get("files")
    if not isinstance(listed, list) or not listed:
        raise RefusalError(
            f"EXPORT_CROWD refused: '{man_path}' has no recorded 'files' inventory; refusing blind directory deletion.",
            code="VALIDATION",
        )
    allowed = {str(Path(f).as_posix()) for f in listed} | {CROWD_EXPORT_MANIFEST}
    # Walk target_dir without following symlinks and verify EVERY file belongs to the previous Angelo export!
    for root, dirs, files in os.walk(target_dir, followlinks=False):
        rpath = Path(root)
        for d in dirs:
            dp = rpath / d
            if dp.is_symlink():
                raise RefusalError(
                    f"EXPORT_CROWD refused: '{target_dir}' contains unowned symlink '{dp.relative_to(target_dir)}'.",
                    code="VALIDATION",
                )
        for fn in files:
            fp = rpath / fn
            rel = fp.relative_to(target_dir).as_posix()
            if fp.is_symlink() or rel not in allowed:
                raise RefusalError(
                    f"EXPORT_CROWD refused: '{target_dir}' contains user/unowned file '{rel}' not in '{CROWD_EXPORT_MANIFEST}'.",
                    code="VALIDATION",
                )


def _restore_normal_dir_mode(path):
    """Replace mkdtemp's restrictive 0700 mode with normal umask-respecting 0755 permissions on POSIX."""
    if os.name == "nt":
        return
    try:
        um = os.umask(0o022)
        os.umask(um)
        os.chmod(path, 0o777 & ~um)
    except OSError:
        pass


def export_crowd_package(
    scene,
    host_obj,
    bank_col,
    traj_obj,
    path_obj,
    *,
    focus_obj=None,
    output_dir,
    engine="ALL",
    include_vat=True,
    overwrite=False,
):
    """Export engine-ready crowd package (crowd.json, agents.csv, tracks.bin, actors/*.glb + VAT + shaders)."""
    if not output_dir or not str(output_dir).strip():
        raise RefusalError("EXPORT_CROWD requires a non-empty 'output_dir'.", code="VALIDATION")
    target_dir = Path(require_write_path(output_dir, forbid_symlinks=True))

    if target_dir.is_symlink():
        raise RefusalError(f"EXPORT_CROWD refused: '{target_dir}' is a symbolic link.", code="VALIDATION")
    if target_dir.exists():
        if not target_dir.is_dir():
            raise RefusalError(f"EXPORT_CROWD output_dir '{target_dir}' exists and is not a directory.", code="VALIDATION")
        has_files = any(target_dir.iterdir())
        if has_files:
            _verify_safe_overwrite_dir(target_dir)
            if not overwrite:
                raise RefusalError(
                    f"EXPORT_CROWD refused: '{target_dir}' already exists. Pass overwrite=True to replace this crowd export.",
                    code="VALIDATION",
                )

    spec = read_crowd_spec(host_obj) or {}
    params = spec.get("params") or {}
    bank_meta = json.loads(bank_col[CROWD_BANK_META_PROP]) if (bank_col and isinstance(bank_col.get(CROWD_BANK_META_PROP), str)) else {}
    f_start = int(params.get("frame_start", 1))
    f_end = max(f_start + 1, int(params.get("frame_end", 120)))
    fps = float(getattr(scene.render, "fps", 24) or 24) / float(getattr(scene.render, "fps_base", 1.0) or 1.0)

    target_dir.parent.mkdir(parents=True, exist_ok=True)
    # Validate sibling staging directory under require_write_path (forbid_symlinks=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f".{safe_filename(target_dir.name)}_tmp_", dir=str(target_dir.parent)))
    require_write_path(tmp_dir, forbid_symlinks=True)
    written_files = []
    warnings = []
    try:
        actors_dir = tmp_dir / "actors"
        actors_dir.mkdir(parents=True, exist_ok=True)

        # 1. Export unique LOD0 actors as GLB + optional VAT EXR per clip (deltas strictly relative to GLB rest mesh!)
        actors_manifest = []
        if bank_col is not None and bank_meta.get("entries"):
            bank_objs = sorted(bank_col.objects, key=lambda o: o.name)
            by_actor: dict[int, list[dict]] = {}
            for e in bank_meta["entries"]:
                by_actor.setdefault(int(e["actor_idx"]), []).append(e)
            for a_idx, entries in sorted(by_actor.items()):
                first_e = entries[0]
                stem = safe_filename(f"actor_{a_idx:02d}_{first_e['name'][:20]}")
                glb_path = actors_dir / f"{stem}.glb"
                src_obj = bank_objs[int(first_e["bank_offset"])]
                base_co_gltf = _mesh_coords_gltf(src_obj.data)
                _encode_uv2_and_export_glb(src_obj, glb_path)
                written_files.append(f"actors/{stem}.glb")
                vat_clips = []
                if include_vat:
                    for e in entries:
                        vinfo = _bake_clip_vat_from_bank(bank_col, e, base_co_gltf, actors_dir, stem)
                        if vinfo is not None:
                            vat_clips.append(vinfo)
                            written_files.extend([vinfo["pos_texture"], vinfo["nrm_texture"]])
                actors_manifest.append({
                    "actor_index": a_idx,
                    "name": first_e["name"],
                    "glb": f"actors/{stem}.glb",
                    "uv2_vat_channel": "AngeloCrowdVAT_UV2",
                    "vat_clips": vat_clips,
                })

        # 2. Export per-agent static metadata (agents.csv including Euler rotation overrides)
        me = host_obj.data
        ids = read_host_ids(host_obj)
        actor_idx = _read_attr_array(me, ATTR_ACTOR_IDX, np.int32)
        team = _read_attr_array(me, ATTR_TEAM, np.int32)
        scale = _read_attr_array(me, ATTR_SCALE, np.float32)
        phase = _read_attr_array(me, ATTR_PHASE, np.float32)
        hidden = _read_attr_array(me, ATTR_HIDDEN, bool)
        rot_d = _read_attr_array(me, ATTR_ROT, np.float32, width=3)
        skin = _read_attr_array(me, ATTR_SKIN, np.float32, width=4)
        top = _read_attr_array(me, ATTR_TOP, np.float32, width=4)
        bottom = _read_attr_array(me, ATTR_BOTTOM, np.float32, width=4)

        with open(tmp_dir / "agents.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow([
                "id", "actor", "team", "scale", "phase", "hidden",
                "rot_x", "rot_y", "rot_z",
                "skin_r", "skin_g", "skin_b", "top_r", "top_g", "top_b", "bottom_r", "bottom_g", "bottom_b",
            ])
            for i in range(len(ids)):
                w.writerow([
                    int(ids[i]), int(actor_idx[i]), int(team[i]), round(float(scale[i]), 4),
                    round(float(phase[i]), 5), int(bool(hidden[i])),
                    round(float(rot_d[i, 0]), 5), round(float(rot_d[i, 1]), 5), round(float(rot_d[i, 2]), 5),
                    round(float(skin[i, 0]), 4), round(float(skin[i, 1]), 4), round(float(skin[i, 2]), 4),
                    round(float(top[i, 0]), 4), round(float(top[i, 1]), 4), round(float(top[i, 2]), 4),
                    round(float(bottom[i, 0]), 4), round(float(bottom[i, 1]), 4), round(float(bottom[i, 2]), 4),
                ])
        written_files.append("agents.csv")

        # 3. Export binary float32 tracks [F][N][x,y,z,yaw,cycle,clip] in glTF space
        tracks = _evaluate_tracks(host_obj, spec, bank_meta, traj_obj, path_obj, focus_obj, f_start, f_end, fps)
        np.ascontiguousarray(tracks, dtype="<f4").tofile(tmp_dir / "tracks.bin")
        written_files.append("tracks.bin")

        # 4. Write engine VAT shader snippets
        shaders_dir = tmp_dir / "shaders"
        shaders_dir.mkdir(parents=True, exist_ok=True)
        eng_u = str(engine or "ALL").upper()
        shader_files = {}
        if eng_u in ("ALL", "UNREAL", "UNITY"):
            (shaders_dir / "angelo_crowd_vat.hlsl").write_text(UNREAL_UNITY_VAT_HLSL, encoding="utf-8")
            shader_files["UNREAL_UNITY"] = "shaders/angelo_crowd_vat.hlsl"
            written_files.append("shaders/angelo_crowd_vat.hlsl")
        if eng_u in ("ALL", "GODOT"):
            (shaders_dir / "angelo_crowd_vat.gdshader").write_text(GODOT4_VAT_GDSHADER, encoding="utf-8")
            shader_files["GODOT"] = "shaders/angelo_crowd_vat.gdshader"
            written_files.append("shaders/angelo_crowd_vat.gdshader")
        if eng_u in ("ALL", "THREEJS"):
            (shaders_dir / "angelo_crowd_vat.glsl").write_text(THREEJS_VAT_GLSL, encoding="utf-8")
            shader_files["THREEJS"] = "shaders/angelo_crowd_vat.glsl"
            written_files.append("shaders/angelo_crowd_vat.glsl")

        # 5. Write crowd.json manifest with complete owned-files inventory & VAT encoding contract
        all_files = sorted(set(written_files + [CROWD_EXPORT_MANIFEST]))
        manifest = {
            "schema": _MANIFEST_SCHEMA,
            "crowd_name": host_obj.name,
            "formation": params.get("formation", "AUDIENCE"),
            "coordinate_basis": "GLTF_Y_UP_RIGHT_HANDED",
            "units": "meters",
            "fps": round(float(fps), 4),
            "frame_start": f_start,
            "frame_end": f_end,
            "frames": int(tracks.shape[0]),
            "agent_count": int(tracks.shape[1]),
            "tracks_format": {
                "file": "tracks.bin",
                "dtype": "float32_le",
                "shape": list(tracks.shape),
                "channels": ["x", "y", "z", "yaw", "cycle", "clip"],
            },
            "vat_encoding": {
                "space": "GLTF_Y_UP_METERS",
                "position_values": "raw_deltas_from_glb_rest_pose_meters",
                "normal_values": "unit_normals_mapped_0_to_1",
                "row_0": "pose_0",
                "uv_channel": "AngeloCrowdVAT_UV2",
            },
            "agents_csv": "agents.csv",
            "clips": bank_meta.get("clips", []),
            "palette": params.get("palette", "CASUAL"),
            "actors": actors_manifest,
            "shaders": shader_files,
            "files": all_files,
            "engine_conversions": _ENGINE_CONVERSIONS if eng_u == "ALL" else {
                "GLTF": _ENGINE_CONVERSIONS["GLTF"],
                eng_u: _ENGINE_CONVERSIONS.get(eng_u, {}),
            },
        }
        (tmp_dir / CROWD_EXPORT_MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        written_files.append(CROWD_EXPORT_MANIFEST)

        # Atomic directory swap using unique mkdtemp backup + Windows-safe retry renames
        backup_root = None
        backup_prev = None
        if target_dir.exists():
            backup_root = Path(tempfile.mkdtemp(prefix=".angelo_crowd_bak_", dir=str(target_dir.parent)))
            require_write_path(backup_root, forbid_symlinks=True)
            backup_prev = backup_root / "prev"
            try:
                _rename_retry(target_dir, backup_prev)
            except OSError as exc:
                shutil.rmtree(backup_root, ignore_errors=True)
                raise RefusalError(
                    f"EXPORT_CROWD could not replace '{target_dir}' (files may be locked): {exc}",
                    code="EXPORT_FAILED",
                ) from exc
        try:
            _rename_retry(tmp_dir, target_dir)
            _restore_normal_dir_mode(target_dir)
        except OSError as exc:
            restore_note = ""
            if backup_prev is not None and backup_prev.exists() and not target_dir.exists():
                try:
                    _rename_retry(backup_prev, target_dir)
                except OSError as r_exc:
                    restore_note = f" Previous export preserved at '{backup_prev}' (restore failed: {r_exc})."
            raise RefusalError(
                f"EXPORT_CROWD swap failed for '{target_dir}': {exc}.{restore_note}",
                code="EXPORT_FAILED",
            ) from exc
        if backup_root is not None and backup_root.exists():
            try:
                shutil.rmtree(backup_root)
            except OSError as exc:
                warnings.append(f"Previous export backup left at '{backup_root}' (locked): {exc}")

        return {
            "output_dir": str(target_dir),
            "manifest": str(target_dir / CROWD_EXPORT_MANIFEST),
            "frames": int(tracks.shape[0]),
            "agent_count": int(tracks.shape[1]),
            "actors_exported": len(actors_manifest),
            "files_written": len(all_files),
            "written_paths": [str(target_dir / rel) for rel in all_files],
            "warnings": warnings,
        }
    except Exception:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def _read_mod_input(mod, name):
    tree = getattr(mod, "node_group", None)
    if tree is None:
        return None
    for it in tree.interface.items_tree:
        if getattr(it, "item_type", "SOCKET") == "SOCKET" and getattr(it, "in_out", "") == "INPUT" and it.name == name:
            ent = getattr(getattr(mod, "properties", None), "inputs", None)
            if ent is not None and hasattr(ent, it.identifier):
                return getattr(ent, it.identifier).value
            return mod.get(it.identifier)
    return None


def realize_crowd_agents(scene, host_obj, bank_col, depsgraph, *, agent_ids=None, max_count=MAX_REALIZE_OBJECTS):
    """Realize agents at the current frame into editable LOD0 mesh objects, unaffected by culling/thinning/LOD."""
    import bpy

    me = host_obj.data
    ids = read_host_ids(host_obj)
    n = len(ids)
    if n == 0:
        return [], 0, []

    skin = _read_attr_array(me, ATTR_SKIN, np.float32, width=4)
    top = _read_attr_array(me, ATTR_TOP, np.float32, width=4)
    bottom = _read_attr_array(me, ATTR_BOTTOM, np.float32, width=4)
    team = _read_attr_array(me, ATTR_TEAM, np.int32)
    hidden = _read_attr_array(me, ATTR_HIDDEN, bool)
    id_to_slot = {int(ids[i]): i for i in range(n)}
    wanted = set(int(v) for v in agent_ids) if agent_ids else None

    # Temporarily disable culling, viewport thinning, and distance LOD so requested/distant agents realize at LOD0!
    mod = host_obj.modifiers.get(CROWD_MODIFIER_NAME)
    saved_inputs = {}
    if mod is not None and mod.type == "NODES" and mod.node_group is not None:
        for k in ("Cull Viewport", "Cull Render", "Viewport Display", "Has Camera"):
            saved_inputs[k] = _read_mod_input(mod, k)
        set_crowd_modifier_inputs(
            mod,
            {"Cull Viewport": False, "Cull Render": False, "Viewport Display": 1.0, "Has Camera": False},
        )
        bpy.context.view_layer.update()
        eval_dg = bpy.context.evaluated_depsgraph_get()
    else:
        eval_dg = depsgraph

    candidates = []
    try:
        eval_obj = host_obj.evaluated_get(eval_dg)
        for inst in eval_dg.object_instances:
            if not inst.is_instance or inst.parent != eval_obj or inst.object is None or inst.object.type != "MESH":
                continue
            pid = int(inst.persistent_id[0]) if len(inst.persistent_id) > 0 else -1
            slot = id_to_slot.get(pid)
            if slot is None:
                continue
            if hidden[slot]:
                continue
            if wanted is not None and pid not in wanted:
                continue
            candidates.append((pid, slot, inst.object.data, inst.matrix_world.copy()))
    finally:
        if mod is not None and saved_inputs:
            set_crowd_modifier_inputs(mod, {k: v for k, v in saved_inputs.items() if v is not None})
            bpy.context.view_layer.update()

    if len(candidates) > int(max_count):
        raise RefusalError(
            f"REALIZE refused: {len(candidates)} agents exceed the {max_count} object safety cap. "
            "Pass specific 'agent_ids' or lower crowd count before realizing.",
            code="LIMIT_EXCEEDED",
        )

    found_ids = {pid for pid, _, _, _ in candidates}
    missing_ids = sorted(wanted - found_ids) if wanted is not None else []

    col_name = f"{host_obj.name}_Realized"
    out_col = bpy.data.collections.get(col_name)
    if out_col is None:
        out_col = bpy.data.collections.new(col_name)
        scene.collection.children.link(out_col)

    overrides = read_overrides(host_obj)
    created = []
    for pid, slot, pose_mesh, mat_w in candidates:
        new_me = pose_mesh.copy()
        new_me.name = f"{host_obj.name}_Agent_{pid}_Mesh"
        new_obj = bpy.data.objects.new(f"{host_obj.name}_Agent_{pid}", new_me)
        new_obj.matrix_world = mat_w
        new_obj[ATTR_SKIN] = tuple(float(c) for c in skin[slot])
        new_obj[ATTR_TOP] = tuple(float(c) for c in top[slot])
        new_obj[ATTR_BOTTOM] = tuple(float(c) for c in bottom[slot])
        new_obj[ATTR_TEAM] = int(team[slot])
        new_obj["angelo_crowd_source"] = host_obj.name
        new_obj["angelo_crowd_agent_id"] = int(pid)
        out_col.objects.link(new_obj)
        created.append(new_obj)
        ov = dict(overrides.get(str(pid)) or {})
        ov["hidden"] = True
        overrides[str(pid)] = ov
        hidden[slot] = True

    if created:
        write_overrides(host_obj, overrides)
        h_attr = me.attributes.get(ATTR_HIDDEN)
        if h_attr is not None:
            h_attr.data.foreach_set("value", hidden.astype(bool).ravel())
        me.update()

    return created, len(created), missing_ids
