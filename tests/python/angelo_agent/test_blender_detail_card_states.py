# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit card's other states in the running app: nothing to work on, a refusal, Arabic, 2x and 4x scale.

Real default startup (Director Mode with the chat); no provider, account or network. Checked against
doc/angelo/detail_kit.rst, "The card":

* no mesh active: the Panels page says to make one active, and Add is off;
* one object selected: the Cables page says to select two or more, and Add is off;
* a refusal: Top Faces on a lid facing down; the card keeps the person's choices and says, in their language, why
  (never the agent's English), and nothing is added;
* Add from Edit Mode and from Sculpt Mode: the mesh is left in Object Mode and one Undo (Ctrl+Z, a real key press)
  takes the panels away;
* Arabic (right to left), and the interface at 2x and 4x (4x leaves a few hundred points across, the narrow layout):
  the card fits its 3D view, its title and Add are in the language shown.

The other states are drawn in the look the run started with (its language and scale, so a translated variant of the
suite shows them translated), and that look is restored at the end.

Every state is captured. Run through ``run_native_suites.py --gui --include test_blender_detail_card_states``; check
``detail-card-states.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_look  # noqa: E402  (keep the runner's language and scale)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-card-states"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "detail-card-states.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "texts": {}}
checks = state["checks"]
started = time.monotonic()
LOOK = qa_look.current()
# (name, page, what is active and selected, language, interface scale); None: the starting look's.
STEPS = [("no_mesh", "panels", None, [], None, None),
         ("one_anchor", "cables", None, ["Pole"], None, None),
         ("refusal", "panels", "Lid", ["Lid"], None, None),
         ("edit_undo", "panels", "Hull", ["Hull"], None, None),
         ("sculpt_undo", "panels", "Hull", ["Hull"], None, None),
         ("arabic", "panels", "Hull", ["Hull"], "ar_EG", None),
         ("scale2", "panels", "Hull", ["Hull"], None, 2.0),
         ("scale4", "cables", None, ["Pole", "Post"], None, 4.0)]
MODES = {"edit_undo": "EDIT", "sculpt_undo": "SCULPT"}   # Add from another mode, then one real Ctrl+Z.


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def card():
    from angelo_agent import card_host
    return card_host.active_card()


def plan():
    from angelo_agent import card_host
    return card_host._active.plan


def texts():
    ops = plan().ops
    paragraphs = [op[1] for op in ops if op[0] in {"text", "mono"}]
    buttons = [" ".join(op[2].split()) for op in ops if op[0] == "button"]
    return paragraphs, buttons


def contains_text(lines, text):
    """Check the full wording even when the translated paragraph spans several draw operations."""
    return " ".join(text.split()) in " ".join(" ".join(lines).split())


def live(action, value=None):
    return any(name == action and (value is None or got == value) for _rect, name, got in plan().hits)


def build_scene():
    for obj in list(bpy.context.scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.5))
    bpy.context.active_object.name = "Hull"
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=(4, 0, 2), rotation=(math.pi, 0, 0))
    bpy.context.active_object.name = "Lid"   # Faces down: it has no top faces.
    for name, x in (("Pole", -4.0), ("Post", -6.0)):
        bpy.ops.mesh.primitive_cylinder_add(radius=0.1, depth=3.0, location=(x, 2.5, 1.5))
        bpy.context.active_object.name = name
    with bpy.context.temp_override(window=window()):
        bpy.ops.ed.undo_push(message="Detail QA scene")


def choose(active, selected):
    bpy.ops.object.select_all(action='DESELECT')
    for name in selected:
        bpy.data.objects[name].select_set(True)
    bpy.context.view_layer.objects.active = bpy.data.objects[active] if active else None


def fits():
    from angelo_agent import card_host
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    x, y, w, h = plan().card
    return x >= 0 and y >= 0 and x + w <= region.width + 1 and y + h <= region.height + 1, \
        [round(v) for v in (x, y, w, h)], [region.width, region.height]


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error))
    qa_look.restore(LOOK)
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, passed in checks.items() if not passed]
    REPORT.write_text(json.dumps(state, indent=1, default=str), encoding="utf-8")
    print("ANGELO_DETAIL_CARD_STATES", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    from angelo_agent import card_host, detail_card
    from angelo_agent.ui_text import iface_
    try:
        assert time.monotonic() - started < 240 * qa_waits.timeout_scale(), "Suite timed out"
        phase = state["phase"]
        if phase == "boot":
            if not qa_boot.started():
                return .3
            build_scene()
            state.update(phase="open", step=0)
            return .3
        name, page, active, selected, language, scale = STEPS[state["step"]]
        if phase == "open":
            qa_look.restore(LOOK)
            if language is not None or scale is not None:
                qa_look.apply(language=language, scale=scale)
            choose(active, selected)
            with bpy.context.temp_override(window=window()):
                if name in MODES:
                    bpy.ops.object.mode_set(mode=MODES[name])
                bpy.ops.angelo.detail_card()
            state["phase"] = "shown"
            return .8
        if phase == "shown":
            if not card_host.is_active("detail_kit") or plan() is None:
                return .2
            if card().page != page:
                card().act("page", page, card_host.Host(card_host._active))
                return .5
            if name in MODES and card().result is None:
                card().act("apply", "panels", card_host.Host(card_host._active))
                return .8
            if name == "refusal" and not card().error:
                card().act("faces", "FACING", card_host.Host(card_host._active))
                card().act("apply", "panels", card_host.Host(card_host._active))
                return .5
            ok, rect, region = fits()
            checks[name + "_fits_its_view"] = ok
            shown, buttons = texts()
            state["texts"][name] = shown + buttons
            if name == "no_mesh":
                checks["no_mesh_says_why_and_add_is_off"] = contains_text(shown, iface_(detail_card.NO_MESH)) \
                    and not live("apply", "panels")
            elif name == "one_anchor":
                checks["one_anchor_says_why_and_add_is_off"] = contains_text(shown, iface_(detail_card.NO_ANCHORS)) \
                    and not live("apply", "cables")
            elif name in MODES:
                hull, mode = bpy.data.objects["Hull"], name.split("_")[0]
                checks[mode + "_add_left_object_mode"] = hull.mode == "OBJECT" and len(hull.modifiers) == 1
                state["phase"] = "undo_key"
                capture("detail-state-%s-add.png" % mode)
                card().act("close", None, card_host.Host(card_host._active))
                return .5
            elif name == "refusal":
                lid = bpy.data.objects["Lid"]
                sentence = iface_(detail_card.REFUSALS["no_faces"], name="Lid")
                checks["refusal_is_the_persons_sentence"] = card().error == sentence and \
                    "choose other faces or loosen the angle" not in card().error
                checks["refusal_adds_nothing"] = not lid.modifiers
                checks["refusal_keeps_the_choice"] = card().state["faces"] == "FACING" and card().result is None
            else:
                title = iface_(detail_card.TITLE)
                add = iface_(detail_card.ADD_CABLES if page == "cables" else detail_card.ADD_PANELS)
                checks[name + "_title_and_add_shown"] = contains_text(shown, title) and \
                    " ".join(add.split()) in buttons and live("apply", page)
                if name == "arabic":
                    checks["arabic_is_translated"] = title != detail_card.TITLE and add != detail_card.ADD_PANELS
            state.setdefault("rects", {})[name] = {"card": rect, "region": region}
            capture("detail-state-%s.png" % name)
            card().act("close", None, card_host.Host(card_host._active))
            state["phase"] = "closed"
            return .4
        if phase == "undo_key":
            area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
            for value in ('PRESS', 'RELEASE'):
                window().event_simulate(type='Z', value=value, ctrl=True, x=area.x + area.width // 2,
                                        y=area.y + area.height // 2)
            state["phase"] = "undone"
            return 1.0
        if phase == "undone":
            hull, mode = bpy.data.objects.get("Hull"), name.split("_")[0]
            checks["one_undo_removes_%s_mode_panels" % mode] = hull is not None and not hull.modifiers
            capture("detail-state-%s-undone.png" % mode)
            state["phase"] = "closed"
            return .3
        if phase == "closed":
            if card_host.is_active("detail_kit"):
                return .2
            state["step"] += 1
            if state["step"] < len(STEPS):
                state["phase"] = "open"
                return .3
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5)
