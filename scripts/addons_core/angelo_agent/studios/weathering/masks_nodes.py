# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic Geometry Nodes builder for ``Angelo Weathering Masks`` (EEVEE Next = Cycles).

Computes six named POINT FLOAT attributes plus ``angelo_w_rest`` (FLOAT_VECTOR) purely in
Blender 5.3 Geometry Nodes:
- ``angelo_w_ground``: raycast -Z to ground object (or world Z plane)
- ``angelo_w_proximity``: Geometry Proximity (faces) to contact objects
- ``angelo_w_crevice``: concave Edge Angle blurred + fixed-hemisphere self-raycasts (no Cycles-only AO!)
- ``angelo_w_edge_wear``: convex Edge Angle blurred + 3D noise breakup (no Cycles-only Bevel!)
- ``angelo_w_slope_up``: smoothstep(normal . +Z)
- ``angelo_w_drip``: raycast +Z to overhanging geometry x vertically stretched 3D noise

Zero mesh-topology mutation by default; optional non-destructive Simple Subdivision (``subdiv_levels > 0``)
gives 2-triangle walls crisp live contact/drip/crevice resolution while preserving UVs and sharp edges.
"""

from __future__ import annotations

import math

from .spec import (
    MASK_ATTR_NAMES,
    MASKS_MODIFIER_NAME,
    REST_ATTR_NAME,
)

# Forbidden nodes when topology preservation is active (verified by unit/native tests).
TOPOLOGY_FORBIDDEN_NODES = frozenset({
    "GeometryNodeDeleteGeometry",
    "GeometryNodeMergeByDistance",
    "GeometryNodeMeshBoolean",
    "GeometryNodeDualMesh",
    "GeometryNodeExtrudeMesh",
    "GeometryNodeSplitEdges",
    "GeometryNodeTriangulate",
    "GeometryNodeSubdivisionSurface",
})

def _fibonacci_dirs(count: int) -> tuple[tuple[float, float, float], ...]:
    """Return ``count`` deterministic Fibonacci sphere directions spanning all orientations symmetrically."""
    n = max(1, int(count))
    dirs = []
    for i in range(n):
        z = 1.0 - 2.0 * (i + 0.5) / float(n)
        r = math.sqrt(max(0.0, 1.0 - z * z))
        phi = 2.0 * math.pi * i / 1.61803398875
        dirs.append((round(math.cos(phi) * r, 5), round(math.sin(phi) * r, 5), round(z, 5)))
    return tuple(dirs)


def _new_node(tree, bl_idname, x=0, y=0, **props):
    node = tree.nodes.new(bl_idname)
    node.location = (float(x), float(y))
    for k, v in props.items():
        if hasattr(node, k):
            setattr(node, k, v)
    return node


def _smoothstep(tree, val_sock, lo, hi, to_min=0.0, to_max=1.0, x=0, y=0):
    inverted = float(to_min) > float(to_max)
    mr = _new_node(tree, "ShaderNodeMapRange", x, y, data_type="FLOAT", interpolation_type="SMOOTHSTEP", clamp=True)
    if hasattr(lo, "is_output"):
        tree.links.new(lo, mr.inputs["From Min"])
    else:
        mr.inputs["From Min"].default_value = float(lo)
    if hasattr(hi, "is_output"):
        tree.links.new(hi, mr.inputs["From Max"])
    else:
        mr.inputs["From Max"].default_value = float(hi)
    if inverted:
        mr.inputs["To Min"].default_value = 0.0
        mr.inputs["To Max"].default_value = 1.0
        tree.links.new(val_sock, mr.inputs["Value"])
        inv_t = _math(tree, "SUBTRACT", 1.0, mr.outputs["Result"], clamp=True, x=x + 140, y=y)
        if abs(float(to_min) - 1.0) < 1e-6 and abs(float(to_max)) < 1e-6:
            return inv_t
        span = float(to_min) - float(to_max)
        return _math(tree, "ADD", float(to_max), _math(tree, "MULTIPLY", inv_t, span, x=x + 260, y=y), x=x + 380, y=y)
    mr.inputs["To Min"].default_value = float(to_min)
    mr.inputs["To Max"].default_value = float(to_max)
    tree.links.new(val_sock, mr.inputs["Value"])
    return mr.outputs["Result"]


def _math(tree, op, a, b=0.0, clamp=False, x=0, y=0):
    m = _new_node(tree, "ShaderNodeMath", x, y, operation=op, use_clamp=clamp)
    if hasattr(a, "is_output"):
        tree.links.new(a, m.inputs[0])
    else:
        m.inputs[0].default_value = float(a)
    if len(m.inputs) > 1:
        if hasattr(b, "is_output"):
            tree.links.new(b, m.inputs[1])
        else:
            m.inputs[1].default_value = float(b)
    return m.outputs[0]


def _vmath(tree, op, a, b=None, scale=None, x=0, y=0):
    vm = _new_node(tree, "ShaderNodeVectorMath", x, y, operation=op)
    if hasattr(a, "is_output"):
        tree.links.new(a, vm.inputs[0])
    else:
        vm.inputs[0].default_value = tuple(a)
    if b is not None:
        if hasattr(b, "is_output"):
            tree.links.new(b, vm.inputs[1])
        else:
            vm.inputs[1].default_value = tuple(b)
    if scale is not None:
        if hasattr(scale, "is_output"):
            tree.links.new(scale, vm.inputs["Scale"])
        else:
            vm.inputs["Scale"].default_value = float(scale)
    out = vm.outputs["Value"] if op in {"DOT_PRODUCT", "LENGTH", "DISTANCE"} else vm.outputs["Vector"]
    return out


def _store_attr(tree, geom_sock, name, val_sock, data_type="FLOAT", domain="POINT", x=0, y=0):
    st = _new_node(tree, "GeometryNodeStoreNamedAttribute", x, y, data_type=data_type, domain=domain)
    st.inputs["Name"].default_value = name
    tree.links.new(geom_sock, st.inputs["Geometry"])
    # Blender 5.x unified "Value" socket for StoreNamedAttribute.
    val_in = next((s for s in st.inputs if s.name == "Value" and s.enabled), st.inputs["Value"])
    tree.links.new(val_sock, val_in)
    return st.outputs["Geometry"]


def _blur_float(tree, val_sock, iterations=2, weight=0.65, x=0, y=0):
    bl = _new_node(tree, "GeometryNodeBlurAttribute", x, y, data_type="FLOAT")
    bl.inputs["Iterations"].default_value = int(iterations)
    bl.inputs["Weight"].default_value = float(weight)
    val_in = next((s for s in bl.inputs if s.name == "Value" and s.enabled), bl.inputs[0])
    val_out = next((s for s in bl.outputs if s.name == "Value" and s.enabled), bl.outputs[0])
    tree.links.new(val_sock, val_in)
    return val_out


def _transform_geom_matrix(tree, geom_sock, matrix_sock, x=0, y=0):
    """Transform ``geom_sock`` by 4x4 ``matrix_sock`` via Blender 5.3 ``GeometryNodeTransform`` (Matrix mode)."""
    tr = _new_node(tree, "GeometryNodeTransform", x, y)
    tr.inputs["Mode"].default_value = "Matrix"
    tree.links.new(geom_sock, tr.inputs["Geometry"])
    tree.links.new(matrix_sock, tr.inputs["Transform"])
    return tr.outputs["Geometry"]


def _join_objects_world(tree, objects, x=0, y=0):
    """Join ``objects`` in true WORLD space (metres, world +Z up) regardless of host rotation/scale."""
    if not objects:
        return None
    if len(objects) == 1:
        oi = _new_node(tree, "GeometryNodeObjectInfo", x, y, transform_space="ORIGINAL")
        oi.inputs["Object"].default_value = objects[0]
        return _transform_geom_matrix(tree, oi.outputs["Geometry"], oi.outputs["Transform"], x + 190, y)
    join = _new_node(tree, "GeometryNodeJoinGeometry", x + 380, y)
    for idx, obj in enumerate(objects):
        oi = _new_node(tree, "GeometryNodeObjectInfo", x, y - idx * 180, transform_space="ORIGINAL")
        oi.inputs["Object"].default_value = obj
        wg = _transform_geom_matrix(tree, oi.outputs["Geometry"], oi.outputs["Transform"], x + 190, y - idx * 180)
        tree.links.new(wg, join.inputs["Geometry"])
    return join.outputs["Geometry"]


def build_weathering_masks_group(
    *,
    group_name: str,
    ground_obj=None,
    contact_objs=(),
    ground_height_m: float = 0.6,
    contact_radius_m: float = 0.5,
    crevice_rays: int = 8,
    slope_up_deg: float = 35.0,
    drip_length_m: float = 1.2,
    diag_m: float = 2.0,
    subdiv_levels: int = 0,
    seed: int = 7,
):
    """Create a fresh Geometry Nodes tree computing all ``angelo_w_*`` weathering masks."""
    import bpy

    tree = bpy.data.node_groups.new(group_name, "GeometryNodeTree")
    tree["angelo_weathering_masks_v1"] = True
    tree["angelo_weathering_subdiv"] = int(subdiv_levels)

    # Interface: Geometry in/out + live scalar tuning inputs.
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    for s_name, s_default, s_min, s_max in (
        ("Ground Height", float(ground_height_m), 0.0, 50.0),
        ("Contact Radius", float(contact_radius_m), 0.0, 50.0),
        ("Drip Length", float(drip_length_m), 0.0, 20.0),
        ("Slope Up Cos", math.cos(math.radians(float(slope_up_deg))), 0.0, 1.0),
    ):
        sock = tree.interface.new_socket(s_name, in_out="INPUT", socket_type="NodeSocketFloat")
        sock.default_value = s_default
        sock.min_value = s_min
        sock.max_value = s_max

    g_in = _new_node(tree, "NodeGroupInput", -1200, 0)
    g_out = _new_node(tree, "NodeGroupOutput", 2000, 0)

    geom = g_in.outputs["Geometry"]

    # Optional opt-in Simple Subdivision (only when explicitly requested for low-poly walls).
    if int(subdiv_levels) > 0:
        sub = _new_node(tree, "GeometryNodeSubdivideMesh", -960, 0)
        sub.inputs["Level"].default_value = min(max(int(subdiv_levels), 1), 3)
        tree.links.new(geom, sub.inputs["Mesh"])
        geom = sub.outputs["Mesh"]

    # Shared local rest position + true WORLD-space position, normal & read-only raycast geometry
    # so rotated/scaled imports (e.g. FBX rot X=90, scale=0.01) evaluate in world metres and world +Z!
    pos_local = _new_node(tree, "GeometryNodeInputPosition", -1180, -320).outputs["Position"]
    nrm_local = _new_node(tree, "GeometryNodeInputNormal", -1180, -460).outputs["Normal"]
    self_nd = _new_node(tree, "GeometryNodeSelfObject", -1180, -600)
    self_info = _new_node(tree, "GeometryNodeObjectInfo", -980, -600, transform_space="ORIGINAL")
    tree.links.new(self_nd.outputs["Self Object"], self_info.inputs["Object"])
    self_xf = self_info.outputs["Transform"]

    tp = _new_node(tree, "FunctionNodeTransformPoint", -780, -320)
    tree.links.new(pos_local, tp.inputs["Vector"])
    tree.links.new(self_xf, tp.inputs["Transform"])
    pos = tp.outputs["Vector"]

    inv_m = _new_node(tree, "FunctionNodeInvertMatrix", -980, -780)
    tree.links.new(self_xf, inv_m.inputs["Matrix"])
    tr_m = _new_node(tree, "FunctionNodeTransposeMatrix", -800, -780)
    tree.links.new(inv_m.outputs["Matrix"], tr_m.inputs["Matrix"])
    td = _new_node(tree, "FunctionNodeTransformDirection", -640, -480)
    tree.links.new(nrm_local, td.inputs["Direction"])
    tree.links.new(tr_m.outputs["Matrix"], td.inputs["Transform"])
    nrm = _vmath(tree, "NORMALIZE", td.outputs["Direction"], x=-480, y=-480)

    # Read-only world-space copy of host geometry for self-occlusion & self-drip raycasts.
    world_geom = _transform_geom_matrix(tree, geom, self_xf, x=-780, y=-180)

    eps = max(float(diag_m) * 1e-3, 2e-4)
    ray_origin = _vmath(tree, "ADD", pos, _vmath(tree, "SCALE", nrm, scale=eps, x=-340, y=-460), x=-180, y=-380)

    # 0. Store world-scale rest-position vector so FBX cm / non-uniform scale meshes keep true world-metre
    #    shader noise frequencies while still moving rigidly and deforming cleanly without swim!
    abs_scale = _vmath(tree, "ABSOLUTE", self_info.outputs["Scale"], x=-780, y=-600)
    rest_world_scale = _vmath(tree, "MULTIPLY", pos_local, abs_scale, x=-560, y=-600)
    geom = _store_attr(tree, geom, REST_ATTR_NAME, rest_world_scale, data_type="FLOAT_VECTOR", domain="POINT", x=-340, y=0)

    # 1. angelo_w_ground: raycast -Z (offset upward so vertices resting on z=0 always hit)
    #    plus +Z buried check (so walls sunk slightly into uneven terrain still read mask = 1.0).
    gh_safe = _math(tree, "MAXIMUM", g_in.outputs["Ground Height"], 1e-4, x=-340, y=-220)
    if ground_obj is not None:
        g_geom = _join_objects_world(tree, [ground_obj], x=-960, y=-700)
        up_pad = max(eps * 4.0, 0.01)
        g_down_origin = _vmath(tree, "ADD", pos, (0.0, 0.0, up_pad), x=-760, y=-660)
        g_down_len = _math(tree, "ADD", gh_safe, up_pad, x=-760, y=-760)
        rc_g = _new_node(tree, "GeometryNodeRaycast", -560, -680, data_type="FLOAT", mapping="INTERPOLATED")
        tree.links.new(g_geom, rc_g.inputs["Target Geometry"])
        tree.links.new(g_down_origin, rc_g.inputs["Source Position"])
        rc_g.inputs["Ray Direction"].default_value = (0.0, 0.0, -1.0)
        tree.links.new(g_down_len, rc_g.inputs["Ray Length"])
        g_dist = _math(tree, "MAXIMUM", _math(tree, "SUBTRACT", rc_g.outputs["Hit Distance"], up_pad, x=-380, y=-680), 0.0, x=-240, y=-680)
        hit_dist_mask = _smoothstep(tree, g_dist, 0.0, gh_safe, 1.0, 0.0, x=-100, y=-680)
        above_mask = _math(tree, "MULTIPLY", rc_g.outputs["Is Hit"], hit_dist_mask, clamp=True, x=140, y=-680)

        # Buried vertices (embedded below terrain surface) cast +Z and hit ground from beneath.
        g_up_origin = _vmath(tree, "ADD", pos, (0.0, 0.0, -up_pad), x=-760, y=-880)
        rc_g_up = _new_node(tree, "GeometryNodeRaycast", -560, -880, data_type="FLOAT", mapping="NEAREST")
        tree.links.new(g_geom, rc_g_up.inputs["Target Geometry"])
        tree.links.new(g_up_origin, rc_g_up.inputs["Source Position"])
        rc_g_up.inputs["Ray Direction"].default_value = (0.0, 0.0, 1.0)
        tree.links.new(g_down_len, rc_g_up.inputs["Ray Length"])
        ground_mask = _math(tree, "MAXIMUM", above_mask, rc_g_up.outputs["Is Hit"], clamp=True, x=320, y=-740)
    else:
        sep_z = _new_node(tree, "ShaderNodeSeparateXYZ", -560, -700)
        tree.links.new(pos, sep_z.inputs["Vector"])
        stat_z = _new_node(tree, "GeometryNodeAttributeStatistic", -360, -780, data_type="FLOAT", domain="POINT")
        tree.links.new(geom, stat_z.inputs["Geometry"])
        tree.links.new(sep_z.outputs["Z"], stat_z.inputs["Attribute"])
        rel_z = _math(tree, "SUBTRACT", sep_z.outputs["Z"], stat_z.outputs["Min"], x=-180, y=-700)
        ground_mask = _smoothstep(tree, rel_z, 0.0, gh_safe, 1.0, 0.0, x=20, y=-700)
    geom = _store_attr(tree, geom, "angelo_w_ground", ground_mask, x=180, y=0)

    # 2. angelo_w_proximity: Geometry Proximity (faces) against contact objects (single shared c_geom!).
    cr_safe = _math(tree, "MAXIMUM", g_in.outputs["Contact Radius"], 1e-4, x=180, y=-240)
    c_geom = _join_objects_world(tree, list(contact_objs), x=-960, y=-1100) if contact_objs else None
    if c_geom is not None:
        prox = _new_node(tree, "GeometryNodeProximity", -360, -1100, target_element="FACES")
        tree.links.new(c_geom, prox.inputs["Target"])
        tree.links.new(pos, prox.inputs["Source Position"])
        prox_mask = _smoothstep(tree, prox.outputs["Distance"], 0.0, cr_safe, 1.0, 0.0, x=-80, y=-1100)
    else:
        # Zero constant when no contact objects supplied.
        v0 = _new_node(tree, "ShaderNodeValue", -80, -1100)
        v0.outputs[0].default_value = 0.0
        prox_mask = v0.outputs[0]
    geom = _store_attr(tree, geom, "angelo_w_proximity", prox_mask, x=440, y=0)

    # 3. angelo_w_edge_wear (convex edges) & 4. angelo_w_crevice (concave edges + hemisphere self-raycasts).
    ea = _new_node(tree, "GeometryNodeInputMeshEdgeAngle", -960, -1500)
    signed_angle = ea.outputs["Signed Angle"]
    # Positive signed angle = convex (outer corner), negative = concave (inner crevice).
    convex_raw = _smoothstep(tree, signed_angle, 0.12, 1.15, 0.0, 1.0, x=-680, y=-1460)
    concave_raw = _smoothstep(tree, _math(tree, "MULTIPLY", signed_angle, -1.0, x=-780, y=-1640), 0.10, 1.15, 0.0, 1.0, x=-560, y=-1640)

    # Breakup 3D noise for organic edge wear (seeded via offset).
    noise_w = _new_node(tree, "ShaderNodeTexNoise", -680, -1320, noise_dimensions="3D")
    seed_off = _vmath(tree, "ADD", pos, (float(seed % 97) * 0.37, float((seed * 7) % 89) * 0.29, 0.0), x=-860, y=-1320)
    tree.links.new(seed_off, noise_w.inputs["Vector"])
    noise_w.inputs["Scale"].default_value = max(2.0 / max(float(diag_m), 0.25), 1.5)
    noise_w.inputs["Detail"].default_value = 5.0
    edge_blur = _blur_float(tree, convex_raw, iterations=2, weight=0.6, x=-420, y=-1460)
    edge_breakup = _smoothstep(tree, noise_w.outputs["Fac"], 0.28, 0.72, 0.35, 1.0, x=-420, y=-1320)
    edge_wear = _math(tree, "MULTIPLY", edge_blur, edge_breakup, clamp=True, x=-160, y=-1400)
    geom = _store_attr(tree, geom, "angelo_w_edge_wear", edge_wear, x=700, y=0)

    # Hemisphere self-raycasts for view-independent crevice AO (EEVEE == Cycles), live Contact Radius & reflected hemisphere.
    crevice_edge = _blur_float(tree, concave_raw, iterations=3, weight=0.7, x=-300, y=-1640)
    k_rays = max(0, min(int(crevice_rays), 16))
    if k_rays > 0:
        ao_len_sock = _math(tree, "MAXIMUM", cr_safe, max(float(diag_m) * 0.15, 0.05), x=-760, y=-1800)
        ao_acc = None
        ray_dirs = _fibonacci_dirs(k_rays)
        for r_idx, (dx, dy, dz) in enumerate(ray_dirs):
            ry = -1900 - r_idx * 120
            # Reflect any ray in the inward hemisphere across the tangent plane so ALL k_rays do useful outward AO!
            dot_dn = _vmath(tree, "DOT_PRODUCT", (dx, dy, dz), nrm, x=-1020, y=ry)
            neg_dot = _math(tree, "MINIMUM", dot_dn, 0.0, x=-880, y=ry)
            refl_d = _vmath(
                tree, "SUBTRACT", (dx, dy, dz),
                _vmath(tree, "SCALE", nrm, scale=_math(tree, "MULTIPLY", neg_dot, 2.0, x=-800, y=ry - 40), x=-720, y=ry - 40),
                x=-640, y=ry,
            )
            r_dir = _vmath(
                tree, "NORMALIZE",
                _vmath(tree, "ADD", refl_d, _vmath(tree, "SCALE", nrm, scale=0.22, x=-560, y=ry - 40), x=-520, y=ry),
                x=-440, y=ry,
            )
            rc = _new_node(tree, "GeometryNodeRaycast", -300, ry, data_type="FLOAT", mapping="NEAREST")
            tree.links.new(world_geom, rc.inputs["Target Geometry"])
            tree.links.new(ray_origin, rc.inputs["Source Position"])
            tree.links.new(r_dir, rc.inputs["Ray Direction"])
            tree.links.new(ao_len_sock, rc.inputs["Ray Length"])
            hit_w = _math(
                tree, "MULTIPLY",
                rc.outputs["Is Hit"],
                _smoothstep(tree, rc.outputs["Hit Distance"], 0.0, ao_len_sock, 1.0, 0.0, x=-100, y=ry),
                clamp=True, x=120, y=ry,
            )
            ao_acc = hit_w if ao_acc is None else _math(tree, "ADD", ao_acc, hit_w, x=280, y=ry)
        ao_norm = _math(tree, "DIVIDE", ao_acc, float(k_rays), clamp=True, x=460, y=-1840)
        crevice_mask = _math(tree, "MAXIMUM", crevice_edge, ao_norm, clamp=True, x=660, y=-1720)
    else:
        crevice_mask = crevice_edge
    geom = _store_attr(tree, geom, "angelo_w_crevice", crevice_mask, x=980, y=0)

    # 5. angelo_w_slope_up: smoothstep on world_normal . +Z.
    n_dot_z = _vmath(tree, "DOT_PRODUCT", nrm, (0.0, 0.0, 1.0), x=480, y=-420)
    lo_cos = _math(tree, "SUBTRACT", g_in.outputs["Slope Up Cos"], 0.15, clamp=True, x=680, y=-500)
    hi_cos = _math(tree, "ADD", g_in.outputs["Slope Up Cos"], 0.15, clamp=True, x=680, y=-600)
    slope_mask = _smoothstep(tree, n_dot_z, lo_cos, hi_cos, 0.0, 1.0, x=900, y=-440)
    geom = _store_attr(tree, geom, "angelo_w_slope_up", slope_mask, x=1260, y=0)

    # 6. angelo_w_drip: raycast world +Z to overhanging self + shared contact geometry x vertically stretched 3D noise.
    dl_safe = _math(tree, "MAXIMUM", g_in.outputs["Drip Length"], 1e-4, x=980, y=-880)
    if c_geom is not None:
        drip_join = _new_node(tree, "GeometryNodeJoinGeometry", 740, -1040)
        tree.links.new(world_geom, drip_join.inputs["Geometry"])
        tree.links.new(c_geom, drip_join.inputs["Geometry"])
        drip_target = drip_join.outputs["Geometry"]
    else:
        drip_target = world_geom

    rc_d = _new_node(tree, "GeometryNodeRaycast", 1000, -1040, data_type="FLOAT", mapping="NEAREST")
    tree.links.new(drip_target, rc_d.inputs["Target Geometry"])
    tree.links.new(ray_origin, rc_d.inputs["Source Position"])
    rc_d.inputs["Ray Direction"].default_value = (0.0, 0.0, 1.0)
    tree.links.new(dl_safe, rc_d.inputs["Ray Length"])
    drip_falloff = _smoothstep(tree, rc_d.outputs["Hit Distance"], 0.0, dl_safe, 1.0, 0.0, x=1220, y=-1040)
    drip_raw = _math(tree, "MULTIPLY", rc_d.outputs["Is Hit"], drip_falloff, clamp=True, x=1420, y=-1040)

    # Vertical streak noise (high XY frequency, stretched Z).
    streak_coord = _vmath(tree, "MULTIPLY", seed_off, (4.5, 4.5, 0.55), x=1000, y=-1240)
    noise_d = _new_node(tree, "ShaderNodeTexNoise", 1220, -1240, noise_dimensions="3D")
    tree.links.new(streak_coord, noise_d.inputs["Vector"])
    noise_d.inputs["Scale"].default_value = 2.0
    noise_d.inputs["Detail"].default_value = 6.0
    streak_fac = _smoothstep(tree, noise_d.outputs["Fac"], 0.32, 0.72, 0.0, 1.0, x=1420, y=-1240)
    # Also allow drips downward from convex/top edges even without an overhang above.
    drip_src = _math(tree, "MAXIMUM", drip_raw, _math(tree, "MULTIPLY", edge_wear, 0.55, x=1420, y=-1140), clamp=True, x=1600, y=-1060)
    drip_mask = _math(tree, "MULTIPLY", drip_src, streak_fac, clamp=True, x=1760, y=-1100)
    geom = _store_attr(tree, geom, "angelo_w_drip", drip_mask, x=1580, y=0)

    tree.links.new(geom, g_out.inputs["Geometry"])
    from ...v330_live_gn_registry import stamp_verified_tree
    stamp_verified_tree(tree, source_kind="weathering_studio")
    return tree


def verify_masks_tree_topology_safe(tree) -> tuple[bool, list[str]]:
    """Verify a weathering masks tree contains zero topology-mutating nodes."""
    bad = [
        str(getattr(n, "bl_idname", ""))
        for n in getattr(tree, "nodes", ())
        if str(getattr(n, "bl_idname", "")) in TOPOLOGY_FORBIDDEN_NODES
    ]
    return (len(bad) == 0, bad)
