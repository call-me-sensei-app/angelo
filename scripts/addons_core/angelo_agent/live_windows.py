# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``angelo_live_windows`` under the agent's name: the one walk over windows and areas (doc/angelo/ui_kit.rst,
"Windows and areas").

The helper lives outside this package (``scripts/modules/angelo_live_windows.py``) because ``angelo_render_device``
and the Console bootstraps walk windows too and must not import the agent package. This name is the same module
object, not a copy.
"""

import sys

try:
    import angelo_live_windows as _module
except ImportError:   # A checkout's tests without Blender: the file beside scripts/addons_core, loaded by its path.
    # Never by putting scripts/modules on sys.path: it holds Blender's own ``bpy`` package, which an ``import bpy``
    # there would find and fail on outside Blender.
    import importlib.util
    from pathlib import Path
    _spec = importlib.util.spec_from_file_location(
        "angelo_live_windows", Path(__file__).resolve().parents[2] / "modules" / "angelo_live_windows.py")
    _module = importlib.util.module_from_spec(_spec)
    sys.modules["angelo_live_windows"] = _module
    _spec.loader.exec_module(_module)

sys.modules[__name__] = _module
