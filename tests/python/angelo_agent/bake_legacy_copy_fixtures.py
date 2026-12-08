# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native legacy copy operators while guarded bake recovery refuses."""

from contextlib import contextmanager
from pathlib import Path

import bpy


def view_context(window):
    area = next(area for area in window.screen.areas if area.type == "VIEW_3D")
    region = next(region for region in area.regions if region.type == "WINDOW")
    return {"window": window, "area": area, "region": region}


@contextmanager
def seeded_clipboards(window, seed, material):
    scene, layer = window.scene, window.view_layer
    active = layer.objects.active
    selected = [obj for obj in layer.objects if obj.select_get(view_layer=layer)]
    rig = None
    try:
        with bpy.context.temp_override(**view_context(window)):
            with bpy.context.temp_override(active_object=seed, object=seed, selected_objects=[seed],
                                           material=material):
                assert bpy.ops.view3d.copybuffer() == {"FINISHED"}
                assert bpy.ops.material.copy() == {"FINISHED"}
            assert bpy.ops.object.armature_add() == {"FINISHED"}
            rig = layer.objects.active
            assert bpy.ops.object.mode_set(mode="POSE") == {"FINISHED"}
            try:
                rig.pose.bones[0].select = True
                assert bpy.ops.pose.copy() == {"FINISHED"}
            finally:
                bpy.ops.object.mode_set(mode="OBJECT")

        # Blender's clipboard files use the TEMP base, one level above its session temp directory.
        root = Path(bpy.app.tempdir).parent
        names = ("copybuffer.blend", "copybuffer_material.blend", "copybuffer_pose.blend")
        yield rig, {root / name: (root / name).read_bytes() for name in names}
    finally:
        if window.scene != scene:
            window.scene = scene
        if rig is not None:
            armature = rig.data
            bpy.data.objects.remove(rig, do_unlink=True)
            bpy.data.armatures.remove(armature)
        for obj in layer.objects:
            obj.select_set(obj in selected, view_layer=layer)
        layer.objects.active = active


def _refused(operation):
    try:
        operation()
    except RuntimeError as error:
        return "Job recovery is incomplete" in str(error)
    return False


def refused_legacy_copies(window, target, surface, seed, rig, clipboards, check):
    scene, layer = window.scene, window.view_layer
    scenes, objects = set(bpy.data.scenes), set(bpy.data.objects)
    materials, meshes = set(bpy.data.materials), set(bpy.data.meshes)
    with bpy.context.temp_override(**view_context(window)):
        for method in ("EMPTY", "FULL_COPY"):
            check("refused_scene_" + method.lower(), _refused(lambda: bpy.ops.scene.new(type=method)))
            check(method.lower() + "_leaves_scene_and_datablocks_intact",
                  window.scene == scene and set(bpy.data.scenes) == scenes
                  and set(bpy.data.objects) == objects and set(bpy.data.materials) == materials)
            if window.scene != scene:
                window.scene = scene

        for obj in layer.objects:
            obj.select_set(obj in (target, seed), view_layer=layer)
        layer.objects.active = target
        check("refused_deep_duplicate", _refused(lambda: bpy.ops.object.duplicate(linked=False)))
        check("refused_named_duplicate",
              _refused(lambda: bpy.ops.object.add_named(linked=False, session_uid=target.session_uid)))
        check("refused_duplicates_keep_ids_and_selection", layer.objects.active == target
              and set(bpy.context.selected_objects) == {target, seed}
              and set(bpy.data.objects) == objects and set(bpy.data.materials) == materials
              and set(bpy.data.meshes) == meshes)
        independent = bpy.data.objects.new("Independent clipboard root", None)
        try:
            with bpy.context.temp_override(active_object=target, object=target,
                                           selected_objects=[independent, target], material=surface):
                check("refused_view3d_clipboard", _refused(bpy.ops.view3d.copybuffer))
                check("refused_material_clipboard", _refused(bpy.ops.material.copy))
        finally:
            bpy.data.objects.remove(independent)

        layer.objects.active = rig
        rig.select_set(True, view_layer=layer)
        assert bpy.ops.object.mode_set(mode="POSE") == {"FINISHED"}
        try:
            bone = rig.pose.bones[0]
            bone.hide, bone.select = True, True
            check("refused_pose_clipboard", _refused(bpy.ops.pose.copy))
            check("refused_pose_copy_preserves_hidden_bone_selection", bone.hide and bone.select)
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")

    outliner = next((area for area in window.screen.areas if area.type == "OUTLINER"), None)
    changed_area = outliner is None
    if changed_area:
        outliner = view_context(window)["area"]
        outliner.type = "OUTLINER"
    try:
        outliner.tag_redraw()
        yield   # The Outliner builds its tree when it draws.
        region = next(region for region in outliner.regions if region.type == "WINDOW")
        with bpy.context.temp_override(window=window, area=outliner, region=region):
            assert bpy.ops.outliner.select_all(action="SELECT") == {"FINISHED"}
            check("refused_outliner_clipboard", _refused(bpy.ops.outliner.id_copy))
    finally:
        if changed_area:
            outliner.type = "VIEW_3D"
    check("refused_clipboard_copies_keep_the_previous_files",
          all(path.is_file() and path.read_bytes() == data for path, data in clipboards.items()))
