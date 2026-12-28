# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-view hair lock tracing core (Blender runtime for artist scripts & ``stylized_hair_spec``).

Triangulates one clean root-to-tip ribbon across 2..N reference drawings (cameras, ``Angelo_Ref_*``
planes, or canonical orthographic turnaround angles) with per-view reprojection diagnostics.
"""

import math
from pathlib import Path

import bpy
from mathutils import Vector

from . import (
    hair_multiview_math as mvmath,
    hair_sculpt_camera_trace as ctrace,
    hair_sculpt_core as core,
    hair_sculpt_depth_fit as dfit,
    hair_sculpt_mask_trace as mtrace,
    hair_sculpt_profiles as hprof,
    hair_sculpt_spec_sheets as ssheets,
)
from .hair_sculpt_spec import SCALP_REF_PROP
from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path


def _scene_ref_plane(ref_scene, angle_id):
    if ref_scene is None:
        return None
    want = f"angelo_ref_{angle_id.lower()}"
    return next(
        (o for o in ref_scene.objects if o.type == "EMPTY" and o.empty_display_type == "IMAGE" and o.name.lower() == want),
        None,
    )


def default_trace_frame(head_obj=None, scalp_obj=None, depsgraph=None, ortho_scale=None):
    """Compute ``(center_xyz, default_ortho_scale, head_radii)`` from optional head/scalp mesh."""
    src = head_obj if (head_obj is not None and head_obj.type == "MESH") else (
        scalp_obj if (scalp_obj is not None and scalp_obj.type == "MESH") else None
    )
    if src is not None:
        wf = core.head_world_frame(src, depsgraph=depsgraph)
        if wf is not None:
            center = tuple(float(c) for c in wf["center"])
            radii = wf.get("radii")
            hh = 2.0 * max(float(r) for r in radii) if radii else 0.24
            scale = float(ortho_scale) if ortho_scale is not None else max(0.20, hh * 1.65)
            return center, scale, radii
    return (0.0, 0.0, 1.55), float(ortho_scale) if ortho_scale is not None else 0.40, None


def _resolve_dims(tr, fallback_w=512, fallback_h=512):
    w = tr.get("img_w")
    h = tr.get("img_h")
    return (
        max(16, int(w)) if w is not None else max(16, int(fallback_w)),
        max(16, int(h)) if h is not None else max(16, int(fallback_h)),
    )


def _make_view_projector(tr, scene, default_center, default_ortho_scale, *, ref_scene=None, use_ref_planes=True):
    """Build ``(view_id, ray_fn, proj_fn, px_to_m_fn, is_top, img_w, img_h, epi_y_key)`` for one trace."""
    img_w, img_h = _resolve_dims(tr, 512, 512)
    cam_ref = tr.get("camera_obj")
    if cam_ref is None and tr.get("camera"):
        cam_name = str(tr["camera"])
        cam_ref = (scene.objects.get(cam_name) if scene is not None else None) or bpy.data.objects.get(cam_name)
        if cam_ref is None or cam_ref.type != "CAMERA":
            raise RefusalError(f"Camera {cam_name!r} not found in scene", code="VALIDATION")

    if cam_ref is not None:
        raw_v = tr.get("view") or cam_ref.name
        m3 = cam_ref.matrix_world.to_3x3()
        fwd = (m3 @ Vector((0.0, 0.0, -1.0))).normalized()
        up_w = (m3 @ Vector((0.0, 1.0, 0.0))).normalized()
        is_top = bool(tr.get("is_top", False)) or abs(float(fwd.z)) > 0.85

        def _ray(px):
            o, d = dfit.camera_ray_from_px(cam_ref, scene, px, img_w, img_h)
            return tuple(o), tuple(d)

        def _proj(pt3):
            return dfit.world_to_camera_px(cam_ref, scene, Vector(pt3), img_w, img_h)

        # Use actual view_frame width for BOTH ortho and perspective (fixes P1-10 portrait renders)
        def _px_to_m(pt3):
            corners = cam_ref.data.view_frame(scene=scene)
            span_x = abs(float(corners[0].x - corners[2].x))
            if cam_ref.data.type == "ORTHO":
                return span_x / float(max(img_w, 1))
            p_cam = cam_ref.matrix_world.inverted() @ Vector(pt3)
            depth = max(0.05, abs(float(p_cam.z)))
            plane_z = max(1e-5, abs(float(corners[3].z)))
            return (span_x * (depth / plane_z)) / float(max(img_w, 1))

        # Epipolar Y calibration key: valid ONLY for level horizontal ortho cameras (P1-3)
        epi_key = None
        if cam_ref.data.type == "ORTHO" and not is_top and abs(float(fwd.z)) < 1e-3 and float(up_w.z) > 0.999:
            c_w = [cam_ref.matrix_world @ c for c in cam_ref.data.view_frame(scene=scene)]
            epi_key = ("ORTHO", round(float(c_w[3].z), 4), round(float(c_w[2].z), 4), img_h)

        return str(raw_v), _ray, _proj, _px_to_m, is_top, img_w, img_h, epi_key

    cid, _yaw, _lbl, is_top = mvmath.normalize_angle_id(tr.get("view", "FRONT"))
    ref_emp = _scene_ref_plane(ref_scene if ref_scene is not None else scene, cid) if use_ref_planes else None
    if ref_emp is not None and getattr(ref_emp, "data", None) is not None:
        img = ref_emp.data
        iw = max(16, int(img.size[0])) if int(img.size[0]) > 0 else 512
        ih = max(16, int(img.size[1])) if int(img.size[1]) > 0 else 512
        img_w, img_h = _resolve_dims(tr, iw, ih)
        disp = float(getattr(ref_emp, "empty_display_size", default_ortho_scale))
        plane_w = max(1e-4, disp * iw / float(max(iw, ih)))
        plane_h = max(1e-4, disp * ih / float(max(iw, ih)))
        off = getattr(ref_emp, "empty_image_offset", (-0.5, -0.5))
        mw = ref_emp.matrix_world.copy()
        loc, ex, ey = Vector(mw.translation), Vector(mw.col[0][:3]), Vector(mw.col[1][:3])
        _r, _u, toward_cam, look_dir = mvmath.angle_camera_basis(cid)
        tc_v, ld_t = Vector(toward_cam), tuple(look_dir)
        ex2, ey2 = max(1e-8, float(ex.dot(ex))), max(1e-8, float(ey.dot(ey)))

        def _ray(px):
            u_n, v_n = float(px[0]) / float(max(img_w, 1)), 1.0 - float(px[1]) / float(max(img_h, 1))
            p_plane = loc + ex * ((u_n + float(off[0])) * plane_w) + ey * ((v_n + float(off[1])) * plane_h)
            return tuple(p_plane + tc_v * 2.0), ld_t

        def _proj(pt3):
            rel = Vector(pt3) - loc
            u_n = (float(rel.dot(ex)) / ex2) / plane_w - float(off[0])
            v_n = (float(rel.dot(ey)) / ey2) / plane_h - float(off[1])
            return (u_n * float(img_w), (1.0 - v_n) * float(img_h))

        epi_key = None
        if not is_top and ey.length > 1e-6 and float(ey.normalized().z) > 0.999:
            z_bot = float((loc + ey * (float(off[1]) * plane_h)).z)
            z_top = float((loc + ey * ((1.0 + float(off[1])) * plane_h)).z)
            epi_key = ("ORTHO", round(z_top, 4), round(z_bot, 4), img_h)

        return cid, _ray, _proj, (lambda _p: (plane_w * ex.length) / float(max(img_w, 1))), is_top, img_w, img_h, epi_key

    center, oscale = tuple(default_center), float(default_ortho_scale)
    scale_y = oscale * (float(img_h) / float(max(img_w, 1)))
    epi_key = None if is_top else ("ORTHO", round(center[2] + 0.5 * scale_y, 4), round(center[2] - 0.5 * scale_y, 4), img_h)
    return (
        cid,
        lambda px: mvmath.ortho_ray_from_px(px, img_w, img_h, cid, center, oscale),
        lambda pt3: mvmath.project_ortho_px(pt3, img_w, img_h, cid, center, oscale),
        lambda _p: oscale / float(max(img_w, 1)),
        is_top,
        img_w,
        img_h,
        epi_key,
    )


def _extract_trace_points(tr, img_w, img_h, samples_v, *, base_dir=None):
    """Resolve pixel coordinates for one trace with ONE unified AUTO decision across all rails and widths (P1-9)."""
    cs = str(tr.get("coord_space", "AUTO") or "AUTO").upper()
    mask_png = str(tr.get("mask_png") or "").strip()
    if mask_png:
        mp = Path(mask_png).expanduser()
        if base_dir is not None and not mp.is_absolute():
            mp = Path(base_dir) / mp
        safe_path = require_read_path(str(mp))
        mask_rows, mw, mh = ctrace.load_mask_from_png(str(safe_path))
        contour = mtrace.extract_contour_from_mask(mask_rows, smooth_passes=2)
        split = mtrace.split_contour_into_rails(contour, samples=max(8, int(samples_v)))
        return {"center_px": split["center_px"], "left_px": split["left_px"], "right_px": split["right_px"], "widths_px": None, "img_w": mw, "img_h": mh}

    raw_c = [(float(p[0]), float(p[1])) for p in (tr.get("center_px") or ())]
    raw_l = [(float(p[0]), float(p[1])) for p in (tr.get("left_px") or ())]
    raw_r = [(float(p[0]), float(p[1])) for p in (tr.get("right_px") or ())]
    raw_w = [float(w) for w in (tr.get("widths_px") or ())]
    all_pts = raw_c + raw_l + raw_r
    is_norm = cs == "NORMALIZED" or (
        cs == "AUTO" and bool(all_pts) and (img_w > 4 or img_h > 4)
        and max(max(abs(x), abs(y)) for x, y in all_pts) <= 1.0001
    )
    if is_norm:
        if raw_w and max(abs(w) for w in raw_w) > 1.0001:
            raise RefusalError(
                "Trace coordinates are normalized [0..1] while widths_px exceeds 1.0 (looks like pixels); "
                "use consistent units or pass coord_space='PIXELS'",
                code="VALIDATION",
            )
        fw, fh = float(img_w), float(img_h)
        raw_c = [(x * fw, y * fh) for x, y in raw_c]
        raw_l = [(x * fw, y * fh) for x, y in raw_l]
        raw_r = [(x * fw, y * fh) for x, y in raw_r]
        raw_w = [w * fw for w in raw_w]
    return {
        "center_px": raw_c or None, "left_px": raw_l or None, "right_px": raw_r or None,
        "widths_px": raw_w or None, "img_w": img_w, "img_h": img_h,
    }


def _reprojection_stats(spine_3d, aligned_views, projectors):
    per_view, worst_max = {}, 0.0
    for al, proj in zip(aligned_views, projectors):
        vid, proj_fn = proj[0], proj[2]
        errs = [math.hypot(proj_fn(p3)[0] - p2[0], proj_fn(p3)[1] - p2[1]) for p3, p2 in zip(spine_3d, al["center_px"]) if p2 is not None]
        if not errs:
            continue
        errs_s = sorted(errs)
        p95 = errs_s[min(len(errs_s) - 1, int(math.floor(0.95 * (len(errs_s) - 1))))]
        worst_max = max(worst_max, errs_s[-1])
        key = vid if vid not in per_view else f"{vid}_{len(per_view)}"
        per_view[key] = {
            "samples": len(errs), "mean_px": round(sum(errs) / float(len(errs)), 3),
            "p95_px": round(p95, 3), "max_px": round(errs_s[-1], 3), "used_epipolar": bool(al["used_epipolar"]),
        }
    return per_view, round(worst_max, 3)


def _solve_from_resolved(
    resolved_traces, projectors, samples_v, *, correspondence, tip_bias, curvature_adapt, smooth_curve,
    smooth_passes, max_turn_deg, explicit_widths_mm, default_width_m, tip_zero=True,
):
    aligned, _us = mvmath.match_multiview_traces_2d(
        resolved_traces, samples_v=samples_v, correspondence=correspondence,
        tip_bias=tip_bias, curvature_adapt=curvature_adapt, smooth_curve=smooth_curve, tip_collapse=tip_zero,
    )
    ring_rays = [[] for _ in range(samples_v)]
    for al, proj in zip(aligned, projectors):
        for ri in range(samples_v):
            pt2, w = al["center_px"][ri], al["ring_weights"][ri]
            if pt2 is not None and w > 0.0:
                o, d = proj[1](pt2)
                ring_rays[ri].append((o, d, w))

    prelim = mvmath.solve_multiview_spine_and_widths(
        ring_rays, explicit_widths_mm=explicit_widths_mm, default_width_m=default_width_m,
        tip_zero=tip_zero, smooth_passes=smooth_passes, max_turn_deg=max_turn_deg, smooth_pchip=smooth_curve,
    )
    app_w, has_app = [[] for _ in range(samples_v)], False
    for al, proj in zip(aligned, projectors):
        if al["widths_px"]:
            for ri, wp in enumerate(al["widths_px"]):
                if wp is not None:
                    app_w[ri].append(float(wp) * proj[3](prelim["spine_3d"][ri]))
                    has_app = True
    solved = mvmath.solve_multiview_spine_and_widths(
        ring_rays, apparent_widths_m=app_w if has_app else None, explicit_widths_mm=explicit_widths_mm,
        default_width_m=default_width_m, tip_zero=tip_zero, smooth_passes=smooth_passes,
        max_turn_deg=max_turn_deg, smooth_pchip=smooth_curve,
    )
    per_view, worst_px = _reprojection_stats(solved["spine_3d"], aligned, projectors)
    solved.update(per_view_reprojection=per_view, worst_reprojection_px=worst_px, views_used=[p[0] for p in projectors])
    return solved


def triangulate_spline3d_reference_traces(
    traces, cams, scene, img_w, img_h, samples_v, *,
    correspondence="AUTO", tip_bias=0.0, curvature_adapt=0.0, smooth_curve=True,
    smooth_passes=0, max_turn_deg=0.0, explicit_widths_mm=None, default_width_m=0.020, base_dir=None,
):
    """N-view triangulation hook used by ``hair_sculpt_spec_spline3d.build_spline3d_lock_object``."""
    resolved, projectors = [], []
    for idx, tr in enumerate(traces):
        vk = tr.get("view")
        if vk not in cams:
            raise RefusalError(f"reference_traces[{idx}] references unknown view {vk!r}", code="VALIDATION")
        tr_c = dict(tr, camera_obj=cams[vk])
        if tr_c.get("img_w") is None:
            tr_c["img_w"] = img_w
        if tr_c.get("img_h") is None:
            tr_c["img_h"] = img_h
        proj = _make_view_projector(tr_c, scene, (0.0, 0.0, 0.0), 0.33)
        ext = _extract_trace_points(tr_c, proj[5], proj[6], samples_v, base_dir=base_dir)
        # Rebuild projector when mask PNG dimensions differ from spec img_w/img_h (P1-8)
        if ext["img_w"] != proj[5] or ext["img_h"] != proj[6]:
            tr_c["img_w"], tr_c["img_h"] = ext["img_w"], ext["img_h"]
            proj = _make_view_projector(tr_c, scene, (0.0, 0.0, 0.0), 0.33)
        tr_c.update(ext, is_top=proj[4], epi_y_key=proj[7])
        resolved.append(tr_c)
        projectors.append(proj)
    return _solve_from_resolved(
        resolved, projectors, samples_v, correspondence=correspondence, tip_bias=tip_bias,
        curvature_adapt=curvature_adapt, smooth_curve=smooth_curve, smooth_passes=smooth_passes,
        max_turn_deg=max_turn_deg, explicit_widths_mm=explicit_widths_mm, default_width_m=default_width_m,
    )


def trace_lock_multiview(
    scene, traces, *, name="StylizedHairRibbon", head_object=None, scalp_object=None, scalp_name=None,
    collision_objects=(), correspondence="AUTO", samples_v=18, cross_sections=3, profile="FLAT_RIBBON",
    extrude_thickness=0.0, widths_mm=None, default_width_mm=22.0, twists_deg=None, arch_ratio=0.10,
    tip_collapse=True, tip_bias=0.25, curvature_adapt=0.25, smooth_passes=2, max_turn_deg=28.0,
    clearance_mm=2.0, ortho_scale=None, mirror_x=False, layer_name="", depsgraph=None, track_id=None,
    ref_scene=None, base_dir=None, use_ref_planes=True,
):
    """Trace one hair lock across 2..N reference drawings to produce one clean root-to-tip ribbon."""
    if not isinstance(traces, (list, tuple)) or len(traces) < 2:
        raise RefusalError("trace_lock_multiview requires a list of at least 2 view traces", code="VALIDATION")
    sv = max(4, int(samples_v))
    nu = 5 if int(cross_sections) >= 5 else 3
    center, def_scale, head_radii = default_trace_frame(head_object, scalp_object, depsgraph=depsgraph, ortho_scale=ortho_scale)

    resolved, projectors = [], []
    for idx, raw_tr in enumerate(traces):
        if not isinstance(raw_tr, dict):
            raise RefusalError(f"traces[{idx}] must be a JSON object", code="VALIDATION")
        tr = dict(raw_tr)
        proj = _make_view_projector(tr, scene, center, def_scale, ref_scene=ref_scene, use_ref_planes=use_ref_planes)
        ext = _extract_trace_points(tr, proj[5], proj[6], sv, base_dir=base_dir)
        if ext["img_w"] != proj[5] or ext["img_h"] != proj[6]:
            tr["img_w"], tr["img_h"] = ext["img_w"], ext["img_h"]
            proj = _make_view_projector(tr, scene, center, def_scale, ref_scene=ref_scene, use_ref_planes=use_ref_planes)
        tr.update(ext, is_top=proj[4], epi_y_key=proj[7])
        resolved.append(tr)
        projectors.append(proj)

    exp_w = list(widths_mm) if (widths_mm is not None and len(widths_mm) > 0) else None
    solved = _solve_from_resolved(
        resolved, projectors, sv, correspondence=correspondence, tip_bias=tip_bias,
        curvature_adapt=curvature_adapt, smooth_curve=True, smooth_passes=smooth_passes,
        max_turn_deg=max_turn_deg, explicit_widths_mm=exp_w,
        default_width_m=float(default_width_mm) * 0.001, tip_zero=bool(tip_collapse),
    )
    rails_3d = ssheets.build_spline_3d_rails_nu(
        solved["spine_3d"], solved["widths_m"], cross_sections=nu,
        twists_deg=(list(twists_deg) if twists_deg else None), arch_ratio=float(arch_ratio),
        ref_center=center, sample_us=solved["arc_us"], smooth_pchip=True,
    )

    colliders, seen = [], set()
    for c_obj in (scalp_object, *(collision_objects or ())):
        if c_obj is not None and c_obj.type == "MESH" and c_obj.session_uid not in seen:
            colliders.append(c_obj)
            seen.add(c_obj.session_uid)
    scalp_bvh = core.build_multi_world_bvh(colliders, depsgraph=depsgraph) if colliders else None

    wall_kw = dict(
        samples_v=sv, auto_order=False, weld_radius=0.0, clearance_m=float(clearance_mm) * 0.001,
        extrude_thickness=float(extrude_thickness), profile=str(profile or "FLAT_RIBBON").upper(),
        tip_collapse=bool(tip_collapse), preserve_drawn_width=True, preserve_v_spacing=True,
        compact_profile=True, layer_name=str(layer_name or ""),
    )
    wall_obj, info = core.build_wall_object(
        name, rails_3d, scalp_bvh=scalp_bvh, ref_center=center,
        crown_normal_radii=head_radii, track_id=track_id, **wall_kw,
    )
    live_scalp_label = str(scalp_name) if scalp_name else (scalp_object.name if scalp_object is not None else "")
    if live_scalp_label:
        wall_obj[SCALP_REF_PROP] = live_scalp_label

    mirror_obj = None
    if mirror_x:
        try:
            m_rails = hprof.mirror_curves_x(rails_3d, center_x=float(center[0]))
            mirror_obj, _minfo = core.build_wall_object(
                name[:54] + "_Mirror", m_rails, scalp_bvh=scalp_bvh, ref_center=center,
                crown_normal_radii=head_radii, track_id=track_id, **wall_kw,
            )
            if live_scalp_label:
                mirror_obj[SCALP_REF_PROP] = live_scalp_label
        except BaseException:
            w_data = wall_obj.data
            bpy.data.objects.remove(wall_obj, do_unlink=True)
            if w_data is not None and w_data.users == 0:
                bpy.data.meshes.remove(w_data)
            raise

    receipt = {
        "action": "hair_multiview_trace", "object": wall_obj.name,
        "mirror_object": mirror_obj.name if mirror_obj is not None else None,
        "views_used": solved["views_used"], "view_count": len(projectors),
        "samples_v": sv, "cross_sections": nu,
        "mean_ray_gap_mm": solved["mean_ray_gap_mm"], "max_ray_gap_mm": solved["max_ray_gap_mm"],
        "worst_reprojection_px": solved["worst_reprojection_px"],
        "per_view_reprojection": solved["per_view_reprojection"],
        "ribbon_mode": "OPEN_QUAD_RIBBON" if float(extrude_thickness) <= 1e-6 else "SOLID_LOCK",
        **info,
    }
    return wall_obj, mirror_obj, receipt
