# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled C++ Blender 5.3 Geometry Nodes Triangle-Bound 3DGS Rig builder.

Evaluates position, quaternion rotation, anisotropic elbow-bend-clamped scale, PGSR surface normal,
opacity modulation, and exact Wigner-D L1 Spherical Harmonics rotation natively on all CPU threads
inside Blender's depsgraph with zero Python per-frame handlers and full Cycles ``motion_gsplat`` support.
"""

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

from .spec import (
    ATTR_BARY,
    ATTR_BOUND_MASK,
    ATTR_DENSITY_HEAT,
    ATTR_LOCAL_NORMAL,
    ATTR_LOCAL_OFFSET,
    ATTR_LOCAL_ROT,
    ATTR_REST_METRIC,
    ATTR_REST_RAD_BASE,
    ATTR_REST_SCALE,
    ATTR_REST_SH0,
    ATTR_REST_SH1,
    ATTR_REST_SH2,
    ATTR_REST_TRI_ROT_INV,
    ATTR_V0,
    ATTR_V1,
    ATTR_V2,
    DEFORM_SCALE_MODES,
    HEATMAP_MATERIAL_SUFFIX,
    RIG_MODIFIER_NAME,
    RIG_NODE_GROUP_PREFIX,
)

SCALE_MODE_TO_INT = {name: idx for idx, name in enumerate(DEFORM_SCALE_MODES)}
INT_TO_SCALE_MODE = {idx: name for idx, name in enumerate(DEFORM_SCALE_MODES)}


def _enabled_input(node, name, occurrence=0):
    hits = [s for s in node.inputs if s.name == name and getattr(s, "enabled", True)]
    if occurrence < len(hits):
        return hits[occurrence]
    return node.inputs[name]


def _enabled_output(node, name, occurrence=0):
    hits = [s for s in node.outputs if s.name == name and getattr(s, "enabled", True)]
    if occurrence < len(hits):
        return hits[occurrence]
    return node.outputs[name]


def _vec_math(nodes, links, op, a=None, b=None, scale=None):
    n = nodes.new("ShaderNodeVectorMath")
    n.operation = op
    if a is not None:
        links.new(a, n.inputs[0])
    if b is not None:
        links.new(b, n.inputs[1])
    if scale is not None:
        links.new(scale, _enabled_input(n, "Scale"))
    return n


def _math(nodes, links, op, a=None, b=None, a_val=None, b_val=None, use_clamp=False):
    n = nodes.new("ShaderNodeMath")
    n.operation = op
    n.use_clamp = bool(use_clamp)
    if a is not None:
        links.new(a, n.inputs[0])
    elif a_val is not None:
        n.inputs[0].default_value = float(a_val)
    if b is not None:
        links.new(b, n.inputs[1])
    elif b_val is not None:
        n.inputs[1].default_value = float(b_val)
    return n


def _clamp(nodes, links, val_out, min_out, max_out):
    n = nodes.new("ShaderNodeClamp")
    links.new(val_out, n.inputs["Value"])
    links.new(min_out, n.inputs["Min"])
    links.new(max_out, n.inputs["Max"])
    return n


def _named_attr(nodes, name, data_type):
    n = nodes.new("GeometryNodeInputNamedAttribute")
    n.data_type = data_type
    n.inputs["Name"].default_value = name
    return n


def _store_attr(nodes, links, geom_out, name, data_type, val_out, selection_out=None):
    n = nodes.new("GeometryNodeStoreNamedAttribute")
    n.data_type = data_type
    n.domain = "POINT"
    n.inputs["Name"].default_value = name
    links.new(geom_out, n.inputs["Geometry"])
    if selection_out is not None:
        links.new(selection_out, n.inputs["Selection"])
    links.new(val_out, _enabled_input(n, "Value"))
    return n


def _sample_vertex_pos(nodes, links, mesh_geom_out, pos_out, idx_out):
    n = nodes.new("GeometryNodeSampleIndex")
    n.data_type = "FLOAT_VECTOR"
    n.domain = "POINT"
    links.new(mesh_geom_out, n.inputs["Geometry"])
    links.new(pos_out, _enabled_input(n, "Value"))
    links.new(idx_out, n.inputs["Index"])
    return n


def _add_l1_sh_rotation_chain(nodes, links, geom_out, dR_out, rotate_sh_out, bound_sel_out):
    """Add exact compiled Wigner-D L1 SH rotation (3 RotateVector nodes: one per RGB channel).

    Uses ``P = [[0, -1, 0], [0, 0, 1], [-1, 0, 0]]`` so for each channel ``c``:
    ``v_c = (-sh2_c, -sh0_c, +sh1_c)``, ``w_c = dR @ v_c``, ``(sh0'_c, sh1'_c, sh2'_c) = (-w_y, +w_z, -w_x)``.
    Wraps the SH-writing branch in a ``GeometryNodeSwitch(GEOMETRY)`` gated by
    ``(Rotate SH L1 AND gs_rest_sh0.Exists)`` so SH0 clouds never gain 3 zero ``radiance:sh_0..2`` attributes.
    """
    n_sh0 = _named_attr(nodes, ATTR_REST_SH0, "FLOAT_VECTOR")
    n_sh1 = _named_attr(nodes, ATTR_REST_SH1, "FLOAT_VECTOR")
    n_sh2 = _named_attr(nodes, ATTR_REST_SH2, "FLOAT_VECTOR")

    sep0 = nodes.new("ShaderNodeSeparateXYZ")
    sep1 = nodes.new("ShaderNodeSeparateXYZ")
    sep2 = nodes.new("ShaderNodeSeparateXYZ")
    links.new(_enabled_output(n_sh0, "Attribute"), sep0.inputs["Vector"])
    links.new(_enabled_output(n_sh1, "Attribute"), sep1.inputs["Vector"])
    links.new(_enabled_output(n_sh2, "Attribute"), sep2.inputs["Vector"])

    rot_channels = []  # [(sh0_c, sh1_c, sh2_c) for c in (R, G, B)]
    for ch_name in ("X", "Y", "Z"):
        neg_s2 = _math(nodes, links, "MULTIPLY", a=sep2.outputs[ch_name], b_val=-1.0)
        neg_s0 = _math(nodes, links, "MULTIPLY", a=sep0.outputs[ch_name], b_val=-1.0)
        comb_v = nodes.new("ShaderNodeCombineXYZ")
        links.new(neg_s2.outputs["Value"], comb_v.inputs["X"])
        links.new(neg_s0.outputs["Value"], comb_v.inputs["Y"])
        links.new(sep1.outputs[ch_name], comb_v.inputs["Z"])

        rv = nodes.new("FunctionNodeRotateVector")
        links.new(comb_v.outputs["Vector"], rv.inputs["Vector"])
        links.new(dR_out, rv.inputs["Rotation"])

        sep_w = nodes.new("ShaderNodeSeparateXYZ")
        links.new(rv.outputs["Vector"], sep_w.inputs["Vector"])
        out_s0 = _math(nodes, links, "MULTIPLY", a=sep_w.outputs["Y"], b_val=-1.0)
        out_s1 = sep_w.outputs["Z"]
        out_s2 = _math(nodes, links, "MULTIPLY", a=sep_w.outputs["X"], b_val=-1.0)
        rot_channels.append((out_s0.outputs["Value"], out_s1, out_s2.outputs["Value"]))

    # Geometry-level gate so SH0 clouds (without gs_rest_sh0) never allocate 3 zero SH attributes.
    # InputNamedAttribute.Exists is a Field; SampleIndex at constant Index=0 reduces it to a single Boolean
    # required by GeometryNodeSwitch(GEOMETRY).
    samp_ex = nodes.new("GeometryNodeSampleIndex")
    samp_ex.data_type = "BOOLEAN"
    samp_ex.domain = "POINT"
    links.new(geom_out, samp_ex.inputs["Geometry"])
    links.new(_enabled_output(n_sh0, "Exists"), _enabled_input(samp_ex, "Value"))
    samp_ex.inputs["Index"].default_value = 0

    gate = nodes.new("FunctionNodeBooleanMath")
    gate.operation = "AND"
    links.new(rotate_sh_out, gate.inputs[0])
    links.new(_enabled_output(samp_ex, "Value"), gate.inputs[1])

    sh_geom = geom_out
    for band_idx, attr_name in enumerate(("radiance:sh_0", "radiance:sh_1", "radiance:sh_2")):
        comb_b = nodes.new("ShaderNodeCombineXYZ")
        links.new(rot_channels[0][band_idx], comb_b.inputs["X"])
        links.new(rot_channels[1][band_idx], comb_b.inputs["Y"])
        links.new(rot_channels[2][band_idx], comb_b.inputs["Z"])
        st = _store_attr(nodes, links, sh_geom, attr_name, "FLOAT_VECTOR", comb_b.outputs["Vector"],
                         selection_out=bound_sel_out)
        sh_geom = st.outputs["Geometry"]

    sw_sh = nodes.new("GeometryNodeSwitch")
    sw_sh.input_type = "GEOMETRY"
    links.new(gate.outputs["Boolean"], sw_sh.inputs["Switch"])
    links.new(geom_out, _enabled_input(sw_sh, "False"))
    links.new(sh_geom, _enabled_input(sw_sh, "True"))
    return _enabled_output(sw_sh, "Output")


def build_gsplat_triangle_rig_node_group(name=None):
    """Build the compiled Blender 5.3 Geometry Nodes tree for live triangle-bound 3DGS deformation."""
    if bpy is None:
        raise RuntimeError("build_gsplat_triangle_rig_node_group requires Blender (bpy).")

    tree = bpy.data.node_groups.new(name or RIG_NODE_GROUP_PREFIX, "GeometryNodeTree")
    iface = tree.interface
    iface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    iface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    s_mode = iface.new_socket("Scale Mode", in_out="INPUT", socket_type="NodeSocketInt")
    s_mode.default_value, s_mode.min_value, s_mode.max_value = 0, 0, 2
    s_min = iface.new_socket("Min Stretch", in_out="INPUT", socket_type="NodeSocketFloat")
    s_min.default_value, s_min.min_value, s_min.max_value = 0.45, 0.1, 1.0
    s_max = iface.new_socket("Max Stretch", in_out="INPUT", socket_type="NodeSocketFloat")
    s_max.default_value, s_max.min_value, s_max.max_value = 2.2, 1.0, 5.0
    s_mult = iface.new_socket("Splat Scale", in_out="INPUT", socket_type="NodeSocketFloat")
    s_mult.default_value, s_mult.min_value, s_mult.max_value = 1.0, 0.1, 4.0
    s_opac = iface.new_socket("Opacity Mult", in_out="INPUT", socket_type="NodeSocketFloat")
    s_opac.default_value, s_opac.min_value, s_opac.max_value = 1.0, 0.05, 2.0
    s_sh = iface.new_socket("Rotate SH L1", in_out="INPUT", socket_type="NodeSocketBool")
    s_sh.default_value = True
    s_bv = iface.new_socket("Bound Verts", in_out="INPUT", socket_type="NodeSocketInt")
    s_bv.default_value, s_bv.min_value = 0, 0

    nodes, links = tree.nodes, tree.links
    g_in = nodes.new("NodeGroupInput")
    g_out = nodes.new("NodeGroupOutput")

    # Source mesh in splat object's local coordinate frame (RELATIVE handles moving/rotating source mesh too!).
    # Binding Source Mesh on ObjectInfo.inputs["Object"].default_value (declared RNA pointer) instead of a
    # modifier IDProperty avoids ID-valued custom properties and keeps the rigged PointCloud natively admissible
    # in isolated angelo_scene_program transactions!
    obj_info = nodes.new("GeometryNodeObjectInfo")
    obj_info.name = "Angelo_GSplat_SourceMesh"
    obj_info.transform_space = "RELATIVE"
    mesh_geom = obj_info.outputs["Geometry"]
    mesh_pos = nodes.new("GeometryNodeInputPosition").outputs["Position"]

    # Topology & deleted-source guard: if source mesh is empty or its vertex count changed (e.g. F12
    # Subdivision render_levels != viewport levels), pass rest geometry through safely instead of scrambling.
    dom_sz = nodes.new("GeometryNodeAttributeDomainSize")
    dom_sz.component = "MESH"
    links.new(mesh_geom, dom_sz.inputs["Geometry"])
    pt_count = dom_sz.outputs["Point Count"]

    cmp_has_pts = nodes.new("FunctionNodeCompare")
    cmp_has_pts.data_type = "INT"
    cmp_has_pts.operation = "GREATER_THAN"
    links.new(pt_count, _enabled_input(cmp_has_pts, "A"))
    _enabled_input(cmp_has_pts, "B").default_value = 0

    cmp_bv_unset = nodes.new("FunctionNodeCompare")
    cmp_bv_unset.data_type = "INT"
    cmp_bv_unset.operation = "LESS_EQUAL"
    links.new(g_in.outputs["Bound Verts"], _enabled_input(cmp_bv_unset, "A"))
    _enabled_input(cmp_bv_unset, "B").default_value = 0

    cmp_bv_eq = nodes.new("FunctionNodeCompare")
    cmp_bv_eq.data_type = "INT"
    cmp_bv_eq.operation = "EQUAL"
    links.new(pt_count, _enabled_input(cmp_bv_eq, "A"))
    links.new(g_in.outputs["Bound Verts"], _enabled_input(cmp_bv_eq, "B"))

    bv_ok = nodes.new("FunctionNodeBooleanMath")
    bv_ok.operation = "OR"
    links.new(cmp_bv_unset.outputs["Result"], bv_ok.inputs[0])
    links.new(cmp_bv_eq.outputs["Result"], bv_ok.inputs[1])

    mesh_valid = nodes.new("FunctionNodeBooleanMath")
    mesh_valid.operation = "AND"
    links.new(cmp_has_pts.outputs["Result"], mesh_valid.inputs[0])
    links.new(bv_ok.outputs["Boolean"], mesh_valid.inputs[1])

    # Read bound vertex indices (gs_v0, gs_v1, gs_v2) and sample deformed positions (P0, P1, P2)
    a_v0 = _named_attr(nodes, ATTR_V0, "INT")
    a_v1 = _named_attr(nodes, ATTR_V1, "INT")
    a_v2 = _named_attr(nodes, ATTR_V2, "INT")
    p0 = _enabled_output(_sample_vertex_pos(nodes, links, mesh_geom, mesh_pos, _enabled_output(a_v0, "Attribute")), "Value")
    p1 = _enabled_output(_sample_vertex_pos(nodes, links, mesh_geom, mesh_pos, _enabled_output(a_v1, "Attribute")), "Value")
    p2 = _enabled_output(_sample_vertex_pos(nodes, links, mesh_geom, mesh_pos, _enabled_output(a_v2, "Attribute")), "Value")

    # Triangle edges, cross product, lengths & orthonormal frame R_curr (Z = normal, X = tangent)
    e1 = _vec_math(nodes, links, "SUBTRACT", p1, p0).outputs["Vector"]
    e2 = _vec_math(nodes, links, "SUBTRACT", p2, p0).outputs["Vector"]
    cross_n = _vec_math(nodes, links, "CROSS_PRODUCT", e1, e2).outputs["Vector"]
    l1_raw = _vec_math(nodes, links, "LENGTH", e1).outputs["Value"]
    area2_raw = _vec_math(nodes, links, "LENGTH", cross_n).outputs["Value"]
    l1_safe = _math(nodes, links, "MAXIMUM", a=l1_raw, b_val=1e-8).outputs["Value"]
    area2_safe = _math(nodes, links, "MAXIMUM", a=area2_raw, b_val=1e-8).outputs["Value"]
    h2_curr = _math(nodes, links, "DIVIDE", a=area2_raw, b=l1_safe).outputs["Value"]
    area_curr = _math(nodes, links, "MULTIPLY", a=area2_safe, b_val=0.5).outputs["Value"]
    sqrt_area_curr = _math(nodes, links, "SQRT", a=area_curr).outputs["Value"]

    ax_rot = nodes.new("FunctionNodeAxesToRotation")
    ax_rot.primary_axis = "Z"
    ax_rot.secondary_axis = "X"
    links.new(cross_n, ax_rot.inputs["Primary Axis"])
    links.new(e1, ax_rot.inputs["Secondary Axis"])
    R_curr = ax_rot.outputs["Rotation"]

    # Anisotropic / Isotropic / Rigid stretch ratios with sharp-bend clamping [Min Stretch, Max Stretch]
    a_metric = _named_attr(nodes, ATTR_REST_METRIC, "FLOAT_VECTOR")
    sep_rm = nodes.new("ShaderNodeSeparateXYZ")
    links.new(_enabled_output(a_metric, "Attribute"), sep_rm.inputs["Vector"])
    rm_l1 = _math(nodes, links, "MAXIMUM", a=sep_rm.outputs["X"], b_val=1e-8).outputs["Value"]
    rm_h2 = _math(nodes, links, "MAXIMUM", a=sep_rm.outputs["Y"], b_val=1e-8).outputs["Value"]
    rm_sa = _math(nodes, links, "MAXIMUM", a=sep_rm.outputs["Z"], b_val=1e-8).outputs["Value"]

    min_s = g_in.outputs["Min Stretch"]
    max_s = g_in.outputs["Max Stretch"]
    st = _clamp(nodes, links, _math(nodes, links, "DIVIDE", a=l1_raw, b=rm_l1).outputs["Value"], min_s, max_s).outputs["Result"]
    sb = _clamp(nodes, links, _math(nodes, links, "DIVIDE", a=h2_curr, b=rm_h2).outputs["Value"], min_s, max_s).outputs["Result"]
    sn = _clamp(nodes, links, _math(nodes, links, "SQRT", a=_math(nodes, links, "MULTIPLY", a=st, b=sb).outputs["Value"]).outputs["Value"], min_s, max_s).outputs["Result"]
    s_iso = _clamp(nodes, links, _math(nodes, links, "DIVIDE", a=sqrt_area_curr, b=rm_sa).outputs["Value"], min_s, max_s).outputs["Result"]

    vec_aniso = nodes.new("ShaderNodeCombineXYZ")
    links.new(st, vec_aniso.inputs["X"])
    links.new(sb, vec_aniso.inputs["Y"])
    links.new(sn, vec_aniso.inputs["Z"])

    vec_iso = nodes.new("ShaderNodeCombineXYZ")
    links.new(s_iso, vec_iso.inputs["X"])
    links.new(s_iso, vec_iso.inputs["Y"])
    links.new(s_iso, vec_iso.inputs["Z"])

    vec_rigid = nodes.new("ShaderNodeCombineXYZ")
    vec_rigid.inputs["X"].default_value = 1.0
    vec_rigid.inputs["Y"].default_value = 1.0
    vec_rigid.inputs["Z"].default_value = 1.0

    cmp_iso = nodes.new("FunctionNodeCompare")
    cmp_iso.data_type = "INT"
    cmp_iso.operation = "EQUAL"
    links.new(g_in.outputs["Scale Mode"], _enabled_input(cmp_iso, "A"))
    _enabled_input(cmp_iso, "B").default_value = 1

    cmp_rig = nodes.new("FunctionNodeCompare")
    cmp_rig.data_type = "INT"
    cmp_rig.operation = "EQUAL"
    links.new(g_in.outputs["Scale Mode"], _enabled_input(cmp_rig, "A"))
    _enabled_input(cmp_rig, "B").default_value = 2

    sw_iso = nodes.new("GeometryNodeSwitch")
    sw_iso.input_type = "VECTOR"
    links.new(cmp_iso.outputs["Result"], sw_iso.inputs["Switch"])
    links.new(vec_aniso.outputs["Vector"], _enabled_input(sw_iso, "False"))
    links.new(vec_iso.outputs["Vector"], _enabled_input(sw_iso, "True"))

    sw_mode = nodes.new("GeometryNodeSwitch")
    sw_mode.input_type = "VECTOR"
    links.new(cmp_rig.outputs["Result"], sw_mode.inputs["Switch"])
    links.new(_enabled_output(sw_iso, "Output"), _enabled_input(sw_mode, "False"))
    links.new(vec_rigid.outputs["Vector"], _enabled_input(sw_mode, "True"))
    scale_factor = _enabled_output(sw_mode, "Output")

    # Scalar offset scale (sn for ANISOTROPIC, s_iso for ISOTROPIC, 1.0 for RIGID)
    sw_off_iso = nodes.new("GeometryNodeSwitch")
    sw_off_iso.input_type = "FLOAT"
    links.new(cmp_iso.outputs["Result"], sw_off_iso.inputs["Switch"])
    links.new(sn, _enabled_input(sw_off_iso, "False"))
    links.new(s_iso, _enabled_input(sw_off_iso, "True"))

    sw_off_mode = nodes.new("GeometryNodeSwitch")
    sw_off_mode.input_type = "FLOAT"
    links.new(cmp_rig.outputs["Result"], sw_off_mode.inputs["Switch"])
    links.new(_enabled_output(sw_off_iso, "Output"), _enabled_input(sw_off_mode, "False"))
    _enabled_input(sw_off_mode, "True").default_value = 1.0
    off_scale = _enabled_output(sw_off_mode, "Output")

    # Deformed surface anchor: P_surf = (1 - u - v)*P0 + u*P1 + v*P2 = P0 + u*e1 + v*e2
    a_bary = _named_attr(nodes, ATTR_BARY, "FLOAT_VECTOR")
    sep_bary = nodes.new("ShaderNodeSeparateXYZ")
    links.new(_enabled_output(a_bary, "Attribute"), sep_bary.inputs["Vector"])
    ue1 = _vec_math(nodes, links, "SCALE", a=e1, scale=sep_bary.outputs["X"]).outputs["Vector"]
    ve2 = _vec_math(nodes, links, "SCALE", a=e2, scale=sep_bary.outputs["Y"]).outputs["Vector"]
    p_surf = _vec_math(nodes, links, "ADD", _vec_math(nodes, links, "ADD", p0, ue1).outputs["Vector"], ve2).outputs["Vector"]

    # Add rotated local offset (zero for mesh-to-splat; exact rest offset for bound captured 3DGS!)
    a_off = _named_attr(nodes, ATTR_LOCAL_OFFSET, "FLOAT_VECTOR")
    scaled_off = _vec_math(nodes, links, "SCALE", a=_enabled_output(a_off, "Attribute"), scale=off_scale).outputs["Vector"]
    rot_off = nodes.new("FunctionNodeRotateVector")
    links.new(scaled_off, rot_off.inputs["Vector"])
    links.new(R_curr, rot_off.inputs["Rotation"])
    p_new = _vec_math(nodes, links, "ADD", p_surf, rot_off.outputs["Vector"]).outputs["Vector"]

    # Live quaternion rotation: q_new = R_curr * gs_local_rot
    a_lrot = _named_attr(nodes, ATTR_LOCAL_ROT, "QUATERNION")
    lrot_out = _enabled_output(a_lrot, "Attribute")
    rot_new = nodes.new("FunctionNodeRotateRotation")
    rot_new.rotation_space = "LOCAL"
    links.new(R_curr, rot_new.inputs["Rotation"])
    links.new(lrot_out, rot_new.inputs["Rotate By"])

    # Project triangle-frame anisotropic stretch into each splat's own local axes via gs_local_rot:
    # s_fac_local_k = || scale_factor * RotateVector(e_k, gs_local_rot) || (exact for captured splats!).
    local_fac_axes = []
    for basis in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
        rv_b = nodes.new("FunctionNodeRotateVector")
        rv_b.inputs["Vector"].default_value = basis
        links.new(lrot_out, rv_b.inputs["Rotation"])
        mul_b = _vec_math(nodes, links, "MULTIPLY", scale_factor, rv_b.outputs["Vector"]).outputs["Vector"]
        len_b = _vec_math(nodes, links, "LENGTH", mul_b).outputs["Value"]
        local_fac_axes.append(len_b)
    scale_factor_local = nodes.new("ShaderNodeCombineXYZ")
    links.new(local_fac_axes[0], scale_factor_local.inputs["X"])
    links.new(local_fac_axes[1], scale_factor_local.inputs["Y"])
    links.new(local_fac_axes[2], scale_factor_local.inputs["Z"])

    # Live scale: gs_rest_scale * scale_factor_local * Splat Scale
    a_rscale = _named_attr(nodes, ATTR_REST_SCALE, "FLOAT_VECTOR")
    s_deformed = _vec_math(nodes, links, "MULTIPLY", _enabled_output(a_rscale, "Attribute"),
                           scale_factor_local.outputs["Vector"]).outputs["Vector"]
    s_final = _vec_math(nodes, links, "SCALE", a=s_deformed, scale=g_in.outputs["Splat Scale"]).outputs["Vector"]

    # Live surface normal: RotateVector(gs_local_normal, R_curr) for PGSR Principled BSDF relighting
    a_lnrm = _named_attr(nodes, ATTR_LOCAL_NORMAL, "FLOAT_VECTOR")
    nrm_rot = nodes.new("FunctionNodeRotateVector")
    links.new(_enabled_output(a_lnrm, "Attribute"), nrm_rot.inputs["Vector"])
    links.new(R_curr, nrm_rot.inputs["Rotation"])

    # Collapsed-triangle opacity fade: smoothly fade out splats if a triangle collapses below 5% rest area.
    area_raw = _math(nodes, links, "MULTIPLY", a=area2_raw, b_val=0.5).outputs["Value"]
    rest_area = _math(nodes, links, "MAXIMUM",
                      a=_math(nodes, links, "MULTIPLY", a=rm_sa, b=rm_sa).outputs["Value"],
                      b_val=1e-12).outputs["Value"]
    area_ratio = _math(nodes, links, "DIVIDE", a=area_raw, b=rest_area).outputs["Value"]
    area_fade = _math(nodes, links, "DIVIDE", a=area_ratio, b_val=0.05, use_clamp=True).outputs["Value"]

    # Live opacity modulation on radiance:base alpha channel (reading immutable gs_rest_rad_base)
    a_rad = _named_attr(nodes, ATTR_REST_RAD_BASE, "FLOAT_COLOR")
    sep_rad = nodes.new("FunctionNodeSeparateColor")
    links.new(_enabled_output(a_rad, "Attribute"), sep_rad.inputs["Color"])
    mod_alpha_raw = _math(nodes, links, "MULTIPLY", a=sep_rad.outputs["Alpha"], b=g_in.outputs["Opacity Mult"], use_clamp=True)
    mod_alpha = _math(nodes, links, "MULTIPLY", a=mod_alpha_raw.outputs["Value"], b=area_fade, use_clamp=True)
    comb_rad = nodes.new("FunctionNodeCombineColor")
    links.new(sep_rad.outputs["Red"], comb_rad.inputs["Red"])
    links.new(sep_rad.outputs["Green"], comb_rad.inputs["Green"])
    links.new(sep_rad.outputs["Blue"], comb_rad.inputs["Blue"])
    links.new(mod_alpha.outputs["Value"], comb_rad.inputs["Alpha"])

    # Bound mask: if gs_bound_mask exists (e.g. max_bind_distance with prune_unbound=False), freeze unbound splats.
    a_bmask = _named_attr(nodes, ATTR_BOUND_MASK, "BOOLEAN")
    not_bmask_exists = nodes.new("FunctionNodeBooleanMath")
    not_bmask_exists.operation = "NOT"
    links.new(_enabled_output(a_bmask, "Exists"), not_bmask_exists.inputs[0])
    is_bound_node = nodes.new("FunctionNodeBooleanMath")
    is_bound_node.operation = "OR"
    links.new(not_bmask_exists.outputs["Boolean"], is_bound_node.inputs[0])
    links.new(_enabled_output(a_bmask, "Attribute"), is_bound_node.inputs[1])
    is_bound = is_bound_node.outputs["Boolean"]

    rad_sel = nodes.new("FunctionNodeBooleanMath")
    rad_sel.operation = "AND"
    links.new(_enabled_output(a_rad, "Exists"), rad_sel.inputs[0])
    links.new(is_bound, rad_sel.inputs[1])

    # Wire geometry mutation pipeline (only mutating bound splats)
    cur_g = g_in.outputs["Geometry"]
    set_p = nodes.new("GeometryNodeSetPosition")
    links.new(cur_g, set_p.inputs["Geometry"])
    links.new(is_bound, set_p.inputs["Selection"])
    links.new(p_new, set_p.inputs["Position"])
    cur_g = set_p.outputs["Geometry"]

    cur_g = _store_attr(nodes, links, cur_g, "rotation", "QUATERNION", rot_new.outputs["Rotation"],
                        selection_out=is_bound).outputs["Geometry"]
    cur_g = _store_attr(nodes, links, cur_g, "scale", "FLOAT_VECTOR", s_final,
                        selection_out=is_bound).outputs["Geometry"]
    cur_g = _store_attr(nodes, links, cur_g, "normal", "FLOAT_VECTOR", nrm_rot.outputs["Vector"],
                        selection_out=is_bound).outputs["Geometry"]
    cur_g = _store_attr(nodes, links, cur_g, "radiance:base", "FLOAT_COLOR", comb_rad.outputs["Color"],
                        selection_out=rad_sel.outputs["Boolean"]).outputs["Geometry"]

    # Exact L1 Wigner-D SH rotation using dR = R_curr * gs_rest_tri_rot_inv
    a_tri_inv = _named_attr(nodes, ATTR_REST_TRI_ROT_INV, "QUATERNION")
    dR = nodes.new("FunctionNodeRotateRotation")
    dR.rotation_space = "LOCAL"
    links.new(R_curr, dR.inputs["Rotation"])
    links.new(_enabled_output(a_tri_inv, "Attribute"), dR.inputs["Rotate By"])
    cur_g = _add_l1_sh_rotation_chain(nodes, links, cur_g, dR.outputs["Rotation"], g_in.outputs["Rotate SH L1"], is_bound)

    # Final source-mesh validity switch: return rest cloud intact if source was deleted or vertex count changed.
    sw_valid = nodes.new("GeometryNodeSwitch")
    sw_valid.input_type = "GEOMETRY"
    links.new(mesh_valid.outputs["Boolean"], sw_valid.inputs["Switch"])
    links.new(g_in.outputs["Geometry"], _enabled_input(sw_valid, "False"))
    links.new(cur_g, _enabled_input(sw_valid, "True"))
    links.new(_enabled_output(sw_valid, "Output"), g_out.inputs["Geometry"])
    from ...v330_live_gn_registry import stamp_verified_tree
    stamp_verified_tree(tree, source_kind="gsplat_rig")
    return tree


def _socket_id_map(tree):
    return {
        item.name: item.identifier
        for item in tree.interface.items_tree
        if getattr(item, "in_out", "") == "INPUT"
    }


def _source_obj_info_node(tree):
    if tree is None:
        return None
    nd = tree.nodes.get("Angelo_GSplat_SourceMesh")
    if nd is not None and nd.bl_idname == "GeometryNodeObjectInfo":
        return nd
    return next((n for n in tree.nodes if n.bl_idname == "GeometryNodeObjectInfo"), None)


def set_rig_modifier_params(mod, *, source_mesh=None, deform_scale_mode=None, min_stretch=None,
                            max_stretch=None, splat_scale_mult=None, opacity_mult=None, rotate_sh_l1=None,
                            bound_verts=None):
    """Update exposed parameters on an ``ANGELO_GSPLAT_RIG`` Geometry Nodes modifier."""
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return {}
    tree = mod.node_group
    ids = _socket_id_map(tree)
    inputs = mod.properties.inputs

    def _get(sock_name, default=None):
        ident = ids.get(sock_name)
        if ident and hasattr(inputs, ident):
            return getattr(inputs, ident).value
        return default

    def _set(sock_name, val):
        ident = ids.get(sock_name)
        if ident and hasattr(inputs, ident):
            getattr(inputs, ident).value = val

    if source_mesh is not None:
        oi = _source_obj_info_node(tree)
        if oi is not None and "Object" in oi.inputs:
            oi.inputs["Object"].default_value = source_mesh
            from ...v330_live_gn_registry import stamp_verified_tree
            stamp_verified_tree(tree, source_kind="gsplat_rig")
        elif "Source Mesh" in ids:
            _set("Source Mesh", source_mesh)
    if deform_scale_mode is not None:
        _set("Scale Mode", int(SCALE_MODE_TO_INT.get(str(deform_scale_mode).upper(), 0)))
    cur_min = float(_get("Min Stretch", 0.45))
    cur_max = float(_get("Max Stretch", 2.2))
    eff_min = float(min_stretch) if min_stretch is not None else cur_min
    eff_max = float(max_stretch) if max_stretch is not None else cur_max
    if eff_max < eff_min:
        eff_max = eff_min
    if min_stretch is not None:
        _set("Min Stretch", eff_min)
    if max_stretch is not None or eff_max != cur_max:
        _set("Max Stretch", eff_max)
    if splat_scale_mult is not None:
        _set("Splat Scale", float(splat_scale_mult))
    if opacity_mult is not None:
        _set("Opacity Mult", float(opacity_mult))
    if rotate_sh_l1 is not None:
        _set("Rotate SH L1", bool(rotate_sh_l1))
    if bound_verts is not None:
        _set("Bound Verts", max(0, int(bound_verts)))
    return read_rig_modifier_params(mod)


def read_rig_modifier_params(mod):
    """Read current parameter values from an ``ANGELO_GSPLAT_RIG`` Geometry Nodes modifier."""
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return {}
    tree = mod.node_group
    ids = _socket_id_map(tree)
    inputs = mod.properties.inputs

    def _get(sock_name, default=None):
        ident = ids.get(sock_name)
        if ident and hasattr(inputs, ident):
            return getattr(inputs, ident).value
        return default

    oi = _source_obj_info_node(tree)
    src = oi.inputs["Object"].default_value if (oi is not None and "Object" in oi.inputs and not oi.inputs["Object"].is_linked) else _get("Source Mesh")
    mode_i = int(_get("Scale Mode", 0) or 0)
    return {
        "source_mesh": src.name if src is not None else None,
        "deform_scale_mode": INT_TO_SCALE_MODE.get(mode_i, "ANISOTROPIC"),
        "min_stretch": round(float(_get("Min Stretch", 0.45)), 4),
        "max_stretch": round(float(_get("Max Stretch", 2.2)), 4),
        "splat_scale_mult": round(float(_get("Splat Scale", 1.0)), 4),
        "opacity_mult": round(float(_get("Opacity Mult", 1.0)), 4),
        "rotate_sh_l1": bool(_get("Rotate SH L1", True)),
        "bound_verts": int(_get("Bound Verts", 0) or 0),
    }


def attach_gsplat_rig_modifier(splat_obj, mesh_obj, *, deform_scale_mode="ANISOTROPIC", min_stretch=0.45,
                               max_stretch=2.2, splat_scale_mult=1.0, opacity_mult=1.0, rotate_sh_l1=True,
                               bound_verts=None):
    """Attach (or update) the compiled ``ANGELO_GSPLAT_RIG`` Geometry Nodes modifier on ``splat_obj``."""
    mod = splat_obj.modifiers.get(RIG_MODIFIER_NAME)
    if mod is None or mod.type != "NODES":
        if mod is not None:
            splat_obj.modifiers.remove(mod)
        mod = splat_obj.modifiers.new(RIG_MODIFIER_NAME, "NODES")
    if mod.node_group is None:
        mod.node_group = build_gsplat_triangle_rig_node_group(f"{RIG_NODE_GROUP_PREFIX}_{splat_obj.name}")
    params = set_rig_modifier_params(
        mod,
        source_mesh=mesh_obj,
        deform_scale_mode=deform_scale_mode,
        min_stretch=min_stretch,
        max_stretch=max_stretch,
        splat_scale_mult=splat_scale_mult,
        opacity_mult=opacity_mult,
        rotate_sh_l1=rotate_sh_l1,
        bound_verts=bound_verts,
    )
    splat_obj["angelo_gsplat_rig_mesh"] = mesh_obj.name if mesh_obj is not None else ""
    return mod, params


def set_density_heatmap_material(splat_obj, enabled=True):
    """Toggle a blue -> cyan -> yellow -> red density heatmap preview material on ``splat_obj``."""
    if bpy is None:
        raise RuntimeError("set_density_heatmap_material requires Blender (bpy).")
    mat_name = f"{splat_obj.name}{HEATMAP_MATERIAL_SUFFIX}"
    cur_mat = splat_obj.data.materials[0] if len(splat_obj.data.materials) else None
    cur_is_heatmap = cur_mat is not None and cur_mat.name.endswith(HEATMAP_MATERIAL_SUFFIX)
    if enabled:
        if cur_mat is not None and not cur_is_heatmap:
            splat_obj["angelo_gsplat_prev_mat"] = cur_mat.name
            splat_obj["angelo_gsplat_prev_mat_fake_user"] = bool(getattr(cur_mat, "use_fake_user", False))
            # Keep original material refcounted across .blend saves without ID-valued custom properties.
            try:
                cur_mat.use_fake_user = True
            except Exception:
                pass
        mat = bpy.data.materials.get(mat_name) or bpy.data.materials.new(mat_name)
        if mat.node_tree is None:
            mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        n_attr = nt.nodes.new("ShaderNodeAttribute")
        n_attr.attribute_name = ATTR_DENSITY_HEAT
        n_attr.location = (-560, 0)
        n_ramp = nt.nodes.new("ShaderNodeValToRGB")
        n_ramp.location = (-300, 0)
        cr = n_ramp.color_ramp
        cr.interpolation = "LINEAR"
        cr.elements[0].position, cr.elements[0].color = 0.0, (0.04, 0.22, 0.85, 1.0)
        cr.elements[1].position, cr.elements[1].color = 1.0, (0.95, 0.12, 0.08, 1.0)
        e_cyan = cr.elements.new(0.32)
        e_cyan.color = (0.08, 0.78, 0.88, 1.0)
        e_yel = cr.elements.new(0.68)
        e_yel.color = (0.98, 0.86, 0.12, 1.0)
        n_emit = nt.nodes.new("ShaderNodeEmission")
        n_emit.location = (60, 0)
        n_out = nt.nodes.new("ShaderNodeOutputMaterial")
        n_out.location = (280, 0)
        nt.links.new(n_attr.outputs["Fac"], n_ramp.inputs["Fac"])
        nt.links.new(n_ramp.outputs["Color"], n_emit.inputs["Color"])
        nt.links.new(n_emit.outputs["Emission"], n_out.inputs["Surface"])
        splat_obj.data.materials.clear()
        splat_obj.data.materials.append(mat)
        splat_obj["angelo_gsplat_heatmap_on"] = True
        return {"heatmap_enabled": True, "material": mat.name}

    # Never wipe an existing relight/custom material when heatmap is already off!
    was_on = bool(splat_obj.get("angelo_gsplat_heatmap_on", False)) or cur_is_heatmap
    if not was_on:
        splat_obj["angelo_gsplat_heatmap_on"] = False
        return {"heatmap_enabled": False, "material": cur_mat.name if cur_mat is not None else None, "unchanged": True}

    prev_name = str(splat_obj.get("angelo_gsplat_prev_mat") or "")
    prev_mat = bpy.data.materials.get(prev_name) if prev_name else None
    prev_fu = bool(splat_obj.get("angelo_gsplat_prev_mat_fake_user", False))
    splat_obj.data.materials.clear()
    if prev_mat is not None:
        splat_obj.data.materials.append(prev_mat)
        try:
            prev_mat.use_fake_user = prev_fu
        except Exception:
            pass
    for k in ("angelo_gsplat_prev_mat", "angelo_gsplat_prev_mat_fake_user"):
        if k in splat_obj:
            del splat_obj[k]
    splat_obj["angelo_gsplat_heatmap_on"] = False
    return {"heatmap_enabled": False, "material": prev_mat.name if prev_mat is not None else None}
