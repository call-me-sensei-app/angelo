# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Two stock-modifier relation fixes, each run through Blender's real depsgraph (review-tk-stockfix, 10e64af4715).

- Boolean (``rna_modifier.cc``): switching only Operand Type from Object to Collection rebuilds the relations, so
  moving only the collection's cutter into the target cuts it. Without the fix the collection dependency is
  missing and the result stays uncut.
- Mask (``MOD_mask.cc``): a Mask whose linked armature's library is gone reopens as an Empty placeholder with no
  data; building relations must skip it instead of reading null data (the base crashes here).

Carried from E2's fixtures (``bugfix/v2.3.0-gn-kernel-bound`` cebbce6f896), standalone because the Geometry Nodes
live suite they lived in is held. Run through ``run_native_suites.py --include test_blender_stock_modifier_relations``
(BACKGROUND). No provider, account or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bmesh
import bpy

assert bpy.app.background and "--factory-startup" in sys.argv
OUT = Path(os.environ["ANGELO_QA_DIR"])
report = {"success": False, "checks": {}, "observed": {}}


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    report["observed"][name] = detail
    write()   # After each check: a crash in a later case (the Mask base) still leaves the earlier results.


def write():
    (OUT / "stock-modifier-relations.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")


def evaluated_volume(obj):
    """The volume of ``obj``'s evaluated mesh."""
    mesh = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    volume = bm.calc_volume()
    bm.free()
    return volume


def boolean_operand_type_switch():
    """Separate Object and Collection cutters preassigned, relations built in Object mode; then only Operand Type
    switches to Collection (its cutter outside the target), then only that cutter moves into the target."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0, 0, 0))
    hull = bpy.context.active_object
    hull.name = "BoolSwitchHull"
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.8, 0, 0))
    obj_cutter = bpy.context.active_object
    obj_cutter.name = "BoolSwitchObjCutter"
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(10.0, 0, 0))
    col_cutter = bpy.context.active_object
    col_cutter.name = "BoolSwitchColCutter"
    collection = bpy.data.collections.new("BoolSwitchCol")
    scene.collection.children.link(collection)
    collection.objects.link(col_cutter)
    mod = hull.modifiers.new("SwitchCut", "BOOLEAN")
    mod.operation, mod.solver = "DIFFERENCE", "FLOAT"
    mod.object, mod.collection, mod.operand_type = obj_cutter, collection, "OBJECT"
    bpy.context.view_layer.update()
    full = 8.0   # The 2 m cube.
    object_cut = evaluated_volume(hull)
    mod.operand_type = "COLLECTION"   # Only Operand Type: neither pointer is assigned again.
    bpy.context.view_layer.update()
    collection_far = evaluated_volume(hull)
    col_cutter.location = (0.8, 0, 0)   # Only the collection's cutter moves, into the target.
    bpy.context.view_layer.update()
    collection_moved = evaluated_volume(hull)
    volumes = {"object_cut": object_cut, "collection_far": collection_far, "collection_moved": collection_moved}
    check("boolean_object_operand_cuts", object_cut < full - 1e-3, volumes)
    check("boolean_collection_cutter_outside_leaves_it_whole", abs(collection_far - full) < 1e-3, volumes)
    check("boolean_operand_type_switch_cuts_when_only_the_member_moves", collection_moved < collection_far - 1e-3,
          volumes)


def mask_missing_library_reopen():
    """A linked armature on a Mask of an unweighted quad, Mask switched to Vertex Group, saved; the library moved
    aside and the file reopened and evaluated."""
    with tempfile.TemporaryDirectory(prefix="angelo-missing-mask-arm-") as folder:
        library, main = Path(folder) / "arm_lib.blend", Path(folder) / "main_missing_mask_arm.blend"
        bpy.ops.wm.read_factory_settings(use_empty=True)
        armature = bpy.data.objects.new("MissingLibArm", bpy.data.armatures.new("MissingLibArmData"))
        bpy.context.scene.collection.objects.link(armature)
        bpy.ops.wm.save_as_mainfile(filepath=str(library))

        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(str(library), link=True) as (_data_from, data_to):
            data_to.objects = ["MissingLibArm"]
        linked = data_to.objects[0]
        bpy.context.scene.collection.objects.link(linked)
        mesh = bpy.data.meshes.new("MissingMaskArmHullMesh")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
        hull = bpy.data.objects.new("MissingMaskArmHull", mesh)
        bpy.context.scene.collection.objects.link(hull)
        mask = hull.modifiers.new("Hide", "MASK")
        mask.armature = linked
        mask.mode = "VERTEX_GROUP"
        bpy.ops.wm.save_as_mainfile(filepath=str(main))
        library.rename(Path(folder) / "moved_aside.blend")

        bpy.ops.wm.open_mainfile(filepath=str(main), load_ui=False, use_scripts=False)
        hull = bpy.data.objects["MissingMaskArmHull"]
        mask = hull.modifiers["Hide"]
        bpy.context.view_layer.update()   # Relations are built here: the base read the placeholder's null data.
        placeholder = mask.armature
        kept = placeholder is not None and placeholder.type == "EMPTY" and placeholder.data is None
        faces = len(hull.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.polygons)
        mask.armature = None   # Cleared, Mask masks by the (empty) vertex group: every face goes.
        bpy.context.view_layer.update()
        cleared = len(hull.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.polygons)
        detail = {"placeholder_kept": kept, "faces": faces, "cleared_faces": cleared, "mode": mask.mode}
        check("mask_missing_library_placeholder_kept_with_null_data", kept and mask.mode == "VERTEX_GROUP", detail)
        check("mask_missing_library_quad_keeps_its_face", faces == 1, detail)
        check("mask_cleared_reference_masks_every_face", cleared == 0, detail)


try:
    boolean_operand_type_switch()
    mask_missing_library_reopen()
    report["success"] = bool(report["checks"]) and all(report["checks"].values())
except Exception:   # noqa: BLE001  The receipt records any failure; the suite then exits non-zero.
    report["traceback"] = traceback.format_exc()
    raise
finally:
    write()
assert report["success"], report
