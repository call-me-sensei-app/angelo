# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which module writes a tool family's approval card (``approvals.approval_message``), and the chip every card names
for what it does (``approval_kind``): a tool that changes the scene says "Scene changes" (``SCENE_CHANGES``, each
one a call the controller checkpoints), any other says what it does instead (a file it writes, a setting, a paid
generation), from ``KINDS`` or, where its effect follows a validated argument, ``ARG_KINDS``: the one table of chips
(no module is imported to read one). ``test_native_approval_kinds`` keeps every tool that can ask in exactly one of
them; a name in none shows no kind chip. The chips are marked for translation here and translated where the card is
drawn (``chat_card_draw``)."""

from importlib import import_module

from .flow_tool_spec import FLOW_USAGE
from .studio_spec import STUDIO_USAGE
from .ui_text import n_

# Tool families whose cards are written by their own module (prefix -> module in this package).
FAMILY_APPROVALS = (("angelo_studio_", "studio_approvals"), ("angelo_flow_", "flow_approvals"),
                    ("angelo_team_", "team_library_approvals"), ("angelo_library_", "library_approvals"),
                    ("angelo_job_", "job_approvals"), ("angelo_app_feature", "app_feature_approvals"),
                    ("angelo_engine_link", "engine_link_tool_approvals"), ("angelo_download", "download_approvals"),
                    ("angelo_engine_fix", "engine_fix_approvals"), ("angelo_engine_export", "engine_export_ui"),
                    ("angelo_context_folder_write", "context_folder_write"),   # A text file in the working folder.
                    ("angelo_attachment_file", "attachment_approvals"))   # This chat's attachment into the scene.


def family_module(name):
    """The module that writes ``name``'s card, or None for a tool ``approvals`` describes itself."""
    for prefix, module in FAMILY_APPROVALS:
        if name.startswith(prefix):
            return import_module("." + module, __package__)
    return None


SCENE = n_("Scene changes")
# The tools whose card asks to change the scene: their chip is "Scene changes", and each takes a mutation checkpoint
# (mutation_checkpoints; test_native_approval_kinds). A script says "Script" and a job "Background job"
# (chat_card_draw); both are listed here too, as they may change it.
SCENE_CHANGES = frozenset({
    "angelo_accept_preview", "angelo_apply_batch", "angelo_apply_recipe", "angelo_create_cube",
    "angelo_set_transform", "angelo_scene_program", "angelo_engine_fix", "angelo_execute_python",
    "angelo_prepare_sculpt", "angelo_sculpt_batch", "angelo_sculpt_program", "angelo_sculpt_region",
    "angelo_sculpt_resolution", "angelo_library_import", "angelo_studio_import_3d", "angelo_workers_merge",
    "angelo_job_start", "angelo_attachment_file"})   # An attachment brought in: a picture packed or a model imported.
FILE_EXPORT = n_("File export")
MEDIA_STUDIO = n_("Media Studio")
FLOWS = n_("Generation Flows")
ENGINE_LINK = n_("Engine link")
# What a card does when it changes no scene, by tool: what it does, never where (a saved document's file tools work in
# the person's project folder, an unsaved one's in the chat's own).
KINDS = {
    "angelo_download": n_("File download"), "angelo_context_folder_write": n_("Working folder"),
    "angelo_web_export": FILE_EXPORT, "angelo_studio_export": FILE_EXPORT,
    "angelo_engine_export": FILE_EXPORT,   # One FBX or glTF for a game engine, read back; the scene doesn't change.
    "angelo_write_file": n_("File write"), "angelo_delete_file": n_("File delete"),
    "angelo_web_preview": n_("Web Preview"),
    "angelo_discard_preview": n_("Preview"),   # Releases a staged preview; nothing committed changes.
    "angelo_memory_update": n_("Project Brief"),
    "angelo_set_workspace_mode": n_("Workspace"),
    "angelo_engine_link": ENGINE_LINK,   # A save or push writes the engine's file, never this scene.
    "angelo_workers_start": n_("Parallel edit"),   # Workers build in files of their own; the merge asks again.
    "angelo_delegate": n_("Collaborator"),
    "angelo_team_library_save": n_("Team upload"),   # Shared with the whole team; Undo doesn't take it back.
    "angelo_studio_generate": MEDIA_STUDIO, "angelo_studio_enhance": MEDIA_STUDIO, "angelo_studio_stop": MEDIA_STUDIO,
    "angelo_studio_create_folder": MEDIA_STUDIO, "angelo_studio_move_asset": MEDIA_STUDIO,
    "angelo_studio_import_image": MEDIA_STUDIO,   # Into the Media Studio library, not the scene.
    "angelo_flow_build": FLOWS, "angelo_flow_choose": FLOWS, "angelo_flow_run": FLOWS,
}
# Tools whose effect follows one validated argument: (field, {value: chip}, chip when the field is absent).
ARG_KINDS = {
    "angelo_team_library_import": ("into", {"SCENE": SCENE, "STUDIO": MEDIA_STUDIO}, SCENE),
    "angelo_app_feature": ("feature", {"ENGINE_LINK": ENGINE_LINK, "MARKUP": n_("Markup")}, None),
}
# Calls that spend API credits or an allowance: their card shows the paid chip (chat_card_draw).
PAID_TOOLS = STUDIO_USAGE | FLOW_USAGE
_UNCLASSIFIED = set()


def approval_kind(name, args=None):
    """The untranslated chip of ``name``'s card: "Scene changes" for ``SCENE_CHANGES``, its own from ``KINDS`` or,
    read from the validated call ``args``, ``ARG_KINDS``. None for a name in neither (a worker's mirror can carry any
    name): the card then shows no kind, never the scene's, and the name is logged once."""
    if name in SCENE_CHANGES:
        return SCENE
    if name in KINDS:
        return KINDS[name]
    if name in ARG_KINDS:
        field, by_value, absent = ARG_KINDS[name]
        value = (args or {}).get(field)
        return absent if value is None else by_value.get(value)
    if name not in _UNCLASSIFIED:
        _UNCLASSIFIED.add(name)
        print("Angelo: no approval kind for", name)
    return None
