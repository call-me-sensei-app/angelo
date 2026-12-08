# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Generation Flow step's state as words and an icon, moved out of ``flow_host`` (which re-exports them, so its
callers are unchanged) to keep it within the module size limit. No Blender dependency."""

LABELS = {"READY": "Ready", "PARTIAL": "Some variants ready", "MISSING": "Not generated yet",
          "STALE": "Out of date", "WAITING": "Waiting for inputs", "RUNNING": "Generating…",
          "FAILED": "Failed", "BLOCKED": "Can't run", "STOPPED": "Stopped"}
ICONS = {"READY": 'CHECKMARK', "PARTIAL": 'INFO', "MISSING": 'DOT', "STALE": 'FILE_REFRESH',
         "WAITING": 'TIME', "RUNNING": 'SORTTIME', "FAILED": 'ERROR', "BLOCKED": 'CANCEL', "STOPPED": 'PAUSE'}


def reason_lines(reason, width):
    """A state's reason split into lines of about ``width`` characters, at most three."""
    if not reason:
        return []
    lines, current = [], ""
    for word in reason.split():
        if current and len(current) + 1 + len(word) > width:
            lines.append(current)
            current = word
        else:
            current = (current + " " + word).strip()
    lines.append(current)
    return lines[:3]


def state_label(state):
    label = LABELS.get(state["state"], state["state"].title())
    return label + (": " + state["reason"] if state.get("reason") else "")


def state_icon(name):
    return ICONS.get(name, 'DOT')
