# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig & Skinning Transfer corner card (``card_host``): target-topology-preserving rig, weights & correctives.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL). Stays compact (<= 510 px collapsed)
with two collapsible disclosures so the 3D viewport stays clear while inspecting and refitting joints.
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit
from .rig_transfer_spec import STUDIO_BASE_BONES, STUDIO_CORRECTIVE_KEYS, STUDIO_HELPER_BONES
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "rig_transfer"
WIDTH = 420

TITLE = n_("Transfer Rig & Skinning")
SELECT_HINT = n_("Select an unrigged target mesh (plus a rigged donor mesh, or enable Studio Donor).")
NEED_DONOR_HINT = n_("Select a second rigged donor mesh, or turn on Built-in Studio Donor below.")
TARGET_SUMMARY = n_("Target: {name}")
DONOR_SUMMARY = n_("Donor: {name}")
STUDIO_DONOR_SUMMARY = n_("Donor: Built-in Studio Rig")
CHIP_RIG = n_("Rig: {name}")
CHIP_BONES = n_("Bones: {count}")
CHIP_HELPERS = n_("Helpers: {count}")
CHIP_KEYS = n_("Correctives: {count}")
CHIP_JOINTS = n_("Joint Edits: {count}")
CHIP_WRAP = n_("Wrap {mm} mm")
CHIP_SKIPPED_DRV = n_("Skipped Drivers: {count}")

TRANSFER_BTN = n_("Transfer Rig")
ADJUST_JOINTS_BTN = n_("Adjust Joints")
REVERT_BTN = n_("Revert", "Angelo")
SWAP_BTN = n_("Swap Donor / Target")
STUDIO_BUILD_BTN = n_("Add Studio Donor")
OPEN_CONFORM_BTN = n_("Conform Mesh")
APPLY_REFIT_BTN = n_("Apply Refit")
UNDO_REFIT_BTN = n_("Undo Refit")
POSE_RIG_BTN = n_("Pose Rig")
EXIT_POSE_BTN = n_("Exit Pose")
ANIMATOR_PACK_BTN = n_("Animator Pack")

OPTIONS_SECTION = n_("Transfer Options")
TGL_STUDIO_DONOR = n_("Use Built-in Studio Donor")
TGL_HELPERS = n_("Include Helper / COR Bones")
TGL_SHAPE_KEYS = n_("Transfer Corrective Keys")
TGL_FINGERS = n_("Align 5 Fingers")
TGL_CENTER_PIVOTS = n_("Center Joint Pivots")
TGL_MIRROR = n_("Mirror L/R")

SKINNING_SECTION = n_("Skinning & Garments")
INFLUENCE_LABEL = n_("Max Bone Influences")
SMOOTH_LABEL = n_("Weight Smoothing")
TGL_PRESERVE_VOL = n_("Preserve Volume (DQS)")
TGL_GARMENTS = n_("Auto-Refit Worn Garments")
DONE = n_("Done")

INFLUENCE_CHOICES = (
    ("0", n_("Unlimited")),
    ("4", n_("4 (Game Engine)")),
    ("8", "8"),
)

SMOOTH_CHOICES = (
    ("0", "0"),
    ("2", "2"),
    ("4", "4"),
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
    """Live scene state shown in the Rig & Skinning Transfer card."""

    target_name: str = ""
    donor_name: str = ""
    donor_armature: str = ""
    target_armature: str = ""
    donor_bones: int = 0
    donor_helpers: int = 0
    donor_keys: int = 0
    override_count: int = 0
    dirty_overrides: bool = False
    has_backup: bool = False
    has_refit_backup: bool = False
    last_wrap_mm: float = -1.0
    skipped_drivers: int = 0
    in_pose_mode: bool = False
    garment_count: int = 0
    keep_clear: tuple = keep.NOTHING

    @property
    def has_target(self):
        return bool(self.target_name)

    @property
    def has_donor(self):
        return bool(self.donor_name and self.donor_armature)

    def can_transfer(self, use_studio_donor):
        return self.has_target and (bool(use_studio_donor) or self.has_donor)


class RigTransferCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "transfer", "adjust_joints", "revert", "swap_targets",
        "build_studio_donor", "open_conform", "apply_refit", "undo_refit",
        "toggle_pose", "open_animator_pack",
    })

    def __init__(self, source):
        self.source = source
        self.use_studio_donor = False
        self.transfer_helpers = True
        self.transfer_shape_keys = True
        self.include_fingers = True
        self.cross_section_center = True
        self.symmetry_x = True
        self.max_influences = "0"
        self.smooth_iters = "2"
        self.preserve_volume = True
        self.refit_garments = False
        self.options_open = False
        self.skinning_open = False
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        st = self.source.snapshot()
        self.screen = st.keep_clear
        return (
            st.target_name, st.donor_name, st.donor_armature, st.target_armature,
            st.donor_bones, st.donor_helpers, st.donor_keys, st.override_count, st.dirty_overrides,
            st.has_backup, st.has_refit_backup, st.last_wrap_mm, st.skipped_drivers, st.in_pose_mode,
            st.garment_count, st.keep_clear,
            self.use_studio_donor, self.transfer_helpers, self.transfer_shape_keys, self.include_fingers,
            self.cross_section_center, self.symmetry_x, self.max_influences, self.smooth_iters,
            self.preserve_volume, self.refit_garments, self.options_open, self.skinning_open,
            self.open_choice, self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        st = self.source.snapshot()
        self.screen = st.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, st, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, st):
        parts = [iface_(TITLE)]
        if st.target_name:
            parts.append(st.target_name)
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

    def _build_summary(self, b, st):
        parts = [iface_(TARGET_SUMMARY, name=st.target_name)]
        if self.use_studio_donor:
            parts.append(iface_(STUDIO_DONOR_SUMMARY))
        else:
            parts.append(iface_(DONOR_SUMMARY, name=st.donor_name or "—"))
        b.paragraph(join(parts, card_fold.SEPARATOR), 12.0, kit.TEXT, x=b.pad, leading=1.2)
        b.gap(3)
        chips = []
        if st.target_armature:
            chips.append((CHIP_DONE, iface_(CHIP_RIG, name=st.target_armature)))
        elif st.donor_armature and not self.use_studio_donor:
            chips.append((CHIP_PREVIEW, iface_(CHIP_RIG, name=st.donor_armature)))
        if self.use_studio_donor:
            studio_bones = STUDIO_BASE_BONES + (STUDIO_HELPER_BONES if self.transfer_helpers else 0)
            chips.append((CHIP_PREVIEW, iface_(CHIP_BONES, count=studio_bones)))
            if self.transfer_helpers:
                chips.append((CHIP_PREVIEW, iface_(CHIP_HELPERS, count=STUDIO_HELPER_BONES)))
            if self.transfer_shape_keys:
                chips.append((CHIP_PREVIEW, iface_(CHIP_KEYS, count=STUDIO_CORRECTIVE_KEYS)))
        else:
            if st.donor_bones > 0:
                chips.append((CHIP_PREVIEW, iface_(CHIP_BONES, count=st.donor_bones)))
            if st.donor_helpers > 0 and self.transfer_helpers:
                chips.append((CHIP_PREVIEW, iface_(CHIP_HELPERS, count=st.donor_helpers)))
            if st.donor_keys > 0 and self.transfer_shape_keys:
                chips.append((CHIP_PREVIEW, iface_(CHIP_KEYS, count=st.donor_keys)))
        if st.override_count > 0:
            chips.append((CHIP_DONE, iface_(CHIP_JOINTS, count=st.override_count)))
        if st.last_wrap_mm >= 0.0:
            chips.append((CHIP_DONE if st.last_wrap_mm <= 6.0 else CHIP_WARN, iface_(CHIP_WRAP, mm="%.1f" % st.last_wrap_mm)))
        if st.skipped_drivers > 0:
            chips.append((CHIP_WARN, iface_(CHIP_SKIPPED_DRV, count=st.skipped_drivers)))
        if chips:
            b.chips(chips, gap=6)

    def _build(self, view, scale, region_w, ui, st, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=14)
        if folded:
            return self._folded(b, st)

        top = b.y
        b.icon("rig_transfer", b.pad, b.y, 32)
        text_x = b.pad + 42 * b.s
        room = b.width - text_x - b.pad - 2 * 28 * b.s
        b.paragraph(iface_(TITLE), 16.0, kit.TEXT, x=text_x, width=room, leading=1.2)
        b.header_bottom = max(b.y, top + 32 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(4)

        if not st.has_target:
            b.notice(INFO_KIND, iface_(SELECT_HINT))
        else:
            self._build_summary(b, st)
            if not st.can_transfer(self.use_studio_donor):
                b.gap(3)
                b.notice(INFO_KIND, iface_(NEED_DONOR_HINT))
        b.gap(4); b.rule(); b.gap(4)

        b.toggle("use_studio_donor", None, iface_(TGL_STUDIO_DONOR), self.use_studio_donor)
        b.gap(4)

        b.buttons([
            ("transfer", None, iface_(TRANSFER_BTN), "primary", st.can_transfer(self.use_studio_donor)),
            ("adjust_joints", None, iface_(ADJUST_JOINTS_BTN), "secondary", st.has_target),
            ("revert", None, iface_(REVERT_BTN), "secondary", bool(st.has_target and st.has_backup)),
        ], align="left", size=12.5, height=28)

        util_btns = []
        if st.has_target and st.donor_name and not self.use_studio_donor:
            util_btns.append(("swap_targets", None, iface_(SWAP_BTN), "ghost", True))
        if st.has_target and st.target_armature:
            util_btns.append(("toggle_pose", None, iface_(EXIT_POSE_BTN if st.in_pose_mode else POSE_RIG_BTN), "ghost", True))
            util_btns.append(("open_animator_pack", None, iface_(ANIMATOR_PACK_BTN), "ghost", True))
        elif st.has_target:
            util_btns.append(("open_conform", None, iface_(OPEN_CONFORM_BTN), "ghost", True))
        if util_btns:
            b.gap(4)
            b.buttons(util_btns, align="left", size=12.0, height=26)

        refit_btns = []
        if st.has_target and st.target_armature and st.dirty_overrides:
            refit_btns.append(("apply_refit", None, iface_(APPLY_REFIT_BTN), "secondary", True))
        if st.has_target and st.target_armature and st.has_refit_backup:
            refit_btns.append(("undo_refit", None, iface_(UNDO_REFIT_BTN), "ghost", True))
        if refit_btns:
            b.gap(3)
            b.buttons(refit_btns, align="left", size=12.0, height=26)

        b.gap(4); b.rule(); b.gap(4)
        b.disclosure("toggle_options", iface_(OPTIONS_SECTION), self.options_open, size=12.5)
        if self.options_open:
            b.gap(4)
            b.toggle("transfer_helpers", None, iface_(TGL_HELPERS), self.transfer_helpers)
            b.toggle("transfer_shape_keys", None, iface_(TGL_SHAPE_KEYS), self.transfer_shape_keys)
            b.toggle("include_fingers", None, iface_(TGL_FINGERS), self.include_fingers)
            b.toggle("cross_section_center", None, iface_(TGL_CENTER_PIVOTS), self.cross_section_center)
            b.toggle("symmetry_x", None, iface_(TGL_MIRROR), self.symmetry_x)
            b.gap(4)
            opt_btns = [("build_studio_donor", None, iface_(STUDIO_BUILD_BTN), "ghost", True)]
            if st.has_target and st.target_armature:
                opt_btns.append(("open_conform", None, iface_(OPEN_CONFORM_BTN), "ghost", True))
            b.buttons(opt_btns, align="left", size=11.5, height=24)
        b.gap(4); b.rule(); b.gap(4)

        b.disclosure("toggle_skinning", iface_(SKINNING_SECTION), self.skinning_open, size=12.5)
        if self.skinning_open:
            b.gap(4)
            _picker_label(b, INFLUENCE_LABEL)
            self._choice(b, "max_influences", INFLUENCE_CHOICES, self.max_influences)
            b.gap(3)
            _picker_label(b, SMOOTH_LABEL)
            self._choice(b, "smooth_iters", SMOOTH_CHOICES, self.smooth_iters)
            b.gap(3)
            b.toggle("preserve_volume", None, iface_(TGL_PRESERVE_VOL), self.preserve_volume)
            b.toggle("refit_garments", None, iface_(TGL_GARMENTS), self.refit_garments, enabled=(st.garment_count > 0))

        b.gap(6)
        b.buttons([("done", None, iface_(DONE), "secondary", True)], height=28)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _options(self):
        return {
            "use_studio_donor": self.use_studio_donor,
            "transfer_helpers": self.transfer_helpers,
            "transfer_shape_keys": self.transfer_shape_keys,
            "include_fingers": self.include_fingers,
            "cross_section_center": self.cross_section_center,
            "symmetry_x": self.symmetry_x,
            "max_influences": int(self.max_influences),
            "smooth_iters": int(self.smooth_iters),
            "preserve_volume": self.preserve_volume,
            "refit_garments": self.refit_garments,
        }

    def _dispatch_scene_action(self, action, host):
        self.open_choice = None
        self.error = ""
        ok, kind, title, body = self.source.apply(action, self._options(), host)
        if ok:
            self.status = (kind, title, body) if title else None
            self.error = ""
        else:
            self.error, self.status = title, None

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "toggle_options":
            self.options_open, self.open_choice = not self.options_open, None
        elif action == "toggle_skinning":
            self.skinning_open, self.open_choice = not self.skinning_open, None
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
        elif action in ("max_influences", "smooth_iters"):
            setattr(self, action, str(value))
            self.open_choice = None
        elif action in ("use_studio_donor", "transfer_helpers", "transfer_shape_keys", "include_fingers",
                        "cross_section_center", "symmetry_x", "preserve_volume", "refit_garments"):
            setattr(self, action, not getattr(self, action))
        elif action in self.scene_actions:
            self._dispatch_scene_action(action, host)
        self._version += 1
        host.redraw()


def _picker_label(b, label):
    b.paragraph(iface_(label), 11.5, kit.MUTED, x=b.pad, leading=1.15)
    b.gap(2)
