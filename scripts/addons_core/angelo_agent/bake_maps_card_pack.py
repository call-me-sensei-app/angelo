# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Bake Maps card's custom packed map: one file of the person's own channel layout (``pack_files``).

Contract: doc/angelo/long_jobs.rst, "Custom packed files". Collapsed under a disclosure until asked for; opened, a
file name and what each of red, green, blue and alpha holds (black, white, any one-value map, smoothness or, for
alpha, nothing), in two columns. The card asks ``files`` for the request's ``pack_files`` and hands this editor the
clicks and keys of its own controls (``act``, ``key_event``). Main thread only.
"""

import re

from . import ui_kit_field as field
from .bake_maps_spec import LAYERS
from .bake_maps_text import CHANNEL_LABELS
from .ui_text import iface_, n_

TITLE = n_("Custom Packed Map")
NAME = n_("File Name")
# The name is the file's (its default "Packed" too), so it stays as typed in every language: say what it may hold.
NAME_WHY = n_("Names the file: A-Z, a-z, 0-9, _ and - only")
COMPONENTS = (n_("Red"), n_("Green"), n_("Blue"), n_("Alpha"))
BLACK, WHITE = n_("Black (0)"), n_("White (1)")
SMOOTHNESS = n_("Smoothness (1 − Roughness)")
NO_ALPHA = n_("No Alpha")
SCALARS = ("METALLIC", "ROUGHNESS", "ALPHA", "AO", "HEIGHT", *LAYERS, "CURVATURE", "THICKNESS")
DEFAULT = ["METALLIC", "AO", "0", "1-ROUGHNESS"]   # A common engine mask: metal, occlusion, unused, smoothness.
MAX_NAME = 40
_NOT_NAME = re.compile(r"[^A-Za-z0-9_-]")   # What a file name of ``pack_files`` holds (bake_maps_spec.parse_pack).


def clean(text):
    """``text`` as a packed map's file name can hold it: a space becomes ``_`` and anything else is left out."""
    return _NOT_NAME.sub("", re.sub(r"\s", "_", text or ""))[:MAX_NAME]


def choices(alpha=False):
    """``[(value, label)]`` a component may hold; ``value`` is ``pack_files``' own spelling."""
    out = [("0", iface_(BLACK)), ("1", iface_(WHITE))]
    out += [(channel, iface_(CHANNEL_LABELS[channel])) for channel in SCALARS]
    out.append(("1-ROUGHNESS", iface_(SMOOTHNESS)))
    if alpha:
        out.append(("", iface_(NO_ALPHA)))
    return out


class PackEditor:
    def __init__(self):
        self.expanded, self.open = False, None   # ``open``: the component whose list is open (0-3).
        self.name = field.FieldState(text="Packed", editing=False)
        self.slots = list(DEFAULT)

    def version(self):
        return (self.expanded, self.open, self.name.text, self.name.editing, tuple(self.slots))

    def files(self):
        """The request's ``pack_files`` (empty while collapsed)."""
        if not self.expanded:
            return []
        parts = [slot for slot in self.slots if slot != ""]
        return ["%s:%s" % (clean(self.name.text).lstrip("_-") or "Packed", ",".join(parts))]

    def draw(self, b):
        b.disclosure("pack_toggle", iface_(TITLE), self.expanded)
        if not self.expanded:
            return
        b.gap(6)
        b.text_field("pack_name", None, self.name, label=iface_(NAME))
        b.paragraph(iface_(NAME_WHY), 11.5, x=b.pad + 2 * b.s, width=b.inner - 2 * b.s)
        b.gap(8)
        column = (b.inner - 12 * b.s) / 2
        for row in (0, 2):
            top, bottom = b.y, b.y
            for offset in (0, 1):
                index = row + offset
                b.y = top
                b.select("pack_open", str(index), choices(alpha=index == 3), self.slots[index],
                         open=lambda i=index: self.expanded and self.open == i,
                         label=iface_(COMPONENTS[index]), option_action="pack_slot",
                         x=b.pad + offset * (column + 12 * b.s), width=column,
                         close_action="pack_close", close_value=str(index))
                bottom = max(bottom, b.y)
            b.y = bottom + 6 * b.s

    def act(self, action, value):
        """True when ``action`` was this editor's."""
        if action == "pack_toggle":
            self.expanded, self.open = not self.expanded, None
        elif action == "pack_name":
            self.open, self.name.editing = None, True
        elif action == "pack_open":
            index = int(value)
            self.open = None if self.open == index else index
        elif action == "pack_close":
            if value is None or self.open == int(value):
                self.open = None
        elif action == "paste" and self.name.editing:
            import bpy
            field.paste(self.name, clean((bpy.context.window_manager.clipboard or "").strip()))
        elif action == "pack_slot":
            if self.open is not None:
                self.slots[self.open] = value
            self.open = None
        else:
            return False
        if action not in {"pack_name", "paste"}:
            self.name.editing = False
        return True

    def key_event(self, event, clipboard):
        """Typing into the file name; an open slot list owns every key (Escape/Tab closes it)."""
        if not self.expanded:
            return False
        if self.open is not None:
            if event.type in {'ESC', 'TAB'}:
                self.open = None
            return True
        if not self.name.editing:
            return False
        typed = getattr(event, "unicode", "") or ""
        command = bool(event.ctrl or event.oskey)
        if typed and not command and event.value == 'PRESS':
            typed = clean(typed)
            if not typed:   # A character no file name here holds: used, nothing typed.
                return True
        outcome = None if event.value != 'PRESS' else field.field_key(self.name, event.type, typed, command,
                                                                      clipboard)
        if outcome in {"submit", "cancel"}:
            self.name.editing = False
        elif outcome is None:
            return False
        self.name.text = clean(self.name.text)
        if self.name.cursor is not None:
            self.name.cursor = min(self.name.cursor, len(self.name.text))
        return True
