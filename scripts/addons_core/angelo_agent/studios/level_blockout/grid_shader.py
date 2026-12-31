# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""World-space Triplanar Metric Greybox Grid Shader (100% native Blender nodes, EEVEE Next = Cycles, zero textures)."""

from .spec import LD_CATEGORY_COLORS

GRID_GROUP_NAME = "Angelo_LD_Triplanar_Grid"


def _add_grid_1d(nodes, links, coord_sock, spacing, half_width, x0, y0):
    """Pure native node sub-graph computing crisp anti-aliased PingPong line mask for a 1D coordinate."""
    half_sp = max(0.01, float(spacing) * 0.5)
    pp = nodes.new("ShaderNodeMath")
    pp.operation = "PINGPONG"
    pp.inputs[1].default_value = half_sp
    pp.location = (x0, y0)
    links.new(coord_sock, pp.inputs[0])

    # 1.0 - smoothstep(half_width * 0.6, half_width * 1.4, pp)
    mr = nodes.new("ShaderNodeMapRange")
    mr.interpolation_type = "SMOOTHSTEP"
    mr.clamp = True
    mr.inputs["From Min"].default_value = half_width * 0.55
    mr.inputs["From Max"].default_value = half_width * 1.45
    mr.inputs["To Min"].default_value = 1.0
    mr.inputs["To Max"].default_value = 0.0
    mr.location = (x0 + 160, y0)
    links.new(pp.outputs["Value"], mr.inputs["Value"])
    return mr.outputs["Result"]


def _build_plane_grid(nodes, links, a_sock, b_sock, spacing, half_width, x0, y0):
    ga = _add_grid_1d(nodes, links, a_sock, spacing, half_width, x0, y0 + 80)
    gb = _add_grid_1d(nodes, links, b_sock, spacing, half_width, x0, y0 - 80)
    mx = nodes.new("ShaderNodeMath")
    mx.operation = "MAXIMUM"
    mx.location = (x0 + 340, y0)
    links.new(ga, mx.inputs[0])
    links.new(gb, mx.inputs[1])
    return mx.outputs["Value"]


def ensure_triplanar_grid_group():
    """Create or return the shared ``Angelo_LD_Triplanar_Grid`` ShaderNodeTree (EEVEE Next = Cycles)."""
    import bpy

    ng = bpy.data.node_groups.get(GRID_GROUP_NAME)
    if ng is not None and ng.bl_idname == "ShaderNodeTree":
        return ng

    ng = bpy.data.node_groups.new(GRID_GROUP_NAME, "ShaderNodeTree")
    iface = ng.interface
    s_base = iface.new_socket("Base Color", in_out="INPUT", socket_type="NodeSocketColor")
    s_base.default_value = (0.48, 0.50, 0.54, 1.0)
    s_line = iface.new_socket("Line Color", in_out="INPUT", socket_type="NodeSocketColor")
    s_line.default_value = (0.14, 0.16, 0.20, 1.0)
    s_major = iface.new_socket("Major Color", in_out="INPUT", socket_type="NodeSocketColor")
    s_major.default_value = (0.92, 0.94, 0.98, 1.0)
    s_scale = iface.new_socket("Unit Scale", in_out="INPUT", socket_type="NodeSocketFloat")
    s_scale.default_value = 1.0
    s_scale.min_value = 0.05
    s_scale.max_value = 20.0
    iface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    iface.new_socket("Roughness", in_out="OUTPUT", socket_type="NodeSocketFloat")

    nodes, links = ng.nodes, ng.links
    gin = nodes.new("NodeGroupInput")
    gin.location = (-900, 0)
    gout = nodes.new("NodeGroupOutput")
    gout.location = (1100, 0)

    geom = nodes.new("ShaderNodeNewGeometry")
    geom.location = (-900, 260)

    # World position scaled by Unit Scale
    pos_sc = nodes.new("ShaderNodeVectorMath")
    pos_sc.operation = "SCALE"
    pos_sc.location = (-680, 320)
    links.new(geom.outputs["Position"], pos_sc.inputs[0])
    links.new(gin.outputs["Unit Scale"], pos_sc.inputs["Scale"])

    sep_p = nodes.new("ShaderNodeSeparateXYZ")
    sep_p.location = (-500, 320)
    links.new(pos_sc.outputs["Vector"], sep_p.inputs["Vector"])

    # Triplanar blend weights = abs(True Normal)^4 / sum
    abs_n = nodes.new("ShaderNodeVectorMath")
    abs_n.operation = "ABSOLUTE"
    abs_n.location = (-680, -180)
    links.new(geom.outputs["True Normal"], abs_n.inputs[0])

    pow_n = nodes.new("ShaderNodeVectorMath")
    pow_n.operation = "POWER"
    pow_n.inputs[1].default_value = (4.0, 4.0, 4.0)
    pow_n.location = (-500, -180)
    links.new(abs_n.outputs["Vector"], pow_n.inputs[0])

    sep_w = nodes.new("ShaderNodeSeparateXYZ")
    sep_w.location = (-320, -180)
    links.new(pow_n.outputs["Vector"], sep_w.inputs["Vector"])

    add_xy = nodes.new("ShaderNodeMath")
    add_xy.operation = "ADD"
    add_xy.location = (-140, -240)
    links.new(sep_w.outputs["X"], add_xy.inputs[0])
    links.new(sep_w.outputs["Y"], add_xy.inputs[1])

    add_xyz = nodes.new("ShaderNodeMath")
    add_xyz.operation = "ADD"
    add_xyz.location = (20, -240)
    links.new(add_xy.outputs["Value"], add_xyz.inputs[0])
    links.new(sep_w.outputs["Z"], add_xyz.inputs[1])

    def _triplanar_tier(spacing, hw, y_off):
        # X-facing -> YZ, Y-facing -> XZ, Z-facing -> XY
        g_yz = _build_plane_grid(nodes, links, sep_p.outputs["Y"], sep_p.outputs["Z"], spacing, hw, -280, y_off + 200)
        g_xz = _build_plane_grid(nodes, links, sep_p.outputs["X"], sep_p.outputs["Z"], spacing, hw, -280, y_off)
        g_xy = _build_plane_grid(nodes, links, sep_p.outputs["X"], sep_p.outputs["Y"], spacing, hw, -280, y_off - 200)
        m_x = nodes.new("ShaderNodeMath"); m_x.operation = "MULTIPLY"
        links.new(g_yz, m_x.inputs[0]); links.new(sep_w.outputs["X"], m_x.inputs[1])
        m_y = nodes.new("ShaderNodeMath"); m_y.operation = "MULTIPLY"
        links.new(g_xz, m_y.inputs[0]); links.new(sep_w.outputs["Y"], m_y.inputs[1])
        m_z = nodes.new("ShaderNodeMath"); m_z.operation = "MULTIPLY"
        links.new(g_xy, m_z.inputs[0]); links.new(sep_w.outputs["Z"], m_z.inputs[1])
        s1 = nodes.new("ShaderNodeMath"); s1.operation = "ADD"
        links.new(m_x.outputs["Value"], s1.inputs[0]); links.new(m_y.outputs["Value"], s1.inputs[1])
        s2 = nodes.new("ShaderNodeMath"); s2.operation = "ADD"
        links.new(s1.outputs["Value"], s2.inputs[0]); links.new(m_z.outputs["Value"], s2.inputs[1])
        div = nodes.new("ShaderNodeMath"); div.operation = "DIVIDE"
        div.use_clamp = True
        links.new(s2.outputs["Value"], div.inputs[0]); links.new(add_xyz.outputs["Value"], div.inputs[1])
        return div.outputs["Value"]

    # 3 metric tiers: 0.25m sub-grid, 1.0m meter grid, 2.0m major grid
    t_sub = _triplanar_tier(0.25, 0.008, 600)
    t_1m = _triplanar_tier(1.0, 0.018, 0)
    t_2m = _triplanar_tier(2.0, 0.028, -600)

    # Blend base -> subtle sub-grid -> crisp 1m line -> bright 2m major meter accent
    sub_fac = nodes.new("ShaderNodeMath"); sub_fac.operation = "MULTIPLY"
    sub_fac.inputs[1].default_value = 0.28
    links.new(t_sub, sub_fac.inputs[0])

    minor_max = nodes.new("ShaderNodeMath"); minor_max.operation = "MAXIMUM"
    minor_max.use_clamp = True
    links.new(sub_fac.outputs["Value"], minor_max.inputs[0])
    links.new(t_1m, minor_max.inputs[1])

    mix1 = nodes.new("ShaderNodeMix")
    mix1.data_type = "RGBA"
    mix1.location = (640, 120)
    links.new(minor_max.outputs["Value"], mix1.inputs["Factor"])
    links.new(gin.outputs["Base Color"], mix1.inputs["A"])
    links.new(gin.outputs["Line Color"], mix1.inputs["B"])

    mix2 = nodes.new("ShaderNodeMix")
    mix2.data_type = "RGBA"
    mix2.location = (860, 120)
    links.new(t_2m, mix2.inputs["Factor"])
    links.new(mix1.outputs["Result"], mix2.inputs["A"])
    links.new(gin.outputs["Major Color"], mix2.inputs["B"])

    # Slight roughness contrast on lines so grid catches studio viewport highlights cleanly
    rmap = nodes.new("ShaderNodeMapRange")
    rmap.inputs["To Min"].default_value = 0.68
    rmap.inputs["To Max"].default_value = 0.42
    rmap.location = (860, -80)
    links.new(minor_max.outputs["Value"], rmap.inputs["Value"])

    links.new(mix2.outputs["Result"], gout.inputs["Color"])
    links.new(rmap.outputs["Result"], gout.inputs["Roughness"])
    return ng


def apply_ld_grid_material(obj, category="FLOOR", *, unit_scale=1.0):
    """Build/reuse a world-aligned triplanar metric grid material for semantic LD ``category`` and assign to ``obj``."""
    import bpy

    cat = str(category or "FLOOR").upper()
    if cat not in LD_CATEGORY_COLORS:
        cat = "FLOOR"
    base_rgba = LD_CATEGORY_COLORS[cat]
    mat_name = f"Angelo_LD_Grid_{cat}_{float(unit_scale):.2f}"
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        mat = bpy.data.materials.new(mat_name)
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        out.location = (420, 0)
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (120, 0)
        grp = nt.nodes.new("ShaderNodeGroup")
        grp.node_tree = ensure_triplanar_grid_group()
        grp.location = (-200, 0)
        grp.inputs["Base Color"].default_value = base_rgba
        grp.inputs["Line Color"].default_value = (
            max(0.03, base_rgba[0] * 0.30),
            max(0.03, base_rgba[1] * 0.30),
            max(0.03, base_rgba[2] * 0.30),
            1.0,
        )
        grp.inputs["Major Color"].default_value = (
            min(1.0, base_rgba[0] * 1.45 + 0.12),
            min(1.0, base_rgba[1] * 1.45 + 0.12),
            min(1.0, base_rgba[2] * 1.45 + 0.12),
            1.0,
        )
        grp.inputs["Unit Scale"].default_value = float(unit_scale)
        nt.links.new(grp.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(grp.outputs["Roughness"], bsdf.inputs["Roughness"])
        if cat == "TRIGGER":
            bsdf.inputs["Alpha"].default_value = 0.38
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        mat.diffuse_color = base_rgba

    if obj.type == "MESH" and obj.data is not None:
        if len(obj.data.materials) == 0:
            obj.data.materials.append(mat)
        else:
            obj.data.materials[0] = mat
        obj["angelo_ld_category"] = cat
    return mat
