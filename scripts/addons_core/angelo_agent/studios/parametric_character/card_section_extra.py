# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Anime & Animator Pack card helpers for Parametric Character tracks (NO_NUMPY_OK)."""

from ...ui_text import iface_, n_
from .spec import SECONDARY_CHAIN_LAYOUT_CHOICES

# ---------------------------------------------------------------------------
# Shared Secondary Spring Chain Labels & Choices
# ---------------------------------------------------------------------------

SEC_CHAIN_LAYOUT_LABEL = n_("Secondary Bone Layout")
SEC_SPRING_LABEL = n_("Spring Physics Feel")
BUILD_SEC_CHAINS_BTN = n_("Build Secondary Bones")
REMOVE_SEC_CHAINS_BTN = n_("Remove Secondary Bones")

SEC_SPRING_CHOICES = (
    ("BOUNCY_IDOL", n_("Bouncy Idol")),
    ("CRISP_PLEAT", n_("Crisp Pleat")),
    ("FLOWING_SILK", n_("Flowing Silk")),
    ("HEAVY_COAT", n_("Heavy Coat")),
)
SEC_CHAIN_COUNT_CHOICES = (("4", "4"), ("6", "6"), ("8", "8"), ("12", "12"))

# ---------------------------------------------------------------------------
# Anime & Stylized Card — Track 2 Face Curves & Idol Pupils
# ---------------------------------------------------------------------------

TAB_FACE_CURVES = n_("Face Curves & Pupils")
FACE_CURVE_SECTION = n_("Art-Traced Face Curves & Idol Pupils")
FACE_CURVE_HINT = n_("Project tapered 2D lashes, brows & mouth onto the active anime head with Darboux anchoring.")
FACE_CURVE_PRESET_LABEL = n_("Face Curve Preset")
PUPIL_SHAPE_LABEL = n_("Stylized Pupil Shape")
EYE_SCALE_LABEL = n_("Eye Scale")
APPLY_FACE_CURVES_BTN = n_("Build Face Curves & Pupils")

FACE_CURVE_PRESET_CHOICES = (
    ("IDOL_STAR", n_("Idol Star")),
    ("SHARP_CAT", n_("Sharp Cat")),
    ("SOFT_SHOJO", n_("Soft Shojo")),
    ("COOL_ALMOND", n_("Cool Almond")),
    ("NONE", n_("Pupils Only")),
)
PUPIL_SHAPE_CHOICES = (
    ("STAR", n_("Star Pupil")),
    ("HEART", n_("Heart Pupil")),
    ("DIAMOND", n_("Diamond Pupil")),
    ("CIRCLE", n_("Classic Circle")),
)
EYE_SCALE_CHOICES = (
    ("0.85", n_("0.85× Compact")),
    ("1.0", n_("1.0× Standard")),
    ("1.15", n_("1.15× Idol")),
    ("1.30", n_("1.30× Chibi")),
)
ANIME_FACE_CURVE_ACTIONS = frozenset({"apply_face_curves"})

# ---------------------------------------------------------------------------
# Animator Pack — Track 4 Secondary Motion Chains (RIG_SCULPT Disclosure)
# ---------------------------------------------------------------------------

SEC_CHAINS_SECTION = n_("Secondary Spring Chains (Skirt / Ribbon / Hair)")
SEC_CHAIN_COUNT_LABEL = n_("Chain Count")
ANIMATOR_SEC_CHAIN_ACTIONS = frozenset({"sec_chains_build", "sec_chains_remove"})


def init_anime_face_curves_state(card):
    card.face_curve_preset = "IDOL_STAR"
    card.pupil_shape = "STAR"
    card.face_eye_scale = "1.0"


def anime_face_curves_version_key(card):
    return (card.face_curve_preset, card.pupil_shape, card.face_eye_scale)


def anime_face_curves_options(card):
    return {
        "face_curve_preset": card.face_curve_preset,
        "pupil_shape": card.pupil_shape,
        "eye_scale": float(card.face_eye_scale),
    }


def handle_anime_face_curves_ui_action(card, action, value):
    if action in ("face_curve_preset", "pupil_shape", "face_eye_scale"):
        setattr(card, action, str(value))
        card.open_choice = None
        return True
    return False


def build_anime_face_curves_tab(card, b, kit, state):
    b.gap(4)
    b.paragraph(iface_(FACE_CURVE_SECTION), 13.5, kit.TEXT, x=b.pad, leading=1.35)
    b.gap(2)
    b.paragraph(iface_(FACE_CURVE_HINT), 11.5, kit.MUTED, x=b.pad, leading=1.25)
    b.gap(6)
    b.paragraph(iface_(FACE_CURVE_PRESET_LABEL), 12.0, kit.MUTED, x=b.pad)
    b.gap(2)
    b.choice(
        "face_curve_preset",
        [(k, iface_(lbl)) for k, lbl in FACE_CURVE_PRESET_CHOICES],
        card.face_curve_preset,
        "choice_open",
        open=lambda: not card.fold.folded and card.open_choice == "face_curve_preset",
        close_action="choice_close",
    )
    b.gap(6)
    b.paragraph(iface_(PUPIL_SHAPE_LABEL), 12.0, kit.MUTED, x=b.pad)
    b.gap(2)
    b.choice(
        "pupil_shape",
        [(k, iface_(lbl)) for k, lbl in PUPIL_SHAPE_CHOICES],
        card.pupil_shape,
        "choice_open",
        open=lambda: not card.fold.folded and card.open_choice == "pupil_shape",
        close_action="choice_close",
    )
    b.gap(6)
    b.paragraph(iface_(EYE_SCALE_LABEL), 12.0, kit.MUTED, x=b.pad)
    b.gap(2)
    b.choice(
        "face_eye_scale",
        [(k, iface_(lbl)) for k, lbl in EYE_SCALE_CHOICES],
        card.face_eye_scale,
        "choice_open",
        open=lambda: not card.fold.folded and card.open_choice == "face_eye_scale",
        close_action="choice_close",
    )
    b.gap(10)
    b.buttons([("apply_face_curves", None, iface_(APPLY_FACE_CURVES_BTN), "primary", state.has_meshes)], align="left")


def dispatch_anime_face_curves(options, meshes):
    """Run ``bpy.ops.angelo.anime_face_curves`` from AnimeCard."""
    import bpy
    from ...display_text import operator_reason

    if not meshes:
        return False, iface_(n_("Select an anime character head mesh first"))
    try:
        head = meshes[0]
        res = bpy.ops.angelo.anime_face_curves(
            "EXEC_DEFAULT", True,
            head_name=head.name,
            face_curve_preset=str(options.get("face_curve_preset") or "IDOL_STAR"),
            pupil_shape=str(options.get("pupil_shape") or "STAR"),
            eye_scale=float(options.get("eye_scale", 1.0)),
        )
        if res & {"FINISHED"}:
            return True, iface_(
                n_("Built parametric face curves & {pupil} pupils on {name}"),
                pupil=str(options.get("pupil_shape") or "STAR").lower(),
                name=head.name,
            )
    except (ValueError, ReferenceError, RuntimeError) as err:
        return False, operator_reason(err)
    return False, iface_(n_("Face curves action could not run"))


def init_animator_sec_state(card):
    card.sec_chains_open = False
    card.sec_chain_layout = "AUTO"
    card.sec_spring_preset = "BOUNCY_IDOL"
    card.sec_chain_count = "8"


def animator_sec_version_key(card):
    return (card.sec_chains_open, card.sec_chain_layout, card.sec_spring_preset, card.sec_chain_count)


def animator_sec_options(card):
    return {
        "sec_chain_layout": card.sec_chain_layout,
        "sec_spring_preset": card.sec_spring_preset,
        "sec_chain_count": int(card.sec_chain_count),
    }


def handle_animator_sec_ui_action(card, action, value):
    if action == "toggle_sec_chains":
        card.sec_chains_open = not bool(getattr(card, "sec_chains_open", False))
        card.open_choice = None
        return True
    if action in ("sec_chain_layout", "sec_spring_preset", "sec_chain_count"):
        setattr(card, action, str(value))
        card.open_choice = None
        return True
    return False


def build_animator_sec_section(card, b, kit, state):
    b.gap(3)
    b.disclosure("toggle_sec_chains", iface_(SEC_CHAINS_SECTION), card.sec_chains_open, size=11.5)
    if not card.sec_chains_open:
        return
    has_mesh = bool(state.mesh_name)
    b.gap(2)
    b.paragraph(iface_(SEC_CHAIN_LAYOUT_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    card._choice(b, "sec_chain_layout", SECONDARY_CHAIN_LAYOUT_CHOICES, card.sec_chain_layout)
    b.gap(2)
    b.paragraph(iface_(SEC_SPRING_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    card._choice(b, "sec_spring_preset", SEC_SPRING_CHOICES, card.sec_spring_preset)
    b.gap(2)
    b.paragraph(iface_(SEC_CHAIN_COUNT_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    b.segmented("sec_chain_count", SEC_CHAIN_COUNT_CHOICES, card.sec_chain_count, width=b.inner)
    b.gap(3)
    b.buttons([
        ("sec_chains_build", None, iface_(BUILD_SEC_CHAINS_BTN), "primary", has_mesh),
        ("sec_chains_remove", None, iface_(REMOVE_SEC_CHAINS_BTN), "secondary", state.has_rig and has_mesh),
    ], align="left", height=24)


def dispatch_animator_sec_action(scene, vl, arm, mesh, action, opts, card_mod):
    """Run ``SECONDARY_CHAIN_BUILD`` / ``SECONDARY_CHAIN_REMOVE`` from Animator Pack."""
    from ... import v260_card_ctx
    from ..rig_anim_studio.ops import apply_rig_anim_studio_ops

    if mesh is None:
        return False, card_mod.ERROR_KIND, iface_(n_("Select a skirt, ribbon, coat, or hair mesh first")), ""
    live_ctx = v260_card_ctx.LiveCardContext(scene, vl)
    if action == "sec_chains_build":
        params = {
            "operation": "SECONDARY_CHAIN_BUILD",
            "target_mesh": mesh.name,
            "armature": arm.name if arm is not None else None,
            "chain_layout": str(opts.get("sec_chain_layout") or "AUTO"),
            "spring_preset": str(opts.get("sec_spring_preset") or "BOUNCY_IDOL"),
            "chain_count": int(opts.get("sec_chain_count", 8)),
            "add_colliders": True,
        }
        undo_lbl = iface_(n_("Build Secondary Spring Chains"))
    else:
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(n_("Select an armature first")), ""
        params = {
            "operation": "SECONDARY_CHAIN_REMOVE",
            "target_mesh": mesh.name,
            "armature": arm.name,
        }
        undo_lbl = iface_(n_("Remove Secondary Spring Chains"))
    rec = apply_rig_anim_studio_ops(live_ctx, {"kind": "rig_anim_studio_ops", "target": None, "parameters": params})
    if not rec.get("ok"):
        return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
    if rec.get("scene_changed", True):
        v260_card_ctx.push_undo(undo_lbl)
    m = rec.get("measured") or {}
    if action == "sec_chains_build":
        msg = iface_(
            n_("Built {c} chains ({b} bones, {col} colliders) on {rig}"),
            c=m.get("chain_count", 0), b=m.get("bone_count", 0),
            col=m.get("collider_count", 0), rig=m.get("armature", ""),
        )
        return True, card_mod.SUCCESS_KIND, msg, ""
    msg = iface_(n_("Removed {n} secondary bones from {name}"), n=m.get("removed_bones", 0), name=mesh.name)
    return True, card_mod.INFO_KIND, msg, ""
