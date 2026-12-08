# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera autofocus renders in EEVEE (doc/angelo/camera_look.rst, "Autofocus" and "Validation").

Background, needs_opengl (the manifest's flag for a working GPU backend: OpenGL, Metal or Vulkan): EEVEE draws on
the GPU, so this suite runs on a GPU machine, and the runner skips it (never passes it) where it is told the machine
has none (ANGELO_QA_NO_OPENGL). It runs test_blender_autofocus's render phases with EEVEE alone, on the same held-out
scenes and the same independent expectations (Blender's own ``Scene.ray_cast`` through ``Camera.view_frame``): a
render with autofocus equals a render focused by hand at the ray-cast depth, a render focused elsewhere differs, and
an animation render of a subject walking towards the camera equals hand-keyed focus frame by frame. A render EEVEE
cannot make fails the suite. Cycles' renders and every check that renders nothing stay in test_blender_autofocus.
Writes autofocus-eevee.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import test_blender_autofocus as autofocus  # noqa: E402  Its phases and fixtures; its run is only under __main__.

autofocus.ENGINES = ("BLENDER_EEVEE",)
autofocus.REPORT_NAME = "autofocus-eevee.json"
autofocus.run((autofocus.engines_agree, autofocus.animation_renders))
