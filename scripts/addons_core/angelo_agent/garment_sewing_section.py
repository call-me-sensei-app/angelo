# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dedicated folded 'Gather & Sew (Sewing Folds)' section for ``garment_studio_card.py``.

Pure Python at module import (``NO_NUMPY_OK``, zero top-level ``bpy``); lazy-imports ``bpy`` only inside
``dispatch_sewing_card_action`` when the artist clicks an action button.
"""

from .ui_text import iface_, n_

SEW_SECTION = n_("Gather & Sew (Sewing Folds)")
SEW_HINT = n_("Bridge a wider skirt/panel to a rim or insert pinch tucks, then simulate or sculpt live.")
SEW_MODE_LABEL = n_("Gather Mode")
SEW_OPENING_LABEL = n_("Opening / Target")
SEW_PATTERN_LABEL = n_("Tuck Pattern")
SEW_RATIO_LABEL = n_("Fullness Ratio")
SEW_LENGTH_LABEL = n_("Panel Length")
SEW_FINISH_LABEL = n_("Seam Finish")

SEW_GATHER_SIM_BTN = n_("Gather & Simulate")
SEW_GATHER_LIVE_BTN = n_("Stage for Live Drape")

SEW_GATHER_DONE = n_("Gathered ({mode}, {ratio:.2f}×) · Gap {gap:.1f} mm · Folds {depth:.1f} mm ({islands} island)")
SEW_GATHER_STAGED = n_("Staged {threads} sewing threads ({mode}) — drag to sculpt live or press R to redrape")

SEW_MODE_CHOICES = (
    ("AUTO", n_("Auto (Smart Detect)")),
    ("SKIRT_GATHER", n_("Add Gathered Skirt")),
    ("BRIDGE_RIMS", n_("Bridge Two Rims")),
    ("SURFACE_TUCKS", n_("Pinch / Ruche Tucks")),
)
SEW_OPENING_CHOICES = (
    ("BOTTOM", n_("Bottom Rim")),
    ("TOP", n_("Top Rim")),
    ("LOOP_NORMAL", n_("Angled Cuff / Loop Normal")),
    ("MID_BAND", n_("Mid-Sleeve / Waist Band")),
    ("SELECTION", n_("Edit-Mode Selection")),
)
SEW_PATTERN_CHOICES = (
    ("RADIAL", n_("Natural Gather (Radial)")),
    ("STAGGERED_TUCKS", n_("Staggered Tucks")),
    ("DIRECTIONAL_PLEATS", n_("Directional Pleats")),
)
SEW_RATIO_CHOICES = (
    ("1.4", n_("1.4× Soft")),
    ("1.8", n_("1.8× Classic")),
    ("2.4", n_("2.4× Full")),
)
SEW_LENGTH_CHOICES = (
    ("200", n_("200 mm (Peplum / Ruffle)")),
    ("340", n_("340 mm (Skirt)")),
    ("520", n_("520 mm (Long Skirt)")),
)
SEW_FINISH_CHOICES = (
    ("AUTO", n_("Auto (Watertight Seam)")),
    ("BRIDGE_FACES", n_("Bridge Seam Faces")),
    ("KEEP_THREADS", n_("Keep Sewing Threads")),
    ("REMOVE", n_("Remove Threads Only")),
)

SEW_GATHER_CARD_ACTIONS = frozenset({
    "proc_sew_gather",
    "proc_sew_gather_live",
})

_SEW_CHOICE_KEYS = ("sew_mode", "sew_opening", "sew_pattern", "sew_ratio", "sew_length", "sew_finish")


def init_sewing_state(card):
    card.sew_gather_open = False
    card.sew_mode = "AUTO"
    card.sew_opening = "BOTTOM"
    card.sew_pattern = "STAGGERED_TUCKS"
    card.sew_ratio = "1.8"
    card.sew_length = "340"
    card.sew_finish = "AUTO"


def sewing_version_tuple(card):
    return (
        card.sew_gather_open,
        card.sew_mode,
        card.sew_opening,
        card.sew_pattern,
        card.sew_ratio,
        card.sew_length,
        card.sew_finish,
    )


def sewing_options(card):
    opening = card.sew_opening
    tuck_target = opening if opening in ("MID_BAND", "SELECTION") else "OPENING"
    rim_opening = "BOTTOM" if opening in ("MID_BAND", "SELECTION") else opening
    return {
        "sew_mode": card.sew_mode,
        "sew_opening": rim_opening,
        "sew_tuck_target": tuck_target,
        "sew_pattern": card.sew_pattern,
        "sew_ratio": float(card.sew_ratio),
        "sew_length_mm": float(card.sew_length),
        "sew_finish": card.sew_finish,
    }


def handle_sewing_ui_action(card, action, value):
    if action == "toggle_sew_gather":
        card.sew_gather_open = not card.sew_gather_open
        card.open_choice = None
        return True
    if action in _SEW_CHOICE_KEYS:
        setattr(card, action, value)
        card.open_choice = None
        return True
    return False


def build_sewing_gather_section(card, b, kit, state):
    has_garment = bool(state.garment_name)
    b.disclosure("toggle_sew_gather", iface_(SEW_SECTION), card.sew_gather_open, size=12.5)
    if not card.sew_gather_open:
        return
    b.gap(3)
    b.paragraph(iface_(SEW_HINT), 11.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(4)
    b.buttons([
        ("proc_sew_gather", None, iface_(SEW_GATHER_SIM_BTN), "primary", has_garment),
        ("proc_sew_gather_live", None, iface_(SEW_GATHER_LIVE_BTN), "secondary", has_garment),
    ], align="left", height=32)
    b.gap(4)
    b.paragraph(iface_(SEW_MODE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
    card._choice(b, "sew_mode", SEW_MODE_CHOICES, card.sew_mode)
    b.gap(3)
    b.paragraph(iface_(SEW_OPENING_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
    card._choice(b, "sew_opening", SEW_OPENING_CHOICES, card.sew_opening)
    b.gap(3)
    b.paragraph(iface_(SEW_PATTERN_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
    card._choice(b, "sew_pattern", SEW_PATTERN_CHOICES, card.sew_pattern)
    b.gap(3)
    b.paragraph(iface_(SEW_RATIO_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
    card._choice(b, "sew_ratio", SEW_RATIO_CHOICES, card.sew_ratio)
    if card.sew_mode in ("AUTO", "SKIRT_GATHER"):
        b.gap(3)
        b.paragraph(iface_(SEW_LENGTH_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
        card._choice(b, "sew_length", SEW_LENGTH_CHOICES, card.sew_length)
    b.gap(3)
    b.paragraph(iface_(SEW_FINISH_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2); b.gap(2)
    card._choice(b, "sew_finish", SEW_FINISH_CHOICES, card.sew_finish)


def dispatch_sewing_card_action(garment, body, second_garment, action, options, card_mod, modal_reply):
    """Run ``SEW_GATHER_FOLDS`` (simulate or stage-for-live-drape) from the Garment Studio card."""
    import bpy
    from . import garment_procedural_ops as pops

    stage_live = (action == "proc_sew_gather_live")
    res = bpy.ops.angelo.garment_procedural_shell(
        "EXEC_DEFAULT", True,
        target_name=garment.name,
        body_name=body.name if (body is not None and body != garment) else "",
        garment_name=second_garment.name if (second_garment is not None and second_garment != garment) else "",
        operation="SEW_GATHER_FOLDS",
        gather_mode=options.get("sew_mode", "AUTO"),
        opening=options.get("sew_opening", "BOTTOM"),
        tuck_target=options.get("sew_tuck_target", "OPENING"),
        tuck_pattern=options.get("sew_pattern", "STAGGERED_TUCKS"),
        gather_ratio=float(options.get("sew_ratio", 1.8)),
        panel_length_mm=float(options.get("sew_length_mm", 340.0)),
        seam_finish=("KEEP_THREADS" if stage_live else options.get("sew_finish", "AUTO")),
        simulate_gather=(not stage_live),
        fabric_preset=options.get("fabric_preset", "AUTO"),
    )
    if not (res & {"FINISHED"}):
        return False, card_mod.ERROR_KIND, iface_(n_("Sewing gather step failed")), ""
    rec = pops.last_procedural_receipt()
    mode_lbl = str(rec.get("resolved_mode") or options.get("sew_mode", "AUTO")).replace("_", " ").title()
    if stage_live:
        mres = bpy.ops.angelo.garment_live_drape(
            "INVOKE_DEFAULT", garment_name=garment.name,
            body_name=body.name if (body is not None and body != garment) else "",
            fabric_preset=options.get("fabric_preset", "AUTO"),
        )
        ok, kind, title, body_txt = modal_reply(mres, SEW_GATHER_STAGED, threads=rec.get("loose_edges_created", 0), mode=mode_lbl)
        return ok, kind, title, body_txt
    msg = iface_(
        SEW_GATHER_DONE, mode=mode_lbl,
        ratio=float(rec.get("measured_gather_ratio", options.get("sew_ratio", 1.8))),
        gap=float(rec.get("mean_seam_gap_mm", 0.0)),
        depth=float(rec.get("fold_depth_mm", 0.0)),
        islands=int(rec.get("island_count", 1)),
    )
    return True, card_mod.SUCCESS_KIND, msg, ""
