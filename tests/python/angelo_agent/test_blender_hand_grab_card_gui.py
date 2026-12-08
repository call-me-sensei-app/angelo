# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Hand Grab card in a real window (doc/angelo/hand_grab.rst).

Real default startup (Director). The card is answered with simulated clicks at its drawn rectangles. Covered, each
with a screenshot:

* clicking the chat's +, the Rig tile and its Hand Grab row opens the corner card on a skinned hand with a rod
  selected; the card draws the armature's and the prop's names, with Apply on;
* Right, then Apply: the fingers close on the rod, the card draws a positive wrapped-digit count and the depth, and
  measured independently (Blender's own BVH of the rod against the evaluated skin, fingers and palm told by their
  vertex groups) at least two fingers touch the rod and no finger or palm vertex is deeper than 0.05 finger radii
  (the clearance's bound); one Undo returns every bone's full transform;
* from a non-rest pose, a rod through the palm: the card draws a new refusal naming the palm (translated) with a
  measured depth, every bone's transform unchanged;
* a Mirror modifier on the skin: the card draws a new refusal naming the modifier, every transform unchanged;
* from a verified grasp, Release turns the clearance off and Apply opens the hand; Done closes the card and the
  released pose stays, the rig and skin visible in the window's view layer.

Run through ``run_native_suites.py --gui --include test_blender_hand_grab_card_gui``; receipt
``hand-grab-card-gui.json``. No provider, account or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-hand-grab-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
for name, folder in (("ANGELO_STATE_DIR", "state"), ("ANGELO_CONNECTIONS_DIR", "accounts"),
                     ("ANGELO_LIBRARY_DIR", "library")):
    os.environ.setdefault(name, str(OUT / folder))   # run_native_suites sets them before the add-on starts.
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')
REPORT = OUT / "hand-grab-card-gui.json"
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.edit.use_global_undo = True
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, details = state["checks"], state["details"]
started = time.monotonic()
CLEARANCE_MM = 1.0   # the card's default preset
ALLOWED_R = 0.05 + 1e-3   # the bound for a nonnegative clearance (doc/angelo/hand_grab.rst), plus float slack
BAND_R = 0.2   # how near a finger must come to touch (finger radii past the clearance)

from bevel_card_qa import click, main_window, override  # noqa: E402  (any kit card, by its drawn rectangles)
import bevel_card_qa as qa  # noqa: E402
import hand_fixture_scenes as scenes  # noqa: E402
import hand_fixtures as fixtures  # noqa: E402
import hand_grab_placements as placements  # noqa: E402


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        details[name] = detail
    return bool(value)


def capture(name):
    qa.capture(OUT, state["screenshots"], name)
    check("screenshot_" + name, Path(state["screenshots"][-1]).is_file())


def card():
    from angelo_agent import card_host
    shown = card_host.active_card()
    return shown if shown is not None and shown.kind == "hand_grab" else None


class _Win:
    scene = property(lambda self: bpy.context.scene)
    view_layer = property(lambda self: bpy.context.view_layer)


def rig():
    from angelo_agent.rig_read import Rig
    return Rig.of(_Win(), bpy.data.objects["Card hand rig"], bpy.data.objects["Card hand skin"], {})


def pose_key():
    """Every bone's full transform (location, rotation, scale: its matrix_basis), rounded."""
    return [(pb.name, tuple(round(v, 6) for row in pb.matrix_basis for v in row))
            for pb in bpy.data.objects["Card hand rig"].pose.bones]


def plan_text():
    """Every text the card draws now, joined: text runs, and the titles and bodies of its kit components (a notice
    draws the card's status or refusal)."""
    plan = qa.plan()
    if plan is None:
        return ""
    found = []
    for op in plan.ops:
        if op[0] in ("text", "mono") and isinstance(op[1], str):
            found.append(op[1])
        elif op[0] == "kit" and len(op) > 3 and isinstance(op[3], dict):   # ("kit", name, rect, params, ...)
            found.extend(str(op[3][key]) for key in ("title", "body") if op[3].get(key))
    return " ".join(found)


def turned():
    read = rig()
    hs = read.skins[0]
    names = [read.skeleton.names[j] for d in hs.hand.digits for j in d.joints]
    arm = bpy.data.objects["Card hand rig"]
    return sum(arm.pose.bones[n].matrix_basis.to_quaternion().angle > 1e-3 for n in names)


def make_rod(verts, tris, name):
    world = bpy.data.objects["Card hand rig"].matrix_world
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(world @ Vector(v)) for v in verts], [], tris.tolist())
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def select(*objects):
    window = main_window()
    for obj in bpy.context.scene.objects:
        obj.select_set(False, view_layer=window.view_layer)
    for obj in objects:
        obj.select_set(True, view_layer=window.view_layer)
    window.view_layer.objects.active = bpy.data.objects["Card hand rig"]
    window.view_layer.update()


def measured(rod):
    """Independently of the add-on: (deepest finger or palm vertex inside ``rod``, fingers touching it) in finger
    radii on the skin Blender evaluates. Fingers and palm by the vertex group weighting each vertex most (bone names
    of the fixture), signed distance by Blender's own BVH of the closed rod (outward normals); the finger radius and
    the clearance in finger radii from the scene's millimetres."""
    from mathutils.bvhtree import BVHTree
    window = main_window()
    deps = window.view_layer.depsgraph
    skin = bpy.data.objects["Card hand skin"]
    ev = skin.evaluated_get(deps).to_mesh()
    world = np.array(skin.matrix_world)
    co = np.array([v.co for v in ev.vertices]) @ world[:3, :3].T + world[:3, 3]
    skin.evaluated_get(deps).to_mesh_clear()
    names = {g.index: g.name for g in skin.vertex_groups}
    owner = []
    for v in skin.data.vertices:
        best = max(v.groups, key=lambda g: g.weight, default=None)
        owner.append(names.get(best.group, "") if best is not None else "")
    tree = BVHTree.FromObject(rod, deps)
    radius = rig().skins[0].finger_radius * float(np.max(np.linalg.svd(np.array(
        bpy.data.objects["Card hand rig"].matrix_world)[:3, :3], compute_uv=False)))
    clearance = CLEARANCE_MM / 1000.0 / float(bpy.context.scene.unit_settings.scale_length or 1.0) / radius
    deepest, gaps = 0.0, {}
    for point, part in zip(co, owner):
        if not part.startswith("RightHand"):
            continue
        hit = tree.find_nearest(Vector(point))
        if hit[0] is None:
            continue
        signed = (Vector(point) - hit[0]).dot(hit[1]) / radius
        digit = part[len("RightHand"):].rstrip("0123456789") or "Palm"
        deepest = max(deepest, -signed)
        gaps[digit] = min(gaps.get(digit, 1e9), signed)
    touching = sorted(d for d, gap in gaps.items() if d != "Palm" and gap <= clearance + BAND_R)
    state["mm_per_r"] = radius * 1000.0 * float(bpy.context.scene.unit_settings.scale_length or 1.0)
    details.setdefault("measured", []).append({"deepest_r": round(deepest, 4), "gaps_r": {
        d: round(g, 4) for d, g in gaps.items()}, "clearance_r": round(clearance, 4)})
    return deepest, touching


def drawn():
    """[(action, value)] the card draws now (its hit rectangles)."""
    plan = qa.plan()
    return [(action, value) for _rect, action, value in (plan.hits if plan else ())]


def choose(group, value):
    """Pick ``value`` for ``group`` as a person does: click it when the card draws it inline, else open the list."""
    details.setdefault("drawn", drawn())
    if (group, value) in drawn():
        click(group, value)
        state["pending_choice"] = None
    else:
        click("choice_open", group)
        state["pending_choice"] = (group, value)


# Each step returns True when it is done; the next step runs on the next tick.
def step_boot():
    import addon_utils
    if not addon_utils.check("angelo_agent")[1]:
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    return True


def step_settle():
    if not (qa_boot.started() and any(a.type == 'VIEW_3D' for a in main_window().screen.areas)):
        return False
    from angelo_agent import director
    check("runs_in_director", director.is_director(main_window()))
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    bones = fixtures.hand_bones(side="Right", roll_seed=1)
    arm = scenes._armature([bones], name="Card hand rig")
    skin = scenes._metaball_hand(bones, "Card hand skin", 0.0075, 0.024)
    skin.select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    with override():
        bpy.ops.object.parent_set(type='ARMATURE_AUTO')
    bpy.context.view_layer.update()
    read = rig()
    hs = read.skins[0]
    verts, tris = placements.prop_mesh("cylinder", read.skeleton, hs.hand, hs, 0.06, 0.44, 0.39, 1.37)
    make_rod(verts, tris, "Card rod")
    centre, along, normal, across = placements.hand_frame(read.skeleton, hs.hand)
    palm = placements.cylinder(centre - along * 0.03, across, 0.02, 0.3)   # through the palm
    make_rod(palm[0], palm[1], "Card palm rod").hide_set(True)
    qa.frame([skin, bpy.data.objects["Card rod"]], zoom=-1)   # the hand and rod large beside the card
    select(arm, bpy.data.objects["Card rod"])
    with override():
        bpy.ops.ed.undo_push(message="Build the hand")
    state["rest"] = pose_key()
    return True


def _chat():
    from angelo_agent import chat_view, console, live_windows
    area = next((a for a in live_windows.areas(main_window()) if console.is_chat(a)), None)
    if area is None:
        return None, {}
    return next(r for r in area.regions if r.type == 'WINDOW'), chat_view._views.get(area.session_uid, {})


def step_open():
    """Click the chat's + button as a person does."""
    import qa_input
    region, view = _chat()
    rect = next((r for r, action, _v in view.get("hits", ()) if action == "attach"), None)
    if rect is None:
        details["waiting_for_plus"] = True
        return False
    qa_input.press(main_window(), *qa_input.chat_point(region, rect))
    state["route"] = []
    return True


def step_menu():
    """The Rig tile, then the Hand Grab row (qa_plus_menu: a person's next step from the last draw)."""
    import qa_input
    import qa_plus_menu
    from angelo_agent import chat_destinations
    region, view = _chat()
    kind, rect = qa_plus_menu.step(view, "popup_add_open", "hand_grab", group=chat_destinations.RIG_GROUP)
    if kind != "wait":
        state["route"].append(kind)
    details["plus_route"] = state["route"]
    if kind == "missing":
        raise AssertionError(qa_plus_menu.miss(view, "popup_add_open", "hand_grab", group=chat_destinations.RIG_GROUP))
    if kind in ("open", "back", "click"):
        qa_input.press(main_window(), *qa_input.chat_point(region, rect))
    elif kind in ("scroll", "scroll_up"):
        x, y = qa_input.chat_point(region, rect)
        for value in ('PRESS', 'RELEASE'):
            main_window().event_simulate(type='WHEELDOWNMOUSE' if kind == "scroll" else 'WHEELUPMOUSE', value=value,
                                         x=x, y=y)
    return kind == "click"


def step_found():
    shown = card()
    if shown is None or qa.plan() is None:   # the host draws it on its own: nothing pumped here
        return False
    check("plus_menu_opens_the_card_through_rig", "open" in state["route"] and state["route"][-1] == "click",
          state["route"])
    text = plan_text()
    check("card_draws_the_armature_and_prop", "Card hand rig" in text and "Card rod" in text, text[:400])
    check("apply_is_on", shown.ready(shown.source.snapshot()) and ("apply", None) in drawn())
    capture("1-opened.png")
    choose("side", "RIGHT")
    return True


def step_choice():
    pending = state.pop("pending_choice")
    if pending is not None:
        click(*pending)
    return True


def status_text(shown):
    return shown.status[1] if isinstance(shown.status, tuple) else (shown.status or "")


def apply_now():
    """Click Apply, remembering the pose and the card's notices just before it."""
    shown = card()
    state["before"], state["notice"] = pose_key(), (status_text(shown), shown.error)
    click("apply")


def drawn_notices(kind):
    """The titles of the notice components of ``kind`` ("success" or "error") the card draws now."""
    plan = qa.plan()
    return [str(op[3].get("title")) for op in (plan.ops if plan else ())
            if op[0] == "kit" and op[1] == "notice" and len(op) > 3 and isinstance(op[3], dict)
            and op[3].get("kind") == kind]


def fresh(shown, kind):
    """The card's ``kind`` field ("status" or "error") changed since Apply and is not empty, and the card draws it in
    a notice of the matching kind (success or error) now (it lands on the next layout): else redraw and wait (a
    notice never drawn fails the suite at its time limit)."""
    before = state["notice"][0 if kind == "status" else 1]
    notice = status_text(shown) if kind == "status" else shown.error
    if not notice or notice == before or notice not in drawn_notices("success" if kind == "status" else "error"):
        redraw()
        return False
    return True


def step_apply():
    check("right_hand_chosen", card().side == "RIGHT")
    apply_now()
    return True


def step_applied():
    from angelo_agent import hand_grab_ops
    from angelo_agent.hand_grab_ui import format_status
    shown = card()
    if not fresh(shown, "status"):
        return False
    receipt = hand_grab_ops.last_result() or {}
    digits = int(receipt.get("contacted_digits", 0) or 0)
    expected = format_status(receipt)   # the localized count and depth fields of what the grab measured
    check("card_draws_a_positive_wrapped_count", not shown.error and digits >= 1 and status_text(shown) == expected,
          {"status": status_text(shown), "expected": expected, "digits": digits})
    check("fingers_closed_on_the_rod", turned() >= 3, turned())
    depth, touching = measured(bpy.data.objects["Card rod"])
    check("fingers_touch_the_rod_measured_independently", len(touching) >= 2, touching)
    check("no_vertex_past_the_clearance_measured_independently", depth <= ALLOWED_R, depth)
    check("wrap_plan_offers_the_clearance", any(a == "clearance" or (a == "choice_open" and v == "clearance")
                                                for a, v in drawn()), drawn())
    capture("2-wrapped.png")
    with override():
        state["undo"] = sorted(bpy.ops.ed.undo())
    return True


def step_undone():
    check("one_undo_succeeds", state["undo"] == ["FINISHED"], state["undo"])
    check("one_undo_returns_every_transform", pose_key() == state["before"])
    capture("2b-undone.png")
    # A pose that is not the rest pose: a refusal must leave it exactly, never reset it.
    arm = bpy.data.objects["Card hand rig"]
    for pb in arm.pose.bones:
        if pb.name.startswith("RightHandThumb"):
            pb.rotation_mode = 'QUATERNION'
            pb.rotation_quaternion = (0.995, 0.0, 0.0998, 0.0)
        if pb.name == "RightHand":
            pb.location = (0.001, 0.0, 0.0)
    bpy.context.view_layer.update()
    rod, palm = bpy.data.objects["Card rod"], bpy.data.objects["Card palm rod"]
    rod.hide_set(True)
    palm.hide_set(False)
    select(bpy.data.objects["Card hand rig"], palm)
    return True


def redraw():
    for area in main_window().screen.areas:
        area.tag_redraw()


def step_palm_apply():
    if "Card palm rod" not in plan_text():   # the card's plan follows the selection before Apply
        redraw()
        return False
    apply_now()
    return True


def step_refused():
    import re
    shown = card()
    if not fresh(shown, "error"):
        return False
    from angelo_agent.hand_grab_verdict import PART_NAMES
    palm = bpy.app.translations.pgettext_iface(PART_NAMES["palm"])
    from angelo_agent.hand_grab_verdict import PAST_CLEARANCE
    # The depth field of the verdict's own translated sentence (its unit and sign are the template's).
    template = re.escape(bpy.app.translations.pgettext_iface(PAST_CLEARANCE))
    pattern = template.replace(re.escape("{depth}"), r"(?P<depth>\d+[.,]\d+)").replace(re.escape("{parts}"), "(.+)")
    found = re.fullmatch(pattern, shown.error)
    reported = float(found.group("depth").replace(",", ".")) if found else None
    deepest, _ = measured(bpy.data.objects["Card palm rod"])   # the pose stands as it was: measured here, apart
    independent = deepest * state["mm_per_r"]
    # The unit, apart from the template it came from: whenever the refusal is the untranslated source sentence (an
    # English run, or a build without translations), millimetres right after the depth, literally.
    source = bpy.app.translations.pgettext_iface(PAST_CLEARANCE) == PAST_CLEARANCE
    after = shown.error[found.end("depth"):found.end("depth") + 3] if found is not None else ""
    in_mm = found is not None and (after == " mm" if source else True)
    check("refusal_depth_is_in_millimetres", in_mm, {"error": shown.error, "literal_unit_checked": source,
                                                     "after_depth": after})
    check("through_the_palm_refused_naming_the_palm_and_depth", palm in shown.error and reported is not None
          and reported > 0.0 and abs(reported - independent) <= max(0.1 * independent, 0.5),
          {"error": shown.error, "palm": palm, "reported_mm": reported, "measured_mm": round(independent, 3)})
    check("refusal_leaves_every_transform", pose_key() == state["before"])
    capture("3-refused-palm.png")
    bpy.data.objects["Card palm rod"].hide_set(True)
    rod = bpy.data.objects["Card rod"]
    rod.hide_set(False)
    mod = bpy.data.objects["Card hand skin"].modifiers.new("Card mirror", "MIRROR")
    # On stacks, a far Mirror succeeds; place its plane through the index finger so the copy lands against the hand.
    hs = rig().skins[0]
    k = next(i for i, d in enumerate(hs.hand.digits) if d.role == "index")
    plane = bpy.data.objects.new("Card mirror plane", None)
    bpy.context.scene.collection.objects.link(plane)
    plane.location = bpy.data.objects["Card hand rig"].matrix_world @ Vector(hs.skin.rest[hs.part_vertices(k)].mean(axis=0))
    mod.mirror_object = plane
    select(bpy.data.objects["Card hand rig"], rod)
    return True


def step_mirror_apply():
    if "Card rod" not in plan_text() or "Card palm rod" in plan_text():
        redraw()
        return False
    apply_now()
    return True


def step_blocked():
    shown = card()
    if not fresh(shown, "error"):
        return False
    check("unverifiable_stack_refused_naming_the_modifier", bool(shown.error) and "Card mirror" in shown.error
          and "Card mirror" in plan_text(), shown.error)
    check("blocked_leaves_every_transform", pose_key() == state["before"])
    capture("4-refused-modifier.png")
    skin = bpy.data.objects["Card hand skin"]
    skin.modifiers.remove(skin.modifiers["Card mirror"])
    bpy.data.objects.remove(bpy.data.objects["Card mirror plane"])
    arm = bpy.data.objects["Card hand rig"]
    for pb in arm.pose.bones:   # back to rest for a verified grasp to release
        pb.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    apply_now()   # wrap again
    return True


def step_grasped():
    shown = card()
    if not fresh(shown, "status"):
        return False
    depth, touching = measured(bpy.data.objects["Card rod"])
    state["grasp"] = turned()
    check("grasp_before_release_verified", not shown.error and state["grasp"] >= 3 and len(touching) >= 2
          and depth <= ALLOWED_R, {"turned": state["grasp"], "touching": touching, "depth": depth})
    choose("mode", "RELEASE")
    return True


def step_release():
    from angelo_agent.hand_grab_card import RELEASE_LINE
    shown = card()
    releasing = bpy.app.translations.pgettext_iface(RELEASE_LINE).replace("{armature}", "Card hand rig")
    clearance = any(a == "clearance" or (a == "choice_open" and v == "clearance") for a, v in drawn())
    if shown.mode != "RELEASE" or releasing not in plan_text() or clearance:   # one drawn plan: Release, no clearance
        redraw()
        return False
    check("release_turns_the_clearance_off", True)
    apply_now()
    return True


def step_released():
    shown = card()
    if not fresh(shown, "status"):
        return False
    from angelo_agent import hand_grab_ops
    from angelo_agent.hand_grab_ui import format_status
    receipt = hand_grab_ops.last_result() or {}
    check("release_applies", not shown.error and receipt.get("mode") == "RELEASE"
          and status_text(shown) == format_status(receipt), {"status": status_text(shown), "receipt_mode": receipt.get("mode")})
    check("release_opens_the_hand", turned() < state["grasp"] and pose_key() != state["before"],
          {"grasp": state["grasp"], "now": turned()})
    state["released"] = pose_key()
    capture("5-released.png")
    click("done")
    return True


def step_closed():
    if card() is not None:
        return False
    check("done_closes_the_card", True)
    layer = main_window().view_layer
    shown = [name for name in ("Card hand rig", "Card hand skin")
             if name in layer.objects and layer.objects[name].visible_get(view_layer=layer)]
    check("the_window_keeps_the_rig_and_skin_visible", len(shown) == 2, shown)
    check("the_released_pose_stays", pose_key() == state["released"])
    capture("6-closed.png")
    return True


STEPS = [step_boot, step_settle, step_open, step_menu, step_found, step_choice, step_apply, step_applied,
         step_undone, step_palm_apply, step_refused, step_mirror_apply, step_blocked, step_grasped, step_choice,
         step_release, step_released, step_closed]


def finish(error=None):
    if error is not None:
        state["error"] = "".join(traceback.format_exception(error))
    state["failed"] = [name for name, passed in checks.items() if not passed]
    state["success"] = error is None and bool(checks) and not state["failed"]
    state["phase"] = "complete" if error is None else state["phase"]
    state["seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=1, default=str), encoding="utf-8")
    print("ANGELO_HAND_GRAB_CARD_QA", "PASS" if state["success"] else "FAIL", json.dumps({"failed": state["failed"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    index = state.setdefault("step", 0)
    if time.monotonic() - started > 300:
        finish(TimeoutError("stopped at %s" % STEPS[index].__name__))
        return None
    try:
        state["phase"] = STEPS[index].__name__
        if STEPS[index]():
            state["step"] = index + 1
            if state["step"] == len(STEPS):
                finish()
                return None
    except Exception as error:
        finish(error)
        return None
    return .4


import qa_input  # noqa: E402

bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=1.0)   # an aimed click lands before its effect
