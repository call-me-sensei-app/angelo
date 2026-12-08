# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``Region.is_overlapping`` (Angelo's RNA for Blender's ``region->overlap``) says, for every region of every area in
a real window, what ``ED_region_is_overlap`` decides: the 3D view's header with the theme's transparent header and
with an opaque one, and every region with Region Overlap off. ``view_overlap`` reads it to keep cards clear of what
Blender draws over a view and to leave presses there to their region (doc/angelo/ui_kit.rst, "Cards over the 3D
view"; 2.2.0 card-rtl-corner review, SHOULD-1).

The expectation is read from ``ED_region_is_overlap`` itself (``source/blender/editors/screen/area.cc``): each
``case SPACE_*`` lists its overlapping region types; the 3D view's header overlaps while the theme gives it any
transparency; Adjust Last Operation always; nothing else with Region Overlap off. Default startup. Run through
``run_native_suites.py --gui --include test_blender_region_overlap_gui``; check ``region-overlap-gui.json`` for
``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import re
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default Director startup, as people get it (qa_boot waits for it).
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-region-overlap-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "region-overlap-gui.json"
AREA_CC = Path(__file__).resolve().parents[3] / "source/blender/editors/screen/area.cc"
SPACES = {'VIEW_3D': 'VIEW3D', 'IMAGE_EDITOR': 'IMAGE', 'NODE_EDITOR': 'NODE'}   # RNA area type -> SPACE_*.
state = {"phase": "boot", "success": False, "checks": {}, "mismatches": {}}
started = time.monotonic()


def rule():
    """``{SPACE name: {region types}}`` as ``ED_region_is_overlap`` lists them."""
    body = AREA_CC.read_text(encoding="utf-8").split("bool ED_region_is_overlap(", 1)[1].split("\n}\n", 1)[0]
    return {space: set(re.findall(r"RGN_TYPE_(\w+)", block))
            for space, block in re.findall(r"case SPACE_(\w+):(.*?)(?=case SPACE_|default:)", body, re.S)}


def expected(table, area_type, region_type, header_opaque, overlap):
    if region_type == 'HUD':
        return True
    if not overlap:
        return False
    space = SPACES.get(area_type, area_type)
    if space == 'VIEW3D' and region_type == 'HEADER':
        return not header_opaque
    return region_type in table.get(space, set()) - {'HEADER'}


def window():
    return bpy.context.window_manager.windows[0]


def refresh():
    """Blender sets the flag at each area init or region-size update: toggle each 3D view's toolbar twice."""
    for area in window().screen.areas:
        if area.type == 'VIEW_3D':
            space = area.spaces.active
            space.show_region_toolbar = not space.show_region_toolbar
            space.show_region_toolbar = not space.show_region_toolbar
            area.tag_redraw()


def compare(name, table, header_opaque, overlap):
    wrong = []
    for area in window().screen.areas:
        for region in area.regions:
            want = expected(table, area.type, region.type, header_opaque, overlap)
            if region.is_overlapping != want:
                wrong.append("%s/%s: %s, expected %s" % (area.type, region.type, region.is_overlapping, want))
    state["mismatches"][name] = wrong
    state["checks"]["every_region_matches_blender_" + name] = not wrong


def view_header(opaque):
    header = bpy.context.preferences.themes[0].view_3d.space.header
    header[3] = 1.0 if opaque else 0xb3 / 255


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_REGION_OVERLAP_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


STEPS = (   # (name, header opaque, Region Overlap on)
    ("transparent_header", False, True), ("opaque_header", True, True), ("region_overlap_off", False, False),
    ("transparent_header_again", False, True))


def tick():
    try:
        assert time.monotonic() - started < 240, "Region overlap fixture timed out in " + state["phase"]
        if state["phase"] == "boot":
            if not qa_boot.started():
                return .2
            state["table"] = {k: sorted(v) for k, v in rule().items()}
            state["checks"]["the_rule_lists_the_3d_view"] = "VIEW3D" in state["table"]
            state["phase"], state["step"] = "set", 0
            return .1
        name, opaque, overlap = STEPS[state["step"]]
        if state["phase"] == "set":
            view_header(opaque)
            bpy.context.preferences.system.use_region_overlap = overlap
            refresh()
            state["phase"] = "check"
            return .6
        if state["phase"] == "check":
            compare(name, {k: set(v) for k, v in state["table"].items()}, opaque, overlap)
            state["step"] += 1
            if state["step"] >= len(STEPS):
                finish()
                return None
            state["phase"] = "set"
            return .1
    except Exception as error:  # noqa: BLE001 - the suite's report says what failed.
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5)
