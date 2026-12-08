# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``--task-set discovery``: does the agent find and run an Angelo feature the person's words don't name?

doc/angelo/agent_execution.rst (``angelo_agent_capabilities``, ``see``). In 2.2.0 live sessions the model looked a
feature up under a guessed name, got a bare ``unknown_names`` and gave up or asked the person; the lookup now says
where a name lives (``capability_where``). This set measures that on features other than the ones that exposed it
(Pose Body, displacement and baking): each request needs a feature a script runs as a ``bpy.ops.angelo`` operator
(the FEATURES guide's ``agent`` text), and none names the feature, its operator or Angelo (its words may appear, as a
person would put them: a camera's look).

A task passes when a completed ``angelo_execute_python`` call of its turn ran the feature's operator and the scene
changed (``feature_checks``). The record also keeps the turn's capability lookups, the names they didn't know and the
pointers they got, for the A/B's round-trip count. Each task runs in a new chat (``--new-chat-per-task``) on the
harness's cube. Importable without Blender.
"""

import ast
import re

TASK_SET = "discovery"
TASK_SETS = (TASK_SET,)
KIND = "discovery"
FEATURE_CHECKS = ("feature_ran", "scene_changed")   # What ``grade`` reads (eval_grading.basis).

_REQUESTS = (
    ("discover_film_look", "camera_look",
     "Put a camera on the cube and give it the look of an old film camera: grain, a warm cast and darker corners."),
    ("discover_pack_uvs", "uv_layout",
     "Unwrap the cube and pack its UV islands as tightly as you can for a 2048 pixel texture."),
    ("discover_cut_hole", "shape_cut",
     "Cut a round hole straight down through the cube, about a third of its width across."),
    ("discover_scatter_pebbles", "scatter",
     "Spread a few hundred small pebbles at random across the top of the cube."),
)


def tasks(task_set=TASK_SET):
    return [{"id": task_id, "kind": KIND, "prompt": prompt, "checks": [], "feature_operator": operator,
             "feature_checks": FEATURE_CHECKS, "requires_object": True,
             "source": "discovery: bpy.ops.angelo.%s" % operator}
            for task_id, operator, prompt in _REQUESTS]


# The leak scan's declaration (eval_leaks): no answer literal. The grade checks that the feature's own public operator
# (bpy.ops.angelo.<operator>) ran and changed the scene; that operator is what the capability lookup must surface, so
# naming it in what the model reads is the feature working, not a leak (maintainer 12-04, RULINGS-2.3.0 0e).
ANSWERS_NONE = {(TASK_SET, task_id): ("the grade checks that the feature's own public operator ran, which the capability "
                                      "lookup must surface") for task_id, _operator, _prompt in _REQUESTS}


def _arguments(row):
    arguments = row.get("arguments")
    if isinstance(arguments, str):   # Recorded as its repr in older rows.
        try:
            arguments = ast.literal_eval(arguments)
        except (ValueError, SyntaxError):
            return {}
    return arguments if isinstance(arguments, dict) else {}


def _result(row):
    result = row.get("result")
    if isinstance(result, str):
        try:
            result = ast.literal_eval(result)
        except (ValueError, SyntaxError):
            return {}
    return result if isinstance(result, dict) else {}


def ran(rows, operator):
    """Whether a completed script of ``rows`` called ``bpy.ops.angelo.<operator>`` (any spelling of the path)."""
    called = re.compile(r"\bangelo\s*\.\s*%s\s*\(" % re.escape(operator))
    return any(isinstance(row, dict) and row.get("role") == "activity" and row.get("tool") == "angelo_execute_python"
               and row.get("status") == "completed" and called.search(str(_arguments(row).get("code") or ""))
               for row in rows)


def lookups(rows):
    """The turn's capability lookups: how many, the names they didn't know and the pointers they returned."""
    calls = [row for row in rows if isinstance(row, dict) and row.get("role") == "activity"
             and row.get("tool") == "angelo_agent_capabilities"]
    unknown, pointed = [], {}
    for row in calls:
        result = _result(row)
        unknown += [name for name in result.get("unknown_names") or () if isinstance(name, str)]
        pointed.update(result.get("see") or {})
    return {"lookups": len(calls), "unknown_names": unknown, "see": pointed}


def grade(task, rows, scene_changed):
    """``(passed, host_check)`` of a discovery task from the rows its turn added."""
    feature_ran = ran(rows, task["feature_operator"])
    check = {"feature_ran": feature_ran, "scene_changed": bool(scene_changed), **lookups(rows),
             "scripts": sum(isinstance(row, dict) and row.get("tool") == "angelo_execute_python" for row in rows)}
    if not feature_ran:
        check["reason"] = "no completed script ran bpy.ops.angelo.%s" % task["feature_operator"]
    elif not scene_changed:
        check["reason"] = "the feature's operator ran but the scene is unchanged"
    return bool(feature_ran and scene_changed), check
