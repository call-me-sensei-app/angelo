# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers on Rigify in a background Blender (doc/angelo/rigging.rst, "Rig from Markers"), on standing characters built from
known joints (``rig_auto_shapes``: one development shape, two held-out shapes facing -X and +X):

* ``angelo.auto_rig`` finishes; Rigify's rig exists, its metarig is kept and hidden; every vertex is weighted.
* **The rig check is the oracle**: its role map (``skeleton_check``, found by layout, never by name) finds every body
  role on the generated rig, and each role's joint sits within 3% of height of the true joint.
* **The skin follows the rig**: the rig's root raised 0.2 m raises the whole mesh 0.2 m (to 1%).
* **Remeshed stand-in**: ``skin='PROXY'`` weights every vertex through a voxel-remeshed copy, which is gone after.
* **Placed markers win**: a wrist marker moved 3 cm puts the rig's wrist there (1 mm); markers not placed are found.
* **Refusals leave nothing behind**: a mesh already following an armature is refused; a failure after Rigify ran
  (skinning made to fail) leaves no new object, collection or text, and the mesh's groups and modifiers as they were.
* **Only through the person's review** (2.1.0's auto-rig scope), all under the real ``grant_guard.agent_script()``: an
  agent script's Rig from Markers (run or invoked) is refused and makes nothing, and so is ``rig_auto.build`` or ``_build``
  called past the operator; the agent proposes markers instead (``angelo.auto_rig_propose``: every marker stored on
  the mesh in its own space, no rig), which the person checks and builds in the marker modal.
* **Whose markers**: stored markers move with the object; a marker an agent writes is shown "to check", never as
  found; the person's recorded markers come back as theirs, an agent cannot record one, a proposal keeps them, and an
  edit of the mesh makes them "to check" again.
* **Fingertip markers**: ``rig_auto_fingers.REFERENCE`` is the real metarig's; a set fingertip puts its finger's tip
  there on the built rig; an unset finger lands where its marker followed the hand; the receipt says fingers follow
  the hand's line while any fingertip is unset, and drops the note once all are set.
* **Rigify in Preferences**: with Rigify off, an agent script's Rig from Markers is refused and changes no preference;
  the person's turns Rigify on, as Preferences does, and says so (the 2.1.0 review ruling).

Run through ``run_native_suites.py --include test_blender_rig_auto``; check ``rig-auto.json`` for ``success`` (it
records each rig's build time). Expected to fail before rig_auto exists.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-rig-auto-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
import rig_auto_shapes  # noqa: E402

REPORT = OUT / "rig-auto.json"
BAR = 0.03
ROLE_JOINTS = {"LeftUpperLeg": "HIP_L", "RightUpperLeg": "HIP_R", "LeftLowerLeg": "KNEE_L", "RightLowerLeg": "KNEE_R",
               "LeftFoot": "ANKLE_L", "RightFoot": "ANKLE_R", "LeftUpperArm": "SHOULDER_L",
               "RightUpperArm": "SHOULDER_R", "LeftLowerArm": "ELBOW_L", "RightLowerArm": "ELBOW_R",
               "LeftHand": "WRIST_L", "RightHand": "WRIST_R"}
BODY_ROLES = set(ROLE_JOINTS) | {"Hips", "Spine", "Chest", "Neck", "Head"}
EXPECTED = 46   # 4 per rigged character (4 of them), the skin, the stand-in removed, the marker, 2 refusals, 2 Rigify,
#                 2 receipts, fingers (5), the agent's refusals (3), the agent's proposal (2), whose markers (5), its
#                 own markers (6)
state = {"success": False, "checks": {}, "details": {}, "seconds": {}}


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def auto_rig(**properties):
    """``angelo.auto_rig``'s result; in a background Blender an operator that reports an error raises instead of
    returning CANCELLED, so the refusal comes back as CANCELLED with its message kept."""
    try:
        return bpy.ops.angelo.auto_rig(**properties)
    except RuntimeError as error:
        state["details"].setdefault("refusals", []).append(str(error).strip()[:200])
        return {'CANCELLED'}


def character(name, shape):
    verts, tris, truth = rig_auto_shapes.build(shape)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(v) for v in verts], [], [tuple(int(i) for i in t) for t in tris])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    return obj, truth


def unweighted(obj, rig):
    deform = {b.name for b in rig.data.bones if b.use_deform}
    groups = {g.index for g in obj.vertex_groups if g.name in deform}
    return sum(1 for v in obj.data.vertices if not any(g.group in groups and g.weight > 0 for g in v.groups))


def rig_of(obj):
    return next((o for o in bpy.data.objects if o.type == 'ARMATURE' and o.data.get("rig_id")
                 and o.get("angelo_metarig_of") == obj.name), None)


def rig_case(tag, shape, skin='AUTO'):
    from angelo_agent import skeleton_check, skeleton_facts
    obj, truth = character("Body_" + tag, shape)
    started = time.monotonic()
    result = auto_rig(mesh=obj.name, skin=skin)
    state["seconds"][tag] = round(time.monotonic() - started, 2)
    rig = rig_of(obj)
    metarig = bpy.data.objects.get(obj.name + "_metarig")
    check(tag + "_built", result == {'FINISHED'} and rig is not None and metarig is not None and metarig.hide_get())
    if rig is None:
        return obj, None, truth
    left = unweighted(obj, rig)
    check(tag + "_every_vertex_weighted", left == 0, {"unweighted": left})
    report = skeleton_check.check(skeleton_facts.gather(bpy.context.scene, rig), "UNREAL")
    roles = report["roles"]
    height = shape["height"]
    errors = {}
    for role, joint in ROLE_JOINTS.items():
        if role in roles:
            head = rig.matrix_world @ rig.data.bones[roles[role]].head_local
            errors[role] = round(float(np.linalg.norm(np.array(head) - truth[joint])) / height * 100, 2)
    check(tag + "_rig_check_finds_every_body_role", BODY_ROLES <= set(roles),
          {"missing": sorted(BODY_ROLES - set(roles))})
    check(tag + "_joints_within_bar", errors and max(errors.values()) <= 100 * BAR, {"percent_of_height": errors})
    return obj, rig, truth


def skin_follows(obj, rig):
    from mathutils import Matrix

    def points():
        ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = ev.to_mesh()
        co = np.empty(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", co)
        ev.to_mesh_clear()
        return co.reshape(-1, 3)
    before = points()
    root = rig.pose.bones.get("root")
    rest = root.matrix.copy()
    root.matrix = Matrix.Translation((0.0, 0.0, 0.2)) @ rest   # Up 0.2 m in the rig's space (the rig is unmoved).
    bpy.context.view_layer.update()
    moved = points() - before
    root.matrix = rest
    bpy.context.view_layer.update()
    check("skin_follows_the_rig", np.allclose(moved[:, 2], 0.2, atol=0.002) and np.abs(moved[:, :2]).max() < 0.002,
          {"z": [float(moved[:, 2].min()), float(moved[:, 2].max())], "xy": float(np.abs(moved[:, :2]).max())})


def markers_case():
    from angelo_agent import rig_auto
    shape = rig_auto_shapes.DEVELOPMENT["adult_t"]
    obj, truth = character("Body_markers", shape)
    wrist = truth["WRIST_L"] + np.array([0.0, 0.0, 0.03])
    rig_auto.store_markers(bpy.context, obj, {"WRIST_L": wrist})
    result = auto_rig(mesh=obj.name)
    rig = rig_of(obj)
    head = np.array(rig.matrix_world @ rig.data.bones["DEF-hand.L"].head_local) if rig else None
    check("placed_marker_wins", result == {'FINISHED'} and head is not None and np.linalg.norm(head - wrist) < 1e-3,
          {"distance": None if head is None else float(np.linalg.norm(head - wrist))})


def refusals():
    from angelo_agent import rig_auto_skin
    from angelo_agent.rig_edit import RigError
    shape = rig_auto_shapes.SEEN["slim_a_bent"]
    obj, _ = character("Body_refused", shape)
    arm = bpy.data.objects.new("Someone", bpy.data.armatures.new("Someone"))
    bpy.context.scene.collection.objects.link(arm)
    obj.modifiers.new("Armature", 'ARMATURE').object = arm
    count = len(bpy.data.objects)
    result = auto_rig(mesh=obj.name)
    check("already_rigged_refused", result == {'CANCELLED'} and len(bpy.data.objects) == count)
    obj.modifiers.clear()
    before = (set(bpy.data.objects), set(bpy.data.collections), set(bpy.data.texts),
              [g.name for g in obj.vertex_groups], [m.name for m in obj.modifiers], obj.parent)
    real = rig_auto_skin.skin

    def failing(context, mesh, rig, mode, height):
        real(context, mesh, rig, mode, height)
        raise RigError("unweighted", 1)
    rig_auto_skin.skin = failing
    try:
        result = auto_rig(mesh=obj.name)
    finally:
        rig_auto_skin.skin = real
    after = (set(bpy.data.objects), set(bpy.data.collections), set(bpy.data.texts),
             [g.name for g in obj.vertex_groups], [m.name for m in obj.modifiers], obj.parent)
    check("failure_leaves_nothing_behind", result == {'CANCELLED'} and after == before,
          {"new_objects": sorted(o.name for o in after[0] - before[0]), "groups": len(after[3]),
           "modifiers": after[4], "parent": str(after[5])})


def proxy_case():
    shape = rig_auto_shapes.DEVELOPMENT["child_a"]
    obj, rig, _ = rig_case("proxy_child", shape, skin='PROXY')
    leftover = [o.name for o in bpy.data.objects if o.name.startswith((obj.name + ".", obj.name + "_stand_in"))]
    check("proxy_removed", not leftover, {"left": leftover})


def rigify_preferences():
    """Rigify off at the start. An agent script's Rig from Markers changes no preference: it is refused, Rigify stays off and
    nothing is made. The person's Rig from Markers turns it on as Preferences does, and says so."""
    import addon_utils
    from angelo_agent import grant_guard, rig_auto
    from angelo_agent.rig_edit import RigError
    if "rigify" in bpy.context.preferences.addons or addon_utils.check("rigify")[1]:
        addon_utils.disable("rigify", default_set=True)
    obj, _ = character("Body_rigify", rig_auto_shapes.DEVELOPMENT["adult_t"])
    count = len(bpy.data.objects)
    with grant_guard.agent_script():   # As the executor marks an agent script's run.
        result = auto_rig(mesh=obj.name)
    check("agent_auto_rig_changes_no_preference", result == {'CANCELLED'} and len(bpy.data.objects) == count
          and "rigify" not in bpy.context.preferences.addons, {"refusals": state["details"].get("refusals")})
    try:
        built = rig_auto.build(bpy.context, obj)
    except RigError as error:
        built = {"error": error.args}
    check("person_auto_rig_turns_rigify_on_and_says_so", built.get("rigify_turned_on") is True
          and "rigify" in bpy.context.preferences.addons, {k: built.get(k) for k in ("rig", "rigify_turned_on", "error")})


def receipt_case():
    """Rig from Markers's receipt says when fingers follow the hand's line (a fingertip marker not set), and names the
    markers that were guessed and never moved."""
    from angelo_agent.rigging_ops import rigged
    obj = bpy.data.objects[0]
    said = rigged(obj, {"rig": "Rig"})
    check("the_receipt_says_unset_fingers_follow_the_hand", "Fingers without a fingertip marker" in said, said)
    said = rigged(obj, {"rig": "Rig"}, guessed=["Left wrist", "Left elbow"])
    check("the_receipt_names_the_guessed_markers", "Left wrist" in said and "fingertip marker" in said, said)


def fingers_case():
    """Fingertip markers (rig_auto_fingers): the metarig's numbers are the real metarig's; a set fingertip puts its
    finger's tip there on the built rig (1 mm); an unset finger lands where its marker followed the hand (1 mm); the
    receipt's finger note goes once every fingertip is set."""
    from angelo_agent import rig_auto, rig_auto_fingers as fingers, rig_auto_review
    from angelo_agent.rigging_ops import rigged
    for other in bpy.context.selected_objects:
        other.select_set(False)
    bpy.ops.object.armature_human_metarig_add()
    metarig = bpy.context.view_layer.objects.active
    off = []
    for side in ("L", "R"):
        wrist, ref = fingers.reference(side)
        bones = metarig.data.bones
        pairs = [(bones["hand." + side].head_local, wrist)] + [
            (bones["%s.01.%s" % (fingers.CHAINS[d], side)].head_local, ref[d][0]) for d in ref] + [
            (bones["%s.03.%s" % (fingers.CHAINS[d], side)].tail_local, ref[d][1]) for d in ref]
        off += [float(np.linalg.norm(np.array(a) - b)) for a, b in pairs]
    bpy.data.objects.remove(metarig)
    check("finger_reference_is_the_real_metarigs", max(off) < 2e-4, {"worst_m": round(max(off), 6)})
    obj, _ = character("Body_fingers", rig_auto_shapes.DEVELOPMENT["adult_a"])
    found = rig_auto.find_landmarks(bpy.context, obj)
    body_markers, _guessed = rig_auto_review.complete(found.points, found.body)
    local_tips = fingers.defaults(body_markers)
    world = {n: found.body.to_world(p) for n, p in body_markers.items()}
    defaults = {n: found.body.to_world(p) for n, p in local_tips.items()}
    index = defaults["INDEX_TIP_L"] + np.array([0.0, -0.015, 0.012])
    thumb = defaults["THUMB_TIP_R"] + np.array([0.01, -0.01, -0.01])
    rig_auto.store_markers(bpy.context, obj, {**world, "INDEX_TIP_L": index, "THUMB_TIP_R": thumb})
    result = rig_auto.build(bpy.context, obj)
    rig = bpy.data.objects[result["rig"]]

    def tip(bone):
        return np.array(rig.matrix_world @ rig.data.bones[bone].tail_local)
    landed = max(float(np.linalg.norm(tip("DEF-f_index.03.L") - index)),
                 float(np.linalg.norm(tip("DEF-thumb.03.R") - thumb)))
    check("a_set_fingertip_puts_its_finger_there", landed < 1e-3, {"worst_m": round(landed, 5)})
    followed = max(float(np.linalg.norm(tip("DEF-%s.03.L" % fingers.CHAINS[d]) - defaults[d + "_TIP_L"]))
                   for d in ("THUMB", "RING", "PINKY"))
    check("an_unset_finger_lands_where_its_marker_followed_the_hand", followed < 1e-3, {"worst_m": round(followed, 5)})
    said = rigged(obj, result)
    check("the_receipt_says_fingers_follow_while_one_is_unset", "Fingers without a fingertip marker" in said, said)
    every = dict(result, markers={**result["markers"], **{n: [0.0, 0.0, 0.0] for n in fingers.MARKERS}})
    said = rigged(obj, every)
    check("the_receipt_drops_the_note_once_every_fingertip_is_set", "fingertip" not in said, said)


def agent_review_case():
    """An agent script never rigs: its Rig from Markers, run or invoked, is refused and makes nothing, and so is the builder
    called past the operator (through ``sys.modules``, as a script reaches it); its proposal stores every marker on the
    mesh for the person to review, and makes no rig."""
    from angelo_agent import grant_guard, rig_auto, rig_auto_landmarks
    obj, _ = character("Body_agent", rig_auto_shapes.DEVELOPMENT["adult_a"])
    count = len(bpy.data.objects)
    builder = sys.modules["angelo_agent.rig_auto"]
    refusals = {}
    with grant_guard.agent_script():
        refused = auto_rig(mesh=obj.name)
        try:
            invoked = bpy.ops.angelo.auto_rig('INVOKE_DEFAULT', mesh=obj.name)
        except RuntimeError as error:
            invoked = {"refused": str(error).strip()[:160]}
        for name in ("build", "_build"):
            try:
                getattr(builder, name)(bpy.context, obj, *(() if name == "build" else (None, {}, 'AUTO', None, None)))
                refusals[name] = "ran"
            except PermissionError as error:
                refusals[name] = "refused: " + str(error)[:80]
            except Exception as error:   # noqa: BLE001 - anything else means the body ran.
                refusals[name] = "ran: %r" % error
        made = len(bpy.data.objects)
        try:
            proposed = bpy.ops.angelo.auto_rig_propose(mesh=obj.name)
        except RuntimeError as error:
            proposed = {"error": str(error)}
    check("agent_auto_rig_is_refused", refused == {'CANCELLED'} and made == count,
          {"refusals": state["details"].get("refusals", [])[-1:]})
    check("agent_auto_rig_invoke_is_refused", isinstance(invoked, dict) and "Rig from Markers builds only" in
          invoked.get("refused", "") and made == count, invoked)
    check("agent_cannot_call_the_builder", all(v.startswith("refused") for v in refusals.values()), refusals)
    stored = rig_auto.stored_markers(obj)
    check("agent_proposal_stores_every_marker", proposed == {'FINISHED'}
          and set(rig_auto_landmarks.MARKERS) <= set(stored), {"result": str(proposed), "stored": sorted(stored)})
    check("agent_proposal_makes_no_rig", len(bpy.data.objects) == count and rig_of(obj) is None)
    whose_markers(obj)


def agent_markers_case():
    """The agent's own markers (where it saw joints on a render) are stored for the person to check, never shown as
    found and never over a marker the person placed; a wrong name stores nothing; still nothing is rigged."""
    from angelo_agent import grant_guard, rig_auto, rig_auto_markers, rigging_ops
    obj, _ = character("Body_agent_markers", rig_auto_shapes.DEVELOPMENT["adult_a"])
    count = len(bpy.data.objects)
    found = rig_auto.find_landmarks(bpy.context, obj)
    wrist = found.body.to_world(found.points["WRIST_L"]) + np.array([0.0, 0.0, 0.04])
    knee = found.body.to_world(found.points["KNEE_R"]) + np.array([0.0, -0.02, 0.0])
    given = json.dumps({"WRIST_L": [float(c) for c in wrist], "KNEE_R": [float(c) for c in knee]})
    with grant_guard.agent_script():
        try:
            refused = bpy.ops.angelo.auto_rig_propose(mesh=obj.name, markers='{"ELBOW": [0, 0, 1]}')
        except RuntimeError as error:
            refused = str(error).strip()[:200]
        stored_after_refusal = dict(obj.get(rig_auto.MARKERS_KEY) or {})
        proposed = bpy.ops.angelo.auto_rig_propose(mesh=obj.name, markers=given)
    stored = rig_auto.stored_markers(obj)
    check("an_agents_wrong_marker_name_is_refused_and_stores_nothing",
          isinstance(refused, str) and "ELBOW" in refused and not stored_after_refusal, refused)
    check("the_agents_markers_are_stored_where_it_said", proposed == {'FINISHED'}
          and np.allclose(stored["WRIST_L"], wrist, atol=1e-5) and np.allclose(stored["KNEE_R"], knee, atol=1e-5),
          {"wrist": [list(stored["WRIST_L"]), list(wrist)]})
    _world, _guessed, to_check, placed = rig_auto_markers._complete(bpy.context, obj, found)
    check("the_agents_markers_are_shown_to_check", {"WRIST_L", "KNEE_R"} <= to_check and not placed,
          {"to_check": sorted(to_check)})
    rig_auto.record_checked(bpy.context, obj, ["KNEE_R"])   # The person's Enter: the knee is now theirs.
    with grant_guard.agent_script():
        moved = json.dumps({"KNEE_R": [float(c) for c in knee + 0.1]})
        bpy.ops.angelo.auto_rig_propose(mesh=obj.name, markers=moved)
    check("an_agents_marker_never_replaces_the_persons",
          np.allclose(rig_auto.stored_markers(obj)["KNEE_R"], knee, atol=1e-5))
    said = rigging_ops.proposal("Body", ["KNEE_R", "WRIST_L"], ["TOE_L"], [], 0)
    check("the_proposal_names_the_agents_markers", "Placed where the agent said: KNEE_R, WRIST_L" in said
          and "nothing is rigged" in said, said)
    check("the_agents_markers_make_no_rig", len(bpy.data.objects) == count and rig_of(obj) is None)


def whose_markers(obj):
    """Stored markers are in the object's space; the person's are recorded where no script can write; a marker an
    agent wrote is shown to check (``rig_auto_markers._complete``)."""
    from angelo_agent import grant_guard, rig_auto, rig_auto_markers
    before = rig_auto.stored_markers(obj)
    obj.location.x += 1.0
    bpy.context.view_layer.update()
    after = rig_auto.stored_markers(obj)
    check("stored_markers_move_with_the_object", all(np.allclose(after[n] - before[n], [1.0, 0.0, 0.0], atol=1e-6)
                                                      for n in before), {"count": len(before)})
    with grant_guard.agent_script():   # An agent writes its own place for a marker: never shown as found.
        raw = obj[rig_auto.MARKERS_KEY]
        raw["ELBOW_L"] = [c + 0.1 for c in raw["ELBOW_L"]]
        agent_recorded = rig_auto.record_checked(bpy.context, obj, ["ELBOW_L"])
    found = rig_auto.find_landmarks(bpy.context, obj)
    _world, _guessed, to_check, placed = rig_auto_markers._complete(bpy.context, obj, found)
    check("an_agents_marker_is_shown_to_check", "ELBOW_L" in to_check and "ELBOW_L" not in placed,
          {"to_check": sorted(to_check), "placed": sorted(placed)})
    check("an_agent_cannot_record_a_marker_as_the_persons", agent_recorded is False and not placed)
    recorded = rig_auto.record_checked(bpy.context, obj, ["ELBOW_L"])   # The person's Enter in the modal does this.
    with grant_guard.agent_script():
        bpy.ops.angelo.auto_rig_propose(mesh=obj.name)
    placed = rig_auto.placed_by_person(bpy.context, obj)
    elbow = rig_auto.stored_markers(obj)["ELBOW_L"]
    check("the_persons_marker_is_theirs_and_a_proposal_keeps_it", recorded and placed == {"ELBOW_L"}
          and np.allclose(elbow, after["ELBOW_L"] + 0.1, atol=1e-6), {"recorded": recorded, "placed": sorted(placed)})
    top = max(v.co.z for v in obj.data.vertices)
    obj.data.vertices[0].co.z = top + 0.05   # The mesh edited: the person's markers are to check again.
    obj.data.update()
    check("an_edited_mesh_makes_them_to_check", rig_auto.placed_by_person(bpy.context, obj) == set())


def main():
    try:
        rigify_preferences()   # First: Rigify is off only before any build.
        obj, rig, _ = rig_case("adult_a", rig_auto_shapes.DEVELOPMENT["adult_a"])
        if rig:
            skin_follows(obj, rig)
        rig_case("held_out_hero_mx", rig_auto_shapes.HELD_OUT["hero_a50_mx"])
        rig_case("held_out_kid_px", rig_auto_shapes.HELD_OUT["kid_t_px"])
        proxy_case()
        markers_case()
        refusals()
        receipt_case()
        fingers_case()
        agent_review_case()
        agent_markers_case()
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_RIG_AUTO", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v),
         "count": len(state["checks"])}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
