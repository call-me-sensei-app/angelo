# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deep EXR multi-hit ray-peeling tracer and Principled BSDF sample shading."""

import bmesh
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

from .refusal_codes import RefusalError

MAX_DEEP_MESH_OBJECTS = 512
MAX_DEEP_RAY_BUDGET = 8_000_000


def _extract_material_props(obj):
    """Extract Base Color, Emission, Alpha, Roughness, and Metallic from ``obj``'s active material."""
    base_color = np.array([0.72, 0.72, 0.72], dtype=np.float32)
    emission = np.array([0.0, 0.0, 0.0], dtype=np.float32)
    alpha = 1.0
    roughness = 0.5
    metallic = 0.0

    mat = getattr(obj, "active_material", None)
    if mat is None and getattr(obj, "data", None) is not None:
        mats = getattr(obj.data, "materials", ()) or ()
        mat = next((m for m in mats if m is not None), None)
    if mat is None:
        return {
            "base_color": base_color, "emission": emission,
            "alpha": alpha, "roughness": roughness, "metallic": metallic,
        }

    nt = getattr(mat, "node_tree", None) if getattr(mat, "use_nodes", False) else None
    bsdf = None
    emit_node = None
    if nt is not None:
        nodes = getattr(nt, "nodes", ()) or ()
        bsdf = next((n for n in nodes if getattr(n, "type", "") == "BSDF_PRINCIPLED"), None)
        emit_node = next((n for n in nodes if getattr(n, "type", "") == "EMISSION"), None)

    if bsdf is not None:
        bc_sock = bsdf.inputs.get("Base Color") if hasattr(bsdf.inputs, "get") else None
        if bc_sock is not None:
            if getattr(bc_sock, "is_linked", False) and getattr(bc_sock, "links", None):
                src_n = bc_sock.links[0].from_node
                if getattr(src_n, "type", "") == "TEX_IMAGE" and getattr(src_n, "image", None) is not None:
                    img = src_n.image
                    if getattr(img, "size", (0, 0))[0] > 0 and img.size[1] > 0:
                        try:
                            flat = np.empty(int(img.size[0]) * int(img.size[1]) * 4, dtype=np.float32)
                            img.pixels.foreach_get(flat)
                            base_color = flat.reshape((-1, 4))[:, :3].mean(axis=0).astype(np.float32)
                        except Exception:
                            base_color = np.array(bc_sock.default_value[:3], dtype=np.float32)
                    else:
                        base_color = np.array(bc_sock.default_value[:3], dtype=np.float32)
                else:
                    base_color = np.array(bc_sock.default_value[:3], dtype=np.float32)
            else:
                base_color = np.array(bc_sock.default_value[:3], dtype=np.float32)
        a_sock = bsdf.inputs.get("Alpha") if hasattr(bsdf.inputs, "get") else None
        if a_sock is not None:
            alpha = float(np.clip(float(a_sock.default_value), 0.0, 1.0))
        r_sock = bsdf.inputs.get("Roughness") if hasattr(bsdf.inputs, "get") else None
        if r_sock is not None:
            roughness = float(np.clip(float(r_sock.default_value), 0.02, 1.0))
        m_sock = bsdf.inputs.get("Metallic") if hasattr(bsdf.inputs, "get") else None
        if m_sock is not None:
            metallic = float(np.clip(float(m_sock.default_value), 0.0, 1.0))
        ec_sock = (bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")) if hasattr(bsdf.inputs, "get") else None
        es_sock = bsdf.inputs.get("Emission Strength") if hasattr(bsdf.inputs, "get") else None
        if ec_sock is not None:
            strength = float(es_sock.default_value) if es_sock is not None else 1.0
            if strength > 0.0:
                emission = np.maximum(0.0, np.array(ec_sock.default_value[:3], dtype=np.float32) * np.float32(strength))
    elif emit_node is not None:
        ec_sock = emit_node.inputs.get("Color") if hasattr(emit_node.inputs, "get") else None
        es_sock = emit_node.inputs.get("Strength") if hasattr(emit_node.inputs, "get") else None
        strength = float(es_sock.default_value) if es_sock is not None else 1.0
        if ec_sock is not None:
            emission = np.maximum(0.0, np.array(ec_sock.default_value[:3], dtype=np.float32) * np.float32(max(0.0, strength)))
            base_color = np.zeros(3, dtype=np.float32)
    else:
        dc = getattr(mat, "diffuse_color", None)
        if dc is not None and len(dc) >= 3:
            base_color = np.array(dc[:3], dtype=np.float32)
            if len(dc) >= 4:
                alpha = float(np.clip(float(dc[3]), 0.0, 1.0))

    return {
        "base_color": base_color, "emission": emission,
        "alpha": alpha, "roughness": roughness, "metallic": metallic,
    }


def _scene_key_light_dir(scene, vector_cls=None):
    """Return a normalized world-space directional key light vector from scene lights (or studio fallback)."""
    vec_cls = vector_cls if vector_cls is not None else Vector
    for o in getattr(scene, "objects", ()):
        if getattr(o, "type", "") == "LIGHT" and not getattr(o, "hide_render", False):
            ltype = getattr(getattr(o, "data", None), "type", "")
            mw = o.matrix_world
            if ltype == "SUN":
                ldir = -(mw.to_3x3() @ vec_cls((0.0, 0.0, -1.0)))
            else:
                ldir = mw.translation.copy()
            if ldir.length > 1e-6:
                return ldir.normalized()
    return vec_cls((0.45, -0.55, 0.70)).normalized()


def _shade_deep_sample(nrm, rdir, light_dir, mprops):
    """Evaluate directional + ambient + emission shading and alpha-premultiplied RGBA for a deep hit."""
    n = nrm.normalized() if nrm.length > 1e-6 else (-rdir)
    if n.dot(rdir) > 0.0:
        n = -n
    ndotl = max(0.0, float(n.dot(light_dir)))
    half_v = (light_dir - rdir)
    half_v = half_v.normalized() if half_v.length > 1e-6 else n
    ndoth = max(0.0, float(n.dot(half_v)))
    bc = mprops["base_color"]
    em = mprops["emission"]
    met = mprops["metallic"]
    rgh = mprops["roughness"]
    a = float(np.clip(mprops["alpha"], 0.0, 1.0))

    diff = bc * np.float32((0.22 + 0.78 * ndotl) * (1.0 - 0.55 * met))
    spec_pow = max(4.0, min(64.0, 2.0 / max(0.01, rgh * rgh)))
    spec_col = bc * np.float32(met) + np.float32(1.0 - met)
    spec = spec_col * np.float32((0.12 + 0.68 * met) * (ndoth ** spec_pow))
    rgb = np.maximum(0.0, diff + spec + em)
    return (float(rgb[0] * a), float(rgb[1] * a), float(rgb[2] * a), a)


def _get_active_depsgraph(depsgraph=None):
    if depsgraph is not None:
        return depsgraph
    try:
        import bpy as _bpy
        get_dg = getattr(getattr(_bpy, "context", None), "evaluated_depsgraph_get", None)
        if callable(get_dg):
            return get_dg()
    except Exception:
        pass
    return None


def _trace_deep_strata_full(scene, cam, w, h, max_slices, vector_cls=None, bvh_cls=None, bmesh_mod=None, depsgraph=None):
    """Trace multi-hit deep rays capturing real entry/exit ZFront/ZBack thickness and material-shaded RGBA."""
    vec_cls = vector_cls if vector_cls is not None else Vector
    bvh_t = bvh_cls if bvh_cls is not None else BVHTree
    bm_mod = bmesh_mod if bmesh_mod is not None else bmesh

    meshes = [o for o in scene.objects if o.type == "MESH" and not o.hide_render]
    n_meshes = len(meshes)
    if n_meshes > MAX_DEEP_MESH_OBJECTS:
        raise RefusalError(
            f"deep_exr_exchange exceeds renderable mesh budget ({n_meshes} > {MAX_DEEP_MESH_OBJECTS})",
            code="LIMIT_EXCEEDED",
        )
    frame_rays = int(w) * int(h) * max(1, n_meshes) * int(max_slices)
    if frame_rays > MAX_DEEP_RAY_BUDGET:
        raise RefusalError(
            f"deep_exr_exchange exceeds per-frame ray budget ({w}x{h}x{max(1, n_meshes)}x{max_slices} > {MAX_DEEP_RAY_BUDGET})",
            code="LIMIT_EXCEEDED",
        )

    dg = _get_active_depsgraph(depsgraph)
    bvhs = []
    for idx, o in enumerate(meshes, start=1):
        eval_obj = None
        src_mesh = o.data
        eval_mw = o.matrix_world
        if dg is not None and callable(getattr(o, "evaluated_get", None)):
            try:
                ev = o.evaluated_get(dg)
                if ev is not None and callable(getattr(ev, "to_mesh", None)):
                    em = ev.to_mesh()
                    if em is not None:
                        eval_obj = ev
                        src_mesh = em
                        eval_mw = getattr(ev, "matrix_world", o.matrix_world)
            except Exception:
                eval_obj = None
                src_mesh = o.data
                eval_mw = o.matrix_world
        bm = bm_mod.new()
        try:
            bm.from_mesh(src_mesh)
            bm_mod.ops.transform(bm, matrix=eval_mw, verts=bm.verts)
            if eval_mw.determinant() < 0.0:
                bm_mod.ops.reverse_faces(bm, faces=list(bm.faces))
            bm.normal_update()
            zs = [v.co for v in bm.verts]
            if zs:
                diag = (
                    vec_cls((max(v.x for v in zs), max(v.y for v in zs), max(v.z for v in zs)))
                    - vec_cls((min(v.x for v in zs), min(v.y for v in zs), min(v.z for v in zs)))
                ).length
            else:
                diag = 1.0
            thin_t = max(1e-4, min(0.05, 0.005 * max(0.1, diag)))
            mprops = _extract_material_props(o)
            bvhs.append((idx, o.name, bvh_t.FromBMesh(bm), mprops, thin_t))
        finally:
            bm.free()
            if eval_obj is not None and callable(getattr(eval_obj, "to_mesh_clear", None)):
                try:
                    eval_obj.to_mesh_clear()
                except Exception:
                    pass

    light_dir = _scene_key_light_dir(scene, vector_cls=vec_cls)
    frame = cam.data.view_frame(scene=scene)
    mw = cam.matrix_world
    top_r, bot_r, bot_l, top_l = (mw @ v for v in frame)
    orig = mw.translation

    depth_layers = np.full((max_slices, h, w), np.inf, dtype=np.float32)
    zback_layers = np.full((max_slices, h, w), np.inf, dtype=np.float32)
    rgba_layers = np.zeros((max_slices, h, w, 4), dtype=np.float32)
    obj_layers = np.zeros((max_slices, h, w), dtype=np.int32)
    sample_counts = np.zeros((h, w), dtype=np.int32)

    for py in range(h):
        ty = (py + 0.5) / float(h)
        left_p = top_l.lerp(bot_l, ty)
        right_p = top_r.lerp(bot_r, ty)
        for px in range(w):
            tx = (px + 0.5) / float(w)
            target_p = left_p.lerp(right_p, tx)
            rdir = (target_p - orig).normalized()
            samples = []
            for oid, _oname, bvh, mprops, thin_t in bvhs:
                raw_hits = []
                t_off = 0.0
                for _peel in range(max_slices * 2):
                    loc, nrm, _fi, dist = bvh.ray_cast(orig + rdir * t_off, rdir, 500.0)
                    if loc is None:
                        break
                    total_d = float(t_off + dist)
                    hit_n = nrm.copy() if nrm is not None else (-rdir)
                    raw_hits.append((total_d, hit_n, float(hit_n.dot(rdir)) < 0.0))
                    t_off = total_d + 1e-4

                i = 0
                while i < len(raw_hits):
                    zf, n_front, is_entry = raw_hits[i]
                    if is_entry and (i + 1) < len(raw_hits) and not raw_hits[i + 1][2]:
                        zb = max(zf, raw_hits[i + 1][0])
                        i += 2
                    else:
                        zb = zf + thin_t
                        i += 1
                    r_v, g_v, b_v, a_v = _shade_deep_sample(n_front, rdir, light_dir, mprops)
                    samples.append((zf, zb, oid, r_v, g_v, b_v, a_v))

            samples.sort(key=lambda item: item[0])
            cnt = min(max_slices, len(samples))
            sample_counts[py, px] = cnt
            for k in range(cnt):
                zf, zb, oid, r_v, g_v, b_v, a_v = samples[k]
                depth_layers[k, py, px] = zf
                zback_layers[k, py, px] = zb
                obj_layers[k, py, px] = oid
                rgba_layers[k, py, px, 0] = r_v
                rgba_layers[k, py, px, 1] = g_v
                rgba_layers[k, py, px, 2] = b_v
                rgba_layers[k, py, px, 3] = a_v

    return depth_layers, zback_layers, rgba_layers, obj_layers, sample_counts
