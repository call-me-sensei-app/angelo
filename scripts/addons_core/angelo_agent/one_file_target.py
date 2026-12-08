# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The authorized document and editing context of a one-file import."""

import time

from . import live_target, one_file_feedback
from .refusal_codes import coded
from .request_fences import RequestFence
from .team_library_files import NotImported
from .tool_deadlines import expired, folder_import, started

TEAM_IMPORT = "angelo_team_library_import"
READ_ONLY = "This chat was switched to Read only; no queued change was applied"
DELIVERY_ENDED = "The tool delivery ended before execution; no operation was applied"


def deferred_import(call):
    return call.name == TEAM_IMPORT or folder_import(call)


def delivery_permitted(host, call):
    """Current chat consent under the same lock as the final write-start decision."""
    if (host.state.get("options") or {}).get("approval") == "READ_ONLY":
        revoke_delivery(host, call, READ_ONLY, "READ_ONLY")
        return False
    return host.pending.get(call.id) is call and not call.delivery_settling


def revoke_delivery(host, call, reason, code="CANCELLED"):
    """Claim a deferred import before the writer (under host.lock). Main thread settles it."""
    if host.pending.get(call.id) is not call or call.mutation_started or call.delivery_settling:
        return False
    if not call.revoked:
        call.revoked, call.delivery_refusal = reason, code
    return True


def settle_revoked(host, call, *, persist=True):
    if host.pending.get(call.id) is call and call.revoked and not call.mutation_started:
        host.finish_tool(call, {"error_code": call.delivery_refusal, "error": call.revoked,
                                "scene_changed": False, "revoked": True}, persist=persist)
        return True
    return False


def request_checkpoint(host):
    """Freeze the verified request checkpoint identity before this import can write."""
    identity = host.request_checkpoint
    if identity is None:
        return None
    try:
        record = host.checkpoints.load(identity)
    except (OSError, ValueError, KeyError):
        return None
    from .checkpoint_seal import FIELD
    if (record.get("id") == identity and record.get("purpose") == "request"
            and record.get("state") == "READY" and record.get(FIELD)
            and (record.get("version") == 3 or (record.get("version") == 4
                 and record.get("capture_validation") == "VALIDATED"
                 and record.get("storage", "full") == "full"))):
        return host.checkpoints.session_id, identity
    return None


class ImportTarget:
    def __init__(self, window, document):
        self._window = live_target.window_ref(window)
        self._layer = live_target.view_layer_ref(getattr(window, "view_layer", None))
        self._workspace = self._workspace_id(getattr(window, "workspace", None))
        self.document = document
        self.checkpoint = None

    @staticmethod
    def _workspace_id(workspace):
        # Workspace is an ID. Its UID survives a rename and distinguishes a replacement.
        return getattr(workspace, "session_uid", workspace)

    def _current(self):
        from . import ui
        window = self._window()
        if window is None:
            return None, None
        return window, (ui.document_key()[0], window.scene.session_uid)

    def live_document(self):
        return self._current()[1]

    def live_layer(self):
        return self._layer()

    def waits_for_scene(self, host, live_document):
        """The captured window and layer still live while the window shows another scene of this file."""
        from . import document_scene

        return (host.document == self.document and document_scene.away(host, live_document)
                and not document_scene.unattended() and self.live_layer() is not None)

    def require_window(self):
        window, document = self._current()
        layer = self.live_layer() if window is not None else None
        if (window is not None and layer is not None and document == self.document
                and self._workspace_id(getattr(window, "workspace", None)) == self._workspace
                and getattr(window, "view_layer", None) == layer):
            return window
        raise one_file_feedback.refuse(NotImported, one_file_feedback.TARGET, code="STALE_CONTEXT")

    def require_context(self, context):
        window = self.require_window()
        if (context.window != window or context.scene != window.scene
                or context.view_layer != window.view_layer
                or self._workspace_id(getattr(context, "workspace", None)) != self._workspace):
            raise one_file_feedback.refuse(NotImported, one_file_feedback.TARGET, code="STALE_CONTEXT")


class DeferredImportDelivery:
    """The exact admission retained across a private read or download."""

    def __init__(self, controller, call):
        self.controller, self.call = controller, call
        self.fence = RequestFence(call.epoch, call.generation)
        self.owner, self.parent = call.delivery_owner, call.parent_call
        self.document = call.document
        self.target = call.attachment_target

    def refusal(self):
        """Evaluate delivery under the host's write-start/settlement lock."""
        host, call = self.controller, self.call
        permitted = delivery_permitted(host, call)
        if call.revoked:
            return call.delivery_refusal, call.revoked
        current = (permitted and not call.mutation_started and call.attachment_target is self.target
                   and self.fence.matches(host)
                   and (call.epoch, call.generation) == (self.fence.epoch, self.fence.generation)
                   and call.document == self.document and host.busy and not host.cancelled and not host.document_invalid
                   and call.parent_call is self.parent
                   and (self.parent is None or host.pending.get(self.parent.id) is self.parent)
                   and call.delivery_owner is self.owner
                   and (self.owner is None or self.owner.current(host)))
        if expired(host, call):
            return "EXPIRED", "Blender operation/approval expired"
        if not current:
            return "CANCELLED", DELIVERY_ENDED
        return None


class TeamImportDelivery(DeferredImportDelivery):
    """One approved call's authority to hand a checked download to a local writer."""

    def __init__(self, controller, call):
        super().__init__(controller, call)
        self.job = None

    def begin(self, context=None):
        host, call = self.controller, self.call
        if self.target is not None:
            self.target.require_window()
        if not host._tool_available(call, self.document):
            raise coded(NotImported("The team library delivery ended before import."), "CANCELLED")
        try:
            host._journal_tool(call, "execution_started")
        except Exception as error:
            from .tool_finalization import journal_refusal
            raise coded(NotImported(journal_refusal(error)["error"]), "OWNERSHIP") from error
        if context is not None:
            self.target.require_context(context)

        def ready():
            # No Blender reads under the start lock. Target was checked on this main-thread dispatch.
            return (self.job is not None
                    and host.media_jobs.get(call.id) is self.job
                    and not self.job.closed and call.executing and self.refusal() is None)

        if not started(host, call, ready=ready, mutation_started=True):
            code = call.delivery_refusal if call.revoked else ("EXPIRED" if time.monotonic() >= call.expires else "CANCELLED")
            raise coded(NotImported(call.revoked or "The team library delivery ended before import."), code)
        host._turn_mutated = True
