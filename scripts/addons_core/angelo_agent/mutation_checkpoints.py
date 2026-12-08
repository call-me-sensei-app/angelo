# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which approved tool calls take a mutation checkpoint before they run (``controller.requires_mutation_checkpoint``):
scene and file edits do; private notes, UI, paid monitoring and the Media Studio library do not. One function both the
controller and ``approval_families``' scene chip are checked against (test_native_approval_kinds), so a card that says
"Scene changes" is one the controller treats as a scene edit."""

from . import context_folder_write
from .flow_tool_spec import FLOW_USAGE
from .studio_spec import STUDIO_NAMES
from .tool_specs import READ_ONLY_TOOLS

# Writing tools that edit neither the scene nor the chat's files.
NO_CHECKPOINT = frozenset({"angelo_memory_update", "angelo_discard_preview", "angelo_set_workspace_mode",
                           "angelo_workers_start", "angelo_web_preview", "angelo_app_feature", "angelo_engine_link",
                           "angelo_download", context_folder_write.TOOL}) | FLOW_USAGE   # A flow run edits only its own nodes.
# The Media Studio tools that still checkpoint: one puts a model into the scene, one writes a file.
STUDIO_CHECKPOINTED = frozenset({"angelo_studio_import_3d", "angelo_studio_export"})


def takes_checkpoint(name):
    """True when an approved call of ``name`` edits the scene or the chat's files."""
    if name in READ_ONLY_TOOLS or name in NO_CHECKPOINT:
        return False
    return (name not in STUDIO_NAMES and name != "angelo_team_library_save") or name in STUDIO_CHECKPOINTED
