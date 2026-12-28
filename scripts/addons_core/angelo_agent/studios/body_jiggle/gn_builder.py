# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 Geometry Nodes local-frame Body Jiggle deformer & bone-parented Empty proxies."""

import numpy as np

try:
    import bpy
    from mathutils import Matrix, Vector
except ImportError:  # Host unit tests outside Blender.
    bpy = None
    Matrix = Vector = None

from ...engine_asset_ops import get_gn_input, set_gn_input
from ...v330_live_gn_registry import stamp_verified_tree, verify_tree_manifest
from .spec import (
    JIGGLE_COLLECTION_SUFFIX,
    JIGGLE_EMPTY_PREFIX,
    JIGGLE_MODIFIER_NAME,
    JIGGLE_NODE_GROUP_NAME,
    JIGGLE_SETUP_UID_PROP,
    REGION_KEYS,
    REGION_SPECS,
)


def _proxy_tag(arm_obj, setup_uid):
    uid_s = str(setup_uid or "").strip()
    if uid_s:
        return uid_s[:8]
    import hashlib
    return hashlib.sha256(str(getattr(arm_obj, "name", "rig")).encode("utf-8")).hexdigest()[:8]


def _ensure_proxy_collection(scene, arm_obj, setup_uid=""):
    tag = _proxy_tag(arm_obj, setup_uid)
    cname = f"{arm_obj.name[:24]}_{tag}{JIGGLE_COLLECTION_SUFFIX}"[:60]
    col = bpy.data.collections.get(cname)
    if col is None:
        col = bpy.data.collections.new(cname)
    if col.name not in scene.collection.children:
        scene.collection.children.link(col)
    return col


def _anchor_rest_matrix_bl(region):
    """Build Blender ``Matrix`` (4x4) for region rest frame (origin=base, cols=X_lat, Y_out, Z_up)."""
    ax_x = region["axis_x_world"]
    ax_y = region["axis_y_world"]
    ax_z = region["axis_z_world"]
    base = region["base_world"]
    return Matrix((
        (float(ax_x[0]), float(ax_y[0]), float(ax_z[0]), float(base[0])),
        (float(ax_x[1]), float(ax_y[1]), float(ax_z[1]), float(base[1])),
        (float(ax_x[2]), float(ax_y[2]), float(ax_z[2]), float(base[2])),
        (0.0, 0.0, 0.0, 1.0),
    ))


def ensure_jiggle_proxies(scene, arm_obj, regions, *, setup_uid="", prev_proxy_map=None):
    """Create/update UID-tagged bone-parented anchor Empty ``A`` and child jiggle Empty ``J`` per enabled region.

    Removes any stale proxies belonging to ``setup_uid`` whose region is now disabled.
    Returns ``(proxies, proxy_map, proxy_names, col.name)``.
    """
    tag = _proxy_tag(arm_obj, setup_uid)
    col = _ensure_proxy_collection(scene, arm_obj, setup_uid=setup_uid)
    arm_mw = arm_obj.matrix_world.copy()
    proxies = {}
    proxy_map = {}
    proxy_names = []
    prev_map = prev_proxy_map or {}

    for rkey in REGION_KEYS:
        reg = regions.get(rkey)
        a_name = f"{JIGGLE_EMPTY_PREFIX}{tag}_{rkey}_A"
        j_name = f"{JIGGLE_EMPTY_PREFIX}{tag}_{rkey}_J"
        if not reg or not reg.get("enabled", False):
            # Clean up disabled region's proxies belonging to this setup
            old_pair = prev_map.get(rkey) or {}
            for cand_name in {a_name, j_name, old_pair.get("anchor"), old_pair.get("jiggle")}:
                if not cand_name:
                    continue
                po = bpy.data.objects.get(cand_name)
                if po is not None and (not setup_uid or po.get(JIGGLE_SETUP_UID_PROP) in (setup_uid, None)):
                    bpy.data.objects.remove(po, do_unlink=True)
            continue

        anc_bone_name = reg.get("anchor_bone") or ""
        emp_a = bpy.data.objects.get(a_name)
        if emp_a is None or (setup_uid and emp_a.get(JIGGLE_SETUP_UID_PROP) not in (setup_uid, None)):
            emp_a = bpy.data.objects.new(a_name, None)
            emp_a.empty_display_type = "PLAIN_AXES"
            emp_a.empty_display_size = 0.02
            emp_a.hide_render = True
        if setup_uid:
            emp_a[JIGGLE_SETUP_UID_PROP] = setup_uid
        if emp_a.name not in col.objects:
            col.objects.link(emp_a)

        emp_j = bpy.data.objects.get(j_name)
        if emp_j is None or (setup_uid and emp_j.get(JIGGLE_SETUP_UID_PROP) not in (setup_uid, None)):
            emp_j = bpy.data.objects.new(j_name, None)
            emp_j.empty_display_type = "SPHERE"
            emp_j.empty_display_size = 0.015
            emp_j.hide_render = True
        if setup_uid:
            emp_j[JIGGLE_SETUP_UID_PROP] = setup_uid
        if emp_j.name not in col.objects:
            col.objects.link(emp_j)

        w_a_rest = _anchor_rest_matrix_bl(reg)
        b_rest = arm_obj.data.bones.get(anc_bone_name) if anc_bone_name else None
        if b_rest is not None:
            emp_a.parent = arm_obj
            emp_a.parent_type = "BONE"
            emp_a.parent_bone = b_rest.name
            emp_a.matrix_parent_inverse = Matrix.Identity(4)
            if getattr(b_rest, "use_relative_parent", False):
                # Relative bone parenting uses (arm_mw @ pb.matrix @ b_rest.matrix_local^-1)
                emp_a.matrix_basis = arm_mw.inverted() @ w_a_rest
            else:
                # Standard Blender BONE parenting originates at bone tail (head + length * +Y_bone)
                b_tail_world = arm_mw @ b_rest.matrix_local @ Matrix.Translation((0.0, float(b_rest.length), 0.0))
                emp_a.matrix_basis = b_tail_world.inverted() @ w_a_rest
        else:
            emp_a.parent = arm_obj
            emp_a.parent_type = "OBJECT"
            emp_a.matrix_parent_inverse = Matrix.Identity(4)
            emp_a.matrix_basis = arm_mw.inverted() @ w_a_rest

        emp_j.parent = emp_a
        emp_j.parent_type = "OBJECT"
        emp_j.matrix_parent_inverse = Matrix.Identity(4)
        emp_j.rotation_mode = "QUATERNION"
        emp_j.location = (0.0, 0.0, 0.0)
        emp_j.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        emp_j.scale = (1.0, 1.0, 1.0)

        proxies[rkey] = {"anchor": emp_a, "jiggle": emp_j}
        proxy_map[rkey] = {"anchor": emp_a.name, "jiggle": emp_j.name}
        proxy_names.extend([emp_a.name, emp_j.name])

    return proxies, proxy_map, proxy_names, col.name


def get_or_build_jiggle_node_group():
    """Return the shared, structurally verified ``Angelo_BodyJiggle_GN`` Geometry Nodes group.

    Node math per region (Object Info transform_space='RELATIVE', connected ONLY to NodeGroupInput):
      M_r = T_J * Invert(T_A)
      d_r = TransformPoint(P, M_r) - P
      d_r *= min(1, DMax_r / max(|d_r|, 1e-9))
      P' = P + Strength * sum_r (NamedAttribute(w_r) * d_r)
    """
    existing = bpy.data.node_groups.get(JIGGLE_NODE_GROUP_NAME)
    if existing is not None and existing.bl_idname == "GeometryNodeTree":
        ok, manifest, _ = verify_tree_manifest(existing)
        if ok and manifest and manifest.get("source") == "body_jiggle":
            return existing
        # Stale or user-modified tree with same name: rebuild fresh with clean name
        existing.name = f"{JIGGLE_NODE_GROUP_NAME}_legacy"

    ng = bpy.data.node_groups.new(JIGGLE_NODE_GROUP_NAME, "GeometryNodeTree")
    if hasattr(ng, "is_modifier"):
        ng.is_modifier = True

    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    s_str = ng.interface.new_socket("Strength", in_out="INPUT", socket_type="NodeSocketFloat")
    s_str.default_value = 1.0
    s_str.min_value = 0.0
    s_str.max_value = 2.0

    for rkey in REGION_KEYS:
        meta = REGION_SPECS[rkey]
        ng.interface.new_socket(meta["anchor_socket"], in_out="INPUT", socket_type="NodeSocketObject")
        ng.interface.new_socket(meta["jiggle_socket"], in_out="INPUT", socket_type="NodeSocketObject")
        sd = ng.interface.new_socket(meta["dmax_socket"], in_out="INPUT", socket_type="NodeSocketFloat")
        sd.default_value = 0.08
        sd.min_value = 0.001
        sd.max_value = 100.0
        if hasattr(sd, "subtype"):
            sd.subtype = "DISTANCE"

    nodes, links = ng.nodes, ng.links
    gin = nodes.new("NodeGroupInput")
    gin.location = (-1000, 0)
    gout = nodes.new("NodeGroupOutput")
    gout.location = (800, 0)
    pos_node = nodes.new("GeometryNodeInputPosition")
    pos_node.location = (-750, 420)

    accum_out = None
    for idx, rkey in enumerate(REGION_KEYS):
        meta = REGION_SPECS[rkey]
        y_off = 320 - idx * 240

        oi_a = nodes.new("GeometryNodeObjectInfo")
        oi_a.transform_space = "RELATIVE"
        oi_a.location = (-750, y_off)
        links.new(gin.outputs[meta["anchor_socket"]], oi_a.inputs["Object"])

        oi_j = nodes.new("GeometryNodeObjectInfo")
        oi_j.transform_space = "RELATIVE"
        oi_j.location = (-750, y_off - 110)
        links.new(gin.outputs[meta["jiggle_socket"]], oi_j.inputs["Object"])

        inv_a = nodes.new("FunctionNodeInvertMatrix")
        inv_a.location = (-520, y_off)
        links.new(oi_a.outputs["Transform"], inv_a.inputs[0])

        mul_m = nodes.new("FunctionNodeMatrixMultiply")
        mul_m.location = (-340, y_off - 50)
        links.new(oi_j.outputs["Transform"], mul_m.inputs[0])
        links.new(inv_a.outputs[0], mul_m.inputs[1])

        xform = nodes.new("FunctionNodeTransformPoint")
        xform.location = (-160, y_off - 50)
        links.new(pos_node.outputs["Position"], xform.inputs[0])
        links.new(mul_m.outputs[0], xform.inputs[1])

        sub = nodes.new("ShaderNodeVectorMath")
        sub.operation = "SUBTRACT"
        sub.location = (20, y_off - 50)
        links.new(xform.outputs[0], sub.inputs[0])
        links.new(pos_node.outputs["Position"], sub.inputs[1])

        # Hard magnitude safety cap: d_r * min(1, DMax_r / max(|d_r|, 1e-9)) (soft tanh limiting runs in solver)
        vlen = nodes.new("ShaderNodeVectorMath")
        vlen.operation = "LENGTH"
        vlen.location = (20, y_off - 160)
        links.new(sub.outputs["Vector"], vlen.inputs[0])

        denom = nodes.new("ShaderNodeMath")
        denom.operation = "MAXIMUM"
        denom.location = (180, y_off - 160)
        links.new(vlen.outputs["Value"], denom.inputs[0])
        denom.inputs[1].default_value = 1e-9

        div = nodes.new("ShaderNodeMath")
        div.operation = "DIVIDE"
        div.location = (340, y_off - 160)
        links.new(gin.outputs[meta["dmax_socket"]], div.inputs[0])
        links.new(denom.outputs["Value"], div.inputs[1])

        min1 = nodes.new("ShaderNodeMath")
        min1.operation = "MINIMUM"
        min1.location = (500, y_off - 160)
        links.new(div.outputs["Value"], min1.inputs[0])
        min1.inputs[1].default_value = 1.0

        clamped = nodes.new("ShaderNodeVectorMath")
        clamped.operation = "SCALE"
        clamped.location = (180, y_off - 50)
        links.new(sub.outputs["Vector"], clamped.inputs[0])
        links.new(min1.outputs["Value"], clamped.inputs["Scale"])

        # Multiply by rest-baked per-vertex Named Attribute weight w_r
        w_attr = nodes.new("GeometryNodeInputNamedAttribute")
        w_attr.data_type = "FLOAT"
        w_attr.inputs["Name"].default_value = meta["attr_name"]
        w_attr.location = (180, y_off + 40)

        weighted = nodes.new("ShaderNodeVectorMath")
        weighted.operation = "SCALE"
        weighted.location = (360, y_off - 20)
        links.new(clamped.outputs["Vector"], weighted.inputs[0])
        links.new(w_attr.outputs["Attribute"], weighted.inputs["Scale"])

        if accum_out is None:
            accum_out = weighted.outputs["Vector"]
        else:
            add_v = nodes.new("ShaderNodeVectorMath")
            add_v.operation = "ADD"
            add_v.location = (520, y_off)
            links.new(accum_out, add_v.inputs[0])
            links.new(weighted.outputs["Vector"], add_v.inputs[1])
            accum_out = add_v.outputs["Vector"]

    scaled_total = nodes.new("ShaderNodeVectorMath")
    scaled_total.operation = "SCALE"
    scaled_total.location = (640, 0)
    links.new(accum_out, scaled_total.inputs[0])
    links.new(gin.outputs["Strength"], scaled_total.inputs["Scale"])

    set_pos = nodes.new("GeometryNodeSetPosition")
    set_pos.location = (640, 180)
    links.new(gin.outputs["Geometry"], set_pos.inputs["Geometry"])
    links.new(scaled_total.outputs["Vector"], set_pos.inputs["Offset"])
    links.new(set_pos.outputs["Geometry"], gout.inputs["Geometry"])

    stamp_verified_tree(ng, source_kind="body_jiggle")
    return ng


def _socket_id_by_name(tree, name):
    for item in tree.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" and item.name == name:
            return item.identifier
    return None


def write_region_weight_attributes(mesh_obj, region_weights):
    """Store rest-pose region weights as POINT float attributes on ``mesh_obj.data``."""
    me = mesh_obj.data
    n_v = len(me.vertices)
    for rkey in REGION_KEYS:
        attr_name = REGION_SPECS[rkey]["attr_name"]
        arr = region_weights.get(rkey)
        if arr is None or len(arr) != n_v:
            arr = np.zeros(n_v, dtype=np.float32)
        else:
            arr = np.asarray(arr, dtype=np.float32)
        attr = me.attributes.get(attr_name)
        if attr is not None and (attr.domain != "POINT" or attr.data_type != "FLOAT"):
            me.attributes.remove(attr)
            attr = None
        if attr is None:
            attr = me.attributes.new(name=attr_name, type="FLOAT", domain="POINT")
        attr.data.foreach_set("value", arr)
    me.update()


def enforce_modifier_order(mesh_obj):
    """Keep modifier stack order: Armature -> Angelo_BodyJiggle -> Flesh -> Subsurf."""
    if mesh_obj is None or getattr(mesh_obj, "type", None) != "MESH":
        return False
    mods = mesh_obj.modifiers
    jiggle_mod = mods.get(JIGGLE_MODIFIER_NAME)
    if jiggle_mod is None:
        return False

    # Desired index: right after the last Armature modifier, and before any post-Armature Flesh / Subsurf.
    arm_indices = [i for i, m in enumerate(mods) if m.type == "ARMATURE"]
    last_arm = max(arm_indices) if arm_indices else -1
    flesh_indices = [i for i, m in enumerate(mods) if m.type == "FLESH" and i > last_arm]
    subsurf_indices = [i for i, m in enumerate(mods) if m.type in ("SUBSURF", "MULTIRES") and i > last_arm]

    after_arm = last_arm + 1
    before_caps = [i for i in (flesh_indices + subsurf_indices)]
    cur_idx = list(mods).index(jiggle_mod)
    target_idx = after_arm
    if before_caps:
        first_post = min(before_caps)
        if cur_idx > first_post:
            target_idx = min(target_idx, first_post)
        elif cur_idx < first_post:
            target_idx = min(target_idx, first_post - 1)
    # Never move ahead of the last Armature modifier
    if last_arm >= 0:
        min_idx = last_arm if cur_idx < last_arm else last_arm + 1
        target_idx = max(min_idx, target_idx)
    target_idx = max(0, min(len(mods) - 1, target_idx))
    if cur_idx != target_idx:
        mods.move(cur_idx, target_idx)
        return True
    return False


def _mesh_world_scale(mesh_obj):
    """Return smallest non-zero absolute world scale component of ``mesh_obj`` (handles 0.01-scale FBX imports)."""
    try:
        sc = mesh_obj.matrix_world.to_scale()
        vals = [abs(float(v)) for v in (sc.x, sc.y, sc.z) if abs(float(v)) > 1e-6]
        return min(vals) if vals else 1.0
    except Exception:
        return 1.0


def attach_jiggle_gn_modifier(mesh_obj, proxies, regions, *, strength=1.0, dmax_by_region=None):
    """Attach/configure the shared ``Angelo_BodyJiggle`` GN modifier on ``mesh_obj`` and enforce stack order."""
    ng = get_or_build_jiggle_node_group()
    mod = mesh_obj.modifiers.get(JIGGLE_MODIFIER_NAME)
    if mod is None or mod.type != "NODES":
        if mod is not None:
            mesh_obj.modifiers.remove(mod)
        mod = mesh_obj.modifiers.new(JIGGLE_MODIFIER_NAME, "NODES")
    mod.node_group = ng

    sid_str = _socket_id_by_name(ng, "Strength")
    if sid_str:
        set_gn_input(mod, sid_str, float(max(0.0, min(2.0, strength))))

    # Convert world-space DMax into mesh local units so 0.01-scale FBX/Maya/Unreal imports never crush jiggle 100x!
    inv_mesh_scale = 1.0 / _mesh_world_scale(mesh_obj)
    dmax_map = dmax_by_region or {}
    for rkey in REGION_KEYS:
        meta = REGION_SPECS[rkey]
        pair = proxies.get(rkey)
        sid_a = _socket_id_by_name(ng, meta["anchor_socket"])
        sid_j = _socket_id_by_name(ng, meta["jiggle_socket"])
        sid_d = _socket_id_by_name(ng, meta["dmax_socket"])
        if pair is not None:
            if sid_a:
                set_gn_input(mod, sid_a, pair["anchor"])
            if sid_j:
                set_gn_input(mod, sid_j, pair["jiggle"])
        else:
            if sid_a:
                set_gn_input(mod, sid_a, None)
            if sid_j:
                set_gn_input(mod, sid_j, None)
        if sid_d:
            reg = regions.get(rkey) or {}
            default_dmax = max(0.015, float(reg.get("radius_mean", 0.06)) * 1.2)
            local_dmax = max(0.001, min(100.0, float(dmax_map.get(rkey, default_dmax)) * inv_mesh_scale))
            set_gn_input(mod, sid_d, local_dmax)

    enforce_modifier_order(mesh_obj)
    mesh_obj.update_tag()
    return mod


def remove_mesh_mode_artifacts(scene, arm_obj, meshes, state=None):
    """Cleanly remove Mesh-mode GN modifiers, weight attributes, UID-matched proxy Empties, collection & mesh Action."""
    for obj in meshes or ():
        if obj is None or getattr(obj, "type", None) != "MESH":
            continue
        mod = obj.modifiers.get(JIGGLE_MODIFIER_NAME)
        if mod is not None:
            obj.modifiers.remove(mod)
        if getattr(obj, "data", None) is not None and obj.data.library is None:
            for rkey in REGION_KEYS:
                aname = REGION_SPECS[rkey]["attr_name"]
                attr = obj.data.attributes.get(aname)
                if attr is not None:
                    obj.data.attributes.remove(attr)
            obj.data.update()
        obj.update_tag()

    # Remove ONLY proxies explicitly owned by this setup_uid (never prefix-match arm_obj.name, which hits Hero_2!).
    st = state or {}
    setup_uid = st.get("setup_uid") or ""
    proxy_names = set(st.get("proxy_objects") or ())
    for pair in (st.get("proxy_map") or {}).values():
        if isinstance(pair, dict):
            if pair.get("anchor"):
                proxy_names.add(pair["anchor"])
            if pair.get("jiggle"):
                proxy_names.add(pair["jiggle"])
    if setup_uid:
        for o in list(bpy.data.objects):
            if o.get(JIGGLE_SETUP_UID_PROP) == setup_uid:
                proxy_names.add(o.name)
    for pname in list(proxy_names):
        po = bpy.data.objects.get(pname)
        if po is not None:
            # Guard against touching another character's proxies if setup_uid doesn't match
            if setup_uid and po.get(JIGGLE_SETUP_UID_PROP) not in (setup_uid, None):
                continue
            bpy.data.objects.remove(po, do_unlink=True)

    # Remove proxy collection if empty
    col_name = st.get("proxy_collection") or ""
    col = bpy.data.collections.get(col_name) if col_name else None
    if col is not None and len(col.objects) == 0:
        if col.name in scene.collection.children:
            scene.collection.children.unlink(col)
        bpy.data.collections.remove(col)

    # Remove dedicated Mesh-mode Action
    act_name = st.get("mesh_action")
    if act_name:
        act = bpy.data.actions.get(act_name)
        if act is not None and act.users <= 1:
            bpy.data.actions.remove(act, do_unlink=True)


def set_gn_strength(meshes, strength):
    """Update ``Strength`` input on all ``Angelo_BodyJiggle`` modifiers cleanly."""
    val = float(max(0.0, min(2.0, strength)))
    for obj in meshes or ():
        if obj is None or getattr(obj, "type", None) != "MESH":
            continue
        mod = obj.modifiers.get(JIGGLE_MODIFIER_NAME)
        if mod is not None and mod.type == "NODES" and mod.node_group is not None:
            sid = _socket_id_by_name(mod.node_group, "Strength")
            if sid:
                set_gn_input(mod, sid, val)
                obj.update_tag()
                _ = get_gn_input(mod, sid)
