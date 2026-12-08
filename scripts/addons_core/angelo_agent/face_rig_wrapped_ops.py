# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``face_expressions`` and ``face_controls`` operations, declared for Angelo's shared typed-operation
pattern (``wrapped_ops``; doc/angelo/face_expressions.rst). Plain data: ``wrapped_ops.registry`` registers them
(listed in ``wrapped_op_modules.MODULES``); the shared runner, once built, runs each operator with ``EXEC_DEFAULT`` on
the program's stage and passes ``checks`` and ``receipt`` its snapshots. Until then the agent runs the operators in a
script (the feature guide's ``face_expressions`` entry) and reads the same checks from the Key. A take is a file the
person picks and a live stream is the person's own port, so neither is an agent operation.

Snapshot shape these functions read (adapted to the shared code's accessors when it lands): ``{"target": facts}``,
where facts are ``{"shape_keys": [name, ...], "face_checks": [{"name", "passed", "detail"}, ...] or None,
"drivers": [driven key name, ...], "base": counts}`` (beside it ``"objects"``: ``{name: {"type"}}``) and counts are
``{"vertices", "edges", "faces", "triangles"}``. Checks are pure: they read, never write.
"""

from .face_rig_spec import NAMES, SHAPES

POINT = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "landmarks": {"type": "string", "default": "",
                      "description": "JSON {%s: [x, y, z]} in the face mesh's space; empty reads the markers"
                                     % ", ".join(NAMES)},
        "replace_own": {"type": "boolean", "default": True,
                    "description": "Replace the expression keys made here before; keys made by hand stay"},
    },
}


def face_expressions_checks(parameters, before, after):
    """The operator's own checks (face_rig_facts) plus what the snapshot itself shows."""
    old, new = before["target"], after["target"]
    names = set(new.get("shape_keys", ()))
    checks = [
        {"name": "arkit_keys_present", "passed": set(SHAPES) <= names,
         "detail": "%d of %d ARKit shape keys on the face" % (len(set(SHAPES) & names), len(SHAPES))},
        {"name": "base_mesh_unchanged", "passed": old.get("base") == new.get("base"),
         "detail": "shape keys only: the face's own mesh keeps its counts"},
    ]
    return checks + list(new.get("face_checks") or ())


def face_expressions_receipt(after):
    """The keys made, every check not passed (an unknown one included), and ``landmarks_trusted`` on its own: when
    it is not True the keys may sit on the wrong spot, so the person must see the markers before anything is said to
    be rigged (face_rig_trust)."""
    target = after["target"]
    found = {c["name"]: c.get("passed") for c in (target.get("face_checks") or ())}
    return {"keys": len(set(SHAPES) & set(target.get("shape_keys", ()))),
            "failed_checks": [name for name, passed in found.items() if not passed],
            "landmarks_trusted": found.get("landmarks_trusted")}


def face_controls_checks(parameters, before, after):
    """One board (an armature named for the face, new or the one made before and kept) and every ARKit key on the
    face driven but those its own rig already drove; unknown when a snapshot lacks the fact."""
    objects_b, objects_a = before.get("objects"), after.get("objects")
    added = None if objects_b is None or objects_a is None else [n for n in set(objects_a) - set(objects_b)
                                                                  if objects_a[n].get("type") == "ARMATURE"]
    # The board is found through the face's Key, never by its name (a renamed board or head is still the one made
    # before): the board made before, kept, or one new armature; any armature after the run stands for it.
    boards = None if objects_a is None else [n for n, o in objects_a.items() if o.get("type") == "ARMATURE"]
    kept = after["target"].get("kept_drivers") or []
    driven = after["target"].get("drivers")
    keys = set(SHAPES) & set(after["target"].get("shape_keys", ()))
    return [
        {"name": "one_board", "passed": None if added is None else len(added) <= 1 and len(boards) >= 1,
         "detail": "one armature beside the face, new or the one made before: its control board"},
        {"name": "every_key_driven", "passed": None if driven is None else set(driven) >= keys and bool(keys),
         "detail": "each of the face's ARKit keys has a driver%s" % (
             "; %d kept their own rig's drivers" % len(kept) if kept else "")},
        {"name": "base_mesh_unchanged", "passed": before["target"].get("base") == after["target"].get("base"),
         "detail": "drivers only: the face's own mesh keeps its counts"},
    ]


WRAPPED_OPS = (
    dict(kind="face_expressions", operator="angelo.face_expressions", source="angelo", target="MESH", mode="OBJECT",
         parameters=PARAMETERS, map={name: name for name in PARAMETERS["properties"]}, reads_only=False,
         creates=None, new_ids=("KEY",), mutates={"mesh", "properties"},
         # The operator itself refuses a face over face_rig_spec.MAX_VERTICES before any work (measured, in its
         # comment). None here says the shared budget has no timed bound for it yet (wrapped_op_budget: one is set
         # only from 20 timed trials per size on Mac 1 and the Windows VM), not that its cost is constant.
         input_bound=None, job_kind=None,
         checks=face_expressions_checks, receipt=face_expressions_receipt, guide="face_expressions"),
    dict(kind="face_controls", operator="angelo.face_controls", source="angelo", target="MESH", mode="OBJECT",
         parameters={"type": "object", "additionalProperties": False, "properties": {}}, map={}, reads_only=False,
         # The board object (kept and rebuilt when made before), its armature, its bones' shape meshes and their
         # collection; drivers on the face's and its parts' keys, the Keys' properties.
         creates={"object"}, new_ids=("ARMATURE", "MESH", "COLLECTION"),
         mutates={"mesh", "animation", "properties", "collections", "object"}, input_bound=None,
         checks=face_controls_checks, guide="face_expressions"),
)
