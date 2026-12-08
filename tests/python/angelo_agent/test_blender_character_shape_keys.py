# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Place Character carries a part's shape keys through every step, in a real background Blender (``character_compose``).

Blender shows a mesh with shape keys from its keys (the reference key at rest), never from its vertices. Before 2.3.0
placement moved only the vertices: a keyed part (a GLB with morph targets) was shown where its file put it, unscaled
and unplaced, and inside out when a node mirrored it. Now each step moves every key alike:

* ``_one_mesh`` bakes the part's world (mirrors reverse the faces) into the vertices and every key, and joins into a
  keyed part so another part's keys are kept;
* ``_move`` (the layout's ``v * scale + move``) moves the vertices and every key;
* ``_push_outside`` (a fitted garment) moves every key by the push, instead of a baked copy without keys;
* Join keeps two parts' same-named morph targets at their own weights (two glTF nodes sharing a mesh), and coverage
  (which body vertices a garment hides) reads each part in the pose placed.

Measured from Blender's evaluated mesh (what the scene shows), never through the code under test: its world winding
(signed volume, positive: facing out), its positions at rest and with a key at full value, and the key's offsets.
Under one-axis, three-axis and turned mirrors with unmirrored controls; a held-out part whose key is already partly on.
Expected to fail on 78aae22ce3f (2.2.0): keyed parts come back unmoved and, mirrored, inside out.

Run through ``run_native_suites.py --include test_blender_character_shape_keys``; check ``character-shape-keys.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-character-shape-keys-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402  (bundled add-on path)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

from angelo_agent import character_compose  # noqa: E402

REPORT = OUT / "character-shape-keys.json"
state = {"success": False, "checks": {}, "measured": {}}

PLACE = Matrix.Translation((0.7, -1.3, 0.4))
TURN = Matrix.Rotation(0.6, 4, 'Z') @ Matrix.Rotation(0.3, 4, 'X')
MATRICES = {
    "turned_scaled": PLACE @ TURN @ Matrix.Diagonal((1.5, 1.0, 0.7, 1.0)),
    "two_axis_flip": PLACE @ Matrix.Diagonal((-1.0, -1.0, 1.0, 1.0)),
    "mirror_x": PLACE @ Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0)),
    "mirror_xyz": PLACE @ Matrix.Diagonal((-1.0, -1.0, -1.0, 1.0)),
    "turned_scaled_mirror": PLACE @ TURN @ Matrix.Diagonal((1.2, -0.8, 1.0, 1.0)),
}
RAISE = np.array((0.0, 0.0, 0.3))   # The key lifts the top ring (local z = 1) by this much.
SCALE, MOVE = (0.5, 0.5, 0.5), (0.1, -0.2, 0.05)
# Per matrix: baked (side, rest, key), moved (rest, key); plus join, join weights, garment push, coverage pose,
# held out.
EXPECTED = len(MATRICES) * 5 + 6


def check(name, value):
    state["checks"][name] = bool(value)


def box(name, matrix=None, key_value=0.0):
    """A closed box (local 0..1) wound outward, with a reference key and a key ``Raise`` lifting its top."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0.5, 0.5, 0.5)))
    bm.normal_update()   # recalc_face_normals reads the face normals.
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis")
    key = obj.shape_key_add(name="Raise", from_mix=False)
    for point in key.data:
        if point.co.z > 0.5:
            point.co.z += RAISE[2]
    key.value = key_value
    if matrix is not None:
        obj.matrix_world = matrix
    bpy.context.view_layer.update()
    return obj


def shown(obj, key_value=None):
    """World positions and signed volume of what the scene shows (``key_value``: ``Raise`` set first)."""
    keys = obj.data.shape_keys
    if key_value is not None:
        keys.key_blocks["Raise"].value = key_value
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(graph)
    mesh = evaluated.to_mesh()
    try:
        world = obj.matrix_world
        points = np.array([tuple(world @ v.co) for v in mesh.vertices])
        mesh.calc_loop_triangles()
        volume = 0.0
        for tri in mesh.loop_triangles:
            a, b, c = (points[i] for i in tri.vertices)
            volume += float(np.dot(a, np.cross(b, c))) / 6.0
        if world.to_3x3().determinant() < 0:
            volume = -volume
    finally:
        evaluated.to_mesh_clear()
    return points, volume


def same_points(a, b):
    """The same points as rows, order free (rows sorted lexicographically after rounding)."""
    if a.shape != b.shape:
        return False
    a, b = np.round(a, 4), np.round(b, 4)
    a, b = a[np.lexsort(a.T[::-1])], b[np.lexsort(b.T[::-1])]
    return bool(np.abs(a - b).max() < 1e-4)


def case(name, matrix):
    part = box("Keyed_" + name, matrix)
    rest, volume = shown(part, 0.0)
    raised, _ = shown(part, 1.0)
    shown(part, 0.0)
    joined = character_compose._one_mesh(None, [part], "Composed keyed " + name)
    after_rest, after_volume = shown(joined, 0.0)
    after_raised, _ = shown(joined, 1.0)
    state["measured"][name] = {"volume_before": round(volume, 6), "volume_after": round(after_volume, 6)}
    check("baked_side:" + name, volume > 0 and after_volume > 0 and abs(after_volume - volume) < 1e-4)
    check("baked_rest:" + name, same_points(after_rest, rest))
    check("baked_key:" + name, same_points(after_raised, raised))
    character_compose._move(joined, SCALE, MOVE)
    moved_rest, _ = shown(joined, 0.0)
    moved_raised, _ = shown(joined, 1.0)
    check("moved_rest:" + name, same_points(moved_rest, rest * SCALE + MOVE))
    check("moved_key:" + name, same_points(moved_raised, raised * SCALE + MOVE))


def join_case():
    """A keyed part joined with an unkeyed one listed first keeps its key."""
    plain = box("Plain")
    plain.shape_key_clear()
    plain.location.x = 3.0
    keyed = box("Keyed_join")
    bpy.context.view_layer.update()
    joined = character_compose._one_mesh(None, [plain, keyed], "Composed join")
    keys = joined.data.shape_keys
    check("join_keeps_keys", keys is not None and "Raise" in keys.key_blocks
          and len(joined.data.vertices) == 16)


def join_weights_case():
    """Two parts with a ``Raise`` key at weights 0 and 1 (two glTF nodes sharing a mesh) look the same after Join."""
    low, high = box("Weight_low"), box("Weight_high", key_value=1.0)
    high.location.x = 3.0
    bpy.context.view_layer.update()
    before = np.concatenate([shown(low)[0], shown(high)[0]])
    joined = character_compose._one_mesh(None, [low, high], "Composed weights")
    after, _ = shown(joined)
    raised = [b for b in joined.data.shape_keys.key_blocks if b != joined.data.shape_keys.reference_key]
    state["measured"]["join_weights_keys"] = sorted((b.name, round(b.value, 3)) for b in raised)
    check("join_keeps_each_parts_weight", same_points(after, before) and len(raised) == 2)
    # The longest name a key takes (63 bytes) with a 2-byte character across the cut a ".001" suffix needs (bytes
    # 59-60), and weights 1e-7 apart.
    long_name = "K" * 58 + "\u00e9" + "K" * 3
    first, second = box("Long_a"), box("Long_b")
    second.location.x = 3.0
    for obj, value in ((first, 0.4), (second, 0.4 + 1e-7)):
        block = obj.data.shape_keys.key_blocks["Raise"]
        block.name, block.value = long_name, value
    stored = sorted(obj.data.shape_keys.key_blocks[long_name].value for obj in (first, second))   # As Blender keeps them.
    bpy.context.view_layer.update()
    joined = character_compose._one_mesh(None, [first, second], "Composed long")
    keys = [b for b in joined.data.shape_keys.key_blocks if b != joined.data.shape_keys.reference_key]
    check("join_keeps_long_names_apart", len(keys) == 2 and len({b.name for b in keys}) == 2
          and stored[0] != stored[1] and sorted(b.value for b in keys) == stored)


def coverage_pose_case():
    """A garment whose key (on) moves it off the body covers nothing as placed: no body vertex is masked, where its
    rest shape around the body would hide them all."""
    body = box("Cover_body", Matrix.Translation((0.25, 0.25, 0.25)) @ Matrix.Diagonal((0.5, 0.5, 0.5, 1.0)))
    body.shape_key_clear()
    body = character_compose._one_mesh(None, [body], "Composed cover body")
    garment = box("Cover_garment", Matrix.Translation((-0.5, -0.5, -0.5)) @ Matrix.Diagonal((2.0, 2.0, 2.0, 1.0)))
    garment = character_compose._one_mesh(None, [garment], "Composed cover garment")
    away = garment.shape_key_add(name="Away", from_mix=False)
    for point in away.data:
        point.co.x += 10.0
    away.value = 1.0
    bpy.context.view_layer.update()
    share = character_compose._mask_hidden(body, [character_compose._bvh(garment)], 1.0)
    state["measured"]["coverage_pose_masked_share"] = share
    check("coverage_reads_the_pose_placed", share == 0.0)


def garment_case():
    """A keyed garment pushed outside a body keeps its key, and the key's offsets are the same after the push."""
    body = box("Body")
    body.shape_key_clear()
    body.scale = (1.0, 1.0, 1.0)
    garment = box("Garment", Matrix.Translation((0.05, 0.05, 0.1)) @ Matrix.Diagonal((0.9, 0.9, 0.8, 1.0)))
    garment = character_compose._one_mesh(None, [garment], "Composed garment")
    keys = garment.data.shape_keys
    before = np.array([tuple(k.co) for k in keys.key_blocks["Raise"].data]) - \
        np.array([tuple(k.co) for k in keys.reference_key.data])
    character_compose._push_outside(garment, body, 0.01)
    keys = garment.data.shape_keys
    rest, _ = shown(garment, 0.0)
    after = None if keys is None else np.array([tuple(k.co) for k in keys.key_blocks["Raise"].data]) - \
        np.array([tuple(k.co) for k in keys.reference_key.data])
    inside = int(np.sum(np.all((rest > 0.001) & (rest < 0.999), axis=1)))   # Strictly inside the 0..1 body.
    state["measured"]["garment_inside_after_push"] = inside
    check("garment_push_keeps_key", after is not None and np.abs(after - before).max() < 1e-5 and inside == 0)


def held_out_case():
    """A part whose key is already half on is shown the same after baking under a turned mirror."""
    matrix = MATRICES["turned_scaled_mirror"]
    part = box("Half_on", matrix, key_value=0.5)
    before, volume = shown(part)
    joined = character_compose._one_mesh(None, [part], "Composed half on")
    after, after_volume = shown(joined)
    check("held_out_half_on", same_points(after, before) and after_volume > 0 and abs(after_volume - volume) < 1e-4)


def main():
    try:
        for name, matrix in MATRICES.items():
            case(name, matrix)
        join_case()
        join_weights_case()
        garment_case()
        coverage_pose_case()
        held_out_case()
        state["success"] = len(state["checks"]) == EXPECTED and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CHARACTER_SHAPE_KEYS", json.dumps(
        {"success": state["success"], "checks": len(state["checks"]), "expected": EXPECTED,
         "failed": sorted(k for k, v in state["checks"].items() if not v)}), flush=True)
    sys.exit(0 if state["success"] else 1)


main()
