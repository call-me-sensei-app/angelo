#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standalone Angelo Lite format converter between stock ``.blend`` and compact ``.angelo`` (file or bundle).

Run with Angelo's bundled Python in isolated mode (zero Blender startup, zero GPU, cross-platform)::

    <bundled python> -I scripts/angelo/angelo_convert.py scene.blend scene.angelo
    <bundled python> -I scripts/angelo/angelo_convert.py scene.angelo scene.blend
    <bundled python> -I scripts/angelo/angelo_convert.py ./project_folder project.angelo
    <bundled python> -I scripts/angelo/angelo_convert.py project.angelo ./unpacked_project
    <bundled python> -I scripts/angelo/angelo_convert.py verify project.angelo
    <bundled python> -I scripts/angelo/angelo_convert.py inspect scene.blend

Single-scene ``.angelo`` files restore to a single stock ``.blend``; multi-scene ``.angelo`` bundles
(from concurrent edits or linked-library projects) unpack cleanly into a folder of stock ``.blend``
files (or a concurrent ``.angelo`` workspace directory with ``--unpack-mode angelo-dir``).
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons_core"))

try:
    from angelo_agent.studios.blend_compact.cli import run_cli  # noqa: E402
except ModuleNotFoundError as exc:
    hint = (
        "Angelo.app/Contents/Resources/<ver>/python/bin/python3"
        if sys.platform == "darwin"
        else ("<Angelo>\\<ver>\\python\\bin\\python.exe" if sys.platform == "win32" else "<Angelo>/<ver>/python/bin/python3")
    )
    msg = f"Missing module '{exc.name}'. Run with Angelo's bundled Python: {hint} -I scripts/angelo/angelo_convert.py ..."
    sys.stdout.write(json.dumps({"ok": False, "code": "unavailable", "exit": 3, "message": msg, "error": msg}) + "\n")
    sys.stderr.write(f"error: {msg}\n")
    sys.exit(3)

if __name__ == "__main__":
    sys.exit(run_cli(prog="angelo-convert"))
