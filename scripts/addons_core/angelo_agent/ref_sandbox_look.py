# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Artist study shading (Default / Notan / Line Art), 6 studio lighting presets & reference camera/PNG capture."""

import json
import math

import bpy
from mathutils import Vector

from . import material_display_sync
from .action_context import _STAGED_COPY_RE
from .action_object_management import MASTER_COLLECTION
from .anime_char_shaders import srgb_to_linear_rgba
from .program_names import name_created
from .ref_sandbox_spec import (
    CAMERA_VIEWS,
    LIGHT_PRESET_RIGS,
    REF_LIGHT_PREFIX,
    REF_LOOK_PROP,
    SHADING_MODES,
)
from .v300_path_guard import require_write_path

_ORIG_MATS_PROP = "angelo_ref_orig_mats"
_OUTLINE_MOD = "Angelo_Ref_LineArt_Outline"
_NOTAN_MAT = "Angelo_Ref_Notan_Mat"
_PAPER_MAT = "Angelo_Ref_LineArt_Paper"
_INK_MAT = "Angelo_Ref_LineArt_Ink"


def _ensure_notan_material(shadow_threshold=0.48, *, context=None):
    staged = context is not None and hasattr(context, "track_id")
    mat = bpy.data.materials.new(_NOTAN_MAT) if staged else (bpy.data.materials.get(_NOTAN_MAT) or bpy.data.materials.new(_NOTAN_MAT))
    if staged:
        context.track_id(mat)
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    # Clean 2-tone value grouping working identically in EEVEE Next and Cycles.
    th = max(0.05, min(0.95, float(shadow_threshold)))
    lit_lin = srgb_to_linear_rgba((0.94, 0.93, 0.90, 1.0))
    sh_lin = srgb_to_linear_rgba((0.20, 0.21, 0.24, 1.0))
    sh_emit = 0.72
    delta = (
        max(0.02, lit_lin[0] * 0.92 - sh_lin[0] * sh_emit),
        max(0.02, lit_lin[1] * 0.92 - sh_lin[1] * sh_emit),
        max(0.02, lit_lin[2] * 0.92 - sh_lin[2] * sh_emit),
        1.0,
    )
    toon = tree.nodes.new("ShaderNodeBsdfToon")
    toon.component = "DIFFUSE"
    toon.inputs["Color"].default_value = delta
    toon.inputs["Size"].default_value = max(0.08, min(0.95, 1.05 - th))
    toon.inputs["Smooth"].default_value = 0.015

    fill = tree.nodes.new("ShaderNodeEmission")
    fill.inputs["Color"].default_value = sh_lin
    fill.inputs["Strength"].default_value = sh_emit

    add_n = tree.nodes.new("ShaderNodeAddShader")
    tree.links.new(toon.outputs["BSDF"], add_n.inputs[0])
    tree.links.new(fill.outputs["Emission"], add_n.inputs[1])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(add_n.outputs["Shader"], out.inputs["Surface"])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def _ensure_line_art_materials(*, context=None):
    staged = context is not None and hasattr(context, "track_id")
    paper = bpy.data.materials.new(_PAPER_MAT) if staged else (bpy.data.materials.get(_PAPER_MAT) or bpy.data.materials.new(_PAPER_MAT))
    ink = bpy.data.materials.new(_INK_MAT) if staged else (bpy.data.materials.get(_INK_MAT) or bpy.data.materials.new(_INK_MAT))
    for m in (paper, ink):
        if staged:
            context.track_id(m)
        m.use_nodes = True

    # Warm drawing paper with grazing-angle crease contour ink (EEVEE Next + Cycles identical;
    # immune to Solidify inverted-hull shell occlusion that darkens Cycles AO rays).
    pt = paper.node_tree
    pt.nodes.clear()
    lw = pt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.24
    ramp = pt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = "LINEAR"
    ramp.color_ramp.elements[0].position = 0.72
    ramp.color_ramp.elements[0].color = srgb_to_linear_rgba((0.96, 0.95, 0.92, 1.0))
    ramp.color_ramp.elements[1].position = 0.90
    ramp.color_ramp.elements[1].color = srgb_to_linear_rgba((0.16, 0.16, 0.18, 1.0))
    emit = pt.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = 0.95
    out = pt.nodes.new("ShaderNodeOutputMaterial")
    pt.links.new(lw.outputs["Facing"], ramp.inputs["Fac"])
    pt.links.new(ramp.outputs["Color"], emit.inputs["Color"])
    pt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    material_display_sync.sync(paper, material_display_sync.CREATED)

    # Flipped-normal Solidify silhouette ink material: visible ONLY to front-facing Camera rays
    # so AO / diffuse / shadow rays from the inner Paper surface pass straight through unimpeded!
    ink.use_backface_culling = True
    it = ink.node_tree
    it.nodes.clear()
    geom = it.nodes.new("ShaderNodeNewGeometry")
    lp = it.nodes.new("ShaderNodeLightPath")
    inv_bf = it.nodes.new("ShaderNodeMath")
    inv_bf.operation = "SUBTRACT"
    inv_bf.inputs[0].default_value = 1.0
    vis = it.nodes.new("ShaderNodeMath")
    vis.operation = "MULTIPLY"
    transp = it.nodes.new("ShaderNodeBsdfTransparent")
    i_emit = it.nodes.new("ShaderNodeEmission")
    i_emit.inputs["Color"].default_value = srgb_to_linear_rgba((0.12, 0.12, 0.14, 1.0))
    i_emit.inputs["Strength"].default_value = 0.90
    mix_s = it.nodes.new("ShaderNodeMixShader")
    it.links.new(geom.outputs["Backfacing"], inv_bf.inputs[1])
    it.links.new(lp.outputs["Is Camera Ray"], vis.inputs[0])
    it.links.new(inv_bf.outputs["Value"], vis.inputs[1])
    it.links.new(vis.outputs["Value"], mix_s.inputs["Fac"])
    it.links.new(transp.outputs["BSDF"], mix_s.inputs[1])
    it.links.new(i_emit.outputs["Emission"], mix_s.inputs[2])
    i_out = it.nodes.new("ShaderNodeOutputMaterial")
    it.links.new(mix_s.outputs["Shader"], i_out.inputs["Surface"])
    material_display_sync.sync(ink, material_display_sync.CREATED)
    return paper, ink


_STUDY_MAT_PREFIXES = (_NOTAN_MAT, _PAPER_MAT, _INK_MAT)


def _is_study_mat(mat):
    if mat is None:
        return False
    if mat.get("angelo_ref_study_mat"):
        return True
    return any(pfx in mat.name for pfx in _STUDY_MAT_PREFIXES)


def _read_orig_meta(obj):
    raw = obj.get(_ORIG_MATS_PROP)
    if not raw:
        return None
    try:
        data = json.loads(str(raw))
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _extract_orig_materials(obj):
    """Return preserved original material references (statelessly filtered from trailing slots)."""
    meta = _read_orig_meta(obj)
    mats = [m for m in obj.data.materials if not _is_study_mat(m)]
    if meta is None:
        names = [_STAGED_COPY_RE.sub("", m.name) if m is not None else "" for m in mats]
        poly_mats = [int(p.material_index) for p in obj.data.polygons] if len(mats) > 1 else None
        obj[_ORIG_MATS_PROP] = json.dumps({"count": len(mats), "names": names, "poly_mats": poly_mats})
        return mats, poly_mats
    if not mats:
        mats = [bpy.data.materials.get(nm) if nm else None for nm in (meta.get("names") or ())]
    return mats, meta.get("poly_mats")


def apply_study_shading(objects, *, shading="DEFAULT", shadow_threshold=0.48, line_width_mm=1.1, context=None):
    """Non-destructively switch mesh objects between ``DEFAULT``, ``NOTAN``, and ``LINE_ART``."""
    mode = str(shading or "DEFAULT").upper()
    if mode not in SHADING_MODES:
        raise ValueError(f"Unknown shading mode {shading!r}")
    meshes = [o for o in (objects or ()) if o is not None and o.type == "MESH" and o.data is not None]
    if not meshes:
        return {"shading": mode, "objects": []}

    notan_mat = _ensure_notan_material(shadow_threshold, context=context) if mode == "NOTAN" else None
    paper_mat, ink_mat = _ensure_line_art_materials(context=context) if mode == "LINE_ART" else (None, None)
    thick_m = max(0.0002, min(0.006, float(line_width_mm) * 0.001))

    updated = []
    for obj in meshes:
        orig_mats, poly_mats = _extract_orig_materials(obj)
        mod = obj.modifiers.get(_OUTLINE_MOD)
        if mode == "DEFAULT":
            if mod is not None:
                obj.modifiers.remove(mod)
            obj.data.materials.clear()
            for m in orig_mats:
                obj.data.materials.append(m)
            if poly_mats and len(poly_mats) == len(obj.data.polygons):
                obj.data.polygons.foreach_set("material_index", poly_mats)
            elif len(obj.data.polygons) > 0:
                obj.data.polygons.foreach_set("material_index", [0] * len(obj.data.polygons))
            if _ORIG_MATS_PROP in obj:
                del obj[_ORIG_MATS_PROP]
        elif mode == "NOTAN":
            if mod is not None:
                obj.modifiers.remove(mod)
            obj.data.materials.clear()
            obj.data.materials.append(notan_mat)
            for m in orig_mats:
                obj.data.materials.append(m)
            if len(obj.data.polygons) > 0:
                obj.data.polygons.foreach_set("material_index", [0] * len(obj.data.polygons))
        else:  # LINE_ART
            obj.data.materials.clear()
            obj.data.materials.append(paper_mat)
            obj.data.materials.append(ink_mat)
            for m in orig_mats:
                obj.data.materials.append(m)
            if len(obj.data.polygons) > 0:
                obj.data.polygons.foreach_set("material_index", [0] * len(obj.data.polygons))
            if mod is None:
                mod = obj.modifiers.new(_OUTLINE_MOD, "SOLIDIFY")
            mod.thickness = thick_m
            mod.offset = 1.0
            mod.use_flip_normals = True
            mod.use_rim = False
            mod.material_offset = 1
            if hasattr(mod, "thickness_clamp"):
                mod.thickness_clamp = 0.65
        obj[REF_LOOK_PROP] = mode
        updated.append(obj.name)
    return {"shading": mode, "shadow_threshold": round(float(shadow_threshold), 3),
            "line_width_mm": round(float(line_width_mm), 3), "objects": updated}


def _bounds_center_and_radius(objects):
    pts = []
    for o in objects:
        if o is None or o.type != "MESH":
            continue
        mw = o.matrix_world
        for c in o.bound_box:
            pts.append(mw @ Vector(c))
    if not pts:
        return Vector((0.0, 0.0, 1.0)), 0.85
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    center = (lo + hi) * 0.5
    radius = max((hi - lo).length * 0.5, 0.12)
    return center, radius


def _aim_object(obj, target):
    direction = (target - obj.location)
    if direction.length < 1e-6:
        return
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def apply_study_lighting(scene, target_objs, preset="REMBRANDT", *, context=None):
    """Place/update a clean 3-point study lighting rig around ``target_objs``."""
    pkey = str(preset or "REMBRANDT").upper()
    if pkey not in LIGHT_PRESET_RIGS:
        raise ValueError(f"Unknown lighting preset {preset!r}")
    az_d, el_d, key_e, fill_e, rim_e = LIGHT_PRESET_RIGS[pkey]
    center, radius = _bounds_center_and_radius(target_objs)
    dist = max(0.85, radius * 3.0)
    scale_e = max(0.12, (dist / 2.2) ** 2)

    specs = (
        ("Key", az_d, el_d, key_e * scale_e, (1.0, 0.98, 0.95), dist * 0.35),
        ("Fill", -az_d * 0.85 - 25.0, max(8.0, el_d * 0.4), fill_e * scale_e, (0.90, 0.94, 1.0), dist * 0.55),
        ("Rim", 180.0 - az_d * 0.4, 30.0, rim_e * scale_e, (0.96, 0.98, 1.0), dist * 0.30),
    )
    lights = []
    for role, az_deg, el_deg, energy, col, size in specs:
        lname = f"{REF_LIGHT_PREFIX}{role}"
        lobj = scene.objects.get(lname)
        if lobj is None or lobj.type != "LIGHT":
            ldata = bpy.data.lights.new(f"{lname}_Data", "AREA")
            lobj = bpy.data.objects.new(lname, ldata)
            if context is not None and hasattr(context, "track_id"):
                context.track_id(ldata); context.track_id(lobj); context.add_object(lobj, None)
                cn = name_created(context, lobj, lname, None, bpy.data.objects.get)
                context.extras.setdefault("named_memberships", {})[cn] = [MASTER_COLLECTION]
            else:
                scene.collection.objects.link(lobj)
        else:
            ldata = lobj.data
        ldata.type = "AREA"
        ldata.energy = float(energy)
        ldata.color = col
        ldata.size = float(size)
        az, el = math.radians(az_deg), math.radians(el_deg)
        # Front is -Y, +X is subject left.
        v_dir = Vector((math.cos(el) * math.sin(az), -math.cos(el) * math.cos(az), math.sin(el)))
        lobj.location = center + v_dir * dist
        _aim_object(lobj, center)
        lights.append(lobj.name)
    return {"lighting": pkey, "lights": lights}


def frame_reference_camera(scene, target_objs, *, camera_view="FRONT", lens_mm=50.0,
                           area=None, capture_path=None, resolution=768, context=None):
    """Frame the 3D viewport and/or studio camera on ``target_objs`` and optionally render PNG."""
    vkey = str(camera_view or "FRONT").upper()
    if vkey not in CAMERA_VIEWS:
        raise ValueError(f"Unknown camera view {camera_view!r}")
    center, radius = _bounds_center_and_radius(target_objs)
    angles = {
        "FRONT": (0.0, 5.0),
        "BACK": (180.0, 6.0),
        "LEFT": (-90.0, 5.0),
        "RIGHT": (90.0, 5.0),
        "PALM": (0.0, 4.0),
        "THUMB": (86.0, 4.0),
        "PINKY": (-86.0, 4.0),
    }
    az_d, el_d = angles[vkey]
    az, el = math.radians(az_d), math.radians(el_d)
    v_dir = Vector((math.cos(el) * math.sin(az), -math.cos(el) * math.cos(az), math.sin(el))).normalized()
    lens = max(20.0, min(135.0, float(lens_mm)))
    dist = radius * (lens / 24.0) * 1.35
    cam_loc = center + v_dir * dist

    if area is not None and area.type == "VIEW_3D":
        r3d = area.spaces.active.region_3d
        if r3d is not None:
            r3d.view_location = center
            r3d.view_distance = dist
            r3d.view_rotation = (center - cam_loc).to_track_quat("-Z", "Y")
            area.spaces.active.lens = lens

    cam_name = "Angelo_Ref_Camera"
    cam_obj = scene.objects.get(cam_name)
    if cam_obj is None or cam_obj.type != "CAMERA":
        cdata = bpy.data.cameras.new(f"{cam_name}_Data")
        cam_obj = bpy.data.objects.new(cam_name, cdata)
        if context is not None and hasattr(context, "track_id"):
            context.track_id(cdata); context.track_id(cam_obj); context.add_object(cam_obj, None)
            cn = name_created(context, cam_obj, cam_name, None, bpy.data.objects.get)
            context.extras.setdefault("named_memberships", {})[cn] = [MASTER_COLLECTION]
        else:
            scene.collection.objects.link(cam_obj)
    cam_obj.data.lens = lens
    cam_obj.location = cam_loc
    _aim_object(cam_obj, center)

    out_path = ""
    if capture_path:
        out_path = str(require_write_path(capture_path))
        prev_cam = scene.camera
        prev_res = (scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage)
        prev_fp = scene.render.filepath
        prev_fmt = scene.render.image_settings.file_format
        prev_eng = scene.render.engine
        cyc = getattr(scene, "cycles", None)
        prev_cyc = (
            (cyc.device, cyc.samples, cyc.use_denoising, cyc.max_bounces, cyc.transparent_max_bounces)
            if cyc is not None else None
        )
        try:
            scene.camera = cam_obj
            scene.render.resolution_x = int(resolution)
            scene.render.resolution_y = int(resolution)
            scene.render.resolution_percentage = 100
            scene.render.image_settings.file_format = "PNG"
            scene.render.filepath = out_path
            if cyc is not None:
                cyc.samples = 6
                cyc.use_denoising = False
                cyc.max_bounces = 2
                cyc.transparent_max_bounces = 4
            if bpy.app.background:
                scene.render.engine = "CYCLES"
                if cyc is not None:
                    cyc.device = "CPU"
            with bpy.context.temp_override(scene=scene):
                try:
                    bpy.ops.render.render(write_still=True)
                except RuntimeError:
                    scene.render.engine = "CYCLES"
                    bpy.ops.render.render(write_still=True)
        finally:
            scene.camera = prev_cam
            scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = prev_res
            scene.render.filepath = prev_fp
            scene.render.image_settings.file_format = prev_fmt
            scene.render.engine = prev_eng
            if cyc is not None and prev_cyc is not None:
                cyc.device, cyc.samples, cyc.use_denoising, cyc.max_bounces, cyc.transparent_max_bounces = prev_cyc

    return {
        "camera_view": vkey, "camera": cam_obj.name, "lens_mm": round(lens, 2),
        "location": [round(float(v), 4) for v in cam_loc],
        "look_at": [round(float(v), 4) for v in center],
        "capture_path": out_path,
    }
