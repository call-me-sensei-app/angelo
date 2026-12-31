# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene builders and conversion assertions for the isolated Guide Cage Blender suite."""

import json
from types import SimpleNamespace

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from angelo_agent import hair_card_build, hair_card_studio_ops
from angelo_agent.refusal_codes import RefusalError
from angelo_agent.studios.hair_salon import guide_cage_spec as gcs


def _create_anime_mannequin_head(scene, name="AnimeHead"):
    """Build a clean anime-proportioned sculpted head + neck mannequin facing -Y (Z-up)."""
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=24, radius=1.0)
    for v in bm.verts:
        x, y, z = float(v.co.x), float(v.co.y), float(v.co.z)
        sx, sy, sz = 0.084, 0.096, 0.112
        if z < 0.0:
            chin_t = min(1.0, abs(z))
            sx *= 1.0 - 0.34 * (chin_t ** 1.35); sy *= 1.0 - 0.18 * (chin_t ** 1.4)
            if y < 0.0: sy *= 1.0 + 0.06 * (1.0 - abs(x)) * chin_t
        v.co = Vector((x * sx, y * sy, 1.58 + z * sz))
    for v in bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=20, radius1=0.044, radius2=0.040, depth=0.11)["verts"]:
        v.co += Vector((0.0, 0.014, 1.445))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces); bm.to_mesh(mesh); bm.free()
    for p in mesh.polygons: p.use_smooth = True
    obj = bpy.data.objects.new(name, mesh); scene.collection.objects.link(obj)
    mat = bpy.data.materials.new(f"{name}_Mat"); mat.diffuse_color = (0.86, 0.85, 0.87, 1.0)
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if getattr(mat, "node_tree", None) is not None else None
    if bsdf is not None: bsdf.inputs["Base Color"].default_value, bsdf.inputs["Roughness"].default_value = (0.86, 0.85, 0.87, 1.0), 0.55
    obj.data.materials.append(mat); return obj


def _count_zero_area_uv_faces(mesh):
    uv_layer = mesh.uv_layers.active.data
    count = 0
    for poly in mesh.polygons:
        uv = [uv_layer[i].uv for i in poly.loop_indices]
        area_twice = sum(a.x * b.y - b.x * a.y for a, b in zip(uv, uv[1:] + uv[:1]))
        count += abs(area_twice) < 1e-8
    return count


def check_mesh_clearance(head, root, telemetry):
    """Independently check actual emitted vertices against the evaluated head."""
    from angelo_agent.studios.hair_salon import guide_cage_scene
    bpy.context.view_layer.update()
    _, bvh = guide_cage_scene.head_frame_and_bvh_from_obj(head)
    vertices = [tuple(child.matrix_world @ v.co) for child in root.children if child.get("angelo_hair_wall")
                for v in child.data.vertices]
    assert vertices and bvh is not None
    distances = guide_cage_scene.eval_scalp_signed_dist_bvh(vertices, bvh)
    count = int(np.sum(distances < -0.0002))
    assert count == telemetry["scalp_profile_penetrations"] == 0, (count, telemetry["scalp_profile_penetrations"])
    return {"vertices": len(vertices), "minimum_mm": round(float(distances.min()) * 1000, 4)}


def _verify_4view_png(path, expected_size=1024):
    assert path.is_file(), f"Missing 4-view sheet {path}"
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        w, h = img.size
        assert w == h == expected_size
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        arr = buf.reshape((h, w, 4))
        half = expected_size // 2
        quadrants = {
            "FRONT": arr[half + 4:h - 4, 4:half - 4, :3],
            "RIGHT": arr[half + 4:h - 4, half + 4:w - 4, :3],
            "BACK": arr[4:half - 4, 4:half - 4, :3],
            "TOP": arr[4:half - 4, half + 4:w - 4, :3],
        }
        stds = {name: round(float(q.std()), 4) for name, q in quadrants.items()}
        for name, std in stds.items():
            assert std > 0.02, f"Blank/flat quadrant {name} in {path.name} (std={std})"
        return stds
    finally:
        bpy.data.images.remove(img)


def _expect_err(exc_t, fn, code=None):
    try:
        fn()
    except exc_t as exc:
        if code is not None:
            assert getattr(exc, "code", None) == code, (getattr(exc, "code", None), code)
        return
    raise AssertionError(f"Expected {exc_t.__name__}({code})")


def check_conversion_guards(ctx, head, cage, other_scene):
    """Fail before materialization, including on a shared child and invalid supplementary centerlines."""
    def convert():
        return hair_card_studio_ops.apply_create_hair_cards(ctx, None, {
            "kind": "create_hair_cards", "target": None,
            "parameters": {"head_object": head.name, "source_object": cage.name, "name": "HC_Bad"},
        })

    spec_key, cage_key = "angelo_hair_spec_json", gcs.HAIR_GUIDE_CAGE_PROP
    original = {key: cage[key] for key in (spec_key, cage_key)}
    spec = json.loads(original[spec_key])
    locks = next(layer["locks"] for layer in spec["layers"] if layer["name"] == "L3_Updo")
    locks.append(dict(locks[0]))
    corrupt = [(spec_key, "{bad"), (spec_key, json.dumps(spec))]
    locks.pop()
    for invalid in (10 ** 400, float("inf"), True, "12"):
        locks[0]["points_xyz"][0][0] = invalid
        corrupt.append((spec_key, json.dumps(spec)))
    for matrix in (None, [[0] * 4] * 4, np.diag([1, 1, 0, 1]).tolist(), np.diag([1, float("nan"), 1, 1]).tolist()):
        meta = json.loads(original[cage_key])
        meta["root_matrix_world"] = matrix
        corrupt.append((cage_key, json.dumps(meta)))
    for key, raw in corrupt:
        cage[key] = raw
        try:
            _expect_err(RefusalError, convert, "VALIDATION")
        finally:
            cage[key] = original[key]

    mesh = next(c for c in cage.children if c.type == "MESH" and c.get("angelo_hair_lock_id"))
    lock_id = mesh["angelo_hair_lock_id"]
    del mesh["angelo_hair_lock_id"]
    try:
        _expect_err(RefusalError, convert, "VALIDATION")
    finally:
        mesh["angelo_hair_lock_id"] = lock_id
    other_scene.collection.objects.link(mesh)
    try:
        _expect_err(RefusalError, convert, "OWNERSHIP")
        assert not cage.hide_viewport and not mesh.hide_viewport and "HC_Bad" not in ctx.scene.objects
    finally:
        other_scene.collection.objects.unlink(mesh)


def check_hide_journal(scene, cage):
    """Simulate the program commit's reverse field replay with mixed visibility and an artist child."""
    foreign = bpy.data.objects.new("ArtistAttachment", None)
    scene.collection.objects.link(foreign)
    foreign.parent = cage
    before = {ob: (ob.hide_viewport, ob.hide_render) for ob in (cage, *cage.children)}
    stage = SimpleNamespace(extras={"v330_hair_card_commits": [{"kind": "hide_source", "target": cage.name}]})
    journal = []
    try:
        hair_card_build.commit_v330_hair_card_effects(stage, scene, lambda *_: cage, journal, [], [])
        assert len(journal) == 2 * (len(before) - 1)
        assert not foreign.hide_viewport and not foreign.hide_render
        assert all(ob.hide_viewport and ob.hide_render for ob in before if ob != foreign)
    finally:
        for ob, attr, value in reversed(journal):
            setattr(ob, attr, value)
        assert all((ob.hide_viewport, ob.hide_render) == flags for ob, flags in before.items())
        bpy.data.objects.remove(foreign, do_unlink=True)


def check_dye_targets(scene, root, foreign):
    """A childless staging copy reads the original. A live root with only foreign locks refuses dye."""
    from angelo_agent.studios.hair_salon import spec, salon_plan
    clone = root.copy()
    scene.collection.objects.link(clone)
    previous = foreign.parent
    try:
        assert not clone.children
        ref = "obj:preview"
        ctx = SimpleNamespace(scene=scene, live_scene=scene, extras={}, originals={ref: root}, objects={ref: clone})
        spec.validate_hair_salon_staged(
            ctx, {"operation": "ZONE_DYE", "target": ref}, set(), lambda *a, **kw: clone, None,
        )
        foreign.parent = clone
        assert not salon_plan.existing_root(clone, scene)["has_mesh"]
        assert salon_plan.existing_root(root, scene)["has_mesh"]
    finally:
        foreign.parent = previous
        bpy.data.objects.remove(clone, do_unlink=True)
