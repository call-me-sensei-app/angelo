# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``angelo_app_launch`` under the agent's name: how Angelo starts another Angelo process.

The helper lives outside this package (``scripts/modules/angelo_app_launch.py``) because ``angelo_render_device``
starts a child from a plain background render and must not import the agent package. This name is the same module
object, not a copy: its constants and patches are shared.
"""

import sys

try:
    import angelo_app_launch as _module
except ImportError:   # A checkout's tests without Blender: the file beside scripts/addons_core, loaded by its path.
    # Never by putting scripts/modules on sys.path: it holds Blender's own ``bpy`` package, which an ``import bpy``
    # there would find and fail on outside Blender.
    import importlib.util
    from pathlib import Path
    _spec = importlib.util.spec_from_file_location(
        "angelo_app_launch", Path(__file__).resolve().parents[2] / "modules" / "angelo_app_launch.py")
    _module = importlib.util.module_from_spec(_spec)
    sys.modules["angelo_app_launch"] = _module
    _spec.loader.exec_module(_module)

sys.modules[__name__] = _module
