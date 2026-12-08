# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The preflight's collision rules and the collision naming conventions they read (Godot's import suffixes, Unreal's
collision prefixes), split from ``engine_rules`` (500-line rule), which re-exports every name here. No Blender
dependency."""

import re

GODOT_TOKENS = ("colonly", "convcolonly", "col", "convcol", "rigid")
UNREAL_PREFIXES = ("UBX_", "UCX_", "MCDCX_", "USP_", "UCP_")


def _strip_godot(name, numbered=True):
    """The name as Godot's _teststr reads it: Godot names Blender's ".001" "_001", and drops trailing digits, spaces
    and (4.1 and later, ``numbered``) underscores; Godot 4.0 dropped dots instead, so the number's "_" stays."""
    return re.sub(r"[\d\s_]+$" if numbered else r"[\d\s.]+$", "", name.replace(".", "_"))


def godot_token(name, tokens=GODOT_TOKENS, numbered=True):
    """The Godot import suffix ``name`` carries ("colonly"), or None (resource_importer_scene.cpp _teststr);
    ``numbered`` False reads it as Godot 4.0 did."""
    lower = _strip_godot(name, numbered).lower()
    for token in sorted(tokens, key=len, reverse=True):   # "convcolonly" before "colonly" before "col".
        if ("$" + token) in lower or lower.endswith("-" + token) or lower.endswith("_" + token):
            return token
    return None


def unreal_prefix(name):
    """The collision prefix ``name`` starts with, in any case (FString::StartsWith ignores case by default)."""
    folded = name.casefold()
    return next((prefix for prefix in UNREAL_PREFIXES if folded.startswith(prefix.casefold())), None)


def unreal_body_matches(name, meshes):
    """Whether a UCX_-style ``name`` names a render mesh: the rest of the name, or it without its last _suffix,
    equals a mesh name in any case (FString ==), as InterchangeLODDataParser.cpp matches them."""
    rest = name.split("_", 1)[1] if "_" in name else ""
    candidates = {rest.casefold()}
    if "_" in rest:
        candidates.add(rest.rsplit("_", 1)[0].casefold())
    return bool(candidates & {mesh.casefold() for mesh in meshes})


def collision_rules(rules, facts, exported):
    """Collision objects as each engine reads their names (``engine_rules.evaluate``)."""
    from .engine_rules import DISPLAY, _vector   # Loaded: engine_rules imports this module at its top.
    meshes = [obj["name"] for obj in facts["objects"] if obj["type"] == "MESH" and obj["name"] in exported]
    for obj in facts["objects"]:
        name = obj["name"]
        if name not in exported:
            continue
        token, prefix = godot_token(name, numbered=rules.numbered), unreal_prefix(name)
        if token is None and rules.applies("suffix_numbered"):
            later = godot_token(name)
            if later:
                rules.add("suffix_numbered", name, "the -%s suffix at the end of the name" % later,
                          "a number after it", fixable=False, version=rules.engine_version, token=later)
        foreign = ("Godot" if token and token != "rigid" and rules.target != "GODOT" else
                   "Unreal" if prefix and obj["type"] == "MESH" and rules.target != "UNREAL" else None)
        if foreign and rules.applies("collision_foreign"):
            web = rules.target == "WEB"
            remedy = ("Hide it in the viewport: the web export writes visible objects only" if web
                      else "Add the collider in %s instead" % DISPLAY[rules.target])
            rules.add("collision_foreign", name, "a collision convention %s reads" % DISPLAY[rules.target],
                      "%s naming" % foreign, fixable=web, convention=foreign, engine=DISPLAY[rules.target],
                      remedy=remedy)
        elif (token and obj["type"] == "EMPTY" and token != "rigid" and not obj.get("omi_physics")
              and rules.applies("collision_empty")):   # An OMI collider reaches Godot 4.4+ with its shape.
            shape = {"CUBE": "box", "SPHERE": "sphere"}.get(obj["empty_display"])
            rules.add("collision_empty", name, "a mesh carrying the -%s suffix" % token, "an empty",
                      fixable=shape is not None and obj.get("replace_safe", False), shape=shape or "box or sphere")
        elif token and obj["type"] == "MESH" and token != "rigid" and rules.applies("collider_scale"):
            if max(obj["scale"]) - min(obj["scale"]) > 1e-4:
                rules.add("collider_scale", name, "uniform scale on a collision mesh", _vector(obj["scale"]),
                          fixable=obj["apply_scale_safe"], scale=_vector(obj["scale"]))
        elif prefix and obj["type"] == "MESH" and rules.applies("collision_unmatched"):
            if not unreal_body_matches(name, [mesh for mesh in meshes if mesh != name]):
                body = name[len(prefix):]
                rules.add("collision_unmatched", name, "a render mesh named %s" % body, "none", fixable=False,
                          body=body)
