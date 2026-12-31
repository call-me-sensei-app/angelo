# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Garment Studio card helpers for Folded Pleats, 3D Yarn Weave & Cloth Sweep (NO_NUMPY_OK).

Mounts cleanly inside existing Garment Studio disclosures so collapsed card height stays strictly
<= 510 px across EVERY block (including ``PLEATED_SKIRT``) in both LTR and RTL, with zero new
floating cards and a complete artist compare -> pick -> apply & macro yarn workflow.
Lazy-imports ``bpy`` only inside action dispatchers and live snapshot readers.
"""

import json

from ...ui_text import iface_, n_
from ..tailor import card_section as _tailor_cs
from .spec import (
    FOLD_HOLD_CHOICES,
    PLEAT_STYLE_CHOICES,
    SWEEP_META_PROP,
    SWEEP_OWNER_ID_PROP,
    SWEEP_PRESET_CHOICES,
    SWEEP_VARIANT_PROP,
    YARN_COVERAGE_CHOICES,
    YARN_FUZZ_CHOICES,
    YARN_HEM_STRIPE_CHOICES,
    YARN_RENDER_MODE_CHOICES,
    YARN_WEAVE_META_PROP,
    YARN_WEAVE_PATTERN_CHOICES,
)

PLEAT_STYLE_LABEL = n_("Pleat Style")
FOLD_HOLD_LABEL = n_("Pleat Fold Hold")
SWEEP_PRESET_LABEL = n_("Cloth Sweep Matrix")
SWEEP_WINNER_LABEL = n_("Sweep Winner")
SWEEP_GRID_BTN = n_("Sweep Grid")
SWEEP_APPLY_BTN = n_("Apply Selected")
SWEEP_CLEAR_BTN = n_("Clear Sweep")
YARN_WEAVE_LABEL = n_("3D Yarn Weave (Render-Time)")
YARN_COVERAGE_LABEL = n_("Coverage")
YARN_STRIPES_LABEL = n_("Hem Stripes")
YARN_FUZZ_LABEL = n_("Micro-Fuzz")
YARN_MODE_LABEL = n_("Render Mode")
YARN_WEAVE_ADD_BTN = n_("Bind 3D Yarn Weave")
YARN_WEAVE_REMOVE_BTN = n_("Remove Yarn Weave")
CHIP_YARN_WEAVE = n_("3D Yarn Weave")
CHIP_SWEEP_READY = n_("Sweep Ready")

YARN_SWEEP_CARD_ACTIONS = frozenset({
    "cloth_sweep_grid",
    "cloth_sweep_apply",
    "cloth_sweep_clear",
    "yarn_weave_add",
    "yarn_weave_remove",
}) | _tailor_cs.TAILOR_CARD_ACTIONS

_CHOICE_KEYS = (
    "pleat_style",
    "fold_hold",
    "sweep_preset",
    "sweep_winner",
    "yarn_weave_pattern",
    "yarn_coverage",
    "yarn_hem_stripes",
    "yarn_fuzz_density",
    "yarn_render_mode",
)


def init_tailoring_state(card):
    card.pleat_style = "AUTO"
    card.fold_hold = "0.75"
    card.sweep_preset = "STIFFNESS_X_FOLD"
    card.sweep_winner = ""
    card.yarn_weave_pattern = "TWILL_2_2"
    card.yarn_coverage = "ROI_PATCH"
    card.yarn_hem_stripes = "0"
    card.yarn_fuzz_density = "0.0"
    card.yarn_render_mode = "CURVES"
    _tailor_cs.init_tailor_craft_state(card)


def tailoring_version_tuple(card):
    return (
        card.pleat_style,
        card.fold_hold,
        card.sweep_preset,
        card.sweep_winner,
        card.yarn_weave_pattern,
        card.yarn_coverage,
        card.yarn_hem_stripes,
        card.yarn_fuzz_density,
        card.yarn_render_mode,
        *_tailor_cs.tailor_craft_version_tuple(card),
    )


def tailoring_options(card):
    return {
        "pleat_style": card.pleat_style,
        "fold_hold": float(card.fold_hold),
        "sweep_preset": card.sweep_preset,
        "sweep_winner": card.sweep_winner,
        "yarn_weave_pattern": card.yarn_weave_pattern,
        "yarn_coverage": card.yarn_coverage,
        "yarn_hem_stripes": int(card.yarn_hem_stripes),
        "yarn_fuzz_density": float(card.yarn_fuzz_density),
        "yarn_render_mode": card.yarn_render_mode,
        **_tailor_cs.tailor_craft_options(card),
    }


_CYCLE_CHOICES = {
    "yarn_coverage": YARN_COVERAGE_CHOICES,
    "yarn_hem_stripes": YARN_HEM_STRIPE_CHOICES,
    "yarn_fuzz_density": YARN_FUZZ_CHOICES,
    "yarn_render_mode": YARN_RENDER_MODE_CHOICES,
}


def _choice_label(choices, key):
    for k, lbl in choices:
        if k == str(key):
            return iface_(lbl)
    return str(key)


def handle_tailoring_ui_action(card, action, value):
    if action in _CYCLE_CHOICES and value is None:
        opts = [k for k, _lbl in _CYCLE_CHOICES[action]]
        cur = str(getattr(card, action, opts[0]))
        nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[0]
        setattr(card, action, nxt)
        card.open_choice = None
        return True
    if action in _CHOICE_KEYS:
        setattr(card, action, str(value))
        card.open_choice = None
        return True
    return _tailor_cs.handle_tailor_craft_ui_action(card, action, value)


def build_pleat_style_picker(card, b, kit):
    """Kept as a no-op on the collapsed face so collapsed card stays <= 510 px on EVERY block (LTR/RTL)."""
    _ = (card, b, kit)


def build_pleat_and_sweep_controls(card, b, kit, state, has_garment):
    """Render Pleat Style, Fold Hold & full Compare -> Pick -> Apply Sweep workflow inside Patterns disclosure."""
    show_pleat = (card.block in ("PLEATED_SKIRT", "ALINE_SKIRT")) or bool(getattr(state, "is_pleated", False))
    if show_pleat:
        b.gap(4)
        b.paragraph(iface_(PLEAT_STYLE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        card._choice(b, "pleat_style", PLEAT_STYLE_CHOICES, card.pleat_style)
        b.gap(3)
        b.paragraph(iface_(FOLD_HOLD_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        card._choice(b, "fold_hold", FOLD_HOLD_CHOICES, card.fold_hold)

    b.gap(4)
    b.paragraph(iface_(SWEEP_PRESET_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "sweep_preset", SWEEP_PRESET_CHOICES, card.sweep_preset)
    b.gap(3)
    has_grid = bool(getattr(state, "has_sweep_grid", False))
    b.buttons([
        ("cloth_sweep_grid", None, iface_(SWEEP_GRID_BTN), "secondary", has_garment),
        ("cloth_sweep_clear", None, iface_(SWEEP_CLEAR_BTN), "secondary", has_garment and has_grid),
    ], align="left", height=28)

    has_sweep = bool(getattr(state, "has_sweep", False))
    sweep_choices = tuple(getattr(state, "sweep_choices", ()) or ())
    if has_sweep and sweep_choices:
        summary = str(getattr(state, "sweep_summary", "") or "")
        if summary:
            b.gap(3)
            b.paragraph(summary, 11.0, kit.MUTED, x=b.pad, leading=1.2)
        valid_keys = {k for k, _lbl in sweep_choices}
        active_hint = str(getattr(state, "sweep_active_variant", "") or "")
        cur_win = card.sweep_winner if card.sweep_winner in valid_keys else (active_hint if active_hint in valid_keys else sweep_choices[0][0])
        if card.sweep_winner not in valid_keys and cur_win in valid_keys:
            card.sweep_winner = cur_win
        b.gap(2)
        b.paragraph(iface_(SWEEP_WINNER_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        card._choice(b, "sweep_winner", sweep_choices, cur_win)
        b.gap(3)
        b.buttons([
            ("cloth_sweep_apply", None, iface_(SWEEP_APPLY_BTN), "primary", has_garment),
        ], align="left", height=28)
    _tailor_cs.build_tailor_craft_controls(card, b, kit, has_garment, state=state)


def build_sweep_buttons(b, has_garment):
    """Legacy wrapper retained for compatibility."""
    b.gap(4)
    b.buttons([
        ("cloth_sweep_grid", None, iface_(SWEEP_GRID_BTN), "secondary", has_garment),
        ("cloth_sweep_clear", None, iface_(SWEEP_CLEAR_BTN), "secondary", has_garment),
    ], align="left", height=28)


def build_yarn_weave_controls(card, b, kit, has_garment, has_active_weave=False, *, state=None):
    """Render compact `@kokushing` render-time 3D Yarn Weave controls inside Trim & Shade disclosure."""
    b.gap(3)
    b.paragraph(iface_(YARN_WEAVE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "yarn_weave_pattern", YARN_WEAVE_PATTERN_CHOICES, card.yarn_weave_pattern)
    b.gap(3)
    # Compact 2-row inline cycling controls keep every headline option + Bind/Remove above the fold!
    b.buttons([
        ("yarn_coverage", None, _choice_label(YARN_COVERAGE_CHOICES, card.yarn_coverage), "secondary", True),
        ("yarn_render_mode", None, _choice_label(YARN_RENDER_MODE_CHOICES, card.yarn_render_mode), "secondary", True),
    ], align="left", height=24)
    b.gap(2)
    b.buttons([
        ("yarn_hem_stripes", None, _choice_label(YARN_HEM_STRIPE_CHOICES, card.yarn_hem_stripes), "secondary", True),
        ("yarn_fuzz_density", None, _choice_label(YARN_FUZZ_CHOICES, card.yarn_fuzz_density), "secondary", True),
    ], align="left", height=24)
    b.gap(3)
    b.buttons([
        ("yarn_weave_add", None, iface_(YARN_WEAVE_ADD_BTN), "secondary", has_garment),
        ("yarn_weave_remove", None, iface_(YARN_WEAVE_REMOVE_BTN), "secondary", has_garment and bool(has_active_weave)),
    ], align="left", height=26)
    _tailor_cs.build_finished_view_controls(card, b, kit, has_garment, state=state)


def has_active_finished_view(obj):
    return _tailor_cs.has_active_finished_view(obj)


def has_saved_coarse_backup(obj):
    return _tailor_cs.has_saved_coarse_backup(obj)


def has_active_yarn_weave(obj):
    if obj is None or getattr(obj, "type", "") != "MESH" or obj.data is None:
        return False
    return YARN_WEAVE_META_PROP in obj.data


def read_tailoring_snapshot(garment, scene=None, active_obj=None):
    """Read live pleat/sweep/viewport-selected-variant metadata for ``Snapshot`` (pure-Python safe)."""
    is_pleated = bool(
        garment is not None
        and getattr(garment, "type", "") == "MESH"
        and (
            garment.vertex_groups.get("angelo_pleat") is not None
            or (garment.data is not None and "pleat_style" in str(garment.data.get("angelo_garment_pattern") or ""))
        )
    )
    has_sweep = False
    has_sweep_grid = False
    sweep_summary = ""
    sweep_choices = ()
    sweep_active_variant = ""

    if garment is not None and getattr(garment, "data", None) is not None and SWEEP_META_PROP in garment.data:
        try:
            meta = json.loads(str(garment.data[SWEEP_META_PROP]))
            variants = list(meta.get("variants") or ())
            if variants:
                has_sweep = True
                recs = meta.get("recommendations") or {}
                bal = recs.get("balanced_default")
                crisp = recs.get("crispest_pleats")
                soft = recs.get("softest_drape")
                if bal is not None:
                    sweep_summary = f"Balanced #{bal} · Crisp #{crisp} · Soft #{soft}"
                    sweep_active_variant = str(bal)
                else:
                    sweep_summary = "No crossing-free variant (review settings)"
                    sweep_active_variant = "0"
                choices = []
                for v in variants:
                    idx = int(v.get("index", 0))
                    ret = v.get("pleat_retention_pct")
                    ret_s = f"{ret:.0f}%" if ret is not None else "n/a"
                    tag = " ★" if idx == bal else ""
                    choices.append((str(idx), f"#{idx} {v.get('label', '')} ({ret_s}){tag}"))
                sweep_choices = tuple(choices)
                # Check owned sweep grid presence.
                uid = str(meta.get("owner_uid") or garment.data.get(SWEEP_OWNER_ID_PROP) or "")
                if uid and scene is not None:
                    for col in scene.collection.children:
                        if str(col.get(SWEEP_OWNER_ID_PROP) or "") == uid and len(col.objects) > 0:
                            has_sweep_grid = True
                            break
                # Sync winner picker automatically when artist selects a sweep preview clone in the 3D viewport!
                if active_obj is not None and SWEEP_VARIANT_PROP in active_obj:
                    try:
                        vdata = json.loads(str(active_obj[SWEEP_VARIANT_PROP]))
                        if str(active_obj.get(SWEEP_OWNER_ID_PROP) or "") == uid:
                            sweep_active_variant = str(int(vdata.get("index", 0)))
                    except (ValueError, TypeError):
                        pass
        except (ValueError, TypeError):
            pass

    return {
        "is_pleated": is_pleated,
        "has_sweep": has_sweep,
        "has_sweep_grid": has_sweep_grid,
        "sweep_summary": sweep_summary,
        "sweep_choices": sweep_choices,
        "sweep_active_variant": sweep_active_variant,
    }


def dispatch_tailoring_card_action(scene, body, garment, action, options, card_mod):
    """Execute Yarn Weave, Cloth Sweep, Tailor Craft, Finished View or Multi-Pass IPC operator."""
    if action in _tailor_cs.TAILOR_CARD_ACTIONS:
        return _tailor_cs.dispatch_tailor_craft_action(scene, body, garment, action, options, card_mod)
    import bpy
    from ...display_text import operator_reason

    if garment is None:
        return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_GARMENT_HINT), ""
    try:
        if action == "cloth_sweep_grid":
            res = bpy.ops.angelo.garment_cloth_sweep(
                "EXEC_DEFAULT", True,
                target_name=garment.name,
                body_name=body.name if (body is not None and body != garment) else "",
                matrix_preset=str(options.get("sweep_preset") or "STIFFNESS_X_FOLD"),
                fabric_preset=str(options.get("fabric_preset") or "AUTO"),
                frames=10,
                spawn_grid=True,
            )
            if res & {"FINISHED"}:
                return True, card_mod.SUCCESS_KIND, iface_(n_("Cloth sweep grid ready for {name} — pick a winner & Apply"), name=garment.name), ""
        elif action == "cloth_sweep_apply":
            raw_idx = str(options.get("sweep_winner") or "").strip()
            if not raw_idx:
                snap = read_tailoring_snapshot(garment, scene=scene)
                raw_idx = snap["sweep_active_variant"] or "0"
            v_idx = int(raw_idx)
            res = bpy.ops.angelo.garment_cloth_sweep(
                "EXEC_DEFAULT", True,
                target_name=garment.name,
                body_name=body.name if (body is not None and body != garment) else "",
                apply_variant=v_idx,
            )
            if res & {"FINISHED"}:
                return True, card_mod.SUCCESS_KIND, iface_(n_("Applied sweep variant #{idx} to {name}"), idx=v_idx, name=garment.name), ""
        elif action == "cloth_sweep_clear":
            res = bpy.ops.angelo.garment_cloth_sweep(
                "EXEC_DEFAULT", True, target_name=garment.name, clear_only=True,
            )
            if res & {"FINISHED"}:
                return True, card_mod.INFO_KIND, iface_(n_("Cleared cloth sweep grid for {name}"), name=garment.name), ""
        elif action == "yarn_weave_add":
            cov = str(options.get("yarn_coverage") or "ROI_PATCH")
            res = bpy.ops.angelo.garment_yarn_weave(
                "EXEC_DEFAULT", True,
                target_name=garment.name,
                weave_pattern=str(options.get("yarn_weave_pattern") or "TWILL_2_2"),
                coverage=cov,
                render_mode=str(options.get("yarn_render_mode") or "CURVES"),
                hem_stripes=int(options.get("yarn_hem_stripes") or 0),
                fuzz_density=float(options.get("yarn_fuzz_density") or 0.0),
            )
            if res & {"FINISHED"}:
                note = ""
                raw_m = garment.data.get(YARN_WEAVE_META_PROP) if getattr(garment, "data", None) is not None else None
                if raw_m:
                    try:
                        m = json.loads(str(raw_m))
                        if m.get("pitch_clamped"):
                            note = iface_(n_("Pitch scaled to {dx} mm to stay within point budget — switch to Macro ROI Patch for sub-mm close-ups"), dx=m.get("effective_warp_spacing_mm", ""))
                    except (ValueError, TypeError):
                        pass
                return True, card_mod.SUCCESS_KIND, iface_(n_("Bound 3D Yarn Weave to {name}"), name=garment.name), note
        elif action == "yarn_weave_remove":
            res = bpy.ops.angelo.garment_yarn_weave(
                "EXEC_DEFAULT", True, target_name=garment.name, remove=True,
            )
            if res & {"FINISHED"}:
                return True, card_mod.INFO_KIND, iface_(n_("Removed 3D Yarn Weave from {name}"), name=garment.name), ""
    except (ValueError, ReferenceError, RuntimeError) as err:
        return False, card_mod.ERROR_KIND, operator_reason(err), ""
    return False, card_mod.ERROR_KIND, iface_(n_("Action could not run")), ""


def resolve_garment_selection_objects(raw_sel, view_layer):
    """Resolve sweep preview clones or companion yarn objects back to their hero garment mesh."""
    from .spec import SWEEP_META_PROP, SWEEP_OWNER_ID_PROP, YARN_OWNER_ID_PROP, YARN_WEAVE_META_PROP
    selected = []
    for o in raw_sel:
        if SWEEP_OWNER_ID_PROP in o:
            uid = str(o.get(SWEEP_OWNER_ID_PROP) or "")
            hero = next(
                (h for h in view_layer.objects if h.type == "MESH" and h.data is not None and str(h.data.get(SWEEP_OWNER_ID_PROP) or "") == uid and SWEEP_OWNER_ID_PROP not in h),
                None,
            )
            if hero is not None and hero not in selected:
                selected.append(hero)
            continue
        if YARN_OWNER_ID_PROP in o:
            if o.parent is not None and o.parent.type == "MESH" and o.parent not in selected:
                selected.append(o.parent)
            continue
        if o not in selected:
            selected.append(o)
    return selected, (YARN_WEAVE_META_PROP, SWEEP_META_PROP)
