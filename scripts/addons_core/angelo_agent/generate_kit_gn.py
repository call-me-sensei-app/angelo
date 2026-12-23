# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Programmatic GeometryNodeTree modifier builders for live_modifier=True procedural kits."""

import math

import bpy

from .detail_nodes import interface, vmath
from .engine_asset_ops import set_gn_input
from .scatter_nodes import _Tree as Tree

KIT_GN_PROPERTY = "angelo_generate_kit"
_GEOM = ("NodeSocketGeometry", None, None, None, None)


def _finalize_tree(tree, generator):
    from .v330_live_gn_registry import stamp_verified_tree
    tree[KIT_GN_PROPERTY] = generator
    if hasattr(tree, "is_modifier"):
        tree.is_modifier = True
    stamp_verified_tree(tree, source_kind="generate_kit", generator=generator)
    return tree


def _build_stairs_gn(name):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    sockets = interface(tree, {
        "Geometry": _GEOM,
        "Steps": ("NodeSocketInt", 12, 2, 120, None),
        "Rise": ("NodeSocketFloat", 0.18, 0.05, 1.0, "DISTANCE"),
        "Run": ("NodeSocketFloat", 0.28, 0.1, 2.0, "DISTANCE"),
        "Width": ("NodeSocketFloat", 1.2, 0.3, 10.0, "DISTANCE"),
    })
    t = Tree(tree)
    inp = t.node("NodeGroupInput")
    rise, run, width = t.out(inp, "Rise"), t.out(inp, "Run"), t.out(inp, "Width")
    offset = t.out(t.node("ShaderNodeCombineXYZ", {"X": 0.0, "Y": run, "Z": rise}))
    line = t.out(t.node("GeometryNodeMeshLine", {"Count": t.out(inp, "Steps"), "Offset": offset}, mode="OFFSET"))
    t.next_column()
    size = t.out(t.node("ShaderNodeCombineXYZ", {"X": width, "Y": run, "Z": rise}))
    cube = t.out(t.node("GeometryNodeMeshCube", {"Size": size}))
    half_y = t.math("MULTIPLY", run, 0.5)
    half_z = t.math("MULTIPLY", rise, 0.5)
    step_shift = t.out(t.node("ShaderNodeCombineXYZ", {"X": 0.0, "Y": half_y, "Z": half_z}))
    step_mesh = t.out(t.node("GeometryNodeTransform", {"Geometry": cube, "Translation": step_shift}))
    inst = t.out(t.node("GeometryNodeInstanceOnPoints", {"Points": line, "Instance": step_mesh}))
    realized = t.out(t.node("GeometryNodeRealizeInstances", {"Geometry": inst}))
    tree.links.new(realized, t.node("NodeGroupOutput").inputs[0])
    return _finalize_tree(tree, "STAIRS"), sockets


def _build_fence_gn(name):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    sockets = interface(tree, {
        "Geometry": _GEOM,
        "Length": ("NodeSocketFloat", 6.0, 0.5, 200.0, "DISTANCE"),
        "Height": ("NodeSocketFloat", 1.2, 0.3, 10.0, "DISTANCE"),
        "Post Spacing": ("NodeSocketFloat", 2.0, 0.3, 10.0, "DISTANCE"),
        "Post Width": ("NodeSocketFloat", 0.1, 0.03, 0.5, "DISTANCE"),
        "Rails": ("NodeSocketInt", 2, 1, 5, None),
    })
    t = Tree(tree)
    inp = t.node("NodeGroupInput")
    length, height = t.out(inp, "Length"), t.out(inp, "Height")
    pw = t.out(inp, "Post Width")
    n_bays = t.math("MAXIMUM", 1.0, t.math("CEIL", t.math("DIVIDE", length, t.math("MAXIMUM", t.out(inp, "Post Spacing"), 0.1))))
    post_cnt = t.math("ADD", n_bays, 1.0)
    end_pt = t.out(t.node("ShaderNodeCombineXYZ", {"X": length, "Y": 0.0, "Z": 0.0}))
    pline = t.out(t.node("GeometryNodeMeshLine", {"Count": post_cnt, "Offset": end_pt},
                         mode="END_POINTS", count_mode="TOTAL"))
    t.next_column()
    post_sz = t.out(t.node("ShaderNodeCombineXYZ", {"X": pw, "Y": pw, "Z": height}))
    post_cube = t.out(t.node("GeometryNodeMeshCube", {"Size": post_sz}))
    post_shift = t.out(t.node("ShaderNodeCombineXYZ", {"X": 0.0, "Y": 0.0, "Z": t.math("MULTIPLY", height, 0.5)}))
    post_mesh = t.out(t.node("GeometryNodeTransform", {"Geometry": post_cube, "Translation": post_shift}))
    posts = t.out(t.node("GeometryNodeInstanceOnPoints", {"Points": pline, "Instance": post_mesh}))

    rail_z0 = t.out(t.node("ShaderNodeCombineXYZ", {"X": t.math("MULTIPLY", length, 0.5), "Y": 0.0,
                                                    "Z": t.math("MULTIPLY", height, 0.25)}))
    rail_z1 = t.out(t.node("ShaderNodeCombineXYZ", {"X": t.math("MULTIPLY", length, 0.5), "Y": 0.0,
                                                    "Z": t.math("MULTIPLY", height, 0.82)}))
    rline = t.out(t.node("GeometryNodeMeshLine", {"Count": t.out(inp, "Rails"), "Start Location": rail_z0,
                                                  "Offset": rail_z1}, mode="END_POINTS", count_mode="TOTAL"))
    rail_sz = t.out(t.node("ShaderNodeCombineXYZ", {"X": length, "Y": t.math("MULTIPLY", pw, 0.45),
                                                    "Z": t.math("MULTIPLY", pw, 0.65)}))
    rail_cube = t.out(t.node("GeometryNodeMeshCube", {"Size": rail_sz}))
    rails = t.out(t.node("GeometryNodeInstanceOnPoints", {"Points": rline, "Instance": rail_cube}))
    t.next_column()
    join = t.node("GeometryNodeJoinGeometry")
    for geo in (posts, rails):
        tree.links.new(geo, t.socket(join, "Geometry"))
    realized = t.out(t.node("GeometryNodeRealizeInstances", {"Geometry": t.out(join)}))
    tree.links.new(realized, t.node("NodeGroupOutput").inputs[0])
    return _finalize_tree(tree, "FENCE"), sockets


def _build_pipe_gn(name):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    sockets = interface(tree, {
        "Geometry": _GEOM,
        "Radius": ("NodeSocketFloat", 0.1, 0.005, 5.0, "DISTANCE"),
        "Segments": ("NodeSocketInt", 16, 6, 64, None),
        "Fill Caps": ("NodeSocketBool", True, None, None, None),
    })
    t = Tree(tree)
    inp = t.node("NodeGroupInput")
    curve = t.out(t.node("GeometryNodeMeshToCurve", {"Mesh": t.out(inp, "Geometry")}))
    profile = t.out(t.node("GeometryNodeCurvePrimitiveCircle", {
        "Resolution": t.out(inp, "Segments"), "Radius": t.out(inp, "Radius"),
    }, mode="RADIUS"))
    t.next_column()
    swept = t.out(t.node("GeometryNodeCurveToMesh", {
        "Curve": curve, "Profile Curve": profile, "Fill Caps": t.out(inp, "Fill Caps"),
    }))
    tree.links.new(swept, t.node("NodeGroupOutput").inputs[0])
    return _finalize_tree(tree, "PIPE"), sockets


def _build_gear_gn(name):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    sockets = interface(tree, {
        "Geometry": _GEOM,
        "Teeth": ("NodeSocketInt", 16, 6, 120, None),
        "Module": ("NodeSocketFloat", 0.05, 0.002, 2.0, "DISTANCE"),
        "Thickness": ("NodeSocketFloat", 0.1, 0.005, 5.0, "DISTANCE"),
    })
    t = Tree(tree)
    inp = t.node("NodeGroupInput")
    teeth, mod, thick = t.out(inp, "Teeth"), t.out(inp, "Module"), t.out(inp, "Thickness")
    rp = t.math("MULTIPLY", t.math("MULTIPLY", mod, teeth), 0.5)
    r_out = t.math("ADD", rp, mod)
    r_in = t.math("MAXIMUM", t.math("MULTIPLY", rp, 0.25), t.math("SUBTRACT", rp, t.math("MULTIPLY", mod, 1.25)))
    star = t.out(t.node("GeometryNodeCurveStar", {
        "Points": teeth, "Inner Radius": r_in, "Outer Radius": r_out,
    }))
    t.next_column()
    filled = t.out(t.node("GeometryNodeFillCurve", {"Curve": star}))
    ext = t.out(t.node("GeometryNodeExtrudeMesh", {"Mesh": filled, "Offset Scale": thick, "Individual": False},
                       mode="FACES"))
    flipped = t.out(t.node("GeometryNodeFlipFaces", {"Mesh": filled}))
    join = t.node("GeometryNodeJoinGeometry")
    for geo in (ext, flipped):
        tree.links.new(geo, t.socket(join, "Geometry"))
    merged = t.out(t.node("GeometryNodeMergeByDistance", {"Geometry": t.out(join), "Distance": 1e-5}))
    shift = t.out(t.node("ShaderNodeCombineXYZ", {"X": 0.0, "Y": 0.0, "Z": t.math("MULTIPLY", thick, -0.5)}))
    centered = t.out(t.node("GeometryNodeTransform", {"Geometry": merged, "Translation": shift}))
    tree.links.new(centered, t.node("NodeGroupOutput").inputs[0])
    return _finalize_tree(tree, "GEAR"), sockets


def _build_rock_gn(name):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    sockets = interface(tree, {
        "Geometry": _GEOM,
        "Radius": ("NodeSocketFloat", 0.8, 0.05, 50.0, "DISTANCE"),
        "Subdivisions": ("NodeSocketInt", 2, 1, 4, None),
        "Roughness": ("NodeSocketFloat", 0.35, 0.0, 1.0, "FACTOR"),
        "Flatness": ("NodeSocketFloat", 0.25, 0.0, 0.9, "FACTOR"),
        "Seed": ("NodeSocketInt", 42, 0, 2147483647, None),
    })
    t = Tree(tree)
    inp = t.node("NodeGroupInput")
    rad = t.out(inp, "Radius")
    ico = t.out(t.node("GeometryNodeMeshIcoSphere", {
        "Radius": rad, "Subdivisions": t.out(inp, "Subdivisions"),
    }))
    t.next_column()
    noise = t.node("ShaderNodeTexNoise", {"Scale": 2.0, "W": t.out(inp, "Seed")}, noise_dimensions="4D")
    centered = t.math("SUBTRACT", t.out(noise, 0), 0.5)
    amp = t.math("MULTIPLY", t.math("MULTIPLY", rad, t.out(inp, "Roughness")), 1.6)
    n_vec = t.out(t.node("GeometryNodeInputNormal"), "Normal")
    disp = vmath(t, "SCALE", n_vec, scale=t.math("MULTIPLY", centered, amp))
    moved = t.out(t.node("GeometryNodeSetPosition", {"Geometry": ico, "Offset": disp}))
    z_sc = t.math("SUBTRACT", 1.0, t.out(inp, "Flatness"))
    sc_vec = t.out(t.node("ShaderNodeCombineXYZ", {"X": 1.0, "Y": 1.0, "Z": z_sc}))
    final = t.out(t.node("GeometryNodeTransform", {"Geometry": moved, "Scale": sc_vec}))
    tree.links.new(final, t.node("NodeGroupOutput").inputs[0])
    return _finalize_tree(tree, "ROCK"), sockets


def _build_scatter_gn(name):
    tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    sockets = interface(tree, {
        "Geometry": _GEOM,
        "Surface": ("NodeSocketObject", None, None, None, None),
        "Instance": ("NodeSocketObject", None, None, None, None),
        "Density": ("NodeSocketFloat", 1.0, 0.01, 500.0, None),
        "Min Distance": ("NodeSocketFloat", 0.5, 0.0, 100.0, "DISTANCE"),
        "Scale Min": ("NodeSocketFloat", 0.8, 0.01, 100.0, None),
        "Scale Max": ("NodeSocketFloat", 1.2, 0.01, 100.0, None),
        "Seed": ("NodeSocketInt", 42, 0, 2147483647, None),
    })
    t = Tree(tree)
    inp = t.node("NodeGroupInput")
    surf_info = t.node("GeometryNodeObjectInfo", {"Object": t.out(inp, "Surface")}, transform_space="RELATIVE")
    surf_geo = t.out(surf_info, "Geometry")
    surf_faces = t.out(t.node("GeometryNodeAttributeDomainSize", {"Geometry": surf_geo}), "Face Count")
    has_surf = t.compare("GREATER_THAN", surf_faces, 0.0)
    use_surf = t.out(t.node("GeometryNodeSwitch", {
        "Switch": has_surf, "False": t.out(inp, "Geometry"), "True": surf_geo,
    }, input_type="GEOMETRY"))
    t.next_column()
    dist = t.node("GeometryNodeDistributePointsOnFaces", {
        "Mesh": use_surf,
        "Distance Min": t.out(inp, "Min Distance"),
        "Density Max": t.out(inp, "Density"),
        "Seed": t.out(inp, "Seed"),
    }, distribute_method="POISSON")
    inst_info = t.node("GeometryNodeObjectInfo", {"Object": t.out(inp, "Instance"), "As Instance": True},
                       transform_space="ORIGINAL")
    inst_geo = t.out(inst_info, "Geometry")
    inst_cnt = t.out(t.node("GeometryNodeAttributeDomainSize", {"Geometry": inst_geo}, component="INSTANCES"),
                     "Instance Count")
    has_inst = t.compare("GREATER_THAN", inst_cnt, 0.0)
    fallback = t.out(t.node("GeometryNodeMeshIcoSphere", {"Radius": 0.15, "Subdivisions": 1}))
    use_inst = t.out(t.node("GeometryNodeSwitch", {
        "Switch": has_inst, "False": fallback, "True": inst_geo,
    }, input_type="GEOMETRY"))
    t.next_column()
    yaw = t.out(t.node("FunctionNodeRandomValue", {
        "Min": 0.0, "Max": 2.0 * math.pi, "Seed": t.math("ADD", t.out(inp, "Seed"), 17.0),
    }, data_type="FLOAT"))
    rot = t.out(t.node("ShaderNodeCombineXYZ", {"X": 0.0, "Y": 0.0, "Z": yaw}))
    sc = t.out(t.node("FunctionNodeRandomValue", {
        "Min": t.out(inp, "Scale Min"), "Max": t.out(inp, "Scale Max"),
        "Seed": t.math("ADD", t.out(inp, "Seed"), 31.0),
    }, data_type="FLOAT"))
    sc_vec = t.out(t.node("ShaderNodeCombineXYZ", {"X": sc, "Y": sc, "Z": sc}))
    placed = t.out(t.node("GeometryNodeInstanceOnPoints", {
        "Points": t.out(dist, "Points"), "Instance": use_inst, "Rotation": rot, "Scale": sc_vec,
    }))
    tree.links.new(placed, t.node("NodeGroupOutput").inputs[0])
    return _finalize_tree(tree, "SCATTER"), sockets


_BUILDERS = {
    "STAIRS": _build_stairs_gn,
    "FENCE": _build_fence_gn,
    "PIPE": _build_pipe_gn,
    "GEAR": _build_gear_gn,
    "ROCK": _build_rock_gn,
    "SCATTER": _build_scatter_gn,
}


def _socket_values_for_kit(generator, kit_params, seed, resolved_refs):
    kp = kit_params or {}
    if generator == "STAIRS":
        return {
            "Steps": int(kp.get("steps", 12)),
            "Rise": float(kp.get("rise", 0.18)),
            "Run": float(kp.get("run", 0.28)),
            "Width": float(kp.get("width", 1.2)),
        }
    if generator == "FENCE":
        return {
            "Length": float(kp.get("length", 6.0)),
            "Height": float(kp.get("height", 1.2)),
            "Post Spacing": float(kp.get("post_spacing", 2.0)),
            "Post Width": float(kp.get("post_width", 0.1)),
            "Rails": int(kp.get("rails", 2)),
        }
    if generator == "PIPE":
        return {
            "Radius": float(kp.get("radius", 0.1)),
            "Segments": int(kp.get("segments", 16)),
            "Fill Caps": True,
        }
    if generator == "GEAR":
        return {
            "Teeth": int(kp.get("teeth", 16)),
            "Module": float(kp.get("module", 0.05)),
            "Thickness": float(kp.get("thickness", 0.1)),
        }
    if generator == "ROCK":
        return {
            "Radius": float(kp.get("radius", 0.8)),
            "Subdivisions": int(kp.get("subdivisions", 2)),
            "Roughness": float(kp.get("roughness", 0.35)),
            "Flatness": float(kp.get("flatness", 0.25)),
            "Seed": int(seed if kp.get("seed") is None else kp["seed"]),
        }
    if generator == "SCATTER":
        bmin = kp.get("bounds_min") or [-5.0, -5.0, 0.0]
        bmax = kp.get("bounds_max") or [5.0, 5.0, 0.0]
        area = max(0.01, (float(bmax[0]) - float(bmin[0])) * (float(bmax[1]) - float(bmin[1])))
        density = max(0.05, float(kp.get("count", 24)) / area)
        sr = kp.get("scale_range") or [0.8, 1.2]
        vals = {
            "Density": density,
            "Min Distance": float(kp.get("min_distance", 0.5)),
            "Scale Min": float(sr[0]),
            "Scale Max": float(sr[1]),
            "Seed": int(seed if kp.get("seed") is None else kp["seed"]),
        }
        if resolved_refs.get("surface") is not None:
            vals["Surface"] = resolved_refs["surface"]
        if resolved_refs.get("source") is not None:
            vals["Instance"] = resolved_refs["source"]
        return vals
    return {}


def attach_live_gn_modifier(context, obj, generator, kit_params, seed=42, resolved_refs=None, *, target_key=None, ref_handles=None):
    """Build and attach a live Geometry Nodes modifier with named inputs editable via `modifier_input_set`."""
    gen = str(generator).upper()
    builder = _BUILDERS.get(gen)
    if builder is None:
        raise ValueError(f"Live Geometry Nodes builder is not available for generator {gen!r}")
    group_name = f"Angelo Gen {gen.replace('_', ' ').title()}"
    tree, sockets = builder(group_name)
    if hasattr(context, "track_id"):
        context.track_id(tree)
    mod_name = group_name
    mod = obj.modifiers.new(mod_name, "NODES")
    mod.node_group = tree
    values = _socket_values_for_kit(gen, kit_params, seed, resolved_refs or {})
    written, recorded = {}, {}
    handles = ref_handles or {}
    for sock_name, val in values.items():
        sock = sockets.get(sock_name)
        if sock is None:
            continue
        set_gn_input(mod, sock.identifier, val)
        if isinstance(val, bpy.types.Object):
            written[sock_name] = val.name
            recorded[sock.identifier] = handles.get(sock_name, val.name)
        else:
            written[sock_name] = val
            recorded[sock.identifier] = val
    if hasattr(context, "extras") and isinstance(context.extras, dict):
        key = target_key or obj.name
        rec = context.extras.setdefault("v330_gn_inputs", {}).setdefault(key, {}).setdefault(mod.name, {"sids": [], "toggles": {}})
        for sid in recorded:
            if sid not in rec["sids"]:
                rec["sids"].append(sid)
    return {
        "modifier": mod.name,
        "node_group": tree.name,
        "inputs": written,
    }
