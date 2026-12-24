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
from .anime_npr_shader_group import wire_dual_outputs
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


def _eevee_stepped_emit(tree, lo_pos, lo_col, hi_pos, hi_col, *, interp="CONSTANT", strength=1.12, albedo=0.32):
    """Build real-time EEVEE Diffuse -> ShaderToRGB -> ColorRamp -> Emission shader."""
    diff = tree.nodes.new("ShaderNodeBsdfDiffuse")
    diff.inputs["Color"].default_value = (albedo, albedo, albedo, 1.0)
    s2r = tree.nodes.new("ShaderNodeShaderToRGB")
    bw = tree.nodes.new("ShaderNodeRGBToBW")
    ramp = tree.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = interp
    e0, e1 = ramp.color_ramp.elements[0], ramp.color_ramp.elements[1]
    e0.position, e0.color = float(lo_pos), lo_col
    e1.position, e1.color = float(hi_pos), hi_col
    emit = tree.nodes.new("ShaderNodeEmission")
    emit.inputs["Strength"].default_value = float(strength)
    tree.links.new(diff.outputs["BSDF"], s2r.inputs["Shader"])
    tree.links.new(s2r.outputs["Color"], bw.inputs["Color"])
    tree.links.new(bw.outputs["Val"], ramp.inputs["Fac"])
    tree.links.new(ramp.outputs["Color"], emit.inputs["Color"])
    return emit


def _ensure_notan_material(shadow_threshold=0.48, *, context=None):
    staged = context is not None and hasattr(context, "track_id")
    mat = bpy.data.materials.new(_NOTAN_MAT) if staged else (bpy.data.materials.get(_NOTAN_MAT) or bpy.data.materials.new(_NOTAN_MAT))
    if staged:
        context.track_id(mat)
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    # High-contrast 2-tone value study (warm alabaster lit vs deep cool ink shadow) in EEVEE & Cycles.
    th = max(0.05, min(0.95, float(shadow_threshold)))
    lit_lin = srgb_to_linear_rgba((0.96, 0.95, 0.92, 1.0))
    sh_lin = srgb_to_linear_rgba((0.14, 0.16, 0.21, 1.0))
    sh_emit = 0.78
    delta = (
        max(0.02, lit_lin[0] * 0.95 - sh_lin[0] * sh_emit),
        max(0.02, lit_lin[1] * 0.95 - sh_lin[1] * sh_emit),
        max(0.02, lit_lin[2] * 0.95 - sh_lin[2] * sh_emit),
        1.0,
    )
    toon = tree.nodes.new("ShaderNodeBsdfToon")
    toon.component = "DIFFUSE"
    toon.inputs["Color"].default_value = delta
    toon.inputs["Size"].default_value = max(0.06, min(0.94, 1.02 - th))
    toon.inputs["Smooth"].default_value = 0.008

    fill = tree.nodes.new("ShaderNodeEmission")
    fill.inputs["Color"].default_value = sh_lin
    fill.inputs["Strength"].default_value = sh_emit

    add_n = tree.nodes.new("ShaderNodeAddShader")
    tree.links.new(toon.outputs["BSDF"], add_n.inputs[0])
    tree.links.new(fill.outputs["Emission"], add_n.inputs[1])

    e_emit = _eevee_stepped_emit(tree, 0.0, sh_lin, max(0.06, min(0.94, th * 0.92)), lit_lin,
                                 interp="CONSTANT", strength=1.22, albedo=0.20)
    wire_dual_outputs(tree, e_emit.outputs["Emission"], add_n.outputs["Shader"])
    material_display_sync.sync(mat, material_display_sync.CREATED)
    return mat


def _ensure_line_art_materials(*, ao_dist=0.14, context=None):
    staged = context is not None and hasattr(context, "track_id")
    paper = bpy.data.materials.new(_PAPER_MAT) if staged else (bpy.data.materials.get(_PAPER_MAT) or bpy.data.materials.new(_PAPER_MAT))
    ink = bpy.data.materials.new(_INK_MAT) if staged else (bpy.data.materials.get(_INK_MAT) or bpy.data.materials.new(_INK_MAT))
    for m in (paper, ink):
        if staged:
            context.track_id(m)
        m.use_nodes = True

    # Crisp sketchbook Line Art: bright warm drawing paper + soft cool shadow read for 3D cloth folds
    # + dark charcoal ink on fold crevices (AO) and grazing silhouettes (LayerWeight Facing).
    pt = paper.node_tree
    pt.nodes.clear()
    paper_lin = srgb_to_linear_rgba((0.97, 0.96, 0.93, 1.0))
    shade_lin = srgb_to_linear_rgba((0.76, 0.80, 0.86, 1.0))
    ink_lin = srgb_to_linear_rgba((0.07, 0.08, 0.11, 1.0))

    # Grazing contour ink factor (0 = flat facing camera, 1 = sharp silhouette/fold edge).
    lw = pt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.36
    edge_ramp = pt.nodes.new("ShaderNodeValToRGB")
    edge_ramp.color_ramp.interpolation = "LINEAR"
    e0, e1 = edge_ramp.color_ramp.elements[0], edge_ramp.color_ramp.elements[1]
    e0.position, e0.color = 0.48, (0.0, 0.0, 0.0, 1.0)
    e1.position, e1.color = 0.74, (1.0, 1.0, 1.0, 1.0)
    pt.links.new(lw.outputs["Facing"], edge_ramp.inputs["Fac"])

    ao = pt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 12
    ao.inputs["Distance"].default_value = float(max(0.04, min(0.40, ao_dist)))
    ao_ramp = pt.nodes.new("ShaderNodeValToRGB")
    ao_ramp.color_ramp.interpolation = "LINEAR"
    a0, a1 = ao_ramp.color_ramp.elements[0], ao_ramp.color_ramp.elements[1]
    a0.position, a0.color = 0.62, (0.96, 0.96, 0.96, 1.0)
    a1.position, a1.color = 0.94, (0.0, 0.0, 0.0, 1.0)
    pt.links.new(ao.outputs["AO"], ao_ramp.inputs["Fac"])

    # Combine grazing contour + fold crease ink via Maximum.
    ink_mask = pt.nodes.new("ShaderNodeMath")
    ink_mask.operation = "MAXIMUM"
    ink_mask.use_clamp = True
    pt.links.new(edge_ramp.outputs["Color"], ink_mask.inputs[0])
    pt.links.new(ao_ramp.outputs["Color"], ink_mask.inputs[1])

    # Subtle 2-tone paper-to-shadow base shader calibrated for crisp bright sketchbook white under AgX.
    toon = pt.nodes.new("ShaderNodeBsdfToon")
    toon.component = "DIFFUSE"
    toon.inputs["Color"].default_value = (
        max(0.02, paper_lin[0] * 1.45 - shade_lin[0] * 1.05),
        max(0.02, paper_lin[1] * 1.45 - shade_lin[1] * 1.05),
        max(0.02, paper_lin[2] * 1.45 - shade_lin[2] * 1.05),
        1.0,
    )
    toon.inputs["Size"].default_value = 0.56
    toon.inputs["Smooth"].default_value = 0.04
    base_fill = pt.nodes.new("ShaderNodeEmission")
    base_fill.inputs["Color"].default_value = shade_lin
    base_fill.inputs["Strength"].default_value = 1.45
    paper_shader = pt.nodes.new("ShaderNodeAddShader")
    pt.links.new(toon.outputs["BSDF"], paper_shader.inputs[0])
    pt.links.new(base_fill.outputs["Emission"], paper_shader.inputs[1])

    crease_ink = pt.nodes.new("ShaderNodeEmission")
    crease_ink.inputs["Color"].default_value = ink_lin
    crease_ink.inputs["Strength"].default_value = 0.96

    mix_paper_ink = pt.nodes.new("ShaderNodeMixShader")
    pt.links.new(ink_mask.outputs["Value"], mix_paper_ink.inputs["Fac"])
    pt.links.new(paper_shader.outputs["Shader"], mix_paper_ink.inputs[1])
    pt.links.new(crease_ink.outputs["Emission"], mix_paper_ink.inputs[2])

    ep_emit = _eevee_stepped_emit(pt, 0.16, shade_lin, 0.48, paper_lin, interp="LINEAR", strength=1.45, albedo=0.34)
    ep_mix = pt.nodes.new("ShaderNodeMixShader")
    pt.links.new(ink_mask.outputs["Value"], ep_mix.inputs["Fac"])
    pt.links.new(ep_emit.outputs["Emission"], ep_mix.inputs[1])
    pt.links.new(crease_ink.outputs["Emission"], ep_mix.inputs[2])
    wire_dual_outputs(pt, ep_mix.outputs["Shader"], mix_paper_ink.outputs["Shader"])
    material_display_sync.sync(paper, material_display_sync.CREATED)

    # Flipped-normal Solidify silhouette ink material: visible ONLY to front-facing Camera rays
    # so AO / diffuse / shadow rays from the inner Paper surface pass straight through unimpeded!
    ink.use_backface_culling = True
    if hasattr(ink, "use_backface_culling_shadow"):
        ink.use_backface_culling_shadow = True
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
    i_emit.inputs["Color"].default_value = ink_lin
    i_emit.inputs["Strength"].default_value = 0.98
    mix_s = it.nodes.new("ShaderNodeMixShader")
    it.links.new(geom.outputs["Backfacing"], inv_bf.inputs[1])
    it.links.new(lp.outputs["Is Camera Ray"], vis.inputs[0])
    it.links.new(inv_bf.outputs["Value"], vis.inputs[1])
    it.links.new(vis.outputs["Value"], mix_s.inputs["Fac"])
    it.links.new(transp.outputs["BSDF"], mix_s.inputs[1])
    it.links.new(i_emit.outputs["Emission"], mix_s.inputs[2])
    wire_dual_outputs(it, i_emit.outputs["Emission"], mix_s.outputs["Shader"])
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

    _c, radius = _bounds_center_and_radius(meshes)
    scale_f = max(0.35, min(2.4, radius / 0.42))
    notan_mat = _ensure_notan_material(shadow_threshold, context=context) if mode == "NOTAN" else None
    paper_mat, ink_mat = (
        _ensure_line_art_materials(ao_dist=0.14 * scale_f, context=context)
        if mode == "LINE_ART" else (None, None)
    )
    thick_m = max(0.0003, min(0.0065, float(line_width_mm) * 0.001 * scale_f))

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
            mod.use_even_offset = False
            mod.use_flip_normals = True
            mod.use_rim = False
            mod.material_offset = 1
            if hasattr(mod, "thickness_clamp"):
                mod.thickness_clamp = 0.55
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
        ("Key", az_d, el_d, key_e * scale_e, (1.0, 0.98, 0.95), dist * 0.22),
        ("Fill", -az_d * 0.85 - 25.0, max(8.0, el_d * 0.4), fill_e * scale_e, (0.90, 0.94, 1.0), dist * 0.40),
        ("Rim", 180.0 - az_d * 0.4, 30.0, rim_e * scale_e, (0.96, 0.98, 1.0), dist * 0.22),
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
        ldata.use_shadow = (role == "Key")
        if hasattr(ldata, "shadow_filter_radius"): ldata.shadow_filter_radius = 3.2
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
        "FRONT": (0.0, 5.0), "BACK": (180.0, 6.0), "LEFT": (-90.0, 5.0), "RIGHT": (90.0, 5.0),
        "PALM": (0.0, 4.0), "THUMB": (86.0, 4.0), "PINKY": (-86.0, 4.0),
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
            reg = next((r for r in area.regions if r.type == "WINDOW"), None)
            asp = (reg.width / max(1.0, float(reg.height))) if reg is not None else 1.0
            fwd = (center - cam_loc).normalized()
            right = fwd.cross(Vector((0.0, 0.0, 1.0)))
            right = right.normalized() if right.length > 1e-5 else Vector((1.0, 0.0, 0.0))
            r3d.view_location = center + right * (radius * 0.28)
            r3d.view_distance = dist * max(1.05, asp * 0.78)
            r3d.view_rotation = fwd.to_track_quat("-Z", "Y")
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
                cyc.samples, cyc.use_denoising = 6, False
                cyc.max_bounces, cyc.transparent_max_bounces = 2, 4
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


def apply_study_viewport_look(scene, area=None, shading="DEFAULT"):
    """Switch live 3D viewport into EEVEE rendered study lighting with studio backdrop."""
    mode = str(shading or "DEFAULT").upper()
    world = scene.world or bpy.data.worlds.get("Angelo_Ref_World") or bpy.data.worlds.new("Angelo_Ref_World")
    scene.world = world
    world.use_nodes = True
    wt = world.node_tree
    wt.nodes.clear()
    lp = wt.nodes.new("ShaderNodeLightPath")
    bg_lit = wt.nodes.new("ShaderNodeBackground")
    bg_cam = wt.nodes.new("ShaderNodeBackground")
    bg_lit.inputs["Color"].default_value = (0.04, 0.05, 0.07, 1.0)
    bg_lit.inputs["Strength"].default_value = 0.08 if mode != "DEFAULT" else 0.35
    bg_cam.inputs["Color"].default_value = (0.88, 0.85, 0.79, 1.0) if mode == "LINE_ART" else (0.018, 0.022, 0.030, 1.0)
    bg_cam.inputs["Strength"].default_value = 1.45 if mode == "LINE_ART" else 0.70
    mix = wt.nodes.new("ShaderNodeMixShader")
    wt.links.new(lp.outputs["Is Camera Ray"], mix.inputs["Fac"])
    wt.links.new(bg_lit.outputs["Background"], mix.inputs[1])
    wt.links.new(bg_cam.outputs["Background"], mix.inputs[2])
    wt.links.new(mix.outputs["Shader"], wt.nodes.new("ShaderNodeOutputWorld").inputs["Surface"])
    if area is not None and area.type == "VIEW_3D":
        if not bpy.app.background and scene.render.engine == "BLENDER_WORKBENCH":
            scene.render.engine = "BLENDER_EEVEE"
        eevee = getattr(scene, "eevee", None)
        if eevee is not None:
            for k, v in (("use_shadow_jitter_viewport", False), ("use_raytracing", False), ("shadow_ray_count", 4), ("shadow_step_count", 16)):
                if hasattr(eevee, k): setattr(eevee, k, v)
        sp = area.spaces.active
        sp.shading.type, sp.shading.use_scene_lights_render, sp.shading.use_scene_world_render = "RENDERED", True, True
        if hasattr(sp, "overlay"):
            sp.overlay.show_extras = sp.overlay.show_relationship_lines = sp.overlay.show_object_origins = False
