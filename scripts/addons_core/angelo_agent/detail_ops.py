# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``detail_panels`` and ``detail_cables`` operations, declared for Angelo's shared typed-operation
pattern (``wrapped_ops``; the agent-verbs design, Part E, revisions 1-6). Plain data: ``wrapped_ops.registry``
registers them (listed in ``wrapped_op_modules.MODULES``); the shared runner, once built, runs ``angelo.detail_panels``
and ``angelo.detail_cables`` with ``EXEC_DEFAULT`` on the program's stage and passes ``checks`` and ``receipt`` its
snapshots. Until then the agent reaches the same operators through ``angelo_execute_python`` (feature guide
``detail_kit``), and ``detail_ui.apply_panels`` / ``apply_cables`` return the receipt these checks read.
Contract: doc/angelo/detail_kit.rst.

Snapshot shape (adapted to the shared code's accessors when it lands): ``{"target": {"digest", "modifiers":
[[name, type], ...]}, "created": [{"name", "type", "modifiers": [type, ...]}], "detail": receipt}``, where ``receipt``
is ``apply_panels``'s or ``apply_cables``'s. Checks are pure: they read, never write.
"""

from . import detail_spec, read_only

DEPTH_REACH = 1.9      # Panels rise at most their depth, greebles at most 0.9 depth on top of that.
SAG_TOLERANCE = 0.02   # Of the span: float32 positions, ring centres, and ends moved by the spread.
_NUMBER = {"type": "number"}
_HANDLE = {"type": "string", "minLength": 1, "maxLength": 63}


def _range(low, high, default, description=None, integer=False):
    spec = {"type": "integer" if integer else "number", "minimum": low, "maximum": high, "default": default}
    if description:
        spec["description"] = description
    return spec


P, C = read_only.thawed(detail_spec.PANEL_DEFAULTS), read_only.thawed(detail_spec.CABLE_DEFAULTS)   # Plain JSON.
PANEL_PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "faces": {"enum": list(detail_spec.FACES), "default": P["faces"],
                  "description": "ALL; SELECTED (Edit Mode's faces); FACING direction within angle; ATTRIBUTE"},
        "direction": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3, "default": P["direction"],
                      "description": "World direction for FACING: [0, 0, 1] is the top faces"},
        "angle": _range(0.0, 180.0, P["angle"], "Degrees from direction for FACING"),
        "attribute": {"type": "string", "maxLength": 63, "default": "",
                      "description": "A face attribute's name for ATTRIBUTE (above 0.5 is chosen)"},
        "panel_size": _range(0.0, 1e4, 0.0, "Metres; 0: about eight panels across the chosen faces"),
        "variation": _range(0.0, 1.0, P["variation"], "0: an even grid; 1: large and small panels mixed"),
        "gap": _range(0.0, 1e3, 0.0, "Metres between panels; 0: 4% of the panel size"),
        "depth": _range(0.0, 1e3, 0.0, "Metres a panel rises at most; 0: 12% of the panel size"),
        "raise_chance": _range(0.0, 1.0, P["raise_chance"], "Share of panels raised"),
        "recess_chance": _range(0.0, 1.0, P["recess_chance"], "Share recessed (with raise_chance at most 1)"),
        "bevel": _range(0.0, 1.0, P["bevel"], "Share of a raise chamfered"),
        "greeble_chance": _range(0.0, 1.0, P["greeble_chance"], "Share of panels with a greeble piece"),
        "greeble_size": {"type": "array", "items": _range(0.05, 0.95, 0.4), "minItems": 2, "maxItems": 2,
                         "default": P["greeble_size"], "description": "[smallest, largest] share of a panel's width"},
        "seed": _range(0, 2 ** 31 - 1, 0, integer=True),
    },
}
CABLE_PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "anchors": {"type": "array", "maxItems": detail_spec.MAX_ANCHORS, "default": [],
                    "items": dict(_HANDLE, handle={"object_type": None, "role": "read"}),
                    "description": "Objects in order; a run goes between each consecutive pair (or give points)"},
        "points": {"type": "array", "maxItems": detail_spec.MAX_ANCHORS, "default": [],
                   "items": {"type": "array", "items": _NUMBER, "minItems": 3, "maxItems": 3},
                   "description": "World positions in order; each becomes an empty under the new object"},
        "surface": dict(_HANDLE, minLength=0, default="", handle={"object_type": "MESH", "role": "read"},
                        description="A mesh to DRAPE on or HUG"),
        "style": {"enum": list(detail_spec.STYLES), "default": C["style"]},
        "route": {"enum": list(detail_spec.ROUTES), "default": C["route"],
                  "description": "Pipes: DIRECT, or BRIDGE (up, across, down)"},
        "rest": {"enum": list(detail_spec.RESTS), "default": C["rest"],
                 "description": "FREE; DRAPE: never below the surface's top (cables); HUG: along the surface"},
        "count": _range(1, detail_spec.MAX_CABLES, C["count"], "Runs per span", integer=True),
        "spread": _range(0.0, 1e4, 0.0, "Metres: cables' ends spread on a disc; pipes' spacing; 0: automatic"),
        "sag": _range(0.0, 2.0, C["sag"], "Mid-span drop as a share of the span (cables)"),
        "sag_variation": _range(0.0, 1.0, C["sag_variation"]),
        "radius": _range(0.0, 1e3, 0.0, "Metres; 0: 0.6% of the mean span"),
        "radius_variation": _range(0.0, 1.0, C["radius_variation"]),
        "rise": _range(0.0, 1e4, 0.0, "Pipes BRIDGE: metres above the higher end; 0: a quarter of the span"),
        "bend_radius": _range(0.0, 1e3, 0.0, "Pipes: metres; 0: three radii"),
        "coupling_spacing": _range(0.0, 1e4, 0.0, "Pipes: metres between couplings; 0: none"),
        "resolution": _range(4, detail_spec.MAX_RESOLUTION, C["resolution"], "Points per run", integer=True),
        "seed": _range(0, 2 ** 31 - 1, 0, integer=True),
        "system_name": {"type": "string", "minLength": 1, "maxLength": 63, "default": "Cables"},
    },
}
JSON_PARAMETERS = ("anchors", "points")   # Reach the operator as canonical JSON in one StringProperty each.


def _check(name, passed, detail):
    return {"name": name, "passed": bool(passed), "detail": detail}


def panel_checks(parameters, before, after):
    """What the turn's verifier states after panel detail: one check per fact."""
    receipt = after["detail"]
    added = len(after["target"]["modifiers"]) - len(before["target"]["modifiers"])
    reach = DEPTH_REACH * receipt["depth"] + 1e-5
    low, high = receipt["source_bounds"]
    bounds = receipt["bounds"] or [low, high]
    grew = max(max(a - b for a, b in zip(low, bounds[0])), max(b - a for a, b in zip(high, bounds[1])), 0.0)
    return [
        _check("mesh_unchanged", receipt["mesh_unchanged"] and before["target"]["digest"] == after["target"]["digest"],
               "the mesh's geometry is only read; the detail is a modifier"),
        _check("one_modifier", added == 1 and after["target"]["modifiers"][-1][1] == "NODES",
               "%d modifier(s) added" % added),
        _check("panels_made", receipt["panels"] > 0,
               "%d panels on %d faces" % (receipt["panels"], receipt["chosen_faces"]) if receipt["panels"]
               else "no panels: choose other faces or lower panel_size"),
        _check("unchosen_faces_kept", receipt["roles"]["base"] == receipt["unchosen_faces"],
               "%d of %d faces outside the choice kept (counted on what reaches the modifier)"
               % (receipt["roles"]["base"], receipt["unchosen_faces"])),
        _check("within_limit", not receipt.get("capped"),
               "about %d of at most %d panels" % (receipt.get("estimate", 0), receipt.get("limit", 0))
               if not receipt.get("capped") else "the node's panel limit stopped a split: raise panel_size"),
        _check("within_depth", grew <= reach, "detail reaches %.4g beyond the mesh (at most %.4g)" % (grew, reach)),
    ]


def panel_receipt(after):
    receipt = after["detail"]
    return {key: receipt[key] for key in ("object", "modifier", "panels", "greebles", "panel_size", "gap", "depth",
                                          "seed")}


def _ends_ok(receipt):
    """Every run's ends within its own reach of an anchor: the end disc (cables' spread) or the row of pipes either
    side of the centre (count - 1) / 2 spacings, plus four radii."""
    across = receipt["spread"] if receipt["style"] == "CABLE" else \
        (receipt.get("count", 1) - 1) / 2.0 * receipt.get("spacing", 0.0)
    tolerance = across + 4.0 * receipt["radius"] + 1e-4
    anchors = receipt["positions"]
    worst = 0.0
    for start, end in receipt["ends"]:
        for point in (start, end):
            nearest = min(sum((a - b) ** 2 for a, b in zip(point, anchor)) ** 0.5 for anchor in anchors)
            worst = max(worst, nearest)
    return worst <= tolerance, worst, tolerance


def cable_checks(parameters, before, after):
    """What the turn's verifier states after cables or pipes: one check per fact."""
    receipt = after["detail"]
    created = after.get("created", [])
    checks = [
        _check("one_object", len([c for c in created if c.get("modifiers") == ["NODES"]]) == 1,
               "%d new object(s) with the cables" % len(created)),
        _check("every_run_made", receipt["runs"] == receipt["expected_runs"],
               "%d of %d runs" % (receipt["runs"], receipt["expected_runs"])),
    ]
    if receipt["rest"] != "HUG":
        passed, worst, tolerance = _ends_ok(receipt)
        checks.append(_check("ends_at_anchors", passed, "farthest end %.4g from an anchor (at most %.4g)"
                             % (worst, tolerance)))
    if receipt["style"] == "CABLE" and receipt["rest"] == "FREE" and receipt["drops"]:
        spans = receipt["spans"]
        per_span = max(1, receipt["runs"] // max(len(spans), 1))
        variation = parameters.get("sag_variation", detail_spec.CABLE_DEFAULTS["sag_variation"])
        worst = 0.0
        for index, drop in enumerate(receipt["drops"]):
            span = spans[min(index // per_span, len(spans) - 1)]
            low = receipt["sag"] * (1.0 - variation) - SAG_TOLERANCE
            high = receipt["sag"] * (1.0 + variation) + SAG_TOLERANCE
            ratio = drop / span
            worst = max(worst, max(low - ratio, ratio - high, 0.0))
        checks.append(_check("sag_kept", worst <= 0.0, "every mid-span drop within the sag and its variation"
                             if worst <= 0.0 else "a drop is %.3g of its span outside the sag's range" % worst))
    return checks


def cable_receipt(after):
    receipt = after["detail"]
    return {key: receipt[key] for key in ("object", "style", "runs", "anchors", "made_anchors", "radius", "sag",
                                          "lengths")}


WRAPPED_OPS = (
    dict(kind="detail_panels", operator="angelo.detail_panels", source="angelo", target="MESH", mode="OBJECT",
         parameters=PANEL_PARAMETERS, map={name: name for name in PANEL_PARAMETERS["properties"]},
         reads_only=False, creates=None, new_ids={"NODETREE"},
         mutates={"modifiers", "mesh"},   # One modifier; SELECTED also writes one face attribute of its own.
         input_bound=None,   # Set by bound_from_timings (Mac 1 and the Windows VM, 20+ trials per size); see the doc.
         levers=("panel_size", "greeble_chance"),
         checks=panel_checks, receipt=panel_receipt, guide="detail_kit"),
    dict(kind="detail_cables", operator="angelo.detail_cables", source="angelo", target=None, mode="OBJECT",
         parameters=CABLE_PARAMETERS, map={name: name for name in CABLE_PARAMETERS["properties"]},
         reads_only=False, creates={"object", "children"},   # Children: the empties made for points.
         new_ids={"NODETREE"},
         mutates={"scene"},   # The view layer's selection and active object (the new object); anchors only read.
         input_bound=None, levers=("count", "resolution"),
         checks=cable_checks, receipt=cable_receipt, guide="detail_kit"),
)
