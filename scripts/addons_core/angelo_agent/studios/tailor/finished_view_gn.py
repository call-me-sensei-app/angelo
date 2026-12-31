# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 Geometry Nodes tree builders for Garment Studio Finished View."""

from .spec import (
    ATTR_FV_MERGE_ID,
    ATTR_FV_MERGE_SEL,
    ATTR_FV_MERGE_TOL,
    ATTR_FV_PLIES,
    ATTR_FV_SEAM_GROOVE,
    ATTR_FV_STITCH_DENT,
    FV_RIM_VG,
    FV_SHELL_VG,
)


def build_finished_view_gn_tree(ng_name, *, smoothness=1, seam_groove_mm=0.8, stitch_dents=0.5,
                                handmade=0.0, piping_mm=0.0, thickness_mm=2.0,
                                closure_tol_m=0.015, obj_scale=(1.0, 1.0, 1.0)):
    """Build Blender 5.3 GN tree: exact authorized seam closure, Subsurf, seam grooves/piping, plies & handmade noise."""
    import bpy

    ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = ng.nodes, ng.links
    n_in, n_out = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    n_in.location, n_out.location = (-980, 0), (960, 0)

    n_sel = nodes.new("GeometryNodeInputNamedAttribute")
    n_sel.data_type = "BOOLEAN"
    n_sel.inputs["Name"].default_value = ATTR_FV_MERGE_SEL
    n_mid = nodes.new("GeometryNodeInputNamedAttribute")
    n_mid.data_type = "INT"
    n_mid.inputs["Name"].default_value = ATTR_FV_MERGE_ID
    n_pos = nodes.new("GeometryNodeInputPosition")

    sx, sy, sz = (max(1e-6, abs(float(v))) for v in obj_scale)
    v_scl = nodes.new("ShaderNodeVectorMath")
    v_scl.operation = "MULTIPLY"
    v_scl.inputs[1].default_value = (sx, sy, sz)
    links.new(n_pos.outputs["Position"], v_scl.inputs[0])
    try:
        n_self, n_oinfo, v_abs = nodes.new("GeometryNodeSelfObject"), nodes.new("GeometryNodeObjectInfo"), nodes.new("ShaderNodeVectorMath")
        n_oinfo.transform_space = "ORIGINAL"
        v_abs.operation = "ABSOLUTE"
        links.new(n_self.outputs["Self Object"], n_oinfo.inputs["Object"])
        links.new(n_oinfo.outputs["Scale"], v_abs.inputs[0])
        links.new(v_abs.outputs["Vector"], v_scl.inputs[1])
    except Exception:
        pass

    n_fai = nodes.new("GeometryNodeFieldAtIndex")
    n_fai.data_type, n_fai.domain = "FLOAT_VECTOR", "POINT"
    links.new(v_scl.outputs["Vector"], n_fai.inputs["Value"])
    links.new(n_mid.outputs["Attribute"], n_fai.inputs["Index"])
    v_dist = nodes.new("ShaderNodeVectorMath")
    v_dist.operation = "DISTANCE"
    links.new(v_scl.outputs["Vector"], v_dist.inputs[0])
    links.new(n_fai.outputs["Value"], v_dist.inputs[1])
    n_mtol = nodes.new("GeometryNodeInputNamedAttribute")
    n_mtol.data_type = "FLOAT"
    n_mtol.inputs["Name"].default_value = ATTR_FV_MERGE_TOL
    n_cmp = nodes.new("FunctionNodeCompare")
    n_cmp.data_type, n_cmp.operation = "FLOAT", "LESS_EQUAL"
    n_cmp.inputs["B"].default_value = max(1e-5, float(closure_tol_m))
    links.new(v_dist.outputs["Value"], n_cmp.inputs["A"])
    links.new(n_mtol.outputs["Attribute"], n_cmp.inputs["B"])
    n_and = nodes.new("FunctionNodeBooleanMath")
    n_and.operation = "AND"
    links.new(n_sel.outputs["Attribute"], n_and.inputs[0])
    links.new(n_cmp.outputs["Result"], n_and.inputs[1])
    n_merge = nodes.new("GeometryNodeMergePoints")
    links.new(n_in.outputs["Geometry"], n_merge.inputs["Geometry"])
    links.new(n_and.outputs["Boolean"], n_merge.inputs["Selection"])
    links.new(n_mid.outputs["Attribute"], n_merge.inputs["Merge ID"])
    cur_geo = n_merge.outputs["Geometry"]

    sub_lvl = max(0, min(3, int(smoothness)))
    if sub_lvl > 0:
        n_sub = nodes.new("GeometryNodeSubdivisionSurface")
        n_sub.inputs["Level"].default_value = sub_lvl
        links.new(cur_geo, n_sub.inputs["Mesh"])
        cur_geo = n_sub.outputs["Mesh"]

    groove_m = (abs(float(piping_mm)) * 0.001) if float(piping_mm) > 1e-4 else (-abs(float(seam_groove_mm)) * 0.001)
    dent_m = -abs(float(stitch_dents)) * 0.0004
    hm_amp = max(0.0, min(1.0, float(handmade))) * 0.0016
    ply_step_m = max(0.0, float(thickness_mm) * 0.00018)
    if abs(groove_m) > 1e-6 or abs(dent_m) > 1e-6 or hm_amp > 1e-6 or ply_step_m > 1e-6:
        n_norm = nodes.new("GeometryNodeInputNormal")
        n_grv = nodes.new("GeometryNodeInputNamedAttribute")
        n_grv.data_type, n_grv.inputs["Name"].default_value = "FLOAT", ATTR_FV_SEAM_GROOVE
        n_dnt = nodes.new("GeometryNodeInputNamedAttribute")
        n_dnt.data_type, n_dnt.inputs["Name"].default_value = "FLOAT", ATTR_FV_STITCH_DENT
        n_ply = nodes.new("GeometryNodeInputNamedAttribute")
        n_ply.data_type, n_ply.inputs["Name"].default_value = "FLOAT", ATTR_FV_PLIES

        m_grv = nodes.new("ShaderNodeMath"); m_grv.operation = "MULTIPLY"; m_grv.inputs[1].default_value = groove_m
        links.new(n_grv.outputs["Attribute"], m_grv.inputs[0])
        m_dnt = nodes.new("ShaderNodeMath"); m_dnt.operation = "MULTIPLY"; m_dnt.inputs[1].default_value = dent_m
        links.new(n_dnt.outputs["Attribute"], m_dnt.inputs[0])
        m_sum = nodes.new("ShaderNodeMath"); m_sum.operation = "ADD"
        links.new(m_grv.outputs["Value"], m_sum.inputs[0])
        links.new(m_dnt.outputs["Value"], m_sum.inputs[1])
        cur_disp = m_sum.outputs["Value"]

        m_p0 = nodes.new("ShaderNodeMath"); m_p0.operation = "SUBTRACT"; m_p0.inputs[1].default_value = 1.0
        links.new(n_ply.outputs["Attribute"], m_p0.inputs[0])
        m_p1 = nodes.new("ShaderNodeMath"); m_p1.operation = "MAXIMUM"; m_p1.inputs[1].default_value = 0.0
        links.new(m_p0.outputs["Value"], m_p1.inputs[0])
        m_p2 = nodes.new("ShaderNodeMath"); m_p2.operation = "MULTIPLY"; m_p2.inputs[1].default_value = ply_step_m
        links.new(m_p1.outputs["Value"], m_p2.inputs[0])
        m_p3 = nodes.new("ShaderNodeMath"); m_p3.operation = "ADD"
        links.new(cur_disp, m_p3.inputs[0]); links.new(m_p2.outputs["Value"], m_p3.inputs[1])
        cur_disp = m_p3.outputs["Value"]

        if hm_amp > 1e-6:
            n_pos_h = nodes.new("GeometryNodeInputPosition")
            n_noise = nodes.new("ShaderNodeTexNoise")
            n_noise.inputs["Scale"].default_value = 36.0
            n_noise.inputs["Detail"].default_value = 2.0
            links.new(n_pos_h.outputs["Position"], n_noise.inputs["Vector"])
            m_hc = nodes.new("ShaderNodeMath"); m_hc.operation = "SUBTRACT"; m_hc.inputs[1].default_value = 0.5
            links.new(n_noise.outputs["Factor"], m_hc.inputs[0])
            m_hs = nodes.new("ShaderNodeMath"); m_hs.operation = "MULTIPLY"; m_hs.inputs[1].default_value = hm_amp
            links.new(m_hc.outputs["Value"], m_hs.inputs[0])
            m_ha = nodes.new("ShaderNodeMath"); m_ha.operation = "ADD"
            links.new(cur_disp, m_ha.inputs[0]); links.new(m_hs.outputs["Value"], m_ha.inputs[1])
            cur_disp = m_ha.outputs["Value"]

        v_off = nodes.new("ShaderNodeVectorMath"); v_off.operation = "SCALE"
        links.new(n_norm.outputs["Normal"], v_off.inputs[0]); links.new(cur_disp, v_off.inputs["Scale"])
        n_setp = nodes.new("GeometryNodeSetPosition")
        links.new(cur_geo, n_setp.inputs["Geometry"]); links.new(v_off.outputs["Vector"], n_setp.inputs["Offset"])
        cur_geo = n_setp.outputs["Geometry"]

    n_smooth = nodes.new("GeometryNodeSetShadeSmooth")
    n_smooth.inputs["Shade Smooth"].default_value = True
    links.new(cur_geo, n_smooth.inputs["Geometry"])
    links.new(n_smooth.outputs["Geometry"], n_out.inputs["Geometry"])
    ng["angelo_finished_view_gn"] = True
    return ng


def build_fv_material_gn_tree(ng_name, lining_mat=None, edge_mat=None):
    """Build post-Solidify GN tree assigning exact face-domain lining & rim materials from shell provenance.

    Outer cap faces have face-averaged FV_SHELL_VG == 0.0; inner lining faces == 1.0 (> 0.95);
    sidewall rim faces connect outer & inner shells so face-averaged FV_SHELL_VG is strictly in (0.05, 0.95),
    preventing rim material bleed onto cap surfaces even on a single quad!
    """
    import bpy
    ng = bpy.data.node_groups.new(ng_name, "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    nodes, links = ng.nodes, ng.links
    n_in, n_out = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    cur_geo = n_in.outputs["Geometry"]
    if lining_mat is not None or edge_mat is not None:
        na = nodes.new("GeometryNodeInputNamedAttribute")
        na.data_type, na.inputs["Name"].default_value = "FLOAT", FV_SHELL_VG
        if lining_mat is not None:
            cmp_l = nodes.new("FunctionNodeCompare")
            cmp_l.data_type, cmp_l.operation, cmp_l.inputs["B"].default_value = "FLOAT", "GREATER_THAN", 0.95
            links.new(na.outputs["Attribute"], cmp_l.inputs["A"])
            sm_l = nodes.new("GeometryNodeSetMaterial")
            sm_l.inputs["Material"].default_value = lining_mat
            links.new(cur_geo, sm_l.inputs["Geometry"]); links.new(cmp_l.outputs["Result"], sm_l.inputs["Selection"])
            cur_geo = sm_l.outputs["Geometry"]
        if edge_mat is not None:
            cmp_lo = nodes.new("FunctionNodeCompare")
            cmp_lo.data_type, cmp_lo.operation, cmp_lo.inputs["B"].default_value = "FLOAT", "GREATER_THAN", 0.05
            links.new(na.outputs["Attribute"], cmp_lo.inputs["A"])
            cmp_hi = nodes.new("FunctionNodeCompare")
            cmp_hi.data_type, cmp_hi.operation, cmp_hi.inputs["B"].default_value = "FLOAT", "LESS_THAN", 0.95
            links.new(na.outputs["Attribute"], cmp_hi.inputs["A"])
            bm_and = nodes.new("FunctionNodeBooleanMath")
            bm_and.operation = "AND"
            links.new(cmp_lo.outputs["Result"], bm_and.inputs[0]); links.new(cmp_hi.outputs["Result"], bm_and.inputs[1])
            sm_e = nodes.new("GeometryNodeSetMaterial")
            sm_e.inputs["Material"].default_value = edge_mat
            links.new(cur_geo, sm_e.inputs["Geometry"]); links.new(bm_and.outputs["Boolean"], sm_e.inputs["Selection"])
            cur_geo = sm_e.outputs["Geometry"]
    links.new(cur_geo, n_out.inputs["Geometry"])
    ng["angelo_finished_view_gn"] = True
    return ng
