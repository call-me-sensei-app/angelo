# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""In-app driver for one trial of ``eval_live_agent.py``. BILLED: never run it directly.

The launcher starts a disposable ``--factory-startup`` GUI Angelo process (isolated config and state, a connection
store holding only the selected connection) and runs this script, which refuses to start without its authorization.
It drives the real application: ``ui`` controller, UI pump timer, approval and commit operators, checkpoint policy.

Per task it sends one prompt as the chat editor does: with the chat editor's own turn context when the launcher passes
``--observation turn-context``, otherwise (the default, for comparison with earlier runs) with the observation those
runs sent, ``angelo_inspect_scene``'s first 32 objects. It answers what still asks (``eval_approval``) as a test-only
tester (approve only ``eval_live_tasks.HARNESS_APPROVABLE`` through the ``angelo.approve`` operator, decline everything
else), waits for the turn to end, accepts a staged preview through the human UI continuation when the task asks for one,
then grades the scene with the closed host checks. ``eval_grading_live`` completes the grading contract
(``eval_grading``): a question's answer check against ground truth the harness holds, an edit's result checks, and
``grade``, which is ``passed`` only when a check read the result (an unchecked answer or an edit no check can read is
``ungraded``, never passed). Timings come from the request's own local performance receipt; no result is taken from the
model's claims. Each record also keeps the turn's activity counts (``survey_report.turn_activity``): tool names,
capability lookups and rejected plans, never arguments or text. Scenario task sets (``scenario_specs``) add reference
attachments, own checks and approval rule, and a closing save and Undo probe (``scenario_session``); diagnostic runs
(``eval_diagnostics``) debug thinking and one question after the last grade (``eval_ask_why``).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import importlib
import json
from pathlib import Path
import time
import traceback

import addon_utils
import bpy

assert "--factory-startup" in sys.argv and not bpy.app.background, "Use the launcher's disposable GUI process"
if os.environ.get("ANGELO_EVAL_AUTHORIZED") != "1" or not os.environ.get("ANGELO_EVAL_CONNECTION_ID"):
    raise SystemExit("eval_live_agent_session.py runs only under eval_live_agent.py with --authorize-billed-runs")
HERE = Path(__file__).resolve().parent
import eval_addon_source as addon_source  # noqa: E402  Which add-on this trial imports (the checkout's or the app's).
ADDON_SOURCE = os.environ.get(addon_source.ENV, addon_source.CHECKOUT)
sys.path[:0] = addon_source.session_paths(HERE, ADDON_SOURCE)
OUT = Path(os.environ["ANGELO_QA_DIR"])
import eval_returning_user as returning_user  # noqa: E402  (--new-chat-per-task, --request-log)
returning_user.in_app(OUT)
CONNECTION_ID = os.environ["ANGELO_EVAL_CONNECTION_ID"]
# --team-mode: the signed-in team's connection of this mode; its id is known once the sign-in is restored.
TEAM_MODE = os.environ.get("ANGELO_EVAL_TEAM_MODE", "")
TRIAL, TASK_TIMEOUT = int(os.environ.get("ANGELO_EVAL_TRIAL", "1")), float(os.environ.get("ANGELO_EVAL_TASK_TIMEOUT", "300"))
TASK_SET = os.environ.get("ANGELO_EVAL_TASK_SET", "default")
LONG_TASKS = int(os.environ.get("ANGELO_EVAL_LONG_TASKS", "40"))
# legacy: the observation earlier runs sent; turn-context: the chat editor's own path.
OBSERVATION = os.environ.get("ANGELO_EVAL_OBSERVATION", "legacy")
CONTEXT_REBASE_TOKENS = int(os.environ.get("ANGELO_EVAL_CONTEXT_REBASE_TOKENS", "0"))
AFTER_FAILURE = os.environ.get("ANGELO_EVAL_AFTER_FAILURE", "skip")
# --cache-ttl: the prompt-cache TTL of the chat's new Claude sessions ("" keeps the product's choice).
CACHE_TTL = os.environ.get("ANGELO_EVAL_CACHE_TTL", "")
# --approve-delegation: the one model a read-only consultation on this connection may use.
DELEGATION_MODEL = os.environ.get("ANGELO_EVAL_APPROVE_DELEGATION", "")
# --trusted-scripts: the chat's Trusted scripts switch, on as an artist turns it on (scene Python without a review).
TRUSTED_SCRIPTS = os.environ.get("ANGELO_EVAL_TRUSTED_SCRIPTS") == "1"
# Scenario sets only: --python-approvals (approve or decline reviewed Python), --demo-record,
# --stage-copies (a copy of the scene after every turn) and --render-device (the Cycles device preference).
PYTHON_APPROVALS = os.environ.get("ANGELO_EVAL_PYTHON_APPROVALS", "approve")
DEMO_RECORD = os.environ.get("ANGELO_EVAL_DEMO_RECORD") == "1"
STAGE_COPIES = os.environ.get("ANGELO_EVAL_STAGE_COPIES") == "1"
RENDER_DEVICE = os.environ.get("ANGELO_EVAL_RENDER_DEVICE", "")
STOP_GRACE = 30.
# An API-key connection loads its key from the OS key store after startup; a team connection also restores
# its sign-in, reads providers/available and fetches (or reuses) the coding agents' grant key.
KEY_WAIT, TEAM_WAIT = 30., 90.

bpy.context.preferences.view.show_splash = False
# Keep Blender's own temporary files (quit.blend recovery) in this trial's directory.
bpy.context.preferences.filepaths.temporary_directory = str(OUT)
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
if (_wrong_addon := addon_source.loaded_problem(sys.modules["angelo_agent"].__file__, ADDON_SOURCE, HERE.parents[2])):
    (OUT / "trial.json").write_text(json.dumps({"tasks": [], "success": False, "aborted": _wrong_addon}))
    bpy.ops.wm.quit_blender()
    raise SystemExit(_wrong_addon)
from angelo_agent import ui  # noqa: E402
from angelo_agent.blender_tools import BlenderExecutor  # noqa: E402
import bench_gpu, eval_approval, eval_effort, eval_grading_live, eval_parallel, eval_rig_tasks as rig  # noqa: E402,E401  (GPU; approval; effort; --parallel-agents; rig arm)
import eval_abnormal_end as end, eval_diagnostics, eval_send_record, eval_warm_up  # noqa: E402,E401  (stops; diagnostics; record at send; warm-up)
import eval_live_tasks as live  # noqa: E402
from eval_closed_checks import bind_checks, closed_checks, grading_targets, scene_digest  # noqa: E402
import eval_provider_limits as limits  # noqa: E402
import scenario_session  # noqa: E402
import survey_report  # noqa: E402
from eval_receipts import (ProgressWatch, attempts_since, begin_opening, opening_wait,  # noqa: E402
                           receipt_marker, receipt_since, summarize_receipt, task_extras, warm_up_cursor)
# Kinds whose case module makes the scene before the message and grades it: prepare(bpy, id), grade(bpy, id).
HOST_GRADED = {"firsthour": "eval_firsthour_tasks", "light_sky": "eval_light_sky_tasks"}


def stop_playback(window):
    """Reset mode only: animation playback started by outside input would move the frame mid-task."""
    if window.screen.is_animation_playing:
        with bpy.context.temp_override(window=window):
            bpy.ops.screen.animation_cancel(restore_frame=False)


class Trial:
    def __init__(self):
        self.tasks = eval_parallel.begin(live.tasks_for(TASK_SET, LONG_TASKS))   # And the ready clock (Amendment E).
        self.index, self.phase, self.deadline = 0, "boot", 0.
        self.controller, self.window, self.record, self.decided = None, None, None, set()
        self.warm_ups = warm_up_cursor()  # This launch's billed warm-ups begin after it (task_extras).
        self.scenario = scenario_session.for_trial(TASK_SET, OUT, PYTHON_APPROVALS, DEMO_RECORD, STAGE_COPIES)
        self.report = {"trial": TRIAL, "connection_id": CONNECTION_ID, "binary": bpy.app.binary_path,
                       "version": bpy.app.version_string, "tasks": [], "success": False, **rig.arm()}
        self.grading = eval_grading_live.LiveGrading(TASK_SET, self.tasks, self.report, bind_checks, grading_targets)

    def write(self):
        (OUT / "trial.json").write_text(json.dumps(self.report, indent=2, default=str))

    def tick(self):
        try:
            self.window = ui.main_window() or self.window   # Boot's, and a load's (an asset opened): it replaces it.
            end.refresh(self, OUT)   # A Stop the harness did not send; the in-flight snapshot a crash leaves.
            return (self.why.tick if self.phase == "why" else getattr(self, "on_" + self.phase))()  # why: eval_ask_why
        except Exception:
            self.report["error"] = traceback.format_exc()
            return self.finish()

    def on_boot(self):
        if self.window is None:   # tick looks for it.
            return .2
        records = ui.connections().records
        if TEAM_MODE:
            return self.on_team_boot(records)
        if not records:   # A personal model server's store holds no stored connection, only that server.
            from angelo_agent import personal_endpoint_ui
            records = personal_endpoint_ui.records()
        if list(records) != [CONNECTION_ID]:
            raise RuntimeError("The isolated connection store must hold exactly the selected connection")
        if records[CONNECTION_ID]["method"] == "API_KEY" and not ui.connection_ready(records[CONNECTION_ID]):
            self.key_deadline = getattr(self, "key_deadline", None) or time.monotonic() + KEY_WAIT
            if time.monotonic() < self.key_deadline:
                return .2
            self.report["aborted"] = "The API-key connection's saved key was not ready; nothing was sent"
            return self.finish()
        self.controller = ui.create_session(connection_id=CONNECTION_ID)
        if self.controller.state.get("connection_id") != CONNECTION_ID:
            raise RuntimeError("The chat did not bind the selected connection")
        self.report.update(mode=records[CONNECTION_ID]["mode"], **self.configure())
        if self.scenario is not None:
            self.report["scenario"] = self.scenario.begin(bpy, self.window)
            if RENDER_DEVICE:
                self.report["render_device"] = scenario_session.use_render_device(bpy, RENDER_DEVICE)
        self.phase = "send"
        return .1

    def configure(self):
        """Both boot paths: effort, model, approval, Trusted scripts, context, cache, GPU (bench_gpu) then opening."""
        options, effort = eval_effort.chat_options(fast=False, **eval_approval.options())   # "default": the app's own
        if os.environ.get("ANGELO_EVAL_MODEL"):
            options["model"] = os.environ["ANGELO_EVAL_MODEL"]
        self.controller.set_options(**options)
        approval = eval_approval.apply(ui, self.controller)  # The chat's actual mode, for the report.
        if TRUSTED_SCRIPTS:
            __import__("angelo_agent.grant_guard").grant_guard.harness(self.controller.set_trusted_scripts, True)
        self.controller.context_rebase_tokens = CONTEXT_REBASE_TOKENS
        if CACHE_TTL:
            self.controller.prompt_cache_ttl_override = CACHE_TTL
        self.controller.single_model_runs = True   # Measurements stay on the requested model: no refusal fallback.
        diagnostics = eval_diagnostics.configure(self.controller)   # Debug thinking before the chat's first launch.
        self.report["gpu_preference"], self.opening = bench_gpu.run_if_required(bpy), begin_opening(self.controller)
        return {"cache_ttl": CACHE_TTL or "product default", "trusted_scripts": bool(self.controller.trusted_scripts),
                "refusal_fallback": "disabled", "approve_delegation": DELEGATION_MODEL or None, **approval, **diagnostics, **eval_effort.report(effort, self.controller)}

    def on_team_boot(self, records):
        """Wait for the team sign-in to restore and its connection of TEAM_MODE to be usable, then bind it."""
        global CONNECTION_ID
        from angelo_agent import team_account_ui
        if records:
            raise RuntimeError("A team trial's profile must hold no stored connection")
        record = next((r for r in team_account_ui.records().values() if r["mode"] == TEAM_MODE), None)
        if record is None or not ui.connection_ready(record):
            self.key_deadline = getattr(self, "key_deadline", None) or time.monotonic() + TEAM_WAIT
            if time.monotonic() < self.key_deadline:
                return .2
            account = team_account_ui.account()
            view = account.view() if account is not None else None
            self.report["aborted"] = "The team connection was not ready; nothing was sent (%s)" % (
                team_account_ui.reason(record) if record else (view.status + " " + str(view.message)) if view
                else "no team account")
            return self.finish()
        CONNECTION_ID = record["id"]
        self.report["connection_id"] = CONNECTION_ID
        records = {CONNECTION_ID: record}
        self.controller = ui.create_session(connection_id=CONNECTION_ID)
        if self.controller.state.get("connection_id") != CONNECTION_ID:
            raise RuntimeError("The chat did not bind the team connection")
        self.report.update(mode=TEAM_MODE, route="angelo-gateway", **self.configure())
        if self.scenario is not None:
            self.report["scenario"] = self.scenario.begin(bpy, self.window)
        self.phase = "send"
        return .1

    def on_send(self):
        if (self.scenario is not None and not self.scenario.ready(finishing=self.index >= len(self.tasks))
                or opening_wait(self)):
            return .1
        if eval_warm_up.active():   # The trial's own boot and configuration, then one warm-up message instead.
            return eval_warm_up.send(self, ui, OBSERVATION, CONTEXT_REBASE_TOKENS, TASK_TIMEOUT)
        if self.index >= len(self.tasks):
            self.report["success"] = (not self.report.get("invalid")
                                      and all(t["status"] != "error" for t in self.report["tasks"]))
            if self.scenario is not None and self.report["tasks"]:
                self.scenario.finish(bpy, self.window, probe=not eval_diagnostics.asks_why(self))   # Probe later.
            return eval_diagnostics.after_trial(self, bpy)   # --ask-why-on-miss, else finish.
        task = self.tasks[self.index]
        scene = self.window.scene
        self.record = {"trial": TRIAL, "task": task["id"], "kind": task["kind"], "source": task["source"],
                       "approved": [], "declined": []}
        if AFTER_FAILURE == "reset":
            stop_playback(self.window)
            steps = live.reset_for_task(bpy, scene, task)
            if steps:
                self.record["harness_reset"] = steps
        fixture = live.prepare_fixture(bpy, scene, task)  # The harness makes it, never the agent.
        if fixture:
            self.record["harness_fixture"] = fixture
        if task["kind"] in HOST_GRADED:   # The person's state before their message, made by the case's own module.
            module = importlib.import_module(HOST_GRADED[task["kind"]])
            with bpy.context.temp_override(window=self.window):
                self.record["harness_fixture"] = ["%s:%s" % (task["kind"], module.prepare(bpy, task["id"]))]
            scene = self.window.scene
        attached = None
        if task["kind"] == "attachment":   # The case's objects and the file the person attaches (eval_attachment_tasks).
            import eval_attachment_attach, eval_attachment_tasks  # noqa: E401  attach: the person's step.
            attached = eval_attachment_tasks.prepare(bpy, task["id"], OUT)
            self.record["harness_fixture"] = ["attachment:" + str({k: v and v.name for k, v in attached.items()})]
        if any(scene.objects.get(name) is None for name in live.required_objects(task)):
            return self.complete("skipped", reason="the object from an earlier task is missing")
        self.grading.before(bpy, scene, task, self.record)  # Fixtures, ground truth and the before-probe.
        # No eval task changes the frame: a moved frame or running playback is outside input.
        self.record["environment"] = {"frame_before": scene.frame_current,
                                      "input_isolated": bool(bpy.app.use_event_simulate)}
        self.digest = scene_digest(scene)
        returning_user.next_chat(self, ui, CONNECTION_ID)   # --new-chat-per-task (eval_returning_user)
        if task["kind"] == "plan":   # A new chat, then Plan first as the + menu starts it (eval_planning_tasks).
            import eval_planning_tasks
            self.record["harness_fixture"] = eval_planning_tasks.prepare(self, ui, CONNECTION_ID)
            self.record["chat"] = self.controller.state["id"]
        self.receipts = receipt_marker(self.controller)
        # The chat editor's send path (console.execute), without its text buffer.
        ui.prepare_controller()
        # prepare_controller applies the preference (off in a factory profile).
        self.controller.context_rebase_tokens = CONTEXT_REBASE_TOKENS
        self.offer_collaborators()
        self.message_index = len(self.controller.state["messages"])
        if self.scenario is not None:
            self.scenario.attach(self.controller, task, self.record)
        if attached is not None:   # The paperclip's snapshot or the Folder as context… pick (eval_attachment_tasks).
            eval_attachment_attach.attach(self.controller, attached)
        turn = None
        if OBSERVATION == "turn-context":
            from angelo_agent import turn_context
            turn = turn_context.prepare(ui.main_window(), self.controller.state["id"], message=task["prompt"])
            observation = turn.observation
            if attached is not None and attached["folder"] is not None:   # As console.submit adds it (a state field).
                observation["context_folders"] = eval_attachment_attach.attached_folders(self.controller)
        else:
            # The observation earlier benchmark runs sent (inspect_scene, first 32 objects).
            observation = BlenderExecutor(ui.main_window()).execute("angelo_inspect_scene", {})
            observation["objects"] = observation["objects"][:32]
            observation["truncated"] = observation["object_count"] > len(observation["objects"])
        eval_send_record.at_send(self, task, TRIAL)   # Before the request goes out, both arms (Note on F).
        self.sent, self.progress = (now := time.monotonic()), ProgressWatch(now, self.controller)
        self.record["sent_at_unix"] = round(time.time(), 3)   # The send on the wall clock: Amendment E's lead baseline.
        self.first_row = len(self.controller.state["messages"])
        with rig.chosen(self.controller, ui.main_window(), observation, self.record):
            self.controller.send(task["prompt"], observation=observation,
                                 recovery_evidence=turn.recovery_evidence if turn is not None else None)
        if turn is not None:
            turn.commit()  # Only a delivered observation is a planning boundary.
        self.deadline, self.phase = self.sent + TASK_TIMEOUT, "running"
        return .05

    def offer_collaborators(self):
        """Only the approved model on this connection, or none in the delegation set's other arm."""
        eval_approval.offer_collaborators(self.controller, CONNECTION_ID, DELEGATION_MODEL, TASK_SET)

    def answer_approvals(self):
        delegation = (CONNECTION_ID, DELEGATION_MODEL) if DELEGATION_MODEL else None
        eval_approval.answer_pending(bpy, ui, self, delegation=delegation)

    def on_running(self):
        self.answer_approvals()
        self.grading.observe(self.controller.state["messages"], self.message_index)
        if time.monotonic() > self.deadline:
            end.stop(self, "timeout")   # A worker-done event may still fire in the grace (the maintainer: option 2).
            self.deadline, self.phase = time.monotonic() + STOP_GRACE, "stopping"
            self.stop_row = len(self.controller.state["messages"])
            return .05
        if not end.turn_ended(self.controller) or not eval_parallel.settled(ui, self.controller):
            return .05
        self.record["send_to_idle_ms"] = round((time.monotonic() - self.sent) * 1000, 3)
        self.account()
        if self.controller.connection_error or self.controller.setup_required:
            if limits.refused_before_request(self.record):   # Nothing reached the model: no trial (provider_refused),
                self.report.update(invalid=limits.REFUSED, aborted=limits.REFUSED_MESSAGE % limits.evidence(
                    self.refusal_text()))
                self.record["invalid"] = limits.REFUSED
                return self.grade()   # graded and recorded before it is marked invalid, as a limited task is.
            self.report["aborted"] = "Provider sign-in/setup failed; no further billed messages were sent"
            self.complete("error", reason=self.report["aborted"])
            self.index = len(self.tasks)
            return .05
        if self.tasks[self.index]["kind"] == "preview":
            return self.start_accept()
        task = self.tasks[self.index]
        if self.scenario is None and task.get("job_wait_s") and self.task_jobs_pending():
            self.job_started = time.monotonic()   # The jobs the turn started are its result (eval_bake_tasks).
            self.deadline, self.phase = self.job_started + task["job_wait_s"], "jobs"
            return .5
        if self.scenario is not None and self.scenario.jobs_pending():
            # A render the turn started is part of its result: grade when Blender's job has ended.
            self.job_started = time.monotonic()
            self.deadline, self.phase = self.job_started + self.scenario.job_wait_s, "jobs"
            return .5
        return self.grade()

    def on_jobs(self):
        """A scenario turn's background job: wait for it (at most the scenario's ``JOB_WAIT_S``), then grade."""
        self.answer_approvals()
        pending = self.scenario.jobs_pending() if self.scenario is not None else self.task_jobs_pending()
        if pending and time.monotonic() < self.deadline:
            return .5
        self.record["job_wait_ms"] = round((time.monotonic() - self.job_started) * 1000, 3)
        if pending:
            self.record["job_wait_timed_out"] = True
        wait_s = self.scenario.job_wait_s if self.scenario is not None else self.tasks[self.index]["job_wait_s"]
        return self.grade(note="a background job was still running after %g s" % wait_s if pending else "")

    def task_jobs_pending(self):
        import eval_bake_tasks
        return eval_bake_tasks.jobs_pending(self.controller)

    def account(self):
        """A request's figures on every path that ends it, settled or stopped at the cap (break-it E2E-4 M-1, M-3)."""
        self.record.update(self.progress.record(), receipt=receipt_since(self.controller, self.receipts),   # Activity:
                           activity=survey_report.turn_activity(self.controller.state["messages"][self.first_row:]),
                           controller_status=self.controller.status)   # this turn's counts only, no arguments.
        eval_parallel.receipts(ui, self.controller, self.receipts, self.record)   # The lead's own; every chat's sum.
        eval_parallel.events(self.controller, self.message_index, self.record, getattr(self, "stop_row", None))
        self.record.update(attempts_since(self.controller, self.receipts))
        limit = eval_parallel.limit(limits, ui, self.controller, self.receipts, self.record, self.first_row)
        if limit and not (self.controller.connection_error or self.controller.setup_required):  # Sign-in keeps its own.
            self.report.update(invalid=limits.INVALID, aborted=limits.STOPPED_MESSAGE % limit)
            self.record["invalid"] = limits.INVALID

    def refusal_text(self):
        """What the chat said of the refusal: its newest row since the request that isn't the person's."""
        rows = [row for row in self.controller.state["messages"][self.first_row:]
                if isinstance(row, dict) and row.get("role") != "user" and row.get("text")]
        return rows[-1]["text"] if rows else "sign-in or setup failed"

    def on_stopping(self):
        if end.turn_ended(self.controller) and eval_parallel.settled(ui, self.controller) or time.monotonic() > self.deadline:
            self.account()
            return self.complete("timeout", reason="task exceeded %g s and was stopped" % TASK_TIMEOUT)
        return .05

    def start_accept(self):
        previews = self.controller.native_previews()
        if not previews:
            return self.grade(note="no retained preview to accept")
        descriptor = previews[-1]
        executor = BlenderExecutor(ui.main_window())
        executor.studio_context = self.controller  # As the accept operator does: the stage belongs to this chat.
        self.receipts = receipt_marker(self.controller)
        self.accept_started = time.monotonic()
        accepted = __import__("angelo_agent.grant_guard").grant_guard.harness(self.controller.accept_native_preview,
            descriptor["preview_id"], executor, ui.document_key(), descriptor["preview_token"])   # The person's Accept.
        self.record["accept"] = {"accepted": bool(accepted)}
        if not accepted:
            return self.grade(note="the preview acceptance was rejected")
        self.deadline, self.phase = time.monotonic() + TASK_TIMEOUT, "accepting"
        return .05

    def on_accepting(self):
        step = eval_grading_live.accept_step(
            self.record["accept"], end.turn_ended(self.controller), self.controller.state["messages"][self.first_row:],
            time.monotonic(), self.accept_started, lambda: receipt_since(self.controller, self.receipts), self.deadline)
        if step == "stop":   # Still working at the deadline: stop the turn.
            end.stop(self, "accept_timeout")
            self.record["accept"]["timed_out"] = True
            return self.grade(note="the accepted preview did not commit in time")
        receipt = (self.record["accept"].get("receipt") or {}).get("status", "none")   # In every note.
        if step == "late_row":   # The turn ended; its row not final by the deadline (accept_step marks it): say so.
            return self.grade(note="%s (commit receipt: %s)" % (eval_grading_live.ACCEPT_ROW_MISSING, receipt))
        if step == "grade" and self.record["accept"].get("timed_out"):   # Seen idle only after the deadline.
            return self.grade(note="the accepted preview was first seen idle late (commit receipt: %s)" % receipt)
        return self.grade() if step == "grade" else .05

    def grade(self, note=""):
        task = self.tasks[self.index]
        scene = self.window.scene
        route = scenario_session.grading_route(task, self.scenario is not None)
        if route == "ungraded":
            # A survey request no closed check can grade: its receipt and approvals are the outcome.
            self.record["host_check"] = {"ungraded": True}
            passed = None
        elif route == "read_only":
            passed = scene_digest(scene) == self.digest
            self.record["host_check"] = {"scene_unchanged": passed}
            if task.get("reply_includes"):
                reply = " ".join(str(m.get("text", "")) for m in self.controller.state["messages"][self.message_index:]
                                 if m.get("role") == "assistant")
                missing = [name for name in task["reply_includes"] if name not in reply]
                self.record["host_check"]["reply_missing"] = missing
                passed = passed and not missing
        elif route == "scenario":
            passed = self.scenario.grade(bpy, scene, task, self.record, self.workspace(), self.window)
        elif route == "bake":
            import eval_bake_tasks
            passed, self.record["host_check"] = eval_bake_tasks.grade(bpy, self.controller)
            self.record["send_to_jobs_done_ms"] = round((time.monotonic() - self.sent) * 1000, 3)
        elif route == "plan":
            import eval_planning_tasks
            from angelo_agent import planning_controls
            passed, self.record["host_check"] = eval_planning_tasks.grade_task(
                task, self.controller.state["messages"][self.message_index:],
                planning_controls.is_planning(self.controller), scene_digest(scene) == self.digest)
        elif route == "discovery":
            import eval_discovery_tasks
            passed, self.record["host_check"] = eval_discovery_tasks.grade(
                task, self.controller.state["messages"][self.message_index:], scene_digest(scene) != self.digest)
        elif route in HOST_GRADED:
            passed, checks = importlib.import_module(HOST_GRADED[route]).grade(bpy, task["id"])
            self.record["host_check"] = {"success": passed, "checks": checks}
        elif route == "attachment":
            import eval_attachment_tasks
            rows = self.controller.state["messages"][self.message_index:]
            passed, checks = eval_attachment_tasks.grade(bpy, task["id"], rows)
            self.record["host_check"] = {"success": passed, "checks": checks, "diagnostics": eval_attachment_tasks.diagnostics(rows)}
        else:   # The task's closed checks over the scene (eval_closed_checks).
            passed, self.record["host_check"] = closed_checks(scene, task)
        if task.get("kind") == "preview":   # Each accept's outcome, the person's continuation included (grading).
            self.record.update(eval_grading_live.preview_evidence(   # accepts, live changes, the Accept's call id
                self.controller.state["messages"][self.first_row:], task, self.record.get("accept")))
        passed = self.grading.after(bpy, scene, task, self.record, passed,
                                    self.controller.state["messages"][self.message_index:])
        self.record["host_check_passed"] = passed
        status = "completed" if (self.record.get("receipt") or {}).get("status") == "completed" else "failed"
        if self.record.get("invalid") in (limits.INVALID, limits.REFUSED):  # Grade kept; invalid, never a failure.
            self.record.update(grade=eval_grading_live.grading.state(dict(self.record, status=status), task),
                               graded_status=status)
            return self.complete("invalid", reason=self.report["aborted"])
        return self.complete(status, reason=note)

    def workspace(self):
        """The chat's file workspace, where a background job publishes its output."""
        files = getattr(self.controller, "files", None)
        return str(files.root) if files is not None else None

    def complete(self, status, reason=""):
        if self.scenario is not None:
            self.scenario.stopped(bpy, self.window.scene, self.tasks[self.index], self.record, self.workspace(),
                                  self.window)
        environment = self.record.get("environment")
        if environment is not None:
            playing = bool(self.window.screen.is_animation_playing)
            environment.update(frame_after=self.window.scene.frame_current, playback=playing)
            environment["external_input_suspected"] = playing or environment["frame_after"] != environment["frame_before"]
            if environment["external_input_suspected"]:
                print("ANGELO_LIVE_EVAL_ENVIRONMENT", json.dumps({"trial": TRIAL, "task": self.record["task"],
                                                                  **environment}), flush=True)
        self.record.update(status=status, **({"reason": reason} if reason else {}))
        end.settle(self, status, OUT)
        self.record.update(eval_parallel.totals(summarize_receipt(self.record.get("receipt")), self.record), **task_extras(self))
        self.report["tasks"].append(self.record)
        self.grading.complete(bpy, self.window.scene, self.tasks[self.index], self.record)
        self.write()
        print("ANGELO_LIVE_EVAL_TASK", json.dumps({k: self.record.get(k) for k in
              ("trial", "task", "status", "grade", "host_check_passed", "total_ms", "runtime_start")}), flush=True)
        self.index = len(self.tasks) if status == "invalid" or self.record.get("invalid") else self.index + 1  # Limit.
        self.phase = "send"
        if (self.record.get("kind") == "plan" and self.record.get("host_check_passed") is False
                and status != "invalid" and eval_diagnostics.asks_why(self)):
            import eval_ask_why   # Each planning task has its own chat: ask about a miss there, at once.
            return eval_ask_why.ask_for_task(self, bpy, self.record)
        return .1

    def finish(self):
        end.unfinished(self, OUT)   # Finished with a task in flight (a harness exception, an abort).
        self.write()
        print("ANGELO_LIVE_EVAL_TRIAL_DONE", json.dumps({"trial": TRIAL, "success": self.report["success"],
                                                         "grading": self.report["grading"]}), flush=True)
        bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender() and None, first_interval=.5)
        return None


trial = Trial()
bpy.app.timers.register(trial.tick, first_interval=1., persistent=True)   # A load (an asset opened) keeps it.
