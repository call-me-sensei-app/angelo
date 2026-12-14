# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The refusal of an unknown native action kind, naming the nearest documented kinds (no bpy dependency).

``action_catalog.validate_operation`` refuses an operation whose ``kind`` isn't a documented action. A bare "choose a
documented kind" names none, so a model that guessed a name (often one of Angelo's tool names, or a verb-object
order the catalog writes object-verb) can only guess again; with the nearest kinds named it can correct itself, and
look their parameters up with ``angelo_agent_capabilities`` (family ACTIONS) first. Nearness is general and comes
from the catalog's own names: the names' character similarity, the share of their words in common in any order, and
a word the asked name shares with few kinds' names (the catalog names a kind family first: ``light_create``,
``light_configure``), with Angelo's own ``angelo_`` tool prefix set aside. No name is special-cased.

Model-facing English, never translated.
"""

import difflib
import json
import re

NEAREST = 3          # Kinds named at most.
CUTOFF = 0.6         # Below this score, a kind isn't near enough to name.
TELLING_SHARE = 0.1  # A word in more kinds' names than this share (at least 3) tells them apart too little.
KEY_SHAPE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}")   # A key name the refusal may name.
TOOL_PREFIX = "angelo_"


def _words(name):
    return {word for word in name.split("_") if word}


def _normal(asked):
    a = asked.lower().strip()
    a = a[len(TOOL_PREFIX):] if a.startswith(TOOL_PREFIX) else a
    return a.replace("-", "_").replace(" ", "_").replace(".", "_")


def score(asked, kind, named=None):
    """How near ``kind`` is to ``asked`` (0 to 1). ``named``: for each word, how many kinds' names hold it (a word
    few names hold is a family's name, worth naming its kinds)."""
    a, k = _normal(asked), kind.lower()
    common = _words(a) & _words(k)
    overlap = len(common) / len(_words(a) | _words(k)) if common else 0.0
    if common and _words(k) <= _words(a):   # Every word of the kind is in what was asked: "set_transform".
        overlap = max(overlap, 0.75)
    family = 0.0
    if named:
        limit = max(3, TELLING_SHARE * named["*"])
        rare = [
            0.55 + 0.35 / named[word] + (0.05 if k.startswith(word + "_") else 0.0)
            for word in common
            if 0 < named.get(word, 0) <= limit
        ]
        family = max(rare, default=0.0)
    return max(difflib.SequenceMatcher(None, a, k).ratio(), overlap, family)


def nearest(asked, kinds):
    """The documented kinds nearest ``asked``, best first (at most ``NEAREST``), or ``[]``."""
    if not isinstance(asked, str) or not _normal(asked):
        return []
    named = {"*": len(kinds)}
    for kind in kinds:
        for word in _words(kind.lower()):
            named[word] = named.get(word, 0) + 1
    ranked = sorted(((score(asked, kind, named), kind) for kind in kinds), key=lambda pair: (-pair[0], pair[1]))
    return [kind for value, kind in ranked[:NEAREST] if value >= CUTOFF]


def _named_elsewhere(operation, kinds):
    """``(key, value, nearest kinds)`` of the operation's top-level string that is nearest a documented kind, when
    its ``kind`` is missing: a model often names the action under another key ("tool", "action", "name"...). Any key
    but ``target`` (a handle) is read, best match first; None when no value is near a kind."""
    if not isinstance(operation, dict):
        return None
    best = None
    for key, value in operation.items():
        if key in ("kind", "target") or not isinstance(value, str) or not value.strip():
            continue
        found = nearest(value, kinds)
        if found:
            top = score(value, found[0])
            if best is None or top > best[0]:
                best = (top, key, value, found)
    return best[1:] if best else None


def _key_shown(key):
    """The key a missing kind was found under, as the refusal names it: a short identifier ("tool", "action"), or
    ``None`` for anything else. The refusal never echoes what the model sent as a value (an unknown kind is never
    echoed: test_native_typed_refusals); a short key name tells the model where it put the action."""
    return json.dumps(key) if isinstance(key, str) and KEY_SHAPE.fullmatch(key) else None


def refusal(asked, kinds, operation=None):
    """The refusal's sentence for an operation whose kind is ``asked`` (any JSON value); ``operation`` (the whole
    operation, when it is a dict) lets a missing kind be matched from the key the model used instead. Names the
    nearest documented kinds; never echoes the model's own values."""
    if not isinstance(asked, str):
        named = _named_elsewhere(operation, kinds)
        if named:
            key, _value, found = named
            shown = _key_shown(key)
            where = ("its %s value names an action" % shown) if shown else "another of its values names an action"
            return ("Choose a documented native action kind: the operation's \"kind\" is %s; %s. Nearest kinds: "
                    "%s. angelo_agent_capabilities with family ACTIONS and these names gives their exact parameters."
                    % ("missing" if asked is None else "not a name", where, ", ".join(found)))
        return ("Choose a documented native action kind: the operation's \"kind\" must be one of the catalog's "
                "names (angelo_agent_capabilities, family ACTIONS, lists them).")
    found = nearest(asked, kinds)
    if found:
        return ("Choose a documented native action kind: the operation's \"kind\" is not one. Nearest: %s. "
                "angelo_agent_capabilities with family ACTIONS and these names gives their exact parameters."
                % ", ".join(found))
    return ("Choose a documented native action kind: the operation's \"kind\" is not one, and no documented kind "
            "is near it. angelo_agent_capabilities with family ACTIONS lists them.")
