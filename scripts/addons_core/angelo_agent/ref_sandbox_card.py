# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-modal Reference Studio corner card UI (NO_NUMPY_OK, zero bpy at import).

Delivers zero-setup hand posing (16 presets, Realistic/BJD/Planar, finger sliders) and live
pose-coupled clothing fold simulation (Tops/Bottoms, Stiffness/Creases, Wind, Unbutton, Fold
Snapshots, Notan/Line Art, 6 lighting presets & PNG capture) inside one clean card.
"""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
)
from .ref_sandbox_spec import (
    BOTTOM_GARMENT_KEYS,
    BOTTOM_POSE_CHOICES,
    CUT_CHOICES,
    FIT_CHOICES,
    GARMENT_SHORTCUTS,
    HAND_FINGER_CHOICES,
    HAND_JOINT_CHOICES,
    HAND_MODE_CHOICES,
    HAND_POSE_CHOICES,
    HAND_SINGLE_SIDE_CHOICES,
    HAND_STYLE_CHOICES,
    LIGHT_PRESET_CHOICES,
    LIMB_BOTTOM_CHOICES,
    LIMB_TOP_CHOICES,
    SHADING_CHOICES,
    SUBJECT_CHOICES,
    TOP_GARMENT_KEYS,
    TOP_POSE_CHOICES,
    WIND_DIR_CHOICES,
)
from .studios.pose_library.pose_bank_data import (
    POSE_BANK_CATEGORIES,
    POSE_BANK_CATEGORY_LABELS,
    get_starter_pose,
    starter_pose_choices,
)
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "ref_sandbox"
WIDTH = 382

TITLE = n_("Reference Studio")
SUBTITLE = n_("Zero-setup 3D pose gallery (84 poses), rigged hands, live cloth folds, Notan, Line Art & Depth packs.")
CHIP_ZERO_SETUP = n_("Ready · 1 click spawns mannequin")
CHIP_ACTIVE_STAGE = n_("Active: {name}")
CHIP_FOLDS_SAVED = n_("{count} saved folds")
SUBJECT_LABEL = n_("Subject")
POSE_LABEL = n_("Pose Preset")
POSE_CAT_LABEL = n_("Pose Category")
POSE_BLEND_LABEL = n_("Pose Blend")
SPAWN_POSE_BTN = n_("Spawn Mannequin")
RANDOM_POSE_BTN = n_("Random Pose")
MIRROR_POSE_BTN = n_("Mirror L/R")
EXPORT_PACK_BTN = n_("Export Ref Pack")
EXPORT_MULTI_BTN = n_("3-Angle Pack")
GARMENT_LABEL = n_("Garment")
STYLE_LABEL = n_("Hand Style")
MODEL_LABEL = n_("Hands")
FINGER_SECTION = n_("Fine-Tune Finger Joints")
LIMB_SECTION = n_("Direct Limb Pose")
FABRIC_SECTION = n_("Fit, Fabric & Wind")
LOOK_SECTION = n_("Study Shading, Light & Views")
LIMB_LABEL = n_("Active Limb")
LIMB_FRONT_LABEL = n_("Raise Front")
LIMB_SIDE_LABEL = n_("Raise Side")
LIMB_BEND_LABEL = n_("Elbow / Knee Bend")
CUT_LABEL = n_("Cut")
FIT_LABEL = n_("Fit")
STIFF_LABEL = n_("Stiffness (Soft ↔ Crisp)")
CREASE_LABEL = n_("Creases (Round ↔ Sharp)")
UNBUTTON_LABEL = n_("Unbutton Top")
LENGTH_LABEL = n_("Skirt Length")
WIND_SPD_LABEL = n_("Wind Speed")
WIND_DIR_LABEL = n_("Wind Direction")
FLEX_LABEL = n_("Flexion")
SPREAD_LABEL = n_("Spread")
CURL_LABEL = n_("Overall Curl")
SHADE_LABEL = n_("Shading")
SHADOW_TH_LABEL = n_("Shadow Threshold")
LINE_W_LABEL = n_("Line Width")
LIGHT_LABEL = n_("Lighting")
SPAWN_BTN = n_("Spawn & Drape")
SPAWN_HAND_BTN = n_("Spawn Hand")
UPLOAD_BTN = n_("Upload")
USE_SEL_BTN = n_("Use Selected")
APPLY_POSE_BTN = n_("Apply Pose")
LIVE_PULL_BTN = n_("Live Pull")
REDRAPE_BTN = n_("Redrape")
SAVE_FOLD_BTN = n_("Save Fold")
CAPTURE_BTN = n_("Capture PNG")
DONE = n_("Done")

TOP_GARMENT_CHOICES = tuple((k, GARMENT_SHORTCUTS[k]["label"]) for k in TOP_GARMENT_KEYS)
BOTTOM_GARMENT_CHOICES = tuple((k, GARMENT_SHORTCUTS[k]["label"]) for k in BOTTOM_GARMENT_KEYS)
POSE_CAT_CHOICES = (("ALL", n_("All Categories (84)")),) + tuple((k, n_(POSE_BANK_CATEGORY_LABELS[k])) for k in POSE_BANK_CATEGORIES)
CLOTH_VIEW_BUTTONS = (("FRONT", n_("Front")), ("THREE_QUARTER", "3/4"), ("SIDE", n_("Side")), ("BACK", n_("Back")))
HAND_VIEW_BUTTONS = (("PALM", n_("Palm")), ("BACK", n_("Back")), ("THUMB", n_("Thumb")), ("PINKY", n_("Pinky")))

SLIDER_SPECS = {
    "stiffness": ("stiffness", 0.0, 1.0, 0.05),
    "creases": ("creases", 0.0, 1.0, 0.05),
    "skirt_length": ("skirt_length", 0.0, 1.0, 0.05),
    "unbutton_top": ("unbutton_top", 0, 7, 1),
    "wind_speed": ("wind_speed", 0.0, 1.0, 0.05),
    "curl_scale": ("curl_scale", 0.0, 1.5, 0.05),
    "finger_flex": ("finger_flex", -30.0, 110.0, 5.0),
    "finger_spread": ("finger_spread", -25.0, 70.0, 5.0),
    "shadow_threshold": ("shadow_threshold", 0.10, 0.90, 0.05),
    "line_width_mm": ("line_width_mm", 0.3, 3.5, 0.1),
    "limb_front": ("limb_front", -45.0, 155.0, 10.0),
    "limb_side": ("limb_side", 0.0, 135.0, 10.0),
    "limb_bend": ("limb_bend", 0.0, 135.0, 10.0),
    "pose_blend": ("pose_blend", 0.1, 1.0, 0.1),
}

NOTICE_MAP = {"done": "success", "needs_you": "warn", "failed": "error"}
CHIP_DONE, CHIP_WARN, ERROR_KIND = "done", "needs_you", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    body_name: str = ""
    armature_name: str = ""
    garment_name: str = ""
    hand_armature: str = ""
    shading: str = "DEFAULT"
    saved_folds: tuple = ()
    keep_clear: tuple = keep.NOTHING


class RefSandboxCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "stage", "upload_garment", "use_selected", "apply_pose", "mirror_pose", "random_pose",
        "limb_pose", "live_pull", "redrape", "save_fold", "apply_look", "view_preset",
        "capture_png", "export_pack", "export_multi_pack",
    })

    def __init__(self, source):
        self.source = source
        self.subject, self.hand_mode, self.hand_side, self.hand_style, self.hand_pose = "TOPS", "ONE_HAND", "RIGHT", "REALISTIC", "RELAXED"
        self.curl_scale, self.finger, self.joint, self.finger_flex, self.finger_spread = 1.0, "index", "MCP", 0.0, 0.0
        self._finger_override_active = False
        self.garment, self.cut, self.fit, self.body_pose = "SHIRT", "MENS", "REGULAR", "STAND"
        self.pose_category, self.pose_id, self.pose_blend, self.pose_mirror = "STANDING", "contrapposto_classic", 1.0, False
        self._rand_counter = 1
        self.active_limb, self.limb_front, self.limb_side, self.limb_bend = "R_ARM", 0.0, 0.0, 0.0
        self.stiffness, self.creases, self.skirt_length, self.unbutton_top = 0.5, 0.5, 0.5, 0
        self.wind_speed, self.wind_dir = 0.0, "FRONT"
        self.shading, self.shadow_threshold, self.line_width_mm, self.lighting = "DEFAULT", 0.48, 1.1, "REMBRANDT"
        self.open_section, self.open_choice, self.status, self.error, self._version = "", None, None, "", 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        return (
            snap.body_name, snap.armature_name, snap.garment_name, snap.hand_armature,
            snap.shading, snap.saved_folds, snap.keep_clear,
            self.subject, self.hand_mode, self.hand_side, self.hand_style, self.hand_pose,
            self.curl_scale, self.finger, self.joint, self.finger_flex, self.finger_spread,
            self.garment, self.cut, self.fit, self.body_pose, self.active_limb,
            self.pose_category, self.pose_id, self.pose_blend, self.pose_mirror,
            self.limb_front, self.limb_side, self.limb_bend, self.stiffness, self.creases,
            self.skirt_length, self.unbutton_top, self.wind_speed, self.wind_dir,
            self.shading, self.shadow_threshold, self.line_width_mm, self.lighting,
            self.open_section, self.open_choice, self.status, self.error,
            self.fold.folded, SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self.region_h = region_h
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, snap, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, snap):
        active = snap.garment_name or snap.hand_armature or snap.body_name or iface_(CHIP_ZERO_SETUP)
        b.heading(join([iface_(TITLE), active], card_fold.SEPARATOR), 15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _choice(self, b, key, choices, current):
        b.choice(
            key, [(k, iface_(lbl)) for k, lbl in choices], current, "choice_open",
            open=lambda k=key: not self.fold.folded and self.open_choice == k, close_action="choice_close",
        )

    def _build_hands(self, b, snap):
        b.paragraph(iface_(MODEL_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("hand_mode", [(k, iface_(l)) for k, l in HAND_MODE_CHOICES], self.hand_mode, width=b.inner)
        b.gap(3)
        if self.hand_mode == "ONE_HAND":
            b.segmented("hand_side", [(k, iface_(l)) for k, l in HAND_SINGLE_SIDE_CHOICES], self.hand_side, width=b.inner)
            b.gap(3)
        b.paragraph(iface_(STYLE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("hand_style", [(k, iface_(l)) for k, l in HAND_STYLE_CHOICES], self.hand_style, width=b.inner)
        b.gap(4)
        b.paragraph(iface_(POSE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        self._choice(b, "hand_pose", HAND_POSE_CHOICES, self.hand_pose)
        b.gap(4)
        b.disclosure("sec_fingers", iface_(FINGER_SECTION), self.open_section == "FINGERS")
        if self.open_section == "FINGERS":
            b.gap(3)
            b.slider("slider", "curl_scale", iface_(CURL_LABEL), self.curl_scale, 0.0, 1.5, unit="x")
            b.gap(2)
            self._choice(b, "finger", HAND_FINGER_CHOICES, self.finger)
            b.gap(2)
            b.segmented("joint", [(k, iface_(l)) for k, l in HAND_JOINT_CHOICES], self.joint, width=b.inner)
            b.gap(2)
            b.slider("slider", "finger_flex", iface_(FLEX_LABEL), self.finger_flex, -30.0, 110.0, unit="°")
            b.gap(2)
            b.slider("slider", "finger_spread", iface_(SPREAD_LABEL), self.finger_spread, -25.0, 70.0, unit="°")
            b.gap(2)
        b.gap(4)
        b.buttons([
            ("stage", None, iface_(SPAWN_HAND_BTN), "primary", True),
            ("apply_pose", None, iface_(APPLY_POSE_BTN), "secondary", bool(snap.hand_armature or snap.armature_name)),
        ], align="left", height=30)

    def _build_poses(self, b, snap):
        b.paragraph(iface_(CUT_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("cut", [(k, iface_(l)) for k, l in CUT_CHOICES], self.cut, width=b.inner)
        b.gap(3)
        b.paragraph(iface_(POSE_CAT_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        self._choice(b, "pose_category", POSE_CAT_CHOICES, self.pose_category)
        b.gap(3)
        b.paragraph(iface_(POSE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        p_choices = starter_pose_choices(self.pose_category)
        cur_p = self.pose_id if any(k == self.pose_id for k, _ in p_choices) else (p_choices[0][0] if p_choices else "contrapposto_classic")
        b.choice(
            "pose_id", p_choices, cur_p, "choice_open",
            open=lambda: not self.fold.folded and self.open_choice == "pose_id", close_action="choice_close",
        )
        b.gap(3)
        b.slider("slider", "pose_blend", iface_(POSE_BLEND_LABEL), self.pose_blend, 0.1, 1.0, unit="")
        b.gap(4)
        b.buttons([
            ("stage", None, iface_(SPAWN_POSE_BTN), "primary", True),
            ("apply_pose", None, iface_(APPLY_POSE_BTN), "secondary", bool(snap.armature_name)),
        ], align="left", height=29)
        b.gap(3)
        b.buttons([
            ("random_pose", None, iface_(RANDOM_POSE_BTN), "secondary", True),
            ("mirror_pose", None, iface_(MIRROR_POSE_BTN), "secondary", bool(snap.armature_name)),
        ], align="left", height=26)

    def _build_clothing(self, b, snap):
        g_choices = TOP_GARMENT_CHOICES if self.subject == "TOPS" else BOTTOM_GARMENT_CHOICES
        p_choices = TOP_POSE_CHOICES if self.subject == "TOPS" else BOTTOM_POSE_CHOICES
        b.paragraph(iface_(GARMENT_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("garment", [(k, iface_(l)) for k, l in g_choices], self.garment, width=b.inner)
        b.gap(4)
        b.paragraph(iface_(POSE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        self._choice(b, "body_pose", p_choices, self.body_pose)
        b.gap(3)
        b.disclosure("sec_limb", iface_(LIMB_SECTION), self.open_section == "LIMB")
        if self.open_section == "LIMB":
            b.gap(3)
            l_choices = LIMB_TOP_CHOICES if self.subject == "TOPS" else LIMB_BOTTOM_CHOICES
            b.segmented("active_limb", [(k, iface_(l)) for k, l in l_choices], self.active_limb, width=b.inner)
            b.gap(2)
            b.slider("slider", "limb_front", iface_(LIMB_FRONT_LABEL), self.limb_front, -45.0, 155.0, unit="°")
            b.gap(2)
            b.slider("slider", "limb_side", iface_(LIMB_SIDE_LABEL), self.limb_side, 0.0, 135.0, unit="°")
            b.gap(2)
            b.slider("slider", "limb_bend", iface_(LIMB_BEND_LABEL), self.limb_bend, 0.0, 135.0, unit="°")
            b.gap(2)
        b.gap(3)
        b.disclosure("sec_fabric", iface_(FABRIC_SECTION), self.open_section == "FABRIC")
        if self.open_section == "FABRIC":
            b.gap(3)
            if self.subject == "TOPS":
                b.paragraph(iface_(CUT_LABEL), 11.5, kit.MUTED, leading=1.2)
                b.gap(2)
                b.segmented("cut", [(k, iface_(l)) for k, l in CUT_CHOICES], self.cut, width=b.inner)
                b.gap(3)
                b.paragraph(iface_(FIT_LABEL), 11.5, kit.MUTED, leading=1.2)
                b.gap(2)
                b.segmented("fit", [(k, iface_(l)) for k, l in FIT_CHOICES], self.fit, width=b.inner)
                b.gap(3)
                if self.garment == "SHIRT":
                    b.slider("slider", "unbutton_top", iface_(UNBUTTON_LABEL), self.unbutton_top, 0, 7, unit="")
                    b.gap(2)
            else:
                if self.garment in ("PLEATED_SKIRT", "LONG_SKIRT"):
                    b.slider("slider", "skirt_length", iface_(LENGTH_LABEL), self.skirt_length, 0.0, 1.0, unit="")
                    b.gap(2)
                b.slider("slider", "wind_speed", iface_(WIND_SPD_LABEL), self.wind_speed, 0.0, 1.0, unit="")
                b.gap(2)
                b.paragraph(iface_(WIND_DIR_LABEL), 11.5, kit.MUTED, leading=1.2)
                b.gap(2)
                b.segmented("wind_dir", [(k, iface_(l)) for k, l in WIND_DIR_CHOICES], self.wind_dir, width=b.inner)
                b.gap(3)
            b.slider("slider", "stiffness", iface_(STIFF_LABEL), self.stiffness, 0.0, 1.0, unit="")
            b.gap(2)
            b.slider("slider", "creases", iface_(CREASE_LABEL), self.creases, 0.0, 1.0, unit="")
            b.gap(2)
        b.gap(4)
        has_g = bool(snap.garment_name)
        b.buttons([
            ("stage", None, iface_(SPAWN_BTN), "primary", True),
            ("upload_garment", None, iface_(UPLOAD_BTN), "secondary", True),
            ("live_pull", None, iface_(LIVE_PULL_BTN), "secondary", has_g),
        ], align="left", height=29)
        b.gap(3)
        b.buttons([
            ("use_selected", None, iface_(USE_SEL_BTN), "secondary", True),
            ("redrape", None, iface_(REDRAPE_BTN), "secondary", has_g),
            ("save_fold", None, iface_(SAVE_FOLD_BTN), "secondary", has_g),
        ], align="left", height=27)

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=15)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("garment_studio", b.pad, b.y, 34)
        tx = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=tx, width=b.width - tx - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s

        active = snap.garment_name or snap.hand_armature or snap.body_name
        chips = [(CHIP_DONE, iface_(CHIP_ACTIVE_STAGE, name=active)) if active else (CHIP_WARN, iface_(CHIP_ZERO_SETUP))]
        if snap.saved_folds:
            chips.append((CHIP_DONE, iface_(CHIP_FOLDS_SAVED, count=len(snap.saved_folds))))
        b.chips(chips)
        b.gap(3)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(4)

        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            nk = NOTICE_MAP.get(self.status[0], self.status[0])
            b.notice(nk, self.status[1], self.status[2])
            b.gap(4)

        b.paragraph(iface_(SUBJECT_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.segmented("subject", [(k, iface_(l)) for k, l in SUBJECT_CHOICES], self.subject, width=b.inner)
        b.gap(4)

        if self.subject == "HANDS":
            self._build_hands(b, snap)
        elif self.subject == "POSES":
            self._build_poses(b, snap)
        else:
            self._build_clothing(b, snap)

        b.gap(4)
        b.disclosure("sec_look", iface_(LOOK_SECTION), self.open_section == "LOOK")
        if self.open_section == "LOOK":
            b.gap(3)
            b.paragraph(iface_(SHADE_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.segmented("shading", [(k, iface_(l)) for k, l in SHADING_CHOICES], self.shading, width=b.inner)
            b.gap(3)
            if self.shading == "NOTAN":
                b.slider("slider", "shadow_threshold", iface_(SHADOW_TH_LABEL), self.shadow_threshold, 0.10, 0.90, unit="")
                b.gap(2)
            elif self.shading == "LINE_ART":
                b.slider("slider", "line_width_mm", iface_(LINE_W_LABEL), self.line_width_mm, 0.3, 3.5, unit="mm")
                b.gap(2)
            b.paragraph(iface_(LIGHT_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            self._choice(b, "lighting", LIGHT_PRESET_CHOICES, self.lighting)
            b.gap(3)
            views = HAND_VIEW_BUTTONS if self.subject == "HANDS" else CLOTH_VIEW_BUTTONS
            b.buttons([("view_preset", k, iface_(l), "secondary", True) for k, l in views], align="left", height=26)
            b.gap(3)
            b.buttons([
                ("apply_look", None, iface_(SHADE_LABEL), "secondary", True),
                ("capture_png", None, iface_(CAPTURE_BTN), "secondary", True),
            ], align="left", height=28)
            b.gap(3)
            b.buttons([
                ("export_pack", None, iface_(EXPORT_PACK_BTN), "secondary", True),
                ("export_multi_pack", None, iface_(EXPORT_MULTI_BTN), "secondary", True),
            ], align="left", height=26)
            b.gap(2)

        b.gap(5)
        b.buttons([("done", None, iface_(DONE), "ghost", True)], align="left", height=28)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def _payload(self, extra=None):
        p = {
            "subject": self.subject, "hand_mode": self.hand_mode, "hand_side": self.hand_side,
            "hand_style": self.hand_style, "hand_pose": self.hand_pose, "curl_scale": self.curl_scale,
            "finger": self.finger, "joint": self.joint, "finger_flex": self.finger_flex,
            "finger_spread": self.finger_spread, "finger_override_active": self._finger_override_active,
            "garment": self.garment, "cut": self.cut,
            "fit": self.fit, "body_pose": self.body_pose, "active_limb": self.active_limb,
            "pose_category": self.pose_category, "pose_id": self.pose_id,
            "pose_blend": self.pose_blend, "pose_mirror": self.pose_mirror,
            "limb_front": self.limb_front, "limb_side": self.limb_side, "limb_bend": self.limb_bend,
            "stiffness": self.stiffness,
            "creases": self.creases, "skirt_length": self.skirt_length, "unbutton_top": self.unbutton_top,
            "wind_speed": self.wind_speed, "wind_dir": self.wind_dir, "shading": self.shading,
            "shadow_threshold": self.shadow_threshold, "line_width_mm": self.line_width_mm,
            "lighting": self.lighting,
        }
        if extra:
            p.update(extra)
        return p

    def _dispatch(self, action, host, extra=None):
        self.error = ""
        ok, kind, title, body = self.source.apply(action, self._payload(extra), host)
        if ok:
            self.status, self.error = ((kind, title, body) if title else None), ""
        else:
            self.error, self.status = title, None

    def act(self, action, value, host):
        snap = self.source.snapshot()
        has_stage = bool(snap.garment_name or snap.hand_armature or snap.body_name)
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action in ("sec_fingers", "sec_limb", "sec_fabric", "sec_look"):
            key = {"sec_fingers": "FINGERS", "sec_limb": "LIMB", "sec_fabric": "FABRIC", "sec_look": "LOOK"}[action]
            self.open_section = "" if self.open_section == key else key
            self.open_choice = None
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
        elif action == "subject":
            self.subject = str(value)
            if self.subject == "TOPS":
                if self.garment not in TOP_GARMENT_KEYS:
                    self.garment = "SHIRT"
                if self.body_pose not in dict(TOP_POSE_CHOICES):
                    self.body_pose = "STAND"
                if self.active_limb not in dict(LIMB_TOP_CHOICES):
                    self.active_limb = "R_ARM"
            elif self.subject == "BOTTOMS":
                if self.garment not in BOTTOM_GARMENT_KEYS:
                    self.garment = "PLEATED_SKIRT"
                if self.body_pose not in dict(BOTTOM_POSE_CHOICES):
                    self.body_pose = "STAND"
                if self.active_limb not in dict(LIMB_BOTTOM_CHOICES):
                    self.active_limb = "R_LEG"
            self.open_choice = None
        elif action == "pose_category":
            self.pose_category = str(value)
            opts = starter_pose_choices(self.pose_category)
            if opts and not any(k == self.pose_id for k, _ in opts):
                self.pose_id = opts[0][0]
            self.open_choice = None
        elif action == "pose_id":
            self.pose_id = str(value)
            self.pose_mirror = False
            self.open_choice = None
            if snap.armature_name:
                self._dispatch("apply_pose", host)
        elif action == "mirror_pose":
            self.pose_mirror = not self.pose_mirror
            self.open_choice = None
            if snap.armature_name:
                self._dispatch("apply_pose", host)
        elif action == "random_pose":
            opts = starter_pose_choices(self.pose_category)
            if opts:
                self._rand_counter += 1
                self.pose_id = opts[(self._rand_counter * 7 + len(self.pose_id)) % len(opts)][0]
                self.pose_mirror = False
            self.open_choice = None
            if snap.armature_name:
                self._dispatch("apply_pose", host)
            else:
                self._dispatch("stage", host)
        elif action in ("hand_mode", "hand_side", "hand_style", "hand_pose", "finger", "joint",
                        "garment", "cut", "fit", "body_pose", "active_limb", "wind_dir", "shading", "lighting"):
            setattr(self, action, str(value))
            self.open_choice = None
            if action == "hand_pose":
                self._finger_override_active = False
                self.finger_flex = self.finger_spread = 0.0
                if snap.hand_armature:
                    self._dispatch("apply_pose", host)
            elif action == "body_pose":
                self.limb_front = self.limb_side = self.limb_bend = 0.0
                if snap.garment_name or snap.armature_name:
                    self._dispatch("apply_pose", host)
            elif action == "wind_dir" and snap.garment_name:
                self._dispatch("apply_pose", host)
            elif action in ("shading", "lighting") and has_stage:
                self._dispatch("apply_look", host)
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            skey = value[0] if isinstance(value, tuple) and len(value) == 2 else value
            if skey in ("finger_flex", "finger_spread"):
                self._finger_override_active = True
                if snap.hand_armature:
                    self._dispatch("apply_pose", host)
            elif skey == "curl_scale" and snap.hand_armature:
                self._dispatch("apply_pose", host)
            elif skey in ("limb_front", "limb_side", "limb_bend") and (snap.garment_name or snap.armature_name):
                self._dispatch("limb_pose", host)
            elif skey in ("unbutton_top", "wind_speed", "stiffness", "creases") and snap.garment_name:
                self._dispatch("apply_pose", host)
            elif skey in ("shadow_threshold", "line_width_mm") and has_stage:
                self._dispatch("apply_look", host)
        elif action in self.scene_actions:
            self.open_choice = None
            extra = {"camera_view": str(value)} if action == "view_preset" else None
            self._dispatch(action, host, extra)
        self._version += 1
        host.redraw()
