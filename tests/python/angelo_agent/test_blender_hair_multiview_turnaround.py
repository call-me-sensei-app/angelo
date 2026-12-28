# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3.1 E2E verification for Multi-View Hair Lock Tracing & Side-by-Side Turnaround Compare."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login.

from pathlib import Path  # noqa: E402
HERE = Path(__file__).resolve().parent

import json
import math
import tempfile

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
import numpy as np

ADDON_PARENT = HERE.parents[2] / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

import angelo_agent  # noqa: E402
from angelo_agent import (  # noqa: E402
    hair_multiview_math as mvmath,
    hair_multiview_program as mvprog,
    hair_multiview_trace as mvtrace,
    hair_sculpt_depth_fit as dfit,
    hair_sculpt_spec_runner as srunner,
    hair_sculpt_spec_spline3d as s3d,
    hair_turnaround_ops as tops,
    hair_turnaround_render as trend,
    hair_turnaround_view as tview,
    native_programs,
    scene_queries,
    scene_settings,
    v300_path_guard,
    v330_commit_hooks,
)
from angelo_agent.hair_sculpt_spec import SCALP_REF_PROP, WALL_TAG  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from program_qa_helpers import commit_fixture_job, no_stages  # noqa: E402


def _ensure_addon():
    if not hasattr(bpy.types, "ANGELO_OT_hair_trace_multiview_lock"):
        angelo_agent.register()


def _create_ortho_camera(scene, name, angle_id, center, ortho_scale=0.38):
    rx, ux, tc, _ld = mvmath.angle_camera_basis(angle_id)
    cam_data = bpy.data.cameras.new(name)
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = float(ortho_scale)
    cam_data.clip_start = 0.01
    cam_data.clip_end = 20.0
    cam_obj = bpy.data.objects.new(name, cam_data)
    scene.collection.objects.link(cam_obj)
    rot_mat = Matrix(((rx[0], ux[0], tc[0], 0.0), (rx[1], ux[1], tc[1], 0.0), (rx[2], ux[2], tc[2], 0.0), (0.0, 0.0, 0.0, 1.0)))
    cam_obj.matrix_world = Matrix.Translation(Vector(center) + Vector(tc) * 1.6) @ rot_mat
    return cam_obj


def _create_head(scene, center=(0.0, 0.0, 1.55), radius=0.10):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=14, radius=radius)
    mesh = bpy.data.meshes.new("Head")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("Head", mesh)
    obj.location = center
    scene.collection.objects.link(obj)
    return obj


def _make_curve_obj(scene, name, pts_3d, trace_view=None):
    cd = bpy.data.curves.new(name, type="CURVE")
    cd.dimensions = "3D"
    sp = cd.splines.new("POLY")
    sp.points.add(len(pts_3d) - 1)
    for i, p in enumerate(pts_3d):
        sp.points[i].co = (p[0], p[1], p[2], 1.0)
    obj = bpy.data.objects.new(name, cd)
    if trace_view:
        obj["angelo_trace_view"] = trace_view
    scene.collection.objects.link(obj)
    return obj


def _verify_ribbon_uv_and_quads(obj, *, open_ribbon=True):
    mesh = obj.data
    assert len(mesh.vertices) >= 30, f"Too few ribbon verts: {len(mesh.vertices)}"
    assert len(mesh.polygons) >= 20, f"Too few ribbon faces: {len(mesh.polygons)}"
    assert mesh.uv_layers.active is not None, "Ribbon must have an active UVMap"
    uvs = [lp.uv.y for lp in mesh.uv_layers.active.data]
    assert min(uvs) <= 0.05 and max(uvs) >= 0.95, f"UV V should span root->tip [0..1], got [{min(uvs)}, {max(uvs)}]"
    quad_cnt = sum(1 for p in mesh.polygons if len(p.vertices) == 4)
    assert quad_cnt >= len(mesh.polygons) * 0.75, f"Ribbon should be predominantly clean quads ({quad_cnt}/{len(mesh.polygons)})"
    if open_ribbon:
        assert len(mesh.polygons) <= 120, f"Open quad ribbon unexpectedly dense: {len(mesh.polygons)}"


def _bind_obj(obj):
    win = bpy.context.window_manager.windows[0]
    return {"handle": scene_queries.object_handle(obj), "revision": scene_queries.object_revision(win, obj)}


def _poll_program(args):
    win = bpy.context.window_manager.windows[0]
    job = native_programs.begin(win, "angelo_scene_program", args)
    last = None
    for _ in range(256):
        last = job.poll()
        if last.get("ready_to_commit") or last.get("final") or last.get("status") in ("preview", "failed", "refused"):
            break
    return job, last


def run():
    _ensure_addon()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.resolution_x = 512
    scene.render.resolution_y = 512
    center = (0.0, 0.0, 1.55)
    head = _create_head(scene, center=center, radius=0.095)

    cams = {
        "000": _create_ortho_camera(scene, "Cam_Front", "FRONT", center),
        "045": _create_ortho_camera(scene, "Cam_FrontLeft", "FRONT_LEFT", center),
        "090": _create_ortho_camera(scene, "Cam_Left", "LEFT", center),
        "180": _create_ortho_camera(scene, "Cam_Back", "BACK", center),
    }
    bpy.context.view_layer.update()

    # Ground-truth sweeping 3D side-bang lock wrapping from temple past cheek toward neck
    gt_ctrl = [
        (0.032, -0.072, 1.665),
        (0.075, -0.068, 1.610),
        (0.108, -0.025, 1.545),
        (0.112, 0.028, 1.480),
        (0.088, 0.062, 1.425),
    ]
    gt_spine = s3d.catmull_rom_3d(gt_ctrl, samples=20, centripetal=True)
    gt_us = [i / 19.0 for i in range(20)]

    def _cam_trace(vkey, t0=0.0, t1=1.0, width_px=24.0):
        cam = cams[vkey]
        pts = [dfit.world_to_camera_px(cam, scene, Vector(p), 512, 512) for p, u in zip(gt_spine, gt_us) if t0 - 1e-6 <= u <= t1 + 1e-6]
        ws = [width_px * (1.0 - 0.85 * ((i / max(len(pts) - 1, 1)) ** 1.3)) for i in range(len(pts))]
        return {"view": vkey, "camera": cam.name, "center_px": [[round(x, 2), round(y, 2)] for x, y in pts], "widths_px": ws, "t_range": [t0, t1]}

    # 1. Direct Python scripting API (Yua's workflow): 4 views including partial-visibility Front & Back -> clean open quad ribbon!
    traces_4 = [
        _cam_trace("000", 0.0, 0.70, 14.0),
        _cam_trace("045", 0.0, 1.00, 26.0),
        _cam_trace("090", 0.0, 1.00, 22.0),
        _cam_trace("180", 0.35, 1.00, 14.0),
    ]
    ribbon, mirror_none, rec1 = mvtrace.trace_lock_multiview(
        scene, traces_4, name="Yua_SideLock_Ribbon", head_object=head, scalp_object=head,
        profile="FLAT_RIBBON", extrude_thickness=0.0, samples_v=18, cross_sections=3, smooth_passes=1,
    )
    scene.collection.objects.link(ribbon)
    assert mirror_none is None
    assert ribbon.get(WALL_TAG) is True
    assert rec1["view_count"] == 4
    assert rec1["ribbon_mode"] == "OPEN_QUAD_RIBBON"
    assert rec1["mean_ray_gap_mm"] < 1.5, rec1
    assert rec1["worst_reprojection_px"] < 4.0, rec1
    _verify_ribbon_uv_and_quads(ribbon, open_ribbon=True)
    print("CHECK_1_MULTIVIEW_SCRIPT_API_RIBBON_OK")

    # 2. Operator with JSON traces + solid lock + mirror_x + Undo/Redo!
    bpy.context.preferences.edit.use_global_undo = True
    bpy.ops.ed.undo_push(message="Before Multi-View Op")
    res_op = bpy.ops.angelo.hair_trace_multiview_lock(
        "EXEC_DEFAULT", True,
        traces_json=json.dumps([_cam_trace("000"), _cam_trace("045"), _cam_trace("090")]),
        head_name=head.name, ribbon_name="Op_Solid_Lock", profile="DIAMOND",
        extrude_thickness=0.008, samples_v=16, mirror_x=True,
    )
    assert res_op == {"FINISHED"}
    op_obj = bpy.data.objects.get("Op_Solid_Lock")
    op_mir = bpy.data.objects.get("Op_Solid_Lock_Mirror")
    assert op_obj is not None and op_mir is not None
    _verify_ribbon_uv_and_quads(op_obj, open_ribbon=False)
    bpy.ops.ed.undo()
    assert bpy.data.objects.get("Op_Solid_Lock") is None
    bpy.ops.ed.redo()
    assert bpy.data.objects.get("Op_Solid_Lock") is not None
    # Re-resolve scene objects after undo/redo reload
    scene = bpy.context.scene
    head = bpy.data.objects["Head"]
    ribbon = bpy.data.objects["Yua_SideLock_Ribbon"]
    cams = {k: bpy.data.objects[n] for k, n in (("000", "Cam_Front"), ("045", "Cam_FrontLeft"), ("090", "Cam_Left"), ("180", "Cam_Back"))}
    print("CHECK_2_MULTIVIEW_OPERATOR_AND_UNDO_OK")

    # 3. Interactive Curve-to-Multi-View Ribbon (selecting 2 traced curves in Front & Left!)
    c_front = _make_curve_obj(scene, "TraceCurve_Front", [(p[0], -0.25, p[2]) for p in gt_spine], trace_view="FRONT")
    c_left = _make_curve_obj(scene, "TraceCurve_Left", [(-0.25, p[1], p[2]) for p in gt_spine], trace_view="LEFT")
    bpy.ops.object.select_all(action="DESELECT")
    c_front.select_set(True)
    c_left.select_set(True)
    head.select_set(True)
    bpy.context.view_layer.objects.active = c_front
    res_curves = bpy.ops.angelo.hair_trace_multiview_lock(ribbon_name="Curve_Triangulated_Ribbon", extrude_thickness=0.0)
    assert res_curves == {"FINISHED"}
    c_rib = bpy.data.objects.get("Curve_Triangulated_Ribbon")
    assert c_rib is not None
    _verify_ribbon_uv_and_quads(c_rib, open_ribbon=True)
    print("CHECK_3_INTERACTIVE_CURVES_MULTIVIEW_OK")

    # 4. N-view reference_traces inside stylized_hair_spec spline_3d!
    spec = {
        "head_object": head.name,
        "cameras": {k: v.name for k, v in cams.items()},
        "img_w": 512, "img_h": 512,
        "layers": [{
            "name": "L2_Hero", "profile": "DIAMOND", "samples_v": 16, "extrude_thickness": 0.008,
            "locks": [{
                "id": "mv_hero_01", "mode": "spline_3d", "view": "000",
                "reference_traces": [
                    {"view": "000", "center_px": _cam_trace("000")["center_px"]},
                    {"view": "045", "center_px": _cam_trace("045")["center_px"]},
                    {"view": "090", "center_px": _cam_trace("090")["center_px"]},
                ],
                "widths_mm": [18.0, 22.0, 14.0, 0.0],
            }],
        }],
    }
    with tempfile.TemporaryDirectory() as td:
        built = srunner.build_hair_from_spec(spec, td, scene)
        assert len(built["built_by_layer"]["L2_Hero"]) == 1
        spec_lock = built["built_by_layer"]["L2_Hero"][0]
        assert len(spec_lock.data.vertices) >= 40
    print("CHECK_4_SPEC_SPLINE3D_NVIEW_OK")

    # 5. Staged scene-program execution: hair_multiview_trace + hair_turnaround_compare (PREVIEW zero-disk + APPLY disk)!
    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        # Generate real turnaround reference PNGs + a 4-panel single turnaround sheet PNG from the scene!
        ref_dir = tdir / "refs"
        ref_dir.mkdir()
        groups_gt = []
        dg = bpy.context.evaluated_depsgraph_get()
        for o, alb, is_t in ((head, (0.86, 0.80, 0.76), False), (ribbon, (0.42, 0.56, 0.74), True)):
            v, t = tview._mesh_world_tris(o, dg)
            groups_gt.append({"verts": v, "tris": t, "albedo": alb, "is_target": is_t})
        b_ctr, b_half = trend.compute_turnaround_bounds(groups_gt, padding_ratio=0.14)
        ref_paths = {}
        sheet_cols = []
        for ang in ("FRONT", "FRONT_LEFT", "LEFT", "BACK"):
            im_u8, _tm, _am = trend.render_shaded_ortho_view(groups_gt, ang, b_ctr, b_half, resolution=256)
            fp = ref_dir / f"ref_{ang.lower()}.png"
            fp.write_bytes(trend.encode_rgba_png(im_u8))
            ref_paths[ang] = str(fp)
            sheet_cols.append(im_u8)
        sheet_fp = ref_dir / "turnaround_4panel.png"
        sheet_fp.write_bytes(trend.encode_rgba_png(np.concatenate(sheet_cols, axis=1)))

        out_prog = tdir / "prog_out"
        scn_h = scene_settings.scene_handle(scene)
        b_scn = {"handle": scn_h, "revision": scene_settings.settings_revision(scene)}
        b_head = _bind_obj(head)
        b_rib = _bind_obj(ribbon)
        b_cam0 = _bind_obj(cams["000"])
        b_cam45 = _bind_obj(cams["045"])
        b_cam90 = _bind_obj(cams["090"])

        args = {
            "mode": "APPLY",
            "read_set": [b_head, b_rib, b_cam0, b_cam45, b_cam90],
            "write_set": [b_scn],
            "operations": [
                {
                    "kind": "hair_multiview_trace", "target": None,
                    "parameters": {
                        "name": "Staged_MV_Ribbon", "alias": "mv_rib",
                        "head_object": b_head["handle"], "scalp_object": b_head["handle"],
                        "profile": "FLAT_RIBBON", "extrude_thickness": 0.0, "samples_v": 16,
                        "traces": [
                            {"view": "000", "camera": b_cam0["handle"], "center_px": _cam_trace("000")["center_px"]},
                            {"view": "045", "camera": b_cam45["handle"], "center_px": _cam_trace("045")["center_px"]},
                            {"view": "090", "camera": b_cam90["handle"], "center_px": _cam_trace("090")["center_px"]},
                        ],
                    },
                },
                {
                    "kind": "hair_turnaround_compare", "target": scn_h,
                    "parameters": {
                        "target_objects": [b_rib["handle"]], "context_objects": [b_head["handle"]],
                        "angles": ["FRONT", "FRONT_LEFT", "LEFT", "BACK"],
                        "reference_images": [{"angle": a, "image_path": p} for a, p in ref_paths.items()],
                        "render_mode": "OUTLINE_DIFF", "layout": "BOTH", "resolution": 256,
                        "output_dir": str(out_prog), "prefix": "yua_check",
                    },
                },
            ],
        }

        # Run explicit PREVIEW first -> zero files on disk, strict receipt check (P2-5)!
        _pjob, prev_only = _poll_program(dict(args, mode="PREVIEW"))
        assert prev_only.get("success") is True and prev_only.get("status") == "preview", prev_only
        prev_ops_5 = prev_only.get("operation_results") or _pjob.operation_results
        prev_cmp_5 = next((r for r in prev_ops_5 if isinstance(r, dict) and r.get("kind") == "hair_turnaround_compare"), None)
        assert prev_cmp_5 is not None and prev_cmp_5["min_iou"] > 0.90, prev_ops_5
        assert not out_prog.exists(), "PREVIEW must NEVER write files to disk!"

        job, prev = _poll_program(args)
        assert prev.get("ready_to_commit"), prev
        assert not out_prog.exists(), "Staged APPLY before commit must NEVER write files to disk!"
        cmp_rec = next((r for r in job.operation_results if isinstance(r, dict) and r.get("kind") == "hair_turnaround_compare"), None)
        assert cmp_rec is not None and cmp_rec["min_iou"] > 0.90, job.operation_results

        applied = commit_fixture_job(job)
        assert applied.get("success"), applied
        assert no_stages(), "Stage scene leaked after commit!"
        assert bpy.data.objects.get("Staged_MV_Ribbon") is not None
        assert (out_prog / "yua_check_sheet.png").is_file()
        for fn in ("yua_check_000_front.png", "yua_check_045_front_left.png", "yua_check_090_left.png", "yua_check_180_back.png"):
            p_file = out_prog / fn
            assert p_file.is_file(), f"Missing {fn}"
            img_loaded = tview._load_image_rgba_u8(str(p_file))
            # 3-panel OUTLINE_DIFF: 256 * 3 + 4 * 2 = 776 wide, 256 + 26 = 282 tall
            assert img_loaded.shape == (282, 776, 4), img_loaded.shape
            # Both left turnaround panel and middle 3D model panel have non-background shaded variation
            assert float(img_loaded[26:, :256, :3].std()) > 5.0
            assert float(img_loaded[26:, 260:516, :3].std()) > 5.0
        print("CHECK_5_STAGED_PREVIEW_APPLY_AND_SIDE_BY_SIDE_OK")

        # 6. Single multi-panel sheet auto-crop + operator test!
        out_sheet = tdir / "sheet_out"
        bpy.ops.object.select_all(action="DESELECT")
        ribbon.select_set(True)
        head.select_set(True)
        bpy.context.view_layer.objects.active = ribbon
        res_cmp = bpy.ops.angelo.hair_turnaround_compare(
            output_dir=str(out_sheet), sheet_image=str(sheet_fp),
            sheet_angles_csv="FRONT,FRONT_LEFT,LEFT,BACK",
            render_mode="FAST_CLAY", layout="BOTH", resolution=192, prefix="sheet_test",
        )
        assert res_cmp == {"FINISHED"}
        rec_cmp = tview.last_compare_receipt()
        assert rec_cmp["matched_references"] == 4, rec_cmp
        assert rec_cmp["min_iou"] > 0.90, rec_cmp
        p0 = out_sheet / "sheet_test_000_front.png"
        assert p0.is_file()
        im2 = tview._load_image_rgba_u8(str(p0))
        assert im2.shape == (192 + trend.HEADER_H, 192 * 2 + trend.GAP_PX, 4), im2.shape
        print("CHECK_6_SINGLE_SHEET_CROP_AND_OPERATOR_OK")

        # 7. Cycles render mode isolation: stray floor + use_border + VIDEO media_type!
        out_cyc = tdir / "cyc_out"
        bm_fl = bmesh.new()
        bmesh.ops.create_grid(bm_fl, x_segments=2, y_segments=2, size=5.0)
        fl_m = bpy.data.meshes.new("StrayFloor")
        bm_fl.to_mesh(fl_m)
        bm_fl.free()
        fl_obj = bpy.data.objects.new("StrayFloor", fl_m)
        fl_obj.location = (0.0, 0.0, 1.55)
        fl_obj.rotation_euler = (math.pi * 0.5, 0.0, 0.0)
        scene.collection.objects.link(fl_obj)

        scene.render.engine = "BLENDER_WORKBENCH"
        scene.camera = cams["000"]
        scene.render.use_border = True
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "VIDEO"
        rec_cyc = tview.compare_turnaround_angles(
            scene, [ribbon], context_objects=[head], angles=["FRONT"],
            reference_images={"FRONT": ref_paths["FRONT"]}, render_mode="CYCLES",
            layout="PER_ANGLE", resolution=128, cycles_samples=4, output_dir=str(out_cyc), prefix="cyc",
        )
        assert scene.render.engine == "BLENDER_WORKBENCH"
        assert scene.camera == cams["000"]
        assert scene.render.use_border is True
        assert (out_cyc / "cyc_000_front.png").is_file()
        assert rec_cyc["matched_references"] == 1
        assert rec_cyc["per_angle"]["FRONT"]["iou"] > 0.70, rec_cyc
        scene.render.use_border = False
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "IMAGE"
        bpy.data.objects.remove(fl_obj, do_unlink=True)
        bpy.data.meshes.remove(fl_m)
        print("CHECK_7_CYCLES_ISOLATION_AND_RESTORE_OK")

        # 8. P0-3 + P1-1 + P1-7 + P2 ($alias + mirror_x): Live Angelo_Ref_* planes visible in BOTH PREVIEW and APPLY!
        def _add_ref_plane(name, png_path, rot_euler, size_m):
            img_db = bpy.data.images.load(str(png_path), check_existing=False)
            emp = bpy.data.objects.new(name, None)
            emp.empty_display_type = "IMAGE"
            emp.data = img_db
            emp.empty_display_size = float(size_m)
            emp.empty_image_offset = (-0.5, -0.5)
            emp.location = tuple(b_ctr)
            emp.rotation_euler = rot_euler
            scene.collection.objects.link(emp)
            return emp

        emp_front = _add_ref_plane("Angelo_Ref_Front", ref_paths["FRONT"], (math.pi * 0.5, 0.0, 0.0), b_half * 2.0)
        emp_left = _add_ref_plane("Angelo_Ref_Left", ref_paths["LEFT"], (math.pi * 0.5, 0.0, -math.pi * 0.5), b_half * 2.0)
        bpy.context.view_layer.update()

        out_plane = tdir / "plane_prog_out"
        b_scn2 = {"handle": scene_settings.scene_handle(scene), "revision": scene_settings.settings_revision(scene)}
        b_head2 = _bind_obj(head)
        b_cam0_2, b_cam45_2, b_cam90_2 = _bind_obj(cams["000"]), _bind_obj(cams["045"]), _bind_obj(cams["090"])
        args_plane = {
            "mode": "APPLY",
            "read_set": [b_head2, b_cam0_2, b_cam45_2, b_cam90_2],
            "write_set": [b_scn2],
            "operations": [
                {
                    "kind": "hair_multiview_trace", "target": None,
                    "parameters": {
                        "name": "Staged_MV_PlaneLock", "alias": "mv_plane",
                        "head_object": b_head2["handle"], "scalp_object": b_head2["handle"],
                        "profile": "FLAT_RIBBON", "extrude_thickness": 0.0, "samples_v": 14, "mirror_x": True,
                        "traces": [
                            {"view": "000", "camera": b_cam0_2["handle"], "center_px": _cam_trace("000")["center_px"]},
                            {"view": "045", "camera": b_cam45_2["handle"], "center_px": _cam_trace("045")["center_px"]},
                            {"view": "090", "camera": b_cam90_2["handle"], "center_px": _cam_trace("090")["center_px"]},
                        ],
                    },
                },
                {
                    "kind": "hair_turnaround_compare", "target": b_scn2["handle"],
                    "parameters": {
                        "target_objects": ["$mv_plane"], "context_objects": [b_head2["handle"]],
                        "angles": ["FRONT", "LEFT"],
                        "render_mode": "FAST_CLAY", "layout": "BOTH", "resolution": 192,
                        "output_dir": str(out_plane), "prefix": "plane_reg",
                    },
                },
            ],
        }
        _pj2, prev_plane = _poll_program(dict(args_plane, mode="PREVIEW"))
        prev_ops = prev_plane.get("operation_results") or _pj2.operation_results
        prev_cmp = next((r for r in prev_ops if isinstance(r, dict) and r.get("kind") == "hair_turnaround_compare"), None)
        assert prev_cmp is not None, (prev_plane, prev_ops)
        assert prev_cmp["matched_references"] == 2 and prev_cmp["registered_references"] == 2, prev_cmp
        assert prev_cmp["per_angle"]["FRONT"]["registration"] == "SCENE_REF_PLANE", prev_cmp
        assert prev_cmp["min_iou_basis"] == "SCENE_REF_PLANE" and prev_cmp["min_iou"] > 0.70, prev_cmp
        assert not out_plane.exists(), "PREVIEW with ref planes must NOT write files!"

        job_p, ready_p = _poll_program(args_plane)
        assert ready_p.get("ready_to_commit"), ready_p
        applied_p = commit_fixture_job(job_p)
        assert applied_p.get("success"), applied_p
        assert no_stages()
        live_lock = bpy.data.objects.get("Staged_MV_PlaneLock")
        live_mir = bpy.data.objects.get("Staged_MV_PlaneLock_Mirror")
        assert live_lock is not None and live_mir is not None
        assert live_lock.get(SCALP_REF_PROP) == "Head", f"P1-7 leak: {live_lock.get(SCALP_REF_PROP)!r}"
        assert live_mir.get(SCALP_REF_PROP) == "Head", f"P1-7 mirror leak: {live_mir.get(SCALP_REF_PROP)!r}"
        live_ta = (applied_p.get("live_receipts") or {}).get("v400_hair_turnaround_renders") or []
        assert len(live_ta) == 1 and live_ta[0]["matched_references"] == 2, applied_p
        assert live_ta[0]["per_angle"]["FRONT"]["registration"] == "SCENE_REF_PLANE", live_ta[0]
        assert (out_plane / "plane_reg_sheet.png").is_file()
        bpy.data.objects.remove(emp_front, do_unlink=True)
        bpy.data.objects.remove(emp_left, do_unlink=True)

        # Unmatched references -> min_iou is None (NEVER fake 1.0!)
        rec_unmatched = tview.compare_turnaround_angles(scene, [ribbon], angles=["BACK"], write_files=False)
        assert rec_unmatched["matched_references"] == 0 and rec_unmatched["min_iou"] is None and rec_unmatched["worst_p95_mm"] is None
        print("CHECK_8_STAGED_REF_PLANES_ALIAS_MIRROR_SCALP_OK")

        # 9. P0-1 + P1-13: Overwrite rollback restores pre-existing bytes + symlink write refused!
        rb_dir = tdir / "rb_test"
        rb_dir.mkdir()
        sentinel_sheet = rb_dir / "keep_sheet.png"
        sentinel_sheet.write_bytes(b"ORIGINAL_ARTIST_SHEET_BYTES")
        journal = []
        tview.compare_turnaround_angles(
            scene, [ribbon], angles=["FRONT"], output_dir=str(rb_dir), prefix="keep",
            layout="BOTH", resolution=128, write_files=True, disk_journal=journal,
        )
        assert sentinel_sheet.read_bytes() != b"ORIGINAL_ARTIST_SHEET_BYTES"
        assert (rb_dir / "keep_000_front.png").is_file()
        errs = v330_commit_hooks.rollback_disk(journal)
        assert not errs, errs
        assert sentinel_sheet.read_bytes() == b"ORIGINAL_ARTIST_SHEET_BYTES", "Rollback destroyed existing sheet!"
        assert not (rb_dir / "keep_000_front.png").exists(), "Rollback left newly created file!"

        outside_f = tdir / "outside_secret.png"
        outside_f.write_bytes(b"DO_NOT_TOUCH")
        sym_dir = tdir / "sym_test"
        sym_dir.mkdir()
        can_sym = True
        try:
            (sym_dir / "evil_sheet.png").symlink_to(outside_f)
        except OSError:
            if sys.platform != "win32":
                raise
            can_sym = False
        if can_sym:
            threw_sym = False
            try:
                tview.compare_turnaround_angles(
                    scene, [ribbon], angles=["FRONT"], output_dir=str(sym_dir), prefix="evil",
                    layout="CONTACT_SHEET", resolution=128, write_files=True,
                )
            except RefusalError:
                threw_sym = True
            assert threw_sym, "Symlink destination must be refused!"
            assert outside_f.read_bytes() == b"DO_NOT_TOUCH"
        print("CHECK_9_OVERWRITE_ROLLBACK_AND_SYMLINK_GUARD_OK")

        # 10. P0-2 + P2: Custom yaw angles ("30", "-45", "10.2", "10.4") + dedupe ("FRONT", "0")
        yaw_dir = tdir / "yaw_out"
        rec_yaw = tview.compare_turnaround_angles(
            scene, [ribbon], angles=["30", "-45", "10.2", "10.4", "FRONT", "0"],
            output_dir=str(yaw_dir), prefix="yaw", layout="PER_ANGLE", resolution=128, write_files=True,
        )
        assert rec_yaw["angles"] == ["YAW_030", "FRONT_RIGHT", "YAW_010P2", "YAW_010P4", "FRONT"], rec_yaw["angles"]
        assert (yaw_dir / "yaw_010_yaw_010p2.png").is_file()
        assert (yaw_dir / "yaw_010_yaw_010p4.png").is_file()
        print("CHECK_10_CUSTOM_YAW_AND_DEDUPE_OK")

        def _expect_op_cancelled(fn, msg):
            try:
                res = fn()
            except RuntimeError:
                return
            assert res == {"CANCELLED"}, f"{msg} (got {res!r})"

        # 11. P1-6 + P2: Duplicate curve view refused, Tag View fixes it, bad JSON [1,2] cancelled cleanly
        c_dup1 = _make_curve_obj(scene, "DupFront_1", [(p[0], -0.25, p[2]) for p in gt_spine])
        c_dup2 = _make_curve_obj(scene, "DupFront_2", [(p[0] + 0.01, -0.24, p[2]) for p in gt_spine])
        bpy.ops.object.select_all(action="DESELECT")
        c_dup1.select_set(True)
        c_dup2.select_set(True)
        bpy.context.view_layer.objects.active = c_dup1
        _expect_op_cancelled(lambda: bpy.ops.angelo.hair_trace_multiview_lock(), "Duplicate inferred views must refuse!")
        bpy.ops.object.select_all(action="DESELECT")
        c_dup2.select_set(True)
        bpy.context.view_layer.objects.active = c_dup2
        assert bpy.ops.angelo.hair_tag_trace_view(view="LEFT") == {"FINISHED"}
        assert c_dup2.get("angelo_trace_view") == "LEFT"
        c_dup1.select_set(True)
        assert bpy.ops.angelo.hair_trace_multiview_lock(ribbon_name="Tagged_Curve_Ribbon") == {"FINISHED"}
        _expect_op_cancelled(lambda: bpy.ops.angelo.hair_trace_multiview_lock(traces_json="[1, 2]"), "Bad JSON must cancel!")
        print("CHECK_11_CURVE_DUPLICATE_REFUSAL_TAG_AND_JSON_OK")

        # 12. P1-10: Portrait ortho camera width matches view_frame (not oversized ortho_scale)
        scene.render.resolution_x, scene.render.resolution_y = 1080, 1920
        cam_p0 = _create_ortho_camera(scene, "Cam_Port_F", "FRONT", center, ortho_scale=0.40)
        cam_p90 = _create_ortho_camera(scene, "Cam_Port_L", "LEFT", center, ortho_scale=0.40)
        bpy.context.view_layer.update()
        pt_f = [dfit.world_to_camera_px(cam_p0, scene, Vector(p), 1080, 1920) for p in gt_spine]
        pt_l = [dfit.world_to_camera_px(cam_p90, scene, Vector(p), 1080, 1920) for p in gt_spine]
        w_port, _, _ = mvtrace.trace_lock_multiview(
            scene,
            [{"view": "FRONT", "camera": cam_p0.name, "center_px": [[x, y] for x, y in pt_f], "widths_px": [108.0] * len(pt_f), "img_w": 1080, "img_h": 1920},
             {"view": "LEFT", "camera": cam_p90.name, "center_px": [[x, y] for x, y in pt_l], "img_w": 1080, "img_h": 1920}],
            name="Portrait_Check", head_object=head, samples_v=12, tip_collapse=False,
        )
        bpy.data.objects.remove(w_port, do_unlink=True)
        proj_p = mvtrace._make_view_projector({"view": "FRONT", "camera": cam_p0.name, "img_w": 1080, "img_h": 1920}, scene, center, 0.40)
        m_108 = 108.0 * proj_p[3](Vector(center))
        assert abs(m_108 - 0.0225) < 0.001, f"Portrait ortho width wrong: {m_108}"
        scene.render.resolution_x, scene.render.resolution_y = 512, 512
        print("CHECK_12_PORTRAIT_ORTHO_WIDTH_OK")

        # 13. P1-12 + P2: Empty output_dir refused & background split returns CANCELLED
        _expect_op_cancelled(lambda: bpy.ops.angelo.hair_turnaround_compare(output_dir=""), "Empty output_dir must cancel!")
        _expect_op_cancelled(lambda: bpy.ops.angelo.hair_turnaround_side_by_side(), "Background split must cancel!")
        print("CHECK_13_EMPTY_EXPORT_AND_SPLIT_CANCELLED_OK")

        # 14. P2: Turnaround live 2-pane split state machine (open with step, restore perspective/rotation, manual close recovery)
        from types import SimpleNamespace
        from unittest.mock import patch
        from mathutils import Quaternion

        orig_rot = Euler((0.4, 0.2, 0.6), "XYZ").to_quaternion()

        class _FakeArea:
            def __init__(self, ptr, atype, x):
                self._ptr, self.type, self.x = ptr, atype, x
                self.spaces = SimpleNamespace(active=SimpleNamespace(
                    region_3d=SimpleNamespace(view_perspective="PERSP", view_rotation=orig_rot.copy()),
                    image=None,
                ))

            def as_pointer(self):
                return self._ptr

        a_main = _FakeArea(1001, "VIEW_3D", 400)
        areas_list = [a_main]
        fake_win = SimpleNamespace(screen=SimpleNamespace(name="MockScreen"))

        def _fake_split(**_kw):
            areas_list.append(_FakeArea(1002 + len(areas_list), "VIEW_3D", 0))
            return {"FINISHED"}

        def _fake_close():
            if len(areas_list) > 1:
                areas_list.pop()
            return {"FINISHED"}

        class _NoopCtx:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        fake_bpy = SimpleNamespace(
            app=SimpleNamespace(background=False),
            data=bpy.data,
            context=SimpleNamespace(temp_override=lambda **_kw: _NoopCtx()),
            ops=SimpleNamespace(screen=SimpleNamespace(area_split=_fake_split, area_close=_fake_close)),
        )
        before_imgs = {i.name for i in bpy.data.images}
        scene["angelo_turnaround_refs"] = json.dumps({"FRONT": ref_paths["FRONT"], "LEFT": ref_paths["LEFT"]})
        tops.clear_turnaround_side_by_side()
        with patch.object(tops, "bpy", fake_bpy), \
             patch.object(tops.live_windows, "areas", lambda _w: list(areas_list)):
            # Opening with step=1 honors step (jumps from FRONT -> LEFT immediately!)
            r_open = tops.toggle_turnaround_side_by_side(fake_win, a_main, scene, angle="FRONT", step=1)
            assert r_open["active"] is True and r_open["angle"] == "LEFT" and r_open["has_image"] is True, r_open
            assert a_main.spaces.active.region_3d.view_perspective == "ORTHO"
            # Step again wraps LEFT -> FRONT
            r_step = tops.toggle_turnaround_side_by_side(fake_win, a_main, scene, step=1)
            assert r_step["active"] is True and r_step["angle"] == "FRONT", r_step
            # Toggle close restores original PERSP + rotation and removes temporary preview images (P2 #3)
            r_close = tops.toggle_turnaround_side_by_side(fake_win, a_main, scene, step=0)
            assert r_close == {"active": False, "restored": True}, r_close
            assert a_main.spaces.active.region_3d.view_perspective == "PERSP"
            assert (a_main.spaces.active.region_3d.view_rotation - orig_rot).magnitude < 1e-5
            assert {i.name for i in bpy.data.images} == before_imgs, "Preview image leaked after split close!"
            # Open again, simulate user manually closing ref pane -> reopen restores saved PERSP before re-saving (P2 #4)
            r_open2 = tops.toggle_turnaround_side_by_side(fake_win, a_main, scene, angle="FRONT", step=0)
            assert r_open2["active"] is True
            areas_list.pop()  # user manually closed ref pane
            r_reopen = tops.toggle_turnaround_side_by_side(fake_win, a_main, scene, angle="FRONT", step=0)
            assert r_reopen["active"] is True and len(areas_list) == 2, r_reopen
            r_close2 = tops.toggle_turnaround_side_by_side(fake_win, a_main, scene, step=0)
            assert r_close2 == {"active": False, "restored": True}
            assert a_main.spaces.active.region_3d.view_perspective == "PERSP", "Manual-close recovery lost PERSP!"
            # P2-1: Image ALSO bound as a camera background image is NEVER removed on split close!
            r_open3 = tops.toggle_turnaround_side_by_side(fake_win, a_main, scene, angle="FRONT", step=0)
            assert r_open3["active"] is True
            loaded_front = next((i for i in bpy.data.images if i.name not in before_imgs), None)
            assert loaded_front is not None
            cams["000"].data.show_background_images = True
            bg_slot = cams["000"].data.background_images.new()
            bg_slot.image = loaded_front
            tops.toggle_turnaround_side_by_side(fake_win, a_main, scene, step=0)
            assert loaded_front.name in bpy.data.images, "Split close destroyed image used by camera background!"
            cams["000"].data.background_images.remove(bg_slot)
            bpy.data.images.remove(loaded_front)
        del scene["angelo_turnaround_refs"]
        print("CHECK_14_SPLIT_STATE_MACHINE_OK")

        # 15. P0-A: Curves traced while 1.70m full-body Angelo_Ref_* planes exist land on the head (NOT 4.3x/z=0.83!)
        emp_body_f = _add_ref_plane("Angelo_Ref_Front", ref_paths["FRONT"], (math.pi * 0.5, 0.0, 0.0), 1.70)
        emp_body_f.location = (0.0, 0.0, 0.85)
        emp_body_l = _add_ref_plane("Angelo_Ref_Left", ref_paths["LEFT"], (math.pi * 0.5, 0.0, -math.pi * 0.5), 1.70)
        emp_body_l.location = (0.0, 0.0, 0.85)
        bpy.context.view_layer.update()
        c_p0a_f = _make_curve_obj(scene, "P0A_Front", [(p[0], -0.25, p[2]) for p in gt_spine], trace_view="FRONT")
        c_p0a_l = _make_curve_obj(scene, "P0A_Left", [(-0.25, p[1], p[2]) for p in gt_spine], trace_view="LEFT")
        bpy.ops.object.select_all(action="DESELECT")
        c_p0a_f.select_set(True)
        c_p0a_l.select_set(True)
        head.select_set(True)
        bpy.context.view_layer.objects.active = c_p0a_f
        assert bpy.ops.angelo.hair_trace_multiview_lock(ribbon_name="P0A_Curves_With_Planes") == {"FINISHED"}
        p0a_obj = bpy.data.objects["P0A_Curves_With_Planes"]
        p0a_zs = [v.co.z for v in p0a_obj.data.vertices]
        p0a_xs = [v.co.x for v in p0a_obj.data.vertices]
        mean_z = sum(p0a_zs) / float(len(p0a_zs))
        assert 1.38 <= mean_z <= 1.72, f"P0-A height offset regression: mean_z={mean_z}"
        assert (max(p0a_xs) - min(p0a_xs)) < 0.25, f"P0-A scale blowup regression: span_x={max(p0a_xs) - min(p0a_xs)}"
        bpy.data.objects.remove(emp_body_f, do_unlink=True)
        bpy.data.objects.remove(emp_body_l, do_unlink=True)
        print("CHECK_15_P0A_CURVES_WITH_FULLBODY_PLANES_OK")

        # 16. P1-A: Unregistered non-square drawing with large white margins -> aligned OUTLINE_DIFF & honest headline!
        unreg_raw = tview._load_image_rgba_u8(ref_paths["FRONT"])
        # Embed subject silhouette on pure white 256x512 paper (different margins + non-square aspect)
        fg_raw = trend.extract_foreground_mask_u8(unreg_raw)
        on_white = np.full_like(unreg_raw, 255)
        on_white[fg_raw] = unreg_raw[fg_raw]
        big_canvas = np.full((512, 256, 4), 255, dtype=np.uint8)
        small_sub = trend.resize_rgba_u8(on_white, 128, 128)
        big_canvas[180:308, 64:192] = small_sub
        unreg_fp = ref_dir / "unreg_wide_margins.png"
        unreg_fp.write_bytes(trend.encode_rgba_png(big_canvas))
        rec_unreg = tview.compare_turnaround_angles(
            scene, [ribbon], context_objects=[head], angles=["FRONT"],
            reference_images={"FRONT": str(unreg_fp)}, render_mode="OUTLINE_DIFF",
            layout="PER_ANGLE", resolution=192, write_files=False,
        )
        assert rec_unreg["registered_references"] == 0 and rec_unreg["unregistered_references"] == 1
        assert rec_unreg["registered_min_iou"] is None
        assert rec_unreg["min_iou_basis"] == "UNREGISTERED_BBOX_FIT"
        assert rec_unreg["unregistered_min_fit_iou"] > 0.85, rec_unreg
        assert rec_unreg["min_iou"] == rec_unreg["unregistered_min_fit_iou"]
        print("CHECK_16_P1A_UNREGISTERED_SEPARATE_AGGREGATION_OK")

        # 17. P1-B: SKIP_SAVE on export operator properties & repeat invocation never reuses previous folder!
        rna_props = bpy.ops.angelo.hair_turnaround_compare.get_rna_type().properties
        for pname in ("directory", "output_dir", "angles_csv", "reference_images_json", "sheet_image"):
            assert rna_props[pname].is_skip_save, f"Missing SKIP_SAVE on {pname}"
        _expect_op_cancelled(lambda: bpy.ops.angelo.hair_turnaround_compare(), "Second call with no output_dir must cancel!")
        print("CHECK_17_P1B_EXPORT_SKIP_SAVE_OK")

        # 18. P1-C + P2 #1: Cycles honors current frame (frame 50 != frame 1) AND hide_render=True targets!
        bm_anim = bmesh.new()
        bmesh.ops.create_uvsphere(bm_anim, u_segments=16, v_segments=10, radius=0.06)
        am_mesh = bpy.data.meshes.new("AnimOrb")
        bm_anim.to_mesh(am_mesh)
        bm_anim.free()
        am_obj = bpy.data.objects.new("AnimOrb", am_mesh)
        scene.collection.objects.link(am_obj)
        am_obj.location = (-0.12, 0.0, 1.55)
        am_obj.hide_render = True
        am_obj.keyframe_insert(data_path="location", frame=1)
        am_obj.keyframe_insert(data_path="hide_render", frame=1)
        am_obj.location = (0.12, 0.0, 1.55)
        am_obj.hide_render = True
        am_obj.keyframe_insert(data_path="location", frame=50)
        am_obj.keyframe_insert(data_path="hide_render", frame=50)
        scene.frame_set(50)
        bpy.context.view_layer.update()
        # Reference at frame 50 (orb at x=+0.12, head at x=0.0)
        dg50 = bpy.context.evaluated_depsgraph_get()
        g50 = []
        for o, alb, it in ((head, (0.86, 0.80, 0.76), False), (am_obj, (0.42, 0.56, 0.74), True)):
            vv, tt = tview._mesh_world_tris(o, dg50)
            g50.append({"verts": vv, "tris": tt, "albedo": alb, "is_target": it})
        c50, h50 = trend.compute_turnaround_bounds(g50, padding_ratio=0.14)
        ref50_u8, _, _ = trend.render_shaded_ortho_view(g50, "FRONT", c50, h50, resolution=128)
        ref50_fp = ref_dir / "frame50_front.png"
        ref50_fp.write_bytes(trend.encode_rgba_png(ref50_u8))
        rec_f50 = tview.compare_turnaround_angles(
            scene, [am_obj], context_objects=[head], angles=["FRONT"],
            reference_images={"FRONT": str(ref50_fp)}, render_mode="CYCLES",
            layout="PER_ANGLE", resolution=128, cycles_samples=4, write_files=True,
        )
        assert am_obj.hide_render is True, "hide_render was not restored!"
        from angelo_agent.action_animation import channelbag as _cbag
        fc_hr = _cbag(am_obj).fcurves.find("hide_render")
        assert fc_hr is not None and fc_hr.mute is False, "hide_render fcurve stayed muted!"
        assert rec_f50["per_angle"]["FRONT"]["iou"] > 0.85, f"Cycles rendered wrong frame/blank: {rec_f50}"
        bpy.data.objects.remove(am_obj, do_unlink=True)
        bpy.data.meshes.remove(am_mesh)
        scene.frame_set(1)
        print("CHECK_18_P1C_CYCLES_FRAME50_AND_HIDE_RENDER_OK")

        # 19. P1-8 + P1-9 + P2 #5/#8/#12: relative mask_png, normalized coords vs mixed widths refusal, multi-select Tag View, bad JSON key
        # 19a. Relative mask_png with different size (128x128) under 512x512 spec (curved tapered hair lock)
        mask_arr = np.zeros((128, 128, 4), dtype=np.uint8)
        for yy in range(24, 108):
            tt = (yy - 24) / 83.0
            cx_m = 64.0 + 10.0 * math.sin(math.pi * tt)
            hw_m = max(1.5, 11.0 * math.sin(math.pi * (0.15 + 0.85 * tt)) * (1.0 - 0.7 * tt))
            x_a, x_b = max(2, int(round(cx_m - hw_m))), min(126, int(round(cx_m + hw_m)))
            mask_arr[yy, x_a:x_b, :] = 255
        sub_mask = tdir / "masks"
        sub_mask.mkdir()
        (sub_mask / "lock_f.png").write_bytes(trend.encode_rgba_png(mask_arr))
        (sub_mask / "lock_l.png").write_bytes(trend.encode_rgba_png(mask_arr))
        spec_mask = {
            "head_object": head.name,
            "cameras": {"000": cams["000"].name, "090": cams["090"].name},
            "img_w": 512, "img_h": 512,
            "layers": [{
                "name": "L_Mask", "profile": "FLAT_RIBBON", "samples_v": 10, "extrude_thickness": 0.0,
                "locks": [{
                    "id": "mask_lock_01", "mode": "spline_3d", "view": "000",
                    "reference_traces": [
                        {"view": "000", "mask_png": "masks/lock_f.png"},
                        {"view": "090", "mask_png": "masks/lock_l.png"},
                    ],
                }],
            }],
        }
        built_m = srunner.build_hair_from_spec(spec_mask, str(tdir), scene)
        assert len(built_m["built_by_layer"]["L_Mask"]) == 1
        # 19b. Normalized coords + normalized widths succeed; mixed normalized coords + pixel widths (>1.0) refused!
        tr_norm_ok = [
            {"view": "FRONT", "center_px": [[0.55, 0.30], [0.60, 0.70]], "widths_px": [0.05, 0.04]},
            {"view": "LEFT", "center_px": [[0.45, 0.30], [0.50, 0.70]]},
        ]
        wn_ok, _, _ = mvtrace.trace_lock_multiview(scene, tr_norm_ok, name="NormOK", head_object=head, samples_v=10)
        bpy.data.objects.remove(wn_ok, do_unlink=True)
        tr_mix_bad = [
            {"view": "FRONT", "center_px": [[0.55, 0.30], [0.60, 0.70]], "widths_px": [24.0, 18.0]},
            {"view": "LEFT", "center_px": [[0.45, 0.30], [0.50, 0.70]]},
        ]
        threw_mix = False
        try:
            mvtrace.trace_lock_multiview(scene, tr_mix_bad, name="MixBad", head_object=head, samples_v=10)
        except RefusalError:
            threw_mix = True
        assert threw_mix, "Mixed normalized coords + pixel widths must refuse!"
        # 19c. P1-2 + Round-4 P2-2: Multi-select Tag View with Front+Left+Back (Left active) tags FRONT, LEFT, BACK accurately!
        c_m1 = _make_curve_obj(scene, "MultiTag_1", [(p[0], -0.25, p[2]) for p in gt_spine])
        c_m2 = _make_curve_obj(scene, "MultiTag_2", [(-0.25, p[1], p[2]) for p in gt_spine])
        c_m3 = _make_curve_obj(scene, "MultiTag_3", [(p[0], 0.25, p[2]) for p in gt_spine])
        bpy.ops.object.select_all(action="DESELECT")
        c_m1.select_set(True)
        c_m2.select_set(True)
        c_m3.select_set(True)
        bpy.context.view_layer.objects.active = c_m2  # Left curve is active!
        assert bpy.ops.angelo.hair_tag_trace_view(view="CYCLE") == {"FINISHED"}
        assert c_m2.get("angelo_trace_view") == "LEFT", c_m2.get("angelo_trace_view")
        assert {c_m1.get("angelo_trace_view"), c_m3.get("angelo_trace_view")} == {"FRONT", "BACK"}
        assert bpy.ops.angelo.hair_trace_multiview_lock(ribbon_name="MultiTag_Ribbon") == {"FINISHED"}
        mt_obj = bpy.data.objects["MultiTag_Ribbon"]
        mt_mx = sum(v.co.x for v in mt_obj.data.vertices) / float(len(mt_obj.data.vertices))
        mt_my = sum(v.co.y for v in mt_obj.data.vertices) / float(len(mt_obj.data.vertices))
        gt_mx = sum(p[0] for p in gt_spine) / float(len(gt_spine))
        gt_my = sum(p[1] for p in gt_spine) / float(len(gt_spine))
        assert abs(mt_mx - gt_mx) < 0.03 and abs(mt_my - gt_my) < 0.03, (mt_mx, mt_my, gt_mx, gt_my)
        # 19d. Bad angle key in scene["angelo_turnaround_refs"] does NOT drop later valid keys!
        scene["angelo_turnaround_refs"] = json.dumps({"BOGUS_ANGLE": "/nope.png", "LEFT": ref_paths["LEFT"]})
        _, found_p = tview.discover_scene_ref_images(scene)
        assert "LEFT" in found_p, found_p
        del scene["angelo_turnaround_refs"]
        print("CHECK_19_MASK_NORM_MULTITAG_AND_JSON_RESILIENCE_OK")

        # 20. P2-2 + P2-4: Empty target_objects PREVIEW parity + blank ref sets worst_p95_mm to None
        blank_fp = ref_dir / "blank_white.png"
        blank_fp.write_bytes(trend.encode_rgba_png(np.full((128, 128, 4), 255, dtype=np.uint8)))
        rec_blank = tview.compare_turnaround_angles(
            scene, [ribbon], angles=["FRONT", "LEFT"],
            reference_images={"FRONT": ref_paths["FRONT"], "LEFT": str(blank_fp)},
            write_files=False, resolution=128,
        )
        assert rec_blank["worst_angle"] == "LEFT" and rec_blank["worst_p95_mm"] is None, rec_blank
        scene["angelo_turnaround_refs"] = json.dumps({"FRONT": ref_paths["FRONT"]})
        b_scn3 = {"handle": scene_settings.scene_handle(scene), "revision": scene_settings.settings_revision(scene)}
        _pj3, prev_empty_t = _poll_program({
            "mode": "PREVIEW", "read_set": [], "write_set": [b_scn3],
            "operations": [{"kind": "hair_turnaround_compare", "target": b_scn3["handle"], "parameters": {"angles": ["FRONT"], "resolution": 128}}],
        })
        assert prev_empty_t.get("success") is True and prev_empty_t.get("status") == "preview", prev_empty_t
        cmp_et = next((r for r in (prev_empty_t.get("operation_results") or ()) if r.get("kind") == "hair_turnaround_compare"), None)
        assert cmp_et is not None and "Yua_SideLock_Ribbon" in cmp_et["targets"] and cmp_et["matched_references"] == 1, cmp_et
        del scene["angelo_turnaround_refs"]
        print("CHECK_20_EMPTY_TARGETS_PREVIEW_AND_BLANK_P95_OK")

    print("ANGELO_HAIR_MULTIVIEW_TURNAROUND_E2E_OK")


if __name__ == "__main__":
    run()
