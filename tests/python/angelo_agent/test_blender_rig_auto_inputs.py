# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers on the character files people really have, in a background Blender (doc/angelo/rigging.rst,
"Rig from Markers"): the input classes of the break-it of cbf0cb68986 (M1 to M4, N8, S2), each on a shape of
``rig_auto_shapes`` the class was never developed on.

* **A parent is kept** (M1): a character under an empty that is turned, moved and scaled (a glTF or FBX root) is
  rigged where it stands: the mesh's world placement unchanged, the mesh and the new rig both under the empty, the
  skin following the rig, and the empty carrying mesh and rig together.
* **Refused before anything is made**: a mesh parented to someone's armature bone, an Armature modifier with no rig,
  mesh data another object shares (each with nothing made and nothing changed).
* **The person's groups stay** (M2): two groups of the person's with weights keep them through the remeshed stand-in,
  and through a build that fails after skinning; a group named like a deform bone gets its own weights back then.
* **Object scale** (M3): a centimetre mesh at object scale 0.01, and a hundredth-size mesh at scale 100, rig through
  the stand-in in bounded time (the voxel in world units) with every vertex weighted.
* **Shape keys** (M4): a shape-keyed character rigs through the stand-in, its keys kept.
* **Separate parts** (S2): a separate hat mesh is named in the receipt as left out, never rigged without a word; the
  floor under the character and a lamp post away from it are not.
* **Modifier order** (N4): on a character with Subdivision, the Armature modifier goes above it.

Run through ``run_native_suites.py --include test_blender_rig_auto_inputs``; check ``rig-auto-inputs.json`` for
``success`` (with each build's seconds).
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

import addon_utils  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-rig-auto-inputs-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
import rig_auto_shapes  # noqa: E402

REPORT = OUT / "rig-auto-inputs.json"
SCALE_SECONDS = 120.0   # a scaled character's whole build through the stand-in (a hang at 0.01 never ends)
EXPECTED = 20
state = {"success": False, "checks": {}, "details": {}, "seconds": {}}


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


def character(name, shape, scale=1.0):
    """The shape's mesh with its data multiplied by ``scale`` (the object then scaled by 1 / scale shows it at its
    true size, as a centimetre FBX at object scale 0.01 does)."""
    verts, tris, _truth = rig_auto_shapes.build(shape)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(float(c) * scale for c in v) for v in verts], [], [tuple(int(i) for i in t) for t in tris])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.scale = (1.0 / scale,) * 3
    bpy.context.scene.collection.objects.link(obj)
    select(obj)
    return obj


def select(obj):
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def build(obj, **keywords):
    from angelo_agent import rig_auto
    from angelo_agent.rig_edit import RigError, explain
    select(obj)
    started = time.monotonic()
    try:
        result = rig_auto.build(bpy.context, obj, **keywords)
    except RigError as error:
        result = {"refused": error.args[0], "said": explain(error)}
    except Exception as error:   # noqa: BLE001 - any other error is the class under test: never one for the person.
        result = {"error": repr(error)[:300]}
    state["seconds"][obj.name] = round(time.monotonic() - started, 2)
    return result


def unweighted(obj, rig):
    deform = {b.name for b in rig.data.bones if b.use_deform}
    groups = {g.index for g in obj.vertex_groups if g.name in deform}
    return sum(1 for v in obj.data.vertices if not any(g.group in groups and g.weight > 0 for g in v.groups))


def weights(obj, name):
    group = obj.vertex_groups.get(name)
    if group is None:
        return None
    out = {}
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group == group.index:
                out[v.index] = round(g.weight, 5)
    return out


def evaluated(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    mesh = obj.evaluated_get(depsgraph).to_mesh()
    try:
        co = np.array([obj.matrix_world @ v.co for v in mesh.vertices])
    finally:
        obj.evaluated_get(depsgraph).to_mesh_clear()
    return co


def parent_case():
    """M1: under a turned, moved, scaled empty (a glTF/FBX root), the mesh stays put and keeps its parent."""
    root = bpy.data.objects.new("Root", None)
    bpy.context.scene.collection.objects.link(root)
    root.matrix_world = Matrix.Translation((1.5, -0.7, 0.2)) @ Matrix.Rotation(math.radians(30), 4, 'Z') @ \
        Matrix.Scale(0.5, 4)
    obj = character("Body_parented", rig_auto_shapes.HELD_OUT["lanky_a40_my"], scale=2.0)
    obj.scale = (1.0, 1.0, 1.0)
    obj.parent = root
    bpy.context.view_layer.update()
    before, rest = obj.matrix_world.copy(), evaluated(obj)
    result = build(obj)
    rig = bpy.data.objects.get(result.get("rig", ""))
    bpy.context.view_layer.update()
    moved = float(np.abs(np.array(obj.matrix_world) - np.array(before)).max())
    check("a_parented_mesh_is_rigged_where_it_stands", rig is not None and moved < 1e-5
          and np.abs(evaluated(obj) - rest).max() < 1e-4, {"result": {k: result.get(k) for k in (
              "rig", "refused", "error")}, "moved": moved})
    check("the_mesh_and_the_rig_keep_the_parent", rig is not None and obj.parent is root and rig.parent is root
          and result.get("parent") == "Root", {"mesh_parent": str(obj.parent), "rig_parent": str(rig and rig.parent)})
    if rig is None:
        return
    check("every_parented_vertex_weighted", unweighted(obj, rig) == 0)
    deform = {b.name for b in rig.data.bones if b.use_deform}
    groups = {g.index for g in obj.vertex_groups if g.name in deform}
    rows = [[g.weight for g in v.groups if g.group in groups and g.weight > 0] for v in obj.data.vertices]
    check("all_deform_weights_normalized_and_capped",
          all(len(row) <= 4 and abs(sum(row) - 1.0) < 2e-6 for row in rows), max(map(len, rows)))
    rig.pose.bones["root"].location = (0.0, 0.0, 0.0)
    rig.pose.bones["torso"].location = (0.0, 0.0, 0.3)   # Rigify's torso carries the body.
    bpy.context.view_layer.update()
    lifted = evaluated(obj) - rest
    rig.pose.bones["torso"].location = (0.0, 0.0, 0.0)
    check("the_parented_skin_follows_the_rig", np.abs(lifted).max() > 0.01, {"most": float(np.abs(lifted).max())})
    root.location.x += 2.0
    bpy.context.view_layer.update()
    carried = evaluated(obj) - rest
    check("the_parent_carries_mesh_and_rig_together", np.allclose(carried[:, 0], 2.0, atol=1e-3)
          and np.abs(carried[:, 1:]).max() < 1e-3, {"x": [float(carried[:, 0].min()), float(carried[:, 0].max())]})


def refusal_cases():
    """Refused before anything is made: an armature bone parent, an Armature modifier with no rig, shared data."""
    shape = rig_auto_shapes.SEEN["broad_a20"]
    arm = bpy.data.objects.new("Someone", bpy.data.armatures.new("Someone"))
    bpy.context.scene.collection.objects.link(arm)
    cases = {}
    bone_parented = character("Body_bone_parented", shape)
    bone_parented.parent = arm
    cases["bone_parented"] = (bone_parented, "parented_to_armature")
    empty_modifier = character("Body_empty_modifier", shape)
    empty_modifier.modifiers.new("Armature", 'ARMATURE')
    cases["empty_armature_modifier"] = (empty_modifier, "already_rigged")
    shared = character("Body_shared", shape)
    twin = bpy.data.objects.new("Body_shared_twin", shared.data)
    bpy.context.scene.collection.objects.link(twin)
    cases["shared_mesh"] = (shared, "shared_mesh")
    for tag, (obj, code) in cases.items():
        count, parent = len(bpy.data.objects), obj.parent
        result = build(obj)
        check(tag + "_refused_with_nothing_made", result.get("refused") == code and len(bpy.data.objects) == count
              and obj.parent is parent, {k: result.get(k) for k in ("refused", "said", "rig", "error")})


def groups_case():
    """M2: the person's groups and their weights survive the stand-in, and a failure after skinning."""
    from angelo_agent import rig_auto_skin
    from angelo_agent.rig_edit import RigError
    shape = rig_auto_shapes.SEEN["teen_a45_my"]
    obj = character("Body_groups", shape)
    z = np.array([v.co.z for v in obj.data.vertices])
    for name, rows in (("cloth_pin", z > 0.8 * z.max()), ("hair_density", z < 0.2 * z.max())):
        group = obj.vertex_groups.new(name=name)
        for index in np.flatnonzero(rows).tolist():
            group.add([index], 0.25 + 0.5 * (index % 2), 'REPLACE')
    kept = {name: weights(obj, name) for name in ("cloth_pin", "hair_density")}
    result = build(obj, skin='PROXY')
    rig = bpy.data.objects.get(result.get("rig", ""))
    after = {name: weights(obj, name) for name in kept}
    check("the_persons_groups_survive_the_stand_in", rig is not None and after == kept and unweighted(obj, rig) == 0,
          {"result": {k: result.get(k) for k in ("rig", "refused", "error")},
           "kept": {n: len(v or {}) for n, v in kept.items()}, "after": {n: len(v or {}) for n, v in after.items()}})
    other = character("Body_groups_fail", shape)
    for name in ("DEF-spine", "cloth_pin"):   # The deform-named group first: made again, it would come back last.
        group = other.vertex_groups.new(name=name)
        group.add(list(range(0, len(other.data.vertices), 3)), 0.4, 'REPLACE')
        group.add(list(range(1, len(other.data.vertices), 7)), 0.9, 'REPLACE')
    kept = {name: weights(other, name) for name in ("DEF-spine", "cloth_pin")}
    real = rig_auto_skin.skin

    def failing(context, mesh, rig, mode, height):
        real(context, mesh, rig, mode, height)
        raise RigError("unweighted", 1)
    rig_auto_skin.skin = failing
    try:
        result = build(other, skin='PROXY')
    finally:
        rig_auto_skin.skin = real
    after = {name: weights(other, name) for name in kept}
    check("a_failed_build_gives_the_persons_groups_back", result.get("refused") == "unweighted" and after == kept
          and [g.name for g in other.vertex_groups] == list(kept), {"groups": [g.name for g in other.vertex_groups],
                                                                    "same": {n: after[n] == kept[n] for n in kept}})


def scale_case():
    """M3: object scale 0.01 and 100 rig through the stand-in in bounded time, every vertex weighted."""
    for tag, data_scale in (("scale_0_01", 100.0), ("scale_100", 0.01)):
        obj = character("Body_" + tag, rig_auto_shapes.SEEN["dancer_a25_mx"], scale=data_scale)
        result = build(obj, skin='PROXY')
        rig = bpy.data.objects.get(result.get("rig", ""))
        seconds = state["seconds"][obj.name]
        check(tag + "_rigs_through_the_stand_in", rig is not None and unweighted(obj, rig) == 0
              and seconds < SCALE_SECONDS, {"seconds": seconds, "result": {k: result.get(k) for k in (
                  "rig", "refused", "error")}})


def shape_keys_case():
    """M4: a shape-keyed character rigs through the stand-in and keeps its keys."""
    obj = character("Body_keys", rig_auto_shapes.SEEN["long_legs_t_py"])
    obj.shape_key_add(name="Basis")
    smile = obj.shape_key_add(name="Smile")
    for point in smile.data[:50]:
        point.co.x += 0.002
    result = build(obj, skin='PROXY')
    rig = bpy.data.objects.get(result.get("rig", ""))
    keys = [k.name for k in obj.data.shape_keys.key_blocks] if obj.data.shape_keys else []
    check("a_shape_keyed_character_rigs_through_the_stand_in", rig is not None and unweighted(obj, rig) == 0,
          {k: result.get(k) for k in ("rig", "refused", "said", "error")})
    check("its_shape_keys_are_kept", keys == ["Basis", "Smile"], keys)
    auto = character("Body_keys_auto", rig_auto_shapes.SEEN["giant_t_px"])
    auto.shape_key_add(name="Basis")
    result = build(auto)
    check("a_shape_keyed_character_rigs_with_automatic_weights", bool(result.get("rig")),
          {k: result.get(k) for k in ("rig", "skin", "refused", "said", "error")})


def parts_case():
    """S2: a separate head mesh is named as left out in the receipt."""
    from angelo_agent.rig_auto_receipt import extra, rigged
    obj = character("Body_parts", rig_auto_shapes.SEEN["small_child_a55_mx"])
    obj.location = (30.0, 0.0, 0.0)   # Away from the other cases' characters (the shapes are not at the origin).
    head = max((v.co for v in obj.data.vertices), key=lambda co: co.z)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.06, location=(head.x + 30.0, head.y, head.z - 0.05))
    hat = bpy.context.active_object
    hat.name = "Hat"
    far = bpy.data.objects.new("Lamp_post", bpy.data.meshes.new("Lamp_post"))
    bpy.context.scene.collection.objects.link(far)
    far.location = (39.0, 9.0, 0.0)
    bpy.ops.mesh.primitive_plane_add(size=10.0, location=(head.x + 30.0, head.y, 0.0))   # A floor under it: never a part.
    result = build(obj)
    # Every report the person gets: the parts left out come as their own report (rig_auto_receipt.extra).
    said = " | ".join([rigged(obj, result)] + extra(obj, result)) if result.get("rig") else ""
    check("a_separate_part_is_named_as_left_out", result.get("left_out") == ["Hat"] and "Hat" in said,
          {"left_out": result.get("left_out"), "said": said})


def order_case():
    """N4: the Armature modifier is placed above the person's Subdivision (Blender appends it last)."""
    obj = character("Body_smooth", rig_auto_shapes.SEEN["cartoon_t_py"])
    obj.modifiers.new("Smooth", 'SUBSURF').levels = 1
    result = build(obj)
    order = [m.type for m in obj.modifiers]
    check("the_armature_goes_above_subdivision", bool(result.get("rig")) and order == ['ARMATURE', 'SUBSURF'],
          {"order": order, "result": {k: result.get(k) for k in ("rig", "refused", "error")}})


def hinge_case():
    """A hard seam on a centimetre mesh with split twist bones, bent a little past a right angle."""
    from angelo_agent import rig_auto_weights
    arm = bpy.data.objects.new("Hinge", bpy.data.armatures.new("Hinge"))
    bpy.context.scene.collection.objects.link(arm)
    select(arm)
    bpy.ops.object.mode_set(mode='EDIT')
    names = ("DEF-upper_arm.L", "DEF-upper_arm.L.001", "DEF-forearm.L", "DEF-shin.R", "DEF-thigh.R")
    for name, start in zip(names, (-0.4, -0.2, 0.0, 0.7, 0.5)):
        bone = arm.data.edit_bones.new(name)
        bone.head, bone.tail = (0, start, 0), (0, start + 0.2, 0)
    bpy.ops.object.mode_set(mode='OBJECT')
    mesh = bpy.data.meshes.new("Elbow")
    verts = [(3.0 * math.cos(a), y, 3.0 * math.sin(a))
             for y in range(-10, 11) for a in np.arange(12) * math.pi / 6.0]
    # An unrelated nearby vertex with too many groups and one with a tiny but valid weight.
    mesh.from_pydata(verts + [(0, 0, 0), (0, 0, 2)], [(i, i + 12) for i in range(len(verts) - 12)], [])
    obj = bpy.data.objects.new("Elbow", mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.scale = (0.01,) * 3
    groups = [obj.vertex_groups.new(name=name) for name in names]
    for g in groups:
        g.add([len(verts)], 0.09, 'REPLACE')
    groups[4].add([len(verts) + 1], 1e-7, 'REPLACE')
    groups[1].add(list(range(120)), 1.0, 'REPLACE')
    groups[2].add(list(range(120, len(verts))), 1.0, 'REPLACE')
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object, mod.use_deform_preserve_volume = arm, True
    forearm = arm.pose.bones[names[2]]
    forearm.rotation_mode = "XYZ"
    forearm.rotation_euler.x = math.radians(100.0)
    bpy.context.view_layer.update()

    def longest_edge():
        co = evaluated(obj)[:len(verts)].reshape(-1, 12, 3)
        return float(np.linalg.norm(np.diff(co, axis=0), axis=2).max())

    before = longest_edge()
    rig_auto_weights.clean_weights(obj, arm, 1.7)
    bpy.context.view_layer.update()
    after = longest_edge()
    check("hinge_spreads_the_bend", after < before * 0.6 and abs(groups[2].weight(120) - 0.5) < 1e-5,
          {"before": before, "after": after})
    check("isolated_vertices_keep_normalized_skin", len(mesh.vertices[-2].groups) == 4
          and abs(groups[4].weight(len(verts) + 1) - 1.0) < 1e-6)


def main():
    try:
        bpy.ops.preferences.addon_enable(module="rigify")
        parent_case()
        refusal_cases()
        groups_case()
        scale_case()
        shape_keys_case()
        parts_case()
        order_case()
        hinge_case()
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_RIG_AUTO_INPUTS", json.dumps(
        {"success": state["success"], "failed": sorted(k for k, v in state["checks"].items() if not v),
         "count": len(state["checks"])}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
