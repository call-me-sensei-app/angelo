# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender suite: Hand Grab never claims a grab it did not make, on the rigs Angelo itself builds.

Run through the native runner, ``run_native_suites.py`` (entry in ``native_suite_manifest``), which runs the default
PARTS; ``table:<hand>`` (a whole grid) is for measuring by hand.
PARTS (default ``quick rigify controls dqs keys``): ``table:<hand>`` (the whole grid) for a hand in ``HANDS``, ``quick``
(three placements on every hand), ``rigify``, ``controls``, ``dqs``, ``keys``. The displayed surface (Subdivision,
Displace) is ``test_blender_hand_grab_displayed``.

* ``table:<hand>``: a rod across the palm at the F5 grid of ordinary placements (hand units: off the palm, down the
  fingers, rod radius in finger radii) on skinned metaball hands bound with heat weights, rest poses flat and curled
  (a sculpted figure rigged where it stands), both sides. Each trial runs ``angelo.hand_grab_prop(WRAP)`` from rest
  and measures the result on the skin Blender shows, independently of the operator: a FINISHED grab must leave no
  finger or palm vertex past the clearance it was asked for; a refused one must leave the pose as it was.
* ``rigify``: Rigify's generated human rig (its DEF bones follow its controls), a skinned hand and a rod in the palm:
  the grab poses the rig through its finger controls, never its deforming bones, and the evaluated skin wraps the
  rod within the clearance; keyed, the keys land on the controls; a rod through the palm is refused, pose unchanged.

* ``controls``: a hand-made control rig whose one curl control turns both the index and the middle finger: an
  index-only grab refuses (it would move a finger it was not asked to) and leaves the pose as it was.
* ``dqs``: the Armature modifier preserves volume (dual quaternions), which the solver's forward model does not: every
  FINISHED grab is still within the clearance on the mesh Blender shows (the frame is judged again after writing), and
  the read-only solve withholds its operations.

* ``keys``: a keyed grab writes keys that play (read back at the frame); with an NLA track playing over the Action it
  is refused and the Action keeps its keys.

The report (``ANGELO_QA_DIR``/hand-grab-rigs-<part>.json) carries each trial's row, which is the before/after table.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import tempfile
import traceback
from pathlib import Path

import bpy
import numpy as np

assert "--factory-startup" in sys.argv, "Use a disposable factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-hand-grab-rigs"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

import angelo_agent  # noqa: E402,F401
import hand_fixture_scenes as scenes  # noqa: E402
import hand_fixtures as F  # noqa: E402
import hand_grab_placements as G  # noqa: E402
from angelo_agent import hand_grab_ops, hand_prop_contact as P  # noqa: E402
from angelo_agent.hand_skin import PALM  # noqa: E402
from angelo_agent.rig_read import Rig  # noqa: E402

CLEARANCE = 0.02
ALLOWED_R = 0.05 + 0.02   # hand_prop_settle.allowed_depth(CLEARANCE) plus a measuring tolerance (finger radii)
HANDS = {
    "right_flat": dict(side="Right", roll_seed=1),
    "right_curled": dict(side="Right", rest_curl=60.0, middle=0.08, palm=0.085, roll_seed=2),
    "left_curled": dict(side="Left", rest_curl=45.0, middle=0.07, palm=0.08, roll_seed=3),
}
report = {"checks": {}, "rows": [], "binary_path": bpy.app.binary_path, "version": bpy.app.version_string,
          "addon": angelo_agent.__file__}
window = bpy.context.window_manager.windows[0]


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    if not condition:
        report.setdefault("failures", []).append({"check": name, "detail": str(detail)[-1500:]})


class _Win:
    scene = property(lambda self: bpy.context.scene)
    view_layer = property(lambda self: bpy.context.view_layer)


def _clear():
    for collection in (bpy.data.objects, bpy.data.meshes, bpy.data.armatures, bpy.data.metaballs):
        for item in list(collection):
            collection.remove(item)


def metaball_scene(kw):
    _clear()
    b = F.hand_bones(**kw)
    arm = scenes._armature([b])
    body = scenes._metaball_hand(b, "Body", 0.0075 * kw.get("middle", 0.06) / 0.06, 0.024)
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    return arm, body


def _rest(arm):
    for pb in arm.pose.bones:
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)
    bpy.context.view_layer.update()


def _prop(arm, verts, tris, name="Rod"):
    world = np.array(arm.matrix_world)
    pts = verts @ world[:3, :3].T + world[:3, 3]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(pts.tolist(), [], tris.tolist())
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def _grab(arm, prop, side):
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    prop.select_set(True)
    bpy.context.view_layer.objects.active = arm
    with bpy.context.temp_override(window=window, active_object=arm, object=arm,
                                   selected_objects=[arm, prop]):
        try:
            return sorted(bpy.ops.angelo.hand_grab_prop(mode="WRAP", hand_side=side, clearance=CLEARANCE)), ""
        except RuntimeError as error:
            return ["CANCELLED"], str(error)[-900:]


def measured(arm, body, prop, hand_name):
    """What Blender shows: each digit's and the palm's deepest vertex inside the prop (finger radii, mm), and the
    digits within the contact band, read from the evaluated mesh (Rig.blender_positions)."""
    rig = Rig.of(_Win(), arm, body, {})
    hs = next(s for s in rig.skins if s.hand.name == hand_name)
    pos = hs.skin.rest.copy()
    pos[hs.vertices] = rig.blender_positions[hs.mesh_index[hs.vertices]]
    world_inv = np.linalg.inv(np.array(arm.matrix_world))
    pw = np.array(prop.matrix_world)
    co = np.array([v.co for v in prop.data.vertices]) @ (world_inv @ pw)[:3, :3].T + (world_inv @ pw)[:3, 3]
    prop.data.calc_loop_triangles()
    tris = np.array([t.vertices[:] for t in prop.data.loop_triangles])
    pc = P.PropContact(hs, P.PropSurface([(co, tris)], strict=True))
    per = pc.measure_hand(pos)
    palm = pc.measure_points(pos[hs.part_vertices(PALM)])
    depths = {per[k]["role"]: per[k]["max_vertex_depth_finger_radii"] for k in per}
    depths["palm"] = float(palm["max_vertex_depth_radii"])
    touching = [per[k]["role"] for k in per if per[k]["contact_sd_radii"] <= CLEARANCE + 0.18
                and per[k]["max_vertex_depth_finger_radii"] <= ALLOWED_R]
    return depths, touching, hs.finger_radius


def _pose_key(arm):
    return [tuple(round(v, 6) for v in pb.matrix_basis.to_quaternion()) for pb in arm.pose.bones]


QUICK = ((0.44, 0.39, 1.37), (0.33, 0.56, 1.88), (0.67, 0.22, 1.88))   # a near, a deep and a far placement


def table(hand_key, cells=None, made=None):
    arm, body = made or metaball_scene(HANDS[hand_key])
    side = HANDS[hand_key]["side"].upper()
    middle = HANDS[hand_key].get("middle", 0.06)
    rig = Rig.of(_Win(), arm, body, {})
    hs = rig.skins[0]
    skel, hand = rig.skeleton, hs.hand
    cells = cells or [(o, a, r) for r in G.RADII for o in G.OFFS for a in G.ALONGS]
    for off, along, radius in cells:
        _rest(arm)
        verts, tris = G.prop_mesh("cylinder", skel, hand, hs, middle, off, along, radius)
        prop = _prop(arm, verts, tris)
        before = _pose_key(arm)
        result, message = _grab(arm, prop, side)
        depths, touching, r = measured(arm, body, prop, hand.name)
        finished = "FINISHED" in result
        worst = max(depths.values())
        row = {"hand": hand_key, "off": off, "along": along, "radius": radius, "result": result[0],
               "message": message, "touching": len(touching), "worst_r": round(worst, 3),
               "worst_mm": round(worst * r * 1000.0, 2),
               "worst_part": max(depths, key=depths.get), "receipt": hand_grab_ops.last_result()
               if finished else None}
        report["rows"].append(row)
        tag = "%s_%s_%s_%s" % (hand_key, off, along, radius)
        if finished:
            check("finished_within_clearance_" + tag, worst <= ALLOWED_R, row)
        else:
            check("refused_leaves_pose_" + tag, _pose_key(arm) == before, row)
        bpy.data.objects.remove(prop)


def _rigify_scene():
    _clear()
    bpy.ops.preferences.addon_enable(module="rigify")
    bpy.ops.object.armature_human_metarig_add()
    metarig = bpy.context.view_layer.objects.active
    bpy.ops.pose.rigify_generate()
    rig = next(o for o in bpy.data.objects if o.type == "ARMATURE" and o.data.get("rig_id") and o is not metarig)
    bpy.ops.object.mode_set(mode="OBJECT")
    metarig.hide_set(True)
    bones = rig.data.bones
    hand = bones["DEF-hand.R"]
    names = [b.name for b in bones if b.use_deform and b.name.endswith(".R")
             and (b == hand or hand in b.parent_recursive or b.name.startswith(("DEF-forearm", "DEF-palm")))]
    data = bpy.data.metaballs.new("Skin")
    finger_r = 0.0075
    data.resolution = data.render_resolution = finger_r * 0.3
    data.threshold = 0.6
    skin = bpy.data.objects.new("Skin", data)
    bpy.context.scene.collection.objects.link(skin)
    up = np.array(rig.matrix_world.to_3x3() @ (hand.z_axis), dtype=float)
    for n in names:
        b = bones[n]
        a = np.array(rig.matrix_world @ b.head_local)
        t = np.array(rig.matrix_world @ b.tail_local)
        e = data.elements.new(type="CAPSULE")
        e.co = tuple((a + t) / 2)
        e.radius = (finger_r * 2.6 if n.startswith(("DEF-forearm", "DEF-hand")) else
                    finger_r * 1.7 if n.startswith("DEF-palm") else finger_r * (1.2 if "thumb" in n else 1.0))
        e.size_x = float(np.linalg.norm(t - a)) / 2
        e.rotation = scenes._quaternion(t - a, up)
    bpy.context.view_layer.update()
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = skin
    skin.select_set(True)
    bpy.ops.object.convert(target="MESH")
    body = bpy.context.view_layer.objects.active
    body.name = "Skin"
    body.select_set(True)
    rig.select_set(True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    return rig, body


def rigify():
    rig, body = _rigify_scene()
    reading = Rig.of(_Win(), rig, body, {"hand": "DEF-hand.R"})
    hs = reading.skins[0]
    check("rigify_hand_follows_controls", bool(reading.driven.get(hs.hand.name)), reading.driven)
    skel, hand = reading.skeleton, hs.hand
    middle = float(np.linalg.norm(skel.tails[hand.fingers[1].joints[-1]] - skel.heads[hand.fingers[1].joints[0]]))
    deform = {b.name for b in rig.data.bones if b.use_deform}
    for off, along, radius in ((0.5, 0.39, 1.6), (0.6, 0.3, 1.4)):
        _rest(rig)
        verts, tris = G.prop_mesh("cylinder", skel, hand, hs, middle, off, along, radius)
        prop = _prop(rig, verts, tris)
        before = {pb.name: tuple(pb.matrix_basis.to_quaternion()) for pb in rig.pose.bones}
        result, message = _grab(rig, prop, "RIGHT")
        depths, touching, r = measured(rig, body, prop, hand.name)
        moved = [n for n, q in before.items() if tuple(rig.pose.bones[n].matrix_basis.to_quaternion()) != q]
        row = {"hand": "rigify", "off": off, "along": along, "radius": radius, "result": result[0], "message": message,
               "touching": len(touching), "worst_r": round(max(depths.values()), 3), "moved": sorted(moved)[:40]}
        report["rows"].append(row)
        tag = "%s_%s" % (off, along)
        check("rigify_grab_finished_" + tag, "FINISHED" in result, row)
        check("rigify_grab_within_clearance_" + tag, max(depths.values()) <= ALLOWED_R, row)
        check("rigify_grab_touches_" + tag, len(touching) >= 2, row)
        check("rigify_moves_controls_not_deforming_bones_" + tag, moved and not (set(moved) & deform), row)
        bpy.data.objects.remove(prop)
    # Keyed through the controls.
    _rest(rig)
    verts, tris = G.prop_mesh("cylinder", skel, hand, hs, middle, 0.5, 0.39, 1.6)
    prop = _prop(rig, verts, tris)
    out = hand_grab_ops.execute_grab(bpy.context.scene, bpy.context.view_layer, rig, body, [prop],
                                     {"mode": "WRAP", "side": "RIGHT", "keyframe": True, "clearance": CLEARANCE})
    from angelo_agent import anim_channels
    bag = anim_channels.channelbag(rig)
    keyed = {c.data_path.split('"')[1] for c in (bag.fcurves if bag else ()) if c.data_path.startswith("pose.bones")}
    check("rigify_keys_land_on_controls", keyed and not (keyed & deform), sorted(keyed)[:20])
    check("rigify_receipt_names_controls", bool(out["hands"][0].get("controls")), out["hands"][0].get("controls"))
    bpy.data.objects.remove(prop)
    if rig.animation_data:
        rig.animation_data_clear()
    # Through the palm: refused, nothing posed.
    _rest(rig)
    verts, tris = G.prop_mesh("cylinder", skel, hand, hs, middle, 0.05, 0.0, 2.5)
    prop = _prop(rig, verts, tris)
    before = _pose_key(rig)
    result, message = _grab(rig, prop, "RIGHT")
    check("rigify_through_palm_refused", "CANCELLED" in result and "mm" in message, message)
    check("rigify_refusal_leaves_pose", _pose_key(rig) == before)


def controls():
    arm, body = metaball_scene(HANDS["right_flat"])
    rig = Rig.of(_Win(), arm, body, {})
    hand = rig.skins[0].hand
    index1 = rig.skeleton.names[next(f for f in hand.fingers if f.role == "index").joints[0]]
    middle1 = rig.skeleton.names[next(f for f in hand.fingers if f.role == "middle").joints[0]]
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm.data.edit_bones
    curl = eb.new("Curl")
    curl.head, curl.tail, curl.roll = eb[index1].head, eb[index1].tail, eb[index1].roll
    curl.parent, curl.use_deform = eb[index1].parent, False
    bpy.ops.object.mode_set(mode="OBJECT")
    for name in (index1, middle1):
        c = arm.pose.bones[name].constraints.new("COPY_ROTATION")
        c.target, c.subtarget, c.mix_mode = arm, "Curl", "ADD"
        c.owner_space = c.target_space = "LOCAL"
    bpy.context.view_layer.update()
    skel, hs = rig.skeleton, rig.skins[0]
    verts, tris = G.prop_mesh("cylinder", skel, hand, hs, HANDS["right_flat"].get("middle", 0.06), 0.44, 0.39, 1.37)
    prop = _prop(arm, verts, tris)
    before = _pose_key(arm)
    try:
        hand_grab_ops.execute_grab(bpy.context.scene, bpy.context.view_layer, arm, body, [prop],
                                   {"mode": "WRAP", "side": "RIGHT", "digits": ["index"], "clearance": CLEARANCE})
        refused = None
    except Exception as error:
        refused = error
    details = getattr(refused, "details", {}) or {}
    check("controls_shared_curl_refused", details.get("grab_status") == "outside" and middle1 in str(details),
          repr(refused))
    check("controls_refusal_leaves_pose", _pose_key(arm) == before)


def dqs():
    from angelo_agent import hand_grab_drive as HD
    arm, body = metaball_scene(HANDS["right_flat"])
    mod = next(m for m in body.modifiers if m.type == "ARMATURE")
    mod.use_deform_preserve_volume = True
    bpy.context.view_layer.update()
    check("dqs_withheld_reason", bool(HD.read_only_withheld(Rig.of(_Win(), arm, body, {}), 1, False)))
    # The public read-only tool on this rig: no operations, a structured refusal naming hand_grab_prop.
    from angelo_agent import scene_queries
    rig = Rig.of(window, arm, body, {})
    hs = rig.skins[0]
    verts, tris = G.prop_mesh("cylinder", rig.skeleton, hs.hand, hs, HANDS["right_flat"].get("middle", 0.06), 0.44,
                              0.39, 1.37)
    prop = _prop(arm, verts, tris)
    from angelo_agent import rig_host
    from angelo_agent.tool_specs import validate_call
    out = rig_host.execute(window, "angelo_rig_hand_grab", validate_call("angelo_rig_hand_grab", {
        "armature": scene_queries.object_handle(arm), "props": [scene_queries.object_handle(prop)],
        "mode": "WRAP", "side": "RIGHT"}))
    check("dqs_read_only_tool_withholds", out["operations"] == [] and out.get("refusals")
          and out["refusals"][0]["grab_status"] == "unverifiable", {k: out.get(k) for k in ("apply", "refusals")})
    bpy.data.objects.remove(prop)
    # The operator on the same preserve-volume rig: FINISHED only within the clearance on Blender's mesh.
    table("right_flat", QUICK, (arm, body))


def keys():
    """Keyed grabs: keys that play are written and read back; under a playing NLA track the grab is refused and the
    person's Action is left as it was."""
    arm, body = metaball_scene(HANDS["right_flat"])
    rig = Rig.of(_Win(), arm, body, {})
    hs = rig.skins[0]
    verts, tris = G.prop_mesh("cylinder", rig.skeleton, hs.hand, hs, HANDS["right_flat"].get("middle", 0.06), 0.44,
                              0.39, 1.37)
    prop = _prop(arm, verts, tris)
    # The card's millimetre presets: converted for this hand by its finger radius and the armature's scale.
    mm = hand_grab_ops.execute_grab(bpy.context.scene, bpy.context.view_layer, arm, body, [prop],
                                    {"mode": "WRAP", "side": "RIGHT", "clearance_mm": 2.0})
    wanted = 0.002 / (hs.finger_radius * float(np.mean(np.abs(np.array(arm.matrix_world.to_scale())))))
    check("clearance_mm_converted_per_hand", abs(mm["hands"][0]["clearance_used"] - wanted) < 1e-3,
          (mm["hands"][0].get("clearance_used"), wanted))
    _rest(arm)
    params = {"mode": "WRAP", "side": "RIGHT", "keyframe": True, "clearance": CLEARANCE}
    out = hand_grab_ops.execute_grab(bpy.context.scene, bpy.context.view_layer, arm, body, [prop], params)
    check("keys_written", out.get("keyframed") and out.get("action"), out.get("action"))
    # The keys play: the pose the grab left, captured now, comes back from the keys alone after the bones are reset.
    frame = bpy.context.scene.frame_current
    left = {pb.name: tuple(pb.rotation_quaternion) for pb in arm.pose.bones}
    _rest(arm)
    bpy.context.scene.frame_set(frame + 1)
    bpy.context.scene.frame_set(frame)
    off = [name for name, q in left.items()
           if max(abs(a - b) for a, b in zip(arm.pose.bones[name].rotation_quaternion, q)) > 1e-4]
    check("keys_play_as_written", not off, off[:4])
    action = arm.animation_data.action
    counts = sorted((c.data_path, len(c.keyframe_points)) for c in hand_grab_keys_bag(arm))
    other = bpy.data.actions.new("Other")
    track = arm.animation_data.nla_tracks.new()
    track.strips.new("Other", 1, other)
    _rest(arm)
    try:
        hand_grab_ops.execute_grab(bpy.context.scene, bpy.context.view_layer, arm, body, [prop], params)
        refused = None
    except Exception as error:
        refused = error
    check("keys_under_nla_refused", refused is not None and "play" in str(refused), repr(refused))
    check("keys_refusal_leaves_action", arm.animation_data.action == action
          and sorted((c.data_path, len(c.keyframe_points)) for c in hand_grab_keys_bag(arm)) == counts)
    # An Action whose slot for the rig is not assigned yet, with a muted curve the grab would key: refused before
    # anything is written; the Action, its (unassigned) slot and the curve's keys stay as they were.
    arm.animation_data.nla_tracks.remove(track)
    held = bpy.data.actions.new("Held")
    slot = held.slots.new(id_type="OBJECT", name=arm.name)
    path = 'pose.bones["%s"].rotation_quaternion' % rig.skeleton.names[hs.hand.fingers[0].joints[0]]
    bag = held.layers.new("Base").strips.new(type="KEYFRAME").channelbag(slot, ensure=True)
    curve = bag.fcurves.new(path, index=1)
    curve.keyframe_points.insert(1.0, 0.3)
    curve.mute = True
    arm.animation_data.action = held
    arm.animation_data.action_slot = None
    _rest(arm)
    try:
        hand_grab_ops.execute_grab(bpy.context.scene, bpy.context.view_layer, arm, body, [prop], params)
        refused = None
    except Exception as error:
        refused = error
    check("keys_muted_unassigned_slot_refused", refused is not None and "muted" in str(refused), repr(refused))
    check("keys_slot_refusal_leaves_action", arm.animation_data.action == held
          and arm.animation_data.action_slot is None and len(curve.keyframe_points) == 1
          and abs(curve.keyframe_points[0].co.y - 0.3) < 1e-6,
          (arm.animation_data.action, arm.animation_data.action_slot, [tuple(k.co) for k in curve.keyframe_points]))


def hand_grab_keys_bag(arm):
    from angelo_agent import anim_channels
    bag = anim_channels.channelbag(arm)
    return list(bag.fcurves) if bag else []


def main(parts):
    parts = parts or ["quick", "rigify", "controls", "dqs", "keys"]
    if not hasattr(bpy.types, "ANGELO_OT_hand_grab_prop"):
        angelo_agent.register()
    angelo_agent.ensure_deferred_registered(catch_errors=False)
    for part in parts:
        try:
            if part.startswith("table:"):
                table(part.split(":", 1)[1])
            elif part == "quick":
                for key in HANDS:
                    table(key, QUICK)
            elif part == "rigify":
                rigify()
            elif part == "controls":
                controls()
            elif part == "dqs":
                dqs()
            elif part == "keys":
                keys()
        except Exception:
            check("part_ran_" + part, False, traceback.format_exc())
    name = "hand-grab-rigs-all.json" if len(parts) > 1 else "hand-grab-rigs-%s.json" % parts[0].replace(":", "-")
    failed = [k for k, v in report["checks"].items() if not v]
    report["success"] = not failed
    (OUT / name).write_text(json.dumps(report, indent=1, default=str))
    print("HAND_GRAB_RIGS", json.dumps({"checks": len(report["checks"]), "failed": failed[:40]}))
    sys.exit(1 if failed else 0)


main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
