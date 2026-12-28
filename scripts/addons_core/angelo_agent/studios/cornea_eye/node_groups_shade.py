# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 ``AngeloCorneaEye_IrisShade`` ShaderNodeGroup (seamless procedural iris + external texture blend)."""

from __future__ import annotations

from .node_groups import (
    CORNEA_GROUP_TAG,
    CORNEA_GROUP_VERSION,
    CORNEA_VERSION_PROP,
    UV_MAP_EYE,
    UV_MAP_GAZE,
    _add_socket,
    _comb_xyz,
    _math,
    _mix_c,
    _mix_f,
    _mix_v,
    _sep_xyz,
    _smoothstep,
    _vmath,
)
from .optics import UV_LIMBUS_RADIUS

SHADE_REQUIRED_INPUTS = (
    "Rho", "Q Stroma", "Dir U", "Dir V", "Pupil Mask", "Sclera Mask",
    "Iris Inner", "Iris Outer", "Limbal Color", "Sclera Color", "Sclera Redness",
    "Iris Image Color", "Iris Image Weight",
)
SHADE_REQUIRED_OUTPUTS = ("Base Color", "Iris Color")


def _populate_shade_group(ng):
    """Build seamless procedural stroma, wavy collarette, Voronoi crypts, limbal ring & sclera capillaries (zero atan2)."""
    ng.nodes.clear()
    for name, stype, default, lo, hi in (
        ("Rho", "NodeSocketFloat", 0.5, 0.0, 5.0),
        ("Q Stroma", "NodeSocketFloat", 0.5, 0.0, 1.0),
        ("Dir U", "NodeSocketFloat", 1.0, -1.0, 1.0),
        ("Dir V", "NodeSocketFloat", 0.0, -1.0, 1.0),
        ("Pupil Mask", "NodeSocketFloat", 0.0, 0.0, 1.0),
        ("Sclera Mask", "NodeSocketFloat", 0.0, 0.0, 1.0),
        ("Iris Inner", "NodeSocketColor", (0.28, 0.42, 0.44, 1.0), None, None),
        ("Iris Outer", "NodeSocketColor", (0.07, 0.22, 0.46, 1.0), None, None),
        ("Limbal Color", "NodeSocketColor", (0.018, 0.045, 0.10, 1.0), None, None),
        ("Sclera Color", "NodeSocketColor", (0.88, 0.85, 0.83, 1.0), None, None),
        ("Sclera Redness", "NodeSocketFloat", 0.20, 0.0, 1.0),
        ("Iris Image Color", "NodeSocketColor", (0.2, 0.35, 0.5, 1.0), None, None),
        ("Iris Image Weight", "NodeSocketFloat", 0.0, 0.0, 1.0),
    ):
        _add_socket(ng, name, "INPUT", stype, default, min_val=lo, max_val=hi)
    _add_socket(ng, "Base Color", "OUTPUT", "NodeSocketColor")
    _add_socket(ng, "Iris Color", "OUTPUT", "NodeSocketColor")

    g_in = ng.nodes.new("NodeGroupInput")
    g_in.location = (-1200, 0)
    g_out = ng.nodes.new("NodeGroupOutput")
    g_out.location = (1100, 0)

    rho = g_in.outputs["Rho"]
    q_stroma = g_in.outputs["Q Stroma"]
    dir_u = g_in.outputs["Dir U"]
    dir_v = g_in.outputs["Dir V"]
    pupil_mask = g_in.outputs["Pupil Mask"]
    sclera_mask = g_in.outputs["Sclera Mask"]

    # Dual-scale radial stroma fibers (coarse rays + crisp fine striations)
    fiber_vec_lo = _comb_xyz(ng, _math(ng, "MULTIPLY", dir_u, 10.0), _math(ng, "MULTIPLY", dir_v, 10.0), _math(ng, "MULTIPLY", q_stroma, 1.4), loc=(-820, 320))
    n_fib_lo = ng.nodes.new("ShaderNodeTexNoise")
    n_fib_lo.inputs["Scale"].default_value = 2.6
    n_fib_lo.inputs["Detail"].default_value = 6.0
    n_fib_lo.inputs["Roughness"].default_value = 0.68
    n_fib_lo.location = (-600, 320)
    ng.links.new(fiber_vec_lo, n_fib_lo.inputs["Vector"])

    fiber_vec_hi = _comb_xyz(ng, _math(ng, "MULTIPLY", dir_u, 28.0), _math(ng, "MULTIPLY", dir_v, 28.0), _math(ng, "MULTIPLY", q_stroma, 2.0), loc=(-820, 140))
    n_fib_hi = ng.nodes.new("ShaderNodeTexNoise")
    n_fib_hi.inputs["Scale"].default_value = 3.6
    n_fib_hi.inputs["Detail"].default_value = 7.0
    n_fib_hi.inputs["Roughness"].default_value = 0.72
    n_fib_hi.location = (-600, 140)
    ng.links.new(fiber_vec_hi, n_fib_hi.inputs["Vector"])

    fib_comb = _mix_f(ng, 0.45, n_fib_lo.outputs["Fac"], n_fib_hi.outputs["Fac"], loc=(-380, 220))
    fib_contrast = _smoothstep(ng, 0.24, 0.76, fib_comb, loc=(-220, 220))

    # Organic wavy collarette ring around q_c ~ 0.32
    col_vec = _comb_xyz(ng, _math(ng, "MULTIPLY", dir_u, 5.5), _math(ng, "MULTIPLY", dir_v, 5.5), 0.25, loc=(-820, 520))
    n_col = ng.nodes.new("ShaderNodeTexNoise")
    n_col.inputs["Scale"].default_value = 1.8
    n_col.inputs["Detail"].default_value = 4.0
    n_col.location = (-600, 520)
    ng.links.new(col_vec, n_col.inputs["Vector"])
    qc = _math(ng, "MULTIPLY_ADD", _math(ng, "SUBTRACT", n_col.outputs["Fac"], 0.5), 0.14, 0.32, loc=(-380, 520))
    col_band = _smoothstep(ng, 0.0, 0.13, _math(ng, "ABSOLUTE", _math(ng, "SUBTRACT", q_stroma, qc)), to_min=1.0, to_max=0.0, loc=(-200, 520))

    # Voronoi crypts in mid-stroma
    v_crypt = ng.nodes.new("ShaderNodeTexVoronoi")
    v_crypt.feature = "F1"
    v_crypt.inputs["Scale"].default_value = 2.4
    v_crypt.location = (-600, 700)
    ng.links.new(fiber_vec_lo, v_crypt.inputs["Vector"])
    crypt_dark = _math(ng, "MULTIPLY", _smoothstep(ng, 0.10, 0.42, v_crypt.outputs["Distance"], to_min=0.58, to_max=0.0), _smoothstep(ng, 0.14, 0.50, q_stroma), loc=(-320, 700))

    # Stroma color mix + collarette + crypts + limbal ring (attenuated by 1 - image_weight)
    stroma_t = _math(ng, "ADD", _math(ng, "MULTIPLY", q_stroma, 0.68), _math(ng, "MULTIPLY", _math(ng, "SUBTRACT", fib_contrast, 0.5), 0.72), clamp=True, loc=(-40, 220))
    iris_c0 = _mix_c(ng, stroma_t, g_in.outputs["Iris Inner"], g_in.outputs["Iris Outer"], loc=(140, 220))
    fiber_hi_mask = _math(ng, "MULTIPLY", _smoothstep(ng, 0.58, 0.92, n_fib_hi.outputs["Fac"]), 0.36, clamp=True, loc=(-40, 360))
    iris_c1 = _mix_c(ng, _math(ng, "MAXIMUM", _math(ng, "MULTIPLY", col_band, 0.48), fiber_hi_mask), iris_c0, g_in.outputs["Iris Inner"], loc=(320, 280))
    iris_c2 = _mix_c(ng, _math(ng, "MAXIMUM", crypt_dark, _math(ng, "MULTIPLY", _smoothstep(ng, 0.45, 0.15, fib_contrast), 0.42)), iris_c1, g_in.outputs["Limbal Color"], loc=(500, 280))

    img_w = _math(ng, "MINIMUM", _math(ng, "MAXIMUM", g_in.outputs["Iris Image Weight"], 0.0), 1.0, loc=(140, 560))
    one_minus_w = _math(ng, "SUBTRACT", 1.0, img_w, clamp=True, loc=(320, 560))
    limbal_fac = _math(ng, "MULTIPLY", _smoothstep(ng, 0.76, 0.99, rho), _math(ng, "MULTIPLY", _math(ng, "SUBTRACT", 1.0, sclera_mask), one_minus_w), loc=(500, 480))
    proc_iris = _mix_c(ng, _math(ng, "MULTIPLY", limbal_fac, 0.92, clamp=True), iris_c2, g_in.outputs["Limbal Color"], loc=(680, 340))

    iris_blended = _mix_c(ng, img_w, proc_iris, g_in.outputs["Iris Image Color"], loc=(740, 180))
    pupil_dark_w = _math(ng, "MULTIPLY", pupil_mask, _mix_f(ng, img_w, 0.996, 0.92), clamp=True, loc=(740, 20))
    iris_final = _mix_c(ng, pupil_dark_w, iris_blended, (0.002, 0.002, 0.003, 1.0), loc=(900, 60))

    # Sclera radial capillary tint
    cap_vec = _comb_xyz(ng, _math(ng, "MULTIPLY", dir_u, 9.0), _math(ng, "MULTIPLY", dir_v, 9.0), _math(ng, "MULTIPLY", rho, 1.8), loc=(-600, -340))
    n_cap = ng.nodes.new("ShaderNodeTexNoise")
    n_cap.noise_type = "RIDGED_MULTIFRACTAL"
    n_cap.inputs["Scale"].default_value = 2.6
    n_cap.inputs["Detail"].default_value = 5.0
    n_cap.location = (-400, -340)
    ng.links.new(cap_vec, n_cap.inputs["Vector"])
    canthus = _math(ng, "MULTIPLY_ADD", _math(ng, "ABSOLUTE", dir_u), 0.4, 0.6, loc=(-400, -520))
    periph = _math(ng, "MULTIPLY", _smoothstep(ng, 1.15, 2.05, rho), canthus, loc=(-200, -440))
    vein_w = _math(ng, "MULTIPLY", _math(ng, "MULTIPLY", periph, g_in.outputs["Sclera Redness"]), _math(ng, "MULTIPLY_ADD", n_cap.outputs["Fac"], 0.65, 0.35), clamp=True, loc=(60, -380))
    sclera_col = _mix_c(ng, vein_w, g_in.outputs["Sclera Color"], (0.75, 0.20, 0.18, 1.0), loc=(420, -340))

    base_col = _mix_c(ng, sclera_mask, iris_final, sclera_col, loc=(920, -100))

    ng.links.new(base_col, g_out.inputs["Base Color"])
    ng.links.new(iris_blended, g_out.inputs["Iris Color"])
    ng[CORNEA_VERSION_PROP] = CORNEA_GROUP_VERSION
    ng[CORNEA_GROUP_TAG] = True


def _add_frame_interface(ng):
    _add_socket(ng, "Limbus Radius", "INPUT", "NodeSocketFloat", 0.00585, min_val=0.0005, max_val=0.05)
    _add_socket(ng, "Cornea Radius", "INPUT", "NodeSocketFloat", 0.0078, min_val=0.001, max_val=0.06)
    _add_socket(ng, "Cornea Center A", "INPUT", "NodeSocketFloat", 0.00532, min_val=-0.05, max_val=0.05)
    _add_socket(ng, "Iris Plane A", "INPUT", "NodeSocketFloat", 0.00992, min_val=-0.05, max_val=0.05)
    _add_socket(ng, "Bake View", "INPUT", "NodeSocketFloat", 0.0, min_val=0.0, max_val=1.0)
    for out_name, stype in (
        ("Cornea Normal", "NodeSocketVector"),
        ("View Vector", "NodeSocketVector"),
        ("Gaze F", "NodeSocketVector"),
        ("Axis Eu", "NodeSocketVector"),
        ("Axis Ev", "NodeSocketVector"),
        ("Lateral S", "NodeSocketVector"),
        ("Height H", "NodeSocketFloat"),
        ("Front Mask", "NodeSocketFloat"),
    ):
        _add_socket(ng, out_name, "OUTPUT", stype)


def _populate_frame_object_group(ng):
    """Exact object-space ``-Y`` forward gaze frame transformed into world space."""
    ng.nodes.clear()
    _add_frame_interface(ng)
    g_in = ng.nodes.new("NodeGroupInput")
    g_in.location = (-900, 0)
    g_out = ng.nodes.new("NodeGroupOutput")
    g_out.location = (600, 0)

    geom = ng.nodes.new("ShaderNodeNewGeometry")
    geom.location = (-900, 260)
    tc = ng.nodes.new("ShaderNodeTexCoord")
    tc.location = (-900, -240)

    def _obj_to_world_vec(vec_const, y_loc):
        vt = ng.nodes.new("ShaderNodeVectorTransform")
        vt.vector_type = "VECTOR"
        vt.convert_from = "OBJECT"
        vt.convert_to = "WORLD"
        vt.location = (-560, y_loc)
        vt.inputs["Vector"].default_value = vec_const
        return _vmath(ng, "NORMALIZE", vt.outputs["Vector"], loc=(-320, y_loc))

    f_w = _obj_to_world_vec((0.0, -1.0, 0.0), 220)
    eu_w = _obj_to_world_vec((1.0, 0.0, 0.0), 60)
    ev_w = _obj_to_world_vec((0.0, 0.0, 1.0), -100)

    px, py, pz = _sep_xyz(ng, tc.outputs["Object"], loc=(-560, -280))
    a_val = _math(ng, "MULTIPLY", py, -1.0, loc=(-320, -260))
    h_val = _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", a_val, g_in.outputs["Iris Plane A"], loc=(-120, -260)), 0.0, loc=(80, -260))
    front_m = _math(ng, "GREATER_THAN", a_val, 0.0, loc=(80, -380))
    lat_s = _comb_xyz(ng, px, pz, 0.0, loc=(80, -140))

    v_eff = _vmath(ng, "NORMALIZE", _mix_v(ng, g_in.outputs["Bake View"], geom.outputs["Incoming"], f_w, loc=(80, 260)), loc=(280, 260))

    ng.links.new(geom.outputs["Normal"], g_out.inputs["Cornea Normal"])
    ng.links.new(v_eff, g_out.inputs["View Vector"])
    ng.links.new(f_w, g_out.inputs["Gaze F"])
    ng.links.new(eu_w, g_out.inputs["Axis Eu"])
    ng.links.new(ev_w, g_out.inputs["Axis Ev"])
    ng.links.new(lat_s, g_out.inputs["Lateral S"])
    ng.links.new(h_val, g_out.inputs["Height H"])
    ng.links.new(front_m, g_out.inputs["Front Mask"])
    ng[CORNEA_VERSION_PROP] = CORNEA_GROUP_VERSION
    ng[CORNEA_GROUP_TAG] = True


def _populate_frame_uv_group(ng):
    """Skinned / single-mesh UV-tangent gaze frame with packed ``[0, 1]`` ``AngeloEyeGaze`` (glTF V-flip safe)."""
    ng.nodes.clear()
    _add_frame_interface(ng)
    g_in = ng.nodes.new("NodeGroupInput")
    g_in.location = (-1180, -120)
    g_out = ng.nodes.new("NodeGroupOutput")
    g_out.location = (760, 0)

    geom = ng.nodes.new("ShaderNodeNewGeometry")
    geom.location = (-1180, 320)
    uv_eye = ng.nodes.new("ShaderNodeUVMap")
    uv_eye.uv_map = UV_MAP_EYE
    uv_eye.location = (-1180, -360)
    uv_gaze = ng.nodes.new("ShaderNodeUVMap")
    uv_gaze.uv_map = UV_MAP_GAZE
    uv_gaze.location = (-1180, -540)

    nm_t = ng.nodes.new("ShaderNodeNormalMap")
    nm_t.space = "TANGENT"
    nm_t.uv_map = UV_MAP_EYE
    nm_t.inputs["Strength"].default_value = 1.0
    nm_t.inputs["Color"].default_value = (1.0, 0.5, 0.5, 1.0)
    nm_t.location = (-900, 180)
    t_w = _vmath(ng, "NORMALIZE", nm_t.outputs["Normal"], loc=(-680, 180))

    nm_b = ng.nodes.new("ShaderNodeNormalMap")
    nm_b.space = "TANGENT"
    nm_b.uv_map = UV_MAP_EYE
    nm_b.inputs["Strength"].default_value = 1.0
    nm_b.inputs["Color"].default_value = (0.5, 1.0, 0.5, 1.0)
    nm_b.location = (-900, -20)
    b_w = _vmath(ng, "NORMALIZE", nm_b.outputs["Normal"], loc=(-680, -20))

    # Unpack [0, 1] AngeloEyeGaze -> signed [-0.998, 0.998]
    gx_u, gy_v, _ = _sep_xyz(ng, uv_gaze.outputs["UV"], loc=(-900, -540))
    gx = _math(ng, "MINIMUM", _math(ng, "MAXIMUM", _math(ng, "MULTIPLY_ADD", gx_u, 2.0, -1.0), -0.998), 0.998, loc=(-680, -480))
    gy = _math(ng, "MINIMUM", _math(ng, "MAXIMUM", _math(ng, "MULTIPLY_ADD", gy_v, 2.0, -1.0), -0.998), 0.998, loc=(-680, -600))
    g2 = _math(ng, "MINIMUM", _math(ng, "ADD", _math(ng, "MULTIPLY", gx, gx), _math(ng, "MULTIPLY", gy, gy)), 0.998, loc=(-460, -540))
    gz = _math(ng, "SQRT", _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", 1.0, g2), 0.0), loc=(-280, -540))

    f_sum = _vmath(
        ng, "ADD",
        _vmath(ng, "ADD", _vmath(ng, "SCALE", t_w, scale=gx, loc=(-240, 160)), _vmath(ng, "SCALE", b_w, scale=gy, loc=(-240, 0)), loc=(-40, 80)),
        _vmath(ng, "SCALE", geom.outputs["Normal"], scale=gz, loc=(-240, -160)),
        loc=(140, 80),
    )
    f_w = _vmath(ng, "NORMALIZE", f_sum, loc=(320, 80))

    ft = _vmath(ng, "DOT_PRODUCT", f_w, t_w, loc=(-40, 260))
    eu_w = _vmath(ng, "NORMALIZE", _vmath(ng, "SUBTRACT", t_w, _vmath(ng, "SCALE", f_w, scale=ft, loc=(120, 260)), loc=(280, 260)), loc=(440, 260))
    fxe = _vmath(ng, "CROSS_PRODUCT", f_w, eu_w, loc=(280, -40))
    b_dot = _vmath(ng, "DOT_PRODUCT", b_w, fxe, loc=(420, -40))
    ev_sign = _mix_f(ng, _math(ng, "LESS_THAN", b_dot, 0.0, loc=(420, -160)), 1.0, -1.0, loc=(560, -160))
    ev_w = _vmath(ng, "NORMALIZE", _vmath(ng, "SCALE", fxe, scale=ev_sign, loc=(560, -40)), loc=(660, -40))

    u0, v0, _ = _sep_xyz(ng, uv_eye.outputs["UV"], loc=(-900, -340))
    uv_scale = _math(ng, "DIVIDE", g_in.outputs["Limbus Radius"], UV_LIMBUS_RADIUS, loc=(-680, -240))
    su = _math(ng, "MULTIPLY", _math(ng, "SUBTRACT", u0, 0.5, loc=(-680, -340)), uv_scale, loc=(-460, -320))
    sv = _math(ng, "MULTIPLY", _math(ng, "SUBTRACT", v0, 0.5, loc=(-680, -410)), uv_scale, loc=(-460, -400))
    lat_s = _comb_xyz(ng, su, sv, 0.0, loc=(-220, -360))
    s2 = _math(ng, "ADD", _math(ng, "MULTIPLY", su, su), _math(ng, "MULTIPLY", sv, sv), loc=(-220, -440))

    rc2 = _math(ng, "MULTIPLY", g_in.outputs["Cornea Radius"], g_in.outputs["Cornea Radius"], loc=(-460, -200))
    dome_z = _math(ng, "SQRT", _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", rc2, s2), 0.0), loc=(-20, -360))
    a_dome = _math(ng, "ADD", g_in.outputs["Cornea Center A"], dome_z, loc=(160, -360))
    h_val = _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", a_dome, g_in.outputs["Iris Plane A"], loc=(340, -360)), 0.0, loc=(520, -360))

    ndf = _vmath(ng, "DOT_PRODUCT", geom.outputs["Normal"], f_w, loc=(320, -480))
    in_front_hemi = _math(ng, "GREATER_THAN", ndf, -0.05, loc=(460, -480))
    in_front_rad = _math(ng, "LESS_THAN", _math(ng, "SQRT", s2), _math(ng, "MULTIPLY", g_in.outputs["Limbus Radius"], 1.16), loc=(460, -580))
    front_m = _math(ng, "MULTIPLY", in_front_hemi, in_front_rad, loc=(620, -520))

    v_eff = _vmath(ng, "NORMALIZE", _mix_v(ng, g_in.outputs["Bake View"], geom.outputs["Incoming"], f_w, loc=(380, 380)), loc=(560, 380))

    ng.links.new(geom.outputs["Normal"], g_out.inputs["Cornea Normal"])
    ng.links.new(v_eff, g_out.inputs["View Vector"])
    ng.links.new(f_w, g_out.inputs["Gaze F"])
    ng.links.new(eu_w, g_out.inputs["Axis Eu"])
    ng.links.new(ev_w, g_out.inputs["Axis Ev"])
    ng.links.new(lat_s, g_out.inputs["Lateral S"])
    ng.links.new(h_val, g_out.inputs["Height H"])
    ng.links.new(front_m, g_out.inputs["Front Mask"])
    ng[CORNEA_VERSION_PROP] = CORNEA_GROUP_VERSION
    ng[CORNEA_GROUP_TAG] = True


def export_flattened_material_graph(mat) -> dict:
    """Flatten a material + nested ShaderNodeGroups into ``{nodes, links}`` for ``node_graph_rules`` auditing."""
    nodes_out = []
    links_out = []

    def _walk(tree, prefix):
        group_io = {}
        for nd in tree.nodes:
            nid = f"{prefix}{nd.name}"
            if nd.bl_idname == "ShaderNodeGroup" and nd.node_tree is not None:
                sub_p = f"{nid}::"
                sub_in, sub_out = _walk(nd.node_tree, sub_p)
                group_io[nd.name] = (sub_in, sub_out)
                continue
            nodes_out.append({
                "id": nid,
                "type": nd.bl_idname,
                "settings": {
                    "target": getattr(nd, "target", None),
                    "operation": getattr(nd, "operation", None),
                    "mode": getattr(nd, "mode", None),
                    "attribute_type": getattr(nd, "attribute_type", None),
                    "convert_from": getattr(nd, "convert_from", None),
                    "convert_to": getattr(nd, "convert_to", None),
                },
            })
        g_in_id = f"{prefix}Group Input"
        g_out_id = f"{prefix}Group Output"
        for lk in tree.links:
            fn, fs = lk.from_node, lk.from_socket.name
            tn, ts = lk.to_node, lk.to_socket.name
            src_id = group_io[fn.name][1] if fn.name in group_io else f"{prefix}{fn.name}"
            dst_id = group_io[tn.name][0] if tn.name in group_io else f"{prefix}{tn.name}"
            links_out.append({"from_node": src_id, "from_socket": fs, "to_node": dst_id, "to_socket": ts})
        return g_in_id, g_out_id

    _walk(mat.node_tree, "")
    return {"nodes": nodes_out, "links": links_out}


__all__ = (
    "SHADE_REQUIRED_INPUTS",
    "SHADE_REQUIRED_OUTPUTS",
    "_populate_frame_object_group",
    "_populate_frame_uv_group",
    "_populate_shade_group",
    "export_flattened_material_graph",
)
