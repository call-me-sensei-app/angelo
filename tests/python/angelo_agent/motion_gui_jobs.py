# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MOTION job in the running app with a stand-in for the model, shared by the GUI suites test_blender_motion_job
and test_blender_motion_file_change: the machine, the installed models and the worker stood in for
(``motion_stand_in_worker.py``, the worker's own protocol, started as a separate process exactly as the real worker
is), a turned 1.4 m character away from the origin with its idle action, and a submit through the person's admission."""

import math
import os
import sys
from pathlib import Path

import bpy
from mathutils import Matrix

from qa_humanoid import humanoid, walk

HERE = Path(__file__).resolve().parent
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]
NAMES = {role: "Hero_" + role for role in ROLES}


def stand_ins(out):
    """The machine, the installed models and the worker, stood in for (the job's own code runs unchanged); the
    models' folder under ``out``."""
    from angelo_agent import motion_capability, motion_engine, motion_install, motion_runtime
    base = Path(out) / "motion"
    base.mkdir(parents=True, exist_ok=True)
    motion_install.root = lambda: base
    motion_install.installed = lambda b, pack: True
    motion_runtime.installed = lambda b, engine: True
    motion_capability.probe = lambda root: motion_capability.Facts("linux", "x86_64", 64.0, 500.0, ())
    motion_capability.assess = lambda engine, facts, sizes: motion_capability.Verdict("kimodo", True, (), "Stand-in",
                                                                                     "cpu")
    motion_engine.worker_script = lambda engine: HERE / "motion_stand_in_worker.py"
    paths = os.pathsep.join([str(HERE), str(Path(motion_install.__file__).resolve().parents[1])])

    def engine(b, name, encoder_on="cpu", gpu_index=-1):
        key = ("stand-in", name)
        if key not in motion_runtime._engines:
            motion_runtime._engines[key] = motion_engine.Engine(name, sys.executable, {"ANGELO_TEST_PATHS": paths})
        return motion_runtime._engines[key]
    motion_runtime.engine = engine


def build_scene():
    scene = bpy.context.scene
    hero = humanoid("Hero", NAMES, 1.4, 40, clavicles=True, root=False)
    hero.matrix_world = Matrix.Translation((2.0, 1.0, 0.0)) @ Matrix.Rotation(math.pi / 2, 4, 'Z')   # Faces +X.
    walk(hero, NAMES)
    hero.animation_data.action.name = "HeroIdle"
    door = bpy.data.objects.new("Door", None)
    scene.collection.objects.link(door)
    door.location = (6.0, 2.5, 0.0)
    bpy.context.view_layer.update()
    return hero, door


def submit(arguments, checks=None):
    """The request validated and admitted as the person's, then submitted to the job manager; its record."""
    from angelo_agent import job_host, job_spec, job_ui, ui
    request = job_spec.validate_job("angelo_job_start", dict(arguments))
    if checks is not None:
        checks["request_validates"] = request["kind"] == "MOTION"
    controller = ui.get_controller()
    window = bpy.context.window_manager.windows[0]
    request, runner = job_host._admit(controller, window, arguments, person=True)
    return job_ui.manager().submit(controller.state["id"], "", request, runner)
