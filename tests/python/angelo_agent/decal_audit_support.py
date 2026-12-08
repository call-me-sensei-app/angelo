# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared by the decal audit's background suites (test_blender_decal_bake_audit.py,
test_blender_decal_identity.py): a UV-mapped host with its own material, a scene that holds only what it is given,
and the run that keeps every section independent and writes results.json. Imported after the suite set its
environment and registered the decal properties (``decals_suite_support``)."""

import json
import os
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np

from decals_suite_support import check, mesh_object, report

BYTE = 1.0 / 255.0   # A byte image stores 0.25 as 64/255.
OUT = Path(os.environ["ANGELO_QA_DIR"])


def uv_plane(name, colour=(0.05, 0.1, 0.6, 1.0)):
    plane = mesh_object(name, lambda bm: bmesh.ops.create_grid(bm, x_segments=2, y_segments=2, size=1.0))
    uv = plane.data.uv_layers.new(name="UVMap")
    for loop in plane.data.loops:
        co = plane.data.vertices[loop.vertex_index].co
        uv.data[loop.index].uv = (co.x + 0.5, co.y + 0.5)
    material = bpy.data.materials.new(name + " Paint")
    material.use_nodes = True
    material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = colour
    plane.data.materials.append(material)
    bpy.context.view_layer.update()
    return plane, material


def painted(name, size, value):
    """An image of the person's: ``size`` px square, every channel ``value``."""
    image = bpy.data.images.new(name, size, size)
    image.pixels.foreach_set(np.full(size * size * 4, value, dtype=np.float32))
    return image


def keeps(image, size, value):
    return tuple(image.size) == (size, size) and np.allclose(np.array(image.pixels[:]), value, atol=BYTE)


def run(title, sections):
    """Each section on its own (a failure in one never hides another's checks), then the report."""
    for section in sections:
        try:
            section()
            check(section.__name__ + "_ran", True)
        except Exception:
            check(section.__name__ + "_ran", False, error=traceback.format_exc()[-1500:])
            traceback.print_exc()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
    failed = sorted(name for name, passed in report["checks"].items() if not passed)
    print(title, "failed checks:", json.dumps(failed))
    print(title, "observed:", json.dumps(report["observed"], default=str)[:8000])
    assert report["success"], failed
