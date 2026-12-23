# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The External AI apps card's own marks as data, apart from the GPU drawing code, so the card's rows and its
host tests can check them without ``gpu`` (``providers_page_draw.glyph`` draws them)."""

# Polylines on a 12-unit grid (y up) for the External AI apps card's tiles (providers_page_external.APP_GLYPHS): a
# prompt for Claude Code, braces for Codex, a chat bubble for Claude Desktop, a pointer for Cursor, a code window for
# VS Code and a plug for any other MCP app, so no two rows share a mark (UI/UX audit 2.2.0, MP-3).
APP_STROKES = {
    "app_prompt": (((1.5, 9), (5, 6), (1.5, 3)), ((6.5, 2.5), (11, 2.5))),
    "app_braces": (((5, 11), (3.8, 10), (3.8, 7), (2.5, 6), (3.8, 5), (3.8, 2), (5, 1)),
                   ((7, 11), (8.2, 10), (8.2, 7), (9.5, 6), (8.2, 5), (8.2, 2), (7, 1))),
    "app_chat": (((1, 4), (1, 10.5), (11, 10.5), (11, 4), (5.5, 4), (2.5, 1.2), (3, 4), (1, 4)),),
    "app_pointer": (((3, 11), (3, 2.5), (5.4, 4.9), (9.4, 6.6), (3, 11)), ((5.4, 4.9), (7.4, 1.2))),
    "app_code": (((1, 1), (11, 1), (11, 11), (1, 11), (1, 1)), ((1, 8.6), (11, 8.6)),
                 ((4.6, 6.6), (3, 4.8), (4.6, 3)), ((7.4, 6.6), (9, 4.8), (7.4, 3))),
    "app_plug": (((4.5, 11), (4.5, 8.5)), ((7.5, 11), (7.5, 8.5)), ((3, 8.5), (9, 8.5), (9, 5.5), (7.5, 4),
                                                                      (4.5, 4), (3, 5.5), (3, 8.5)), ((6, 4), (6, 1))),
    "app_deepseek": (((2, 6), (6, 10.5), (10, 6), (6, 1.5), (2, 6)), ((4.5, 6), (6, 7.8), (7.5, 6))),
    "app_qwen": (((6, 10.5), (10, 6.5), (6, 2.5), (2, 6.5), (6, 10.5)), ((7.5, 4), (10.5, 1))),
    "app_minimax": (((1.5, 2.5), (1.5, 9.5), (4.5, 5.5), (7.5, 9.5), (7.5, 2.5)), ((9.5, 2.5), (9.5, 9.5))),
    "app_kimi": (((2.5, 1.5), (2.5, 10.5)), ((9.5, 10.5), (2.5, 6), (9.5, 1.5))),
}
