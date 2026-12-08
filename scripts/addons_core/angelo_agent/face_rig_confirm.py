# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Markers Look Right (doc/angelo/face_expressions.rst, "The record"): the person's own vouching for a face's markers
where they stand, the only thing besides the proposal's evidence that the landmark check trusts (face_rig_trust; v5
break-it review, M1). ``confirm_markers`` is a guarded grant entry, refused while agent code runs, which the Face
Expressions card's button calls; ``angelo.face_markers_confirm`` is its operator for F3, a grant operator
(doc/angelo/grant_operators.rst). A module of its own so the grant tests' stand-in Blender can build it
(``face_rig_ops`` holds a file-browser operator it cannot).
"""

import json

import bpy

from . import face_rig_blender as fb, face_rig_spec as spec, face_rig_trust as trust, grant_guard
from .display_text import error_message
from .ui_text import iface_, n_

CHECKS = "angelo_face_checks"   # face_rig_ops.CHECKS: the run's record on each Key.


def confirm_markers(head, scene):
    """The person's Markers Look Right: their vouching for the face's markers where they stand now (face_rig_trust),
    recorded on the head, and the landmark check of expressions made from those same places now says so. Returns an
    error message, or ''. A guarded entry: refused while agent code runs, so only the person vouches. ``scene``: whose
    markers (``face_rig_blender.markers``)."""
    if head is None:
        return iface_("Select the face mesh (make it active) first")
    try:
        fb.check_writable([head])   # A linked head's record cannot be written (v7 break-it review, N2).
        marks = spec.validate(fb.read_markers(head, scene))
    except (fb.FaceError, ValueError) as error:
        return error_message(error)
    try:
        record = json.loads(head.get(fb.STATUS) or "{}")
    except ValueError:
        record = {}
    record = trust.confirm(record, marks)
    record["doubts"] = trust.check(record, marks)["doubts"]
    head[fb.STATUS] = json.dumps(record)
    key = head.data.shape_keys
    try:
        made = json.loads(key[CHECKS]) if key is not None and key.get(CHECKS) else {}
    except ValueError:
        made = {}
    for part in _made_with(head, made):   # The head and every mesh made with it, by the run, never by name.
        try:
            found = json.loads(part[CHECKS])
        except ValueError:
            continue
        used = found.get("landmarks") or {}
        if len(trust.at(used, marks, trust.spacing(marks))) < len(used):
            continue   # Made from other places: Make Again follows the markers.
        found["checks"] = [c for c in found.get("checks", ()) if c.get("name") != "landmarks_trusted"] + \
            [trust.check(record, used)]
        part[CHECKS] = json.dumps(found)
    return ""


def _made_with(head, made):
    """The Keys of the head and of every part made in the same run: the run id matched exactly (v9 break-it review,
    N7), never by name (v7 review, S2). Another head's Key carrying the run (a Shift+D copy of this head) is not a
    part: confirming these markers never vouches for a face the person did not look at."""
    run = made.get("run")
    own = head.data.shape_keys
    keys = [own] if made else []
    if not run:
        return keys
    parts, heads = [], 0
    for obj in bpy.data.objects:
        key = obj.data.shape_keys if obj.type == "MESH" else None
        if key is None or key in keys or not key.get(CHECKS) or key.library is not None or \
                key.override_library is not None:
            continue
        try:
            record = json.loads(key[CHECKS])
        except ValueError:
            continue
        if record.get("run") == run:
            if record.get("head"):
                heads += 1
            elif key not in parts:
                parts.append(key)
    # Another head with this run (a copy): whose parts these are cannot be told, so only the head's own check moves.
    return keys if heads else keys + parts


class ANGELO_OT_face_markers_confirm(bpy.types.Operator):
    bl_idname = "angelo.face_markers_confirm"
    bl_label = n_("Markers Look Right")
    bl_description = n_("Vouch that the face's markers sit on its features: the landmark check then trusts them. "
                        "Only your own click can")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        error = confirm_markers(fb.face_of(context), context.scene)
        if error:
            self.report({"ERROR"}, error)
            return {"CANCELLED"}
        self.report({"INFO"}, iface_("Markers confirmed"))
        return {"FINISHED"}


confirm_markers = grant_guard.entry(confirm_markers)   # Vouching is the person's own: refused while agent code runs.
grant_guard.guard(ANGELO_OT_face_markers_confirm)   # Only the person's click vouches (grant_guard).

CLASSES = (ANGELO_OT_face_markers_confirm,)
