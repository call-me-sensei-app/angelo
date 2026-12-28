# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flat Geometry Nodes builder for ``ANGELO_PAINTERLY_FOLIAGE`` (Blender 5.3.1, live-GN verified)."""

import math

import bpy

from ... import v330_live_gn_registry as live_gn
from .spec import GN_SOURCE_KIND, GN_TREE_PREFIX, MODIFIER_NAME


def _add_in(tree, name, socket_type, default=None, *, min_val=None, max_val=None, subtype=None):
    sock = tree.interface.new_socket(name=name, in_out="INPUT", socket_type=socket_type)
    if default is not None and hasattr(sock, "default_value"):
        sock.default_value = default
    if min_val is not None and hasattr(sock, "min_value"):
        sock.min_value = min_val
    if max_val is not None and hasattr(sock, "max_value"):
        sock.max_value = max_val
    if subtype is not None and hasattr(sock, "subtype"):
        try:
            sock.subtype = subtype
        except (TypeError, ValueError):
            pass
    return sock


def _by_id(sockets, identifier):
    for s in sockets:
        if s.identifier == identifier:
            return s
    return sockets[identifier]


def _math(nt, op, a=None, b=None, c=None, *, clamp=False, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMath")
    n.operation, n.use_clamp, n.location = op, clamp, loc
    for idx, val in ((0, a), (1, b), (2, c)):
        if val is None:
            continue
        if isinstance(val, (int, float)):
            n.inputs[idx].default_value = float(val)
        else:
            nt.links.new(val, n.inputs[idx])
    return n.outputs["Value"]


def _vmath(nt, op, a=None, b=None, *, scale=None, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeVectorMath")
    n.operation, n.location = op, loc
    for idx, val in ((0, a), (1, b)):
        if val is None:
            continue
        if isinstance(val, (tuple, list)):
            n.inputs[idx].default_value = tuple(val)
        else:
            nt.links.new(val, n.inputs[idx])
    if scale is not None:
        s_sock = next((s for s in n.inputs if s.name == "Scale"), n.inputs[3])
        if isinstance(scale, (int, float)):
            s_sock.default_value = float(scale)
        else:
            nt.links.new(scale, s_sock)
    return n.outputs["Value"] if op in ("DOT_PRODUCT", "LENGTH", "DISTANCE") else n.outputs["Vector"]


def _mix_vec(nt, fac, a, b, *, clamp_factor=True, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMix")
    n.data_type, n.clamp_factor, n.location = "VECTOR", clamp_factor, loc
    fac_s = _by_id(n.inputs, "Factor_Float")
    if isinstance(fac, (int, float)):
        fac_s.default_value = float(fac)
    else:
        nt.links.new(fac, fac_s)
    for sid, val in (("A_Vector", a), ("B_Vector", b)):
        sock = _by_id(n.inputs, sid)
        if isinstance(val, (tuple, list)):
            sock.default_value = tuple(val)
        else:
            nt.links.new(val, sock)
    return _by_id(n.outputs, "Result_Vector")


def _switch(nt, input_type, cond, false_val, true_val, *, loc=(0, 0)):
    n = nt.nodes.new("GeometryNodeSwitch")
    n.input_type, n.location = input_type, loc
    nt.links.new(cond, n.inputs["Switch"])
    for key, val in (("False", false_val), ("True", true_val)):
        sock = n.inputs[key]
        if isinstance(val, (int, float, bool)):
            sock.default_value = val
        elif isinstance(val, (tuple, list)):
            sock.default_value = tuple(val)
        else:
            nt.links.new(val, sock)
    return n.outputs["Output"]


def _sample_smooth_proxy_normal(nt, proxy_geom, *, sample_pos=None, loc=(0, 0)):
    """Sample smoothly interpolated POINT-domain proxy surface normals."""
    inp_n = nt.nodes.new("GeometryNodeInputNormal")
    inp_n.location = (loc[0] - 360, loc[1] + 60)
    fod = nt.nodes.new("GeometryNodeFieldOnDomain")
    fod.domain, fod.data_type, fod.location = "POINT", "FLOAT_VECTOR", (loc[0] - 180, loc[1] + 60)
    nt.links.new(inp_n.outputs["Normal"], fod.inputs["Value"])
    sns = nt.nodes.new("GeometryNodeSampleNearestSurface")
    sns.data_type, sns.location = "FLOAT_VECTOR", loc
    nt.links.new(proxy_geom, sns.inputs["Mesh"])
    nt.links.new(fod.outputs["Value"], sns.inputs["Value"])
    if sample_pos is not None:
        nt.links.new(sample_pos, sns.inputs["Sample Position"])
    return _vmath(nt, "NORMALIZE", sns.outputs["Value"], loc=(loc[0] + 200, loc[1]))


def _build_card_mesh(nt, gi):
    """Build 9-vertex chamfered inscribed-octagon cupped card mesh with undistorted UVMap."""
    grid = nt.nodes.new("GeometryNodeMeshGrid")
    grid.inputs["Size X"].default_value = 1.0
    grid.inputs["Size Y"].default_value = 1.0
    grid.inputs["Vertices X"].default_value = 3
    grid.inputs["Vertices Y"].default_value = 3
    grid.location = (-580, -1100)

    gpos = nt.nodes.new("GeometryNodeInputPosition")
    gsep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(gpos.outputs["Position"], gsep.inputs["Vector"])
    axy = _math(nt, "MULTIPLY", _math(nt, "ABSOLUTE", gsep.outputs["X"]), _math(nt, "ABSOLUTE", gsep.outputs["Y"]))
    k_cham = _math(nt, "MULTIPLY_ADD", axy, -1.12, 1.0)
    cx = _math(nt, "MULTIPLY", gsep.outputs["X"], k_cham)
    cy = _math(nt, "MULTIPLY", gsep.outputs["Y"], k_cham)

    uv_comb = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(_math(nt, "ADD", cx, 0.5), uv_comb.inputs["X"])
    nt.links.new(_math(nt, "ADD", cy, 0.5), uv_comb.inputs["Y"])

    r2 = _math(nt, "ADD", _math(nt, "MULTIPLY", cx, cx), _math(nt, "MULTIPLY", cy, cy))
    cz = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", r2, -3.5), _math(nt, "MULTIPLY", gi.outputs["Card Cup"], gi.outputs["Card Size"]))
    pos_comb = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(_math(nt, "MULTIPLY", cx, gi.outputs["Card Size"]), pos_comb.inputs["X"])
    nt.links.new(_math(nt, "MULTIPLY", cy, gi.outputs["Card Size"]), pos_comb.inputs["Y"])
    nt.links.new(cz, pos_comb.inputs["Z"])

    st_uv = nt.nodes.new("GeometryNodeStoreNamedAttribute")
    st_uv.domain, st_uv.data_type = "CORNER", "FLOAT2"
    st_uv.inputs["Name"].default_value = "UVMap"
    nt.links.new(grid.outputs["Mesh"], st_uv.inputs["Geometry"])
    nt.links.new(uv_comb.outputs["Vector"], st_uv.inputs["Value"])

    card_pos = nt.nodes.new("GeometryNodeSetPosition")
    nt.links.new(st_uv.outputs["Geometry"], card_pos.inputs["Geometry"])
    nt.links.new(pos_comb.outputs["Vector"], card_pos.inputs["Position"])
    return card_pos.outputs["Geometry"]


def build_painterly_foliage_node_group(name=None, *, animated_wind=True):
    """Build and structurally stamp the flat ``ANGELO_PAINTERLY_FOLIAGE`` GeometryNodeTree."""
    tree_name = name or (GN_TREE_PREFIX if animated_wind else f"{GN_TREE_PREFIX}_Static")
    nt = bpy.data.node_groups.new(tree_name, "GeometryNodeTree")

    nt.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    nt.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    _add_in(nt, "Density", "NodeSocketFloat", 48.0, min_val=0.01, max_val=400.0)
    _add_in(nt, "Min Spacing", "NodeSocketFloat", 0.08, min_val=0.005, max_val=4.0, subtype="DISTANCE")
    _add_in(nt, "Density Mask", "NodeSocketString", "")
    _add_in(nt, "Seed", "NodeSocketInt", 7, min_val=0, max_val=1000000)
    _add_in(nt, "Card Size", "NodeSocketFloat", 0.46, min_val=0.04, max_val=3.0, subtype="DISTANCE")
    _add_in(nt, "Scale Jitter", "NodeSocketFloat", 0.32, min_val=0.0, max_val=0.85, subtype="FACTOR")
    _add_in(nt, "Roll Jitter", "NodeSocketFloat", 0.75, min_val=0.0, max_val=1.0, subtype="FACTOR")
    _add_in(nt, "Card Cup", "NodeSocketFloat", 0.16, min_val=0.0, max_val=0.5, subtype="FACTOR")
    _add_in(nt, "Fan Spread", "NodeSocketFloat", 0.42, min_val=0.0, max_val=1.0, subtype="FACTOR")
    _add_in(nt, "Edge Fluff", "NodeSocketFloat", 0.24, min_val=0.0, max_val=1.0, subtype="FACTOR")
    _add_in(nt, "Cluster Variation", "NodeSocketFloat", 0.35, min_val=0.0, max_val=1.0, subtype="FACTOR")
    _add_in(nt, "Normal Blend", "NodeSocketFloat", 0.86, min_val=0.0, max_val=1.0, subtype="FACTOR")
    _add_in(nt, "Wind Strength", "NodeSocketFloat", 0.28, min_val=0.0, max_val=2.0)
    _add_in(nt, "Wind Speed", "NodeSocketFloat", 1.2, min_val=0.0, max_val=8.0)
    _add_in(nt, "Billboard", "NodeSocketBool", False)
    _add_in(nt, "View Camera", "NodeSocketObject")
    _add_in(nt, "Realize", "NodeSocketBool", True)
    _add_in(nt, "Bake Rest", "NodeSocketBool", False)
    _add_in(nt, "Leaf Material", "NodeSocketMaterial")

    gi = nt.nodes.new("NodeGroupInput")
    gi.location = (-2200, 0)
    go = nt.nodes.new("NodeGroupOutput")
    go.location = (2200, 0)

    # 1. Density mask + 3D sky-hole noise.
    dmask_attr = nt.nodes.new("GeometryNodeInputNamedAttribute")
    dmask_attr.data_type = "FLOAT"
    nt.links.new(gi.outputs["Density Mask"], dmask_attr.inputs["Name"])
    mask_val = _switch(nt, "FLOAT", dmask_attr.outputs["Exists"], 1.0, dmask_attr.outputs["Attribute"])

    sky_noise = nt.nodes.new("ShaderNodeTexNoise")
    sky_noise.noise_dimensions = "3D"
    sky_noise.inputs["Scale"].default_value = 2.1
    sky_noise.inputs["Detail"].default_value = 2.0
    noise_boost = _math(nt, "MULTIPLY", sky_noise.outputs["Fac"], 1.35, clamp=True)
    one_minus_cv = _math(nt, "SUBTRACT", 1.0, gi.outputs["Cluster Variation"], clamp=True)
    cluster_fac = _math(nt, "ADD", one_minus_cv, _math(nt, "MULTIPLY", noise_boost, gi.outputs["Cluster Variation"]), clamp=True)
    dens_fac = _math(nt, "MULTIPLY", mask_val, cluster_fac, clamp=True)

    # 2. Poisson-disk scatter on GI.Geometry.
    dist = nt.nodes.new("GeometryNodeDistributePointsOnFaces")
    dist.distribute_method = "POISSON"
    nt.links.new(gi.outputs["Geometry"], dist.inputs["Mesh"])
    nt.links.new(gi.outputs["Min Spacing"], dist.inputs["Distance Min"])
    nt.links.new(gi.outputs["Density"], dist.inputs["Density Max"])
    nt.links.new(dens_fac, dist.inputs["Density Factor"])
    nt.links.new(gi.outputs["Seed"], dist.inputs["Seed"])

    # 3. Smooth canopy normal + edge fluff + per-point attributes.
    n_pt = _sample_smooth_proxy_normal(nt, gi.outputs["Geometry"], loc=(-900, 420))

    def _rand_float(mn, mx, seed_add):
        rv = nt.nodes.new("FunctionNodeRandomValue")
        rv.data_type = "FLOAT"
        rv.inputs["Min"].default_value = float(mn)
        rv.inputs["Max"].default_value = float(mx)
        nt.links.new(_math(nt, "ADD", gi.outputs["Seed"], seed_add), rv.inputs["Seed"])
        return rv.outputs["Value"]

    rand_id = _rand_float(0.0, 1.0, 11)
    rand_hue = _rand_float(0.0, 1.0, 23)
    rand_val = _rand_float(0.0, 1.0, 37)
    rand_fluff = _rand_float(-0.35, 1.0, 53)
    rand_scale = _rand_float(-1.0, 1.0, 71)
    rand_roll = _rand_float(-math.pi, math.pi, 89)
    rand_wind = _rand_float(0.0, 1.0, 131)

    fluff_amp = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", rand_fluff, gi.outputs["Edge Fluff"]), gi.outputs["Card Size"])
    set_pt_pos = nt.nodes.new("GeometryNodeSetPosition")
    nt.links.new(dist.outputs["Points"], set_pt_pos.inputs["Geometry"])
    nt.links.new(_vmath(nt, "SCALE", n_pt, scale=fluff_amp), set_pt_pos.inputs["Offset"])

    sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(n_pt, sep_n.inputs["Vector"])
    sky_ao = _math(nt, "MULTIPLY_ADD", sep_n.outputs["Z"], 0.42, 0.58, clamp=True)

    comb_col = nt.nodes.new("FunctionNodeCombineColor")
    nt.links.new(rand_id, comb_col.inputs["Red"])
    nt.links.new(rand_hue, comb_col.inputs["Green"])
    nt.links.new(rand_val, comb_col.inputs["Blue"])
    nt.links.new(sky_ao, comb_col.inputs["Alpha"])

    st_card = nt.nodes.new("GeometryNodeStoreNamedAttribute")
    st_card.domain, st_card.data_type = "POINT", "FLOAT_COLOR"
    st_card.inputs["Name"].default_value = "pf_card"
    nt.links.new(set_pt_pos.outputs["Geometry"], st_card.inputs["Geometry"])
    nt.links.new(comb_col.outputs["Color"], st_card.inputs["Value"])

    inp_pos_pt = nt.nodes.new("GeometryNodeInputPosition")
    st_piv = nt.nodes.new("GeometryNodeStoreNamedAttribute")
    st_piv.domain, st_piv.data_type = "POINT", "FLOAT_VECTOR"
    st_piv.inputs["Name"].default_value = "pf_pivot"
    nt.links.new(st_card.outputs["Geometry"], st_piv.inputs["Geometry"])
    nt.links.new(inp_pos_pt.outputs["Position"], st_piv.inputs["Value"])

    w_mask = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY_ADD", rand_wind, 0.65, 0.35, clamp=True), sky_ao, clamp=True)
    st_wind = nt.nodes.new("GeometryNodeStoreNamedAttribute")
    st_wind.domain, st_wind.data_type = "POINT", "FLOAT"
    st_wind.inputs["Name"].default_value = "wind_mask"
    nt.links.new(st_piv.outputs["Geometry"], st_wind.inputs["Geometry"])
    nt.links.new(w_mask, st_wind.inputs["Value"])

    # 4. Card geometry & FANNED (upright +Z!) vs BILLBOARD orientation.
    card_geom = _build_card_mesh(nt, gi)

    rv_dir = nt.nodes.new("FunctionNodeRandomValue")
    rv_dir.data_type = "FLOAT_VECTOR"
    rv_dir.inputs["Min"].default_value = (-1.0, -1.0, -1.0)
    rv_dir.inputs["Max"].default_value = (1.0, 1.0, 1.0)
    nt.links.new(_math(nt, "ADD", gi.outputs["Seed"], 101), rv_dir.inputs["Seed"])
    fan_dir = _vmath(nt, "NORMALIZE", _mix_vec(nt, gi.outputs["Fan Spread"], n_pt, _vmath(nt, "NORMALIZE", rv_dir.outputs["Value"])))

    al_f1 = nt.nodes.new("FunctionNodeAlignRotationToVector")
    al_f1.axis, al_f1.pivot_axis = "Z", "AUTO"
    nt.links.new(fan_dir, al_f1.inputs["Vector"])
    al_f2 = nt.nodes.new("FunctionNodeAlignRotationToVector")
    al_f2.axis, al_f2.pivot_axis = "Y", "Z"
    # Upright +Z alignment keeps directional brush silhouettes (PINE_DAB fan, CLOUD_PUFF flat bottom) upright!
    al_f2.inputs["Vector"].default_value = (0.0, 0.0, 1.0)
    nt.links.new(al_f1.outputs["Rotation"], al_f2.inputs["Rotation"])

    cam_info = nt.nodes.new("GeometryNodeObjectInfo")
    cam_info.transform_space = "RELATIVE"
    nt.links.new(gi.outputs["View Camera"], cam_info.inputs["Object"])
    to_cam = _vmath(nt, "NORMALIZE", _vmath(nt, "SUBTRACT", cam_info.outputs["Location"], inp_pos_pt.outputs["Position"]))
    al_b1 = nt.nodes.new("FunctionNodeAlignRotationToVector")
    al_b1.axis, al_b1.pivot_axis = "Z", "AUTO"
    nt.links.new(to_cam, al_b1.inputs["Vector"])
    al_b2 = nt.nodes.new("FunctionNodeAlignRotationToVector")
    al_b2.axis, al_b2.pivot_axis = "Y", "Z"
    al_b2.inputs["Vector"].default_value = (0.0, 0.0, 1.0)
    nt.links.new(al_b1.outputs["Rotation"], al_b2.inputs["Rotation"])

    not_bake = nt.nodes.new("FunctionNodeBooleanMath")
    not_bake.operation = "NOT"
    nt.links.new(gi.outputs["Bake Rest"], not_bake.inputs[0])
    use_bb = nt.nodes.new("FunctionNodeBooleanMath")
    use_bb.operation = "AND"
    nt.links.new(gi.outputs["Billboard"], use_bb.inputs[0])
    nt.links.new(not_bake.outputs["Boolean"], use_bb.inputs[1])
    rot_final = _switch(nt, "ROTATION", use_bb.outputs["Boolean"], al_f2.outputs["Rotation"], al_b2.outputs["Rotation"])

    sc_clamp = _math(nt, "MAXIMUM", _math(nt, "MULTIPLY_ADD", rand_scale, gi.outputs["Scale Jitter"], 1.0), 0.25)
    sc_vec = nt.nodes.new("ShaderNodeCombineXYZ")
    for ax_name in ("X", "Y", "Z"):
        nt.links.new(sc_clamp, sc_vec.inputs[ax_name])

    # 5. Instance + seeded roll jitter + optional SceneTime wind (omitted on static tree for zero frame-change deps).
    inst = nt.nodes.new("GeometryNodeInstanceOnPoints")
    nt.links.new(st_wind.outputs["Geometry"], inst.inputs["Points"])
    nt.links.new(card_geom, inst.inputs["Instance"])
    nt.links.new(rot_final, inst.inputs["Rotation"])
    nt.links.new(sc_vec.outputs["Vector"], inst.inputs["Scale"])

    wz = _math(nt, "MULTIPLY", rand_roll, gi.outputs["Roll Jitter"])
    rot_loc = nt.nodes.new("ShaderNodeCombineXYZ")
    if animated_wind:
        eff_wind = _switch(nt, "FLOAT", gi.outputs["Bake Rest"], gi.outputs["Wind Strength"], 0.0)
        stime = nt.nodes.new("GeometryNodeInputSceneTime")
        w_t = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", stime.outputs["Seconds"], gi.outputs["Wind Speed"]), 2.4)
        p_sep = nt.nodes.new("ShaderNodeSeparateXYZ")
        nt.links.new(inp_pos_pt.outputs["Position"], p_sep.inputs["Vector"])
        p_xy = _math(nt, "ADD", p_sep.outputs["X"], p_sep.outputs["Y"])
        w_phase = _math(nt, "ADD", _math(nt, "MULTIPLY_ADD", p_xy, 1.25, w_t), _math(nt, "MULTIPLY", rand_wind, 6.2831853))
        w_amp = _math(nt, "MULTIPLY", _math(nt, "MULTIPLY", eff_wind, w_mask), 0.22)
        wx = _math(nt, "MULTIPLY", _math(nt, "SINE", w_phase), w_amp)
        wy = _math(nt, "MULTIPLY", _math(nt, "COSINE", _math(nt, "MULTIPLY_ADD", w_phase, 0.77, 1.1)), _math(nt, "MULTIPLY", w_amp, 0.72))
        nt.links.new(wx, rot_loc.inputs["X"])
        nt.links.new(wy, rot_loc.inputs["Y"])
    nt.links.new(wz, rot_loc.inputs["Z"])

    rot_inst = nt.nodes.new("GeometryNodeRotateInstances")
    rot_inst.inputs["Local Space"].default_value = True
    nt.links.new(inst.outputs["Instances"], rot_inst.inputs["Instances"])
    nt.links.new(rot_loc.outputs["Vector"], rot_inst.inputs["Rotation"])

    # 6a. INSTANCED branch: blend local card normal (0,0,1) with instance-local canopy normal via Normal Blend!
    n_inst = _sample_smooth_proxy_normal(nt, gi.outputs["Geometry"], loc=(1340, 420))
    inst_xf = nt.nodes.new("GeometryNodeInstanceTransform")
    xf_t = nt.nodes.new("FunctionNodeTransposeMatrix")
    nt.links.new(inst_xf.outputs["Transform"], xf_t.inputs["Matrix"])
    xf_dir = nt.nodes.new("FunctionNodeTransformDirection")
    nt.links.new(n_inst, xf_dir.inputs["Direction"])
    nt.links.new(xf_t.outputs["Matrix"], xf_dir.inputs["Transform"])
    pf_nl_proxy = _vmath(nt, "NORMALIZE", xf_dir.outputs["Direction"])
    pf_nl_blended = _vmath(nt, "NORMALIZE", _mix_vec(nt, gi.outputs["Normal Blend"], (0.0, 0.0, 1.0), pf_nl_proxy))

    st_nl = nt.nodes.new("GeometryNodeStoreNamedAttribute")
    st_nl.domain, st_nl.data_type = "INSTANCE", "FLOAT_VECTOR"
    st_nl.inputs["Name"].default_value = "pf_nl"
    nt.links.new(rot_inst.outputs["Instances"], st_nl.inputs["Geometry"])
    nt.links.new(pf_nl_blended, st_nl.inputs["Value"])

    # 6b. REALIZED branch: RealizeInstances -> SetShadeSmooth -> SetMeshNormal(FREE, POINT).
    realize = nt.nodes.new("GeometryNodeRealizeInstances")
    nt.links.new(rot_inst.outputs["Instances"], realize.inputs["Geometry"])
    smooth = nt.nodes.new("GeometryNodeSetShadeSmooth")
    smooth.inputs["Shade Smooth"].default_value = True
    nt.links.new(realize.outputs["Geometry"], smooth.inputs["Geometry"])

    n_real_proxy = _sample_smooth_proxy_normal(nt, gi.outputs["Geometry"], loc=(1580, -340))
    n_real_card = nt.nodes.new("GeometryNodeInputNormal")
    n_blended = _vmath(nt, "NORMALIZE", _mix_vec(nt, gi.outputs["Normal Blend"], n_real_card.outputs["Normal"], n_real_proxy))

    smn = nt.nodes.new("GeometryNodeSetMeshNormal")
    smn.mode, smn.domain = "FREE", "POINT"
    nt.links.new(smooth.outputs["Geometry"], smn.inputs["Mesh"])
    nt.links.new(n_blended, smn.inputs["Custom Normal"])

    # 7. Switch INSTANCED vs REALIZED (Bake Rest always forces REALIZED), then SetMaterial -> Output.
    do_realize = nt.nodes.new("FunctionNodeBooleanMath")
    do_realize.operation = "OR"
    nt.links.new(gi.outputs["Realize"], do_realize.inputs[0])
    nt.links.new(gi.outputs["Bake Rest"], do_realize.inputs[1])

    geom_sw = _switch(nt, "GEOMETRY", do_realize.outputs["Boolean"], st_nl.outputs["Geometry"], smn.outputs["Mesh"])
    set_mat = nt.nodes.new("GeometryNodeSetMaterial")
    nt.links.new(geom_sw, set_mat.inputs["Geometry"])
    nt.links.new(gi.outputs["Leaf Material"], set_mat.inputs["Material"])
    nt.links.new(set_mat.outputs["Geometry"], go.inputs["Geometry"])

    live_gn.stamp_verified_tree(nt, source_kind=GN_SOURCE_KIND)
    return nt


def get_or_build_shared_node_group(*, animated_wind=True):
    """Reuse one structurally verified shared node group per wind variant (zero datablock bloat)."""
    target_name = GN_TREE_PREFIX if animated_wind else f"{GN_TREE_PREFIX}_Static"
    existing = bpy.data.node_groups.get(target_name)
    if existing is not None:
        ok, man, _det = live_gn.verify_tree_manifest(existing)
        if ok and man and man.get("source") == GN_SOURCE_KIND:
            has_stime = any(n.bl_idname == "GeometryNodeInputSceneTime" for n in existing.nodes)
            if has_stime == bool(animated_wind):
                return existing
    return build_painterly_foliage_node_group(target_name, animated_wind=animated_wind)


def _socket_id_map(tree):
    return {
        item.name: item.identifier
        for item in tree.interface.items_tree
        if getattr(item, "item_type", "SOCKET") == "SOCKET" and item.in_out == "INPUT"
    }


def set_modifier_inputs(modifier, values):
    """Write concrete modifier socket values (Blender 5.3 ``properties.inputs`` + legacy fallback)."""
    tree = getattr(modifier, "node_group", None)
    if tree is None:
        return
    smap = _socket_id_map(tree)
    inputs = getattr(getattr(modifier, "properties", None), "inputs", None)
    for name, val in values.items():
        sid = smap.get(name)
        if sid is None:
            continue
        written = False
        if inputs is not None:
            ent = getattr(inputs, sid, None)
            if ent is None:
                try:
                    ent = inputs[sid] if sid in inputs else None
                except Exception:
                    ent = None
            if ent is not None and hasattr(ent, "value"):
                try:
                    ent.value = val
                    written = True
                except (TypeError, ValueError, AttributeError):
                    pass
        if not written:
            try:
                modifier[sid] = val
            except (TypeError, KeyError, AttributeError):
                pass
    try:
        modifier.id_data.update_tag()
    except Exception:
        pass


def read_modifier_inputs(modifier):
    """Read concrete modifier socket values keyed by friendly input name."""
    tree = getattr(modifier, "node_group", None)
    if tree is None:
        return {}
    return {
        item.name: live_gn.read_modifier_input_value(modifier, item.identifier, getattr(item, "default_value", None))
        for item in tree.interface.items_tree
        if getattr(item, "item_type", "SOCKET") == "SOCKET" and item.in_out == "INPUT" and item.socket_type != "NodeSocketGeometry"
    }


def attach_painterly_modifier(proxy_obj, *, leaf_material=None, input_values=None, rebuild=False, animated_wind=None):
    """Attach (at index 0) or refresh ``ANGELO_PAINTERLY_FOLIAGE`` live GN modifier on ``proxy_obj``."""
    vals = dict(input_values or {})
    if animated_wind is None:
        animated_wind = float(vals.get("Wind Strength", 0.28) or 0.0) > 1e-4

    existing = proxy_obj.modifiers.get(MODIFIER_NAME)
    if existing is not None and (existing.type != "NODES" or rebuild):
        proxy_obj.modifiers.remove(existing)
        existing = None

    if existing is None:
        mod = proxy_obj.modifiers.new(MODIFIER_NAME, "NODES")
        if len(proxy_obj.modifiers) > 1:
            try:
                proxy_obj.modifiers.move(len(proxy_obj.modifiers) - 1, 0)
            except Exception:
                pass
        mod.node_group = get_or_build_shared_node_group(animated_wind=animated_wind)
    else:
        mod = existing
        ok, _m, _d = live_gn.verify_tree_manifest(mod.node_group)
        if not ok:
            mod.node_group = get_or_build_shared_node_group(animated_wind=animated_wind)
        else:
            has_stime = any(n.bl_idname == "GeometryNodeInputSceneTime" for n in mod.node_group.nodes)
            if has_stime != bool(animated_wind):
                cur = read_modifier_inputs(mod)
                cur.update(vals)
                vals = cur
                mod.node_group = get_or_build_shared_node_group(animated_wind=animated_wind)

    mod.show_in_editmode = False
    if leaf_material is not None:
        vals["Leaf Material"] = leaf_material
    set_modifier_inputs(mod, vals)
    return mod
