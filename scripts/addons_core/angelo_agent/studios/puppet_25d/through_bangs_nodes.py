# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 Geometry Nodes builder & fail-closed security policy for Through-Bangs Transparency."""

from __future__ import annotations

import math

from ...engine_asset_ops import get_gn_input, set_gn_input
from ...refusal_codes import RefusalError
from .camera_flatten_nodes import _find_socket, _is_valid_camera_switch, _socket_links, socket_id_map
from .through_bangs_math import (
    THROUGH_BANGS_ALPHA_ATTR,
    THROUGH_BANGS_GN_VER_PROP,
    THROUGH_BANGS_GN_VERSION,
    THROUGH_BANGS_MOD_NAME,
    THROUGH_BANGS_NG_NAME,
)

# Exact non-amplifying node allowlist for Angelo_ThroughBangs_GN (CollectionInfo/RealizeInstances/JoinGeometry
# are strictly verified to route Hair/Hair Collection ONLY into GeometryNodeRaycast Target Geometry!).
THROUGH_BANGS_ALLOWED_NODES = frozenset({
    "NodeGroupInput",
    "NodeGroupOutput",
    "NodeReroute",
    "GeometryNodeInputPosition",
    "GeometryNodeInputNamedAttribute",
    "GeometryNodeInputActiveCamera",
    "GeometryNodeCameraInfo",
    "GeometryNodeSelfObject",
    "GeometryNodeObjectInfo",
    "GeometryNodeCollectionInfo",
    "GeometryNodeRealizeInstances",
    "GeometryNodeJoinGeometry",
    "GeometryNodeTransform",
    "GeometryNodeRaycast",
    "GeometryNodeSwitch",
    "GeometryNodeSetPosition",
    "GeometryNodeStoreNamedAttribute",
    "GeometryNodeDeleteGeometry",
    "FunctionNodeRotateVector",
    "FunctionNodeInvertMatrix",
    "FunctionNodeTransformPoint",
    "FunctionNodeBooleanMath",
    "ShaderNodeMath",
    "ShaderNodeVectorMath",
    "ShaderNodeMapRange",
    "ShaderNodeClamp",
})

_MAX_THROUGH_BANGS_NODES = 92

_RAYCAST_ROUTE_NODES = frozenset({
    "GeometryNodeTransform",
    "GeometryNodeRealizeInstances",
    "GeometryNodeJoinGeometry",
    "NodeReroute",
})


def _routes_strictly_to_raycast_target(start_socket, tree) -> bool:
    """Verify every downstream path from ``start_socket`` terminates strictly at ``GeometryNodeRaycast.Target Geometry``."""
    queue = list(_socket_links(start_socket, tree, outgoing=True))
    visited = set()
    all_links = list(getattr(tree, "links", ()) or ())
    while queue:
        lk = queue.pop()
        if id(lk) in visited:
            continue
        visited.add(id(lk))
        dst_node = lk.to_node
        dst_kind = str(getattr(dst_node, "bl_idname", "") or "")
        dst_sock = str(getattr(lk.to_socket, "name", "") or "")
        if dst_kind == "GeometryNodeRaycast" and dst_sock == "Target Geometry":
            continue
        if dst_kind in _RAYCAST_ROUTE_NODES:
            out_links = [ol for ol in all_links if getattr(ol, "from_node", None) == dst_node]
            if not out_links:
                for out_s in getattr(dst_node, "outputs", ()) or ():
                    out_links.extend(_socket_links(out_s, tree, outgoing=True))
            queue.extend(out_links)
            continue
        return False
    return True


def verify_through_bangs_tree_policy(tree, manifest) -> tuple[bool, str]:
    """Fail-closed structural & security policy for ``source == 'through_bangs'`` live GN trees.

    Only ``Hair`` ObjectInfo and ``Hair Collection`` CollectionInfo may read geometry, and every
    downstream edge from them is verified to terminate strictly at ``GeometryNodeRaycast.Target Geometry``
    (never reaching ``SetPosition``, ``StoreNamedAttribute``, ``DeleteGeometry``, or ``NodeGroupOutput``).
    """
    if not manifest or manifest.get("source") != "through_bangs":
        return False, "invalid_through_bangs_manifest"
    nodes = list(getattr(tree, "nodes", ()) or ())
    if not nodes or len(nodes) > _MAX_THROUGH_BANGS_NODES:
        return False, "through_bangs_node_count_exceeded"

    oi_count = 0
    ci_count = 0
    has_raycast = False
    for node in nodes:
        kind = str(getattr(node, "bl_idname", "") or "")
        if getattr(node, "node_tree", None) is not None:
            return False, "denied_node:nested_node_group"
        if kind not in THROUGH_BANGS_ALLOWED_NODES:
            return False, f"denied_node:{kind}"
        if kind == "GeometryNodeRaycast":
            has_raycast = True
        if kind == "GeometryNodeCollectionInfo":
            ci_count += 1
            col_in = _find_socket(getattr(node, "inputs", ()), "Collection")
            if col_in is None:
                return False, "denied_through_bangs_collection_info_socket"
            if getattr(col_in, "default_value", None) is not None:
                return False, "denied_through_bangs_hardcoded_collection"
            lks = _socket_links(col_in, tree)
            if len(lks) != 1:
                return False, "denied_through_bangs_collection_info_unlinked"
            src_node = lks[0].from_node
            src_kind = str(getattr(src_node, "bl_idname", "") or "")
            src_sock = str(getattr(lks[0].from_socket, "name", "") or "")
            if not (src_kind == "NodeGroupInput" and src_sock == "Hair Collection"):
                return False, f"denied_through_bangs_collection_source:{src_kind}:{src_sock}"
            inst_out = _find_socket(getattr(node, "outputs", ()), "Instances")
            if inst_out is not None and not _routes_strictly_to_raycast_target(inst_out, tree):
                return False, "denied_through_bangs_hair_collection_escape"
        if kind == "GeometryNodeObjectInfo":
            oi_count += 1
            obj_in = _find_socket(getattr(node, "inputs", ()), "Object")
            if obj_in is None:
                return False, "denied_through_bangs_object_info_socket"
            if getattr(obj_in, "default_value", None) is not None:
                return False, "denied_through_bangs_hardcoded_object"
            lks = _socket_links(obj_in, tree)
            if len(lks) != 1:
                return False, "denied_through_bangs_object_info_unlinked"
            src_node = lks[0].from_node
            src_kind = str(getattr(src_node, "bl_idname", "") or "")
            src_sock = str(getattr(lks[0].from_socket, "name", "") or "")
            ok_hair = (src_kind == "NodeGroupInput" and src_sock == "Hair")
            ok_pivot = (src_kind == "NodeGroupInput" and src_sock == "Head Pivot")
            ok_self = (src_kind == "GeometryNodeSelfObject")
            ok_cam = _is_valid_camera_switch(src_node, tree)
            if not (ok_hair or ok_pivot or ok_self or ok_cam):
                return False, f"denied_through_bangs_object_source:{src_kind}:{src_sock}"
            geo_out = _find_socket(getattr(node, "outputs", ()), "Geometry")
            geo_linked = geo_out is not None and (getattr(geo_out, "is_linked", False) or bool(_socket_links(geo_out, tree, outgoing=True)))
            if geo_linked and not ok_hair:
                return False, "denied_through_bangs_non_hair_geometry"
            if geo_linked and not _routes_strictly_to_raycast_target(geo_out, tree):
                return False, "denied_through_bangs_hair_geometry_escape"

    if oi_count > 4:
        return False, "denied_node:GeometryNodeObjectInfo"
    if ci_count > 1:
        return False, "denied_node:GeometryNodeCollectionInfo"
    if not has_raycast:
        return False, "missing_through_bangs_raycast"
    return True, "ok"


def verify_through_bangs_modifier_inputs(tree, modifier, iface_sockets_fn, sock_id_fn, is_attr_fn, read_val_fn):
    """Verify object and collection sockets on ``Angelo_ThroughBangs_GN`` are concrete and well-typed."""
    seen_req = set()
    for item in iface_sockets_fn(tree):
        if getattr(item, "in_out", "") != "INPUT":
            continue
        nm = str(getattr(item, "name", ""))
        if nm not in ("Hair", "Hair Collection", "Head Pivot", "Camera"):
            continue
        seen_req.add(nm)
        sid = sock_id_fn(item)
        if is_attr_fn(modifier, sid):
            raise RefusalError(f"Through-Bangs '{nm}' socket cannot be attribute-driven", code="UNSUPPORTED")
        val = read_val_fn(modifier, sid, getattr(item, "default_value", None))
        if nm == "Camera" and val is not None and getattr(val, "type", None) != "CAMERA":
            raise RefusalError("Through-Bangs 'Camera' socket must reference a CAMERA object", code="UNSUPPORTED")
        if nm == "Hair" and val is not None and getattr(val, "type", None) != "MESH":
            raise RefusalError("Through-Bangs 'Hair' socket must reference a MESH object", code="UNSUPPORTED")
        if nm == "Head Pivot" and val is not None and not hasattr(val, "matrix_world"):
            raise RefusalError("Through-Bangs 'Head Pivot' socket must reference an Object", code="UNSUPPORTED")
        if nm == "Hair Collection" and val is not None and not hasattr(val, "objects"):
            raise RefusalError("Through-Bangs 'Hair Collection' socket must reference a Collection", code="UNSUPPORTED")
    if "Hair" not in seen_req or "Head Pivot" not in seen_req:
        raise RefusalError("Through-Bangs tree missing required 'Hair'/'Head Pivot' sockets", code="UNSUPPORTED")


def get_or_build_through_bangs_node_group():
    """Return the shared, structurally verified ``Angelo_ThroughBangs_GN`` Blender 5.3 Geometry Nodes tree."""
    import bpy
    from ...v330_live_gn_registry import stamp_verified_tree, verify_tree_manifest

    existing = bpy.data.node_groups.get(THROUGH_BANGS_NG_NAME)
    if existing is not None and existing.bl_idname == "GeometryNodeTree":
        ok, manifest, _ = verify_tree_manifest(existing)
        ver = int(existing.get(THROUGH_BANGS_GN_VER_PROP, 0))
        if ok and manifest and manifest.get("source") == "through_bangs" and ver >= THROUGH_BANGS_GN_VERSION:
            return existing
        existing.name = f"{THROUGH_BANGS_NG_NAME}_legacy"

    ng = bpy.data.node_groups.new(THROUGH_BANGS_NG_NAME, "GeometryNodeTree")
    if hasattr(ng, "is_modifier"):
        ng.is_modifier = True

    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    s_en = ng.interface.new_socket("Enabled", in_out="INPUT", socket_type="NodeSocketBool")
    s_en.default_value = True

    ng.interface.new_socket("Hair", in_out="INPUT", socket_type="NodeSocketObject")
    ng.interface.new_socket("Hair Collection", in_out="INPUT", socket_type="NodeSocketCollection")
    ng.interface.new_socket("Head Pivot", in_out="INPUT", socket_type="NodeSocketObject")

    s_use_act = ng.interface.new_socket("Use Active Camera", in_out="INPUT", socket_type="NodeSocketBool")
    s_use_act.default_value = True

    ng.interface.new_socket("Camera", in_out="INPUT", socket_type="NodeSocketObject")

    s_op = ng.interface.new_socket("Opacity", in_out="INPUT", socket_type="NodeSocketFloat")
    s_op.default_value = 0.48
    s_op.min_value = 0.0
    s_op.max_value = 1.0

    s_off = ng.interface.new_socket("Surface Offset (m)", in_out="INPUT", socket_type="NodeSocketFloat")
    s_off.default_value = 0.0015
    s_off.min_value = 0.0
    s_off.max_value = 0.02

    s_maxd = ng.interface.new_socket("Max Hair Depth (m)", in_out="INPUT", socket_type="NodeSocketFloat")
    s_maxd.default_value = 0.14
    s_maxd.min_value = 0.01
    s_maxd.max_value = 0.50

    s_fstart = ng.interface.new_socket("Profile Fade Start Cos", in_out="INPUT", socket_type="NodeSocketFloat")
    s_fstart.default_value = math.cos(math.radians(45.0))
    s_fstart.min_value = -1.0
    s_fstart.max_value = 1.0

    s_fend = ng.interface.new_socket("Profile Fade End Cos", in_out="INPUT", socket_type="NodeSocketFloat")
    s_fend.default_value = math.cos(math.radians(78.0))
    s_fend.min_value = -1.0
    s_fend.max_value = 1.0

    n, l = ng.nodes, ng.links
    gin = n.new("NodeGroupInput")
    gin.location = (-1600, 0)
    gout = n.new("NodeGroupOutput")
    gout.location = (1650, 0)

    # 1. Active Camera vs Pinned Camera + presence gate
    act_cam = n.new("GeometryNodeInputActiveCamera")
    act_cam.location = (-1400, -240)
    sw_cam = n.new("GeometryNodeSwitch")
    sw_cam.input_type = "OBJECT"
    sw_cam.location = (-1180, -240)
    l.new(gin.outputs["Use Active Camera"], sw_cam.inputs["Switch"])
    l.new(gin.outputs["Camera"], sw_cam.inputs["False"])
    l.new(act_cam.outputs["Active Camera"], sw_cam.inputs["True"])

    oi_cam = n.new("GeometryNodeObjectInfo")
    oi_cam.transform_space = "ORIGINAL"
    oi_cam.location = (-940, -140)
    l.new(sw_cam.outputs["Output"], oi_cam.inputs["Object"])

    cam_info = n.new("GeometryNodeCameraInfo")
    cam_info.location = (-940, -380)
    l.new(sw_cam.outputs["Output"], cam_info.inputs["Camera"])

    has_persp = n.new("ShaderNodeMath")
    has_persp.operation = "GREATER_THAN"
    has_persp.inputs[1].default_value = 1e-4
    has_persp.location = (-700, -360)
    l.new(cam_info.outputs["Focal Length"], has_persp.inputs[0])

    has_ortho = n.new("ShaderNodeMath")
    has_ortho.operation = "GREATER_THAN"
    has_ortho.inputs[1].default_value = 1e-4
    has_ortho.location = (-700, -500)
    l.new(cam_info.outputs["Orthographic Scale"], has_ortho.inputs[0])

    has_cam_raw = n.new("ShaderNodeMath")
    has_cam_raw.operation = "MAXIMUM"
    has_cam_raw.location = (-500, -420)
    l.new(has_persp.outputs["Value"], has_cam_raw.inputs[0])
    l.new(has_ortho.outputs["Value"], has_cam_raw.inputs[1])

    # Disable cleanly on panoramic cameras (equirectangular rays cannot use planar/pinhole pullback)
    if "Is Panoramic" in cam_info.outputs:
        not_pano = n.new("FunctionNodeBooleanMath")
        not_pano.operation = "NOT"
        not_pano.location = (-500, -540)
        l.new(cam_info.outputs["Is Panoramic"], not_pano.inputs[0])
        has_cam = n.new("FunctionNodeBooleanMath")
        has_cam.operation = "AND"
        has_cam.location = (-320, -460)
        l.new(has_cam_raw.outputs["Value"], has_cam.inputs[0])
        l.new(not_pano.outputs["Boolean"], has_cam.inputs[1])
        has_cam_out = has_cam.outputs["Boolean"]
    else:
        has_cam_out = has_cam_raw.outputs["Value"]

    # 2. Self Object transform -> world vertex position p_w & inverse transform
    self_obj = n.new("GeometryNodeSelfObject")
    self_obj.location = (-1180, 220)
    oi_self = n.new("GeometryNodeObjectInfo")
    oi_self.transform_space = "ORIGINAL"
    oi_self.location = (-940, 220)
    l.new(self_obj.outputs["Self Object"], oi_self.inputs["Object"])

    inv_self = n.new("FunctionNodeInvertMatrix")
    inv_self.location = (-700, 280)
    l.new(oi_self.outputs["Transform"], inv_self.inputs["Matrix"])

    pos_in = n.new("GeometryNodeInputPosition")
    pos_in.location = (-940, 420)

    p_world = n.new("FunctionNodeTransformPoint")
    p_world.location = (-700, 420)
    l.new(pos_in.outputs["Position"], p_world.inputs["Vector"])
    l.new(oi_self.outputs["Transform"], p_world.inputs["Transform"])

    # 3. Camera ray (supports BOTH Perspective pinhole rays AND Orthographic parallel rays with 0.0 px shift!)
    ray_vec = n.new("ShaderNodeVectorMath")
    ray_vec.operation = "SUBTRACT"
    ray_vec.location = (-460, 220)
    l.new(p_world.outputs["Vector"], ray_vec.inputs[0])
    l.new(oi_cam.outputs["Location"], ray_vec.inputs[1])

    dist_persp = n.new("ShaderNodeVectorMath")
    dist_persp.operation = "LENGTH"
    dist_persp.location = (-260, 120)
    l.new(ray_vec.outputs["Vector"], dist_persp.inputs[0])

    dir_persp = n.new("ShaderNodeVectorMath")
    dir_persp.operation = "NORMALIZE"
    dir_persp.location = (-260, 280)
    l.new(ray_vec.outputs["Vector"], dir_persp.inputs[0])

    # Orthographic parallel ray: cam_fwd = normalize(rotate((0,0,-1), cam_rot))
    rot_cfwd = n.new("FunctionNodeRotateVector")
    rot_cfwd.inputs["Vector"].default_value = (0.0, 0.0, -1.0)
    rot_cfwd.location = (-680, -40)
    l.new(oi_cam.outputs["Rotation"], rot_cfwd.inputs["Rotation"])

    dir_ortho = n.new("ShaderNodeVectorMath")
    dir_ortho.operation = "NORMALIZE"
    dir_ortho.location = (-480, -40)
    l.new(rot_cfwd.outputs["Vector"], dir_ortho.inputs[0])

    dist_ortho = n.new("ShaderNodeVectorMath")
    dist_ortho.operation = "DOT_PRODUCT"
    dist_ortho.location = (-280, -40)
    l.new(ray_vec.outputs["Vector"], dist_ortho.inputs[0])
    l.new(dir_ortho.outputs["Vector"], dist_ortho.inputs[1])

    ortho_proj = n.new("ShaderNodeVectorMath")
    ortho_proj.operation = "SCALE"
    ortho_proj.location = (-280, -180)
    l.new(dir_ortho.outputs["Vector"], ortho_proj.inputs[0])
    l.new(dist_ortho.outputs["Value"], ortho_proj.inputs["Scale"])

    orig_ortho = n.new("ShaderNodeVectorMath")
    orig_ortho.operation = "SUBTRACT"
    orig_ortho.location = (-100, -180)
    l.new(p_world.outputs["Vector"], orig_ortho.inputs[0])
    l.new(ortho_proj.outputs["Vector"], orig_ortho.inputs[1])

    is_ortho_sock = cam_info.outputs["Is Orthographic"] if "Is Orthographic" in cam_info.outputs else has_ortho.outputs["Value"]

    sw_origin = n.new("GeometryNodeSwitch")
    sw_origin.input_type = "VECTOR"
    sw_origin.location = (-80, 120)
    l.new(is_ortho_sock, sw_origin.inputs["Switch"])
    l.new(oi_cam.outputs["Location"], sw_origin.inputs["False"])
    l.new(orig_ortho.outputs["Vector"], sw_origin.inputs["True"])

    sw_dir = n.new("GeometryNodeSwitch")
    sw_dir.input_type = "VECTOR"
    sw_dir.location = (-80, 280)
    l.new(is_ortho_sock, sw_dir.inputs["Switch"])
    l.new(dir_persp.outputs["Vector"], sw_dir.inputs["False"])
    l.new(dir_ortho.outputs["Vector"], sw_dir.inputs["True"])

    sw_dist = n.new("GeometryNodeSwitch")
    sw_dist.input_type = "FLOAT"
    sw_dist.location = (-80, -20)
    l.new(is_ortho_sock, sw_dist.inputs["Switch"])
    l.new(dist_persp.outputs["Value"], sw_dist.inputs["False"])
    l.new(dist_ortho.outputs["Value"], sw_dist.inputs["True"])

    # 4. Hair single mesh + optional Hair Collection (multi-lock Stylized Hair) -> Raycast Target Geometry ONLY
    oi_hair = n.new("GeometryNodeObjectInfo")
    oi_hair.transform_space = "ORIGINAL"
    oi_hair.location = (-940, 620)
    l.new(gin.outputs["Hair"], oi_hair.inputs["Object"])

    xform_hair = n.new("GeometryNodeTransform")
    xform_hair.location = (-660, 620)
    if "Mode" in xform_hair.inputs:
        xform_hair.inputs["Mode"].default_value = "Matrix"
    l.new(oi_hair.outputs["Geometry"], xform_hair.inputs["Geometry"])
    l.new(oi_hair.outputs["Transform"], xform_hair.inputs["Transform"])

    ci_hair = n.new("GeometryNodeCollectionInfo")
    ci_hair.transform_space = "ORIGINAL"
    ci_hair.inputs["Separate Children"].default_value = False
    ci_hair.inputs["Reset Children"].default_value = False
    ci_hair.location = (-940, 840)
    l.new(gin.outputs["Hair Collection"], ci_hair.inputs["Collection"])

    real_hair = n.new("GeometryNodeRealizeInstances")
    real_hair.location = (-660, 840)
    l.new(ci_hair.outputs["Instances"], real_hair.inputs["Geometry"])

    join_hair = n.new("GeometryNodeJoinGeometry")
    join_hair.location = (-360, 720)
    l.new(xform_hair.outputs["Geometry"], join_hair.inputs["Geometry"])
    l.new(real_hair.outputs["Geometry"], join_hair.inputs["Geometry"])

    raycast = n.new("GeometryNodeRaycast")
    raycast.location = (120, 360)
    l.new(join_hair.outputs["Geometry"], raycast.inputs["Target Geometry"])
    l.new(sw_origin.outputs["Output"], raycast.inputs["Source Position"])
    l.new(sw_dir.outputs["Output"], raycast.inputs["Ray Direction"])
    l.new(sw_dist.outputs["Output"], raycast.inputs["Ray Length"])

    # 5. Occlusion gate: Enabled & has_cam & Is Hit & (d_hit > 0.005) & (0 < dist_v - d_hit <= Max Hair Depth)
    gap = n.new("ShaderNodeMath")
    gap.operation = "SUBTRACT"
    gap.location = (320, 220)
    l.new(sw_dist.outputs["Output"], gap.inputs[0])
    l.new(raycast.outputs["Hit Distance"], gap.inputs[1])

    gap_pos = n.new("ShaderNodeMath")
    gap_pos.operation = "GREATER_THAN"
    gap_pos.inputs[1].default_value = 0.0
    gap_pos.location = (480, 280)
    l.new(gap.outputs["Value"], gap_pos.inputs[0])

    gap_far = n.new("ShaderNodeMath")
    gap_far.operation = "GREATER_THAN"
    gap_far.location = (480, 140)
    l.new(gap.outputs["Value"], gap_far.inputs[0])
    l.new(gin.outputs["Max Hair Depth (m)"], gap_far.inputs[1])

    gap_near = n.new("FunctionNodeBooleanMath")
    gap_near.operation = "NOT"
    gap_near.location = (640, 140)
    l.new(gap_far.outputs["Value"], gap_near.inputs[0])

    dhit_ok = n.new("ShaderNodeMath")
    dhit_ok.operation = "GREATER_THAN"
    dhit_ok.inputs[1].default_value = 0.005
    dhit_ok.location = (480, 0)
    l.new(raycast.outputs["Hit Distance"], dhit_ok.inputs[0])

    dv_ok = n.new("ShaderNodeMath")
    dv_ok.operation = "GREATER_THAN"
    dv_ok.inputs[1].default_value = 0.01
    dv_ok.location = (480, -140)
    l.new(sw_dist.outputs["Output"], dv_ok.inputs[0])

    def _band(a, b, loc):
        bn = n.new("FunctionNodeBooleanMath")
        bn.operation = "AND"
        bn.location = loc
        l.new(a, bn.inputs[0])
        l.new(b, bn.inputs[1])
        return bn.outputs["Boolean"]

    g0 = _band(gin.outputs["Enabled"], has_cam_out, (760, 260))
    g1 = _band(raycast.outputs["Is Hit"], gap_pos.outputs["Value"], (760, 140))
    g2 = _band(gap_near.outputs["Boolean"], dhit_ok.outputs["Value"], (760, 20))
    g3 = _band(g0, g1, (920, 200))
    g4 = _band(g2, dv_ok.outputs["Value"], (920, 40))
    occluded = _band(g3, g4, (1080, 140))

    # 6. Perspective- & orthographic-exact pullback along view ray: p_new_w = ray_origin + ray_dir * max(0.005, d_hit - offset)
    d_sub = n.new("ShaderNodeMath")
    d_sub.operation = "SUBTRACT"
    d_sub.location = (320, 480)
    l.new(raycast.outputs["Hit Distance"], d_sub.inputs[0])
    l.new(gin.outputs["Surface Offset (m)"], d_sub.inputs[1])

    d_new = n.new("ShaderNodeMath")
    d_new.operation = "MAXIMUM"
    d_new.inputs[1].default_value = 0.005
    d_new.location = (480, 480)
    l.new(d_sub.outputs["Value"], d_new.inputs[0])

    ray_step = n.new("ShaderNodeVectorMath")
    ray_step.operation = "SCALE"
    ray_step.location = (660, 480)
    l.new(sw_dir.outputs["Output"], ray_step.inputs[0])
    l.new(d_new.outputs["Value"], ray_step.inputs["Scale"])

    p_new_w = n.new("ShaderNodeVectorMath")
    p_new_w.operation = "ADD"
    p_new_w.location = (840, 480)
    l.new(sw_origin.outputs["Output"], p_new_w.inputs[0])
    l.new(ray_step.outputs["Vector"], p_new_w.inputs[1])

    p_new_local = n.new("FunctionNodeTransformPoint")
    p_new_local.location = (1020, 480)
    l.new(p_new_w.outputs["Vector"], p_new_local.inputs["Vector"])
    l.new(inv_self.outputs["Matrix"], p_new_local.inputs["Transform"])

    # 7. Profile view fade via Head Pivot world forward (0, -1, 0); if Head Pivot missing -> fade = 1.0
    oi_piv = n.new("GeometryNodeObjectInfo")
    oi_piv.transform_space = "ORIGINAL"
    oi_piv.location = (-940, -640)
    l.new(gin.outputs["Head Pivot"], oi_piv.inputs["Object"])

    piv_sc_len = n.new("ShaderNodeVectorMath")
    piv_sc_len.operation = "LENGTH"
    piv_sc_len.location = (-700, -760)
    l.new(oi_piv.outputs["Scale"], piv_sc_len.inputs[0])

    has_piv = n.new("ShaderNodeMath")
    has_piv.operation = "GREATER_THAN"
    has_piv.inputs[1].default_value = 1e-4
    has_piv.location = (-500, -760)
    l.new(piv_sc_len.outputs["Value"], has_piv.inputs[0])

    rot_hfwd = n.new("FunctionNodeRotateVector")
    rot_hfwd.inputs["Vector"].default_value = (0.0, -1.0, 0.0)
    rot_hfwd.location = (-700, -600)
    l.new(oi_piv.outputs["Rotation"], rot_hfwd.inputs["Rotation"])

    hfwd_n = n.new("ShaderNodeVectorMath")
    hfwd_n.operation = "NORMALIZE"
    hfwd_n.location = (-500, -600)
    l.new(rot_hfwd.outputs["Vector"], hfwd_n.inputs[0])

    to_cam = n.new("ShaderNodeVectorMath")
    to_cam.operation = "SCALE"
    to_cam.inputs["Scale"].default_value = -1.0
    to_cam.location = (-260, -520)
    l.new(sw_dir.outputs["Output"], to_cam.inputs[0])

    facing = n.new("ShaderNodeVectorMath")
    facing.operation = "DOT_PRODUCT"
    facing.location = (-60, -580)
    l.new(hfwd_n.outputs["Vector"], facing.inputs[0])
    l.new(to_cam.outputs["Vector"], facing.inputs[1])

    fade_mr = n.new("ShaderNodeMapRange")
    fade_mr.clamp = True
    fade_mr.interpolation_type = "SMOOTHSTEP"
    fade_mr.inputs["To Min"].default_value = 0.0
    fade_mr.inputs["To Max"].default_value = 1.0
    fade_mr.location = (180, -580)
    l.new(facing.outputs["Value"], fade_mr.inputs["Value"])
    l.new(gin.outputs["Profile Fade End Cos"], fade_mr.inputs["From Min"])
    l.new(gin.outputs["Profile Fade Start Cos"], fade_mr.inputs["From Max"])

    sw_fade = n.new("GeometryNodeSwitch")
    sw_fade.input_type = "FLOAT"
    sw_fade.inputs["False"].default_value = 1.0
    sw_fade.location = (420, -620)
    l.new(has_piv.outputs["Value"], sw_fade.inputs["Switch"])
    l.new(fade_mr.outputs["Result"], sw_fade.inputs["True"])

    op_fade = n.new("ShaderNodeMath")
    op_fade.operation = "MULTIPLY"
    op_fade.use_clamp = True
    op_fade.location = (640, -540)
    l.new(gin.outputs["Opacity"], op_fade.inputs[0])
    l.new(sw_fade.outputs["Output"], op_fade.inputs[1])

    alpha_val = n.new("ShaderNodeMath")
    alpha_val.operation = "MULTIPLY"
    alpha_val.use_clamp = True
    alpha_val.location = (1080, -240)
    l.new(occluded, alpha_val.inputs[0])
    l.new(op_fade.outputs["Value"], alpha_val.inputs[1])

    # 8. StoreNamedAttribute FIRST (on original positions behind bangs!), THEN SetPosition,
    #    THEN Delete unobstructed vertices in POINT domain (eliminates diagonal boundary stretching!).
    store_a = n.new("GeometryNodeStoreNamedAttribute")
    store_a.data_type = "FLOAT"
    store_a.domain = "POINT"
    store_a.inputs["Name"].default_value = THROUGH_BANGS_ALPHA_ATTR
    store_a.location = (1260, 140)
    l.new(gin.outputs["Geometry"], store_a.inputs["Geometry"])
    l.new(alpha_val.outputs["Value"], store_a.inputs["Value"])

    set_pos = n.new("GeometryNodeSetPosition")
    set_pos.location = (1440, 220)
    l.new(store_a.outputs["Geometry"], set_pos.inputs["Geometry"])
    l.new(occluded, set_pos.inputs["Selection"])
    l.new(p_new_local.outputs["Vector"], set_pos.inputs["Position"])

    read_a = n.new("GeometryNodeInputNamedAttribute")
    read_a.data_type = "FLOAT"
    read_a.inputs["Name"].default_value = THROUGH_BANGS_ALPHA_ATTR
    read_a.location = (1260, -140)

    is_clear = n.new("ShaderNodeMath")
    is_clear.operation = "LESS_THAN"
    is_clear.inputs[1].default_value = 0.0005
    is_clear.location = (1440, -140)
    l.new(read_a.outputs["Attribute"], is_clear.inputs[0])

    del_clear = n.new("GeometryNodeDeleteGeometry")
    del_clear.domain = "POINT"
    del_clear.mode = "ALL"
    del_clear.location = (1620, 100)
    gout.location = (1820, 0)
    l.new(set_pos.outputs["Geometry"], del_clear.inputs["Geometry"])
    l.new(is_clear.outputs["Value"], del_clear.inputs["Selection"])

    l.new(del_clear.outputs["Geometry"], gout.inputs["Geometry"])

    ng[THROUGH_BANGS_GN_VER_PROP] = THROUGH_BANGS_GN_VERSION
    stamp_verified_tree(ng, source_kind="through_bangs")
    return ng


def keep_through_bangs_modifier_last(obj) -> None:
    """Keep ``Angelo_ThroughBangs_GN`` last so Armature and CameraFlatten evaluate before camera raycasting."""
    if obj is None or getattr(obj, "type", None) != "MESH" or not getattr(obj, "modifiers", None):
        return
    mod = obj.modifiers.get(THROUGH_BANGS_MOD_NAME)
    if mod is None:
        return
    idx = list(obj.modifiers).index(mod)
    last_idx = len(obj.modifiers) - 1
    if idx != last_idx and hasattr(obj.modifiers, "move"):
        obj.modifiers.move(idx, last_idx)


def configure_through_bangs_modifier(
    obj,
    *,
    hair_obj,
    hair_collection=None,
    pivot_obj,
    camera_obj=None,
    enabled: bool = True,
    opacity: float = 0.48,
    surface_offset_m: float = 0.0015,
    max_hair_depth_m: float = 0.14,
    fade_start_deg: float = 45.0,
    fade_end_deg: float = 78.0,
):
    """Attach or update ``Angelo_ThroughBangs_GN`` on ``obj`` and position it last in the stack."""
    ng = get_or_build_through_bangs_node_group()
    mod = obj.modifiers.get(THROUGH_BANGS_MOD_NAME)
    if mod is None or mod.type != "NODES":
        if mod is not None:
            obj.modifiers.remove(mod)
        mod = obj.modifiers.new(THROUGH_BANGS_MOD_NAME, "NODES")
    mod.node_group = ng
    sids = socket_id_map(ng)

    c_hi = math.cos(math.radians(float(min(fade_start_deg, fade_end_deg - 1.0))))
    c_lo = math.cos(math.radians(float(max(fade_end_deg, fade_start_deg + 1.0))))

    set_gn_input(mod, sids["Enabled"], bool(enabled))
    set_gn_input(mod, sids["Hair"], hair_obj)
    if "Hair Collection" in sids:
        set_gn_input(mod, sids["Hair Collection"], hair_collection)
    set_gn_input(mod, sids["Head Pivot"], pivot_obj)
    set_gn_input(mod, sids["Use Active Camera"], camera_obj is None)
    set_gn_input(mod, sids["Camera"], camera_obj)
    set_gn_input(mod, sids["Opacity"], float(max(0.0, min(1.0, opacity))))
    set_gn_input(mod, sids["Surface Offset (m)"], float(max(0.0, min(0.02, surface_offset_m))))
    set_gn_input(mod, sids["Max Hair Depth (m)"], float(max(0.01, min(0.50, max_hair_depth_m))))
    set_gn_input(mod, sids["Profile Fade Start Cos"], float(c_hi))
    set_gn_input(mod, sids["Profile Fade End Cos"], float(c_lo))

    mod.show_viewport = True
    mod.show_render = True
    keep_through_bangs_modifier_last(obj)
    return mod


def patch_through_bangs_modifier_inputs(obj, updates: dict) -> bool:
    """Patch only the specified socket inputs on ``Angelo_ThroughBangs_GN`` (preserving drivers/keyframes on others)."""
    mod = obj.modifiers.get(THROUGH_BANGS_MOD_NAME) if getattr(obj, "modifiers", None) else None
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return False
    sids = socket_id_map(mod.node_group)
    for key, val in updates.items():
        if key in sids:
            set_gn_input(mod, sids[key], val)
    keep_through_bangs_modifier_last(obj)
    obj.update_tag()
    if getattr(obj, "data", None) is not None:
        obj.data.update_tag()
    return True


def read_live_through_bangs_state(obj) -> dict | None:
    """Read live modifier parameters from ``Angelo_ThroughBangs_GN`` on ``obj``."""
    if obj is None or getattr(obj, "type", None) != "MESH":
        return None
    mod = obj.modifiers.get(THROUGH_BANGS_MOD_NAME)
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return None
    sids = socket_id_map(mod.node_group)
    if "Enabled" not in sids or "Opacity" not in sids:
        return None
    hair_obj = get_gn_input(mod, sids["Hair"], None) if "Hair" in sids else None
    hair_col = get_gn_input(mod, sids["Hair Collection"], None) if "Hair Collection" in sids else None
    piv_obj = get_gn_input(mod, sids["Head Pivot"], None) if "Head Pivot" in sids else None
    cam_obj = get_gn_input(mod, sids["Camera"], None) if "Camera" in sids else None
    use_act = bool(get_gn_input(mod, sids["Use Active Camera"], True)) if "Use Active Camera" in sids else True
    c_hi = float(get_gn_input(mod, sids["Profile Fade Start Cos"], math.cos(math.radians(45.0))))
    c_lo = float(get_gn_input(mod, sids["Profile Fade End Cos"], math.cos(math.radians(78.0))))
    return {
        "enabled": bool(get_gn_input(mod, sids["Enabled"], True)),
        "hair_object": hair_obj.name if hair_obj is not None else None,
        "hair_collection": hair_col.name if hair_col is not None else None,
        "pivot_object": piv_obj.name if piv_obj is not None else None,
        "use_active_camera": use_act,
        "camera_object": cam_obj.name if cam_obj is not None else None,
        "opacity": float(get_gn_input(mod, sids["Opacity"], 0.48)),
        "surface_offset_m": float(get_gn_input(mod, sids["Surface Offset (m)"], 0.0015)),
        "surface_offset_mm": round(float(get_gn_input(mod, sids["Surface Offset (m)"], 0.0015)) * 1000.0, 3),
        "max_hair_depth_m": float(get_gn_input(mod, sids["Max Hair Depth (m)"], 0.14)),
        "fade_start_deg": round(math.degrees(math.acos(max(-1.0, min(1.0, c_hi)))), 2),
        "fade_end_deg": round(math.degrees(math.acos(max(-1.0, min(1.0, c_lo)))), 2),
    }
