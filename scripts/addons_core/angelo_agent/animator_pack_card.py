# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animator Tactile Pack corner card (``card_host``): Space Switch, Bone Masks, Trails/Ghosts & 2D Rig Picker.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL).
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit
from .animator_pack_spec import classify_bone_region
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "animator_pack"
WIDTH = 430
PICKER_PAGE_SIZE = 9
PICKER_ROWS_PER_PAGE = 5

TITLE = n_("Animator Pack")
NO_RIG_HINT = n_("Select an armature (or animated mesh) for Live Puppet Pose, Tactile Hand Feel, Pose Tweener, Space Switch, Trails, Ghosts, and 2D Rig Picker.")
CHIP_RIG = n_("Rig: {rig}")
CHIP_BONE = n_("Bone: {bone}")
CHIP_TARGET = n_("Target: {name}")
CHIP_NEED_TARGET = n_("Select target object")
CHIP_NEED_PARENT = n_("Bone has no parent")
CHIP_OVERLAY_ON = n_("Overlay Active")
FRAME_RANGE_LABEL = n_("Frame Range")
RANGE_AROUND_BTN = n_("±24 Around Current")
RANGE_SCENE_BTN = n_("Scene Range")
SPACE_MASK_SECTION = n_("Space Switch & Action Layer Masks")
SPACE_LABEL = n_("Target Space")
SWITCH_BTN = n_("Zero-Pop Space Switch")
MASK_LABEL = n_("Action Layer Bone Mask")
MASK_LAYER_LABEL = n_("Target Action Layer")
MASK_COLLECTION_LABEL = n_("Bone Collection Filter")
MASK_LAYER_AUTO = n_("Auto (Top Override Layer)")
MASK_COL_ALL = n_("Preset Only (All Collections)")
APPLY_MASK_BTN = n_("Apply Bone Mask")
TRAIL_SECTION = n_("3D Motion Trail & Mesh Ghosting")
GHOST_STEP_LABEL = n_("Ghost Frame Step")
TRAIL_BTN = n_("Show Motion Trail")
EDIT_TRAIL_BTN = n_("Edit Trail Knots")
GHOST_BTN = n_("Capture Mesh Ghosts")
CLEAR_OVERLAY_BTN = n_("Clear Overlay")
PICKER_SECTION = n_("2D Rig Picker")
BUILD_PICKER_BTN = n_("Auto-Build 2D Picker")
PICKER_GRP_HEAD_TORSO = n_("Head / Torso")
PICKER_GRP_ARMS = n_("Right Arm / Left Arm")
PICKER_GRP_LEGS = n_("Right Leg / Left Leg")
PICKER_GRP_OTHER = n_("Other Bones")
PUPPET_SECTION = n_("Puppet Pose & Tactile Hand Feel")
LIVE_PUPPET_BTN = n_("Live Puppet Pose")
LIVE_HAND_BTN = n_("Live Hand Feel")
TWEEN_SLIDER_BTN = n_("Tween Slider")
PLANT_FEET_BTN = n_("Plant Feet")
MIRROR_POSE_BTN = n_("Mirror Pose")
PAGE_PREV_BTN = n_("Prev")
PAGE_NEXT_BTN = n_("Next")
PAGE_STATUS = n_("Page {page} / {pages}")
DONE = n_("Done")

SPACE_CHOICES = (
    ("WORLD", n_("World Space")),
    ("ROOT", n_("Root Bone")),
    ("BONE", n_("Parent Bone")),
    ("OBJECT", n_("Object Target")),
)

MASK_CHOICES = (
    ("ALL", n_("All Bones")),
    ("UPPER_BODY", n_("Upper Body")),
    ("LOWER_BODY", n_("Lower Body")),
    ("ARMS_ONLY", n_("Arms Only")),
    ("HANDS_ONLY", n_("Hands Only")),
    ("HEAD_FACE", n_("Head & Face")),
    ("SPINE_ONLY", n_("Spine Only")),
)

GHOST_STEP_CHOICES = (
    ("2", n_("±2 / ±4 Frames")),
    ("4", n_("±4 / ±8 Frames")),
    ("8", n_("±8 / ±16 Frames")),
)

INFO_KIND, WARN_KIND, ERROR_KIND, SUCCESS_KIND = "info", "warn", "error", "success"  # i18n: ui_kit_status notice kinds
CHIP_DONE, CHIP_PREVIEW, CHIP_WARN = "done", "preview", "needs_you"  # i18n: ui_kit_status chip kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    armature_name: str = ""
    active_bone: str = ""
    parent_bone: str = ""
    target_object: str = ""
    mesh_name: str = ""
    picker_bones: tuple = ()
    picker_layout: tuple = ()
    action_layers: tuple = ()
    bone_collections: tuple = ()
    overlay_active: bool = False
    keep_clear: tuple = keep.NOTHING

    @property
    def has_rig(self):
        return bool(self.armature_name)


def _spatial_picker_rows(state):
    """Group picker bones into spatial body rows ordered by computed (u, v) coordinates."""
    if state.picker_layout:
        entries = [(str(b[0]), str(b[1]), float(b[2]), float(b[3])) for b in state.picker_layout]
    else:
        n = max(1, len(state.picker_bones))
        entries = []
        for idx, bn in enumerate(state.picker_bones):
            reg = classify_bone_region(bn)
            u = 0.25 if reg.endswith("_R") else (0.75 if reg.endswith("_L") else 0.5)
            entries.append((bn, reg, u, idx / n))
    if not entries:
        return []

    rows = []
    center = sorted((e for e in entries if e[1] in ("HEAD", "SPINE")), key=lambda e: (e[3], e[2], e[0]))
    for i in range(0, len(center), 3):
        rows.append((PICKER_GRP_HEAD_TORSO, [e[0] for e in center[i:i + 3]]))

    def _add_bilateral(label, regs):
        grp = [e for e in entries if e[1] in regs]
        if not grp:
            return
        left_col = sorted((e for e in grp if e[1].endswith("_R") or (not e[1].endswith("_L") and e[2] <= 0.5)), key=lambda e: (e[3], e[2], e[0]))
        right_col = sorted((e for e in grp if e[1].endswith("_L") or (not e[1].endswith("_R") and e[2] > 0.5)), key=lambda e: (e[3], e[2], e[0]))
        for i in range(max(len(left_col), len(right_col))):
            pair = []
            if i < len(left_col):
                pair.append(left_col[i][0])
            if i < len(right_col):
                pair.append(right_col[i][0])
            if pair:
                rows.append((label, pair))

    _add_bilateral(PICKER_GRP_ARMS, {"ARM_L", "HAND_L", "ARM_R", "HAND_R", "ARM", "HAND"})
    _add_bilateral(PICKER_GRP_LEGS, {"LEG_L", "LEG_R", "LEG"})

    known = {"HEAD", "SPINE", "ARM_L", "HAND_L", "ARM_R", "HAND_R", "ARM", "HAND", "LEG_L", "LEG_R", "LEG"}
    other = sorted((e for e in entries if e[1] not in known), key=lambda e: (e[3], e[2], e[0]))
    for i in range(0, len(other), 3):
        rows.append((PICKER_GRP_OTHER, [e[0] for e in other[i:i + 3]]))
    return rows


class AnimatorPackCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "space_switch", "apply_mask", "show_trail", "edit_trail_knots", "capture_ghosts",
        "clear_overlay", "build_picker", "pick_bone",
        "live_puppet", "live_hand_feel", "tween_slider", "plant_feet", "mirror_pose",
    })

    def __init__(self, source):
        self.source = source
        self.space_type = "WORLD"
        self.mask_preset = "UPPER_BODY"
        self.mask_layer = ""
        self.mask_collection = ""
        self.ghost_step = "4"
        self.frame_range = "AROUND_CURRENT"
        self._puppet_open = None
        self.space_mask_open = False
        self.trail_open = False
        self.picker_open = False
        self.picker_page = 0
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    @property
    def puppet_open(self):
        if self._puppet_open is not None:
            return self._puppet_open
        return bool(self.source.snapshot().has_rig)

    @puppet_open.setter
    def puppet_open(self, value):
        self._puppet_open = bool(value)

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (
            state.armature_name, state.active_bone, state.parent_bone, state.target_object,
            state.mesh_name, state.picker_bones, state.picker_layout, state.action_layers,
            state.bone_collections, state.overlay_active, state.keep_clear,
            self.space_type, self.mask_preset, self.mask_layer, self.mask_collection,
            self.ghost_step, self.frame_range, self.puppet_open, self.space_mask_open,
            self.trail_open, self.picker_open, self.picker_page, self.open_choice,
            self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        state = self.source.snapshot()
        self.screen = state.keep_clear
        self.region_h = region_h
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
        return True

    def _build_chips(self, b, state):
        chips = [(CHIP_DONE, iface_(CHIP_RIG, rig=state.armature_name))]
        if state.active_bone:
            chips.append((CHIP_PREVIEW, iface_(CHIP_BONE, bone=state.active_bone)))
        if self.space_type == "OBJECT":
            if state.target_object:
                chips.append((CHIP_PREVIEW, iface_(CHIP_TARGET, name=state.target_object)))
            else:
                chips.append((CHIP_WARN, iface_(CHIP_NEED_TARGET)))
        elif self.space_type == "BONE":
            if state.parent_bone:
                chips.append((CHIP_PREVIEW, iface_(CHIP_TARGET, name=state.parent_bone)))
            else:
                chips.append((CHIP_WARN, iface_(CHIP_NEED_PARENT)))
        if state.overlay_active:
            chips.append((CHIP_DONE, iface_(CHIP_OVERLAY_ON)))
        b.chips(chips)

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
        b.y = b.header_bottom + 5 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)

        if not state.has_rig:
            b.notice(INFO_KIND, iface_(NO_RIG_HINT))
        else:
            self._build_chips(b, state)
        b.gap(5)

        is_puppet_open = self._puppet_open if self._puppet_open is not None else state.has_rig
        b.disclosure("toggle_puppet", iface_(PUPPET_SECTION), is_puppet_open, size=12.5)
        if is_puppet_open:
            b.gap(4)
            b.buttons([
                ("live_puppet", None, iface_(LIVE_PUPPET_BTN), "primary", state.has_rig),
                ("live_hand_feel", None, iface_(LIVE_HAND_BTN), "secondary", state.has_rig),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("tween_slider", None, iface_(TWEEN_SLIDER_BTN), "secondary", state.has_rig),
                ("plant_feet", None, iface_(PLANT_FEET_BTN), "secondary", state.has_rig),
                ("mirror_pose", None, iface_(MIRROR_POSE_BTN), "secondary", state.has_rig),
            ], align="left", height=26)
        b.gap(4)
        b.paragraph(iface_(FRAME_RANGE_LABEL), 11.5, kit.MUTED, x=b.pad, leading=1.2)
        b.gap(2)
        b.buttons([
            ("frame_range", "AROUND_CURRENT", iface_(RANGE_AROUND_BTN), "selected" if self.frame_range == "AROUND_CURRENT" else "secondary", True),
            ("frame_range", "SCENE_RANGE", iface_(RANGE_SCENE_BTN), "selected" if self.frame_range == "SCENE_RANGE" else "secondary", True),
        ], align="left", height=24)
        b.gap(5)
        b.rule()
        b.gap(5)

        b.disclosure("toggle_space_mask", iface_(SPACE_MASK_SECTION), self.space_mask_open, size=12.5)
        if self.space_mask_open:
            b.gap(4)
            b.paragraph(iface_(SPACE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "space_type", SPACE_CHOICES, self.space_type)
            b.gap(4)
            b.buttons([("space_switch", None, iface_(SWITCH_BTN), "secondary", self._can_switch_space(state))], align="left", height=28)
            b.gap(5)
            b.paragraph(iface_(MASK_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "mask_preset", MASK_CHOICES, self.mask_preset)
            if state.action_layers:
                b.gap(3)
                b.paragraph(iface_(MASK_LAYER_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
                b.gap(2)
                layer_choices = [("", iface_(MASK_LAYER_AUTO))] + [(ly, ly) for ly in state.action_layers]
                cur_ly = self.mask_layer if self.mask_layer in state.action_layers else ""
                b.choice(
                    "mask_layer", layer_choices, cur_ly, "choice_open",
                    open=lambda: not self.fold.folded and self.open_choice == "mask_layer",
                    close_action="choice_close",
                )
            if state.bone_collections:
                b.gap(3)
                b.paragraph(iface_(MASK_COLLECTION_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
                b.gap(2)
                col_choices = [("", iface_(MASK_COL_ALL))] + [(cn, cn) for cn in state.bone_collections]
                cur_col = self.mask_collection if self.mask_collection in state.bone_collections else ""
                b.choice(
                    "mask_collection", col_choices, cur_col, "choice_open",
                    open=lambda: not self.fold.folded and self.open_choice == "mask_collection",
                    close_action="choice_close",
                )
            b.gap(4)
            b.buttons([("apply_mask", None, iface_(APPLY_MASK_BTN), "secondary", state.has_rig)], align="left", height=28)
        b.gap(5)
        b.rule()
        b.gap(5)

        b.disclosure("toggle_trail", iface_(TRAIL_SECTION), self.trail_open, size=12.5)
        if self.trail_open:
            b.gap(4)
            b.paragraph(iface_(GHOST_STEP_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "ghost_step", GHOST_STEP_CHOICES, self.ghost_step)
            b.gap(4)
            b.buttons([
                ("show_trail", None, iface_(TRAIL_BTN), "secondary", state.has_rig or bool(state.mesh_name)),
                ("edit_trail_knots", None, iface_(EDIT_TRAIL_BTN), "secondary", state.has_rig or bool(state.mesh_name)),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("capture_ghosts", None, iface_(GHOST_BTN), "secondary", bool(state.mesh_name)),
                ("clear_overlay", None, iface_(CLEAR_OVERLAY_BTN), "secondary", state.overlay_active),
            ], align="left", height=26)
        b.gap(5)
        b.rule()
        b.gap(5)

        b.disclosure("toggle_picker", iface_(PICKER_SECTION), self.picker_open, size=12.5)
        if self.picker_open:
            b.gap(4)
            b.buttons([("build_picker", None, iface_(BUILD_PICKER_BTN), "secondary", state.has_rig)], align="left", height=28)
            picker_rows = _spatial_picker_rows(state)
            if picker_rows:
                b.gap(4)
                pages = max(1, (len(picker_rows) + PICKER_ROWS_PER_PAGE - 1) // PICKER_ROWS_PER_PAGE)
                page = max(0, min(self.picker_page, pages - 1))
                visible = picker_rows[page * PICKER_ROWS_PER_PAGE:(page + 1) * PICKER_ROWS_PER_PAGE]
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
                        ("picker_prev", None, iface_(PAGE_PREV_BTN), "secondary", page > 0),
                        ("picker_next", None, iface_(PAGE_NEXT_BTN), "secondary", page + 1 < pages),
                    ], align="left", height=24)
                    b.paragraph(iface_(PAGE_STATUS, page=page + 1, pages=pages), 11.5, kit.MUTED, leading=1.2)

        b.gap(8)
        b.buttons([("done", None, iface_(DONE), "secondary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "toggle_space_mask":
            self.space_mask_open, self.open_choice = not self.space_mask_open, None
        elif action == "toggle_trail":
            self.trail_open, self.open_choice = not self.trail_open, None
        elif action == "toggle_picker":
            self.picker_open, self.open_choice = not self.picker_open, None
        elif action == "toggle_puppet":
            self._puppet_open, self.open_choice = not self.puppet_open, None
        elif action == "frame_range" and value in ("AROUND_CURRENT", "SCENE_RANGE"):
            self.frame_range, self.open_choice = value, None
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
        elif action in self.scene_actions:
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
                    "frame_range": self.frame_range,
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
