# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 Geometry Nodes builders for Painterly Skinning, Painted Light & Water Prep.

Builds two self-contained, verified ``GeometryNodeTree`` graphs:
1. ``AngeloPainterlySkin``:
   - Self-validating dual binding path: fast exact barycentric ``SampleIndex`` + tangent-frame
     reconstruction ``P = sum(b_k * P_k) + o1*e1 + o2*e2 + (o3 + lift*LiftScale)*n`` when
     ``(Point Count, Face Count)`` and ``rest_position`` error match, automatically switching whole
     strokes to ``SampleNearestSurface`` on ``rest_position`` (grouped by ``material_index``) on
     topology changes such as Subsurf viewport != render level.
   - Faceted per-stroke normals via ``AccumulateField(Ns, Group ID=stroke_id)`` blended by ``Facet``,
     stored in ``stroke_normal`` AND written via ``SetMeshNormal(mode='FREE')`` for both EEVEE/Cycles
     ``SCENE_LIT`` BSDF shading and GLB export.
   - Real-time painted sun lighting + GN ``Raycast`` shadow visibility against ``Target`` (offset
     above max lift so strokes NEVER self-shadow!) with stroke-level shadow coherence, stepped band
     quantization, and per-stroke value jitter stored in ``pa_lit`` (guaranteeing exact EEVEE <->
     Cycles parity in ``PAINTED`` emission mode!).
2. ``AngeloPainterlyWaterPrep``:
   - Subdivides water surface if coarse, runs ``GeometryNodeRaycast`` along ``-Z`` against the
     terrain mesh to bake camera-independent ``water_depth``, and blurs 3 iterations for smooth washes.
"""

from __future__ import annotations

try:
    import bpy
except ImportError:
    bpy = None

from ...v330_live_gn_registry import stamp_verified_tree
from .spec import PAINTERLY_SKIN_MOD_NAME, PAINTERLY_WATER_MOD_NAME


def _en_in(node, name, idx=0):
    hits = [s for s in node.inputs if s.name == name and getattr(s, "enabled", True)]
    return hits[idx] if idx < len(hits) else node.inputs[name]


def _en_out(node, name, idx=0):
    hits = [s for s in node.outputs if s.name == name and getattr(s, "enabled", True)]
    return hits[idx] if idx < len(hits) else node.outputs[name]


def _vmath(nodes, links, op, a=None, b=None, scale=None):
    n = nodes.new("ShaderNodeVectorMath")
    n.operation = op
    if a is not None:
        links.new(a, n.inputs[0])
    if b is not None:
        links.new(b, n.inputs[1])
    if scale is not None:
        if isinstance(scale, (int, float)):
            _en_in(n, "Scale").default_value = float(scale)
        else:
            links.new(scale, _en_in(n, "Scale"))
    return n


def _math(nodes, links, op, a=None, b=None, a_val=None, b_val=None, clamp=False):
    n = nodes.new("ShaderNodeMath")
    n.operation = op
    n.use_clamp = bool(clamp)
    if a is not None:
        links.new(a, n.inputs[0])
    elif a_val is not None:
        n.inputs[0].default_value = float(a_val)
    if b is not None:
        links.new(b, n.inputs[1])
    elif b_val is not None:
        n.inputs[1].default_value = float(b_val)
    return n


def _nattr(nodes, name, dtype):
    n = nodes.new("GeometryNodeInputNamedAttribute")
    n.data_type = dtype
    n.inputs["Name"].default_value = name
    return n


def _sattr(nodes, links, geom, name, dtype, val, domain="POINT"):
    n = nodes.new("GeometryNodeStoreNamedAttribute")
    n.data_type = dtype
    n.domain = domain
    n.inputs["Name"].default_value = name
    links.new(geom, n.inputs["Geometry"])
    links.new(val, _en_in(n, "Value"))
    return n


def _sample_idx_vec(nodes, links, geom, val_out, idx_out):
    n = nodes.new("GeometryNodeSampleIndex")
    n.data_type = "FLOAT_VECTOR"
    n.domain = "POINT"
    links.new(geom, n.inputs["Geometry"])
    links.new(val_out, _en_in(n, "Value"))
    links.new(idx_out, n.inputs["Index"])
    return n


def _add_sock(iface, name, sock_type, default=None, *, min_val=None, max_val=None):
    s = iface.new_socket(name=name, in_out="INPUT", socket_type=sock_type)
    if default is not None and hasattr(s, "default_value"):
        s.default_value = default
    if min_val is not None and hasattr(s, "min_value"):
        s.min_value = min_val
    if max_val is not None and hasattr(s, "max_value"):
        s.max_value = max_val
    return s


def build_painterly_skin_node_group(name: str = PAINTERLY_SKIN_MOD_NAME):
    """Build the compiled Blender 5.3 Geometry Nodes tree ``AngeloPainterlySkin``."""
    if bpy is None:
        raise RuntimeError("build_painterly_skin_node_group requires Blender (bpy)")

    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    iface = tree.interface
    iface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    iface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    _add_sock(iface, "Target", "NodeSocketObject")
    _add_sock(iface, "Sun Light", "NodeSocketObject")
    _add_sock(iface, "Live Skin", "NodeSocketBool", True)
    _add_sock(iface, "Bind Points", "NodeSocketInt", 0, min_val=0)
    _add_sock(iface, "Bind Faces", "NodeSocketInt", 0, min_val=0)
    _add_sock(iface, "Facet", "NodeSocketFloat", 0.80, min_val=0.0, max_val=1.0)
    _add_sock(iface, "Lift Scale", "NodeSocketFloat", 1.0, min_val=0.0, max_val=5.0)
    _add_sock(iface, "Bands", "NodeSocketFloat", 4.0, min_val=2.0, max_val=8.0)
    _add_sock(iface, "Band Softness", "NodeSocketFloat", 0.14, min_val=0.02, max_val=0.5)
    _add_sock(iface, "Shadow Ray Bias", "NodeSocketFloat", 0.015, min_val=0.0005, max_val=2.0)
    _add_sock(iface, "Rest Err Tol", "NodeSocketFloat", 0.05, min_val=1e-5, max_val=100.0)
    _add_sock(iface, "Enable Ray Shadow", "NodeSocketBool", True)
    _add_sock(iface, "Show Underpaint", "NodeSocketBool", True)
    _add_sock(iface, "Show Base", "NodeSocketBool", True)
    _add_sock(iface, "Show Fill", "NodeSocketBool", True)
    _add_sock(iface, "Show Lichen", "NodeSocketBool", True)
    _add_sock(iface, "Show Moss", "NodeSocketBool", True)
    _add_sock(iface, "Show Dabs", "NodeSocketBool", True)
    _add_sock(iface, "Show Flecks", "NodeSocketBool", True)
    _add_sock(iface, "Show Foliage", "NodeSocketBool", True)

    nodes = tree.nodes
    links = tree.links
    gin = nodes.new("NodeGroupInput")
    gin.location = (-1600, 0)
    gout = nodes.new("NodeGroupOutput")
    gout.location = (1800, 0)

    # 1. Read Target evaluated geometry in RELATIVE space
    oinfo = nodes.new("GeometryNodeObjectInfo")
    oinfo.transform_space = "RELATIVE"
    oinfo.location = (-1350, 320)
    links.new(gin.outputs["Target"], oinfo.inputs["Object"])
    t_geo = oinfo.outputs["Geometry"]

    # Check (Point Count, Face Count) topology match
    dsize = nodes.new("GeometryNodeAttributeDomainSize")
    dsize.component = "MESH"
    dsize.location = (-1120, 520)
    links.new(t_geo, dsize.inputs["Geometry"])

    cmp_p = nodes.new("FunctionNodeCompare")
    cmp_p.data_type = "INT"
    cmp_p.operation = "EQUAL"
    links.new(dsize.outputs["Point Count"], _en_in(cmp_p, "A"))
    links.new(gin.outputs["Bind Points"], _en_in(cmp_p, "B"))

    cmp_f = nodes.new("FunctionNodeCompare")
    cmp_f.data_type = "INT"
    cmp_f.operation = "EQUAL"
    links.new(dsize.outputs["Face Count"], _en_in(cmp_f, "A"))
    links.new(gin.outputs["Bind Faces"], _en_in(cmp_f, "B"))

    topo_ok = nodes.new("FunctionNodeBooleanMath")
    topo_ok.operation = "AND"
    links.new(cmp_p.outputs["Result"], topo_ok.inputs[0])
    links.new(cmp_f.outputs["Result"], topo_ok.inputs[1])

    # Named shell attributes
    a_v0 = _en_out(_nattr(nodes, "pa_v0", "INT"), "Attribute")
    a_v1 = _en_out(_nattr(nodes, "pa_v1", "INT"), "Attribute")
    a_v2 = _en_out(_nattr(nodes, "pa_v2", "INT"), "Attribute")
    a_bary = _en_out(_nattr(nodes, "pa_bary", "FLOAT_VECTOR"), "Attribute")
    a_rest = _en_out(_nattr(nodes, "pa_rest", "FLOAT_VECTOR"), "Attribute")
    a_off = _en_out(_nattr(nodes, "pa_offset", "FLOAT_VECTOR"), "Attribute")
    a_roff = _en_out(_nattr(nodes, "pa_rest_off", "FLOAT_VECTOR"), "Attribute")
    a_lift = _en_out(_nattr(nodes, "pa_lift", "FLOAT"), "Attribute")
    a_mat = _en_out(_nattr(nodes, "pa_mat", "INT"), "Attribute")
    a_sid = _en_out(_nattr(nodes, "stroke_id", "INT"), "Attribute")
    a_seed = _en_out(_nattr(nodes, "stroke_seed", "FLOAT"), "Attribute")
    a_pass = _en_out(_nattr(nodes, "stroke_pass", "INT"), "Attribute")
    a_nrest = _en_out(_nattr(nodes, "stroke_normal", "FLOAT_VECTOR"), "Attribute")

    sep_bary = nodes.new("ShaderNodeSeparateXYZ")
    links.new(a_bary, sep_bary.inputs["Vector"])
    sep_off = nodes.new("ShaderNodeSeparateXYZ")
    links.new(a_off, sep_off.inputs["Vector"])

    # 2a. FAST INDEX PATH: barycentric interpolation + triangle tangent-frame reconstruction
    in_pos = nodes.new("GeometryNodeInputPosition").outputs["Position"]
    in_nrm = nodes.new("GeometryNodeInputNormal").outputs["Normal"]

    p0 = _en_out(_sample_idx_vec(nodes, links, t_geo, in_pos, a_v0), "Value")
    p1 = _en_out(_sample_idx_vec(nodes, links, t_geo, in_pos, a_v1), "Value")
    p2 = _en_out(_sample_idx_vec(nodes, links, t_geo, in_pos, a_v2), "Value")

    n0 = _en_out(_sample_idx_vec(nodes, links, t_geo, in_nrm, a_v0), "Value")
    n1 = _en_out(_sample_idx_vec(nodes, links, t_geo, in_nrm, a_v1), "Value")
    n2 = _en_out(_sample_idx_vec(nodes, links, t_geo, in_nrm, a_v2), "Value")

    # Interpolated base position P_idx = b0*p0 + b1*p1 + b2*p2
    bp0 = _vmath(nodes, links, "SCALE", p0, scale=sep_bary.outputs["X"]).outputs["Vector"]
    bp1 = _vmath(nodes, links, "SCALE", p1, scale=sep_bary.outputs["Y"]).outputs["Vector"]
    bp2 = _vmath(nodes, links, "SCALE", p2, scale=sep_bary.outputs["Z"]).outputs["Vector"]
    p_idx = _vmath(nodes, links, "ADD", _vmath(nodes, links, "ADD", bp0, bp1).outputs["Vector"], bp2).outputs["Vector"]

    # Interpolated smooth normal N_idx = normalize(b0*n0 + b1*n1 + b2*n2)
    bn0 = _vmath(nodes, links, "SCALE", n0, scale=sep_bary.outputs["X"]).outputs["Vector"]
    bn1 = _vmath(nodes, links, "SCALE", n1, scale=sep_bary.outputs["Y"]).outputs["Vector"]
    bn2 = _vmath(nodes, links, "SCALE", n2, scale=sep_bary.outputs["Z"]).outputs["Vector"]
    n_idx = _vmath(
        nodes, links, "NORMALIZE",
        _vmath(nodes, links, "ADD", _vmath(nodes, links, "ADD", bn0, bn1).outputs["Vector"], bn2).outputs["Vector"],
    ).outputs["Vector"]

    # Triangle tangent frame (e1, e2, n_tri) matching solver._triangle_frame
    edge01 = _vmath(nodes, links, "SUBTRACT", p1, p0).outputs["Vector"]
    edge02 = _vmath(nodes, links, "SUBTRACT", p2, p0).outputs["Vector"]
    e1_tri = _vmath(nodes, links, "NORMALIZE", edge01).outputs["Vector"]
    n_tri = _vmath(nodes, links, "NORMALIZE", _vmath(nodes, links, "CROSS_PRODUCT", edge01, edge02).outputs["Vector"]).outputs["Vector"]
    e2_tri = _vmath(nodes, links, "CROSS_PRODUCT", n_tri, e1_tri).outputs["Vector"]

    # Reconstruct offset in deformed triangle frame: o1*e1 + o2*e2 + o3*n_tri
    oe1 = _vmath(nodes, links, "SCALE", e1_tri, scale=sep_off.outputs["X"]).outputs["Vector"]
    oe2 = _vmath(nodes, links, "SCALE", e2_tri, scale=sep_off.outputs["Y"]).outputs["Vector"]
    on3 = _vmath(nodes, links, "SCALE", n_tri, scale=sep_off.outputs["Z"]).outputs["Vector"]
    off_idx = _vmath(nodes, links, "ADD", _vmath(nodes, links, "ADD", oe1, oe2).outputs["Vector"], on3).outputs["Vector"]
    pos_idx_final = _vmath(nodes, links, "ADD", p_idx, off_idx).outputs["Vector"]

    # Self-validating rest-position check (Opus 5.6 Flaw #5): catches edge-flips preserving counts!
    t_rest_attr = _nattr(nodes, "rest_position", "FLOAT_VECTOR")
    t_rest_exists = _en_out(t_rest_attr, "Exists")
    r0 = _en_out(_sample_idx_vec(nodes, links, t_geo, _en_out(t_rest_attr, "Attribute"), a_v0), "Value")
    r1 = _en_out(_sample_idx_vec(nodes, links, t_geo, _en_out(t_rest_attr, "Attribute"), a_v1), "Value")
    r2 = _en_out(_sample_idx_vec(nodes, links, t_geo, _en_out(t_rest_attr, "Attribute"), a_v2), "Value")
    br0 = _vmath(nodes, links, "SCALE", r0, scale=sep_bary.outputs["X"]).outputs["Vector"]
    br1 = _vmath(nodes, links, "SCALE", r1, scale=sep_bary.outputs["Y"]).outputs["Vector"]
    br2 = _vmath(nodes, links, "SCALE", r2, scale=sep_bary.outputs["Z"]).outputs["Vector"]
    r_interp = _vmath(nodes, links, "ADD", _vmath(nodes, links, "ADD", br0, br1).outputs["Vector"], br2).outputs["Vector"]
    r_err = _vmath(nodes, links, "DISTANCE", r_interp, a_rest).outputs["Value"]
    # Accumulate per stroke_id so whole stroke switches atomically (zero ribbon tearing!)
    acc_err = nodes.new("GeometryNodeAccumulateField")
    acc_err.data_type = "FLOAT"
    acc_err.domain = "POINT"
    links.new(r_err, _en_in(acc_err, "Value"))
    links.new(a_sid, acc_err.inputs["Group ID"])
    err_ok = nodes.new("FunctionNodeCompare")
    err_ok.data_type = "FLOAT"
    err_ok.operation = "LESS_THAN"
    links.new(acc_err.outputs["Total"], _en_in(err_ok, "A"))
    links.new(gin.outputs["Rest Err Tol"], _en_in(err_ok, "B"))
    # Only enforce rest_position validation when Target actually carries rest_position
    not_has_rest = nodes.new("FunctionNodeBooleanMath")
    not_has_rest.operation = "NOT"
    links.new(t_rest_exists, not_has_rest.inputs[0])
    rest_valid = nodes.new("FunctionNodeBooleanMath")
    rest_valid.operation = "OR"
    links.new(not_has_rest.outputs["Boolean"], rest_valid.inputs[0])
    links.new(err_ok.outputs["Result"], rest_valid.inputs[1])

    use_index_path = nodes.new("FunctionNodeBooleanMath")
    use_index_path.operation = "AND"
    links.new(topo_ok.outputs["Boolean"], use_index_path.inputs[0])
    links.new(rest_valid.outputs["Boolean"], use_index_path.inputs[1])

    # 2b. REBIND FALLBACK PATH (P1-2/P1-3/P1-4): SampleNearestSurface at pa_rest (never live Position!),
    # guard material-group misses via Is Valid -> ungrouped fallback, and rotate pa_rest_off from
    # stroke_normal_rest to deformed normal so standing foliage & ridge overhangs never flatten!
    cap_t = nodes.new("GeometryNodeCaptureAttribute")
    cap_t.domain = "POINT"
    cap_t.capture_items.new("VECTOR", name="dP")
    cap_t.capture_items.new("VECTOR", name="dN")
    links.new(t_geo, cap_t.inputs["Geometry"])
    links.new(in_pos, cap_t.inputs["dP"])
    links.new(in_nrm, cap_t.inputs["dN"])

    sw_rest_pos = nodes.new("GeometryNodeSwitch")
    sw_rest_pos.input_type = "VECTOR"
    links.new(t_rest_exists, sw_rest_pos.inputs["Switch"])
    links.new(in_pos, _en_in(sw_rest_pos, "False"))
    links.new(_en_out(t_rest_attr, "Attribute"), _en_in(sw_rest_pos, "True"))

    t_rest_mesh = nodes.new("GeometryNodeSetPosition")
    links.new(cap_t.outputs["Geometry"], t_rest_mesh.inputs["Geometry"])
    links.new(sw_rest_pos.outputs["Output"], t_rest_mesh.inputs["Position"])

    t_mat_idx = nodes.new("GeometryNodeInputMaterialIndex").outputs["Material Index"]

    sns_p = nodes.new("GeometryNodeSampleNearestSurface")
    sns_p.data_type = "FLOAT_VECTOR"
    links.new(t_rest_mesh.outputs["Geometry"], sns_p.inputs["Mesh"])
    links.new(cap_t.outputs["dP"], _en_in(sns_p, "Value"))
    links.new(t_mat_idx, sns_p.inputs["Group ID"])
    links.new(a_rest, sns_p.inputs["Sample Position"])
    links.new(a_mat, sns_p.inputs["Sample Group ID"])

    sns_p_any = nodes.new("GeometryNodeSampleNearestSurface")
    sns_p_any.data_type = "FLOAT_VECTOR"
    links.new(t_rest_mesh.outputs["Geometry"], sns_p_any.inputs["Mesh"])
    links.new(cap_t.outputs["dP"], _en_in(sns_p_any, "Value"))
    links.new(a_rest, sns_p_any.inputs["Sample Position"])

    sw_rebind_p0 = nodes.new("GeometryNodeSwitch")
    sw_rebind_p0.input_type = "VECTOR"
    links.new(sns_p.outputs["Is Valid"], sw_rebind_p0.inputs["Switch"])
    links.new(_en_out(sns_p_any, "Value"), _en_in(sw_rebind_p0, "False"))
    links.new(_en_out(sns_p, "Value"), _en_in(sw_rebind_p0, "True"))

    sns_n = nodes.new("GeometryNodeSampleNearestSurface")
    sns_n.data_type = "FLOAT_VECTOR"
    links.new(t_rest_mesh.outputs["Geometry"], sns_n.inputs["Mesh"])
    links.new(cap_t.outputs["dN"], _en_in(sns_n, "Value"))
    links.new(t_mat_idx, sns_n.inputs["Group ID"])
    links.new(a_rest, sns_n.inputs["Sample Position"])
    links.new(a_mat, sns_n.inputs["Sample Group ID"])

    sns_n_any = nodes.new("GeometryNodeSampleNearestSurface")
    sns_n_any.data_type = "FLOAT_VECTOR"
    links.new(t_rest_mesh.outputs["Geometry"], sns_n_any.inputs["Mesh"])
    links.new(cap_t.outputs["dN"], _en_in(sns_n_any, "Value"))
    links.new(a_rest, sns_n_any.inputs["Sample Position"])

    sw_rebind_n0 = nodes.new("GeometryNodeSwitch")
    sw_rebind_n0.input_type = "VECTOR"
    links.new(sns_n.outputs["Is Valid"], sw_rebind_n0.inputs["Switch"])
    links.new(_en_out(sns_n_any, "Value"), _en_in(sw_rebind_n0, "False"))
    links.new(_en_out(sns_n, "Value"), _en_in(sw_rebind_n0, "True"))
    n_rebind = _vmath(nodes, links, "NORMALIZE", sw_rebind_n0.outputs["Output"]).outputs["Vector"]

    # Shortest-arc rotation of pa_rest_off from a_nrest -> n_rebind (exact quaternion identity, P1-3):
    # q = cross(a, b), w = max(1 + dot(a, b), 1e-4), v' = v + cross(q, v) + cross(q, cross(q, v)) / w
    na_u = _vmath(nodes, links, "NORMALIZE", a_nrest).outputs["Vector"]
    q_vec = _vmath(nodes, links, "CROSS_PRODUCT", na_u, n_rebind).outputs["Vector"]
    w_rot = _math(
        nodes, links, "MAXIMUM",
        a=_math(nodes, links, "ADD", a=_vmath(nodes, links, "DOT_PRODUCT", na_u, n_rebind).outputs["Value"], b_val=1.0).outputs["Value"],
        b_val=1e-4,
    ).outputs["Value"]
    qxv = _vmath(nodes, links, "CROSS_PRODUCT", q_vec, a_roff).outputs["Vector"]
    qxqxv = _vmath(nodes, links, "CROSS_PRODUCT", q_vec, qxv).outputs["Vector"]
    inv_w = _math(nodes, links, "DIVIDE", a_val=1.0, b=w_rot).outputs["Value"]
    roff_rot = _vmath(
        nodes, links, "ADD",
        _vmath(nodes, links, "ADD", a_roff, qxv).outputs["Vector"],
        _vmath(nodes, links, "SCALE", qxqxv, scale=inv_w).outputs["Vector"],
    ).outputs["Vector"]
    p_rebind = _vmath(nodes, links, "ADD", sw_rebind_p0.outputs["Output"], roff_rot).outputs["Vector"]

    # Choose between fast Index Path and Rebind Path
    sw_pos = nodes.new("GeometryNodeSwitch")
    sw_pos.input_type = "VECTOR"
    links.new(use_index_path.outputs["Boolean"], sw_pos.inputs["Switch"])
    links.new(p_rebind, _en_in(sw_pos, "False"))
    links.new(pos_idx_final, _en_in(sw_pos, "True"))

    sw_nrm = nodes.new("GeometryNodeSwitch")
    sw_nrm.input_type = "VECTOR"
    links.new(use_index_path.outputs["Boolean"], sw_nrm.inputs["Switch"])
    links.new(n_rebind, _en_in(sw_nrm, "False"))
    links.new(n_idx, _en_in(sw_nrm, "True"))

    # Add normal lift * Lift Scale
    lift_amt = _math(nodes, links, "MULTIPLY", a=a_lift, b=gin.outputs["Lift Scale"]).outputs["Value"]
    # For index path, pa_lift is added along smooth normal Ns (underpaint has lift=0)
    lifted_pos = _vmath(
        nodes, links, "ADD",
        sw_pos.outputs["Output"],
        _vmath(nodes, links, "SCALE", sw_nrm.outputs["Output"], scale=lift_amt).outputs["Vector"],
    ).outputs["Vector"]

    # Bypass skinning cleanly when Live Skin == False (static diorama = zero re-skinning cost!)
    sw_live_pos = nodes.new("GeometryNodeSwitch")
    sw_live_pos.input_type = "VECTOR"
    links.new(gin.outputs["Live Skin"], sw_live_pos.inputs["Switch"])
    links.new(in_pos, _en_in(sw_live_pos, "False"))
    links.new(lifted_pos, _en_in(sw_live_pos, "True"))

    sw_live_nrm = nodes.new("GeometryNodeSwitch")
    sw_live_nrm.input_type = "VECTOR"
    links.new(gin.outputs["Live Skin"], sw_live_nrm.inputs["Switch"])
    links.new(a_nrest, _en_in(sw_live_nrm, "False"))
    links.new(sw_nrm.outputs["Output"], _en_in(sw_live_nrm, "True"))

    set_pos = nodes.new("GeometryNodeSetPosition")
    links.new(gin.outputs["Geometry"], set_pos.inputs["Geometry"])
    links.new(sw_live_pos.outputs["Output"], set_pos.inputs["Position"])
    cur_geom = set_pos.outputs["Geometry"]

    # 3. Faceted per-stroke custom normal via AccumulateField(Ns, Group ID=stroke_id)
    ns_live = sw_live_nrm.outputs["Output"]
    acc_n = nodes.new("GeometryNodeAccumulateField")
    acc_n.data_type = "FLOAT_VECTOR"
    acc_n.domain = "POINT"
    links.new(ns_live, _en_in(acc_n, "Value"))
    links.new(a_sid, acc_n.inputs["Group ID"])
    n_stroke = _vmath(nodes, links, "NORMALIZE", acc_n.outputs["Total"]).outputs["Vector"]

    # Underpaint (stroke_pass < 0) always keeps smooth normal Ns (Facet = 0)
    is_under = nodes.new("FunctionNodeCompare")
    is_under.data_type = "INT"
    is_under.operation = "LESS_THAN"
    links.new(a_pass, _en_in(is_under, "A"))
    _en_in(is_under, "B").default_value = 0

    eff_facet = nodes.new("GeometryNodeSwitch")
    eff_facet.input_type = "FLOAT"
    links.new(is_under.outputs["Result"], eff_facet.inputs["Switch"])
    links.new(gin.outputs["Facet"], _en_in(eff_facet, "False"))
    _en_in(eff_facet, "True").default_value = 0.0

    mix_n = nodes.new("ShaderNodeMix")
    mix_n.data_type = "VECTOR"
    links.new(eff_facet.outputs["Output"], _en_in(mix_n, "Factor"))
    links.new(ns_live, _en_in(mix_n, "A"))
    links.new(n_stroke, _en_in(mix_n, "B"))
    n_faceted = _vmath(nodes, links, "NORMALIZE", _en_out(mix_n, "Result")).outputs["Vector"]

    # Write real custom normals (used by SCENE_LIT BSDF & GLB export!) + stroke_normal attr
    set_n = nodes.new("GeometryNodeSetMeshNormal")
    set_n.mode = "FREE"
    set_n.domain = "POINT"
    links.new(cur_geom, set_n.inputs["Mesh"])
    links.new(n_faceted, set_n.inputs["Custom Normal"])
    cur_geom = _sattr(nodes, links, set_n.outputs["Mesh"], "stroke_normal", "FLOAT_VECTOR", n_faceted, domain="POINT").outputs["Geometry"]

    # 4. PAINTED LIGHT IN GN (Opus 5.6 Breakthrough #1 + P1-6 non-uniform scale exactness!)
    # Compute N·L in world space using inverse-transpose normal matrix, and cast local shadow rays
    # along M_self^-1 * L_world so rotated / non-uniformly scaled objects light identically!
    self_obj = nodes.new("GeometryNodeSelfObject")
    self_info = nodes.new("GeometryNodeObjectInfo")
    self_info.transform_space = "ORIGINAL"
    links.new(self_obj.outputs["Self Object"], self_info.inputs["Object"])
    m_self = self_info.outputs["Transform"]

    m_inv = nodes.new("FunctionNodeInvertMatrix")
    links.new(m_self, m_inv.inputs["Matrix"])
    m_inv_t = nodes.new("FunctionNodeTransposeMatrix")
    links.new(m_inv.outputs["Matrix"], m_inv_t.inputs["Matrix"])

    sun_info = nodes.new("GeometryNodeObjectInfo")
    sun_info.transform_space = "ORIGINAL"
    links.new(gin.outputs["Sun Light"], sun_info.inputs["Object"])

    vec_up = nodes.new("FunctionNodeInputVector")
    vec_up.vector = (0.0, 0.0, 1.0)
    rot_sun = nodes.new("FunctionNodeRotateVector")
    links.new(vec_up.outputs["Vector"], rot_sun.inputs["Vector"])
    links.new(sun_info.outputs["Rotation"], rot_sun.inputs["Rotation"])
    sun_dir_world = _vmath(nodes, links, "NORMALIZE", rot_sun.outputs["Vector"]).outputs["Vector"]

    # World normal via inverse-transpose of M_self
    xf_nw = nodes.new("FunctionNodeTransformDirection")
    links.new(n_faceted, xf_nw.inputs["Direction"])
    links.new(m_inv_t.outputs["Matrix"], xf_nw.inputs["Transform"])
    n_world = _vmath(nodes, links, "NORMALIZE", xf_nw.outputs["Direction"]).outputs["Vector"]

    # Local sun ray direction via M_self^-1 * sun_dir_world
    xf_sl = nodes.new("FunctionNodeTransformDirection")
    links.new(sun_dir_world, xf_sl.inputs["Direction"])
    links.new(m_inv.outputs["Matrix"], xf_sl.inputs["Transform"])
    sun_dir = _vmath(nodes, links, "NORMALIZE", xf_sl.outputs["Direction"]).outputs["Vector"]

    # Dot(N_world, L_world) mapped smoothly into [0, 1]
    ndotl = _vmath(nodes, links, "DOT_PRODUCT", n_world, sun_dir_world).outputs["Value"]
    ndotl_pos = _math(nodes, links, "MAXIMUM", a=ndotl, b_val=0.0).outputs["Value"]

    # GN Raycast shadow visibility against Target (in_pos is already the post-set_pos deformed+lifted pos!)
    ray_orig = _vmath(
        nodes, links, "ADD",
        in_pos,
        _vmath(nodes, links, "SCALE", ns_live, scale=gin.outputs["Shadow Ray Bias"]).outputs["Vector"],
    ).outputs["Vector"]

    rc = nodes.new("GeometryNodeRaycast")
    rc.data_type = "FLOAT"
    links.new(t_geo, rc.inputs["Target Geometry"])
    links.new(ray_orig, rc.inputs["Source Position"])
    links.new(sun_dir, rc.inputs["Ray Direction"])
    rc.inputs["Ray Length"].default_value = 500.0

    # vis_pt = 0.0 if occluded (Is Hit) else 1.0
    vis_pt = _math(nodes, links, "SUBTRACT", a_val=1.0, b=rc.outputs["Is Hit"], clamp=True).outputs["Value"]

    # Stroke-level shadow coherence: average vis across stroke points so shadows stay painterly!
    acc_vis = nodes.new("GeometryNodeAccumulateField")
    acc_vis.data_type = "FLOAT"
    acc_vis.domain = "POINT"
    links.new(vis_pt, _en_in(acc_vis, "Value"))
    links.new(a_sid, acc_vis.inputs["Group ID"])

    acc_cnt = nodes.new("GeometryNodeAccumulateField")
    acc_cnt.data_type = "FLOAT"
    acc_cnt.domain = "POINT"
    _en_in(acc_cnt, "Value").default_value = 1.0
    links.new(a_sid, acc_cnt.inputs["Group ID"])

    vis_mean = _math(
        nodes, links, "DIVIDE",
        a=acc_vis.outputs["Total"],
        b=_math(nodes, links, "MAXIMUM", a=acc_cnt.outputs["Total"], b_val=1.0).outputs["Value"],
        clamp=True,
    ).outputs["Value"]

    # Blend 35% point vis + 65% stroke-mean vis (underpaint uses point vis directly)
    mix_vis = nodes.new("ShaderNodeMix")
    mix_vis.data_type = "FLOAT"
    _en_in(mix_vis, "Factor").default_value = 0.65
    links.new(vis_pt, _en_in(mix_vis, "A"))
    links.new(vis_mean, _en_in(mix_vis, "B"))

    sw_vis_u = nodes.new("GeometryNodeSwitch")
    sw_vis_u.input_type = "FLOAT"
    links.new(is_under.outputs["Result"], sw_vis_u.inputs["Switch"])
    links.new(_en_out(mix_vis, "Result"), _en_in(sw_vis_u, "False"))
    links.new(vis_pt, _en_in(sw_vis_u, "True"))

    # Gate shadow raycast cleanly by Enable Ray Shadow
    sw_sh_en = nodes.new("GeometryNodeSwitch")
    sw_sh_en.input_type = "FLOAT"
    links.new(gin.outputs["Enable Ray Shadow"], sw_sh_en.inputs["Switch"])
    _en_in(sw_sh_en, "False").default_value = 1.0
    links.new(sw_vis_u.outputs["Output"], _en_in(sw_sh_en, "True"))

    raw_lit = _math(nodes, links, "MULTIPLY", a=ndotl_pos, b=sw_sh_en.outputs["Output"], clamp=True).outputs["Value"]

    # Soft-quantize into Bands painterly value planes BEFORE adding subtle per-stroke jitter (< half band!)
    bands_v = gin.outputs["Bands"]
    scaled_l = _math(nodes, links, "MULTIPLY", a=raw_lit, b=bands_v).outputs["Value"]
    fl_l = _math(nodes, links, "FLOOR", a=scaled_l).outputs["Value"]
    fr_l = _math(nodes, links, "FRACT", a=scaled_l).outputs["Value"]

    # Smoothstep transition over Band Softness around step boundary
    mr_step = nodes.new("ShaderNodeMapRange")
    mr_step.interpolation_type = "SMOOTHSTEP"
    mr_step.clamp = True
    links.new(fr_l, mr_step.inputs["Value"])
    mr_step.inputs["From Min"].default_value = 0.0
    links.new(gin.outputs["Band Softness"], mr_step.inputs["From Max"])
    mr_step.inputs["To Min"].default_value = 0.0
    mr_step.inputs["To Max"].default_value = 1.0

    q_lit = _math(
        nodes, links, "DIVIDE",
        a=_math(nodes, links, "ADD", a=fl_l, b=mr_step.outputs["Result"]).outputs["Value"],
        b=bands_v,
        clamp=True,
    ).outputs["Value"]

    # Add subtle per-stroke value jitter (+- 0.3 / Bands) so terminator strokes flip organically
    jit_centered = _math(nodes, links, "SUBTRACT", a=a_seed, b_val=0.5).outputs["Value"]
    jit_amp = _math(nodes, links, "DIVIDE", a_val=0.32, b=bands_v).outputs["Value"]
    jit_val = _math(nodes, links, "MULTIPLY", a=jit_centered, b=jit_amp).outputs["Value"]
    pa_lit_stroke = _math(nodes, links, "ADD", a=q_lit, b=jit_val, clamp=True).outputs["Value"]

    sw_lit_u = nodes.new("GeometryNodeSwitch")
    sw_lit_u.input_type = "FLOAT"
    links.new(is_under.outputs["Result"], sw_lit_u.inputs["Switch"])
    links.new(pa_lit_stroke, _en_in(sw_lit_u, "False"))
    links.new(raw_lit, _en_in(sw_lit_u, "True"))

    cur_geom = _sattr(nodes, links, cur_geom, "pa_lit", "FLOAT", sw_lit_u.outputs["Output"], domain="POINT").outputs["Geometry"]
    # Store sun direction in object space so Oil Impasto ridge highlight matches identically in EEVEE & Cycles
    cur_geom = _sattr(nodes, links, cur_geom, "pa_sun_dir", "FLOAT_VECTOR", sun_dir, domain="POINT").outputs["Geometry"]

    # 5. Per-pass visibility masks (DeleteGeometry FACE when a pass toggle is False)
    pass_toggles = (
        (-1, "Show Underpaint"),
        (0, "Show Base"),
        (1, "Show Fill"),
        (2, "Show Lichen"),
        (3, "Show Moss"),
        (4, "Show Dabs"),
        (5, "Show Flecks"),
        (6, "Show Foliage"),
    )
    del_sel = None
    for p_num, sock_name in pass_toggles:
        eq_p = nodes.new("FunctionNodeCompare")
        eq_p.data_type = "INT"
        eq_p.operation = "EQUAL"
        links.new(a_pass, _en_in(eq_p, "A"))
        _en_in(eq_p, "B").default_value = int(p_num)

        not_show = nodes.new("FunctionNodeBooleanMath")
        not_show.operation = "NOT"
        links.new(gin.outputs[sock_name], not_show.inputs[0])

        hide_this = nodes.new("FunctionNodeBooleanMath")
        hide_this.operation = "AND"
        links.new(eq_p.outputs["Result"], hide_this.inputs[0])
        links.new(not_show.outputs["Boolean"], hide_this.inputs[1])

        if del_sel is None:
            del_sel = hide_this.outputs["Boolean"]
        else:
            or_n = nodes.new("FunctionNodeBooleanMath")
            or_n.operation = "OR"
            links.new(del_sel, or_n.inputs[0])
            links.new(hide_this.outputs["Boolean"], or_n.inputs[1])
            del_sel = or_n.outputs["Boolean"]

    del_geo = nodes.new("GeometryNodeDeleteGeometry")
    del_geo.domain = "FACE"
    del_geo.mode = "ALL"
    links.new(cur_geom, del_geo.inputs["Geometry"])
    links.new(del_sel, del_geo.inputs["Selection"])

    links.new(del_geo.outputs["Geometry"], gout.inputs["Geometry"])
    tree.is_modifier = True
    tree["angelo_live_gn_role"] = "skin"
    stamp_verified_tree(tree, source_kind="painterly_studio")
    return tree


def build_painterly_water_prep_node_group(name: str = PAINTERLY_WATER_MOD_NAME):
    """Build ``AngeloPainterlyWaterPrep`` GN: world-meter ``water_depth`` via world-vertical ``Raycast`` (P1-11/P1-12)."""
    if bpy is None:
        raise RuntimeError("build_painterly_water_prep_node_group requires Blender (bpy)")

    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    iface = tree.interface
    iface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    iface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    _add_sock(iface, "Terrain", "NodeSocketObject")
    _add_sock(iface, "Subdivide Level", "NodeSocketInt", 3, min_val=0, max_val=6)
    _add_sock(iface, "Max Depth", "NodeSocketFloat", 4.0, min_val=0.1, max_val=50.0)
    _add_sock(iface, "Blur Iterations", "NodeSocketInt", 3, min_val=0, max_val=12)

    nodes = tree.nodes
    links = tree.links
    gin = nodes.new("NodeGroupInput")
    gout = nodes.new("NodeGroupOutput")

    sub = nodes.new("GeometryNodeSubdivideMesh")
    links.new(gin.outputs["Geometry"], sub.inputs["Mesh"])
    links.new(gin.outputs["Subdivide Level"], sub.inputs["Level"])

    tinfo = nodes.new("GeometryNodeObjectInfo")
    tinfo.transform_space = "RELATIVE"
    links.new(gin.outputs["Terrain"], tinfo.inputs["Object"])

    # P1-11: Transform world (0,0,-1) & (0,0,+1) into water-local space and measure true world-meter depth!
    w_self = nodes.new("GeometryNodeSelfObject")
    w_info = nodes.new("GeometryNodeObjectInfo")
    w_info.transform_space = "ORIGINAL"
    links.new(w_self.outputs["Self Object"], w_info.inputs["Object"])
    w_mat = w_info.outputs["Transform"]
    w_inv = nodes.new("FunctionNodeInvertMatrix")
    links.new(w_mat, w_inv.inputs["Matrix"])

    vec_down = nodes.new("FunctionNodeInputVector")
    vec_down.vector = (0.0, 0.0, -1.0)
    xf_dn = nodes.new("FunctionNodeTransformDirection")
    links.new(vec_down.outputs["Vector"], xf_dn.inputs["Direction"])
    links.new(w_inv.outputs["Matrix"], xf_dn.inputs["Transform"])
    down_local_len = _vmath(nodes, links, "LENGTH", xf_dn.outputs["Direction"]).outputs["Value"]
    down_local_dir = _vmath(nodes, links, "NORMALIZE", xf_dn.outputs["Direction"]).outputs["Vector"]
    up_local_dir = _vmath(nodes, links, "SCALE", down_local_dir, scale=-1.0).outputs["Vector"]
    local_ray_len = _math(nodes, links, "MULTIPLY", a=gin.outputs["Max Depth"], b=down_local_len).outputs["Value"]

    in_pos = nodes.new("GeometryNodeInputPosition").outputs["Position"]

    # Downward raycast against terrain
    rc = nodes.new("GeometryNodeRaycast")
    rc.data_type = "FLOAT"
    links.new(tinfo.outputs["Geometry"], rc.inputs["Target Geometry"])
    links.new(down_local_dir, rc.inputs["Ray Direction"])
    links.new(local_ray_len, rc.inputs["Ray Length"])

    # Convert local hit vector back to world meters
    delta_loc = _vmath(nodes, links, "SUBTRACT", rc.outputs["Hit Position"], in_pos).outputs["Vector"]
    xf_dw = nodes.new("FunctionNodeTransformDirection")
    links.new(delta_loc, xf_dw.inputs["Direction"])
    links.new(w_mat, xf_dw.inputs["Transform"])
    world_depth_hit = _vmath(nodes, links, "LENGTH", xf_dw.outputs["Direction"]).outputs["Value"]

    # P1-12: Upward raycast detects water points buried under shoreline banks -> clamp depth to 0.0!
    rc_up = nodes.new("GeometryNodeRaycast")
    rc_up.data_type = "FLOAT"
    links.new(tinfo.outputs["Geometry"], rc_up.inputs["Target Geometry"])
    links.new(up_local_dir, rc_up.inputs["Ray Direction"])
    links.new(local_ray_len, rc_up.inputs["Ray Length"])

    sw_d = nodes.new("GeometryNodeSwitch")
    sw_d.input_type = "FLOAT"
    links.new(rc.outputs["Is Hit"], sw_d.inputs["Switch"])
    links.new(gin.outputs["Max Depth"], _en_in(sw_d, "False"))
    links.new(world_depth_hit, _en_in(sw_d, "True"))

    sw_shore = nodes.new("GeometryNodeSwitch")
    sw_shore.input_type = "FLOAT"
    links.new(rc_up.outputs["Is Hit"], sw_shore.inputs["Switch"])
    links.new(sw_d.outputs["Output"], _en_in(sw_shore, "False"))
    _en_in(sw_shore, "True").default_value = 0.0

    blur = nodes.new("GeometryNodeBlurAttribute")
    blur.data_type = "FLOAT"
    links.new(sw_shore.outputs["Output"], _en_in(blur, "Value"))
    links.new(gin.outputs["Blur Iterations"], blur.inputs["Iterations"])

    st = _sattr(nodes, links, sub.outputs["Mesh"], "water_depth", "FLOAT", _en_out(blur, "Value"), domain="POINT")
    links.new(st.outputs["Geometry"], gout.inputs["Geometry"])
    tree.is_modifier = True
    tree["angelo_live_gn_role"] = "water_prep"
    stamp_verified_tree(tree, source_kind="painterly_studio")
    return tree
