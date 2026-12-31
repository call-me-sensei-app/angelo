# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animator Tactile Pack corner card (``card_host``): Puppet Pose, IK/FK Range Bake, Space Switch, Masks, Trails & Picker.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL).
"""

from . import animator_pack_card_sections as sections, card_fold, card_keep_clear as keep, card_kit as kit
from .studios.body_jiggle import card_section as jiggle_section
from .studios.mocap_studio import card_section as mocap_vid_sec
from .studios.parametric_character import card_section as param_sec
from .studios.procedural_motion import card_section as proc_motion_sec
from .animator_pack_card_text import (  # noqa: F401
    ADD_IK_BTN, ANTIPOP_BTN, ANTIPOP_BTN_ARMS, ANTIPOP_BTN_LIMBS, ANTIPOP_CHECK_ARMS_BTN, ANTIPOP_CHECK_BTN,
    ANTIPOP_CHECK_LIMBS_BTN, ANTIPOP_CONTACT_CHOICES, ANTIPOP_CONTACT_LABEL, ANTIPOP_HUD_OFF_BTN, ANTIPOP_HUD_ON_BTN,
    ANTIPOP_JUMP_NEXT_BTN, ANTIPOP_JUMP_PREV_BTN, ANTIPOP_JUMP_WORST_BTN, ANTIPOP_LEG_BOTH, ANTIPOP_LEG_CHOICES,
    ANTIPOP_LEG_LEFT, ANTIPOP_LEG_RIGHT, ANTIPOP_LEGS_LABEL, ANTIPOP_LIMB_SCOPE_CHOICES, ANTIPOP_LIVE_SOFT_MIX_BTN,
    ANTIPOP_LIVE_SOFT_OFF_BTN, ANTIPOP_LIVE_SOFT_ON_BTN, ANTIPOP_LIVE_SOFT_REMOVE_BTN, ANTIPOP_MODE_CHOICES,
    ANTIPOP_MODE_LABEL, ANTIPOP_MORE_SECTION, ANTIPOP_PIN_AUTO, ANTIPOP_PIN_FREE, ANTIPOP_PIN_LABEL, ANTIPOP_PIN_LOCK,
    ANTIPOP_PRESET_BALANCED, ANTIPOP_PRESET_CRISP, ANTIPOP_PRESET_SOFT, ANTIPOP_PRESET_SUBTLE, ANTIPOP_SECTION,
    ANTIPOP_STRENGTH_LABEL, ANTIPOP_THRESHOLD_CHOICES, ANTIPOP_THRESHOLD_LABEL, APPLY_EASE_BTN, APPLY_MASK_BTN,
    BAKE_FK_BTN, BAKE_IK_BTN, BUILD_PICKER_BTN, CHIP_ARMS_MODE, CHIP_BONE, CHIP_DONE, CHIP_HUD, CHIP_LEGS_MODE,
    CHIP_NEED_CAMERA, CHIP_NEED_PARENT, CHIP_NEED_TARGET, CHIP_OVERLAY_ON, CHIP_PIVOT, CHIP_PREVIEW, CHIP_RIG,
    CHIP_SOFT_IK, CHIP_TARGET, CHIP_WARN, CLEAR_OVERLAY_BTN, DONE,
    EASE_CARD_CHOICES, EASE_LOCK_SHAPE_TOGGLE, EASE_PER_SEGMENT_TOGGLE, EDIT_TRAIL_BTN, ERROR_KIND,
    EVEN_SPEED_BTN, FACE_BANK_CHOICES, FACE_BANK_LABEL, FACE_FORWARD_CHOICES, FACE_FORWARD_LABEL,
    FACE_FULL_3D_TOGGLE, FACE_TRAVEL_BTN, FACE_TRAVEL_SECTION_LABEL, FRAME_RANGE_LABEL, GHOST_BTN,
    GHOST_MODE_CHOICES, GHOST_MODE_LABEL, GHOST_RANGE_TOGGLE, GHOST_SPEED_COLOR_TOGGLE, GHOST_STEP_CHOICES,
    GHOST_STEP_LABEL, HIDE_IK_BTN, HIDE_INACTIVE_TOGGLE, IK_FK_SECTION, IK_LIMB_CHOICES, IK_LIMB_LABEL,
    IK_STEP_CHOICES, IK_STEP_LABEL, INFO_KIND, JIGGLE_NONE_LABEL, KIND, LIVE_HAND_BTN, LIVE_PUPPET_BTN, MASK_CHOICES, MASK_COL_ALL,
    MASK_COLLECTION_LABEL, MASK_LABEL, MASK_LAYER_AUTO, MASK_LAYER_LABEL, MIRROR_CLIP_BTN, MIRROR_CYCLE_BTN,
    MIRROR_POSE_BTN, NO_RIG_HINT, OFFSET_APPLY_BTN, OFFSET_REPATH_LABEL, OFFSET_SPACE_CHOICES, OFFSET_SPACE_LABEL,
    PAGE_NEXT_BTN, PAGE_PREV_BTN, PAGE_STATUS, PATH_TIMING_LABEL, PICKER_GRP_ARMS, PICKER_GRP_HEAD_TORSO,
    PICKER_GRP_LEGS, PICKER_GRP_OTHER, PICKER_PAGE_SIZE, PICKER_ROWS_PER_PAGE, PICKER_SECTION, PIVOT_BAKE_BTN,
    PIVOT_CREATE_BTN, PIVOT_XFORM_LABEL, PLANT_FEET_BTN, PRO_TOOLS_SECTION, PUPPET_SECTION, RANGE_ACTION_BTN,
    RANGE_AROUND_BTN, RANGE_SCENE_BTN, REPATH_APPLY_BTN, REPATH_EXTRACT_BTN, RESTORE_TRAVEL_BTN, SCRUB_SLIDER_BTN,
    SELSET_AUTO_BTN, SELSET_KEY_BTN, SELSET_RESET_BTN, SELSET_SAVE_BTN, SELSETS_LABEL, SHOW_IK_BTN,
    SLIDER_CARD_CHOICES, SLIDER_MODE_LABEL, SNAP_FK_BTN, SNAP_IK_BTN, SPACE_CHOICES, SPACE_LABEL,
    SPACE_MASK_SECTION, SUCCESS_KIND, SWITCH_BTN, Snapshot, TITLE, TOGGLE_BAR_BTN, TRAIL_BTN, TRAIL_LIVE_TOGGLE,
    TRAIL_SCOPE_FMT, TRAIL_SECTION, TRAIL_SPACE_CHOICES, TRAIL_SPACE_LABEL, TRAIL_SPEED_LABELS_TOGGLE,
    TRAIL_TAB_GHOSTS, TRAIL_TAB_TIMING, TRAIL_TAB_TRAIL, TWEEN_SLIDER_BTN, WARN_KIND, WIDTH, XFORM_COPY_BTN,
    XFORM_HOLD_BTN, XFORM_PASTE_BTN, _spatial_picker_rows,
)
from .ui_text import iface_, is_rtl, join, language

SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


class AnimatorPackCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "space_switch", "apply_mask", "add_ik", "add_arm_ik",
        "snap_ik", "snap_fk", "bake_ik", "bake_fk", "toggle_ik_vis",
        "check_knee_pop", "soften_knee_pop", "live_soft_ik_toggle", "live_soft_ik_remove", "live_soft_ik_strength",
        "limb_hud_toggle",
        "antipop_jump_worst", "antipop_jump_prev", "antipop_jump_next",
        "show_trail", "edit_trail_knots", "smooth_3d_arc", "even_3d_arc", "capture_ghosts", "toggle_live_trail", "toggle_speed_labels",
        "apply_ease_preset", "apply_even_speed", "apply_face_travel", "restore_face_travel",
        "clear_overlay", "build_picker", "pick_bone",
        "live_puppet", "live_hand_feel", "tween_slider", "plant_feet", "mirror_pose",
        "scrub_slider", "toggle_sliders_bar",
        "temp_pivot_create", "temp_pivot_bake",
        "pivot_bank_modal", "pivot_bank_presets", "pivot_bank_add", "pivot_bank_select",
        "pivot_session_start", "pivot_session_add", "pivot_session_relocate", "pivot_session_bake", "pivot_session_cancel",
        "xform_copy", "xform_paste", "xform_hold",
        "global_offset_current", "repath_extract", "repath_apply",
        "mirror_anim", "mirror_anim_half",
        "selset_save", "selset_auto", "selset_select", "selset_key", "selset_reset",
        "pose_save", "clip_save", "pose_blend_apply", "pose_mirror_blend",
        "starter_pose_apply", "starter_pose_mirror", "starter_pose_random",
        "com_hud", "secondary_overlap",
        "rig_blueprint_build", "rig_ref_layer_add", "rig_blueprint_rebuild",
        "shot_sculpt_quick", "sticky_pin_quick", "delta_mush_apply",
        "skin_layers_compile", "zm_cache_build", "zm_cache_clear",
        "cage_stream_toggle", "seq_shot_add", "seq_sync_vse",
        "mocap_live_start", "mocap_live_stop", "mocap_calibrate", "mocap_rec_start", "mocap_rec_stop",
        "mocap_vid_download", "mocap_vid_capture", "mocap_vid_cancel",
        "mocap_grant_approve", "mocap_grant_dismiss",
        "mocap_check", "mocap_clean_fix", "mocap_clean_face", "mocap_face_toggle_raw", "mocap_face_revert",
        "mocap_pin_contacts", "mocap_balance",
        "mocap_make_loop", "mocap_mirror_take", "mocap_offset_layer", "mocap_bake_offset",
        "mech_detect", "mech_rig_vehicle", "mech_gear_train", "mech_piston", "mech_cable",
        "ref_deck_toggle", "ref_deck_add", "ref_deck_sheet", "ref_deck_grid",
        "ref_deck_board_select", "ref_deck_board_add", "ref_deck_opacity",
        "ref_deck_sync_here", "ref_deck_speed_toggle", "ref_deck_flip_h", "ref_deck_flip_v", "ref_deck_grayscale",
        "ref_deck_guide_cycle", "ref_deck_clear_frame", "ref_deck_clear_draw", "ref_deck_reset_ab", "ref_deck_remove",
        "jiggle_setup", "jiggle_update", "jiggle_test_bounce", "jiggle_adjust_regions", "jiggle_remove", "jiggle_export",
    }) | proc_motion_sec.PM_CARD_ACTIONS | param_sec.ANIMATOR_SEC_CHAIN_ACTIONS

    def __init__(self, source):
        self.source = source
        self.space_type = "WORLD"
        self.mask_preset = "UPPER_BODY"
        self.mask_layer = ""
        self.mask_collection = ""
        self.ghost_step = "4"
        self.ghost_mode = "WIREFRAME"
        self.ghost_use_range = False
        self.ghost_speed_color = True
        self.ease_preset = "CUBIC_IN_OUT"
        self.ease_lock_shape = False
        self.ease_per_segment = True
        self.face_forward_axis = "+Y"
        self.face_full_3d = False
        self.face_bank_strength = "0.0"
        self.trail_tab = "TRAIL"
        self.ref_deck_grid = "2X2"
        self.frame_range = "ACTION_RANGE"
        self.ik_limb = "AUTO"
        self.ik_step = "1"
        self.hide_inactive_ik = True
        self.antipop_threshold = "0.955"
        self.antipop_legs = "BOTH"
        self.antipop_limb_scope = "LEGS"
        self.antipop_jitter = "0.0"
        self.antipop_mode = "AUTO"
        self.antipop_contact = "AUTO"
        self.antipop_pin = "AUTO"
        self.antipop_output = "BASE"
        self.antipop_key_mode = "DENSE"
        self.antipop_live_strength = "1.0"
        self.pivot_source = "CURSOR"
        self.pivot_base_motion = "HOLD"
        self.pivot_output = "BASE"
        self.pivot_key_mode = "DENSE"
        self.bank_pivot_page = 0
        self.ref_deck_board_page = 0
        self.antipop_open = False
        self.antipop_more_open = False
        self.antipop_diag = None   # (cache_key, worst_frame, incident_frames, notice_kind, summary_text)
        self._ik_seeded = False
        self._puppet_open = None
        self.ik_fk_open = False
        self.space_mask_open = False
        self.trail_open = False
        self.pro_tools_open = False
        self.pose_lib_open = False
        self.pose_lib_tab = "POSE"
        self.rig_preset = "HUMANOID_FACE_CURVES"
        self.mocap_open = False
        self.mocap_tab = "PERFORM"
        self.mocap_protocol = "VMC"
        self.mocap_face_preset = "ADAPTIVE"
        self.mocap_face_strength = "1.0"
        mocap_vid_sec.init_video_state(self)
        proc_motion_sec.init_pm_state(self)
        param_sec.init_animator_sec_state(self)
        self.jiggle_open = False
        self.jiggle_more_open = False
        self.jiggle_breast = True
        self.jiggle_glute = True
        self.jiggle_preset = "NATURAL"
        self.jiggle_support = "NONE"
        self.jiggle_amount = "1.0"
        self.jiggle_mode = "MESH"
        self.jiggle_loop = False
        self.jiggle_asym = True
        self.jiggle_cloth_fabric = "SILK_CHIFFON"
        self.jiggle_fabric_zone_mode = "UNIFORM"
        self._jiggle_sync_key = None
        self._jiggle_regions_dirty = False
        self.picker_open = False
        self.pose_entry = ""
        self.pose_blend = "0.5"
        self.starter_pose_cat = "STANDING"
        self.starter_pose_id = "contrapposto_classic"
        self._starter_rand_n = 1
        self.trail_space = "WORLD"
        self.slider_mode = "TWEEN"
        self.offset_space = "WORLD"
        self.active_selset = ""
        self.picker_page = 0
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    _PRIMARY_SECTIONS = (
        "antipop_open", "ik_fk_open", "space_mask_open", "trail_open",
        "pro_tools_open", "pose_lib_open", "mocap_open", "picker_open",
    )

    def _open_primary(self, target_attr):
        """Mutually exclusive primary disclosure opener keeping card height strictly inside 760/860/820 px caps."""
        self._puppet_open = (target_attr == "_puppet_open")
        for attr in self._PRIMARY_SECTIONS:
            setattr(self, attr, attr == target_attr)

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "").strip().upper()
        if tok in ("ANTIPOP", "SOFT_IK", "LIVE_SOFT_IK", "LIMB_HUD"):
            self._open_primary("antipop_open")
        elif tok in ("PIVOT_BANK", "MULTI_PIVOT", "PRO_TOOLS"):
            self._open_primary("pro_tools_open")
        elif tok in ("TRAILS", "MOTION_PATHS"):
            self._open_primary("trail_open")
            self.trail_tab = "TRAIL"
        elif tok in ("REF_DECK", "MOTION_REF_DECK"):
            self._open_primary("trail_open")
            self.trail_tab = "REF_DECK"
        elif tok == "POSE_LIBRARY":
            self._open_primary("pose_lib_open")
            self.pose_lib_tab = "POSE"
        elif tok in ("RIG_SCULPT", "RIG_ANIM_STUDIO", "MODULAR_RIG"):
            self._open_primary("pose_lib_open")
            self.pose_lib_tab = "RIG_SCULPT"
        elif tok in ("SECONDARY_CHAINS", "SKIRT_BONES", "SPRING_CHAINS"):
            self._open_primary("pose_lib_open")
            self.pose_lib_tab = "RIG_SCULPT"
            self.sec_chains_open = True
        elif tok in ("MOCAP", "PERFORM", "VIDEO", "VIDEO_CAPTURE", "CLEAN", "LOOPS", "MECH", "VEHICLE", "VEHICLE_MECH_RIG"):
            self._open_primary("mocap_open")
            self.mocap_tab = (
                "MECH" if tok in ("MECH", "VEHICLE", "VEHICLE_MECH_RIG")
                else ("VIDEO" if tok in ("VIDEO", "VIDEO_CAPTURE")
                      else ("CLEAN" if tok == "CLEAN" else ("LOOPS" if tok == "LOOPS" else "PERFORM")))
            )
        elif tok in ("JIGGLE", "BODY_JIGGLE"):
            self._open_primary("pose_lib_open")
            self.pose_lib_tab = "JIGGLE"
            self.jiggle_open = True
        elif tok in ("PROCEDURAL_MOTION", "PROC_MOTION", "TRAVERSAL", "GAIT"):
            self._open_primary("pose_lib_open")
            self.pose_lib_tab = "PROC_MOTION"
            self.pm_open = True
        self.open_choice = None
        self._version += 1

    def reveal_control(self, action, value=None):
        """Unfold card and reveal the section owning ``action`` for Coach spotlighting."""
        if self.fold.folded:
            self.fold.folded = False
            SESSION["collapsed"] = False
        act = str(action or "")
        if act in proc_motion_sec.PM_CARD_ACTIONS or act.startswith("pm_") or act == "toggle_proc_motion":
            self._open_primary("pose_lib_open")
            self.pose_lib_tab = "PROC_MOTION"
            self.pm_open = True
        elif act in param_sec.ANIMATOR_SEC_CHAIN_ACTIONS or act.startswith("sec_chain") or act == "toggle_sec_chains":
            self._open_primary("pose_lib_open")
            self.pose_lib_tab = "RIG_SCULPT"
            self.sec_chains_open = True
        elif act.startswith(("antipop_", "live_soft_ik", "limb_hud")) or act in ("check_knee_pop", "soften_knee_pop", "toggle_antipop"):
            self._open_primary("antipop_open")
        elif act.startswith(("pivot_bank", "pivot_session", "temp_pivot")) or act == "toggle_pro_tools":
            self._open_primary("pro_tools_open")
        elif act.startswith("ref_deck"):
            self._open_primary("trail_open")
            self.trail_tab = "REF_DECK"
        self.open_choice = None
        self._version += 1
        return True

    def _antipop_cache_key(self, armature_name):
        return (armature_name, self.frame_range, self.antipop_legs, self.antipop_limb_scope, self.antipop_threshold)

    def set_antipop_diag(self, armature_name, worst_frame, incident_frames, notice_kind, summary_text):
        self.antipop_diag = (
            self._antipop_cache_key(armature_name),
            worst_frame,
            tuple(int(f) for f in (incident_frames or ())),
            notice_kind,
            str(summary_text or ""),
        )

    def clear_antipop_diag(self):
        self.antipop_diag = None

    @property
    def puppet_open(self):
        if self._puppet_open is not None:
            return self._puppet_open
        return bool(self.source.snapshot().has_rig)

    @puppet_open.setter
    def puppet_open(self, value):
        self._puppet_open = bool(value)

    def _sync_ik_defaults(self, state):
        if not self._ik_seeded and state.has_rig:
            if state.has_existing_leg_ik:
                self.ik_limb = "ARMS"
            self._ik_seeded = True

    def _sync_jiggle_defaults(self, state):
        key = (state.armature_name, bool(state.jiggle_configured), state.jiggle_state_sig)
        if key == self._jiggle_sync_key:
            return
        self._jiggle_sync_key = key
        self._jiggle_regions_dirty = False
        if state.jiggle_configured:
            if state.jiggle_mode in ("MESH", "BONE", "COUPLED_IPC"):
                self.jiggle_mode = state.jiggle_mode
            if state.jiggle_preset in ("FIRM", "NATURAL", "SOFT", "STYLIZED"):
                self.jiggle_preset = state.jiggle_preset
            if state.jiggle_support in ("NONE", "LIGHT", "FITTED", "TIGHT"):
                self.jiggle_support = state.jiggle_support
            if state.jiggle_amount in ("0.35", "0.70", "1.0", "1.4"):
                self.jiggle_amount = state.jiggle_amount
            self.jiggle_breast = bool(state.jiggle_breast)
            self.jiggle_glute = bool(state.jiggle_glute)
            self.jiggle_loop = bool(state.jiggle_loop)
            self.jiggle_asym = bool(state.jiggle_asym)
            if state.jiggle_cloth_fabric in ("SILK_CHIFFON", "MEASURED_JERSEY", "COTTON_POPLIN", "HEAVY_DENIM"):
                self.jiggle_cloth_fabric = state.jiggle_cloth_fabric
            if state.jiggle_fabric_zone_mode in ("UNIFORM", "ANATOMICAL"):
                self.jiggle_fabric_zone_mode = state.jiggle_fabric_zone_mode

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    @property
    def animated(self):
        return bool(self._video_active)

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self._sync_ik_defaults(state)
        self._video_active = bool(state.video_job_id or state.video_setup_running)
        self._sync_jiggle_defaults(state)
        return (
            state.armature_name, state.active_bone, state.parent_bone, state.target_object,
            state.mesh_name, state.active_object_name, state.action_range_text, state.scene_range_text, state.around_range_text,
            state.picker_bones, state.picker_layout, state.action_layers,
            state.bone_collections, state.overlay_active, state.keep_clear,
            state.ik_limb_states, state.ik_controls_visible, state.has_existing_leg_ik,
            state.has_camera, state.has_temp_pivot, state.has_repath_curve,
            state.has_xform_clip, state.has_face_travel_backup, state.live_trail, state.speed_labels_on, state.selection_sets,
            state.pose_entries, state.pivot_session_count, state.live_soft_ik_on, state.limb_hud_on,
            state.bank_pivots, state.active_bank_pivot, state.ref_deck_clip_count, state.ref_deck_open,
            state.ref_deck_active_board_id, state.ref_deck_boards, state.ref_deck_grid, state.ref_deck_opacity, state.ref_deck_selected_clip,
            mocap_vid_sec.video_version_key(self, state),
            state.jiggle_configured, state.jiggle_mode, state.jiggle_anim_changed,
            state.jiggle_needs_check, state.jiggle_enabled_count, state.jiggle_state_sig,
            self.space_type, self.mask_preset, self.mask_layer, self.mask_collection,
            self.ghost_step, self.ghost_mode, self.ghost_use_range, self.ghost_speed_color,
            self.ease_preset, self.ease_lock_shape, self.ease_per_segment,
            self.face_forward_axis, self.face_full_3d, self.face_bank_strength, self.trail_tab, self.ref_deck_grid,
            self.trail_space, self.slider_mode, self.offset_space, self.active_selset,
            self.frame_range, self.ik_limb, self.ik_step, self.hide_inactive_ik,
            self.antipop_threshold, self.antipop_legs, self.antipop_limb_scope, self.antipop_jitter, self.antipop_mode,
            self.antipop_contact, self.antipop_pin, self.antipop_output, self.antipop_key_mode,
            self.pivot_source, self.pivot_base_motion, self.pivot_output, self.pivot_key_mode,
            self.antipop_open, self.antipop_more_open, self.antipop_diag,
            self.puppet_open, self.ik_fk_open, self.space_mask_open,
            self.trail_open, self.pro_tools_open, self.pose_lib_open, self.pose_lib_tab, self.rig_preset,
            self.pose_entry, self.pose_blend, self.starter_pose_cat, self.starter_pose_id,
            self.jiggle_open, self.jiggle_more_open, self.jiggle_breast, self.jiggle_glute,
            self.jiggle_preset, self.jiggle_support, self.jiggle_amount, self.jiggle_mode,
            self.jiggle_loop, self.jiggle_asym, self.jiggle_cloth_fabric, self.jiggle_fabric_zone_mode,
            self.mocap_open, self.mocap_tab, self.mocap_protocol,
            proc_motion_sec.pm_version_tuple(self),
            param_sec.animator_sec_version_key(self),
            self.picker_open, self.picker_page, self.open_choice,
            self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self.region_h = region_h
        self._sync_ik_defaults(state)
        self._video_active = bool(state.video_job_id or state.video_setup_running)
        self._sync_jiggle_defaults(state)
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, state, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, state):
        parts = [iface_(TITLE)]
        if state.armature_name:
            parts.append(state.armature_name)
        b.heading(join(parts, card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _choice(self, b, key, choices, current, *, enabled=True):
        b.choice(
            key,
            [(k, iface_(lbl)) for k, lbl in choices],
            current,
            "choice_open",
            open=lambda k=key: not self.fold.folded and self.open_choice == k,
            enabled=enabled,
            close_action="choice_close",
        )

    def _can_switch_space(self, state):
        if not (state.has_rig and state.active_bone):
            return False
        if self.space_type == "OBJECT":
            return bool(state.target_object)
        if self.space_type == "BONE":
            return bool(state.parent_bone)
        if self.space_type == "CAMERA":
            return bool(state.has_camera or state.target_object)
        return True

    def _build_chips(self, b, state):
        sections.build_chips(self, b, state)

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, state)

        top = b.y
        b.icon("animator_pack", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=room, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(4)

        if not state.has_rig:
            b.notice(INFO_KIND, iface_(NO_RIG_HINT))
        else:
            sections.build_chips(self, b, state)
        b.gap(4)

        for builder_fn in (
            sections.build_puppet_and_range,
            sections.build_antipop_section,
            sections.build_ik_fk_section,
            sections.build_space_mask_section,
            sections.build_trail_section,
            sections.build_pro_tools_section,
            sections.build_pose_lib_section,
            sections.build_mocap_section,
        ):
            builder_fn(self, b, state)
            b.gap(4)
            b.rule()
            b.gap(4)
        sections.build_picker_section(self, b, state)

        b.gap(6)
        b.buttons([("done", None, iface_(DONE), "secondary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "toggle_antipop":
            if self.antipop_open:
                self.antipop_open = False
            else:
                self._open_primary("antipop_open")
            self.open_choice = None
        elif action == "toggle_antipop_more":
            self.antipop_more_open, self.open_choice = not self.antipop_more_open, None
        elif action == "toggle_ik_fk":
            if self.ik_fk_open:
                self.ik_fk_open = False
            else:
                self._open_primary("ik_fk_open")
            self.open_choice = None
        elif action == "toggle_space_mask":
            if self.space_mask_open:
                self.space_mask_open = False
            else:
                self._open_primary("space_mask_open")
            self.open_choice = None
        elif action == "toggle_trail":
            if self.trail_open:
                self.trail_open = False
            else:
                self._open_primary("trail_open")
            self.open_choice = None
        elif action == "toggle_pro_tools":
            if self.pro_tools_open:
                self.pro_tools_open = False
            else:
                self._open_primary("pro_tools_open")
            self.open_choice = None
        elif action == "toggle_pose_lib":
            if self.pose_lib_open:
                self.pose_lib_open = False
            else:
                self._open_primary("pose_lib_open")
            self.open_choice = None
        elif action == "pose_lib_tab" and value in ("POSE", "JIGGLE", "RIG_SCULPT", "PROC_MOTION"):
            self.pose_lib_tab, self.open_choice = value, None
            if value == "JIGGLE":
                self.jiggle_open = True
            elif value == "PROC_MOTION":
                self.pm_open = True
        elif action == "pose_subtab" and value in ("POSE_LIB", "RIG_SCULPT"):
            self.pose_lib_tab = "POSE" if value == "POSE_LIB" else "RIG_SCULPT"
            self.open_choice = None
        elif action == "rig_preset" and value in ("HUMANOID_FULL", "HUMANOID_FACE_CURVES", "QUADRUPED_MODULAR", "STYLIZED_CREATURE"):
            self.rig_preset, self.open_choice = value, None
        elif action == "toggle_mocap":
            if self.mocap_open:
                self.mocap_open = False
            else:
                self._open_primary("mocap_open")
            self.open_choice = None
        elif action == "toggle_jiggle":
            self.jiggle_open, self.open_choice = not self.jiggle_open, None
        elif action == "toggle_jiggle_more":
            self.jiggle_more_open, self.open_choice = not self.jiggle_more_open, None
        elif action == "jiggle_toggle_breast":
            self.jiggle_breast = not self.jiggle_breast
            self._jiggle_regions_dirty = True
        elif action == "jiggle_toggle_glute":
            self.jiggle_glute = not self.jiggle_glute
            self._jiggle_regions_dirty = True
        elif action == "jiggle_preset" and value in ("FIRM", "NATURAL", "SOFT", "STYLIZED"):
            self.jiggle_preset, self.open_choice = value, None
        elif action == "jiggle_support" and value in ("NONE", "LIGHT", "FITTED", "TIGHT"):
            self.jiggle_support, self.open_choice = value, None
        elif action == "jiggle_amount" and value in ("0.35", "0.70", "1.0", "1.4"):
            self.jiggle_amount, self.open_choice = value, None
        elif action == "jiggle_mode" and value in ("MESH", "BONE", "COUPLED_IPC"):
            self.jiggle_mode, self.open_choice = value, None
        elif action == "jiggle_cloth_fabric" and value in ("SILK_CHIFFON", "MEASURED_JERSEY", "COTTON_POPLIN", "HEAVY_DENIM"):
            self.jiggle_cloth_fabric, self.open_choice = value, None
        elif action == "jiggle_fabric_zone_mode" and value in ("UNIFORM", "ANATOMICAL"):
            self.jiggle_fabric_zone_mode, self.open_choice = value, None
        elif action == "jiggle_toggle_loop":
            self.jiggle_loop = not self.jiggle_loop
        elif action == "jiggle_toggle_asym":
            self.jiggle_asym = not self.jiggle_asym
        elif action == "mocap_tab" and value in ("PERFORM", "VIDEO", "CLEAN", "LOOPS", "MECH"):
            self.mocap_tab, self.open_choice = value, None
        elif action == "mocap_protocol":
            self.mocap_protocol, self.open_choice = str(value or "VMC"), None
        elif action == "mocap_face_preset" and value in ("LIGHT", "ADAPTIVE", "STRONG"):
            self.mocap_face_preset, self.open_choice = value, None
        elif action == "mocap_face_strength" and value in ("0.5", "0.8", "1.0"):
            self.mocap_face_strength, self.open_choice = value, None
        elif mocap_vid_sec.handle_video_action(self, action, value):
            pass
        elif proc_motion_sec.handle_pm_ui_action(self, action, value):
            pass
        elif param_sec.handle_animator_sec_ui_action(self, action, value):
            pass
        elif action == "pose_entry":
            self.pose_entry, self.open_choice = str(value or ""), None
        elif action == "starter_pose_cat":
            from .studios.pose_library.pose_bank_data import starter_pose_choices
            self.starter_pose_cat = str(value or "STANDING")
            opts = starter_pose_choices(self.starter_pose_cat)
            if opts and not any(k == self.starter_pose_id for k, _ in opts):
                self.starter_pose_id = opts[0][0]
            self.open_choice = None
        elif action == "starter_pose_id":
            self.starter_pose_id, self.open_choice = str(value or "contrapposto_classic"), None
        elif action == "pose_blend" and value in ("0.25", "0.5", "0.75", "1.0"):
            self.pose_blend, self.open_choice = value, None
        elif action == "toggle_picker":
            if self.picker_open:
                self.picker_open = False
            else:
                self._open_primary("picker_open")
            self.open_choice = None
        elif action == "toggle_puppet":
            if self.puppet_open:
                self._puppet_open = False
            else:
                self._open_primary("_puppet_open")
            self.open_choice = None
        elif action == "toggle_hide_inactive_ik":
            self.hide_inactive_ik = not self.hide_inactive_ik
        elif action == "frame_range" and value in ("AROUND_CURRENT", "SCENE_RANGE", "ACTION_RANGE"):
            self.frame_range, self.open_choice = value, None
            self.antipop_diag = None
        elif action == "ik_limb" and value in ("AUTO", "ARMS", "LEGS", "ALL"):
            self.ik_limb, self.open_choice = value, None
        elif action == "ik_step" and value in ("1", "2", "4"):
            self.ik_step, self.open_choice = value, None
        elif action == "antipop_threshold" and value in ("0.94", "0.955", "0.97", "0.985"):
            self.antipop_threshold, self.open_choice = value, None
            self.antipop_diag = None
            sync_fn = getattr(self.source, "sync_live_antipop", None)
            if callable(sync_fn):
                sync_fn(self.antipop_threshold, self.antipop_limb_scope, self.antipop_legs)
        elif action == "antipop_legs" and value in ("BOTH", "LEFT", "RIGHT"):
            self.antipop_legs, self.open_choice = value, None
            self.antipop_diag = None
        elif action == "antipop_limb_scope" and value in ("LEGS", "ARMS", "ALL"):
            self.antipop_limb_scope, self.open_choice = value, None
            self.antipop_diag = None
            sync_fn = getattr(self.source, "sync_live_antipop", None)
            if callable(sync_fn):
                sync_fn(self.antipop_threshold, self.antipop_limb_scope, self.antipop_legs)
        elif action == "antipop_limb_scope_cycle":
            _ord_sc = ("LEGS", "ARMS", "ALL")
            self.antipop_limb_scope = _ord_sc[(_ord_sc.index(self.antipop_limb_scope) + 1) % 3] if self.antipop_limb_scope in _ord_sc else "LEGS"
            self.antipop_diag = None
            sync_fn = getattr(self.source, "sync_live_antipop", None)
            if callable(sync_fn):
                sync_fn(self.antipop_threshold, self.antipop_limb_scope, self.antipop_legs)
        elif action == "bank_pivot_page_next":
            self.bank_pivot_page = int(self.bank_pivot_page) + 1
        elif action == "ref_deck_board_page_next":
            self.ref_deck_board_page = int(self.ref_deck_board_page) + 1
        elif action == "antipop_jitter" and value in ("0.0", "0.35", "0.7"):
            self.antipop_jitter, self.open_choice = value, None
        elif action == "antipop_jitter_cycle":
            _ord_j = ("0.0", "0.35", "0.7")
            self.antipop_jitter = _ord_j[(_ord_j.index(self.antipop_jitter) + 1) % 3] if self.antipop_jitter in _ord_j else "0.0"
        elif action == "antipop_mode" and value in ("AUTO", "PELVIS_3D", "SOFT_IK_EFFECTOR"):
            self.antipop_mode, self.open_choice = value, None
        elif action == "antipop_contact" and value in ("AUTO", "GROUNDED", "ALL_FRAMES"):
            self.antipop_contact, self.open_choice = value, None
        elif action == "antipop_contact_cycle":
            _ord_c = ("AUTO", "GROUNDED", "ALL_FRAMES")
            self.antipop_contact = _ord_c[(_ord_c.index(self.antipop_contact) + 1) % 3] if self.antipop_contact in _ord_c else "AUTO"
        elif action == "antipop_pin" and value in ("AUTO", "PIN", "FREE"):
            self.antipop_pin, self.open_choice = value, None
        elif action == "antipop_pin_cycle":
            _ord_p = ("AUTO", "PIN", "FREE")
            self.antipop_pin = _ord_p[(_ord_p.index(self.antipop_pin) + 1) % 3] if self.antipop_pin in _ord_p else "AUTO"
        elif action == "antipop_output" and value in ("BASE", "OFFSET_LAYER"):
            self.antipop_output, self.open_choice = value, None
        elif action == "antipop_output_toggle":
            self.antipop_output = "OFFSET_LAYER" if self.antipop_output == "BASE" else "BASE"
        elif action == "antipop_key_mode" and value in ("DENSE", "KEYFRAMES_ONLY", "CURRENT_FRAME"):
            self.antipop_key_mode, self.open_choice = value, None
        elif action == "pivot_source" and value in ("CURSOR", "BANK", "FLOOR", "TARGET"):
            self.pivot_source, self.open_choice = value, None
        elif action == "pivot_source_cycle":
            _ord = ("CURSOR", "FLOOR", "TARGET", "BANK")
            self.pivot_source = _ord[(_ord.index(self.pivot_source) + 1) % len(_ord)] if self.pivot_source in _ord else "CURSOR"
        elif action == "pivot_base_motion" and value in ("HOLD", "PLAY"):
            self.pivot_base_motion, self.open_choice = value, None
        elif action == "pivot_base_toggle":
            self.pivot_base_motion = "PLAY" if self.pivot_base_motion == "HOLD" else "HOLD"
        elif action == "pivot_output" and value in ("BASE", "OFFSET_LAYER"):
            self.pivot_output, self.open_choice = value, None
        elif action == "pivot_output_toggle":
            self.pivot_output = "OFFSET_LAYER" if self.pivot_output == "BASE" else "BASE"
        elif action == "pivot_key_mode_toggle":
            self.pivot_key_mode = "SPARSE_FIT" if self.pivot_key_mode == "DENSE" else "DENSE"
        elif action == "picker_prev":
            self.picker_page = max(0, self.picker_page - 1)
        elif action == "picker_next":
            self.picker_page += 1
        elif action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            if value is None or self.open_choice == value:
                self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "space_type":
            self.space_type, self.open_choice = value, None
        elif action == "mask_preset":
            self.mask_preset, self.open_choice = value, None
        elif action == "mask_layer":
            self.mask_layer, self.open_choice = value, None
        elif action == "mask_collection":
            self.mask_collection, self.open_choice = value, None
        elif action == "ghost_step":
            self.ghost_step, self.open_choice = value, None
        elif action == "ghost_mode" and value in ("WIREFRAME", "SILHOUETTE", "FACES", "POINTS", "BOTH"):
            self.ghost_mode, self.open_choice = value, None
        elif action == "toggle_ghost_range":
            self.ghost_use_range = not self.ghost_use_range
        elif action == "toggle_ghost_speed_color":
            self.ghost_speed_color = not self.ghost_speed_color
        elif action == "ease_preset":
            self.ease_preset, self.open_choice = value, None
            if str(value or "").upper() == "GRAVITY_ARC":
                self.ease_per_segment = False
        elif action == "toggle_ease_lock_shape":
            self.ease_lock_shape = not self.ease_lock_shape
        elif action == "toggle_ease_per_segment":
            self.ease_per_segment = not self.ease_per_segment
        elif action == "face_forward_axis" and value in ("+Y", "-Y", "+X", "-X", "+Z", "-Z"):
            self.face_forward_axis, self.open_choice = value, None
        elif action == "toggle_face_full_3d":
            self.face_full_3d = not self.face_full_3d
        elif action == "face_bank_strength":
            self.face_bank_strength, self.open_choice = value, None
        elif action == "trail_tab" and value in ("TRAIL", "GHOSTS", "TIMING", "REF_DECK"):
            self.trail_tab, self.open_choice = value, None
        elif action == "trail_space" and value in ("WORLD", "CAMERA"):
            self.trail_space, self.open_choice = value, None
        elif action == "slider_mode":
            self.slider_mode, self.open_choice = value, None
        elif action == "offset_space" and value in ("WORLD", "LOCAL", "CAMERA"):
            self.offset_space, self.open_choice = value, None
        elif action in self.scene_actions:
            if action == "selset_select" and value:
                self.active_selset = str(value)
            self.open_choice = None
            self.error = ""
            ok, kind, title, body = self.source.apply(
                action, value,
                {
                    "space_type": self.space_type, "mask_preset": self.mask_preset,
                    "mask_layer": self.mask_layer, "mask_collection": self.mask_collection,
                    "ghost_step": int(self.ghost_step), "ghost_mode": self.ghost_mode,
                    "ghost_use_range": bool(self.ghost_use_range), "ghost_speed_color": bool(self.ghost_speed_color),
                    "ease_preset": self.ease_preset, "ease_lock_shape": bool(self.ease_lock_shape),
                    "ease_per_segment": bool(self.ease_per_segment), "face_forward_axis": self.face_forward_axis,
                    "face_full_3d": bool(self.face_full_3d), "face_bank_strength": float(self.face_bank_strength),
                    "trail_space": self.trail_space, "slider_mode": self.slider_mode, "offset_space": self.offset_space,
                    "frame_range": self.frame_range, "ik_limb": self.ik_limb, "ik_step": int(self.ik_step),
                    "hide_inactive_ik": bool(self.hide_inactive_ik), "antipop_threshold": float(self.antipop_threshold),
                    "antipop_legs": self.antipop_legs, "antipop_limb_scope": self.antipop_limb_scope,
                    "antipop_jitter": float(self.antipop_jitter), "antipop_mode": self.antipop_mode,
                    "antipop_contact": self.antipop_contact, "antipop_pin": self.antipop_pin,
                    "antipop_output": self.antipop_output, "antipop_key_mode": self.antipop_key_mode,
                    "pivot_source": self.pivot_source, "pivot_base_motion": self.pivot_base_motion,
                    "pivot_output": self.pivot_output, "pivot_key_mode": self.pivot_key_mode, "pose_entry": self.pose_entry,
                    "pose_blend": float(self.pose_blend), "rig_preset": self.rig_preset,
                    "starter_pose_cat": self.starter_pose_cat, "starter_pose_id": self.starter_pose_id,
                    "starter_rand_seed": self._starter_rand_n,
                    "mocap_protocol": self.mocap_protocol,
                    "mocap_face_preset": self.mocap_face_preset,
                    "mocap_face_strength": float(self.mocap_face_strength),
                    "ref_deck_grid": str(value) if (action == "ref_deck_grid" and value in ("1X1", "2X1", "2X2", "3X3")) else self.ref_deck_grid,
                    **mocap_vid_sec.collect_video_params(self),
                    "jiggle_breast": bool(self.jiggle_breast), "jiggle_glute": bool(self.jiggle_glute),
                    "jiggle_regions_dirty": bool(self._jiggle_regions_dirty),
                    "jiggle_preset": self.jiggle_preset, "jiggle_support": self.jiggle_support,
                    "jiggle_amount": float(self.jiggle_amount), "jiggle_mode": self.jiggle_mode,
                    "jiggle_loop": bool(self.jiggle_loop), "jiggle_asym": bool(self.jiggle_asym),
                    "jiggle_cloth_fabric": self.jiggle_cloth_fabric,
                    "jiggle_fabric_zone_mode": self.jiggle_fabric_zone_mode,
                    **proc_motion_sec.pm_options(self),
                    **param_sec.animator_sec_options(self),
                },
                host,
            )
            if ok:
                if action == "starter_pose_random":
                    self._starter_rand_n += 1
                if action == "ref_deck_grid" and value in ("1X1", "2X1", "2X2", "3X3"):
                    self.ref_deck_grid = str(value)
                if action in ("jiggle_setup", "jiggle_update"):
                    self._jiggle_regions_dirty = False
                self.status = (kind, title, body) if title else None
                self.error = ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
