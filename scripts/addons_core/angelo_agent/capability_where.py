# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where an unknown name of a capability lookup lives (``plan_schema.lookup``'s ``see``).

A lookup listed a name it didn't know and nothing more. In live sessions the model asked for names that exist
elsewhere: a check's ``kind:VARIANT`` form on an action (``modifier_add:DISPLACE``), a Blender enum id as a feature
(``BAKE_MAPS``), a tool in the wrong family, and a feature's operator under a guessed tool name
(``angelo_rig_body_pose``, ``PoseBody``, ``Pose-Body`` for Pose Body, which a script runs as
``bpy.ops.angelo.pose_body``). It then gave up or
asked the person (14 sessions over four lanes, 2.2.0). The class: a name that isn't the asked family's, for any
family, any feature.

``where`` answers each unknown name with at most ``MOST`` pointers, nearest first, each a string the model can look
up as written:

* the same name (case and separators aside) in another family, ``FAMILY name``;
* ``kind:VARIANT`` outside CHECKS: the kind, and VARIANT's property when its schema lists the value (a schema may
  also take values it doesn't list, a pattern's, so an unlisted one is never called wrong);
* a value of an action's or a tool's enum (``ACTIONS modifier_add (DISPLACE: a value of type)``);
* a feature by the operator its ``agent`` text runs (``FEATURES rigging (bpy.ops.angelo.pose_body)``) or by its id;
* by words: a name whose words (``PoseBody`` and ``pose_body`` read alike, ``angelo`` aside) are all among the asked
  name's, or the other way round with at most one word more.

Hidden tools (``hidden``) and features this build lacks are never pointed at. A name with no pointer gets none. Pure:
no Blender; the schemas are the add-on's own.
"""

import re

MOST = 3
FAMILIES = ("TOOLS", "ACTIONS", "CHECKS", "RECIPES", "FEATURES")
# A feature's operators: the operators this build registers (angelo.<name>) that its agent text names as code
# ("bpy.ops.angelo.retarget_animation(...)", a list after one, "set_down / line_up / distribute" or "anime_cel_shader,
# anime_outline and anime_lighting", or a call
# "make_game_rig(...)"), and each it requires. R1 read only "name(" calls, so most features' operators were never found
# and json.loads, os.path.abspath and the like were taken for operators (Claude review of R1, SHOULD-3 / N9). A bare
# snake_case word is not a call: guides write their parameters that way ("frame_start/frame_end"), and one that shares
# an operator's name is not that operator.
_JOIN = r",?\s+(?:and|or)\s+|\s*[/,]\s*"   # "a / b", "a, b(,) and c": a list of operators after one bpy.ops.angelo.
# A list's element is never the start of a dotted name (the next "bpy.ops.angelo.x" in ", "-joined calls).
_PREFIXED = re.compile(r"\bbpy\.ops\.angelo\.([a-z][a-z0-9_]*(?:(?:%s)[a-z][a-z0-9_]*\b(?!\.\w))*)" % _JOIN)
_CALLED = re.compile(r"(?<![.\w])([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\(")   # A code call; "x.loads(" is a library's.
_IDENT = re.compile(r"[a-z][a-z0-9_]*")


def registry():
    """The names of this build's angelo.* operators. In Blender, its operator registry (``bpy.ops.angelo``, which holds
    the Python and the C operators alike), as it is, empty included. Without Blender (host tests, where ``bpy`` is a
    stub or missing) an approximation: the ``angelo.<name>`` idnames this add-on's modules declare, read once (it may
    also take a workspace tool's idname, which no guide calls)."""
    try:
        import bpy
        app = getattr(bpy, "app", None)   # Blender's own: a struct sequence (a tuple), never a stub's namespace.
        in_blender = isinstance(app, tuple) and isinstance(getattr(app, "binary_path", None), str)
    except Exception:   # noqa: BLE001 - no Blender.
        in_blender = False
    if not in_blender:
        return _declared()
    try:
        return frozenset(name for name in dir(bpy.ops.angelo) if _IDENT.fullmatch(name))
    except Exception:   # noqa: BLE001 - a registry that can't be read registers nothing to point at.
        return frozenset()


_DECLARED = []


def _declared():
    if not _DECLARED:
        from pathlib import Path
        pattern = re.compile(r"""bl_idname\s*=\s*["']angelo\.([a-z0-9_]+)["']""")
        _DECLARED.append(frozenset(name for path in Path(__file__).parent.rglob("*.py")
                                   for name in pattern.findall(path.read_text(encoding="utf-8", errors="replace"))))
    return _DECLARED[0]


def operators_of(guide, registered=None):
    """The operators ``guide`` runs, in the order its text names them, then its required ones: names its agent text
    writes after ``bpy.ops.angelo.`` (in a "/", "," or "and" list after one too) or calls (``name(``), that this
    build registers (``registered``, default ``registry()``; a lookup passes one snapshot for all its guides)."""
    registered = registry() if registered is None else registered
    text = guide.agent if "bpy.ops.angelo." in guide.agent else ""
    named = [name for group in _PREFIXED.findall(text) for name in re.split(_JOIN, group)]
    named += _CALLED.findall(text)
    named += [r.partition(".")[2] for r in guide.requires if r.startswith("angelo.")]
    return tuple(name for name in dict.fromkeys(named) if name in registered)


def words(name):
    """The words of a name: camelCase, snake_case, kebab-case and spaces alike, lower case, without ``angelo``."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(name))
    return frozenset(word for word in re.split(r"[^a-z0-9]+", spaced.lower()) if word and word != "angelo")


def _values(schema, found=None, prop=None):
    """``{VALUE: property}`` of every enum and const string in ``schema`` (the property that holds it)."""
    found = {} if found is None else found
    if isinstance(schema, dict):
        for value in schema.get("enum", ()) if isinstance(schema.get("enum"), list) else ():
            if isinstance(value, str) and prop:
                found.setdefault(value.upper(), prop)
        if isinstance(schema.get("const"), str) and prop:
            found.setdefault(schema["const"].upper(), prop)
        for key, child in schema.items():
            if key == "properties" and isinstance(child, dict):
                for name, sub in child.items():
                    _values(sub, found, name)
            elif key != "not" and isinstance(child, (dict, list)):   # A value it refuses is none of its values.
                _values(child, found, prop)
    elif isinstance(schema, list):
        for child in schema:
            _values(child, found, prop)
    return found


def catalogue(hidden=frozenset(), features_available=None):
    """``[(family, name, words, values, operators)]`` of every name a lookup can return."""
    from .action_recipes import recipe_capabilities
    from .feature_guide import offered
    from .plan_schema import ACTION_SCHEMAS, CHECK_VARIANTS, _check_kind
    from .tool_specs import TOOL_MAP
    entries = [("TOOLS", name, words(name), _values(tool.get("inputSchema")), ())
               for name, tool in TOOL_MAP.items() if name not in hidden]
    entries += [("ACTIONS", kind, words(kind), _values(schema), ()) for kind, schema in ACTION_SCHEMAS.items()]
    checks = {}
    for variant in CHECK_VARIANTS:
        kind = _check_kind(variant).partition(":")[0]
        checks.setdefault(kind, {}).update(_values(variant))
    entries += [("CHECKS", kind, words(kind), values, ()) for kind, values in checks.items()]
    entries += [("RECIPES", recipe["name"], words(recipe["name"]), _values(recipe.get("parameters")), ())
                for recipe in recipe_capabilities()["recipes"]]
    guides = offered(features_available)
    registered = registry() if guides else frozenset()   # One snapshot of the registry for every guide.
    for guide in guides:
        entries.append(("FEATURES", guide.id, words(guide.id), {}, operators_of(guide, registered)))
    return entries


def _near(asked, candidate):
    """How far apart two names' words are, or None when they don't match (see the module's last rule)."""
    if not asked or not candidate:
        return None
    if asked == candidate:
        return 0
    if len(candidate) >= 2 and candidate < asked:
        return len(asked - candidate)
    if len(asked) >= 2 and asked < candidate and len(candidate) <= len(asked) + 1:
        return len(candidate - asked)
    return None


def where(names, family, hidden=frozenset(), features_available=None):
    """``{name: [pointer, ...]}`` for the ``names`` a lookup of ``family`` didn't know; names with none are left out."""
    entries = catalogue(hidden, features_available)
    answer = {}
    for name in names:
        base, colon, variant = str(name).partition(":")
        asked, pointers = words(base if colon else name), []   # (rank, text)
        for kind, entry, entry_words, values, operators in entries:
            if colon and kind != "CHECKS" and entry_words == asked:
                held = values.get(variant.upper())
                pointers.append((0, "%s %s (%s)" % (kind, entry, "%s: a value of %s" % (variant, held) if held else
                                                    "its parameters say the values it takes")))
                continue
            if colon:
                continue   # A kind:VARIANT name is only ever the kind and its value (above).
            distance = _near(asked, entry_words)   # BAKE_MAPS reads as bake_maps, in its own family too.
            if distance is not None:
                pointers.append((1 + distance, "%s %s" % (kind, entry)))
                continue
            for operator in operators:
                distance = _near(asked, words(operator))
                if distance is not None:
                    pointers.append((1 + distance, "FEATURES %s (bpy.ops.angelo.%s)" % (entry, operator)))
                    break
            if name.upper() in values and str(name) == str(name).upper():   # A Blender-style enum id.
                pointers.append((2, "%s %s (%s: a value of %s)" % (kind, entry, name, values[name.upper()])))
        shown = [text for _rank, text in sorted(pointers, key=lambda item: item[0])]
        shown = list(dict.fromkeys(shown))[:MOST]
        if shown:
            answer[name] = shown
    return answer
