# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The agent's ``insert_detail`` operation, declared for Angelo's shared typed-operation pattern (``wrapped_ops``).
Plain data: ``wrapped_ops.registry`` registers it (listed in ``wrapped_op_modules.MODULES``); until the shared runner
is built the agent calls ``bpy.ops.angelo.insert_detail`` from a script, as the feature guide's example shows
(doc/angelo/bevel_edit.rst, "Inserting a detail"). Typed dispatch needs a current detail handle and dependencies
for that object and its mesh as well as the surface. This declaration does not dispatch it.

Snapshot shape these functions read: ``{"target": {"insert_detail": facts}}``, where facts are the operator's
``_angelo_insert_detail`` custom property on the surface: ``faces_before``, ``faces_after``, ``volume_before``,
``volume_after``, ``non_manifold_before``, ``non_manifold_after``, ``detail_vertices``, ``conformed_vertices``,
``sealed_loops``, ``blended_corners``, ``shells_before``, ``shells_after``, ``blend``, ``size`` and ``milliseconds``.
Checks are pure. No Blender here.
"""

PARAMETERS = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "detail": {"type": "string", "default": "",
                   "description": "The detail mesh object's name, placed where it goes with its local Z out of the "
                                  "surface (empty: the other selected mesh)"},
        "blend": {"type": "number", "minimum": 0.0, "maximum": 1000.0, "default": 0.0,
                  "description": "Metres around the detail where the surface keeps its old shading; 0 is a quarter "
                                 "of the detail's size"},
        "conform": {"type": "boolean", "default": True, "description": "Bend the detail onto the surface's base mesh"},
        "keep_detail": {"type": "boolean", "default": False,
                        "description": "Hide the retained detail in the active view layer. It can still render."},
    },
}


def _facts(snapshot):
    return snapshot["target"]["insert_detail"]


def insert_detail_checks(parameters, before, after):
    """What the verifier states after an insert: one check per fact, each ``{"name", "passed", "detail"}``."""
    facts = _facts(after)
    grown = facts["volume_after"] - facts["volume_before"]
    checks = [
        {"name": "stays_closed",
         "passed": facts.get("boundaries_preserved", facts["non_manifold_after"] <= facts["non_manifold_before"]),
         "detail": "%d edge(s) without exactly two faces after, %d before"
                   % (facts["non_manifold_after"], facts["non_manifold_before"])},
        {"name": "detail_added",
         "passed": facts["faces_after"] > 0 and (facts["non_manifold_before"] > 0 or grown > 0),
         "detail": "volume %+.6g mesh units cubed, faces %d to %d"
                   % (grown, facts["faces_before"], facts["faces_after"])},
        {"name": "seam_blended", "passed": facts["blended_corners"] > 0,
         "detail": "%d surface corner(s) around the detail keep the old shading" % facts["blended_corners"]},
    ]
    if "shells_before" in facts and "shells_after" in facts:
        before = facts.get("solid_shells_before", facts["shells_before"])
        after = facts.get("solid_shells_after", facts["shells_after"])
        checks.append({"name": "no_extra_shells", "passed": 0 < after <= before,
                       "detail": "%d exterior shell(s) after, %d before" % (after, before)})
    if parameters.get("conform", True):
        checks.append({"name": "follows_surface", "passed": facts.get("seam_on_surface", False),
                       "detail": "seam on the reached surface cells" if facts.get("seam_on_surface") else
                                 "no verified seam on the reached surface cells"})
    return checks


def insert_detail_receipt(after):
    facts = _facts(after)
    keys = ("faces_before", "faces_after", "shells_before", "shells_after", "solid_shells_before",
            "solid_shells_after", "boundaries_preserved", "conformed_vertices", "detail_vertices",
            "seam_on_surface", "blended_corners", "milliseconds")
    return {key: facts[key] for key in keys if key in facts}


WRAPPED_OPS = (
    dict(kind="insert_detail", operator="angelo.insert_detail", source="angelo", target="MESH", mode="OBJECT",
         parameters=PARAMETERS, map={name: name for name in PARAMETERS["properties"]},
         reads_only=False, creates=None,
         mutates=frozenset({"mesh", "object", "properties", "materials", "visibility"}),
         # Grows with the surface's faces (an exact union, then source face shading near the detail);
         # input_bound={"faces": N} is set from timed runs on Mac 1 and the Windows VM; until then None.
         input_bound=None,
         job_kind=None,
         levers=("blend",),                       # A smaller blend reads fewer corners.
         checks=insert_detail_checks, receipt=insert_detail_receipt, guide="insert_detail"),
)
