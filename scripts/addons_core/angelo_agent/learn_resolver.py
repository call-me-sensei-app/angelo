# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the running app calls a command and where it is: the lookup behind a how-to card (learn mode).

``learn_cards.steps`` asks a ``Lookup`` for every label, menu title and key it shows. Each answer is read from the
app as it is now: an operator's name and its settings from its RNA, a menu's title from its class, a key from the
person's own key configuration. Nothing is remembered between apps, languages or keymaps, so a card follows a
rebound key, the Industry Compatible keymap and the interface language by itself. **Anything the app does not have
is answered None, "" or ()**; the card then leaves that part out.

Main thread only (it reads ``bpy``). ``card(message)`` keeps the last ``MAX_CARDS`` cards for ``FRESH_S`` seconds
each, keyed by the row, the interface language and the active key configuration, so a transcript that redraws an
open card every frame looks nothing up again and a rebinding still shows within ``FRESH_S``. ``forget()`` drops
them (add-on unregister).
"""

import math
import sys
import time
from collections import OrderedDict

from . import learn_cards
from .learn_routes import (EDIT, GEOMETRY_EDITOR, NODE_EDITOR, OBJECT, POSE, PROPERTIES,
                           SHADER_EDITOR, UV_EDITOR, VIEW_3D)
from .rna_fields import property_declarations
from .ui_text import iface_, list_join, n_

_EVERYWHERE = ("Window", "Screen", "User Interface")   # i18n: Blender's keymap names
_VIEW = ("3D View", "3D View Generic")   # i18n: Blender's keymap names
# (editor, mode) -> the keymaps a key press reaches there, most specific first.
KEYMAPS = {
    (VIEW_3D, OBJECT): ("Object Mode", "Object Non-modal") + _VIEW,   # i18n: Blender's keymap names
    (VIEW_3D, EDIT): ("Mesh", "Curve", "Armature", "Lattice", "Font", "Curves",   # i18n: Blender's keymap names
                      "Grease Pencil Edit Mode", "Grease Pencil Selection",   # i18n: Blender's keymap names
                      "Object Non-modal") + _VIEW,   # i18n: Blender's keymap names
    (VIEW_3D, POSE): ("Pose", "Object Non-modal") + _VIEW,   # i18n: Blender's keymap names
    (UV_EDITOR, EDIT): ("UV Editor", "Image", "Image Generic"),   # i18n: Blender's keymap names
    (PROPERTIES, OBJECT): ("Property Editor",),   # i18n: Blender's keymap names
    (PROPERTIES, EDIT): ("Property Editor",),   # i18n: Blender's keymap names
    (PROPERTIES, POSE): ("Property Editor",),   # i18n: Blender's keymap names
    (NODE_EDITOR, OBJECT): ("Node Editor", "Node Generic"),   # i18n: Blender's keymap names
    (SHADER_EDITOR, OBJECT): ("Node Editor", "Node Generic"),   # i18n: Blender's keymap names
    (GEOMETRY_EDITOR, OBJECT): ("Node Editor", "Node Generic"),   # i18n: Blender's keymap names
}
_MENU_OPERATORS = ("wm.call_menu", "wm.call_menu_pie", "wm.call_panel")
# UI-only keymap flags that never change what an operator does (modifier_apply/remove report=True, delete confirm=False).
_IGNORED_KMI_PROPS = frozenset({"report", "confirm"})
# An operator whose choice is listed only where it runs (a dynamic enum): the type that names the same items.
_CHOICES = {("object.modifier_add", "type"): ("Modifier", "type"), ("object.constraint_add", "type"): ("Constraint", "type"),
            ("object.light_add", "type"): ("Light", "type"), ("object.empty_add", "type"): ("Object", "empty_display_type")}
# Editor names Blender's Editor Type menu actually displays (Space.type gives generic "Node Editor"/"UV/Image Editor").
_EDITOR_LABELS = {
    SHADER_EDITOR: "Shader Editor",          # i18n: Blender's editor type label
    GEOMETRY_EDITOR: "Geometry Node Editor", # i18n: Blender's editor type label
    UV_EDITOR: "UV Editor",                  # i18n: Blender's editor type label
}
ON, OFF = n_("On", "Angelo"), n_("Off", "Angelo")
MAX_CARDS = 64
FRESH_S = 2.0
_cards = OrderedDict()   # (id of the row, locale, key configuration) -> (the row, when built, its steps).


def _translate(text, context=None):
    import bpy
    return bpy.app.translations.pgettext_iface(text, context) if text else ""


def _same(bound, value):
    """Whether a key's bound property value is the action's: numbers within float32's precision, arrays by item."""
    if isinstance(bound, (set, frozenset)):   # An enum flag: the same members in any order.
        try:
            return set(bound) == set(value if isinstance(value, (list, tuple, set, frozenset)) else (value,))
        except TypeError:
            return False
    if isinstance(value, (list, tuple)):
        try:
            return len(bound) == len(value) and all(_same(a, b) for a, b in zip(bound, value))
        except TypeError:
            return False
    if isinstance(value, float) and isinstance(bound, (int, float)) and not isinstance(bound, bool):
        return abs(bound - value) <= 1e-6 * max(1.0, abs(value))
    return bound == value


def _default(prop):
    """An RNA property's default as a value ``_same`` compares."""
    if prop.type == 'ENUM':
        return prop.default_flag if prop.is_enum_flag else prop.default
    if getattr(prop, "is_array", False):
        return tuple(prop.default_array)
    return prop.default


def _item(prop, value):
    """An enum property's item for ``value``; an enum listed only in context keeps its full list in
    ``enum_items_static``."""
    found = prop.enum_items.get(value)
    return found if found is not None else prop.enum_items_static.get(value)


def _hex_color(value):
    """Format an RGB/RGBA 0..1 color as a crisp #RRGGBB hex code for Blender's Hex color picker."""
    if not isinstance(value, (list, tuple)) or len(value) not in (3, 4):
        return None
    if not all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c) for c in value):
        return None
    r, g, b = (max(0, min(255, round(float(c) * 255))) for c in value[:3])
    return "#%02X%02X%02X" % (r, g, b)


class Lookup:
    """The running app's answers for one card (``learn_cards``); built per card, on the main thread."""

    def __init__(self, context=None):
        import bpy
        self._bpy = bpy
        self._context = context or bpy.context
        self._operators = {}
        self._keymaps = None
        self._objects_by_uid = None

    def _operator(self, idname):
        if idname not in self._operators:
            from .api_lookup import _operator
            self._operators[idname] = _operator(self._bpy, idname) if idname.count(".") == 1 else None
        return self._operators[idname]

    def operator_label(self, idname):
        rna = self._operator(idname)
        return _translate(rna.name, "Operator").strip() if rna is not None and rna.name else None

    def enum_label(self, idname, name, value):
        rna = self._operator(idname)
        prop = property_declarations(rna).get(name) if rna is not None else None
        item = _item(prop, value) if prop is not None and prop.type == 'ENUM' else None
        if item is None and (idname, name) in _CHOICES:
            owner, field = _CHOICES[idname, name]
            prop = property_declarations(getattr(self._bpy.types, owner).bl_rna).get(field)
            item = _item(prop, value) if prop is not None else None
        return _translate(item.name, prop.translation_context).strip() if item is not None else None

    def setting(self, idname, name, value):
        rna = self._operator(idname)
        prop = property_declarations(rna).get(name) if rna is not None else None
        if prop is None or not prop.name:
            return None
        return _translate(prop.name, prop.translation_context).strip(), self._value(prop, value)

    def struct_setting(self, struct_name, prop_name, value, unit_hint=""):
        """Read a Blender RNA struct property's translated label and unit-formatted value."""
        cls = getattr(self._bpy.types, struct_name, None) if struct_name else None
        rna = getattr(cls, "bl_rna", None) if cls is not None else None
        prop = property_declarations(rna).get(prop_name) if rna is not None else None
        if prop is None or not prop.name or prop.name == prop.identifier:
            return None
        label = _translate(prop.name, prop.translation_context).strip()
        if unit_hint in ("COLOR", "AXES", "POWER", "MM", "DEG"):
            return label, self.format_value(unit_hint, value)
        return label, self._value(prop, value)

    def format_value(self, unit, value):
        """Format a parameter value using Blender's active scene units and interface locale."""
        if isinstance(value, bool):
            return iface_(ON if value else OFF)
        if unit == "COLOR":
            code = _hex_color(value)
            if code is not None:
                return code
        if unit == "AXES" and isinstance(value, (list, tuple)) and len(value) == 3:
            chosen = [axis for axis, on in zip(("X", "Y", "Z"), value) if on]
            return list_join(chosen) if chosen else iface_(OFF)
        if unit == "LIST" and isinstance(value, (list, tuple)):
            return list_join([str(item) for item in value])
        if isinstance(value, (list, tuple)):
            return list_join([self.format_value(unit, item) for item in value])
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            units = self._context.scene.unit_settings
            if unit == "LENGTH":
                return self._bpy.utils.units.to_string(units.system, 'LENGTH', float(value) * units.scale_length, precision=4)
            if unit == "ROTATION":
                return self._bpy.utils.units.to_string(units.system, 'ROTATION', float(value), precision=4)
            if unit in ("CAMERA", "MM"):
                return "%.4g mm" % float(value)   # i18n: SI millimetre unit suffix
            if unit == "DEG":
                return "%.4g°" % float(value)
            if unit == "POWER":
                return "%.4g W" % float(value)    # i18n: SI watt unit suffix
            return "%.4g" % float(value) if isinstance(value, float) else str(value)
        return str(value)

    def _value(self, prop, value):
        if isinstance(value, bool):
            return iface_(ON if value else OFF)
        if getattr(prop, "subtype", "") in ("COLOR", "COLOR_GAMMA"):
            code = _hex_color(value)
            if code is not None:
                return code
        if isinstance(value, (list, tuple)):
            if prop.identifier == "use_axis" and len(value) == 3 and all(isinstance(v, bool) for v in value):
                chosen = [axis for axis, on in zip(("X", "Y", "Z"), value) if on]
                return list_join(chosen) if chosen else iface_(OFF)
            return list_join([self._value(prop, item) for item in value])
        if prop.type == 'ENUM' and isinstance(value, str):
            item = _item(prop, value)
            return _translate(item.name, prop.translation_context).strip() if item is not None else value
        if isinstance(value, (int, float)) and prop.type == 'FLOAT':
            units = self._context.scene.unit_settings
            if prop.unit == 'ROTATION':
                return self._bpy.utils.units.to_string(units.system, 'ROTATION', float(value), precision=4)
            if prop.unit == 'LENGTH':
                return self._bpy.utils.units.to_string(units.system, 'LENGTH', float(value) * units.scale_length, precision=4)
            if prop.unit == 'CAMERA':
                return "%.4g mm" % float(value)   # i18n: SI millimetre unit suffix
            return "%.4g" % value
        return str(value)

    def object_name(self, value):
        """Resolve a live ``scn:...:<uid>`` handle to its scene object name, or return a plain name as-is."""
        if not isinstance(value, str):
            return ""
        raw = value.strip()
        if not raw:
            return ""
        if raw.startswith("scn:"):
            tail = raw.rsplit(":", 1)[-1]
            if not tail.isdigit():
                return ""
            uid = int(tail)
            if self._objects_by_uid is None:
                scene = getattr(self._context, "scene", None)
                mapping = {}
                if scene is not None:
                    suid = getattr(scene, "session_uid", None)
                    if suid is not None:
                        mapping[suid] = scene.name
                    for obj in getattr(scene, "objects", ()):
                        ouid = getattr(obj, "session_uid", None)
                        if ouid is not None:
                            mapping[ouid] = obj.name
                self._objects_by_uid = mapping
            return self._objects_by_uid.get(uid, "")
        if raw.startswith("dat:"):
            return ""
        return raw

    def menu_label(self, menu):
        cls = getattr(self._bpy.types, menu, None)
        label = getattr(cls, "bl_label", "") if cls is not None else ""
        return _translate(label, getattr(cls, "bl_translation_context", None)).strip() if label else None

    def item_label(self, text):
        """A menu's own text for a command, as Blender translates an operator button's text."""
        return _translate(text, "Operator").strip()

    def _enum(self, owner, field, value):
        item = _item(property_declarations(getattr(self._bpy.types, owner).bl_rna)[field], value)
        return _translate(item.name).strip() if item is not None else ""

    def editor_label(self, editor):
        if editor in _EDITOR_LABELS:
            return _translate(_EDITOR_LABELS[editor]).strip()
        return self._enum("Space", "type", editor)

    def tab_label(self, tab):
        return self._enum("SpaceProperties", "context", tab)

    def mode_label(self, mode):
        return self._enum("Object", "mode", mode)

    def _items(self, editor, mode):
        """The active keyboard items a key press reaches in ``editor`` and ``mode``, most specific keymap first."""
        if self._keymaps is None:
            keyconfig = self._context.window_manager.keyconfigs.user
            self._keymaps = {keymap.name: keymap for keymap in keyconfig.keymaps} if keyconfig else {}
        for name in KEYMAPS.get((editor, mode), ()) + _EVERYWHERE:
            keymap = self._keymaps.get(name)
            for item in (keymap.keymap_items if keymap is not None else ()):
                if item.active and item.map_type == 'KEYBOARD':
                    yield item

    @staticmethod
    def _is(item, properties, fixed=()):
        """Whether ``item`` runs the action ``properties`` name. UI-only feedback flags (``report``) never disqualify
        a matching shortcut unless explicitly named in ``properties``."""
        given = item.properties
        if given is None:
            return not fixed
        if not all(given.is_property_set(name) for name in fixed if name in given.bl_rna.properties):
            return False
        wanted = dict(properties)
        for prop in property_declarations(given.bl_rna).values():
            name = prop.identifier
            if name == "rna_type" or prop.type in {'POINTER', 'COLLECTION'} or not given.is_property_set(name):
                continue
            if name in _IGNORED_KMI_PROPS and name not in wanted:
                continue
            if not _same(getattr(given, name), wanted[name] if name in wanted else _default(prop)):
                return False
        return True

    def _fixed(self, idname, properties, free):
        """The action's settings a key must set itself: named, not left to the person, and not the default."""
        rna = self._operator(idname)
        found = []
        for name, value in properties:
            prop = property_declarations(rna).get(name) if rna is not None and name not in free else None
            if prop is not None and name != "rna_type" and not _same(_default(prop), value):
                found.append(name)
        return tuple(found)

    @staticmethod
    def _dedup_darwin(matched):
        """On macOS, drop redundant Ctrl twin when Cmd (oskey) binds the same base key and shift/alt modifiers."""
        if sys.platform != "darwin":
            return [text for text, _item in matched]
        cmd_bases = {(item.type, bool(item.shift), bool(item.alt))
                     for _text, item in matched if getattr(item, "oskey", False) and not getattr(item, "ctrl", False)}
        out = []
        for text, item in matched:
            if (getattr(item, "ctrl", False) and not getattr(item, "oskey", False)
                    and (item.type, bool(item.shift), bool(item.alt)) in cmd_bases):
                continue
            if text not in out:
                out.append(text)
        return out

    def keys(self, idname, properties, editor, mode, limit=2, free=()):
        """The keys bound to the command now, most specific keymap first; at most ``limit``."""
        matched = []
        seen = set()
        fixed = self._fixed(idname, properties, free)
        for item in self._items(editor, mode):
            if item.idname == idname and self._is(item, properties, fixed):
                text = item.to_string(compact=True)
                if text and text not in seen:
                    seen.add(text)
                    matched.append((text, item))
        return tuple(self._dedup_darwin(matched)[:limit])

    def tool_keys(self, tool_id, editor, mode, limit=2):
        """Active Tool shortcuts (``wm.tool_set_by_id``), used for Industry Compatible keymap fallback."""
        if not tool_id:
            return ()
        matched = []
        seen = set()
        for item in self._items(editor, mode):
            if item.idname == "wm.tool_set_by_id" and getattr(item.properties, "name", None) == tool_id:
                text = item.to_string(compact=True)
                if text and text not in seen:
                    seen.add(text)
                    matched.append((text, item))
        return tuple(self._dedup_darwin(matched)[:limit])

    def menu_key(self, menu, editor, mode):
        for item in self._items(editor, mode):
            if item.idname in _MENU_OPERATORS and getattr(item.properties, "name", None) == menu:
                return item.to_string(compact=True)
        return ""


def card(message, context=None):
    """The how-to card of a step's row (``learn_cards.steps``), looked up in the running app; () when it has none."""
    if not learn_cards.has_card(message):
        return ()
    import bpy
    context = context or bpy.context
    keyconfig = context.window_manager.keyconfigs.active
    key = (id(message), bpy.app.translations.locale, keyconfig.name if keyconfig else "")
    kept, now = _cards.get(key), time.monotonic()
    if kept is not None and kept[0] is message and now - kept[1] < FRESH_S:
        _cards.move_to_end(key)
        return kept[2]
    built = learn_cards.steps(message, Lookup(context))
    _cards[key] = (message, now, built)
    _cards.move_to_end(key)
    while len(_cards) > MAX_CARDS:
        _cards.popitem(last=False)
    return built


def forget():
    """Drop every kept card (unregister, a file load: the rows they were built from are gone)."""
    _cards.clear()
