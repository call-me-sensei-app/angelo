# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Translatable UI strings and AI Providers row builders for local ACP coding harnesses. No bpy."""

from . import acp_harness_specs as specs
from .ui_text import iface_, n_

DESCRIPTIONS = {
    "deepseek_harness": n_("Use the models configured in your local DeepSeek Harness CLI."),
    "qwen_code": n_("Use the models configured in your local Qwen Code CLI."),
    "minimax_code": n_("Use the models configured in your local MiniMax Code CLI."),
    "kimi_code": n_("Use the models configured in your local Kimi Code CLI."),
}

CONNECT_LABELS = {
    "deepseek_harness": n_("Connect DeepSeek Harness"),
    "qwen_code": n_("Connect Qwen Code"),
    "minimax_code": n_("Connect MiniMax Code"),
    "kimi_code": n_("Connect Kimi Code"),
}

SETUP_LINES = {
    "deepseek_harness": n_("Install DeepSeek Harness (dsh) and sign in or add credentials in its settings."),
    "qwen_code": n_("Install Qwen Code (qwen) and sign in inside the CLI."),
    "minimax_code": n_("Install MiniMax Code (mcode) and sign in with mcode login."),
    "kimi_code": n_("Install Kimi Code CLI (kimi) and sign in with /login."),
}

ACCOUNT_LABELS = {
    "deepseek_harness": n_("DeepSeek Harness account"),
    "qwen_code": n_("Qwen Code account"),
    "minimax_code": n_("MiniMax Code account"),
    "kimi_code": n_("Kimi Code account"),
}


def connect_rows(coding_records):
    """Unconnected local ACP harness offer rows for Preferences > AI Providers > Coding agents."""
    present = {record["mode"] for record in coding_records}
    rows = []
    if "opencode" not in present:
        rows.append({"kind": "connection", "glyph": "spark", "name": iface_("OpenCode"),
                     "lines": [iface_("Use the models configured in your local OpenCode CLI.")],
                     "buttons": [(iface_("Connect OpenCode"), "connect_opencode", "", "primary")]})
    for mode in specs.HARNESS_MODES:
        if mode in present:
            continue
        spec = specs.spec_for(mode)
        rows.append({
            "kind": "connection",
            "glyph": "spark",
            "name": spec["name"],
            "lines": [iface_(DESCRIPTIONS[mode])],
            "buttons": [(iface_(CONNECT_LABELS[mode]), "connect_acp_harness", mode, "secondary")],
        })
    return rows


def fix_action(record):
    """Configure action for a local ACP harness row when not yet ready, or None."""
    mode = record.get("mode")
    if mode == "opencode":
        return iface_("Configure…"), "connect_opencode", record["id"]
    if specs.is_harness_mode(mode):
        return iface_("Configure…"), "connect_acp_harness", mode
    return None


def row_buttons(record, ready):
    """Ready-state action buttons for a local ACP harness connection row."""
    if not ready:
        return []
    mode = record.get("mode")
    if mode == "opencode":
        return [(iface_("Configure…"), "connect_opencode", record["id"], "secondary")]
    if specs.is_harness_mode(mode):
        return [(iface_("Configure…"), "connect_acp_harness", mode, "secondary")]
    return []
