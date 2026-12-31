# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-bake Scene-Time Geometry Nodes for Snowfall, Spindrift & Non-Destructive Snow Cap Blanket."""

import math
import bpy


def _new_gn_tree(name):
    ng = bpy.data.node_groups.get(name)
    if ng is None:
        ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ng.nodes.clear()
    return ng


def ensure_snowfall_object(scene, *, area_size_m=16.0, height_m=10.0, density=0.4, wind_speed=4.5, wind_angle_deg=22.0, seed=7):
    """Build or update a zero-bake Scene-Time-driven GN Snowfall volume (3-depth wrapped flakes + curl wind)."""
    obj_name = "Angelo_Snowfall_Volume"
    obj = bpy.data.objects.get(obj_name)
    if obj is None:
        mesh = bpy.data.meshes.new(obj_name)
        mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
        mesh.update()
        obj = bpy.data.objects.new(obj_name, mesh)
        scene.collection.objects.link(obj)
    obj.hide_viewport = False
    obj.hide_render = False

    mod = obj.modifiers.get("Angelo Snowfall") or obj.modifiers.new("Angelo Snowfall", "NODES")
    ng = _new_gn_tree("Angelo_Snowfall_GN")
    mod.node_group = ng
    nt = ng.nodes

    gout = nt.new("NodeGroupOutput")
    count = max(120, int(1800 * max(0.05, min(1.0, float(density)))))
    pts = nt.new("GeometryNodePoints")
    pts.inputs["Count"].default_value = count
    pts.inputs["Radius"].default_value = 0.012

    # Random base coordinates inside [-area/2, area/2] x [-area/2, area/2] x [0, height].
    half = 0.5 * max(2.0, float(area_size_m))
    h_span = max(3.0, float(height_m))
    rnd = nt.new("FunctionNodeRandomValue")
    rnd.data_type = "FLOAT_VECTOR"
    rnd.inputs["Min"].default_value = (-half, -half, 0.0)
    rnd.inputs["Max"].default_value = (half, half, h_span)
    rnd.inputs["Seed"].default_value = int(seed)

    stime = nt.new("GeometryNodeInputSceneTime")
    rad = math.radians(float(wind_angle_deg))
    vx = math.cos(rad) * float(wind_speed) * 0.45
    vy = math.sin(rad) * float(wind_speed) * 0.45
    vz = -1.35  # gentle terminal fall velocity (m/s)

    vel = nt.new("ShaderNodeVectorMath"); vel.operation = "SCALE"
    vel.inputs[0].default_value = (vx, vy, vz)
    ng.links.new(stime.outputs["Seconds"], vel.inputs["Scale"])

    # Wrap advected flake positions seamlessly inside box using modulo.
    moved = nt.new("ShaderNodeVectorMath"); moved.operation = "ADD"
    ng.links.new(rnd.outputs["Value"], moved.inputs[0])
    ng.links.new(vel.outputs["Vector"], moved.inputs[1])

    shift = nt.new("ShaderNodeVectorMath"); shift.operation = "ADD"
    shift.inputs[1].default_value = (half, half, 0.0)
    ng.links.new(moved.outputs["Vector"], shift.inputs[0])

    wrap = nt.new("ShaderNodeVectorMath"); wrap.operation = "MODULO"
    wrap.inputs[1].default_value = (2.0 * half, 2.0 * half, h_span)
    ng.links.new(shift.outputs["Vector"], wrap.inputs[0])

    # Handle negative modulo values cleanly via positive offset before wrapping.
    pos_bias = nt.new("ShaderNodeVectorMath"); pos_bias.operation = "ADD"
    pos_bias.inputs[1].default_value = (2000.0 * half, 2000.0 * half, 2000.0 * h_span)
    ng.links.new(shift.outputs["Vector"], pos_bias.inputs[0])
    ng.links.new(pos_bias.outputs["Vector"], wrap.inputs[0])

    recenter = nt.new("ShaderNodeVectorMath"); recenter.operation = "SUBTRACT"
    recenter.inputs[1].default_value = (half, half, 0.0)
    ng.links.new(wrap.outputs["Vector"], recenter.inputs[0])

    # Add gentle curl-like noise flutter in XY.
    flutter = nt.new("ShaderNodeTexNoise")
    flutter.inputs["Scale"].default_value = 0.65
    ng.links.new(recenter.outputs["Vector"], flutter.inputs["Vector"])
    f_sub = nt.new("ShaderNodeVectorMath"); f_sub.operation = "SUBTRACT"
    f_sub.inputs[1].default_value = (0.5, 0.5, 0.5)
    ng.links.new(flutter.outputs["Color"], f_sub.inputs[0])
    f_sc = nt.new("ShaderNodeVectorMath"); f_sc.operation = "SCALE"
    f_sc.inputs["Scale"].default_value = 0.35
    ng.links.new(f_sub.outputs["Vector"], f_sc.inputs[0])
    final_p = nt.new("ShaderNodeVectorMath"); final_p.operation = "ADD"
    ng.links.new(recenter.outputs["Vector"], final_p.inputs[0])
    ng.links.new(f_sc.outputs["Vector"], final_p.inputs[1])

    ng.links.new(final_p.outputs["Vector"], pts.inputs["Position"])

    # Instance soft hexagonal snow crystal flakes onto points.
    ico = nt.new("GeometryNodeMeshIcoSphere")
    ico.inputs["Radius"].default_value = 0.011
    ico.inputs["Subdivisions"].default_value = 1
    inst = nt.new("GeometryNodeInstanceOnPoints")
    ng.links.new(pts.outputs["Points"], inst.inputs["Points"])
    ng.links.new(ico.outputs["Mesh"], inst.inputs["Instance"])
    ng.links.new(inst.outputs["Instances"], gout.inputs["Geometry"])
    return obj


def ensure_spindrift_object(scene, *, area_size_m=16.0, strength=0.4, wind_speed=6.0, wind_angle_deg=22.0, seed=13):
    """Build or update a zero-bake Scene-Time GN ground Spindrift saltating-grain streamer layer."""
    obj_name = "Angelo_Spindrift_Layer"
    obj = bpy.data.objects.get(obj_name)
    if obj is None:
        mesh = bpy.data.meshes.new(obj_name)
        mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
        mesh.update()
        obj = bpy.data.objects.new(obj_name, mesh)
        scene.collection.objects.link(obj)
    obj.hide_viewport = False
    obj.hide_render = False

    mod = obj.modifiers.get("Angelo Spindrift") or obj.modifiers.new("Angelo Spindrift", "NODES")
    ng = _new_gn_tree("Angelo_Spindrift_GN")
    mod.node_group = ng
    nt = ng.nodes

    gout = nt.new("NodeGroupOutput")
    count = max(80, int(1200 * max(0.05, min(1.0, float(strength)))))
    pts = nt.new("GeometryNodePoints")
    pts.inputs["Count"].default_value = count
    pts.inputs["Radius"].default_value = 0.008

    half = 0.5 * max(2.0, float(area_size_m))
    rnd = nt.new("FunctionNodeRandomValue")
    rnd.data_type = "FLOAT_VECTOR"
    rnd.inputs["Min"].default_value = (-half, -half, 0.02)
    rnd.inputs["Max"].default_value = (half, half, 0.42)
    rnd.inputs["Seed"].default_value = int(seed)

    stime = nt.new("GeometryNodeInputSceneTime")
    rad = math.radians(float(wind_angle_deg))
    vel = nt.new("ShaderNodeVectorMath"); vel.operation = "SCALE"
    vel.inputs[0].default_value = (math.cos(rad) * float(wind_speed) * 0.9, math.sin(rad) * float(wind_speed) * 0.9, 0.0)
    ng.links.new(stime.outputs["Seconds"], vel.inputs["Scale"])

    moved = nt.new("ShaderNodeVectorMath"); moved.operation = "ADD"
    ng.links.new(rnd.outputs["Value"], moved.inputs[0])
    ng.links.new(vel.outputs["Vector"], moved.inputs[1])

    bias = nt.new("ShaderNodeVectorMath"); bias.operation = "ADD"
    bias.inputs[1].default_value = (2001.0 * half, 2001.0 * half, 0.0)
    ng.links.new(moved.outputs["Vector"], bias.inputs[0])

    wrap = nt.new("ShaderNodeVectorMath"); wrap.operation = "MODULO"
    wrap.inputs[1].default_value = (2.0 * half, 2.0 * half, 1.0)
    ng.links.new(bias.outputs["Vector"], wrap.inputs[0])

    rec = nt.new("ShaderNodeVectorMath"); rec.operation = "SUBTRACT"
    rec.inputs[1].default_value = (half, half, 0.0)
    ng.links.new(wrap.outputs["Vector"], rec.inputs[0])
    ng.links.new(rec.outputs["Vector"], pts.inputs["Position"])

    # Elongated wind-aligned spindrift streaks.
    streak = nt.new("GeometryNodeMeshCube")
    streak.inputs["Size"].default_value = (0.18, 0.008, 0.006)
    inst = nt.new("GeometryNodeInstanceOnPoints")
    inst.inputs["Rotation"].default_value = (0.0, 0.0, rad)
    ng.links.new(pts.outputs["Points"], inst.inputs["Points"])
    ng.links.new(streak.outputs["Mesh"], inst.inputs["Instance"])
    ng.links.new(inst.outputs["Instances"], gout.inputs["Geometry"])
    return obj


def attach_snow_cap_modifier(target_obj, snow_material=None, *, thickness_m=0.08, slope_max_deg=52.0):
    """Attach a non-destructive GN Snow Cap / Blanket thickness modifier onto upward-facing mesh faces."""
    mod_name = "Angelo Snow Cap"
    mod = target_obj.modifiers.get(mod_name)
    if mod is None or mod.type != "NODES":
        mod = target_obj.modifiers.new(name=mod_name, type="NODES")
    ng = _new_gn_tree(f"Angelo_SnowCap_GN_{target_obj.name}")
    mod.node_group = ng
    nt = ng.nodes

    gin = nt.new("NodeGroupInput")
    gout = nt.new("NodeGroupOutput")
    nrm = nt.new("GeometryNodeInputNormal")
    sep = nt.new("ShaderNodeSeparateXYZ")
    ng.links.new(nrm.outputs["Normal"], sep.inputs["Vector"])

    min_nz = math.cos(math.radians(max(5.0, min(85.0, float(slope_max_deg)))))
    sel = nt.new("ShaderNodeMath"); sel.operation = "GREATER_THAN"
    sel.inputs[1].default_value = min_nz
    ng.links.new(sep.outputs["Z"], sel.inputs[0])

    # Duplicate only upward-facing polygons, extrude along +Z into a smooth snow pillow cap, join back!
    sep_geo = nt.new("GeometryNodeSeparateGeometry")
    sep_geo.domain = "FACE"
    ng.links.new(gin.outputs["Geometry"], sep_geo.inputs["Geometry"])
    ng.links.new(sel.outputs["Value"], sep_geo.inputs["Selection"])

    ext = nt.new("GeometryNodeExtrudeMesh")
    ext.inputs["Offset"].default_value = (0.0, 0.0, 1.0)
    ext.inputs["Offset Scale"].default_value = max(0.005, float(thickness_m))
    ext.inputs["Individual"].default_value = False
    ng.links.new(sep_geo.outputs["Selection"], ext.inputs["Mesh"])

    smooth = nt.new("GeometryNodeSetShadeSmooth")
    smooth.inputs["Shade Smooth"].default_value = True
    ng.links.new(ext.outputs["Mesh"], smooth.inputs["Geometry"])
    cap_out = smooth.outputs["Geometry"]

    if snow_material is not None:
        set_mat = nt.new("GeometryNodeSetMaterial")
        set_mat.inputs["Material"].default_value = snow_material
        ng.links.new(cap_out, set_mat.inputs["Geometry"])
        cap_out = set_mat.outputs["Geometry"]

    join = nt.new("GeometryNodeJoinGeometry")
    ng.links.new(gin.outputs["Geometry"], join.inputs["Geometry"])
    ng.links.new(cap_out, join.inputs["Geometry"])
    ng.links.new(join.outputs["Geometry"], gout.inputs["Geometry"])
    return mod
