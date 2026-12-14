# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify the offline JSON motion runner, moving contacts and non-sequential playback."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import hashlib
import json
from pathlib import Path
import tempfile

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/angelo"))
from hair_motion import bake  # noqa: E402


def fixture(folder, intersects):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    pivot = bpy.data.objects.new("Driver", None)
    scene.collection.objects.link(pivot)
    for frame, turn in [(1, 0.), (9, .15), (22, -.12)]:
        pivot.rotation_euler.z = turn
        pivot.keyframe_insert(data_path="rotation_euler", frame=frame)

    mesh = bpy.data.meshes.new("Ribbon")
    vertices = [(0., y, -.02 * i) for i in range(9) for y in (-.04, .04)]
    faces = [(i, i + 1, i + 3, i + 2) for i in range(0, 16, 2)]
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    rows = mesh.attributes.new("angelo_hair_row", "INT", "POINT")
    for i, entry in enumerate(rows.data):
        entry.value = i // 2
    obj = bpy.data.objects.new("Ribbon", mesh)
    obj.parent = pivot
    scene.collection.objects.link(obj)
    # Its vertices clear the obstacle but the middle of a panel can touch it.
    bpy.ops.mesh.primitive_cube_add(size=.006)
    block = bpy.context.object
    block.name = "Obstacle"
    block.parent = pivot
    for frame, offset in [(1, .009), (8, .008), (20, .007)]:
        block.location = (0. if intersects else offset, 0., -.127)
        block.keyframe_insert(data_path="location", frame=frame)
    source = "Contact.blend" if intersects else "Study.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(folder / source))
    data = dict(version=1, source_blend=source, head=pivot.name, frames=24, substeps=5,
                gravity_m_s2=[0, 0, -9.81], wind_m_s=[[1, 0, 0, 0], [8, 7, 0, 0], [17, 7, 0, 0], [22, 0, 0, 0]],
                colliders=[block.name], clearance_mm=.5,
                profiles={"soft": dict(frequency_hz=3.5, damping_ratio=.4, drag_per_m=.7,
                                       max_bend_deg=35., pinned=.22)},
                locks={obj.name: dict(profile="soft")})
    path = folder / (source + ".json")
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_bake(folder):
    path = fixture(folder, False)
    original = hashlib.sha256((folder / "Study.blend").read_bytes()).hexdigest()
    outputs = [bake.run(path, folder) for _ in range(2)]
    assert outputs[0] != outputs[1]
    a, b = [json.loads((o / "audit.json").read_text(encoding="utf-8")) for o in outputs]
    assert a["source_sha256"] == b["source_sha256"] == original
    assert a["geometry_sha256"] == b["geometry_sha256"] and a["tip_offsets_mm"] == b["tip_offsets_mm"]
    assert a["animated_colliders"] == ["Obstacle"]
    assert a["max_root_drift_mm"] == 0 and a["max_length_error_mm"] < 1.e-8
    assert not a["mesh_contacts"] and 0 < a["contact_gains"]["Ribbon"] < 1
    bpy.ops.wm.open_mainfile(filepath=str(outputs[0] / "Motion.blend"), use_scripts=False)
    obj = bpy.context.scene.objects["Ribbon"]
    assert len(obj.data.shape_keys.key_blocks) == 24
    for frame in (13, 24, 1, 5, 13):
        bpy.context.scene.frame_set(frame)
        result = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        assert (result.vertices[0].co - obj.data.vertices[0].co).length < 1.e-6
        dx = sum(v.co.x for v in result.vertices[-2:]) * 500.
        assert abs(dx - a["tip_offsets_mm"][frame - 1][0][0]) < 1.e-3
    assert dx > .05


def test_continuous_crossing(folder):
    # At the first gust the moving ribbon can pass through the fixed one
    # in a single frame. Both endpoint poses of the original are disjoint.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 24
    pivot = bpy.data.objects.new("Pivot", None)
    scene.collection.objects.link(pivot)
    for name, x in (("Free", -.005), ("Fixed", .005)):
        mesh = bpy.data.meshes.new(name)
        vertices = [(x, y, -.01 * i) for i in range(13) for y in (-.01, .01)]
        faces = [(i, i+1, i+3, i+2) for i in range(0, 24, 2)]
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        rows = mesh.attributes.new("angelo_hair_row", "INT", "POINT")
        for i, entry in enumerate(rows.data):
            entry.value = i // 2
        obj = bpy.data.objects.new(name, mesh)
        obj.parent = pivot
        scene.collection.objects.link(obj)
    source = folder / "Fast.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(source))
    profile = dict(pinned=.15, frequency_hz=2.8, damping_ratio=.4, drag_per_m=1.8, max_bend_deg=52)
    spec = dict(version=1, source_blend=source.name, head="Pivot", frames=12, substeps=1,
                gravity_m_s2=[0., 0., -9.81], wind_m_s=[[1, 14, 0, 0], [4, 0, 0, 0]],
                colliders=[], clearance_mm=.1, profiles={"wind": profile},
                locks={"Free": dict(profile="wind"), "Fixed": dict(profile="wind", max_bend_deg=0)})
    recipe = folder / "fast.json"
    recipe.write_text(json.dumps(spec))
    old = bake.run(recipe, folder)
    assert "strand_contact" not in json.loads((old / "audit.json").read_bytes())
    scene = bpy.context.scene
    scene.frame_set(2)
    deps = bpy.context.evaluated_depsgraph_get()
    assert min(v.co.x for v in scene.objects["Free"].evaluated_get(deps).data.vertices[16:]) > .005

    spec["strand_contact"] = dict(start_arc=.6, gap_mm=.15, release_ms=55)
    recipe.write_text(json.dumps(spec))
    result = bake.run(recipe, folder)
    audit = json.loads((result / "audit.json").read_bytes())
    swept = audit["strand_contact"]
    assert swept["checked_intervals"] == 11 and not swept["excluded_rest_pairs"]
    impact = swept["projection"][0]
    assert impact["frame"] == 2 and 0. < impact["pairs"][0][2] < 1.
    assert audit["max_root_drift_mm"] == 0 and audit["max_length_error_mm"] < 1.e-8
    bpy.ops.wm.open_mainfile(filepath=str(result / "Motion.blend"), use_scripts=False)
    scene = bpy.context.scene
    free = scene.objects["Free"]
    fixed = scene.objects["Fixed"]
    keys = free.data.shape_keys.key_blocks
    for frame in (6, 1, 4, 2, 11):
        for t in (.83, .13, .5):
            scene.frame_set(frame, subframe=t)
            deps = bpy.context.evaluated_depsgraph_get()
            moving = free.evaluated_get(deps).data.vertices
            expected = keys[frame-1].points[-1].co.lerp(keys[frame].points[-1].co, t)
            assert (moving[-1].co - expected).length < 1.e-6
            assert max(v.co.x for v in moving[16:]) < .005
            assert all(abs(v.co.x - .005) < 1.e-7 for v in fixed.evaluated_get(deps).data.vertices)


def test_invalid_rest(folder):
    path = fixture(folder, True)
    before = set(folder.iterdir())
    try:
        bake.run(path, folder)
    except ValueError as error:
        assert "crosses a collider" in str(error), str(error)
    else:
        raise AssertionError("A contact in the supplied rest mesh must fail")
    created, = set(folder.iterdir()) - before
    assert not (created / "Motion.blend").exists()
    assert json.loads((created / "audit.json").read_text(encoding="utf-8"))["mesh_contacts"] == {"Ribbon": 1}



def test_construction_and_motion(folder):
    from hair_construction import construct
    from hair_motion.from_spec import template

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.scale_length = .01
    pivot = bpy.data.objects.new("Root", None)
    scene.collection.objects.link(pivot)
    pivot.location.x = 8.
    pivot.rotation_euler.y = .3
    bpy.ops.mesh.primitive_cube_add(size=4)
    cube = bpy.context.object
    cube.parent = pivot
    cube.name = "Shell"
    mat = bpy.data.materials.new("Copper")
    mat.use_nodes = True
    mat.use_fake_user = True
    source = folder / "Base.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(source))
    original = hashlib.sha256(source.read_bytes()).hexdigest()
    construction = dict(
        version=1, parent=pivot.name, source_blend=source.name, material=mat.name, clearance_mm=2.,
        colliders={"Shell": "outward"}, sampling=dict(max_sides=12, spacing_mm=4, equator_mm=10, crown_rise_mm=25),
        guides={
            "Small": dict(azimuth_deg=0, knots_mm=[[0, -23, 15, 10, 6], [2, -22, -20, 9, 6],
                                                  [8, -23, -65, 0, 0]]),
            "Long": dict(azimuth_deg=0, knots_mm=[[9, -25, 15, 15, 5], [12, -25, -44, 11, 4],
                                                 [13, -26, -80, 8, 3], [22, -24, -91, 0, 0]]),
        })
    path = folder / "construction.json"
    path.write_text(json.dumps(construction), encoding="utf-8")
    one, two = (construct.build(path, folder) for _ in range(2))
    assert one != two
    reports = [json.loads((p / "construction-checks.json").read_text()) for p in [one, two]]
    assert reports[0] == reports[1] and reports[0]["source_sha256"] == original
    assert reports[0]["guides"]["Small"]["max_fit_shift_mm"] > 0.
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original
    bpy.ops.wm.open_mainfile(filepath=str(one / "Rest.blend"), use_scripts=False)
    assert json.loads(bpy.data.texts["Construction.json"].as_string()) == construction
    for name in construction["guides"]:
        obj = bpy.data.objects[name]
        assert not obj.data.shape_keys and obj.parent.name == "Root"
        assert obj.data.uv_layers["UVMap"] and obj.data.materials[0].name == "Copper"
        rows = [v.value for v in obj.data.attributes["angelo_hair_row"].data]
        assert min(rows) == 0 and rows.count(max(rows)) == 1
        if name == "Small":
            assert abs(obj.data.vertices[-1].co.z + 6.5) < 1.e-5
    motion = template(construction)
    motion["max_section_compression"] = .1
    motion["response"] = dict(tip_follow=.7, tip_frequency_hz=5., tip_damping_ratio=.4, neighbor_strength=.6)
    recipe = one / "motion.json"
    recipe.write_text(json.dumps(motion), encoding="utf-8")
    result = bake.run(recipe, folder)
    a = json.loads((result / "audit.json").read_text())
    assert a["neighbor_projection"]["pairs"] > 0 and a["max_root_drift_mm"] == 0.
    assert not a["mesh_contacts"] and a["locks"] == list(construction["guides"])
    assert a["tip_offsets_mm"][40] != a["tip_offsets_mm"][0]

    # A separate groom reuses a material without changing the source data block.
    construction["sheen"] = dict(key="Shell", color_linear=[.13, .06, .04], strength=.42, width=.12)
    path.write_text(json.dumps(construction), encoding="utf-8")
    split = dict(source="Long", path=[
        [.12, 0, 0, 0, 0, 0, 1, 1], [.51, .45, .7, 2, -1, 0, 3, 2], [1, 0, 0, 4, 0, 2, 0, 0]])
    edits = dict(version=1, roots={"Small": {"taper_mm": 12, "attach": {"source": "Long", "arc": .2}}},
                 branches={"Filament": split})
    groom = folder / "grooming.json"
    groom.write_text(json.dumps(edits), encoding="utf-8")
    styled = construct.build(path, folder, grooming=groom)
    assert (styled / "guide-source.json").read_bytes() == path.read_bytes()
    assert (styled / "grooming.json").read_bytes() == groom.read_bytes()
    expanded = json.loads((styled / "construction.json").read_bytes())
    assert list(expanded["guides"]) == ["Small", "Long", "Filament"]
    assert expanded["guides"]["Small"]["knots_mm"][0][:3] != [0, -23, 15]
    report = json.loads((styled / "construction-checks.json").read_bytes())
    assert report["groom_sha256"] == hashlib.sha256(groom.read_bytes()).hexdigest()
    detached = folder / "expanded.json"
    detached.write_bytes((styled / "construction.json").read_bytes())
    second = construct.build(detached, folder)
    assert json.loads((second / "construction-checks.json").read_bytes())["geometry_sha256"] == report["geometry_sha256"]
    motion = template(expanded)
    motion["frames"] = 12
    motion["wind_m_s"] = [[1, 0, 0, 0], [10, 3, 1, 0]]
    recipe = styled / "motion.json"
    recipe.write_text(json.dumps(motion), encoding="utf-8")
    take = bake.run(recipe, folder)
    bpy.ops.wm.open_mainfile(filepath=str(take / "Motion.blend"), use_scripts=False)
    assert json.loads(bpy.data.texts["Construction.json"].as_string()) == expanded
    obj = bpy.data.objects["Filament"]
    assert obj.data.uv_layers["UVMap"] and len(obj.data.shape_keys.key_blocks) == motion["frames"]
    mat = obj.data.materials[0]
    assert mat != bpy.data.materials["Copper"] and mat == bpy.data.objects["Long"].data.materials[0]
    assert not bpy.data.materials["Copper"].node_tree.animation_data
    drivers = mat.node_tree.animation_data.drivers
    assert len(drivers) == 3 and all(c.driver.type == 'AVERAGE' for c in drivers)
    pos, = [n for n in mat.node_tree.nodes if n.type == 'COMBXYZ']
    key = bpy.data.objects["Shell"]
    for offset in (0., 1.7):
        key.location.x = offset
        bpy.context.view_layer.update()
        for i in range(3):
            assert abs(pos.inputs[i].default_value - key.matrix_world.translation[i]) < 1.e-5
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original

    # An open path that loops back through itself must leave a report, never a rest asset.
    construction["guides"] = {
        "Cross": dict(azimuth_deg=0, knots_mm=[[-25, -60, 25, 6, 6], [20, -60, -20, 6, 6],
                                              [20, -60, 24, 6, 6], [-25, -60, -28, 0, 0]])}
    path.write_text(json.dumps(construction), encoding="utf-8")
    before = set(folder.iterdir())
    try:
        construct.build(path, folder)
    except ValueError as error:
        assert "Cross" in str(error)
    else:
        raise AssertionError("Self-crossing guide was accepted")
    failed, = set(folder.iterdir()) - before
    assert not (failed / "Rest.blend").exists()
    assert json.loads((failed / "construction-checks.json").read_text())["guides"]["Cross"]["self_contact"]


def test_spacing_retries():
    import numpy as np
    from hair_construction import spacing

    # The first offset appears clear but the refit puts the end back
    # on its neighbour. A second trial fails the body fit altogether.
    face = [(0, 1, 2)]
    moving = np.array([[0., -1., -1.], [0., 1., -1.], [0., 0., 2.]])
    fixed = np.array([[-2., -1., 0.], [2., -1., 0.], [0., 2., 0.]])
    samples = {"Moving": (moving[None], face), "Fixed": (fixed[None], face)}
    tested = []

    def fit(name, step):
        assert name == "Moving"
        tested.append(step.tolist())
        if len(tested) == 1:
            return moving, face
        if len(tested) == 2:
            return None
        return moving + step, face

    moves, report = spacing.propose(samples, {"Moving": 12.}, fit)
    assert moves == {"Moving": tested[2]} and report["fit_attempts"] == 3
    assert report["pairs_before"] == [1] and report["fitted_rest_pairs"] == 0
    assert report["rejected_trials"] == ["Moving"]
    moves, report = spacing.propose(samples, {"Moving": 12.}, lambda name, step: None)
    assert not moves and report["fit_attempts"] == 16 and report["fitted_rest_pairs"] == 1


def test_spacing(folder):
    from hair_construction import construct, space_ends, spacing
    from hair_motion.from_spec import template
    from mathutils.bvhtree import BVHTree

    # A trial that clears one neighbour must not replace it with another.
    def triangle(x, vertical=False):
        if vertical:
            points = [(x, -1., -1.), (x, 1., -1.), (x, 0., 2.)]
        else:
            points = [(x-2., -1., 0.), (x+2., -1., 0.), (x, 2., 0.)]
        return BVHTree.FromPolygons(points, [(0, 1, 2)])

    initial = triangle(0., True)
    neighbours = dict(Left=triangle(0.), Right=triangle(10.), Movable=initial)
    assert spacing.rest_count(neighbours) == 1
    assert not spacing.keep_clearances(neighbours, "Movable", triangle(10., True))
    assert neighbours["Movable"] is initial
    assert spacing.keep_clearances(neighbours, "Movable", triangle(5., True))
    assert spacing.rest_count(neighbours) == 0

    # Use the translated, rotated and scaled scene from the construction test.
    source = json.loads((folder / "construction.json").read_bytes())
    source.pop("sheen", None)
    source["guides"] = {
        name: dict(azimuth_deg=0, knots_mm=[[x, -50, 80, 10, 6], [x, -50, 28, 10, 6], [x, -50, 0, 0, 0]])
        for name, x in (("Fixed", 0.), ("Shift", 2.))}
    path = folder / "parallel.json"
    path.write_text(json.dumps(source), encoding="utf-8")
    rest = construct.build(path, folder)
    recipe = rest / "motion.json"
    recipe.write_text(json.dumps(template(source)), encoding="utf-8")
    take = bake.run(recipe, folder)
    setup = dict(version=1, from_arc=.2, to_arc=.55, start_arc=.6, max_shift_mm={"Shift": 12.})
    settings = folder / "spacing.json"
    settings.write_text(json.dumps(setup), encoding="utf-8")
    original = hashlib.sha256((rest / "Rest.blend").read_bytes()).hexdigest()
    trials = [space_ends.run(rest, settings, folder, [(take, [4, 9])]) for _ in range(2)]
    assert trials[0] != trials[1]
    assert (trials[0] / "grooming.json").read_bytes() == (trials[1] / "grooming.json").read_bytes()
    report = json.loads((trials[0] / "spacing-report.json").read_bytes())
    assert report["pairs_before"] == [1, 1, 1] and report["estimated_pairs_after"] == [0, 0, 0]
    assert report["fitted_rest_pairs"] == 0
    assert report["frames"] == [[4, 9]] and list(report["changes_mm"]) == ["Shift"]
    assert 0 < sum(v*v for v in report["changes_mm"]["Shift"]) <= 144.
    rebuilt = construct.build(path, folder, grooming=trials[0] / "grooming.json")
    second = space_ends.run(rebuilt, settings, folder)
    assert json.loads((second / "spacing-report.json").read_bytes())["pairs_before"] == [0]
    assert (second / "grooming.json").read_bytes() == (rebuilt / "grooming.json").read_bytes()
    assert hashlib.sha256((rest / "Rest.blend").read_bytes()).hexdigest() == original
    for build, frames in [(rebuilt, [1]), (rest, [0]), (rest, [1]*25)]:
        try:
            space_ends.run(build, settings, folder, [(take, frames)])
        except ValueError:
            pass
        else:
            raise AssertionError("Expected a matching bake and valid frame selection")
    for change in (dict(version=True), dict(to_arc=.8), dict(start_arc=1.), dict(max_shift_mm={"Other": 1.}),
                   dict(max_shift_mm={"Shift": -1.}), dict(max_shift_mm={}), dict(extra=1)):
        try:
            spacing.validate(dict(setup, **change), source["guides"])
        except ValueError:
            pass
        else:
            raise AssertionError(f"Accepted invalid settings {change}")


def test_sampled_roots():
    from hair_construction import check_roots, construct

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.scale_length = .001
    pivot = bpy.data.objects.new("Pivot", None)
    scene.collection.objects.link(pivot)
    spec = dict(parent="Pivot", colliders={}, clearance_mm=0.,
                sampling=dict(max_sides=12, spacing_mm=2, equator_mm=10, crown_rise_mm=40),
                guides={"Test": dict(azimuth_deg=0, knots_mm=[
                    [0, 0, 0, 12, 12], [0, 10, 0, 10, 10], [0, 30, 0, 0, 0]])})
    construct.assemble(spec)
    visible = check_roots.inspect(scene, spec)
    views = visible["projected_mm2_by_yaw"]
    assert len(views) == 24 and views["0"]["Test"] > 90
    assert views["90"] == {} and views["180"] == {}
    pivot.rotation_euler.z = .72
    pivot.location = (3., 12., -3.)
    assert abs(check_roots.inspect(scene, spec)["mean_projected_mm2"] - visible["mean_projected_mm2"]) < .01
    bpy.ops.mesh.primitive_cube_add(size=20)
    cube = bpy.context.object
    cube.parent = pivot
    cube.location = (0, -15, 0)
    hidden = check_roots.inspect(scene, spec, [cube.name])
    assert hidden["projected_mm2_by_yaw"]["0"] == {}
    assert hidden["mean_projected_mm2"] < visible["mean_projected_mm2"]


def test_fold_correction():
    from hair_motion import folds
    import numpy as np

    # Two disconnected panels represent distant rows brought together by a tight bend.
    points = np.array([[-1., -1., 0], [1., -1., 0], [1., 1., 0], [-1., 1., 0],
                       [.95, -.5, -1.], [.95, .5, -1.], [.95, .5, 1.], [.95, -.5, 1.]])
    faces = [(0, 1, 2, 3), (4, 5, 6, 7)]
    rows = np.array([1, 1, 2, 2, 5, 5, 6, 6])
    centers = np.zeros((7, 3))
    for i in np.unique(rows):
        centers[i] = points[rows == i].mean(axis=0)
    tree = bake._tree(points, faces)
    assert folds.intersections(tree, faces)
    limits = folds.resolve(tree, faces, points, rows, centers, .1, bake._tree)
    assert limits[0] == 0. and .05 <= limits.max() <= .051
    result = folds.compress(points, rows, centers, limits)
    for i in np.unique(rows):
        np.testing.assert_allclose(result[rows == i].mean(axis=0), centers[i])
    assert not folds.intersections(bake._tree(result, faces), faces)
    try:
        folds.resolve(tree, faces, points, rows, centers, .01, bake._tree)
    except ValueError as error:
        assert "compression" in str(error)
    else:
        raise AssertionError("The correction must stay within the configured bound")


test_sampled_roots()
test_fold_correction()
with tempfile.TemporaryDirectory() as directory:
    test_bake(Path(directory))
    test_invalid_rest(Path(directory))
    test_construction_and_motion(Path(directory))
    test_spacing_retries()
    test_spacing(Path(directory))
    test_continuous_crossing(Path(directory))
print("ANGELO_HAIR_MOTION_TEST_OK")
