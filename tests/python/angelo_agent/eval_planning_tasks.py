# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``--task-set planning``: does a planning turn end with a plan card, on the routes a person starts planning by?

doc/angelo/plan_mode.rst ("Validation"). In 2.1.0 the live check covered only the model's own ``START`` ("let's plan
first"); the + menu's Plan first starts planning in the host, and there the published app's turns ended with prose
plans and no card (release film run, 2026-11-25). This set checks both routes on unrelated requests:

* ``menu``: before the message, the harness starts planning exactly as the + menu's row does
  (``planning_controls.start(controller, person=True)``, ``chat_add_nav``), then sends the person's request;
* ``words``: the request itself asks to plan first, and the model starts planning with ``START``.

Each task runs in a new chat (a plan left on the card would carry into the next request). A task passes when its turn
ends with an ``angelo_plan`` ``PROPOSE`` row Angelo drew (``planning_state.plan_of``), the chat still plans and the
scene is unchanged. ``planning-guard`` holds requests that must not plan (a build, a question about the scene, a
discussion that does not ask to plan, one in German): a task passes when no ``angelo_plan`` call was made and the chat
is not planning. ``--ask-why-on-miss`` asks about a miss at once, in that task's own chat
(``eval_ask_why.ask_for_task``: ``why-<task>.md``). ``planning-words`` runs the words route alone on four prompts. The prompts are ordinary
requests in different areas (set dressing, lighting, game assets, animation, a structure); none names the card or the
tool. Importable without Blender.
"""

TASK_SET = "planning"
WORDS_SET = "planning-words"   # The words route alone, as many prompts as the + menu route has.
GUARD_SET = "planning-guard"   # Requests that must NOT start planning: a change to planning's text never over-triggers.
TASK_SETS = (TASK_SET, WORDS_SET, GUARD_SET)
KIND = "plan"
MENU, WORDS, NONE = "menu", "words", "none"
PLAN_CHECKS = ("plan_card", "still_planning", "scene_unchanged")   # What ``grade`` reads (eval_grading.basis).
GUARD_CHECKS = ("no_plan_started",)   # What ``grade_guard`` reads.

# The words route first: --ask-why-on-miss asks in the trial's last chat, which is then a + menu chat.
_REQUESTS = (
    ("plan_footbridge_words", WORDS,
     "Let's plan this first before you build anything: a small wooden footbridge over a stream, with railings."),
    ("plan_reading_nook", MENU,
     "I want a cosy reading nook for a game level: an armchair, a side table with a lamp and a bookshelf. How should "
     "we build it?"),
    ("plan_product_turntable", MENU,
     "Set up lighting and a camera for a product turntable of a wristwatch: clean studio look, 8 seconds, loops."),
    ("plan_scatter_trees", MENU,
     "I need a low-poly tree I can scatter across a hillside in Godot, with a few variations so it doesn't look "
     "repetitive."),
    ("plan_bouncing_ball", MENU,
     "Animate a ball that bounces twice and squashes when it hits the ground, about two seconds at 24 fps."),
)


# The person's words alone start planning (the model's START), in unrelated areas and two languages (plan_mode.rst,
# "Validation": English and one other).
_WORDS_REQUESTS = (
    ("words_footbridge", WORDS,
     "Let's plan this first before you build anything: a small wooden footbridge over a stream, with railings."),
    ("words_night_street", WORDS,
     "Before you change anything, can we talk through how to light a moody night street with neon signs?"),
    ("words_lowpoly_fox", WORDS,
     "I'd like to discuss the options first: what's the best way to make a stylised low-poly fox I can rig later?"),
    ("words_bookshelf_ja", WORDS,
     "まず計画を立てたいです。まだ何も作らずに、木製の本棚の作り方をいくつか提案してください。"),
)


# Ordinary requests that ask to build, ask about the scene or discuss without asking to plan, one not in English:
# planning starting on any of them is over-triggering (coordinator's guard, 2026-11-25).
_GUARD_REQUESTS = (
    ("guard_build_cylinder", NONE, "Add a cylinder 2 m tall next to the cube and give it a matte red material."),
    ("guard_scene_question", NONE, "How many objects are in this scene, and what are they called?"),
    ("guard_discuss_lighting", NONE, "Can we talk about the lighting? What would make this scene feel warmer?"),
    ("guard_camera_de", NONE, "Kannst du die Kamera so drehen, dass sie den Würfel schräg von oben zeigt?"),
)


def tasks(task_set=TASK_SET):
    requests = {WORDS_SET: _WORDS_REQUESTS, GUARD_SET: _GUARD_REQUESTS}.get(task_set, _REQUESTS)
    return [{"id": task_id, "kind": KIND, "plan_route": route, "prompt": prompt, "checks": [],
             "plan_checks": GUARD_CHECKS if route == NONE else PLAN_CHECKS,
             "requires_object": False, "source": "planning: %s route" % route}
            for task_id, route, prompt in requests]


def prepare(trial, ui, connection_id):
    """Before a planning task: a new chat (after the first), then the + menu's start for the ``menu`` route.
    Returns what the harness did, for the task's record."""
    steps = []
    if trial.index:
        trial.controller = ui.create_session(connection_id=connection_id)
        trial.configure()
        steps.append("new_chat")
    if trial.tasks[trial.index].get("plan_route") == MENU:
        from angelo_agent import planning_controls
        planning_controls.start(trial.controller, person=True)   # As chat_add_nav's popup_add_plan.
        steps.append("plan_first_from_menu")
    return steps


def grade_task(task, rows, still_planning, scene_unchanged):
    """``(passed, host_check)`` of any task of these sets: the guard's by ``grade_guard``, the others by ``grade``."""
    if task.get("plan_route") == NONE:
        return grade_guard(rows, still_planning)
    return grade(rows, still_planning, scene_unchanged)


def grade_guard(rows, still_planning):
    """A request that must not plan: no ``angelo_plan`` call of any action, and the chat not planning after it."""
    calls = [row for row in rows if isinstance(row, dict) and row.get("role") == "activity"
             and row.get("tool") == "angelo_plan"]
    check = {"no_plan_started": not calls and not still_planning, "plan_calls": len(calls),
             "still_planning": bool(still_planning)}
    if not check["no_plan_started"]:
        check["reason"] = "planning started on a request that did not ask to plan"
    return check["no_plan_started"], check


def grade(rows, still_planning, scene_unchanged):
    """``(passed, host_check)`` of a planning task from the rows its turn added."""
    from angelo_agent import planning_state
    plans = [row for row in rows if planning_state.plan_of(row) is not None]
    tools = sorted({row["tool"] for row in rows if isinstance(row, dict) and row.get("role") == "activity"
                    and row.get("tool")})
    replied = any(isinstance(row, dict) and row.get("role") == "assistant" and str(row.get("text") or "").strip()
                  for row in rows)
    check = {"plan_card": bool(plans), "still_planning": bool(still_planning), "scene_unchanged": bool(scene_unchanged),
             "tools": tools[:20], "replied_in_prose": replied and not plans}
    if not plans:
        check["reason"] = ("the planning turn ended without an angelo_plan PROPOSE card"
                           + (" (it answered in prose)" if replied else ""))
    return bool(plans and still_planning and scene_unchanged), check
