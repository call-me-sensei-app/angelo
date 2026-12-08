# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Save Version finishes from the exact saved state after Blender's save question (doc/angelo/helpers.rst).

From the interface, Save Version saves the working file with Blender's Save, so Blender asks its own question first
(a file from a newer Blender, a view or color space the configuration lacks, a restored scene). Blender numbers each
question and binds that number to its own popup or operator (``WindowManager.angelo_save_question``,
``angelo_save_answer``). Immediately after ``BLO_write_file`` succeeds and before ``save_post`` handlers run, C calls
``_after_write`` so Save Version publishes the numbered copy from the exact saved state (before any ``save_post``
handler edits the scene, and without writing the working file again or rotating ``.blend1``). A one-tick modal
operator (``angelo.save_version_publish``) then delivers the result to the status bar via ``live_windows.deferred``.

Cancel, Save As from the popup, another window's prompt, a nested backup copy in ``save_pre``, a later File > Save
(its own question, or none), another file opening and the next Save Version never misattribute or lose the request.
"""

import os
from contextlib import contextmanager

import bpy
from bpy.app.handlers import persistent

from . import live_windows

_pending = {}          # {Blender's question number: working file path} while waiting for each answer.
_direct = None         # (working file path, publish args tuple, result box, target_depth) during save_version().
_outcomes = []         # [(kind, payload, window_ptr)] ready for angelo.save_version_publish to report.
_report_timer = None   # Live timer callback built with live_windows.deferred while a report is queued.
_hooked = False        # True when C's pre-save-post hook (_bpy._angelo_saved.set_pre_save_post) is registered.


def _same_path(first, second):
    return bool(first and second) and os.path.normcase(os.path.normpath(
        bpy.path.abspath(str(first)))) == os.path.normcase(os.path.normpath(bpy.path.abspath(str(second))))


def _native():
    try:
        from _bpy import _angelo_saved
        return _angelo_saved
    except ImportError:
        return None


def _answer_in_flight(question):
    native = _native()
    if native is not None and question and hasattr(native, "save_answer_in_flight"):
        return bool(native.save_answer_in_flight(question))
    return False


def _question_open(question):
    native = _native()
    if native is not None and question and hasattr(native, "save_question_open"):
        return bool(native.save_question_open(question))
    return False


def _write_depth():
    native = _native()
    if native is not None and hasattr(native, "write_depth"):
        return int(native.write_depth())
    return None


def _prune_closed():
    native = _native()
    if native is None or not hasattr(native, "save_question_open"):
        return
    for question in list(_pending):
        if not _question_open(question) and not _answer_in_flight(question):
            _pending.pop(question, None)


def wait_for_save(path, before_question=0):
    """A Save Version handed its working save to a newly opened Blender question: finish it when that question's
    approved save of ``path`` lands."""
    question = getattr(bpy.context.window_manager, "angelo_save_question", None)
    if question and question > (before_question or 0):
        _prune_closed()
        _pending[question] = str(path)


def forget(question=None):
    if question is None:
        _pending.clear()
    else:
        _pending.pop(question, None)


def pending():
    """The working file a Save Version waits on, or None (fixtures)."""
    _prune_closed()
    return next(iter(_pending.values()), None)


def pending_questions():
    """Live pending Save Version requests keyed by Blender's question number (fixtures)."""
    _prune_closed()
    return dict(_pending)


def take_outcome():
    """Pop the next published Save Version outcome ``(kind, payload)`` for ``angelo.save_version_publish``."""
    if not _outcomes:
        return None
    kind, value, _window = _outcomes.pop(0)
    if _outcomes:
        _schedule_report()
    return kind, value


@contextmanager
def capture_direct(path, publish_args):
    """Publish a direct Save Version inside C's post-write hook before ``save_post`` handlers edit the scene."""
    global _direct
    if not _hooked or publish_args is None:
        yield None
        return
    box = {"done": False, "receipt": None, "error": None}
    depth = _write_depth()
    target_depth = None if depth is None else depth + 1
    previous = _direct
    _direct = (str(path), publish_args, box, target_depth)
    try:
        yield box
    finally:
        _direct = previous


def _deliver_in_window(window):
    """Run the one-tick modal operator so the status bar shows the deferred Save Version outcome."""
    global _report_timer
    _report_timer = None
    if not _outcomes:
        return None
    target = window or live_windows.first(bpy.context.window_manager)
    if target is None:
        _outcomes.clear()
        return None
    try:
        with bpy.context.temp_override(window=target):
            bpy.ops.angelo.save_version_publish('INVOKE_DEFAULT')
    except RuntimeError as error:
        print("Angelo: Save Version after the save question:", error)
    return None


def _retire_report_timer():
    global _report_timer
    if _report_timer is not None and bpy.app.timers.is_registered(_report_timer):
        bpy.app.timers.unregister(_report_timer)
    _report_timer = None


def _schedule_report():
    global _report_timer
    if not _outcomes:
        return
    if _report_timer is not None:
        if bpy.app.timers.is_registered(_report_timer):
            return
        _report_timer = None
    target_ptr = _outcomes[0][2]
    _report_timer = live_windows.deferred(lambda: bpy.context.window_manager, live_windows.Address(target_ptr),
                                          _deliver_in_window)
    bpy.app.timers.register(_report_timer, first_interval=0)


def _queue_outcome(kind, value):
    window = getattr(bpy.context, "window", None)
    pointer = window.as_pointer() if window is not None else 0
    _outcomes.append((kind, value, pointer))
    _schedule_report()


def _retire_other_pending(filepath):
    for question, path in list(_pending.items()):
        if _answer_in_flight(question) or (_same_path(filepath, path) and _question_open(question)):
            continue
        _pending.pop(question, None)


def _after_write(filepath, answer, is_copy):
    """Called by C immediately after ``BLO_write_file`` succeeds and before ``BKE_CB_EVT_SAVE_POST`` runs."""
    if is_copy:
        return   # A Save Copy (backup add-on, checkpoint) never answers a save question or settles _pending.
    if _direct is not None:
        target, publish_args, box, target_depth = _direct
        depth = _write_depth()
        depth_ok = target_depth is None or depth is None or depth == target_depth
        if depth_ok and not box["done"] and _same_path(filepath, target):
            box["done"] = True
            from . import helpers_files
            from .helpers_spec import HelperError
            try:
                box["receipt"] = helpers_files._publish(*publish_args)
            except (HelperError, OSError) as error:
                box["error"] = error
            _retire_other_pending(filepath)
            return
    if not _pending:
        return
    matched_path = _pending.pop(answer, None)
    # Keep other still-open same-document popups (review r10 MUST 1 & review-mac2-0095 MUST 2);
    # retire closed questions or requests for a previous destination after Save As.
    _retire_other_pending(filepath)
    if matched_path is not None and _same_path(filepath, matched_path):
        from . import helpers_files
        from .helpers_spec import HelperError
        try:
            receipt = helpers_files.publish_version(matched_path)
        except (HelperError, OSError) as error:
            _queue_outcome("error", error)
        else:
            _queue_outcome("ok", receipt)


@persistent
def _save_post(filepath, *_args):
    """Fallback when running on an older binary without C's pre-save-post hook."""
    if _hooked or not _pending:
        return
    answer = getattr(bpy.context.window_manager, "angelo_save_answer", 0)
    matched_path = _pending.pop(answer, None)
    for question, path in list(_pending.items()):
        if _answer_in_flight(question) or (_same_path(filepath, path) and _question_open(question)):
            continue
        if _same_path(filepath, path):
            _pending.pop(question, None)
    if matched_path is not None and _same_path(filepath, matched_path):
        from . import helpers_files
        from .helpers_spec import HelperError
        try:
            receipt = helpers_files.publish_version(matched_path)
        except (HelperError, OSError) as error:
            _queue_outcome("error", error)
        else:
            _queue_outcome("ok", receipt)


@persistent
def _save_post_fail(filepath, *_args):
    for question, path in list(_pending.items()):
        if not _answer_in_flight(question) and not _question_open(question) and _same_path(filepath, path):
            _pending.pop(question, None)


@persistent
def _load_post(*_args):
    forget()
    _outcomes.clear()
    _retire_report_timer()


HANDLERS = ((bpy.app.handlers.save_post, _save_post),
            (bpy.app.handlers.save_post_fail, _save_post_fail),
            (bpy.app.handlers.load_post, _load_post))


def register():
    global _hooked
    native = _native()
    if native is not None and hasattr(native, "set_pre_save_post"):
        native.set_pre_save_post(_after_write)
        _hooked = True
    for handlers, handler in HANDLERS:
        if handler not in handlers:
            handlers.append(handler)


def unregister():
    global _hooked, _direct, _report_timer
    forget()
    _direct = None
    _outcomes.clear()
    if _hooked:
        native = _native()
        if native is not None and hasattr(native, "set_pre_save_post"):
            native.set_pre_save_post(None)
        _hooked = False
    for handlers, handler in HANDLERS:
        if handler in handlers:
            handlers.remove(handler)
    _retire_report_timer()
