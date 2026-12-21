# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-Token Reusable Agent Macros floating card (NO_NUMPY_OK)."""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, studio_command_palette as pal
from .ui_kit_field import FieldState
from .ui_text import iface_, is_rtl, join, language, n_, plural_

KIND = "agent_macros"
WIDTH = 440

TITLE = n_("Agent Macros")
SUBTITLE = n_("Turn any verified AI sequence into a deterministic zero-token pipeline button for 1 or 100+ assets.")
CHIP_ZERO_TOKEN = n_("0 LLM tokens on replay")
CHIP_RECORDED = n_("Last AI turn: {count} steps ready")
NAME_LABEL = n_("Macro Name")
NAME_PH = n_("e.g. Game Asset Prep (Retopo + UV + Bake)")
MACRO_LABEL = n_("Saved Macro")
FOLDER_LABEL = n_("Batch Asset Folder (100+ files)")
FOLDER_PH = n_("Folder of .glb / .obj / .usd / .blend assets")
OUT_LABEL = n_("Batch Output Folder")
OUT_PH = n_("Project Exports/Macros folder")
SAVE_BTN = n_("Save Last AI Sequence")
RUN_BTN = n_("Run on Selected (0 Tokens)")
BATCH_BTN = n_("Batch Run Folder")
DELETE_BTN = n_("Delete Macro")
DONE = n_("Done")

CHIP_DONE, CHIP_WARN, ERROR_KIND = "done", "needs_you", "error"  # i18n: status kinds
SESSION = {"collapsed": None, "anchor": None}


def place_at(builder, region_w, region_h, anchor):
    s, width, height, margin = builder.s, builder.width, builder.height(), 8 * builder.s
    x = min(max(anchor[0], margin), max(region_w - width - margin, margin))
    top = min(max(region_h - anchor[1], min(height + margin, region_h - 10 * s)), region_h - margin)
    return builder.place(x, top, False, (region_w, region_h))


@dataclass(frozen=True)
class Snapshot:
    mesh_name: str = ""
    selected_count: int = 0
    recorded_steps: int = 0
    macros: tuple = ()
    keep_clear: tuple = keep.NOTHING
    default_output_dir: str = ""


class AgentMacroCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({"save_last", "run_selected", "batch_run", "delete_macro"})

    def __init__(self, source):
        self.source = source
        self.selected_macro = ""
        self.name_field = FieldState()
        self.folder_field = FieldState()
        self.output_field = FieldState()
        self._fields = {
            "name": self.name_field,
            "folder": self.folder_field,
            "output": self.output_field,
        }
        self._seeded_output = False
        self.open_choice = None
        self.status = None
        self.error = ""
        self._version = 0
        self.fold = card_fold.Fold(SESSION["collapsed"])
        self.screen = keep.NOTHING
        self.region_h = 0

    def editor_fields(self):
        return tuple(self._fields.values())

    def drag(self, x, top):
        SESSION["anchor"] = (x, self.region_h - top)

    def undrag(self):
        SESSION["anchor"] = None

    def _sync_defaults(self, snap):
        if not self._seeded_output and not self.output_field.text and snap.default_output_dir:
            self.output_field.text = snap.default_output_dir
            self._seeded_output = True
        names = [m[0] for m in snap.macros]
        if names and self.selected_macro not in names:
            self.selected_macro = names[0]
        elif not names:
            self.selected_macro = ""

    def version(self):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self._sync_defaults(snap)
        return (
            snap.mesh_name, snap.selected_count, snap.recorded_steps, snap.macros,
            self.selected_macro, self.name_field.text, self.name_field.editing,
            self.folder_field.text, self.folder_field.editing,
            self.output_field.text, self.output_field.editing,
            self.open_choice, self.status, self.error, self.fold.folded,
            SESSION["anchor"], self._version, language(),
        )

    def layout(self, view, region_w, region_h, scale, ui):
        snap = self.source.snapshot()
        self.screen = snap.keep_clear
        self.region_h = region_h
        self._sync_defaults(snap)
        anchor = SESSION["anchor"]
        return card_fold.layout(
            self.fold,
            lambda size, folded: self._build(view, size, region_w, ui, snap, folded),
            region_w, region_h, scale, self.screen, is_rtl(),
            anchored=(lambda b: place_at(b, region_w, region_h, anchor)) if anchor else None,
        )

    def _folded(self, b, snap):
        b.heading(
            join([iface_(TITLE), plural_(len(snap.macros), "{count} macro", "{count} macros")], card_fold.SEPARATOR),
            15, width=b.inner - 2 * 28 * b.s - 16 * b.s,
        )
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand")
        b.collapse_button("collapse", True)
        b.close_button("done")
        return b

    def _build(self, view, scale, region_w, ui, snap, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, snap)
        top = b.y
        b.icon("v30_pipeline", b.pad, b.y, 34)
        text_x = b.pad + 44 * b.s
        b.paragraph(iface_(TITLE), 16.5, kit.TEXT, x=text_x, width=b.width - text_x - b.pad - 56 * b.s, leading=1.25)
        b.header_bottom = max(b.y, top + 34 * b.s)
        b.title_handle(self.drag_action, b.header_bottom, click=None)
        b.y = b.header_bottom + 4 * b.s
        b.chips([
            (CHIP_DONE, iface_(CHIP_ZERO_TOKEN)),
            (CHIP_DONE if snap.recorded_steps else CHIP_WARN, iface_(CHIP_RECORDED, count=snap.recorded_steps)),
        ])
        b.gap(4)
        b.paragraph(iface_(SUBTITLE), 11.5, kit.MUTED, leading=1.2)
        b.gap(5)
        if self.error:
            b.notice(ERROR_KIND, self.error)
            b.gap(4)
        elif self.status:
            b.notice(self.status[0], self.status[1], "")
            b.gap(4)

        b.text_field("field", "name", self.name_field, placeholder=iface_(NAME_PH), label=iface_(NAME_LABEL))
        b.gap(4)
        b.buttons([("save_last", None, iface_(SAVE_BTN), "primary", snap.recorded_steps > 0)], align="left", height=28)
        b.gap(5)

        if snap.macros:
            b.paragraph(iface_(MACRO_LABEL), 11.5, kit.MUTED, leading=1.2)
            b.gap(2)
            choices = [(m[0], f"{m[0]} ({m[1]} steps)") for m in snap.macros]
            b.choice(
                "macro", choices, self.selected_macro or choices[0][0], "choice_open",
                open=lambda: not self.fold.folded and self.open_choice == "macro", close_action="choice_close",
            )
            b.gap(4)
            b.buttons([
                ("run_selected", None, iface_(RUN_BTN), "primary", bool(self.selected_macro)),
                ("delete_macro", None, iface_(DELETE_BTN), "secondary", bool(self.selected_macro)),
            ], align="left", height=28)
            b.gap(5)
            b.text_field("field", "folder", self.folder_field, placeholder=iface_(FOLDER_PH), label=iface_(FOLDER_LABEL))
            b.gap(3)
            b.text_field("field", "output", self.output_field, placeholder=iface_(OUT_PH), label=iface_(OUT_LABEL))
            b.gap(4)
            b.buttons([("batch_run", None, iface_(BATCH_BTN), "secondary", bool(self.selected_macro))], align="left", height=28)

        b.gap(5)
        b.buttons([("done", None, iface_(DONE), "secondary", True)], align="left", height=26)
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
        elif action == "macro":
            self.selected_macro, self.open_choice = str(value or ""), None
        elif action in self.scene_actions:
            self.open_choice = None
            ok, level, msg = self.source.apply(
                action,
                macro_name=self.selected_macro,
                new_name=self.name_field.text,
                folder=self.folder_field.text,
                output_dir=self.output_field.text,
                host=host,
            )
            if ok:
                self.error = ""
                self.status = (level, msg)
                if action == "save_last" and self.name_field.text.strip():
                    self.selected_macro = self.name_field.text.strip()
                    self.name_field.text = ""
            else:
                self.error, self.status = msg, None
        self._version += 1
        host.redraw()
