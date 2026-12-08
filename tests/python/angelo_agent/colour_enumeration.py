# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Enumerate every callable of the colour libraries, as the confinement walks them
(bpy_angelo_guard_confine_pipeline_unclassified.cc; doc/angelo/script_confinement_pipeline.rst, "Every call
classified"), for scripts/angelo/colour_audit.py.

Run with Blender's own Python outside the app, where nothing is gated yet:
    <build>/bin/<version>/python/bin/python3.13 tests/python/angelo_agent/colour_enumeration.py OUT.json

Each callable: its id (``module:Owner.name``, a setter ``...=set``, a submodule's function ``module.Sub:name``), its
kind, the parameters of each overload pybind11's signature lists (``None``: none could be read), and its digest
(FNV-1a 64 of the ``__doc__`` the walk reads, which holds every overload's signature). Each module's ``__version__``.
The confinement allows an audited id only with the same digest, in a module of the same version.
"""
import importlib
import json
import re
import sys

MODULES = ("PyOpenColorIO.PyOpenColorIO", "OpenImageIO.OpenImageIO", "OpenEXR", "MaterialX.PyMaterialXCore",
           "MaterialX.PyMaterialXFormat", "MaterialX.PyMaterialXGenShader", "MaterialX.PyMaterialXGenGlsl",
           "MaterialX.PyMaterialXGenOsl", "MaterialX.PyMaterialXGenMdl", "MaterialX.PyMaterialXGenMsl",
           "MaterialX.PyMaterialXRender", "MaterialX.PyMaterialXRenderGlsl", "MaterialX.PyMaterialXRenderOsl",
           "MaterialX.PyMaterialXRenderMsl")
SLOTS = ("wrapper_descriptor", "method_descriptor", "getset_descriptor", "member_descriptor")


def digest(callable_):
    """FNV-1a 64 of its ``__doc__`` (as the confinement computes it), the hex digits after ``0x`` left out: pybind11
    writes a default argument's repr, which can hold its address."""
    doc = getattr(callable_, "__doc__", None)
    text = re.sub(rb"0x[0-9A-Fa-f]+", b"0x", (doc if isinstance(doc, str) else "").encode("utf-8"))
    value = 1469598103934665603
    for byte in text:
        value = ((value ^ byte) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return "%016x" % value


def described(raw):
    """What the walk reads a class dict entry's ``__doc__`` from."""
    if isinstance(raw, property):
        return raw.fset
    if isinstance(raw, (staticmethod, classmethod)):
        return raw.__func__
    return getattr(raw, "__func__", raw) if type(raw).__name__ == "instancemethod" else raw


def _split(text):
    """Top-level comma split (brackets nest)."""
    parts, depth, current = [], 0, ""
    for char in text:
        depth += char in "([{"
        depth -= char in ")]}"
        if char == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
    return [part.strip() for part in parts + [current] if part.strip()]


def overloads(callable_, name):
    """``[{"params": [{"name", "type"}]}]`` from pybind11's signature lines, or ``[{"params": None}]``."""
    doc = getattr(callable_, "__doc__", None)
    found = []
    for line in (doc if isinstance(doc, str) else "").splitlines():
        match = re.match(r"^\s*(?:\d+\.\s+)?(\w*)\((.*)\)\s*(?:->.*)?$", line)
        if match is None or match.group(1) not in ("", name):
            continue
        params = []
        for part in _split(match.group(2)):
            if part in ("/", "*"):
                continue   # Positional-only and keyword-only markers.
            if part.startswith("*"):
                params.append({"name": part.lstrip("*"), "type": "?"})
                continue
            head = part.split("=", 1)[0]
            label, _, kind = head.partition(":")
            params.append({"name": label.strip(), "type": kind.strip() or "?"})
        found.append({"params": params})
    generic = [entry for entry in found if [param["name"] for param in entry["params"]] == ["args", "kwargs"]]
    if len(found) > len(generic):
        found = [entry for entry in found if entry not in generic]   # pybind11's "Overloaded function." heading.
    return found or [{"params": None}]


def _own(cls, module_name):
    own = getattr(cls, "__module__", None) or ""
    return own != "" and (own == module_name or module_name.startswith(own + "."))


def _record(found, ident, module_name, kind, raw, name):
    callable_ = described(raw)
    found.append({"id": ident, "module": module_name, "kind": kind, "digest": digest(callable_),
                  "overloads": overloads(callable_, name)})


def walk_class(found, module_name, cls, owner, seen):
    if id(cls) in seen:
        return
    seen.add(id(cls))
    for name, raw in list(vars(cls).items()):
        ident = "%s:%s.%s" % (module_name, owner, name)
        if isinstance(raw, type):
            if _own(raw, module_name):
                walk_class(found, module_name, raw, owner + "." + name, seen)
        elif isinstance(raw, property):
            if raw.fset is not None:
                _record(found, ident + "=set", module_name, "property_set", raw, "")
        elif type(raw).__name__ in SLOTS and name != "__init__":
            continue
        elif isinstance(raw, (staticmethod, classmethod)) or callable(raw):
            kind = "init" if name == "__init__" else "static" if isinstance(raw, staticmethod) else \
                "class" if isinstance(raw, classmethod) else "method"
            _record(found, ident, module_name, kind, raw, name)


def walk_module(found, module_name, holder, holder_name, seen):
    if id(holder) in seen:
        return
    seen.add(id(holder))
    for name, value in list(vars(holder).items()):
        if len(name) > 4 and name.startswith("__") and name.endswith("__"):
            continue
        if type(value).__name__ == "module":
            if getattr(value, "__name__", "") == holder_name + "." + name:
                walk_module(found, module_name, value, value.__name__, seen)
        elif isinstance(value, type):
            if _own(value, module_name):
                walk_class(found, module_name, value, name, seen)
        elif callable(value):
            _record(found, "%s:%s" % (holder_name, name), module_name, "function", value, name)


def module_version(module, module_name):
    """Its ``__version__``, or for MaterialX's extension modules (which have none) the library's own
    ``getVersionString()``, as the confinement reads them."""
    version = getattr(module, "__version__", "")
    if isinstance(version, str) and version or not module_name.startswith("MaterialX."):
        return version if isinstance(version, str) else ""
    return str(importlib.import_module("MaterialX.PyMaterialXCore").getVersionString())


def enumerate_all():
    found, versions = [], {}
    for module_name in MODULES:
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue   # Not in this build (a GPU shader generator without its dependency).
        versions[module_name] = module_version(module, module_name)
        walk_module(found, module_name, module, module_name, set())
    return {"platform": sys.platform, "versions": versions, "callables": found}


if __name__ == "__main__":
    result = enumerate_all()
    with open(sys.argv[1], "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=0, sort_keys=True)
    print(len(result["callables"]), "callables", result["versions"])
