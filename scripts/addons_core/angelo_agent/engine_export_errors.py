# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed export reasons shared by the host, file browser, and report card."""

import logging

from .refusal_codes import RefusalError
from .ui_text import n_

PUBLISHED_CLEANUP_FAILED = n_("The file was published. Staging cleanup failed.")
STAGING_CLEANUP_FAILED = n_("Staging cleanup failed.")
REASONS = {
    "workspace": n_("Save the Blender file before exporting from this chat."),
    "output": n_("Choose a file inside the folder this chat writes to."),
    "mode": n_("Switch to Object Mode before exporting for an engine."),
    "motion_take": n_("Select a humanoid rig with a connected Pose Connector action or its bound mesh."),
    "motion_rig": n_("Use a uniformly scaled humanoid with both deforming hip, knee and ankle chains and no external animation dependencies."),
    "motion_size": n_("Choose a shorter take or a smaller rig. See the procedural export limits in Engine export."),
    "filename": n_("Choose a file name ending in {extension}."),
    "prepare": n_("Angelo couldn't prepare the scene or staging file for export."),
    "write": n_("Angelo couldn't write the engine export."),
    "destination_write": n_("Angelo couldn't open the chosen file for writing."),
    "destination_copy": n_("Angelo couldn't finish writing the chosen file. It may contain a partial export."),
    "publish": n_("Angelo couldn't publish the engine export."),
    "readback_changed": n_("Angelo couldn't confirm that the export bytes match the read-back."),
    "published_unverified": n_("The export was published at the chosen name. Angelo couldn't verify it afterward."),
    "published": n_("The export was published at the chosen name and its bytes were verified."),
    "unpublish_unconfirmed": n_("Angelo couldn't verify the export at its published name or confirm its removal."),
    "report": n_("Angelo couldn't finish the engine export report."),
    "cleanup": PUBLISHED_CLEANUP_FAILED,
    "staging_cleanup": STAGING_CLEANUP_FAILED,
    "temporary_cleanup": n_("Angelo couldn't remove the temporary export file {file} from the chosen folder."),
}
WEB_REASONS = {
    "workspace": REASONS["workspace"],
    "output": REASONS["output"],
    "prepare": n_("Angelo couldn't prepare the web export."),
    "write": n_("Angelo couldn't write the web export."),
    "publish": n_("Angelo couldn't publish the web export."),
    "report": n_("The file was published. Angelo couldn't finish the web export report."),
}
DISPLAY_REASONS = frozenset((*REASONS.values(), *WEB_REASONS.values(), STAGING_CLEANUP_FAILED))
LOG = logging.getLogger(__name__)


class ExportFailure(RefusalError):
    def __init__(self, phase, *, details=None, cleanup_error=None):
        self.phase = phase
        self.cleanup_error = dict(cleanup_error or {})
        code = {"mode": "UNSUPPORTED", "destination_write": "READ_ONLY", "cleanup": "CLEANUP_FAILED",
                "published": "CLEANUP_FAILED", "temporary_cleanup": "CLEANUP_FAILED",
                "unpublish_unconfirmed": "CLEANUP_FAILED"}
        super().__init__(REASONS[phase], code=code.get(phase, "EXPORT_FAILED"), details=details)


def diagnostic(phase, error):
    """Local diagnostics can contain Blender's file paths."""
    LOG.warning("Export %s: %r", phase, error)


def reason_for(phase, published):
    return STAGING_CLEANUP_FAILED if phase == "cleanup" and not published else REASONS.get(phase)


def failure_result(target, phase, output=None, verified="skipped", left=(), *, cleanup_failed=False):
    error = ExportFailure(phase)
    published = bool(output or left)
    # A failed publication can leave files whose installed bytes could not be verified.
    if left:
        verified = False
    result = {"target": target, "verdict": "failed", "error": reason_for(phase, published), "error_code": error.code,
              "phase": phase, "published": published, "verified": verified}
    if output:
        result["output"] = output
    if left:
        result["left_published"] = list(left)
    if cleanup_failed and phase != "cleanup":
        result["cleanup_error"] = STAGING_CLEANUP_FAILED
    return result
