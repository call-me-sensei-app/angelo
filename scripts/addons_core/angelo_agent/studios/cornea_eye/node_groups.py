# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reusable versioned Blender 5.3 ShaderNodeGroups for Cornea Eye Studio (Frame & Refraction).

Four clean-room groups (eliminating double-refraction while staying strictly acyclic):
- ``AngeloCorneaEye_FrameObject``: exact object-space ``-Y`` gaze frame (rigid / bone-parented eyes).
- ``AngeloCorneaEye_FrameUV``: skinned UV-tangent gaze frame via ``NormalMap`` + packed ``[0, 1]`` ``AngeloEyeGaze``.
- ``AngeloCorneaEye_RefractUV``: NaN-free Snell refraction, sign-stable concave bowl, exact vesica SDF,
  ``Iris UV``, ``Caustic Normal`` ``N_eff``, ``Shading Normal``, masks & Fresnel (evaluated ONCE per pixel).
- ``AngeloCorneaEye_IrisShade`` (in ``node_groups_shade.py``): seamless procedural stroma + external iris blend.
"""

from __future__ import annotations

from .optics import UV_LIMBUS_RADIUS

CORNEA_GROUP_VERSION = 2
FRAME_OBJ_GROUP_NAME = "AngeloCorneaEye_FrameObject"
FRAME_UV_GROUP_NAME = "AngeloCorneaEye_FrameUV"
REFRACT_GROUP_NAME = "AngeloCorneaEye_RefractUV"
SHADE_GROUP_NAME = "AngeloCorneaEye_IrisShade"
CORE_GROUP_NAME = REFRACT_GROUP_NAME  # Legacy alias for contract callers
CORNEA_GROUP_TAG = "angelo_cornea_eye_group"
CORNEA_VERSION_PROP = "angelo_cornea_eye_version"

UV_MAP_EYE = "AngeloEye"
UV_MAP_GAZE = "AngeloEyeGaze"

FRAME_REQUIRED_INPUTS = ("Limbus Radius", "Cornea Radius", "Cornea Center A", "Iris Plane A", "Bake View")
FRAME_REQUIRED_OUTPUTS = ("Cornea Normal", "View Vector", "Gaze F", "Axis Eu", "Axis Ev", "Lateral S", "Height H", "Front Mask")

REFRACT_REQUIRED_INPUTS = (
    "Cornea Normal", "View Vector", "Gaze F", "Axis Eu", "Axis Ev", "Lateral S", "Height H", "Front Mask",
    "Cornea IOR", "Limbus Radius", "Bowl Depth", "Bowl Curvature", "Tau Max",
    "Pupil A", "Pupil B", "Pupil Shape", "Pupil Softness", "Pupil Ref", "Mirror Iris",
)
REFRACT_REQUIRED_OUTPUTS = (
    "Iris UV", "Caustic Normal", "Shading Normal", "Pupil Mask", "Sclera Mask",
    "Fresnel", "Rho", "Q Stroma", "Dir U", "Dir V",
)


def _by_id(sockets, identifier):
    return next(sock for sock in sockets if sock.identifier == identifier)


def _add_socket(tree, name, in_out, socket_type, default=None, *, min_val=None, max_val=None, hide_value=False):
    sock = tree.interface.new_socket(name=name, in_out=in_out, socket_type=socket_type)
    if default is not None and hasattr(sock, "default_value"):
        sock.default_value = default
    if min_val is not None and hasattr(sock, "min_value"):
        sock.min_value = min_val
    if max_val is not None and hasattr(sock, "max_value"):
        sock.max_value = max_val
    if hide_value and hasattr(sock, "hide_value"):
        sock.hide_value = True
    return sock


def _math(tree, op, a=None, b=None, c=None, *, clamp=False, name=None, loc=(0, 0)):
    node = tree.nodes.new("ShaderNodeMath")
    node.operation = op
    node.use_clamp = clamp
    node.location = loc
    if name:
        node.name = node.label = name
    for idx, val in ((0, a), (1, b), (2, c)):
        if val is None:
            continue
        if isinstance(val, (int, float)):
            node.inputs[idx].default_value = float(val)
        else:
            tree.links.new(val, node.inputs[idx])
    return node.outputs["Value"]


def _vmath(tree, op, a=None, b=None, c=None, *, scale=None, name=None, loc=(0, 0)):
    node = tree.nodes.new("ShaderNodeVectorMath")
    node.operation = op
    node.location = loc
    if name:
        node.name = node.label = name
    for idx, val in ((0, a), (1, b), (2, c)):
        if val is None:
            continue
        if isinstance(val, (tuple, list)):
            node.inputs[idx].default_value = tuple(float(x) for x in val)
        else:
            tree.links.new(val, node.inputs[idx])
    if scale is not None:
        if isinstance(scale, (int, float)):
            node.inputs["Scale"].default_value = float(scale)
        else:
            tree.links.new(scale, node.inputs["Scale"])
    return node.outputs["Value"] if op in ("DOT_PRODUCT", "LENGTH", "DISTANCE") else node.outputs["Vector"]


def _mix_f(tree, fac, a, b, *, clamp_factor=True, loc=(0, 0)):
    node = tree.nodes.new("ShaderNodeMix")
    node.data_type = "FLOAT"
    node.clamp_factor = clamp_factor
    node.location = loc
    for ident, val in (("Factor_Float", fac), ("A_Float", a), ("B_Float", b)):
        sock = _by_id(node.inputs, ident)
        if isinstance(val, (int, float)):
            sock.default_value = float(val)
        else:
            tree.links.new(val, sock)
    return _by_id(node.outputs, "Result_Float")


def _mix_v(tree, fac, a, b, *, clamp_factor=True, loc=(0, 0)):
    node = tree.nodes.new("ShaderNodeMix")
    node.data_type = "VECTOR"
    node.clamp_factor = clamp_factor
    node.location = loc
    for ident, val in (("Factor_Float", fac), ("A_Vector", a), ("B_Vector", b)):
        sock = _by_id(node.inputs, ident)
        if isinstance(val, (int, float)):
            sock.default_value = float(val)
        elif isinstance(val, (tuple, list)):
            sock.default_value = tuple(float(x) for x in val)
        else:
            tree.links.new(val, sock)
    return _by_id(node.outputs, "Result_Vector")


def _mix_c(tree, fac, a, b, *, blend="MIX", clamp_factor=True, clamp_result=False, loc=(0, 0)):
    node = tree.nodes.new("ShaderNodeMix")
    node.data_type = "RGBA"
    node.blend_type = blend
    node.clamp_factor = clamp_factor
    node.clamp_result = clamp_result
    node.location = loc
    for ident, val in (("Factor_Float", fac), ("A_Color", a), ("B_Color", b)):
        sock = _by_id(node.inputs, ident)
        if isinstance(val, (int, float)):
            sock.default_value = float(val)
        elif isinstance(val, (tuple, list)):
            sock.default_value = tuple(float(x) for x in val)
        else:
            tree.links.new(val, sock)
    return _by_id(node.outputs, "Result_Color")


def _smoothstep(tree, edge0, edge1, val, *, to_min=0.0, to_max=1.0, loc=(0, 0)):
    mr = tree.nodes.new("ShaderNodeMapRange")
    mr.clamp = True
    mr.interpolation_type = "SMOOTHSTEP"
    mr.location = loc
    mr.inputs["To Min"].default_value = float(to_min)
    mr.inputs["To Max"].default_value = float(to_max)
    for k, v in (("From Min", edge0), ("From Max", edge1), ("Value", val)):
        if isinstance(v, (int, float)):
            mr.inputs[k].default_value = float(v)
        else:
            tree.links.new(v, mr.inputs[k])
    return mr.outputs["Result"]


def _sep_xyz(tree, vec, loc=(0, 0)):
    n = tree.nodes.new("ShaderNodeSeparateXYZ")
    n.location = loc
    tree.links.new(vec, n.inputs["Vector"])
    return n.outputs["X"], n.outputs["Y"], n.outputs["Z"]


def _comb_xyz(tree, x=0.0, y=0.0, z=0.0, loc=(0, 0)):
    n = tree.nodes.new("ShaderNodeCombineXYZ")
    n.location = loc
    for ch, val in (("X", x), ("Y", y), ("Z", z)):
        if isinstance(val, (int, float)):
            n.inputs[ch].default_value = float(val)
        else:
            tree.links.new(val, n.inputs[ch])
    return n.outputs["Vector"]


def _group_matches(ng, required_inputs, required_outputs):
    if ng is None or getattr(ng, "bl_idname", None) != "ShaderNodeTree":
        return False
    if ng.get(CORNEA_VERSION_PROP) != CORNEA_GROUP_VERSION:
        return False
    ins = {it.name for it in ng.interface.items_tree if getattr(it, "item_type", None) == "SOCKET" and it.in_out == "INPUT"}
    outs = {it.name for it in ng.interface.items_tree if getattr(it, "item_type", None) == "SOCKET" and it.in_out == "OUTPUT"}
    return all(r in ins for r in required_inputs) and all(r in outs for r in required_outputs)


def _populate_refract_group(ng):
    """Single-pass Snell refraction, sign-stable concave bowl, exact vesica SDF, Iris UV & ``N_eff``."""
    ng.nodes.clear()
    for name, stype, default, lo, hi in (
        ("Cornea Normal", "NodeSocketVector", (0.0, -1.0, 0.0), None, None),
        ("View Vector", "NodeSocketVector", (0.0, -1.0, 0.0), None, None),
        ("Gaze F", "NodeSocketVector", (0.0, -1.0, 0.0), None, None),
        ("Axis Eu", "NodeSocketVector", (1.0, 0.0, 0.0), None, None),
        ("Axis Ev", "NodeSocketVector", (0.0, 0.0, 1.0), None, None),
        ("Lateral S", "NodeSocketVector", (0.0, 0.0, 0.0), None, None),
        ("Height H", "NodeSocketFloat", 0.0032, 0.0, 0.05),
        ("Front Mask", "NodeSocketFloat", 1.0, 0.0, 1.0),
        ("Cornea IOR", "NodeSocketFloat", 1.376, 1.0, 1.6),
        ("Limbus Radius", "NodeSocketFloat", 0.00585, 0.0005, 0.05),
        ("Bowl Depth", "NodeSocketFloat", 0.0008, 0.0, 0.01),
        ("Bowl Curvature", "NodeSocketFloat", 0.55, 0.0, 1.5),
        ("Tau Max", "NodeSocketFloat", 0.010, 0.001, 0.05),
        ("Pupil A", "NodeSocketFloat", 0.34, 0.01, 0.95),
        ("Pupil B", "NodeSocketFloat", 0.34, 0.01, 0.95),
        ("Pupil Shape", "NodeSocketFloat", 0.0, 0.0, 2.0),
        ("Pupil Softness", "NodeSocketFloat", 0.024, 0.002, 0.12),
        ("Pupil Ref", "NodeSocketFloat", 0.30, 0.05, 0.75),
        ("Mirror Iris", "NodeSocketFloat", 0.0, 0.0, 1.0),
    ):
        _add_socket(ng, name, "INPUT", stype, default, min_val=lo, max_val=hi)
    for name, stype in (
        ("Iris UV", "NodeSocketVector"),
        ("Caustic Normal", "NodeSocketVector"),
        ("Shading Normal", "NodeSocketVector"),
        ("Pupil Mask", "NodeSocketFloat"),
        ("Sclera Mask", "NodeSocketFloat"),
        ("Fresnel", "NodeSocketFloat"),
        ("Rho", "NodeSocketFloat"),
        ("Q Stroma", "NodeSocketFloat"),
        ("Dir U", "NodeSocketFloat"),
        ("Dir V", "NodeSocketFloat"),
    ):
        _add_socket(ng, name, "OUTPUT", stype)

    g_in = ng.nodes.new("NodeGroupInput")
    g_in.location = (-1600, 0)
    g_out = ng.nodes.new("NodeGroupOutput")
    g_out.location = (1820, 0)

    n_in = _vmath(ng, "NORMALIZE", g_in.outputs["Cornea Normal"], loc=(-1340, 420))
    v_in = _vmath(ng, "NORMALIZE", g_in.outputs["View Vector"], loc=(-1340, 260))
    f_in = _vmath(ng, "NORMALIZE", g_in.outputs["Gaze F"], loc=(-1340, 80))
    eu_in = _vmath(ng, "NORMALIZE", g_in.outputs["Axis Eu"], loc=(-1340, -60))
    ev_in = _vmath(ng, "NORMALIZE", g_in.outputs["Axis Ev"], loc=(-1340, -200))
    su, sv, _ = _sep_xyz(ng, g_in.outputs["Lateral S"], loc=(-1340, -360))

    # 1. Front-facing normal guard & exact Snell refraction
    ndv = _vmath(ng, "DOT_PRODUCT", n_in, v_in, loc=(-1100, 340))
    push = _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", 0.02, ndv), 0.0, loc=(-940, 340))
    n_p = _vmath(ng, "NORMALIZE", _vmath(ng, "ADD", n_in, _vmath(ng, "SCALE", v_in, scale=push)), loc=(-760, 340))

    ior_c = _math(ng, "MINIMUM", _math(ng, "MAXIMUM", g_in.outputs["Cornea IOR"], 1.0), 1.6, loc=(-1100, 120))
    eta = _math(ng, "DIVIDE", 1.0, ior_c, loc=(-940, 120))
    cos_i = _math(ng, "MAXIMUM", _vmath(ng, "DOT_PRODUCT", v_in, n_p), 0.0, loc=(-580, 340))
    sin2_i = _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", 1.0, _math(ng, "MULTIPLY", cos_i, cos_i)), 0.0, loc=(-420, 340))
    k_rad = _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", 1.0, _math(ng, "MULTIPLY", _math(ng, "MULTIPLY", eta, eta), sin2_i)), 0.0, loc=(-240, 340))
    n_coef = _math(ng, "SUBTRACT", _math(ng, "MULTIPLY", eta, cos_i), _math(ng, "SQRT", k_rad), loc=(-60, 340))
    t_ray = _vmath(ng, "NORMALIZE", _vmath(ng, "ADD", _vmath(ng, "SCALE", v_in, scale=_math(ng, "MULTIPLY", eta, -1.0)), _vmath(ng, "SCALE", n_p, scale=n_coef)), loc=(120, 340))

    # 2. Schlick Fresnel
    f0_r = _math(ng, "DIVIDE", _math(ng, "SUBTRACT", ior_c, 1.0), _math(ng, "ADD", ior_c, 1.0), loc=(-760, 120))
    f0 = _math(ng, "MULTIPLY", f0_r, f0_r, loc=(-600, 120))
    om_c = _math(ng, "SUBTRACT", 1.0, cos_i, clamp=True, loc=(-420, 180))
    fresnel = _math(ng, "MULTIPLY_ADD", _math(ng, "SUBTRACT", 1.0, f0), _math(ng, "POWER", om_c, 5.0), f0, clamp=True, loc=(-200, 180))

    # 3. Sign-stable concave-bowl hit (Citardauq for B >= 0, standard positive root for B < 0)
    ta = _vmath(ng, "DOT_PRODUCT", t_ray, f_in, loc=(-440, -160))
    tu = _vmath(ng, "DOT_PRODUCT", t_ray, eu_in, loc=(-440, -280))
    tv = _vmath(ng, "DOT_PRODUCT", t_ray, ev_in, loc=(-440, -400))

    rl_safe = _math(ng, "MAXIMUM", g_in.outputs["Limbus Radius"], 1e-5, loc=(-820, -340))
    inv_r2 = _math(ng, "DIVIDE", 1.0, _math(ng, "MULTIPLY", rl_safe, rl_safe), loc=(-620, -340))
    s2 = _math(ng, "ADD", _math(ng, "MULTIPLY", su, su), _math(ng, "MULTIPLY", sv, sv), loc=(-620, -180))
    ts2 = _math(ng, "ADD", _math(ng, "MULTIPLY", tu, tu), _math(ng, "MULTIPLY", tv, tv), loc=(-240, 20))
    s_dot_ts = _math(ng, "ADD", _math(ng, "MULTIPLY", su, tu), _math(ng, "MULTIPLY", sv, tv), loc=(-240, -120))
    dc = _math(ng, "MAXIMUM", g_in.outputs["Bowl Depth"], 0.0, loc=(-620, -480))

    a_q = _math(ng, "MULTIPLY", _math(ng, "MULTIPLY", dc, ts2), inv_r2, loc=(-40, 40))
    b_q = _math(ng, "ADD", _math(ng, "MULTIPLY", ta, -1.0), _math(ng, "MULTIPLY", _math(ng, "MULTIPLY", 2.0, dc), _math(ng, "MULTIPLY", s_dot_ts, inv_r2)), loc=(-40, -100))
    bowl_h = _math(ng, "MULTIPLY", dc, _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", 1.0, _math(ng, "MULTIPLY", s2, inv_r2)), 0.0), loc=(-240, -340))
    c_p = _math(ng, "MAXIMUM", _math(ng, "ADD", g_in.outputs["Height H"], bowl_h), 0.0, loc=(-40, -240))
    disc = _math(ng, "SQRT", _math(ng, "MAXIMUM", _math(ng, "ADD", _math(ng, "MULTIPLY", b_q, b_q), _math(ng, "MULTIPLY", 4.0, _math(ng, "MULTIPLY", a_q, c_p))), 0.0), loc=(140, -40))

    tau_pos = _math(ng, "DIVIDE", _math(ng, "MULTIPLY", 2.0, c_p), _math(ng, "MAXIMUM", _math(ng, "ADD", b_q, disc), 1e-5), loc=(320, 40))
    a_valid = _math(ng, "GREATER_THAN", a_q, 1e-9, loc=(140, -180))
    tau_neg_a = _math(ng, "DIVIDE", _math(ng, "ADD", _math(ng, "MULTIPLY", b_q, -1.0), disc), _math(ng, "MAXIMUM", _math(ng, "MULTIPLY", 2.0, a_q), 1e-9), loc=(320, -100))
    tau_neg = _mix_f(ng, a_valid, _mix_f(ng, _math(ng, "GREATER_THAN", c_p, 1e-9), 0.0, g_in.outputs["Tau Max"]), tau_neg_a, loc=(460, -100))
    tau_raw = _mix_f(ng, _math(ng, "LESS_THAN", b_q, 0.0), tau_pos, tau_neg, loc=(600, 0))
    tau = _math(ng, "MAXIMUM", _math(ng, "MINIMUM", tau_raw, g_in.outputs["Tau Max"]), 0.0, loc=(740, 0))

    hit_u = _math(ng, "MULTIPLY_ADD", tau, tu, su, loc=(880, 140))
    hit_v = _math(ng, "MULTIPLY_ADD", tau, tv, sv, loc=(880, 20))
    hit_len = _math(ng, "SQRT", _math(ng, "MAXIMUM", _math(ng, "ADD", _math(ng, "MULTIPLY", hit_u, hit_u), _math(ng, "MULTIPLY", hit_v, hit_v)), 0.0), loc=(1020, 80))
    rho_front = _math(ng, "DIVIDE", hit_len, rl_safe, loc=(1160, 140))
    rho = _mix_f(ng, g_in.outputs["Front Mask"], 2.0, rho_front, loc=(1300, 140))
    inv_hl = _math(ng, "DIVIDE", 1.0, _math(ng, "MAXIMUM", hit_len, 1e-6), loc=(1020, -40))
    dir_u = _math(ng, "MULTIPLY", hit_u, inv_hl, loc=(1160, 20))
    dir_v = _math(ng, "MULTIPLY", hit_v, inv_hl, loc=(1160, -80))

    # 4. Exact conjugate-vesica boundary R_p & Euclidean SDF
    is_slit_h = _math(ng, "GREATER_THAN", g_in.outputs["Pupil Shape"], 1.5, loc=(600, -360))
    is_slit = _math(ng, "GREATER_THAN", g_in.outputs["Pupil Shape"], 0.5, loc=(600, -460))
    abs_du = _math(ng, "ABSOLUTE", dir_u, loc=(780, -260))
    abs_dv = _math(ng, "ABSOLUTE", dir_v, loc=(780, -360))
    cos_t = _mix_f(ng, is_slit_h, abs_du, abs_dv, loc=(940, -260))
    sin_t = _mix_f(ng, is_slit_h, abs_dv, abs_du, loc=(940, -360))

    pb = _math(ng, "MINIMUM", _math(ng, "MAXIMUM", g_in.outputs["Pupil B"], 0.01), 0.95, loc=(600, -580))
    pa_min = _math(ng, "MAXIMUM", _math(ng, "MULTIPLY", 1e-3, pb), 1e-5, loc=(760, -640))
    pa = _math(ng, "MINIMUM", _math(ng, "MAXIMUM", g_in.outputs["Pupil A"], pa_min), pb, loc=(920, -580))
    c_ves = _math(ng, "DIVIDE", _math(ng, "SUBTRACT", _math(ng, "MULTIPLY", pb, pb), _math(ng, "MULTIPLY", pa, pa)), _math(ng, "MULTIPLY", 2.0, pa), loc=(1080, -580))
    rp_ves = _math(ng, "ADD", c_ves, pa, loc=(1220, -580))
    cs = _math(ng, "MULTIPLY", c_ves, sin_t, loc=(1080, -440))
    v_rad = _math(ng, "SQRT", _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", _math(ng, "MULTIPLY", rp_ves, rp_ves), _math(ng, "MULTIPLY", cs, cs)), 0.0), loc=(1240, -440))
    v_num = _math(ng, "ADD", _math(ng, "MULTIPLY", 2.0, _math(ng, "MULTIPLY", c_ves, pa)), _math(ng, "MULTIPLY", pa, pa), loc=(1240, -680))
    rp_slit = _math(ng, "DIVIDE", v_num, _math(ng, "MAXIMUM", _math(ng, "ADD", v_rad, _math(ng, "MULTIPLY", c_ves, cos_t)), 1e-6), loc=(1400, -540))
    r_p = _mix_f(ng, is_slit, pb, rp_slit, loc=(1540, -440))

    su_n = _math(ng, "ABSOLUTE", _math(ng, "DIVIDE", hit_u, rl_safe), loc=(1080, -240))
    sv_n = _math(ng, "ABSOLUTE", _math(ng, "DIVIDE", hit_v, rl_safe), loc=(1080, -320))
    vu = _mix_f(ng, is_slit_h, su_n, sv_n, loc=(1220, -240))
    vv = _mix_f(ng, is_slit_h, sv_n, su_n, loc=(1220, -320))
    u_plus_c = _math(ng, "ADD", vu, c_ves, loc=(1360, -240))
    dist_c = _math(ng, "SQRT", _math(ng, "MAXIMUM", _math(ng, "ADD", _math(ng, "MULTIPLY", u_plus_c, u_plus_c), _math(ng, "MULTIPLY", vv, vv)), 0.0), loc=(1480, -240))
    sdf_num = _math(ng, "SUBTRACT", _math(ng, "ADD", _math(ng, "ADD", _math(ng, "MULTIPLY", vu, vu), _math(ng, "MULTIPLY", vv, vv)), _math(ng, "MULTIPLY", _math(ng, "MULTIPLY", 2.0, c_ves), vu)), _math(ng, "MULTIPLY", pb, pb), loc=(1480, -340))
    sdf_slit = _math(ng, "DIVIDE", sdf_num, _math(ng, "MAXIMUM", _math(ng, "ADD", dist_c, rp_ves), 1e-6), loc=(1600, -300))
    pupil_sdf = _mix_f(ng, g_in.outputs["Front Mask"], 1.0, _mix_f(ng, is_slit, _math(ng, "SUBTRACT", rho, pb), sdf_slit), loc=(1640, -200))
    p_soft = _math(ng, "MINIMUM", _math(ng, "MAXIMUM", g_in.outputs["Pupil Softness"], 0.002), _math(ng, "MAXIMUM", _math(ng, "MULTIPLY", pa, 0.32), 0.002), loc=(1480, -80))
    pupil_mask = _smoothstep(ng, _math(ng, "MULTIPLY", p_soft, -1.0), p_soft, pupil_sdf, to_min=1.0, to_max=0.0, loc=(1720, -200))
    sclera_mask = _smoothstep(ng, 0.96, 1.06, rho, to_min=0.0, to_max=1.0, loc=(1560, -40))

    q_stroma = _math(ng, "DIVIDE", _math(ng, "SUBTRACT", rho, r_p), _math(ng, "MAXIMUM", _math(ng, "SUBTRACT", 1.0, r_p), 1e-4), clamp=True, loc=(1340, 40))
    rho_tex = _math(ng, "MULTIPLY_ADD", q_stroma, _math(ng, "SUBTRACT", 1.0, g_in.outputs["Pupil Ref"]), g_in.outputs["Pupil Ref"], clamp=True, loc=(1480, 40))
    du_img = _mix_f(ng, g_in.outputs["Mirror Iris"], dir_u, _math(ng, "MULTIPLY", dir_u, -1.0), loc=(1340, 220))
    iris_uv = _comb_xyz(
        ng,
        _math(ng, "MULTIPLY_ADD", _math(ng, "MULTIPLY", du_img, rho_tex), 0.5, 0.5),
        _math(ng, "MULTIPLY_ADD", _math(ng, "MULTIPLY", dir_v, rho_tex), 0.5, 0.5),
        0.0,
        loc=(1560, 220),
    )

    # 5. Refraction-folded concave caustic normal N_eff = normalize(F - (k/n) * s_hit / r_L)
    k_scale = _math(ng, "DIVIDE", _math(ng, "DIVIDE", g_in.outputs["Bowl Curvature"], ior_c), rl_safe, loc=(1160, 380))
    n_eff = _vmath(
        ng, "NORMALIZE",
        _vmath(
            ng, "SUBTRACT",
            _vmath(ng, "SUBTRACT", f_in, _vmath(ng, "SCALE", eu_in, scale=_math(ng, "MULTIPLY", k_scale, hit_u))),
            _vmath(ng, "SCALE", ev_in, scale=_math(ng, "MULTIPLY", k_scale, hit_v)),
        ),
        loc=(1520, 380),
    )
    shading_n = _vmath(ng, "NORMALIZE", _mix_v(ng, sclera_mask, n_eff, n_in), loc=(1680, 380))

    ng.links.new(iris_uv, g_out.inputs["Iris UV"])
    ng.links.new(n_eff, g_out.inputs["Caustic Normal"])
    ng.links.new(shading_n, g_out.inputs["Shading Normal"])
    ng.links.new(pupil_mask, g_out.inputs["Pupil Mask"])
    ng.links.new(sclera_mask, g_out.inputs["Sclera Mask"])
    ng.links.new(fresnel, g_out.inputs["Fresnel"])
    ng.links.new(rho, g_out.inputs["Rho"])
    ng.links.new(q_stroma, g_out.inputs["Q Stroma"])
    ng.links.new(dir_u, g_out.inputs["Dir U"])
    ng.links.new(dir_v, g_out.inputs["Dir V"])
    ng[CORNEA_VERSION_PROP] = CORNEA_GROUP_VERSION
    ng[CORNEA_GROUP_TAG] = True


def get_or_create_cornea_group(kind: str, *, context=None):
    """Return a local, contract-verified Cornea Eye ``ShaderNodeTree`` honoring staging ownership."""
    import bpy
    from .node_groups_shade import (
        SHADE_REQUIRED_INPUTS,
        SHADE_REQUIRED_OUTPUTS,
        _populate_frame_object_group,
        _populate_frame_uv_group,
        _populate_shade_group,
    )

    spec_map = {
        "FRAME_OBJECT": (FRAME_OBJ_GROUP_NAME, FRAME_REQUIRED_INPUTS, FRAME_REQUIRED_OUTPUTS, _populate_frame_object_group),
        "FRAME_UV": (FRAME_UV_GROUP_NAME, FRAME_REQUIRED_INPUTS, FRAME_REQUIRED_OUTPUTS, _populate_frame_uv_group),
        "REFRACT": (REFRACT_GROUP_NAME, REFRACT_REQUIRED_INPUTS, REFRACT_REQUIRED_OUTPUTS, _populate_refract_group),
        "SHADE": (SHADE_GROUP_NAME, SHADE_REQUIRED_INPUTS, SHADE_REQUIRED_OUTPUTS, _populate_shade_group),
    }
    name, req_in, req_out, populate = spec_map[kind]
    owned = getattr(context, "owned_ids", None) if context is not None else None
    if owned is not None:
        for blk in owned:
            if getattr(blk, "bl_idname", None) == "ShaderNodeTree" and blk.name.startswith(name) and _group_matches(blk, req_in, req_out):
                return blk
    else:
        existing = bpy.data.node_groups.get(name)
        if existing is not None and existing.library is None and getattr(existing, "override_library", None) is None:
            if _group_matches(existing, req_in, req_out):
                return existing

    ng = bpy.data.node_groups.new(name, "ShaderNodeTree")
    ng.use_fake_user = False
    if context is not None and hasattr(context, "track_id"):
        context.track_id(ng)
    elif owned is not None:
        owned.add(ng)
    populate(ng)
    return ng


__all__ = (
    "CORE_GROUP_NAME",
    "CORNEA_GROUP_TAG",
    "CORNEA_GROUP_VERSION",
    "CORNEA_VERSION_PROP",
    "FRAME_OBJ_GROUP_NAME",
    "FRAME_UV_GROUP_NAME",
    "REFRACT_GROUP_NAME",
    "SHADE_GROUP_NAME",
    "UV_MAP_EYE",
    "UV_MAP_GAZE",
    "get_or_create_cornea_group",
)
