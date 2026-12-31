# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deformation-immune Bone-Radial Smooth Normals via Blender 5.3 Geometry Nodes.

Computes silky ellipsoidal shading normals from each vertex's live deformed position relative to
a posed Head-bone origin Empty (``Angelo_BoneRadialNormals_GN``, zero Python handlers), solving
the polygon-crease and DataTransfer seam noise that occurs when anime hair or faces deform under
Armature posing or hair dynamics. Also stores the pure smooth radial normal into the
``angelo_smooth_normal`` CORNER attribute so ``AngeloNPRStylized`` can compute ridge-safe rim lighting.
"""

from __future__ import annotations

import numpy as np

from .engine_asset_ops import get_gn_input, set_gn_input
from .refusal_codes import RefusalError
from .studios.puppet_25d.camera_flatten_nodes import _find_socket, _socket_links, socket_id_map

BONE_NORMALS_MOD_NAME = "Angelo_BoneRadialNormals_GN"
BONE_NORMALS_NG_NAME = "Angelo_BoneRadialNormals_GN"
BONE_NORMALS_ATTR_NAME = "angelo_smooth_normal"
BONE_NORMALS_GN_VER_PROP = "angelo_bone_radial_normals_gn_ver"
BONE_NORMALS_GN_VERSION = 2
BONE_NORMALS_OWNER_UID_PROP = "angelo_bone_normal_owner_uid"
BONE_NORMALS_ROLE_PROP = "angelo_bone_normal_role"
BONE_NORMALS_META_PROP = "angelo_bone_normal_meta"

_HAIR_HINT_WORDS = (
    "hair", "bang", "bangs", "fringe", "ahoge", "lock", "locks", "strand", "strands",
    "ponytail", "twintail", "twintails", "bob", "bun", "braid", "braids", "tress",
    "前髪", "髪", "毛",
)

BONE_NORMALS_ALLOWED_NODES = frozenset({
    "NodeGroupInput",
    "NodeGroupOutput",
    "NodeReroute",
    "GeometryNodeInputPosition",
    "GeometryNodeInputNormal",
    "GeometryNodeInputNamedAttribute",
    "GeometryNodeSelfObject",
    "GeometryNodeObjectInfo",
    "GeometryNodeSwitch",
    "GeometryNodeStoreNamedAttribute",
    "GeometryNodeSetMeshNormal",
    "FunctionNodeInvertMatrix",
    "FunctionNodeTransformPoint",
    "FunctionNodeRotateVector",
    "FunctionNodeInvertRotation",
    "ShaderNodeMath",
    "ShaderNodeVectorMath",
    "ShaderNodeClamp",
    "ShaderNodeMix",
})

_MAX_BONE_NORMALS_NODES = 64

_HEAD_BONE_CANDIDATES = (
    "Head", "head", "HEAD", "J_Bip_C_Head", "mixamorig:Head", "DEF-head", "DEF-spine.006",
    "Bip01_Head", "Bip001 Head", "head_01", "Head_01", "ORG-head", "頭", "頭部",
)


def compute_bone_radial_normals_local(
    points_w: np.ndarray,
    origin_mat_4x4: np.ndarray,
    self_mat_4x4: np.ndarray,
    *,
    radii: tuple[float, float, float] = (1.0, 1.0, 1.0),
    base_normals_local: np.ndarray | None = None,
    mix_factor: float = 1.0,
    mask: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Pure-NumPy mirror of ``Angelo_BoneRadialNormals_GN``.

    Uses exact covariant inverse-transpose normal transport ``n_s = normalize(S^T @ O^{-T} @ (p_o / r^2))``
    so non-uniform scales on either the mesh or the origin Empty produce 0.0 deg angular error.
    Returns ``(blended_normals_local, smooth_rim_normals_local)`` both unit-length ``(N, 3)`` arrays.
    """
    pts = np.asarray(points_w, dtype=np.float64)
    n = len(pts)
    if n == 0:
        empty = np.zeros((0, 3), dtype=np.float64)
        return empty, empty

    om = np.asarray(origin_mat_4x4, dtype=np.float64).reshape(4, 4)
    sm = np.asarray(self_mat_4x4, dtype=np.float64).reshape(4, 4)
    try:
        inv_om = np.linalg.inv(om)
        o_inv_t = np.linalg.inv(om[:3, :3]).T
    except np.linalg.LinAlgError:
        fallback = (
            np.asarray(base_normals_local, dtype=np.float64).copy()
            if base_normals_local is not None
            else np.tile(np.array([[0.0, -1.0, 0.0]], dtype=np.float64), (n, 1))
        )
        return fallback, fallback.copy()

    # Transform deformed world points into Origin's local frame (tracks Head bone pose!)
    pts_h = np.concatenate([pts, np.ones((n, 1), dtype=np.float64)], axis=1)
    p_rel = (pts_h @ inv_om.T)[:, :3]

    r = np.maximum(np.asarray(radii, dtype=np.float64).reshape(1, 3), 1e-3)
    grad = p_rel / (r * r)
    # Covariant normal transport: Origin -> World (O^{-T}) -> Self local (S^T)
    n_world = grad @ o_inv_t.T
    n_self = n_world @ sm[:3, :3]  # (S^T @ n_w^T)^T == n_w @ S
    snorm = np.linalg.norm(n_self, axis=1, keepdims=True)
    default_n = (
        np.asarray(base_normals_local, dtype=np.float64)
        if base_normals_local is not None
        else np.tile(np.array([[0.0, -1.0, 0.0]], dtype=np.float64), (n, 1))
    )
    n_smooth = np.where(snorm > 1e-8, n_self / np.maximum(snorm, 1e-8), default_n)

    mf = float(np.clip(mix_factor, 0.0, 1.0))
    if base_normals_local is None:
        return n_smooth.copy(), n_smooth

    base_n = np.asarray(base_normals_local, dtype=np.float64)
    mask_w = np.ones((n, 1), dtype=np.float64) if mask is None else np.clip(np.asarray(mask, dtype=np.float64).reshape(n, 1), 0.0, 1.0)
    w = mf * mask_w
    blended = base_n * (1.0 - w) + n_smooth * w
    bnorm = np.linalg.norm(blended, axis=1, keepdims=True)
    blended = np.where(bnorm > 1e-8, blended / np.maximum(bnorm, 1e-8), n_smooth)

    rim_n = base_n * (1.0 - mask_w) + n_smooth * mask_w
    rnorm = np.linalg.norm(rim_n, axis=1, keepdims=True)
    rim_n = np.where(rnorm > 1e-8, rim_n / np.maximum(rnorm, 1e-8), n_smooth)
    return blended, rim_n


def verify_bone_radial_tree_policy(tree, manifest) -> tuple[bool, str]:
    """Fail-closed structural & security policy for ``source == 'bone_radial_normals'`` live GN trees.

    Strictly transform-only ObjectInfo reads (``Origin`` & ``SelfObject``), zero geometry links,
    zero amplifying nodes.
    """
    if not manifest or manifest.get("source") != "bone_radial_normals":
        return False, "invalid_bone_radial_manifest"
    nodes = list(getattr(tree, "nodes", ()) or ())
    if not nodes or len(nodes) > _MAX_BONE_NORMALS_NODES:
        return False, "bone_radial_node_count_exceeded"

    oi_count = 0
    for node in nodes:
        kind = str(getattr(node, "bl_idname", "") or "")
        if getattr(node, "node_tree", None) is not None:
            return False, "denied_node:nested_node_group"
        if kind not in BONE_NORMALS_ALLOWED_NODES:
            return False, f"denied_node:{kind}"
        if kind == "GeometryNodeObjectInfo":
            oi_count += 1
            geo_out = _find_socket(getattr(node, "outputs", ()), "Geometry")
            if geo_out is not None and (getattr(geo_out, "is_linked", False) or _socket_links(geo_out, tree, outgoing=True)):
                return False, "denied_bone_radial_object_info_geometry"
            obj_in = _find_socket(getattr(node, "inputs", ()), "Object")
            if obj_in is None:
                return False, "denied_bone_radial_object_info_socket"
            if getattr(obj_in, "default_value", None) is not None:
                return False, "denied_bone_radial_hardcoded_object"
            lks = _socket_links(obj_in, tree)
            if len(lks) != 1:
                return False, "denied_bone_radial_object_info_unlinked"
            src_node = lks[0].from_node
            src_kind = str(getattr(src_node, "bl_idname", "") or "")
            src_sock = str(getattr(lks[0].from_socket, "name", "") or "")
            ok_orig = (src_kind == "NodeGroupInput" and src_sock == "Origin")
            ok_self = (src_kind == "GeometryNodeSelfObject")
            if not (ok_orig or ok_self):
                return False, f"denied_bone_radial_object_source:{src_kind}:{src_sock}"

    if oi_count > 2:
        return False, "denied_node:GeometryNodeObjectInfo"
    if not any(str(getattr(nd, "bl_idname", "") or "") == "GeometryNodeSetMeshNormal" for nd in nodes):
        return False, "missing_bone_radial_set_normal"
    return True, "ok"


def verify_bone_radial_modifier_inputs(tree, modifier, iface_sockets_fn, sock_id_fn, is_attr_fn, read_val_fn):
    """Verify the ``Origin`` object socket on ``Angelo_BoneRadialNormals_GN`` is present and concrete."""
    found_origin = False
    for item in iface_sockets_fn(tree):
        if getattr(item, "in_out", "") != "INPUT":
            continue
        if str(getattr(item, "name", "")) == "Origin":
            found_origin = True
            sid = sock_id_fn(item)
            if is_attr_fn(modifier, sid):
                raise RefusalError("Bone-Radial Normals 'Origin' socket cannot be attribute-driven", code="UNSUPPORTED")
            val = read_val_fn(modifier, sid, getattr(item, "default_value", None))
            if val is not None and not hasattr(val, "matrix_world"):
                raise RefusalError("Bone-Radial Normals 'Origin' must be a concrete Object datablock", code="UNSUPPORTED")
    if not found_origin:
        raise RefusalError("Bone-Radial Normals tree missing required 'Origin' input socket", code="UNSUPPORTED")


def get_or_build_bone_radial_node_group(context=None):
    """Return a validated ``Angelo_BoneRadialNormals_GN`` Blender 5.3 Geometry Nodes tree."""
    import bpy
    from .v330_live_gn_registry import stamp_verified_tree, verify_tree_manifest

    owned = getattr(context, "owned_ids", None) if context is not None else None
    if owned is not None:
        for blk in owned:
            if getattr(blk, "bl_idname", None) == "GeometryNodeTree":
                ok, mf, _ = verify_tree_manifest(blk)
                if ok and mf and mf.get("source") == "bone_radial_normals" and int(blk.get(BONE_NORMALS_GN_VER_PROP, 0)) >= BONE_NORMALS_GN_VERSION:
                    return blk
    else:
        existing = bpy.data.node_groups.get(BONE_NORMALS_NG_NAME)
        if existing is not None and existing.bl_idname == "GeometryNodeTree":
            ok, mf, _ = verify_tree_manifest(existing)
            if ok and mf and mf.get("source") == "bone_radial_normals" and int(existing.get(BONE_NORMALS_GN_VER_PROP, 0)) >= BONE_NORMALS_GN_VERSION:
                return existing
            existing.name = f"{BONE_NORMALS_NG_NAME}_legacy"

    ng = bpy.data.node_groups.new(BONE_NORMALS_NG_NAME, "GeometryNodeTree")
    if context is not None and hasattr(context, "track_id"):
        context.track_id(ng)
    elif owned is not None:
        owned.add(ng)
    if hasattr(ng, "is_modifier"):
        ng.is_modifier = True

    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Origin", in_out="INPUT", socket_type="NodeSocketObject")

    s_rad = ng.interface.new_socket("Radii", in_out="INPUT", socket_type="NodeSocketVector")
    s_rad.default_value = (1.0, 1.0, 1.0)

    s_mix = ng.interface.new_socket("Mix Factor", in_out="INPUT", socket_type="NodeSocketFloat")
    s_mix.default_value = 1.0
    s_mix.min_value = 0.0
    s_mix.max_value = 1.0

    s_mask = ng.interface.new_socket("Mask Attribute", in_out="INPUT", socket_type="NodeSocketString")
    s_mask.default_value = ""

    s_store = ng.interface.new_socket("Store Smooth Rim", in_out="INPUT", socket_type="NodeSocketBool")
    s_store.default_value = True

    n, l = ng.nodes, ng.links
    gin = n.new("NodeGroupInput")
    gin.location = (-1400, 0)
    gout = n.new("NodeGroupOutput")
    gout.location = (1350, 0)

    # 1. Origin ObjectInfo + presence gate (Scale length > 1e-4)
    oi_orig = n.new("GeometryNodeObjectInfo")
    oi_orig.transform_space = "ORIGINAL"
    oi_orig.location = (-1080, 160)
    l.new(gin.outputs["Origin"], oi_orig.inputs["Object"])

    orig_sc = n.new("ShaderNodeVectorMath")
    orig_sc.operation = "LENGTH"
    orig_sc.location = (-840, 320)
    l.new(oi_orig.outputs["Scale"], orig_sc.inputs[0])

    has_orig = n.new("ShaderNodeMath")
    has_orig.operation = "GREATER_THAN"
    has_orig.inputs[1].default_value = 1e-4
    has_orig.location = (-640, 320)
    l.new(orig_sc.outputs["Value"], has_orig.inputs[0])

    inv_orig = n.new("FunctionNodeInvertMatrix")
    inv_orig.location = (-840, 140)
    l.new(oi_orig.outputs["Transform"], inv_orig.inputs[0])

    # 2. Self ObjectInfo -> world position + inverse rotation back to self-local
    self_obj = n.new("GeometryNodeSelfObject")
    self_obj.location = (-1260, -160)
    oi_self = n.new("GeometryNodeObjectInfo")
    oi_self.transform_space = "ORIGINAL"
    oi_self.location = (-1080, -160)
    l.new(self_obj.outputs["Self Object"], oi_self.inputs["Object"])

    inv_self_rot = n.new("FunctionNodeInvertRotation")
    inv_self_rot.location = (-840, -240)
    l.new(oi_self.outputs["Rotation"], inv_self_rot.inputs["Rotation"])

    pos_in = n.new("GeometryNodeInputPosition")
    pos_in.location = (-1080, 420)

    p_world = n.new("FunctionNodeTransformPoint")
    p_world.location = (-840, 420)
    l.new(pos_in.outputs["Position"], p_world.inputs[0])
    l.new(oi_self.outputs["Transform"], p_world.inputs[1])

    # 3. Deformed point in posed Head-bone origin local space -> ellipsoidal normal n_orig
    p_rel = n.new("FunctionNodeTransformPoint")
    p_rel.location = (-600, 180)
    l.new(p_world.outputs[0], p_rel.inputs[0])
    l.new(inv_orig.outputs["Matrix"], p_rel.inputs[1])

    rad_safe = n.new("ShaderNodeVectorMath")
    rad_safe.operation = "MAXIMUM"
    rad_safe.inputs[1].default_value = (1e-3, 1e-3, 1e-3)
    rad_safe.location = (-840, -20)
    l.new(gin.outputs["Radii"], rad_safe.inputs[0])

    rad_sq = n.new("ShaderNodeVectorMath")
    rad_sq.operation = "MULTIPLY"
    rad_sq.location = (-600, -20)
    l.new(rad_safe.outputs["Vector"], rad_sq.inputs[0])
    l.new(rad_safe.outputs["Vector"], rad_sq.inputs[1])

    n_grad = n.new("ShaderNodeVectorMath")
    n_grad.operation = "DIVIDE"
    n_grad.location = (-380, 100)
    l.new(p_rel.outputs[0], n_grad.inputs[0])
    l.new(rad_sq.outputs["Vector"], n_grad.inputs[1])

    # 4. Exact covariant inverse-transpose normal transport:
    #    Origin local -> World: O^{-T} = R_O * diag(1 / s_O)
    #    World -> Self local:   S^T    = diag(s_S) * R_S^T
    n_orig_cov = n.new("ShaderNodeVectorMath")
    n_orig_cov.operation = "DIVIDE"
    n_orig_cov.location = (-180, 100)
    l.new(n_grad.outputs["Vector"], n_orig_cov.inputs[0])
    l.new(oi_orig.outputs["Scale"], n_orig_cov.inputs[1])

    n_world = n.new("FunctionNodeRotateVector")
    n_world.location = (20, 100)
    l.new(n_orig_cov.outputs["Vector"], n_world.inputs["Vector"])
    l.new(oi_orig.outputs["Rotation"], n_world.inputs["Rotation"])

    n_local_rot = n.new("FunctionNodeRotateVector")
    n_local_rot.location = (200, 100)
    l.new(n_world.outputs["Vector"], n_local_rot.inputs["Vector"])
    l.new(inv_self_rot.outputs["Rotation"], n_local_rot.inputs["Rotation"])

    n_local_cov = n.new("ShaderNodeVectorMath")
    n_local_cov.operation = "MULTIPLY"
    n_local_cov.location = (360, 100)
    l.new(n_local_rot.outputs["Vector"], n_local_cov.inputs[0])
    l.new(oi_self.outputs["Scale"], n_local_cov.inputs[1])

    # Guard degenerate zero-length gradient (vertex exactly at ellipsoid center) -> fall back to base Normal
    base_n = n.new("GeometryNodeInputNormal")
    base_n.location = (220, 320)

    n_len = n.new("ShaderNodeVectorMath")
    n_len.operation = "LENGTH"
    n_len.location = (360, 240)
    l.new(n_local_cov.outputs["Vector"], n_len.inputs[0])

    has_grad = n.new("ShaderNodeMath")
    has_grad.operation = "GREATER_THAN"
    has_grad.inputs[1].default_value = 1e-6
    has_grad.location = (520, 240)
    l.new(n_len.outputs["Value"], has_grad.inputs[0])

    n_smooth_norm = n.new("ShaderNodeVectorMath")
    n_smooth_norm.operation = "NORMALIZE"
    n_smooth_norm.location = (520, 100)
    l.new(n_local_cov.outputs["Vector"], n_smooth_norm.inputs[0])

    n_smooth = n.new("GeometryNodeSwitch")
    n_smooth.input_type = "VECTOR"
    n_smooth.location = (680, 160)
    l.new(has_grad.outputs["Value"], n_smooth.inputs["Switch"])
    l.new(base_n.outputs["Normal"], n_smooth.inputs["False"])
    l.new(n_smooth_norm.outputs["Vector"], n_smooth.inputs["True"])

    # 5. Optional vertex group / named float mask (defaults to 1.0 if unset/missing)
    na_mask = n.new("GeometryNodeInputNamedAttribute")
    na_mask.data_type = "FLOAT"
    na_mask.location = (-380, -340)
    l.new(gin.outputs["Mask Attribute"], na_mask.inputs["Name"])

    cl_mask = n.new("ShaderNodeClamp")
    cl_mask.inputs["Min"].default_value = 0.0
    cl_mask.inputs["Max"].default_value = 1.0
    cl_mask.location = (-180, -340)
    l.new(na_mask.outputs["Attribute"], cl_mask.inputs["Value"])

    sw_mask = n.new("GeometryNodeSwitch")
    sw_mask.input_type = "FLOAT"
    sw_mask.inputs["False"].default_value = 1.0
    sw_mask.location = (20, -340)
    l.new(na_mask.outputs["Exists"], sw_mask.inputs["Switch"])
    l.new(cl_mask.outputs["Result"], sw_mask.inputs["True"])

    eff_mix = n.new("ShaderNodeMath")
    eff_mix.operation = "MULTIPLY"
    eff_mix.use_clamp = True
    eff_mix.location = (220, -240)
    l.new(gin.outputs["Mix Factor"], eff_mix.inputs[0])
    l.new(sw_mask.outputs["Output"], eff_mix.inputs[1])

    # 6. Blend base Normal with smooth Bone-Radial normal (for both SetMeshNormal and masked smooth-rim attribute)
    mix_n = n.new("ShaderNodeMix")
    mix_n.data_type = "VECTOR"
    mix_n.clamp_factor = True
    mix_n.location = (840, 220)
    l.new(eff_mix.outputs["Value"], mix_n.inputs["Factor"])
    l.new(base_n.outputs["Normal"], mix_n.inputs["A"])
    l.new(n_smooth.outputs["Output"], mix_n.inputs["B"])

    final_n = n.new("ShaderNodeVectorMath")
    final_n.operation = "NORMALIZE"
    final_n.location = (1000, 220)
    l.new(mix_n.outputs["Result"], final_n.inputs[0])

    mix_rim = n.new("ShaderNodeMix")
    mix_rim.data_type = "VECTOR"
    mix_rim.clamp_factor = True
    mix_rim.location = (840, -100)
    l.new(sw_mask.outputs["Output"], mix_rim.inputs["Factor"])
    l.new(base_n.outputs["Normal"], mix_rim.inputs["A"])
    l.new(n_smooth.outputs["Output"], mix_rim.inputs["B"])

    rim_n = n.new("ShaderNodeVectorMath")
    rim_n.operation = "NORMALIZE"
    rim_n.location = (1000, -100)
    l.new(mix_rim.outputs["Result"], rim_n.inputs[0])

    # 7. Store masked smooth radial normal into CORNER attribute angelo_smooth_normal + SetMeshNormal
    store_rim = n.new("GeometryNodeStoreNamedAttribute")
    store_rim.data_type = "FLOAT_VECTOR"
    store_rim.domain = "CORNER"
    store_rim.inputs["Name"].default_value = BONE_NORMALS_ATTR_NAME
    store_rim.location = (1160, -60)
    l.new(gin.outputs["Geometry"], store_rim.inputs["Geometry"])
    l.new(gin.outputs["Store Smooth Rim"], store_rim.inputs["Selection"])
    l.new(rim_n.outputs["Vector"], store_rim.inputs["Value"])

    set_norm = n.new("GeometryNodeSetMeshNormal")
    set_norm.mode = "FREE"
    set_norm.domain = "CORNER"
    set_norm.location = (1320, 60)
    l.new(store_rim.outputs["Geometry"], set_norm.inputs["Mesh"])
    l.new(final_n.outputs["Vector"], set_norm.inputs["Custom Normal"])

    # Safe bypass when Origin is missing/deleted
    sw_active = n.new("GeometryNodeSwitch")
    sw_active.input_type = "GEOMETRY"
    sw_active.location = (1480, 40)
    gout.location = (1660, 0)
    l.new(has_orig.outputs["Value"], sw_active.inputs["Switch"])
    l.new(gin.outputs["Geometry"], sw_active.inputs["False"])
    l.new(set_norm.outputs["Mesh"], sw_active.inputs["True"])
    l.new(sw_active.outputs["Output"], gout.inputs["Geometry"])

    ng[BONE_NORMALS_GN_VER_PROP] = BONE_NORMALS_GN_VERSION
    stamp_verified_tree(ng, source_kind="bone_radial_normals")
    return ng


def detect_head_armature_and_bone(obj, explicit_armature=None, explicit_bone: str | None = None, *, strict_bone: bool = False):
    """Detect Armature and Head bone for ``obj`` (explicit -> Armature modifier -> parent Armature)."""
    arm = explicit_armature
    if arm is None:
        for mod in getattr(obj, "modifiers", ()):
            if mod.type == "ARMATURE" and mod.object is not None and mod.object.type == "ARMATURE":
                arm = mod.object
                break
    if arm is None and getattr(obj, "parent", None) is not None:
        if obj.parent.type == "ARMATURE":
            arm = obj.parent
        else:
            for mod in getattr(obj.parent, "modifiers", ()):
                if mod.type == "ARMATURE" and mod.object is not None and mod.object.type == "ARMATURE":
                    arm = mod.object
                    break
    if arm is None or arm.data is None:
        if strict_bone and explicit_bone:
            raise RefusalError(
                f"Bone {explicit_bone!r} requested for {obj.name!r}, but no Armature is bound to this mesh",
                code="VALIDATION",
            )
        return None, ""
    if explicit_bone:
        if explicit_bone in arm.data.bones:
            return arm, explicit_bone
        if strict_bone:
            head_like = [b.name for b in arm.data.bones if any(k in b.name.lower() for k in ("head", "neck", "spine", "頭"))]
            sample = head_like[:8] if head_like else [b.name for b in arm.data.bones][:8]
            raise RefusalError(
                f"Bone {explicit_bone!r} not found on Armature {arm.name!r}. Available candidates: {sample}",
                code="VALIDATION",
            )
        return arm, ""
    for cand in _HEAD_BONE_CANDIDATES:
        if cand in arm.data.bones:
            return arm, cand
    for b in arm.data.bones:
        low = b.name.lower()
        if "head" in low or "頭" in b.name:
            return arm, b.name
    return arm, ""


def _is_hair_like_mesh(obj) -> bool:
    if obj is None or getattr(obj, "type", "") != "MESH":
        return False
    if obj.get("angelo_hair_wall") or obj.get("angelo_hair_spec_json") or obj.get("angelo_hair_scalp_ref"):
        return True
    low = str(getattr(obj, "name", "") or "").lower()
    if any(w in low for w in _HAIR_HINT_WORDS):
        return True
    p = getattr(obj, "parent", None)
    if p is not None and (p.get("angelo_hair_spec_json") or any(w in p.name.lower() for w in _HAIR_HINT_WORDS)):
        return True
    return False


def resolve_bone_radial_ellipsoid(
    obj,
    mesh,
    weights=None,
    explicit_center=None,
    explicit_radii=None,
    *,
    armature=None,
    bone_name: str = "",
    scene=None,
):
    """Resolve ellipsoid ``(center_local, radii_local)`` in ``obj`` rest local space.

    For separate hair/bangs meshes without explicit ``center``/``radii``, resolves the character's head
    ellipsoid from ``angelo_hair_scalp_ref``, a sibling head mesh on the same Armature, or the Head bone
    midpoint so normals radiate smoothly outward from the head instead of flipping inside a thin bangs sheet.
    """
    import json
    import bpy
    from mathutils import Vector
    from .action_anime_helpers import fit_ellipsoid
    from .studios.puppet_25d.camera_flatten_ops import _object_rest_matrix_world

    if explicit_center is not None and explicit_radii is not None:
        return fit_ellipsoid(mesh, weights, explicit_center, explicit_radii)

    if explicit_center is None and _is_hair_like_mesh(obj):
        arm, resolved_bone = detect_head_armature_and_bone(obj, explicit_armature=armature, explicit_bone=bone_name or None)
        obj_rest = _object_rest_matrix_world(obj)
        try:
            obj_rest_inv = obj_rest.inverted()
        except ValueError:
            obj_rest_inv = None
        if obj_rest_inv is not None:
            head_cand = None
            scalp_ref = obj.get("angelo_hair_scalp_ref") or (obj.parent.get("angelo_hair_scalp_ref") if obj.parent else None)
            pool = list(scene.objects) if scene is not None else list(bpy.data.objects)
            if isinstance(scalp_ref, str) and scalp_ref:
                c = bpy.data.objects.get(scalp_ref)
                if c is not None and c.type == "MESH" and c != obj:
                    head_cand = c
            if head_cand is None and arm is not None:
                for cand in pool:
                    if cand == obj or cand.type != "MESH" or _is_hair_like_mesh(cand):
                        continue
                    c_arm, _ = detect_head_armature_and_bone(cand)
                    if c_arm != arm:
                        continue
                    if cand.get("angelo_anime_landmarks") or "head" in cand.name.lower() or "face" in cand.name.lower():
                        head_cand = cand
                        break
            if head_cand is not None:
                hc_rest = _object_rest_matrix_world(head_cand)
                raw_lm = head_cand.get("angelo_anime_landmarks")
                hc_local, hr_local = None, None
                if isinstance(raw_lm, str):
                    try:
                        lm = json.loads(raw_lm)
                        hc_local = Vector([float(c) for c in lm["head_center"]])
                        hr_local = [max(float(c) * 1.15, 1e-3) for c in lm.get("head_radii", [0.11, 0.12, 0.13])]
                    except (ValueError, KeyError, TypeError):
                        hc_local = None
                if hc_local is None and head_cand.data is not None and len(head_cand.data.vertices) > 0:
                    c_fit, r_fit = fit_ellipsoid(head_cand.data, None, None, None)
                    hc_local = Vector(c_fit)
                    hr_local = [max(float(v) * 1.15, 1e-3) for v in r_fit]
                if hc_local is not None and hr_local is not None:
                    center_w = hc_rest @ hc_local
                    center_in_obj = obj_rest_inv @ center_w
                    hc_scale = hc_rest.to_scale()
                    obj_scale = obj_rest.to_scale()
                    radii_in_obj = [
                        max(hr_local[i] * abs(hc_scale[i]) / max(abs(obj_scale[i]), 1e-4), 1e-3)
                        for i in range(3)
                    ]
                    return (
                        [float(center_in_obj.x), float(center_in_obj.y), float(center_in_obj.z)],
                        list(explicit_radii) if explicit_radii is not None else radii_in_obj,
                    )
            if arm is not None and resolved_bone and resolved_bone in arm.data.bones:
                b_rest = arm.data.bones[resolved_bone]
                mid_w = arm.matrix_world @ ((b_rest.head_local + b_rest.tail_local) * 0.5)
                center_in_obj = obj_rest_inv @ mid_w
                obj_scale = obj_rest.to_scale()
                b_rad_w = max(float(b_rest.length) * 0.65, 0.08)
                radii_in_obj = [max(b_rad_w / max(abs(obj_scale[i]), 1e-4), 1e-3) for i in range(3)]
                return (
                    [float(center_in_obj.x), float(center_in_obj.y), float(center_in_obj.z)],
                    list(explicit_radii) if explicit_radii is not None else radii_in_obj,
                )

    return fit_ellipsoid(mesh, weights, explicit_center, explicit_radii)


def order_bone_radial_modifier(obj, mod_name: str = BONE_NORMALS_MOD_NAME) -> None:
    """Place ``Angelo_BoneRadialNormals_GN`` after ``ARMATURE`` and before ``SOLIDIFY`` / CameraFlatten / ThroughBangs."""
    mods = getattr(obj, "modifiers", None)
    if not mods or mod_name not in mods:
        return
    # Target index: right before the earliest post-normal modifier (SOLIDIFY outline, CameraFlatten, ThroughBangs)
    # while never moving ahead of an ARMATURE modifier.
    arm_last = -1
    post_first = len(mods) - 1
    for idx, m in enumerate(mods):
        if m.name == mod_name:
            continue
        if m.type == "ARMATURE":
            arm_last = max(arm_last, idx)
        if m.type == "SOLIDIFY" or m.name in ("AnimeOutline", "Angelo_CameraFlatten_GN", "Angelo_ThroughBangs_GN"):
            post_first = min(post_first, idx)
    desired = max(arm_last + 1, min(post_first, len(mods) - 1))
    cur = list(mods).index(mods[mod_name])
    if cur != desired and hasattr(mods, "move"):
        try:
            mods.move(cur, desired)
        except (RuntimeError, ValueError):
            pass


def find_owned_bone_normal_origin(obj, mod_name: str = BONE_NORMALS_MOD_NAME):
    """Return the verified owned origin Empty currently bound on ``obj``'s Bone-Radial modifier, or None."""
    mod = obj.modifiers.get(mod_name) if getattr(obj, "modifiers", None) else None
    if mod is None or mod.type != "NODES" or mod.node_group is None:
        return None
    sids = socket_id_map(mod.node_group)
    if "Origin" not in sids:
        return None
    cand = get_gn_input(mod, sids["Origin"])
    if cand is None or getattr(cand, "type", "") != "EMPTY":
        return None
    owner_uid = str(obj.get(BONE_NORMALS_OWNER_UID_PROP, "") or "")
    cand_uid = str(cand.get(BONE_NORMALS_OWNER_UID_PROP, "") or "")
    if owner_uid and cand_uid and cand_uid != owner_uid:
        return None
    if not cand_uid and cand.get(BONE_NORMALS_ROLE_PROP) != "bone_normal_origin":
        return None
    return cand


def _ensure_bone_normal_owner_uid(obj, scene=None) -> str:
    """Ensure ``obj`` carries a unique Bone-Radial owner UID (detects Shift+D duplicates)."""
    import uuid
    import bpy

    uid = str(obj.get(BONE_NORMALS_OWNER_UID_PROP, "") or "")
    if uid:
        pool = list(scene.objects) if scene is not None else list(bpy.data.objects)
        for other in pool:
            if other == obj or getattr(other, "type", "") != "MESH":
                continue
            if str(other.get(BONE_NORMALS_OWNER_UID_PROP, "") or "") == uid:
                uid = ""
                break
    if not uid:
        uid = uuid.uuid4().hex[:12]
        obj[BONE_NORMALS_OWNER_UID_PROP] = uid
    return uid


def configure_bone_radial_modifier(
    obj,
    *,
    origin_obj,
    radii=(1.0, 1.0, 1.0),
    mix_factor: float = 1.0,
    mask_vg: str = "",
    store_smooth_rim: bool = True,
    mod_name: str = BONE_NORMALS_MOD_NAME,
    context=None,
):
    """Attach or update ``Angelo_BoneRadialNormals_GN`` on ``obj`` in proper modifier stack order."""
    from .studios.puppet_25d.camera_flatten_ops import _object_rest_matrix_world

    ng = get_or_build_bone_radial_node_group(context=context)
    mod = obj.modifiers.get(mod_name)
    if mod is None or mod.type != "NODES":
        if mod is not None:
            obj.modifiers.remove(mod)
        mod = obj.modifiers.new(mod_name, "NODES")
    mod.node_group = ng
    sids = socket_id_map(ng)

    # Convert radii from obj rest local space into origin rest local space so arm.scale vs obj.scale
    # (e.g. FBX 0.01 armature vs 1.0 mesh) stay 100% calibrated.
    obj_sc = _object_rest_matrix_world(obj).to_scale()
    orig_sc = origin_obj.matrix_world.to_scale() if origin_obj is not None else obj_sc
    if origin_obj is not None and getattr(origin_obj, "parent", None) is not None:
        # When origin was just parented before depsgraph update, derive expected world scale from parent
        p_sc = origin_obj.parent.matrix_world.to_scale()
        o_lsc = origin_obj.scale
        orig_sc = (abs(p_sc[0] * o_lsc[0]), abs(p_sc[1] * o_lsc[1]), abs(p_sc[2] * o_lsc[2]))
    rad_in_orig = tuple(
        max(float(radii[i]) * abs(float(obj_sc[i])) / max(abs(float(orig_sc[i])), 1e-4), 1e-3)
        for i in range(3)
    )

    set_gn_input(mod, sids["Origin"], origin_obj)
    set_gn_input(mod, sids["Radii"], rad_in_orig)
    set_gn_input(mod, sids["Mix Factor"], float(max(0.0, min(1.0, mix_factor))))
    set_gn_input(mod, sids["Mask Attribute"], str(mask_vg or ""))
    set_gn_input(mod, sids["Store Smooth Rim"], bool(store_smooth_rim))
    mod.show_viewport = True
    mod.show_render = True
    order_bone_radial_modifier(obj, mod_name)
    return mod


def create_or_update_bone_normal_origin(
    context,
    obj,
    center,
    *,
    armature=None,
    bone_name: str = "",
    origin_offset=(0.0, 0.0, 0.0),
    existing_origin=None,
    collection=None,
    strict_bone: bool = False,
):
    """Create or reuse an owner-verified Empty placed at the head/ellipsoid center, bone-parented to Head if rigged."""
    import bpy
    from mathutils import Matrix, Vector
    from .studios.puppet_25d.camera_flatten_ops import _object_rest_matrix_world

    scene = getattr(context, "scene", None) if context is not None else None
    arm, resolved_bone = detect_head_armature_and_bone(
        obj, explicit_armature=armature, explicit_bone=bone_name or None, strict_bone=strict_bone,
    )
    owner_uid = _ensure_bone_normal_owner_uid(obj, scene=scene)
    off = Vector((float(origin_offset[0]), float(origin_offset[1]), float(origin_offset[2])))
    center_local = Vector((float(center[0]), float(center[1]), float(center[2]))) + off

    is_staged = context is not None and hasattr(context, "track_id")
    can_reuse = (
        existing_origin is not None
        and getattr(existing_origin, "type", "") == "EMPTY"
        and (
            str(existing_origin.get(BONE_NORMALS_OWNER_UID_PROP, "") or "") == owner_uid
            or (is_staged and existing_origin in getattr(context, "owned_ids", ()))
        )
    )
    if can_reuse:
        origin = existing_origin
    else:
        name = f"{obj.name[:44]}_BoneNormalOrigin"
        origin = bpy.data.objects.new(name, None)
        if is_staged:
            context.track_id(origin)
        origin.empty_display_type = "SPHERE"
        origin.empty_display_size = 0.05
        origin.hide_viewport = True
        origin.hide_render = True
        if is_staged and hasattr(context, "add_object"):
            context.add_object(origin)
        elif collection is not None:
            collection.objects.link(origin)
        elif getattr(obj, "users_collection", None):
            obj.users_collection[0].objects.link(origin)
        elif scene is not None:
            scene.collection.objects.link(origin)

    origin[BONE_NORMALS_OWNER_UID_PROP] = owner_uid
    origin[BONE_NORMALS_ROLE_PROP] = "bone_normal_origin"

    obj_rest = _object_rest_matrix_world(obj)
    if arm is not None and resolved_bone and resolved_bone in arm.data.bones:
        b_rest = arm.data.bones[resolved_bone]
        # Compute center_world in rest space and align Origin's axes with obj's rest X/Y/Z inside Head bone frame
        world_pt = obj_rest @ center_local
        bone_tail_offset = Matrix.Identity(4) if getattr(b_rest, "use_relative_parent", False) else Matrix.Translation((0.0, float(b_rest.length), 0.0))
        bone_rest_w = arm.matrix_world @ b_rest.matrix_local @ bone_tail_offset
        bone_rest_rot = bone_rest_w.to_3x3().normalized()
        obj_rest_rot = obj_rest.to_3x3().normalized()
        local_rot = (bone_rest_rot.inverted() @ obj_rest_rot).to_euler("XYZ")
        origin.parent = arm
        origin.parent_type = "BONE"
        origin.parent_bone = resolved_bone
        origin.matrix_parent_inverse = Matrix.Identity(4)
        local_in_bone = bone_rest_w.inverted() @ world_pt
        origin.location = tuple(local_in_bone)
        origin.rotation_mode = "XYZ"
        origin.rotation_euler = local_rot
        origin.scale = (1.0, 1.0, 1.0)
    else:
        origin.parent = obj
        origin.parent_type = "OBJECT"
        origin.matrix_parent_inverse = Matrix.Identity(4)
        origin.location = tuple(center_local)
        origin.rotation_mode = "XYZ"
        origin.rotation_euler = (0.0, 0.0, 0.0)
        origin.scale = (1.0, 1.0, 1.0)

    return origin, (arm.name if arm is not None else None), (resolved_bone or None)


def remove_bone_radial_normals(obj, *, mod_name: str = BONE_NORMALS_MOD_NAME) -> bool:
    """Safely remove ``Angelo_BoneRadialNormals_GN`` and purge its verified owned Origin helper."""
    import bpy
    from .studios.puppet_25d.camera_flatten_ops import purge_orphan_datablock

    removed = False
    origin = find_owned_bone_normal_origin(obj, mod_name=mod_name)
    mod = obj.modifiers.get(mod_name) if getattr(obj, "modifiers", None) else None
    ng = mod.node_group if (mod is not None and mod.type == "NODES") else None
    if mod is not None:
        obj.modifiers.remove(mod)
        removed = True
    if origin is not None:
        try:
            bpy.data.objects.remove(origin, do_unlink=True)
        except (RuntimeError, ReferenceError):
            pass
    if ng is not None:
        purge_orphan_datablock(bpy.data.node_groups, ng)
    if BONE_NORMALS_OWNER_UID_PROP in obj:
        del obj[BONE_NORMALS_OWNER_UID_PROP]
    return removed
