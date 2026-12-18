# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo 5.3.1 builders for mm workspaces, ring shanks, ring resizing & calibrated gems with Cycles dispersion."""

import json
import math

import bmesh
import bpy
from mathutils import Vector

from .jewelry_gem_math import build_gem_geometry, build_gem_seat_cutter
from .jewelry_math import (
    build_ring_shank_geometry,
    gem_dimensions_and_carat,
    mm_to_bu_scale,
    ring_crown_metrics,
    ring_inner_diameter_mm,
    ring_size_equivalents,
)
from .jewelry_spec import (
    ALLOY_SPECS,
    GEM_SPECIES_SPECS,
    JEWELRY_GEM_PROP,
    JEWELRY_RING_PROP,
    JEWELRY_SETTING_PROP,
)
from .materialx_io import sync_openpbr_to_principled
from .openpbr_spec import OPENPBR_PRESETS
from .refusal_codes import RefusalError


def scene_mm_scale(scene):
    """Return Blender units per mm honoring ``scene.unit_settings.scale_length``."""
    us = getattr(scene, "unit_settings", None)
    sl = float(us.scale_length) if (us is not None and us.system != "NONE" and us.scale_length > 0) else 1.0
    return mm_to_bu_scale(sl)


def setup_millimeter_scene(scene, *, update_views=True, undo_journal=None):
    """Configure Metric Millimeters & sub-mm viewport clipping/grid without rescaling existing objects."""
    us = scene.unit_settings
    prev_units = (us.system, us.length_unit)
    us.system = "METRIC"
    us.length_unit = "MILLIMETERS"
    # Never clobber scale_length (it rescales existing scene objects); adapt clip/grid to current scale_length.
    sc = scene_mm_scale(scene)
    clip_start = 0.5 * sc
    clip_end = 50000.0 * sc
    grid_scale = 1.0 * sc

    view_snaps = []
    updated_views = 0
    if update_views:
        wm = getattr(bpy.context, "window_manager", None)
        if wm is not None:
            for win in wm.windows:
                scr = getattr(win, "screen", None)
                if scr is None:
                    continue
                for area in scr.areas:
                    if area.type != "VIEW_3D":
                        continue
                    for sp in area.spaces:
                        if sp.type == "VIEW_3D":
                            ov = getattr(sp, "overlay", None)
                            view_snaps.append((sp, sp.clip_start, sp.clip_end, ov.grid_scale if ov else None))
                            sp.clip_start = clip_start
                            sp.clip_end = clip_end
                            if ov is not None:
                                ov.grid_scale = grid_scale
                            updated_views += 1

    if undo_journal is not None:
        def _rb(scn=scene, pu=prev_units, vs=view_snaps):
            scn.unit_settings.system, scn.unit_settings.length_unit = pu
            for sp_ref, cs, ce, gs in vs:
                try:
                    sp_ref.clip_start, sp_ref.clip_end = cs, ce
                    if gs is not None and getattr(sp_ref, "overlay", None) is not None:
                        sp_ref.overlay.grid_scale = gs
                except ReferenceError:
                    pass
        undo_journal.append(_rb)

    return {
        "unit_system": us.system,
        "length_unit": us.length_unit,
        "scale_length": float(us.scale_length),
        "clip_start_mm": 0.5,
        "grid_scale_mm": 1.0,
        "views_updated": updated_views,
    }


def ensure_alloy_material(alloy="GOLD_18K_YELLOW"):
    """Create (never overwrite an existing user material in-place) a calibrated precious-metal or wax/resin material."""
    key = str(alloy or "GOLD_18K_YELLOW").upper()
    spec = ALLOY_SPECS.get(key, ALLOY_SPECS["GOLD_18K_YELLOW"])
    name = f"Angelo_Metal_{key}"
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    base_preset = OPENPBR_PRESETS.get(spec["preset"], {})
    params = dict(base_preset)
    params["base_color"] = list(spec["color"])
    metalness = float(spec.get("metalness", 1.0))
    params["base_metalness"] = metalness
    if "roughness" in spec:
        params["specular_roughness"] = float(spec["roughness"])
    elif "specular_roughness" not in params:
        params["specular_roughness"] = 0.06 if metalness > 0.5 else 0.35
    sync_openpbr_to_principled(mat, params)
    mat.diffuse_color = tuple(spec["color"])
    mat.metallic = metalness
    mat.roughness = float(params["specular_roughness"])
    return mat


def ensure_gem_material(species="DIAMOND"):
    """Create (never mutate existing user materials) an optically accurate gem material with dispersion & volume absorption."""
    key = str(species or "DIAMOND").upper()
    spec = GEM_SPECIES_SPECS.get(key, GEM_SPECIES_SPECS["DIAMOND"])
    name = f"Angelo_Gem_{key}"
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    is_colored_trans = spec["trans"] > 0.5 and float(spec.get("abs_density", 0.0)) > 0.0
    params = dict(OPENPBR_PRESETS.get(key, {}))
    # Colored transparent gems use white specular surface + Volume Absorption (Beer-Lambert depth realism).
    params.update({
        "base_color": [0.99, 0.99, 1.0, 1.0] if is_colored_trans else list(spec["color"]),
        "base_metalness": 0.0,
        "specular_ior": float(spec["ior"]),
        "specular_roughness": 0.14 if key == "PEARL" else 0.008,
        "transmission_weight": float(spec["trans"]),
        "transmission_dispersion_scale": float(spec["disp"]),
        "transmission_dispersion_abbe_number": float(spec["abbe"]),
    })
    sync_openpbr_to_principled(mat, params)

    if is_colored_trans and mat.node_tree is not None:
        nt = mat.node_tree
        out_node = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
        if out_node is not None:
            vol = nt.nodes.new("ShaderNodeVolumeAbsorption")
            vol.location = (0, -240)
            vol.inputs["Color"].default_value = tuple(spec["color"])
            vol.inputs["Density"].default_value = float(spec["abs_density"])
            nt.links.new(vol.outputs["Volume"], out_node.inputs["Volume"])

    alpha = 0.55 if spec["trans"] > 0.5 else 1.0
    mat.diffuse_color = (spec["color"][0], spec["color"][1], spec["color"][2], alpha)
    mat.roughness = 0.02 if spec["trans"] > 0.5 else 0.14
    return mat


def _mesh_from_pydata(name, verts, faces, smooth=True, track_id=None):
    bm = bmesh.new()
    try:
        bm_v = [bm.verts.new(v) for v in verts]
        bm.verts.ensure_lookup_table()
        failed_faces = 0
        for f in faces:
            try:
                face = bm.faces.new([bm_v[i] for i in f])
                face.smooth = bool(smooth)
            except ValueError:
                failed_faces += 1
        if failed_faces > 0:
            raise RefusalError(f"Generated geometry '{name}' had {failed_faces} invalid/duplicate face(s)", code="INTERNAL_ERROR")
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        me = bpy.data.meshes.new(f"{name}_Mesh")
        bm.to_mesh(me)
        me.update()
        if callable(track_id):
            track_id(me)
        return me
    finally:
        bm.free()


def build_ring_object(scene, params, *, assign_material_now=True, track_id=None, undo_journal=None, link_to_scene=True):
    """Build a watertight parametric ring shank mesh object in ``scene`` honoring ``scale_length``."""
    inner_d = ring_inner_diameter_mm(params.get("size_system", "US"), params.get("size_value", "7"))
    eq = ring_size_equivalents(inner_d)
    prof = str(params.get("profile", "COMFORT_FIT")).upper()
    w_top = float(params.get("width_top_mm", 2.8))
    w_bot = float(params.get("width_bottom_mm", 2.2))
    t_top = float(params.get("thickness_top_mm", 2.2))
    t_bot = float(params.get("thickness_bottom_mm", 1.6))
    cath = float(params.get("cathedral_rise_mm", 2.0))
    r_seg = int(params.get("ring_segments", 96))
    p_seg = int(params.get("profile_segments", 24))
    sc = scene_mm_scale(scene)

    verts, faces = build_ring_shank_geometry(
        inner_diameter_mm=inner_d, profile=prof,
        width_top_mm=w_top, width_bottom_mm=w_bot,
        thickness_top_mm=t_top, thickness_bottom_mm=t_bot,
        cathedral_rise_mm=cath, ring_segments=r_seg, profile_segments=p_seg,
        unit_scale_m=sc,
    )
    name = str(params.get("ring_name") or f"Ring_{prof.title().replace('_', '')}")
    me = _mesh_from_pydata(name, verts, faces, smooth=True, track_id=track_id)
    obj = bpy.data.objects.new(name, me)
    if callable(track_id):
        track_id(obj)
    if link_to_scene:
        scene.collection.objects.link(obj)

    alloy = str(params.get("alloy", "GOLD_18K_YELLOW")).upper()
    if assign_material_now and params.get("assign_material", True):
        me.materials.append(ensure_alloy_material(alloy))

    crown = ring_crown_metrics(inner_d, prof, t_top, t_bot, cath)
    meta = {
        "size_system": str(params.get("size_system", "US")).upper(),
        "size_value": str(params.get("size_value", "7")),
        "inner_diameter_mm": inner_d,
        "equivalents": eq,
        "profile": prof,
        "width_top_mm": w_top, "width_bottom_mm": w_bot,
        "thickness_top_mm": t_top, "thickness_bottom_mm": t_bot,
        "cathedral_rise_mm": cath,
        "ring_segments": r_seg, "profile_segments": p_seg,
        "alloy": alloy,
        **crown,
    }
    obj[JEWELRY_RING_PROP] = json.dumps(meta)

    mm_info = setup_millimeter_scene(scene, undo_journal=undo_journal) if params.get("setup_mm_scene", False) else None
    return obj, {
        "object": obj.name,
        "inner_diameter_mm": inner_d,
        "equivalents": eq,
        "profile": prof,
        "alloy": alloy,
        **crown,
        "vertices": len(me.vertices),
        "faces": len(me.polygons),
        "millimeter_scene": mm_info,
    }


def resize_ring_object(scene, target_ring, params, *, writable_objs=None):
    """Resize an existing ring shank cleanly without distorting stone seats (lossless parametric rebuild or bore stretch)."""
    if target_ring is None or target_ring.type != "MESH":
        raise RefusalError("resize_ring requires a MESH target_ring", code="VALIDATION")
    new_d = ring_inner_diameter_mm(params.get("size_system", "US"), params.get("size_value", "7"))
    eq = ring_size_equivalents(new_d)
    sc = scene_mm_scale(scene)
    old_meta = {}
    if isinstance(target_ring.get(JEWELRY_RING_PROP), str):
        try:
            old_meta = json.loads(target_ring[JEWELRY_RING_PROP])
        except ValueError:
            old_meta = {}

    old_d = float(old_meta.get("inner_diameter_mm", 0.0))
    if old_meta and old_d > 0.0:
        prof = str(old_meta.get("profile", params.get("profile", "COMFORT_FIT"))).upper()
        w_top = float(old_meta.get("width_top_mm", params.get("width_top_mm", 2.8)))
        w_bot = float(old_meta.get("width_bottom_mm", params.get("width_bottom_mm", 2.2)))
        t_top = float(old_meta.get("thickness_top_mm", params.get("thickness_top_mm", 2.2)))
        t_bot = float(old_meta.get("thickness_bottom_mm", params.get("thickness_bottom_mm", 1.6)))
        cath = float(old_meta.get("cathedral_rise_mm", params.get("cathedral_rise_mm", 2.0)))
        r_seg = int(old_meta.get("ring_segments", params.get("ring_segments", 96)))
        p_seg = int(old_meta.get("profile_segments", params.get("profile_segments", 24)))
        verts, faces = build_ring_shank_geometry(
            inner_diameter_mm=new_d, profile=prof,
            width_top_mm=w_top, width_bottom_mm=w_bot,
            thickness_top_mm=t_top, thickness_bottom_mm=t_bot,
            cathedral_rise_mm=cath, ring_segments=r_seg, profile_segments=p_seg,
            unit_scale_m=sc,
        )
        bm = bmesh.new()
        try:
            bm_v = [bm.verts.new(v) for v in verts]
            for f in faces:
                face = bm.faces.new([bm_v[i] for i in f])
                face.smooth = True
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            bm.to_mesh(target_ring.data)
            target_ring.data.update()
        finally:
            bm.free()
        crown = ring_crown_metrics(new_d, prof, t_top, t_bot, cath)
        old_meta.update({
            "size_system": str(params.get("size_system", "US")).upper(),
            "size_value": str(params.get("size_value", "7")),
            "inner_diameter_mm": new_d, "equivalents": eq, **crown,
        })
        target_ring[JEWELRY_RING_PROP] = json.dumps(old_meta)
        delta_r_mm = 0.5 * (new_d - old_d)
    else:
        # Arbitrary imported mesh: radially offset vertices in XZ plane while preserving crown wall thickness.
        r_vals = [math.hypot(v.co.x, v.co.z) / sc for v in target_ring.data.vertices]
        old_d = 2.0 * min(r_vals) if r_vals else 17.32
        delta_r_mm = 0.5 * (new_d - old_d)
        dr_bu = delta_r_mm * sc
        for v in target_ring.data.vertices:
            rad = math.hypot(v.co.x, v.co.z)
            if rad > 1e-6:
                scale_r = max(0.1, (rad + dr_bu) / rad)
                v.co.x *= scale_r
                v.co.z *= scale_r
        target_ring.data.update()
        crown = ring_crown_metrics(new_d)

    # Optionally shift crown-mounted child/associated gems & settings rigidly by +delta_r along +Z.
    shifted = []
    if params.get("lock_crown_seats", True) and abs(delta_r_mm) > 1e-5:
        dz_bu = delta_r_mm * sc
        for o in scene.objects:
            if o == target_ring or o.parent not in (None, target_ring):
                continue
            if writable_objs is not None and o not in writable_objs:
                continue
            if o.get(JEWELRY_GEM_PROP) or o.get(JEWELRY_SETTING_PROP):
                if o.location.z > 0.0:
                    o.location.z += dz_bu
                    shifted.append(o.name)

    return target_ring, {
        "object": target_ring.name,
        "previous_diameter_mm": round(old_d, 4),
        "inner_diameter_mm": new_d,
        "delta_radius_mm": round(delta_r_mm, 4),
        "equivalents": eq,
        "shifted_crown_objects": shifted,
        **crown,
    }


def _auto_crown_location_mm(host_ring, cut, depth_mm, seat_clearance_mm=0.6):
    """Compute flush crown-mounted [x, y, z] mm coordinates for a gem seated atop ``host_ring``."""
    base_z = 11.4
    if host_ring is not None:
        if isinstance(host_ring.get(JEWELRY_RING_PROP), str):
            try:
                rm = json.loads(host_ring[JEWELRY_RING_PROP])
                crown_outer = float(rm.get("crown_outer_z_mm", 0.5 * float(rm.get("inner_diameter_mm", 17.32)) + float(rm.get("thickness_top_mm", 2.2))))
                if cut == "CABOCHON":
                    # Cabochon flat base sits directly on crown outer surface (+ tiny clearance).
                    base_z = crown_outer + max(0.0, float(seat_clearance_mm) * 0.25)
                else:
                    # Faceted girdle sits at crown_outer + pavilion depth (~0.72*d) + seat_clearance so culet clears finger bore.
                    base_z = crown_outer + 0.72 * float(depth_mm) + float(seat_clearance_mm) - 0.5 * float(rm.get("thickness_top_mm", 2.2))
                sc = scene_mm_scale(bpy.context.scene) if getattr(bpy.context, "scene", None) else 0.001
                loc_mm = host_ring.matrix_world.translation / max(1e-9, sc)
                return [round(float(loc_mm.x), 4), round(float(loc_mm.y), 4), round(float(loc_mm.z) + base_z, 4)]
            except ValueError:
                pass
        # Fallback to world bbox top of arbitrary mesh host
        sc = scene_mm_scale(bpy.context.scene) if getattr(bpy.context, "scene", None) else 0.001
        corners = [host_ring.matrix_world @ Vector(c) for c in host_ring.bound_box]
        top_z_mm = max(p.z for p in corners) / max(1e-9, sc)
        cx_mm = 0.5 * (min(p.x for p in corners) + max(p.x for p in corners)) / max(1e-9, sc)
        cy_mm = 0.5 * (min(p.y for p in corners) + max(p.y for p in corners)) / max(1e-9, sc)
        off_z = 0.0 if cut == "CABOCHON" else (0.5 * float(depth_mm) + float(seat_clearance_mm))
        return [round(cx_mm, 4), round(cy_mm, 4), round(top_z_mm + off_z, 4)]
    return [0.0, 0.0, 0.0]


def build_gem_object(scene, params, *, host_ring=None, assign_material_now=True, track_id=None, link_to_scene=True):
    """Build a calibrated faceted or cabochon gemstone + optional boolean seat cutter in ``scene``."""
    cut = str(params.get("cut", "ROUND_BRILLIANT")).upper()
    species = str(params.get("species", "DIAMOND")).upper()
    dims = gem_dimensions_and_carat(
        cut=cut, species=species,
        size_mm=params.get("size_mm"), length_mm=params.get("length_mm"), carat=params.get("carat"),
    )
    sc = scene_mm_scale(scene)
    verts, faces = build_gem_geometry(cut, dims["width_mm"], dims["length_mm"], dims["depth_mm"], unit_scale_m=sc)
    name = str(params.get("gem_name") or f"Gem_{cut.title().replace('_', '')}")
    me = _mesh_from_pydata(name, verts, faces, smooth=(cut == "CABOCHON"), track_id=track_id)
    gem_obj = bpy.data.objects.new(name, me)
    if callable(track_id):
        track_id(gem_obj)

    loc_mm = params.get("location_mm")
    if loc_mm is None:
        loc_mm = _auto_crown_location_mm(host_ring, cut, dims["depth_mm"], float(params.get("seat_clearance_mm", 0.6)))
    gem_obj.location = (float(loc_mm[0]) * sc, float(loc_mm[1]) * sc, float(loc_mm[2]) * sc)
    if link_to_scene:
        scene.collection.objects.link(gem_obj)

    if assign_material_now and params.get("assign_material", True):
        me.materials.append(ensure_gem_material(species))

    z_min_mm = min(v[2] for v in verts) / sc
    z_max_mm = max(v[2] for v in verts) / sc
    dims_full = {
        **dims,
        "location_mm": [round(float(c), 4) for c in loc_mm],
        "girdle_z_mm": round(float(loc_mm[2]), 4),
        "culet_z_mm": round(float(loc_mm[2]) + z_min_mm, 4),
        "table_z_mm": round(float(loc_mm[2]) + z_max_mm, 4),
    }
    gem_obj[JEWELRY_GEM_PROP] = json.dumps(dims_full)

    cutter_obj = None
    if params.get("create_cutter", True):
        c_verts, c_faces = build_gem_seat_cutter(
            cut=cut, width_mm=dims["width_mm"], length_mm=dims["length_mm"], depth_mm=dims["depth_mm"],
            clearance_mm=float(params.get("cutter_clearance_mm", 0.05)),
            light_hole_ratio=float(params.get("light_hole_ratio", 0.55)),
            unit_scale_m=sc,
        )
        c_name = f"{gem_obj.name}_Cutter"
        c_me = _mesh_from_pydata(c_name, c_verts, c_faces, smooth=False, track_id=track_id)
        cutter_obj = bpy.data.objects.new(c_name, c_me)
        if callable(track_id):
            track_id(cutter_obj)
        cutter_obj.display_type = "WIRE"
        cutter_obj.hide_render = True
        cutter_obj.location = gem_obj.location.copy()
        cutter_obj["angelo_jewelry_cutter"] = gem_obj.name
        cutter_obj[JEWELRY_SETTING_PROP] = json.dumps({"kind": "SEAT_CUTTER", "gem": gem_obj.name})
        if link_to_scene:
            scene.collection.objects.link(cutter_obj)

    return gem_obj, cutter_obj, {
        "object": gem_obj.name,
        "cutter": cutter_obj.name if cutter_obj is not None else None,
        "gem": dims_full,
        "vertices": len(me.vertices),
        "faces": len(me.polygons),
    }
