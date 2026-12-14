# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build a static guide collection into a new file, independently of motion."""

import hashlib
import json
from pathlib import Path
import sys
import tempfile

import bpy
from mathutils.bvhtree import BVHTree
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hair_construction.sweep import surface, sweep  # noqa: E402
from hair_construction.schema import read  # noqa: E402
from hair_construction.groom import expand  # noqa: E402
from hair_construction.sheen import add_sheen  # noqa: E402


def _trees(scene, root, spec, factor):
    trees = []
    inv = root.matrix_world.inverted()
    deps = bpy.context.evaluated_depsgraph_get()
    for name, orientation in spec["colliders"].items():
        obj = scene.objects.get(name)
        if obj is None or obj.type != 'MESH' or not obj.data.polygons:
            raise ValueError(f"Missing collider mesh {name!r}")
        obj = obj.evaluated_get(deps)
        transform = inv @ obj.matrix_world
        tree = BVHTree.FromPolygons([(transform @ v.co) * factor for v in obj.data.vertices],
                                    [list(p.vertices) for p in obj.data.polygons])
        trees.append((name, tree, orientation))
    return trees


def _fit(p, trees, clearance):
    """Displace whole cross-sections in parent space. Feather local shifts over nearby rows."""
    rest = p.copy()
    if not trees:
        return 0.
    rows = np.arange(len(p))
    for _ in range(8):
        shifts = np.zeros((len(p), 3))
        distances = np.zeros(len(p))
        for i, ring in enumerate(p):
            for point in ring:
                for _, tree, face in trees:
                    near, normal, _, dist = tree.find_nearest(point)
                    if near is None:
                        raise ValueError("Empty collision surface")
                    delta = point - near
                    if face == "two_sided" and dist > 1.e-7:
                        outward = delta / dist
                    else:
                        outward = np.asarray(normal) * (-1. if face == "inward" else 1.)
                    shift = clearance - np.dot(outward, delta)
                    if shift > distances[i]:
                        shifts[i] = outward * shift
                        distances[i] = shift
        if distances.max() < .001:
            break
        for j in np.argsort(distances):
            if distances[j] > .001:
                weight = np.exp(-.5 * ((rows-j) / max(1., len(rows) * .055))**2)
                far = weight * distances[j] > np.linalg.norm(shifts, axis=1)
                shifts[far] = weight[far, None] * shifts[j]
        p += shifts[:, None]
    return float(np.linalg.norm(p-rest, axis=2).max())


def _mesh(collection, root, name, points, faces, rows, uv, factor, material):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata((points / factor).tolist(), [], faces)
    mesh.update()
    mesh.polygons.foreach_set('use_smooth', np.ones(len(faces), dtype=bool))
    mesh.attributes.new("angelo_hair_row", 'INT', 'POINT').data.foreach_set("value", rows)
    mesh.uv_layers.new(name="UVMap").uv.foreach_set("vector", uv.astype('f').ravel())
    obj = bpy.data.objects.new(name, mesh)
    if obj.name != name:
        raise ValueError(f"Object name is unavailable or too long: {name!r}")
    collection.objects.link(obj)
    obj.parent = root
    if material:
        mesh.materials.append(material)
    return obj


def check_surface(points, faces, factor, obstacles):
    # Audit the rounded positions which will actually be saved in the mesh.
    xyz = (points / factor).astype("<f4")
    stored = (xyz.astype(float) * factor).tolist()
    tree = BVHTree.FromPolygons(stored, faces)
    self_contact = any(not set(faces[i]).intersection(faces[j]) for i, j in tree.overlap(tree))
    contacts = [target for target, body, _ in obstacles if tree.overlap(body)]
    return xyz, contacts, self_contact


def assemble(spec):
    scene = bpy.context.scene
    root = scene.objects.get(spec["parent"])
    if root is None:
        raise ValueError("Missing construction parent")
    scene.frame_set(1)
    basis = np.array(root.matrix_world)[:3, :3]
    if not np.allclose(basis.T @ basis, np.eye(3), atol=1.e-5) or np.linalg.det(basis) < 0:
        raise ValueError("Construction parent must have unit scale")
    factor = scene.unit_settings.scale_length * 1000.
    obstacles = _trees(scene, root, spec, factor)
    mat = bpy.data.materials.get(spec["material"]) if spec.get("material") else None
    if spec.get("material") and mat is None:
        raise ValueError("Referenced material not found in source scene")
    if "sheen" in spec:
        # A source material can also be assigned to the head or other assets.
        mat = mat.copy()
        mat.use_fake_user = False
        add_sheen(mat, scene, spec["sheen"])
    collection = bpy.data.collections.new("Guide hair")
    scene.collection.children.link(collection)
    digest = hashlib.sha256()
    results = {}
    objects = {}
    for name, recipe in spec["guides"].items():
        if name in bpy.data.objects:
            raise ValueError(f"Source already contains {name!r}")
        rings = sweep(recipe, spec["sampling"])
        shift = _fit(rings, obstacles, recipe.get("clearance_mm", spec["clearance_mm"]))
        points, faces, rows, uv = surface(rings)
        xyz, contacts, self_contact = check_surface(points, faces, factor, obstacles)
        obj = _mesh(collection, root, name, points, faces, rows, uv, factor, mat)
        digest.update(name.encode("utf-8"))
        digest.update(np.array([len(rings), rings.shape[1]], dtype="<i4").tobytes())
        digest.update(xyz.tobytes())
        objects[name] = (obj, rings)
        results[name] = dict(rows=len(rings), sides=rings.shape[1], max_fit_shift_mm=round(shift, 5),
                             triangles=sum(len(p)-2 for p in faces), surface_contacts=contacts,
                             self_contact=self_contact)
    bpy.context.view_layer.update()
    report = dict(geometry_sha256=digest.hexdigest(), guides=results,
                  triangles=sum(r["triangles"] for r in results.values()))
    return objects, report


def build(path, destination, finish=None, *, grooming=None):
    if not bpy.app.background:
        raise RuntimeError("Run in a separate background process")
    if not Path(destination).is_dir():
        raise ValueError("Expected an existing destination directory")
    path = Path(path).resolve(strict=True)
    with path.open('rb') as stream:
        raw = stream.read(4*1024*1024+1)
    spec = read(raw)
    if grooming is not None:
        original = raw
        with Path(grooming).open("rb") as stream:
            groom = stream.read(4 * 1024 * 1024 + 1)
        spec = expand(spec, groom)
        raw = (json.dumps(spec, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        read(raw)
    source = (path.parent / spec["source_blend"]).resolve(strict=True)
    if source.parent != path.parent or not source.is_file():
        raise ValueError("Keep the source Blend beside the guide JSON")
    loaded = bpy.ops.wm.open_mainfile(filepath=str(source), use_scripts=False, load_ui=False)
    if 'FINISHED' not in loaded:
        raise RuntimeError(f"Failed to open {source}")
    objects, report = assemble(spec)
    output = Path(tempfile.mkdtemp(prefix="groom-", dir=destination))
    with source.open("rb") as stream:
        report["source_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    if grooming is not None:
        (output / "guide-source.json").write_bytes(original)
        (output / "grooming.json").write_bytes(groom)
        report["groom_sha256"] = hashlib.sha256(groom).hexdigest()
    report["guides_sha256"] = hashlib.sha256(raw).hexdigest()
    (output / "construction.json").write_bytes(raw)
    (output / "construction-checks.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    contacts = [k for k, v in report["guides"].items() if v["surface_contacts"] or v["self_contact"]]
    if contacts:
        raise ValueError(f"Rest contact on {contacts}. Inspect {output}")
    if finish:
        finish(objects, spec)
    bpy.data.texts.new("Construction.json").write(raw.decode("utf-8"))
    file = output / "Rest.blend"
    if 'FINISHED' not in bpy.ops.wm.save_as_mainfile(filepath=str(file), compress=True, check_existing=False):
        raise RuntimeError(f"Could not save {file}")
    print(f"Construction result {file}", flush=True)
    return output


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recipe", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--grooming", type=Path, help="Optional root, split and comb JSON")
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    build(args.recipe, args.destination, grooming=args.grooming)
