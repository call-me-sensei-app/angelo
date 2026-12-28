# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Painterly Brush & Dynamics tab layout & action handler for PbrPaintCard (NO_NUMPY_OK)."""

from ... import card_kit as kit, studio_card_controls as ctrl
from ...ui_text import iface_, n_
from .brush_spec import BUILTIN_TIPS, PAINTERLY_BRUSH_PRESETS, apply_preset_with_locks, resolve_brush_config
from .brush_tab_state import (  # noqa: F401
    ANG_CTRL_CHOICES,
    ANG_LABEL_MAP,
    ANGLE_LABEL,
    BG_SWATCHES,
    BRUSH_PRESET_LABEL,
    BRUSH_SLIDER_SPECS,
    BUILDUP_LABEL,
    BUILTIN_PRESET_CHOICES,
    BUILTIN_TIP_CHOICES,
    CHANNEL_CHOICES,
    CTRL_CHOICES,
    CTRL_LABEL_MAP,
    DEL_PRESET_BTN,
    DUAL_LABEL_MAP,
    DUAL_MODE_CHOICES,
    FG_SWATCHES,
    FLOW_LABEL,
    HARDNESS_LABEL,
    IMPORT_BTN,
    LOCK_LABEL,
    NOISE_LABEL,
    PAINT_MODE_CHOICES,
    RESET_PRESET_BTN,
    ROUNDNESS_LABEL,
    SAVE_PRESET_BTN,
    SMOOTHING_LABEL,
    SPACE_CHOICES,
    SPACING_LABEL,
    STROKE_OPACITY_LABEL,
    SWAP_FGBG_BTN,
    TIP_LABEL,
    brush_version_tuple,
    init_brush_state,
    load_brush_config_into_card,
    serialize_brush_config,
)

_DYN_SECTIONS = ("shape", "scatter", "dual", "transfer", "color", "wet_edges")
_PAGE_SIZE = 16


def _section_summary(card, sec):
    tag = f" · {iface_('Locked')}" if sec in card.dyn_locks else ""
    if sec == "shape":
        bits = [f"{int(round(card.size_jitter * 100))}%"] if card.size_jitter > 0 else []
        if card.size_control != "OFF":
            bits.append(iface_(CTRL_LABEL_MAP.get(card.size_control, n_("Off"))))
        if card.angle_control != "OFF":
            bits.append(iface_(ANG_LABEL_MAP.get(card.angle_control, n_("Off"))))
        return f"{iface_('Shape Dynamics')} ({' · '.join(bits) or iface_('Off')}{tag})"
    if sec == "scatter":
        s = f"{int(round(card.scatter_amount * 100))}% ×{card.scatter_count}" if (card.scatter_amount > 0 or card.scatter_count > 1) else iface_("Off")
        return f"{iface_('Scattering')} ({s}{tag})"
    if sec == "dual":
        s = iface_(DUAL_LABEL_MAP.get(card.dual_mode, n_("Multiply"))) if card.dual_enabled else iface_("Off")
        return f"{iface_('Dual Brush')} ({s}{tag})"
    if sec == "transfer":
        if card.flow_jitter > 0 or card.opacity_jitter > 0 or card.flow_control != "OFF" or card.opacity_control != "OFF":
            s = f"{iface_('Flow')} {int(round(card.flow_jitter * 100))}% · {iface_('Opacity')} {int(round(card.opacity_jitter * 100))}%"
        else:
            s = iface_("Off")
        return f"{iface_('Transfer')} ({s}{tag})"
    if sec == "color":
        active = card.fg_bg_jitter > 0 or card.rough_jitter > 0 or card.hue_jitter > 0 or card.sat_jitter > 0 or card.bri_jitter > 0
        s = f"{iface_('FG/BG')} {int(round(card.fg_bg_jitter * 100))}% · PBR" if active else iface_("Off")
        return f"{iface_('Color & PBR Dynamics')} ({s}{tag})"
    s = f"{int(round(card.wet_strength * 100))}%" if card.wet_enabled else iface_("Off")
    return f"{iface_('Wet Edges')} ({s}{tag})"


def build_brush_tab(card, b, snap, region_h, scale, *, brush_rad_label, mirror_label, triplanar_label, bake_btn, done_btn):
    """Render the collapsible Brush & Dynamics tab inside ``b`` with paginated presets & fixed scroll container."""
    all_presets = [(k, iface_(l)) for k, l in BUILTIN_PRESET_CHOICES]
    for pid, plbl in getattr(snap, "brush_presets", ()):
        if pid not in PAINTERLY_BRUSH_PRESETS:
            all_presets.append((pid, plbl))
    n_pages = max(1, (len(all_presets) + _PAGE_SIZE - 1) // _PAGE_SIZE)
    card.preset_page = max(0, min(n_pages - 1, int(card.preset_page)))
    page_opts = all_presets[card.preset_page * _PAGE_SIZE : (card.preset_page + 1) * _PAGE_SIZE]
    if not any(k == card.brush_preset for k, _ in page_opts):
        hit = next(((k, l) for k, l in all_presets if k == card.brush_preset), None)
        if hit is not None:
            page_opts = [hit] + page_opts[: _PAGE_SIZE - 1]
    tip_opts = [(k, iface_(l)) for k, l in BUILTIN_TIP_CHOICES]
    for tid, tlbl in getattr(snap, "brush_tips", ()):
        if tid not in BUILTIN_TIPS:
            tip_opts.append((tid, tlbl))

    b.segmented("paint_target", [(k, iface_(l)) for k, l in PAINT_MODE_CHOICES], card.paint_target, width=b.inner)
    b.gap(3)
    if card.paint_target == "CHANNELS":
        b.segmented("paint_channels", [(k, iface_(l)) for k, l in CHANNEL_CHOICES], card.paint_channels, width=b.inner)
        b.gap(3)
    b.paragraph(iface_(BRUSH_PRESET_LABEL) + (f" ({card.preset_page + 1}/{n_pages})" if n_pages > 1 else ""), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice("brush_preset", page_opts, card.brush_preset, "choice_open",
             open=lambda: not card.fold.folded and card.open_choice == "brush_preset", close_action="choice_close")
    b.gap(3)
    can_del = card.brush_preset not in PAINTERLY_BRUSH_PRESETS
    b.buttons([
        ("import_brushes", None, iface_(IMPORT_BTN), "secondary", True),
        ("save_brush_preset", None, iface_(SAVE_PRESET_BTN), "secondary", True),
        ("delete_brush_preset", None, iface_(DEL_PRESET_BTN), "secondary", can_del),
        ("reset_brush_preset", None, iface_(RESET_PRESET_BTN), "secondary", True),
    ], align="left", height=24)
    if n_pages > 1:
        b.gap(2)
        b.buttons([
            ("preset_page_prev", None, "<", "secondary", card.preset_page > 0),
            ("preset_page_next", None, ">", "secondary", card.preset_page + 1 < n_pages),
        ], align="left", height=22)
    b.gap(4)

    b.scroll_begin("pbr_brush_scroll")
    b.paragraph(iface_(TIP_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    b.choice("stencil", tip_opts, card.stencil, "choice_open",
             open=lambda: not card.fold.folded and card.open_choice == "stencil", close_action="choice_close")
    b.gap(3)
    b.segmented("radius_space", [(k, iface_(l)) for k, l in SPACE_CHOICES], card.radius_space, width=b.inner)
    b.gap(3)
    b.slider("slider", "brush_radius", iface_(brush_rad_label), card.brush_radius, 0.01, 0.35, unit=(" m" if card.radius_space == "SCENE" else " uv"))
    b.gap(2)
    if str(card.stencil).upper() == "ROUND_SOFT":
        b.slider("slider", "brush_hardness", iface_(HARDNESS_LABEL), card.brush_hardness, 0.0, 0.99, unit="")
        b.gap(2)
    b.slider("slider", "brush_spacing", iface_(SPACING_LABEL), card.brush_spacing, 0.01, 2.0, unit="")
    b.gap(2)
    b.slider("slider", "brush_roundness", iface_(ROUNDNESS_LABEL), card.brush_roundness, 0.05, 1.0, unit="")
    b.gap(2)
    b.slider("slider", "brush_angle", iface_(ANGLE_LABEL), card.brush_angle, -180.0, 180.0, unit="°")
    b.gap(2)
    b.slider("slider", "brush_flow", iface_(FLOW_LABEL), card.brush_flow, 0.01, 1.0, unit="")
    b.gap(2)
    b.slider("slider", "stroke_opacity", iface_(STROKE_OPACITY_LABEL), card.stroke_opacity, 0.05, 1.0, unit="")
    b.gap(3)
    if card.paint_target == "CHANNELS" and card.paint_channels != "COLOR":
        b.slider("slider", "pbr_roughness", iface_("Paint Roughness"), card.pbr_roughness, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "pbr_metallic", iface_("Paint Metallic"), card.pbr_metallic, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "pbr_height", iface_("Paint Height"), card.pbr_height, -1.0, 1.0, unit="")
        b.gap(3)

    for sec in _DYN_SECTIONS:
        expanded = (card.open_dyn_section == sec)
        b.disclosure(f"dyn_sec_{sec}", _section_summary(card, sec), expanded, size=12.0)
        if expanded:
            b.gap(2)
            _build_dyn_section(card, b, sec, tip_opts)
            b.gap(2)
            b.toggle(f"lock_{sec}", None, iface_(LOCK_LABEL), sec in card.dyn_locks)
            b.gap(3)

    b.gap(3)
    b.slider("slider", "brush_noise", iface_(NOISE_LABEL), card.brush_noise, 0.0, 1.0, unit="")
    b.gap(2)
    b.slider("slider", "brush_buildup", iface_(BUILDUP_LABEL), card.brush_buildup, 0.0, 1.0, unit="")
    b.gap(2)
    b.slider("slider", "smoothing_px", iface_(SMOOTHING_LABEL), card.smoothing_px, 0.0, 48.0, unit=" px")
    b.gap(2)
    b.toggle("toggle_mirror", None, iface_(mirror_label), card.mirror_x)
    b.gap(2)
    b.toggle("toggle_triplanar", None, iface_(triplanar_label), card.triplanar)
    b.scroll_end()

    b.gap(5)
    act_lbl = iface_("Erase Brush") if card.paint_target == "ERASE" else (iface_("Mask Brush") if card.paint_target == "MASK" else iface_("Paint Brush"))
    b.buttons([
        ("paint_brush", None, act_lbl, "primary", bool(snap.object_name)),
        ("bake_maps", None, iface_(bake_btn), "secondary", bool(snap.object_name)),
        ("done", None, iface_(done_btn), "secondary", True),
    ], align="left", height=28)
    avail = max(180 * scale, region_h - 48 * scale)
    b.limit(min(580 * scale, avail), minimum=140)
    b.collapse_button("collapse", False)
    b.close_button("done")
    return b


def _build_dyn_section(card, b, sec, tip_opts):
    if sec == "shape":
        b.slider("slider", "size_jitter", iface_("Size Jitter"), card.size_jitter, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "min_diameter", iface_("Min Diameter"), card.min_diameter, 0.0, 1.0, unit="")
        b.gap(2)
        b.choice("size_control", [(k, iface_(l)) for k, l in CTRL_CHOICES], card.size_control, "choice_open",
                 open=lambda: not card.fold.folded and card.open_choice == "size_control", close_action="choice_close")
        b.gap(2)
        b.slider("slider", "angle_jitter", iface_("Angle Jitter"), card.angle_jitter, 0.0, 1.0, unit="")
        b.gap(2)
        b.choice("angle_control", [(k, iface_(l)) for k, l in ANG_CTRL_CHOICES], card.angle_control, "choice_open",
                 open=lambda: not card.fold.folded and card.open_choice == "angle_control", close_action="choice_close")
        b.gap(2)
        b.slider("slider", "roundness_jitter", iface_("Roundness Jitter"), card.roundness_jitter, 0.0, 1.0, unit="")
        b.gap(2)
        b.toggle("toggle_flip_x_j", None, iface_("Flip X Jitter"), card.flip_x_jitter)
        b.gap(2)
        b.toggle("toggle_flip_y_j", None, iface_("Flip Y Jitter"), card.flip_y_jitter)
    elif sec == "scatter":
        b.slider("slider", "scatter_amount", iface_("Scatter"), card.scatter_amount, 0.0, 5.0, unit="")
        b.gap(2)
        b.toggle("toggle_scatter_both", None, iface_("Both Axes"), card.scatter_both)
        b.gap(2)
        b.slider("slider", "scatter_count", iface_("Count"), card.scatter_count, 1, 16, unit="")
        b.gap(2)
        b.slider("slider", "scatter_count_jitter", iface_("Count Jitter"), card.scatter_count_jitter, 0.0, 1.0, unit="")
    elif sec == "dual":
        b.toggle("toggle_dual", None, iface_("Enable Dual Brush"), card.dual_enabled)
        b.gap(2)
        b.choice("dual_tip", tip_opts, card.dual_tip, "choice_open",
                 open=lambda: not card.fold.folded and card.open_choice == "dual_tip", close_action="choice_close")
        b.gap(2)
        b.choice("dual_mode", [(k, iface_(l)) for k, l in DUAL_MODE_CHOICES], card.dual_mode, "choice_open",
                 open=lambda: not card.fold.folded and card.open_choice == "dual_mode", close_action="choice_close")
        b.gap(2)
        b.slider("slider", "dual_scale", iface_("Dual Scale"), card.dual_scale, 0.1, 3.0, unit="")
        b.gap(2)
        b.slider("slider", "dual_spacing", iface_("Dual Spacing"), card.dual_spacing, 0.02, 2.0, unit="")
        b.gap(2)
        b.slider("slider", "dual_scatter", iface_("Dual Scatter"), card.dual_scatter, 0.0, 4.0, unit="")
        b.gap(2)
        b.slider("slider", "dual_count", iface_("Dual Count"), card.dual_count, 1, 16, unit="")
        b.gap(2)
        b.toggle("toggle_dual_flip", None, iface_("Flip Dual Tip"), card.dual_flip)
    elif sec == "transfer":
        b.slider("slider", "flow_jitter", iface_("Flow Jitter"), card.flow_jitter, 0.0, 1.0, unit="")
        b.gap(2)
        b.choice("flow_control", [(k, iface_(l)) for k, l in CTRL_CHOICES], card.flow_control, "choice_open",
                 open=lambda: not card.fold.folded and card.open_choice == "flow_control", close_action="choice_close")
        b.gap(2)
        b.slider("slider", "opacity_jitter", iface_("Opacity Jitter"), card.opacity_jitter, 0.0, 1.0, unit="")
        b.gap(2)
        b.choice("opacity_control", [(k, iface_(l)) for k, l in CTRL_CHOICES], card.opacity_control, "choice_open",
                 open=lambda: not card.fold.folded and card.open_choice == "opacity_control", close_action="choice_close")
    elif sec == "color":
        b.swatch_strip("fg_swatch", [(k, iface_(l), c) for k, l, c in FG_SWATCHES], card.fg_swatch)
        b.gap(2)
        b.swatch_strip("bg_swatch", [(k, iface_(l), c) for k, l, c in BG_SWATCHES], card.bg_swatch)
        b.gap(2)
        b.buttons([("swap_fg_bg", None, iface_(SWAP_FGBG_BTN), "secondary", True)], align="left", height=22)
        b.gap(2)
        b.slider("slider", "fg_r", iface_("FG Red"), card.fg_r, 0.0, 1.0, unit="")
        b.gap(1)
        b.slider("slider", "fg_g", iface_("FG Green"), card.fg_g, 0.0, 1.0, unit="")
        b.gap(1)
        b.slider("slider", "fg_b", iface_("FG Blue"), card.fg_b, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "fg_bg_jitter", iface_("FG / BG Jitter"), card.fg_bg_jitter, 0.0, 1.0, unit="")
        b.gap(2)
        b.toggle("toggle_per_tip", None, iface_("Apply Per Tip"), card.color_per_tip)
        b.gap(2)
        b.slider("slider", "hue_jitter", iface_("Hue Jitter"), card.hue_jitter, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "sat_jitter", iface_("Saturation Jitter"), card.sat_jitter, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "bri_jitter", iface_("Brightness Jitter"), card.bri_jitter, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "rough_jitter", iface_("Roughness Jitter"), card.rough_jitter, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "height_jitter", iface_("Height Jitter"), card.height_jitter, 0.0, 1.0, unit="")
    elif sec == "wet_edges":
        b.toggle("toggle_wet", None, iface_("Enable Wet Edges"), card.wet_enabled)
        b.gap(2)
        b.slider("slider", "wet_width", iface_("Rim Width"), card.wet_width, 0.02, 0.5, unit="")
        b.gap(2)
        b.slider("slider", "wet_strength", iface_("Rim Strength"), card.wet_strength, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "wet_darken", iface_("Edge Darken"), card.wet_darken, 0.0, 1.0, unit="")
        b.gap(2)
        b.slider("slider", "wet_ridge", iface_("Height Ridge"), card.wet_ridge, 0.0, 1.0, unit="")


def handle_brush_act(card, action, value):
    """Handle Brush-tab-specific actions. Returns True if consumed."""
    if action == "brush_preset" and value:
        cur = serialize_brush_config(card)
        scene_presets = getattr(card.source, "scene_brush_presets", lambda: {})()
        merged, hrd, flw, opc = apply_preset_with_locks(cur, str(value), card.dyn_locks, scene_presets=scene_presets)
        card.brush_preset = str(value)
        load_brush_config_into_card(card, merged, hardness=hrd, flow=flw, opacity=opc)
        card.open_choice = None
        return True
    if action == "reset_brush_preset":
        scene_presets = getattr(card.source, "scene_brush_presets", lambda: {})()
        cfg, hrd, flw, opc = resolve_brush_config(card.brush_preset, scene_presets=scene_presets)
        load_brush_config_into_card(card, cfg, hardness=hrd, flow=flw, opacity=opc)
        return True
    if action == "preset_page_prev":
        card.preset_page = max(0, int(card.preset_page) - 1)
        return True
    if action == "preset_page_next":
        card.preset_page = int(card.preset_page) + 1
        return True
    if action in ("paint_target", "paint_channels", "radius_space") and value:
        setattr(card, action, str(value))
        return True
    if action == "swap_fg_bg":
        card.fg_color, card.bg_color = list(card.bg_color), list(card.fg_color)
        card.fg_r, card.fg_g, card.fg_b = card.fg_color[0], card.fg_color[1], card.fg_color[2]
        return True
    if action.startswith("dyn_sec_"):
        sec = action[len("dyn_sec_"):]
        card.open_dyn_section = None if card.open_dyn_section == sec else sec
        card.open_choice = None
        return True
    if action.startswith("lock_"):
        sec = action[len("lock_"):]
        card.dyn_locks.discard(sec) if sec in card.dyn_locks else card.dyn_locks.add(sec)
        return True
    if action in ("size_control", "angle_control", "dual_tip", "dual_mode", "flow_control", "opacity_control"):
        setattr(card, action, str(value))
        card.open_choice = None
        return True
    if action == "fg_swatch":
        card.fg_swatch = str(value)
        for k, _l, col in FG_SWATCHES:
            if k == value:
                card.fg_color = list(col)
                card.fg_r, card.fg_g, card.fg_b = col[0], col[1], col[2]
        return True
    if action == "bg_swatch":
        card.bg_swatch = str(value)
        for k, _l, col in BG_SWATCHES:
            if k == value:
                card.bg_color = list(col)
        return True
    toggle_map = {
        "toggle_flip_x_j": "flip_x_jitter", "toggle_flip_y_j": "flip_y_jitter",
        "toggle_scatter_both": "scatter_both", "toggle_dual": "dual_enabled",
        "toggle_dual_flip": "dual_flip", "toggle_per_tip": "color_per_tip", "toggle_wet": "wet_enabled",
    }
    if action in toggle_map:
        attr = toggle_map[action]
        setattr(card, attr, not bool(getattr(card, attr)))
        return True
    if ctrl.step_slider(card, action, value, BRUSH_SLIDER_SPECS):
        if action in ("fg_r", "fg_g", "fg_b") or (isinstance(value, tuple) and value and value[0] in ("fg_r", "fg_g", "fg_b")):
            card.fg_color = [float(card.fg_r), float(card.fg_g), float(card.fg_b), 1.0]
        return True
    return False
