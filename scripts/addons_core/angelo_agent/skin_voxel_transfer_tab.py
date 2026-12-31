# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Weight Transfer tab builder & controls for ``SkinVoxelCard`` (NO_NUMPY_OK)."""

from . import card_kit as kit
from .ui_text import iface_, n_

TAB_TRANSFER = n_("Transfer")
SUBTITLE_TRANSFER = n_("Smooth weight transfer for double-walled & loose garments (zero geometry edits).")
WT_CHIP_EMPTY = n_("Select Source + Target Mesh")
WT_CHIP_NO_WEIGHTS = n_("Source '{src}' has no skin weights")
WT_CHIP_PAIR = n_("{src} \u2192 {tgt}")
WT_CHIP_MULTI = n_("{src} \u2192 {tgt} (+{extra})")
WT_CHIP_NATIVE = n_("Native solver ready")
WT_CHIP_FALLBACK = n_("CPU fallback")

WT_PRESET_LABEL = n_("Quick Preset")
WT_INPAINT_LABEL = n_("Inpaint Mode")
WT_ANATOMY_LABEL = n_("Anatomy Guard")
WT_AUTO_DIST_LABEL = n_("Auto Max Distance")
WT_MASKS_SECTION = n_("Masks & Armature Binding")
WT_MASKS_SECTION_ACTIVE = n_("Masks & Binding ({count} active)")
WT_MASK_HELP = n_("Transfer Mask limits where weights write; Inpaint Mask forces smooth fill.")
WT_TMASK_LABEL = n_("Transfer Mask (Vertex Group)")
WT_IMASK_LABEL = n_("Inpaint Mask (Vertex Group)")
WT_INV_TMASK_LABEL = n_("Invert Transfer Mask")
WT_INV_IMASK_LABEL = n_("Invert Inpaint Mask")
WT_BIND_LABEL = n_("Armature Binding")
WT_RIGID_LABEL = n_("Keep buttons & trim rigid")
WT_DIAG_LABEL = n_("Write inpainted inspection group")
WT_TRANSFER_BTN = n_("Transfer Weights")
WT_SWAP_BTN = n_("Swap")
WT_PAINT_MASK_BTN = n_("Paint Inpaint Mask")
WT_INSPECT_WP_BTN = n_("Inspect in Weight Paint")

WT_PRESETS = (
    ("FITTED", n_("Fitted Garment"), ("POINT", "AUTO", 55, 0.20, True, 50)),
    ("DOUBLE_WALL", n_("Double-Walled / Lined"), ("POINT", "AUTO", 65, 0.25, True, 60)),
    ("LOOSE_PROPS", n_("Loose / Props"), ("POINT", "OFF", 85, 0.35, False, 120)),
)
WT_INPAINT_CHOICES = (
    ("POINT", n_("Cross-Shell / Double-Wall (Recommended)")),
    ("SURFACE", n_("Surface Only")),
)
WT_ANATOMY_CHOICES = (
    ("AUTO", n_("Auto (Humanoid Guard)")),
    ("ON", n_("On (Strict Limb Isolation)")),
    ("OFF", n_("Off (Props / Non-Humanoid)")),
)
WT_BIND_CHOICES = (
    ("AUTO", n_("Auto (Bind if Compatible)")),
    ("MATCH_SOURCE", n_("Match Source Armature")),
    ("WEIGHTS_ONLY", n_("Weights Only (No Modifier)")),
)
WT_SLIDER_SPECS = {
    "wt_max_angle": ("wt_max_angle", 5, 175, 5),
    "wt_max_dist_mm": ("wt_max_dist_mm", 5, 500, 5),
    "wt_smooth": ("wt_smooth", 0.0, 1.0, 0.05),
    "wt_inpaint_thresh": ("wt_inpaint_thresh", 0.0, 1.0, 0.05),
}

_NONE_VG = ("", n_("None"))


def init_transfer_state(card):
    """Initialize Robust Weight Transfer control state on ``SkinVoxelCard``."""
    card.wt_preset = "DOUBLE_WALL"
    card.wt_inpaint_mode = "POINT"
    card.wt_anatomy_guard = "AUTO"
    card.wt_use_auto_dist = True
    card.wt_max_dist_mm = 60
    card.wt_max_angle = 60
    card.wt_smooth = 0.25
    card.wt_transfer_mask = ""
    card.wt_invert_tmask = False
    card.wt_inpaint_mask = ""
    card.wt_invert_imask = False
    card.wt_inpaint_thresh = 0.50
    card.wt_bind_armature = "AUTO"
    card.wt_rigid_islands = True
    card.wt_write_diag = False
    card.wt_opts_open = False


def transfer_version_tuple(card, snap):
    """State tuple folded into ``SkinVoxelCard.version()`` for redraw invalidation."""
    return (
        snap.wt_source_name, snap.wt_target_name, snap.wt_target_count,
        snap.wt_target_vgroups, snap.wt_native_eigen, snap.wt_source_weighted,
        card.wt_preset, card.wt_inpaint_mode, card.wt_anatomy_guard,
        card.wt_use_auto_dist, card.wt_max_dist_mm, card.wt_max_angle, card.wt_smooth,
        card.wt_transfer_mask, card.wt_invert_tmask, card.wt_inpaint_mask,
        card.wt_invert_imask, card.wt_inpaint_thresh, card.wt_bind_armature,
        card.wt_rigid_islands, card.wt_write_diag, card.wt_opts_open,
    )


def build_transfer_chips(snap, chip_done, chip_warn, chip_preview):
    """Build status chips for the Weight Transfer tab."""
    chips = []
    has_pair = bool(snap.wt_source_name and snap.wt_target_name and snap.wt_source_name != snap.wt_target_name)
    if has_pair and not snap.wt_source_weighted:
        chips.append((chip_warn, iface_(WT_CHIP_NO_WEIGHTS, src=snap.wt_source_name)))
    elif has_pair:
        extra = max(0, int(snap.wt_target_count) - 1)
        lbl = (
            iface_(WT_CHIP_MULTI, src=snap.wt_source_name, tgt=snap.wt_target_name, extra=extra)
            if extra > 0
            else iface_(WT_CHIP_PAIR, src=snap.wt_source_name, tgt=snap.wt_target_name)
        )
        chips.append((chip_done, lbl))
    else:
        chips.append((chip_warn, iface_(WT_CHIP_EMPTY)))
    chips.append((
        chip_done if snap.wt_native_eigen else chip_preview,
        iface_(WT_CHIP_NATIVE if snap.wt_native_eigen else WT_CHIP_FALLBACK),
    ))
    return chips


def _vgroup_choices(snap, current):
    opts = [_NONE_VG]
    seen = {""}
    for name in (snap.wt_target_vgroups or ()):
        if name and name not in seen:
            opts.append((name, name))
            seen.add(name)
    if current and current not in seen:
        opts.append((current, current))
    return tuple(opts)


def build_transfer_tab(card, b, snap):
    """Render the Weight Transfer tab inside ``SkinVoxelCard``."""
    has_pair = bool(snap.wt_source_name and snap.wt_target_name and snap.wt_source_name != snap.wt_target_name)
    ready = bool(has_pair and snap.wt_source_weighted)
    b.paragraph(iface_(WT_PRESET_LABEL), 11.0, kit.MUTED, leading=1.15)
    b.gap(2)
    b.buttons([
        ("wt_preset:" + pid, None, iface_(plbl), "primary" if card.wt_preset == pid else "secondary", True)  # i18n: action token
        for pid, plbl, _vals in WT_PRESETS
    ], align="left", size=11.0, height=24)
    b.gap(3)
    b.paragraph(iface_(WT_INPAINT_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    card._choice(b, "wt_inpaint_mode", WT_INPAINT_CHOICES, card.wt_inpaint_mode)
    b.gap(3)
    b.paragraph(iface_(WT_ANATOMY_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    card._choice(b, "wt_anatomy_guard", WT_ANATOMY_CHOICES, card.wt_anatomy_guard)
    b.gap(3)
    b.toggle("toggle_wt_auto_dist", None, iface_(WT_AUTO_DIST_LABEL), card.wt_use_auto_dist)
    if not card.wt_use_auto_dist:
        b.gap(2)
        b.slider("slider", "wt_max_dist_mm", iface_("Max Distance"), card.wt_max_dist_mm, 5, 500, unit=" mm")
    b.gap(2)
    b.slider("slider", "wt_max_angle", iface_("Max Normal Angle"), card.wt_max_angle, 5, 175, unit="\u00b0")
    b.gap(2)
    b.slider("slider", "wt_smooth", iface_("Smooth"), card.wt_smooth, 0.0, 1.0, unit="")
    b.gap(2)
    b.slider("slider", "max_influences", iface_("Max Bone Influences"), card.max_influences, 0, 8, unit="")
    b.gap(3)
    active_masks = int(bool(card.wt_transfer_mask)) + int(bool(card.wt_inpaint_mask))
    sec_lbl = iface_(WT_MASKS_SECTION_ACTIVE, count=active_masks) if active_masks else iface_(WT_MASKS_SECTION)
    b.disclosure("toggle_wt_opts", sec_lbl, card.wt_opts_open, size=12.0)
    if card.wt_opts_open:
        b.gap(2)
        b.paragraph(iface_(WT_MASK_HELP), 10.5, kit.MUTED, leading=1.2)
        b.gap(3)
        b.paragraph(iface_(WT_TMASK_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.gap(1)
        tm_choices = _vgroup_choices(snap, card.wt_transfer_mask)
        b.choice("wt_transfer_mask", [(k, iface_(l) if k == "" else l) for k, l in tm_choices],
                 card.wt_transfer_mask, "choice_open",
                 open=lambda: not card.fold.folded and card.open_choice == "wt_transfer_mask",
                 close_action="choice_close")
        if card.wt_transfer_mask:
            b.gap(1)
            b.toggle("toggle_wt_inv_tmask", None, iface_(WT_INV_TMASK_LABEL), card.wt_invert_tmask)
        b.gap(2)
        b.paragraph(iface_(WT_IMASK_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.gap(1)
        im_choices = _vgroup_choices(snap, card.wt_inpaint_mask)
        b.choice("wt_inpaint_mask", [(k, iface_(l) if k == "" else l) for k, l in im_choices],
                 card.wt_inpaint_mask, "choice_open",
                 open=lambda: not card.fold.folded and card.open_choice == "wt_inpaint_mask",
                 close_action="choice_close")
        if card.wt_inpaint_mask:
            b.gap(1)
            b.toggle("toggle_wt_inv_imask", None, iface_(WT_INV_IMASK_LABEL), card.wt_invert_imask)
            b.gap(1)
            b.slider("slider", "wt_inpaint_thresh", iface_("Inpaint Mask Threshold"),
                     card.wt_inpaint_thresh, 0.0, 1.0, unit="")
        b.gap(2)
        b.paragraph(iface_(WT_BIND_LABEL), 11.0, kit.MUTED, leading=1.2)
        b.gap(1)
        card._choice(b, "wt_bind_armature", WT_BIND_CHOICES, card.wt_bind_armature)
        b.gap(2)
        b.toggle("toggle_wt_rigid", None, iface_(WT_RIGID_LABEL), card.wt_rigid_islands)
        b.gap(1)
        b.toggle("toggle_wt_diag", None, iface_(WT_DIAG_LABEL), card.wt_write_diag)
        b.gap(3)
        b.buttons([
            ("wt_paint_mask", None, iface_(WT_PAINT_MASK_BTN), "secondary", bool(snap.wt_target_name)),
            ("wt_inspect_wp", None, iface_(WT_INSPECT_WP_BTN), "secondary", bool(snap.wt_target_name)),
        ], align="left", size=11.0, height=24)
    b.gap(5)
    b.buttons([
        ("wt_transfer", None, iface_(WT_TRANSFER_BTN), "primary", ready),
        ("wt_swap", None, iface_(WT_SWAP_BTN), "secondary", has_pair and int(snap.wt_target_count) == 1),
    ], align="left", size=12.5, height=28)


def collect_transfer_params(card):
    """Collect Robust Weight Transfer parameters for ``_SkinVoxelSource.apply``."""
    return {
        "wt_inpaint_mode": card.wt_inpaint_mode,
        "wt_anatomy_guard": card.wt_anatomy_guard,
        "wt_use_auto_dist": bool(card.wt_use_auto_dist),
        "wt_max_dist_mm": float(card.wt_max_dist_mm),
        "wt_max_angle": float(card.wt_max_angle),
        "wt_smooth": float(card.wt_smooth),
        "wt_transfer_mask": card.wt_transfer_mask,
        "wt_invert_tmask": bool(card.wt_invert_tmask),
        "wt_inpaint_mask": card.wt_inpaint_mask,
        "wt_invert_imask": bool(card.wt_invert_imask),
        "wt_inpaint_thresh": float(card.wt_inpaint_thresh),
        "wt_bind_armature": card.wt_bind_armature,
        "wt_rigid_islands": bool(card.wt_rigid_islands),
        "wt_write_diag": bool(card.wt_write_diag),
    }


def handle_transfer_action(card, action, value):
    """Handle Weight Transfer tab UI-state actions; return True if consumed."""
    if isinstance(action, str) and action.startswith("wt_preset:"):
        pid = action.split(":", 1)[1]
        for k, _lbl, vals in WT_PRESETS:
            if k == pid:
                card.wt_preset = pid
                (card.wt_inpaint_mode, card.wt_anatomy_guard, card.wt_max_angle,
                 card.wt_smooth, card.wt_use_auto_dist, card.wt_max_dist_mm) = vals
                card.open_choice, card.confirm_remove = None, False
                return True
    toggles = {
        "toggle_wt_opts": "wt_opts_open",
        "toggle_wt_rigid": "wt_rigid_islands",
        "toggle_wt_auto_dist": "wt_use_auto_dist",
        "toggle_wt_inv_tmask": "wt_invert_tmask",
        "toggle_wt_inv_imask": "wt_invert_imask",
        "toggle_wt_diag": "wt_write_diag",
    }
    if action in toggles:
        attr = toggles[action]
        setattr(card, attr, not getattr(card, attr))
        card.open_choice, card.confirm_remove = None, False
        return True
    if action in ("wt_inpaint_mode", "wt_anatomy_guard", "wt_transfer_mask", "wt_inpaint_mask", "wt_bind_armature"):
        setattr(card, action, value)
        card.open_choice, card.confirm_remove = None, False
        return True
    if action == "wt_swap":
        card.open_choice, card.error = None, ""
        if hasattr(card.source, "swap_transfer"):
            card.source.swap_transfer()
        return True
    return False
