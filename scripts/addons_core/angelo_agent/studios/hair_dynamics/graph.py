# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Local Blender 5.3 Hair Dynamics asset importer, verified node-graph builders & child collider push-out."""

import hashlib
from pathlib import Path

import bpy

from ...engine_asset_ops import get_gn_input, set_gn_input
from ...refusal_codes import RefusalError
from .spec import (
    HAIR_CHILD_PUSHOUT_MOD_NAME,
    HAIR_COLLIDER_MOD_NAME,
    HAIR_DYNAMICS_MOD_NAME,
    HAIR_DYNAMICS_NG_TAG,
    HAIR_DYNAMICS_TRACKED_SOCKETS,
    HAIR_WIND_MOD_NAME,
)

_DYNAMICS_BLEND = "geometry_nodes_dynamics_assets.blend"
_ESSENTIALS_BLEND = "geometry_nodes_essentials.blend"

_CHILD_MOD_PREFIXES = ("Angelo_MeshHair_Children", "Angelo_Groom_Children")


def _assets_nodes_dir():
    return (Path(bpy.utils.resource_path("LOCAL")) / "datafiles" / "assets" / "nodes").resolve()


def assets_digest():
    """Return a fast deterministic SHA-256 prefix of the bundled Hair Dynamics asset file."""
    p = _assets_nodes_dir() / _DYNAMICS_BLEND
    if not p.is_file():
        return "missing"
    h = hashlib.sha256()
    with p.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:16]


def _make_all_node_groups_local():
    """Ensure every transitively imported NodeTree has ``library is None`` (portable & catalog-safe)."""
    for _ in range(6):
        changed = False
        for ng in list(bpy.data.node_groups):
            if ng.library is not None:
                ng.make_local(clear_proxy=True, clear_liboverride=True, clear_asset_data=True)
                changed = True
        if not changed:
            break
    for lib in list(bpy.data.libraries):
        if lib.users == 0:
            try:
                bpy.data.libraries.remove(lib)
            except Exception:
                pass


def _find_local_group(name):
    ng = bpy.data.node_groups.get(name)
    if ng is not None and ng.library is None and ng.bl_idname == "GeometryNodeTree":
        return ng
    return None


def load_local_dynamics_assets():
    """Append (or reuse local) Blender 5.3 Hair Dynamics, Collider, Set Effector, Custom Force & Capture Rest Geometry.

    Returns ``dict`` mapping asset name -> local editable ``GeometryNodeTree``.
    """
    nodes_dir = _assets_nodes_dir()
    dyn_path = nodes_dir / _DYNAMICS_BLEND
    ess_path = nodes_dir / _ESSENTIALS_BLEND
    if not dyn_path.is_file() or not ess_path.is_file():
        raise RefusalError(
            f"hair_dynamics_sim: bundled Blender 5.3 dynamics node assets missing at {nodes_dir}",
            code="INTERNAL_ERROR",
        )

    needed_dyn = ["Hair Dynamics", "Collider", "Set Effector", "Custom Force"]
    needed_ess = ["Capture Rest Geometry"]

    for blend_p, names in ((dyn_path, needed_dyn), (ess_path, needed_ess)):
        missing = [n for n in names if _find_local_group(n) is None]
        if missing:
            with bpy.data.libraries.load(str(blend_p), link=False) as (data_from, data_to):
                avail = [n for n in missing if n in data_from.node_groups]
                if len(avail) != len(missing):
                    absent = sorted(set(missing) - set(avail))
                    raise RefusalError(
                        f"hair_dynamics_sim: node group(s) {absent} missing in {blend_p.name}",
                        code="INTERNAL_ERROR",
                    )
                data_to.node_groups = avail
            _make_all_node_groups_local()

    result = {}
    for nm in needed_dyn + needed_ess:
        ng = _find_local_group(nm)
        if ng is None:
            raise RefusalError(f"hair_dynamics_sim: failed to localize node group {nm!r}", code="INTERNAL_ERROR")
        ng[HAIR_DYNAMICS_NG_TAG] = 1
        result[nm] = ng
    return result


def socket_id_map(ng):
    """Map input socket UI name -> first matching Blender 5.3 identifier for ``ng``."""
    out = {}
    for it in getattr(getattr(ng, "interface", None), "items_tree", ()):
        if getattr(it, "item_type", "") == "SOCKET" and getattr(it, "in_out", "") == "INPUT":
            # Preserve first socket when Blender exposes duplicate UI names (e.g. Gravity bool + Gravity vector).
            if it.name not in out:
                out[it.name] = it.identifier
    return out


def set_mod_input(mod, ident, val):
    """Write a Blender 5.3 Geometry Nodes modifier input and tag owner so Simulation Zone caches invalidate."""
    props = getattr(mod, "properties", None)
    inputs = getattr(props, "inputs", None) if props is not None else None
    if inputs is not None and ident in inputs:
        grp = inputs[ident]
        if hasattr(grp, "get"):
            grp["value"] = val
        elif hasattr(grp, "value"):
            grp.value = val
        else:
            set_gn_input(mod, ident, val)
    else:
        set_gn_input(mod, ident, val)
    owner = getattr(mod, "id_data", None)
    if owner is not None and hasattr(owner, "update_tag"):
        owner.update_tag()


def get_mod_input(mod, ident, default=None):
    return get_gn_input(mod, ident, default)


def resolve_physics_mode_value(ng_hair_dyn):
    """Discover the exact integer menu ID for ``Physics (Experimental)`` inside ``Hair Dynamics``."""
    for nd in ng_hair_dyn.nodes:
        if nd.bl_idname == "GeometryNodeMenuSwitch":
            items = list(nd.enum_items)
            for idx, mi in enumerate(items):
                if "Phys" in mi.name:
                    return idx
    return 1


def is_hair_dynamics_modifier(mod):
    if mod is None or getattr(mod, "type", "") != "NODES":
        return False
    ng = getattr(mod, "node_group", None)
    if ng is None:
        return False
    return (
        mod.name == HAIR_DYNAMICS_MOD_NAME
        or ng.get(HAIR_DYNAMICS_NG_TAG) == 1
        or ng.name == "Hair Dynamics"
        or ng.name.startswith("Hair Dynamics.")
    )


def is_child_strand_modifier(mod):
    if mod is None or getattr(mod, "type", "") != "NODES":
        return False
    ng = getattr(mod, "node_group", None)
    if mod.name.startswith(_CHILD_MOD_PREFIXES):
        return True
    if ng is not None and (
        ng.get("angelo_mesh_hair_children_v1") == 1
        or ng.name.startswith(("Angelo_MeshHairChildren_", "Angelo_GroomChildren_"))
        or "Interpolate Hair Curves" in ng.name
        or "Duplicate Hair Curves" in ng.name
    ):
        return True
    return False


def is_verified_hair_dynamics_tree(tree):
    """Verify a local Hair Dynamics / Collider / Wind / Child Push-Out / Capture Rest tree for scene_catalog_graphs."""
    if tree is None or tree.bl_idname != "GeometryNodeTree" or tree.library is not None or not tree.is_editable:
        return False, "local_tree_required"
    if tree.get(HAIR_DYNAMICS_NG_TAG) != 1 and tree.get("angelo_mesh_hair_children_v1") != 1:
        return False, "missing_tag"
    if tree.animation_data is not None:
        return False, "animated_tree"
    if getattr(tree, "is_tool", False) or getattr(tree, "node_tool_idname", ""):
        return False, "tool_tree"
    return True, "ok"


def read_verified_hair_dynamics_metadata(modifier, metadata, work, tree_fields):
    """Structured metadata reader hooked from ``scene_catalog_graphs.read_catalog_geometry``."""
    tree = modifier.node_group
    ok, _reason = is_verified_hair_dynamics_tree(tree)
    if not ok:
        return None
    smap = socket_id_map(tree)
    sock_vals = {}
    work.take(items=len(HAIR_DYNAMICS_TRACKED_SOCKETS) + 4)
    for key, sname, kind in HAIR_DYNAMICS_TRACKED_SOCKETS:
        sid = smap.get(sname)
        if not sid:
            continue
        val = get_mod_input(modifier, sid, None)
        if val is None:
            sock_vals[key] = None
        elif kind == "menu":
            sock_vals[key] = "Physics" if (val == 1 or str(val).startswith("Phys")) else "Animation"
        else:
            if hasattr(val, "to_list"):
                val = list(val.to_list())
            sock_vals[key] = metadata.safe_value(val)
    return {
        "resource": metadata.resource(tree),
        "settings": metadata.settings(tree, tree_fields),
        "socket_values": sock_vals,
        "node_count": len(tree.nodes),
        "link_count": len(tree.links),
        "revision_limitations": [],
        "scope": "ANGELO_HAIR_DYNAMICS_V1",
    }


def build_collider_modifier(obj, ng_collider, ng_set_eff, *, deforming=True, edge_contacts=True,
                            margin_m=0.003, friction=0.25):
    """Attach or update ``Angelo_HairCollider`` (``Collider -> Set Effector``) on ``obj``."""
    mod = obj.modifiers.get(HAIR_COLLIDER_MOD_NAME)
    ng = mod.node_group if (mod is not None and mod.type == "NODES" and mod.node_group is not None
                            and mod.node_group.get(HAIR_DYNAMICS_NG_TAG) == 1) else None
    if ng is None:
        ng = bpy.data.node_groups.new(f"Angelo_HairCol_{obj.name[:32]}", "GeometryNodeTree")
        ng[HAIR_DYNAMICS_NG_TAG] = 1
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        ni = ng.nodes.new("NodeGroupInput")
        no = ng.nodes.new("NodeGroupOutput")
        col = ng.nodes.new("GeometryNodeGroup")
        col.name = "Angelo_ColliderNode"
        col.node_tree = ng_collider
        eff = ng.nodes.new("GeometryNodeGroup")
        eff.name = "Angelo_SetEffectorNode"
        eff.node_tree = ng_set_eff
        ng.links.new(ni.outputs["Geometry"], col.inputs["Geometry"])
        ng.links.new(col.outputs["Geometry"], eff.inputs["Geometry"])
        ng.links.new(col.outputs["Collider"], eff.inputs["Effector"])
        ng.links.new(eff.outputs["Geometry"], no.inputs["Geometry"])

    col_nd = ng.nodes.get("Angelo_ColliderNode")
    eff_nd = ng.nodes.get("Angelo_SetEffectorNode")
    if col_nd is not None:
        col_nd.inputs["Deforming"].default_value = bool(deforming)
        col_nd.inputs["Edge Contacts"].default_value = bool(edge_contacts)
        col_nd.inputs["Margin"].default_value = float(max(0.0, margin_m))
        col_nd.inputs["Friction"].default_value = float(max(0.0, friction))
    if eff_nd is not None:
        eff_nd.inputs["Name"].default_value = obj.name

    if mod is None:
        mod = obj.modifiers.new(HAIR_COLLIDER_MOD_NAME, "NODES")
    mod.node_group = ng
    return mod


def ensure_wind_effector(scene, eff_col, groom_name, wind_vec, ng_custom_force, ng_set_eff):
    """Create, update, or remove a hidden local ``Custom Force -> Set Effector`` wind object in ``eff_col``."""
    w_name = f"Angelo_HairWind_{groom_name[:28]}"
    wx, wy, wz = float(wind_vec[0]), float(wind_vec[1]), float(wind_vec[2])
    mag = (wx * wx + wy * wy + wz * wz) ** 0.5
    existing = eff_col.objects.get(w_name) or bpy.data.objects.get(w_name)
    if mag < 1e-6:
        if existing is not None:
            old_me = existing.data
            old_ngs = [m.node_group for m in existing.modifiers if m.type == "NODES" and m.node_group is not None]
            bpy.data.objects.remove(existing, do_unlink=True)
            if old_me is not None and old_me.users == 0:
                bpy.data.meshes.remove(old_me)
            for g in old_ngs:
                if g.users == 0 and g.name.startswith("Angelo_HairWind_"):
                    bpy.data.node_groups.remove(g)
        return None

    if existing is None:
        me = bpy.data.meshes.new(f"{w_name}_Mesh")
        existing = bpy.data.objects.new(w_name, me)
        existing.hide_viewport = True
        existing.hide_render = True
        existing["angelo_hair_wind_for"] = groom_name
        eff_col.objects.link(existing)
    elif existing.name not in eff_col.objects:
        eff_col.objects.link(existing)

    mod = existing.modifiers.get(HAIR_WIND_MOD_NAME)
    ng = mod.node_group if (mod is not None and mod.type == "NODES" and mod.node_group is not None) else None
    if ng is None:
        ng = bpy.data.node_groups.new(f"{w_name}_NG", "GeometryNodeTree")
        ng[HAIR_DYNAMICS_NG_TAG] = 1
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        ni = ng.nodes.new("NodeGroupInput")
        no = ng.nodes.new("NodeGroupOutput")
        cf = ng.nodes.new("GeometryNodeGroup")
        cf.name = "Angelo_CustomForceNode"
        cf.node_tree = ng_custom_force
        se = ng.nodes.new("GeometryNodeGroup")
        se.name = "Angelo_SetEffectorNode"
        se.node_tree = ng_set_eff
        ng.links.new(ni.outputs["Geometry"], se.inputs["Geometry"])
        ng.links.new(cf.outputs["Force"], se.inputs["Effector"])
        ng.links.new(se.outputs["Geometry"], no.inputs["Geometry"])
    cf_nd = ng.nodes.get("Angelo_CustomForceNode")
    se_nd = ng.nodes.get("Angelo_SetEffectorNode")
    if cf_nd is not None:
        # Scale user wind (m/s-like feel) into Blender Hair Dynamics force units (0.08 ~ gentle breeze)
        cf_nd.inputs["Force"].default_value = (wx * 0.04, wy * 0.04, wz * 0.04)
    if se_nd is not None:
        se_nd.inputs["Name"].default_value = w_name
    if mod is None:
        mod = existing.modifiers.new(HAIR_WIND_MOD_NAME, "NODES")
    mod.node_group = ng
    return existing


def ensure_child_pushout_modifier(groom_obj, eff_col, *, margin_m=0.003, enabled=True):
    """Add/update a post-child collider push-out GN pass so offset child strands stay outside fingers/colliders.

    Uses ``Collection Info (Relative) -> Realize Instances -> Geometry Proximity + Sample Nearest Surface``
    and pushes only points inside ``margin_m`` (or on the negative normal side within ``3 * margin_m``)
    outward along the nearest collider surface normal, multiplied by ``SplineParameter.Factor`` so roots stay locked.
    """
    mod = groom_obj.modifiers.get(HAIR_CHILD_PUSHOUT_MOD_NAME)
    has_children = any(is_child_strand_modifier(m) for m in groom_obj.modifiers)
    if not enabled or not has_children or eff_col is None or len(eff_col.objects) == 0:
        if mod is not None:
            ng = mod.node_group
            groom_obj.modifiers.remove(mod)
            if ng is not None and ng.users == 0 and ng.name.startswith("Angelo_HairChildPushout_"):
                bpy.data.node_groups.remove(ng)
        return None

    ng = mod.node_group if (mod is not None and mod.type == "NODES" and mod.node_group is not None) else None
    if ng is None:
        ng = bpy.data.node_groups.new(f"Angelo_HairChildPushout_{groom_obj.name[:24]}", "GeometryNodeTree")
        ng[HAIR_DYNAMICS_NG_TAG] = 1
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket("Colliders", in_out="INPUT", socket_type="NodeSocketCollection")
        s_m = ng.interface.new_socket("Margin", in_out="INPUT", socket_type="NodeSocketFloat")
        s_m.default_value = float(margin_m)
        ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

        ni = ng.nodes.new("NodeGroupInput")
        no = ng.nodes.new("NodeGroupOutput")

        cinfo = ng.nodes.new("GeometryNodeCollectionInfo")
        cinfo.transform_space = "RELATIVE"
        cinfo.inputs["Separate Children"].default_value = False
        ng.links.new(ni.outputs["Colliders"], cinfo.inputs["Collection"])

        real = ng.nodes.new("GeometryNodeRealizeInstances")
        ng.links.new(cinfo.outputs["Instances"], real.inputs["Geometry"])

        prox = ng.nodes.new("GeometryNodeProximity")
        prox.target_element = "FACES"
        ng.links.new(real.outputs["Geometry"], prox.inputs["Geometry"])

        nrm_in = ng.nodes.new("GeometryNodeInputNormal")
        samp = ng.nodes.new("GeometryNodeSampleNearestSurface")
        samp.data_type = "FLOAT_VECTOR"
        ng.links.new(real.outputs["Geometry"], samp.inputs["Mesh"])
        ng.links.new(nrm_in.outputs["Normal"], samp.inputs["Value"])

        # signed_dist = dot(pos - nearest_pos, nearest_normal)
        pos_in = ng.nodes.new("GeometryNodeInputPosition")
        diff = ng.nodes.new("ShaderNodeVectorMath")
        diff.operation = "SUBTRACT"
        ng.links.new(pos_in.outputs["Position"], diff.inputs[0])
        ng.links.new(prox.outputs["Position"], diff.inputs[1])

        sdist = ng.nodes.new("ShaderNodeVectorMath")
        sdist.operation = "DOT_PRODUCT"
        ng.links.new(diff.outputs["Vector"], sdist.inputs[0])
        ng.links.new(samp.outputs["Value"], sdist.inputs[1])

        # Only push points that are actually near the collider (prox.Distance < 0.025m) AND sdist < margin
        near_gate = ng.nodes.new("FunctionNodeCompare")
        near_gate.data_type = "FLOAT"
        near_gate.operation = "LESS_THAN"
        near_gate.inputs["B"].default_value = 0.025
        ng.links.new(prox.outputs["Distance"], near_gate.inputs["A"])

        # push = max(0, margin - sdist) * near_gate * min(1, factor * 8)
        sub_m = ng.nodes.new("ShaderNodeMath")
        sub_m.operation = "SUBTRACT"
        ng.links.new(ni.outputs["Margin"], sub_m.inputs[0])
        ng.links.new(sdist.outputs["Value"], sub_m.inputs[1])

        cl_push = ng.nodes.new("ShaderNodeClamp")
        cl_push.inputs["Min"].default_value = 0.0
        cl_push.inputs["Max"].default_value = 0.03
        ng.links.new(sub_m.outputs["Value"], cl_push.inputs["Value"])

        sp = ng.nodes.new("GeometryNodeSplineParameter")
        root_ramp = ng.nodes.new("ShaderNodeMapRange")
        root_ramp.clamp = True
        root_ramp.inputs["From Min"].default_value = 0.0
        root_ramp.inputs["From Max"].default_value = 0.12
        root_ramp.inputs["To Min"].default_value = 0.0
        root_ramp.inputs["To Max"].default_value = 1.0
        ng.links.new(sp.outputs["Factor"], root_ramp.inputs["Value"])

        push_w = ng.nodes.new("ShaderNodeMath")
        push_w.operation = "MULTIPLY"
        ng.links.new(cl_push.outputs["Result"], push_w.inputs[0])
        ng.links.new(root_ramp.outputs["Result"], push_w.inputs[1])

        off_vec = ng.nodes.new("ShaderNodeVectorMath")
        off_vec.operation = "SCALE"
        ng.links.new(samp.outputs["Value"], off_vec.inputs[0])
        ng.links.new(push_w.outputs["Value"], off_vec.inputs["Scale"])

        set_p = ng.nodes.new("GeometryNodeSetPosition")
        ng.links.new(ni.outputs["Geometry"], set_p.inputs["Geometry"])
        ng.links.new(near_gate.outputs["Result"], set_p.inputs["Selection"])
        ng.links.new(off_vec.outputs["Vector"], set_p.inputs["Offset"])
        ng.links.new(set_p.outputs["Geometry"], no.inputs["Geometry"])

    if mod is None:
        mod = groom_obj.modifiers.new(HAIR_CHILD_PUSHOUT_MOD_NAME, "NODES")
    mod.node_group = ng
    smap = socket_id_map(ng)
    set_mod_input(mod, smap["Colliders"], eff_col)
    set_mod_input(mod, smap["Margin"], float(margin_m))
    return mod


def build_hair_dynamics_stack(groom_obj, ng_hair_dyn, eff_col, cfg):
    """Configure ``Angelo_HairDynamics`` in Physics mode BEFORE child strands + optional child push-out."""
    mod = groom_obj.modifiers.get(HAIR_DYNAMICS_MOD_NAME)
    if mod is None:
        mod = groom_obj.modifiers.new(HAIR_DYNAMICS_MOD_NAME, "NODES")
    mod.node_group = ng_hair_dyn
    # Critical: clear use_pin_to_last so child-strand interpolation runs AFTER guide dynamics!
    mod.use_pin_to_last = False

    smap = socket_id_map(ng_hair_dyn)
    phys_mode_id = resolve_physics_mode_value(ng_hair_dyn)
    set_mod_input(mod, smap["Mode"], phys_mode_id)
    set_mod_input(mod, smap["Substeps"], int(cfg["substeps"]))
    set_mod_input(mod, smap["Constraint Steps"], int(cfg["constraint_steps"]))
    set_mod_input(mod, smap["Mass"], float(cfg["mass"]))
    set_mod_input(mod, smap["Friction"], float(cfg["friction"]))
    set_mod_input(mod, smap["Stretchiness"], float(cfg["stretchiness"]))
    set_mod_input(mod, smap["Bendiness"], float(cfg["bendiness"]))
    set_mod_input(mod, smap["Root Bendiness"], float(cfg["root_bendiness"]))
    set_mod_input(mod, smap["Linear"], float(cfg["linear_damping"]))
    set_mod_input(mod, smap["Angular"], float(cfg["angular_damping"]))
    set_mod_input(mod, smap["Surface Collision"], bool(cfg["surface_collision"]))
    set_mod_input(mod, smap["Deforming"], True)
    # Keep Edge Contacts OFF on the scalp surface panel itself: Blender 5.3 XPBD scalp edge contacts push
    # non-zero-radius root segments off the scalp (up to ~3.6 mm root drift), while external HAND/PROP
    # Collider modifiers keep their own Edge Contacts = True for thin-finger parting.
    set_mod_input(mod, smap["Edge Contacts"], False)
    set_mod_input(mod, smap["Surface Friction"], float(cfg["surface_friction"]))
    set_mod_input(mod, smap["Gravity"], True)
    if "Effectors Collection" in smap:
        set_mod_input(mod, smap["Effectors Collection"], eff_col)

    # Enforce strict modifier order:
    #   [Angelo_HairDynamics] -> [Child Strands (if present)] -> [Angelo_HairChildPushout (if enabled)]
    child_indices = [i for i, m in enumerate(groom_obj.modifiers) if is_child_strand_modifier(m)]
    if child_indices:
        dyn_idx = list(groom_obj.modifiers).index(mod)
        first_child = child_indices[0]
        if dyn_idx > first_child:
            groom_obj.modifiers.move(dyn_idx, first_child)

    push_mod = ensure_child_pushout_modifier(
        groom_obj,
        eff_col,
        margin_m=float(cfg.get("margin_mm", 3.0)) * 0.001,
        enabled=bool(cfg.get("child_pushout", True)),
    )
    if push_mod is not None:
        # Keep push-out at the very end after children
        cur_idx = list(groom_obj.modifiers).index(push_mod)
        last_idx = len(groom_obj.modifiers) - 1
        if cur_idx != last_idx:
            groom_obj.modifiers.move(cur_idx, last_idx)

    return mod, push_mod
