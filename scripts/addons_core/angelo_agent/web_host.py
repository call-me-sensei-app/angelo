# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The web tools on the host (``web_export_spec``): the agent's and MCP apps' route to the export and preview.

EXPORT writes like a background job's output (``job_outputs``): inside the chat's file workspace, through held
folders that are never links, published under a free name and never over an existing file. Results carry
workspace-relative names and the loopback preview URL, never a local path. An export whose World's picture is still
being made returns a pending call (``WebExportPending``) that the controller polls on the main thread; Blender
stays responsive meanwhile, and a stopped turn discards the staged file.
"""

import uuid

from .engine_export_errors import ExportFailure, STAGING_CLEANUP_FAILED, WEB_REASONS, diagnostic, reason_for
from .refusal_codes import RefusalError, error_result, refusal_code
from .web_export_wait import WAIT_SECONDS

class _RouteFailure(RefusalError):
    """A closed export result that can cross either controller entry point."""


def _cleanup(publication, *, close=False, written=None):
    try:
        (publication.close if close else publication.discard)()
        error = getattr(publication, "cleanup_error", None)
    except Exception as raised:
        error = raised
    if error is not None:
        diagnostic("cleanup", error)
        return _RouteFailure(reason_for("cleanup", bool(written)),
                             code="CLEANUP_FAILED", details={"output": written} if written else None)


def _web_failure(phase, error, publication=None, written=None):
    from . import web_export
    diagnostic(phase, error)
    if publication is not None and (failed := _cleanup(publication, written=written)) is not None:
        return failed
    if isinstance(error, web_export.WebExportError):
        code = "VALIDATION"
    else:
        code = refusal_code(error) if phase in {"workspace", "output"} else "EXPORT_FAILED"
    return _RouteFailure(WEB_REASONS[phase], code=code if code != "UNKNOWN" else "EXPORT_FAILED",
                         details={"output": written} if written else None)


def _workspace(controller):
    from . import project_folder
    project_folder.require_available_workspace(controller, as_refusal=True)
    files = getattr(controller, "files", None)
    if files is None or getattr(files, "root", None) is None:
        raise RefusalError("This conversation has no file workspace to export into; save the .blend file first",
                           code="UNSUPPORTED")
    return files


def _export(controller, window, request):
    from . import web_export
    from .engine_export_files import StagedExport
    from .job_outputs import admit_output
    publication, phase = None, "workspace"
    try:
        files = _workspace(controller)
        phase = "output"
        output = admit_output(files, request["output"])
        phase = "prepare"
        publication = StagedExport(files.root, output, uuid.uuid4().hex[:8])
        publication.create()
        phase = "write"
        context = window
        if context is None:
            import bpy
            context = bpy.context
        pending = web_export.pending_export(window, context.scene, context.view_layer,
                                            str(publication.writer / output.name), request, preflight=True)
        report = pending.step()
        if report is None:
            return _pending_class()(controller, pending, publication, output)
        return _publish(controller, publication, output, report)
    except _RouteFailure:
        raise
    except Exception as error:
        raise _web_failure(phase, error, publication) from None


def _publish_staged(publication, output):
    """Publish under a free name and return its absolute path and workspace receipt."""
    try:
        published = publication.publish_file(output.name)
        written = publication.relative_output()
    except Exception as error:
        if not getattr(publication, "left_published", None):
            if failure := _cleanup(publication):
                raise failure from error
            raise
        # Moved files it couldn't move back stay published (job_output_links): named, and the rest kept, never lost.
        from .job_manager import kept_outputs, unpublished_receipt
        kept, cleanup_failed = None, False
        try:
            kept = kept_outputs(publication)
        except Exception as cleanup_error:
            diagnostic("cleanup", cleanup_error)
            cleanup_failed = True
        if kept is None and _cleanup(publication) is not None:
            cleanup_failed = True
        receipt = unpublished_receipt(publication, kept)   # What stays published, and where the rest is kept.
        if isinstance(error, ExportFailure) and error.phase == "unpublish_unconfirmed":
            receipt.update(note=str(error), phase=error.phase, published=True, verified=False)
            if cleanup_failed:
                receipt["cleanup_error"] = STAGING_CLEANUP_FAILED
        diagnostic("publish", error)
        raise _RouteFailure(receipt.pop("note"), code="CLEANUP_FAILED", details=receipt) from None
    if failure := _cleanup(publication, close=True, written=written):
        raise failure
    return published, written


def _publish(controller, publication, output, report):
    try:
        published, written = _publish_staged(publication, output)
    except _RouteFailure:
        raise
    except Exception as error:
        raise _web_failure("publish", error) from None
    try:   # Report-only from here: the file is published, so a failure costs the preflight, never the export.
        _annotate(controller, report, str(published), written)
    except Exception as error:  # noqa: BLE001
        diagnostic("web preflight", error)
        report.pop("_readback", None)
        report["preflight"] = {"status": "unavailable", "error_code": "CHECK_FAILED"}
    try:
        from . import web_export
        return dict(web_export.for_agent(report), output=written)
    except Exception as error:
        raise _web_failure("report", error, written=written) from None


def _annotate(controller, report, published, written):
    """The published export's preflight: the background read-back's start and the rules grouped for the model."""
    readback = report.pop("_readback", None)
    if readback is not None:   # The read-back runs in the background; its result arrives with the next request.
        from . import web_readback
        state, revision = web_readback.start(controller, published, written, readback["source"],
                                             readback["merged"])
        report["preflight"].update(readback=state, readback_revision=revision, readback_note=(
            "A copy of the file is being read back and compared with the scene in the background; the result, with "
            "this readback_revision, arrives with the next message (observation preflight)." if state == "running"
            else "No read-back in this session."))
    if "preflight" in report:   # The rules grouped for the model (engine_findings), as angelo_engine_check sends them.
        from .engine_findings import summarize
        preflight = dict(report["preflight"])
        preflight.update(summarize(preflight.pop("findings")))
        report["preflight"] = preflight


def _pending_class():
    from .studio_agent import StudioPending

    class WebExportPending(StudioPending):
        """``angelo_web_export`` while its World's picture is being made (``web_export_wait``)."""

        status_text = "Making the World's picture for the web export"
        activity_note = "The World's picture is made in the background; the export is written when it lands."
        stopped_result = {"error_code": "CANCELLED", "error": "The web export was stopped while the World's picture "
                          "was being made; nothing was written.", "scene_changed": False}
        timeout = WAIT_SECONDS + 30   # Past the wait, the export is written without the picture first.

        def __init__(self, controller, waiting, publication, output):
            super().__init__(self._step, self._stop)
            self.controller, self.waiting, self.publication, self.output = controller, waiting, publication, output

        def _step(self):
            try:
                report = self.waiting.step()
                return None if report is None else _publish(self.controller, self.publication, self.output, report)
            except _RouteFailure as error:
                return error_result(error)
            except Exception as error:  # Answered as the call's result: a poll that raises reads as a provider's.
                return error_result(_web_failure("write", error, self.publication))

        def _stop(self):
            self.waiting.cancel()
            if failure := _cleanup(self.publication):
                self.stopped_result = error_result(failure, scene_changed=False)

    return WebExportPending


def execute(controller, window, name, request):
    from . import web_export, web_export_spec, web_preview
    from .web_export_spec import CHECK, EXPORT
    try:
        if name == CHECK:
            return web_export.for_agent(web_export.check(window, window.scene, window.view_layer, request))
        if name == EXPORT:
            return _export(controller, window, request)
        if request["action"] == "STOP":
            return {"stopped": web_preview.stop()}
        started = web_preview.start(window, web_export_spec.PREVIEW_REQUEST)
        report = started["report"]
        answer = {"url": started["url"], "live": True}
        answer.update(web_export.for_agent(report) if "findings" in report else {"status": report.get("status")})
        return answer
    except web_export.WebExportError as error:
        raise RefusalError(str(error), code="VALIDATION") from None
