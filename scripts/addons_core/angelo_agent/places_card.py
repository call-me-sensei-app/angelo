# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Startup Places card and project folder operators (``card_host``, modal).

Artists choose four clear folders on first open — Working Files & Models, Renders, Exports and
References — and can reopen the card anytime via ``angelo.places_card``. Persistence, validation
and write-root confinement live in ``places_store`` and are re-exported here.
"""

import sys

try:
    import bpy
    from bpy.props import BoolProperty, EnumProperty, StringProperty
    from bpy.types import Operator
except ImportError:
    bpy = None
    Operator = object
    BoolProperty = EnumProperty = StringProperty = lambda **_kw: None

from . import card_kit as kit, firstlaunch_controls as fc, places_store as store, ui_tokens as tokens
from .places_store import (  # noqa: F401 - re-exported public API
    ERR_EMPTY,
    ERR_HIDDEN_OR_CONFIG,
    ERR_INVALID,
    ERR_RELATIVE,
    ERR_TOO_BROAD,
    PLACE_KEYS,
    READ_ONLY_KEYS,
    ROLE_HINTS,
    ROLE_SUBDIRS,
    ROLE_TITLES,
    STATE_FILE,
    WRITABLE_KEYS,
    _format_error,
    apply_approved_places,
    approved_places,
    approved_write_roots,
    default_places_paths,
    is_approved_write_path,
    load_places,
    place_for,
    places_config_path,
    places_configured,
    sync_saved_places,
    validate_place_path,
    validate_places,
)
from .ui_text import iface_, n_

WIDTH = 580
TITLE = n_("Choose project folders")
SUBTITLE = n_("Choose where Angelo saves renders, exports, project working files and references.")
CONFINEMENT_NOTE = n_("Agent file writes stay confined to the folders you approve here. Reference folders stay read-only.")
CHOOSE = n_("Choose…")
RECOMMENDED = n_("Use Recommended Folders")
SAVE_CONTINUE = n_("Save & Continue")
SAVED_NOTICE = n_("Approved project folders saved. Agent writes stay confined to them.")

_PENDING_CARD = None       # Draft card state held while Blender's folder browser is open.


def _reset_for_tests():
    global _PENDING_CARD
    _PENDING_CARD = None
    store._reset_for_tests()


class Effects:
    """Host bridge for ``PlacesCard``; tests substitute a pure recorder."""

    def __init__(self, state_dir=None):
        self.state_dir = state_dir

    def initial_places(self):
        return load_places(state_dir=self.state_dir, defaults=True)["places"]

    def recommended_places(self):
        return default_places_paths()

    def validate(self, role, path):
        return validate_place_path(role, path)

    def apply(self, places):
        bpy_mod = sys.modules.get("bpy")
        return apply_approved_places(places, state_dir=self.state_dir, bpy_module=bpy_mod)

    def pick_folder(self, role, current_path, card, host):
        global _PENDING_CARD
        bpy_mod = sys.modules.get("bpy")
        if bpy_mod is None or not hasattr(bpy_mod, "ops"):
            return False
        _PENDING_CARD = {"places": dict(card.places), "finished": card.finished, "effects": card.effects}
        window = host.window() if host is not None and callable(getattr(host, "window", None)) else None
        host.close("picking")
        from . import splash_setup

        def _invoke():
            bpy_mod.ops.angelo.places_pick_folder('INVOKE_DEFAULT', role=role, directory=current_path or "")

        if window is not None:
            splash_setup.after_close(window, _invoke)
        else:
            _invoke()
        return True


def _elide(b, text, width, size):
    from . import canvas_rtl
    return canvas_rtl.elide(text, lambda value: b.measure(value, size * b.s), width)


class PlacesCard(kit.BaseCard):
    kind, modal, priority = "places", True, 88
    pictures = property(lambda self: fc.banner_pictures())
    cancel_action, default_action, outside_dismisses = "escape", "save", False
    retry_when_lost = False

    def __init__(self, effects=None, finished=None, *, places=None):
        self.effects = effects if effects is not None else Effects()
        self.finished = finished if finished is not None else (lambda _outcome: None)
        initial = places if isinstance(places, dict) else self.effects.initial_places()
        defaults = self.effects.recommended_places()
        self.places = {role: str(initial.get(role) or defaults[role]) for role in PLACE_KEYS}
        self.error = ""
        self.outcome = None
        self._version = 0

    def version(self):
        return (self._version, self.error, tuple(self.places.get(role, "") for role in PLACE_KEYS))

    def layout(self, view, region_w, region_h, scale, ui):
        def plan(size):
            builder = self._build(view, size, region_w, ui)
            builder.limit(region_h - 32 * size)
            top = min((region_h + builder.height()) / 2, region_h - 10 * builder.s)
            return builder.place((region_w - builder.width) / 2, top, True, (region_w, region_h))
        return kit.fit(plan, region_w, region_h, scale)

    def _build(self, view, s, region_w, ui):
        width = min(WIDTH * s, region_w - 32 * s)
        b = fc.Builder(view, s, width, ui, padding=28)
        width = b.width
        banner_h = width * fc.BANNER_ASPECT
        b.custom(0, 0, width, banner_h, fc.banner, fc.banner_ready())
        b.y = banner_h * 0.28
        b.paragraph(iface_(TITLE), 24, tokens.OVERLAY_TEXT, width=width * 0.64, leading=1.25)
        b.paragraph(iface_(SUBTITLE), 13.0, tokens.OVERLAY_SUBTITLE, width=width * 0.60, leading=1.45)
        b.y = max(b.y + 10 * s, banner_h + 20 * s)
        b.scroll_begin("places")
        b.notice("info", iface_(CONFINEMENT_NOTE))
        b.gap(12)
        for role in PLACE_KEYS:
            self._folder_row(b, role)
            b.gap(8)
        if self.error:
            b.gap(4)
            b.notice("error", self.error)
            b.gap(8)
        b.scroll_end()
        b.gap(16)
        b.buttons(
            [("save", None, iface_(SAVE_CONTINUE), "primary", True)],
            left=[("recommended", None, iface_(RECOMMENDED), "secondary", True)],
            size=14,
            height=40,
        )
        b.close_button("escape", on_dark=True)
        return b

    def _folder_row(self, b, role):
        s = b.s
        top = b.y
        btn_label = iface_(CHOOSE)
        btn_w = max(84 * s, b.measure(btn_label, 12.5 * s) + 28 * s)
        btn_h = 30 * s
        inner_pad = 14 * s
        text_w = max(120 * s, b.inner - 2 * inner_pad - btn_w - 12 * s)
        title = iface_(ROLE_TITLES[role])
        hint = iface_(ROLE_HINTS[role])
        shown_path = _elide(b, self.places.get(role, ""), text_w, 12.0)
        title_lines = b.lines(title, text_w, tokens.TYPE_BODY * s)
        hint_lines = b.lines(hint, text_w, tokens.TYPE_SMALL * s)
        path_lines = b.lines(shown_path, text_w, 12.0 * s, mono=True)
        content_h = (
            len(title_lines) * tokens.TYPE_BODY * 1.4
            + len(hint_lines) * tokens.TYPE_SMALL * 1.4
            + len(path_lines) * 12.0 * 1.45
        ) * s
        height = max(content_h + 22 * s, btn_h + 20 * s)
        b.custom(b.pad, top, b.inner, height, fc.row_panel, role in WRITABLE_KEYS)
        b.y = top + 11 * s
        b.paragraph(title, tokens.TYPE_BODY, kit.TEXT, x=b.pad + inner_pad, width=text_w, leading=1.4)
        b.paragraph(hint, tokens.TYPE_SMALL, kit.MUTED, x=b.pad + inner_pad, width=text_w, leading=1.4)
        b.paragraph(shown_path, 12.0, tokens.SUBTITLE, x=b.pad + inner_pad, width=text_w, leading=1.45, mono=True)
        btn_x = b.pad + b.inner - inner_pad - btn_w
        btn_y = top + (height - btn_h) / 2
        b.items.append(("button", btn_x, btn_y, btn_w, btn_h, btn_label, "secondary", "pick", role, True, 12.5 * s))
        b.hits.append((btn_x, btn_y, btn_w, btn_h, "pick", role))
        b.focus.append(("pick", role))
        b.y = top + height

    def set_folder(self, role, path):
        resolved, error = self.effects.validate(role, path)
        if error is not None:
            self.error = _format_error(error[0], error[1])
            self._version += 1
            return False
        self.places[role] = resolved
        self.error = ""
        self._version += 1
        return True

    def act(self, action, value, host):
        if action == "recommended":
            self.places = dict(self.effects.recommended_places())
            self.error = ""
            self._version += 1
        elif action == "pick" and value in PLACE_KEYS:
            self.error = ""
            self.effects.pick_folder(value, self.places.get(value, ""), self, host)
            return
        elif action == "set_folder" and isinstance(value, (tuple, list)) and len(value) == 2:
            self.set_folder(value[0], value[1])
        elif action == "save":
            try:
                self.effects.apply(self.places)
            except (OSError, ValueError) as err:
                self.error = str(err)
                self._version += 1
            else:
                self.error = ""
                self.outcome = "save"
                host.close("done")
                return
        elif action == "escape":
            self.outcome = "skip"
            host.close("skip")
            return
        host.redraw()

    def closed(self, how):
        if how == "picking":
            return
        self.finished(self.outcome if how in {"done", "skip"} else how)


def _on_load_post(*_args):
    sync_saved_places(bpy_module=sys.modules.get("bpy"))


_on_load_post._bpy_persistent = True


_ROLE_ITEMS = [(role, ROLE_TITLES[role], ROLE_HINTS[role]) for role in PLACE_KEYS]


class ANGELO_OT_places_card(Operator):
    bl_idname = "angelo.places_card"
    bl_label = "Project Folders"
    bl_description = "Choose where Angelo saves renders, exports, project working files and references"

    def execute(self, context):
        from . import splash_setup
        splash_setup.open_places(context.window, welcome=False)
        return {'FINISHED'}


class ANGELO_OT_places_pick_folder(Operator):
    bl_idname = "angelo.places_pick_folder"
    bl_label = "Choose Project Folder"
    bl_description = "Select an approved project folder for Angelo"
    bl_options = {'INTERNAL'}
    grant_browse = True

    role: EnumProperty(name="Folder Role", items=_ROLE_ITEMS, default="working", options={'SKIP_SAVE'})
    directory: StringProperty(name="Directory", subtype='DIR_PATH', options={'SKIP_SAVE'})
    filter_folder: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})

    def consent_target(self, context):
        return None

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def _reopen(self, context, places, error_text=""):
        global _PENDING_CARD
        pending = _PENDING_CARD
        _PENDING_CARD = None
        from . import splash_setup
        effects = pending["effects"] if pending else Effects()
        finished = pending["finished"] if pending else (lambda _outcome: None)
        card = PlacesCard(effects, finished, places=places)
        card.error = error_text
        splash_setup._show(card, context.window, "places")

    def execute(self, context):
        pending = _PENDING_CARD
        places = dict(pending["places"]) if pending else load_places(defaults=True)["places"]
        picked = self.directory.rstrip("/\\") or self.directory
        resolved, error = validate_place_path(self.role, picked)
        if error is not None:
            self.report({'WARNING'}, _format_error(error[0], error[1], report=True))
            self._reopen(context, places, error_text=_format_error(error[0], error[1]))
            return {'CANCELLED'}
        places[self.role] = resolved
        self._reopen(context, places)
        return {'FINISHED'}

    def cancel(self, context):
        if _PENDING_CARD is not None:
            self._reopen(context, dict(_PENDING_CARD["places"]))


if bpy is not None:
    from . import grant_guard
    grant_guard.guard(ANGELO_OT_places_pick_folder)
    CLASSES = (ANGELO_OT_places_card, ANGELO_OT_places_pick_folder)
else:
    CLASSES = ()


def register():
    if bpy is not None:
        from . import app_hooks
        for cls in CLASSES:
            bpy.utils.register_class(cls)
        app_hooks.add_handler(bpy.app.handlers.load_post, _on_load_post)
        sync_saved_places(bpy_module=bpy)


def unregister():
    if bpy is not None:
        from . import app_hooks
        app_hooks.remove_handler(bpy.app.handlers.load_post, _on_load_post)
        for cls in reversed(CLASSES):
            bpy.utils.unregister_class(cls)
