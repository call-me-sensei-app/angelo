# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animator Tactile Pack corner card (``card_host``): Puppet Pose, IK/FK Range Bake, Space Switch, Masks, Trails & Picker.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL).
"""

from . import animator_pack_card_sections as sections, card_fold, card_keep_clear as keep, card_kit as kit
from .animator_pack_card_text import (  # noqa: F401
    ADD_IK_BTN, ANTIPOP_BTN, ANTIPOP_CHECK_BTN, ANTIPOP_CONTACT_CHOICES, ANTIPOP_CONTACT_LABEL,
    ANTIPOP_JUMP_NEXT_BTN, ANTIPOP_JUMP_PREV_BTN, ANTIPOP_JUMP_WORST_BTN, ANTIPOP_LEG_BOTH, ANTIPOP_LEG_CHOICES,
    ANTIPOP_LEG_LEFT, ANTIPOP_LEG_RIGHT, ANTIPOP_LEGS_LABEL, ANTIPOP_MODE_CHOICES, ANTIPOP_MODE_LABEL,
    ANTIPOP_MORE_SECTION, ANTIPOP_PIN_AUTO, ANTIPOP_PIN_FREE, ANTIPOP_PIN_LABEL, ANTIPOP_PIN_LOCK,
    ANTIPOP_PRESET_BALANCED, ANTIPOP_PRESET_CRISP, ANTIPOP_PRESET_SOFT, ANTIPOP_SECTION,
    ANTIPOP_THRESHOLD_CHOICES, ANTIPOP_THRESHOLD_LABEL, APPLY_EASE_BTN, APPLY_MASK_BTN, BAKE_FK_BTN, BAKE_IK_BTN,
    BUILD_PICKER_BTN, CHIP_ARMS_MODE, CHIP_BONE, CHIP_DONE, CHIP_LEGS_MODE, CHIP_NEED_CAMERA, CHIP_NEED_PARENT,
    CHIP_NEED_TARGET, CHIP_OVERLAY_ON, CHIP_PREVIEW, CHIP_RIG, CHIP_TARGET, CHIP_WARN, CLEAR_OVERLAY_BTN, DONE,
    EASE_CARD_CHOICES, EASE_LOCK_SHAPE_TOGGLE, EASE_PER_SEGMENT_TOGGLE, EDIT_TRAIL_BTN, ERROR_KIND,
    EVEN_SPEED_BTN, FACE_BANK_CHOICES, FACE_BANK_LABEL, FACE_FORWARD_CHOICES, FACE_FORWARD_LABEL,
    FACE_FULL_3D_TOGGLE, FACE_TRAVEL_BTN, FACE_TRAVEL_SECTION_LABEL, FRAME_RANGE_LABEL, GHOST_BTN,
    GHOST_MODE_CHOICES, GHOST_MODE_LABEL, GHOST_RANGE_TOGGLE, GHOST_SPEED_COLOR_TOGGLE, GHOST_STEP_CHOICES,
    GHOST_STEP_LABEL, HIDE_IK_BTN, HIDE_INACTIVE_TOGGLE, IK_FK_SECTION, IK_LIMB_CHOICES, IK_LIMB_LABEL,
    IK_STEP_CHOICES, IK_STEP_LABEL, INFO_KIND, KIND, LIVE_HAND_BTN, LIVE_PUPPET_BTN, MASK_CHOICES, MASK_COL_ALL,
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
        "check_knee_pop", "soften_knee_pop",
        "antipop_jump_worst", "antipop_jump_prev", "antipop_jump_next",
        "show_trail", "edit_trail_knots", "capture_ghosts", "toggle_live_trail", "toggle_speed_labels",
        "apply_ease_preset", "apply_even_speed", "apply_face_travel", "restore_face_travel",
        "clear_overlay", "build_picker", "pick_bone",
        "live_puppet", "live_hand_feel", "tween_slider", "plant_feet", "mirror_pose",
        "scrub_slider", "toggle_sliders_bar",
        "temp_pivot_create", "temp_pivot_bake",
        "xform_copy", "xform_paste", "xform_hold",
        "global_offset_current", "repath_extract", "repath_apply",
        "mirror_anim", "mirror_anim_half",
        "selset_save", "selset_auto", "selset_select", "selset_key", "selset_reset",
    })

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
        self.frame_range = "ACTION_RANGE"
        self.ik_limb = "AUTO"
        self.ik_step = "1"
        self.hide_inactive_ik = True
        self.antipop_threshold = "0.955"
        self.antipop_legs = "BOTH"
        self.antipop_mode = "AUTO"
        self.antipop_contact = "AUTO"
        self.antipop_pin = "AUTO"
        self.antipop_open = False
        self.antipop_more_open = False
        self.antipop_diag = None   # (cache_key, worst_frame, incident_frames, notice_kind, summary_text)
        self._ik_seeded = False
        self._puppet_open = None
        self.ik_fk_open = False
        self.space_mask_open = False
        self.trail_open = False
        self.pro_tools_open = False
        self.picker_open = False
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

    def _antipop_cache_key(self, armature_name):
        return (armature_name, self.frame_range, self.antipop_legs, self.antipop_threshold)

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

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self._sync_ik_defaults(state)
        return (
            state.armature_name, state.active_bone, state.parent_bone, state.target_object,
            state.mesh_name, state.active_object_name, state.action_range_text, state.scene_range_text, state.around_range_text,
            state.picker_bones, state.picker_layout, state.action_layers,
            state.bone_collections, state.overlay_active, state.keep_clear,
            state.ik_limb_states, state.ik_controls_visible, state.has_existing_leg_ik,
            state.has_camera, state.has_temp_pivot, state.has_repath_curve,
            state.has_xform_clip, state.has_face_travel_backup, state.live_trail, state.speed_labels_on, state.selection_sets,
            self.space_type, self.mask_preset, self.mask_layer, self.mask_collection,
            self.ghost_step, self.ghost_mode, self.ghost_use_range, self.ghost_speed_color,
            self.ease_preset, self.ease_lock_shape, self.ease_per_segment,
            self.face_forward_axis, self.face_full_3d, self.face_bank_strength, self.trail_tab,
            self.trail_space, self.slider_mode, self.offset_space, self.active_selset,
            self.frame_range, self.ik_limb, self.ik_step, self.hide_inactive_ik,
            self.antipop_threshold, self.antipop_legs, self.antipop_mode,
            self.antipop_contact, self.antipop_pin, self.antipop_open, self.antipop_more_open, self.antipop_diag,
            self.puppet_open, self.ik_fk_open, self.space_mask_open,
            self.trail_open, self.pro_tools_open, self.picker_open, self.picker_page, self.open_choice,
            self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self.region_h = region_h
        self._sync_ik_defaults(state)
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
            self.antipop_open, self.open_choice = not self.antipop_open, None
        elif action == "toggle_antipop_more":
            self.antipop_more_open, self.open_choice = not self.antipop_more_open, None
        elif action == "toggle_ik_fk":
            self.ik_fk_open, self.open_choice = not self.ik_fk_open, None
        elif action == "toggle_space_mask":
            self.space_mask_open, self.open_choice = not self.space_mask_open, None
        elif action == "toggle_trail":
            self.trail_open, self.open_choice = not self.trail_open, None
        elif action == "toggle_pro_tools":
            self.pro_tools_open, self.open_choice = not self.pro_tools_open, None
        elif action == "toggle_picker":
            self.picker_open, self.open_choice = not self.picker_open, None
        elif action == "toggle_puppet":
            self._puppet_open, self.open_choice = not self.puppet_open, None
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
        elif action == "antipop_legs" and value in ("BOTH", "LEFT", "RIGHT"):
            self.antipop_legs, self.open_choice = value, None
            self.antipop_diag = None
        elif action == "antipop_mode" and value in ("AUTO", "PELVIS_3D", "SOFT_IK_EFFECTOR"):
            self.antipop_mode, self.open_choice = value, None
        elif action == "antipop_contact" and value in ("AUTO", "GROUNDED", "ALL_FRAMES"):
            self.antipop_contact, self.open_choice = value, None
        elif action == "antipop_pin" and value in ("AUTO", "PIN", "FREE"):
            self.antipop_pin, self.open_choice = value, None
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
        elif action == "trail_tab" and value in ("TRAIL", "GHOSTS", "TIMING"):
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
                    "space_type": self.space_type,
                    "mask_preset": self.mask_preset,
                    "mask_layer": self.mask_layer,
                    "mask_collection": self.mask_collection,
                    "ghost_step": int(self.ghost_step),
                    "ghost_mode": self.ghost_mode,
                    "ghost_use_range": bool(self.ghost_use_range),
                    "ghost_speed_color": bool(self.ghost_speed_color),
                    "ease_preset": self.ease_preset,
                    "ease_lock_shape": bool(self.ease_lock_shape),
                    "ease_per_segment": bool(self.ease_per_segment),
                    "face_forward_axis": self.face_forward_axis,
                    "face_full_3d": bool(self.face_full_3d),
                    "face_bank_strength": float(self.face_bank_strength),
                    "trail_space": self.trail_space,
                    "slider_mode": self.slider_mode,
                    "offset_space": self.offset_space,
                    "frame_range": self.frame_range,
                    "ik_limb": self.ik_limb,
                    "ik_step": int(self.ik_step),
                    "hide_inactive_ik": bool(self.hide_inactive_ik),
                    "antipop_threshold": float(self.antipop_threshold),
                    "antipop_legs": self.antipop_legs,
                    "antipop_mode": self.antipop_mode,
                    "antipop_contact": self.antipop_contact,
                    "antipop_pin": self.antipop_pin,
                },
                host,
            )
            if ok:
                self.status = (kind, title, body) if title else None
                self.error = ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
