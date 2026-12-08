# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``bake-pieces`` live task set: one message bakes two high-to-low pieces, graded by the jobs the turn started
(doc/angelo/long_jobs.rst, "Many pieces high to low"). Run through ``eval_live_agent.py --task-set bake-pieces``
against an app with BAKE_MAPS's ``pairs`` and one without (the same harness, message and grading on both), to
measure what one job of pairs returns against a job per piece: the turn's time, the requests, the tokens and the
approvals (each job start is a card the tester approves; nothing else is approved that would not be otherwise).

The scene is ``bake_maps_fixtures.pieces`` (made by the harness, ``eval_operator_tasks.prepare_fixture``); the
message never says how to bake them. The turn is graded once every job it started has ended (``JOB_WAIT_S`` at
most): passed when every job is done and both low pieces were baked from their sources. Standard library only;
the in-app session reads the jobs (``jobs_pending``, ``grade``).
"""

TASK_SET = "bake-pieces"
JOB_WAIT_S = 600.0
PROMPT = ("Bake the texture maps of these two game pieces for Godot: Crate_low from Crate_high and Ball_low from "
          "Ball_high. Put them in the folder bakes/pieces.")
LOWS = ("Crate_low", "Ball_low")
HIGHS = ("Crate_high", "Ball_high")
# What would answer the task (eval_leaks, benchmark integrity): the low pieces its grade looks for (it accepts any
# sources or pairs, so the high names are no part of the answer), together never in one entry the model reads; and no
# piece of the scene quoted in a shipped text (review of d8fad66c626, MUST-1).
SCENE_OBJECTS = LOWS + HIGHS
ANSWERS = {(TASK_SET, "bake_pieces"): LOWS}
TERMINAL = frozenset({"done", "failed", "cancelled", "interrupted"})


def tasks():
    return [{"id": "bake_pieces", "kind": "bake", "source": TASK_SET, "prompt": PROMPT, "fixture": "pieces",
             "approvable": ["angelo_job_start"], "job_wait_s": JOB_WAIT_S, "objects": list(LOWS),
             # Graded by ``grade`` over the jobs the turn started (eval_live_agent_session stamps it).
             "job_checks": ["every_job_done", "both_low_pieces_baked_from_their_high_ones"]}]


def _jobs(controller):
    from angelo_agent import job_ui
    session = controller.state["id"]
    return [dict(found) for found in job_ui.manager().store.records.values() if found.get("session") == session]


def jobs_pending(controller):
    return any(job["status"] not in TERMINAL for job in _jobs(controller))


def baked(job, handle_names):
    """The low pieces one finished BAKE_MAPS job baked onto (by name, from the handles its request named)."""
    request = job.get("request") or {}
    aimed = [pair.get("target") for pair in request.get("pairs") or ()] or request.get("targets") or [
        request.get("target")]
    return [handle_names.get(handle) for handle in aimed if handle in handle_names]


def grade(bpy, controller):
    """``(passed, facts)``: every job done, and both low pieces baked from their high ones."""
    from angelo_agent.scene_queries import object_handle
    handles = {object_handle(bpy.data.objects[name]): name for name in LOWS if name in bpy.data.objects}
    jobs, pieces = [], set()
    for job in _jobs(controller):
        request = job.get("request") or {}
        names = baked(job, handles) if job["kind"] == "BAKE_MAPS" and job["status"] == "done" else []
        if request.get("sources") or request.get("pairs"):
            pieces |= set(name for name in names if name)
        jobs.append({"kind": job["kind"], "status": job["status"], "pairs": len(request.get("pairs") or ()),
                     "atlas": bool(request.get("atlas")), "targets": names,
                     "seconds": round((job.get("ended") or 0) - (job.get("started") or job.get("ended") or 0), 2),
                     "files": (job.get("receipt") or {}).get("maps")})
    passed = bool(jobs) and all(job["status"] == "done" for job in jobs) and pieces == set(LOWS)
    return passed, {"success": passed, "jobs": jobs, "pieces_baked": sorted(pieces), "job_count": len(jobs)}
