# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reversible Hair Flow Checker and Dual-View Silhouette Split helpers for ``hair_strip_uv_ops``."""

import math

import bpy
from mathutils import Euler

from . import live_windows

# Reversible Flow Checker state: object_name -> list of (slot_index, original_material_name_or_None)
_FLOW_CHECKER_SAVED = {}
_FLOW_CHECKER_MAT_NAME = "__Angelo_HairFlowChecker__"

# Reversible Dual-View Silhouette Split state: screen_name -> dict(area_ptr, prev_shading, prev_view)
_SILHOUETTE_SPLIT_STATE = {}


# ---------------------------------------------------------------------------
# Pillar 2b: Reversible Hair Flow Stripe Checker (Preview-Only)
# ---------------------------------------------------------------------------

def _get_or_create_flow_checker_material(uv_name=""):
    mat = bpy.data.materials.get(_FLOW_CHECKER_MAT_NAME)
    if mat is None:
        mat = bpy.data.materials.new(_FLOW_CHECKER_MAT_NAME)
        mat.use_nodes = True
        mat["angelo_preview_only"] = True
    tree = mat.node_tree
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (600, 0)
    emit = tree.nodes.new("ShaderNodeEmission")
    emit.location = (380, 0)

    if uv_name:
        coord = tree.nodes.new("ShaderNodeUVMap")
        coord.uv_map = uv_name
        uv_out = coord.outputs["UV"]
    else:
        coord = tree.nodes.new("ShaderNodeTexCoord")
        uv_out = coord.outputs["UV"]
    coord.location = (-540, 0)

    sep = tree.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-320, 0)
    tree.links.new(uv_out, sep.inputs["Vector"])

    # High-contrast vertical flow stripes along U + root(teal)-to-tip(coral) gradient along V
    wave = tree.nodes.new("ShaderNodeTexWave")
    wave.wave_type = "BANDS"
    wave.bands_direction = "X"
    wave.inputs["Scale"].default_value = 18.0
    wave.inputs["Distortion"].default_value = 0.0
    wave.location = (-120, 120)
    tree.links.new(uv_out, wave.inputs["Vector"])

    ramp = tree.nodes.new("ShaderNodeValToRGB")
    ramp.location = (-120, -140)
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0.10, 0.72, 0.78, 1.0)   # Root = Cyan/Teal
    ramp.color_ramp.elements[1].position = 1.0
    ramp.color_ramp.elements[1].color = (0.96, 0.34, 0.42, 1.0)   # Tip = Warm Coral
    tree.links.new(sep.outputs["Y"], ramp.inputs["Fac"])

    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs["Factor"].default_value = 0.65
    mix.location = (150, 0)
    tree.links.new(ramp.outputs["Color"], mix.inputs["A"])
    tree.links.new(wave.outputs["Color"], mix.inputs["B"])
    tree.links.new(mix.outputs["Result"], emit.inputs["Color"])
    tree.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    return mat


def is_flow_checker_active(obj=None):
    if obj is None:
        return bool(_FLOW_CHECKER_SAVED)
    return obj.name in _FLOW_CHECKER_SAVED


def clear_flow_checker(scene=None):
    """Idempotently restore all materials modified by Flow Checker and purge preview material."""
    restored = 0
    for obj_name, saved_slots in list(_FLOW_CHECKER_SAVED.items()):
        obj = bpy.data.objects.get(obj_name)
        if obj is not None and obj.type == "MESH" and obj.data is not None:
            mesh = obj.data
            if not saved_slots:
                mesh.materials.clear()
            else:
                for slot_i, mat_name in saved_slots:
                    if slot_i < len(mesh.materials):
                        mesh.materials[slot_i] = bpy.data.materials.get(mat_name) if mat_name else None
            restored += 1
        _FLOW_CHECKER_SAVED.pop(obj_name, None)
    pmat = bpy.data.materials.get(_FLOW_CHECKER_MAT_NAME)
    if pmat is not None and pmat.users == 0:
        bpy.data.materials.remove(pmat)
    return restored


def toggle_flow_checker(objs, *, enable=None, uv_name=""):
    """Enable or restore reversible Hair Flow Stripe preview on ``objs``."""
    objs = [o for o in objs if o is not None and o.type == "MESH" and o.data is not None and o.library is None]
    if not objs:
        clear_flow_checker()
        return {"active": False, "count": 0}
    currently = any(o.name in _FLOW_CHECKER_SAVED for o in objs)
    target_on = (not currently) if enable is None else bool(enable)
    if not target_on:
        n = clear_flow_checker()
        return {"active": False, "restored": n}

    pmat = _get_or_create_flow_checker_material(uv_name=uv_name)
    applied = 0
    for obj in objs:
        if obj.name in _FLOW_CHECKER_SAVED:
            continue
        mesh = obj.data
        saved = [(i, (m.name if m is not None else None)) for i, m in enumerate(mesh.materials)]
        _FLOW_CHECKER_SAVED[obj.name] = saved
        if len(mesh.materials) == 0:
            mesh.materials.append(pmat)
        else:
            for i in range(len(mesh.materials)):
                mesh.materials[i] = pmat
        applied += 1
    return {"active": True, "count": applied}


# ---------------------------------------------------------------------------
# Pillar 1b: Safe Dual-View Silhouette Split (live_windows-compliant)
# ---------------------------------------------------------------------------

def clear_silhouette_split():
    """Idempotently clean up any tracked Dual-View Silhouette Split references."""
    _SILHOUETTE_SPLIT_STATE.clear()


def toggle_silhouette_split(window, area, *, axis="FRONT"):
    """Toggle a synchronized Front/Back flat silhouette pane beside the active 3D viewport."""
    if window is None or area is None or area.type != "VIEW_3D" or bpy.app.background:
        return {"active": False, "reason": "Requires an interactive 3D Viewport"}
    screen = window.screen
    if screen is None:
        return {"active": False, "reason": "Window has no active screen"}
    key = screen.name
    existing = _SILHOUETTE_SPLIT_STATE.get(key)
    if existing is not None:
        # Attempt to join/close only the exact area we created
        target_ptr = existing.get("created_area_ptr")
        sil_area = next((a for a in live_windows.areas(window) if a.as_pointer() == target_ptr), None)
        orig_area = next((a for a in live_windows.areas(window) if a.as_pointer() == existing.get("origin_area_ptr")), None)
        _SILHOUETTE_SPLIT_STATE.pop(key, None)
        if sil_area is not None and orig_area is not None:
            try:
                with bpy.context.temp_override(window=window, screen=screen, area=sil_area):
                    bpy.ops.screen.area_close()
            except RuntimeError:
                pass
        return {"active": False, "restored": True}

    before_ptrs = {a.as_pointer() for a in live_windows.areas(window)}
    try:
        with bpy.context.temp_override(window=window, screen=screen, area=area):
            bpy.ops.screen.area_split(direction="VERTICAL", factor=0.35)
    except RuntimeError as exc:
        return {"active": False, "reason": str(exc)}

    new_area = next((a for a in live_windows.areas(window) if a.as_pointer() not in before_ptrs and a.type == "VIEW_3D"), None)
    if new_area is None:
        return {"active": False, "reason": "Split did not create a 3D viewport"}

    space = new_area.spaces.active
    space.shading.type = "SOLID"
    space.shading.light = "FLAT"
    space.shading.color_type = "SINGLE"
    space.shading.single_color = (0.06, 0.06, 0.08)
    space.shading.background_type = "VIEWPORT"
    space.shading.background_color = (0.90, 0.91, 0.94)
    space.overlay.show_overlays = False
    r3d = space.region_3d
    if r3d is not None:
        r3d.view_perspective = "ORTHO"
        if axis == "BACK":
            r3d.view_rotation = Euler((math.pi * 0.5, 0.0, math.pi), "XYZ").to_quaternion()
        elif axis == "RIGHT":
            r3d.view_rotation = Euler((math.pi * 0.5, 0.0, math.pi * 0.5), "XYZ").to_quaternion()
        else:
            r3d.view_rotation = Euler((math.pi * 0.5, 0.0, 0.0), "XYZ").to_quaternion()

    _SILHOUETTE_SPLIT_STATE[key] = {
        "origin_area_ptr": area.as_pointer(),
        "created_area_ptr": new_area.as_pointer(),
        "axis": axis,
    }
    return {"active": True, "axis": axis}
