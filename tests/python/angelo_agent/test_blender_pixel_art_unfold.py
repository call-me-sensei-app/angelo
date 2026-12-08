# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pixel Art's unfold of the faces an unwrap folds onto each other, in a background Angelo.

Run with ``run_native_suites.py --include test_blender_pixel_art_unfold``. On curved meshes (the held-out organic
mesh, a subdivided monkey, a torus, a UV sphere and a bent, twisted tube built here) at several densities and snaps:
the PixelArt map overlaps nowhere; the faces the second stage seams are among those the first re-unwrapped, and the
islands are no more than the layout's own first pack had plus the first stage's faces (an unfold that shredded whole
charts into one-face islands fails both; reviews r2a MUST 1, r3 S2). Blender's Smart UV Project on a copy is recorded
beside it. The person's ToolSettings are unchanged, the RNA ones and those Blender's unwrap and pack remember without
RNA (set off default first), after a Make and after a refusal mid-layout (r3 S1). A layout that is too wide after an
unfold starts the unwrap and the unfold again at the next size (review r2a S1). Writes results.json.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json  # noqa: E402
import math  # noqa: E402
from pathlib import Path  # noqa: E402
import traceback  # noqa: E402
from unittest.mock import patch  # noqa: E402

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from _bpy import _angelo_reduce, _angelo_uv_inspect  # noqa: E402
from bpy_extras import uv_inspect  # noqa: E402

import heldout_meshes  # noqa: E402
from angelo_agent import pixel_art, pixel_art_layout, uv_layout_refusals  # noqa: E402

assert bpy.app.background and "--factory-startup" in sys.argv
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
report = {"checks": {}, "details": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def check(name, condition, **details):
    report["checks"][name] = bool(condition)
    if details:
        report["details"][name] = details


def fresh():
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    for collection in (bpy.data.meshes, bpy.data.materials, bpy.data.images):
        for block in list(collection):
            if not block.users:
                collection.remove(block)


def activate(obj):
    for other in bpy.context.scene.objects:
        other.select_set(other == obj)
    bpy.context.view_layer.objects.active = obj


def primitive(kind, **options):
    getattr(bpy.ops.mesh, kind)(**options)
    return bpy.context.object


def monkey():
    obj = primitive("primitive_monkey_add")
    modifier = obj.modifiers.new("Subdivide", "SUBSURF")
    modifier.levels = 2
    activate(obj)
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    return obj


def tube():
    """A tube bent through 150 degrees, its elliptic section twisting a full turn along it (built here, not tuned)."""
    rings, segments, length, bend = 48, 24, 6.0, math.radians(150.0)
    radius = length / bend
    bm = bmesh.new()
    grid = []
    for i in range(rings + 1):
        t = i / rings
        angle, twist = bend * t, 2.0 * math.pi * t
        centre = (radius * math.sin(angle), 0.0, radius * (1.0 - math.cos(angle)))
        normal = (-math.sin(angle), 0.0, math.cos(angle))
        row = []
        for j in range(segments):
            a = 2.0 * math.pi * j / segments
            u, v = 0.5 * math.cos(a), 0.25 * math.sin(a)
            u, v = u * math.cos(twist) - v * math.sin(twist), u * math.sin(twist) + v * math.cos(twist)
            row.append(bm.verts.new((centre[0] + u * normal[0], v, centre[2] + u * normal[2])))
        grid.append(row)
    for i in range(rings):
        for j in range(segments):
            k = (j + 1) % segments
            bm.faces.new((grid[i][j], grid[i][k], grid[i + 1][k], grid[i + 1][j]))
    return heldout_meshes.link("Tube", bm)


MESHES = (("organic", lambda: heldout_meshes.organic()[0]), ("monkey", monkey),
          ("torus", lambda: primitive("primitive_torus_add")),
          ("uv_sphere", lambda: primitive("primitive_uv_sphere_add", segments=48, ring_count=24)), ("tube", tube))
RUNS = ((32.0, "ISLANDS"), (64.0, "NONE"), (128.0, "ISLANDS"))


def smart_project(obj):
    """Blender's Smart UV Project on a copy, as UV Layout unwraps (uv_layout.py): islands and folded faces."""
    copy = obj.copy()
    copy.data = obj.data.copy()
    bpy.context.scene.collection.objects.link(copy)
    activate(copy)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.0, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    found = uv_inspect.inspect([copy], uv_map=copy.data.uv_layers.active.name, texture_size=1024, mips=-1)
    mesh = copy.data
    bpy.data.objects.remove(copy)
    bpy.data.meshes.remove(mesh)
    return found["islands"], found["overlap"]["faces"]


def scalar_settings():
    """The RNA ToolSettings and the ones Blender's unwrap and pack remember without RNA (review r3 M1)."""
    values = pixel_art_layout._scalar_settings(bpy.context.scene.tool_settings)
    native = _angelo_uv_inspect.unwrap_settings(bpy.context.scene)
    values.update({"native " + key: value for key, value in native.items()})
    return values


def unusual_native():
    """Native unwrap values none of the layout's operators writes (they write angle based, margin 0), set as a person
    sets them: Blender's own Unwrap with every remembered option on, Importance Weights (flag bit 7) included (review
    r4 M1: a setter that refused that bit could not put it back). The active object is kept."""
    scene, active = bpy.context.scene, bpy.context.view_layer.objects.active
    bpy.ops.mesh.primitive_plane_add()
    scratch = bpy.context.active_object
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.unwrap(method="MINIMUM_STRETCH", fill_holes=True, use_subsurf_data=True, no_flip=True,
                      use_weights=True, weight_group="Kept group", weight_factor=0.625, iterations=23,
                      margin=0.0371)
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh = scratch.data
    bpy.data.objects.remove(scratch)
    bpy.data.meshes.remove(mesh)
    if active is not None:
        activate(active)
    native = _angelo_uv_inspect.unwrap_settings(scene)
    check("unusual_native_has_every_flag_bit_the_unwrap_writes",
          native["flag"] & 0x80 and native["flag"] & 0x01 and native["flag"] & 0x40 and native["method"] == 2,
          native=native)


def unusual_settings():
    """Set the UV-related ToolSettings off their defaults, so an unwrap's write-back would show."""
    settings = bpy.context.scene.tool_settings
    for prop in settings.bl_rna.properties:
        name = prop.identifier
        if prop.is_readonly or getattr(prop, "is_array", False) or not ("uv" in name or "unwrap" in name):
            continue
        try:
            if prop.type == "BOOLEAN":
                setattr(settings, name, not getattr(settings, name))
            elif prop.type == "ENUM" and not prop.is_enum_flag:
                others = [item.identifier for item in prop.enum_items if item.identifier != getattr(settings, name)]
                if others:
                    setattr(settings, name, others[-1])
            elif prop.type == "FLOAT":
                value = getattr(settings, name)
                setattr(settings, name, min(prop.hard_max, value + 0.0125) if value < prop.hard_max else value - 0.0125)
        except (TypeError, ValueError, AttributeError):
            pass   # A value this context refuses stays as it is.


def watch_unfold(setup):
    """Run a set-up, recording the islands of the layout's first pack (read before the first unfold, from the edit
    mesh) and the faces each unfold stage unwrapped again: [(each_face, faces)]."""
    first, stages = {}, []
    real = pixel_art_layout._unfold

    def unfold(target, each_face):
        if "islands" not in first:
            found = uv_inspect.inspect([target], uv_map=target.data.uv_layers.active.name, texture_size=1024, mips=-1)
            first["islands"] = found["islands"]
        faces = real(target, each_face)
        stages.append((each_face, set(faces)))
        return faces

    pixel_art_layout._unfold = unfold
    try:
        first["receipt"] = setup()
    finally:
        pixel_art_layout._unfold = real
    return first, stages


def shredding(first, stages, islands):
    """Review r3 S2: only faces still folded after stage one's repack are seamed (stage two's faces are a subset of
    stage one's), and the islands grow by at most stage one's faces, never by every face an unfold touched."""
    patches = [faces for each_face, faces in stages if not each_face]
    patched = patches[-1] if patches else set()
    subset = all(faces <= previous for (each_face, faces), (_, previous) in zip(stages[1:], stages)
                 if each_face)
    return {"subset": subset, "bound": "islands" in first and islands <= first["islands"] + len(patched),
            "stage_one": len(patched), "stage_two": sum(len(f) for each_face, f in stages if each_face)}


def curved_meshes():
    unusual_settings()
    folded_any = False
    for name, build in MESHES:
        for density, snap in RUNS:
            fresh()
            obj = build()
            obj.data.materials.append(bpy.data.materials.new("Plain"))
            smart_islands, smart_folded = smart_project(obj)
            activate(obj)
            unusual_native()   # After this suite's own Smart Project, which writes its margin.
            before = scalar_settings()
            first, stages = watch_unfold(lambda: pixel_art.setup(
                obj, {"density": density, "colours": 16, "unwrap": "SMART", "snap": snap, "source": "BLANK"}))
            receipt = first.pop("receipt")
            after = scalar_settings()
            found = uv_inspect.inspect([obj], uv_map="PixelArt", texture_size=receipt["size"][0], mips=-1)
            key = "%s_%d_%s" % (name, density, snap.lower())
            unfolded = sum(len(faces) for _each, faces in stages)
            folded_any = folded_any or unfolded > 0
            check(key + "_no_overlap", found["overlap"]["faces"] == 0 and found["stacked_islands"] == 0,
                  overlap=found["overlap"], stacked=found["stacked_islands"])
            shred = shredding(first, stages, found["islands"])
            check(key + "_not_shredded", shred["subset"] and shred["bound"], pixel_art_islands=found["islands"],
                  first_pack_islands=first.get("islands"), **shred)
            changed = sorted(n for n in before if after.get(n) != before[n])
            check(key + "_tool_settings_kept", not changed, changed=changed)
            report["observed"][key] = {"faces": len(obj.data.polygons), "islands": found["islands"],
                                       "first_pack_islands": first.get("islands"), "unfolded": unfolded,
                                       "smart_islands": smart_islands, "smart_folded": smart_folded,
                                       "size": receipt["size"], "passes": receipt.get("layout_passes"),
                                       "ms": receipt.get("milliseconds")}
    check("some_mesh_is_unfolded", folded_any)   # The suite exercises the unfold at all.


def island_texel_centres():
    """A tiny triangle, straight and bent thin strips, and an already-covered quad at 8 px/m."""
    fresh()
    points = [(0, 0), (0.125, 0), (0, 0.1875), (2, 2), (9, 2), (9, 2.0625), (2, 2.0625),
              (2, 0), (6.5, 1), (11, 0), (2, 0.03125), (6.5, 1.03125), (11, 0.03125),
              (0, 3), (4, 3), (4, 6), (0, 6)]
    faces = [(0, 1, 2), (3, 4, 5, 6), (7, 8, 11, 10), (8, 9, 12, 11), (13, 14, 15, 16)]
    mesh = bpy.data.meshes.new("Texel centre charts")
    mesh.from_pydata([(x / 8, y / 8, 0) for x, y in points], [], faces)
    obj = bpy.data.objects.new(mesh.name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    activate(obj)
    guide = np.array([points[loop.vertex_index] for loop in mesh.loops], dtype=np.float32) / 16
    mesh.uv_layers.new(name="Guide").uv.foreach_set("vector", guide.ravel())
    groups = ((0,), (1,), (2, 3), (4,))
    loops = [[index for face in group for index in mesh.polygons[face].loop_indices] for group in groups]
    triangles = [np.array([tuple(tri.loops) for tri in mesh.loop_triangles if tri.polygon_index in group],
                          dtype=np.int32) for group in groups]
    packed, real_pack = [], pixel_art_layout._pack

    def capture(work, *args):
        result = real_pack(work, *args)
        packed.append(pixel_art_layout.uv_coords(work.data.uv_layers.active))
        return result

    def rasterize(uv, side):
        positions = np.zeros((len(uv), 3), dtype=np.float32)
        positions[:, :2] = uv
        view = np.array([[side, 0, 0, 0, 0, side, 0, 0]], dtype=np.float32)
        return np.array([np.frombuffer(_angelo_reduce.rasterize(positions, tris, view, side), dtype=np.uint8)
                         for tris in triangles])

    for snap in ("NONE", "ISLANDS"):
        mesh.uv_layers.active = mesh.uv_layers["Guide"]
        with patch.object(pixel_art_layout, "_pack", capture):
            receipt = pixel_art.setup(obj, {"density": 8.0, "unwrap": "KEEP", "snap": snap, "source": "BLANK"})
        side = receipt["size"][0]
        coords = pixel_art_layout.uv_coords(mesh.uv_layers[receipt["uv_map"]])
        masks = rasterize(coords, side)
        missing = int(np.count_nonzero(~masks.any(axis=1)))
        check(snap + "_centre_receipt", receipt["islands"] == len(groups) and receipt["islands_without_texel"] == missing
              and pixel_art.facts(obj)["islands_without_texel"] == missing and all(c["passed"] for c in receipt["checks"])
              and masks.sum(axis=0).max() == 1 and pixel_art_layout.inspect(obj, receipt["uv_map"], side) == (0, 0),
              covered=np.count_nonzero(masks, axis=1).tolist(), reported=receipt["islands_without_texel"])
        if snap == "NONE":
            check("none_keeps_the_pack", missing > 0 and coords.tobytes() == packed[-1].tobytes())
        else:
            legacy = packed[-1].copy()
            for indices in loops:
                low = legacy[indices].min(axis=0)
                legacy[indices] += np.rint(low * side) / side - low
            grid_hits = rasterize(legacy, side).any(axis=1).tolist()
            check("islands_cover_centres_and_keep_existing_grid_snap", missing == 0 and
                  grid_hits == [False, False, False, True] and coords[loops[-1]].tobytes() == legacy[loops[-1]].tobytes()
                  and (np.abs(coords - packed[-1]) <= 0.5 / side + np.finfo(np.float32).eps).all(), grid_hits=grid_hits)


def too_wide_after_unfold():
    """A pack refused as too wide after an unfold: the next size unwraps again and unfolds from the first stage."""
    fresh()
    obj = heldout_meshes.organic()[0]
    obj.data.materials.append(bpy.data.materials.new("Plain"))
    activate(obj)
    runs, unfolds = [], []
    real_run, real_unfold = pixel_art_layout.uv_layout.run, pixel_art_layout._unfold

    def run(objects, spec):
        runs.append((spec["unwrap"], spec["texture_size"]))
        if len(runs) == 2:   # The repack straight after the first unfold.
            raise uv_layout_refusals.Refusal(uv_layout_refusals.TOO_WIDE, count=1, density="32", span="1.10")
        return real_run(objects, spec)

    def unfold(target, each_face):
        unfolds.append(each_face)
        return real_unfold(target, each_face)

    pixel_art_layout.uv_layout.run, pixel_art_layout._unfold = run, unfold
    try:
        receipt = pixel_art.setup(obj, {"density": 32.0, "colours": 16, "unwrap": "SMART", "source": "BLANK"})
    finally:
        pixel_art_layout.uv_layout.run, pixel_art_layout._unfold = real_run, real_unfold
    found = uv_inspect.inspect([obj], uv_map="PixelArt", texture_size=receipt["size"][0], mips=-1)
    check("too_wide_restarts_the_unwrap_and_unfold",
          len(runs) >= 3 and runs[0][0] == "SMART" and runs[2] == ("SMART", runs[1][1] * 2)
          and unfolds[:2] == [False, False] and found["overlap"]["faces"] == 0,
          runs=runs, unfolds=unfolds, overlap=found["overlap"])


def seams_reset_on_restart():
    """Review r4 SHOULD: a pack refused as too wide after stage two marked seams unwraps again from the private mesh's
    own seams. No held-out mesh reaches stage two by itself (its faces unfold as patches), so stage two here runs the
    real unfold and then marks seams on a few edges, as a stage two would, and reports those faces unwrapped."""
    fresh()
    obj = heldout_meshes.organic()[0]
    obj.data.materials.append(bpy.data.materials.new("Plain"))
    activate(obj)
    runs, seams_at, marked = [], [], []
    real_run, real_unfold = pixel_art_layout.uv_layout.run, pixel_art_layout._unfold

    def seams_now(target):
        edit = bmesh.from_edit_mesh(target.data)
        return tuple(edge.seam for edge in edit.edges)

    def run(objects, spec):
        runs.append(spec["unwrap"])
        seams_at.append(seams_now(objects[0]))
        if marked and len(runs) == marked[0] + 1:   # The repack right after stage two's seams.
            raise uv_layout_refusals.Refusal(uv_layout_refusals.TOO_WIDE, count=1, density="32", span="1.10")
        return real_run(objects, spec)

    def unfold(target, each_face):
        faces = real_unfold(target, each_face)
        if each_face and not marked:
            edit = bmesh.from_edit_mesh(target.data)
            for edge in list(edit.edges)[:12]:
                edge.seam = True
            bmesh.update_edit_mesh(target.data)
            marked.append(len(runs))
            return faces | {0}
        return faces

    pixel_art_layout.uv_layout.run, pixel_art_layout._unfold = run, unfold
    try:
        pixel_art.setup(obj, {"density": 32.0, "colours": 16, "unwrap": "SMART", "source": "BLANK"})
    finally:
        pixel_art_layout.uv_layout.run, pixel_art_layout._unfold = real_run, real_unfold
    restart = marked[0] + 1 if marked else None   # The run after the refused one: the first of the next size.
    check("restart_unwraps_from_the_meshs_own_seams",
          bool(marked) and len(runs) > restart and runs[restart] == "SMART"
          and seams_at[restart - 1] != seams_at[0] and seams_at[restart] == seams_at[0],
          runs=runs, marked=marked, seams_first=sum(seams_at[0]) if seams_at else None,
          seams_refused=sum(seams_at[restart - 1]) if marked else None,
          seams_restart=sum(seams_at[restart]) if marked and len(runs) > restart else None)


def coverage_tiles_exactly():
    """Make's coverage counts the triangles over each texel centre and refuses a count above one (a fold). A
    triangulation that tiles the texture exactly (convex jittered float32 vertices, random diagonals, held-out seeds,
    and shared edges passing within double roundoff of diagonal centres) must count every centre exactly once: a
    shared edge is evaluated from one canonical end by both of its triangles, so rounding never puts a centre inside
    both (a dense scan mesh refused) or neither (a hole)."""
    from _bpy import _angelo_reduce
    bad = []
    side = 64
    view = np.array([[side, 0, 0, 0, 0, side, 0, 0]], dtype=np.float32)

    def check_tiling(label, points, tris):
        pts64 = points.astype(np.float64)[tris]
        areas = ((pts64[:, 1, 0] - pts64[:, 0, 0]) * (pts64[:, 2, 1] - pts64[:, 0, 1])
                 - (pts64[:, 1, 1] - pts64[:, 0, 1]) * (pts64[:, 2, 0] - pts64[:, 0, 0]))
        assert (areas > 0.0).all(), f"{label} has non-positive triangle area (min={areas.min()})"
        positions = np.zeros((len(points), 3), dtype=np.float32)
        positions[:, :2] = points
        counts = np.frombuffer(_angelo_reduce.rasterize(positions, tris, view, side), dtype=np.uint8)
        if not np.all(counts == 1):
            bad.append({"case": label, "twice": int((counts > 1).sum()), "missed": int((counts == 0).sum())})

    for seed in (3, 17, 2304, 90210):
        rng = np.random.default_rng(seed)
        cells = 61
        grid = np.stack(np.meshgrid(np.linspace(0.0, 1.0, cells + 1), np.linspace(0.0, 1.0, cells + 1)), -1)
        # Jitter < 1/6 cell guarantees every split quad stays strictly convex (1 - 6r > 0) for any seed.
        jitter = rng.uniform(-0.15, 0.15, grid.shape) / cells
        jitter[0, :], jitter[-1, :], jitter[:, 0], jitter[:, -1] = 0.0, 0.0, 0.0, 0.0   # The border stays square.
        points = (grid + jitter).reshape(-1, 2).astype(np.float32)
        index = np.arange((cells + 1) ** 2).reshape(cells + 1, cells + 1)
        a, b, c, d = index[:-1, :-1].ravel(), index[:-1, 1:].ravel(), index[1:, 1:].ravel(), index[1:, :-1].ravel()
        flip = rng.random(a.size) < 0.5
        tris = np.concatenate([np.where(flip[:, None], np.stack([a, b, d], 1), np.stack([a, b, c], 1)),
                               np.stack([np.where(flip, b, a), c, d], 1)]).astype(np.int32)
        check_tiling(f"jitter_{seed}", points, tris)

    # Exact non-overlapping partitions of [0, 1]^2 whose shared interior diagonal has asymmetric endpoint exponents:
    # evaluating edge(a, b, p) from each triangle's own start vertex double-counts 16 centres on the first and misses
    # 16 centres on the second across IEEE-754 and both FMA contractions; canonical shared_edge counts every centre once.
    check_tiling("shared_edge_double_count",
                 np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [2e-17, 1e-18]], dtype=np.float32),
                 np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]], dtype=np.int32))
    check_tiling("shared_edge_hole",
                 np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [2e-17, 1.0]], dtype=np.float32),
                 np.array([[0, 1, 4], [1, 2, 4], [3, 0, 4]], dtype=np.int32))
    check("coverage_counts_each_centre_once_on_a_tiling", not bad, bad=bad)


def native_setter_is_safe():
    """Review r4 M3: a value whose conversion runs Python that empties the dict cannot free what the setter still
    reads (it holds every value until all are converted); both entry points refuse another thread."""
    import threading
    scene = bpy.context.scene
    native = _angelo_uv_inspect.unwrap_settings(scene)

    class Clearing:
        def __init__(self, values):
            self.values = values

        def __index__(self):
            self.values.clear()   # The dict drops every other value while the setter converts.
            return 2

    # Margin, iterations, weight factor and group are new objects only the dict owns (computed at run time, never a
    # literal or a cached small int), so clearing the dict frees each one unless the setter still holds it. The flag
    # is a small int Python shares anyway.
    margin, factor = float(str(native["margin"] + 0.003125)), float(str(native["weight_factor"] / 2 + 0.03125))
    iterations, group = int("1" + "000003"), "".join(["Cleared ", "group ", str(id(native))])
    values = {"flag": native["flag"], "margin": margin, "iterations": iterations, "weight_factor": factor,
              "weight_group": group}
    expected = {"margin": round(margin, 6), "iterations": str(iterations), "weight_factor": round(factor, 6),
                "weight_group": group.encode()}   # Copies: none of them keeps a value alive.
    del margin, factor, iterations, group   # The dict holds the only references from here.
    values["method"] = Clearing(values)
    _angelo_uv_inspect.set_unwrap_settings(scene, values)
    after = _angelo_uv_inspect.unwrap_settings(scene)
    _angelo_uv_inspect.set_unwrap_settings(scene, native)
    refused = []

    def elsewhere():
        for call in (lambda: _angelo_uv_inspect.unwrap_settings(scene),
                     lambda: _angelo_uv_inspect.set_unwrap_settings(scene, native)):
            try:
                call()
                refused.append(False)
            except RuntimeError:
                refused.append(True)

    worker = threading.Thread(target=elsewhere)
    worker.start()
    worker.join()
    got = {"margin": round(after["margin"], 6), "iterations": str(after["iterations"]),
           "weight_factor": round(after["weight_factor"], 6), "weight_group": after["weight_group"].encode()}
    check("setter_holds_values_a_conversion_drops", after["method"] == 2 and got == expected, after=after,
          expected=expected)
    check("settings_calls_refuse_other_threads", refused == [True, True], refused=refused)

    # Codex r5/r6 SHOULD: Blender's write restriction (a poll, a draw) refuses the setter like any RNA write, and
    # the scene keeps its values.
    seen = []

    class Probe(bpy.types.Operator):
        bl_idname = "test.pixel_art_unwrap_write_probe"
        bl_label = "Unwrap settings write probe"

        @classmethod
        def poll(cls, context):
            try:
                _angelo_uv_inspect.set_unwrap_settings(context.scene, dict(native, margin=native["margin"] + 0.25))
                seen.append("written")
            except AttributeError as error:
                seen.append(str(error))
            return False

    bpy.utils.register_class(Probe)
    try:
        bpy.ops.test.pixel_art_unwrap_write_probe.poll()
    finally:
        bpy.utils.unregister_class(Probe)
    kept = _angelo_uv_inspect.unwrap_settings(scene)["margin"] == native["margin"]
    check("settings_setter_honours_the_write_restriction",
          len(seen) == 1 and "not allowed" in seen[0] and kept, seen=seen)


def settings_kept_on_refusal():
    """A layout refused part way (after an unwrap and a pack wrote the scene's settings) puts them all back."""
    fresh()
    obj = heldout_meshes.organic()[0]
    obj.data.materials.append(bpy.data.materials.new("Plain"))
    activate(obj)
    unusual_native()
    before, calls = scalar_settings(), []
    real_run = pixel_art_layout.uv_layout.run

    def run(objects, spec):
        calls.append(spec["unwrap"])
        if len(calls) == 2:
            raise uv_layout_refusals.Refusal(uv_layout_refusals.TOO_MANY_TILES, tiles=1)
        return real_run(objects, spec)

    pixel_art_layout.uv_layout.run = run
    try:
        pixel_art.setup(obj, {"density": 32.0, "colours": 16, "unwrap": "SMART", "source": "BLANK"})
        refused = False
    except pixel_art.Refusal:
        refused = True
    finally:
        pixel_art_layout.uv_layout.run = real_run
    after = scalar_settings()
    changed = sorted(n for n in before if after.get(n) != before[n])
    check("tool_settings_kept_on_refusal", refused and len(calls) == 2 and not changed, changed=changed, calls=calls)

    # Review r4 M1: a settings write-back that fails never replaces the layout's own refusal (it is noted on it).
    import _bpy
    real_set, calls[:] = _bpy._angelo_uv_inspect.set_unwrap_settings, []

    def failing_set(scene, values):   # Only the layout's own write-back after the refusal (UV Layout's run first).
        if len(calls) < 2:
            return real_set(scene, values)
        raise ValueError("write-back refused")

    pixel_art_layout.uv_layout.run, _bpy._angelo_uv_inspect.set_unwrap_settings = run, failing_set
    caught = None
    try:
        pixel_art.setup(obj, {"density": 32.0, "colours": 16, "unwrap": "SMART", "source": "BLANK"})
    except Exception as error:
        caught = error
    finally:
        pixel_art_layout.uv_layout.run, _bpy._angelo_uv_inspect.set_unwrap_settings = real_run, real_set
    chain, link = [], caught   # The layout's refusal may reach setup's caller translated, with the note on its cause.
    while link is not None and link not in chain:
        chain.append(link)
        link = link.__cause__ or link.__context__
    notes = " ".join(note for error in chain for note in getattr(error, "__notes__", []))
    check("a_failed_write_back_keeps_the_refusal", isinstance(caught, pixel_art.Refusal) and "write-back" in notes,
          caught=repr(caught), notes=notes)


try:
    coverage_tiles_exactly()
    native_setter_is_safe()
    island_texel_centres()
    curved_meshes()
    settings_kept_on_refusal()
    too_wide_after_unfold()
    seams_reset_on_restart()
    report["success"] = all(report["checks"].values()) and bool(report["checks"])
except Exception:
    report["error"] = traceback.format_exc()
    traceback.print_exc()
finally:
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
failed = sorted(name for name, passed in report["checks"].items() if not passed)
print("PIXEL_ART_UNFOLD failed checks:", json.dumps(failed))
assert report["success"], failed or report.get("error")
