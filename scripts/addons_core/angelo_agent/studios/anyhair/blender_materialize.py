# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 materializer for native C++20 volumetric head-hair and sculpted beard grooms."""

import bpy
from mathutils import Matrix
import numpy as np

from .presets import HAIR_STYLE_SPECS


def _set_curve_attr(cd, name, data_type, domain, prop, arr):
    attr = cd.attributes.get(name)
    if attr is not None and (attr.data_type != data_type or attr.domain != domain):
        cd.attributes.remove(attr)
        attr = None
    attr = attr or cd.attributes.new(name, data_type, domain)
    attr.data.foreach_set(prop, arr)
    return attr


def _compute_scalp_normals_for_curves(solved):
    """Compute per-curve outward scalp normals from ``root_triangle`` (fallback +Z)."""
    n_c = int(solved["curve_count"])
    sv = np.asarray(solved["scalp_verts"], dtype=np.float64)
    st = np.asarray(solved["scalp_tris"], dtype=np.int32)
    rt = np.asarray(solved["root_triangle"], dtype=np.int32)
    nrms = np.tile(np.array([[0.0, 0.0, 1.0]], dtype=np.float32), (n_c, 1))
    if len(st) > 0 and len(sv) > 0 and len(rt) == n_c:
        v0, v1, v2 = sv[st[:, 0]], sv[st[:, 1]], sv[st[:, 2]]
        fn = np.cross(v1 - v0, v2 - v0)
        fl = np.linalg.norm(fn, axis=1, keepdims=True)
        fn = np.where(fl > 1e-10, fn / np.maximum(fl, 1e-10), np.array([[0.0, 0.0, 1.0]]))
        valid = (rt >= 0) & (rt < len(fn))
        if np.any(valid):
            nrms[valid] = fn[rt[valid]].astype(np.float32)
    return nrms


def _build_volumetric_hair_material(name, shader_mode, base_color, *, style_preset="DEFAULT", on_alloc=None):
    """Principled Hair BSDF (Huang/Chiang) driven by ``HAIR_STYLE_SPECS`` + per-point ``groom_color`` & ``inner_ao``."""
    mat = bpy.data.materials.new(name)
    if on_alloc is not None:
        on_alloc("material", mat)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (560, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfHairPrincipled")
    bsdf.location = (260, 0)
    bsdf.model = "CHIANG" if shader_mode == "PRINCIPLED_HAIR_CHIANG" else "HUANG"
    bsdf.parametrization = "COLOR"
    sp = HAIR_STYLE_SPECS.get(str(style_preset or "DEFAULT").upper()) or HAIR_STYLE_SPECS["DEFAULT"]
    for sname, val in (
        ("Roughness", float(sp.get("roughness", 0.28))),
        ("Radial Roughness", float(sp.get("radial_roughness", 0.34))),
        ("Coat", float(sp.get("coat", 0.14))),
        ("IOR", float(sp.get("ior", 1.55))),
        ("Offset", 0.035),
        ("Random Color", float(sp.get("lock_variation", 0.25)) * 0.24),
        ("Random Roughness", 0.16),
    ):
        if sname in bsdf.inputs:
            bsdf.inputs[sname].default_value = val

    attr_col = nt.nodes.new("ShaderNodeAttribute")
    attr_col.attribute_name = "groom_color"
    attr_col.location = (-260, 120)

    attr_ao = nt.nodes.new("ShaderNodeAttribute")
    attr_ao.attribute_name = "inner_ao"
    attr_ao.location = (-460, -120)
    ao_map = nt.nodes.new("ShaderNodeMapRange")
    ao_map.clamp = True
    ao_map.location = (-240, -120)
    ao_map.inputs["From Min"].default_value = 0.0
    ao_map.inputs["From Max"].default_value = 1.0
    ao_map.inputs["To Min"].default_value = 0.52
    ao_map.inputs["To Max"].default_value = 1.0
    nt.links.new(attr_ao.outputs["Fac"], ao_map.inputs["Value"])

    mul = nt.nodes.new("ShaderNodeMix")
    mul.data_type = "RGBA"
    mul.blend_type = "MULTIPLY"
    mul.inputs["Factor"].default_value = 1.0
    mul.location = (20, 40)
    nt.links.new(attr_col.outputs["Color"], mul.inputs[6])
    nt.links.new(ao_map.outputs["Result"], mul.inputs[7])
    nt.links.new(mul.outputs[2], bsdf.inputs["Color"])

    h_info = nt.nodes.new("ShaderNodeHairInfo")
    h_info.location = (-20, -180)
    if "Random" in bsdf.inputs:
        nt.links.new(h_info.outputs["Random"], bsdf.inputs["Random"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    bc = tuple(float(c) for c in (base_color or (0.18, 0.11, 0.07))[:3])
    mat.diffuse_color = (bc[0], bc[1], bc[2], 1.0)
    return mat


def _build_matte_root_cap_material(name, base_color, *, on_alloc=None):
    """Matte under-scalp anti-baldness root cap shader (darkened linear albedo, zero spec glare)."""
    mat = bpy.data.materials.new(name)
    if on_alloc is not None:
        on_alloc("material", mat)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bc = tuple(float(np.clip(c * 0.45, 0.01, 0.85)) for c in (base_color or (0.18, 0.11, 0.07))[:3])
    bsdf.inputs["Base Color"].default_value = (bc[0], bc[1], bc[2], 1.0)
    bsdf.inputs["Roughness"].default_value = 0.92
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.06
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    mat.diffuse_color = (bc[0], bc[1], bc[2], 1.0)
    return mat


def _materialize_scalp_mesh(scene, name, solved, *, visible_root_cap=False, inset_cap_only=False,
                            base_color=(0.18, 0.11, 0.07), on_alloc=None):
    sv = np.asarray(solved["scalp_verts"], dtype=np.float32).copy()
    st = np.asarray(solved["scalp_tris"], dtype=np.int32)
    suv = np.asarray(solved["scalp_uv"], dtype=np.float32)
    if len(sv) == 0 or len(st) == 0:
        return None
    if inset_cap_only:
        # Restrict root cap to active hair-root triangles + 1-ring and inset inward by 1.5 mm so it never Z-fights.
        rt = np.asarray(solved.get("root_triangle", ()), dtype=np.int32)
        valid_rt = np.unique(rt[(rt >= 0) & (rt < len(st))])
        if len(valid_rt) == 0:
            return None
        used_v = np.unique(st[valid_rt].ravel())
        keep_f = np.any(np.isin(st, used_v), axis=1)
        st_sub = st[keep_f]
        if len(st_sub) == 0:
            return None
        uniq_v, inv = np.unique(st_sub.ravel(), return_inverse=True)
        sv = sv[uniq_v].copy()
        suv = suv[uniq_v].copy() if len(suv) == len(solved["scalp_verts"]) else suv
        st = inv.reshape(-1, 3).astype(np.int32)
        v0, v1, v2 = sv[st[:, 0]], sv[st[:, 1]], sv[st[:, 2]]
        fn = np.cross(v1 - v0, v2 - v0)
        vn = np.zeros_like(sv, dtype=np.float64)
        for ci in range(3):
            np.add.at(vn, st[:, ci], fn)
        vl = np.linalg.norm(vn, axis=1, keepdims=True)
        vn = np.where(vl > 1e-10, vn / np.maximum(vl, 1e-10), 0.0)
        sv = (sv.astype(np.float64) - vn * 0.0015).astype(np.float32)

    me = bpy.data.meshes.new(f"{name}_{'RootCap' if inset_cap_only else 'Scalp'}Mesh")
    if on_alloc is not None:
        on_alloc("mesh", me)
    me.from_pydata(sv.tolist(), [], st.tolist())
    me.update()
    for p in me.polygons:
        p.use_smooth = True
    uv_layer = me.uv_layers.new(name="UVMap", do_init=False)
    uv_layer.active = True
    uv_layer.active_render = True
    if len(suv) == len(sv):
        loop_vids = np.empty(len(me.loops), dtype=np.int32)
        me.loops.foreach_get("vertex_index", loop_vids)
        uv_layer.uv.foreach_set("vector", suv[loop_vids].astype(np.float32).ravel())
    s_obj = bpy.data.objects.new(f"{name}_{'RootCap' if inset_cap_only else 'Scalp'}", me)
    if on_alloc is not None:
        on_alloc("object", s_obj)
    scene.collection.objects.link(s_obj)
    s_obj["angelo_anyhair_scalp"] = not inset_cap_only
    s_obj["angelo_anyhair_root_cap"] = bool(visible_root_cap)
    if visible_root_cap:
        mat = _build_matte_root_cap_material(f"{name}_RootCapMat", base_color, on_alloc=on_alloc)
        me.materials.append(mat)
    else:
        s_obj.hide_render = True
        s_obj.display_type = "WIRE"
    return s_obj


def materialize_volumetric_groom(
    scene, solved, *, name="Angelo_VolumetricHair", shader_mode="PRINCIPLED_HAIR_HUANG",
    style_preset="DEFAULT", base_color=(0.18, 0.11, 0.07), scalp_object=None,
    create_guides_object=False, under_scalp_root_cap=False, hair_region_id=0, on_alloc=None,
):
    """Materialize a native C++20 volumetric head/beard groom into Blender 5.3 ``CURVES`` + binding scalp."""
    n_c = int(solved["curve_count"])
    n_p = int(solved["point_count"])
    offsets = np.asarray(solved["offsets"], dtype=np.int32)
    counts = np.diff(offsets).astype(np.int32)
    if n_c <= 0 or n_p <= 0 or len(counts) != n_c:
        raise ValueError("materialize_volumetric_groom: solved groom contains no valid curves")

    extra_objs = []
    bind_scalp = scalp_object
    root_cap_obj = None
    if bind_scalp is None:
        gen_scalp = _materialize_scalp_mesh(
            scene, name, solved, visible_root_cap=bool(under_scalp_root_cap),
            inset_cap_only=False, base_color=base_color, on_alloc=on_alloc,
        )
        if gen_scalp is not None:
            extra_objs.append(gen_scalp)
            bind_scalp = gen_scalp
            if under_scalp_root_cap:
                root_cap_obj = gen_scalp
    elif under_scalp_root_cap:
        root_cap_obj = _materialize_scalp_mesh(
            scene, name, solved, visible_root_cap=True, inset_cap_only=True,
            base_color=base_color, on_alloc=on_alloc,
        )
        if root_cap_obj is not None:
            extra_objs.append(root_cap_obj)

    cd = bpy.data.hair_curves.new(f"{name}_Curves")
    if on_alloc is not None:
        on_alloc("curves", cd)
    cd.add_curves(counts.tolist())
    pos_w = np.asarray(solved["positions"], dtype=np.float64).reshape(n_p, 3)
    surf_nrm_w = _compute_scalp_normals_for_curves(solved).astype(np.float64)
    # Express curve positions & normals in bind_scalp local space so Deform Curves on Surface tracks parent motion.
    use_parent_space = (
        bind_scalp is not None and bind_scalp.type == "MESH"
        and abs(float(bind_scalp.matrix_world.determinant())) > 1e-12
    )
    rad_scale = 1.0
    if use_parent_space:
        mw_p = bind_scalp.matrix_world
        inv_m = np.asarray(mw_p.inverted(), dtype=np.float64)
        pos_f32 = (pos_w @ inv_m[:3, :3].T + inv_m[:3, 3][None, :]).astype(np.float32)
        sn_l = surf_nrm_w @ np.asarray(mw_p.to_3x3().transposed(), dtype=np.float64).T
        sn_len = np.linalg.norm(sn_l, axis=1, keepdims=True)
        surf_nrm = np.where(sn_len > 1e-8, sn_l / np.maximum(sn_len, 1e-8), np.array([[0.0, 0.0, 1.0]])).astype(np.float32)
        # Compensate parent scale using cbrt(|det|) (exact inverse of groom_abc_export.py scale_est).
        det3 = abs(float(np.linalg.det(np.asarray(mw_p.to_3x3(), dtype=np.float64))))
        mean_sc = float(np.cbrt(max(det3, 1e-12)))
        if mean_sc > 1e-6:
            rad_scale = 1.0 / mean_sc
    else:
        pos_f32 = pos_w.astype(np.float32)
        surf_nrm = surf_nrm_w.astype(np.float32)
    cd.attributes["position"].data.foreach_set("vector", pos_f32.ravel())

    rad_f32 = np.maximum(np.asarray(solved["radius"], dtype=np.float32).reshape(n_p) * float(rad_scale), 1e-6)
    _set_curve_attr(cd, "radius", "FLOAT", "POINT", "value", rad_f32)
    _set_curve_attr(cd, "groom_width", "FLOAT", "POINT", "value", rad_f32 * 2.0)

    pt_rgba = np.clip(np.asarray(solved["source_color_rgba"], dtype=np.float32).reshape(n_p, 4), 0.0, 1.0)
    pt_rgba[:, 3] = 1.0
    _set_curve_attr(cd, "groom_color", "FLOAT_COLOR", "POINT", "color", pt_rgba.ravel())
    curve_rgba = pt_rgba[offsets[:-1]].copy()
    _set_curve_attr(cd, "strand_color", "FLOAT_COLOR", "CURVE", "color", curve_rgba.ravel())

    root_uv = np.asarray(solved["root_uv"], dtype=np.float32).reshape(n_c, 2)
    _set_curve_attr(cd, "groom_root_uv", "FLOAT2", "CURVE", "vector", root_uv.ravel())
    _set_curve_attr(cd, "surface_uv_coordinate", "FLOAT2", "CURVE", "vector", root_uv.ravel())
    _set_curve_attr(cd, "surface_normal", "FLOAT_VECTOR", "CURVE", "vector", surf_nrm.ravel())

    reg_id = int(hair_region_id if solved.get("groom_mode") != "FACIAL_HAIR" else max(2, int(hair_region_id)))
    reg_arr = np.full(n_c, reg_id, dtype=np.int32)
    _set_curve_attr(cd, "hair_region_id", "INT", "CURVE", "value", reg_arr)
    _set_curve_attr(cd, "groom_group_id", "INT", "CURVE", "value", reg_arr)
    _set_curve_attr(cd, "groom_guide", "INT", "CURVE", "value", np.asarray(solved["groom_guide"], dtype=np.int32))
    _set_curve_attr(cd, "macro_lock_id", "INT", "CURVE", "value", np.asarray(solved["lock_id"], dtype=np.int32))
    _set_curve_attr(cd, "volume_layer", "INT", "CURVE", "value", np.asarray(solved["volume_layer"], dtype=np.int32))
    _set_curve_attr(cd, "density_key", "FLOAT", "CURVE", "value", np.asarray(solved["density_key"], dtype=np.float32))
    _set_curve_attr(cd, "flyaway_key", "FLOAT", "CURVE", "value", np.asarray(solved["flyaway_key"], dtype=np.float32))
    _set_curve_attr(cd, "xpbd_root_triangle", "INT", "CURVE", "value", np.asarray(solved["root_triangle"], dtype=np.int32))
    _set_curve_attr(cd, "xpbd_root_barycentric", "FLOAT_VECTOR", "CURVE", "vector",
                    np.asarray(solved["root_barycentric"], dtype=np.float32).reshape(n_c, 3).ravel())
    _set_curve_attr(cd, "scalp_gather_end", "INT", "CURVE", "value", np.asarray(solved["scalp_gather_end"], dtype=np.int32))
    _set_curve_attr(cd, "clump_offset", "FLOAT_VECTOR", "POINT", "vector",
                    np.asarray(solved["clump_offset_xyz"], dtype=np.float32).reshape(n_p, 3).ravel())
    _set_curve_attr(cd, "finish_allowance", "FLOAT", "POINT", "value", np.asarray(solved["finish_allowance"], dtype=np.float32))
    _set_curve_attr(cd, "outward_allowance", "FLOAT", "POINT", "value", np.asarray(solved["outward_allowance"], dtype=np.float32))
    _set_curve_attr(cd, "inner_ao", "FLOAT", "POINT", "value", np.asarray(solved["inner_ao"], dtype=np.float32))
    _set_curve_attr(cd, "xpbd_bind_u", "FLOAT", "POINT", "value", np.asarray(solved["xpbd_bind_u"], dtype=np.float32))

    if bind_scalp is not None and bind_scalp.type == "MESH":
        cd.surface = bind_scalp
        uv_name = bind_scalp.data.uv_layers.active.name if bind_scalp.data.uv_layers.active else "UVMap"
        if bind_scalp.data.uv_layers.get(uv_name) is not None:
            cd.surface_uv_map = uv_name

    obj = bpy.data.objects.new(name, cd)
    if on_alloc is not None:
        on_alloc("object", obj)
    scene.collection.objects.link(obj)
    if use_parent_space:
        obj.parent = bind_scalp
        obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.matrix_basis = Matrix.Identity(4)
    obj["angelo_mesh_to_hair_v1"] = True
    obj["angelo_mesh_to_hair_v2"] = True
    obj["angelo_anyhair_volumetric"] = True
    obj["angelo_groom_mode"] = str(solved.get("groom_mode", "HEAD_HAIR"))
    obj["angelo_macro_locks"] = int(solved.get("macro_lock_count", 0))
    if bind_scalp is not None:
        obj["angelo_scalp_object"] = bind_scalp.name
    if root_cap_obj is not None:
        obj["angelo_root_cap_object"] = root_cap_obj.name
        if use_parent_space and root_cap_obj is not bind_scalp:
            root_cap_obj.parent = bind_scalp
            root_cap_obj.matrix_parent_inverse = bind_scalp.matrix_world.inverted()

    if shader_mode != "NONE":
        mat = _build_volumetric_hair_material(
            f"{name}_HairMat", shader_mode, base_color, style_preset=style_preset, on_alloc=on_alloc,
        )
        cd.materials.append(mat)

    if create_guides_object:
        g_mask = np.asarray(solved["groom_guide"], dtype=np.int32) != 0
        if np.any(g_mask):
            g_counts = counts[g_mask]
            g_pt_mask = np.repeat(g_mask, counts)
            g_cd = bpy.data.hair_curves.new(f"{name}_GuidesCurves")
            if on_alloc is not None:
                on_alloc("curves", g_cd)
            g_cd.add_curves(g_counts.tolist())
            g_cd.attributes["position"].data.foreach_set("vector", pos_f32[g_pt_mask].ravel())
            _set_curve_attr(g_cd, "radius", "FLOAT", "POINT", "value", rad_f32[g_pt_mask])
            _set_curve_attr(g_cd, "groom_root_uv", "FLOAT2", "CURVE", "vector", root_uv[g_mask].ravel())
            _set_curve_attr(g_cd, "groom_guide", "INT", "CURVE", "value", np.ones(len(g_counts), dtype=np.int32))
            if bind_scalp is not None and bind_scalp.type == "MESH":
                g_cd.surface = bind_scalp
                if cd.surface_uv_map:
                    g_cd.surface_uv_map = cd.surface_uv_map
            g_obj = bpy.data.objects.new(f"{name}_Guides", g_cd)
            if on_alloc is not None:
                on_alloc("object", g_obj)
            scene.collection.objects.link(g_obj)
            if use_parent_space:
                g_obj.parent = bind_scalp
                g_obj.matrix_parent_inverse = Matrix.Identity(4)
                g_obj.matrix_basis = Matrix.Identity(4)
            g_obj["angelo_anyhair_guides"] = True
            g_obj.hide_viewport = True
            g_obj.hide_render = True
            extra_objs.append(g_obj)
    return obj, extra_objs
