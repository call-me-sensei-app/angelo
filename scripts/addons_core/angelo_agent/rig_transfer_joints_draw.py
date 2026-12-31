# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D/2D GPU overlay drawing and picking for the Rig Transfer Adjust Joints modal."""

import blf
import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader

from . import canvas_rtl, ui_tokens as tk, viewport_hud
from .rig_transfer_spec import BODY_JOINT_NAMES, FINGER_JOINT_NAMES, FINGER_LINKS, JOINT_LINKS
from .ui_text import iface_, n_

_PICK_RADIUS = 16.0

HUD_TITLE = n_("Adjust Transfer Joints ({count} edited — {selected})")
HUD_NONE = n_("None")
HUD_HINT_REFIT = n_(
    "Drag: Move | M: Mirror ({mirror}) | G: Fingers ({fingers}) | "
    "F: Hand | X: X-Ray ({xray}) | R: Reset | Backspace: Undo | Enter: Refit | Esc: Cancel"
)
HUD_HINT_SAVE = n_(
    "Drag: Move | M: Mirror ({mirror}) | G: Fingers ({fingers}) | "
    "F: Hand | X: X-Ray ({xray}) | R: Reset | Backspace: Undo | Enter: Save | Esc: Cancel"
)
HUD_ON, HUD_OFF = n_("On"), n_("Off")

JOINT_LABELS = {
    "HEAD_TOP": n_("Head"), "NECK": n_("Neck"), "CHEST": n_("Chest"),
    "WAIST": n_("Waist"), "PELVIS": n_("Pelvis"),
    "SHOULDER_L": n_("Shoulder L"), "ELBOW_L": n_("Elbow L"), "WRIST_L": n_("Wrist L"), "HAND_TIP_L": n_("Hand L"),
    "SHOULDER_R": n_("Shoulder R"), "ELBOW_R": n_("Elbow R"), "WRIST_R": n_("Wrist R"), "HAND_TIP_R": n_("Hand R"),
    "HIP_L": n_("Hip L"), "KNEE_L": n_("Knee L"), "ANKLE_L": n_("Ankle L"), "TOE_L": n_("Toe L"),
    "HIP_R": n_("Hip R"), "KNEE_R": n_("Knee R"), "ANKLE_R": n_("Ankle R"), "TOE_R": n_("Toe R"),
    "THUMB_TIP_L": n_("Thumb L"), "INDEX_TIP_L": n_("Index L"), "MIDDLE_TIP_L": n_("Middle L"),
    "RING_TIP_L": n_("Ring L"), "PINKY_TIP_L": n_("Pinky L"),
    "THUMB_TIP_R": n_("Thumb R"), "INDEX_TIP_R": n_("Index R"), "MIDDLE_TIP_R": n_("Middle R"),
    "RING_TIP_R": n_("Ring R"), "PINKY_TIP_R": n_("Pinky R"),
}


def visible_joint_names(op):
    base = [k for k in BODY_JOINT_NAMES if k in op._joints]
    if op._show_fingers:
        base.extend(k for k in FINGER_JOINT_NAMES if k in op._joints)
    return base


def is_overridden(op, name):
    if name not in op._auto or name not in op._joints:
        return False
    return (op._joints[name] - op._auto[name]).length > 1e-4


def region_matches(op, region):
    if region is None:
        return False
    ruid = getattr(op, "_region_uid", None)
    return ruid is None or getattr(region, "session_uid", None) == ruid


def _draw_lines_3d(lines, region, scale, color):
    if not lines:
        return
    try:
        sh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        sh.bind()
        sh.uniform_float("viewportSize", (float(region.width), float(region.height)))
        sh.uniform_float("lineWidth", max(1.5, 2.0 * scale))
        sh.uniform_float("color", color)
        batch_for_shader(sh, "LINES", {"pos": lines}).draw(sh)
        return
    except Exception:
        pass
    sh = gpu.shader.from_builtin("UNIFORM_COLOR")
    sh.bind()
    gpu.state.line_width_set(max(1.5, 2.0 * scale))
    sh.uniform_float("color", color)
    batch_for_shader(sh, "LINES", {"pos": lines}).draw(sh)


def draw_joints_3d(op):
    region = getattr(bpy.context, "region", None)
    if not region_matches(op, region) or op._target_ref.get() is None:
        return
    scale = viewport_hud.ui_scale()
    prev = (gpu.state.blend_get(), gpu.state.depth_test_get(), gpu.state.line_width_get())
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        vis = set(visible_joint_names(op))
        links = list(JOINT_LINKS) + (list(FINGER_LINKS) if op._show_fingers else [])
        lines = [tuple(op._joints[p]) for a, b in links if a in vis and b in vis for p in (a, b)]
        with tk.themed():
            _draw_lines_3d(lines, region, scale, tk.alpha(tk.LINE, 0.92))
            sh = gpu.shader.from_builtin("UNIFORM_COLOR")
            sh.bind()
            pts_all, pts_c, pts_l, pts_r, pts_ov, pts_sel = [], [], [], [], [], []
            for name in vis:
                p = tuple(op._joints[name])
                pts_all.append(p)
                if name == op._active or name == op._hover:
                    pts_sel.append(p)
                elif is_overridden(op, name):
                    pts_ov.append(p)
                elif name.endswith("_L"):
                    pts_l.append(p)
                elif name.endswith("_R"):
                    pts_r.append(p)
                else:
                    pts_c.append(p)
            dot_sz = max(9.0, 10.5 * scale)
            if pts_all:
                gpu.state.point_size_set(dot_sz + 4.0 * scale)
                sh.uniform_float("color", tk.alpha(tk.INSET, 0.92))
                batch_for_shader(sh, "POINTS", {"pos": pts_all}).draw(sh)
            gpu.state.point_size_set(dot_sz)
            for pts, col in ((pts_c, tk.TEAL), (pts_l, tk.TEAL), (pts_r, tk.RUNNING), (pts_ov, tk.AMBER)):
                if pts:
                    sh.uniform_float("color", col)
                    batch_for_shader(sh, "POINTS", {"pos": pts}).draw(sh)
            if pts_sel:
                gpu.state.point_size_set(dot_sz + 6.0 * scale)
                sh.uniform_float("color", tk.INSET)
                batch_for_shader(sh, "POINTS", {"pos": pts_sel}).draw(sh)
                gpu.state.point_size_set(dot_sz + 3.5 * scale)
                sh.uniform_float("color", tk.FOCUS)
                batch_for_shader(sh, "POINTS", {"pos": pts_sel}).draw(sh)
    finally:
        gpu.state.blend_set(prev[0])
        gpu.state.depth_test_set(prev[1])
        gpu.state.line_width_set(prev[2])
        gpu.state.point_size_set(1.0)


def draw_joint_badges_2d(op, region, rv3d):
    if region is None or rv3d is None:
        return
    scale, font_id = viewport_hud.ui_scale(), 0
    blf.size(font_id, max(10, int(round(10.5 * scale))))
    prev_b, prev_d = gpu.state.blend_get(), gpu.state.depth_test_get()
    try:
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        sh, pad = gpu.shader.from_builtin("UNIFORM_COLOR"), 3.5 * scale
        with tk.themed():
            for name in visible_joint_names(op):
                if name not in (op._active, op._hover) and not is_overridden(op, name):
                    continue
                p2d = view3d_utils.location_3d_to_region_2d(region, rv3d, op._joints[name])
                if p2d is None:
                    continue
                lbl = canvas_rtl.visual(iface_(JOINT_LABELS.get(name, HUD_NONE)))
                tw, th = blf.dimensions(font_id, lbl)
                bx = float(p2d.x) + 9.0 * scale
                if bx + tw + 2.0 * pad > region.width - 10.0 * scale:
                    bx = max(8.0 * scale, float(p2d.x) - tw - 10.0 * scale)
                by = float(p2d.y) + 4.0 * scale
                if 0 <= bx <= region.width - 10 and 0 <= by <= region.height - 10:
                    accent = tk.DARK["FOCUS"] if name in (op._active, op._hover) else tk.DARK["AMBER"]
                    viewport_hud._draw_rounded_box(
                        sh, bx - pad, by - pad, tw + 2.0 * pad, th + 2.0 * pad, 3.0 * scale, tk.OVERLAY_FILL, accent,
                    )
                    blf.color(font_id, *tk.OVERLAY_TEXT)
                    blf.position(font_id, bx, by, 0)
                    blf.draw(font_id, lbl)
    finally:
        gpu.state.blend_set(prev_b)
        gpu.state.depth_test_set(prev_d)


def draw_joints_hud(op):
    region = getattr(bpy.context, "region", None)
    rv3d = getattr(bpy.context, "region_data", None)
    if not region_matches(op, region) or op._target_ref.get() is None:
        return
    edited = sum(1 for k in op._joints if is_overridden(op, k))
    sel_lbl = iface_(JOINT_LABELS.get(op._active or op._hover, HUD_NONE))
    line1 = iface_(HUD_TITLE, count=edited, selected=sel_lbl)
    canvas_rtl.begin(region.width)
    try:
        with canvas_rtl.unmirrored():
            draw_joint_badges_2d(op, region, rv3d)
            viewport_hud.draw_hud_pill(region, line1, op._status_text(), accent_warn=(edited > 0))
    finally:
        canvas_rtl.end()


def pick_joints(op, region, rv3d, mx, my):
    if region is None or rv3d is None:
        return []
    reach = _PICK_RADIUS * viewport_hud.ui_scale()
    hits = []
    for name in visible_joint_names(op):
        p2d = view3d_utils.location_3d_to_region_2d(region, rv3d, op._joints[name])
        if p2d is None:
            continue
        d = ((float(p2d.x) - mx) ** 2 + (float(p2d.y) - my) ** 2) ** 0.5
        if d <= reach:
            hits.append((d, name))
    hits.sort(key=lambda it: (round(it[0], 3), it[1]))
    return [name for _d, name in hits]
