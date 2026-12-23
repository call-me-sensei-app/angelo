# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural export through file and approved agent destinations, no model or engine required."""
import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
from types import SimpleNamespace
import traceback
from zipfile import ZipFile

import bpy
import qa_operator
from qa_humanoid import humanoid, walk
from angelo_agent import engine_check_host, engine_check_spec, motion_combo_spec, owned_paths
from angelo_agent.engine_export_ui import ANGELO_OT_engine_export
from angelo_agent.files import FileWorkspace

out = Path(os.environ["ANGELO_QA_DIR"])
checks = {}


def write_browser(path, engine):
    operator = qa_operator.stand_in(ANGELO_OT_engine_export, filepath=str(path), target=engine,
                                   file_format="PROCEDURAL", selection_only=True, report=lambda *_: None)
    with owned_paths.vouched_during([str(path)], folder=False):
        return operator.execute(SimpleNamespace(window=None))


def test():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Held out: rootless rig, renamed hips, no clavicles, different proportions, a rotated object.
    names = {"Hips": "Center"}
    rig = humanoid("Walker", names, 2.13, 35, False, False)
    rig.select_set(True)
    rig.rotation_euler.z = 1.2
    names.update({b.name: b.name for b in rig.data.bones})
    walk(rig, names)
    scene = bpy.context.scene
    scene.frame_set(8, subframe=.375)
    action = rig.animation_data.action
    path = out / "keep.zip"
    path.write_bytes(b"original")
    checks["missing_take_no_overwrite"] = write_browser(path, "UNITY") == {"CANCELLED"} and path.read_bytes() == b"original"
    recipe = motion_combo_spec.recipe({"poses": [{"frame": 1}, {"frame": 16, "hold": 2},
                                                {"frame": 40, "gap": 22}]})
    action[motion_combo_spec.PROPERTY] = motion_combo_spec.stored(recipe)
    bpy.ops.object.mode_set(mode='POSE')
    root = out / "workspace"
    root.mkdir()
    controller = SimpleNamespace(files=FileWorkspace(root))
    for target in ("GODOT", "UNREAL", "UNITY"):
        filename = target + ".zip"
        path = out / filename
        checks[target + "_browser"] = write_browser(path, target) == {"FINISHED"}
        (root / filename).write_bytes(b"prior")
        args = engine_check_spec.validate_engine(engine_check_spec.EXPORT,
                                                 dict(target=target, format="PROCEDURAL", output=filename))
        row = engine_check_host.execute(controller, None, engine_check_spec.EXPORT, args)
        assert row["verified"] and row["published"], row
        checks[target + "_no_overwrite"] = (root / filename).read_bytes() == b"prior"
        with ZipFile(path) as browser, ZipFile(root / row["output"]) as agent:
            checks[target + "_same"] = (agent.namelist() == browser.namelist() and
                                        all(agent.read(k) == browser.read(k) for k in agent.namelist()))
            prefix = "AngeloMotion/" if target == "UNREAL" else ""
            assert browser.read(prefix + "LICENSE.md").startswith(b"MIT License")
            take = json.loads(browser.read(prefix + "Motion.json"))
            assert take["engine"] == target and take["frames"] == 40
            assert take["poses"] == [0, 15, 39] and take["releases"] == [0, 17, 39]
            assert take["bones"][take["hips"]] == "Center"
            assert len(take["samples"]) == 40 * len(take["bones"]) * 7
            up = 2 if target == "UNREAL" else 1
            unit = 100 if target == "UNREAL" else 1
            assert abs(take["rest"][take["hips"] * 3 + up] / unit - 2.13 / 1.8) < .0001
        checks[target + "_intact"] = (rig.mode == "POSE" and rig.animation_data.action == action and
                                      scene.frame_current == 8 and scene.frame_subframe == .375)
    rig.scale.z = 2
    bpy.context.view_layer.update()
    blocked = out / "unsafe.zip"
    checks["non_uniform"] = write_browser(blocked, "GODOT") == {"CANCELLED"} and not blocked.exists()


result = {"checks": checks}
try:
    test()
except Exception:
    result["error"] = traceback.format_exc()
    checks["exception"] = False
result["success"] = bool(checks) and all(checks.values())
(out / "procedural.json").write_text(json.dumps(result, indent=2))
print("ANGELO_PROCEDURAL", result)
