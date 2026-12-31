# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Lights card (``card_host``): every light in the scene and the World in one list (doc/angelo/light_tools.rst).

Opened by ``angelo.light_list`` from the chat bar's + menu and F3. A row shows the light's colour, name, type and
power; picking it shows its controls: **On / Off / Solo**, power in stops (-1, -1/3, +1/3, +1), its colour
temperature (or its own colour), **Place** (Light Place on this light, in the 3D view) and **Select**. The World's
row has power only. **Add Rig Lights** puts a key, fill and rim around the selection for the camera (Light Rig). Each
change is one Undo step through ``light_system.adjust``; the list is read again after every change. The card sits in
the 3D view's corner that covers least of the picked light and its pool (``card_keep_clear``); where it still covers
them it is see-through while the pointer is elsewhere, and its chevron folds it to its title bar (``card_fold``). Its
title bar drags it. A long list scrolls by whole rows.

Everything Blender is imported inside the functions that need it, so the card's state and layout are host-tested.
"""

from . import card_fold, card_keep_clear as keep
from . import card_kit_fit
from . import light_spec, screen_rects
from . import card_kit as kit
from .ui_formats import format_significant
from .ui_kit_rows import row_height
from .ui_text import iface_, is_rtl, n_

WIDTH = 460
# The person's own choice to fold or open the card, kept for the session as it closes and opens again
# (card_fold.Fold; None: the keep-clear rule decides as it opens).
SESSION = {"folded": None}
TITLE = n_("Lights", "Angelo")
SUBTITLE = n_("Every light in the scene: pick one to solo it, turn it off, or change its power and color.")
# Its window shows another scene (card_scene): the card still lists and adjusts its own, which it names.
ELSEWHERE = n_("Every light in the scene “{scene}”, which this window doesn't show now: the card changes that scene's "
               "lights.")
EMPTY = n_("No lights yet. Add Rig Lights, or Place Light from the + menu.")
ON, OFF, SOLO = n_("On"), n_("Off"), n_("Solo")
PLACE, SELECT, CLOSE, RIG = n_("Place"), n_("Select"), n_("Close"), n_("Add Rig Lights")
PATTERN, PROFILE, WORLD = n_("Pattern (gobo)"), n_("IES profile (Cycles)"), n_("World")
# Colour temperatures by what gives them, in kelvin (light_spec.TEMPERATURES); 0 is the light's own colour.
TEMPERATURE_LABELS = {0: n_("Own Color"), 1900: n_("Candle · {kelvin} K"), 2700: n_("Household · {kelvin} K"),
                      3200: n_("Tungsten · {kelvin} K"), 4300: n_("Fluorescent · {kelvin} K"),
                      5600: n_("Daylight · {kelvin} K"), 6500: n_("Overcast · {kelvin} K"),
                      8000: n_("Shade · {kelvin} K")}
FIND_HDRIS = n_("Find HDRIs…")
SUN_NO_GOBO = n_("A sun lights from infinitely far: patterns and profiles shape point, spot and area lights.")
GOBO_LABELS = {"NONE": n_("None", "Angelo"), "WINDOW": n_("Window", "Angelo"), "BLINDS": n_("Blinds", "Angelo"),
               "LEAVES": n_("Leaves", "Angelo"), "DAPPLE": n_("Dapple", "Angelo"),
               "BREAKUP": n_("Breakup", "Angelo")}   # As light_ui.GOBO_ITEMS.
IES_LABELS = {"NONE": n_("None", "Angelo"), "DOWNLIGHT": n_("Downlight", "Angelo"),
              "NARROW": n_("Narrow Spot", "Angelo"), "BATWING": n_("Wall Wash", "Angelo"),
              "FLOOD": n_("Flood", "Angelo")}   # As light_ui.IES_ITEMS.
# Power changes in photographic stops: +1 doubles the light, -1 halves it (2.2.0 UI/UX audit, LS-9).
POWER, COLOUR = n_("Power (stops)"), n_("Color")
TYPE_LABELS = {"AREA": n_("Area", "Angelo"), "POINT": n_("Point", "Angelo"), "SPOT": n_("Spot", "Angelo"),
               "SUN": n_("Sun", "Angelo"), "WORLD": n_("World", "Angelo")}
WATTS, STRENGTH, KELVIN = n_("{value} W"), n_("strength {value}"), n_("{value} K")
OFF_NOTE, SOLO_NOTE = n_("off"), n_("solo")
STEPS = (("-1", "\u22121"), ("-0.333333", "\u2212\u2153"), ("0.333333", "+\u2153"), ("1", "+1"))   # One minus: U+2212.
ERROR = "error"   # i18n: notice kind (ui_kit_status), never shown


def subtitle(row):
    """The row's second line: type, power, temperature, state."""
    parts = [iface_(TYPE_LABELS.get(row["type"], row["type"]), "Angelo")]
    if row["energy"] is not None:
        value = format_significant(row["energy"])
        parts.append(iface_(STRENGTH, value=value) if row["type"] in {"SUN", "WORLD"} else iface_(WATTS, value=value))
    if row["temperature"]:
        parts.append(iface_(KELVIN, value="%d" % round(row["temperature"])))
    if row["solo"]:
        parts.append(iface_(SOLO_NOTE))
    elif not row["on"]:
        parts.append(iface_(OFF_NOTE))
    from . import ui_text
    return ui_text.join(parts)   # In reading order in Arabic too (a plain join reads last-first there).


class LightCard(kit.BaseCard):
    kind, priority, cancel_action, default_action, outside_dismisses = "light_list", 50, "close", None, True
    # These use its window's selection and tools: only while it shows the card's own scene; the list itself reads and
    # adjusts the card's own scene wherever it shows (card_scene).
    scene_actions = frozenset({"select", "place", "rig", "hdris"})
    drag_action = "move"   # Its title bar (card_kit_header.title_handle).

    def __init__(self, rows=None, worlds=None):
        self.rows = rows      # None: read from the scene when laid out (host tests pass rows).
        self.worlds = worlds      # None: the file's Worlds, read when laid out.
        self._picked, self.error, self._version = None, "", 0
        self.open = None          # The open select: "colour", "gobo", "ies" or "world".
        self.body = None   # The picked light's rect and its pool's (region rects).
        self.fold = card_fold.Fold(SESSION["folded"])   # Folded to its title bar, and its corner (card_fold).
        self.anchor = None   # Where the person dragged it (its top-left, region pixels, y up), or None: its corner.
        self.screen = keep.NOTHING            # The view's overlays and edges (card_keep_clear.view_screen).

    modal = False

    @property
    def picked(self):
        """The picked light's (or World's) name now, or None. Held by identity from the click that picked it
        (card_identity; doc/angelo/ui_kit.rst, "Cards hold user data by identity"): a rename is followed, and once
        it is deleted the pick is dropped with ``GONE``, never moved to another block that takes its name."""
        held = self._picked
        if held is None:
            return None
        if held and held.get() is None:   # One lookup (by name, then identity): it also refreshes ``last``.
            from .card_identity import GONE
            self._picked, self.open, self.error = None, None, iface_(GONE, name=held.last)
            return None
        return held.last

    def _held(self):
        """The picked light or World itself (by identity), or None."""
        return self._picked.get() if self._picked else None

    @picked.setter
    def picked(self, name):
        """Picks the row ``name`` the person just clicked: resolved by name once at click time in the card's scene
        (known row-identity limit before pick), then held by ``ID.session_uid`` via ``Ref``."""
        from .card_identity import GONE, Ref
        if name is None:
            self._picked = None
            return
        if self.rows is not None:   # Rows a host test passes are names only: nothing to hold.
            kind = "worlds" if any(r["name"] == name and r["type"] == "WORLD" for r in self.rows) else "objects"
            self._picked = Ref(name, kind)
            return
        scene = self._scene()
        light = getattr(scene, "objects", {}).get(name) if scene is not None else None
        world = getattr(scene, "world", None) if scene is not None else None
        if light is not None and getattr(light, "type", None) == "LIGHT":
            self._picked = Ref(light, "objects")
        elif world is not None and getattr(world, "name", None) == name:
            self._picked = Ref(world, "worlds")
        else:
            self._picked, self.error = None, iface_(GONE, name=name)   # Deleted before the click: never by name later.

    def version(self):
        """Read as the card is drawn: the picked light is measured in the card's own 3D view then, and the list is
        read, so a light added, removed or changed elsewhere (Undo, the agent, the Outliner) shows at once."""
        rows = self._rows()
        listed = tuple((row["name"], row["type"], row["on"], row["solo"], row["energy"], row["temperature"],
                        tuple(row["color"]) if row.get("color") else None, row.get("gobo"), row.get("ies"))
                       for row in rows)
        if self.rows is None:
            self.screen, self.body = keep.view_screen(()), None
            held = self._held()
            if held is not None and self._elsewhere() is None:   # Never another scene's object in this view.
                from . import light_system
                obj = held if self._picked.collection == "objects" else None   # A World has no rect.
                aimed = obj.get(light_system.TARGET) if obj is not None else None   # Where it was aimed: its pool.
                rects = (screen_rects.object_rect(obj, 40),
                         screen_rects.point_rect(tuple(aimed), 120) if aimed else None)
                self.body = tuple(rect for rect in rects if rect) or None
        picked = self.picked
        worlds = tuple(self._worlds()) if any(row["name"] == picked and row["type"] == "WORLD" for row in rows) else ()
        return (self._version, picked, self.error, self.open, self.body, self.screen, self.fold.folded,
                self.anchor, listed, worlds, self._elsewhere())

    def _elsewhere(self):
        """The card's scene's name while the window drawing it shows another scene (its own scene is hidden there),
        else None (and for a card given its rows, which reads no scene)."""
        if self.rows is not None:
            return None
        import bpy
        scene = self._scene()
        shown = getattr(bpy.context, "scene", None)
        return scene.name if scene is not None and shown is not None and shown != scene else None

    def drag(self, x, top):
        """Dragged by its title bar (card_host_input.dragged): its top-left goes to ``(x, top)`` and stays there."""
        self.anchor = (x, top)

    def _rows(self):
        if self.rows is not None:
            return self.rows
        from . import light_system
        scene = self._scene()
        return light_system.lights(scene) if scene is not None else []

    def _scene(self):
        """The scene the list reads and adjusts: the card's own wherever it shows (card_scene.scene_of)."""
        from . import card_scene
        return card_scene.scene_of(self)

    def _worlds(self):
        if self.worlds is not None:
            return self.worlds
        from . import light_system
        return light_system.worlds()

    # -- layout --------------------------------------------------------------------------------------------
    def layout(self, view, region_w, region_h, scale, ui):
        def build(size, folded):
            followed, scroll = ui.followed, dict(ui.scroll)   # Restored if this build is discarded for compact.
            b = self._build(view, size, region_w, region_h, ui, folded=folded)
            # The card never shrinks (FR-12): it gives up room in steps. Compact first; a view too short even for that
            # is the kit's: Builder.place drops the list's own section and scrolls the card under its heading, the
            # action row kept as a footer (card_kit_fit.auto_scroll), so there is one scroll owner.
            if not (folded or b.height() <= region_h - 32 * size + 1 or size > card_kit_fit.FLOOR * scale + 1e-6):
                ui.followed = followed
                ui.scroll.clear()
                ui.scroll.update(scroll)
                b = self._build(view, size, region_w, region_h, ui, compact=True)
            return b
        if not self.body:
            self.fold.corner = 2   # Nothing picked: the corner it opens in.
        keep_clear, _objects, edges = self.screen
        anchored = None if self.anchor is None else (   # Where the person dragged it (Builder.place keeps it in view).
            lambda built: built.place(self.anchor[0], self.anchor[1], False, (region_w, region_h)))
        return card_fold.layout(self.fold, build, region_w, region_h, scale, (keep_clear, self.body, edges), is_rtl(),
                                anchored=anchored)

    def _build(self, view, scale, region_w, region_h, ui, folded=False, compact=False):
        """``compact``: no subtitle and tighter gaps, only the list still scrolling, so the picked light's controls stay
        in view (a 1024 x 700 window at 1x). ``folded``: the title bar only, saying which light is picked
        (card_fold)."""
        from .card_kit_header import CLOSE_SIZE
        b = kit.Builder(view, scale, min(WIDTH * scale, region_w - 32 * scale), ui, padding=22)
        top = b.y
        b.icon("light_list", b.pad, b.y, 36)
        text_x = b.pad + 48 * b.s
        text_w = b.width - text_x - b.pad - (2 * CLOSE_SIZE + 4) * b.s   # Clear of the chevron and the x.
        title = card_fold.title(iface_(TITLE), [self.picked]) if folded else iface_(TITLE)
        b.paragraph(title, 17, kit.TEXT, x=text_x, width=text_w, leading=1.3)
        elsewhere = self._elsewhere()
        if elsewhere is not None and not folded:   # Said even when compact: the lights it changes are not shown.
            b.paragraph(iface_(ELSEWHERE, scene=elsewhere), 12.5, kit.TEXT, x=text_x, width=text_w)
        elif not compact and not folded:
            b.paragraph(iface_(SUBTITLE), 12.5, kit.MUTED, x=text_x, width=text_w)
        b.y = max(b.y, top + 36 * b.s)
        b.header_bottom = b.y   # A scroll starts below the icon, never through it (card_kit_fit.auto_scroll).
        # The title bar drags the card; folded, a click on it opens the card, as the chevron does (card_fold).
        b.title_handle(self.drag_action, b.y + 6 * b.s, click="expand" if folded else None)
        if folded:
            return self._header_buttons(b, True)
        b.y += 12 * b.s
        rows = self._rows()
        if not rows:   # Its scene deleted is no empty scene: it says so (card_scene), as the other cards do.
            from .card_scene import SCENE_GONE
            gone = self.rows is None and self._scene() is None
            b.paragraph(iface_(SCENE_GONE if gone else EMPTY), 13, kit.MUTED)
        b.scroll_begin("lights")
        chosen = self.picked   # Once per layout: each row compares a name.
        for row in rows:
            colour = tuple(row["color"]) + (1.0,) if row["color"] else kit.MUTED
            b.list_row("pick", row["name"], row["name"], subtitle(row), lead=("dot", colour),
                       selected=row["name"] == chosen)
        b.scroll_end()
        picked = next((row for row in rows if row["name"] == chosen), None)
        if picked is not None:
            b.gap(6 if compact else 10, exact=compact)   # Compact: a short view keeps its tight rhythm here.
            b.rule()
            b.gap(6 if compact else 10, exact=compact)
            if picked["type"] != "WORLD":
                state = "SOLO" if picked["solo"] else "ON" if picked["on"] else "OFF"
                b.segmented("state", [("ON", iface_(ON)), ("OFF", iface_(OFF)), ("SOLO", iface_(SOLO))], state,
                            width=b.inner)
                b.gap(8)
            b.paragraph(iface_(POWER), 12.5, x=b.pad + 2 * b.s)
            b.gap(4)
            b.segmented("stops", list(STEPS), None, width=b.inner)   # Text with no Arabic letter is drawn as is.
            if picked["type"] != "WORLD":
                b.gap(8)
                kelvin = int(round(picked["temperature"])) if picked["temperature"] else 0
                options = [(str(k), iface_(label, kelvin=str(k))) for k, label in TEMPERATURE_LABELS.items()]
                if kelvin not in TEMPERATURE_LABELS:   # A temperature set elsewhere is shown as it is.
                    options.append((str(kelvin), iface_(KELVIN, value=str(kelvin))))
                b.select("open", "colour", options, str(kelvin),
                         open=lambda: not self.fold.folded and self._picked is not None and self.open == "colour",
                         label=iface_(COLOUR), option_action="temperature", close_action="close_select",
                         close_value="colour")
                b.gap(8)
                if picked["type"] == "SUN":
                    b.paragraph(iface_(SUN_NO_GOBO), 12, kit.MUTED)
                else:
                    b.select("open", "gobo", [(k, iface_(v, "Angelo")) for k, v in GOBO_LABELS.items()],
                             picked.get("gobo") or "NONE",
                             open=lambda: not self.fold.folded and self._picked is not None and self.open == "gobo",
                             label=iface_(PATTERN), option_action="gobo", close_action="close_select",
                             close_value="gobo")
                    b.gap(8)
                    b.select("open", "ies", [(k, iface_(v, "Angelo")) for k, v in IES_LABELS.items()],
                             picked.get("ies") or "NONE",
                             open=lambda: not self.fold.folded and self._picked is not None and self.open == "ies",
                             label=iface_(PROFILE), option_action="ies", close_action="close_select",
                             close_value="ies")
            else:
                b.gap(10)
                b.select("open", "world", [(name, name) for name in self._worlds()], picked["name"],
                         open=lambda: not self.fold.folded and self._picked is not None and self.open == "world",
                         label=iface_(WORLD), option_action="world", close_action="close_select", close_value="world")
        if self.error:
            b.gap(10)
            b.notice(ERROR, self.error)
        b.gap(14)
        left = [("rig", None, iface_(RIG), "secondary", True)]   # A button, shaped as one (LS-12).
        actions = [("close", None, iface_(CLOSE), "secondary", True)]
        if picked is not None and picked["type"] != "WORLD":
            actions = [("select", None, iface_(SELECT), "secondary", True),
                       ("place", None, iface_(PLACE), "primary", True)] + actions
        elif picked is not None:
            actions = [("hdris", None, iface_(FIND_HDRIS), "secondary", True)] + actions
        b.buttons(actions, left=left)
        b.limit(region_h - 32 * scale, minimum=120, step=row_height(1.0, True))   # By whole rows (LS-11).
        return self._header_buttons(b, False)

    def _header_buttons(self, b, folded):
        """The chevron and the x at the top right, added last so Tab reaches them after the list."""
        b.collapse_button("collapse", folded)
        b.close_button("close")
        return b

    # -- input ---------------------------------------------------------------------------------------------
    def key_event(self, event, host):
        if not self.fold.folded and self._picked is not None and self.open and event.type == 'ESC':
            self.open = None
            self._version += 1
            return True
        return False

    def act(self, action, value, host):
        if action == "pick":
            self.picked, self.open = (None if self.picked == value else value), None
        elif action == "open":
            self.open = None if self.open == value else value
        elif action == "close_select":
            if value is None or self.open == value:
                self.open = None
        elif action in {"gobo", "ies"}:
            self.open = None
            self._shape(action, value)
        elif action == "world":
            self.open = None
            self._adjust("USE", None, name=value)
            self.picked = value
        elif action == "hdris":
            self._run(host, "library_open", mode="BROWSE", kind="HDRI", lock=True)
            host.close("done")
            return
        elif action == "state":
            self._adjust(value, None)
        elif action == "stops":
            self._adjust("STOPS", float(value))
        elif action == "temperature":
            self.open = None
            self._adjust("TEMPERATURE", float(value))
        elif action == "select":
            self._select(host)
        elif action == "place":
            light = self.picked   # Place on the card is only for a picked light; a deleted pick says GONE and stays.
            if not light or getattr(self._picked, "collection", None) == "worlds" \
                    or self._run(host, "light_place", light=light):
                self._version += 1
                host.redraw()
                return
            host.close("done")
            return
        elif action == "rig":
            self._run(host, "light_rig")
        elif action in {"collapse", "expand"}:
            self.fold.toggle()
            SESSION["folded"] = self.fold.folded
            self.open = None
        elif action in {"close", "dismiss"}:
            host.close("closed")
            return
        self._version += 1
        host.redraw()

    def _adjust(self, action, value, name=None):
        import bpy
        from . import light_system
        scene = self._scene()
        if scene is None:
            return
        held = self._held() if self.rows is None else self.picked   # The light itself (a host test's: its name).
        target, chosen = name or held, self.picked
        if target is None or (name is None and action != "STOPS"
                              and getattr(self._picked, "collection", None) == "worlds"):
            return   # A deleted, cleared or World pick: ``picked`` already set GONE; never adjust None.
        current = next((row for row in light_system.lights(scene) if row["name"] == chosen), None)
        if action == "SOLO" and current is not None and current["solo"]:
            return   # Already solo: the segment shows it; Solo again from On or Off.
        if action in {"ON", "OFF"} and current is not None and current["solo"]:
            light_system.adjust(scene, held, "SOLO")   # Leaving solo puts every other light back first.
        try:
            light_system.adjust(scene, target, action, value)
            bpy.ops.ed.undo_push(message="Adjust Light")  # i18n: undo history entry, named in English
            self.error = ""
        except light_spec.LightError as error:   # Its template translated when it has one (light_spec.LightError).
            self.error = iface_(error.template, **error.fields) if error.template else str(error)

    def _shape(self, kind, value):
        """A pattern (``kind`` gobo) or a profile (ies) on the picked light: one Undo step."""
        import bpy
        from . import light_shape
        if self._scene() is None:
            return   # Its scene is gone: nothing to shape.
        held = self._held() if self.rows is None else self.picked   # The light itself, never by name.
        if self.picked is None or held is None or getattr(self._picked, "collection", None) == "worlds":
            return   # A deleted, cleared or World pick: ``picked`` already set GONE; never shape None.
        try:
            if kind == "gobo":
                light_shape.set_gobo(self._scene(), held, value)
            else:
                light_shape.set_ies(self._scene(), held, value)
            bpy.ops.ed.undo_push(message="Shape Light")  # i18n: undo history entry, named in English
            self.error = ""
        except light_spec.LightError as error:   # Its template translated when it has one (light_spec.LightError).
            self.error = iface_(error.template, **error.fields) if error.template else str(error)

    def _select(self, host):
        """The picked light, selected and active in the card's launch view layer (``launch_view.layer_of``; Select
        runs only while its window shows the card's scene), held by identity: never another object of its name."""
        from . import launch_view
        window, obj = host.window(), self._picked.get() if self.picked else None
        layer = launch_view.layer_of(self, window) if window is not None else None
        if obj is None or layer is None or not any(other == obj for other in layer.objects):
            return
        for other in layer.objects:
            other.select_set(other == obj, view_layer=layer)
        layer.objects.active = obj

    def _run(self, host, name, **properties):
        """Run Place Light, Light Rig or the Library in the card's window's largest 3D View; True when it could not
        start (the card's error says why, or there is no 3D View)."""
        import bpy
        from . import live_windows
        window = host.window()
        views = [a for a in live_windows.areas(window) if a.type == "VIEW_3D"] if window is not None else []
        if not views:
            if name == "light_place":
                self.error = iface_("Open a 3D View to place a light")
            return True
        area = max(views, key=lambda a: a.width * a.height)
        region = next(r for r in area.regions if r.type == "WINDOW")
        from . import launch_view   # The card's launch scene and view layer, nested inside its window (W-20 r1 MUST-3).
        layer = launch_view.layer_of(self, window)
        if layer is None:   # Deleted since (never the scene's other layer, W-20 r2 MUST-3), or no window shows it.
            self.error = launch_view.missing(self)
            return True
        inner = {"scene": layer.id_data, "view_layer": layer}
        try:
            with bpy.context.temp_override(window=window, area=area, region=region), \
                    bpy.context.temp_override(**inner):
                if name == "light_place":
                    result = bpy.ops.angelo.light_place("INVOKE_DEFAULT", **properties)
                elif name == "light_rig":
                    result = bpy.ops.angelo.light_rig("INVOKE_DEFAULT", **properties)
                else:
                    result = bpy.ops.angelo.library_open("INVOKE_DEFAULT", **properties)
        except (RuntimeError, TypeError) as error:   # Blender's own reason (a poll, the context guard), on the card.
            self.error = " ".join(str(error).split()).removeprefix("Error: ")   # Its report, as the tool says it.
            return True
        return not result & {"RUNNING_MODAL", "FINISHED"}   # Cancelled: it said why in the status bar.
