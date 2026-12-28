# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.0.0 Stream 1 live Blender 5.3 E2E suite:
1. glTF asset_import welds morph targets & suppresses bone-shape icosphere (incl. merge_objects=True).
2. PMX vertex welding eliminates expression seam cracks while preserving hard edges, UVs & morph deltas,
   and asset_import supports sandboxed PMX import with confinement refusal on escaping textures.
3. Side-by-side two-version .gltf import (with unpacked live image open, name_prefix, offset,
   angelo_source_id, angelo_version_label) + visual_3d_diff version matching & heatmap painting.

Run headless with:
``--background --factory-startup --disable-autoexec --python-exit-code 1``
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
import tempfile
from collections import defaultdict
from pathlib import Path

import bpy
from mathutils import Vector

assert bpy.app.background and "--factory-startup" in sys.argv
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    native_programs,
    pmx_import,
    v300_path_guard,
    visual_3d_diff,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
import pmx_fixtures  # noqa: E402
from program_qa_helpers import commit_fixture_job, no_stages  # noqa: E402
from test_native_pmx_format import BONE, TEXTURE, VERTEX, Writer  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v400-import-ver-qa"))
OUT.mkdir(parents=True, exist_ok=True)
checks, details = {}, {}


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        details[name] = detail


def _reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _run_program(args, *, force_hydrate=False, expect_fail=False):
    win = bpy.context.window_manager.windows[0]
    job = native_programs.begin(win, "angelo_scene_program", args)
    last = None
    for _ in range(256):
        last = job.poll()
        if last.get("ready_to_commit") or last.get("final") or last.get("status") in ("preview", "failed", "refused"):
            break
    if not last.get("ready_to_commit"):
        if expect_fail:
            return last
        raise RuntimeError(f"Program failed before commit: {last}")
    if force_hydrate:
        assert isinstance(job.stage, native_programs.SuspendedStage)
        assert no_stages()
    committed = commit_fixture_job(job)
    if expect_fail:
        assert not committed.get("success"), f"Expected failure, got {committed}"
        return committed
    if not committed.get("success"):
        raise RuntimeError(f"Commit failed: {committed}")
    assert no_stages()
    return committed


def _max_seam_angle_deg(obj, sk_val):
    if obj.data.shape_keys and len(obj.data.shape_keys.key_blocks) > 1:
        for kb in obj.data.shape_keys.key_blocks[1:]:
            kb.value = sk_val
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    em = obj.evaluated_get(dg).to_mesh()
    at = defaultdict(list)
    for li, lp in enumerate(em.loops):
        co = obj.data.vertices[lp.vertex_index].co
        at[(round(co.x, 4), round(co.y, 4), round(co.z, 4))].append(Vector(em.corner_normals[li].vector))
    worst = max((math.degrees(ns[0].angle(n, 0.0)) for ns in at.values() for n in ns[1:]), default=0.0)
    obj.evaluated_get(dg).to_mesh_clear()
    return round(worst, 3)


def _write_seamed_pmx(path, texture_ref=""):
    """Write a PMX with a curved UV-seamed strip (split seam vertices) + vertex morph lifting the seam."""
    # MMD Y-up coordinates (mapped to Blender X, Z, Y * scale): curved along X, seam along X=0
    verts = [
        ((-1.0, 0.0, 0.0), (-0.3, 0.95, 0.0), (0.0, 0.0)),
        ((0.0, 0.2, 0.0), (0.0, 1.0, 0.0), (0.4, 0.0)),
        ((-1.0, 0.0, 1.0), (-0.3, 0.95, 0.0), (0.0, 1.0)),
        ((0.0, 0.2, 1.0), (0.0, 1.0, 0.0), (0.4, 1.0)),
        # Duplicate seam vertices (4, 5) with different UVs on the right half
        ((0.0, 0.2, 0.0), (0.0, 1.0, 0.0), (0.6, 0.0)),
        ((0.0, 0.2, 1.0), (0.0, 1.0, 0.0), (0.6, 1.0)),
        ((1.0, 0.0, 0.0), (0.3, 0.95, 0.0), (1.0, 0.0)),
        ((1.0, 0.0, 1.0), (0.3, 0.95, 0.0), (1.0, 1.0)),
    ]
    faces = [(0, 3, 1), (0, 2, 3), (4, 5, 7), (4, 7, 6)]
    w = Writer(encoding=1, sizes=(2, 1, 1, 2, 1, 1), uvs=0, version=2.0)
    w.header()
    w.raw("i", len(verts))
    for pos, nrm, uv in verts:
        w.raw("8f", *pos, *nrm, *uv)
        w.raw("B", 0); w.index(BONE, 0); w.raw("f", 1.0)
    w.raw("i", len(faces) * 3)
    for a, b, c in faces:
        w.index(VERTEX, a); w.index(VERTEX, b); w.index(VERTEX, c)
    tex_list = [texture_ref] if texture_ref else []
    w.raw("i", len(tex_list))
    for t in tex_list:
        w.text(t)
    w.raw("i", 1)
    w.text("Face"); w.text("Face")
    w.raw("4f", 1.0, 0.9, 0.85, 1.0); w.raw("3f", 0.0, 0.0, 0.0); w.raw("f", 5.0); w.raw("3f", 0.4, 0.4, 0.4)
    w.raw("B", 0x01); w.raw("4f", 0.0, 0.0, 0.0, 1.0); w.raw("f", 1.0)
    w.index(TEXTURE, 0 if tex_list else -1); w.index(TEXTURE, -1); w.raw("B", 0); w.raw("B", 1); w.raw("B", 0)
    w.text(""); w.raw("i", len(faces) * 3)
    w.raw("i", 1)
    w.text("Head"); w.text("Head"); w.raw("3f", 0.0, 0.0, 0.0); w.index(BONE, -1); w.raw("i", 0)
    w.raw("H", 0x0002 | 0x0008 | 0x0010); w.raw("3f", 0.0, 1.0, 0.0)
    w.raw("i", 1)
    w.text("smile"); w.text("smile"); w.raw("BB", 3, 1); w.raw("i", 4)
    for vi in (1, 3, 4, 5):
        w.index(VERTEX, vi); w.raw("3f", 0.0, 0.8, 0.0)
    w.raw("i", 0); w.raw("i", 0); w.raw("i", 0)
    path.write_bytes(bytes(w.out))
    return path


def _write_two_sided_skirt_pmx(path):
    """Write a PMX containing two coincident two-sided opposite-winding skirt quads:
    - Quad A: opposing front (+Z) & back (-Z) normals with a UV seam down X=0 on both sides.
    - Quad B: identical normals on front & back (tests face-set conflict safety live in Blender).
    """
    fn, bn = (0.0, 0.0, 1.0), (0.0, 0.0, -1.0)
    verts = [
        # Quad A front (0..7, seam at x=0: 1/4 and 3/5)
        ((-1.0, 0.0, 0.0), fn, (0.0, 0.0)), ((0.0, 0.0, 0.0), fn, (0.4, 0.0)),
        ((-1.0, 1.0, 0.0), fn, (0.0, 1.0)), ((0.0, 1.0, 0.0), fn, (0.4, 1.0)),
        ((0.0, 0.0, 0.0), fn, (0.6, 0.0)), ((0.0, 1.0, 0.0), fn, (0.6, 1.0)),
        ((1.0, 0.0, 0.0), fn, (1.0, 0.0)), ((1.0, 1.0, 0.0), fn, (1.0, 1.0)),
        # Quad A back (8..15, opposite winding & opposing normal, seam at x=0: 9/12 and 11/13)
        ((-1.0, 0.0, 0.0), bn, (0.0, 0.0)), ((0.0, 0.0, 0.0), bn, (0.4, 0.0)),
        ((-1.0, 1.0, 0.0), bn, (0.0, 1.0)), ((0.0, 1.0, 0.0), bn, (0.4, 1.0)),
        ((0.0, 0.0, 0.0), bn, (0.6, 0.0)), ((0.0, 1.0, 0.0), bn, (0.6, 1.0)),
        ((1.0, 0.0, 0.0), bn, (1.0, 0.0)), ((1.0, 1.0, 0.0), bn, (1.0, 1.0)),
        # Quad B front & back at X in [2..3], BOTH with +Z normal (unflipped back-face normals!)
        ((2.0, 0.0, 0.0), fn, (0.0, 0.0)), ((3.0, 0.0, 0.0), fn, (1.0, 0.0)),
        ((3.0, 1.0, 0.0), fn, (1.0, 1.0)), ((2.0, 1.0, 0.0), fn, (0.0, 1.0)),
        ((2.0, 0.0, 0.0), fn, (0.0, 0.0)), ((3.0, 0.0, 0.0), fn, (1.0, 0.0)),
        ((3.0, 1.0, 0.0), fn, (1.0, 1.0)), ((2.0, 1.0, 0.0), fn, (0.0, 1.0)),
    ]
    faces = [
        (0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5),
        (8, 11, 9), (8, 10, 11), (12, 15, 14), (12, 13, 15),
        (16, 17, 18), (16, 18, 19), (20, 22, 21), (20, 23, 22),
    ]
    w = Writer(encoding=1, sizes=(2, 1, 1, 2, 1, 1), uvs=0, version=2.0)
    w.header()
    w.raw("i", len(verts))
    for pos, nrm, uv in verts:
        w.raw("8f", *pos, *nrm, *uv)
        w.raw("B", 0); w.index(BONE, 0); w.raw("f", 1.0)
    w.raw("i", len(faces) * 3)
    for a, b, c in faces:
        w.index(VERTEX, a); w.index(VERTEX, b); w.index(VERTEX, c)
    w.raw("i", 0)
    w.raw("i", 1)
    w.text("Skirt"); w.text("Skirt")
    w.raw("4f", 0.9, 0.9, 1.0, 1.0); w.raw("3f", 0.0, 0.0, 0.0); w.raw("f", 5.0); w.raw("3f", 0.4, 0.4, 0.4)
    w.raw("B", 0x01); w.raw("4f", 0.0, 0.0, 0.0, 1.0); w.raw("f", 1.0)
    w.index(TEXTURE, -1); w.index(TEXTURE, -1); w.raw("B", 0); w.raw("B", 1); w.raw("B", 0)
    w.text(""); w.raw("i", len(faces) * 3)
    w.raw("i", 1)
    w.text("Root"); w.text("Root"); w.raw("3f", 0.0, 0.0, 0.0); w.index(BONE, -1); w.raw("i", 0)
    w.raw("H", 0x0002 | 0x0008 | 0x0010); w.raw("3f", 0.0, 1.0, 0.0)
    w.raw("i", 0); w.raw("i", 0); w.raw("i", 0); w.raw("i", 0)
    path.write_bytes(bytes(w.out))
    return path


def _write_degenerate_lead_pmx(path):
    """Write a PMX with a degenerate leading face (material 0) followed by a valid face (material 1)
    with distinct custom per-corner normals to verify post-validate custom normal alignment."""
    verts = [
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0)),
        ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0)),
        ((0.0, 1.0, 0.0), (0.0, 1.0, 0.0), (0.0, 1.0)),
    ]
    faces = [(0, 0, 1), (0, 1, 2)]  # Face 0 degenerate, Face 1 valid -> Blender corners (0, 2, 1)
    w = Writer(encoding=1, sizes=(2, 1, 1, 2, 1, 1), uvs=0, version=2.0)
    w.header()
    w.raw("i", len(verts))
    for pos, nrm, uv in verts:
        w.raw("8f", *pos, *nrm, *uv)
        w.raw("B", 0); w.index(BONE, 0); w.raw("f", 1.0)
    w.raw("i", len(faces) * 3)
    for a, b, c in faces:
        w.index(VERTEX, a); w.index(VERTEX, b); w.index(VERTEX, c)
    w.raw("i", 0)
    w.raw("i", 2)
    for mname in ("DegMat", "GoodMat"):
        w.text(mname); w.text(mname)
        w.raw("4f", 1.0, 1.0, 1.0, 1.0); w.raw("3f", 0.0, 0.0, 0.0); w.raw("f", 5.0); w.raw("3f", 0.4, 0.4, 0.4)
        w.raw("B", 0x01); w.raw("4f", 0.0, 0.0, 0.0, 1.0); w.raw("f", 1.0)
        w.index(TEXTURE, -1); w.index(TEXTURE, -1); w.raw("B", 0); w.raw("B", 1); w.raw("B", 0)
        w.text(""); w.raw("i", 3)
    w.raw("i", 1)
    w.text("Root"); w.text("Root"); w.raw("3f", 0.0, 0.0, 0.0); w.index(BONE, -1); w.raw("i", 0)
    w.raw("H", 0x0002 | 0x0008 | 0x0010); w.raw("3f", 0.0, 1.0, 0.0)
    w.raw("i", 0); w.raw("i", 0); w.raw("i", 0); w.raw("i", 0)
    path.write_bytes(bytes(w.out))
    return path


def main():
    with tempfile.TemporaryDirectory(prefix="angelo_v400_e2e_") as td:
        job_dir = Path(td).resolve()

        # 1. Rigged UV-seamed morph GLB via asset_import: welded normals + no bone-shape icosphere!
        _reset()
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=0.5)
        sph = bpy.context.active_object
        sph.name = "HeroHead"
        bpy.ops.object.shade_smooth()
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(40))
        bpy.ops.object.mode_set(mode="OBJECT")
        sph.shape_key_add(name="Basis")
        sk = sph.shape_key_add(name="Smile")
        for i, v in enumerate(sph.data.vertices):
            p = Vector(v.co)
            sk.data[i].co = p + p.normalized() * 0.25 * math.sin(3.0 * p.x)
        arm_d = bpy.data.armatures.new("HeroRig")
        arm_o = bpy.data.objects.new("HeroRig", arm_d)
        bpy.context.scene.collection.objects.link(arm_o)
        bpy.context.view_layer.objects.active = arm_o
        bpy.ops.object.mode_set(mode="EDIT")
        b = arm_d.edit_bones.new("Root")
        b.head, b.tail = (0, 0, 0), (0, 0, 0.5)
        bpy.ops.object.mode_set(mode="OBJECT")
        sph.parent = arm_o
        vg = sph.vertex_groups.new(name="Root")
        vg.add(list(range(len(sph.data.vertices))), 1.0, "REPLACE")
        mod = sph.modifiers.new("Armature", "ARMATURE")
        mod.object = arm_o

        rig_glb = job_dir / "rigged_morph.glb"
        bpy.ops.export_scene.gltf(filepath=str(rig_glb), export_format="GLB", export_morph_normal=True)

        with v300_path_guard.server_confinement(job_dir, allowed_input_roots=(job_dir,)):
            _reset()
            _run_program({
                "mode": "APPLY", "read_set": [], "write_set": [],
                "operations": [{"kind": "asset_import", "target": None, "parameters": {"path": str(rig_glb)}}],
            }, force_hydrate=True)
            imported_meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
            has_icosphere = any("icosphere" in o.name.lower() or "glTF_not_exported" in o.name for o in bpy.data.objects)
            head = next((o for o in imported_meshes if "HeroHead" in o.name), None)
            head_vcount = len(head.data.vertices) if head else -1
            moved_seam = _max_seam_angle_deg(head, 1.0) if head else 999.0
            check("gltf_asset_import_no_bone_icosphere", not has_icosphere and len(imported_meshes) == 1,
                  {"meshes": [o.name for o in imported_meshes], "all_objs": [o.name for o in bpy.data.objects]})
            check("gltf_asset_import_welds_morph_seams", head is not None and moved_seam < 1.0, moved_seam)

            # Also verify merge_objects=True on rigged GLB never merges a stray bone-shape icosphere
            _reset()
            _run_program({
                "mode": "APPLY", "read_set": [], "write_set": [],
                "operations": [{"kind": "asset_import", "target": None, "parameters": {"path": str(rig_glb), "merge_objects": True}}],
            }, force_hydrate=True)
            merged_meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
            check("gltf_asset_import_merge_objects_no_bone_icosphere",
                  len(merged_meshes) == 1 and len(merged_meshes[0].data.vertices) == head_vcount,
                  {"merged_meshes": [(o.name, len(o.data.vertices)) for o in merged_meshes]})

            # 2. PMX welding (unwelded cracks vs welded 0 deg, UVs & hard edges preserved) + sandboxed asset_import PMX
            _reset()
            tex_dir = job_dir / "tex"
            pmx_fixtures.png(tex_dir / "Skin.png")
            seamed_pmx = _write_seamed_pmx(job_dir / "seamed_face.pmx", texture_ref="tex\\skin.png")
            info_raw = pmx_import.import_file(bpy.context, str(seamed_pmx), weld_vertices=False)
            raw_obj = bpy.data.objects[info_raw["mesh"]]
            raw_uvs = sorted((round(l.uv.x, 4), round(l.uv.y, 4)) for l in raw_obj.data.uv_layers.active.data)
            raw_crack = _max_seam_angle_deg(raw_obj, 1.0)

            _reset()
            info_weld = pmx_import.import_file(bpy.context, str(seamed_pmx), weld_vertices=True)
            weld_obj = bpy.data.objects[info_weld["mesh"]]
            weld_uvs = sorted((round(l.uv.x, 4), round(l.uv.y, 4)) for l in weld_obj.data.uv_layers.active.data)
            weld_crack = _max_seam_angle_deg(weld_obj, 1.0)
            check("pmx_weld_fixes_expression_seam_crack",
                  raw_crack > 10.0 and weld_crack < 0.5 and info_weld["vertices"] < info_raw["vertices"]
                  and weld_uvs == raw_uvs,
                  {"raw_crack": raw_crack, "weld_crack": weld_crack,
                   "raw_verts": info_raw["vertices"], "weld_verts": info_weld["vertices"],
                   "uvs_preserved": weld_uvs == raw_uvs})

            # Two-sided opposite-winding PMX skirt: ALL front & back faces survive weld_vertices=True!
            _reset()
            skirt_pmx = _write_two_sided_skirt_pmx(job_dir / "two_sided_skirt.pmx")
            info_skirt = pmx_import.import_file(bpy.context, str(skirt_pmx), weld_vertices=True)
            skirt_obj = bpy.data.objects[info_skirt["mesh"]]
            skirt_poly_normals = [tuple(round(c, 2) for c in p.normal) for p in skirt_obj.data.polygons]
            has_pos_y = any(n[1] > 0.9 for n in skirt_poly_normals)
            has_neg_y = any(n[1] < -0.9 for n in skirt_poly_normals)
            check("pmx_weld_preserves_two_sided_opposite_winding_faces",
                  info_skirt["faces"] == 12
                  and len(skirt_obj.data.polygons) == 12
                  and info_skirt["not_carried"].get("invalid_faces_cleaned", 0) == 0
                  and info_skirt["welded_vertices_removed"] >= 4
                  and has_pos_y and has_neg_y,
                  {"faces": info_skirt["faces"], "verts": info_skirt["vertices"],
                   "welded_removed": info_skirt["welded_vertices_removed"],
                   "not_carried": info_skirt["not_carried"],
                   "poly_normals": skirt_poly_normals})

            # Degenerate leading face dropped BEFORE custom normals -> surviving face keeps exact normals & material
            _reset()
            deg_pmx = _write_degenerate_lead_pmx(job_dir / "deg_lead.pmx")
            info_deg = pmx_import.import_file(bpy.context, str(deg_pmx), weld_vertices=True)
            deg_obj = bpy.data.objects[info_deg["mesh"]]
            got_cn = [tuple(round(c, 3) for c in n.vector) for n in deg_obj.data.corner_normals]
            # MMD (x,y,z) -> Blender (x,z,y); face (0,1,2) -> Blender corners (0,2,1):
            # v0 normal (1,0,0)->(1,0,0), v2 normal (0,1,0)->(0,0,1), v1 normal (0,0,1)->(0,1,0)
            expected_cn = [(1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)]
            cn_ok = len(got_cn) == 3 and all(
                sum((a - b) ** 2 for a, b in zip(g, e)) < 1e-4 for g, e in zip(got_cn, expected_cn)
            )
            check("pmx_import_custom_normals_aligned_after_validate",
                  len(deg_obj.data.polygons) == 1
                  and deg_obj.data.polygons[0].material_index == 1
                  and info_deg["not_carried"].get("invalid_faces_cleaned") == 1
                  and cn_ok,
                  {"polys": len(deg_obj.data.polygons), "got_cn": got_cn, "expected_cn": expected_cn,
                   "mat_idx": deg_obj.data.polygons[0].material_index if deg_obj.data.polygons else None,
                   "not_carried": info_deg["not_carried"]})

            # Asset import PMX with name_prefix & offset
            _reset()
            _run_program({
                "mode": "APPLY", "read_set": [], "write_set": [],
                "operations": [{"kind": "asset_import", "target": None, "parameters": {
                    "path": str(seamed_pmx), "name_prefix": "mmd_", "offset": [1.25, 0.0, 0.0],
                }}],
            }, force_hydrate=True)
            mmd_arm = bpy.context.scene.objects.get("mmd_seamed_face Armature")
            mmd_mesh = bpy.context.scene.objects.get("mmd_seamed_face")
            check("asset_import_pmx_prefixed_offset_and_source_id",
                  mmd_arm is not None and mmd_mesh is not None
                  and abs(mmd_arm.location.x - 1.25) < 1e-4
                  and mmd_mesh.get("angelo_version_label") == "mmd"
                  and bool(mmd_mesh.get("angelo_source_id")),
                  {"objs": [o.name for o in bpy.context.scene.objects]})

            # Malicious escaping PMX texture refused with READ_ONLY
            evil_pmx = _write_seamed_pmx(job_dir / "evil.pmx", texture_ref="../outside_secret.png")
            refused_pmx = False
            try:
                res_evil = _run_program({
                    "mode": "APPLY", "read_set": [], "write_set": [],
                    "operations": [{"kind": "asset_import", "target": None, "parameters": {"path": str(evil_pmx)}}],
                }, expect_fail=True)
                refused_pmx = (res_evil.get("error_code") or res_evil.get("refusal_code")) == "READ_ONLY"
            except RefusalError as exc:
                refused_pmx = exc.code == "READ_ONLY"
            check("asset_import_pmx_blocks_escaping_texture", refused_pmx)

            # 3. Side-by-side .gltf import with unpacked live image open + visual_3d_diff version matching
            _reset()
            ext_tex = pmx_fixtures.png(job_dir / "char_albedo.png")
            bpy.ops.mesh.primitive_cube_add(size=1.0)
            cube = bpy.context.active_object
            cube.name = "Body"
            mat = bpy.data.materials.new("CharMat")
            if mat.node_tree is None:
                mat.use_nodes = True
            nt = mat.node_tree
            bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
            tnode = nt.nodes.new("ShaderNodeTexImage")
            tnode.image = bpy.data.images.load(str(ext_tex), check_existing=False)
            nt.links.new(tnode.outputs["Color"], bsdf.inputs["Base Color"])
            cube.data.materials.append(mat)
            sep_gltf = job_dir / "char_sep.gltf"
            bpy.ops.export_scene.gltf(filepath=str(sep_gltf), export_format="GLTF_SEPARATE", export_keep_originals=True)

            # Start clean scene with the external texture ALREADY open as an UNPACKED live image!
            _reset()
            live_img = bpy.data.images.load(str(ext_tex), check_existing=False)
            assert live_img.packed_file is None
            _run_program({
                "mode": "APPLY", "read_set": [], "write_set": [],
                "operations": [
                    {"kind": "asset_import", "target": None, "parameters": {
                        "path": str(sep_gltf), "name_prefix": "v1_", "offset": [0.0, 0.0, 0.0],
                    }},
                    {"kind": "asset_import", "target": None, "parameters": {
                        "path": str(sep_gltf), "name_prefix": "v2_", "offset": [3.0, 0.0, 0.0],
                    }},
                ],
            }, force_hydrate=True)
            v1_body = bpy.context.scene.objects.get("v1_Body")
            v2_body = bpy.context.scene.objects.get("v2_Body")
            v1_img = next((n.image for m in v1_body.data.materials if m and m.node_tree for n in m.node_tree.nodes if n.type == "TEX_IMAGE"), None) if v1_body else None
            v2_img = next((n.image for m in v2_body.data.materials if m and m.node_tree for n in m.node_tree.nodes if n.type == "TEX_IMAGE"), None) if v2_body else None
            check("side_by_side_gltf_unpacked_live_image_coexists",
                  v1_body is not None and v2_body is not None
                  and abs(v1_body.location.x - 0.0) < 1e-4 and abs(v2_body.location.x - 3.0) < 1e-4
                  and live_img.packed_file is None
                  and v1_img is not None and v1_img != live_img and v1_img.packed_file is not None
                  and v2_img is not None and v2_img != live_img and v2_img.packed_file is not None
                  and v1_body.get("angelo_source_id") == v2_body.get("angelo_source_id")
                  and v1_body.get("angelo_version_label") == "v1"
                  and v2_body.get("angelo_version_label") == "v2",
                  {"objs": [o.name for o in bpy.context.scene.objects],
                   "live_packed": live_img.packed_file is not None,
                   "v1_src": v1_body.get("angelo_source_id") if v1_body else None,
                   "v2_src": v2_body.get("angelo_source_id") if v2_body else None})

            # Edit 1 vertex on v2_Body and verify visual_3d_diff matches v1_Body <-> v2_Body + paints heatmap!
            v2_body.data.vertices[0].co.z += 0.15
            v2_body.data.update()
            bpy.context.view_layer.update()
            summary, disps = visual_3d_diff.diff_scene_versions(
                bpy.context.scene, ref_prefix="v1_", target_prefix="v2_", align_translation=True,
            )
            painted = visual_3d_diff.apply_diff_heatmap_to_mesh(v2_body, disps.get("v2_Body", ()))
            check("visual_3d_diff_side_by_side_match_and_heatmap",
                  summary["has_changes"]
                  and summary["added_objects"] == [] and summary["removed_objects"] == []
                  and len(summary["geometry"]) == 1
                  and summary["geometry"][0]["object"] == "v2_Body"
                  and summary["geometry"][0]["reference_object"] == "v1_Body"
                  and summary["geometry"][0]["match_by"] == "angelo_source_id"
                  and summary["geometry"][0]["vertices"]["moved"] == 1
                  and abs(summary["geometry"][0]["vertices"]["max_disp_m"] - 0.15) < 1e-3
                  and painted,
                  summary)

    report = {"success": all(checks.values()), "checks": checks, "details": details}
    (OUT / "v400-import-versioning.json").write_text(json.dumps(report, indent=2))
    print("ANGELO_V400_IMPORT_VERSIONING", json.dumps(report), flush=True)
    if not report["success"]:
        raise SystemExit(1)


main()
