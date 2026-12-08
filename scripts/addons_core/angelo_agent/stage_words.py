# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No private name leaves a program's refusal.

Staging gives every copy of a declared ID a private name (``__angelo_copy_…``, ``__angelo_clone_…``), a new object
a placeholder until commit (``__angelo_name_…``), a used-up object one of its own (``__angelo_used_…``) and the
stage its own scene and collection. Results and check rows already show public names (``stage_names.shown``,
``program_objects``); a refusal's words reached the model, the chat history and Copy Technical Details as written,
so a model could target a name that resolves to nothing (break-it F2 be5cff256e9 S-1: "Camera '__angelo_clone_…'
(kept by Object '__angelo_copy_…')"). ``program_jobs._error``, the one way out of a failed program, rewrites them
with the stage's own maps, and any private name no map knows loses its private part. Pure Python, no bpy import.
"""

import re

PRIVATE = "__angelo_"
# Whatever no map names: a copy keeps the name it copies; the rest say what they stand for. Order matters (longest
# prefix first). The stage id after a copy's prefix is at most 8 characters (program_objects, stage_names.hide).
_LEFT = ((re.compile(r"__angelo_(?:copy|clone)_[0-9A-Za-z]{1,8}_"), ""),
         (re.compile(r"__angelo_used_[0-9a-f]+"), "an object used up earlier in this program"),
         (re.compile(r"__angelo_(?:name|rename)_[0-9a-f]+"), "a new object"),
         (re.compile(r"__angelo_stage_objects_[0-9A-Za-z_]+"), "the scene's collection"),
         (re.compile(r"__angelo_stage_[0-9A-Za-z_]+"), "the scene"))


def names(stage):
    """Private name -> the name the model knows, from the stage's own records."""
    from . import stage_names
    from .program_names import CLAIMS, current_name
    from .program_temporaries import USED_OBJECTS
    extras = getattr(stage, "extras", None) or {}
    found = dict(extras.get(stage_names.NAMES) or {})
    found.update(extras.get(CLAIMS) or {})
    used = extras.get(USED_OBJECTS) or {}
    if isinstance(used, dict):
        found.update({private: "%s (used up earlier in this program)" % alias for private, alias in used.items()})
    for handle, obj in dict(getattr(stage, "objects", None) or {}).items():
        try:
            found[obj.name] = current_name(extras, handle, obj)
        except (ReferenceError, AttributeError):   # A suspended stage's object: its record still names it.
            continue
    return {key: value for key, value in found.items()
            if isinstance(key, str) and key.startswith(PRIVATE) and isinstance(value, str)}


def public_text(text, known):
    """``text`` with each private name in ``known`` replaced (longest first), then any other private part dropped."""
    if PRIVATE not in text:
        return text
    for private in sorted(known, key=len, reverse=True):
        text = text.replace(private, known[private])
    for pattern, words in _LEFT:
        text = pattern.sub(words, text)
    return text


def public_value(value, known):
    """``value`` with every string in it, nested in dicts, lists and tuples (keys too), in public names."""
    if isinstance(value, str):
        return public_text(value, known)
    if isinstance(value, dict):
        return {public_value(key, known): public_value(item, known) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        items = [public_value(item, known) for item in value]
        return type(value)(*items) if hasattr(value, "_fields") else type(value)(items)   # A named tuple: by position.
    return value


def public_error(stage, error):
    """``error`` with every string it carries in public names: each of its ``args`` and every attribute a result
    reads (``details``, a context change, a cleanup error), nested; its type and closed ``code`` kept. The names are
    kept on it for ``public_result``, since the stage is gone by the time the result is complete."""
    try:
        known = names(stage) if stage is not None else {}
    except Exception:   # noqa: BLE001 - a stage that cannot be read still loses its private parts.
        known = {}
    error.args = public_value(tuple(getattr(error, "args", ()) or ()), known)
    for attribute, value in list(vars(error).items()) if hasattr(error, "__dict__") else ():
        if attribute != "code" and not attribute.startswith("_"):
            try:
                setattr(error, attribute, public_value(value, known))
            except (AttributeError, TypeError):   # A read-only attribute keeps its value; args still carry the words.
                continue
    error._public_names = known
    return error


def public_result(job, error):
    """The failed job's whole result (what the model, the chat history and Copy Technical Details read) in public
    names, with the names ``public_error`` kept from the stage."""
    job.result = public_value(job.result, getattr(error, "_public_names", {}))
    return job.result
