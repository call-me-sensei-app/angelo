# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's wrapped kinds as program operations (doc/angelo/wrapped_ops.rst, "The runner").

Each kind in ``wrapped_op_modules.AGENT_KINDS`` is an ordinary operation of ``angelo_scene_program``:
``{"kind": <kind>, "target": <handle>, "parameters": {...}}``. ``action_schemas`` adds them to the program's kinds,
so validation, the read and write sets, the approval card, Auto's bounded rule, the commit scope and the one Undo
are the typed program's own. None is in a core list (``plan_kinds``): only its name is always sent, and its schema
comes with a lookup (``agent_schema``).

This module is the pure half: the schema a model reads, a call's validation, the objects it reads and writes and
the families its commit carries. ``wrapped_op_runner`` runs it on the stage.

* **Target.** The declaration's ``target`` type; the operation's target is a document handle or ``$alias``. Its
  ``target_property``, when declared, is filled with the staged target's name, so a model never names it twice.
* **Writes.** ``mutates`` names the families the target's commit carries (and each write handle's). An operation
  with no ``mutates`` only reads its target (a game rig built beside its control rig): the target belongs in the read
  set. Read handles are read; write handles are written.
* **Scene-level operations** (``target`` None) are not enabled yet: their writes need the scene binding that
  ``world_configure`` uses. ``agent_declarations`` refuses one in ``AGENT_KINDS`` until the runner carries it.

Pure Python; no Blender access.
"""

import hashlib
from collections.abc import Mapping

from . import read_only, wrapped_op_params, wrapped_ops
from .refusal_codes import RefusalError

SCENE_FAMILIES = frozenset({"scene", "world", "world_nodes", "markers"})   # Carried by the scene's binding.
# The families program_commit carries for a written object (its data swap, transforms, stacks, animation and pose).
# An enabled kind declares only these, so nothing it is allowed to change is dropped at commit.
# Material slots travel with a data swap (mesh, data).
CARRIED = frozenset({"mesh", "armature", "curve", "data", "transforms", "modifiers", "particles", "vertex_groups",
                     "animation", "nla_stack", "pose", "pose_constraints"})


def _enabled(kind, item):
    """Refuse an AGENT_KINDS entry the runner cannot carry exactly."""
    if item["target"] is None or set(item["mutates"]) & SCENE_FAMILIES:
        raise ValueError("%s: scene-level writes are not carried by the runner yet; it stays script-only" % kind)
    if item["source"] != "angelo":
        raise ValueError("%s: a bundled add-on's operator is not carried by the runner yet" % kind)
    if not set(item["mutates"]) <= CARRIED:
        raise ValueError("%s: commit does not carry %s for a written object" % (
            kind, ", ".join(sorted(set(item["mutates"]) - CARRIED))))
    if not item.get("input_bound") or not item.get("cost"):
        raise ValueError("%s: an enabled kind has a calibrated cost and the grid's input_bound (wrapped_op_cost)" % kind)


def _helpers():
    """``_copy`` and ``digest``, recursing through their own closure, never a module name a script could rebind for
    a region: with ``_copy`` rebound, a read once handed out the master itself, and an edit through it made every
    later read of the kind refuse for the session (break-it N5-R4)."""
    def copy(value):
        """A fresh deep plain copy: dicts and lists anew, frozensets and tuples rebuilt; functions and other values
        kept."""
        if isinstance(value, Mapping):
            return {key: copy(item) for key, item in value.items()}
        if isinstance(value, list):
            return [copy(item) for item in value]
        if isinstance(value, tuple):
            return tuple(copy(item) for item in value)
        return value

    def canonical(value):
        """What a digest of a declaration covers: every value, and each function or class by its identity."""
        if isinstance(value, Mapping):
            return ["map", sorted(([repr(key), canonical(item)] for key, item in value.items()),
                                  key=lambda row: row[0])]
        if isinstance(value, (list, tuple)):
            return ["seq", [canonical(item) for item in value]]
        if isinstance(value, (set, frozenset)):
            return ["set", sorted(repr(item) for item in value)]
        if callable(value):
            return ["code", getattr(value, "__module__", ""), getattr(value, "__qualname__", ""), id(value)]
        return ["value", repr(value)]

    def digest(value):
        return hashlib.blake2b(repr(canonical(value)).encode(), digest_size=32).hexdigest()
    return copy, digest


_copy, digest = _helpers()


def _sealed():
    """The enabled declarations, built once (``action_schemas`` imports this module as the add-on loads, before any
    agent script) and held in this closure as a private plain copy nothing outside it ever sees: no registry, declaring
    module, frozen table or earlier copy is read again. Each read returns a fresh deep copy, checked against the
    seal-time digest (also held here), so neither an in-place edit of a container a script can reach nor a swapped
    class reaches a call (break-it M2, M2-R2). A confined script cannot read an installed function's closure
    (script_confinement.rst); functions in a declaration are kept as they are (their code cannot be changed either)."""
    master = digests = kinds = None
    copy, digest_of = _copy, digest   # Bound here, as this module loads: never looked up again.

    def build():
        nonlocal master, digests, kinds
        operations = wrapped_ops.registry()
        built = {}
        for kind in wrapped_ops.agent_kinds(operations):
            item = copy(read_only.thawed(operations[kind]))
            _enabled(kind, item)
            built[kind] = item
        master, digests, kinds = built, {kind: digest_of(item) for kind, item in built.items()}, frozenset(built)

    def declaration(kind):
        if master is None:
            build()
        item = copy(master[kind])
        # Defence in depth (break-it N4): nothing outside reaches the master, so this fires only when a copy comes to
        # share a container: an edit made through it is then refused at the next read, never used.
        if digest_of(item) != digests[kind]:
            raise RefusalError("the sealed declaration of %s no longer matches its seal" % kind, code="INTERNAL_ERROR")
        return item

    def names():
        if master is None:
            build()
        return tuple(master)

    def enabled():
        if master is None:
            build()
        return kinds
    return declaration, names, enabled


declaration, _names, _enabled_kinds = _sealed()   # A fresh, seal-checked copy of one kind's declaration per call.


def agent_declarations():
    """``{kind: declaration}`` (fresh copies) for every kind the agent may call, in ``AGENT_KINDS`` order."""
    return {kind: declaration(kind) for kind in _names()}


def is_wrapped(kind):
    return kind in _enabled_kinds()


def program_schema(declaration):
    """What a call's parameters are validated against (a fresh plain copy): the declared schema without its
    ``target_property``, also out of ``required`` and ``dependentRequired``."""
    schema = read_only.thawed(declaration["parameters"])
    target = declaration.get("target_property")
    if target:
        schema["properties"].pop(target)
        schema["required"] = [name for name in schema.get("required", ()) if name != target]
        if "dependentRequired" in schema:
            schema["dependentRequired"] = {name: [other for other in needs if other != target]
                                           for name, needs in schema["dependentRequired"].items() if name != target}
    return schema


def extend(parameter_schemas, operation_schemas, mutations, obj, handle):
    """Add the agent's kinds to ``action_schemas``' tables: the parameters as a model reads them, the operation
    (kind, a handle target, parameters) and the families (``object`` and the declared ones, or none when the operation
    only reads its target). Returns the kinds added."""
    for kind, item in agent_declarations().items():
        parameter_schemas[kind] = wrapped_op_params.agent_schema(read_only.thawed(item))
        operation_schemas[kind] = obj({"kind": {"const": kind}, "target": handle,
                                       "parameters": parameter_schemas[kind]}, ["kind", "target", "parameters"])
        mutations[kind] = (("object",) + tuple(sorted(item["mutates"]))) if item["mutates"] else ()
    return frozenset(agent_declarations())


def validate(operation):
    """A canonical wrapped operation (``action_catalog.validate_operation`` hands its kinds here)."""
    if set(operation) - {"kind", "target", "parameters"}:
        raise ValueError("operation has fields %s; it takes kind, target and parameters"
                         % ", ".join(sorted(set(operation) - {"kind", "target", "parameters"})))
    item = declaration(operation["kind"])
    target = operation.get("target")
    if not isinstance(target, str) or not target:
        raise ValueError("%s needs a target: the handle of the %s object it acts on"
                         % (operation["kind"], item["target"].lower()))
    wrapped_op_params.validate({"type": "string", "handle": {"object_type": item["target"], "role": "write"}},
                               target, "operation.target")
    parameters = wrapped_op_params.validate(program_schema(item), operation.get("parameters", {}),
                                            "operation.parameters")
    return {"kind": operation["kind"], "target": target, "parameters": parameters}


def handles(operation):
    """``[(path, handle, object_type, role), ...]``: the target first (role ``write`` when the operation writes it,
    else ``read``), then every handle in its parameters."""
    item = declaration(operation["kind"])
    target = ("target", operation["target"], item["target"], "write" if item["mutates"] else "read")
    return [target] + wrapped_op_params.handles(program_schema(item), operation["parameters"])


def references(operation):
    """Every object the operation reads or writes (the read and write sets must declare them)."""
    return tuple(dict.fromkeys(handle for _path, handle, _type, _role in handles(operation)))


def written(operation):
    """The objects the operation changes: its target when it ``mutates`` it, and its write handles."""
    return tuple(dict.fromkeys(handle for _path, handle, _type, role in handles(operation) if role == "write"))


def families(operation):
    """The families the commit carries for each written object: the declared ``mutates``."""
    return sorted(declaration(operation["kind"])["mutates"])


def resource_dependencies(operation):
    """``action_catalog.resource_dependencies`` for a wrapped kind."""
    mutates = families(operation)
    return {"references": list(references(operation)), "mutates": (["object"] + mutates) if mutates else [],
            "creates": sorted(declaration(operation["kind"])["creates"] or ()), "requires_object_mode": True,
            "properties": [], "private_mesh": "mesh" in mutates, "private_action": "animation" in mutates}


def note(kind):
    """The lookup's note: what the schema cannot say (the target, the guide, what it changes)."""
    item = declaration(kind)
    words = "%s runs %s on the %s target's staged copy" % (kind, item["operator"], item["target"].lower())
    words += "; it changes %s" % ", ".join(sorted(item["mutates"])) if item["mutates"] else "; it only reads it"
    if item["creates"]:
        words += " and may add %s" % ", ".join(sorted(item["creates"]))
    return words + ". Feature guide: %s." % item["guide"]
