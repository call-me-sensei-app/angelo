# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The window's own tooltip in background mode: every call is a no-op, never a crash (the review of 6254b053a1c, MUST-1).

A file's windows exist in background mode (and in headless sessions) without an operating-system window, so with no
pointer state: ``Window.tooltip_request`` read it and segfaulted. Here every window of the startup file is asked to
show, renew and withdraw a tooltip with rects inside, outside and at the ends of the int range, and
``tooltip_rect`` is read. A background window can read the global font style but refuses the resize seam even
with event simulation enabled. Run through run_native_suites.py --include test_blender_window_tooltip_background.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-window-tooltip-background-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"success": False, "checks": {}, "details": {}}
EDGE = 2 ** 31 - 1

try:
    windows = list(bpy.context.window_manager.windows)
    REPORT["details"]["windows"] = len(windows)
    REPORT["checks"]["background"] = bpy.app.background
    # The resize refusal below must hold WITH event simulation on (native_suite_manifest: event_simulate=True), never
    # only because it was off.
    REPORT["checks"]["event_simulation_is_on"] = bool(bpy.app.use_event_simulate)
    REPORT["checks"]["has_a_window"] = bool(windows)
    styles = bpy.context.preferences.ui_styles
    style = styles[0].tooltip if styles else None
    expected_font = (style.points, style.character_weight) if style else (0, 0)
    for index, window in enumerate(windows):
        for rect in ((0, 0, 9, 9), (-EDGE, -EDGE, EDGE, EDGE), (EDGE, EDGE, EDGE, EDGE), (10, 10, 0, 0)):
            for immediate in (False, True):
                window.tooltip_request(text="Background", rect=rect, immediate=immediate)
            window.tooltip_request(text="", rect=rect)
        REPORT["checks"]["window_%d_shows_no_tooltip" % index] = tuple(window.tooltip_rect()) == (0, 0, 0, 0)
        REPORT["checks"]["window_%d_has_no_drawable_tooltip_font" % index] = (
            tuple(window.tooltip_measure("Background")) == (0, 0))
        REPORT["checks"]["window_%d_reads_global_tooltip_font" % index] = (
            tuple(window.tooltip_font_style())[:2] == expected_font)
        REPORT["checks"]["window_%d_refuses_native_resize" % index] = (
            window.tooltip_resize_simulate(400, 300) is False)
    REPORT["success"] = all(REPORT["checks"].values())
except Exception:   # noqa: BLE001 - the receipt says why.
    REPORT["error"] = traceback.format_exc()
(OUT / "window-tooltip-background.json").write_text(json.dumps(REPORT, indent=2))
print(json.dumps(REPORT)[:2000])
sys.exit(0 if REPORT["success"] else 1)
