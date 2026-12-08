# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Windows sharing and attachment delivery for the Team Library GUI receipt."""

import ctypes
import os
import stat
import tempfile
import time
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import Path
from unittest.mock import patch

import bpy

import eval_attachment_tasks
import qa_canvas_grant
import qa_input


FILE_READ_DATA = 0x0001  # FILE_LIST_DIRECTORY on a directory handle.
FILE_READ_ATTRIBUTES = 0x0080
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
FILE_SHARE_DELETE = 0x4
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_ID_INFO_CLASS = 18
ERROR_SHARING_VIOLATION = 32


class FileIdInfo(ctypes.Structure):
    _fields_ = [("volume", ctypes.c_uint64), ("file_id", ctypes.c_ubyte * 16)]


def _kernel32():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    api.CreateFileW.restype = wintypes.HANDLE
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    api.CloseHandle.restype = wintypes.BOOL
    api.GetFileInformationByHandleEx.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    api.GetFileInformationByHandleEx.restype = wintypes.BOOL
    return api


@contextmanager
def _open(api, path, *, share_delete, directory):
    share = FILE_SHARE_READ | FILE_SHARE_WRITE
    if share_delete:
        share |= FILE_SHARE_DELETE
    flags = FILE_FLAG_OPEN_REPARSE_POINT
    if directory:
        flags |= FILE_FLAG_BACKUP_SEMANTICS
    handle = api.CreateFileW(str(path), FILE_READ_DATA | FILE_READ_ATTRIBUTES, share, None, OPEN_EXISTING,
                             flags, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield handle
    finally:
        if not api.CloseHandle(handle):
            raise ctypes.WinError(ctypes.get_last_error())


def _file_id(api, handle):
    info = FileIdInfo()
    if not api.GetFileInformationByHandleEx(handle, FILE_ID_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    file_id = bytes(info.file_id)
    assert any(file_id), "Windows returned an empty file ID"
    return info.volume, file_id.hex()


@contextmanager
def _hold_delete(path, *, directory=False):
    """Hold a fresh fixture path open and compare its identity to a fresh open by name."""
    info = path.lstat()
    assert (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
    assert not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    api = _kernel32()
    with _open(api, path, share_delete=False, directory=directory) as held:
        identity = _file_id(api, held)

        def same_path():
            with _open(api, path, share_delete=True, directory=directory) as named:
                return _file_id(api, held) == identity == _file_id(api, named)

        yield identity, same_path


def _sharing_refusal(remove, path):
    try:
        remove(path)
    except OSError as error:
        return getattr(error, "winerror", None)
    return None


def _queued(key):
    from angelo_agent import one_file_cleanup

    with one_file_cleanup._lock:
        return key in one_file_cleanup._waiting


def retry_team_cleanup(qa, controller, gate, call_id, job):
    from angelo_agent import owned_paths

    folder = job.folder
    assert owned_paths.owned(folder) and not any(folder.iterdir())
    key = ("team", folder, None)
    with _hold_delete(folder, directory=True) as (identity, same_path):
        qa.check("team_windows_owned_folder_matches_open_handle", same_path() and owned_paths.owned(folder))
        gate.set()
        yield from qa.until(lambda: qa.reply() is not None and job.done.is_set())
        qa.check("team_windows_cleanup_queued_after_job_retired", call_id not in controller.media_jobs and _queued(key))
        # The real recursive cleanup can remove the contents before it reaches the held directory.
        assert owned_paths.owned(folder) and not any(folder.iterdir()) and same_path()
        code = _sharing_refusal(os.rmdir, folder)
        qa.check("team_windows_rmdir_reports_sharing_violation", code == ERROR_SHARING_VIOLATION)
        qa.state["team_windows_cleanup_probe"] = {"file_id": identity, "winerror": code}
        qa.check("team_windows_folder_identity_survives_refusal", owned_paths.owned(folder) and same_path())
    yield from qa.until(lambda: not folder.exists())
    qa.check("team_windows_cleanup_timer_retires_exact_folder", not owned_paths.owned(folder) and not _queued(key))


def exercise_folder(qa, controller):
    """Deliver a real folder attachment and let the persistent UI timer retire its private copy."""
    from angelo_agent import attachment_file, context_folder_host, edit_tool_hold, grant_guard, owned_paths
    from angelo_agent.document_file_identity import identity_of

    source = qa.cases.write_file(qa.cases.case("attach_folder_reference"), qa.OUT)
    grant_guard.harness(context_folder_host.attach, controller, source.parent)
    controller.set_options(approval="ASK")
    call_id = qa.ask_for(controller, "windows-folder", "angelo_attachment_file", {"path": source.name})
    yield from qa.until(lambda: ("approve", call_id) in qa.actions())
    running = edit_tool_hold.running
    with ExitStack() as handles:
        with patch.object(edit_tool_hold, "running", lambda: call_id in controller.delegate_jobs or running()):
            qa.click("approve", call_id)
            yield from qa.until(lambda: any(kind == "delegate_finished" and data.get("call_id") == call_id
                                            for kind, data in getattr(controller, "_tool_events", ())))
            call = controller.pending[call_id]
            copy = controller.delegate_jobs[call_id]._ready_copy
            assert copy is not None and attachment_file.own_copy(copy, attachment_file.chat_of(controller)) == copy.path
            folder = copy.path.parent
            identity, same_path = handles.enter_context(_hold_delete(copy.path))
            with copy.path.open("rb") as opened:
                descriptor_id = identity_of(os.fstat(opened.fileno()))
            qa.check("folder_windows_descriptor_matches_admitted_copy", same_path() and descriptor_id is not None
                     and tuple(descriptor_id) == copy.identity and descriptor_id == identity_of(copy.path.lstat()))
            qa.check("folder_windows_delivery_is_held_before_write", qa.reply() is None and not call.mutation_started
                     and owned_paths.owned(folder))
        # Resume the normal event pump while retaining the real filesystem hold.
        yield from qa.until(lambda: qa.reply() is not None)
        assert owned_paths.owned(folder) and same_path()
        code = _sharing_refusal(Path.unlink, copy.path)
        qa.check("folder_windows_unlink_reports_sharing_violation", code == ERROR_SHARING_VIOLATION)
        qa.state["folder_windows_cleanup_probe"] = {"file_id": identity, "winerror": code,
                                                    "admitted_descriptor_identity": copy.identity}
        qa.check("folder_windows_copy_identity_survives_refusal", owned_paths.owned(folder) and same_path()
                 and identity_of(copy.path.lstat()) == descriptor_id)
        key = ("attachment", copy, None)
        qa.check("folder_windows_cleanup_queued_after_job_retired", call_id not in controller.delegate_jobs
                 and _queued(key))
    yield from qa.until(lambda: not folder.exists())
    qa.check("folder_windows_cleanup_timer_retires_exact_copy", not owned_paths.owned(folder) and not _queued(key))
    result = qa.reply()
    image_name = str(result.get("image"))
    image = bpy.data.images.get(image_name)
    qa.check("folder_windows_import_is_packed_after_cleanup", call.mutation_started and "error" not in result
             and result.get("scene_changed") is True and image is not None and image.packed_file is not None
             and image in qa.cases.matching_images(bpy, "side_view"), result)
    qa.capture("att-folder-windows-import.png")
    qa.check("folder_windows_one_undo_removes_import", qa.undo_action("undo") == {'FINISHED'}
             and image_name not in bpy.data.images)
    qa.check("folder_windows_one_redo_restores_import", qa.undo_action("redo") == {'FINISHED'}
             and image_name in bpy.data.images and bpy.data.images[image_name].packed_file is not None)


class AttachmentQA:
    """The chat QA interface used by the existing Team Ask and terminal recovery fixtures."""

    cases = eval_attachment_tasks

    def __init__(self, out, state, check, window):
        self.OUT = Path(tempfile.mkdtemp(prefix="attachment-", dir=out))
        self.state, self.check, self.window = state, check, window
        self.drawn_now = []
        self._reply = None
        self._waiting = None
        state.update(screenshots=[], drawn={})

    def chat(self):
        from angelo_agent import console

        area = next(a for a in self.window().screen.areas if console.is_chat(a))
        return area, next(r for r in area.regions if r.type == 'WINDOW')

    def view(self):
        from angelo_agent import chat_view

        return chat_view._views.get(self.chat()[0].session_uid, {})

    def actions(self):
        return [(action, value) for _, action, value in self.view().get("hits", ())]

    def click(self, action, value=None):
        from angelo_agent import approval_arming, chat_view

        _, region = self.chat()
        view = self.view()
        rect = qa_canvas_grant.rect_of(view["hits"], action, value)
        if action in approval_arming.GRANTS:
            return qa_input.window_click(self.window(), region, rect, action, scale=chat_view.ui_scale(),
                                         ready=lambda: approval_arming.view(view).key_armed((action, value)))
        qa_input.press(self.window(), *qa_input.chat_point(region, rect))

    def wait(self, condition):
        if condition():
            self._waiting = None
            return True
        now = time.monotonic()
        if self._waiting is None:
            self._waiting = now
        assert now - self._waiting < 30, "Timed out waiting in " + self.state["phase"]
        return False

    def until(self, condition):
        while not self.wait(condition):
            yield

    def ask_for(self, controller, label, tool, arguments):
        controller.busy, controller.cancelled = True, False
        self._reply = None

        def received(result):
            if isinstance(result, dict):
                self._reply = result

        controller.request_tool(label, tool, arguments, received)
        self.chat()[0].tag_redraw()
        return controller.state["id"] + "/" + label

    def reply(self):
        return self._reply

    @staticmethod
    def reading(row):
        from angelo_agent import rtl_text

        return rtl_text.to_logical(row) if rtl_text.is_visual(row) else row

    def compact(self, text):
        return "".join(self.reading(str(text)).split()).replace("\u200b", "")

    @contextmanager
    def record_draws(self):
        from angelo_agent import chat_view

        draw_text = chat_view.text

        def record(value, *args, **kwargs):
            self.drawn_now.append(str(value))
            return draw_text(value, *args, **kwargs)

        with patch.object(chat_view, "text", record):
            yield

    def capture(self, name, *, redraw=True):
        path = self.OUT / name
        with bpy.context.temp_override(window=self.window()):
            if redraw:
                self.drawn_now.clear()
                bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
            self.state["drawn"][name] = list(self.drawn_now)
            assert bpy.ops.screen.screenshot(filepath=str(path)) == {'FINISHED'}
        assert path.is_file() and path.stat().st_size > 0
        self.state["screenshots"].append(str(path))
        return " ".join(" ".join(self.reading(row) for row in self.state["drawn"][name]).split())

    def undo_action(self, action):
        with bpy.context.temp_override(window=self.window()):
            return getattr(bpy.ops.ed, action)()

    @staticmethod
    def history():
        stack = bpy.context.window_manager.undo_stack
        return stack.active_index, [(step.as_pointer(), step.type, step.name, step.is_substep) for step in stack.steps]
