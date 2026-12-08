# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every callable of the colour libraries is classified, in the app (test_blender_confinement_pipeline;
doc/angelo/script_confinement_pipeline.rst, "Every call classified").

Walks PyOpenColorIO's, OpenImageIO's, OpenEXR's and MaterialX's extension modules as the confinement does
(bpy_angelo_guard_confine_pipeline_unclassified.cc): module and submodule functions, each class's methods, static
and class methods, constructors, property setters and nested classes. Each must be gated (a table row's judge, or
the refusing gate an unaudited call gets) or allowed by the audit (assets/colour_audited.json). An audited id the
app doesn't have is reported (another platform's build), never counted as classified.
"""
import importlib
import json
import sys
from pathlib import Path

from colour_enumeration import MODULES, described, digest, module_version  # noqa: E402  The enumeration's rules.
SLOTS = ("wrapper_descriptor", "method_descriptor", "getset_descriptor", "member_descriptor")


SLOT_GATES = set()   # (module, owner, "__init__") of gates on a static type's slot (``_angelo_guard``).
AUDIT = {"allowed": {}, "versions": {}}


def _allowed(ident, module_name, raw):
    """As the confinement allows it: listed with this signature's digest, for this module's version."""
    module = sys.modules.get(module_name)
    version = module_version(module, module_name) if module is not None else None
    return AUDIT["versions"].get(module_name) == version and \
        digest(described(raw)) in AUDIT["allowed"].get(ident, ())


def _own(cls, module_name):
    own = getattr(cls, "__module__", None) or ""
    return own != "" and (own == module_name or module_name.startswith(own + "."))


ALLOWED = set()   # Ids that run ungated, as the audit allows.


MISMATCHED = set()   # Audited ids whose signature or module version this build doesn't match (refused here).
MISSING = []   # Modules this build doesn't have.
FOUND = set()   # Every id walked.


def _mark(found, ident, gated, module_name, raw, judge_own=False):
    """``judge_own``: a judge's own accessor sits there (the XInclude reader setter), not the library's."""
    matches = ident in AUDIT["allowed"] and _allowed(ident, module_name, raw)   # A gate keeps its original's doc.
    if ident in AUDIT["allowed"] and not matches and not judge_own:
        MISMATCHED.add(ident)
    allowed = not gated and matches
    found[ident] = gated or allowed
    if allowed:
        ALLOWED.add(ident)


def _gated(value):
    """A gate (a module function's), or a class entry holding one: a builtin function over the gate's capsule inside an
    instance, static or class method (bpy_angelo_guard_confine_pipeline_entries.cc)."""
    if type(value).__name__ == "PipelineGate":
        return True
    inner = getattr(value, "__func__", None)
    return inner is not None and (type(inner).__name__ == "PipelineGate" or (
        type(inner).__name__ == "builtin_function_or_method" and
        "angelo.pipeline_gate" in repr(getattr(inner, "__self__", None))))


def _walk_class(found, module_name, cls, owner, seen):
    if id(cls) in seen:
        return
    seen.add(id(cls))
    for name, raw in list(vars(cls).items()):
        ident = "%s:%s.%s" % (module_name, owner, name)
        if isinstance(raw, type):
            if _own(raw, module_name):
                _walk_class(found, module_name, raw, owner + "." + name, seen)
        elif isinstance(raw, property):
            if raw.fset is not None:
                own = (module_name, owner, name + "=judge") in SLOT_GATES   # A judge's own setter (pipeline_gates).
                _mark(found, ident + "=set", _gated(raw.fset) or own, module_name, raw, own)
        elif type(raw).__name__ in SLOTS and name != "__init__":
            continue
        elif type(raw).__name__ in SLOTS:   # A static type's constructor: a gate replaces its C slot, not this.
            _mark(found, ident, (module_name, owner, "__init__") in SLOT_GATES, module_name, raw)
        elif isinstance(raw, (staticmethod, classmethod)) or callable(raw):
            _mark(found, ident, _gated(raw), module_name, raw)


def _walk_module(found, module_name, holder, holder_name, seen):
    if id(holder) in seen:
        return
    seen.add(id(holder))
    for name, value in list(vars(holder).items()):
        if name.startswith("__") and name.endswith("__"):
            continue
        if type(value).__name__ == "module":
            if getattr(value, "__name__", "") == holder_name + "." + name:
                _walk_module(found, module_name, value, value.__name__, seen)
        elif isinstance(value, type):
            if _own(value, module_name):
                _walk_class(found, module_name, value, name, seen)
        elif callable(value):
            _mark(found, "%s:%s" % (holder_name, name), _gated(value), module_name, value)


def classified(addon_folder):
    """``(unclassified, stale, counted, ungated)``: callables neither gated nor audited; audited ids the app lacks;
    how many were walked; how many run ungated (allowed by the audit: a version or signature the audit doesn't
    match would leave none)."""
    AUDIT.update(json.loads((Path(addon_folder) / "assets" / "colour_audited.json").read_text(encoding="utf-8")))
    audited = set(AUDIT["allowed"])
    import _bpy
    SLOT_GATES.update(tuple(row) for row in _bpy._angelo_guard.pipeline_gates())
    found = {}
    for module_name in MODULES:
        try:
            module = importlib.import_module(module_name)
        except ImportError as error:
            MISSING.append("%s: %s" % (module_name, error))   # Reported: a GPU shader generator without its backend.
            continue
        _walk_module(found, module_name, module, module_name, set())
    unclassified = sorted(ident for ident, classified_now in found.items() if not classified_now)
    stale = sorted(audited - set(found))
    FOUND.update(found)
    return unclassified, stale, len(found), len(ALLOWED)


def matched():
    """``(mismatched, missing, per_module)`` after ``classified``: audited ids this build's signatures or versions don't
    match, the modules it lacks, and per module [audited ids it has, how many of them match]."""
    per_module = {}
    for ident in AUDIT["allowed"]:
        if ident not in FOUND:
            continue   # Another platform's (a GPU backend this build lacks).
        head = ident.split(":", 1)[0]
        module = next((name for name in MODULES if head == name or head.startswith(name + ".")), head)
        entry = per_module.setdefault(module, [0, 0])
        entry[0] += 1
        entry[1] += ident not in MISMATCHED
    return sorted(MISMATCHED), list(MISSING), per_module
