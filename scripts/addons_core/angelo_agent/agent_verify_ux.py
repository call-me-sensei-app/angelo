# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""1-Call Coding-Agent Verification: Structured Scene Diff, Budget/Geometry Audit & 4-View Contact Sheet."""

import math
from pathlib import Path
import tempfile

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from .action_budget import _update_stage
from .scene_checkpoint_ops import (
    _merged_scene_objects,
    _resolve_live_scene,
    capture_scene_snapshot,
    diff_scene_snapshots,
    get_named_checkpoint,
)
from .v300_path_guard import require_write_path


def _render_4view_contact_sheet(scene, out_path, size=512, *, return_meta=False):
    """Render an auto-framed 2x2 4-view (0/90/180/270 deg) Workbench/Cycles contact sheet PNG."""
    out_file = require_write_path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    meshes = [o for o in scene.objects if o.type == "MESH" and not o.hide_render]
    if meshes:
        corners = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
        mn = Vector((min(v.x for v in corners), min(v.y for v in corners), min(v.z for v in corners)))
        mx = Vector((max(v.x for v in corners), max(v.y for v in corners), max(v.z for v in corners)))
    else:
        mn, mx = Vector((-1, -1, -1)), Vector((1, 1, 1))
    ctr = (mn + mx) * 0.5
    rad = max(0.5, (mx - mn).length * 0.5)
    dist = rad * 2.6

    half = max(64, int(size) // 2)
    cam_d = bpy.data.cameras.new("__Angelo_VerifyCam")
    cam_o = bpy.data.objects.new("__Angelo_VerifyCamObj", cam_d)
    scene.collection.objects.link(cam_o)
    prev_cam = scene.camera
    prev_rx, prev_ry = scene.render.resolution_x, scene.render.resolution_y
    prev_rpct = scene.render.resolution_percentage
    prev_border = scene.render.use_border
    prev_fp = scene.render.filepath
    prev_fmt = scene.render.image_settings.file_format
    prev_eng = scene.render.engine
    prev_samp = getattr(scene.cycles, "samples", None)
    prev_dev = getattr(scene.cycles, "device", None)

    tiles = []
    angles_deg = (0.0, 90.0, 180.0, 270.0)
    try:
        scene.camera = cam_o
        scene.render.resolution_x = half
        scene.render.resolution_y = half
        scene.render.resolution_percentage = 100
        scene.render.use_border = False
        scene.render.image_settings.file_format = "PNG"
        if bpy.app.background:
            if scene.render.engine != "CYCLES":
                scene.render.engine = "CYCLES"
            scene.cycles.device = "CPU"
            scene.cycles.samples = 4
        with tempfile.TemporaryDirectory(prefix="angelo-verify-") as td:
            for idx, deg in enumerate(angles_deg):
                ang = math.radians(deg)
                pos = ctr + Vector((math.sin(ang) * dist, -math.cos(ang) * dist, rad * 0.35))
                cam_o.location = pos
                cam_o.rotation_euler = (ctr - pos).to_track_quat("-Z", "Y").to_euler()
                tmp_p = Path(td) / f"tile_{idx}.png"
                scene.render.filepath = str(tmp_p)
                bpy.ops.render.render(write_still=True, scene=scene.name)
                img = bpy.data.images.load(str(tmp_p), check_existing=False)
                try:
                    arr = np.empty(half * half * 4, dtype=np.float32)
                    img.pixels.foreach_get(arr)
                    tiles.append(arr.reshape((half, half, 4)))
                finally:
                    bpy.data.images.remove(img)
    finally:
        scene.camera = prev_cam
        scene.render.resolution_x, scene.render.resolution_y = prev_rx, prev_ry
        scene.render.resolution_percentage = prev_rpct
        scene.render.use_border = prev_border
        scene.render.filepath = prev_fp
        scene.render.image_settings.file_format = prev_fmt
        if scene.render.engine != prev_eng:
            scene.render.engine = prev_eng
        if prev_samp is not None:
            scene.cycles.samples = prev_samp
        if prev_dev is not None:
            scene.cycles.device = prev_dev
        bpy.data.objects.remove(cam_o, do_unlink=True)
        bpy.data.cameras.remove(cam_d)

    grid = np.zeros((half * 2, half * 2, 4), dtype=np.float32)
    grid[half:, :half] = tiles[0]
    grid[half:, half:] = tiles[1]
    grid[:half, :half] = tiles[2]
    grid[:half, half:] = tiles[3]
    out_img = bpy.data.images.new("__Angelo_VerifySheet", width=half * 2, height=half * 2, alpha=True)
    try:
        out_img.pixels.foreach_set(grid.ravel())
        out_img.filepath_raw = str(out_file)
        out_img.file_format = "PNG"
        out_img.save()
    finally:
        bpy.data.images.remove(out_img)
    prov_digest, prov_error = None, None
    try:
        from . import review_provenance
        prov = review_provenance.capture_scene_provenance(scene)
        prov_digest = prov["input_digest"]
        out_file.write_bytes(review_provenance.embed_png_provenance(out_file.read_bytes(), prov))
        review_provenance.write_provenance_sidecar(out_file, prov)
    except Exception as exc:  # noqa: BLE001
        prov_error = f"{type(exc).__name__}: {exc}"
    if return_meta:
        return str(out_file), prov_digest, prov_error
    return str(out_file)


def run_scene_verify(scene, p, is_staged=False):
    """Execute 1-call scene audit, optional checkpoint diff, and optional 4-view contact sheet."""
    snap_now = capture_scene_snapshot(scene)
    max_tris = int(p.get("budget_max_triangles", 100000))
    check_uvs = bool(p.get("check_uvs", True))
    check_man = bool(p.get("check_manifold", True))

    total_tris = 0
    total_verts = 0
    warnings = []
    summaries = []
    for cname, o in _merged_scene_objects(scene).items():
        if o.type != "MESH" or o.data is None:
            continue
        nv = len(o.data.vertices)
        nt = sum(max(1, len(poly.vertices) - 2) for poly in o.data.polygons)
        total_verts += nv
        total_tris += nt
        rec = {
            "name": cname, "verts": nv, "tris": nt,
            "materials": len(o.data.materials), "modifiers": [m.name for m in o.modifiers],
            "aabb_min": snap_now["objects"][cname].get("aabb_min"),
            "aabb_max": snap_now["objects"][cname].get("aabb_max"),
        }
        if any(s < 0.0 for s in o.scale):
            warnings.append({"object": cname, "code": "NEGATIVE_SCALE", "scale": [round(float(s), 4) for s in o.scale]})
        if check_uvs and nt > 0 and not o.data.uv_layers:
            warnings.append({"object": cname, "code": "MISSING_UV_MAP"})
        if check_man and 0 < nt <= 50000:
            bm = bmesh.new()
            bm.from_mesh(o.data)
            nm_edges = sum(1 for e in bm.edges if not e.is_manifold)
            bm.free()
            rec["non_manifold_edges"] = nm_edges
            if nm_edges > 0:
                warnings.append({"object": cname, "code": "NON_MANIFOLD_EDGES", "count": nm_edges})
        summaries.append(rec)

    if total_tris > max_tris:
        warnings.append({"code": "OVER_TRIANGLE_BUDGET", "triangles": total_tris, "budget": max_tris})

    diff_out = None
    cp_name = p.get("compare_checkpoint")
    if cp_name:
        cp_snap = get_named_checkpoint(scene, cp_name)
        if cp_snap is not None:
            diff_out = diff_scene_snapshots(cp_snap, snap_now)
        else:
            warnings.append({"code": "MISSING_CHECKPOINT", "checkpoint_name": cp_name})

    sheet_path = prov_digest = prov_error = None
    if p.get("contact_sheet_path"):
        validated = require_write_path(p["contact_sheet_path"])
        if is_staged:
            sheet_path = str(validated)
        else:
            rscene = scene if any(o.type == "MESH" for o in scene.objects) else _resolve_live_scene(scene)
            sheet_path, prov_digest, prov_error = _render_4view_contact_sheet(
                rscene, str(validated), int(p.get("contact_sheet_size", 512)), return_meta=True,
            )

    audits_out = None
    if p.get("audits"):
        from .verify_audits import run_requested_audits
        audits_out = run_requested_audits(scene, p)

    out = {
        "ok": True if audits_out is None else all(bool(v.get("ok", True)) for v in audits_out.values()),
        "mesh_count": len(summaries),
        "total_vertices": total_verts,
        "total_triangles": total_tris,
        "within_budget": total_tris <= max_tris,
        "warning_count": len(warnings),
        "warnings": warnings[:32],
        "objects": summaries[:48],
        "diff": diff_out,
        "contact_sheet_path": sheet_path,
        "contact_sheet_planned": bool(is_staged and sheet_path),
    }
    if prov_digest:
        out["provenance"] = {"input_digest": prov_digest, "where": "png_itxt+sidecar"}
    if prov_error:
        out["provenance_error"] = prov_error
    if audits_out is not None:
        out["audits"] = audits_out
    return out


def apply_scene_verify_snapshot(context, operation):
    """Run 1-call scene verification (diff, budget/UV/manifold audit; contact sheet deferred on PREVIEW)."""
    p = operation["parameters"]
    is_staged = hasattr(context, "track_id") and hasattr(context, "extras")
    res = run_scene_verify(context.scene, p, is_staged=is_staged)
    if is_staged and res.get("contact_sheet_path"):
        context.extras.setdefault("v300_verify_sheets", []).append((res["contact_sheet_path"], int(p.get("contact_sheet_size", 512))))
    _update_stage(context)
    return res


def apply_action_catalog_search(context, operation):
    """Search Angelo's full action catalog on demand."""
    from .agent_catalog_ux import search_action_catalog
    p = operation["parameters"]
    res = search_action_catalog(query=p.get("query", ""), category=p.get("category"), limit=int(p.get("limit", 6)))
    _update_stage(context)
    return res
