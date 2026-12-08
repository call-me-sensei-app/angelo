# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture set's high-to-low pieces (``pairs``): their check and their declaration. Pure.

Contract: doc/angelo/long_jobs.rst, "Texture sets" ("Many pieces high to low"). ``bake_maps_spec`` validates the
request and calls ``check_pairs``; ``job_spec`` declares ``pairs`` with ``pairs_schema``. Model-facing refusals are
English.
"""

MAX_PAIRS = 16   # High-to-low targets in one job (``pairs``), each with its own sources.


def _error(message):
    from .bake_maps_spec import BakeMapsError
    return BakeMapsError(message, code="VALIDATION")


def check_pairs(pairs, handle_check, max_sources=8):
    """``pairs`` checked: 1 to ``MAX_PAIRS`` of ``{"target", "sources", "cage"?}``, every target named once and
    never another pair's source or cage; one source may serve several targets (a high mesh over a split low one)."""
    if type(pairs) is not list or not 1 <= len(pairs) <= MAX_PAIRS:
        raise _error("pairs lists 1 to %d {target, sources} objects" % MAX_PAIRS)
    def bare(value):   # A pointer's {"object": handle} form is its handle.
        return value["object"] if type(value) is dict and set(value) == {"object"} else value

    out = []
    for pair in pairs:
        if type(pair) is not dict or not {"target", "sources"} <= set(pair) or set(pair) - {"target", "sources", "cage"}:
            raise _error("Each of pairs is {target, sources, cage (optional)}")
        sources = pair["sources"]
        if type(sources) is not list or not 1 <= len(sources) <= max_sources:
            raise _error("Each pair's sources lists 1 to %d objects to bake from" % max_sources)
        checked = {"target": handle_check(bare(pair["target"]), "Each pair's target"),
                   "sources": [handle_check(bare(item), "Each pair's sources") for item in sources]}
        if len(set(checked["sources"])) != len(sources) or checked["target"] in checked["sources"]:
            raise _error("A pair's sources are other objects than its target, each named once")
        if "cage" in pair:
            checked["cage"] = handle_check(bare(pair["cage"]), "A pair's cage")
            if checked["cage"] in [checked["target"], *checked["sources"]]:
                raise _error("A pair's cage is its own object: a copy of its target that encloses its sources")
        out.append(checked)
    targets = [pair["target"] for pair in out]
    if len(set(targets)) != len(targets):
        raise _error("pairs names each target once")
    others = {handle for pair in out for handle in [*pair["sources"], *([pair["cage"]] if "cage" in pair else [])]}
    if others & set(targets):
        raise _error("A pair's target is never another pair's source or cage")
    return out


def pairs_schema(handle):
    """The declaration of ``pairs``. Its objects are pointers (fields naming objects inside an argument), so each is
    ``action_schema_types.POINTER`` itself: the short or long handle, a $alias, or any of them as {"object": ...}, as
    every pointer takes (test_native_schema_consistency: a pointer built from the job tools' own handle took neither a
    $alias nor the other handle length). Read-backs show pointers wrapped, and a model that wrote one so was refused.
    The handle typing is how ``identifiers.expand_call`` finds the fields whose short forms (``o4``) it resolves; typed
    as plain strings, every short handle a model sent in a pair was refused. ``handle``: the tools' own, unused here
    (kept so every declaration builds alike)."""
    import copy
    from .action_schema_types import POINTER
    pointer = copy.deepcopy(POINTER)
    return {"type": "array", "items": {"type": "object", "properties": {
        "target": pointer, "sources": {"type": "array", "items": pointer}, "cage": pointer},
        "required": ["target", "sources"], "additionalProperties": False}}
