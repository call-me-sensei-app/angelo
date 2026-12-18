# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Section layout builders for the Animator Pack corner card (no ``bpy`` or ``numpy``)."""

from . import animator_pack_card_text as T, card_kit as kit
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
    b.gap(3)
    b.paragraph(iface_(T.ANTIPOP_THRESHOLD_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    b.buttons([
        ("antipop_threshold", "0.94", iface_(T.ANTIPOP_PRESET_SOFT), "selected" if card.antipop_threshold == "0.94" else "secondary", True),
        ("antipop_threshold", "0.955", iface_(T.ANTIPOP_PRESET_BALANCED), "selected" if card.antipop_threshold == "0.955" else "secondary", True),
        ("antipop_threshold", "0.97", iface_(T.ANTIPOP_PRESET_CRISP), "selected" if card.antipop_threshold == "0.97" else "secondary", True),
    ], align="left", height=23)
    b.gap(3)
    b.paragraph(iface_(T.ANTIPOP_LEGS_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    b.buttons([
        ("antipop_legs", "BOTH", iface_(T.ANTIPOP_LEG_BOTH), "selected" if card.antipop_legs == "BOTH" else "secondary", True),
        ("antipop_legs", "LEFT", iface_(T.ANTIPOP_LEG_LEFT), "selected" if card.antipop_legs == "LEFT" else "secondary", True),
        ("antipop_legs", "RIGHT", iface_(T.ANTIPOP_LEG_RIGHT), "selected" if card.antipop_legs == "RIGHT" else "secondary", True),
    ], align="left", height=23)
    b.gap(3)
    b.paragraph(iface_(T.ANTIPOP_MODE_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
    card._choice(b, "antipop_mode", T.ANTIPOP_MODE_CHOICES, card.antipop_mode)
    b.gap(3)
    b.disclosure("toggle_antipop_more", iface_(T.ANTIPOP_MORE_SECTION), card.antipop_more_open, size=11.5)
    if card.antipop_more_open:
        b.gap(2)
        b.paragraph(iface_(T.ANTIPOP_CONTACT_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        card._choice(b, "antipop_contact", T.ANTIPOP_CONTACT_CHOICES, card.antipop_contact)
        b.gap(3)
        b.paragraph(iface_(T.ANTIPOP_PIN_LABEL), 11.0, kit.MUTED, x=b.pad, leading=1.15)
        b.gap(2)
        b.buttons([
            ("antipop_pin", "AUTO", iface_(T.ANTIPOP_PIN_AUTO), "selected" if card.antipop_pin == "AUTO" else "secondary", True),
            ("antipop_pin", "PIN", iface_(T.ANTIPOP_PIN_LOCK), "selected" if card.antipop_pin == "PIN" else "secondary", True),
            ("antipop_pin", "FREE", iface_(T.ANTIPOP_PIN_FREE), "selected" if card.antipop_pin == "FREE" else "secondary", True),
        ], align="left", height=22)
    b.gap(4)
    b.buttons([
        ("check_knee_pop", None, iface_(T.ANTIPOP_CHECK_BTN), "secondary", state.has_rig),
        ("soften_knee_pop", None, iface_(T.ANTIPOP_BTN), "primary", state.has_rig),
    ], align="left", height=27)
    if card.antipop_diag is not None and card.antipop_diag[0] == card._antipop_cache_key(state.armature_name):
        _ckey, worst_f, incidents, d_kind, d_summary = card.antipop_diag
        if d_summary:
            b.gap(3)
            b.notice(d_kind, d_summary)
        if worst_f is not None or incidents:
            b.gap(3)
            b.buttons([
                ("antipop_jump_prev", None, iface_(T.ANTIPOP_JUMP_PREV_BTN), "secondary", bool(incidents)),
                ("antipop_jump_worst", None, iface_(T.ANTIPOP_JUMP_WORST_BTN), "secondary", worst_f is not None),
                ("antipop_jump_next", None, iface_(T.ANTIPOP_JUMP_NEXT_BTN), "secondary", bool(incidents)),
            ], align="left", height=23)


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
    ], align="left", height=23)
    b.gap(4)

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
    has_any = state.has_rig or bool(state.mesh_name)
    b.gap(4)
    b.paragraph(iface_(T.SLIDER_MODE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "slider_mode", T.SLIDER_CARD_CHOICES, card.slider_mode)
    b.gap(3)
    b.buttons([
        ("scrub_slider", None, iface_(T.SCRUB_SLIDER_BTN), "primary", has_any),
        ("toggle_sliders_bar", None, iface_(T.TOGGLE_BAR_BTN), "secondary", True),
    ], align="left", height=26)
    b.gap(5)
    b.paragraph(iface_(T.PIVOT_XFORM_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(3)
    b.buttons([
        ("temp_pivot_create", None, iface_(T.PIVOT_CREATE_BTN), "secondary", has_any),
        ("temp_pivot_bake", None, iface_(T.PIVOT_BAKE_BTN), "secondary", state.has_temp_pivot),
    ], align="left", height=25)
    b.gap(3)
    b.buttons([
        ("xform_copy", None, iface_(T.XFORM_COPY_BTN), "secondary", has_any),
        ("xform_paste", None, iface_(T.XFORM_PASTE_BTN), "secondary", has_any and state.has_xform_clip),
        ("xform_hold", None, iface_(T.XFORM_HOLD_BTN), "secondary", has_any),
    ], align="left", height=25)
    b.gap(5)
    b.paragraph(iface_(T.OFFSET_REPATH_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
    b.gap(2)
    card._choice(b, "offset_space", T.OFFSET_SPACE_CHOICES, card.offset_space)
    b.gap(3)
    b.buttons([
        ("global_offset_current", None, iface_(T.OFFSET_APPLY_BTN), "secondary", has_any),
        ("repath_extract", None, iface_(T.REPATH_EXTRACT_BTN), "secondary", has_any),
        ("repath_apply", None, iface_(T.REPATH_APPLY_BTN), "secondary", has_any and state.has_repath_curve),
    ], align="left", height=25)
    b.gap(3)
    b.buttons([
        ("mirror_anim", None, iface_(T.MIRROR_CLIP_BTN), "secondary", state.has_rig),
        ("mirror_anim_half", None, iface_(T.MIRROR_CYCLE_BTN), "secondary", state.has_rig),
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
        b.paragraph(iface_(T.PAGE_STATUS, page=page + 1, pages=pages), 11.5, kit.MUTED, leading=1.2)
