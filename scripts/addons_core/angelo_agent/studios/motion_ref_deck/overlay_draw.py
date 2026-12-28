# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform 2D GPU renderer for Motion Video Reference Deck (Metal, Vulkan, OpenGL)."""

from ...ui_text import iface_, is_rtl, n_
from . import annotate_math as am, deck_doc as dd, frame_cache as fcache, frame_source as fs, layout_math as lm

_LBL_EMPTY = n_("Add a video or image from Animator Pack → Ref Deck")
_LBL_MISSING = n_("MISSING")
_LBL_LOADING = n_("Loading…")
_LBL_PAUSE = n_("Pause")
_LBL_PLAY = n_("Play")
_LBL_FLIP = n_("Flip")
_LBL_DRAW = n_("Draw")
_LBL_CLR = n_("Clr")
_LBL_RESET = n_("1:1")

DRAW_TOOLS = ("FREEHAND", "LINE", "ARROW", "ARC", "TRAJECTORY")
_TOOL_SHORT = {
    "FREEHAND": n_("Free"),
    "LINE": n_("Line"),
    "ARROW": n_("Arr"),
    "ARC": n_("Arc"),
    "TRAJECTORY": n_("Traj"),
}
FOOTER_COUNT = 8


def _truncate(text, max_chars):
    s = str(text or "")
    lim = max(4, int(max_chars))
    return s if len(s) <= lim else (s[: lim - 1] + "…")


def _draw_polyline_segments(col_sh, poly_sh, segs, color, width, viewport_wh):
    """Draw thick 2D line segments consistently across Metal, Vulkan, and OpenGL."""
    from gpu_extras.batch import batch_for_shader
    flat = [pt for seg in segs for pt in seg]
    if not flat:
        return
    if poly_sh is not None:
        b_ln = batch_for_shader(poly_sh, "LINES", {"pos": flat})
        poly_sh.bind()
        poly_sh.uniform_float("viewportSize", viewport_wh)
        poly_sh.uniform_float("lineWidth", max(1.0, float(width)))
        poly_sh.uniform_float("color", color)
        b_ln.draw(poly_sh)
        return
    b_ln = batch_for_shader(col_sh, "LINES", {"pos": flat})
    col_sh.bind()
    col_sh.uniform_float("color", color)
    b_ln.draw(col_sh)


def _draw_rect(shader, x, y, w, h, color):
    if w <= 0.0 or h <= 0.0:
        return
    from gpu_extras.batch import batch_for_shader
    verts = ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
    batch = batch_for_shader(shader, "TRIS", {"pos": verts}, indices=((0, 1, 2), (0, 2, 3)))
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_textured_quad(shader, tex, pic_rect, flip_h=False, flip_v=False):
    from gpu_extras.batch import batch_for_shader
    px, py, pw, ph = pic_rect
    verts = ((px, py), (px + pw, py), (px + pw, py + ph), (px, py + ph))
    uvs = lm.picture_uv_quad(flip_h=flip_h, flip_v=flip_v)
    batch = batch_for_shader(shader, "TRIS", {"pos": verts, "texCoord": uvs}, indices=((0, 1, 2), (0, 2, 3)))
    shader.bind()
    shader.uniform_sampler("image", tex)
    batch.draw(shader)


def _draw_text(x, y, text, size=11, color=(0.94, 0.95, 0.97, 1.0)):
    import blf
    blf.size(0, max(8, int(round(size))))
    blf.color(0, *color)
    blf.position(0, float(x), float(y), 0.0)
    blf.draw(0, str(text))


def _set_scissor(gpu, cx, cy, cw, ch, reg_w, reg_h):
    x0 = max(0, int(round(cx)))
    y0 = max(0, int(round(cy)))
    x1 = min(int(reg_w), int(round(cx + cw)))
    y1 = min(int(reg_h), int(round(cy + ch)))
    if x1 <= x0 or y1 <= y0:
        return False
    gpu.state.scissor_test_set(True)
    gpu.state.scissor_set(x0, y0, x1 - x0, y1 - y0)
    return True


def draw_deck_overlay(state, scene, region, scale, doc, blend_dir, resolve_clip_frame):
    """Render the complete floating Motion Reference Deck with per-cell GPU scissor clipping."""
    import gpu

    board = dd.get_board(doc)
    opacity = max(0.15, min(1.0, float(doc.get("opacity", 0.92))))
    active_rect = state.drag_preview_rect if state.drag_preview_rect is not None else doc["overlay_rect"]
    deck_rect = lm.deck_pixel_rect(active_rect, region.width, region.height, scale=scale)
    cells = lm.compute_grid_cells(deck_rect, board.get("grid_mode", "2X2"), scale=scale)
    clips = dd.filter_clips_by_tag(board)
    rtl = is_rtl()

    prev_blend = gpu.state.blend_get() if hasattr(gpu.state, "blend_get") else "NONE"
    prev_scissor_on = gpu.state.scissor_test_get() if hasattr(gpu.state, "scissor_test_get") else False
    prev_scissor_box = gpu.state.scissor_get() if (prev_scissor_on and hasattr(gpu.state, "scissor_get")) else None
    try:
        gpu.state.blend_set("ALPHA")
        col_sh = gpu.shader.from_builtin("UNIFORM_COLOR")
        img_sh = gpu.shader.from_builtin("IMAGE")
        try:
            poly_sh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        except Exception:
            poly_sh = None
        vp_wh = (float(max(1, region.width)), float(max(1, region.height)))

        dx, dy, dw, dh = deck_rect
        hdr_h = lm.HEADER_H * scale
        ftr_h = lm.FOOTER_H * scale
        _draw_rect(col_sh, dx, dy, dw, dh, (0.09, 0.10, 0.12, opacity))
        _draw_rect(col_sh, dx, dy + dh - hdr_h, dw, hdr_h, (0.14, 0.16, 0.20, opacity))
        _draw_rect(col_sh, dx, dy, dw, ftr_h, (0.12, 0.14, 0.18, opacity))

        max_hdr_chars = max(12, int((dw - 42 * scale) / max(6.8 * scale, 1.0)))
        hdr_txt = _truncate(f"Ref Deck · {board['name']} ({board['grid_mode']})", max_hdr_chars)
        if rtl:
            _draw_text(dx + 10 * scale, dy + dh - 20 * scale, "×", size=14 * scale)
            _draw_text(dx + 30 * scale, dy + dh - 20 * scale, hdr_txt, size=11.5 * scale)
        else:
            _draw_text(dx + 8 * scale, dy + dh - 20 * scale, hdr_txt, size=11.5 * scale)
            _draw_text(dx + dw - 18 * scale, dy + dh - 20 * scale, "×", size=14 * scale)

        sel_clip = clips[state.selected_cell] if 0 <= state.selected_cell < len(clips) else None
        for idx, cell in enumerate(cells):
            cx, cy, cw, ch = cell
            is_sel = (idx == state.selected_cell)
            border_col = (0.34, 0.58, 0.96, 0.95) if is_sel else (0.20, 0.22, 0.27, 0.85)
            _draw_rect(col_sh, cx, cy, cw, ch, border_col)
            _draw_rect(col_sh, cx + 1, cy + 1, max(1.0, cw - 2), max(1.0, ch - 2), (0.05, 0.05, 0.07, opacity))
            if idx >= len(clips):
                if idx == 0 and not clips:
                    _draw_text(
                        cx + 8 * scale, cy + ch * 0.5,
                        _truncate(iface_(_LBL_EMPTY), max(16, int((cw - 16 * scale) / max(6.2 * scale, 1.0)))),
                        size=10.5 * scale, color=(0.70, 0.74, 0.80, 0.95),
                    )
                continue
            clip = clips[idx]
            src_f = resolve_clip_frame(clip, scene)
            state.last_clip_frames[clip["id"]] = src_f
            try:
                checked_p, checked_kind, _fmt = fs.validate_media_path_cached(clip["filepath"], blend_dir=blend_dir)
                resolved, mkind = str(checked_p), checked_kind
            except Exception:
                resolved, mkind = "", clip.get("media_kind", "VIDEO")
            max_dim = max(128, min(1024, int(max(cw, ch))))
            if resolved:
                tex, tw, th, status = fcache.cache().request_texture(
                    resolved, src_f, max_w=max_dim, max_h=max_dim, media_kind=mkind,
                )
            else:
                tex, tw, th, status = None, 0, 0, "ERROR"

            pan_xy = (
                state.pan_preview_xy
                if (state.drag_mode == "PAN" and idx == state.pan_cell_idx and state.pan_preview_xy is not None)
                else clip.get("pan_xy", (0.0, 0.0))
            )
            pic_rect = lm.fit_picture_rect(
                cell, tw or clip.get("width", 16), th or clip.get("height", 9),
                zoom=clip.get("zoom", 1.0), pan_xy=pan_xy,
            )
            if _set_scissor(gpu, cx + 1.0, cy + 1.0, cw - 2.0, ch - 2.0, region.width, region.height):
                if tex is not None:
                    _draw_textured_quad(img_sh, tex, pic_rect, flip_h=bool(clip.get("flip_h")), flip_v=bool(clip.get("flip_v")))
                else:
                    lbl = iface_(_LBL_MISSING) if status == "ERROR" else iface_(_LBL_LOADING)
                    _draw_text(cx + 8 * scale, cy + ch * 0.5, lbl, size=11 * scale, color=(0.95, 0.55, 0.35, 1.0))

                for annot in clip.get("annotations") or ():
                    vis, a_s, tint = am.annotation_visibility_alpha(annot, src_f)
                    if not vis:
                        continue
                    acol = am.tinted_annotation_color(annot, a_s, tint)
                    segs, beads = am.build_annotation_segments(
                        annot, pic_rect, flip_h=bool(clip.get("flip_h")), flip_v=bool(clip.get("flip_v")),
                        head_len=10.0 * scale,
                    )
                    sw = float(annot.get("stroke_width", 2.5)) * scale
                    if segs:
                        _draw_polyline_segments(col_sh, poly_sh, segs, acol, sw, vp_wh)
                    if beads:
                        rad = max(2.0 * scale, (sw + 3.0 * scale) * 0.5)
                        for bx, by in beads:
                            _draw_rect(col_sh, bx - rad, by - rad, rad * 2.0, rad * 2.0, acol)

                if state.drag_mode == "DRAW" and idx == state.draw_cell_idx and len(state.live_stroke_pts) >= 2:
                    live_ann = {"tool": state.draw_tool, "points": state.live_stroke_pts}
                    l_segs, _ = am.build_annotation_segments(
                        live_ann, pic_rect, flip_h=bool(clip.get("flip_h")), flip_v=bool(clip.get("flip_v")),
                        head_len=10.0 * scale,
                    )
                    _draw_polyline_segments(col_sh, poly_sh, l_segs, (1.0, 0.85, 0.15, 0.95), 2.5 * scale, vp_wh)
                gpu.state.scissor_test_set(False)

            # Bottom clip badge bar (un-clipped inside cell, truncated cleanly).
            bar_h = min(18.0 * scale, ch * 0.25)
            _draw_rect(col_sh, cx + 1.0, cy + 1.0, max(1.0, cw - 2.0), bar_h, (0.04, 0.05, 0.07, 0.72))
            sync_tag = "IND" if str(clip.get("sync_mode", "TIMELINE")).upper() == "INDEPENDENT" else "TL"
            zm = float(clip.get("zoom", 1.0))
            zm_tag = f" {zm:.1f}×" if abs(zm - 1.0) > 0.05 else ""
            suffix = f" · f{src_f} [{sync_tag}]{zm_tag}"
            max_lbl = max(4, int((cw - 12 * scale) / max(5.8 * scale, 1.0)) - len(suffix))
            _draw_text(cx + 5 * scale, cy + 4 * scale, _truncate(clip["label"], max_lbl) + suffix, size=9.5 * scale)

        # Footer controls (8 slots, hover + active highlights, RTL-aware).
        sync_lbl = "IND" if (sel_clip and str(sel_clip.get("sync_mode", "TIMELINE")).upper() == "INDEPENDENT") else "TL"
        tool_lbl = iface_(_TOOL_SHORT.get(state.draw_tool, _TOOL_SHORT["FREEHAND"]))
        items = (
            (iface_(_LBL_PAUSE if state.playing else _LBL_PLAY), state.playing),
            ("-1", False),
            ("+1", False),
            (iface_(_LBL_FLIP), bool(sel_clip and sel_clip.get("flip_h"))),
            (sync_lbl, sync_lbl == "IND"),
            (iface_(_LBL_DRAW), state.draw_enabled),
            (tool_lbl, state.draw_enabled),
            (iface_(_LBL_CLR if state.draw_enabled else _LBL_RESET), False),
        )
        seg_w = (dw - 14.0 * scale) / float(FOOTER_COUNT)
        base_x = dx + (14.0 * scale if rtl else 0.0)
        for slot_i, (flbl, is_on) in enumerate(items):
            draw_i = (FOOTER_COUNT - 1 - slot_i) if rtl else slot_i
            sx = base_x + draw_i * seg_w
            is_hov = (state.hover_footer_idx == slot_i)
            if is_on:
                bg = (0.82, 0.56, 0.14, 0.85) if slot_i == 5 else (0.24, 0.44, 0.78, 0.82)
                _draw_rect(col_sh, sx + 2.0, dy + 3.0, max(1.0, seg_w - 4.0), ftr_h - 6.0, bg)
            elif is_hov:
                _draw_rect(col_sh, sx + 2.0, dy + 3.0, max(1.0, seg_w - 4.0), ftr_h - 6.0, (0.24, 0.27, 0.34, 0.85))
            _draw_text(sx + 5 * scale, dy + 7 * scale, flbl, size=9.5 * scale)

        # Subtle bottom-right resize grip ticks so artists see the corner handle immediately.
        gx = dx + dw - 4.0 * scale
        gy = dy + 4.0 * scale
        grip_segs = (
            ((gx - 8.0 * scale, gy), (gx, gy + 8.0 * scale)),
            ((gx - 4.0 * scale, gy), (gx, gy + 4.0 * scale)),
        )
        _draw_polyline_segments(col_sh, poly_sh, grip_segs, (0.62, 0.67, 0.76, 0.75), 1.4 * scale, vp_wh)
    finally:
        if prev_scissor_on and prev_scissor_box is not None:
            gpu.state.scissor_test_set(True)
            gpu.state.scissor_set(*prev_scissor_box)
        else:
            gpu.state.scissor_test_set(False)
        gpu.state.blend_set(prev_blend)
