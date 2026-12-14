# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2D Flat Retopo Diagnostic Map Baking (Residual/Sag/Drape + BakePreview Plane),
Subdiv Mirror Preview, Cloth Contact Separation, and POST_VIEW 2D<->3D Selection Link Overlay.
"""

import json

import bmesh
import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from . import ui_tokens as tk
from .garment_flat_retopo import (
    _extract_guide_2d_3d_triangles,
    _project_2d_points_barycentric,
    sync_2d_retopo_to_3d_mirror,
)
from .garment_pattern_spec import ATTR_DRAPE_MAP, ATTR_SAG_MAP, FLAT_SK_NAME
from .wrinkle_tension_engine import rasterize_uv_attribute

RETOPO_ANALYSIS_PROP = "angelo_flat_retopo_analysis"
RETOPO_SUBDIV_MOD = "Angelo_Retopo_SubdivPreview"
RETOPO_PREVIEW_PLANE = "Angelo_Retopo_BakePreview"

_RETOPO_OVERLAY = {"handler": None, "ok_lines": [], "bad_lines": [], "anchor_pts": [], "sel_link_pts": []}
_LIVE_SYNC = {"active": False, "retopo_name": "", "guide_name": "", "busy": False}


def _on_load_pre(*_args):
    clear_retopo_overlay()
    clear_live_3d_mirror_sync()


_on_load_pre._bpy_persistent = True


def _on_depsgraph_update_post(scene, depsgraph):
    if not _LIVE_SYNC["active"] or _LIVE_SYNC["busy"]:
        return
    r_name, g_name = _LIVE_SYNC["retopo_name"], _LIVE_SYNC["guide_name"]
    if not r_name or not g_name or scene is None:
        return
    r_obj, g_obj = scene.objects.get(r_name), scene.objects.get(g_name)
    if r_obj is None or g_obj is None or r_obj.type != "MESH" or g_obj.type != "MESH":
        return
    r_data_name = r_obj.data.name if r_obj.data is not None else ""
    touched = any(
        getattr(upd, "is_updated_geometry", False)
        and getattr(upd.id, "name", "") in (r_name, r_data_name)
        for upd in getattr(depsgraph, "updates", ())
    )
    if not touched:
        return
    _LIVE_SYNC["busy"] = True
    try:
        sync_2d_retopo_to_3d_mirror(r_obj, g_obj, scene)
    except Exception:
        pass
    finally:
        _LIVE_SYNC["busy"] = False


_on_depsgraph_update_post._bpy_persistent = True


def live_3d_mirror_sync_active():
    return bool(_LIVE_SYNC["active"])


def clear_live_3d_mirror_sync():
    _LIVE_SYNC.update(active=False, retopo_name="", guide_name="", busy=False)
    if _on_depsgraph_update_post in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph_update_post)


def toggle_live_3d_mirror_sync(retopo_obj, guide_obj, *, enabled=True):
    """Enable or disable live ``depsgraph_update_post`` syncing of 2D Retopo edits into 3D Mirror."""
    if not enabled:
        clear_live_3d_mirror_sync()
        return {"live_sync": False}
    if retopo_obj is None or guide_obj is None or retopo_obj.type != "MESH" or guide_obj.type != "MESH":
        raise ValueError("Live 3D Mirror sync requires valid Retopo and FlatGuide meshes")
    _LIVE_SYNC.update(active=True, retopo_name=retopo_obj.name, guide_name=guide_obj.name, busy=False)
    if _on_depsgraph_update_post not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph_update_post)
    return {"live_sync": True, "retopo_name": retopo_obj.name, "guide_name": guide_obj.name}


def _draw_retopo_overlay_3d():
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_test_set("LESS_EQUAL")
    try:
        with tk.themed():
            for key, col, width in (("ok_lines", tk.alpha(tk.TEAL, 0.90), 2.2), ("bad_lines", tk.alpha(tk.CORAL, 0.95), 2.6)):
                if _RETOPO_OVERLAY[key]:
                    gpu.state.line_width_set(width)
                    shader.bind()
                    shader.uniform_float("color", col)
                    batch_for_shader(shader, "LINES", {"pos": _RETOPO_OVERLAY[key]}).draw(shader)
            for key, col, sz in (("anchor_pts", tk.alpha(tk.AMBER, 0.95), 7.5), ("sel_link_pts", tk.alpha(tk.TEAL_HOVER, 0.98), 9.5)):
                if _RETOPO_OVERLAY[key]:
                    gpu.state.point_size_set(sz)
                    shader.bind()
                    shader.uniform_float("color", col)
                    batch_for_shader(shader, "POINTS", {"pos": _RETOPO_OVERLAY[key]}).draw(shader)
    finally:
        gpu.state.line_width_set(1.0)
        gpu.state.point_size_set(1.0)
        gpu.state.blend_set("NONE")


def clear_retopo_overlay():
    if _RETOPO_OVERLAY["handler"] is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_RETOPO_OVERLAY["handler"], "WINDOW")
        except Exception:
            pass
    _RETOPO_OVERLAY.update(handler=None, ok_lines=[], bad_lines=[], anchor_pts=[], sel_link_pts=[])


def install_retopo_overlay(retopo_obj, guide_obj, mirror_obj=None, *, verify_fn=None):
    """Install POST_VIEW GPU overlay for seam status (green/red), corner anchors, and 2D<->3D selection link."""
    status = verify_fn(retopo_obj, guide_obj) if verify_fn is not None else {}
    ok_lines, bad_lines = [], []
    for item in status.get("seam_reports", ()):
        seg = item.get("seg_2d")
        if seg:
            (ok_lines if item["status"] == "OK" else bad_lines).extend(seg)
    anchors = []
    raw = guide_obj.data.get(RETOPO_ANALYSIS_PROP) if (guide_obj is not None and guide_obj.data is not None) else None
    if raw:
        try:
            anchors = [tuple(p) for p in json.loads(str(raw)).get("anchors_2d", ())]
        except (ValueError, TypeError):
            pass
    sel_link = []
    if retopo_obj is not None and mirror_obj is not None and len(retopo_obj.data.vertices) == len(mirror_obj.data.vertices):
        for i, v in enumerate(retopo_obj.data.vertices):
            if v.select:
                p2 = retopo_obj.matrix_world @ v.co
                p3 = mirror_obj.matrix_world @ mirror_obj.data.vertices[i].co
                sel_link.extend([(p2.x, p2.y, p2.z), (p3.x, p3.y, p3.z)])
    _RETOPO_OVERLAY.update(ok_lines=ok_lines, bad_lines=bad_lines, anchor_pts=anchors, sel_link_pts=sel_link)
    if _RETOPO_OVERLAY["handler"] is None:
        _RETOPO_OVERLAY["handler"] = bpy.types.SpaceView3D.draw_handler_add(_draw_retopo_overlay_3d, (), "WINDOW", "POST_VIEW")
    return {"overlay_active": True, "ok_seams": len(ok_lines) // 2, "bad_seams": len(bad_lines) // 2, "selection_links": len(sel_link) // 2}


def toggle_subdiv_mirror_preview(mirror_obj, *, enabled=True, detail=2):
    """Toggle non-destructive Catmull-Clark Subdivision Mirror preview without subdividing 2D Retopo."""
    if mirror_obj is None or mirror_obj.type != "MESH":
        raise ValueError("Subdiv Mirror Preview requires a 3DMirror MESH")
    mod = mirror_obj.modifiers.get(RETOPO_SUBDIV_MOD)
    if not enabled:
        if mod is not None:
            mirror_obj.modifiers.remove(mod)
        return {"subdiv_preview": False, "detail": 0}
    if mod is None:
        mod = mirror_obj.modifiers.new(RETOPO_SUBDIV_MOD, "SUBSURF")
    mod.levels = max(1, min(3, int(detail)))
    mod.render_levels = mod.levels
    return {"subdiv_preview": True, "detail": mod.levels}


def check_and_separate_cloth_contact(outer_obj, inner_obj, *, min_gap_mm=2.5, separate=True):
    """Inspect close cloth layers on 3D Mirror and optionally separate penetrating outer-layer vertices."""
    if outer_obj is None or inner_obj is None or outer_obj.type != "MESH" or inner_obj.type != "MESH":
        raise ValueError("Contact check requires two MESH layers")
    mw_o, mw_o_inv, mw_i = outer_obj.matrix_world, outer_obj.matrix_world.inverted(), inner_obj.matrix_world
    inner_obj.data.calc_loop_triangles()
    bvh = BVHTree.FromPolygons([mw_i @ v.co for v in inner_obj.data.vertices], [tuple(t.vertices) for t in inner_obj.data.loop_triangles], all_triangles=True)
    gap_m = max(0.0005, float(min_gap_mm) * 0.001)
    contacts = 0
    for v in outer_obj.data.vertices:
        pw = mw_o @ v.co
        loc, nrm, _i, _d = bvh.find_nearest(pw)
        if loc is not None and nrm.length > 1e-6:
            nu = nrm.normalized()
            sd = float((pw - loc).dot(nu))
            if sd < gap_m:
                contacts += 1
                if separate:
                    v.co = mw_o_inv @ (loc + nu * (gap_m + 0.0004))
    if separate and contacts > 0:
        outer_obj.data.update()
    return {"contact_verts": contacts, "separated": bool(separate and contacts > 0), "min_gap_mm": round(gap_m * 1000.0, 2)}


def bake_retopo_guide_maps(guide_obj, retopo_obj, scene, *, resolution=512, preview_alpha=0.55):
    """Bake 2D diagnostic Residual, Sag, and Drape images and spawn translucent BakePreview plane 5 mm below Retopo."""
    tri_2d, tri_3d = _extract_guide_2d_3d_triangles(guide_obj)
    g_mesh = guide_obj.data
    g_mesh.calc_loop_triangles()
    nv = len(g_mesh.vertices)
    sk_flat = g_mesh.shape_keys.key_blocks[FLAT_SK_NAME].data
    sk_basis = g_mesh.shape_keys.key_blocks[0].data

    uv_raw = np.array([[sk_flat[i].co.x, sk_flat[i].co.y] for i in range(nv)], dtype=np.float64)
    u0, u1 = float(uv_raw[:, 0].min()), float(uv_raw[:, 0].max())
    v0, v1 = float(uv_raw[:, 1].min()), float(uv_raw[:, 1].max())
    span = max(u1 - u0, v1 - v0, 1e-4)
    uv_norm = np.column_stack([(uv_raw[:, 0] - u0) / span, (uv_raw[:, 1] - v0) / span])
    tris = np.array([tuple(lt.vertices) for lt in g_mesh.loop_triangles], dtype=np.int32)

    sag_attr = g_mesh.attributes.get(ATTR_SAG_MAP)
    drape_attr = g_mesh.attributes.get(ATTR_DRAPE_MAP)
    sag = np.array([float(d.value) for d in sag_attr.data], dtype=np.float32) if sag_attr else np.zeros(nv, dtype=np.float32)
    drape = np.array([float(d.value) for d in drape_attr.data], dtype=np.float32) if drape_attr else np.zeros(nv, dtype=np.float32)

    residual = np.zeros(nv, dtype=np.float32)
    if retopo_obj is not None and retopo_obj.type == "MESH" and len(retopo_obj.data.vertices) > 0:
        r_pts_2d = np.array([[v.co.x, v.co.y] for v in retopo_obj.data.vertices], dtype=np.float64)
        r_pts_3d, _m = _project_2d_points_barycentric(r_pts_2d, tri_2d, tri_3d)
        kd = KDTree(len(r_pts_3d))
        for ri, rp in enumerate(r_pts_3d):
            kd.insert((float(rp[0]), float(rp[1]), float(rp[2])), ri)
        kd.balance()
        for i in range(nv):
            _co, _idx, dist = kd.find(sk_basis[i].co)
            residual[i] = min(1.0, float(dist) / 0.025) if dist is not None else 0.0

    res = max(128, min(2048, int(resolution)))
    baked_imgs = {}
    for key, arr in (("residual", residual), ("sag", sag), ("drape", drape)):
        rgba = np.ones((nv, 4), dtype=np.float32)
        rgba[:, 0], rgba[:, 1], rgba[:, 2] = arr, 1.0 - 0.5 * arr, 1.0 - arr
        buf = rasterize_uv_attribute(uv_norm, tris, rgba, res, res, pad_iters=3, default_rgba=(0.12, 0.12, 0.14, 1.0))
        iname = f"{guide_obj.name[:24]}_{key.title()}Map"
        img = bpy.data.images.get(iname) or bpy.data.images.new(iname, width=res, height=res, alpha=True)
        if img.size[0] != res or img.size[1] != res:
            img.scale(res, res)
        img.pixels.foreach_set(np.clip(buf, 0.0, 1.0).astype(np.float32).ravel())
        img.update()
        baked_imgs[key] = img.name

    plane_obj = scene.objects.get(RETOPO_PREVIEW_PLANE)
    if plane_obj is None:
        pm = bpy.data.meshes.new(RETOPO_PREVIEW_PLANE)
        plane_obj = bpy.data.objects.new(RETOPO_PREVIEW_PLANE, pm)
        scene.collection.objects.link(plane_obj)
    bm = bmesh.new()
    uv_l = bm.loops.layers.uv.new("UVMap")
    f = bm.faces.new((bm.verts.new((u0, v0, -0.005)), bm.verts.new((u0 + span, v0, -0.005)),
                      bm.verts.new((u0 + span, v0 + span, -0.005)), bm.verts.new((u0, v0 + span, -0.005))))
    for lp, uv_xy in zip(f.loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
        lp[uv_l].uv = uv_xy
    bm.to_mesh(plane_obj.data)
    bm.free()
    plane_obj.data.update()

    mat = bpy.data.materials.get("Angelo_Retopo_BakePreview_Mat") or bpy.data.materials.new("Angelo_Retopo_BakePreview_Mat")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out, bsdf, tex = nt.nodes.new("ShaderNodeOutputMaterial"), nt.nodes.new("ShaderNodeBsdfPrincipled"), nt.nodes.new("ShaderNodeTexImage")
    bsdf.inputs["Alpha"].default_value = max(0.1, min(1.0, float(preview_alpha)))
    tex.image = bpy.data.images.get(baked_imgs["drape"])
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    from . import material_display_sync
    material_display_sync.sync(mat, material_display_sync.CREATED)
    if not plane_obj.data.materials:
        plane_obj.data.materials.append(mat)
    else:
        plane_obj.data.materials[0] = mat
    return {"images": baked_imgs, "preview_plane": plane_obj.name, "resolution": res, "alpha": round(float(preview_alpha), 2)}


def register():
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    clear_retopo_overlay()
    clear_live_3d_mirror_sync()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
