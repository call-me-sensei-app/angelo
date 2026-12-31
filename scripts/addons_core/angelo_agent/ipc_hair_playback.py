# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cosserat strand geometry, coordinate transforms and playback."""

import json
import math
import numpy as np


_COSSERAT_REST_PROP = "_angelo_cosserat_rest_v1"
_COSSERAT_CACHE_PROP = "_angelo_cosserat_frames_v1"
_COSSERAT_HANDLER_INSTALLED = False


def _extract_hair_strands(groom_obj, depsgraph=None):
    """Extract world-space strand polylines (``first``, ``points``, ``thick``) from CURVES, CURVE, or Particle Hair MESH."""
    mw = np.asarray(groom_obj.matrix_world, dtype=np.float64)
    rot_t, trans = mw[:3, :3].T, mw[:3, 3]
    first = [0]
    pts_chunks = []
    thick_chunks = []
    has_thick = False

    if groom_obj.type == "CURVES":
        curves = groom_obj.data
        n_pts = len(curves.points)
        if n_pts == 0:
            raise ValueError(f"CURVES object {groom_obj.name!r} has no points")
        raw = np.empty(n_pts * 3, dtype=np.float64)
        curves.points.foreach_get("position", raw)
        world = raw.reshape(n_pts, 3) @ rot_t + trans
        rad_attr = curves.attributes.get("radius")
        rad_arr = None
        if rad_attr is not None and len(rad_attr.data) == n_pts:
            rad_arr = np.empty(n_pts, dtype=np.float64)
            rad_attr.data.foreach_get("value", rad_arr)
            med = float(np.median(rad_arr[rad_arr > 0])) if np.any(rad_arr > 0) else 0.0
            if med > 1e-8:
                rad_arr = np.clip(rad_arr / med, 0.25, 4.0)
                has_thick = True
            else:
                rad_arr = None
        for c in curves.curves:
            cnt = int(c.points_length)
            if cnt >= 2:
                s0 = int(c.first_point_index)
                pts_chunks.append(world[s0:s0 + cnt])
                if rad_arr is not None:
                    thick_chunks.append(rad_arr[s0:s0 + cnt])
                first.append(first[-1] + cnt)
    elif groom_obj.type == "CURVE":
        for sp in groom_obj.data.splines:
            if sp.type in ("POLY", "NURBS") and len(sp.points) >= 2:
                local = np.array([[p.co.x, p.co.y, p.co.z] for p in sp.points], dtype=np.float64)
                pts_chunks.append(local @ rot_t + trans)
                first.append(first[-1] + len(local))
            elif sp.type == "BEZIER" and len(sp.bezier_points) >= 2:
                local = np.array([[p.co.x, p.co.y, p.co.z] for p in sp.bezier_points], dtype=np.float64)
                pts_chunks.append(local @ rot_t + trans)
                first.append(first[-1] + len(local))
    elif groom_obj.type == "MESH":
        ps_idx = next((i for i, p in enumerate(groom_obj.particle_systems) if p.settings.type == "HAIR"), None)
        if ps_idx is None:
            raise ValueError(f"MESH {groom_obj.name!r} has no HAIR particle system")
        ps = groom_obj.particle_systems[ps_idx]
        pmod = next((m for m in groom_obj.modifiers if m.type == "PARTICLE_SYSTEM" and m.particle_system == ps), None)
        src_obj, src_mod, src_ps = groom_obj, pmod, ps
        if len(ps.particles) == 0:
            import bpy
            dg = depsgraph or (bpy.context.evaluated_depsgraph_get() if hasattr(bpy.context, "evaluated_depsgraph_get") else None)
            if dg is not None:
                eobj = groom_obj.evaluated_get(dg)
                if ps_idx < len(eobj.particle_systems):
                    src_obj = eobj
                    src_ps = eobj.particle_systems[ps_idx]
                    src_mod = eobj.modifiers.get(pmod.name) if pmod is not None else None
        for p in src_ps.particles:
            if len(p.hair_keys) >= 2:
                if src_mod is not None and hasattr(p.hair_keys[0], "co_object"):
                    local = np.array([tuple(k.co_object(src_obj, src_mod, p)) for k in p.hair_keys], dtype=np.float64)
                else:
                    local = np.array([tuple(k.co) for k in p.hair_keys], dtype=np.float64)
                pts_chunks.append(local @ rot_t + trans)
                first.append(first[-1] + len(local))
    else:
        raise ValueError(f"Unsupported hair object type {groom_obj.type!r}; expected CURVES, CURVE, or Particle Hair MESH")

    if not pts_chunks:
        raise ValueError(f"No valid hair strands (>= 2 points) found on {groom_obj.name!r}")
    thick = np.concatenate(thick_chunks) if (has_thick and len(thick_chunks) == len(pts_chunks)) else None
    return np.asarray(first, dtype=np.int32), np.vstack(pts_chunks), thick


def _write_hair_local_positions(groom_obj, first, local_pos, depsgraph=None):
    """Write simulated local-space strand points back to ``CURVES``, ``CURVE`` (POLY/NURBS/BEZIER), or Particle Hair."""
    if groom_obj.type == "CURVES":
        curves = groom_obj.data
        out_all = np.empty((len(curves.points), 3), dtype=np.float32)
        curves.points.foreach_get("position", out_all.ravel())
        ci = 0
        for c in curves.curves:
            cnt = int(c.points_length)
            if cnt >= 2:
                s0 = int(c.first_point_index)
                p0, p1 = int(first[ci]), int(first[ci + 1])
                out_all[s0:s0 + cnt] = local_pos[p0:p1].astype(np.float32)
                ci += 1
        curves.points.foreach_set("position", out_all.ravel())
        curves.update_tag()
        return True

    if groom_obj.type == "CURVE":
        ci = 0
        for sp in groom_obj.data.splines:
            if sp.type in ("POLY", "NURBS") and len(sp.points) >= 2:
                p0, p1 = int(first[ci]), int(first[ci + 1])
                for k, pt in enumerate(sp.points):
                    xyz = local_pos[p0 + k]
                    pt.co = (float(xyz[0]), float(xyz[1]), float(xyz[2]), float(pt.co.w))
                ci += 1
            elif sp.type == "BEZIER" and len(sp.bezier_points) >= 2:
                p0, p1 = int(first[ci]), int(first[ci + 1])
                for k, pt in enumerate(sp.bezier_points):
                    xyz = local_pos[p0 + k]
                    dx = float(xyz[0]) - float(pt.co.x)
                    dy = float(xyz[1]) - float(pt.co.y)
                    dz = float(xyz[2]) - float(pt.co.z)
                    pt.co = (float(xyz[0]), float(xyz[1]), float(xyz[2]))
                    pt.handle_left = (float(pt.handle_left.x) + dx, float(pt.handle_left.y) + dy, float(pt.handle_left.z) + dz)
                    pt.handle_right = (float(pt.handle_right.x) + dx, float(pt.handle_right.y) + dy, float(pt.handle_right.z) + dz)
                ci += 1
        groom_obj.data.update_tag()
        return True

    if groom_obj.type == "MESH":
        from mathutils import Vector
        import bpy

        ps_idx = next((i for i, p in enumerate(groom_obj.particle_systems) if p.settings.type == "HAIR"), None)
        if ps_idx is None:
            raise ValueError(f"MESH {groom_obj.name!r} has no HAIR particle system")
        ps = groom_obj.particle_systems[ps_idx]
        pmod = next((m for m in groom_obj.modifiers if m.type == "PARTICLE_SYSTEM" and m.particle_system == ps), None)
        targets = []
        if len(ps.particles) > 0:
            targets.append((groom_obj, pmod, ps))
        dg = depsgraph or (bpy.context.evaluated_depsgraph_get() if hasattr(bpy.context, "evaluated_depsgraph_get") else None)
        if dg is not None:
            eobj = groom_obj.evaluated_get(dg)
            if ps_idx < len(eobj.particle_systems) and len(eobj.particle_systems[ps_idx].particles) > 0:
                emod = eobj.modifiers.get(pmod.name) if pmod is not None else None
                targets.append((eobj, emod, eobj.particle_systems[ps_idx]))
        written = 0
        for dst_obj, dst_mod, dst_ps in targets:
            ci = 0
            for p in dst_ps.particles:
                if len(p.hair_keys) >= 2 and ci + 1 < len(first):
                    p0, p1 = int(first[ci]), int(first[ci + 1])
                    for k, hk in enumerate(p.hair_keys):
                        if p0 + k >= p1:
                            break
                        xyz = local_pos[p0 + k]
                        vec = Vector((float(xyz[0]), float(xyz[1]), float(xyz[2])))
                        if dst_mod is not None and hasattr(hk, "co_object_set"):
                            hk.co_object_set(dst_obj, dst_mod, p, vec)
                        else:
                            hk.co = vec
                        written += 1
                    ci += 1
        groom_obj.data.update_tag()
        if written == 0:
            raise ValueError(f"Failed to write simulated hair keys onto Particle Hair MESH {groom_obj.name!r}")
        return True

    raise ValueError(f"Unsupported hair writeback type {groom_obj.type!r}")


_COSSERAT_HANDLER_TAG = "angelo_cosserat_playback_v1"


def _install_cosserat_playback_handler():
    """Install a uniquely-tagged Blender frame_change handler to scrub baked Cosserat ``CURVES`` caches."""
    global _COSSERAT_HANDLER_INSTALLED
    import bpy

    def _angelo_cosserat_playback_handler(scene, _depsgraph=None):
        cf = int(scene.frame_current)
        for obj in bpy.data.objects:
            if obj.type != "CURVES" or obj.data is None:
                continue
            raw = obj.data.get(_COSSERAT_CACHE_PROP)
            if not raw:
                continue
            try:
                cache = json.loads(str(raw))
                sf = int(cache["start_frame"])
                frames_data = cache["frames"]
                if not frames_data:
                    continue
                idx = max(0, min(len(frames_data) - 1, cf - sf))
                arr = np.asarray(frames_data[idx], dtype=np.float32).reshape(-1, 3)
                if len(arr) == len(obj.data.points):
                    obj.data.points.foreach_set("position", arr.ravel())
                    obj.data.update_tag()
            except Exception:
                continue

    _angelo_cosserat_playback_handler._angelo_cosserat_handler_id = _COSSERAT_HANDLER_TAG
    if not any(getattr(h, "_angelo_cosserat_handler_id", None) == _COSSERAT_HANDLER_TAG for h in bpy.app.handlers.frame_change_post):
        bpy.app.handlers.frame_change_post.append(_angelo_cosserat_playback_handler)
    _COSSERAT_HANDLER_INSTALLED = True


def reset_ipc_cosserat_hair(groom_obj):
    """Restore a Cosserat-simulated groom back to its pre-simulation rest pose and clear baked frames."""
    if groom_obj is None or groom_obj.data is None:
        raise ValueError("Reset Cosserat hair requires a valid groom object")
    raw = groom_obj.data.get(_COSSERAT_REST_PROP)
    if not raw:
        return {"groom_object": groom_obj.name, "restored": False}
    payload = json.loads(str(raw))
    first = np.asarray(payload["first"], dtype=np.int32)
    rest_local = np.asarray(payload["local_pos"], dtype=np.float64).reshape(-1, 3)
    if groom_obj.type == "CURVE" and groom_obj.data.shape_keys is not None:
        for kb in [k for k in list(groom_obj.data.shape_keys.key_blocks) if k.name.startswith("AngeloCosserat_F")]:
            groom_obj.shape_key_remove(kb)
    _write_hair_local_positions(groom_obj, first, rest_local)
    if _COSSERAT_CACHE_PROP in groom_obj.data:
        del groom_obj.data[_COSSERAT_CACHE_PROP]
    return {"groom_object": groom_obj.name, "restored": True, "point_count": int(len(rest_local))}


def _quat_xyzw_from_rot3(r3):
    """Convert a 3x3 rotation matrix to a unit XYZW quaternion (matching ``physika_hair.h``)."""
    m00, m01, m02 = float(r3[0, 0]), float(r3[0, 1]), float(r3[0, 2])
    m10, m11, m12 = float(r3[1, 0]), float(r3[1, 1]), float(r3[1, 2])
    m20, m21, m22 = float(r3[2, 0]), float(r3[2, 1]), float(r3[2, 2])
    tr = m00 + m11 + m22
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        w = 0.25 * s
        x = (m21 - m12) / s
        y = (m02 - m20) / s
        z = (m10 - m01) / s
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(max(1e-12, 1.0 + m00 - m11 - m22)) * 2.0
        w = (m21 - m12) / s
        x = 0.25 * s
        y = (m01 + m10) / s
        z = (m02 + m20) / s
    elif m11 > m22:
        s = math.sqrt(max(1e-12, 1.0 + m11 - m00 - m22)) * 2.0
        w = (m02 - m20) / s
        x = (m01 + m10) / s
        y = 0.25 * s
        z = (m12 + m21) / s
    else:
        s = math.sqrt(max(1e-12, 1.0 + m22 - m00 - m11)) * 2.0
        w = (m10 - m01) / s
        x = (m02 + m20) / s
        y = (m12 + m21) / s
        z = 0.25 * s
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    return (x / n, y / n, z / n, w / n)


def _quat_mul_xyzw(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )
