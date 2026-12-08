# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stable one-file refusal reasons and the collapsed activity copy."""

from .ui_text import iface_, n_

USDZ = "one_file_usdz"
MEMORY = "one_file_undo_memory"
EXTENSIONS = "one_file_gltf_extensions"
VARIANTS = "one_file_gltf_variants"
TARGET = "one_file_target_changed"
REASONS = {
    USDZ: n_("USDZ packages need a package-only reader. Use GLB or static standalone USD."),
    MEMORY: n_("Set Angelo’s Undo Memory Limit to zero before using the one-file importer."),
    EXTENSIONS: n_("Turn off third-party glTF import extensions before importing this GLB."),
    VARIANTS: n_("Save the GLB without material variants before importing it as one file."),
    TARGET: n_("The approved window, scene, workspace, or view layer changed. Ask again in the current context."),
}
RECOVERY = n_("Check the scene and Undo history before retrying. Use the request checkpoint if needed.")
ASSET_RECOVERY = n_("Keep this document open. Use Asset Recovery in the Angelo sidebar before retrying.")
PUBLICATION_UNKNOWN = n_("Angelo could not confirm whether it recorded the import in Undo history. "
                         "Keep this document open and use the request checkpoint to restore the earlier state.")
PUBLISHED = n_("Angelo recorded the import in Undo history but could not finish confirming the import. "
               "Keep this document open and use the request checkpoint if you need to restore the earlier state.")
CHECKPOINT_UNAVAILABLE = n_("Angelo could not finish confirming the import. Keep this document open. "
                            "The request checkpoint is unavailable for this import.")


def refuse(error_type, reason, *, code="UNSUPPORTED"):
    from .refusal_codes import coded
    error = coded(error_type(REASONS[reason]), code, {"reason": reason})
    error.partial_changes_possible = False
    return error


def activity_reason(result):
    details = result.get("refusal_details")
    if isinstance(details, dict):
        reason = details.get("reason")
        if isinstance(reason, str) and reason in REASONS:
            return iface_(REASONS[reason])
        if isinstance(details.get("native_import"), dict):
            return iface_(recovery_message(details))
    return iface_(recovery_message(result)) if result.get("partial_changes_possible") else None


def recovery_message(result):
    receipt = result.get("native_import")
    if isinstance(receipt, dict):
        if receipt.get("recoverable") is True:
            return ASSET_RECOVERY
        if receipt.get("state") == "RECOVERY_REQUIRED" and not receipt.get("request_checkpoint"):
            return CHECKPOINT_UNAVAILABLE
        if receipt.get("published") is True:
            return PUBLISHED
        if receipt.get("published") is None:
            return PUBLICATION_UNKNOWN
    return RECOVERY
