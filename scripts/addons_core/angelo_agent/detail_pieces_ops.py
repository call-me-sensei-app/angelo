# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``detail_pieces`` operation (fasteners, grilles, cloth), declared for Angelo's shared typed-operation
pattern like ``detail_ops``' panels and cables (registered through ``wrapped_op_modules.MODULES``). Until the shared
runner lands the agent reaches ``angelo.detail_pieces`` through ``angelo_execute_python`` (feature guide
``detail_kit``), and ``detail_pieces_ui.apply_pieces`` returns the receipt these checks read. Contract:
doc/angelo/detail_kit.rst, "Fasteners, grilles and cloth". Checks are pure: they read, never write.
"""

from . import detail_ops, detail_pieces_spec as spec, read_only

_range, _check = detail_ops._range, detail_ops._check
D = read_only.thawed(spec.PIECE_DEFAULTS)
_FACES = {key: detail_ops.PANEL_PARAMETERS["properties"][key] for key in ("faces", "direction", "angle", "attribute")}
PIECE_PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": dict(_FACES, **{
        "kind": {"enum": list(spec.KINDS), "default": D["kind"],
                 "description": "FASTENERS (screws, bolts, rivets); GRILLE (holes, slots, mesh); CLOTH (quilted)"},
        "head": {"enum": list(spec.HEADS), "default": D["head"], "description": "FASTENERS: the head"},
        "layout": {"enum": list(spec.LAYOUTS), "default": D["layout"],
                   "description": "FASTENERS: CORNERS of each face, or ROWS along its sides"},
        "size": _range(0.0, 1e3, 0.0, "FASTENERS: head diameter, world Blender units; 0: automatic"),
        "spacing": _range(0.0, 1e4, 0.0, "FASTENERS ROWS: world Blender units between heads; 0: four head sizes"),
        "margin": _range(0.0, 1e3, 0.0, "FASTENERS, GRILLE: world Blender units in from each face's edge; "
                         "0: automatic"),
        "grille_pattern": {"enum": list(spec.GRILLE_PATTERNS), "default": D["grille_pattern"],
                           "description": "GRILLE: ROUND holes, SQUARE holes (a mesh at a high opening), SLOT"},
        "cloth_pattern": {"enum": list(spec.CLOTH_PATTERNS), "default": D["cloth_pattern"],
                          "description": "CLOTH: SQUARES, CHANNELS along the longer side, DIAMONDS"},
        "cell_size": _range(0.0, 1e4, 0.0, "GRILLE, CLOTH: world Blender units; 0: automatic from the faces' size"),
        "opening": _range(0.05, 0.95, D["opening"], "GRILLE: a hole's diameter, or a square hole's or slot's width, "
                          "as a share of the cell's narrower side"),
        "depth": _range(0.0, 1e3, 0.0, "GRILLE: world Blender units the openings go in; 0: half a cell"),
        "through": {"type": "boolean", "default": False, "description": "GRILLE: openings without a bottom"},
        "puff": _range(0.0, 1e3, 0.0, "CLOTH: world Blender units a cell rises at most; 0: a fifth of a cell"),
        "variation": _range(0.0, 1.0, D["variation"], "CLOTH: seeded share each cell's puff may drop"),
        "stitches": {"type": "boolean", "default": True, "description": "CLOTH: stitch rows beside the seams"},
        "seed": _range(0, 2 ** 31 - 1, 0, integer=True),
    }),
}


def piece_checks(parameters, before, after):
    """What the turn's verifier states after fasteners, a grille or cloth: one check per fact."""
    receipt = after["detail"]
    added = len(after["target"]["modifiers"]) - len(before["target"]["modifiers"])
    low, high = receipt["source_bounds"]
    bounds = receipt["bounds"] or [low, high]
    grew = max(max(a - b for a, b in zip(low, bounds[0])), max(b - a for a, b in zip(high, bounds[1])), 0.0)
    reach = receipt["reach"] + 1e-5
    unit = receipt["unit"]
    if "at_add" in receipt:   # Read again by New Seed: only what it measured now (detail_pieces_ui.refresh).
        return [
            _check("pieces_made", receipt["pieces"] > 0, "%d %s now" % (receipt["pieces"], unit) if receipt["pieces"]
                   else "no %s now: the modifier's face choice or its sizes leave no room" % unit),
            _check("within_limit", not receipt["capped"] and receipt["pieces"] <= receipt["limit"],
                   "%d of at most %d %s" % (receipt["pieces"], receipt["limit"], unit) if not receipt["capped"]
                   else "the node's limit stopped it: raise the sizes or choose fewer faces"),
            _check("within_reach", grew <= reach, "detail reaches %.4g beyond the mesh (at most %.4g)" % (grew, reach))]
    # Fasteners keep every face that came in; a grid replaces only the chosen faces it took, so at least the faces
    # outside the choice stay (and every one that came in, but for the ones it replaced).
    kept = receipt["input_faces"] if receipt["kind"] == "FASTENERS" else receipt["unchosen_faces"]
    return [
        _check("mesh_unchanged", receipt["mesh_unchanged"] and before["target"]["digest"] == after["target"]["digest"],
               "the mesh's geometry is only read; the detail is a modifier"),
        _check("one_modifier", added == 1 and after["target"]["modifiers"][-1][1] == "NODES",
               "%d modifier(s) added" % added),
        _check("pieces_made", receipt["pieces"] > 0,
               "%d %s on %d faces" % (receipt["pieces"], unit, receipt["chosen_faces"]) if receipt["pieces"]
               else "no %s: the faces are too small for the margin and sizes; lower them" % unit),
        _check("faces_kept", receipt["kept_faces"] == kept if receipt["kind"] == "FASTENERS"
               else receipt["kept_faces"] >= kept,
               "%d faces kept as they came (of %d that reach the modifier, %d outside the choice)"
               % (receipt["kept_faces"], receipt["input_faces"], receipt["unchosen_faces"])),
        _check("within_limit", not receipt["capped"] and receipt["pieces"] <= receipt["limit"],
               "%d of at most %d %s" % (receipt["pieces"], receipt["limit"], unit) if not receipt["capped"]
               else "the node's limit stopped it: raise the sizes or choose fewer faces"),
        _check("within_reach", grew <= reach, "detail reaches %.4g beyond the mesh (at most %.4g)" % (grew, reach)),
    ]


def piece_receipt(after):
    receipt = after["detail"]
    keys = ("object", "modifier", "kind", "pieces", "unit", "sizes", "seed", "notes", "depth_floor")
    return {key: receipt[key] for key in keys if key in receipt}   # A note only when one applies.


WRAPPED_OPS = (
    dict(kind="detail_pieces", operator="angelo.detail_pieces", source="angelo", target="MESH", mode="OBJECT",
         parameters=PIECE_PARAMETERS, map={name: name for name in PIECE_PARAMETERS["properties"]},
         reads_only=False, creates=None, new_ids={"NODETREE"},
         # One modifier; SELECTED also writes one face attribute of its own; the frame's record is on the object.
         mutates={"modifiers", "mesh", "object"},
         input_bound=None,   # The limits in detail_pieces_spec enforce the turn budget; see the doc.
         levers=("cell_size", "spacing"),
         checks=piece_checks, receipt=piece_receipt, guide="detail_kit"),
)
