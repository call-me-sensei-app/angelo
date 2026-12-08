# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A real depsgraph handler can change a worker merge's ownership without granting cleanup of its own ID."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy

from angelo_agent import parallel_sessions, worker_material_check, worker_merge
from angelo_agent.refusal_codes import RefusalError


OUT = Path(os.environ["ANGELO_QA_DIR"])


def run():
    window = bpy.context.window_manager.windows[0]
    title = "Worker Ownership Fixture"
    mesh = bpy.data.meshes.new(title)
    part = bpy.data.objects.new(title, mesh)
    limit = part.constraints.new('LIMIT_LOCATION')  # Its built world needs a real evaluation.
    limit.use_min_x = True
    path = OUT / "part.blend"
    bpy.data.libraries.write(str(path), {part}, fake_user=True)
    bpy.data.objects.remove(part)
    bpy.data.meshes.remove(mesh)
    before = worker_material_check.ids()
    record = dict(window.scene.get(parallel_sessions.PART_KEY) or {})
    lead = SimpleNamespace(document=("fixture", window.scene.session_uid))
    independent = []

    def swap_data(scene, _depsgraph):
        if not independent and scene.collection.children.get(title) is not None:
            body = bpy.data.objects[title]
            handler_mesh = bpy.data.meshes.new("Independent handler mesh")
            independent.append(handler_mesh.session_uid)
            body.data = handler_mesh

    bpy.app.handlers.depsgraph_update_post.append(swap_data)
    try:
        try:
            worker_merge.merge(lead, window, {"parts": [{"worker": 1}]}, {1: (None, path)}, lambda _number: title)
        except RefusalError as refusal:
            assert refusal.code == "STALE_DEPENDENCY", str(refusal)
            assert refusal.partial_changes_possible is False
        else:
            raise AssertionError("Merge accepted data reassigned during evaluation")
    finally:
        bpy.app.handlers.depsgraph_update_post.remove(swap_data)
    assert len(independent) == 1, independent
    assert worker_material_check.ids() == before | set(independent)
    assert dict(window.scene.get(parallel_sessions.PART_KEY) or {}) == record


report = {"success": False}
try:
    run()
    report["success"] = True
except Exception:
    report["error"] = traceback.format_exc()
(OUT / "worker-merge-ownership.json").write_text(json.dumps(report, indent=2))
sys.exit(0 if report["success"] else 1)
