# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animator Pack card sub-builders for Anti-Pop layer/key modes, Live Multi-Pivot & Ref Deck (NO_NUMPY_OK)."""

from . import animator_pack_card_text as T, card_kit as kit
from .ui_text import iface_, n_, plural_

ANTIPOP_OUT_BASE = n_("Base")
ANTIPOP_OUT_LAYER = n_("Layer")
ANTIPOP_OUT_FMT = n_("Target: {out}")
ANTIPOP_KEY_DENSE = n_("Dense")
ANTIPOP_KEY_SPARSE = n_("Keys")
ANTIPOP_KEY_CURRENT = n_("Frame")

MULTI_PIVOT_START_BTN = n_("Roll Session")
MULTI_PIVOT_ADD_BTN = n_("Add Pivot")
MULTI_PIVOT_RELOC_BTN = n_("Relocate")
MULTI_PIVOT_BAKE_BTN = n_("Bake Multi-Pivot")
MULTI_PIVOT_CANCEL_BTN = n_("Cancel")
MULTI_PIVOT_SRC_FMT = n_("At: {src}")
MULTI_PIVOT_BASE_FMT = n_("Motion: {mode}")
MULTI_PIVOT_OUT_FMT = n_("Target: {out}")
MULTI_PIVOT_FIT_FMT = n_("Keys: {mode}")
PIVOT_BANK_MODAL_BTN = n_("Pose Pivots")
PIVOT_BANK_PRESETS_BTN = n_("Presets")
PIVOT_BANK_ADD_BTN = n_("+ Save")

_PIVOT_SRC_LABELS = {
    "CURSOR": n_("Cursor"),
    "BANK": n_("Bank"),
    "FLOOR": n_("Floor"),
    "TARGET": n_("Target"),
}
_PIVOT_BASE_LABELS = {
    "HOLD": n_("Hold"),
    "PLAY": n_("Play"),
}
_PIVOT_OUT_LABELS = {
    "BASE": n_("Base"),
    "OFFSET_LAYER": n_("Layer"),
}
_PIVOT_FIT_LABELS = {
    "DENSE": n_("Dense"),
    "SPARSE_FIT": n_("Sparse"),
}


def build_antipop_layer_controls(card, b):
    """Render single-row Output Target + Keying Mode pills above Anti-Pop actions (fits <= 760px card cap)."""
    out_lbl = iface_(ANTIPOP_OUT_LAYER if card.antipop_output == "OFFSET_LAYER" else ANTIPOP_OUT_BASE)
    b.gap(1)
    b.buttons([
        (
            "antipop_output_toggle", None, iface_(ANTIPOP_OUT_FMT, out=out_lbl),
            "selected" if card.antipop_output == "OFFSET_LAYER" else "secondary", True,
        ),
        ("antipop_key_mode", "DENSE", iface_(ANTIPOP_KEY_DENSE), "selected" if card.antipop_key_mode == "DENSE" else "secondary", True),
        ("antipop_key_mode", "KEYFRAMES_ONLY", iface_(ANTIPOP_KEY_SPARSE), "selected" if card.antipop_key_mode == "KEYFRAMES_ONLY" else "secondary", True),
        ("antipop_key_mode", "CURRENT_FRAME", iface_(ANTIPOP_KEY_CURRENT), "selected" if card.antipop_key_mode == "CURRENT_FRAME" else "secondary", True),
    ], align="left", height=18)


def build_multipivot_controls(card, b, state, has_any):
    """Render Pose Pivot Bank + Temp Pivot + Live Multi-Pivot controls cleanly within the 860px Pro Tools cap."""
    has_sess = bool(getattr(state, "pivot_session_count", 0) > 0)
    src_lbl = iface_(_PIVOT_SRC_LABELS.get(card.pivot_source, _PIVOT_SRC_LABELS["CURSOR"]))
    base_lbl = iface_(_PIVOT_BASE_LABELS.get(card.pivot_base_motion, _PIVOT_BASE_LABELS["HOLD"]))
    out_lbl = iface_(_PIVOT_OUT_LABELS.get(card.pivot_output, _PIVOT_OUT_LABELS["BASE"]))
    kmode = getattr(card, "pivot_key_mode", "DENSE")
    fit_lbl = iface_(_PIVOT_FIT_LABELS.get(kmode, _PIVOT_FIT_LABELS["DENSE"]))

    if not has_sess:
        b.buttons([
            ("pivot_bank_modal", None, iface_(PIVOT_BANK_MODAL_BTN), "secondary", has_any),
            ("pivot_bank_presets", None, iface_(PIVOT_BANK_PRESETS_BTN), "secondary", has_any),
            ("pivot_bank_add", None, iface_(PIVOT_BANK_ADD_BTN), "secondary", has_any),
        ], align="left", height=21)
        bank_pivs = tuple(getattr(state, "bank_pivots", ()) or ())
        if bank_pivs:
            act_nm = str(getattr(state, "active_bank_pivot", "") or "")
            page_sz = 3 if len(bank_pivs) > 4 else 4
            pages = max(1, (len(bank_pivs) + page_sz - 1) // page_sz)
            pg = int(getattr(card, "bank_pivot_page", 0)) % pages
            chunk = bank_pivs[pg * page_sz : (pg + 1) * page_sz]
            row_btns = [
                ("pivot_bank_select", nm, nm, "selected" if nm == act_nm else "secondary", True)
                for nm in chunk
            ]
            if pages > 1:
                row_btns.append(("bank_pivot_page_next", None, f"{pg + 1}/{pages} ▸", "secondary", True))
            b.gap(1)
            b.buttons(row_btns, align="left", height=19)
        b.gap(2)
        b.buttons([
            ("temp_pivot_create", None, iface_(T.PIVOT_CREATE_BTN), "secondary", has_any),
            ("temp_pivot_bake", None, iface_(T.PIVOT_BAKE_BTN), "secondary", state.has_temp_pivot),
            ("pivot_session_start", None, iface_(MULTI_PIVOT_START_BTN), "secondary", has_any),
        ], align="left", height=21)
        b.gap(2)
        b.buttons([
            ("pivot_source_cycle", None, iface_(MULTI_PIVOT_SRC_FMT, src=src_lbl), "secondary", True),
            ("pivot_base_toggle", None, iface_(MULTI_PIVOT_BASE_FMT, mode=base_lbl), "secondary", True),
            (
                "pivot_output_toggle", None, iface_(MULTI_PIVOT_OUT_FMT, out=out_lbl),
                "selected" if card.pivot_output == "OFFSET_LAYER" else "secondary", True,
            ),
            (
                "pivot_key_mode_toggle", None, iface_(MULTI_PIVOT_FIT_FMT, mode=fit_lbl),
                "selected" if kmode == "SPARSE_FIT" else "secondary", True,
            ),
        ], align="left", height=20)
        return
    b.buttons([
        ("pivot_session_add", None, iface_(MULTI_PIVOT_ADD_BTN), "secondary", True),
        ("pivot_session_relocate", None, iface_(MULTI_PIVOT_RELOC_BTN), "secondary", True),
        ("pivot_source_cycle", None, src_lbl, "secondary", True),
        (
            "pivot_key_mode_toggle", None, fit_lbl,
            "selected" if kmode == "SPARSE_FIT" else "secondary", True,
        ),
    ], align="left", height=21)
    b.gap(2)
    bake_lbl = plural_(
        int(state.pivot_session_count),
        "Bake ({count} pivot)",
        "Bake ({count} pivots)",
    )
    b.buttons([
        (
            "pivot_output_toggle", None, iface_(MULTI_PIVOT_OUT_FMT, out=out_lbl),
            "selected" if card.pivot_output == "OFFSET_LAYER" else "secondary", True,
        ),
        ("pivot_session_bake", None, bake_lbl, "primary", True),
        ("pivot_session_cancel", None, iface_(MULTI_PIVOT_CANCEL_BTN), "secondary", True),
    ], align="left", height=22)
