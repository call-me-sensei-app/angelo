# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python UI card helpers for Angelo v4.1.0 Parametric Character tracks (NO_NUMPY_OK).

Mounts cleanly inside existing Character Studio, Garment Studio, Anime & Stylized, and Animator Pack
cards (0.0 px collapsed height increase, zero new floating studio cards). Lazy-imports ``bpy`` only in
action dispatchers.
"""

import json

from ...ui_text import iface_, n_
from .card_section_extra import (  # noqa: F401
    ANIME_FACE_CURVE_ACTIONS,
    ANIMATOR_SEC_CHAIN_ACTIONS,
    APPLY_FACE_CURVES_BTN,
    BUILD_SEC_CHAINS_BTN,
    EYE_SCALE_CHOICES,
    EYE_SCALE_LABEL,
    FACE_CURVE_HINT,
    FACE_CURVE_PRESET_CHOICES,
    FACE_CURVE_PRESET_LABEL,
    FACE_CURVE_SECTION,
    PUPIL_SHAPE_CHOICES,
    PUPIL_SHAPE_LABEL,
    REMOVE_SEC_CHAINS_BTN,
    SEC_CHAIN_COUNT_CHOICES,
    SEC_CHAIN_COUNT_LABEL,
    SEC_CHAIN_LAYOUT_LABEL,
    SEC_CHAINS_SECTION,
    SEC_SPRING_CHOICES,
    SEC_SPRING_LABEL,
    TAB_FACE_CURVES,
    anime_face_curves_options,
    anime_face_curves_version_key,
    animator_sec_options,
    animator_sec_version_key,
    build_anime_face_curves_tab,
    build_animator_sec_section,
    dispatch_anime_face_curves,
    dispatch_animator_sec_action,
    handle_anime_face_curves_ui_action,
    handle_animator_sec_ui_action,
    init_anime_face_curves_state,
    init_animator_sec_state,
)
from .spec import (
    CHAR_BASE_KEY,
    CHAR_RECIPE_PROP,
    COSTUME_TRIM_CHOICES,
    MULTITIER_SKIRT_META_PROP,
    SECONDARY_CHAIN_LAYOUT_CHOICES,
    TIER_PRESET_CHOICES,
    TRIM_ZONE_CHOICES,
)

# ---------------------------------------------------------------------------
# Character Studio — Coupled Cascade Labels & Specs
# ---------------------------------------------------------------------------

COUPLED_SECTION_LABEL = n_("Live Coupled Cascade (Body · Garments · Hair)")
BODY_FAT_LABEL = n_("Body Fat (Coupled)")
SKIRT_LEN_LABEL = n_("Skirt Length Cascade")
HAIR_LEN_LABEL = n_("Hair Length Cascade")
HAIR_HUE_LABEL = n_("Hair Hue Shift")
CASCADE_ARM_TOGGLE = n_("Cascade Deform Rig Bones")
APPLY_COUPLED_BTN = n_("Apply Coupled Cascade")
RESET_COUPLED_BTN = n_("Reset Coupled")

CHAR_COUPLED_SLIDER_SPECS = {
    "body_fat": ("body_fat", -1.0, 1.0, 0.05),
    "skirt_length_scale": ("skirt_length_scale", 0.5, 1.6, 0.05),
    "hair_length_scale": ("hair_length_scale", 0.4, 2.0, 0.05),
    "hair_hue_shift": ("hair_hue_shift", -0.5, 0.5, 0.05),
}
CHAR_COUPLED_SCENE_ACTIONS = frozenset({"apply_coupled_recipe", "reset_coupled_recipe"})

# ---------------------------------------------------------------------------
# Garment Studio — Multi-Tier Skirt, Costume Trims & Secondary Chains
# ---------------------------------------------------------------------------

TIER_PRESET_LABEL = n_("Multi-Tier Skirt Stack")
BUILD_TIER_BTN = n_("Build Multi-Tier Skirt")
COSTUME_TRIM_LABEL = n_("Costume Haberdashery Trim")
TRIM_ZONE_LABEL = n_("Anchor Zone")
ADD_TRIM_BTN = n_("Add Trim")
REMOVE_TRIM_BTN = n_("Remove Trims")

GARMENT_PARAM_BODY_ACTIONS = frozenset({"multitier_skirt_build"})
GARMENT_PARAM_TRIM_ACTIONS = frozenset({"costume_trim_add", "costume_trim_remove"})
GARMENT_PARAM_CHAIN_ACTIONS = frozenset({"secondary_chains_build", "secondary_chains_remove"})
GARMENT_PARAM_CARD_ACTIONS = (
    GARMENT_PARAM_BODY_ACTIONS | GARMENT_PARAM_TRIM_ACTIONS | GARMENT_PARAM_CHAIN_ACTIONS
)

_GARMENT_CHOICE_KEYS = (
    "tier_preset",
    "costume_trim_kind",
    "costume_trim_zone",
    "sec_chain_layout",
    "sec_spring_preset",
)


# ---------------------------------------------------------------------------
# Character Studio Helpers
# ---------------------------------------------------------------------------


def init_char_coupled_state(card):
    card.body_fat = 0.0
    card.skirt_length_scale = 1.0
    card.hair_length_scale = 1.0
    card.hair_hue_shift = 0.0
    card.cascade_armature = False


def char_coupled_version_key(card):
    return (
        card.body_fat,
        card.skirt_length_scale,
        card.hair_length_scale,
        card.hair_hue_shift,
        card.cascade_armature,
    )


def read_char_coupled_snapshot(obj):
    """Read persisted coupled recipe tuple from ``obj`` (pure Python, no bpy)."""
    if obj is None or getattr(obj, "data", None) is None:
        return ()
    raw = obj.get(CHAR_RECIPE_PROP) or obj.data.get(CHAR_RECIPE_PROP)
    sk = getattr(obj.data, "shape_keys", None)
    has_base = bool(sk is not None and CHAR_BASE_KEY in getattr(sk, "key_blocks", ()))
    if not raw:
        return (True, 0.0, 1.0, 1.0, 0.0, False) if has_base else ()
    try:
        rec = json.loads(str(raw))
        if not isinstance(rec, dict):
            return ()
        return (
            True,
            round(float(rec.get("body_fat", 0.0)), 3),
            round(float(rec.get("skirt_length_scale", 1.0)), 3),
            round(float(rec.get("hair_length_scale", 1.0)), 3),
            round(float(rec.get("hair_hue_shift", 0.0)), 3),
            bool(rec.get("cascade_armature", False)),
        )
    except (ValueError, TypeError):
        return ()


def hydrate_char_coupled_state(card, snap):
    """Hydrate coupled sliders from ``snap.coupled_recipe`` on character switch."""
    rec = getattr(snap, "coupled_recipe", ()) or ()
    if len(rec) >= 6 and rec[0]:
        card.body_fat = float(rec[1])
        card.skirt_length_scale = float(rec[2])
        card.hair_length_scale = float(rec[3])
        card.hair_hue_shift = float(rec[4])
        card.cascade_armature = bool(rec[5])
    else:
        init_char_coupled_state(card)


def handle_char_coupled_ui_action(card, action):
    if action == "toggle_cascade_armature":
        card.cascade_armature = not bool(getattr(card, "cascade_armature", False))
        return True
    return False


def collect_char_coupled_params(card, action):
    """Return coupled recipe kwargs ONLY for explicit coupled actions (never plain ``apply_proportions``)."""
    if action == "apply_coupled_recipe":
        return {
            "body_fat": float(card.body_fat),
            "skirt_length_scale": float(card.skirt_length_scale),
            "hair_length_scale": float(card.hair_length_scale),
            "hair_hue_shift": float(card.hair_hue_shift),
            "cascade_armature": bool(card.cascade_armature),
            "write_as_shape_key": False,
            "save_recipe": True,
        }
    if action == "reset_coupled_recipe":
        card.body_fat = 0.0
        card.skirt_length_scale = 1.0
        card.hair_length_scale = 1.0
        card.hair_hue_shift = 0.0
        return {
            "body_fat": 0.0,
            "skirt_length_scale": 1.0,
            "hair_length_scale": 1.0,
            "hair_hue_shift": 0.0,
            "cascade_armature": bool(card.cascade_armature),
            "write_as_shape_key": False,
            "save_recipe": True,
        }
    return {}


def build_char_coupled_controls(card, b, kit, has_obj, has_recipe=False):
    b.gap(4)
    b.rule()
    b.gap(3)
    b.paragraph(iface_(COUPLED_SECTION_LABEL), 11.5, kit.MUTED, leading=1.2)
    b.gap(2)
    for key, lbl, lo, hi, unit in (
        ("body_fat", BODY_FAT_LABEL, -1.0, 1.0, ""),
        ("skirt_length_scale", SKIRT_LEN_LABEL, 0.5, 1.6, "x"),
        ("hair_length_scale", HAIR_LEN_LABEL, 0.4, 2.0, "x"),
        ("hair_hue_shift", HAIR_HUE_LABEL, -0.5, 0.5, ""),
    ):
        b.slider("slider", key, iface_(lbl), getattr(card, key), lo, hi, unit=unit)
        b.gap(2)
    b.toggle("toggle_cascade_armature", None, iface_(CASCADE_ARM_TOGGLE), card.cascade_armature)
    b.gap(3)
    b.buttons([
        ("apply_coupled_recipe", None, iface_(APPLY_COUPLED_BTN), "secondary", has_obj),
        ("reset_coupled_recipe", None, iface_(RESET_COUPLED_BTN), "secondary", has_obj and bool(has_recipe)),
    ], align="left", height=26)


def apply_char_coupled_card_action(action, obj, arm, scene, params, cops, undo_push, card_mod, height_map, uid):
    """Run ``apply_coupled_recipe`` or ``reset_coupled_recipe`` from Character Studio."""
    use_p = dict(params, write_as_shape_key=False, save_recipe=True)
    if action == "reset_coupled_recipe":
        use_p.update({"body_fat": 0.0, "skirt_length_scale": 1.0, "hair_length_scale": 1.0, "hair_hue_shift": 0.0})
    res = cops.run_char_proportion_sculpt(obj, use_p, armature=arm, scene=scene)
    undo_push(iface_("Reset Coupled Recipe") if action == "reset_coupled_recipe" else iface_("Coupled Character Recipe"))
    height_map[uid] = float(res["measurements"]["height_cm"])
    casc = res.get("coupled_cascade") or {}
    g_n = len(casc.get("garments_cascaded") or ())
    t_n = len(casc.get("trims_cascaded") or ())
    h_n = 1 if casc.get("hair_cascaded") else 0
    title = iface_(n_("Reset coupled recipe on {name}"), name=obj.name) if action == "reset_coupled_recipe" else iface_(n_("Coupled cascade on {name}"), name=obj.name)
    detail = iface_(n_("Garments: {g} · Trims: {t} · Hair: {h}"), g=g_n, t=t_n, h=h_n)
    return True, card_mod.INFO_KIND, title, detail


# ---------------------------------------------------------------------------
# Garment Studio Helpers
# ---------------------------------------------------------------------------


def is_param_garment(obj):
    return bool(obj is not None and (MULTITIER_SKIRT_META_PROP in obj or (obj.data is not None and MULTITIER_SKIRT_META_PROP in obj.data)))


def init_garment_param_state(card):
    card.tier_preset = "IDOL_4_TIER"
    card.costume_trim_kind = "RIBBON_BOW"
    card.costume_trim_zone = "CHEST_CENTER"
    card.sec_chain_layout = "AUTO"
    card.sec_spring_preset = "BOUNCY_IDOL"


def garment_param_version_tuple(card):
    return (
        card.tier_preset,
        card.costume_trim_kind,
        card.costume_trim_zone,
        card.sec_chain_layout,
        card.sec_spring_preset,
    )


def garment_param_options(card):
    return {
        "tier_preset": card.tier_preset,
        "costume_trim_kind": card.costume_trim_kind,
        "costume_trim_zone": card.costume_trim_zone,
        "sec_chain_layout": card.sec_chain_layout,
        "sec_spring_preset": card.sec_spring_preset,
    }


def handle_garment_param_ui_action(card, action, value):
    if action in _GARMENT_CHOICE_KEYS:
        setattr(card, action, value)
        card.open_choice = None
        return True
    return False


def reveal_garment_param_control(card, act):
    if act in ("multitier_skirt_build", "tier_preset"):
        card.patterns_open = True
        card.trim_open = False
        return True
    if act in (
        "costume_trim_add", "costume_trim_remove", "costume_trim_kind", "costume_trim_zone",
        "secondary_chains_build", "secondary_chains_remove", "sec_chain_layout", "sec_spring_preset",
    ):
        card.patterns_open = False
        card.trim_open = True
        return True
    return False


def build_multitier_controls(card, b, kit, has_body):
    b.gap(4)
    b.paragraph(iface_(TIER_PRESET_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "tier_preset", [c for c in TIER_PRESET_CHOICES if c[0] != "NONE"], card.tier_preset)
    b.gap(3)
    b.buttons([("multitier_skirt_build", None, iface_(BUILD_TIER_BTN), "secondary", has_body)], align="left", height=28)


def build_costume_trim_and_chains_controls(card, b, kit, has_garment, has_trim_target=None):
    trim_ok = has_garment if has_trim_target is None else bool(has_trim_target)
    b.gap(3)
    b.paragraph(iface_(COSTUME_TRIM_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "costume_trim_kind", COSTUME_TRIM_CHOICES, card.costume_trim_kind)
    b.gap(2)
    b.paragraph(iface_(TRIM_ZONE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "costume_trim_zone", TRIM_ZONE_CHOICES, card.costume_trim_zone)
    b.gap(2)
    b.buttons([
        ("costume_trim_add", None, iface_(ADD_TRIM_BTN), "secondary", trim_ok),
        ("costume_trim_remove", None, iface_(REMOVE_TRIM_BTN), "secondary", trim_ok),
    ], align="left", height=24)
    b.gap(3)
    b.paragraph(iface_(SEC_CHAIN_LAYOUT_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "sec_chain_layout", SECONDARY_CHAIN_LAYOUT_CHOICES, card.sec_chain_layout)
    b.gap(2)
    b.paragraph(iface_(SEC_SPRING_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "sec_spring_preset", SEC_SPRING_CHOICES, card.sec_spring_preset)
    b.gap(2)
    b.buttons([
        ("secondary_chains_build", None, iface_(BUILD_SEC_CHAINS_BTN), "secondary", has_garment),
        ("secondary_chains_remove", None, iface_(REMOVE_SEC_CHAINS_BTN), "secondary", has_garment),
    ], align="left", height=24)


def dispatch_garment_param_action(scene, body, garment, action, options, card_mod, *, live=None, layer=None):
    """Dispatch multi-tier skirt, costume trim, or secondary bone chain operator from Garment Studio."""
    import bpy
    from ... import card_identity
    from ...display_text import operator_reason

    try:
        if action == "multitier_skirt_build":
            if body is None:
                return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_BODY_HINT), ""
            before_names = set(scene.objects.keys())
            res = bpy.ops.angelo.garment_multitier_skirt(
                "EXEC_DEFAULT", True,
                body_name=body.name,
                tier_preset=str(options.get("tier_preset") or "IDOL_4_TIER"),
            )
            if res & {"FINISHED"}:
                new_obj = getattr(layer.objects, "active", None) if layer is not None else None
                if new_obj is None or new_obj.name in before_names or not is_param_garment(new_obj):
                    new_obj = next(
                        (o for o in scene.objects if o.name not in before_names and is_param_garment(o)),
                        None,
                    )
                if live is not None and new_obj is not None:
                    live._garment = card_identity.Ref(new_obj)
                    if layer is not None:
                        live._manual_sel_sig = live._sel_sig(layer)
                nm = new_obj.name if new_obj is not None else body.name
                return True, card_mod.SUCCESS_KIND, iface_(n_("Built multi-tier skirt {name}"), name=nm), ""
        elif action == "costume_trim_add":
            tgt = garment or body
            if tgt is None:
                return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_GARMENT_HINT), ""
            zone = str(options.get("costume_trim_zone") or "CHEST_CENTER")
            kw = {
                "target_name": tgt.name,
                "trim_kind": str(options.get("costume_trim_kind") or "RIBBON_BOW"),
                "trim_zone": zone,
            }
            if zone == "CUSTOM_POINT" and getattr(scene, "cursor", None) is not None:
                kw["custom_point"] = tuple(float(c) for c in scene.cursor.location)
            res = bpy.ops.angelo.garment_costume_trim("EXEC_DEFAULT", True, **kw)
            if res & {"FINISHED"}:
                return True, card_mod.SUCCESS_KIND, iface_(n_("Anchored costume trim on {name}"), name=tgt.name), ""
        elif action == "costume_trim_remove":
            tgt = garment or body
            if tgt is None:
                return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_GARMENT_HINT), ""
            res = bpy.ops.angelo.garment_costume_trim("EXEC_DEFAULT", True, target_name=tgt.name, remove=True)
            if res & {"FINISHED"}:
                return True, card_mod.INFO_KIND, iface_(n_("Removed costume trims from {name}"), name=tgt.name), ""
        elif action == "secondary_chains_build":
            if garment is None:
                return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_GARMENT_HINT), ""
            res = bpy.ops.angelo.rig_secondary_chains(
                "EXEC_DEFAULT", True,
                target_name=garment.name,
                body_name=body.name if (body is not None and body != garment) else "",
                chain_layout=str(options.get("sec_chain_layout") or "AUTO"),
                spring_preset=str(options.get("sec_spring_preset") or "BOUNCY_IDOL"),
            )
            if res & {"FINISHED"}:
                return True, card_mod.SUCCESS_KIND, iface_(n_("Built secondary spring chains on {name}"), name=garment.name), ""
        elif action == "secondary_chains_remove":
            if garment is None:
                return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_GARMENT_HINT), ""
            res = bpy.ops.angelo.rig_secondary_chains("EXEC_DEFAULT", True, target_name=garment.name, remove=True)
            if res & {"FINISHED"}:
                return True, card_mod.INFO_KIND, iface_(n_("Removed secondary spring chains from {name}"), name=garment.name), ""
    except (ValueError, ReferenceError, RuntimeError) as err:
        return False, card_mod.ERROR_KIND, operator_reason(err), ""
    return False, card_mod.ERROR_KIND, iface_(n_("Action could not run")), ""
