# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Takes & Render Overrides corner card (``card_host``): scene variations & batch render.

Imports NO ``bpy`` and NO ``numpy`` (host-tested in LTR & RTL).
"""

from dataclasses import dataclass

from . import card_fold, card_keep_clear as keep, card_kit as kit, ui_kit_field as field
from .ui_text import iface_, is_rtl, join, language, n_

KIND = "takes"
WIDTH = 430
PAGE_SIZE = 5

TITLE = n_("Takes & Overrides")
CHIP_BASE = n_("Base Scene")
CHIP_ACTIVE_TAKE = n_("Take: {name}")
CHIP_CAMERA = n_("Cam: {name}")
CHIP_NO_CAMERA = n_("No Camera")
CHIP_CYCLES = n_("Cycles")
CHIP_EEVEE = n_("EEVEE")
CHIP_WORKBENCH = n_("Workbench")
CHIP_ENGINE_OTHER = n_("Engine: {name}")
NAME_PLACEHOLDER = n_("Take name (e.g. Night Look, Clay Pass)")
NO_TAKES_HINT = n_("Capture the current scene or add a clay take to switch variations non-destructively.")
NEW_CURRENT_BTN = n_("Capture Take")
UPDATE_ACTIVE_BTN = n_("Update Active")
RENAME_BTN = n_("Rename")
CLAY_TAKE_BTN = n_("Add Clay Take")
RESTORE_BASE_BTN = n_("Restore Base")
BATCH_BTN = n_("Batch Render Marked ({count})")
BATCH_NONE = n_("No Marked Takes")
MARKED_TAG = n_("Marked")
UNMARKED_TAG = n_("Skip")
DELETE_TAKE_TIP = n_("Delete this take")
CONFIRM_DELETE_BTN = n_("Delete '{name}'?")
CANCEL_BTN = n_("Cancel")
PAGE_PREV_BTN = n_("Prev")
PAGE_NEXT_BTN = n_("Next")
PAGE_STATUS = n_("Page {page} / {pages}")
QUICK_SECTION = n_("Quick Take Presets")
ENGINE_LABEL = n_("Render Engine")
COLOR_LABEL = n_("Color Management")
RULE_LABEL = n_("Rule-Based Override")
ADD_RULE_TAKE_BTN = n_("Add Rule Take")
DONE = n_("Done")

ENGINE_CHOICES = (
    ("KEEP", n_("Keep Scene Engine")),
    ("CYCLES", n_("Cycles")),
    ("BLENDER_EEVEE", n_("EEVEE")),
    ("BLENDER_WORKBENCH", n_("Workbench")),
)

COLOR_CHOICES = (
    ("KEEP", n_("Keep Scene Color")),
    ("AGX_NONE", n_("AgX")),
    ("AGX_PUNCHY", n_("AgX Punchy")),
    ("AGX_HIGH_CONTRAST", n_("AgX High Contrast")),
    ("STANDARD", n_("Standard")),
)

RULE_PRESET_CHOICES = (
    ("NONE", n_("No Rule Override")),
    ("HIDE_LIGHTS", n_("Hide All Lights")),
    ("HIDE_BACKDROP", n_("Hide Backdrop Objects")),
    ("CLAY_MESHES", n_("Clay Override All Meshes")),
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
class TakeItem:
    """One take row displayed in the Takes card."""

    name: str
    marked: bool = True
    active: bool = False
    summary: str = ""


@dataclass(frozen=True)
class Snapshot:
    """Live scene state shown in the Takes & Overrides card."""

    active_take: str = ""
    takes: tuple = ()
    camera_name: str = ""
    render_engine: str = "CYCLES"
    keep_clear: tuple = keep.NOTHING

    @property
    def marked_count(self):
        return sum(1 for t in self.takes if t.marked)


class TakesCard(kit.BaseCard):
    kind, modal, priority, cancel_action, outside_dismisses = KIND, False, 30, "done", False
    drag_action = "move"
    scene_actions = frozenset({
        "capture_take", "update_active_take", "rename_take", "add_clay_take", "add_rule_take",
        "restore_base", "batch_render", "activate_take", "toggle_mark", "delete_take",
    })

    def __init__(self, source):
        self.source = source
        self.engine_choice = "KEEP"
        self.color_preset = "KEEP"
        self.rule_preset = "HIDE_BACKDROP"
        self.quick_open = False
        self.page = 0
        self.open_choice = None
        self.confirm_delete = None
        self.name_field = field.FieldState(text="", editing=False)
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
        state = self.source.snapshot()
        self.screen = state.keep_clear
        return (
            state.active_take, state.takes, state.camera_name, state.render_engine, state.keep_clear,
            self.engine_choice, self.color_preset, self.rule_preset, self.quick_open, self.page,
            self.open_choice, self.confirm_delete, self.name_field.text, self.name_field.caret(),
            self.name_field.editing, self.status, self.error, self.fold.folded, SESSION["anchor"],
            self._version, language(),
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
        if state.active_take:
            parts.append(state.active_take)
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

    @staticmethod
    def _engine_chip_label(engine_name):
        eng = str(engine_name or "").upper()
        if eng == "CYCLES":
            return iface_(CHIP_CYCLES)
        if eng in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
            return iface_(CHIP_EEVEE)
        if eng == "BLENDER_WORKBENCH":
            return iface_(CHIP_WORKBENCH)
        clean = str(engine_name or "").replace("_", " ").strip().title()
        return iface_(CHIP_ENGINE_OTHER, name=clean or "?")

    def _build_chips(self, b, state):
        chips = [
            (CHIP_DONE, iface_(CHIP_ACTIVE_TAKE, name=state.active_take))
            if state.active_take else (CHIP_PREVIEW, iface_(CHIP_BASE)),
            (CHIP_PREVIEW, iface_(CHIP_CAMERA, name=state.camera_name))
            if state.camera_name else (CHIP_WARN, iface_(CHIP_NO_CAMERA)),
            (CHIP_PREVIEW, self._engine_chip_label(state.render_engine)),
        ]
        b.chips(chips)

    def _build(self, view, scale, region_w, ui, state, folded=False):
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 40 * scale), ui, padding=16)
        if folded:
            return self._folded(b, state)

        top = b.y
        b.icon("takes", b.pad, b.y, 34)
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

        self._build_chips(b, state)
        b.gap(5)
        b.text_field("name_field", None, self.name_field, placeholder=iface_(NAME_PLACEHOLDER))
        b.gap(5)
        b.buttons([
            ("capture_take", None, iface_(NEW_CURRENT_BTN), "primary", True),
            ("update_active_take", None, iface_(UPDATE_ACTIVE_BTN), "secondary", bool(state.active_take)),
            ("rename_take", None, iface_(RENAME_BTN), "secondary",
             bool(state.active_take and self.name_field.text.strip())),
            ("restore_base", None, iface_(RESTORE_BASE_BTN), "secondary", bool(state.active_take)),
        ], align="left", height=28)
        b.gap(6)
        b.rule()
        b.gap(6)

        if not state.takes:
            b.notice(INFO_KIND, iface_(NO_TAKES_HINT))
        else:
            pages = max(1, (len(state.takes) + PAGE_SIZE - 1) // PAGE_SIZE)
            page = max(0, min(self.page, pages - 1))
            start = page * PAGE_SIZE
            for item in state.takes[start:start + PAGE_SIZE]:
                if self.confirm_delete == item.name:
                    b.buttons([
                        ("delete_take", item.name, iface_(CONFIRM_DELETE_BTN, name=item.name), "destructive", True),
                        ("delete_take_cancel", None, iface_(CANCEL_BTN), "secondary", True),
                    ], align="left", height=28)
                else:
                    label = item.name if not item.summary else f"{item.name} ({item.summary})"
                    mark_lbl = iface_(MARKED_TAG) if item.marked else iface_(UNMARKED_TAG)
                    b.buttons([
                        ("activate_take", item.name, label, "primary" if item.active else "secondary", True),
                        ("toggle_mark", item.name, mark_lbl, "secondary", True),
                        ("delete_take_arm", item.name, "×", "destructive", True),
                    ], align="left", height=28)
                    b.tip("delete_take_arm", item.name, DELETE_TAKE_TIP)
                b.gap(3)
            if pages > 1:
                b.buttons([
                    ("page_prev", None, iface_(PAGE_PREV_BTN), "secondary", page > 0),
                    ("page_next", None, iface_(PAGE_NEXT_BTN), "secondary", page + 1 < pages),
                ], align="left", height=26)
                b.paragraph(iface_(PAGE_STATUS, page=page + 1, pages=pages), 11.5, kit.MUTED, leading=1.2)

        b.gap(4)
        b.rule()
        b.gap(5)
        b.disclosure("toggle_quick", iface_(QUICK_SECTION), self.quick_open, size=12.5)
        if self.quick_open:
            b.gap(4)
            b.paragraph(iface_(ENGINE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "engine", ENGINE_CHOICES, self.engine_choice)
            b.gap(4)
            b.paragraph(iface_(COLOR_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "color_preset", COLOR_CHOICES, self.color_preset)
            b.gap(4)
            b.paragraph(iface_(RULE_LABEL), 12.0, kit.MUTED, x=b.pad, leading=1.2)
            b.gap(2)
            self._choice(b, "rule_preset", RULE_PRESET_CHOICES, self.rule_preset)
            b.gap(5)
            b.buttons([
                ("add_clay_take", None, iface_(CLAY_TAKE_BTN), "secondary", True),
                ("add_rule_take", self.rule_preset, iface_(ADD_RULE_TAKE_BTN), "secondary", self.rule_preset != "NONE"),
            ], align="left", height=30)

        b.gap(6)
        if state.marked_count > 0:
            b.buttons([(
                "batch_render", None, iface_(BATCH_BTN, count=state.marked_count), "secondary", True,
            )], align="left", height=32)
        else:
            b.paragraph(iface_(BATCH_NONE), 12.0, kit.MUTED, leading=1.25)

        b.gap(8)
        b.buttons([("done", None, iface_(DONE), "secondary", True)])
        b.collapse_button("collapse", False)
        b.close_button("done")
        return b

    def key_event(self, event, host):
        if self.fold.folded or not self.name_field.editing:
            return False
        clip = getattr(self.source, "clipboard", lambda: "")
        outcome = field.handle_event(self.name_field, event, clipboard=clip)
        if outcome in ("submit", "cancel"):
            self.name_field.editing = False
        elif outcome is None:
            return False
        self.name_field.text = self.name_field.text[:63]
        self._version += 1
        host.redraw()
        return True

    def act(self, action, value, host):
        if action == "name_field":
            self.open_choice, self.confirm_delete, self.name_field.editing = None, None, True
        elif action == "paste":
            clip = getattr(self.source, "clipboard", lambda: "")
            field.paste(self.name_field, str(clip() or "").strip())
            self.name_field.text = self.name_field.text[:63]
        elif action == "delete_take_arm":
            self.open_choice, self.name_field.editing = None, False
            self.confirm_delete = None if self.confirm_delete == value else value
        elif action == "delete_take_cancel":
            self.confirm_delete = None
        elif action in ("collapse", "expand"):
            self.open_choice = self.confirm_delete = None
            self.name_field.editing = False
            self.fold.toggle()
            SESSION["collapsed"] = self.fold.folded
        elif action == "toggle_quick":
            self.quick_open, self.open_choice, self.confirm_delete = not self.quick_open, None, None
            self.name_field.editing = False
        elif action == "page_prev":
            self.confirm_delete = None
            self.page = max(0, self.page - 1)
        elif action == "page_next":
            self.confirm_delete = None
            self.page += 1
        elif action == "choice_open":
            self.confirm_delete, self.name_field.editing = None, False
            self.open_choice = None if self.open_choice == value else value
        elif action == "choice_close":
            if value is None or self.open_choice == value:
                self.open_choice = None
        elif self.open_choice is not None and action in ("done", "close", "dismiss"):
            self.open_choice = None
        elif action in ("done", "close", "dismiss"):
            host.close("done")
            return
        elif action == "engine":
            self.engine_choice, self.open_choice = value, None
        elif action == "color_preset":
            self.color_preset, self.open_choice = value, None
        elif action == "rule_preset":
            self.rule_preset, self.open_choice = value, None
        elif action in self.scene_actions:
            self.open_choice = self.confirm_delete = None
            self.name_field.editing = False
            self.error = ""
            use_quick = self.quick_open or action in ("add_clay_take", "add_rule_take")
            ok, kind, title, body = self.source.apply(
                action, value,
                {
                    "engine_choice": self.engine_choice if use_quick else "KEEP",
                    "color_preset": self.color_preset if use_quick else "KEEP",
                    "rule_preset": self.rule_preset,
                    "take_name": self.name_field.text.strip(),
                },
                host,
            )
            if ok:
                self.status = (kind, title, body) if title else None
                self.error = ""
                if action in ("capture_take", "rename_take", "add_clay_take", "add_rule_take") and self.name_field.text.strip():
                    self.name_field.text = ""
            else:
                self.error, self.status = title, None
        self._version += 1
        host.redraw()
