# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Why Connect left an app's settings unchanged, in words translated where the card shows them
(``external_setup.failure_line``). Never an operating system's or another program's own words: those go to the
system console (UI audit 2.2.0, MW-4b; doc/angelo/external_mcp.rst)."""

from .ui_text import n_

SETTINGS_FORM = n_("{app}'s settings file is not in a form Angelo can edit safely.")
FILE_FORM = n_("{file} is not in a form Angelo can edit safely.")
CLI_MISSING = n_("Claude Code's command (claude) was not found.")
NODE_MISSING = n_("Node.js was not found, and Claude Code was installed with npm, which needs Node.js to run.")
PROGRAM_FAILED = n_("{program} stopped with an error while adding Angelo ({details}).")
AGENT_CHANGED = n_("An agent script wrote or named {path}, so Angelo won't start it. Check it (reinstall it if in "
                   "doubt), then choose its folder in Preferences > Forget Agent Changes in a Folder…")
RUN_CHANGED = n_("{path} changed on disk after Angelo recorded it (an update, for example). Restart Angelo to use it.")
RUN_UNKNOWN = n_("Angelo starts only installed programs, programs on PATH or ones you chose, and {path} is none of "
                 "these. Reinstall it with its official installer, then try again.")


def refused_start(error, fallback):
    """The translated sentence for C's refusal to start a program (``owned_paths.require_runnable``), by its cause;
    ``None`` for any other error."""
    from . import owned_paths
    from .display_text import Text
    template = {owned_paths.RUN_AGENT_CHANGE: AGENT_CHANGED, owned_paths.RUN_CHANGED: RUN_CHANGED,
                owned_paths.RUN_UNKNOWN: RUN_UNKNOWN}.get(getattr(error, "run_refusal", None))
    path = getattr(error, "program_path", None) or getattr(error, "filename", None) or fallback   # Ours, else the OS's.
    return Text(template, path=path) if template else None
