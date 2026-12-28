# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Thin-shell & architectural decay Geometry Nodes builder (``Angelo Shell Decay``).

Handles open, non-manifold sheets (corrugated metal, siding, roofs, billboards) that
``fracture_damage`` refuses with ``NOT_MANIFOLD``.
- Default (``cut_holes=False``): strictly topology-preserving normal-direction dents and
  buckling driven by multi-scale 3D noise + optional proximity, keeping decals and
  ``Surface Deform`` bindings intact.
- Opt-in (``cut_holes=True``): erodes high-wear rusted faces via ``GeometryNodeDeleteGeometry``
  (refused upstream with ``WT_TOPOLOGY_LOCKED`` if bound decals, shape keys, or multires exist).
"""

from __future__ import annotations

from .masks_nodes import _math, _new_node, _smoothstep, _vmath
from .spec import DECAY_MODIFIER_NAME


def build_shell_decay_group(
    *,
    group_name: str,
    dent_depth_m: float = 0.01,
    dent_scale: float = 2.5,
    erosion: float = 0.0,
    cut_holes: bool = False,
    seed: int = 7,
):
    """Create a Geometry Nodes tree for thin-shell dents, buckling, and optional rust-hole cutting."""
    import bpy

    tree = bpy.data.node_groups.new(group_name, "GeometryNodeTree")
    tree["angelo_shell_decay_v1"] = True
    tree["angelo_shell_decay_cut_holes"] = bool(cut_holes)

    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    for s_name, s_def, s_min, s_max in (
        ("Dent Depth", float(dent_depth_m), 0.0, 0.2),
        ("Dent Scale", float(dent_scale), 0.1, 20.0),
        ("Hole Erosion", float(erosion), 0.0, 1.0),
    ):
        sock = tree.interface.new_socket(s_name, in_out="INPUT", socket_type="NodeSocketFloat")
        sock.default_value = s_def
        sock.min_value = s_min
        sock.max_value = s_max

    g_in = _new_node(tree, "NodeGroupInput", -900, 0)
    g_out = _new_node(tree, "NodeGroupOutput", 900, 0)
    geom = g_in.outputs["Geometry"]

    pos = _new_node(tree, "GeometryNodeInputPosition", -920, -260).outputs["Position"]
    nrm = _new_node(tree, "GeometryNodeInputNormal", -920, -380).outputs["Normal"]
    # Evaluate noise frequency & displacement amplitude in true WORLD METRES regardless of object scale (FBX cm safe!).
    self_nd = _new_node(tree, "GeometryNodeSelfObject", -920, -520)
    self_info = _new_node(tree, "GeometryNodeObjectInfo", -740, -520, transform_space="ORIGINAL")
    tree.links.new(self_nd.outputs["Self Object"], self_info.inputs["Object"])
    safe_scale = _vmath(tree, "MAXIMUM", _vmath(tree, "ABSOLUTE", self_info.outputs["Scale"], x=-580, y=-520), (1e-4, 1e-4, 1e-4), x=-440, y=-520)
    world_pos_s = _vmath(tree, "MULTIPLY", pos, safe_scale, x=-680, y=-260)
    seed_off = _vmath(
        tree, "ADD", world_pos_s,
        (float(seed % 113) * 0.41, float((seed * 13) % 97) * 0.31, float((seed * 5) % 83) * 0.19),
        x=-500, y=-260,
    )

    # Low-frequency sheet buckling + localized impact dents (Voronoi F1 bowls).
    n_buckle = _new_node(tree, "ShaderNodeTexNoise", -300, -200, noise_dimensions="3D")
    tree.links.new(seed_off, n_buckle.inputs["Vector"])
    tree.links.new(g_in.outputs["Dent Scale"], n_buckle.inputs["Scale"])
    n_buckle.inputs["Detail"].default_value = 3.5
    n_buckle.inputs["Roughness"].default_value = 0.55

    vor = _new_node(tree, "ShaderNodeTexVoronoi", -300, -440, voronoi_dimensions="3D", feature="F1")
    tree.links.new(seed_off, vor.inputs["Vector"])
    tree.links.new(_math(tree, "MULTIPLY", g_in.outputs["Dent Scale"], 1.8, x=-480, y=-440), vor.inputs["Scale"])
    dent_bowl = _smoothstep(tree, vor.outputs["Distance"], 0.0, 0.42, -1.0, 0.0, x=-80, y=-440)

    buckle_signed = _math(tree, "SUBTRACT", n_buckle.outputs["Fac"], 0.5, x=-80, y=-200)
    combined = _math(
        tree, "ADD",
        _math(tree, "MULTIPLY", buckle_signed, 1.1, x=100, y=-200),
        _math(tree, "MULTIPLY", dent_bowl, 0.85, x=100, y=-360),
        x=260, y=-260,
    )
    amp = _math(tree, "MULTIPLY", combined, g_in.outputs["Dent Depth"], x=420, y=-260)
    # Divide world-metre normal offset by object scale so SetPosition displacement matches world metres.
    offset_world = _vmath(tree, "SCALE", nrm, scale=amp, x=560, y=-340)
    offset_vec = _vmath(tree, "DIVIDE", offset_world, safe_scale, x=700, y=-340)

    set_pos = _new_node(tree, "GeometryNodeSetPosition", 320, 0)
    tree.links.new(geom, set_pos.inputs["Geometry"])
    tree.links.new(offset_vec, set_pos.inputs["Offset"])
    geom = set_pos.outputs["Geometry"]

    if cut_holes:
        # Opt-in face erosion along high-noise pockets (controlled by Hole Erosion 0..1).
        n_hole = _new_node(tree, "ShaderNodeTexNoise", 160, -580, noise_dimensions="3D")
        tree.links.new(seed_off, n_hole.inputs["Vector"])
        n_hole.inputs["Scale"].default_value = max(float(dent_scale) * 2.4, 2.0)
        n_hole.inputs["Detail"].default_value = 6.0
        # Delete faces where noise < erosion * 0.55 (at erosion=0 -> threshold < 0 -> deletes nothing).
        thresh = _math(tree, "MULTIPLY", g_in.outputs["Hole Erosion"], 0.55, x=360, y=-620)
        cmp_del = _new_node(tree, "FunctionNodeCompare", 520, -560, data_type="FLOAT", operation="LESS_THAN")
        tree.links.new(n_hole.outputs["Fac"], cmp_del.inputs["A"])
        tree.links.new(thresh, cmp_del.inputs["B"])
        del_g = _new_node(tree, "GeometryNodeDeleteGeometry", 660, 0, domain="FACE", mode="ALL")
        tree.links.new(geom, del_g.inputs["Geometry"])
        tree.links.new(cmp_del.outputs["Result"], del_g.inputs["Selection"])
        geom = del_g.outputs["Geometry"]

    tree.links.new(geom, g_out.inputs["Geometry"])
    from ...v330_live_gn_registry import stamp_verified_tree
    stamp_verified_tree(tree, source_kind="weathering_studio")
    return tree


__all__ = ("DECAY_MODIFIER_NAME", "build_shell_decay_group")
