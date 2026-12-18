# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender action handlers for Jewelry Studio card (smart targeting, heatmap view, macro studio & exports)."""

import math
from pathlib import Path

import bmesh
import bpy

from . import (
    jewelry_build_ops as jbuild,
    jewelry_export_ops as jexp,
    jewelry_pave_engrave_ops as jpave,
    jewelry_preflight_ops as jpre,
    jewelry_setting_ops as jset,
    studio_command_palette as pal,
    v260_card_ctx as card_ctx,
)
from .action_spatial import world_bounds
from .action_studio_spec import STUDIO_PRESET_CONFIGS, compute_softbox_specs, compute_studio_framing
from .jewelry_spec import JEWELRY_GEM_PROP, JEWELRY_RING_PROP
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

_TITLE = n_("Jewelry Studio")
_MSG_ERR = n_("Could not run jewelry tool: {reason}")
_STUDIO_PREFIX = "JewelryStudio"


def _is_ring(o):
    return bool(o and o.type == "MESH" and JEWELRY_RING_PROP in o)


def _is_gem(o):
    return bool(o and o.type == "MESH" and JEWELRY_GEM_PROP in o and not o.get("angelo_jewelry_cutter"))


def _is_cutter(o):
    return bool(o and o.get("angelo_jewelry_cutter"))


def _is_studio(o):
    if not o:
        return False
    nm = o.name
    return bool(o.get("angelo_studio_prop") or nm.startswith(("Studio_", f"{_STUDIO_PREFIX}_")))


def detect_ring_gem(scene, active_obj, selected):
    """Detect the best ring and gemstone targets (active -> selected -> scene)."""
    ordered = []
    for o in ([active_obj] + list(selected) + (list(scene.objects) if scene else [])):
        if o is not None and o not in ordered and not getattr(o, "hide_viewport", False):
            ordered.append(o)
    ring_o = next((o for o in ordered if _is_ring(o)), None)
    gem_o = next((o for o in ordered if _is_gem(o)), None)
    return ring_o, gem_o


def resolve_metal_targets(scene, active_obj, selected):
    """Select only castable metal meshes (never gems, cutters, or studio cyclorama/lights)."""
    sel_metals = [o for o in selected if o and o.type == "MESH" and not _is_gem(o) and not _is_cutter(o) and not _is_studio(o)]
    if sel_metals:
        return sel_metals
    if active_obj and active_obj.type == "MESH" and not _is_gem(active_obj) and not _is_cutter(active_obj) and not _is_studio(active_obj):
        return [active_obj]
    if scene is None:
        return []
    return [o for o in scene.objects
            if o.type == "MESH" and not o.hide_viewport and not _is_gem(o) and not _is_cutter(o) and not _is_studio(o)]


def _select_objects(scene, view_layer, objs, active=None):
    vl = view_layer or (scene.view_layers[0] if scene and scene.view_layers else getattr(bpy.context, "view_layer", None))
    if vl is None:
        return
    try:
        vl.update()
    except RuntimeError:
        pass
    for o in list(vl.objects):
        if o is None:
            continue
        try:
            o.select_set(False)
        except RuntimeError:
            pass
    valid = [o for o in objs if o is not None and o.name in vl.objects]
    for o in valid:
        try:
            o.select_set(True)
        except RuntimeError:
            pass
    act = active if (active is not None and active.name in vl.objects) else (valid[0] if valid else None)
    if act is not None:
        vl.objects.active = act


def _iter_view3d_spaces(window):
    screens = []
    if window is not None and getattr(window, "screen", None) is not None:
        screens.append(window.screen)
    elif getattr(bpy.context, "screen", None) is not None:
        screens.append(bpy.context.screen)
    for scr in screens:
        for area in scr.areas:
            if area.type == "VIEW_3D":
                for sp in area.spaces:
                    if sp.type == "VIEW_3D":
                        yield sp


def is_heatmap_shading(window, saved_shading):
    if saved_shading:
        return True
    for sp in _iter_view3d_spaces(window):
        sh = getattr(sp, "shading", None)
        if sh and sh.type == "SOLID" and sh.color_type == "VERTEX":
            return True
    return False


def set_heatmap_shading(window, enable, saved_shading):
    """Switch 3D View shading to Solid/Attribute (RNA 'VERTEX') to display wall-thickness heatmap, or restore prior."""
    changed = 0
    for sp in _iter_view3d_spaces(window):
        sh = getattr(sp, "shading", None)
        if sh is None:
            continue
        key = sp.as_pointer()
        if enable:
            if key not in saved_shading:
                saved_shading[key] = (sh.type, sh.color_type)
            sh.type = "SOLID"
            sh.color_type = "VERTEX"
            changed += 1
        else:
            prev = saved_shading.pop(key, None)
            if prev is not None:
                sh.type, sh.color_type = prev
                changed += 1
            elif sh.type == "SOLID" and sh.color_type == "VERTEX":
                sh.color_type = "MATERIAL"
                changed += 1
    if not enable:
        saved_shading.clear()
    return changed


def _build_macro_studio_live(scene):
    """Build a calibrated JEWELRY_MACRO lighting + 105 mm camera + Cycles dispersion rig for scene jewelry."""
    for o in list(scene.objects):
        if o.name.startswith(f"{_STUDIO_PREFIX}_") or o.get("angelo_studio_prop"):
            data = o.data
            bpy.data.objects.remove(o, do_unlink=True)
            if data is not None and getattr(data, "users", 1) == 0:
                coll = {"MESH": bpy.data.meshes, "LIGHT": bpy.data.lights, "CAMERA": bpy.data.cameras}.get(
                    getattr(data, "id_type", ""), None)
                if coll is not None:
                    coll.remove(data)

    subjects = [o for o in scene.objects if o.type == "MESH" and not o.hide_viewport and not _is_cutter(o) and not _is_studio(o)]
    if not subjects:
        raise RefusalError("Build a ring or gemstone first before setting up the macro studio.", code="VALIDATION")
    deps = scene.view_layers[0].depsgraph if scene.view_layers else bpy.context.evaluated_depsgraph_get()
    bmin, bmax = [math.inf] * 3, [-math.inf] * 3
    for o in subjects:
        lo, hi = world_bounds(o, deps, require_geometry=False)
        for i in range(3):
            bmin[i], bmax[i] = min(bmin[i], lo[i]), max(bmax[i], hi[i])

    cfg = STUDIO_PRESET_CONFIGS["JEWELRY_MACRO"]
    lens_mm, az_deg, el_deg, fill = 105.0, 35.0, 22.0, 0.72
    framing = compute_studio_framing(
        bmin, bmax, lens=lens_mm, azimuth_deg=az_deg, elevation_deg=el_deg,
        fill_ratio=fill, res_x=scene.render.resolution_x, res_y=scene.render.resolution_y,
    )
    cam_d = bpy.data.cameras.new(f"{_STUDIO_PREFIX}_Camera")
    cam_d.lens = lens_mm
    cam_d.clip_start, cam_d.clip_end = float(framing["clip_start"]), float(framing["clip_end"])
    cam_o = bpy.data.objects.new(f"{_STUDIO_PREFIX}_Camera", cam_d)
    cam_o.location = framing["camera_location"]
    cam_o.rotation_mode = "XYZ"
    cam_o.rotation_euler = framing["camera_rotation"]
    cam_o["angelo_studio_prop"] = True
    scene.collection.objects.link(cam_o)
    scene.camera = cam_o

    floor_z = bmin[2] - max(1e-6, 1e-4 * framing["span"])
    bd_size = max(6.0 * framing["span"], 2.4 * framing["distance"])
    bd_m = bpy.data.meshes.new(f"{_STUDIO_PREFIX}_Floor")
    bm = bmesh.new()
    try:
        hw = 0.5 * bd_size
        bm.faces.new((bm.verts.new((-hw, -hw, 0.0)), bm.verts.new((hw, -hw, 0.0)),
                      bm.verts.new((hw, hw, 0.0)), bm.verts.new((-hw, hw, 0.0))))
        bm.to_mesh(bd_m)
    finally:
        bm.free()
    bd_mat = bpy.data.materials.new(f"{_STUDIO_PREFIX}_BackdropMat")
    bd_mat.use_nodes = True
    bsdf = next((n for n in bd_mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = tuple(cfg["backdrop_color"])
        bsdf.inputs["Roughness"].default_value = 0.88
    bd_m.materials.append(bd_mat)
    bd_o = bpy.data.objects.new(f"{_STUDIO_PREFIX}_Floor", bd_m)
    bd_o.location = (framing["center"][0], framing["center"][1], floor_z)
    bd_o["angelo_studio_prop"] = True
    scene.collection.objects.link(bd_o)

    specs = compute_softbox_specs(framing["center"], framing["radius"], framing["distance"],
                                  az_deg, "JEWELRY_MACRO", _STUDIO_PREFIX)
    for sp in specs:
        ld = bpy.data.lights.new(sp["name"], "AREA")
        ld.shape, ld.size, ld.size_y = "RECTANGLE", float(sp["size"]), float(sp["size_y"])
        ld.energy, ld.color = float(sp["energy"]), tuple(sp["color"])
        lo_o = bpy.data.objects.new(sp["name"], ld)
        lo_o.location, lo_o.rotation_mode, lo_o.rotation_euler = sp["location"], "XYZ", sp["rotation"]
        lo_o["angelo_studio_prop"] = True
        scene.collection.objects.link(lo_o)

    engine_prop = scene.render.bl_rna.properties.get("engine")
    if engine_prop and "CYCLES" in {it.identifier for it in engine_prop.enum_items}:
        scene.render.engine = "CYCLES"
    if hasattr(scene, "cycles"):
        scene.cycles.max_bounces = max(int(getattr(scene.cycles, "max_bounces", 12)), 24)
        scene.cycles.transmission_bounces = max(int(getattr(scene.cycles, "transmission_bounces", 12)), 24)
        scene.cycles.glossy_bounces = max(int(getattr(scene.cycles, "glossy_bounces", 4)), 16)
    try:
        scene.view_settings.view_transform = "AgX"
    except (TypeError, ValueError):
        pass
    return {"camera": cam_o.name, "lights": len(specs), "engine": scene.render.engine}


def apply_action(action, params, *, window, scene, view_layer, active_obj, selected, saved_shading):
    """Execute one Jewelry Studio card action and return ``(ok, notice_kind, title, body)``."""
    p = params or {}
    alloy = p.get("alloy", "GOLD_18K_YELLOW")
    ring_o, gem_o = detect_ring_gem(scene, active_obj, selected)

    try:
        if action == "setup_mm":
            info = jbuild.setup_millimeter_scene(scene)
            card_ctx.push_undo(iface_(_TITLE))
            return (True, "success", rpt_(n_("Millimeter workspace ready (0.5 mm clip, 1 mm grid).")),
                    rpt_(n_("Updated {n} viewport views."), n=info["views_updated"]))

        if action == "build_ring":
            obj_r, info = jbuild.build_ring_object(scene, {
                "size_system": p.get("size_system", "US"), "size_value": p.get("size_value", "7"),
                "profile": p.get("profile", "COMFORT_FIT"), "alloy": alloy,
                "width_top_mm": p.get("width_top_mm", 2.8), "width_bottom_mm": p.get("width_bottom_mm", 2.2),
                "thickness_top_mm": p.get("thickness_top_mm", 2.2), "thickness_bottom_mm": p.get("thickness_bottom_mm", 1.6),
                "cathedral_rise_mm": p.get("cathedral_rise_mm", 2.0), "setup_mm_scene": True,
            })
            _select_objects(scene, view_layer, [obj_r], active=obj_r)
            card_ctx.push_undo(iface_(_TITLE))
            eq = info["equivalents"]
            return (True, "success",
                    rpt_(n_("Built {name} ({d:.2f} mm ID)."), name=obj_r.name, d=info["inner_diameter_mm"]),
                    rpt_(n_("US {us} · EU {eu} · UK {uk} · JP {jp} · Crown Z +{cz:.2f} mm"),
                         us=eq["US"], eu=eq["EU"], uk=eq["UK"], jp=eq["JP"], cz=info["crown_outer_z_mm"]))

        if action == "resize_ring":
            target_r = ring_o or (active_obj if (active_obj and active_obj.type == "MESH") else None)
            if target_r is None:
                raise RefusalError("Select or build a ring shank to resize.", code="VALIDATION")
            _r, info = jbuild.resize_ring_object(scene, target_r, {
                "size_system": p.get("size_system", "US"), "size_value": p.get("size_value", "7"),
                "profile": p.get("profile", "COMFORT_FIT"), "alloy": alloy,
                "width_top_mm": p.get("width_top_mm", 2.8), "width_bottom_mm": p.get("width_bottom_mm", 2.2),
                "thickness_top_mm": p.get("thickness_top_mm", 2.2), "thickness_bottom_mm": p.get("thickness_bottom_mm", 1.6),
                "cathedral_rise_mm": p.get("cathedral_rise_mm", 2.0), "lock_crown_seats": True,
            })
            _select_objects(scene, view_layer, [target_r], active=target_r)
            card_ctx.push_undo(iface_(_TITLE))
            return (True, "success",
                    rpt_(n_("Resized {name} to {d:.2f} mm ID."), name=target_r.name, d=info["inner_diameter_mm"]),
                    rpt_(n_("Shifted {n} crown seat attachments by {dz:+.2f} mm."),
                         n=len(info.get("shifted_crown_objects", ())), dz=info.get("delta_radius_mm", 0.0)))

        if action == "macro_studio":
            info = _build_macro_studio_live(scene)
            card_ctx.push_undo(iface_(_TITLE))
            return (True, "success",
                    rpt_(n_("Macro jewelry studio ready ({cam})."), cam=info["camera"]),
                    rpt_(n_("Engine: {eng} · {n} specular softboxes · 24 transmission bounces."),
                         eng=info["engine"], n=info["lights"]))

        if action == "build_gem":
            g_params = {"cut": p.get("cut", "ROUND_BRILLIANT"), "species": p.get("species", "DIAMOND"), "create_cutter": True}
            if p.get("gem_unit") == "CT":
                g_params["carat"] = float(p.get("gem_value", 1.0))
            else:
                g_params["size_mm"] = float(p.get("gem_value", 6.5))
            new_gem, _cut, info = jbuild.build_gem_object(scene, g_params, host_ring=ring_o)
            _select_objects(scene, view_layer, [new_gem], active=new_gem)
            card_ctx.push_undo(iface_(_TITLE))
            g = info["gem"]
            body = (rpt_(n_("Auto-seated atop {ring} crown (+Z)."), ring=ring_o.name)
                    if ring_o else rpt_(n_("Centered at origin with hidden boolean cutter.")))
            return (True, "success",
                    rpt_(n_("Added {name} ({w:.2f} mm, {ct:.2f} ct)."), name=new_gem.name, w=g["width_mm"], ct=g["carat"]),
                    body)

        if action == "seat_cut":
            if ring_o is None or gem_o is None:
                raise RefusalError("Build both a ring and a gemstone before cutting a seat.", code="VALIDATION")
            _objs, info = jset.apply_setting_operation(scene, {"operation": "SEAT_CUT"}, gem_obj=gem_o, host_obj=ring_o)
            card_ctx.push_undo(iface_(_TITLE))
            return (True, "success",
                    rpt_(n_("Cut gem seat into {ring}."), ring=ring_o.name),
                    rpt_(n_("Boolean modifier '{mod}' linked to {gem} cutter."), mod=info["modifier"], gem=gem_o.name))

        if action == "prong_head":
            head_o, info = jset.build_prong_head(scene, {
                "prong_count": int(p.get("prong_count", 6)),
                "prong_diameter_mm": float(p.get("prong_diameter_mm", 0.90)),
                "alloy": alloy, "gallery_rail": True, "cut_gem_seats": bool(gem_o),
            }, gem_obj=gem_o)
            _select_objects(scene, view_layer, [head_o], active=head_o)
            card_ctx.push_undo(iface_(_TITLE))
            return (True, "success",
                    rpt_(n_("Built {n}-prong head '{name}'."), n=info["prong_count"], name=head_o.name),
                    rpt_(n_("Unioned watertight basket for {cut} cut."), cut=info.get("cut", "ROUND_BRILLIANT")))

        if action == "bezel_setting":
            bez_o, info = jset.build_bezel_setting(scene, {
                "bezel_wall_mm": float(p.get("bezel_wall_mm", 0.80)),
                "alloy": alloy, "open_for_setting": True,
            }, gem_obj=gem_o)
            _select_objects(scene, view_layer, [bez_o], active=bez_o)
            card_ctx.push_undo(iface_(_TITLE))
            return (True, "success",
                    rpt_(n_("Built open tapered bezel '{name}'."), name=bez_o.name),
                    rpt_(n_("Wall {w:.2f} mm · matched to {cut} contour."), w=info["bezel_wall_mm"], cut=info.get("cut", "ROUND_BRILLIANT")))

        if action == "pave_curve":
            curve_o = next((o for o in ([active_obj] + list(selected)) if o and o.type == "CURVE"), None)
            gems, pr_o, _cut, info = jset.build_pave_curve(scene, {
                "pave_mode": p.get("pave_mode", "AUTO"), "gem_cut": p.get("cut", "ROUND_BRILLIANT"),
                "gem_species": p.get("species", "DIAMOND"),
                "start_gem_mm": float(p.get("pave_stone_mm", 1.50)),
                "end_gem_mm": float(p.get("pave_stone_mm", 1.50)),
                "gap_mm": float(p.get("pave_gap_mm", 0.20)), "alloy": alloy,
                "add_shared_prongs": True, "create_cutters": True,
            }, curve_obj=curve_o, host_obj=ring_o, gem_obj=gem_o)
            _select_objects(scene, view_layer, ([pr_o] if pr_o else []) + list(gems), active=pr_o or (gems[0] if gems else None))
            card_ctx.push_undo(iface_(_TITLE))
            return (True, "success",
                    rpt_(n_("Placed {n} pave stones ({ct:.2f} ct)."), n=info["stone_count"], ct=info["total_carat"]),
                    rpt_(n_("Mode: {mode} · paired castable shared prongs & cutters added."), mode=info.get("pave_mode", "AUTO")))

        if action == "ring_engrave":
            eng_o, info = jpave.build_ring_engraving(scene, {
                "engrave_text": p.get("engrave_text", "18K ANGELO"),
                "engrave_inside": bool(p.get("engrave_inside", True)),
                "apply_boolean": bool(p.get("engrave_boolean", True)),
                "alloy": alloy,
            }, host_obj=ring_o)
            _select_objects(scene, view_layer, [ring_o or eng_o], active=ring_o or eng_o)
            card_ctx.push_undo(iface_(_TITLE))
            body = (rpt_(n_("Boolean engraved into {ring}."), ring=ring_o.name)
                    if info.get("boolean_attached") and ring_o
                    else rpt_(n_("Created conformed text mesh '{name}'."), name=eng_o.name))
            return (True, "success", rpt_(n_("Engraved '{txt}'."), txt=info["text"]), body)

        if action == "preflight":
            targets = resolve_metal_targets(scene, active_obj, selected)
            if not targets:
                raise RefusalError("No castable metal meshes found to audit.", code="VALIDATION")
            res = jpre.run_preflight_or_weight(
                scene, targets, alloy=alloy, min_wall_mm=float(p.get("min_wall_mm", 0.60)),
                shrinkage_pct=float(p.get("shrinkage_pct", 2.5)), create_heatmap=True,
            )
            set_heatmap_shading(window, True, saved_shading)
            card_ctx.push_undo(iface_(_TITLE))
            verdict = iface_(n_("Castable")) if res["all_castable"] else iface_(n_("Review thin walls/manifold"))
            min_w = min((a["min_wall_mm"] for a in res["audits"]), default=0.0)
            thin_n = sum(a["thin_face_count"] for a in res["audits"])
            si_n = sum(a["self_intersections"] for a in res["audits"])
            return (True, "success" if res["all_castable"] else "warn",
                    rpt_(n_("{verdict}: {wt:.2f} g ({alloy})."),
                         verdict=verdict, wt=res["selected_alloy_weight_g"], alloy=res["alloy_label"]),
                    rpt_(n_("Min wall {mw:.2f} mm · {tf} thin faces · {si} self-int · {vol:.1f} mm³ (Heatmap ON)"),
                         mw=min_w, tf=thin_n, si=si_n, vol=res["total_volume_mm3"]))

        if action == "toggle_heatmap":
            currently_on = is_heatmap_shading(window, saved_shading)
            set_heatmap_shading(window, not currently_on, saved_shading)
            msg = n_("Wall-thickness heatmap hidden (viewport restored).") if currently_on else n_("Wall-thickness heatmap shown (Solid/Attribute).")
            return (True, "success", iface_(msg), "")

        if action == "thicken_walls":
            targets = resolve_metal_targets(scene, active_obj, selected)
            if not targets:
                raise RefusalError("No castable metal meshes found to thicken.", code="VALIDATION")
            res = jpre.thicken_thin_walls(scene, targets, min_wall_mm=float(p.get("min_wall_mm", 0.60)))
            card_ctx.push_undo(iface_(_TITLE))
            return (True, "success",
                    rpt_(n_("Thickened {n} thin-wall meshes to {mw:.2f} mm."),
                         n=len(res["modified"]), mw=res["min_wall_mm"]),
                    rpt_(n_("Re-run Preflight to verify updated wall thickness.")))

        if action == "spec_report":
            targets = resolve_metal_targets(scene, active_obj, selected) or None
            out_dir = pal.resolve_project_output_dir("Exports/Jewelry", custom_path=p.get("output_dir", ""))
            rep = jexp.generate_spec_report(
                scene, targets, alloy=alloy, min_wall_mm=float(p.get("min_wall_mm", 0.60)),
                shrinkage_pct=float(p.get("shrinkage_pct", 2.5)), output_dir=out_dir, report_format="ALL",
            )
            ms = rep["metal_summary"]
            wt18 = ms["weights_g"].get("GOLD_18K_YELLOW", 0.0)
            wtpt = ms["weights_g"].get("PLATINUM_950", 0.0)
            wtag = ms["weights_g"].get("SILVER_925", 0.0)
            return (True, "success",
                    rpt_(n_("BOM Saved: {st} stones ({ct:.2f} ct), {wt:.2f} g ({alloy})."),
                         st=rep["stone_count"], ct=rep["total_carat"],
                         wt=ms["selected_alloy_weight_g"], alloy=ms["alloy_label"]),
                    rpt_(n_("18K {g18:.2f}g · Pt950 {pt:.2f}g · Ag925 {ag:.2f}g → {folder}"),
                         g18=wt18, pt=wtpt, ag=wtag, folder=str(Path(out_dir))))

        if action == "export_casting":
            targets = resolve_metal_targets(scene, active_obj, selected)
            if not targets:
                raise RefusalError("No castable metal meshes found to export.", code="VALIDATION")
            fmt = str(p.get("export_format", "STL")).upper()
            shrink = float(p.get("shrinkage_pct", 2.5))
            ext = "3mf" if fmt == "3MF" else "stl"
            fname = f"Jewelry_Casting_{alloy}_{shrink:.1f}pct.{ext}"
            fp = pal.resolve_project_output_dir("Exports/Jewelry", custom_path=p.get("output_dir", ""), filename=fname)
            res = jexp.export_casting_mesh(
                window, scene, targets, fp, fmt=fmt, shrinkage_pct=shrink,
                boolean_union_metals=bool(p.get("boolean_union_metals", True)),
            )
            return (True, "success",
                    rpt_(n_("Exported {fmt} casting mesh (+{s:.2f}% shrinkage)."), fmt=res["format"], s=shrink),
                    rpt_(n_("Scale {sc:.4f}x → {path}"), sc=res["shrinkage_linear_scale"], path=res["filepath"]))

    except (RefusalError, ValueError, RuntimeError, OSError) as exc:
        return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
    return (False, "warn", str(action), "")
