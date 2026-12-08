# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Start scenes and stand-in answers of the bevel one-shot tests (``oneshot-bevel-*``, ``oneshot-detail-set``).

Each test starts from the factory scene with a start file appended (``scenario_specs.start_file``): one object whose
bevels were applied long ago (no modifier, no history), or a surface and a detail placed on it. Everything here uses
stock Blender only (bmesh, bpy.data), never Angelo's own operators: the reference job runs in stock Blender, and the
stand-in answers must not grade the product with itself.
"""

import hashlib
import math
import time
from pathlib import Path

START = "start.blend"


def _mesh_object(bpy, name, bm, location=(0.0, 0.0, 0.0), smooth=False):
    for face in bm.faces:
        face.smooth = smooth
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def box(bpy, name, size, location, bevel=0.0, segments=1, profile=0.5):
    """A box of ``size`` centred on its origin at ``location``; every edge bevelled ``bevel`` (applied)."""
    import bmesh
    from mathutils import Matrix
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((*size, 1.0)))
    if bevel > 0.0:
        bmesh.ops.bevel(bm, geom=list(bm.edges) + list(bm.verts), offset=bevel, offset_type='OFFSET',
                        segments=segments, profile=profile, affect='EDGES', clamp_overlap=True)
    return _mesh_object(bpy, name, bm, location)


L_PROFILE = ((0.0, 0.0), (0.5, 0.0), (0.5, 0.06), (0.06, 0.06), (0.06, 0.4), (0.0, 0.4))   # x, z (metres)
L_DEPTH = 0.3


def l_bracket(bpy, name, location, chamfer=0.0):
    """An L-shaped bracket: ``L_PROFILE`` in XZ extruded ``L_DEPTH`` along Y; every edge chamfered ``chamfer``."""
    import bmesh
    bm = bmesh.new()
    front = [bm.verts.new((x, -L_DEPTH / 2, z)) for x, z in L_PROFILE]
    back = [bm.verts.new((x, L_DEPTH / 2, z)) for x, z in L_PROFILE]
    bm.faces.new(front[::-1])
    bm.faces.new(back)
    count = len(L_PROFILE)
    for i in range(count):
        j = (i + 1) % count
        bm.faces.new((front[i], front[j], back[j], back[i]))
    bm.normal_update()   # recalc_face_normals reads each face's normal (asserted valid).
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    if chamfer > 0.0:
        bmesh.ops.bevel(bm, geom=list(bm.edges) + list(bm.verts), offset=chamfer, offset_type='OFFSET',
                        segments=1, profile=0.5, affect='EDGES', clamp_overlap=True)
    return _mesh_object(bpy, name, bm, location)


def l_volume():
    """The sharp bracket's volume: its profile's area (shoelace) times its depth."""
    area = 0.0
    for (x0, z0), (x1, z1) in zip(L_PROFILE, L_PROFILE[1:] + L_PROFILE[:1]):
        area += x0 * z1 - x1 * z0
    return abs(area) / 2.0 * L_DEPTH


DOME_CENTRE, DOME_RADIUS = (0.0, -3.0, 0.0), 0.8
BOLT_RADIUS, BOLT_HEIGHT, BOLT_DIRECTION = 0.09, 0.07, (0.45, -0.55, 0.70)
# How far the bolt's flat base sits below the surface point it stands on: deeper than the sphere curves away under the
# base's rim (R - sqrt(R^2 - r^2), about 5 mm) plus the facets' sag below the true sphere (about 8 mm), so the base cuts
# the surface all round, as a person places a part to be joined.
BOLT_SINK = 0.02


def dome(bpy, name="Dome"):
    """A smooth-shaded sphere (32 x 16) sitting with its centre on the ground."""
    import bmesh
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=DOME_RADIUS)
    return _mesh_object(bpy, name, bm, DOME_CENTRE, smooth=True)


def bolt_frame():
    """Where the bolt stands: on the dome's surface along ``BOLT_DIRECTION``, its local Z out of the surface."""
    from mathutils import Matrix, Vector
    out = Vector(BOLT_DIRECTION).normalized()
    origin = Vector(DOME_CENTRE) + out * DOME_RADIUS
    return Matrix.Translation(origin) @ out.to_track_quat('Z', 'Y').to_matrix().to_4x4()


def bolt(bpy, name="Bolt"):
    """A hexagonal bolt head standing on the dome, its base ``BOLT_SINK`` below the surface."""
    import bmesh
    from mathutils import Matrix
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=6, radius1=BOLT_RADIUS, radius2=BOLT_RADIUS,
                          depth=BOLT_HEIGHT, matrix=Matrix.Translation((0.0, 0.0, BOLT_HEIGHT / 2 - BOLT_SINK)))
    obj = _mesh_object(bpy, name, bm)
    obj.matrix_world = bolt_frame()
    return obj


def bolt_volume():
    """About what joining the bolt adds: its part above the surface point (a regular hexagon's area times that height;
    the thin sliver between its base plane and the curved surface is left out)."""
    return 1.5 * math.sqrt(3.0) * BOLT_RADIUS ** 2 * (BOLT_HEIGHT - BOLT_SINK)


def make_start(bpy, folder, build, names):
    """Start job (``scenario_start_job``): a scene holding only what ``build(bpy)`` makes, saved as ``START``; then,
    as a trial does, the factory scene with that file appended. Returns what the manifest keeps."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    build(bpy)
    path = Path(folder) / START
    bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True, compress=False)
    data = path.read_bytes()
    saved = {"file": START, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "objects": list(names)}
    bpy.ops.wm.read_factory_settings(use_empty=False)
    started = time.perf_counter()
    appended = setup(bpy, bpy.context.scene, path, saved["sha256"], names)
    return dict(saved, append=appended, append_total_s=round(time.perf_counter() - started, 3))


def setup(bpy, scene, path, sha256, names):
    """Both sides, before the first message: the start file's objects appended into ``scene`` (SHA-256 checked)."""
    path = Path(path)
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != sha256:
        raise ValueError("Start file %s is not the one the references were made with (%s != %s)"
                         % (path, actual, sha256))
    with bpy.data.libraries.load(str(path), link=False) as (source, target):
        target.objects = [name for name in source.objects if name in names]
    appended = []
    for obj in target.objects:
        if obj is not None:
            scene.collection.objects.link(obj)
            appended.append(obj.name)
    return {"appended": sorted(appended), "sha256": actual}


def replace_mesh(bpy, name, new):
    """The stand-in answer's way to change an object's shape: ``new``'s mesh moves onto object ``name``."""
    obj = bpy.data.objects[name]
    old, obj.data = obj.data, new.data
    bpy.data.objects.remove(new)
    bpy.data.meshes.remove(old)
    return obj
