# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``bevel_edit`` operation, declared for Angelo's shared typed-operation pattern (``wrapped_ops``; the
agent-verbs design, Part E). Plain data: ``wrapped_ops.registry`` registers it (listed in
``wrapped_op_modules.MODULES``) and refuses it if it breaks the contract; the shared runner, once built, runs
``mesh.bevel_edit`` with ``EXEC_DEFAULT`` on the program's stage and passes ``checks`` and ``receipt`` its snapshots.
Until then the agent calls ``bpy.ops.mesh.bevel_edit`` from a script, as the feature guide's example shows, and reads
the same facts from the object (``doc/angelo/bevel_edit.rst``).

Snapshot shape these functions read (adapted to the shared code's accessors when they land):
``{"target": {"bevel_edit": facts}}``, where facts are the operator's ``_angelo_bevel_edit`` custom property on the
object: ``action``, ``strips``, ``softened_edges``, ``groups``, ``groups_refused``, ``sharp_edges``, ``faces_before``, ``faces_after``,
``faces_made``, ``non_manifold_before``, ``non_manifold_after``, ``max_plane_error``, ``max_move``,
``measured_width`` (the mean) with ``measured_width_min``/``measured_width_max``, the same three for segments and
profile, ``groups_hidden``, ``deviation_max_of_size``, ``size`` and ``milliseconds``. Checks are pure: they read, never write. No Blender here.
"""

ACTIONS = ("REBUILD", "REMOVE", "SOFTEN")
# A restored corner may sit off its support planes by this much of the mesh's size: rounding on planar supports,
# the supports' own curvature on curved ones (a fillet against a cylinder's facets meets them exactly).
PLANE_TOLERANCE_OF_SIZE = 1e-4
# Measured widths and the deviation are float32 values from the operator.
WIDTH_SLACK = 1.01

PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "action": {"enum": list(ACTIONS), "default": "REBUILD",
                   "description": "REBUILD the bevels with new values, REMOVE them back to sharp edges, or SOFTEN: "
                                  "bevel the sharp edges that have none yet (any mesh, generated ones included)"},
        "width": {"type": "number", "minimum": 0.0, "maximum": 1000.0, "default": 0.0,
                  "description": "Metres from the sharp edge to each side, the same for every bevel; 0 keeps each "
                                 "bevel's own times width_scale (SOFTEN: one percent of the mesh's size)"},
        "width_scale": {"type": "number", "minimum": 0.0, "maximum": 1000.0, "default": 1.0,
                        "description": "When width is 0: each bevel's own width times this (2 doubles every bevel, "
                                       "narrow and wide ones keeping their proportion)"},
        "segments": {"type": "integer", "minimum": 0, "maximum": 1000, "default": 0,
                     "description": "Faces across a bevel; 0 keeps each bevel's own"},
        "profile": {"type": "number", "minimum": -1.0, "maximum": 1.0, "default": -1.0,
                    "description": "0.25 straight chamfer, 0.5 round fillet, 1 square; -1 keeps each bevel's own"},
        "mark_sharp": {"type": "boolean", "default": True, "description": "REMOVE: mark the restored edges Sharp"},
        "angle": {"type": "number", "minimum": 0.0174533, "maximum": 3.14159265, "default": 0.523599,
                  "description": "SOFTEN: radians; edges whose faces meet at more than this get a bevel"},
        "max_width": {"type": "number", "minimum": 0.0, "maximum": 1000.0, "default": 0.0,
                      "description": "Only bevels at most this wide across, in metres; 0 any"},
    },
}


def _facts(snapshot):
    return snapshot["target"]["bevel_edit"]


def bevel_edit_checks(parameters, before, after):
    """What the turn's verifier states after a bevel edit: one check per fact, each ``{"name", "passed", "detail"}``.

    ``before`` is unused: the operator measures the mesh before and after itself (its facts carry both)."""
    facts = _facts(after)
    action = parameters.get("action", "REBUILD")
    size = facts["size"] or 1.0
    checks = [
        {"name": "bevels_found", "passed": facts["strips"] > 0,
         "detail": "%d bevel strip(s) edited in %d group(s)" % (facts["strips"], facts["groups"])},
        {"name": "none_left_unedited", "passed": facts["groups_refused"] == 0,
         "detail": "%d group(s) left as they were, %d requiring explicit rebuild settings, %d not rebuilt as they "
                   "were" % (facts["groups_refused"], facts.get("refused_rebuild_settings", 0),
                             facts.get("refused_not_reproduced", 0))},
        {"name": "stays_manifold", "passed": facts["non_manifold_after"] <= facts["non_manifold_before"],
         "detail": "%d edge(s) without exactly two faces after, %d before"
                   % (facts["non_manifold_after"], facts["non_manifold_before"])},
        {"name": "supports_kept_flat",
         "passed": facts["max_plane_error"] <= PLANE_TOLERANCE_OF_SIZE * size,
         "detail": "restored corners sit at most %.3g m off the faces they join (%.3g of the mesh's size)"
                   % (facts["max_plane_error"], facts["max_plane_error"] / size)},
    ]
    if action == "SOFTEN":
        protected = facts.get("refused_vertex_parent", 0)
        checks[1] = {"name": "none_left_unedited", "passed": protected == 0,
                     "detail": "%d sharp edge(s) left in place to preserve vertex parents" % protected}
        checks.append({"name": "edges_softened", "passed": facts.get("softened_edges", 0) > 0,
                       "detail": "%d sharp edge(s) beveled, %d new face(s)"
                                 % (facts.get("softened_edges", 0), facts["faces_made"])})
        reach = (parameters.get("width") or facts["measured_width"]) * WIDTH_SLACK
        checks.append({"name": "silhouette_within_bevel",
                       "passed": facts["deviation_max_of_size"] * size <= reach + 1e-9,
                       "detail": "furthest vertex %.3g m from the old surface; the bevels reach %.3g m"
                                 % (facts["deviation_max_of_size"] * size, reach)})
        return [c for c in checks if c["name"] not in {"bevels_found", "supports_kept_flat"}]
    if action == "REMOVE":
        checks.append({"name": "faces_removed", "passed": facts["faces_after"] < facts["faces_before"],
                       "detail": "%d faces to %d" % (facts["faces_before"], facts["faces_after"])})
        checks.append({"name": "edges_restored", "passed": facts["sharp_edges"] > 0,
                       "detail": "%d sharp edge(s) restored" % facts["sharp_edges"]})
    else:
        checks.append({"name": "bevels_rebuilt", "passed": facts["faces_made"] > 0,
                       "detail": "%d new bevel face(s); %d faces before, %d after"
                                 % (facts["faces_made"], facts["faces_before"], facts["faces_after"])})
    # Silhouette: no vertex ends further from the old surface than the widest old or new bevel, the most a corner
    # restored to its edge (or a bevel cut at a new width) can move off it. The widest, never the mean: a mesh's
    # bevels may differ.
    widest = facts.get("measured_width_max", facts["measured_width"])
    new = parameters.get("width", 0.0) or widest * (parameters.get("width_scale", 1.0) if action != "REMOVE" else 1.0)
    reach = max(widest, new) * WIDTH_SLACK
    checks.append({"name": "silhouette_within_bevel",
                   "passed": facts["deviation_max_of_size"] * size <= reach + 1e-9,
                   "detail": "furthest vertex %.3g m from the old surface; the bevels reach %.3g m"
                             % (facts["deviation_max_of_size"] * size, reach)})
    return checks


def bevel_edit_receipt(after):
    """A few measured facts about the result for the agent: counts and sizes only, no paths."""
    facts = _facts(after)
    return {key: facts.get(key, 0) for key in ("action", "strips", "softened_edges", "groups_refused",
                                                "groups_hidden", "refused_rebuild_settings", "refused_vertex_parent",
                                                "refused_not_reproduced",
                                                "faces_before",
                                                "faces_after", "measured_width",
                                                "measured_width_min", "measured_width_max", "measured_segments",
                                                "measured_segments_min", "measured_segments_max", "measured_profile",
                                                "rebuilt_segments_min", "rebuilt_segments_max", "rebuilt_profile_min",
                                                "rebuilt_profile_max", "deviation_max_of_size", "milliseconds")}


WRAPPED_OPS = (
    dict(kind="bevel_edit", operator="mesh.bevel_edit", source="angelo", target="MESH", mode="OBJECT",
         parameters=PARAMETERS, map={name: name for name in PARAMETERS["properties"]},
         reads_only=False, creates=None,
         # Measure writes object facts. In Object Mode a topology edit can also remap Hook modifiers on every
         # user of the mesh and vertex-parent indices on children of those users.
         mutates=frozenset({"mesh", "object", "properties", "modifiers"}),
         # Grows with the mesh's faces (detection walks every edge once; the rebuild is Blender's bevel on the
         # restored edges). input_bound={"faces": N} is set by wrapped_op_budget.bound_from_timings from timed runs
         # on Mac 1 and the Windows VM (p95 within the one shared TURN_BUDGET_S); until then None.
         input_bound=None,
         job_kind=None,
         levers=("max_width",),            # Narrower bevels only: fewer strips to edit.
         checks=bevel_edit_checks, receipt=bevel_edit_receipt, guide="bevel_edit"),
)
