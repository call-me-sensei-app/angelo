# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The one way a GUI suite changes the interface language or scale: record the starting look, restore it after.

A suite that sets ``view.language = "en_US"`` (or a fixed ``ui_scale``) to "get back to normal" draws English in a
German or Arabic variant run, so that variant's pass proves nothing about the language it names (2.2.0: about 70
suites did; test_native_gui_look_pin.py now fails any new direct assignment). Change the look only through here:

    with qa_look.look(language="ar_EG"):          # a capture that must be Arabic whatever the variant
        ...
    token = qa_look.apply(language="de_DE", scale=2.0)   # a timer-driven suite whose steps span several ticks
    ...
    qa_look.restore(token)                        # back to the look the run started in, never to a fixed English

``language=None`` / ``scale=None`` keep the current value, so ``look(scale=2.0)`` in a German run stays German.
A capture that must be in one language names it in its file name (``-de``, ``_ar_EG``): the audit kit compares the
drawn language with that name, else with the variant's.
"""

import contextlib

FIELDS = ("language", "use_translate_interface", "use_translate_tooltips", "use_translate_reports", "ui_scale")
TRANSLATE = ("use_translate_interface", "use_translate_tooltips", "use_translate_reports")


def _view(view=None):
    if view is not None:
        return view
    import bpy
    return bpy.context.preferences.view


def current(view=None):
    """The look as it is now: a token ``restore`` puts back."""
    view = _view(view)
    return {"view": view, "values": {name: getattr(view, name) for name in FIELDS if hasattr(view, name)}}


def apply(language=None, scale=None, view=None):
    """Change the language and/or scale; returns the token of the look before, for ``restore``.

    English requests set the English locale and turn translation off. Other languages turn translation on.
    """
    token = current(view)
    view = token["view"]
    if language is not None:
        english = language in ("en_US", "en_GB", "")
        view.language = "en_US" if english else language
        for name in TRANSLATE:
            if hasattr(view, name):
                setattr(view, name, not english)
    if scale is not None:
        view.ui_scale = scale
    return token


def restore(token):
    """Put back exactly the look ``current``/``apply`` recorded (language first, so a translated scale redraws once)."""
    view, values = token["view"], token["values"]
    for name in FIELDS:
        if name in values and getattr(view, name) != values[name]:
            setattr(view, name, values[name])


@contextlib.contextmanager
def look(language=None, scale=None, view=None):
    token = apply(language=language, scale=scale, view=view)
    try:
        yield token["view"]
    finally:
        restore(token)
