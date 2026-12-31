# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 Geometry Nodes builder, strict security policy & live modifier helpers for Camera Flatten."""

from __future__ import annotations

from ...engine_asset_ops import get_gn_input, set_gn_input
from ...refusal_codes import RefusalError
from .camera_flatten_math import (
    CAMERA_FLATTEN_GN_VERSION,
    CAMERA_FLATTEN_GN_VER_PROP,
    CAMERA_FLATTEN_MASK_VG,
    CAMERA_FLATTEN_MOD_NAME,
    CAMERA_FLATTEN_NG_NAME,
    FLATTEN_MAX_SAFE,
)

# Exact non-amplifying node allowlist for verified Angelo_CameraFlatten_GN trees (zero geometry generators/amplifiers!).
CAMERA_FLATTEN_ALLOWED_NODES = frozenset({
    "NodeGroupInput",
    "NodeGroupOutput",
    "NodeReroute",
    "GeometryNodeCaptureAttribute",
    "GeometryNodeInputNormal",
    "GeometryNodeInputPosition",
    "GeometryNodeInputNamedAttribute",
    "GeometryNodeInputActiveCamera",
    "GeometryNodeCameraInfo",
    "GeometryNodeSelfObject",
    "GeometryNodeObjectInfo",
    "GeometryNodeSwitch",
    "GeometryNodeSetPosition",
    "GeometryNodeSetMeshNormal",
    "FunctionNodeRotateVector",
    "FunctionNodeInvertMatrix",
    "FunctionNodeTransformPoint",
    "FunctionNodeBooleanMath",
    "ShaderNodeMath",
    "ShaderNodeVectorMath",
    "ShaderNodeClamp",
    "ShaderNodeSeparateXYZ",
})

_MAX_CAMERA_FLATTEN_NODES = 72


def _ptr(obj):
    return obj.as_pointer() if hasattr(obj, "as_pointer") else id(obj)


def _socket_links(sock, tree, *, outgoing: bool = False):
    sp = _ptr(sock)
    links = getattr(tree, "links", ()) or ()
    out = []
    for lk in links:
        if not getattr(lk, "is_valid", True) or getattr(lk, "is_muted", False):
            continue
        target = getattr(lk, "from_socket" if outgoing else "to_socket", None)
        if target is not None and _ptr(target) == sp:
            out.append(lk)
    return out


def _find_socket(sockets, name: str):
    for s in sockets or ():
        if getattr(s, "name", "") == name:
            return s
    return None


def _is_valid_camera_switch(node, tree) -> bool:
    """True iff ``node`` is ``GeometryNodeSwitch(OBJECT, Use Active Camera, Camera, ActiveCamera)``."""
    if str(getattr(node, "bl_idname", "")) != "GeometryNodeSwitch":
        return False
    if str(getattr(node, "input_type", "")) != "OBJECT":
        return False
    sw_in = _find_socket(getattr(node, "inputs", ()), "Switch")
    fl_in = _find_socket(getattr(node, "inputs", ()), "False")
    tr_in = _find_socket(getattr(node, "inputs", ()), "True")
    if sw_in is None or fl_in is None or tr_in is None:
        return False
    sw_lks = _socket_links(sw_in, tree)
    fl_lks = _socket_links(fl_in, tree)
    tr_lks = _socket_links(tr_in, tree)
    if len(sw_lks) != 1 or len(fl_lks) != 1 or len(tr_lks) != 1:
        return False
    if getattr(sw_lks[0].from_node, "bl_idname", "") != "NodeGroupInput" or getattr(sw_lks[0].from_socket, "name", "") != "Use Active Camera":
        return False
    if getattr(fl_lks[0].from_node, "bl_idname", "") != "NodeGroupInput" or getattr(fl_lks[0].from_socket, "name", "") != "Camera":
        return False
    if getattr(tr_lks[0].from_node, "bl_idname", "") != "GeometryNodeInputActiveCamera":
        return False
    return True


def verify_camera_flatten_tree_policy(tree, manifest) -> tuple[bool, str]:
    """Fail-closed structural & security policy for ``source == 'camera_flatten'`` live GN trees.

    Blocks spoofed manifests that try to pull external geometry via ``GeometryNodeObjectInfo.Geometry``
    or embed geometry-amplifying nodes (``SubdivisionSurface``, ``DuplicateElements``, primitives, etc.).
    """
    if not manifest or manifest.get("source") != "camera_flatten":
        return False, "invalid_camera_flatten_manifest"
    nodes = list(getattr(tree, "nodes", ()) or ())
    if not nodes or len(nodes) > _MAX_CAMERA_FLATTEN_NODES:
        return False, "camera_flatten_node_count_exceeded"

    oi_count = 0
    for node in nodes:
        kind = str(getattr(node, "bl_idname", "") or "")
        if getattr(node, "node_tree", None) is not None:
            return False, "denied_node:nested_node_group"
        if kind not in CAMERA_FLATTEN_ALLOWED_NODES:
            return False, f"denied_node:{kind}"
        if kind == "GeometryNodeObjectInfo":
            oi_count += 1
            # 1. Geometry output MUST NEVER be linked (transform-only read!)
            geo_out = _find_socket(getattr(node, "outputs", ()), "Geometry")
            if geo_out is not None and (getattr(geo_out, "is_linked", False) or _socket_links(geo_out, tree, outgoing=True)):
                return False, "denied_camera_flatten_object_info_geometry"
            # 2. Object input must have NO hardcoded default object & come ONLY from Pivot, SelfObject, or ActiveCam switch
            obj_in = _find_socket(getattr(node, "inputs", ()), "Object")
            if obj_in is None:
                return False, "denied_camera_flatten_object_info_socket"
            if getattr(obj_in, "default_value", None) is not None:
                return False, "denied_camera_flatten_hardcoded_object"
            lks = _socket_links(obj_in, tree)
            if len(lks) != 1:
                return False, "denied_camera_flatten_object_info_unlinked"
            src_node = lks[0].from_node
            src_kind = str(getattr(src_node, "bl_idname", "") or "")
            src_sock = str(getattr(lks[0].from_socket, "name", "") or "")
            ok_pivot = (src_kind == "NodeGroupInput" and src_sock == "Pivot")
            ok_self = (src_kind == "GeometryNodeSelfObject")
            ok_cam = _is_valid_camera_switch(src_node, tree)
            if not (ok_pivot or ok_self or ok_cam):
                return False, f"denied_camera_flatten_object_source:{src_kind}:{src_sock}"

    if oi_count > 3:
        return False, "denied_node:GeometryNodeObjectInfo"
    return True, "ok"


def verify_camera_flatten_modifier_inputs(tree, modifier, iface_sockets_fn, sock_id_fn, is_attr_fn, read_val_fn):
    """Verify modifier-level object sockets on ``Angelo_CameraFlatten_GN`` are non-attribute-driven and well-typed."""
    for item in iface_sockets_fn(tree):
        if getattr(item, "in_out", "") != "INPUT":
            continue
        nm = str(getattr(item, "name", ""))
        if nm not in ("Pivot", "Camera"):
            continue
        sid = sock_id_fn(item)
        if is_attr_fn(modifier, sid):
            raise RefusalError(f"Camera Flatten '{nm}' socket cannot be attribute-driven", code="UNSUPPORTED")
        val = read_val_fn(modifier, sid, getattr(item, "default_value", None))
        if nm == "Camera" and val is not None and getattr(val, "type", None) != "CAMERA":
            raise RefusalError("Camera Flatten 'Camera' socket must reference a CAMERA object", code="UNSUPPORTED")


def socket_id_map(ng) -> dict[str, str]:
    out = {}
    for item in ng.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and getattr(item, "in_out", "") == "INPUT":
            out[item.name] = item.identifier
    return out


def get_or_build_camera_flatten_node_group():
    """Return the shared, structurally verified ``Angelo_CameraFlatten_GN`` Blender 5.3 Geometry Nodes group."""
    import bpy
    from ...v330_live_gn_registry import stamp_verified_tree, verify_tree_manifest

    existing = bpy.data.node_groups.get(CAMERA_FLATTEN_NG_NAME)
    if existing is not None and existing.bl_idname == "GeometryNodeTree":
        ok, manifest, _ = verify_tree_manifest(existing)
        ver = int(existing.get(CAMERA_FLATTEN_GN_VER_PROP, 0))
        if ok and manifest and manifest.get("source") == "camera_flatten" and ver >= CAMERA_FLATTEN_GN_VERSION:
            return existing
        existing.name = f"{CAMERA_FLATTEN_NG_NAME}_legacy"

    ng = bpy.data.node_groups.new(CAMERA_FLATTEN_NG_NAME, "GeometryNodeTree")
    if hasattr(ng, "is_modifier"):
        ng.is_modifier = True

    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    s_en = ng.interface.new_socket("Enabled", in_out="INPUT", socket_type="NodeSocketBool")
    s_en.default_value = True

    ng.interface.new_socket("Pivot", in_out="INPUT", socket_type="NodeSocketObject")

    s_use_act = ng.interface.new_socket("Use Active Camera", in_out="INPUT", socket_type="NodeSocketBool")
    s_use_act.default_value = True

    ng.interface.new_socket("Camera", in_out="INPUT", socket_type="NodeSocketObject")

    s_auto = ng.interface.new_socket("Auto FOV", in_out="INPUT", socket_type="NodeSocketBool")
    s_auto.default_value = True

    s_tgt = ng.interface.new_socket("Target Focal (mm)", in_out="INPUT", socket_type="NodeSocketFloat")
    s_tgt.default_value = 85.0
    s_tgt.min_value = 35.0
    s_tgt.max_value = 300.0

    s_man = ng.interface.new_socket("Manual Flatten", in_out="INPUT", socket_type="NodeSocketFloat")
    s_man.default_value = 0.80
    s_man.min_value = 0.0
    s_man.max_value = FLATTEN_MAX_SAFE

    s_str = ng.interface.new_socket("Strength", in_out="INPUT", socket_type="NodeSocketFloat")
    s_str.default_value = 1.0
    s_str.min_value = 0.0
    s_str.max_value = 2.0

    s_rad = ng.interface.new_socket("Radial To Camera", in_out="INPUT", socket_type="NodeSocketBool")
    s_rad.default_value = False

    s_mask = ng.interface.new_socket("Mask Attribute", in_out="INPUT", socket_type="NodeSocketString")
    s_mask.default_value = CAMERA_FLATTEN_MASK_VG

    s_pnorm = ng.interface.new_socket("Preserve Normals", in_out="INPUT", socket_type="NodeSocketBool")
    s_pnorm.default_value = True

    s_dfall = ng.interface.new_socket("Distance Falloff (m)", in_out="INPUT", socket_type="NodeSocketFloat")
    s_dfall.default_value = 0.0
    s_dfall.min_value = 0.0
    s_dfall.max_value = 50.0

    n, l = ng.nodes, ng.links
    gin = n.new("NodeGroupInput")
    gin.location = (-1500, 0)
    gout = n.new("NodeGroupOutput")
    gout.location = (1550, 0)

    # 1. Active Camera vs Pinned Camera
    act_cam = n.new("GeometryNodeInputActiveCamera")
    act_cam.location = (-1320, -200)
    sw_cam = n.new("GeometryNodeSwitch")
    sw_cam.input_type = "OBJECT"
    sw_cam.location = (-1100, -200)
    l.new(gin.outputs["Use Active Camera"], sw_cam.inputs["Switch"])
    l.new(gin.outputs["Camera"], sw_cam.inputs["False"])
    l.new(act_cam.outputs["Active Camera"], sw_cam.inputs["True"])

    oi_cam = n.new("GeometryNodeObjectInfo")
    oi_cam.transform_space = "ORIGINAL"
    oi_cam.location = (-860, -80)
    l.new(sw_cam.outputs["Output"], oi_cam.inputs["Object"])

    cam_info = n.new("GeometryNodeCameraInfo")
    cam_info.location = (-860, -340)
    l.new(sw_cam.outputs["Output"], cam_info.inputs["Camera"])

    # 2. Pivot Object Info + Missing/Deleted Pivot Safety Gate (Scale length == 0 when Pivot is None/deleted!)
    oi_piv = n.new("GeometryNodeObjectInfo")
    oi_piv.transform_space = "ORIGINAL"
    oi_piv.location = (-860, 140)
    l.new(gin.outputs["Pivot"], oi_piv.inputs["Object"])

    piv_scale_len = n.new("ShaderNodeVectorMath")
    piv_scale_len.operation = "LENGTH"
    piv_scale_len.location = (-640, 260)
    l.new(oi_piv.outputs["Scale"], piv_scale_len.inputs[0])

    has_piv = n.new("ShaderNodeMath")
    has_piv.operation = "GREATER_THAN"
    has_piv.location = (-440, 260)
    l.new(piv_scale_len.outputs["Value"], has_piv.inputs[0])
    has_piv.inputs[1].default_value = 1e-4

    # 3. Camera-presence gate (0.0 when no active camera exists)
    has_persp = n.new("ShaderNodeMath")
    has_persp.operation = "GREATER_THAN"
    has_persp.location = (-600, -520)
    l.new(cam_info.outputs["Focal Length"], has_persp.inputs[0])
    has_persp.inputs[1].default_value = 1e-4

    has_ortho = n.new("ShaderNodeMath")
    has_ortho.operation = "GREATER_THAN"
    has_ortho.location = (-600, -680)
    l.new(cam_info.outputs["Orthographic Scale"], has_ortho.inputs[0])
    has_ortho.inputs[1].default_value = 1e-4

    has_cam = n.new("ShaderNodeMath")
    has_cam.operation = "MAXIMUM"
    has_cam.location = (-400, -600)
    l.new(has_persp.outputs["Value"], has_cam.inputs[0])
    l.new(has_ortho.outputs["Value"], has_cam.inputs[1])

    # 4. Pivot-to-camera vector & distance (shared by TO_CAMERA axis and optional distance falloff)
    rot_fwd = n.new("FunctionNodeRotateVector")
    rot_fwd.inputs["Vector"].default_value = (0.0, 0.0, -1.0)
    rot_fwd.location = (-600, -60)
    l.new(oi_cam.outputs["Rotation"], rot_fwd.inputs["Rotation"])

    cam_fwd = n.new("ShaderNodeVectorMath")
    cam_fwd.operation = "NORMALIZE"
    cam_fwd.location = (-400, -60)
    l.new(rot_fwd.outputs["Vector"], cam_fwd.inputs[0])

    to_piv = n.new("ShaderNodeVectorMath")
    to_piv.operation = "SUBTRACT"
    to_piv.location = (-600, 100)
    l.new(oi_piv.outputs["Location"], to_piv.inputs[0])
    l.new(oi_cam.outputs["Location"], to_piv.inputs[1])

    to_piv_len = n.new("ShaderNodeVectorMath")
    to_piv_len.operation = "LENGTH"
    to_piv_len.location = (-400, 140)
    l.new(to_piv.outputs["Vector"], to_piv_len.inputs[0])

    to_piv_ok = n.new("ShaderNodeMath")
    to_piv_ok.operation = "GREATER_THAN"
    to_piv_ok.location = (-200, 180)
    l.new(to_piv_len.outputs["Value"], to_piv_ok.inputs[0])
    to_piv_ok.inputs[1].default_value = 1e-5

    to_piv_n = n.new("ShaderNodeVectorMath")
    to_piv_n.operation = "NORMALIZE"
    to_piv_n.location = (-400, 40)
    l.new(to_piv.outputs["Vector"], to_piv_n.inputs[0])

    sw_rad_safe = n.new("GeometryNodeSwitch")
    sw_rad_safe.input_type = "VECTOR"
    sw_rad_safe.location = (0, 80)
    l.new(to_piv_ok.outputs["Value"], sw_rad_safe.inputs["Switch"])
    l.new(cam_fwd.outputs["Vector"], sw_rad_safe.inputs["False"])
    l.new(to_piv_n.outputs["Vector"], sw_rad_safe.inputs["True"])

    axis_w = n.new("GeometryNodeSwitch")
    axis_w.input_type = "VECTOR"
    axis_w.location = (180, 40)
    l.new(gin.outputs["Radial To Camera"], axis_w.inputs["Switch"])
    l.new(cam_fwd.outputs["Vector"], axis_w.inputs["False"])
    l.new(sw_rad_safe.outputs["Output"], axis_w.inputs["True"])

    # 5. Unified long-edge Auto-FOV: k_auto = clamp(1 - (Focal * 36 / max(Sensor.x, Sensor.y)) / TargetFocal, 0, 0.95)
    #    Gated off for Is Orthographic OR Is Panoramic; optional smooth distance falloff when Distance Falloff (m) > 0.
    sep_sensor = n.new("ShaderNodeSeparateXYZ")
    sep_sensor.location = (-600, -340)
    l.new(cam_info.outputs["Sensor"], sep_sensor.inputs["Vector"])

    sensor_long = n.new("ShaderNodeMath")
    sensor_long.operation = "MAXIMUM"
    sensor_long.location = (-400, -340)
    l.new(sep_sensor.outputs["X"], sensor_long.inputs[0])
    l.new(sep_sensor.outputs["Y"], sensor_long.inputs[1])

    sensor_safe = n.new("ShaderNodeMath")
    sensor_safe.operation = "MAXIMUM"
    sensor_safe.location = (-220, -340)
    l.new(sensor_long.outputs["Value"], sensor_safe.inputs[0])
    sensor_safe.inputs[1].default_value = 1e-4

    gate_ratio = n.new("ShaderNodeMath")
    gate_ratio.operation = "DIVIDE"
    gate_ratio.location = (-40, -340)
    gate_ratio.inputs[0].default_value = 36.0
    l.new(sensor_safe.outputs["Value"], gate_ratio.inputs[1])

    f_eq = n.new("ShaderNodeMath")
    f_eq.operation = "MULTIPLY"
    f_eq.location = (120, -340)
    l.new(cam_info.outputs["Focal Length"], f_eq.inputs[0])
    l.new(gate_ratio.outputs["Value"], f_eq.inputs[1])

    tgt_safe = n.new("ShaderNodeMath")
    tgt_safe.operation = "MAXIMUM"
    tgt_safe.location = (120, -480)
    l.new(gin.outputs["Target Focal (mm)"], tgt_safe.inputs[0])
    tgt_safe.inputs[1].default_value = 1.0

    f_ratio = n.new("ShaderNodeMath")
    f_ratio.operation = "DIVIDE"
    f_ratio.location = (280, -360)
    l.new(f_eq.outputs["Value"], f_ratio.inputs[0])
    l.new(tgt_safe.outputs["Value"], f_ratio.inputs[1])

    one_minus = n.new("ShaderNodeMath")
    one_minus.operation = "SUBTRACT"
    one_minus.location = (440, -360)
    one_minus.inputs[0].default_value = 1.0
    l.new(f_ratio.outputs["Value"], one_minus.inputs[1])

    clamp_auto = n.new("ShaderNodeClamp")
    clamp_auto.location = (600, -360)
    l.new(one_minus.outputs["Value"], clamp_auto.inputs["Value"])
    clamp_auto.inputs["Min"].default_value = 0.0
    clamp_auto.inputs["Max"].default_value = FLATTEN_MAX_SAFE

    # Optional distance falloff: 1 / (1 + max(0, dist / falloff - 1)^2) when Distance Falloff (m) > 1e-4
    df_on = n.new("ShaderNodeMath")
    df_on.operation = "GREATER_THAN"
    df_on.location = (120, -680)
    l.new(gin.outputs["Distance Falloff (m)"], df_on.inputs[0])
    df_on.inputs[1].default_value = 1e-4

    df_safe = n.new("ShaderNodeMath")
    df_safe.operation = "MAXIMUM"
    df_safe.location = (120, -820)
    l.new(gin.outputs["Distance Falloff (m)"], df_safe.inputs[0])
    df_safe.inputs[1].default_value = 1e-4

    df_div = n.new("ShaderNodeMath")
    df_div.operation = "DIVIDE"
    df_div.location = (280, -780)
    l.new(to_piv_len.outputs["Value"], df_div.inputs[0])
    l.new(df_safe.outputs["Value"], df_div.inputs[1])

    df_sub = n.new("ShaderNodeMath")
    df_sub.operation = "SUBTRACT"
    df_sub.location = (440, -780)
    l.new(df_div.outputs["Value"], df_sub.inputs[0])
    df_sub.inputs[1].default_value = 1.0

    df_ex = n.new("ShaderNodeMath")
    df_ex.operation = "MAXIMUM"
    df_ex.location = (600, -780)
    l.new(df_sub.outputs["Value"], df_ex.inputs[0])
    df_ex.inputs[1].default_value = 0.0

    df_sq = n.new("ShaderNodeMath")
    df_sq.operation = "MULTIPLY"
    df_sq.location = (760, -780)
    l.new(df_ex.outputs["Value"], df_sq.inputs[0])
    l.new(df_ex.outputs["Value"], df_sq.inputs[1])

    df_den = n.new("ShaderNodeMath")
    df_den.operation = "ADD"
    df_den.location = (920, -780)
    df_den.inputs[0].default_value = 1.0
    l.new(df_sq.outputs["Value"], df_den.inputs[1])

    df_att = n.new("ShaderNodeMath")
    df_att.operation = "DIVIDE"
    df_att.location = (1080, -780)
    df_att.inputs[0].default_value = 1.0
    l.new(df_den.outputs["Value"], df_att.inputs[1])

    sw_df = n.new("GeometryNodeSwitch")
    sw_df.input_type = "FLOAT"
    sw_df.location = (760, -600)
    l.new(df_on.outputs["Value"], sw_df.inputs["Switch"])
    sw_df.inputs["False"].default_value = 1.0
    l.new(df_att.outputs["Value"], sw_df.inputs["True"])

    auto_att = n.new("ShaderNodeMath")
    auto_att.operation = "MULTIPLY"
    auto_att.location = (760, -360)
    l.new(clamp_auto.outputs["Result"], auto_att.inputs[0])
    l.new(sw_df.outputs["Output"], auto_att.inputs[1])

    is_non_persp = n.new("FunctionNodeBooleanMath")
    is_non_persp.operation = "OR"
    is_non_persp.location = (600, -200)
    l.new(cam_info.outputs["Is Orthographic"], is_non_persp.inputs[0])
    l.new(cam_info.outputs["Is Panoramic"], is_non_persp.inputs[1])

    sw_ortho = n.new("GeometryNodeSwitch")
    sw_ortho.input_type = "FLOAT"
    sw_ortho.location = (920, -360)
    l.new(is_non_persp.outputs["Boolean"], sw_ortho.inputs["Switch"])
    l.new(auto_att.outputs["Value"], sw_ortho.inputs["False"])
    sw_ortho.inputs["True"].default_value = 0.0

    clamp_man = n.new("ShaderNodeClamp")
    clamp_man.location = (600, -520)
    l.new(gin.outputs["Manual Flatten"], clamp_man.inputs["Value"])
    clamp_man.inputs["Min"].default_value = 0.0
    clamp_man.inputs["Max"].default_value = FLATTEN_MAX_SAFE

    sw_mode = n.new("GeometryNodeSwitch")
    sw_mode.input_type = "FLOAT"
    sw_mode.location = (1080, -420)
    l.new(gin.outputs["Auto FOV"], sw_mode.inputs["Switch"])
    l.new(clamp_man.outputs["Result"], sw_mode.inputs["False"])
    l.new(sw_ortho.outputs["Output"], sw_mode.inputs["True"])

    clamp_str = n.new("ShaderNodeClamp")
    clamp_str.location = (920, -560)
    l.new(gin.outputs["Strength"], clamp_str.inputs["Value"])
    clamp_str.inputs["Min"].default_value = 0.0
    clamp_str.inputs["Max"].default_value = 2.0

    mul_str = n.new("ShaderNodeMath")
    mul_str.operation = "MULTIPLY"
    mul_str.location = (1220, -440)
    l.new(sw_mode.outputs["Output"], mul_str.inputs[0])
    l.new(clamp_str.outputs["Result"], mul_str.inputs[1])

    clamp_k = n.new("ShaderNodeClamp")
    clamp_k.location = (1360, -440)
    l.new(mul_str.outputs["Value"], clamp_k.inputs["Value"])
    clamp_k.inputs["Min"].default_value = 0.0
    clamp_k.inputs["Max"].default_value = FLATTEN_MAX_SAFE

    k_cam = n.new("ShaderNodeMath")
    k_cam.operation = "MULTIPLY"
    k_cam.location = (1500, -480)
    l.new(clamp_k.outputs["Result"], k_cam.inputs[0])
    l.new(has_cam.outputs["Value"], k_cam.inputs[1])

    k_eff = n.new("ShaderNodeMath")
    k_eff.operation = "MULTIPLY"
    k_eff.location = (1640, -480)
    l.new(k_cam.outputs["Value"], k_eff.inputs[0])
    l.new(has_piv.outputs["Value"], k_eff.inputs[1])

    # Early zero-work bypass boolean: Enabled AND (k_eff > 1e-6) -> skips CaptureAttribute/SetMeshNormal when idle!
    k_pos = n.new("ShaderNodeMath")
    k_pos.operation = "GREATER_THAN"
    k_pos.location = (1180, -180)
    l.new(k_eff.outputs["Value"], k_pos.inputs[0])
    k_pos.inputs[1].default_value = 1e-6

    is_active = n.new("FunctionNodeBooleanMath")
    is_active.operation = "AND"
    is_active.location = (1340, -140)
    l.new(gin.outputs["Enabled"], is_active.inputs[0])
    l.new(k_pos.outputs["Value"], is_active.inputs[1])

    # 6. Capture pre-flatten CORNER split normals (preserving smooth/sharp/AngeloAnimeFaceNormals!)
    cap = n.new("GeometryNodeCaptureAttribute")
    cap.domain = "CORNER"
    cap.capture_items.new("VECTOR", "PreFlatNormal")
    cap.location = (-1040, 440)
    in_norm = n.new("GeometryNodeInputNormal")
    in_norm.location = (-1260, 520)
    l.new(gin.outputs["Geometry"], cap.inputs["Geometry"])
    l.new(in_norm.outputs["Normal"], cap.inputs["PreFlatNormal"])

    # 7. Editable Vertex Group / Named Float Mask (fallback to 1.0 if deleted)
    na_mask = n.new("GeometryNodeInputNamedAttribute")
    na_mask.data_type = "FLOAT"
    na_mask.location = (-560, 620)
    l.new(gin.outputs["Mask Attribute"], na_mask.inputs["Name"])

    clamp_mask = n.new("ShaderNodeClamp")
    clamp_mask.location = (-360, 620)
    l.new(na_mask.outputs["Attribute"], clamp_mask.inputs["Value"])
    clamp_mask.inputs["Min"].default_value = 0.0
    clamp_mask.inputs["Max"].default_value = 1.0

    sw_mask = n.new("GeometryNodeSwitch")
    sw_mask.input_type = "FLOAT"
    sw_mask.location = (-160, 620)
    l.new(na_mask.outputs["Exists"], sw_mask.inputs["Switch"])
    sw_mask.inputs["False"].default_value = 1.0
    l.new(clamp_mask.outputs["Result"], sw_mask.inputs["True"])

    # 8. World-space projection & compression + exact inverse back to local space
    self_obj = n.new("GeometryNodeSelfObject")
    self_obj.location = (-860, 380)
    oi_self = n.new("GeometryNodeObjectInfo")
    oi_self.transform_space = "ORIGINAL"
    oi_self.location = (-640, 380)
    l.new(self_obj.outputs["Self Object"], oi_self.inputs["Object"])

    inv_self = n.new("FunctionNodeInvertMatrix")
    inv_self.location = (-400, 380)
    l.new(oi_self.outputs["Transform"], inv_self.inputs[0])

    in_pos = n.new("GeometryNodeInputPosition")
    in_pos.location = (-400, 480)

    pw = n.new("FunctionNodeTransformPoint")
    pw.location = (-160, 420)
    l.new(in_pos.outputs["Position"], pw.inputs[0])
    l.new(oi_self.outputs["Transform"], pw.inputs[1])

    rel = n.new("ShaderNodeVectorMath")
    rel.operation = "SUBTRACT"
    rel.location = (60, 360)
    l.new(pw.outputs[0], rel.inputs[0])
    l.new(oi_piv.outputs["Location"], rel.inputs[1])

    depth = n.new("ShaderNodeVectorMath")
    depth.operation = "DOT_PRODUCT"
    depth.location = (320, 300)
    l.new(rel.outputs["Vector"], depth.inputs[0])
    l.new(axis_w.outputs["Output"], depth.inputs[1])

    k_masked = n.new("ShaderNodeMath")
    k_masked.operation = "MULTIPLY"
    k_masked.location = (320, 500)
    l.new(k_eff.outputs["Value"], k_masked.inputs[0])
    l.new(sw_mask.outputs["Output"], k_masked.inputs[1])

    depth_scaled = n.new("ShaderNodeMath")
    depth_scaled.operation = "MULTIPLY"
    depth_scaled.location = (520, 360)
    l.new(depth.outputs["Value"], depth_scaled.inputs[0])
    l.new(k_masked.outputs["Value"], depth_scaled.inputs[1])

    shift_w = n.new("ShaderNodeVectorMath")
    shift_w.operation = "SCALE"
    shift_w.location = (520, 180)
    l.new(axis_w.outputs["Output"], shift_w.inputs[0])
    l.new(depth_scaled.outputs["Value"], shift_w.inputs["Scale"])

    pw_flat = n.new("ShaderNodeVectorMath")
    pw_flat.operation = "SUBTRACT"
    pw_flat.location = (700, 300)
    l.new(pw.outputs[0], pw_flat.inputs[0])
    l.new(shift_w.outputs["Vector"], pw_flat.inputs[1])

    pl_flat = n.new("FunctionNodeTransformPoint")
    pl_flat.location = (860, 300)
    l.new(pw_flat.outputs[0], pl_flat.inputs[0])
    l.new(inv_self.outputs["Matrix"], pl_flat.inputs[1])

    pl_safe = n.new("GeometryNodeSwitch")
    pl_safe.input_type = "VECTOR"
    pl_safe.location = (1020, 300)
    l.new(inv_self.outputs["Invertible"], pl_safe.inputs["Switch"])
    l.new(in_pos.outputs["Position"], pl_safe.inputs["False"])
    l.new(pl_flat.outputs[0], pl_safe.inputs["True"])

    set_pos = n.new("GeometryNodeSetPosition")
    set_pos.location = (700, 480)
    l.new(cap.outputs["Geometry"], set_pos.inputs["Geometry"])
    l.new(pl_safe.outputs["Output"], set_pos.inputs["Position"])

    set_norm = n.new("GeometryNodeSetMeshNormal")
    set_norm.mode = "FREE"
    set_norm.domain = "CORNER"
    set_norm.location = (880, 480)
    l.new(set_pos.outputs["Geometry"], set_norm.inputs["Mesh"])
    l.new(cap.outputs["PreFlatNormal"], set_norm.inputs["Custom Normal"])

    sw_norm = n.new("GeometryNodeSwitch")
    sw_norm.input_type = "GEOMETRY"
    sw_norm.location = (1080, 480)
    l.new(gin.outputs["Preserve Normals"], sw_norm.inputs["Switch"])
    l.new(set_pos.outputs["Geometry"], sw_norm.inputs["False"])
    l.new(set_norm.outputs["Mesh"], sw_norm.inputs["True"])

    # 9. Zero-allocation active/idle bypass switch
    sw_en = n.new("GeometryNodeSwitch")
    sw_en.input_type = "GEOMETRY"
    sw_en.location = (1340, 160)
    l.new(is_active.outputs["Boolean"], sw_en.inputs["Switch"])
    l.new(gin.outputs["Geometry"], sw_en.inputs["False"])
    l.new(sw_norm.outputs["Output"], sw_en.inputs["True"])
    l.new(sw_en.outputs["Output"], gout.inputs["Geometry"])

    ng[CAMERA_FLATTEN_GN_VER_PROP] = CAMERA_FLATTEN_GN_VERSION
    stamp_verified_tree(ng, source_kind="camera_flatten")
    return ng


def keep_flatten_modifier_last(mesh_obj) -> bool:
    """Pin and move ``Angelo_CameraFlatten_GN`` strictly to the end of ``mesh_obj.modifiers``."""
    if mesh_obj is None or getattr(mesh_obj, "type", None) != "MESH":
        return False
    mod = mesh_obj.modifiers.get(CAMERA_FLATTEN_MOD_NAME)
    if mod is None or mod.type != "NODES":
        return False
    if hasattr(mod, "use_pin_to_last"):
        mod.use_pin_to_last = True
    idx = list(mesh_obj.modifiers).index(mod)
    last = len(mesh_obj.modifiers) - 1
    if idx != last:
        try:
            mesh_obj.modifiers.move(idx, last)
            return True
        except Exception:
            return False
    return True


def configure_flatten_modifier(
    mesh_obj,
    ng,
    sock_ids: dict[str, str],
    *,
    pivot_obj,
    camera_obj,
    use_active_camera: bool,
    enabled: bool,
    flatten_mode: str,
    flatten_amount: float,
    target_focal_mm: float,
    strength: float,
    axis_mode: str,
    mask_vg_name: str,
    preserve_normals: bool,
    distance_falloff_m: float = 0.0,
    preserve_visibility: bool = False,
):
    """Attach (or update in place) ``Angelo_CameraFlatten_GN`` pinned strictly last in ``mesh_obj.modifiers``."""
    mod = mesh_obj.modifiers.get(CAMERA_FLATTEN_MOD_NAME)
    created = False
    if mod is None or mod.type != "NODES":
        if mod is not None:
            mesh_obj.modifiers.remove(mod)
        mod = mesh_obj.modifiers.new(name=CAMERA_FLATTEN_MOD_NAME, type="NODES")
        created = True
    mod.node_group = ng
    if hasattr(mod, "use_pin_to_last"):
        mod.use_pin_to_last = True
    keep_flatten_modifier_last(mesh_obj)

    set_gn_input(mod, sock_ids["Enabled"], bool(enabled))
    set_gn_input(mod, sock_ids["Pivot"], pivot_obj)
    set_gn_input(mod, sock_ids["Use Active Camera"], bool(use_active_camera))
    set_gn_input(mod, sock_ids["Camera"], camera_obj)
    set_gn_input(mod, sock_ids["Auto FOV"], str(flatten_mode).upper() == "AUTO_FOV")
    set_gn_input(mod, sock_ids["Target Focal (mm)"], max(35.0, min(300.0, float(target_focal_mm))))
    set_gn_input(mod, sock_ids["Manual Flatten"], max(0.0, min(FLATTEN_MAX_SAFE, float(flatten_amount))))
    set_gn_input(mod, sock_ids["Strength"], max(0.0, min(2.0, float(strength))))
    set_gn_input(mod, sock_ids["Radial To Camera"], str(axis_mode).upper() == "TO_CAMERA")
    set_gn_input(mod, sock_ids["Mask Attribute"], str(mask_vg_name or CAMERA_FLATTEN_MASK_VG))
    set_gn_input(mod, sock_ids["Preserve Normals"], bool(preserve_normals))
    if "Distance Falloff (m)" in sock_ids:
        set_gn_input(mod, sock_ids["Distance Falloff (m)"], max(0.0, min(50.0, float(distance_falloff_m or 0.0))))

    if created or not preserve_visibility:
        mod.show_viewport = True
        mod.show_render = True
    mesh_obj.update_tag()
    return mod


def find_live_pivot(mesh_obj):
    """Read the live Blender ID pointer from ``Angelo_CameraFlatten_GN``'s ``Pivot`` socket (immune to renames)."""
    if mesh_obj is None or getattr(mesh_obj, "type", None) != "MESH":
        return None
    mod = mesh_obj.modifiers.get(CAMERA_FLATTEN_MOD_NAME)
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return None
    sids = socket_id_map(mod.node_group)
    if "Pivot" not in sids:
        return None
    return get_gn_input(mod, sids["Pivot"], None)


def read_live_modifier_state(mesh_obj, fallback_meta: dict) -> dict:
    """Read live GN modifier sockets as the authoritative source of truth (never clobbering manual modifier tweaks!)."""
    out = dict(fallback_meta or {})
    if mesh_obj is None or getattr(mesh_obj, "type", None) != "MESH":
        return out
    mod = mesh_obj.modifiers.get(CAMERA_FLATTEN_MOD_NAME)
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return out
    sids = socket_id_map(mod.node_group)
    if "Enabled" in sids:
        out["enabled"] = bool(get_gn_input(mod, sids["Enabled"], out.get("enabled", True)))
    if "Use Active Camera" in sids:
        out["use_active_camera"] = bool(get_gn_input(mod, sids["Use Active Camera"], out.get("use_active_camera", True)))
    if "Camera" in sids:
        cam = get_gn_input(mod, sids["Camera"], None)
        out["camera_object"] = cam.name if (cam is not None and not out.get("use_active_camera", True)) else None
    if "Auto FOV" in sids:
        is_auto = bool(get_gn_input(mod, sids["Auto FOV"], str(out.get("flatten_mode", "AUTO_FOV")).upper() == "AUTO_FOV"))
        out["flatten_mode"] = "AUTO_FOV" if is_auto else "MANUAL"
    if "Target Focal (mm)" in sids:
        out["target_focal_mm"] = round(float(get_gn_input(mod, sids["Target Focal (mm)"], out.get("target_focal_mm", 85.0))), 2)
    if "Manual Flatten" in sids:
        out["flatten_amount"] = round(float(get_gn_input(mod, sids["Manual Flatten"], out.get("flatten_amount", 0.80))), 4)
    if "Strength" in sids:
        out["strength"] = round(float(get_gn_input(mod, sids["Strength"], out.get("strength", 1.0))), 4)
    if "Radial To Camera" in sids:
        is_rad = bool(get_gn_input(mod, sids["Radial To Camera"], str(out.get("axis_mode", "CAMERA_Z")).upper() == "TO_CAMERA"))
        out["axis_mode"] = "TO_CAMERA" if is_rad else "CAMERA_Z"
    if "Mask Attribute" in sids:
        ma = str(get_gn_input(mod, sids["Mask Attribute"], out.get("mask_vertex_group", CAMERA_FLATTEN_MASK_VG)) or "").strip()
        if ma:
            out["mask_vertex_group"] = ma
    if "Preserve Normals" in sids:
        out["preserve_normals"] = bool(get_gn_input(mod, sids["Preserve Normals"], out.get("preserve_normals", True)))
    if "Distance Falloff (m)" in sids:
        out["distance_falloff_m"] = round(float(get_gn_input(mod, sids["Distance Falloff (m)"], out.get("distance_falloff_m", 0.0))), 3)
    piv = get_gn_input(mod, sids["Pivot"], None) if "Pivot" in sids else None
    if piv is not None:
        out["pivot_object"] = piv.name
    return out
