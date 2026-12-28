# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Universal Fields & Motion Graphics corner card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import (
    card_fold,
    card_keep_clear as keep,
    card_kit as kit,
    studio_card_controls as ctrl,
    studio_command_palette as pal,
)
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_, plural_

KIND = "mograph_fields"
WIDTH = 428

TITLE = n_("Fields & Motion Graphics")
SUBTITLE = n_("Stackable 3D falloff fields, Cloner & Effectors, Voronoi fracture, and 3D Motion Text.")
CHIP_NO_OBJ = n_("Select Mesh")
CLONER_LABEL = n_("Cloner Preset")
FIELD_TYPE_LABEL = n_("Field Falloff Shape")
EFFECTOR_LABEL = n_("Cloner Effector")
TEXT_FIELD_LABEL = n_("3D Motion Text")
TEXT_FIELD_PH = n_("Enter 3D text (e.g. ANGELO)")
COUNT_LABEL = n_("Clone Count")
RADIUS_LABEL = n_("Field Falloff Radius")
GIZMO_TOGGLE = n_("Live 3D Field Gizmos")
FIELDS_BTN = n_("Eval Field Stack")
CLONER_BTN = n_("Build Cloner")
FRACTURE_BTN = n_("Voronoi Fracture")
TEXT_BTN = n_("3D Motion Text")
AUDIO_SECTION = n_("Audio FFT Spectrum Engine")
AUDIO_PATH_LABEL = n_("Audio File (.wav / .mp3 / .ogg / .flac)")
AUDIO_PATH_PH = n_("Path to audio track")
AUDIO_PICK_BTN = n_("Pick Audio...")
AUDIO_BANDS_LABEL = n_("Frequency Bands")
AUDIO_MODE_LABEL = n_("Bake Target Channel")
AUDIO_ANALYZE_BTN = n_("Analyze FFT")
AUDIO_BIND_BTN = n_("Bind Audio Field")
AUDIO_BAKE_BTN = n_("Bake F-Curves")
AUDIO_UNBIND_BTN = n_("Unbind Audio")
AUDIO_BAND_CHOICES = (("8", "8"), ("16", "16"), ("32", "32"))
AUDIO_MODE_CHOICES = (
    ("SCALE_Z", n_("Scale Z")),
    ("LOCATION_Z", n_("Location Z")),
    ("LIGHT_ENERGY", n_("Light Power")),
    ("EMISSION_STRENGTH", n_("Emission")),
    ("CAMERA_SHAKE", n_("Camera Shake")),
)
DONE = n_("Done")

CLONER_CHOICES = (
    ("GRID", n_("3D Grid Cloner")),
    ("RADIAL", n_("Radial Ring")),
    ("LINEAR", n_("Linear Array")),
    ("HONEYCOMB", n_("Honeycomb Hex")),
    ("SURFACE", n_("Surface Distribute")),
    ("SPLINE_BEAD", n_("Spline Bead")),
    ("PARTITION", n_("Partition Grid")),
    ("STACK", n_("Bounding Stack")),
    ("PACKING", n_("2D/3D Packing")),
)
FIELD_CHOICES = (
    ("SPHERICAL", n_("Spherical")),
    ("LINEAR", n_("Linear")),
    ("BOX", n_("Box")),
    ("NOISE", n_("Noise")),
    ("AUDIO", n_("Audio Spectrum")),
    ("SPLINE", n_("Spline Distance")),
    ("OBJECT", n_("Object Proximity")),
    ("DECAY", n_("Decay")),
    ("DELAY", n_("Delay Spring")),
    ("FREEZE", n_("Freeze")),
)
EFFECTOR_CHOICES = (
    ("PLAIN", n_("Plain")),
    ("RANDOM", n_("Random")),
    ("STEP", n_("Step")),
    ("DELAY_SPRING", n_("Delay Spring")),
    ("TARGET_LOOKAT", n_("Target Look-At")),
    ("PUSH_APART", n_("Push-Apart")),
    ("SHADER", n_("Shader Noise")),
    ("FORMULA", n_("Formula Wave")),
)
COUNT_PRESETS = ((6, "6"), (64, "64"), (1000, "1K"), (10000, "10K"))
SLIDER_SPECS = {
    "clone_count": ("clone_count", 2, 10000, 16),
    "field_radius": ("field_radius", 0.5, 25.0, 0.5),
}
CHIP_DONE, CHIP_WARN, ERROR_KIND = "done", "needs_you", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    object_name: str = ""
    field_count: int = 0
    keep_clear: tuple = keep.NOTHING
    active_any_name: str = ""


class MoGraphFieldsCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "eval_fields", "build_cloner", "fracture", "motion_text",
        "audio_analyze", "audio_bind_field", "audio_bake_fcurves", "audio_unbind",
    })

    def __init__(self, source):
        self.source = source
        self.cloner_mode = "GRID"
        self.field_type = "SPHERICAL"
        self.effector_type = "PLAIN"
        self.clone_count = 6
        self.field_radius = 3.0
        self.show_gizmos = True
        self.audio_open = False
        self.audio_bands = "8"
        self.audio_mode = "SCALE_Z"
        self.text_field = FieldState(text="ANGELO")
        self.audio_field = FieldState(text="")
        self._fields = {"motion_text": self.text_field, "audio_path": self.audio_field}
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def editor_fields(self):
        return tuple(self._fields.values())

    def set_picked_audio(self, filepath):
        self.audio_field.text = str(filepath or "").strip()
        self.audio_field.editing = False
        self._version += 1

    def select_target_tab(self, target_tab):
        tok = str(target_tab or "").strip().upper()
        if tok in ("SOUND", "AUDIO", "AUDIO_SPECTRUM"):
            self.audio_open = True
        self.open_choice = None
        self._version += 1

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        return (
            snap.object_name, snap.active_any_name, snap.field_count, snap.keep_clear,
            self.cloner_mode, self.field_type, self.effector_type,
            self.clone_count, self.field_radius, self.show_gizmos, self.audio_open,
            self.audio_bands, self.audio_mode,
            self.text_field.text, self.text_field.editing,
            self.audio_field.text, self.audio_field.editing,
            self.open_choice, self.status, self.error, self.fold.folded, SESSION["anchor"], self._version, language(),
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
        b.heading(join([iface_(TITLE), snap.object_name or iface_(CHIP_NO_OBJ)], card_fold.SEPARATOR),
                  15, width=b.inner - 2 * 28 * b.s - 16 * b.s)
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("mograph_fields", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        b.chips([
            (CHIP_DONE if snap.object_name else CHIP_WARN, snap.object_name or iface_(CHIP_NO_OBJ)),
            (CHIP_DONE, plural_(snap.field_count, "{count} field", "{count} fields")),
        ])
        b.gap(4)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(5)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(5)
        elif self.status:
            kind, title, body = self.status
            b.notice(kind, title, body)
            b.gap(5)
        b.paragraph(iface_(CLONER_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("cloner_mode", [(k, iface_(l)) for k, l in CLONER_CHOICES], self.cloner_mode, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "cloner_mode", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(FIELD_TYPE_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("field_type", [(k, iface_(l)) for k, l in FIELD_CHOICES], self.field_type, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "field_type", close_action="choice_close")
        b.gap(3)
        b.paragraph(iface_(EFFECTOR_LABEL), 11.5, kit.MUTED, leading=1.2)
        b.gap(2)
        b.choice("effector_type", [(k, iface_(l)) for k, l in EFFECTOR_CHOICES], self.effector_type, "choice_open",
                 open=lambda: not self.fold.folded and self.open_choice == "effector_type", close_action="choice_close")
        b.gap(3)
        b.slider("slider", "clone_count", iface_(COUNT_LABEL), self.clone_count, 2, 10000, unit="")
        b.gap(2)
        b.buttons([
            ("count_preset", n_val, lbl, "primary" if self.clone_count == n_val else "secondary", True)
            for n_val, lbl in COUNT_PRESETS
        ], align="left", height=22)
        b.gap(2)
        b.slider("slider", "field_radius", iface_(RADIUS_LABEL), self.field_radius, 0.5, 25.0, unit=" m")
        b.gap(3)
        b.text_field("field", "motion_text", self.text_field, placeholder=iface_(TEXT_FIELD_PH), label=iface_(TEXT_FIELD_LABEL))
        b.gap(2)
        b.toggle("toggle_gizmos", None, iface_(GIZMO_TOGGLE), self.show_gizmos)
        b.gap(5)
        b.buttons([
            ("eval_fields", None, iface_(FIELDS_BTN), "secondary", bool(snap.object_name)),
            ("build_cloner", None, iface_(CLONER_BTN), "primary", bool(snap.object_name)),
        ], align="left", height=28)
        b.gap(4)
        b.buttons([
            ("fracture", None, iface_(FRACTURE_BTN), "secondary", bool(snap.object_name)),
            ("motion_text", None, iface_(TEXT_BTN), "secondary", bool(snap.object_name)),
        ], align="left", height=28)
        b.gap(4)
        b.disclosure("toggle_audio", iface_(AUDIO_SECTION), self.audio_open)
        if self.audio_open:
            b.gap(3)
            b.text_field("field", "audio_path", self.audio_field, placeholder=iface_(AUDIO_PATH_PH), label=iface_(AUDIO_PATH_LABEL))
            b.gap(3)
            b.paragraph(iface_(AUDIO_BANDS_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.segmented("audio_bands", [(k, l) for k, l in AUDIO_BAND_CHOICES], self.audio_bands, width=b.inner)
            b.gap(3)
            b.paragraph(iface_(AUDIO_MODE_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            b.choice("audio_mode", [(k, iface_(l)) for k, l in AUDIO_MODE_CHOICES], self.audio_mode, "choice_open",
                     open=lambda: not self.fold.folded and self.open_choice == "audio_mode", close_action="choice_close")
            b.gap(4)
            has_aud = bool(self.audio_field.text.strip())
            has_any = bool(snap.active_any_name or snap.object_name)
            b.buttons([
                ("browse_audio", None, iface_(AUDIO_PICK_BTN), "secondary", True),
                ("audio_analyze", None, iface_(AUDIO_ANALYZE_BTN), "secondary", has_aud),
                ("audio_bind_field", None, iface_(AUDIO_BIND_BTN), "secondary", has_aud and has_any),
            ], align="left", height=26)
            b.gap(3)
            b.buttons([
                ("audio_bake_fcurves", None, iface_(AUDIO_BAKE_BTN), "primary", has_aud and has_any),
                ("audio_unbind", None, iface_(AUDIO_UNBIND_BTN), "secondary", has_any),
            ], align="left", height=26)
        b.gap(4)
        b.buttons([("done", None, iface_(DONE), "secondary", True)], align="left", height=28)
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def key_event(self, event, host):
        if pal.card_field_key(self._fields, event):
            self._version += 1
            host.redraw()
            return True
        return False

    def act(self, action, value, host):
        if pal.card_field_act(self._fields, action, value):
            self.open_choice = None
            self._version += 1
            host.redraw()
            return
        pal.card_field_blur(self._fields)
        if action in ("collapse", "expand"):
            self.open_choice = None
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "choice_open":
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "cloner_mode":
            self.cloner_mode, self.open_choice = value, None
        elif action == "field_type":
            self.field_type, self.open_choice = value, None
        elif action == "effector_type":
            self.effector_type, self.open_choice = value, None
        elif action == "count_preset":
            self.clone_count = max(2, min(10000, int(value)))
        elif action == "toggle_gizmos":
            self.show_gizmos = not self.show_gizmos
        elif action == "toggle_audio":
            self.audio_open = not self.audio_open
        elif action == "audio_bands":
            self.audio_bands, self.open_choice = value, None
        elif action == "audio_mode":
            self.audio_mode, self.open_choice = value, None
        elif action == "browse_audio":
            self.open_choice = None
            ok, kind, title, body = self.source.browse_audio(host)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        elif ctrl.step_slider(self, action, value, SLIDER_SPECS):
            pass
        elif action in self.scene_actions:
            self.open_choice = None
            params = {
                "clone_count": int(self.clone_count),
                "field_radius": float(self.field_radius),
                "field_type": self.field_type,
                "effector_type": self.effector_type,
                "motion_text": self.text_field.text.strip() or "ANGELO",
                "audio_path": self.audio_field.text.strip(),
                "audio_bands": int(self.audio_bands),
                "audio_mode": self.audio_mode,
                "show_gizmos": self.show_gizmos,
            }
            ok, kind, title, body = self.source.apply(action, self.cloner_mode, host, params=params)
            if ok:
                self.status, self.error = ((kind, title, body), "")
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
