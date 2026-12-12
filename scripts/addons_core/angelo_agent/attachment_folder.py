# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A picture or model from a folder the person attached as context, brought into the scene by Angelo (2.2.0;
doc/angelo/agent_chat.rst, "Using an attachment in the scene").

``angelo_context_folder`` reads a granted folder but never tells the model a path, so a picture or a model in it could
be looked at but never brought into the scene. ``angelo_attachment_file {folder?, path}`` reads one such file here, on
the folder's own thread, into the chat's private copies folder (``attachment_file.write_copy``), and the controller
brings it in on the main thread when the result arrives (``attachment_file.bring_in``: a packed image or imported
objects, one Undo step, the copy removed); nothing of the folder's location reaches the model.

* **The folder's own guarantees hold** (``context_folder``): only this chat's grants (``context_folder_host.resolve``:
  the working folder when ``folder`` is left out), read through the folder's ``ReadOnlyFolder`` (anchored at the
  folder, links, junctions and second names refused, hidden, credential, repository and Angelo state names refused,
  no other drive, at most 20 MiB), judged by its read grant in C at the walk, on its own thread (``FolderCopyJob``, as
  a folder read runs). A folder the person removes, a Stop or a document change meanwhile leaves nothing: the grant
  and the stop are asked before the copy is written, after it, and when the result is delivered (round-1 review,
  item 2).
* **Only pictures and models a scene uses** (``SCENE_SUFFIXES``): anything else (a program, a document, a ``.blend``)
  is refused before a byte is read; what the file is, is then judged by its content (``attachment_import.inspect``).
* Never a worker's chat (it has no folders). In an outside app's conversation, only a folder the person explicitly
  attached (and C holds a read grant for) is reachable.

The metadata probe and file read run off the UI thread.
"""

import hashlib
import threading
from dataclasses import dataclass
from pathlib import PurePosixPath

from . import context_folder, context_folder_host as folders, files, guard_work, one_file_feedback, thread_start
from .chat_settings import stored_options
from .tool_deadlines import expired

PICTURES = frozenset({".png", ".jpg", ".jpeg", ".webp"})   # attachment_import.PICTURE_FORMATS.
SCENE_SUFFIXES = PICTURES | frozenset({".glb", ".fbx", ".obj", ".usd", ".usda", ".usdc", ".stl",
                                       ".ply"})   # And models.
NOT_SCENE = ("Only pictures and models are brought in from an attached folder (%s); a .blend never is. Nothing was "
             "brought in." % ", ".join(sorted(SCENE_SUFFIXES)))   # i18n: model-facing


def check(arguments):
    """The checked folder arguments (``attachment_file.validate``): a printable relative path to a picture or model."""
    path = arguments.get("path")
    if not isinstance(path, str) or not path.strip() or len(path) > 1024 or any(ord(c) < 32 for c in path):
        raise ValueError("Name the file with a printable path relative to the attached folder")
    files.relative_path(path)
    suffix = PurePosixPath(path.replace("\\", "/")).suffix.lower()
    if suffix == ".usdz":
        raise one_file_feedback.refuse(ValueError, one_file_feedback.USDZ)
    if suffix not in SCENE_SUFFIXES:
        raise ValueError(NOT_SCENE)
    context_folder.validate_folder(arguments)
    return dict(arguments)


class FolderCopyJob(context_folder.FolderJob):
    """One read on its own thread; its result goes back as ``delegate_finished``, as a folder read's does, holding the
    private copy (``_copy``) the controller brings in."""

    def __init__(self, host, call, workspace, root, granted, *, copy_directory=None, binding=None):
        super().__init__(host, call, workspace, None, granted=granted)
        self.root = root
        self.copy_directory = copy_directory
        self.binding = binding
        self._ready_copy = None

    def start(self):
        item = guard_work.work(self._run)
        self.thread = threading.Thread(target=guard_work.run, args=(item,), daemon=True, name="AngeloFolderCopy")
        if not thread_start.started(self.thread):
            self._complete(problem("INTERNAL_ERROR", "The attached folder file could not be read now"))

    def _complete(self, result, cancelled=False):
        """As a folder read's (``FolderJob._complete``: delivered once, nothing after a stop or a lost grant), deciding
        in one place whether the copy goes out with it: a copy whose result is not delivered is removed."""
        copy = result.get("_copy")
        if not cancelled and not self._holds():   # Removed or replaced while it ran.
            result = removed()
        with self._lock:
            sent = not (self._sent or (self.cancelled.is_set() and not cancelled))
            self._sent = self._sent or sent
            if sent:
                self._ready_copy = result.get("_copy")
        if copy and (not sent or "_copy" not in result):
            self.remove_copy(copy)
        if sent:
            self.host.emit("delegate_finished", {"call_id": self.call.id, "result": result, "_call": self.call})

    def cancel(self, reason="The folder read was cancelled"):
        """Dispose of a ready copy even if its event is held or the controller has stopped pumping."""
        self.cancelled.set()
        with self._lock:
            copy, self._ready_copy = self._ready_copy, None
        if copy:
            self.remove_copy(copy)
        self._complete(problem("UNSUPPORTED", reason), cancelled=True)

    def remove_copy(self, copy):
        from . import attachment_file
        attachment_file.remove_copy(copy, state_directory=self.root.parent.parent)

    def take_copy(self, result, permitted):
        """Check the lease, then the locked delivery decision before transferring ownership."""
        with self._lock:
            if self._ready_copy and self._ready_copy == result.get("_copy") and self._holds() and permitted():
                copy, self._ready_copy = self._ready_copy, None
                return copy
            return None

    def _holds(self):
        """The copy may still be kept: not stopped (Stop, a document change) and the folder's grant still holds."""
        return (not self.cancelled.is_set() and bool(self.granted())
                and (self.binding is None or (not self.call.revoked and not expired(self.host, self.call)
                                              and self.binding.matches(self.call))))

    def _run(self):
        from . import attachment_file
        if not self._holds():
            self._complete(removed())
            return
        relative = self.binding.relative if self.binding is not None else self.call.arguments["path"]
        try:
            if self.workspace is None:
                self.workspace = self.binding.reader(self.host)
                if self.workspace is None or not self._holds():
                    self._complete(removed())
                    return
            data = self.workspace.read_file(relative)
        except files.policy_deny_read.Denied:
            self._complete(problem("READ_ONLY", files.policy_deny_read.TOOL_DENIED))
            return
        except (OSError, ValueError):
            self._complete(problem("VALIDATION", UNAVAILABLE))
            return
        except Exception:
            self._complete(problem("INTERNAL_ERROR", "The attached folder file could not be read now"))
            return
        try:
            if not self._holds():
                raise attachment_file.Lost()
            if self.root is None:
                self.root = attachment_file._copies_folder(self.copy_directory, self.call.chat_id)
            name = relative.replace("\\", "/").rsplit("/", 1)[-1]
            placed = attachment_file.write_copy(data, PurePosixPath(name).suffix, self.root, self._holds)
            result = {"from_folder": self.binding.name if self.binding is not None else self.call.arguments.get("folder"),
                      "from_path": relative, "name": name,
                      "_copy": placed, "_sha256": hashlib.sha256(data).hexdigest()}
        except attachment_file.Lost:   # Removed or stopped: nothing of this read stays.
            result = removed()
        except (OSError, ValueError):
            result = problem("UNSUPPORTED", "The private attachment copy could not be written")
        except Exception:
            result = problem("INTERNAL_ERROR", "The private attachment copy could not be prepared")
        self._complete(result)


CHANGED = ("The folder bound to this request is no longer available for it; nothing was brought in. "
           "Ask again to bring the file in from a currently attached folder.")   # i18n: model-facing
UNAVAILABLE = "Choose an available picture or model inside this chat's attached folder"
READ_ONLY = "This chat is read-only. Scene, library and paid usage changes are disabled; do not retry them."


def problem(code, reason):
    return {"error_code": code, "error": reason, "scene_changed": False}


@dataclass(frozen=True)
class FolderBinding:
    store: object
    chat: str
    folder_id: str
    generation: str
    label: str
    name: str | None
    relative: str
    default_revision: int | None

    def matches(self, call):
        return (call.chat_id == self.chat and call.arguments.get("folder") == self.name
                and call.arguments.get("path") == self.relative)

    def holds(self):
        with folders._lock:
            if not folders._grant_holds(self.chat, self.folder_id, self.generation)():
                return False
            records = self.store.records(self.chat)
            if self.default_revision is not None:
                selected = folders.default_record(records)
                return (selected is not None and selected["id"] == self.folder_id
                        and self.default_revision == folders._default_revisions.get(self.chat, 0))
            return any(record["id"] == self.folder_id for record in records)

    def reader(self, controller):
        """Reopen the same grant for an anchored walk, on the worker."""
        if not self.holds():
            return None
        folder = self.store.readable(self.chat, self.folder_id)
        if folder is not None and self.holds():
            if files.policy_deny_read.denies(folder):
                raise files.policy_deny_read.Denied(files.policy_deny_read.TOOL_DENIED)
            return folders._workspace(controller, folder, self.folder_id, chat=self.chat)
        return None


def bind(store, chat, arguments):
    """Capture the held selection and its generation together, before probing it."""
    name = arguments.get("folder")
    with folders._lock:
        record, reason = folders.select(store, chat, name)
        if record is None:
            return None, reason
        token = folders.generation(chat, record["id"])
        if token is None:
            return None, CHANGED
        revision = folders._default_revisions.get(chat, 0) if name is None else None
        return FolderBinding(store, chat, record["id"], token, record["label"], name, arguments["path"], revision), None


class FolderAdmission:
    """One transient slot until the metadata worker returns. The UI publishes the checked call."""

    def __init__(self, host, call, fence, enqueue):
        self.host, self.call, self.fence, self.enqueue = host, call, fence, enqueue
        self.session_store = host.store
        self.directory = str(self.session_store.directory)
        self.chat, self.document = call.chat_id, call.document
        self.owner, self.parent = call.delivery_owner, call.parent_call
        self.arguments = dict(call.arguments)
        self.ready = threading.Event()
        self.settled = False
        self.error = None
        self.binding, self.selection_error = None, None
        with folders._lock:
            store = folders._store(host, load=False)
            self.cold = store is None
            if self.cold:
                folders._cold_admissions.add(self)
            else:
                self.binding, self.selection_error = bind(store, self.chat, self.arguments)

    def capture_grants(self, store):
        """Bind at cold registry publication under the folder lock, before edits can relabel a grant."""
        if self.settled:
            return
        if store._mirrored:
            self.binding, self.selection_error = bind(store, self.chat, self.arguments)
        else:
            self.selection_error = CHANGED

    def refusal(self):
        """Check the exact requesting turn under its host lock, without filesystem I/O."""
        host, call = self.host, self.call
        if call.revoked:
            return problem(call.delivery_refusal, call.revoked)
        if (not self.fence.matches(host) or host.cancelled or not host.busy or host.document_invalid
                or (call.epoch, call.generation) != (self.fence.epoch, self.fence.generation)
                or host.document != self.document or call.document != self.document
                or host.state["id"] != self.chat or call.chat_id != self.chat or host.store is not self.session_store
                or call.delivery_owner is not self.owner or self.owner is not None and not self.owner.current(host)
                or call.parent_call is not self.parent
                or self.parent is not None and host.pending.get(self.parent.id) is not self.parent):
            return problem("CANCELLED", "The requesting turn ended before the folder file was admitted")
        if expired(host, call):
            return problem("EXPIRED", "Blender operation/approval expired")
        if stored_options(host.state.get("options"))["approval"] == "READ_ONLY":
            return problem("READ_ONLY", READ_ONLY)
        with folders._lock:
            if (call.arguments != self.arguments or self.selection_error == CHANGED
                    or self.binding is not None and not self.binding.holds()):
                return problem("VALIDATION", CHANGED)
        return None

    def start(self):
        item = guard_work.work(self._check)
        if not thread_start.started(threading.Thread(target=guard_work.run, args=(item,), daemon=True,
                                                     name="AngeloFolderAdmission")):
            with folders._lock:
                folders._cold_admissions.discard(self)
            self.error = problem("INTERNAL_ERROR", "The attached folder could not be checked now")
            self.ready.set()

    def _check(self):
        try:
            with self.host.lock:
                if self.settled:
                    return
                self.error = self.refusal()
                if self.error is not None:
                    return
            if self.cold:
                folders.grants(self.session_store.directory)
                with self.host.lock:
                    if self.settled:
                        return
                    self.error = self.refusal()
                    if self.error is not None:
                        return
            if self.binding is None:
                code = "READ_ONLY" if self.selection_error == files.policy_deny_read.TOOL_DENIED else "VALIDATION"
                self.error = problem(code, self.selection_error or CHANGED)
                return
            reader = self.binding.reader(self.host)
            if reader is None:
                self.error = problem("VALIDATION", UNAVAILABLE)
                return
            with self.host.lock:
                self.error = self.refusal()
                if self.error is not None or self.settled:
                    return
            reader.check_file(self.binding.relative)
        except files.policy_deny_read.Denied:
            self.error = problem("READ_ONLY", files.policy_deny_read.TOOL_DENIED)
        except (OSError, ValueError):
            self.error = problem("VALIDATION", UNAVAILABLE)
        except Exception:
            self.error = problem("INTERNAL_ERROR", "The attached folder could not be checked now")
        finally:
            if self.cold:
                with folders._lock:
                    folders._cold_admissions.discard(self)
            self.ready.set()


def start(controller, call):
    """Start the approved copy using its admitted binding. Its result arrives as ``delegate_finished``."""
    from . import attachment_file

    def refuse(result):
        controller.emit("delegate_finished", {"call_id": call.id, "_call": call, "result": result})

    if folders.worker_chat(controller):
        refuse(problem("UNSUPPORTED", "A worker's chat has no attached folders; nothing was brought in"))
        return
    binding = getattr(call, "folder_binding", None)
    if (binding is None or not binding.matches(call) or not binding.holds()
            or folders._store(controller, load=False) is not binding.store):
        refuse(problem("VALIDATION", CHANGED))
        return
    try:
        if attachment_file._chat_id(controller) != binding.chat:
            raise ValueError
        state_directory = attachment_file._state_directory()
    except (AttributeError, OSError, TypeError, ValueError):
        refuse(problem("UNSUPPORTED", "The private attachment copies folder can't be opened now"))
        return
    job = FolderCopyJob(controller, call, None, None, binding.holds, copy_directory=state_directory, binding=binding)
    job.folder_id = binding.folder_id
    controller.delegate_jobs[call.id] = job
    job.start()


def removed():
    return {"error": context_folder.REMOVED, "error_code": "UNSUPPORTED", "scene_changed": False}


def sweep_delivery(controller, call, job):
    """Retire lost copy authority even when its completion event cannot run."""
    from .refusal_codes import error_result
    from .team_library_files import NotImported

    delivery = call.folder_delivery
    if delivery is None or call.mutation_started:
        return
    with controller.lock:
        refusal = delivery.refusal()
    if refusal is not None:
        controller.finish_tool(call, problem(*refusal))
        return
    target = delivery.target
    document = target.live_document()
    if controller.document != call.document or (document != call.document
                                                 and not target.waits_for_scene(controller, document)):
        controller.finish_tool(call, problem("CANCELLED", "Document changed or turn stopped"))
        return
    if document == call.document and target.live_layer() is None:
        error = one_file_feedback.refuse(NotImported, one_file_feedback.TARGET, code="STALE_CONTEXT")
        controller.finish_tool(call, error_result(error))
        return
    if not job._holds():
        controller.finish_tool(call, removed())


def finish(controller, call, result):
    """Commit a ready copy on the main thread after scene and edit holds release its event."""
    from . import attachment_file
    from .refusal_codes import error_result
    from .team_library_files import NotImported
    from .tool_deadlines import started
    from .tool_finalization import journal_refusal

    delivery = call.folder_delivery
    target = delivery.target
    if not controller._tool_available(call, target.live_document()):
        return
    if "_copy" not in result:
        controller.finish_tool(call, result)
        return
    try:
        target.require_window()
    except NotImported as error:
        controller.finish_tool(call, error_result(error))
        return
    job = controller.delegate_jobs.get(call.id)
    if job is None or not job._holds():
        controller.finish_tool(call, removed())
        return
    try:
        controller._journal_tool(call, "execution_started")
    except Exception as error:
        controller.finish_tool(call, journal_refusal(error))
        return
    if not controller._tool_available(call, target.live_document()):
        return
    copy = None
    chat = attachment_file.chat_of(controller)

    def ready():
        nonlocal copy
        if (controller.delegate_jobs.get(call.id) is job and job.call is call
                and getattr(call, "folder_binding", None) is job.binding and controller.document == call.document
                and (job.binding is None or (chat == job.binding.chat
                     and folders._store(controller, load=False) is job.binding.store))):
            copy = job.take_copy(result, lambda: delivery.refusal() is None)
        return copy is not None

    handed_off = False
    try:
        target.require_window()
        if not started(controller, call, ready=ready, authority=folders._lock, executing=True, mutation_started=True):
            controller.finish_tool(call, removed())
            return
        controller._turn_mutated = True
        handed_off = True  # bring_in owns removal from here, including its application retry.
        result = attachment_file.bring_in(result, chat, target=target)
    except NotImported as error:
        result = error_result(error)
    except Exception:
        result = problem("INTERNAL_ERROR", "Blender could not finish the attached folder import")
        if call.mutation_started:
            result.pop("scene_changed")
            result["partial_changes_possible"] = True
    finally:
        if copy is not None and not handed_off:
            job.remove_copy(copy)
    controller.finish_tool(call, result)
