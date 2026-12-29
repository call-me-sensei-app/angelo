# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The first-launch setup card: language, look and Blender settings, then Continue (``card_host``, modal).

It replaces Blender's Quick Setup form with the same effects (``splash_setup`` sequences it): the language and
look apply as they are chosen, so the card itself switches language; "Use my Blender settings" brings the earlier
settings ``settings_import`` finds (an earlier Angelo version's, else stock Blender's own folder) when Continue is
pressed, and its note names that app and version; the mouse-select and Spacebar choices sit behind a disclosure
under it. The import keeps the language and look chosen here, and the mouse and Spacebar choices when they were
changed (``keymap_choices``). Continue saves the preferences (the import saves its own) and the welcome screen
follows. Escape closes an open language list, then skips setup without saving, as clicking away from Blender's
Quick Setup did.

Layout is pure (host-testable with a fake view); ``act`` changes Blender preferences through ``Effects``.
"""

from . import card_kit as kit, firstlaunch_controls as fc, settings_import as si, ui_tokens as tokens, workspace_focus as wf
from .ui_text import iface_, n_
from .rna_fields import property_declarations

WIDTH = 540
TITLE = n_("Set up Angelo")
SUBTITLE = n_("Choose a language, look and workspace focus. You can change any of them later.")
LANGUAGE, LOOK = n_("Language"), n_("Look", "Angelo")  # Blender's "Look" is a verb in some catalogues.
FOCUS = n_("Focus", "Angelo")
FOCUS_NOTE = n_("Prioritizes matching studios and starter shortcuts; every tool stays searchable.")
DARK, LIGHT = n_("Angelo Dark"), n_("Angelo Light")
# Under the Look row while Light is chosen: editors, chat and cards switch to Light while the 3D viewport stays dark
# for scene-contrast clarity (updated once cards and chat gained full Light-mode theming).
LIGHT_NOTE = n_("Editors, chat and cards turn light; the 3D viewport stays dark for contrast.")
IMPORT = n_("Use my Blender settings")
IMPORT_ANGELO = n_("Use my earlier Angelo settings")
IMPORT_NOTE = n_("Brings over your preferences, shortcuts and add-ons from {app} {version}")
IMPORT_NONE = n_("No earlier Blender settings were found on this computer")
IMPORT_SHARED = n_("Angelo already uses the settings folder set for Blender")
# Linux only, for an install that is not in this person's apps menu yet (linux_apps_menu): on by default, as the
# Windows installer adds Angelo to the Start menu; switching it off is the "Not now" (Preferences > System later).
APPS_MENU = n_("Add Angelo to your apps menu")
APPS_MENU_NOTE = n_("Its icon in your launcher, and .blend files open in Angelo")
OPTIONS = n_("Mouse and Spacebar")
SELECT, SELECT_LEFT, SELECT_RIGHT = n_("Select with"), n_("Left click"), n_("Right click")
SPACE, SPACE_PLAY, SPACE_TOOLS, SPACE_SEARCH = n_("Spacebar"), n_("Play"), n_("Tools"), n_("Search")
CONTINUE = n_("Continue")
NEXT_PLACES = n_("Next: choose your approved project folders for renders, exports and working files.")

# Angelo's 21 interface languages, each in its own name (never translated). Codes are Blender's locale prefixes.
LANGUAGES = (
    ("en_US", "English"), ("ar", "العربية"), ("de", "Deutsch"), ("es", "Español"), ("fr", "Français"),  # i18n: each language in its own name
    ("hi", "हिन्दी"), ("id", "Bahasa Indonesia"), ("it", "Italiano"), ("ja", "日本語"), ("ko", "한국어"),  # i18n: each language in its own name
    ("nl", "Nederlands"), ("pl", "Polski"), ("pt_PT", "Português"), ("pt_BR", "Português do Brasil"),  # i18n: each language in its own name
    ("ru", "Русский"), ("sv", "Svenska"), ("th", "ไทย"), ("tr", "Türkçe"), ("vi", "Tiếng Việt"),  # i18n: each language in its own name
    ("zh_HANS", "简体中文"), ("zh_HANT", "繁體中文"),  # i18n: each language in its own name
)
LOOKS = (("dark", DARK, fc.SWATCH_DARK), ("light", LIGHT, fc.SWATCH_LIGHT))
SELECTS = (("LEFT", SELECT_LEFT), ("RIGHT", SELECT_RIGHT))
SPACES = (("PLAY", SPACE_PLAY), ("TOOL", SPACE_TOOLS), ("SEARCH", SPACE_SEARCH))


# The two looks are Angelo's bundled theme presets (scripts/presets/interface_theme), named as the card names them.
LOOK_PRESETS = {"dark": "Angelo_Dark", "light": "Angelo_Light"}


def look_preset_path(bpy, look):
    """The bundled preset file for ``look``: the app's own scripts first, then any preset folder (a development
    run with an overridden scripts folder)."""
    import os
    name = LOOK_PRESETS[look] + ".xml"
    bundled = bpy.utils.system_resource('SCRIPTS', path=os.path.join("presets", "interface_theme", name))
    if bundled and os.path.isfile(bundled):
        return bundled
    return next((os.path.join(folder, name) for folder in bpy.utils.preset_paths("interface_theme")
                 if os.path.isfile(os.path.join(folder, name))), None)


def resolve(code, identifiers):
    """Blender's language identifier for one of ``LANGUAGES`` (``ar`` -> ``ar_EG``), or None when not built in."""
    if code in identifiers:
        return code
    return next((i for i in identifiers if i.split("_")[0] == code.split("_")[0] and "_" not in code), None)


def native_name(identifier):
    return next((name for code, name in LANGUAGES if identifier == code or identifier.split("_")[0] == code), identifier)


class Effects:
    """What the card changes in Blender; a fixture or host test swaps it for a recorder."""

    def __init__(self):
        import bpy
        self.bpy = bpy

    def languages(self):
        prop = property_declarations(self.bpy.context.preferences.view.bl_rna)["language"]
        ids = [item.identifier for item in prop.enum_items]
        return [(identifier, name) for identifier, name in ((resolve(c, ids), n) for c, n in LANGUAGES) if identifier]

    def language(self):
        return self.bpy.context.preferences.view.language

    def set_language(self, identifier):
        self.bpy.context.preferences.view.language = identifier

    def look(self):
        """The theme preset last applied: its file, saved with the preferences, else the presets menu's label."""
        import os
        filepath = self.bpy.context.preferences.themes[0].filepath
        name = os.path.splitext(os.path.basename(filepath))[0] if filepath else \
            self.bpy.types.USERPREF_MT_interface_theme_presets.bl_label.replace(" ", "_")
        return "light" if name == LOOK_PRESETS["light"] else "dark"

    def set_look(self, look):
        """Apply Angelo's own bundled preset, never a same-named file among the person's (imported) presets."""
        path = look_preset_path(self.bpy, look)
        if path:
            self.bpy.ops.script.execute_preset(filepath=path, menu_idname="USERPREF_MT_interface_theme_presets")
            from . import font_watch
            font_watch.check()   # A theme reloads Blender's fonts: rebind the card's now, not at the next poll.

    def keymap(self):
        return self.bpy.context.window_manager.keyconfigs.active.preferences

    def get(self, name, default):
        prefs = self.keymap()
        return getattr(prefs, name, default) if prefs is not None else default

    def set(self, name, value):
        prefs = self.keymap()
        if prefs is not None and hasattr(prefs, name):
            setattr(prefs, name, value)

    def apps_menu_offer(self):
        """Whether to offer adding this install to the Linux apps menu (``linux_apps_menu``)."""
        from . import linux_apps_menu
        return linux_apps_menu.offer(self.bpy.app.binary_path)

    def add_to_apps_menu(self):
        from . import linux_apps_menu
        linux_apps_menu.register_async(self.bpy.app.binary_path)

    def import_source(self):
        """``(settings_import.Source or None, reason)``: the earlier settings "Use my Blender settings" brings."""
        from . import settings_import_apply
        return settings_import_apply.find_source()

    def workspace_focus(self):
        return wf.active_profile_id()

    def set_workspace_focus(self, profile_id):
        wf.set_active_profile(profile_id)
        try:
            from . import custom_shelves_store
            path = custom_shelves_store.shelves_config_path()
            if profile_id != wf.DEFAULT_PROFILE_ID and not path.is_file():
                custom_shelves_store.save_shelves(wf.starter_shelves_config_for(profile_id))
        except Exception:
            pass


class SetupCard(kit.BaseCard):
    kind, modal, priority = "setup", True, 90
    pictures = property(lambda self: fc.banner_pictures())
    cancel_action, default_action, outside_dismisses = "escape", "continue", False
    retry_when_lost = False

    def __init__(self, effects, finished, *, show_places_hint=False):
        self.effects, self.finished = effects, finished
        self.menu_open = self.focus_open = self.options_open = self.use_blender = False
        self.focus = wf.get_profile(getattr(effects, "workspace_focus", lambda: wf.DEFAULT_PROFILE_ID)()).id
        self.source, self.source_reason = effects.import_source()
        self.offer_menu = self.add_menu = bool(getattr(effects, "apps_menu_offer", lambda: False)())
        self.show_places_hint = bool(show_places_hint)
        self.keymap_choices = {}   # Mouse and Spacebar choices changed here: kept over an import's.
        self.outcome = None
        self.settled = 0   # Bumped after a theme change, once Blender has reloaded its interface fonts.

    def version(self):
        e = self.effects
        return (self.settled, self.menu_open, self.focus_open, self.focus, self.options_open, self.use_blender,
                self.add_menu, e.language(), e.look(),
                e.get("select_mouse", "LEFT"), e.get("spacebar_action", "PLAY"))

    def layout(self, view, region_w, region_h, scale, ui):
        def plan(size):
            builder = self._build(view, size, region_w, ui, region_h=region_h)
            # Placed as if Light's note were shown, whichever look is chosen: choosing a look never moves the card,
            # so the Look row stays under the pointer (a centred card shifted it by half the note's height and the
            # next click on Dark missed: 1.0.5 first_launch_frames).
            tall = builder if self.effects.look() == "light" else self._build(view, size, region_w, ui, note=True,
                                                                              region_h=region_h)
            top = min((region_h + tall.height()) / 2, region_h - 10 * builder.s)
            return builder.place((region_w - builder.width) / 2, top, True, (region_w, region_h))
        return kit.fit(plan, region_w, region_h, scale)

    def _build(self, view, s, region_w, ui, note=False, region_h=None):
        width = min(WIDTH * s, region_w - 32 * s)
        b = fc.Builder(view, s, width, ui, padding=28)
        width = b.width   # A side strip over the view may narrow it (card_room).
        banner_h = width * fc.BANNER_ASPECT
        b.custom(0, 0, width, banner_h, fc.banner, fc.banner_ready())
        b.y = banner_h * 0.30
        b.paragraph(iface_(TITLE), 26, tokens.OVERLAY_TEXT, width=width * 0.62, leading=1.25)
        b.paragraph(iface_(SUBTITLE), 13.5, tokens.OVERLAY_SUBTITLE, width=width * 0.58, leading=1.45)
        b.y = max(b.y + 10 * s, banner_h + 24 * s)
        stacked = b.inner < 420 * s
        label_w = 0 if stacked else 112 * s

        def row(label, height):
            """The label (beside or above the control); returns the control's (x, top, width)."""
            size = tokens.TYPE_BODY
            if stacked:
                b.paragraph(label, size, kit.MUTED, leading=1.4)
                b.gap(4)
                return b.pad, b.y, b.inner
            b.items.append(("text", label, b.pad, b.y + (height - size * s * 1.4) / 2, size * s, size * s * 1.4,
                            kit.MUTED, False))
            return b.pad + label_w, b.y, b.inner - label_w

        h = tokens.FIELD_HEIGHT * s
        x, top, w = row(iface_(LANGUAGE), h)
        lang_rect = (x, top, w, h)
        b.custom(x, top, w, h, fc.dropdown_field, native_name(self.effects.language()), self.menu_open,
                 hit=("language_menu", None))
        lang_key, _lang_open = b.register_picker("language_menu", None, "language", open=self._language_open,
                                                 close_action="menu_close")
        menu_anchor = top + h + 6 * s
        b.y = top + h + 14 * s
        h = tokens.SEGMENTED_HEIGHT * s
        x, top, w = row(iface_(LOOK, "Angelo"), h)
        self._segments(b, x, top, w, "look", LOOKS, self.effects.look())
        b.y = top + h + 18 * s
        if note or self.effects.look() == "light":   # Wrapped in full in the control column, never elided.
            b.y = top + h + 8 * s
            b.paragraph(iface_(LIGHT_NOTE), tokens.TYPE_SMALL, kit.MUTED, x=x, width=w, leading=1.45)
            b.gap(10)
        fh = tokens.FIELD_HEIGHT * s
        fx, ftop, fw = row(iface_(FOCUS, "Angelo"), fh)
        focus_rect = (fx, ftop, fw, fh)
        b.custom(fx, ftop, fw, fh, fc.dropdown_field, iface_(wf.get_profile(self.focus).short_label),
                 self.focus_open, hit=("focus_menu", None))
        focus_key, _focus_open = b.register_picker("focus_menu", None, "focus", open=self._focus_open,
                                                   close_action="focus_close")
        b.tip("focus_menu", None, FOCUS_NOTE)
        b.y = ftop + fh + 12 * s
        self._import_row(b)
        if self.offer_menu:
            b.gap(8)
            self._toggle_row(b, iface_(APPS_MENU), iface_(APPS_MENU_NOTE), self.add_menu, "apps_menu", True)
        b.gap(8)
        b.disclosure("options", iface_(OPTIONS), self.options_open)
        if self.options_open:
            b.gap(8)
            x, top, w = row(iface_(SELECT), h)
            self._segments(b, x, top, w, "select", tuple((k, v, None) for k, v in SELECTS),
                           self.effects.get("select_mouse", "LEFT"))
            b.y = top + h + 10 * s
            x, top, w = row(iface_(SPACE), h)
            self._segments(b, x, top, w, "space", tuple((k, v, None) for k, v in SPACES),
                           self.effects.get("spacebar_action", "PLAY"))
            b.y = top + h
        if self.show_places_hint:
            b.gap(10)
            b.paragraph(iface_(NEXT_PLACES), tokens.TYPE_SMALL, kit.MUTED, leading=1.45)
        b.gap(20)
        b.buttons([("continue", None, iface_(CONTINUE), "primary", True)], size=15, height=42)
        if self.menu_open:
            self._menu(b, menu_anchor, lang_rect, lang_key, region_h)
        elif self.focus_open:
            self._focus_menu(b, focus_rect, focus_key)
        return b

    def _language_open(self):
        return self.menu_open

    def _focus_open(self):
        return self.focus_open

    def _focus_menu(self, b, focus_rect, focus_key):
        choices = [(p.id, iface_(p.label)) for p in wf.FOCUS_PROFILES]
        b.custom(0, 0, b.width, b.height(), fc._nothing, hit=("focus_close", None), focus=False,
                 overlay=True, select_key=focus_key)
        fx, ftop, fw, fh = focus_rect
        b.select_popover(focus_key, fx, ftop, fw, fh, choices, self.focus)

    @staticmethod
    def _segments(b, x, top, w, action, choices, current):
        """The kit's segmented control (``b.segmented``, as on the Providers sheet), in the control column."""
        segments = tuple((value, iface_(label)) + ((swatch,) if swatch else ()) for value, label, swatch in choices)
        b.y = top
        b.segmented(action, segments, current, width=w, x=x)

    def _import_row(self, b):
        source = self.source
        available = source is not None
        title = iface_(IMPORT_ANGELO) if available and source.app == si.ANGELO else iface_(IMPORT)
        if available:
            note = iface_(IMPORT_NOTE, app=source.app, version=source.version_label)
        else:
            note = iface_(IMPORT_SHARED) if self.source_reason == si.SHARED else iface_(IMPORT_NONE)
        self._toggle_row(b, title, note, self.use_blender, "import", available)

    @staticmethod
    def _toggle_row(b, title, note, on, action, available):
        """A panel row with a title, a note and the kit's switch at its end; the whole row is the hit."""
        from . import ui_kit_controls as controls
        s = b.s
        toggle_w, toggle_h = controls.toggle_size(s)
        text_w = b.inner - 2 * 16 * s - toggle_w - 14 * s
        title_lines = b.lines(title, text_w, tokens.TYPE_BODY * s)
        note_lines = b.lines(note, text_w, tokens.TYPE_SMALL * s)
        height = (len(title_lines) * tokens.TYPE_BODY * 1.45 + len(note_lines) * tokens.TYPE_SMALL * 1.45) * s + 26 * s
        top = b.y
        b.custom(b.pad, top, b.inner, height, fc.row_panel, on, hit=(action, None) if available else None)
        b.y = top + 13 * s
        b.paragraph(title, tokens.TYPE_BODY, kit.TEXT if available else kit.MUTED, x=b.pad + 16 * s,
                    width=text_w, leading=1.45)
        b.paragraph(note, tokens.TYPE_SMALL, kit.MUTED, x=b.pad + 16 * s, width=text_w, leading=1.45)
        b.y = top + (height - toggle_h) / 2   # The kit's switch, not a hit of its own: the whole row is.
        b.kit("toggle", toggle_h, {"row": False, "on": on, "action": action, "value": None,
                                   "enabled": available}, (), x=b.pad + b.inner - 16 * s - toggle_w, width=toggle_w)
        b.y = top + height

    def _menu(self, b, anchor, lang_rect, lang_key, region_h=None):
        s = b.s
        languages = self.effects.languages()
        columns = 3 if b.inner >= 440 * s else 2
        item_h, pad = 30 * s, 8 * s
        rows = -(-len(languages) // columns)
        panel_h = rows * item_h + 2 * pad
        current = self.effects.language()
        # When the multi-column grid would leave the region (small window / high UI scale), fall back to the kit's
        # scrollable, keyboard-navigable select popover so every language stays reachable inside the view.
        if region_h is not None and anchor + panel_h > region_h - 8 * s:
            # Preserve the full-card click-away layer below the scrollable list so exposed form controls stay inert.
            b.custom(0, 0, b.width, b.height(), fc._nothing, hit=("menu_close", None), focus=False,
                     overlay=True, select_key=lang_key)
            lx, ltop, lw, lh = lang_rect
            b.select_popover(lang_key, lx, ltop, lw, lh, languages, current)
            return
        panel_w = b.inner
        cell = (panel_w - 2 * pad) / columns
        b.popup(b.pad, anchor, panel_w, panel_h, "menu_close", select_key=lang_key)
        for index, (identifier, name) in enumerate(languages):
            column, row_ = index // rows, index % rows   # Column-major: alphabetical order reads down each column.
            b.custom(b.pad + pad + column * cell, anchor + pad + row_ * item_h, cell - 4 * s, item_h, fc.menu_item,
                     name, identifier == current, hit=("language", identifier), overlay=True, select_key=lang_key)

    def act(self, action, value, host):
        e = self.effects
        if action == "language_menu":
            self.focus_open = False
            self.menu_open = not self.menu_open
        elif action == "menu_close":
            self.menu_open = False
        elif action == "focus_menu":
            self.menu_open = False
            self.focus_open = not self.focus_open
        elif action == "focus_close":
            self.focus_open = False
        elif action == "focus":
            self.focus_open = False
            self.focus = wf.get_profile(value).id
        elif action == "language":
            self.menu_open = False
            if value != e.language():
                e.set_language(value)
        elif action == "look":
            if value != e.look():
                e.set_look(value)
                # A theme reloads the interface fonts: text measured meanwhile is lost, so lay out again after.
                host.after(0.3, lambda: self._settle(host))
        elif action == "import":
            self.use_blender = not self.use_blender and self.source is not None
        elif action == "apps_menu":
            self.add_menu = not self.add_menu and self.offer_menu
        elif action == "options":
            self.options_open = not self.options_open
        elif action == "select":
            e.set("select_mouse", value)
            self.keymap_choices["select_mouse"] = value
        elif action == "space":
            e.set("spacebar_action", value)
            self.keymap_choices["spacebar_action"] = value
        elif action == "escape":
            if self.menu_open:
                self.menu_open = False
            elif self.focus_open:
                self.focus_open = False
            else:
                self.outcome = "skip"
                host.close("skip")
        elif action == "continue":
            if self.add_menu:
                e.add_to_apps_menu()   # In the background: Continue never waits for xdg-mime (linux_apps_menu).
            set_focus = getattr(e, "set_workspace_focus", None)
            if callable(set_focus):
                set_focus(self.focus)
            self.outcome = "import" if self.use_blender else "save"
            host.close("done")
        host.redraw()

    def _settle(self, host):
        self.settled += 1
        host.redraw()

    def closed(self, how):
        self.finished(self.outcome if how in {"done", "skip"} else how)
