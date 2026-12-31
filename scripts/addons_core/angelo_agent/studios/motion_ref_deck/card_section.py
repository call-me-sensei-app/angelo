# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Animator Pack card sub-builder for Motion Video Reference Deck (NO_NUMPY_OK)."""

from ... import card_kit as kit
from ...ui_text import iface_, n_, plural_

REF_DECK_TAB = n_("Ref Deck")
REF_DECK_DESC = n_("Multi-clip video/image grid synced to timeline with flip, zoom, pan & draw-over.")
REF_DECK_BOARD_LABEL = n_("Board")
REF_DECK_NEW_BOARD_BTN = n_("+ Board")
REF_DECK_GRID_LABEL = n_("Grid & Opacity")
REF_DECK_OPEN_BTN = n_("Open Ref Deck")
REF_DECK_CLOSE_BTN = n_("Close Ref Deck")
REF_DECK_ADD_BTN = n_("Add Video / Image")
REF_DECK_SHEET_BTN = n_("Contact Sheet")
REF_DECK_SYNC_HERE_BTN = n_("Sync")
REF_DECK_FLIP_H_BTN = n_("Flip H")
REF_DECK_FLIP_V_BTN = n_("Flip V")
REF_DECK_GRAY_BTN = n_("B&W")
REF_DECK_GUIDE_FMT = n_("Guide: {mode}")
REF_DECK_RESET_AB_BTN = n_("Reset A-B")
REF_DECK_CLEAR_FRAME_BTN = n_("Clr Fr")
REF_DECK_CLEAR_DRAW_BTN = n_("Clr All")
REF_DECK_REMOVE_BTN = n_("Remove")

_GUIDE_SHORT = {
    "NONE": n_("Off"),
    "THIRDS": n_("3rds"),
    "CENTER_CROSS": n_("Cross"),
    "DYNAMIC_SYMMETRY": n_("Sym"),
    "PLUMB_LINE": n_("Plumb"),
}


def build_ref_deck_tab(card, b, state):
    """Render rich Ref Deck controls inside Animator Pack's Trails/Ghosts/Timing/Ref Deck section."""
    b.paragraph(iface_(REF_DECK_DESC), 11.0, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    clip_cnt = int(getattr(state, "ref_deck_clip_count", 0))
    boards = tuple(getattr(state, "ref_deck_boards", ()) or ())
    active_bid = str(getattr(state, "ref_deck_active_board_id", "main") or "main")
    board_nm = str(getattr(state, "ref_deck_board_name", "Main") or "Main")
    sel_clip = getattr(state, "ref_deck_selected_clip", ()) or ()

    status_txt = plural_(
        clip_cnt,
        "{count} clip on '{board}'",
        "{count} clips on '{board}'",
        board=board_nm,
    )
    if sel_clip:
        status_txt = f"{status_txt} · {sel_clip[1]}"
    b.paragraph(status_txt, 10.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)

    page_sz = 2 if len(boards) > 3 else 3
    b_pages = max(1, (len(boards) + page_sz - 1) // page_sz)
    b_pg = int(getattr(card, "ref_deck_board_page", 0)) % b_pages
    vis_boards = boards[b_pg * page_sz : (b_pg + 1) * page_sz]
    board_btns = [
        ("ref_deck_board_select", bid, f"{bnm} ({cnt})", "selected" if bid == active_bid else "secondary", True)
        for bid, bnm, cnt in vis_boards
    ]
    if b_pages > 1:
        board_btns.append(("ref_deck_board_page_next", None, f"{b_pg + 1}/{b_pages} ▸", "secondary", True))
    board_btns.append(("ref_deck_board_add", None, iface_(REF_DECK_NEW_BOARD_BTN), "secondary", len(boards) < 8))
    b.buttons(board_btns, align="left", height=20)
    b.gap(2)

    b.paragraph(iface_(REF_DECK_GRID_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(1)
    cur_grid = str(getattr(state, "ref_deck_grid", "") or card.ref_deck_grid or "2X2").upper()
    b.buttons([
        ("ref_deck_grid", gm, gm.lower(), "selected" if cur_grid == gm else "secondary", True)
        for gm in ("1X1", "2X1", "2X2", "3X3")
    ], align="left", height=20)
    b.gap(1)
    cur_op = float(getattr(state, "ref_deck_opacity", 0.92) or 0.92)
    b.buttons([
        ("ref_deck_opacity", val, lbl, "selected" if abs(cur_op - float(val)) < 0.06 else "secondary", True)
        for val, lbl in (("0.55", "55%"), ("0.75", "75%"), ("0.92", "92%"), ("1.0", "100%"))
    ], align="left", height=20)
    b.gap(2)

    deck_open = bool(getattr(state, "ref_deck_open", False))
    b.buttons([
        ("ref_deck_toggle", None, iface_(REF_DECK_CLOSE_BTN if deck_open else REF_DECK_OPEN_BTN), "primary", True),
        ("ref_deck_add", None, iface_(REF_DECK_ADD_BTN), "secondary", True),
    ], align="left", height=24)

    if clip_cnt > 0:
        has_sel = bool(sel_clip)
        b.gap(2)
        cur_spd = float(sel_clip[2]) if len(sel_clip) >= 3 else 1.0
        spd_lbl = f"{cur_spd:g}×"
        flip_h_on = bool(getattr(state, "ref_deck_flip_h", False))
        flip_v_on = bool(sel_clip[3]) if len(sel_clip) >= 4 else False
        gray_on = bool(sel_clip[6]) if len(sel_clip) >= 7 else False
        gmode = str(sel_clip[7]).upper() if len(sel_clip) >= 8 else "NONE"
        g_lbl = iface_(REF_DECK_GUIDE_FMT, mode=iface_(_GUIDE_SHORT.get(gmode, _GUIDE_SHORT["NONE"])))
        b.buttons([
            ("ref_deck_sync_here", None, iface_(REF_DECK_SYNC_HERE_BTN), "secondary", has_sel),
            ("ref_deck_speed_toggle", None, spd_lbl, "selected" if (has_sel and abs(cur_spd - 1.0) > 0.05) else "secondary", has_sel),
            ("ref_deck_flip_h", None, iface_(REF_DECK_FLIP_H_BTN), "selected" if (has_sel and flip_h_on) else "secondary", has_sel),
            ("ref_deck_flip_v", None, iface_(REF_DECK_FLIP_V_BTN), "selected" if (has_sel and flip_v_on) else "secondary", has_sel),
            ("ref_deck_grayscale", None, iface_(REF_DECK_GRAY_BTN), "selected" if (has_sel and gray_on) else "secondary", has_sel),
        ], align="left", height=20)
        b.gap(1)
        b.buttons([
            ("ref_deck_guide_cycle", None, g_lbl, "selected" if (has_sel and gmode != "NONE") else "secondary", has_sel),
            ("ref_deck_reset_ab", None, iface_(REF_DECK_RESET_AB_BTN), "secondary", has_sel),
            ("ref_deck_clear_frame", None, iface_(REF_DECK_CLEAR_FRAME_BTN), "secondary", has_sel),
            ("ref_deck_clear_draw", None, iface_(REF_DECK_CLEAR_DRAW_BTN), "secondary", has_sel),
            ("ref_deck_remove", None, iface_(REF_DECK_REMOVE_BTN), "secondary", has_sel),
        ], align="left", height=20)
    b.gap(2)
    b.buttons([
        ("ref_deck_sheet", None, iface_(REF_DECK_SHEET_BTN), "secondary", clip_cnt > 0),
    ], align="left", height=22)
