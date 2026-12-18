# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose strip thumbnails and 3D viewport POST_VIEW ghost poses + root trajectory path overlay."""

import math

try:
    import bpy
    import gpu
    from gpu_extras.batch import batch_for_shader
except ImportError:
    bpy = gpu = batch_for_shader = None

from . import motion_combo_nla as combo_nla, motion_combo_spec as spec, ui_tokens as tk


def project(lines):
    def xy(p):
        return (.82 * p[0] - .57 * p[1], .985 * p[2] + .17 * (.57 * p[0] + .82 * p[1]))
    # Decorative detail can be dense. Long segments describe the silhouette, including on generated control rigs.
    if len(lines) > 160:
        lines = sorted(lines, key=lambda pair: sum((a - b) ** 2 for a, b in zip(*pair)), reverse=True)[:160]
    projected = [(xy(a), xy(b)) for a, b in lines]
    if not projected:
        return ()
    xs, ys = zip(*(point for line in projected for point in line))
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    scale = max(max(xs) - min(xs), max(ys) - min(ys), 1e-7)
    return tuple(tuple(((x - cx) / scale, (y - cy) / scale) for x, y in line) for line in projected)


def draw(view, rect, lines, selected, hover):
    x, y, w, h = rect
    s = min(w, h)
    view.shape(x, y, w, h, tk.TEAL if selected else tk.LINE_HOVER if hover else tk.INSET, .12 * s)
    if selected:
        view.shape(x + .025*s, y + .025*s, w - .05*s, h - .05*s, tk.INSET, .10*s)
    ink = tk.TEAL if selected else tk.TEXT
    for (a, b), (c, d) in lines:
        view.stroke(x + .5*w + a*.77*s, y + .5*h + b*.77*s, x + .5*w + c*.77*s, y + .5*h + d*.77*s,
                    ink, max(1.0, .033*s))


def strip(b, entries, selected, times, label):
    columns = max(1, min(5, int(b.inner / (66 * b.s))))
    first = max(0, min(selected - columns // 2, len(entries) - columns))
    gap = 6 * b.s
    width = (b.inner + gap) / columns - gap
    height = min(79 * b.s, width * 1.08)
    top, low = b.y, b.y
    for col, i in enumerate(range(first, min(first + columns, len(entries)))):
        x = b.pad + col * (width + gap)
        lines = entries[i][2]
        match = ("pose", str(i))
        hover = match in (b.ui.hover, b.ui.focus, b.ui.pressed)
        b.picture(lambda rect, pts=lines, on=i == selected, over=hover: draw(b.view, rect, pts, on, over),
                  x, top, width, height)
        b.y = top + height + 4 * b.s
        text = label(times[i][0])
        start = x + max(0, (width - b.measure(text, 11.5 * b.s)) / 2)
        b.paragraph(text, 11.5, tk.TEAL if i == selected else tk.MUTED, x=start, width=width)
        low = max(low, b.y)
        b.hits.append((x, top, width, b.y - top, *match))
        b.focus.append(match)
    b.y = low + 6 * b.s


# -- 3D viewport ghost pose skeletons & color-coded root trajectory path overlay -----------------------------------

_GHOST_OVERLAY = {
    "handler": None,
    "active": False,
    "ghost_clip_start_lines": [],
    "ghost_clip_end_lines": [],
    "ghost_key_pose_lines": [],
    "ghost_joint_points": [],
    "path_clip_lines": [],
    "path_gap_lines": [],
    "path_generated_gap_lines": [],
    "path_key_pose_points": [],
    "path_clip_anchor_points": [],
    "contact_anchor_points": [],
    "clearance_warning_lines": [],
}


def _vec3(pt):
    return (float(pt[0]), float(pt[1]), float(pt[2]))


def _append_skeleton(segments, line_bucket, joint_set):
    count = 0
    for seg in segments or ():
        if len(seg) != 2:
            continue
        a, b = _vec3(seg[0]), _vec3(seg[1])
        line_bucket.append(a)
        line_bucket.append(b)
        joint_set.add((round(a[0], 5), round(a[1], 5), round(a[2], 5)))
        joint_set.add((round(b[0], 5), round(b[1], 5), round(b[2], 5)))
        count += 1
    return count


def _fallback_marker_skeleton(root_pt, height=1.5):
    """Minimal upright marker skeleton when a clip/pose carries root coordinates without bone segments."""
    x, y, z = _vec3(root_pt)
    spine_top = (x, y, z + height * 0.55)
    head = (x, y, z + height * 0.72)
    l_sh = (x + height * 0.16, y, z + height * 0.50)
    r_sh = (x - height * 0.16, y, z + height * 0.50)
    l_ft = (x + height * 0.10, y, z)
    r_ft = (x - height * 0.10, y, z)
    pelvis = (x, y, z + height * 0.28)
    return (
        (pelvis, spine_top),
        (spine_top, head),
        (l_sh, r_sh),
        (pelvis, l_ft),
        (pelvis, r_ft),
    )


def _lookup_skeleton(pose_skeletons, *keys):
    if not isinstance(pose_skeletons, dict):
        return None
    for key in keys:
        if key in pose_skeletons and pose_skeletons[key]:
            return pose_skeletons[key]
    return None


def _hermite_curve(p0, p1, v0, v1, steps, span):
    pts = []
    t_scale = max(1.0, float(span)) * 0.35
    m0 = tuple(v0[k] * t_scale for k in range(3))
    m1 = tuple(v1[k] * t_scale for k in range(3))
    count = max(2, int(steps))
    for i in range(count + 1):
        s = i / float(count)
        h00 = 2.0 * s**3 - 3.0 * s**2 + 1.0
        h10 = s**3 - 2.0 * s**2 + s
        h01 = -2.0 * s**3 + 3.0 * s**2
        h11 = s**3 - s**2
        pt = (
            h00 * p0[0] + h10 * m0[0] + h01 * p1[0] + h11 * m1[0],
            h00 * p0[1] + h10 * m0[1] + h01 * p1[1] + h11 * m1[1],
            h00 * p0[2] + h10 * m0[2] + h01 * p1[2] + h11 * m1[2],
        )
        pts.append(pt)
    return pts


def _polyline_to_lines(points, bucket):
    added = 0
    for idx in range(len(points) - 1):
        a, b = _vec3(points[idx]), _vec3(points[idx + 1])
        if math.dist(a, b) > 1e-8:
            bucket.append(a)
            bucket.append(b)
            added += 1
    return added


def build_ghost_and_root_path_overlay(items, pose_skeletons=None, root_samples=None, transitions=None, *,
                                      samples_per_gap=12, contact_anchors=None, clearance_warnings=None):
    """Build pure-Python 3D geometry for semi-transparent ghost pose skeletons and color-coded root path.

    Draws:
    - Semi-transparent ghost pose skeletons at clip start/end frames and user key poses.
    - Color-coded 3D root trajectory paths distinguishing clips, unfilled gaps, CPU-generated gaps, and key poses.
    """
    ordered = sorted((dict(it) for it in (items or ())), key=lambda it: (int(it["start"]), int(it["end"])))
    trans_map = {}
    if isinstance(transitions, dict):
        for k, v in transitions.items():
            trans_map[int(k)] = v
    elif isinstance(transitions, (list, tuple)):
        for idx, v in enumerate(transitions):
            if isinstance(v, dict):
                trans_map[int(v.get("gap_index", idx))] = v

    sample_by_frame = {}
    if isinstance(root_samples, dict):
        for f, pt in root_samples.items():
            sample_by_frame[int(f)] = _vec3(pt)
    elif isinstance(root_samples, (list, tuple)):
        for f, pt in root_samples:
            sample_by_frame[int(f)] = _vec3(pt)

    ghost_clip_start_lines = []
    ghost_clip_end_lines = []
    ghost_key_pose_lines = []
    joint_set = set()
    path_clip_lines = []
    path_gap_lines = []
    path_generated_gap_lines = []
    path_key_pose_points = []
    path_clip_anchor_points = []
    ghost_frames = []
    ghost_count = 0
    bone_segments = 0
    clip_segments = 0
    gap_segments = 0
    generated_gap_segments = 0
    key_pose_count = 0

    for item in ordered:
        kind = item.get("kind", "pose")
        start_f, end_f = int(item["start"]), int(item["end"])
        item_id = str(item.get("id", ""))
        item_roots = list(item.get("root_samples") or ())
        if not item_roots:
            in_range = sorted((f, pt) for f, pt in sample_by_frame.items() if start_f <= f <= end_f)
            item_roots = in_range
        start_root = sample_by_frame.get(start_f, spec._item_root_at(item, "start"))
        end_root = sample_by_frame.get(end_f, spec._item_root_at(item, "end"))

        if kind == "clip":
            start_skel = (
                item.get("start_skeleton")
                or _lookup_skeleton(pose_skeletons, (item_id, "start"), f"{item_id}:start", start_f)
                or _fallback_marker_skeleton(start_root)
            )
            end_skel = (
                item.get("end_skeleton")
                or _lookup_skeleton(pose_skeletons, (item_id, "end"), f"{item_id}:end", end_f)
                or _fallback_marker_skeleton(end_root)
            )
            bone_segments += _append_skeleton(start_skel, ghost_clip_start_lines, joint_set)
            ghost_count += 1
            ghost_frames.append(start_f)
            if end_f != start_f:
                bone_segments += _append_skeleton(end_skel, ghost_clip_end_lines, joint_set)
                ghost_count += 1
                ghost_frames.append(end_f)
            path_clip_anchor_points.append(_vec3(start_root))
            if end_f != start_f:
                path_clip_anchor_points.append(_vec3(end_root))
            clip_pts = [pt for _f, pt in item_roots] if len(item_roots) >= 2 else [start_root, end_root]
            clip_segments += _polyline_to_lines(clip_pts, path_clip_lines)
        else:
            pose_skel = (
                item.get("skeleton")
                or item.get("start_skeleton")
                or _lookup_skeleton(pose_skeletons, item_id, start_f)
                or _fallback_marker_skeleton(start_root)
            )
            bone_segments += _append_skeleton(pose_skel, ghost_key_pose_lines, joint_set)
            ghost_count += 1
            key_pose_count += 1
            ghost_frames.append(start_f)
            path_key_pose_points.append(_vec3(start_root))

    for gap_idx in range(len(ordered) - 1):
        left, right = ordered[gap_idx], ordered[gap_idx + 1]
        start_f, end_f = int(left["end"]), int(right["start"])
        span = end_f - start_f
        if span <= 0:
            continue
        p0 = sample_by_frame.get(start_f, spec._item_root_at(left, "end"))
        p1 = sample_by_frame.get(end_f, spec._item_root_at(right, "start"))
        trans = trans_map.get(gap_idx)
        if isinstance(trans, dict) and trans.get("root_points") and spec.transition_matches_gap(trans, left, right):
            pts = [_vec3(pt) for _f, pt in trans["root_points"]]
            generated_gap_segments += _polyline_to_lines(pts, path_generated_gap_lines)
        else:
            v0 = spec._item_root_velocity(left, "end")
            v1 = spec._item_root_velocity(right, "start")
            pts = _hermite_curve(p0, p1, v0, v1, samples_per_gap, span)
            gap_segments += _polyline_to_lines(pts, path_gap_lines)

    contact_pts = [_vec3(pt) for pt in (contact_anchors or ())]
    warn_lines = []
    for seg in (clearance_warnings or ()):
        if len(seg) == 2:
            warn_lines.append(_vec3(seg[0]))
            warn_lines.append(_vec3(seg[1]))
    return {
        "ghost_clip_start_lines": ghost_clip_start_lines,
        "ghost_clip_end_lines": ghost_clip_end_lines,
        "ghost_key_pose_lines": ghost_key_pose_lines,
        "ghost_joint_points": sorted(joint_set),
        "path_clip_lines": path_clip_lines,
        "path_gap_lines": path_gap_lines,
        "path_generated_gap_lines": path_generated_gap_lines,
        "path_key_pose_points": path_key_pose_points,
        "path_clip_anchor_points": path_clip_anchor_points,
        "contact_anchor_points": contact_pts,
        "clearance_warning_lines": warn_lines,
        "ghost_frames": sorted(set(ghost_frames)),
        "stats": {
            "ghost_count": ghost_count,
            "bone_segments": bone_segments,
            "path_segments": clip_segments + gap_segments + generated_gap_segments,
            "clip_segments": clip_segments,
            "gap_segments": gap_segments,
            "generated_gap_segments": generated_gap_segments,
            "key_pose_count": key_pose_count,
            "contact_anchor_count": len(contact_pts),
            "clearance_warning_count": len(warn_lines) // 2,
        },
    }


def _transform_point(point, matrix):
    return combo_nla._transform_affine(point, matrix)


def pose_world_root_and_lines(snap, rig_matrix=None, parent_matrix=None):
    return combo_nla.pose_world_root_and_lines(snap, rig_matrix=rig_matrix, parent_matrix=parent_matrix)


def overlay_from_combo_entries(entries, times, *, rig_matrix=None, parent_matrix=None, transitions=None,
                               timeline_items=None, samples_per_gap=12, contact_anchors=None, clearance_warnings=None):
    """Build 3D ghost pose & root path overlay data from ``ComboCard`` entries and/or timeline clips."""
    items = list(timeline_items or ())
    if not items and entries and times:
        for idx, ((meta, snap, _thumb), (arrival, release)) in enumerate(zip(entries, times)):
            world_root, world_lines = pose_world_root_and_lines(
                snap, rig_matrix=rig_matrix, parent_matrix=parent_matrix,
            )
            items.append(spec.pose_slot(
                arrival,
                hold=max(0, release - arrival),
                pose_id=f"pose:{idx}:{arrival}",
                ease=meta.get("ease", "FLOW"),
                pose={k: v[1] for k, v in snap.channels.items()},
                skeleton=world_lines,
                root=world_root,
            ))
    return build_ghost_and_root_path_overlay(
        items, transitions=transitions, samples_per_gap=samples_per_gap,
        contact_anchors=contact_anchors, clearance_warnings=clearance_warnings,
    )


def _draw_lines(pts, color, width, line_shader, vp_size, halo=False):
    if not pts:
        return
    is_poly = vp_size is not None
    if halo:
        line_shader.bind()
        if is_poly:
            line_shader.uniform_float("viewportSize", vp_size)
            line_shader.uniform_float("lineWidth", width + 2.2)
        else:
            gpu.state.line_width_set(width + 2.0)
        line_shader.uniform_float("color", (0.05, 0.06, 0.08, min(0.75, color[3] * 0.75)))
        batch_for_shader(line_shader, "LINES", {"pos": pts}).draw(line_shader)
    line_shader.bind()
    if is_poly:
        line_shader.uniform_float("viewportSize", vp_size)
        line_shader.uniform_float("lineWidth", width)
    else:
        gpu.state.line_width_set(width)
    line_shader.uniform_float("color", color)
    batch_for_shader(line_shader, "LINES", {"pos": pts}).draw(line_shader)


def _draw_ghost_path_3d():
    if gpu is None or batch_for_shader is None or not _GHOST_OVERLAY["active"]:
        return
    prev = (gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.line_width_get(), gpu.state.point_size_get())
    try:
        pt_shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        vp_size = None
        try:
            line_shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
            reg = getattr(bpy.context, "region", None) if bpy is not None else None
            vp_size = (float(reg.width), float(reg.height)) if reg and reg.width > 0 and reg.height > 0 else (1280.0, 720.0)
        except Exception:  # noqa: BLE001
            line_shader = pt_shader
        gpu.state.blend_set("ALPHA")
        with tk.themed():
            gpu.state.depth_test_set("LESS_EQUAL")
            for key, color, width in (
                ("ghost_clip_start_lines", tk.alpha(tk.TEAL, 0.45), 1.8),
                ("ghost_clip_end_lines", tk.alpha(tk.FOCUS, 0.38), 1.6),
                ("ghost_key_pose_lines", tk.alpha(tk.AMBER, 0.60), 2.0),
            ):
                _draw_lines(_GHOST_OVERLAY[key], color, width, line_shader, vp_size)
            if _GHOST_OVERLAY["ghost_joint_points"]:
                gpu.state.point_size_set(4.5)
                pt_shader.bind()
                pt_shader.uniform_float("color", tk.alpha(tk.TEXT, 0.55))
                batch_for_shader(pt_shader, "POINTS", {"pos": _GHOST_OVERLAY["ghost_joint_points"]}).draw(pt_shader)
            # Root trajectories & clearance warnings drawn on top with a dark contrast halo for Metal/light viewports.
            gpu.state.depth_test_set("NONE")
            for key, color, width in (
                ("path_clip_lines", tk.alpha(tk.TEAL, 0.94), 3.0),
                ("path_gap_lines", tk.alpha(tk.AMBER, 0.90), 2.6),
                ("path_generated_gap_lines", tk.alpha(tk.FOCUS, 0.96), 3.0),
                ("clearance_warning_lines", (0.98, 0.24, 0.28, 0.98), 3.8),
            ):
                _draw_lines(_GHOST_OVERLAY[key], color, width, line_shader, vp_size, halo=True)
            for key, color, size in (
                ("path_clip_anchor_points", tk.TEAL, 7.5),
                ("path_key_pose_points", tk.AMBER, 9.0),
                ("contact_anchor_points", (0.18, 0.88, 0.68, 0.98), 9.5),
            ):
                pts = _GHOST_OVERLAY[key]
                if pts:
                    gpu.state.point_size_set(size)
                    pt_shader.bind()
                    pt_shader.uniform_float("color", color)
                    batch_for_shader(pt_shader, "POINTS", {"pos": pts}).draw(pt_shader)
    finally:
        gpu.state.blend_set(prev[0])
        gpu.state.depth_test_set(prev[1])
        gpu.state.line_width_set(prev[2])
        gpu.state.point_size_set(prev[3])


def _tag_3d_redraw():
    if bpy is None:
        return
    try:
        from . import viewport_hud
        viewport_hud.tag_3d_redraw()
    except Exception:  # noqa: BLE001 - safe fallback when no 3D view is open.
        pass


def ghost_path_overlay_active():
    return bool(_GHOST_OVERLAY["active"] and (_GHOST_OVERLAY["handler"] is not None or bpy is None))


def install_ghost_path_overlay(overlay_data):
    """Install or update the 3D ``POST_VIEW`` ghost pose & root trajectory overlay."""
    data = overlay_data if isinstance(overlay_data, dict) else {}
    for key in (
        "ghost_clip_start_lines", "ghost_clip_end_lines", "ghost_key_pose_lines",
        "ghost_joint_points", "path_clip_lines", "path_gap_lines",
        "path_generated_gap_lines", "path_key_pose_points", "path_clip_anchor_points",
        "contact_anchor_points", "clearance_warning_lines",
    ):
        _GHOST_OVERLAY[key] = list(data.get(key) or ())
    _GHOST_OVERLAY["active"] = True
    if bpy is not None and not getattr(bpy.app, "background", False):
        if _GHOST_OVERLAY["handler"] is None:
            _GHOST_OVERLAY["handler"] = bpy.types.SpaceView3D.draw_handler_add(
                _draw_ghost_path_3d, (), "WINDOW", "POST_VIEW",
            )
        _tag_3d_redraw()
    return True


def clear_ghost_path_overlay():
    """Remove the 3D ``POST_VIEW`` ghost pose & root path overlay cleanly."""
    if _GHOST_OVERLAY["handler"] is not None and bpy is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_GHOST_OVERLAY["handler"], "WINDOW")
        except (ValueError, RuntimeError, ReferenceError):
            pass
    _GHOST_OVERLAY.update(
        handler=None,
        active=False,
        ghost_clip_start_lines=[],
        ghost_clip_end_lines=[],
        ghost_key_pose_lines=[],
        ghost_joint_points=[],
        path_clip_lines=[],
        path_gap_lines=[],
        path_generated_gap_lines=[],
        path_key_pose_points=[],
        path_clip_anchor_points=[],
        contact_anchor_points=[],
        clearance_warning_lines=[],
    )
    _tag_3d_redraw()


def _on_load_pre(*_args):
    clear_ghost_path_overlay()


_on_load_pre._bpy_persistent = True


def register():
    if bpy is not None:
        from . import app_hooks
        app_hooks.add_handler(bpy.app.handlers.load_pre, _on_load_pre)


def unregister():
    clear_ghost_path_overlay()
    if bpy is not None:
        from . import app_hooks
        app_hooks.remove_handler(bpy.app.handlers.load_pre, _on_load_pre)
