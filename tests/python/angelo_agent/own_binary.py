# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether a GUI or background suite runs in an Angelo build and not a stale Blender beside it (a macOS build tree
keeps an older Blender.app next to Angelo.app).

macOS runs Angelo.app/Contents/MacOS/Angelo and Windows Angelo.exe. The Linux package's executable is ``blender``,
started by the ``angelo`` launcher beside it (release/bin/angelo), so ``bpy.app.binary_path`` ends in ``/blender``
there: it is Angelo's when that launcher sits beside it (``app_launch.launcher``: what the file is, never C's run
permission). Suites import this instead of comparing names (2026-11-27: four suites failed on every Linux install).
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "addons_core"))
from angelo_agent.app_launch import launcher  # noqa: E402


def is_angelo(binary_path, platform=None):
    """True for Angelo's own executable on ``platform`` (default: this one)."""
    name = re.split(r"[\\/]", str(binary_path))[-1].lower()   # either separator: a Windows path on any host
    if name in {"angelo", "angelo.exe"}:
        return True
    # Linux: the package's executable, whose launcher (an executable ``angelo``) sits beside it.
    return launcher(binary_path, platform or sys.platform) != str(binary_path)
