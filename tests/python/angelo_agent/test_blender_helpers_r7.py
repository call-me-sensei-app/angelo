# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers r7–r9 regressions through Blender's operators: ordinary inputs the reviews found refused or misread
(review-helpers-230-r7/r8/r9). Writes helpers-r7.json."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import gc
import json
import math
try:
    import resource
except ImportError:
    resource = None
import tempfile
import time
import traceback
import tracemalloc
from pathlib import Path
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Euler, Matrix

from angelo_agent import helpers_origin_motion, helpers_scene, helpers_set_down  # noqa: E402
from test_blender_helpers import OUT, TOL, fresh, low_z, select, world  # noqa: E402
from test_blender_helpers_r5 import _box_support  # noqa: E402
from test_blender_helpers_review import call, mesh_object, names, refuses  # noqa: E402

REPORT = {"phase": "start", "success": False, "checks": {}, "timings": []}


def _world_f64(obj):
    """Production float64 world conversion (helpers_scene.world) matching Set Down's operator path."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    with helpers_scene.evaluated_mesh(evaluated) as mesh:
        return (helpers_scene.world(helpers_scene.coordinates(mesh.vertices), evaluated.matrix_world),
                helpers_scene.triangles(mesh))


def check(name, passed):
    REPORT["checks"][name] = bool(passed)


def _memory_sample(*, status_path=Path("/proc/self/status"), platform=None, resource_mod=None):
    """Portable RSS probe: Linux current VmRSS (MiB), POSIX peak ru_maxrss (MiB; bytes on macOS, KiB elsewhere),
    or unavailable with an explicit reason (e.g. Windows). Never mixes current and peak RSS."""
    plat = sys.platform if platform is None else platform
    res = resource if resource_mod is None else resource_mod
    try:
        for line in Path(status_path).read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return {"kind": "current_rss_mib", "mib": int(line.split()[1]) / 1024.0, "reason": None}
    except OSError:
        pass
    if res is None:
        return {"kind": None, "mib": None, "reason": f"RSS unavailable on {plat} (no /proc/self/status or resource)"}
    divisor = (1024.0 * 1024.0) if plat == "darwin" else 1024.0
    return {"kind": "peak_rss_mib", "mib": res.getrusage(res.RUSAGE_SELF).ru_maxrss / divisor, "reason": None}


def _rss_delta(before, after):
    """Compare two samples of the same RSS kind only; returns (delta_mib, kind, skip_reason)."""
    if before["kind"] is None or after["kind"] is None:
        return None, None, before["reason"] or after["reason"] or "RSS unavailable"
    if before["kind"] != after["kind"]:
        return None, None, f"mismatched RSS kinds: {before['kind']} vs {after['kind']}"
    return round(after["mib"] - before["mib"], 2), before["kind"], None


def _box_geometry(center, half):
    cx, cy, cz = center
    hx, hy, hz = half
    verts = [(cx + sx * hx, cy + sy * hy, cz + sz * hz)
             for sz in (-1, 1) for sy in (-1, 1) for sx in (-1, 1)]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    return verts, faces


def cad_cavity_gap():
    """r7/r8 MUST 3 & r9 MUST 5: a 128 m enclosure whose cavity ends 3 * 2^-15 m (0.09 mm) from one end — both
    axis-aligned and sheared sloped walls (x' = x - 2y), at the origin and translated 1 km along Y — plus held-out
    3D-rotated translated cavities and genuinely touching rotated shells."""
    gap = 3 * 2.0 ** -15
    for label, far in (("", 0), ("_1km_along_y", 1024)):
        outer = ((0, far, 10), (64, 5, 5))
        inner = ((2 - gap / 2, far, 10), (62 - gap / 2, 4, 4))   # x from -60 to 64 - gap: wide clearance elsewhere.
        prop = _box_support([outer, inner], (0, far + 0.125, 7), 2)
        support = next(obj for obj in bpy.context.scene.objects if obj.name.startswith("Joined unwelded boxes"))
        shells = helpers_set_down._Volume(*(lambda w: (np.asarray(w[0]), np.asarray(w[1])))(world(support))).shells
        outer_shell, inner_shell = sorted(shells, key=lambda shell: -(shell.high - shell.low).prod())
        check("cad_cavity_is_nested_not_touching" + label, outer_shell.encloses(inner_shell))
        check("cad_cavity_seats_on_its_floor" + label, call(bpy.ops.angelo.set_down, objects=names(prop),
                                                             support="SURFACE") and abs(low_z(prop) - 6) < TOL)

    # r9 MUST 5: shear x' = x - 2y, compare at y = 0 and translated by +1,024 m in Y.
    for label, far in (("", 0), ("_1km_along_y", 1024)):
        fresh()
        ov, of = _box_geometry((0, 0, 10), (64, 5, 5))
        iv, inf = _box_geometry((2 - gap / 2, 0, 10), (62 - gap / 2, 4, 4))
        sheared = lambda p: (p[0] - 2.0 * p[1], p[1] + far, p[2])
        support = mesh_object("Sheared CAD enclosure", [sheared(p) for p in ov] + [sheared(p) for p in iv],
                              of + [tuple(i + 8 for i in face) for face in inf])
        pv, pf = _box_geometry((0, far, 7.5), (0.5, 0.5, 0.5))
        prop = mesh_object("Sheared cavity prop", pv, pf)
        select([prop])
        bpy.context.view_layer.update()
        shells = helpers_set_down._Volume(*(lambda w: (np.asarray(w[0]), np.asarray(w[1])))(world(support))).shells
        outer_shell, inner_shell = sorted(shells, key=lambda shell: -(shell.high - shell.low).prod())
        check("cad_sheared_cavity_is_nested_not_touching" + label, outer_shell.encloses(inner_shell))
        check("cad_sheared_cavity_seats_on_its_floor" + label, call(bpy.ops.angelo.set_down, objects=names(prop),
                                                                     support="SURFACE") and abs(low_z(prop) - 6) < TOL)

    # Held-out: 3D-rotated & translated sheared cavity stays nested (production float64 world path + real Set Down).
    fresh()
    ov, of = _box_geometry((0, 0, 10), (64, 5, 5))
    iv, inf = _box_geometry((2 - gap / 2, 0, 10), (62 - gap / 2, 4, 4))
    rot = Matrix.Translation((2048.0, -4096.0, 512.0)) @ Euler((0.37, -0.52, 1.13), 'XYZ').to_matrix().to_4x4()
    iv_sheared = [(p[0] - 2.0 * p[1], p[1], p[2]) for p in iv]
    support = mesh_object("Rotated CAD enclosure",
                          [(p[0] - 2.0 * p[1], p[1], p[2]) for p in ov] + iv_sheared,
                          of + [tuple(i + 8 for i in face) for face in inf])
    support.matrix_world = rot
    # Place a small prop inside the rotated cavity (at rotated local (0, 0, 10)) and compute exact seating height
    # analytically from the convex cavity's 6 half-space planes (review-mac2-0095 SHOULD 1).
    cavity_center = rot @ Matrix.Translation((0.0, 0.0, 10.0)).to_translation()
    pv, pf = _box_geometry(tuple(cavity_center), (0.25, 0.25, 0.25))
    prop = mesh_object("Rotated cavity prop", pv, pf)
    select([prop])
    bpy.context.view_layer.update()
    shells = helpers_set_down._Volume(*_world_f64(support)).shells
    outer_shell, inner_shell = sorted(shells, key=lambda shell: -(shell.high - shell.low).prod())
    inner_world = np.array([tuple(rot @ Matrix.Translation(p).to_translation()) for p in iv_sheared], dtype=np.float64)
    center_w = np.array(tuple(cavity_center), dtype=np.float64)
    prop_world = np.array(pv, dtype=np.float64)
    expected_drop = np.inf
    for quad in inf:
        a, b, c = inner_world[quad[0]], inner_world[quad[1]], inner_world[quad[2]]
        n = np.cross(b - a, c - a)
        n /= np.linalg.norm(n)
        if float(n @ (center_w - a)) > 0.0:
            n = -n   # Outward normal of the convex cavity: interior satisfies n . (x - a) <= 0.
        if n[2] < -1e-12:
            # Moving down by dz increases n . (v - (0,0,dz) - a) by (-n[2]) * dz until hitting 0.
            drops = -(prop_world - a) @ n / (-n[2])
            expected_drop = min(expected_drop, float(drops.min()))
    before_z = low_z(prop)
    expected_z = before_z - expected_drop
    seated_inside = call(bpy.ops.angelo.set_down, objects=names(prop), support="SURFACE")
    check("held_out_rotated_translated_cavity_is_nested",
          outer_shell.encloses(inner_shell) and seated_inside
          and expected_drop > 1.0 and abs(low_z(prop) - expected_z) < TOL)

    fresh()
    tetra = [(0, 0, 0), (8, 0, 0), (0, 8, 0), (0, 0, 8)]   # Unsplit sloping face x + y + z = 8.
    tetra_faces = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
    box_pts = [(x, y, z) for z in (3, 4) for y in (1, 2) for x in (1, 2)]   # Corner (2, 2, 4) lies on x + y + z = 8.
    box_faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    touching = mesh_object("Rotated touching shells", tetra + box_pts,
                           tetra_faces + [tuple(i + 4 for i in face) for face in box_faces])
    touching.matrix_world = Matrix.Translation((1024.0, 2048.0, -512.0)) @ Euler((0.41, 0.83, -0.67)).to_matrix().to_4x4()
    bpy.context.view_layer.update()
    shells = helpers_set_down._Volume(*_world_f64(touching)).shells
    outer_shell, inner_shell = sorted(shells, key=lambda shell: -(shell.high - shell.low).prod())
    check("held_out_rotated_translated_touching_shells_stay_separate", not outer_shell.encloses(inner_shell))

    # r10 MUST 2 & review-mac2-0095 SHOULD 1: skinny CAD triangle reflected in X so a strictly interior vertex
    # (-0.75, s/8, 0.2) sorts first as anchor (Footprint.inside(anchor) is True), proving contact search itself
    # detects touching at (-0.5, s/8, 0.5) on ((0,0,0), (-1,0,1), (-1,s,1)) where s = 2^-9 + 2^-25 m.
    s = 2.0 ** -9 + 2.0 ** -25
    outer_skinny_v = [(0.0, 0.0, 0.0), (-1.0, 0.0, 1.0), (-1.0, s, 1.0), (-1.0, s / 2.0, -2.0)]
    outer_skinny_f = [(0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0)]
    inner_skinny_v = [(-0.5, s / 8.0, 0.5), (-0.75, s / 8.0, 0.4), (-0.75, s / 4.0, 0.4), (-0.75, s / 8.0, 0.2)]
    inner_skinny_f = [(0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0)]
    fresh()
    skinny = mesh_object("Skinny CAD touching shells", outer_skinny_v + inner_skinny_v,
                         outer_skinny_f + [tuple(i + 4 for i in face) for face in inner_skinny_f])
    pv, pf = _box_geometry((-0.72, s / 6.0, 0.32), (0.02, 1e-4, 0.02))
    prop = mesh_object("Skinny cavity probe", pv, pf)
    select([prop])
    bpy.context.view_layer.update()
    shells = helpers_set_down._Volume(*_world_f64(skinny)).shells
    outer_shell, inner_shell = sorted(shells, key=lambda shell: -(shell.high - shell.low).prod())
    anchor = inner_shell.points[np.lexsort(inner_shell.points.T[::-1])[0]]
    anchor_strictly_inside = bool(outer_shell.inside(anchor))
    touching_pt = np.array([-0.5, s / 8.0, 0.5], dtype=np.float64)
    skinny_face = np.array([[0.0, 0.0, 0.0], [-1.0, 0.0, 1.0], [-1.0, s, 1.0]], dtype=np.float64)
    direct_predicate = (helpers_set_down._on_surface(touching_pt, skinny_face)
                        and helpers_set_down._aabb_touch(outer_shell.points, outer_shell.faces, inner_shell.points))
    skinny_not_cavity = not outer_shell.encloses(inner_shell)
    lifted_out = call(bpy.ops.angelo.set_down, objects=names(prop), support="SURFACE") and low_z(prop) > 0.65
    skinny.matrix_world = Matrix.Translation((512.0, -256.0, 128.0)) @ Euler((0.37, -0.52, 1.13), 'XYZ').to_matrix().to_4x4()
    bpy.context.view_layer.update()
    shells_rt = helpers_set_down._Volume(*_world_f64(skinny)).shells
    outer_rt, inner_rt = sorted(shells_rt, key=lambda shell: -(shell.high - shell.low).prod())
    check("skinny_cad_triangle_touching_solid_is_not_cavity",
          anchor_strictly_inside and direct_predicate and skinny_not_cavity
          and lifted_out and not outer_rt.encloses(inner_rt))

    # r8 SHOULD & review-mac2-0095 SHOULD 1: exact closest-point AND candidate gathering on a degenerate triangle's
    # segment interior (both axis-aligned and rotated/translated).
    degenerate = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [2.0, 0.0, 0.0]], dtype=np.float64)
    deg_faces = np.array([[0, 1, 2]], dtype=np.int32)
    rot_m = np.array(Euler((0.41, -0.73, 1.19), 'XYZ').to_matrix(), dtype=np.float64)
    shift_v = np.array([128.0, -256.0, 64.0], dtype=np.float64)
    deg_rt = degenerate @ rot_m.T + shift_v
    mid_rt = np.array([[1.0, 0.0, 0.0]], dtype=np.float64) @ rot_m.T + shift_v
    off_rt = np.array([[1.0, 1e-4, 0.0]], dtype=np.float64) @ rot_m.T + shift_v
    check("degenerate_triangle_exact_contact_and_gap",
          helpers_set_down._on_surface(np.array([1.0, 0.0, 0.0]), degenerate)
          and not helpers_set_down._on_surface(np.array([1.0, 1e-4, 0.0]), degenerate)
          and helpers_set_down._aabb_touch(degenerate, deg_faces, np.array([[1.0, 0.0, 0.0]]))
          and not helpers_set_down._aabb_touch(degenerate, deg_faces, np.array([[1.0, 1e-4, 0.0]]))
          and helpers_set_down._aabb_touch(deg_rt, deg_faces, mid_rt)
          and not helpers_set_down._aabb_touch(deg_rt, deg_faces, off_rt))

    # review-mac2-0095 MUST 3: angled CAD cylindrical tube (radii 1 & 0.9, lengths 20 & 10, axis (1,1,1),
    # 1024 segments/ring) prunes distant wall faces before scalar _on_surface and seats a cavity probe cleanly.
    def _cylinder(radius, length, segments):
        ax = np.array([1.0, 1.0, 1.0], dtype=np.float64)
        ax /= np.linalg.norm(ax)
        u = np.cross(ax, np.array([1.0, 0.0, 0.0], dtype=np.float64))
        u /= np.linalg.norm(u)
        v = np.cross(ax, u)
        angles = np.linspace(0.0, 2.0 * math.pi, segments, endpoint=False)
        ring = np.cos(angles)[:, None] * u[None, :] + np.sin(angles)[:, None] * v[None, :]
        bot = -0.5 * length * ax + radius * ring
        top = 0.5 * length * ax + radius * ring
        verts = np.vstack([bot, top, (-0.5 * length * ax)[None, :], (0.5 * length * ax)[None, :]])
        bc, tc = 2 * segments, 2 * segments + 1
        tris = []
        for i in range(segments):
            j = (i + 1) % segments
            tris.extend(((i, j, segments + j), (i, segments + j, segments + i),
                         (bc, j, i), (tc, segments + i, segments + j)))
        return verts.tolist(), tris

    fresh()
    ov, of = _cylinder(1.0, 20.0, 1024)
    iv, inf = _cylinder(0.9, 10.0, 1024)
    off = len(ov)
    tube = mesh_object("Angled CAD tube", ov + iv, of + [tuple(i + off for i in face) for face in inf])
    pv, pf = _box_geometry((0.0, 0.0, 0.0), (0.1, 0.1, 0.1))
    probe = mesh_object("Angled tube probe", pv, pf)
    select([probe])
    bpy.context.view_layer.update()
    shells = helpers_set_down._Volume(*_world_f64(tube)).shells
    outer_t, inner_t = sorted(shells, key=lambda shell: -(shell.high - shell.low).prod())
    scalar_calls = [0]
    scalar_budget = 64
    orig_on_surface = helpers_set_down._on_surface

    def _counted_on_surface(point, triangle):
        scalar_calls[0] += 1
        if scalar_calls[0] > scalar_budget:
            raise AssertionError(f"Set Down exceeded scalar _on_surface budget ({scalar_budget})")
        return orig_on_surface(point, triangle)

    with patch.object(helpers_set_down, "_on_surface", new=_counted_on_surface):
        t0 = time.perf_counter()
        nested_tube = outer_t.encloses(inner_t)
        encloses_s = time.perf_counter() - t0
        encloses_calls = scalar_calls[0]
        scalar_calls[0] = 0
        t1 = time.perf_counter()
        ran_tube = call(bpy.ops.angelo.set_down, objects=names(probe), support="SURFACE")
        set_down_s = time.perf_counter() - t1
        set_down_calls = scalar_calls[0]
    # Analytical drop of probe vertex (x, y, z) onto inner cylinder of radius 0.9 around axis (1,1,1)/sqrt(3):
    # distance^2 to axis is |(p - (0,0,dz)) - ((p - (0,0,dz)).ax)*ax|^2 = 0.9^2.
    ax = np.array([1.0, 1.0, 1.0], dtype=np.float64) / math.sqrt(3.0)
    ez = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    ez_perp = ez - float(ez @ ax) * ax
    a_coef = float(ez_perp @ ez_perp)
    expected_tube_drop = np.inf
    for vx, vy, vz in pv:
        p_vec = np.array([vx, vy, vz], dtype=np.float64)
        p_perp = p_vec - float(p_vec @ ax) * ax
        b_coef = -2.0 * float(p_perp @ ez_perp)
        c_coef = float(p_perp @ p_perp) - 0.9 * 0.9
        disc = b_coef * b_coef - 4.0 * a_coef * c_coef
        if disc >= 0.0:
            root = (-b_coef + math.sqrt(disc)) / (2.0 * a_coef)
            if root >= 0.0:
                expected_tube_drop = min(expected_tube_drop, root)
    expected_tube_z = -0.1 - expected_tube_drop
    REPORT["timings"].append({
        "case": "angled_cad_tube_1024",
        "encloses_calls": encloses_calls,
        "encloses_s": round(encloses_s, 4),
        "set_down_calls": set_down_calls,
        "set_down_s": round(set_down_s, 4),
        "probe_low_z": round(low_z(probe), 6),
        "expected_low_z": round(expected_tube_z, 6),
    })
    check("angled_cad_tube_cavity_fast_and_nested",
          nested_tube and ran_tube and encloses_calls == 0 and set_down_calls == 0
          and encloses_s < 5.0 and set_down_s < 10.0 and abs(low_z(probe) - expected_tube_z) < 1e-3)


def cad_far_short_edge():
    """r7 MUST 6 & r8 SHOULD: a joined CAD import, its first part at the origin and a far part near X = 640 m under
    X scale 1.75. A 0.107 mm edge survives; a sub-cutoff edge and thin needle collapse and restore every untouched,
    moved survivor and newly split vertex to the far island's local coordinates."""
    fresh()
    near, far = 640 + 2.0 ** -12, 640 + 5 * 2.0 ** -14
    points = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (near, 0, 0), (far, 0, 0), (near, 2.0 ** -10, 0)]
    obj = mesh_object("Joined CAD import", points, [(0, 1, 2), (3, 4, 5)])
    obj.scale = (1.75, 1, 1)
    select([obj])
    bpy.context.view_layer.update()
    assert far - near == 2.0 ** -14 and all(float(v.co.x) == p[0] for v, p in zip(obj.data.vertices, points))
    check("far_short_edge_above_the_cutoff_stays", call(bpy.ops.angelo.tidy_mesh, objects=names(obj))
          and (len(obj.data.vertices), len(obj.data.polygons)) == (6, 2))

    # r8/r10 SHOULD: far island at X = 320 m (float32 spacing 2^-15) with a representable sub-cutoff short edge
    # (delta = 2^-14, world = 0.107 mm < distance 0.2 mm) and a thin needle whose apex splits its opposite edge.
    # Proves exact topology, bit-exact near island, moved survivors at 320 + 2^-15, and split vertex at (321.5, 2^-17, 0).
    fresh()
    short_delta = 2.0 ** -14
    pts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),                                 # Island 0 (untouched).
        (320.0, 0.0, 0.0), (320.0 + short_delta, 0.0, 0.0),                                # Far short edge (3, 4).
        (320.0, 1.0, 0.0), (320.0 + short_delta, 1.0, 0.0),                                # Far short edge (5, 6).
        (321.0, 0.0, 0.0), (322.0, 0.0, 0.0), (321.5, 2.0 ** -16, 0.0), (321.5, -1.0, 0.0),  # Thin needle + neighbor.
    ]
    faces = [(0, 1, 2), (3, 4, 5), (4, 6, 5), (7, 8, 9), (8, 7, 10)]
    obj = mesh_object("Joined CAD collapse", pts, faces)
    obj.scale = (1.75, 1.0, 1.0)
    select([obj])
    bpy.context.view_layer.update()
    orig = [tuple(v.co) for v in obj.data.vertices]
    assert orig[4][0] > orig[3][0] and orig[6][0] > orig[5][0]
    ran = call(bpy.ops.angelo.tidy_mesh, objects=names(obj), merge=False, degenerate=True, distance=0.0002,
               duplicate_faces=False, loose=False, straight=False, normals=False)
    coords = [tuple(v.co) for v in obj.data.vertices]
    near_exact = all(p in coords for p in pts[:3])
    moved_or_new = [c for c in coords if c not in orig]
    has_survivor_0 = any(abs(c[0] - (320.0 + 2.0 ** -15)) < 1e-6 and c[1] == 0.0 and c[2] == 0.0 for c in moved_or_new)
    has_survivor_1 = any(abs(c[0] - (320.0 + 2.0 ** -15)) < 1e-6 and c[1] == 1.0 and c[2] == 0.0 for c in moved_or_new)
    has_split = any(abs(c[0] - 321.5) < 1e-6 and abs(c[1] - 2.0 ** -17) < 1e-6 and c[2] == 0.0 for c in moved_or_new)
    check("far_island_moved_survivor_and_split_vertex_restore",
          ran and near_exact and (len(coords), len(obj.data.polygons)) == (9, 2)
          and has_survivor_0 and has_survivor_1 and has_split)


def ordinary_catmull_rom_origin():
    """r7/r8 MUST 2, Prior SHOULD 2 & r9 SHOULD 1: Catmull-Rom rounding, masked relative key without temporary BMesh,
    and linear absolute segment using only its active segment's spread."""
    scene = fresh()
    obj = mesh_object("Keyed vertex", [(1.13, 0, 0), (0, 1, 0), (0, 0, 1)], [(0, 1, 2)])
    select([obj])
    keys = [obj.shape_key_add(name="Key %d" % index, from_mix=False) for index in range(4)]
    obj.data.shape_keys.use_relative = False
    for block, x in zip(keys, (1.13, 1.25, 1.25, 1.37)):
        block.data[0].co.x = x
        block.interpolation = "KEY_CATMULL_ROM"
    scene.cursor.location = (1.25, 0, 0)
    bpy.context.view_layer.update()
    check("ordinary_catmull_rom_origin_moves", call(bpy.ops.angelo.place_origin, where="CURSOR", objects=names(obj))
          and abs(obj.location.x - 1.25) < TOL)

    # r8 MUST 2 + Prior SHOULD 2: masked relative key with 62.5 mm X + 0.477 um Z move (mask 0.5 -> 30.5 um
    # allowance admitting the 0.477 um Z partial-pose loss) succeeds without building a temporary BMesh.
    scene = fresh()
    obj = mesh_object("Masked key", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    group = obj.vertex_groups.new(name="Mask")
    group.add([0], 0.5, 'REPLACE')
    obj.shape_key_add(name="Basis", from_mix=False)
    rel = obj.shape_key_add(name="Slide", from_mix=False)
    rel.vertex_group = "Mask"
    rel.data[0].co = (0.0625, 0.0, 2.0 ** -21)
    select([obj])
    scene.cursor.location = (0, 0, -2.0)
    bpy.context.view_layer.update()
    with patch.object(helpers_origin_motion.bmesh, "new", side_effect=AssertionError("should not build BMesh")):
        moved = call(bpy.ops.angelo.place_origin, where="CURSOR", objects=names(obj))
    check("masked_relative_key_origin_moves_without_bmesh", moved and abs(obj.location.z + 2.0) < TOL)

    # r9 SHOULD 1: three linear absolute keys — segment 1 moves 31.25 mm in X, segment 2 moves 2^-16 m in Z.
    # Rebasing Z to +128 m flattens segment 2's midpoint to its start; segment 1's X move must not admit it.
    scene = fresh()
    obj = mesh_object("Linear absolute", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    select([obj])
    k0 = obj.shape_key_add(name="K0", from_mix=False)
    k1 = obj.shape_key_add(name="K1", from_mix=False)
    k2 = obj.shape_key_add(name="K2", from_mix=False)
    obj.data.shape_keys.use_relative = False
    for block in (k0, k1, k2):
        block.interpolation = "KEY_LINEAR"
    k0.data[0].co = (0.0, 0.0, 0.0)
    k1.data[0].co = (0.03125, 0.0, 0.0)
    k2.data[0].co = (0.03125, 0.0, 2.0 ** -16)
    scene.cursor.location = (0.0, 0.0, -128.0)
    bpy.context.view_layer.update()
    check("linear_absolute_segment_uses_own_spread",
          refuses(bpy.ops.angelo.place_origin, "would lose mesh or shape-key detail",
                  where="CURSOR", objects=names(obj)))

    # review-mac2-0095 SHOULD 4 & r13 MUST 2: measure Place Origin's empty-mask fallback on a dense keyed mesh
    # (50k verts x 20 keys) while verifying absent deform layer (unmasked -> refuses 1/8-weight rounding loss at
    # Z = -8 m) vs allocated zero-weight deform layer (masked to 0 -> admits move to Z = -8 m), keeping behavior
    # and tracemalloc checks portable and making RSS optional without mixing peak and current RSS.
    layer_ok = {}
    for mode in ("absent_deform_layer", "allocated_zero_layer"):
        scene = fresh()
        n_verts, n_keys = 50_000, 20
        coords = np.column_stack([np.linspace(0.0, 1.0, n_verts, dtype=np.float32),
                                  np.zeros(n_verts, dtype=np.float32),
                                  np.zeros(n_verts, dtype=np.float32)])
        mesh = bpy.data.meshes.new("DenseEmptyMask_" + mode)
        mesh.vertices.add(n_verts)
        mesh.vertices.foreach_set("co", coords.ravel())
        mesh.update()
        obj = bpy.data.objects.new(mesh.name, mesh)
        scene.collection.objects.link(obj)
        group = obj.vertex_groups.new(name="EmptyMask")
        if mode == "allocated_zero_layer":
            group.add([0], 1.0, 'REPLACE')
            group.remove([0])
        obj.shape_key_add(name="Basis", from_mix=False)
        for k in range(n_keys):
            sk = obj.shape_key_add(name=f"Key_{k}", from_mix=False)
            sk.vertex_group = "EmptyMask"
            if k == 0:
                # 2^-18 survives float32 storage at +8 m (spacing 2^-20), but weight 1/8 (2^-21) rounds away
                # if unmasked (absent layer), whereas an allocated zero-weight layer masks the key to zero.
                sk.data[0].co = (0.0, 0.0, 2.0 ** -18)
        select([obj])
        scene.cursor.location = (0.0, 0.0, -8.0)
        bpy.context.view_layer.update()
        raw_empty = obj.data.angelo_vertex_group_weights == b""
        gc.collect()
        rss_before = _memory_sample()
        tracemalloc.start()
        t0 = time.perf_counter()
        if mode == "absent_deform_layer":
            matched = refuses(bpy.ops.angelo.place_origin, "would lose mesh or shape-key detail",
                              where="CURSOR", objects=names(obj))
        else:
            matched = (call(bpy.ops.angelo.place_origin, where="CURSOR", objects=names(obj))
                       and abs(obj.location.z + 8.0) < TOL)
        elapsed_s = time.perf_counter() - t0
        _, py_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        rss_after = _memory_sample()
        rss_delta, rss_kind, rss_skip = _rss_delta(rss_before, rss_after)
        timing = {
            "case": "place_origin_empty_mask_" + mode,
            "n_verts": n_verts,
            "n_keys": n_keys,
            "elapsed_s": round(elapsed_s, 4),
            "py_peak_bytes": py_peak,
        }
        if rss_delta is not None:
            timing["rss_kind"] = rss_kind
            timing["rss_delta_mib"] = rss_delta
            rss_ok = rss_delta < 512.0
        else:
            timing["rss_skipped"] = rss_skip
            rss_ok = True
        REPORT["timings"].append(timing)
        layer_ok[mode] = raw_empty and matched and (py_peak < 256 * 1024 * 1024) and rss_ok
    check("empty_mask_dense_keyed_origin_distinguishes_layers", all(layer_ok.values()))


def save_version_handlers_and_saved_state():
    """r9 MUST 3 & MUST 4, r10 MUST 3: a save_pre backup Save Copy does not disturb Save Version, and a save_post
    handler that mutates the scene frame after saving cannot leak into the numbered copy while dependency remapping
    still holds."""
    fresh()
    with tempfile.TemporaryDirectory(prefix="angelo-r9-save-", dir=OUT) as directory:
        folder = Path(directory).resolve()
        working = folder / "Scene.blend"
        backup = folder / "backup_copy.blend"
        (folder / "tex.png").write_bytes(b"placeholder")
        bpy.context.scene.frame_current = 1
        bpy.context.scene.render.filepath = "//renders/shot-"
        assert bpy.ops.wm.save_as_mainfile(filepath=str(working)) == {'FINISHED'}

        def pre_backup(filepath, *_args):
            if Path(bpy.path.abspath(filepath)).resolve() == working:
                bpy.ops.wm.save_as_mainfile(filepath=str(backup), copy=True)

        def post_bump_frame(filepath, *_args):
            if Path(bpy.path.abspath(filepath)).resolve() == working:
                bpy.context.scene.frame_current = 99

        bpy.app.handlers.save_pre.insert(0, pre_backup)
        bpy.app.handlers.save_post.insert(0, post_bump_frame)
        try:
            ran = bpy.ops.angelo.save_version() == {'FINISHED'}
        finally:
            bpy.app.handlers.save_pre.remove(pre_backup)
            bpy.app.handlers.save_post.remove(post_bump_frame)
        live_frame = bpy.context.scene.frame_current
        render_path_restored = bpy.context.scene.render.filepath == "//renders/shot-"
        version = folder / "Scene versions" / "Scene v001.blend"
        bpy.ops.wm.open_mainfile(filepath=str(working), load_ui=False)
        working_frame = bpy.context.scene.frame_current
        bpy.ops.wm.open_mainfile(filepath=str(version), load_ui=False)
        version_frame = bpy.context.scene.frame_current
        version_render = Path(bpy.path.abspath(bpy.context.scene.render.filepath)).resolve()
        check("save_version_with_handlers_keeps_original_frame",
              ran and backup.exists() and version.exists() and live_frame == 99 and render_path_restored
              and working_frame == 1 and version_frame == 1
              and version_render == (folder / "renders/shot-").resolve())


def main():
    try:
        for phase in (cad_cavity_gap, cad_far_short_edge, ordinary_catmull_rom_origin,
                      save_version_handlers_and_saved_state):
            REPORT["phase"] = phase.__name__
            phase()
        REPORT["phase"] = "complete"
        REPORT["success"] = all(REPORT["checks"].values())
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "helpers-r7.json").write_text(json.dumps(REPORT, indent=1), encoding="utf-8")
    sys.exit(0 if REPORT["success"] else 1)


if __name__ == "__main__":
    main()
