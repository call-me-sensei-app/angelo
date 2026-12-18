# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural Motion ZIP. One approved output, fixed source files, no scene-supplied code or paths."""

import json
from pathlib import Path
import time
from zipfile import ZIP_DEFLATED, ZipFile

from .engine_export_errors import ExportFailure

_PLUGIN = "AngeloMotion/Source/AngeloMotion/"
_FILES = {
    "UNITY": ("AngeloMotion.cs",),
    "GODOT": ("angelo_motion.gd",),
    "UNREAL": ("AngeloMotion/AngeloMotion.uplugin", _PLUGIN + "AngeloMotion.Build.cs",
               _PLUGIN + "AngeloMotionComponent.h", _PLUGIN + "AngeloMotionComponent.cpp"),
}
_INSTALL = {
    "UNITY": """Unity 6
Copy AngeloMotion.cs and Motion.json into Assets. Use one copy of the script per project.
Use a Generic rig with Optimize Game Objects disabled. Add AngeloMotion to the parent
of the bones in the bind pose. Assign Motion.json to Motion. Avoid another Animator
writing the same bones. The frame of reference is the host transform.
Use Seek(seconds), SetPoseTurn(pose, bone, quaternion) and PoseOffsets in metres.""",
    "GODOT": """Godot 4
Place angelo_motion.gd and Motion.json together. Attach the script to a Node3D and
assign the character's Skeleton3D to skeleton. Set motion_file to the JSON path.
Include *.json in the project's non-resource export filter. Disable competing animation
tracks. Use seek(seconds), set_pose_turn(pose, bone, quaternion) and pose_offsets in metres.""",
    "UNREAL": """Unreal Engine 5
Copy AngeloMotion to Plugins in a C++ project and rebuild the editor target.
Enable the plugin. On an actor add a Poseable Mesh with the matching skeletal mesh,
then add Angelo Motion. It reads the bundled Motion.json on BeginPlay.
Use Seek(seconds), SetPoseTurn(pose, bone, rotator) and PoseOffsets in centimetres.
For another take reuse the plugin and call LoadMotion with the JSON text and mesh.""",
}


def contents(data):
    target = data["engine"]
    root = Path(__file__).with_name("procedural")
    payload = {name: (root / name).read_bytes() for name in _FILES[target]}
    prefix = "AngeloMotion/" if target == "UNREAL" else ""
    payload[prefix + "LICENSE.md"] = (root / "LICENSE.md").read_bytes()
    payload[prefix + "Motion.json"] = json.dumps(data, allow_nan=False, separators=(",", ":")).encode()
    guide = _INSTALL[target] + """

This is an animation package for the same character. Export your skinned model
separately in the bind pose. Keep the original deform bone names, proportions and
scale. One player drives one skeleton. Start with travel and speed at 1.
Travel scales horizontal hip displacement. Animated movement stays inside the
character component. Gameplay controls its owner and collision separately.
Pose indices start at zero. Joint edits rotate the subtree in character space.
Enable floor tracing to plant on colliders or supply a lift for each foot.
The solver clamps targets outside leg reach. Use a level, upright character.
No model service is needed. The source take supplies the reference movement.

Pose arrival times in seconds
"""
    guide += "".join(f"{i}    {f / data['fps']:.5f}\n" for i, f in enumerate(data["poses"]))
    payload["README.txt"] = guide.encode()
    return payload


def export_take(context, path, request):
    from .engine_export_files import witness_readback
    from .motion_export_data import sample
    from .owned_paths import require_writable
    started = time.perf_counter()
    require_writable(path)
    data = sample(context, request["target"], request.get("selection_only", False))
    payload = contents(data)
    try:
        with ZipFile(path, "x", compression=ZIP_DEFLATED, compresslevel=3) as archive:
            for name, blob in payload.items():
                archive.writestr(name, blob)
        size = Path(path).stat().st_size
    except OSError as error:
        raise ExportFailure("write") from error
    verify_start = time.perf_counter()
    with witness_readback(path, size), ZipFile(path) as check:
        if check.namelist() != list(payload) or any(check.read(k) != v for k, v in payload.items()):
            raise ExportFailure("readback_changed")
    return dict(target=data["engine"], format="PROCEDURAL", verified=True, verdict="clean", bytes=size,
                frames=data["frames"], fps=data["fps"], poses=len(data["poses"]), bones=len(data["bones"]),
                exported_objects=1, export_ms=round((verify_start - started)*1000, 1),
                preflight={"findings": []}, readback=dict(importer="ZIP", findings=[], clips=1,
                ms=round((time.perf_counter() - verify_start)*1000, 1)))
