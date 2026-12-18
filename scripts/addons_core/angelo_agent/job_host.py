# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The job tools on the agent's executor, and the scene guard while a job runs.

``precondition`` admits a request before the person sees its approval (the same
admission ``execute`` repeats), so an approval never offers what will be refused.
``execute`` hands an approved request to the shared ``JobManager`` and returns at
once with the job's ID. Only explicitly classified preconditions prove that a
refusal changed nothing and may be corrected inside the turn
(``claude_outcomes.correctable_failure``). Unclassified startup failures retain
uncertainty about scene effects and recovery. ``guard`` is called by
``BlenderExecutor`` before every
other tool: while a job runs, a tool that would change scene data is refused,
and while a job locks Blender's interface (physics and simulation bakes,
USD/Alembic exports, a render with Lock Interface) only tools that read no
scene data run, because the job's thread drives the scene's own depsgraph.
"""

import json
import os

from . import job_failure_reports as failure_reports
from .job_spec import JOB_NAMES, LOCKING, JobRequestError, validate_job
from .refusal_codes import error_result, refusal_code
from .ui_text import n_

LOCKED_TURN = n_("Angelo is locked while job {job} runs. Send your message when it ends, or cancel it from its card.")
# The start receipt's ``workspace``: which folder ``output`` is relative to, said without a local path. It is the
# file tools' workspace, whose root the context names once (context_ledger.TurnBlocks.workspace).
WORKSPACE_PROJECT = "the file tools' workspace: the folder the open .blend file is saved in"
WORKSPACE_DEFAULT_PROJECT = "the file tools' workspace: your default project folder from Preferences"
WORKSPACE_OVERRIDE = "the file tools' workspace: this project's custom save folder"
WORKSPACE_CHAT = ("the file tools' workspace: Angelo's own folder for this chat, because the .blend file is not saved "
                  "yet (the job's card has an Open button for the result)")

# Tools that touch no Blender data: allowed even while the interface is locked.
SCENE_FREE = frozenset({"angelo_agent_capabilities", "angelo_blender_api", "angelo_agent_metrics"})
# Not read-only, yet never write scene data: allowed beside a running job.
SAFE_BESIDE_JOB = frozenset({"angelo_set_workspace_mode", "angelo_studio_generate", "angelo_studio_enhance",
                             "angelo_studio_create_folder", "angelo_studio_move_asset", "angelo_studio_stop",
                             "angelo_studio_export"})


class JobBusyError(RuntimeError):
    """A tool refused because a background job is using the scene; nothing ran."""
    partial_changes_possible = False
    refusal_code = "WRITER_BUSY"


def _manager():
    from .job_manager import shared
    return shared()


def busy_message(record, locked):
    progress = round(100 * float(record.get("progress") or 0))
    if locked:
        return ("Job %s (%s, %d%%) has locked Blender while it runs, so scene tools wait until it ends. "
                "Tell the person, or cancel it with angelo_job_cancel." % (record["id"], record["kind"], progress))
    return ("Job %s (%s, %d%%) is running, so scene changes wait until it ends. "
            "Tell the person, or cancel it with angelo_job_cancel." % (record["id"], record["kind"], progress))


def guard(name, arguments=None):
    """Raise JobBusyError if ``name`` may not run beside the active job."""
    manager = _manager()
    record = manager.active() if manager is not None else None
    if record is None or name in JOB_NAMES:
        return
    if name == "angelo_view" and isinstance(arguments, dict):
        import re
        from .view_spec import JOB, LAST_JOB
        image = arguments.get("image")
        image = image.partition(":")[0] if isinstance(image, str) else image  # A pass after the colon.
        if image == LAST_JOB or isinstance(image, str) and re.fullmatch(JOB, image):
            return  # Only job records are read while waiting; the finished picture repeats the full guard.
    from .tool_specs import READ_ONLY_TOOLS
    locked = manager.locks_interface()
    if name in SCENE_FREE:
        return
    if not locked and (name in READ_ONLY_TOOLS or name in SAFE_BESIDE_JOB):
        return
    raise JobBusyError(busy_message(record, locked))


def refuse_turn_while_locked():
    """A new request needs the scene for its observation and snapshot; wait while a job locks it."""
    manager = _manager()
    record = manager.active() if manager is not None else None
    if record is not None and manager.locks_interface():
        # The chat's error row stores the English sentence and shows the template translated (display_text).
        from .display_text import Text
        raise RuntimeError(Text(LOCKED_TURN, job=record["id"]))


def _admit(controller, window, arguments, person=False, *, bake_outputs=None):
    """Validate one start request and build its runner (raises JobRequestError). ``person``: from the person's own
    card, which may use fields no agent is offered (``job_spec.validate_job``)."""
    if controller is None or window is None:
        raise JobRequestError("Bind a conversation and a Blender window before starting a job", code="OWNERSHIP")
    from . import job_runners, native_programs
    staging = getattr(native_programs, "runtime_is_staging", native_programs.has_active_programs)
    if staging():
        raise JobRequestError("A staged change is still in progress; finish or stop it before starting a job", code="WRITER_BUSY")
    request = validate_job("angelo_job_start", arguments, person=person)
    if request.get("output"):
        from . import project_folder
        project_folder.require_available_workspace(controller)
    target, resolved = None, {}
    if request["kind"] == "BAKE_MAPS" and bake_outputs is not None:
        resolved["approved_outputs"] = bake_outputs
    from .scene_queries import resolve_object, SceneQueryError
    try:
        if "target" in request:
            target = resolve_object(window, request["target"])
        if "targets" in request:
            resolved["targets"] = [resolve_object(window, handle) for handle in request["targets"]]
        if "sources" in request:
            resolved["sources"] = [resolve_object(window, handle) for handle in request["sources"]]
        if "cage" in request:
            resolved["cage"] = resolve_object(window, request["cage"])
        if "path" in request:   # MOTION: a curve the hips follow.
            resolved["path"] = resolve_object(window, request["path"])
        if "reach" in request:   # MOTION: the objects arrived at, in segment order.
            resolved["reach"] = [resolve_object(window, entry["to"]) for entry in request["reach"]]
        if "pairs" in request:   # BAKE_MAPS: each target with its own sources (and cage).
            resolved["pairs"] = [(resolve_object(window, pair["target"]),
                                  [resolve_object(window, handle) for handle in pair["sources"]],
                                  resolve_object(window, pair["cage"]) if "cage" in pair else None)
                                 for pair in request["pairs"]]
    except SceneQueryError as error:
        raise JobRequestError(str(error), code=refusal_code(error)) from None
    if "image" in request:
        from .action_world import resolve_image
        try:
            resolved["image"] = resolve_image(request["image"])
        except ValueError as error:  # Expired with its document, or no longer loaded.
            raise JobRequestError("image: " + str(error).split(": ", 1)[-1], code=refusal_code(error)) from None
    runner = job_runners.build(window, request, controller.files, target, resolved)
    output = getattr(runner, "output", None)
    # A job never moves, renames or replaces a file: a taken name is no refusal, the job writes under the next free
    # name, and never under the taken one, even if it is freed before the job ends. Its set's names beside it count.
    runner.skip_requested = output is not None and any(
        os.path.lexists(path) for path in [output, *(output.parent / name for name in getattr(runner, "beside", ()))])
    if runner.skip_requested:
        name = getattr(runner, "output_name", None) or request["output"]
        if output_location(controller, name, next_identity(), getattr(runner, "publishes", "folder"), True)["writes"] \
                is None:   # Every name it could take is taken: said now, not after the job ran.
            raise JobRequestError("output %s and every name tried after it are taken; choose another name" % name,
                                  code="VALIDATION")
    return request, runner


class Precondition(tuple):
    """Compare the scene, request (with any private bake binding), and admission facts. ``shown`` holds extra
    display facts such as the fallback folder for a taken name, which may change at dispatch."""
    shown = None

    @property
    def bake_outputs(self):
        bound_request = self[1]
        return bound_request[1] if isinstance(bound_request, tuple) else None


def output_location(controller, output, identity, publishes, skip_requested=False):
    """Where a started job's ``output`` lands, in words the agent can pass on, with no local path.

    ``output`` is relative to the chat's file workspace: the saved .blend's folder,
    or Angelo's own folder for the chat while the .blend is unsaved
    (``ui.prepare_controller``). ``writes`` is the name it writes under: ``output``,
    or the next free name when ``output`` is taken (``skip_requested``, or anything
    there now); ``if_taken`` is the one after it, should that be taken too as the
    job ends (``job_output_names``). Recorded runs show the agent otherwise tells
    the person it does not know where the file is or whether its name is final.
    """
    from pathlib import Path, PurePosixPath
    from .job_output_names import free_names
    files = getattr(controller, "files", None)
    root, own = getattr(files, "root", None), getattr(controller, "workspace", None)
    folder = Path(root, *PurePosixPath(output).parent.parts) if root is not None else None
    requested = PurePosixPath(output).name

    def taken(entry):
        return entry == requested and skip_requested or folder is not None and os.path.lexists(folder / entry)
    writes, if_taken = free_names(output, identity, publishes, taken)
    location = {"writes": writes, "if_taken": if_taken}
    if root is not None:
        res = getattr(controller, "project_folder_resolution", None)
        src = getattr(res, "source", None) if res is not None and getattr(res, "available", True) else None
        if src == "override":
            location["workspace"] = WORKSPACE_OVERRIDE
        elif src == "default_project":
            location["workspace"] = WORKSPACE_DEFAULT_PROJECT
        else:
            location["workspace"] = (WORKSPACE_CHAT if own is not None and Path(root) == Path(own) else WORKSPACE_PROJECT)
    return location


def _check_duplicate_render(controller, window, request, runner, facts, manager):
    from . import project_folder
    root = getattr(getattr(controller, "files", None), "root", None)
    scene = getattr(window, "scene", None)
    scene_name = getattr(runner, "scene_name", None) or getattr(scene, "name", "")
    blend_path = getattr(runner, "blend_path", "") or ""
    scene_fp = project_folder.scene_render_fingerprint(
        scene, blend_path=blend_path, still=(request.get("kind") == "RENDER_STILL"),
    )
    sig = project_folder.render_signature(
        request, facts or {}, root, blend_path=blend_path, scene_name=scene_name, scene_fingerprint=scene_fp,
    )
    if not sig:
        return None, None
    records = getattr(getattr(manager, "store", None), "records", None)
    try:
        from . import job_ui
        exists_fn = lambda rec: job_ui.output_path(rec) is not None
        path_fn = lambda rec: job_ui.output_path(rec)
    except Exception:  # noqa: BLE001
        exists_fn = None
        path_fn = None
    existing = project_folder.find_existing_render(records, sig, output_exists=exists_fn, published_path=path_fn)
    if existing is not None and not request.get("force_new"):
        raise project_folder.duplicate_render_error(existing)
    return sig, existing


def next_identity():
    """The ID the next job will have, when nothing reserved one."""
    jobs = _manager()
    return jobs.store.peek() if jobs is not None and hasattr(jobs.store, "peek") else "j?"


_RESERVED = {}   # (chat, request) -> the job ID its approval card names; taken by that job when it is dispatched.


def _reservation(controller, request, take=False):
    """The job ID an approval card reserved for this request, reserving one now (an approval whose output name is
    taken names the path with it, so two pending cards never name the same one); ``take``: the dispatch takes it."""
    key = (controller.state.get("id"), json.dumps(request, sort_keys=True))
    if take:
        return _RESERVED.pop(key, None)
    if key not in _RESERVED:
        jobs = _manager()
        if jobs is None or not hasattr(jobs.store, "allocate"):
            return next_identity()
        while len(_RESERVED) >= 32:   # Cards declined or expired: their IDs are simply never used.
            _RESERVED.pop(next(iter(_RESERVED)))
        _RESERVED[key] = jobs.store.allocate()
    return _RESERVED[key]


def precondition(controller, window, name, arguments):
    if name == "angelo_job_cancel":
        return None
    # The controller hands its executor the pending call's own arguments, before and after approval. Match that
    # object, so even two pending calls with equal JSON cannot borrow each other's binding.
    pending = getattr(controller, "pending", {}).copy() if arguments.get("kind") == "BAKE_MAPS" else {}
    call = next((call for call in pending.values() if call.name == name and call.arguments is arguments), None)
    approved = getattr(getattr(call, "precondition", None), "bake_outputs", None)
    request, runner = _admit(controller, window, arguments, **({"bake_outputs": approved} if approved is not None else {}))
    from . import job_ui, project_folder, render_extensions
    manager = job_ui.manager()
    # Check duplicate renders BEFORE queue busy admission so an identical running render surfaces
    # duplicate_render ("View progress") instead of a generic busy refusal.
    facts = dict(runner.describe(), **render_extensions.facts(runner))
    _sig, existing = _check_duplicate_render(controller, window, request, runner, facts, manager)
    manager.admit(request)  # Never offer an approval the queue would refuse.
    shown, name = {}, getattr(runner, "output_name", None) or request.get("output")
    if existing is not None:
        shown["existing_render"] = existing
    res = getattr(controller, "project_folder_resolution", None)
    if res is not None and getattr(res, "available", True):
        shown["workspace_source"] = res.source
    if node_maps := facts.get("node_maps"):
        shown["node_maps"] = node_maps
        facts["node_maps"] = [{key: value for key, value in row.items() if key != "material"} for row in node_maps]
    if material_ids := facts.get("material_ids"):
        shown["material_ids"] = material_ids
        facts["material_ids"] = sorted(row["material_uid"] for row in material_ids)
    if request["kind"] == "BAKE_MAPS" and (extensions := facts.get("extensions")):
        shown["extensions"] = extensions
        facts["extensions"] = {"fingerprint": extensions["fingerprint"]}
    if getattr(runner, "output", None) is not None:   # The admitted name, as the job writes it.
        shown["requested"] = name
    if getattr(runner, "skip_requested", False):
        identity = _reservation(controller, request)
        shown.update(job=identity, taken=os.path.lexists(runner.output), writes=output_location(
            controller, name, identity, getattr(runner, "publishes", "folder"), True)["writes"])
    full_paths = None
    if name:
        path_facts = dict(facts)
        if getattr(runner, "plan_main_file", None):
            path_facts["plan_main_file"] = runner.plan_main_file
        full_paths = project_folder.render_output_paths(
            getattr(getattr(controller, "files", None), "root", None), name, path_facts,
            kind=request["kind"], request=request, writes=shown.get("writes") or name)
        if full_paths:
            shown["full_paths"] = full_paths
    checks = list(getattr(controller, "open_self_checks", None) or ())[:8]
    if checks:   # A build whose own checks fail now: the approval states it, as a fact (self_checks).
        facts["open_checks"] = checks
    bound_request = json.dumps(request, sort_keys=True)
    ws_root = getattr(getattr(controller, "files", None), "root", None)
    ws_binding = (
        str(ws_root) if ws_root is not None else "",
        getattr(res, "source", None) if res is not None else None,
        getattr(res, "identity", None) if res is not None else None,
        getattr(runner, "blend_path", "") or "",
        json.dumps(full_paths, sort_keys=True) if full_paths else "",
    ) if name else None
    if request["kind"] == "BAKE_MAPS":
        # Approval details read the facts JSON, while dispatch compares the full tuple.
        bound_request = bound_request, (runner.node_bindings, runner.output_files), ws_binding
    elif ws_binding is not None:
        bound_request = bound_request, None, ws_binding
    result = Precondition((window.scene.session_uid, bound_request, json.dumps(facts, sort_keys=True)))
    result.shown = shown or None
    return result


def execute(controller, window, name, arguments):
    """Start or cancel a job; retain classified refusal or uncertain failure facts."""
    try:
        return _execute(controller, window, name, arguments)
    except JobRequestError as error:  # Only an explicit code can establish an unchanged admission refusal.
        return error_result(error, scene_changed=False)


def _execute(controller, window, name, arguments):
    from . import job_ui
    manager = job_ui.manager()
    if name == "angelo_job_cancel":
        record = manager.cancel(validate_job(name, arguments)["job"], by="agent", session=controller.state["id"])
        return {"job": record["id"], "status": record["status"], "scene_changed": False}
    call = getattr(controller, "executing_call", None)
    approved = getattr(call, "precondition", None)
    outputs = getattr(approved, "bake_outputs", None)
    request, runner = _admit(controller, window, arguments, **({"bake_outputs": outputs} if outputs is not None else {}))
    describe = getattr(runner, "describe", None)
    sig, _existing = _check_duplicate_render(
        controller, window, request, runner, describe() if callable(describe) else {}, manager)
    shown = getattr(approved, "shown", None) or {}
    if shown.get("writes") and getattr(runner, "output", None) is not None:
        runner.skip_requested = True   # A name the approval said is taken is never written, even if freed since.
    reserved = _reservation(controller, request, take=True) if shown.get("job") else None
    record = manager.submit(controller.state["id"], getattr(call, "id", ""), request, runner,
                            **({"identity": reserved} if reserved else {}))
    if sig and isinstance(record.get("detail"), dict):
        record["detail"]["render_signature"] = sig
        getattr(getattr(manager, "store", None), "save", lambda: None)()
    result = {"job": record["id"], "status": record["status"], "kind": request["kind"],
              "note": "Runs in the background. Its progress and result arrive in a later message's jobs block; "
                      "do not sleep or poll. Scene changes are refused until it ends."}
    if request["kind"] == "RENDER_REGION":
        result["note"] += (" It renders into Blender's Render Result: once the jobs block says it is done, angelo_view "
                           "with image RENDER_RESULT shows the whole frame.")
    if request["kind"] in ("RENDER_STILL", "RENDER_ANIMATION"):
        result["note"] += (" To see its picture in this turn, call angelo_view with shading RENDERED and image %s: "
                           "that call waits for the job, within bounds." % record["id"])
        for key in ("device", "device_why", "gpu_available", "estimate_s", "estimate_from"):
            if (record.get("detail") or {}).get(key):   # The device it renders on (render_device); an estimate.
                result[key] = record["detail"][key]
    if record["status"] in ("queued", "starting", "running"):
        result["cancel"] = "angelo_job_cancel with job %s stops it" % record["id"]
    if request["kind"] in ("BAKE_MAPS", "BAKE_TEXTURE") and record["status"] == "running":
        result["scene_changed"] = True
    if record["status"] == "failed":
        # This is the new submission's actual startup receipt, not a replayed
        # history record. Unclassified native/cleanup failures remain uncertain.
        receipt = record["receipt"]
        result = {"job": record["id"], "status": "failed", "error": record["reason"],
                  "error_code": refusal_code(receipt), "note": receipt.get("note", "")}
        if said := failure_reports.for_agent(receipt):   # Why, in Blender's words (job_failure_reports).
            result["reports"] = said
        if (result["error_code"] not in {"UNKNOWN", "INTERNAL_ERROR", "CLEANUP_FAILED", "RECOVERY_REQUIRED"}
                and receipt.get("scene_changed") is False and not receipt.get("partial_changes_possible")):
            result["scene_changed"] = False
        else:
            result["partial_changes_possible"] = True
    elif record["status"] == "queued":
        result["position"] = len(manager.queue)
    if request.get("output"):
        name = getattr(runner, "output_name", None) or request["output"]  # A folder for several files.
        location = output_location(controller, name, record["id"], getattr(runner, "publishes", "folder"),
                                   getattr(runner, "skip_requested", False))
        writes = location.pop("writes") or name
        result["output"] = writes if record["status"] != "failed" else name
        if writes != name and record["status"] != "failed":   # Never a refusal: the result names where it goes.
            result["requested"] = name
            output = runner.output
            if os.path.lexists(output):
                why = "%s already exists and is never overwritten" % name
            elif any(os.path.lexists(output.parent / item) for item in getattr(runner, "beside", ())):
                why = "A name its export writes beside %s is taken and never overwritten" % name
            else:
                why = "%s was taken when this job was approved" % name
            result["note"] += " %s, so this job writes %s." % (why, writes)
            record["detail"]["writes"] = writes   # Named so while it runs (job_store.output_name).
            getattr(getattr(manager, "store", None), "save", lambda: None)()
        if record["status"] == "failed":   # Nothing ran: the name asked for, and its first fallback, as before.
            from .job_output_names import fallback_name
            location["if_taken"] = fallback_name(name, record["id"], getattr(runner, "publishes", "folder"))
        result.update(location)
    if request["kind"] in LOCKING or manager.locks_interface():
        result["note"] += " Blender's interface stays locked while it runs."
    from .job_start_wait import held
    return held(getattr(manager, "store", None), record, result,   # The job as the model reads it (quick: its outcome).
                active=getattr(manager, "active", None))
