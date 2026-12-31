# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Section layout builders for the Animator Pack corner card (no ``bpy`` or ``numpy``)."""

from . import animator_pack_card_pivots as pivots_ui, animator_pack_card_text as T, card_kit as kit
from .studios.mocap_studio import card_section as mocap_vid_ui
from .studios.motion_ref_deck import card_section as ref_deck_ui
from .ui_text import iface_


def build_chips(card, b, state):
    chips = [(T.CHIP_DONE, iface_(T.CHIP_RIG, rig=state.armature_name))]
    if state.active_bone:
        chips.append((T.CHIP_PREVIEW, iface_(T.CHIP_BONE, bone=state.active_bone)))
    arm_modes = {st[2] for st in state.ik_limb_states if st[1] == "ARM"}
    leg_modes = {st[2] for st in state.ik_limb_states if st[1] == "LEG"}
    if arm_modes:
        mode_txt = "/".join(sorted(arm_modes))  # i18n: technical IK/FK mode code
        chips.append((T.CHIP_DONE if arm_modes == {"IK"} else T.CHIP_PREVIEW, iface_(T.CHIP_ARMS_MODE, mode=mode_txt)))
    if leg_modes:
        mode_txt = "/".join(sorted(leg_modes))  # i18n: technical IK/FK mode code
        chips.append((T.CHIP_DONE if leg_modes == {"IK"} else T.CHIP_PREVIEW, iface_(T.CHIP_LEGS_MODE, mode=mode_txt)))
    if card.space_type == "OBJECT":
        if state.target_object:
            chips.append((T.CHIP_PREVIEW, iface_(T.CHIP_TARGET, name=state.target_object)))
        else:
            chips.append((T.CHIP_WARN, iface_(T.CHIP_NEED_TARGET)))
    elif card.space_type == "BONE":
        if state.parent_bone:
            chips.append((T.CHIP_PREVIEW, iface_(T.CHIP_TARGET, name=state.parent_bone)))
        else:
            chips.append((T.CHIP_WARN, iface_(T.CHIP_NEED_PARENT)))
    elif card.space_type == "CAMERA" and not (state.has_camera or state.target_object):
        chips.append((T.CHIP_WARN, iface_(T.CHIP_NEED_CAMERA)))
    if state.overlay_active:
        chips.append((T.CHIP_DONE, iface_(T.CHIP_OVERLAY_ON)))
    if getattr(state, "live_soft_ik_on", False) or getattr(state, "limb_hud_on", False):
        tag_parts = []
        if getattr(state, "live_soft_ik_on", False):
            tag_parts.append(iface_(T.CHIP_SOFT_IK))
        if getattr(state, "limb_hud_on", False):
            tag_parts.append(iface_(T.CHIP_HUD))
        chips.append((T.CHIP_DONE if getattr(state, "live_soft_ik_on", False) else T.CHIP_PREVIEW, " · ".join(tag_parts)))
    b.chips(chips)


def build_puppet_and_range(card, b, state):
    is_puppet_open = card._puppet_open if card._puppet_open is not None else state.has_rig
    b.disclosure("toggle_puppet", iface_(T.PUPPET_SECTION), is_puppet_open, size=12.5)
    if is_puppet_open:
        b.gap(3)
        b.buttons([
            ("live_puppet", None, iface_(T.LIVE_PUPPET_BTN), "primary", state.has_rig),
            ("live_hand_feel", None, iface_(T.LIVE_HAND_BTN), "secondary", state.has_rig),
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("tween_slider", None, iface_(T.TWEEN_SLIDER_BTN), "secondary", state.has_rig),
            ("plant_feet", None, iface_(T.PLANT_FEET_BTN), "secondary", state.has_rig),
            ("mirror_pose", None, iface_(T.MIRROR_POSE_BTN), "secondary", state.has_rig),
        ], align="left", height=24)
    b.gap(3)
    b.paragraph(iface_(T.FRAME_RANGE_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    b.buttons([
        ("frame_range", "AROUND_CURRENT", iface_(T.RANGE_AROUND_BTN), "selected" if card.frame_range == "AROUND_CURRENT" else "secondary", True),
        ("frame_range", "SCENE_RANGE", iface_(T.RANGE_SCENE_BTN), "selected" if card.frame_range == "SCENE_RANGE" else "secondary", True),
        ("frame_range", "ACTION_RANGE", iface_(T.RANGE_ACTION_BTN), "selected" if card.frame_range == "ACTION_RANGE" else "secondary", True),
    ], align="left", height=23)


def build_antipop_section(card, b, state):
    b.disclosure("toggle_antipop", iface_(T.ANTIPOP_SECTION), card.antipop_open, size=12.5)
    if not card.antipop_open:
        return
    l_scope = getattr(card, "antipop_limb_scope", "LEGS")
    b.gap(1)
    b.buttons([
        ("antipop_threshold", "0.94", iface_(T.ANTIPOP_PRESET_SOFT), "selected" if card.antipop_threshold == "0.94" else "secondary", True),
        ("antipop_threshold", "0.955", iface_(T.ANTIPOP_PRESET_BALANCED), "selected" if card.antipop_threshold == "0.955" else "secondary", True),
        ("antipop_threshold", "0.97", iface_(T.ANTIPOP_PRESET_CRISP), "selected" if card.antipop_threshold == "0.97" else "secondary", True),
        ("antipop_threshold", "0.985", iface_(T.ANTIPOP_PRESET_SUBTLE), "selected" if card.antipop_threshold == "0.985" else "secondary", True),
    ], align="left", height=18)
    b.gap(1)
    _sc_lbl = iface_({
        "LEGS": T.ANTIPOP_SCOPE_LEGS,
        "ARMS": T.ANTIPOP_SCOPE_ARMS,
        "ALL": T.ANTIPOP_SCOPE_ALL,
    }.get(l_scope, T.ANTIPOP_SCOPE_LEGS))
    b.buttons([
        ("antipop_limb_scope_cycle", None, _sc_lbl, "selected" if l_scope != "LEGS" else "secondary", True),
        ("antipop_legs", "BOTH", iface_(T.ANTIPOP_LEG_BOTH), "selected" if card.antipop_legs == "BOTH" else "secondary", True),
        ("antipop_legs", "LEFT", iface_(T.ANTIPOP_LEG_LEFT), "selected" if card.antipop_legs == "LEFT" else "secondary", True),
        ("antipop_legs", "RIGHT", iface_(T.ANTIPOP_LEG_RIGHT), "selected" if card.antipop_legs == "RIGHT" else "secondary", True),
    ], align="left", height=18)
    if l_scope != "ARMS":
        b.gap(1)
        b.buttons([
            ("antipop_mode", "AUTO", "Auto", "selected" if card.antipop_mode == "AUTO" else "secondary", True),
            ("antipop_mode", "SOFT_IK_EFFECTOR", "Soft-IK", "selected" if card.antipop_mode == "SOFT_IK_EFFECTOR" else "secondary", True),
            ("antipop_mode", "PELVIS_3D", "Pelvis", "selected" if card.antipop_mode == "PELVIS_3D" else "secondary", True),
        ], align="left", height=18)
    b.gap(1)
    s_state = str(getattr(state, "live_soft_ik_state", "ON" if state.live_soft_ik_on else "OFF") or "OFF").upper()
    s_lbl = iface_(
        T.ANTIPOP_LIVE_SOFT_ON_BTN if s_state == "ON"
        else (T.ANTIPOP_LIVE_SOFT_MIX_BTN if s_state == "MIXED" else T.ANTIPOP_LIVE_SOFT_OFF_BTN)
    )
    b.buttons([
        ("live_soft_ik_toggle", None, s_lbl, "selected" if s_state != "OFF" else "secondary", state.has_rig),
        ("limb_hud_toggle", None, iface_(T.ANTIPOP_HUD_ON_BTN if state.limb_hud_on else T.ANTIPOP_HUD_OFF_BTN),
         "selected" if state.limb_hud_on else "secondary", state.has_rig),
    ], align="left", height=18)
    b.gap(1)
    b.disclosure("toggle_antipop_more", iface_(T.ANTIPOP_MORE_SECTION), card.antipop_more_open, size=10.5)
    if card.antipop_more_open:
        b.gap(1)
        cur_jit = getattr(card, "antipop_jitter", "0.0")
        jit_lbl = {"0.0": "Jit: 0%", "0.35": "Jit: 35%", "0.7": "Jit: 70%"}.get(cur_jit, "Jit: 0%")
        pin_lbl = {"AUTO": "Ends: Auto", "PIN": "Ends: Pin", "FREE": "Ends: Free"}.get(card.antipop_pin, "Ends: Auto")
        cnt_lbl = {"AUTO": "Stance: Auto", "GROUNDED": "Stance: Grnd", "ALL_FRAMES": "Stance: All"}.get(card.antipop_contact, "Stance: Auto")
        row1 = [
            ("antipop_pin_cycle", None, pin_lbl, "selected" if card.antipop_pin != "AUTO" else "secondary", True),
            ("antipop_jitter_cycle", None, jit_lbl, "selected" if cur_jit != "0.0" else "secondary", True),
        ]
        if l_scope != "ARMS":
            row1.insert(0, ("antipop_contact_cycle", None, cnt_lbl, "selected" if card.antipop_contact != "AUTO" else "secondary", True))
        b.buttons(row1, align="left", height=18)
        b.gap(1)
        has_inst = bool(getattr(state, "live_soft_ik_installed", state.live_soft_ik_on))
        b.buttons([
            ("live_soft_ik_strength", "0.5", "Soft 50%", "secondary", state.has_rig),
            ("live_soft_ik_strength", "1.0", "Soft 100%", "secondary", state.has_rig),
            ("live_soft_ik_remove", None, iface_(T.ANTIPOP_LIVE_SOFT_REMOVE_BTN), "secondary", state.has_rig and has_inst),
        ], align="left", height=18)
    pivots_ui.build_antipop_layer_controls(card, b)
    b.gap(1)
    chk_lbl = iface_(T.ANTIPOP_CHECK_ARMS_BTN if l_scope == "ARMS" else (T.ANTIPOP_CHECK_LIMBS_BTN if l_scope == "ALL" else T.ANTIPOP_CHECK_BTN))
    fix_lbl = iface_(T.ANTIPOP_BTN_ARMS if l_scope == "ARMS" else (T.ANTIPOP_BTN_LIMBS if l_scope == "ALL" else T.ANTIPOP_BTN))
    b.buttons([
        ("check_knee_pop", None, chk_lbl, "secondary", state.has_rig),
        ("soften_knee_pop", None, fix_lbl, "primary", state.has_rig),
    ], align="left", height=20)
    if card.antipop_diag is not None and card.antipop_diag[0] == card._antipop_cache_key(state.armature_name):
        _ckey, worst_f, incidents, d_kind, d_summary = card.antipop_diag
        if d_summary and not (card.status and card.status[1] == d_summary):
            b.gap(1)
            b.notice(d_kind, d_summary)
        if worst_f is not None or incidents:
            b.gap(1)
            b.buttons([
                ("antipop_jump_prev", None, iface_(T.ANTIPOP_JUMP_PREV_BTN), "secondary", bool(incidents)),
                ("antipop_jump_worst", None, iface_(T.ANTIPOP_JUMP_WORST_BTN), "secondary", worst_f is not None),
                ("antipop_jump_next", None, iface_(T.ANTIPOP_JUMP_NEXT_BTN), "secondary", bool(incidents)),
            ], align="left", height=18)


def build_ik_fk_section(card, b, state):
    b.disclosure("toggle_ik_fk", iface_(T.IK_FK_SECTION), card.ik_fk_open, size=12.5)
    if not card.ik_fk_open:
        return
    b.gap(4)
    b.paragraph(iface_(T.IK_LIMB_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "ik_limb", T.IK_LIMB_CHOICES, card.ik_limb)
    b.gap(4)
    vis_label = iface_(T.HIDE_IK_BTN) if state.ik_controls_visible else iface_(T.SHOW_IK_BTN)
    b.buttons([
        ("add_ik", None, iface_(T.ADD_IK_BTN), "primary", state.has_rig),
        ("toggle_ik_vis", None, vis_label, "secondary", state.has_ik),
    ], align="left", height=27)
    b.gap(3)
    b.buttons([
        ("snap_ik", None, iface_(T.SNAP_IK_BTN), "secondary", state.has_ik),
        ("snap_fk", None, iface_(T.SNAP_FK_BTN), "secondary", state.has_ik),
    ], align="left", height=25)
    b.gap(3)
    b.paragraph(iface_(T.IK_STEP_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    card._choice(b, "ik_step", T.IK_STEP_CHOICES, card.ik_step)
    b.gap(3)
    b.toggle("toggle_hide_inactive_ik", None, iface_(T.HIDE_INACTIVE_TOGGLE), card.hide_inactive_ik)
    b.gap(3)
    b.buttons([
        ("bake_ik", None, iface_(T.BAKE_IK_BTN), "secondary", state.has_ik),
        ("bake_fk", None, iface_(T.BAKE_FK_BTN), "secondary", state.has_ik),
    ], align="left", height=27)


def build_space_mask_section(card, b, state):
    b.disclosure("toggle_space_mask", iface_(T.SPACE_MASK_SECTION), card.space_mask_open, size=12.5)
    if not card.space_mask_open:
        return
    b.gap(4)
    b.paragraph(iface_(T.SPACE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "space_type", T.SPACE_CHOICES, card.space_type)
    b.gap(4)
    b.buttons([("space_switch", None, iface_(T.SWITCH_BTN), "secondary", card._can_switch_space(state))], align="left", height=28)
    b.gap(5)
    b.paragraph(iface_(T.MASK_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "mask_preset", T.MASK_CHOICES, card.mask_preset)
    if state.action_layers:
        b.gap(3)
        b.paragraph(iface_(T.MASK_LAYER_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        layer_choices = [("", iface_(T.MASK_LAYER_AUTO))] + [(ly, ly) for ly in state.action_layers]
        cur_ly = card.mask_layer if card.mask_layer in state.action_layers else ""
        b.choice(
            "mask_layer", layer_choices, cur_ly, "choice_open",
            open=lambda: not card.fold.folded and card.open_choice == "mask_layer",
            close_action="choice_close",
        )
    if state.bone_collections:
        b.gap(3)
        b.paragraph(iface_(T.MASK_COLLECTION_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        col_choices = [("", iface_(T.MASK_COL_ALL))] + [(cn, cn) for cn in state.bone_collections]
        cur_col = card.mask_collection if card.mask_collection in state.bone_collections else ""
        b.choice(
            "mask_collection", col_choices, cur_col, "choice_open",
            open=lambda: not card.fold.folded and card.open_choice == "mask_collection",
            close_action="choice_close",
        )
    b.gap(4)
    b.buttons([("apply_mask", None, iface_(T.APPLY_MASK_BTN), "secondary", state.has_rig)], align="left", height=28)


def build_trail_section(card, b, state):
    b.disclosure("toggle_trail", iface_(T.TRAIL_SECTION), card.trail_open, size=12.5)
    if not card.trail_open:
        return
    has_any = state.has_rig or bool(state.mesh_name) or bool(state.active_object_name)
    motion_target = (
        f"{state.armature_name}:{state.active_bone}"
        if (state.has_rig and state.active_bone)
        else (state.armature_name or state.mesh_name or state.active_object_name)
    )
    range_txt = (
        state.action_range_text if card.frame_range == "ACTION_RANGE"
        else (state.scene_range_text if card.frame_range == "SCENE_RANGE" else state.around_range_text)
    )
    b.gap(3)
    if motion_target and range_txt:
        b.paragraph(iface_(T.TRAIL_SCOPE_FMT, target=motion_target, range=range_txt), 11.0, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
    b.buttons([
        ("trail_tab", "TRAIL", iface_(T.TRAIL_TAB_TRAIL), "selected" if card.trail_tab == "TRAIL" else "secondary", True),
        ("trail_tab", "GHOSTS", iface_(T.TRAIL_TAB_GHOSTS), "selected" if card.trail_tab == "GHOSTS" else "secondary", True),
        ("trail_tab", "TIMING", iface_(T.TRAIL_TAB_TIMING), "selected" if card.trail_tab == "TIMING" else "secondary", True),
        ("trail_tab", "REF_DECK", iface_(ref_deck_ui.REF_DECK_TAB), "selected" if card.trail_tab == "REF_DECK" else "secondary", True),
    ], align="left", height=23)
    b.gap(4)

    if card.trail_tab == "REF_DECK":
        ref_deck_ui.build_ref_deck_tab(card, b, state)
        return

    if card.trail_tab == "TRAIL":
        b.paragraph(iface_(T.TRAIL_SPACE_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "trail_space", T.TRAIL_SPACE_CHOICES, card.trail_space)
        b.gap(3)
        b.toggle("toggle_live_trail", None, iface_(T.TRAIL_LIVE_TOGGLE), state.live_trail)
        b.gap(2)
        b.toggle("toggle_speed_labels", None, iface_(T.TRAIL_SPEED_LABELS_TOGGLE), state.speed_labels_on)
        b.gap(4)
        b.buttons([
            ("show_trail", None, iface_(T.TRAIL_BTN), "secondary", has_any),
            ("edit_trail_knots", None, iface_(T.EDIT_TRAIL_BTN), "primary", has_any),
        ], align="left", height=27)
        b.gap(3)
        b.buttons([
            ("smooth_3d_arc", None, iface_("Smooth 3D Arc"), "secondary", has_any),
            ("even_3d_arc", None, iface_("Even Arc Spacing"), "secondary", has_any),
        ], align="left", height=25)
        if state.overlay_active:
            b.gap(3)
            b.buttons([("clear_overlay", None, iface_(T.CLEAR_OVERLAY_BTN), "secondary", True)], align="left", height=24)
        return

    if card.trail_tab == "GHOSTS":
        b.paragraph(iface_(T.GHOST_MODE_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "ghost_mode", T.GHOST_MODE_CHOICES, card.ghost_mode)
        b.gap(3)
        b.paragraph(iface_(T.GHOST_STEP_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "ghost_step", T.GHOST_STEP_CHOICES, card.ghost_step)
        b.gap(3)
        b.toggle("toggle_ghost_range", None, iface_(T.GHOST_RANGE_TOGGLE), card.ghost_use_range)
        b.gap(2)
        b.toggle("toggle_ghost_speed_color", None, iface_(T.GHOST_SPEED_COLOR_TOGGLE), card.ghost_speed_color)
        b.gap(4)
        b.buttons([
            ("capture_ghosts", None, iface_(T.GHOST_BTN), "primary", bool(state.mesh_name)),
            ("clear_overlay", None, iface_(T.CLEAR_OVERLAY_BTN), "secondary", state.overlay_active),
        ], align="left", height=26)
        return

    # TIMING tab: 30 grouped Ease Presets, Lock Shape / Per Segment, Even Speed, Face Travel + Restore
    b.paragraph(iface_(T.PATH_TIMING_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    card._choice(b, "ease_preset", T.EASE_CARD_CHOICES, card.ease_preset)
    b.gap(3)
    b.toggle("toggle_ease_lock_shape", None, iface_(T.EASE_LOCK_SHAPE_TOGGLE), card.ease_lock_shape)
    if card.ease_lock_shape:
        b.gap(2)
        b.toggle("toggle_ease_per_segment", None, iface_(T.EASE_PER_SEGMENT_TOGGLE), card.ease_per_segment)
    b.gap(3)
    b.buttons([
        ("apply_ease_preset", None, iface_(T.APPLY_EASE_BTN), "primary", has_any),
        ("apply_even_speed", None, iface_(T.EVEN_SPEED_BTN), "secondary", has_any),
    ], align="left", height=26)
    b.gap(4)
    b.paragraph(iface_(T.FACE_TRAVEL_SECTION_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    b.paragraph(iface_(T.FACE_FORWARD_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.1)
    b.gap(2)
    card._choice(b, "face_forward_axis", T.FACE_FORWARD_CHOICES, card.face_forward_axis)
    b.gap(2)
    b.paragraph(iface_(T.FACE_BANK_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.1)
    b.gap(2)
    card._choice(b, "face_bank_strength", T.FACE_BANK_CHOICES, card.face_bank_strength)
    b.gap(2)
    b.toggle("toggle_face_full_3d", None, iface_(T.FACE_FULL_3D_TOGGLE), card.face_full_3d)
    b.gap(3)
    b.buttons([
        ("apply_face_travel", None, iface_(T.FACE_TRAVEL_BTN), "secondary", has_any),
        ("restore_face_travel", None, iface_(T.RESTORE_TRAVEL_BTN), "secondary", has_any and state.has_face_travel_backup),
    ], align="left", height=25)


def build_pro_tools_section(card, b, state):
    b.disclosure("toggle_pro_tools", iface_(T.PRO_TOOLS_SECTION), card.pro_tools_open, size=12.5)
    if not card.pro_tools_open:
        return
    has_any = state.has_rig or bool(state.mesh_name) or bool(state.active_object_name)
    b.gap(2)
    card._choice(b, "slider_mode", T.SLIDER_CARD_CHOICES, card.slider_mode)
    b.gap(2)
    b.buttons([
        ("scrub_slider", None, iface_(T.SCRUB_SLIDER_BTN), "primary", has_any),
        ("toggle_sliders_bar", None, iface_(T.TOGGLE_BAR_BTN), "secondary", True),
    ], align="left", height=22)
    b.gap(3)
    b.paragraph(iface_(T.PIVOT_XFORM_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.1)
    b.gap(1)
    pivots_ui.build_multipivot_controls(card, b, state, has_any)
    b.gap(2)
    b.buttons([
        ("xform_copy", None, iface_(T.XFORM_COPY_BTN), "secondary", has_any),
        ("xform_paste", None, iface_(T.XFORM_PASTE_BTN), "secondary", has_any and state.has_xform_clip),
        ("xform_hold", None, iface_(T.XFORM_HOLD_BTN), "secondary", has_any),
    ], align="left", height=21)
    b.gap(3)
    b.paragraph(iface_(T.OFFSET_REPATH_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.1)
    b.gap(1)
    card._choice(b, "offset_space", T.OFFSET_SPACE_CHOICES, card.offset_space)
    b.gap(2)
    b.buttons([
        ("global_offset_current", None, iface_(T.OFFSET_APPLY_BTN), "secondary", has_any),
        ("repath_extract", None, iface_(T.REPATH_EXTRACT_BTN), "secondary", has_any),
        ("repath_apply", None, iface_(T.REPATH_APPLY_BTN), "secondary", has_any and state.has_repath_curve),
    ], align="left", height=21)
    b.gap(2)
    b.buttons([
        ("mirror_anim", None, iface_(T.MIRROR_CLIP_BTN), "secondary", state.has_rig),
        ("mirror_anim_half", None, iface_(T.MIRROR_CYCLE_BTN), "secondary", state.has_rig),
    ], align="left", height=21)


def build_pose_lib_section(card, b, state):
    b.disclosure("toggle_pose_lib", iface_(T.POSE_LIB_SECTION), card.pose_lib_open, size=12.5)
    if not card.pose_lib_open:
        return
    b.gap(3)
    b.segmented(
        "pose_lib_tab",
        [(k, iface_(lbl)) for k, lbl in T.POSE_LIB_TAB_CHOICES],
        getattr(card, "pose_lib_tab", "POSE"),
        width=b.inner,
    )
    if getattr(card, "pose_lib_tab", "POSE") == "JIGGLE":
        from .studios.body_jiggle import card_section as jiggle_section
        jiggle_section.build_body_jiggle_section(card, b, state, embed=True)
        return
    if getattr(card, "pose_lib_tab", "POSE") == "PROC_MOTION":
        from .studios.procedural_motion import card_section as proc_motion_sec
        proc_motion_sec.build_procedural_motion_section(card, b, state, embed=True)
        return
    b.gap(4)
    if getattr(card, "pose_lib_tab", "POSE") == "RIG_SCULPT":
        stale_txt = "!" if state.cache_stale else ""
        b.paragraph(
            iface_(
                T.RIG_STATUS_FMT,
                rl=state.ref_layer_count,
                sk=state.skin_layer_count,
                sc=state.shot_sculpt_count + state.sticky_pin_count,
                cf=state.cache_frame_count,
                stale=stale_txt,
                sh=state.sequence_shot_count,
            ),
            11.0, kit.MUTED, x=b.pad, leading=1.15,
        )
        b.gap(2)
        card._choice(b, "rig_preset", T.RIG_STUDIO_PRESET_CHOICES, card.rig_preset)
        b.gap(3)
        b.buttons([
            ("rig_blueprint_build", None, iface_(T.RIG_BUILD_BTN), "primary", True),
            ("rig_ref_layer_add", None, iface_(T.RIG_REF_LAYER_BTN), "secondary", state.has_rig),
            ("rig_blueprint_rebuild", None, iface_(T.RIG_REBUILD_BTN), "secondary", state.has_rig_blueprint),
        ], align="left", height=24)
        b.gap(3)
        has_mesh = bool(state.mesh_name)
        b.buttons([
            ("shot_sculpt_quick", None, iface_(T.SHOT_SCULPT_BTN), "secondary", has_mesh),
            ("sticky_pin_quick", None, iface_(T.STICKY_PIN_BTN), "secondary", has_mesh),
            ("delta_mush_apply", None, iface_(T.DELTA_MUSH_BTN), "secondary", has_mesh),
        ], align="left", height=24)
        b.gap(3)
        b.buttons([
            ("skin_layers_compile", None, iface_(T.SKIN_COMPILE_BTN), "secondary", has_mesh),
            ("zm_cache_build", None, iface_(T.ZM_CACHE_BUILD_BTN), "secondary", has_mesh or state.has_rig),
            ("zm_cache_clear", None, iface_(T.ZM_CACHE_CLEAR_BTN), "secondary", state.cache_frame_count > 0),
        ], align="left", height=24)
        b.gap(3)
        stream_lbl = iface_(T.CAGE_STREAM_ON_BTN if state.cage_stream_on else T.CAGE_STREAM_OFF_BTN)
        stream_style = "selected" if state.cage_stream_on else "secondary"
        b.buttons([
            ("cage_stream_toggle", None, stream_lbl, stream_style, has_mesh or state.cage_stream_on),
            ("seq_shot_add", None, iface_(T.SEQ_ADD_SHOT_BTN), "secondary", True),
            ("seq_sync_vse", None, iface_(T.SEQ_SYNC_VSE_BTN), "secondary", state.sequence_shot_count > 0),
        ], align="left", height=24)
        from .studios.parametric_character import card_section as param_sec
        param_sec.build_animator_sec_section(card, b, kit, state)
        return
    from .studios.pose_library.pose_bank_data import (
        POSE_BANK_CATEGORIES,
        POSE_BANK_CATEGORY_LABELS,
        starter_pose_choices,
    )
    b.paragraph(iface_(T.STARTER_POSE_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    cat_choices = [("ALL", iface_("All (84)"))] + [(c, iface_(POSE_BANK_CATEGORY_LABELS[c])) for c in POSE_BANK_CATEGORIES]
    cur_cat = getattr(card, "starter_pose_cat", "STANDING")
    b.choice(
        "starter_pose_cat", cat_choices, cur_cat, "choice_open",
        open=lambda: not card.fold.folded and card.open_choice == "starter_pose_cat",
        close_action="choice_close",
    )
    b.gap(2)
    sp_choices = list(starter_pose_choices(cur_cat))
    cur_sp = getattr(card, "starter_pose_id", "contrapposto_classic")
    if sp_choices and not any(k == cur_sp for k, _ in sp_choices):
        cur_sp = sp_choices[0][0]
    b.choice(
        "starter_pose_id", sp_choices, cur_sp, "choice_open",
        open=lambda: not card.fold.folded and card.open_choice == "starter_pose_id",
        close_action="choice_close",
    )
    b.gap(3)
    b.buttons([
        ("starter_pose_apply", None, iface_(T.STARTER_POSE_APPLY_BTN), "primary", state.has_rig),
        ("starter_pose_mirror", None, iface_(T.STARTER_POSE_MIRROR_BTN), "secondary", state.has_rig),
        ("starter_pose_random", None, iface_(T.STARTER_POSE_RANDOM_BTN), "secondary", state.has_rig),
    ], align="left", height=25)
    b.gap(4)
    if state.pose_entries:
        b.paragraph(iface_(T.POSE_ENTRY_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        entry_choices = [(nm, f"{nm} ({kd})") for nm, kd in state.pose_entries]
        cur_e = card.pose_entry if any(nm == card.pose_entry for nm, _ in state.pose_entries) else state.pose_entries[0][0]
        b.choice(
            "pose_entry", entry_choices, cur_e, "choice_open",
            open=lambda: not card.fold.folded and card.open_choice == "pose_entry",
            close_action="choice_close",
        )
        b.gap(3)
    else:
        b.paragraph(iface_(T.POSE_NONE_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(3)
    b.paragraph(iface_(T.POSE_BLEND_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    card._choice(b, "pose_blend", T.POSE_BLEND_CHOICES, card.pose_blend)
    b.gap(4)
    has_entry = bool(state.pose_entries)
    b.buttons([
        ("pose_save", None, iface_(T.POSE_SAVE_BTN), "primary", state.has_rig),
        ("clip_save", None, iface_(T.CLIP_SAVE_BTN), "secondary", state.has_rig),
    ], align="left", height=26)
    b.gap(3)
    b.buttons([
        ("pose_blend_apply", None, iface_(T.POSE_BLEND_BTN), "secondary", state.has_rig and has_entry),
        ("pose_mirror_blend", None, iface_(T.POSE_MIRROR_BTN), "secondary", state.has_rig and has_entry),
    ], align="left", height=26)
    b.gap(3)
    b.buttons([
        ("com_hud", None, iface_(T.COM_HUD_BTN), "secondary", state.has_rig),
        ("secondary_overlap", None, iface_(T.OVERLAP_BTN), "secondary", state.has_rig),
    ], align="left", height=26)


def build_mocap_section(card, b, state):
    b.disclosure("toggle_mocap", iface_(T.MOCAP_SECTION), card.mocap_open, size=12.5)
    if not card.mocap_open:
        return
    b.gap(3)
    b.segmented(
        "mocap_tab",
        [(k, iface_(lbl)) for k, lbl in T.MOCAP_TAB_CHOICES],
        card.mocap_tab,
        width=b.inner,
    )
    b.gap(4)
    mocap_vid_ui.build_pending_grants(b, state)
    if card.mocap_tab == "PERFORM":
        b.paragraph(iface_(T.MOCAP_PROTO_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "mocap_protocol", T.MOCAP_PROTO_CHOICES, card.mocap_protocol)
        b.gap(4)
        b.buttons([
            ("mocap_live_start", None, iface_(T.MOCAP_LIVE_START_BTN), "primary", state.has_rig),
            ("mocap_live_stop", None, iface_(T.MOCAP_LIVE_STOP_BTN), "secondary", True),
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("mocap_calibrate", None, iface_(T.MOCAP_CALIBRATE_BTN), "secondary", state.has_rig),
            ("mocap_rec_start", None, iface_(T.MOCAP_REC_START_BTN), "secondary", state.has_rig),
            ("mocap_rec_stop", None, iface_(T.MOCAP_REC_STOP_BTN), "secondary", state.has_rig),
        ], align="left", height=24)
    elif card.mocap_tab == "VIDEO":
        mocap_vid_ui.build_video_tab(card, b, state)
    elif card.mocap_tab == "CLEAN":
        b.buttons([
            ("mocap_check", None, iface_(T.MOCAP_CHECK_BTN), "secondary", True),
            ("mocap_clean_fix", None, iface_(T.MOCAP_FIX_BTN), "primary", state.has_rig),
        ], align="left", height=26)
        b.gap(4)
        b.paragraph(iface_(T.MOCAP_FACE_SMOOTH_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.segmented(
            "mocap_face_preset",
            [(k, iface_(lbl)) for k, lbl in T.MOCAP_FACE_PRESET_CHOICES],
            getattr(card, "mocap_face_preset", "ADAPTIVE"),
            width=b.inner,
        )
        b.gap(2)
        b.segmented(
            "mocap_face_strength",
            [(k, lbl) for k, lbl in T.MOCAP_FACE_STRENGTH_CHOICES],
            getattr(card, "mocap_face_strength", "1.0"),
            width=b.inner,
        )
        b.gap(3)
        b.buttons([
            ("mocap_clean_face", None, iface_(T.MOCAP_CLEAN_FACE_BTN), "secondary", True),
            ("mocap_face_toggle_raw", None, iface_(T.MOCAP_FACE_TOGGLE_RAW_BTN), "secondary", True),
            ("mocap_face_revert", None, iface_(T.MOCAP_FACE_REVERT_BTN), "secondary", True),
        ], align="left", height=24)
        b.gap(3)
        b.buttons([
            ("mocap_pin_contacts", None, iface_(T.MOCAP_CONTACTS_BTN), "secondary", state.has_rig),
            ("mocap_balance", None, iface_(T.MOCAP_BALANCE_BTN), "secondary", state.has_rig),
        ], align="left", height=25)
    elif card.mocap_tab == "MECH":
        b.buttons([
            ("mech_detect", None, iface_("Detect Parts"), "secondary", True),
            ("mech_rig_vehicle", None, iface_("Rig Vehicle"), "primary", True),
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("mech_gear_train", None, iface_("Gear Train"), "secondary", True),
            ("mech_piston", None, iface_("Piston"), "secondary", True),
            ("mech_cable", None, iface_("Cable"), "secondary", True),
        ], align="left", height=25)
    else:
        b.buttons([
            ("mocap_make_loop", None, iface_(T.MOCAP_LOOP_BTN), "primary", state.has_rig),
            ("mocap_mirror_take", None, iface_(T.MOCAP_MIRROR_BTN), "secondary", state.has_rig),
        ], align="left", height=26)
        b.gap(3)
        b.buttons([
            ("mocap_offset_layer", None, iface_(T.MOCAP_OFFSET_BTN), "secondary", state.has_rig),
            ("mocap_bake_offset", None, iface_(T.MOCAP_BAKE_OFFSET_BTN), "secondary", state.has_rig),
        ], align="left", height=25)


def build_picker_section(card, b, state):
    b.disclosure("toggle_picker", iface_(T.PICKER_SECTION), card.picker_open, size=12.5)
    if not card.picker_open:
        return
    b.gap(4)
    b.paragraph(iface_(T.SELSETS_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    b.buttons([
        ("selset_save", None, iface_(T.SELSET_SAVE_BTN), "secondary", state.has_rig),
        ("selset_auto", None, iface_(T.SELSET_AUTO_BTN), "secondary", state.has_rig),
    ], align="left", height=25)
    if state.selection_sets:
        b.gap(3)
        for i in range(0, len(state.selection_sets), 2):
            pair = state.selection_sets[i:i + 2]
            b.buttons([
                ("selset_select", sname, f"{sname} ({cnt})", "selected" if sname == card.active_selset else "secondary", True)
                for sname, cnt in pair
            ], align="left", height=24)
            b.gap(2)
        if card.active_selset and any(sn == card.active_selset for sn, _c in state.selection_sets):
            b.buttons([
                ("selset_key", card.active_selset, iface_(T.SELSET_KEY_BTN), "secondary", True),
                ("selset_reset", card.active_selset, iface_(T.SELSET_RESET_BTN), "secondary", True),
            ], align="left", height=23)
            b.gap(2)
    b.gap(3)
    b.buttons([("build_picker", None, iface_(T.BUILD_PICKER_BTN), "secondary", state.has_rig)], align="left", height=28)
    picker_rows = T._spatial_picker_rows(state)
    if not picker_rows:
        return
    b.gap(4)
    pages = max(1, (len(picker_rows) + T.PICKER_ROWS_PER_PAGE - 1) // T.PICKER_ROWS_PER_PAGE)
    page = max(0, min(card.picker_page, pages - 1))
    visible = picker_rows[page * T.PICKER_ROWS_PER_PAGE:(page + 1) * T.PICKER_ROWS_PER_PAGE]
    last_grp = None
    for grp_lbl, row_bones in visible:
        if grp_lbl != last_grp:
            b.paragraph(iface_(grp_lbl), 11.0, kit.MUTED, x=b.pad, leading=1.15)
            b.gap(2)
            last_grp = grp_lbl
        b.buttons([
            ("pick_bone", bn, bn, "selected" if bn == state.active_bone else "secondary", True)
            for bn in row_bones
        ], align="left", height=26)
        b.gap(2)
    if pages > 1:
        b.gap(2)
        b.buttons([
            ("picker_prev", None, iface_(T.PAGE_PREV_BTN), "secondary", page > 0),
            ("picker_next", None, iface_(T.PAGE_NEXT_BTN), "secondary", page + 1 < pages),
        ], align="left", height=24)
        b.caption(iface_(T.PAGE_STATUS, page=page + 1, pages=pages), 11.5)
