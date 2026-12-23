# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker Blender's main loop: Angelo's requests, one at a time, on Blender's main thread.

``Angelo --background`` runs no window-manager event loop, so ``bpy.app.timers`` never fire: ``run`` is the loop.
A reader thread only parses frames into ``inbox``; every request is handled here, on the main thread, against the
worker's own document through the same ``BlenderExecutor`` the window uses, bound to the background window record
(``worker_main``), as the headless MCP child does.

Each chat Angelo forwards gets a **shadow controller** here (a ``Controller`` in the worker's private state folder,
registered as the window registers its chats, so the window's approve and commit operators find it). It is set to
Ask, so nothing runs on its own. An edit Angelo approved runs through it exactly as an approved call runs in the
window: admission, the call's own precondition, staging, the native commit with its Undo step (or the Undo operator
of a direct edit). Before approving it, the host compares the shadow's binding with the one Angelo approved and
refuses the edit, with nothing run, when they differ. After the edit the part file is saved, so stopping a worker
never loses committed work. A script runs only as approved, never saving another file as the part (``worker_script``).

With ``ANGELO_WORKER_CHAT_HOST`` on (design A′, the default) the worker hosts the chat itself instead (``chats``,
``worker_chat_host``): ``chat.*`` requests go there, ``run`` pumps its chats between requests, and the shadow's
requests are refused. With it ``0`` everything above is unchanged.
"""

from collections import OrderedDict
import json
import os
import queue
import threading
import time
import uuid

from . import grant_guard  # noqa: E402  (only the person grants: grant_guard)
from . import owned_paths, part_leases, private_roots
from . import qa_environment  # The QA switches as this worker started (its probe child gets only those).
from . import worker_host_vet as _host_vet
from . import worker_refusals as refusals, worker_script, worker_values as values
from .stale_binding import same as same_binding
from .worker_host_vet import shadow_class

EDIT_SECONDS = 240.0     # An approved edit's staging and commit; Angelo waits longer (remote_executor.EDIT_SECONDS).
TURNS_KEPT = 8
SHADOW_OPS = frozenset({"precondition", "precondition_change", "rebind_program", "execute", "recipe_program",
                        "host_program", "prepare_turn"})
STALE_APPROVAL = ("The worker's scene changed after this edit was approved, so its binding is not the approved one; "
                  "nothing ran, and a fresh observation shows the scene as it is now.")
EDIT_TIMED_OUT = "The worker did not finish this edit within {seconds:.0f} s; the scene may hold part of it."


class WorkerHost:
    def __init__(self, ui, bpy, endpoint, part):
        self.ui, self.bpy, self.endpoint, self.part = ui, bpy, endpoint, str(part)
        self.inbox = queue.Queue()
        self.shadows, self.tables, self.turns = {}, {}, {}
        self._deferred_credits = OrderedDict()
        self._deferred_credit_bytes = 0
        self._last_saved_identity = None
        self._shadow_type = shadow_class(ui)
        self.ended = False
        self.revision = 0   # Saves of the part so far: Angelo's live view reloads when it moves (live_layout).
        self.chats = None   # The worker's own chats (worker_chat_host.WorkerChatHost) when it hosts them.
        self._preview_state = {}

    # Transport -----------------------------------------------------------------------------------------------------

    def start_reader(self):
        threading.Thread(target=self._read, daemon=True, name="AngeloWorkerInbox").start()

    def _read(self):
        from . import external_cli_protocol as protocol
        from .headless_pipe import PipeClosed
        try:
            while True:
                frame = self.endpoint.receive()
                if self.chats is not None and "rseq" in frame:   # A reverse request answered (runtime_relay).
                    self.chats.reverse(frame)
                    continue
                seq, request = frame.get("seq"), frame.get("request")
                if type(seq) is not int or seq < 1 or not isinstance(request, dict):
                    raise protocol.FrameError("Expected {seq, request}")
                if not part_leases.answers(self, seq, request):   # Angelo's read of the part: answered here (C10).
                    # A hosted chat's Stop and consent are marked on arrival; the reader never waits on a lock
                    # another thread holds, nor on the connection's writer (worker_chat_arrival, part_leases).
                    if self.chats is None or not self.chats.arrivals.arrived(seq, request):
                        self.inbox.put((seq, request))
        except (PipeClosed, protocol.FrameError, OSError, ValueError):
            pass
        finally:
            self.inbox.put(None)

    def run(self):
        """Main thread until Angelo closes the connection."""
        from . import external_cli_protocol as protocol
        while not self.ended:
            item = self.inbox.get() if self.chats is None else self.chats.next_request()
            if item is None:
                break
            seq, request = item
            started = time.perf_counter()
            try:
                response = self.handle(request)
            except Exception as error:  # noqa: BLE001 - every request is answered; the error is the answer.
                response = {"error": values.encode_error(error)}
            finally:
                if self.chats is not None:
                    self.chats.arrivals.handled(seq)   # A Stop's or queued consent's barrier ends once it ran.
            if self.chats is not None and self.chats.defer(seq, response):
                continue   # A merge hold: answered once it holds (worker_chat_host).
            response["document"] = list(self.ui.document_key())
            response["worker_ms"] = round((time.perf_counter() - started) * 1000, 3)   # Its own time, for the cost.
            try:
                self.endpoint.send({"seq": seq, "response": response})
            except protocol.FrameError as error:
                self.endpoint.send({"seq": seq, "response": {"error": values.encode_error(RuntimeError(
                    "The worker's answer was larger than the connection allows (%s); nothing was cut" % error)),
                    "document": list(self.ui.document_key())}})
            except OSError:
                break

    # Chats ---------------------------------------------------------------------------------------------------------

    def hosted_sessions(self):
        """The chats this worker hosts (design A′), open until Angelo closes them; none with the switch off."""
        return list(self.chats.chats) if self.chats is not None else []

    def shadow(self, session):
        if not isinstance(session, str) or not session:
            session = str(uuid.uuid4())
        if self.chats is not None and self.chats.hosted(session) is not None:
            return self.chats.hosted(session)   # Its thumbnails use the hosted chat's own references.
        shadow = self.shadows.get(session)
        if shadow is None:
            shadow = self._shadow_type(self.ui.state_directory(), session_id=session)
            shadow.set_document(self.ui.document_key())
            shadow.checkpoint_factory = None   # Angelo takes the request snapshot first (op "checkpoint").
            shadow.state["options"] = dict(shadow.state.get("options") or {}, approval="ASK")
            self.shadows[session] = self.ui._controllers[session] = shadow
        return shadow

    def executor(self, shadow):
        from .blender_tools import BlenderExecutor
        executor = BlenderExecutor(self.ui.main_window())
        executor.studio_context = shadow
        return executor

    def bind_identifiers(self, shadow, request):
        """The chat's observed handles (``remote_executor._identifiers``); False when this worker lacks them."""
        return _host_vet.bind_identifiers(self, shadow, request)

    # Requests ------------------------------------------------------------------------------------------------------

    def handle(self, request):
        op = request.get("op")
        if op == "hello":
            return {"value": True}
        if op == "playback_running":
            from . import native_programs
            return {"value": bool(native_programs.playback_running(self.ui.main_window()))}
        if op == "commit_turn":
            turn = self.turns.pop(request.get("token"), None)
            if turn is not None:
                turn.commit()
            return {"value": turn is not None}
        if op == "credit_read":
            return _host_vet.credit_reads(self, request)
        if op == "save":
            if request.get("if_dirty") and not self.bpy.data.is_dirty:
                return {"value": None}   # Nothing unsaved: the part file is the document (a done worker stops).
            saved = self.save()
            return {"value": saved, "saved_identity": self._last_saved_identity,
                    "layout": self.layout(), "revision": self.revision}
        if op == "layout":
            return {"layout": self.layout()}
        if op == "preview_export":
            import base64
            from pathlib import Path
            from . import headless_preview
            state_dir = Path(self.ui.state_directory())
            out_glb = state_dir / "_headless_preview" / "scene.glb"
            res = headless_preview.export_headless_preview(
                self.bpy,
                out_glb,
                include_look=bool(request.get("include_look", True)),
                force=bool(request.get("force", False)),
                previous_state=self._preview_state,
            )
            if out_glb.is_file() and (res.get("changed") or request.get("force")):
                # Stay safely inside the 8 MiB worker response frame ceiling; larger previews
                # are loaded directly from ``glb_path`` by LocalHeadlessPreview.publish_from_result.
                if out_glb.stat().st_size <= 4 * 1024 * 1024:
                    from . import shared_replace
                    res["glb_b64"] = base64.b64encode(shared_replace.read_bytes(out_glb)).decode("ascii")
            return {"preview": res}
        if op == "export_file":
            from . import worker_export
            return {"export": worker_export.handle_worker_export(self, request)}
        if op == "import_file":
            from . import worker_import
            return {"import": worker_import.handle_worker_import(self, request)}
        if op == "vet_source":
            return self.vet_source(
                check_relative=bool(request.get("check_relative")),
                source_dir=request.get("source_dir"),
                state_directory=request.get("state_directory"),
                reject_linked_libraries=bool(request.get("reject_linked_libraries")),
                private_roots=request.get("private_roots"),
                private_families=request.get("private_families"),
            )
        if op == "switch_part":   # Another part for this warm worker (worker_switch).
            from .worker_switch import switch_part
            return switch_part(self, request.get("part"))
        if self.chats is not None:
            if str(op).startswith("chat."):
                return self.chats.handle(request)
            if op in SHADOW_OPS:   # The chat runs here: no lead-side controller asks a shadow (worker_chat_host).
                raise _refused("This worker hosts its chat; %s is not asked of it" % op)
        shadow = self.shadow(request.get("session"))
        executor = self.executor(shadow)
        reads, edits = refusals.worker_tools()
        name = request.get("name")
        if op in ("precondition", "precondition_change", "rebind_program", "execute"):
            # Angelo refuses these first (``worker_refusals``, the hosted path's set too); never run one anyway.
            refusals.admit(name, request.get("arguments"), refusals.in_worker)
            if name in edits and op != "precondition_change" and not self.bind_identifiers(shadow, request):
                return {"resend_identifiers": True}
        if op == "precondition":
            return {"value": values.encode(executor.precondition(request["name"], request["arguments"]))}
        if op == "precondition_change":
            change = executor.precondition_change(request["name"], values.decode(request.get("before")),
                                                  values.decode(request.get("after")))
            return {"value": values.encode(change)}
        if op == "rebind_program":
            outcome = executor.rebind_program(request["name"], request["arguments"], values.decode(request["approved"]))
            return {"value": values.encode(outcome)}
        if op == "recipe_program":
            return {"value": executor.recipe_program(request["arguments"])}
        if op == "host_program":
            used = []
            program = executor.host_program(request["arguments"], used)
            return {"value": program, "used": json.loads(json.dumps(used))}
        if op == "execute":
            if name in edits:
                return self.edit(shadow, executor, request)
            return _host_vet.execute_read(self, shadow, executor, request)
        if op == "prepare_turn":
            from . import turn_context
            turn = turn_context.prepare(self.ui.main_window(), shadow.state["id"], message=request.get("message", ""))
            token = uuid.uuid4().hex
            self.turns[token] = turn
            while len(self.turns) > TURNS_KEPT:
                self.turns.pop(next(iter(self.turns)))
            return {"token": token, "observation": turn.observation, "recovery_evidence": turn.recovery_evidence,
                    "stats": turn.stats}
        if op == "checkpoint":
            return {"record": self.checkpoint(request)}
        if op == "thumbnail":
            return self.thumbnail(shadow, executor, request)
        raise ValueError("Unknown worker request")

    def edit(self, shadow, executor, request):
        """One edit Angelo approved, run whole through the shadow controller (module docstring)."""
        arguments = request.get("arguments")
        refusals.admit(request.get("name"), arguments, refusals.in_worker)   # Angelo refuses it before its card first.
        script, serial = request.get("name") == worker_script.SCRIPT, worker_script.serial(self.ui)
        approved = values.decode(request.get("approved"))
        # Only direct external sessions keep persistent shadow holds across edits; lane-routed
        # chats (ANGELO_WORKER_CHAT_HOST=0) own turn-scoped recovery on the lead controller.
        if request.get("direct"):
            open_edit = getattr(shadow, "open_worker_edit", shadow.open_external_read)
            close_edit = getattr(shadow, "close_worker_edit", shadow.close_external_read)
        else:
            open_edit = shadow.open_external_read
            close_edit = shadow.close_external_read
        fence = open_edit()
        call_id = "worker/" + uuid.uuid4().hex
        key = shadow.state["id"] + "/" + call_id
        answers, approved_once = [], False
        bpy, ui = self.bpy, self.ui
        from .controller import pump_controller_tools

        def apply_mutation(target, call):
            with bpy.context.temp_override(window=ui.main_window()):
                grant_guard.automatic(bpy.ops.angelo).approve('EXEC_DEFAULT', True, call_id=call.id, session_id=target.state["id"])

        def commit_mutation(target, call):
            with bpy.context.temp_override(window=ui.main_window()):
                return bpy.ops.angelo.commit_native_job('EXEC_DEFAULT', True, call_id=call.id,
                                                         session_id=target.state["id"])
        try:
            shadow.request_tool(call_id, request["name"], request["arguments"], answers.append)
            deadline = time.monotonic() + EDIT_SECONDS
            while not answers and time.monotonic() < deadline:
                shadow.pump_events()
                pump_controller_tools([shadow], 0, executor, ui.document_key(), apply_mutation,
                                      commit_mutation=commit_mutation, raise_failures=True)   # Its answer: the error.
                call = shadow.pending.get(key)
                if (call is not None and call.approval and not approved_once and not call.executing
                        and not call.authorized and not call.recovery_review):
                    if not same_binding(call.precondition, approved):   # A NaN equals a NaN in its place.
                        shadow.finish_tool(call, {"error_code": "STALE_REVISION", "error": STALE_APPROVAL,
                                                  "scene_changed": False})
                    elif script and not worker_script.approved(call, request):
                        shadow.finish_tool(call, dict(worker_script.NOT_APPROVED))
                    else:
                        approved_once = True
                        if script:   # Approved in Angelo as this exact text: the shadow's exact-code review,
                            from . import grant_authority   # recorded in C in this worker's automatic scope.
                            grant_authority.automatic(shadow.review_script, call)
                        apply_mutation(shadow, call)
                elif not shadow.has_dispatchable_tools and not answers:
                    time.sleep(0.001)
            if not answers:
                call = shadow.pending.get(key)
                if call is not None and not (call.executing or call.committing):
                    shadow.finish_tool(call, {"error_code": "EXPIRED", "scene_changed": False,
                                              "error": EDIT_TIMED_OUT.format(seconds=EDIT_SECONDS)})
            result = answers[0] if answers else {"error_code": "UNKNOWN", "partial_changes_possible": True,
                                                 "error": EDIT_TIMED_OUT.format(seconds=EDIT_SECONDS)}
        finally:
            close_edit(fence)
        captured = shadow.__dict__.get("captures", {}).pop(key, None)
        result, reloaded = worker_script.after(self, result, serial) if script else (result, None)
        if reloaded is not None:   # Another file's data is never saved as the part.
            return reloaded
        saved = self.save() if self.bpy.data.is_dirty or script and not worker_script.on_part(self) else None
        return {"result": result, "captured": values.encode_capture(captured), "saved": saved,
                "saved_identity": self._last_saved_identity if saved else None,
                "layout": self.layout() if saved else None, "revision": self.revision if saved else None}

    def save(self):
        """The part file as it is now (no ``.blend1``, paths as they are); its path.

        Captures Blender's descriptor-backed ``document_file_identity.written()`` witness inside
        ``save_post`` (never a racy post-save ``lstat`` of the path) so staged cleanup only ever
        deletes the exact file Blender wrote.
        """
        from . import document_file_identity
        bpy = self.bpy
        paths = bpy.context.preferences.filepaths
        backups = paths.save_version
        captured = []

        def _capture_written(*_args):
            info = document_file_identity.written(self.part)
            if info is not None and getattr(info, "st_ino", 0):
                captured[:] = [int(info.st_dev), int(info.st_ino)]

        save_post = getattr(getattr(getattr(bpy, "app", None), "handlers", None), "save_post", None)
        if save_post is not None:
            save_post.append(_capture_written)
        try:
            paths.save_version = 0
            with part_leases.leases_of(self).saving(self.part), bpy.context.temp_override(window=self.ui.main_window()):
                owned_paths.require_writable(self.part)
                result = bpy.ops.wm.save_as_mainfile(filepath=self.part, check_existing=False, relative_remap=False)
        finally:
            if save_post is not None:
                try:
                    save_post.remove(_capture_written)
                except ValueError:
                    pass
            paths.save_version = backups
        if "FINISHED" not in result:
            raise RuntimeError("The worker could not save its part file")
        self._last_saved_identity = captured if len(captured) == 2 else None
        self.revision += 1
        return self.part

    def layout(self):
        """What the saved part shows at its top level, for Angelo's live view (``live_layout``)."""
        return _host_vet.layout(self)

    def vet_source(self, *, check_relative=False, source_dir=None, state_directory=None,
                   reject_linked_libraries=False, private_roots=None, private_families=None):
        """Inspect the open document for scripted drivers, auto-run texts and unsafe external paths."""
        return _host_vet.vet_source(
            self, check_relative=check_relative, source_dir=source_dir, state_directory=state_directory,
            reject_linked_libraries=reject_linked_libraries, private_roots=private_roots,
            private_families=private_families,
        )

    def thumbnail(self, shadow, executor, request):
        """A picture of the part as it is now, for Angelo's session rail."""
        return _host_vet.thumbnail(self, shadow, executor, request)

    def gpu(self, request):
        """This worker draws offscreen, or the call fails with why (the worker and its chat go on): learnt once per
        worker, or from Angelo's verdict for an earlier worker on this machine and binary (break-it L4-1)."""
        known = request.get("gpu_verdict")
        if "gpu_verdict" not in self.__dict__ and isinstance(known, list) and len(known) == 2 and type(known[0]) is bool:
            self.gpu_verdict = (known[0], str(known[1]))
        if not self.__dict__.get("gpu_ready"):
            if "gpu_verdict" not in self.__dict__:   # A failed probe is never run again.
                probe_started = time.perf_counter()
                self.gpu_verdict = offscreen_draw_usable(self.bpy)
                self.probe_ms = self.last_probe_ms = round((time.perf_counter() - probe_started) * 1000, 3)
            usable, why = self.gpu_verdict
            if not usable:
                error = _refused(NO_GPU.format(why=why))
                error.details = {"gpu_verdict": [False, why]}   # Angelo keeps it: no later worker probes again.
                raise error
            import gpu
            gpu.init()   # Views draw offscreen through the background window's 3D Viewport (headless_main does too).
            self.gpu_ready = True

    def checkpoint(self, request):
        """A request snapshot of this document into Angelo's store for the chat (``remote_executor``)."""
        return _host_vet.checkpoint(self, request)


NO_GPU = ("This machine cannot draw offscreen pictures in a background Blender ({why}), so this worker draws none; "
          "nothing ran, and the worker goes on.")
PROBE_SECONDS = 60.0
# One offscreen draw exactly as a picture is drawn (``angelo_view`` on the background window), in a child Blender of
# its own: a draw that crashes the GPU driver, or has no GPU to use, ends that child, never the worker.
PROBE = r"""
import os, sys
sys.path.insert(0, sys.argv[-1])
if os.environ.get("ANGELO_QA_GPU_PROBE_CRASH") == "1":
    # QA: a draw that kills the process, as on a machine whose driver crashes. A kill, never abort(): on macOS an abort
    # shows "quit unexpectedly", a system dialog that stops every later windowed or timed run on the machine (Mac 1,
    # 2026-10-24/25). SIGTERM where SIGKILL does not exist: on Windows os.kill ends the process (TerminateProcess).
    import signal
    os.kill(os.getpid(), signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)
import gpu, shutil, uuid
gpu.init()
from angelo_agent import live_windows, private_roots
from angelo_agent.blender_tools import BlenderExecutor
from angelo_agent.references import ReferenceStore
import bpy
executor = BlenderExecutor(live_windows.first(bpy.context.window_manager))
folder = private_roots.mkdtemp("angelo-observations-")
executor.observation_store = ReferenceStore(folder, str(uuid.uuid4()))
for shading in ("SOLID", "MATERIAL"):   # Every shading and the largest size a picture may be drawn at.
    executor.execute("angelo_view", {"views": ["ISO"], "shading": shading, "resolution": 1024})
shutil.rmtree(folder, ignore_errors=True)
print("ANGELO-OFFSCREEN-OK")
"""


def offscreen_draw_usable(bpy, run=None):
    """(usable, why): whether a picture can be drawn in this process, learnt once from a child Blender that draws one.

    The draw itself cannot be guarded in process: with no GPU (a Windows machine without a display adapter) the
    first one ended the worker. So the first picture a worker is asked for is drawn by a short-lived child first,
    with this worker's own environment; only when that child drew it does the worker draw. ``run`` stands in for
    ``child_process.run`` in tests."""
    from pathlib import Path
    command = [bpy.app.binary_path, "--background", "--factory-startup", "--disable-autoexec",
               "--offline-mode", "--python-exit-code", "1", "--python-expr", PROBE, "--",
               str(Path(__file__).resolve().parents[1])]
    try:
        if run is None and os.name != "nt":
            owned_paths.require_runnable(command[0])
            done = _run_group(command, PROBE_SECONDS)
        else:   # Windows: a Job Object ends the probe's whole tree (child_process).
            from .child_process import run as job_run
            done = (run or job_run)(command, capture_output=True, text=True, timeout=PROBE_SECONDS,
                                    env=_probe_environment(command[0]))
    except Exception as error:  # noqa: BLE001 - the probe's own failure is a reason, never the worker's.
        return False, "the probe did not run: %s" % type(error).__name__
    if done.returncode == 0 and "ANGELO-OFFSCREEN-OK" in (done.stdout or ""):
        return True, ""
    return False, "a test draw ended with exit status %s" % done.returncode


def _probe_environment(binary):
    """The probe child's environment: this worker's, with the QA switches only as the worker started with them
    (qa_environment): a switch a script set in os.environ since (a refused GPU context, a probe crash) never reaches
    the probe, so it cannot decide OFFSCREEN_VERDICTS for the worker (the review of the GPU gate, 7d33e8b7f6a)."""
    from . import app_launch
    environment = {name: value for name, value in os.environ.items() if not name.startswith("ANGELO_QA_")}
    environment.update((name, value) for name, value in qa_environment.STARTED if name.startswith("ANGELO_QA_"))
    return app_launch.child_environment(environment, binary)   # Linux: the package's lib and the launcher's preload.


def _run_group(command, timeout):
    """macOS and Linux: the probe in a process group of its own, all of which a timeout ends (break-it L4-4)."""
    import signal
    import subprocess
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                               text=True, encoding="utf-8", errors="replace", env=_probe_environment(command[0]),
                               start_new_session=True)
    try:
        stdout, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise
    return subprocess.CompletedProcess(command, process.returncode, stdout, "")


def _refused(message):
    """A refusal before any edit started here: nothing ran (``worker_values`` carries the certainty to Angelo)."""
    from .refusal_codes import RefusalError
    error = RefusalError(message, code="UNSUPPORTED")
    error.partial_changes_possible = False
    return error
