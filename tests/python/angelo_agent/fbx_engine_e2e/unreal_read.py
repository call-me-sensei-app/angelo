# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Unreal side of fbx_engine_e2e/run_engines.py, run as the test project's ``Content/Python/init_unreal.py`` in
a headless Unreal Editor. Imports every FBX in ``ANGELO_UNREAL_MODELS`` with the editor's default import pipeline and
reads what Unreal made as plain facts: skeletal meshes (the skeleton's bones with parent and reference-pose world
position, morph target names, bounds), static meshes (bounds), animation sequences (name, play length in seconds).
Lengths are Unreal's (centimetres). Writes ``ANGELO_UNREAL_REPORT`` and quits. Test only.
"""

import json
import os
import traceback

import unreal

MODELS = os.environ["ANGELO_UNREAL_MODELS"]
REPORT = os.environ["ANGELO_UNREAL_REPORT"]
report = {"engine": unreal.SystemLibrary.get_engine_version(), "files": {}}


def _vector(v):
    return [v.x, v.y, v.z]


def _box(origin, extent):
    return {"low": [o - e for o, e in zip(_vector(origin), _vector(extent))],
            "high": [o + e for o, e in zip(_vector(origin), _vector(extent))]}


def skeleton(mesh):
    pose = unreal.AnimPoseExtensions.get_reference_pose(mesh.skeleton)
    modifier = unreal.SkeletonModifier()
    modifier.set_skeletal_mesh(mesh)
    bones = []
    for name in unreal.AnimPoseExtensions.get_bone_names(pose):
        transform = unreal.AnimPoseExtensions.get_bone_pose(pose, name, unreal.AnimPoseSpaces.WORLD)
        parent = str(modifier.get_parent_name(name))
        bones.append({"name": str(name), "parent": "" if parent == "None" else parent,
                      "head": _vector(transform.translation)})
    return bones


def read(file):
    task = unreal.AssetImportTask()
    task.filename = os.path.join(MODELS, file)
    task.destination_path = "/Game/Models/" + file.replace(".", "_")
    task.automated = True
    task.save = False
    task.replace_existing = True
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    entry = {"skeletons": [], "meshes": [], "clips": []}
    seen_skeletons = set()
    for path in task.imported_object_paths:
        asset = unreal.EditorAssetLibrary.load_asset(path)
        if isinstance(asset, unreal.SkeletalMesh):
            bounds = asset.get_bounds()
            rig = asset.skeleton.get_path_name()
            if rig not in seen_skeletons:
                entry["skeletons"].append(skeleton(asset))
                seen_skeletons.add(rig)
            entry["meshes"].append(dict(_box(bounds.origin, bounds.box_extent), name=asset.get_name(), skinned=True,
                                        shape_keys=[str(n) for n in asset.get_all_morph_target_names()]))
        elif isinstance(asset, unreal.StaticMesh):
            box = asset.get_bounding_box()
            entry["meshes"].append({"name": asset.get_name(), "low": _vector(box.min), "high": _vector(box.max),
                                    "shape_keys": []})
        elif isinstance(asset, unreal.AnimSequence):
            entry["clips"].append({"name": asset.get_name(), "seconds": asset.get_play_length()})
    return entry


def main():
    for file in sorted(os.listdir(MODELS)):
        if file.endswith(".fbx"):
            try:
                report["files"][file] = read(file)
            except Exception:
                report["files"][file] = {"error": traceback.format_exc()[-1500:]}
    with open(REPORT, "w") as stream:
        json.dump(report, stream, indent=1)
    unreal.SystemLibrary.quit_editor()


try:
    main()
except Exception:
    report["error"] = traceback.format_exc()
    with open(REPORT, "w") as stream:
        json.dump(report, stream, indent=1)
    unreal.SystemLibrary.quit_editor()
