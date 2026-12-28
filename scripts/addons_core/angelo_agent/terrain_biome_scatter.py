# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""1-Click Eroded Terrain Masks -> Geometry Nodes Biome Scatter (Sediment Trees, Cliff Rocks, Flow Grass)."""

import bmesh
import bpy


def _try_make_treegen_prop(scene, name, kind, context=None):
    """Grow a lightweight native TreeGen biome prop when ``bf_intern_angelo_treegen`` is available."""
    try:
        from .studios.treegen import builder as tg_builder
        from .studios.treegen import materials as tg_materials
        from .studios.treegen import native as tg_native
        if tg_native.load_native_library() is None:
            return None
        spec_map = {
            "TREE": ("Scots Pine", "tree", {"height": 4.2, "resolution": 256.0, "curveRes": 0.55, "ringRes": 0.55, "density": 0.65}),
            "ROCK": ("Granite Boulder", "rock", {"height": 0.9, "resolution": 256.0}),
            "GRASS": ("Wood Fern", "fern", {"height": 0.55, "resolution": 256.0}),
        }
        sp_name, sp_kind, num_cfg = spec_map.get(kind, spec_map["GRASS"])
        parts = tg_native.grow_plant(sp_name, num_cfg, {"detail": "balanced"}, pbr_finish=True)
        active = [p for p in parts if p["vertex_count"] > 0 and p["index_count"] >= 3]
        if not active:
            return None
        me = bpy.data.meshes.new(f"{name}_Mesh")
        for idx, pt in enumerate(active):
            mat = tg_materials.build_part_material(f"{name}_P{idx}", pt, shader_mode="PORTABLE")
            me.materials.append(mat)
            if context is not None and hasattr(context, "track_id"):
                context.track_id(mat)
        tg_builder.populate_mesh_from_parts(me, active)
        ob = bpy.data.objects.new(name, me)
        ob.hide_viewport = True
        ob.hide_render = True
        scene.collection.objects.link(ob)
        if context is not None and hasattr(context, "track_id"):
            context.track_id(me)
            context.track_id(ob)
        return ob
    except Exception:  # noqa: BLE001
        return None


def _make_biome_prop(scene, name, kind, context=None):
    existing = bpy.data.objects.get(name)
    if existing is not None:
        return existing
    native_ob = _try_make_treegen_prop(scene, name, kind, context=context)
    if native_ob is not None:
        return native_ob
    bm = bmesh.new()
    if kind == "TREE":
        # Trunk + tapered foliage crown
        r1 = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=6, radius1=0.12, radius2=0.08, depth=1.0)
        for v in r1["verts"]:
            v.co.z += 0.5
        r2 = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=7, radius1=0.65, radius2=0.05, depth=1.6)
        for v in r2["verts"]:
            v.co.z += 1.6
    elif kind == "ROCK":
        r = bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.45)
        for idx, v in enumerate(r["verts"]):
            v.co.x *= 1.25
            v.co.z *= 0.72 + 0.15 * ((idx % 3) - 1)
    else:  # GRASS / PEBBLE
        r = bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=5, radius1=0.22, radius2=0.02, depth=0.42)
        for v in r["verts"]:
            v.co.z += 0.21
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    ob.hide_viewport = True
    ob.hide_render = True
    scene.collection.objects.link(ob)
    if context is not None and hasattr(context, "track_id"):
        context.track_id(me)
        context.track_id(ob)
    return ob


def attach_biome_scatter_geonodes(terrain_obj, scene, density=0.18, seed=27, context=None):
    """Wire angelo_sediment_mask / angelo_cliff_mask / angelo_flow_mask to Geometry Nodes Poisson Biome Scatter."""
    tree_ob = _make_biome_prop(scene, "Angelo_Biome_Tree", "TREE", context=context)
    rock_ob = _make_biome_prop(scene, "Angelo_Biome_Rock", "ROCK", context=context)
    grass_ob = _make_biome_prop(scene, "Angelo_Biome_Flora", "GRASS", context=context)

    ng = bpy.data.node_groups.new(f"Angelo_BiomeScatter_{terrain_obj.name[:12]}", "GeometryNodeTree")
    if context is not None and hasattr(context, "track_id"):
        context.track_id(ng)
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n_in, n_out = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")

    join = ng.nodes.new("GeometryNodeJoinGeometry")
    ng.links.new(n_in.outputs["Geometry"], join.inputs["Geometry"])

    layers = (
        ("angelo_sediment_mask", tree_ob, 0.35, float(density) * 0.6, 1.4, int(seed) + 1),
        ("angelo_cliff_mask", rock_ob, 0.45, float(density) * 0.9, 1.1, int(seed) + 2),
        ("angelo_flow_mask", grass_ob, 0.30, float(density) * 1.4, 0.55, int(seed) + 3),
    )
    for attr_name, prop_ob, min_mask, dens_max, min_dist, s_val in layers:
        attr_n = ng.nodes.new("GeometryNodeInputNamedAttribute")
        attr_n.data_type = "FLOAT"
        attr_n.inputs["Name"].default_value = attr_name
        mr = ng.nodes.new("ShaderNodeMapRange")
        mr.clamp = True
        ng.links.new(attr_n.outputs["Attribute"], mr.inputs["Value"])
        mr.inputs["From Min"].default_value = min_mask
        mr.inputs["From Max"].default_value = 1.0
        mr.inputs["To Min"].default_value = 0.0
        mr.inputs["To Max"].default_value = 1.0

        dist = ng.nodes.new("GeometryNodeDistributePointsOnFaces")
        dist.distribute_method = "POISSON"
        ng.links.new(n_in.outputs["Geometry"], dist.inputs["Mesh"])
        dist.inputs["Distance Min"].default_value = max(0.15, float(min_dist))
        dist.inputs["Density Max"].default_value = max(0.01, float(dens_max))
        ng.links.new(mr.outputs["Result"], dist.inputs["Density Factor"])
        dist.inputs["Seed"].default_value = s_val

        oinf = ng.nodes.new("GeometryNodeObjectInfo")
        oinf.inputs["Object"].default_value = prop_ob
        rnd_s = ng.nodes.new("FunctionNodeRandomValue")
        rnd_s.data_type = "FLOAT"
        rnd_s.inputs["Min"].default_value, rnd_s.inputs["Max"].default_value, rnd_s.inputs["Seed"].default_value = 0.65, 1.35, s_val
        comb_s = ng.nodes.new("ShaderNodeCombineXYZ")
        for ch in ("X", "Y", "Z"):
            ng.links.new(rnd_s.outputs["Value"], comb_s.inputs[ch])

        inst = ng.nodes.new("GeometryNodeInstanceOnPoints")
        ng.links.new(dist.outputs["Points"], inst.inputs["Points"])
        ng.links.new(oinf.outputs["Geometry"], inst.inputs["Instance"])
        ng.links.new(comb_s.outputs["Vector"], inst.inputs["Scale"])
        ng.links.new(inst.outputs["Instances"], join.inputs["Geometry"])

    ng.links.new(join.outputs["Geometry"], n_out.inputs["Geometry"])
    mod = terrain_obj.modifiers.get("Angelo_Biome_Scatter") or terrain_obj.modifiers.new("Angelo_Biome_Scatter", "NODES")
    mod.node_group = ng
    return {"modifier": mod.name, "biomes": ["SEDIMENT_TREES", "CLIFF_ROCKS", "FLOW_FLORA"], "density": float(density)}
