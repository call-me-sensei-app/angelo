# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live non-destructive Geometry Nodes ``InstanceOnPoints`` Parametric Array builder for Blender 5.3."""

import json
import math

try:
    import bpy
except ImportError:
    bpy = None

from .volume_array_spec import ARRAY_MODES

PENDING_ARRAY_PROP = "_angelo_pending_array_mod"
ARRAY_MOD_NAME = "Angelo_ParametricArray"
_GOLDEN_ANGLE_RAD = math.pi * (3.0 - math.sqrt(5.0))


def _math(ng, op, a=None, b=None, loc=(0, 0)):
    node = ng.nodes.new("ShaderNodeMath")
    node.operation = op
    node.location = loc
    if a is not None:
        if hasattr(a, "bl_idname"):
            ng.links.new(a, node.inputs[0])
        else:
            node.inputs[0].default_value = float(a)
    if b is not None:
        if hasattr(b, "bl_idname"):
            ng.links.new(b, node.inputs[1])
        else:
            node.inputs[1].default_value = float(b)
    return node.outputs["Value"]


def _combine_xyz(ng, x=0.0, y=0.0, z=0.0, loc=(0, 0)):
    node = ng.nodes.new("ShaderNodeCombineXYZ")
    node.location = loc
    for idx, val in enumerate((x, y, z)):
        if hasattr(val, "bl_idname"):
            ng.links.new(val, node.inputs[idx])
        else:
            node.inputs[idx].default_value = float(val)
    return node.outputs["Vector"]


def _build_grid_points(ng, nx, ny, nz, spacing):
    total = nx * ny * nz
    idx = ng.nodes.new("GeometryNodeInputIndex")
    idx.location = (-880, 120)
    idx_out = idx.outputs["Index"]
    ix = _math(ng, "FLOORED_MODULO", idx_out, nx, loc=(-680, 220))
    rem = _math(ng, "FLOOR", _math(ng, "DIVIDE", idx_out, nx, loc=(-680, 80)), loc=(-500, 80))
    iy = _math(ng, "FLOORED_MODULO", rem, ny, loc=(-320, 140))
    iz = _math(ng, "FLOOR", _math(ng, "DIVIDE", rem, ny, loc=(-320, -20)), loc=(-140, -20))
    px = _math(ng, "MULTIPLY", ix, spacing[0], loc=(-140, 220))
    py = _math(ng, "MULTIPLY", iy, spacing[1], loc=(-140, 100))
    pz = _math(ng, "MULTIPLY", iz, spacing[2], loc=(20, -20))
    pos = _combine_xyz(ng, px, py, pz, loc=(180, 100))
    pts = ng.nodes.new("GeometryNodePoints")
    pts.location = (360, 100)
    pts.inputs["Count"].default_value = total
    ng.links.new(pos, pts.inputs["Position"])
    return pts.outputs["Points"], None, total


def _build_radial_or_phyllotaxis_points(ng, mode, count, radius, align_to_tangent):
    n = max(1, int(count))
    idx = ng.nodes.new("GeometryNodeInputIndex")
    idx.location = (-860, 120)
    idx_out = idx.outputs["Index"]
    if mode == "RADIAL":
        theta = _math(ng, "MULTIPLY", idx_out, (2.0 * math.pi) / n, loc=(-640, 160))
        rad = float(radius)
    else:
        theta = _math(ng, "MULTIPLY", idx_out, _GOLDEN_ANGLE_RAD, loc=(-640, 160))
        frac = _math(ng, "DIVIDE", idx_out, max(1, n - 1), loc=(-640, -40))
        rad = _math(ng, "MULTIPLY", _math(ng, "SQRT", frac, loc=(-460, -40)), float(radius), loc=(-280, -40))

    cos_t = _math(ng, "COSINE", theta, loc=(-420, 220))
    sin_t = _math(ng, "SINE", theta, loc=(-420, 100))
    px = _math(ng, "MULTIPLY", cos_t, rad, loc=(-120, 220))
    py = _math(ng, "MULTIPLY", sin_t, rad, loc=(-120, 100))
    pos = _combine_xyz(ng, px, py, 0.0, loc=(80, 160))

    pts = ng.nodes.new("GeometryNodePoints")
    pts.location = (280, 160)
    pts.inputs["Count"].default_value = n
    ng.links.new(pos, pts.inputs["Position"])
    rot_out = _combine_xyz(ng, 0.0, 0.0, theta, loc=(80, -40)) if align_to_tangent else None
    return pts.outputs["Points"], rot_out, n


def _build_spline_points(ng, count, spacing, radius, align_to_tangent, curve_obj):
    n = max(1, int(count))
    if curve_obj is not None and getattr(curve_obj, "type", "") == "CURVE":
        oi = ng.nodes.new("GeometryNodeObjectInfo")
        oi.location = (-460, 160)
        oi.transform_space = "RELATIVE"
        oi.inputs["Object"].default_value = curve_obj
        c2p = ng.nodes.new("GeometryNodeCurveToPoints")
        c2p.location = (-200, 160)
        c2p.mode = "COUNT"
        c2p.inputs["Count"].default_value = n
        ng.links.new(oi.outputs["Geometry"], c2p.inputs["Curve"])
        rot_out = c2p.outputs["Rotation"] if align_to_tangent else None
        return c2p.outputs["Points"], rot_out, n

    idx = ng.nodes.new("GeometryNodeInputIndex")
    idx.location = (-740, 120)
    idx_out = idx.outputs["Index"]
    px = _math(ng, "MULTIPLY", idx_out, float(spacing[0]), loc=(-520, 200))
    ang = _math(ng, "MULTIPLY", idx_out, 0.8, loc=(-520, 40))
    py = _math(ng, "MULTIPLY", _math(ng, "SINE", ang, loc=(-340, 40)), float(radius) * 0.5, loc=(-160, 40))
    pos = _combine_xyz(ng, px, py, 0.0, loc=(40, 120))
    pts = ng.nodes.new("GeometryNodePoints")
    pts.location = (240, 120)
    pts.inputs["Count"].default_value = n
    ng.links.new(pos, pts.inputs["Position"])
    return pts.outputs["Points"], None, n


def build_parametric_array_geonodes(
    obj,
    mode="GRID",
    count=6,
    count_y=1,
    count_z=1,
    spacing=(1.0, 1.0, 1.0),
    radius=1.5,
    align_to_tangent=True,
    jitter_scale=0.0,
    jitter_rot_deg=0.0,
    seed=42,
    curve_obj=None,
    track_id=None,
):
    """Install a live non-destructive Geometry Nodes ``InstanceOnPoints`` Parametric Array modifier."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Parametric Array requires a MESH target")
    if mode not in ARRAY_MODES:
        raise ValueError(f"Unsupported parametric array mode: {mode!r}")

    ng = bpy.data.node_groups.new(f"Angelo_ParamArray_{obj.name}", "GeometryNodeTree")
    if callable(track_id):
        track_id(ng)
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    n_in = ng.nodes.new("NodeGroupInput")
    n_in.location = (280, -180)
    n_out = ng.nodes.new("NodeGroupOutput")
    n_out.location = (960, 40)

    if mode == "GRID":
        pts_out, rot_out, total = _build_grid_points(
            ng, max(1, int(count)), max(1, int(count_y)), max(1, int(count_z)), spacing,
        )
    elif mode in ("RADIAL", "PHYLLOTAXIS"):
        pts_out, rot_out, total = _build_radial_or_phyllotaxis_points(
            ng, mode, count, radius, align_to_tangent,
        )
    else:
        pts_out, rot_out, total = _build_spline_points(
            ng, count, spacing, radius, align_to_tangent, curve_obj,
        )

    j_rot = math.radians(max(0.0, min(180.0, float(jitter_rot_deg))))
    if j_rot > 1e-6:
        rv_rot = ng.nodes.new("FunctionNodeRandomValue")
        rv_rot.data_type = "FLOAT_VECTOR"
        rv_rot.location = (280, -340)
        rv_rot.inputs["Min"].default_value = (-j_rot, -j_rot, -j_rot)
        rv_rot.inputs["Max"].default_value = (j_rot, j_rot, j_rot)
        rv_rot.inputs["Seed"].default_value = int(seed)
        if rot_out is not None and rot_out.type == "ROTATION":
            e2r = ng.nodes.new("FunctionNodeEulerToRotation")
            e2r.location = (430, -340)
            ng.links.new(rv_rot.outputs["Value"], e2r.inputs["Euler"])
            rrot = ng.nodes.new("FunctionNodeRotateRotation")
            rrot.location = (560, -240)
            ng.links.new(rot_out, rrot.inputs["Rotation"])
            ng.links.new(e2r.outputs["Rotation"], rrot.inputs["Rotate By"])
            rot_out = rrot.outputs["Rotation"]
        elif rot_out is not None and rot_out.type == "VECTOR":
            vadd = ng.nodes.new("ShaderNodeVectorMath")
            vadd.operation = "ADD"
            vadd.location = (480, -240)
            ng.links.new(rot_out, vadd.inputs[0])
            ng.links.new(rv_rot.outputs["Value"], vadd.inputs[1])
            rot_out = vadd.outputs["Vector"]
        elif rot_out is None:
            rot_out = rv_rot.outputs["Value"]

    scale_out = None
    j_scale = max(0.0, min(0.8, float(jitter_scale)))
    if j_scale > 1e-6:
        rv_scl = ng.nodes.new("FunctionNodeRandomValue")
        rv_scl.data_type = "FLOAT"
        rv_scl.location = (280, -520)
        rv_scl.inputs["Min"].default_value = max(0.1, 1.0 - j_scale)
        rv_scl.inputs["Max"].default_value = 1.0 + j_scale
        rv_scl.inputs["Seed"].default_value = int(seed) + 17
        val_s = rv_scl.outputs["Value"]
        scale_out = _combine_xyz(ng, val_s, val_s, val_s, loc=(480, -480))

    iop = ng.nodes.new("GeometryNodeInstanceOnPoints")
    iop.location = (680, 40)
    ng.links.new(pts_out, iop.inputs["Points"])
    ng.links.new(n_in.outputs["Geometry"], iop.inputs["Instance"])
    if rot_out is not None:
        ng.links.new(rot_out, iop.inputs["Rotation"])
    if scale_out is not None:
        ng.links.new(scale_out, iop.inputs["Scale"])
    ng.links.new(iop.outputs["Instances"], n_out.inputs["Geometry"])

    mod = obj.modifiers.get(ARRAY_MOD_NAME)
    if mod is not None and mod.type != "NODES":
        # Never destroy a user's unrelated non-GeoNodes modifier sharing the name; allocate a fresh slot.
        mod = obj.modifiers.new(ARRAY_MOD_NAME, "NODES")
    elif mod is None:
        mod = obj.modifiers.new(ARRAY_MOD_NAME, "NODES")
    mod.node_group = ng

    return {
        "object": obj.name,
        "mode": mode,
        "non_destructive": True,
        "modifier": mod.name,
        "node_group": ng.name,
        "instance_count": int(total),
        "vertices": len(obj.data.vertices),
        "faces": len(obj.data.polygons),
    }


def install_pending_array_modifiers(live_scene, undo_journal=None, *, target_objects=None):
    """Install deferred non-destructive Parametric Array GeoNodes modifiers onto stage-owned committed live objects."""
    if bpy is None or live_scene is None:
        return []
    candidates = list(target_objects) if target_objects is not None else list(live_scene.objects)
    installed = []
    for obj in candidates:
        if obj is None or obj.type != "MESH" or obj.data is None or PENDING_ARRAY_PROP not in obj.data:
            continue
        raw = obj.data[PENDING_ARRAY_PROP]
        del obj.data[PENDING_ARRAY_PROP]
        try:
            spec = json.loads(str(raw))
        except (ValueError, TypeError):
            continue
        curve_name = spec.get("curve_name")
        curve_obj = live_scene.objects.get(curve_name) if curve_name else None
        prev_mod = obj.modifiers.get(ARRAY_MOD_NAME)
        prev_ng = prev_mod.node_group if (prev_mod and prev_mod.type == "NODES") else None
        res = build_parametric_array_geonodes(
            obj,
            mode=spec.get("mode", "GRID"),
            count=int(spec.get("count", 6)),
            count_y=int(spec.get("count_y", 1)),
            count_z=int(spec.get("count_z", 1)),
            spacing=tuple(spec.get("spacing", (1.0, 1.0, 1.0))),
            radius=float(spec.get("radius", 1.5)),
            align_to_tangent=bool(spec.get("align_to_tangent", True)),
            jitter_scale=float(spec.get("jitter_scale", 0.0)),
            jitter_rot_deg=float(spec.get("jitter_rot_deg", 0.0)),
            seed=int(spec.get("seed", 42)),
            curve_obj=curve_obj,
        )
        installed_mod_name = res["modifier"]
        new_ng = bpy.data.node_groups.get(res["node_group"])
        if undo_journal is not None:
            def _rollback(target=obj, mod_name=installed_mod_name, old_ng=prev_ng, created_ng=new_ng):
                m = target.modifiers.get(mod_name)
                if old_ng is not None:
                    if m is None:
                        m = target.modifiers.new(mod_name, "NODES")
                    m.node_group = old_ng
                elif m is not None:
                    target.modifiers.remove(m)
                if created_ng is not None and created_ng.users == 0:
                    bpy.data.node_groups.remove(created_ng)
            undo_journal.append(_rollback)
        installed.append(res)
    return installed
