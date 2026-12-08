# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender regression suite for Q3-4: staging reference preservation & commit remapping across ID kinds.

Covers:
1. Original repro + 1afdff13040c + addendum: cross-mesh KEY drivers survive ``shape_key_cleanup`` (both default
   ``remove_broken_drivers=True`` and ``False``) AND non-cleanup ``shape_key_batch`` with exact live ``Key`` identity,
   evaluated value 0.5, Undo/Redo parity, and direct resident commit safety.
2. Held-out 1: third-mesh KEY drivers, chained ``Leaf.Key -> Mid.Key -> Base.Key``, multi-variable mixed drivers,
   Curve & Lattice KEY drivers, plus ``Body`` in ``read_set`` and dual ``Body + Cloth`` in ``write_set``.
3. Held-out 2: non-Key ID targets (MATERIAL, TEXTURE, MESH/CURVE/LATTICE with shape keys, NODETREE, WORLD, ARMATURE,
   CACHEFILE) preserve exact live pointers and live owners' shape keys with zero leaks; direct LIBRARY target is
   cleanly refused (UNSUPPORTED), never silently nulled.
4. Held-out 3: genuinely broken drivers (live ``id is None``, bad ``data_path`` on valid out-of-set ``Key``, missing
   destination block) are removed when ``remove_broken_drivers=True`` and preserved when ``False``.
5. Held-out 4: commit teardown, suspend/resume cancel/discard, and commit-failure rollback all leave zero leaked
   temporary reference datablocks across ``bpy.data``.

Run with: ``--background --factory-startup --enable-event-simulate --disable-autoexec --python-exit-code 1``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import contextlib
import json
import tempfile
import time
import traceback
from pathlib import Path
from unittest.mock import patch

import bpy

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-stage-key-references-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path[:0] = [str(ROOT / "scripts/addons_core"), str(Path(__file__).resolve().parent)]

from angelo_agent import (  # noqa: E402
    agent_workspace_ui,
    native_programs as native,
    program_undo,
    scene_queries as queries,
)
from program_production_helpers import production_call, production_controller  # noqa: E402

REPORT = {"checks": {}, "cases": {}, "paid_requests": 0, "binary_path": bpy.app.binary_path,
          "version": bpy.app.version_string}


def check(name, value, **details):
    REPORT["checks"][name] = bool(value)
    if details:
        REPORT["cases"][name] = details
    assert value, (name, details)


def window():
    return bpy.context.window_manager.windows[0]


def entry(obj):
    return {"handle": queries.object_handle(obj), "revision": queries.object_revision(window(), obj)}


def run_prod(controller, label, operations, *, reads=(), writes=()):
    result = production_call(controller, window(), label, "angelo_scene_program", {
        "mode": "APPLY",
        "read_set": [entry(o) for o in reads],
        "write_set": [entry(o) for o in writes],
        "operations": operations,
        "expected_checks": [],
    })
    REPORT["cases"][label] = {k: result.get(k) for k in ("ok", "status", "error", "error_code", "undo_published",
                                                         "cleanup_error")}
    return result


def run_file_backed(controller, label, operations, *, inspect_hydrated, reads=(), writes=()):
    """Force file-backed suspension (yielding between phases), inspect hydrated stage pre-commit, then accept."""
    from angelo_agent import program_storage as storage
    observed = []
    orig_resume = native.BlenderProgramBackend.resume_stage

    def _spy_resume(self, stage):
        was_file_bundle = (isinstance(stage, storage.SuspendedStage)
                           and stage.native_owner is None and bool(stage.bundle))
        hydrated = orig_resume(self, stage)
        if was_file_bundle:
            observed.append(inspect_hydrated(hydrated))
        return hydrated

    with patch.object(native.BlenderProgramBackend, "fuse_phases", False), \
         patch.object(native.BlenderProgramBackend, "memory_staging", False), \
         patch.object(native.BlenderProgramBackend, "resume_stage", _spy_resume):
        result = run_prod(controller, label, operations, reads=reads, writes=writes)
    return result, observed


def leaked_stage_names():
    found = []
    for attr in dir(bpy.data):
        col = getattr(bpy.data, attr, None)
        if isinstance(col, bpy.types.bpy_prop_collection):
            with contextlib.suppress(Exception):
                for block in col:
                    if isinstance(block, bpy.types.ID) and "__angelo_" in block.name:
                        found.append((attr, block.name))
    return found


def block_counts():
    counts = {}
    for attr in dir(bpy.data):
        if attr in ("libraries", "all_ids", "orphans_purge"):
            continue
        col = getattr(bpy.data, attr, None)
        if isinstance(col, bpy.types.bpy_prop_collection):
            with contextlib.suppress(Exception):
                counts[attr] = len(col)
    return counts


def assert_no_leaks(label, baseline_counts):
    leaked = leaked_stage_names()
    after = block_counts()
    grown = {k: (baseline_counts.get(k, 0), after.get(k, 0))
             for k in set(baseline_counts) | set(after) if after.get(k, 0) > baseline_counts.get(k, 0)}
    check(label + "_no_leaks", not leaked and not grown, leaked=leaked, grown=grown)


def add_mesh(name, x, keys):
    mesh = bpy.data.meshes.new(name + "_Mesh")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    obj = bpy.data.objects.new(name, mesh)
    obj.location.x = x
    bpy.context.scene.collection.objects.link(obj)
    for kname, dz, val in keys:
        kb = obj.shape_key_add(name=kname, from_mix=False)
        if dz:
            for pt in kb.data:
                pt.co.z += dz
        kb.value = val
    return obj


def add_curve(name, x):
    cu = bpy.data.curves.new(name + "_Curve", type="CURVE")
    sp = cu.splines.new("POLY")
    sp.points.add(1)
    sp.points[1].co = (1, 0, 0, 1)
    obj = bpy.data.objects.new(name, cu)
    obj.location.x = x
    bpy.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis", from_mix=False)
    kb = obj.shape_key_add(name="bend", from_mix=False)
    kb.data[1].co.z = 1.0
    kb.value = 0.75
    return obj


def add_lattice(name, x):
    lt = bpy.data.lattices.new(name + "_Lattice")
    obj = bpy.data.objects.new(name, lt)
    obj.location.x = x
    bpy.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis", from_mix=False)
    kb = obj.shape_key_add(name="stretch", from_mix=False)
    kb.data[0].co.z = 1.0
    kb.value = 0.25
    return obj


def add_driver(dst_key, kb_name, targets, *, driver_type="SUM"):
    fc = dst_key.driver_add('key_blocks["%s"].value' % kb_name)
    fc.driver.type = driver_type
    for idx, (id_type, src_id, data_path) in enumerate(targets):
        v = fc.driver.variables.new()
        v.name = "v%d" % idx
        v.type = "SINGLE_PROP"
        v.targets[0].id_type = id_type
        v.targets[0].id = src_id
        v.targets[0].data_path = data_path
    return fc


def eval_key_val(obj, kb_name):
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    return float(obj.evaluated_get(deps).data.shape_keys.key_blocks[kb_name].value)


def get_driver_targets(obj, kb_name):
    anim = obj.data.shape_keys.animation_data
    if anim is None:
        return None
    fc = anim.drivers.find('key_blocks["%s"].value' % kb_name)
    if fc is None:
        return None
    return [(v.targets[0].id_type, v.targets[0].id, v.targets[0].data_path) for v in fc.driver.variables]


def build_fixture():
    # External library blend for the LIBRARY refusal check AND linked Key driver regression.
    lib_blend = OUT / "external_lib.blend"
    lib_mesh = bpy.data.meshes.new("ExternalLibMesh")
    lib_mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    lib_body = bpy.data.objects.new("LinkedBody", lib_mesh)
    bpy.context.scene.collection.objects.link(lib_body)
    lib_body.shape_key_add(name="Basis", from_mix=False)
    lib_smile = lib_body.shape_key_add(name="smile", from_mix=False)
    for pt in lib_smile.data:
        pt.co.z += 0.2
    lib_smile.value = 0.5
    bpy.ops.wm.save_as_mainfile(filepath=str(lib_blend), copy=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)

    # Case 1 & 2 meshes (repro + 1afdff13040c + addendum)
    body = add_mesh("Body", 0.0, [("Basis", 0.0, 0.0), ("smile", 0.2, 0.5), ("empty_body", 0.0, 0.0)])
    cloth = add_mesh("Cloth", 3.0, [
        ("Basis", 0.0, 0.0), ("zeta", 0.3, 0.0), ("alpha", 0.3, 0.0), ("empty", 0.0, 0.0),
        ("brow", 0.15, 0.2), ("blink", 0.12, 0.0),
    ])
    add_driver(cloth.data.shape_keys, "blink", [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')],
               driver_type="AVERAGE")

    cloth_keep = add_mesh("ClothKeep", 6.0, [
        ("Basis", 0.0, 0.0), ("blink", 0.12, 0.0), ("empty", 0.0, 0.0),
    ])
    add_driver(cloth_keep.data.shape_keys, "blink", [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')],
               driver_type="AVERAGE")

    # Case 3 meshes: third mesh, chained Base -> Mid -> Leaf, multi-variable, Curve & Lattice Keys
    base = add_mesh("Base", 9.0, [("Basis", 0.0, 0.0), ("drive", 0.2, 0.6)])
    mid = add_mesh("Mid", 12.0, [("Basis", 0.0, 0.0), ("mid_k", 0.2, 0.0)])
    add_driver(mid.data.shape_keys, "mid_k", [("KEY", base.data.shape_keys, 'key_blocks["drive"].value')])
    third = add_mesh("Third", 15.0, [("Basis", 0.0, 0.0), ("val", 0.2, 0.4)])
    inset_obj = add_mesh("InSetObj", 18.0, [("Basis", 0.0, 0.0)])
    inset_obj.location.z = 0.25
    mat_out = bpy.data.materials.new("MatOut")
    mat_out.metallic = 0.15
    mat_out.use_fake_user = True
    curve_src = add_curve("CurveSrc", 21.0)
    lat_src = add_lattice("LatSrc", 24.0)

    leaf = add_mesh("Leaf", 27.0, [
        ("Basis", 0.0, 0.0), ("leaf_k", 0.1, 0.0), ("third_k", 0.1, 0.0), ("multi_k", 0.1, 0.0),
        ("curve_k", 0.1, 0.0), ("lat_k", 0.1, 0.0), ("empty_leaf", 0.0, 0.0),
    ])
    add_driver(leaf.data.shape_keys, "leaf_k", [("KEY", mid.data.shape_keys, 'key_blocks["mid_k"].value')])
    add_driver(leaf.data.shape_keys, "third_k", [("KEY", third.data.shape_keys, 'key_blocks["val"].value')])
    add_driver(leaf.data.shape_keys, "multi_k", [
        ("KEY", base.data.shape_keys, 'key_blocks["drive"].value'),
        ("KEY", third.data.shape_keys, 'key_blocks["val"].value'),
        ("OBJECT", inset_obj, "location[2]"),
        ("MATERIAL", mat_out, "metallic"),
    ], driver_type="SUM")
    add_driver(leaf.data.shape_keys, "curve_k", [("KEY", curve_src.data.shape_keys, 'key_blocks["bend"].value')])
    add_driver(leaf.data.shape_keys, "lat_k", [("KEY", lat_src.data.shape_keys, 'key_blocks["stretch"].value')])

    # Case 4: Other ID kinds (MATERIAL, TEXTURE, MESH+Key, CURVE+Key, LATTICE+Key, NODETREE, WORLD, ARMATURE, CACHEFILE)
    tex_out = bpy.data.textures.new("TexOut", type="CLOUDS")
    tex_out.noise_scale = 0.35
    tex_out.use_fake_user = True
    mesh_with_key = add_mesh("MeshWithKey", 30.0, [("Basis", 0.0, 0.0), ("bump", 0.2, 0.3)])
    nt_out = bpy.data.node_groups.new("NodeTreeOut", "ShaderNodeTree")
    nt_out.use_fake_user = True
    world_out = bpy.data.worlds.new("WorldOut")
    world_out.color = (0.4, 0.2, 0.1)
    world_out.use_fake_user = True
    arm_data = bpy.data.armatures.new("ArmOut")
    arm_obj = bpy.data.objects.new("ArmObjOut", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    tmp_cf = OUT / "dummy.abc"
    tmp_cf.write_bytes(b"")
    with contextlib.suppress(Exception):
        bpy.ops.cachefile.open(filepath=str(tmp_cf))
    cf_out = bpy.data.cache_files[0]
    cf_out.scale = 0.6
    cf_out.use_fake_user = True

    multi_kind = add_mesh("MultiKind", 33.0, [
        ("Basis", 0.0, 0.0), ("k_mat", 0.1, 0.0), ("k_tex", 0.1, 0.0), ("k_mesh", 0.1, 0.0),
        ("k_curve", 0.1, 0.0), ("k_lat", 0.1, 0.0), ("k_nt", 0.1, 0.0), ("k_world", 0.1, 0.0),
        ("k_arm", 0.1, 0.0), ("k_cf", 0.1, 0.0), ("empty_mk", 0.0, 0.0),
    ])
    add_driver(multi_kind.data.shape_keys, "k_mat", [("MATERIAL", mat_out, "metallic")])
    add_driver(multi_kind.data.shape_keys, "k_tex", [("TEXTURE", tex_out, "noise_scale")])
    add_driver(multi_kind.data.shape_keys, "k_mesh", [("MESH", mesh_with_key.data, "use_auto_texspace")])
    add_driver(multi_kind.data.shape_keys, "k_curve", [("CURVE", curve_src.data, "resolution_u")])
    add_driver(multi_kind.data.shape_keys, "k_lat", [("LATTICE", lat_src.data, "points_u")])
    add_driver(multi_kind.data.shape_keys, "k_nt", [("NODETREE", nt_out, "use_fake_user")])
    add_driver(multi_kind.data.shape_keys, "k_world", [("WORLD", world_out, "color[0]")])
    add_driver(multi_kind.data.shape_keys, "k_arm", [("ARMATURE", arm_data, "use_mirror_x")])
    add_driver(multi_kind.data.shape_keys, "k_cf", [("CACHEFILE", cf_out, "scale")])

    # Direct LIBRARY driver target (must refuse UNSUPPORTED, never silently null), plus LinkedBody for linked Key test.
    with bpy.data.libraries.load(str(lib_blend), link=True) as (src, dst):
        dst.objects = ["LinkedBody"]
    linked_body = dst.objects[0]
    bpy.context.scene.collection.objects.link(linked_body)
    lib_id = bpy.data.libraries["external_lib.blend"]
    lib_driven = add_mesh("LibDriven", 36.0, [("Basis", 0.0, 0.0), ("k_lib", 0.1, 0.0), ("empty_lib", 0.0, 0.0)])
    add_driver(lib_driven.data.shape_keys, "k_lib", [("LIBRARY", lib_id, "use_fake_user")])

    linked_cloth = add_mesh("LinkedCloth", 37.5, [("Basis", 0.0, 0.0), ("brow", 0.15, 0.2), ("blink", 0.12, 0.0)])
    add_driver(linked_cloth.data.shape_keys, "blink",
               [("KEY", linked_body.data.shape_keys, 'key_blocks["smile"].value')], driver_type="AVERAGE")
    linked_prev_cloth = add_mesh("LinkedPreviewCloth", 38.2,
                                 [("Basis", 0.0, 0.0), ("brow", 0.15, 0.2), ("blink", 0.12, 0.0)])
    add_driver(linked_prev_cloth.data.shape_keys, "blink",
               [("KEY", linked_body.data.shape_keys, 'key_blocks["smile"].value')], driver_type="AVERAGE")

    # Case 5: Genuinely broken drivers alongside a valid cross-mesh KEY driver.
    broken_mesh = add_mesh("BrokenMesh", 39.0, [
        ("Basis", 0.0, 0.0), ("valid_blink", 0.15, 0.0), ("none_id", 0.15, 0.0),
        ("gone_dest", 0.15, 0.0), ("empty_b", 0.0, 0.0),
    ])
    add_driver(broken_mesh.data.shape_keys, "valid_blink", [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')])
    add_driver(broken_mesh.data.shape_keys, "none_id", [("KEY", None, 'key_blocks["smile"].value')])
    fc_gone = add_driver(broken_mesh.data.shape_keys, "gone_dest", [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')])
    fc_gone.data_path = 'key_blocks["no_such_dest"].value'

    # Direct cleanup check for bad_path on valid out-of-set Key (non-native per driver_rules so tested on Key directly).
    bad_path_mesh = add_mesh("BadPathMesh", 40.5, [
        ("Basis", 0.0, 0.0), ("valid_blink", 0.15, 0.0), ("bad_path", 0.15, 0.0),
    ])
    add_driver(bad_path_mesh.data.shape_keys, "valid_blink", [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')])
    add_driver(bad_path_mesh.data.shape_keys, "bad_path", [("KEY", body.data.shape_keys, 'key_blocks["no_such_key"].value')])

    # Case 6: Direct resident commit + dedicated dual write_set pair.
    direct_cloth = add_mesh("DirectCloth", 42.0, [("Basis", 0.0, 0.0), ("blink", 0.12, 0.0), ("brow", 0.12, 0.2)])
    add_driver(direct_cloth.data.shape_keys, "blink", [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')],
               driver_type="AVERAGE")
    dual_body = add_mesh("DualBody", 45.0, [("Basis", 0.0, 0.0), ("smile", 0.2, 0.5), ("empty_body", 0.0, 0.0)])
    dual_cloth = add_mesh("DualCloth", 48.0, [("Basis", 0.0, 0.0), ("blink", 0.12, 0.0), ("empty_dual", 0.0, 0.0)])
    add_driver(dual_cloth.data.shape_keys, "blink", [("KEY", dual_body.data.shape_keys, 'key_blocks["smile"].value')],
               driver_type="AVERAGE")

    # Case 8a: Non-driver Mesh.texture_mesh reference (external mesh also owns shape keys) for object.shade_smooth.
    tex_ref_obj = add_mesh("TexRefOwner", 51.0, [("Basis", 0.0, 0.0), ("tex_bump", 0.1, 0.4)])
    smooth_mesh = add_mesh("SmoothMesh", 54.0, [])
    smooth_mesh.data.texture_mesh = tex_ref_obj.data

    # Case 8b: Multi-owner rig (24 external Key owners driving 24 shape keys on RigTarget).
    rig_specs = [("Basis", 0.0, 0.0), ("free_k", 0.1, 0.1)]
    rig_sources = []
    for idx in range(24):
        src = add_mesh("RigSrc_%02d" % idx, 60.0 + idx * 2.0,
                       [("Basis", 0.0, 0.0), ("src_k", 0.1, round((idx + 1) / 25.0, 4))])
        rig_sources.append(src)
        rig_specs.append(("drv_%02d" % idx, 0.1, 0.0))
    rig_target = add_mesh("RigTarget", 57.0, rig_specs)
    for idx, src in enumerate(rig_sources):
        add_driver(rig_target.data.shape_keys, "drv_%02d" % idx,
                   [("KEY", src.data.shape_keys, 'key_blocks["src_k"].value')], driver_type="AVERAGE")

    # Case 9: Unanimated Lattice (ID_LT -> non-detachable, preserves clean Action-slot cache on PREVIEW while
    # supporting exact object_revision) + second unanimated Lattice (non-detachable -> naturally forces file-backed APPLY)
    # + animated Dummy (so Action-slot user cache is clean!) + Image/Material for Case 11 broad sweep.
    img_tex = bpy.data.images.new("PackedRefImg", 8, 8)
    img_tex.pack()
    img_tex.use_fake_user = True
    img_mat = bpy.data.materials.new("ImgTexMat")
    img_mat.use_fake_user = True
    if img_mat.node_tree is None:
        img_mat.use_nodes = True
    tex_node = img_mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex_node.image = img_tex
    anim_prev_lat_data = bpy.data.lattices.new("AnimPrevLatData")
    anim_prev_lat = bpy.data.objects.new("AnimPreviewLattice", anim_prev_lat_data)
    anim_prev_lat.location = (0.0, 0.0, 0.0)
    bpy.context.scene.collection.objects.link(anim_prev_lat)
    anim_lat_data = bpy.data.lattices.new("AnimLatData")
    anim_lat = bpy.data.objects.new("AnimLattice", anim_lat_data)
    anim_lat.location = (110.0, 0.0, 0.0)
    bpy.context.scene.collection.objects.link(anim_lat)
    dummy_anim = bpy.data.objects.new("DummyAnim", None)
    bpy.context.scene.collection.objects.link(dummy_anim)
    dummy_anim.keyframe_insert("location", frame=1)

    path = OUT / "fixture.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    bpy.context.preferences.edit.use_global_undo = True
    # Wire both linked Key drivers in the open session (as in the Drivers editor) and push Undo so Undo restores them.
    lb = bpy.data.objects["LinkedBody"]
    for cname in ("LinkedCloth", "LinkedPreviewCloth"):
        lc = bpy.data.objects[cname]
        lc.data.shape_keys.animation_data.drivers[0].driver.variables[0].targets[0].id = lb.data.shape_keys
    bpy.ops.ed.undo_push(message="Wire linked Key drivers")
    queries.invalidate()


def run_cases(controller):
    baseline = block_counts()

    # --- Case 1: Original repro + 1afdff13040c (file-backed shape_key_cleanup default True & False) ---
    from angelo_agent import stage_links
    cloth = bpy.data.objects["Cloth"]
    body = bpy.data.objects["Body"]
    body_key_uid = int(body.data.shape_keys.session_uid)
    cloth_h = queries.object_handle(cloth)

    def _inspect_hydrated_blink(hydrated):
        staged = hydrated.objects[cloth_h]
        t = get_driver_targets(staged, "blink")
        tid = t[0][1] if t else None
        return (tid is not None and tid.get(stage_links.REFERENCE) == body_key_uid
                and hydrated.scene.get(stage_links.REF_ANCHORS) is not None)

    res1, obs1 = run_file_backed(controller, "cleanup_default_true", [{
        "kind": "shape_key_cleanup", "target": cloth_h,
        "parameters": {"remove_empty": True, "remove_duplicates": True, "remove_broken_drivers": True},
    }], inspect_hydrated=_inspect_hydrated_blink, writes=[cloth])
    check("cleanup_default_ok", res1["ok"], res=res1)
    check("cleanup_default_file_backed_hydrated_target", bool(obs1) and all(obs1), observed=obs1)
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    tgts = get_driver_targets(cloth, "blink")
    ev = eval_key_val(cloth, "blink")
    check("cleanup_default_keeps_live_key",
          tgts == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')] and abs(ev - 0.5) < 1e-4,
          targets=str(tgts), eval_blink=ev, keys=list(cloth.data.shape_keys.key_blocks.keys()))
    check("cleanup_default_removed_empty_and_dup",
          "empty" not in cloth.data.shape_keys.key_blocks and "alpha" not in cloth.data.shape_keys.key_blocks
          and "zeta" in cloth.data.shape_keys.key_blocks and body.data.shape_keys is not None)
    assert_no_leaks("cleanup_default", baseline)

    # Undo & Redo round-trip on cleanup_default_true: assert edit, exact live target, eval 0.5, and zero residue.
    bpy.ops.ed.undo()
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    tgts_u = get_driver_targets(cloth, "blink")
    ev_u = eval_key_val(cloth, "blink")
    check("cleanup_default_undo",
          "empty" in cloth.data.shape_keys.key_blocks and "alpha" in cloth.data.shape_keys.key_blocks
          and tgts_u == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')] and abs(ev_u - 0.5) < 1e-4,
          targets=str(tgts_u), eval_blink=ev_u)
    assert_no_leaks("cleanup_default_undo", baseline)
    bpy.ops.ed.redo()
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    tgts_r = get_driver_targets(cloth, "blink")
    ev_r = eval_key_val(cloth, "blink")
    check("cleanup_default_redo",
          "empty" not in cloth.data.shape_keys.key_blocks and "alpha" not in cloth.data.shape_keys.key_blocks
          and tgts_r == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')] and abs(ev_r - 0.5) < 1e-4,
          targets=str(tgts_r), eval_blink=ev_r)
    assert_no_leaks("cleanup_default_redo", baseline)

    # remove_broken_drivers=False (addendum scenario)
    queries.invalidate()
    ck = bpy.data.objects["ClothKeep"]
    res1b = run_prod(controller, "cleanup_broken_false", [{
        "kind": "shape_key_cleanup", "target": queries.object_handle(ck),
        "parameters": {"remove_empty": True, "remove_broken_drivers": False},
    }], writes=[ck])
    ck, body = bpy.data.objects["ClothKeep"], bpy.data.objects["Body"]
    tgts_f = get_driver_targets(ck, "blink")
    ev_f = eval_key_val(ck, "blink")
    check("cleanup_broken_false_keeps_live_key",
          res1b["ok"] and tgts_f == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')] and abs(ev_f - 0.5) < 1e-4,
          targets=str(tgts_f), eval_blink=ev_f)
    assert_no_leaks("cleanup_broken_false", baseline)

    # --- Case 2: Non-cleanup program (file-backed shape_key_batch) + direct resident commit ---
    queries.invalidate()
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    body_key_uid = int(body.data.shape_keys.session_uid)
    cloth_h = queries.object_handle(cloth)
    res2, obs2 = run_file_backed(controller, "batch_non_cleanup", [{
        "kind": "shape_key_batch", "target": cloth_h,
        "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.75}},
    }], inspect_hydrated=_inspect_hydrated_blink, writes=[cloth])
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    tgts2 = get_driver_targets(cloth, "blink")
    ev2 = eval_key_val(cloth, "blink")
    check("batch_non_cleanup_file_backed_hydrated_target", bool(obs2) and all(obs2), observed=obs2)
    check("batch_non_cleanup_keeps_live_key",
          res2["ok"] and abs(cloth.data.shape_keys.key_blocks["brow"].value - 0.75) < 1e-4
          and tgts2 == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')] and abs(ev2 - 0.5) < 1e-4,
          targets=str(tgts2), eval_blink=ev2)
    assert_no_leaks("batch_non_cleanup", baseline)
    bpy.ops.ed.undo()
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    check("batch_non_cleanup_undo",
          abs(cloth.data.shape_keys.key_blocks["brow"].value - 0.2) < 1e-4
          and get_driver_targets(cloth, "blink") == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')]
          and abs(eval_key_val(cloth, "blink") - 0.5) < 1e-4)
    assert_no_leaks("batch_non_cleanup_undo", baseline)
    bpy.ops.ed.redo()
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    check("batch_non_cleanup_redo",
          abs(cloth.data.shape_keys.key_blocks["brow"].value - 0.75) < 1e-4
          and get_driver_targets(cloth, "blink") == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')]
          and abs(eval_key_val(cloth, "blink") - 0.5) < 1e-4)
    assert_no_leaks("batch_non_cleanup_redo", baseline)

    # Direct resident commit (no suspend/resume) through BlenderProgramBackend
    queries.invalidate()
    dc = bpy.data.objects["DirectCloth"]
    body = bpy.data.objects["Body"]
    backend = native.BlenderProgramBackend(window())
    prog = {
        "mode": "APPLY", "read_set": [], "write_set": [entry(dc)],
        "operations": [{"kind": "shape_key_batch", "target": queries.object_handle(dc),
                        "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.65}, "categories": [],
                                       "query": None, "names": [], "sync_targets": [], "frame": None}}],
        "expected_checks": [],
    }
    binding = backend.bind(prog)
    stage = backend.create_stage(binding)
    for op in prog["operations"]:
        backend.apply(stage, op)
    backend.commit(stage)
    tgts_dc = get_driver_targets(dc, "blink")
    ev_dc = eval_key_val(dc, "blink")
    check("direct_resident_commit_keeps_live_key_and_source",
          body.data.shape_keys is not None
          and tgts_dc == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')]
          and abs(ev_dc - 0.5) < 1e-4 and abs(dc.data.shape_keys.key_blocks["brow"].value - 0.65) < 1e-4,
          targets=str(tgts_dc), eval_blink=ev_dc, body_keys=str(body.data.shape_keys))
    assert_no_leaks("direct_resident_commit", baseline)

    # --- Case 3: Held-out 1 (3rd mesh, chain, multi-var, Curve/Lattice Keys, read_set, dual write_set) ---
    leaf = bpy.data.objects["Leaf"]
    inset = bpy.data.objects["InSetObj"]
    res3 = run_prod(controller, "heldout1_chain_multivar", [{
        "kind": "shape_key_cleanup", "target": queries.object_handle(leaf),
        "parameters": {"remove_empty": True, "remove_broken_drivers": True},
    }], reads=[inset], writes=[leaf])
    leaf = bpy.data.objects["Leaf"]
    base, mid, third = bpy.data.objects["Base"], bpy.data.objects["Mid"], bpy.data.objects["Third"]
    inset = bpy.data.objects["InSetObj"]
    mat_out = bpy.data.materials["MatOut"]
    curve_src, lat_src = bpy.data.objects["CurveSrc"], bpy.data.objects["LatSrc"]
    check("heldout1_ok", res3["ok"] and "empty_leaf" not in leaf.data.shape_keys.key_blocks)
    check("heldout1_chain_leaf_to_mid_to_base",
          get_driver_targets(leaf, "leaf_k") == [("KEY", mid.data.shape_keys, 'key_blocks["mid_k"].value')]
          and get_driver_targets(mid, "mid_k") == [("KEY", base.data.shape_keys, 'key_blocks["drive"].value')]
          and abs(eval_key_val(leaf, "leaf_k") - 0.6) < 1e-4,
          eval_leaf=eval_key_val(leaf, "leaf_k"))
    check("heldout1_third_mesh_key",
          get_driver_targets(leaf, "third_k") == [("KEY", third.data.shape_keys, 'key_blocks["val"].value')]
          and abs(eval_key_val(leaf, "third_k") - 0.4) < 1e-4)
    # multi_k = 0.6 + 0.4 + 0.25 + 0.15 = 1.4 (clamped to slider_max=1.0 on shape key; check targets + >= 0.99)
    multi_tgts = get_driver_targets(leaf, "multi_k")
    check("heldout1_multivar_targets", multi_tgts == [
        ("KEY", base.data.shape_keys, 'key_blocks["drive"].value'),
        ("KEY", third.data.shape_keys, 'key_blocks["val"].value'),
        ("OBJECT", inset, "location[2]"),
        ("MATERIAL", mat_out, "metallic"),
    ] and abs(eval_key_val(leaf, "multi_k") - 1.0) < 1e-4, targets=str(multi_tgts))
    check("heldout1_curve_and_lattice_keys",
          get_driver_targets(leaf, "curve_k") == [("KEY", curve_src.data.shape_keys, 'key_blocks["bend"].value')]
          and get_driver_targets(leaf, "lat_k") == [("KEY", lat_src.data.shape_keys, 'key_blocks["stretch"].value')]
          and abs(eval_key_val(leaf, "curve_k") - 0.75) < 1e-4
          and abs(eval_key_val(leaf, "lat_k") - 0.25) < 1e-4)
    assert_no_leaks("heldout1", baseline)

    # Dual write_set: edit BOTH DualBody and DualCloth in one program -> DualCloth remaps to DualBody's NEW live Key.
    dual_body, dual = bpy.data.objects["DualBody"], bpy.data.objects["DualCloth"]
    res3b = run_prod(controller, "heldout1_dual_write_set", [
        {"kind": "shape_key_cleanup", "target": queries.object_handle(dual_body),
         "parameters": {"remove_empty": True, "remove_broken_drivers": True}},
        {"kind": "shape_key_cleanup", "target": queries.object_handle(dual),
         "parameters": {"remove_empty": True, "remove_broken_drivers": True}},
    ], writes=[dual_body, dual])
    dual_body, dual = bpy.data.objects["DualBody"], bpy.data.objects["DualCloth"]
    check("heldout1_dual_write_set",
          res3b["ok"]
          and get_driver_targets(dual, "blink") == [("KEY", dual_body.data.shape_keys, 'key_blocks["smile"].value')]
          and abs(eval_key_val(dual, "blink") - 0.5) < 1e-4
          and "empty_body" not in dual_body.data.shape_keys.key_blocks)
    assert_no_leaks("heldout1_dual_write_set", baseline)

    # --- Case 4: Held-out 2 (non-Key ID kinds + LIBRARY refusal) ---
    mk = bpy.data.objects["MultiKind"]
    res4 = run_prod(controller, "heldout2_other_id_kinds", [{
        "kind": "shape_key_cleanup", "target": queries.object_handle(mk),
        "parameters": {"remove_empty": True, "remove_broken_drivers": True},
    }], writes=[mk])
    mk = bpy.data.objects["MultiKind"]
    mat_out = bpy.data.materials["MatOut"]
    tex_out = bpy.data.textures["TexOut"]
    mesh_with_key = bpy.data.objects["MeshWithKey"]
    curve_src, lat_src = bpy.data.objects["CurveSrc"], bpy.data.objects["LatSrc"]
    nt_out = bpy.data.node_groups["NodeTreeOut"]
    world_out = bpy.data.worlds["WorldOut"]
    arm_data = bpy.data.armatures["ArmOut"]
    cf_out = bpy.data.cache_files[0]
    expected_mk = {
        "k_mat": ("MATERIAL", mat_out, "metallic"),
        "k_tex": ("TEXTURE", tex_out, "noise_scale"),
        "k_mesh": ("MESH", mesh_with_key.data, "use_auto_texspace"),
        "k_curve": ("CURVE", curve_src.data, "resolution_u"),
        "k_lat": ("LATTICE", lat_src.data, "points_u"),
        "k_nt": ("NODETREE", nt_out, "use_fake_user"),
        "k_world": ("WORLD", world_out, "color[0]"),
        "k_arm": ("ARMATURE", arm_data, "use_mirror_x"),
        "k_cf": ("CACHEFILE", cf_out, "scale"),
    }
    actual_mk = {k: (get_driver_targets(mk, k) or [None])[0] for k in expected_mk}
    check("heldout2_all_9_id_kinds_exact",
          res4["ok"] and all(actual_mk[k] == v for k, v in expected_mk.items())
          and mesh_with_key.data.shape_keys is not None
          and curve_src.data.shape_keys is not None
          and lat_src.data.shape_keys is not None
          and abs(eval_key_val(mk, "k_cf") - 0.6) < 1e-4,
          mismatches={k: (str(actual_mk[k]), str(v)) for k, v in expected_mk.items() if actual_mk[k] != v})
    assert_no_leaks("heldout2_other_id_kinds", baseline)

    # Direct LIBRARY driver target: cleanly refused (UNSUPPORTED), never silently nulled!
    lib_driven = bpy.data.objects["LibDriven"]
    lib_id = bpy.data.libraries["external_lib.blend"]
    res4_lib = run_prod(controller, "heldout2_library_refused", [{
        "kind": "shape_key_cleanup", "target": queries.object_handle(lib_driven),
        "parameters": {"remove_empty": True, "remove_broken_drivers": True},
    }], writes=[lib_driven])
    lib_driven = bpy.data.objects["LibDriven"]
    lib_id = bpy.data.libraries["external_lib.blend"]
    check("heldout2_library_refused_not_nulled",
          not res4_lib["ok"] and res4_lib.get("error_code") == "UNSUPPORTED"
          and get_driver_targets(lib_driven, "k_lib") == [("LIBRARY", lib_id, "use_fake_user")],
          res=res4_lib)
    assert_no_leaks("heldout2_library_refused", baseline)

    # --- Case 5: Held-out 3 (genuinely broken drivers: False keeps, True removes) ---
    bm = bpy.data.objects["BrokenMesh"]
    res5_false = run_prod(controller, "heldout3_broken_false", [{
        "kind": "shape_key_cleanup", "target": queries.object_handle(bm),
        "parameters": {"remove_empty": True, "remove_broken_drivers": False},
    }], writes=[bm])
    bm, body = bpy.data.objects["BrokenMesh"], bpy.data.objects["Body"]
    dpaths_false = sorted(fc.data_path for fc in bm.data.shape_keys.animation_data.drivers)
    check("heldout3_broken_false_preserves_all_3",
          res5_false["ok"] and len(dpaths_false) == 3
          and get_driver_targets(bm, "valid_blink") == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')],
          dpaths=dpaths_false)
    bpy.ops.ed.undo()
    queries.invalidate()

    bm = bpy.data.objects["BrokenMesh"]
    res5_true = run_prod(controller, "heldout3_broken_true", [{
        "kind": "shape_key_cleanup", "target": queries.object_handle(bm),
        "parameters": {"remove_empty": True, "remove_broken_drivers": True},
    }], writes=[bm])
    bm, body = bpy.data.objects["BrokenMesh"], bpy.data.objects["Body"]
    dpaths_true = sorted(fc.data_path for fc in bm.data.shape_keys.animation_data.drivers)
    check("heldout3_broken_true_removes_2_keeps_valid",
          res5_true["ok"] and dpaths_true == ['key_blocks["valid_blink"].value']
          and get_driver_targets(bm, "valid_blink") == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')]
          and abs(eval_key_val(bm, "valid_blink") - 0.5) < 1e-4,
          dpaths=dpaths_true)

    # Also verify bad_path on a valid out-of-set Key (missing_source_key_block) via shape_key_tools + find_broken_drivers.
    from angelo_agent import shape_key_drivers as sk_drv, shape_key_tools as sk_tools
    bpm, body = bpy.data.objects["BadPathMesh"], bpy.data.objects["Body"]
    found_bad = [(fc.data_path, reason) for fc, reason in sk_drv.find_broken_drivers(bpm.data.shape_keys)]
    check("heldout3_bad_path_detected", found_bad == [('key_blocks["bad_path"].value', "missing_source_key_block")],
          found=found_bad)
    sk_tools.cleanup_shape_keys(bpm, remove_empty=False, remove_broken_drivers=False)
    check("heldout3_bad_path_preserved_when_false",
          len(bpm.data.shape_keys.animation_data.drivers) == 2)
    res_bp = sk_tools.cleanup_shape_keys(bpm, remove_empty=False, remove_broken_drivers=True)
    check("heldout3_bad_path_removed_when_true",
          res_bp["removed_broken_drivers"] == 1
          and sorted(fc.data_path for fc in bpm.data.shape_keys.animation_data.drivers) == ['key_blocks["valid_blink"].value']
          and get_driver_targets(bpm, "valid_blink") == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')])
    assert_no_leaks("heldout3", baseline)

    # --- Case 6: Held-out 4 (cancel/abort after suspend/resume AND commit-failure rollback -> 0 leaks) ---
    queries.invalidate()
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    backend = native.BlenderProgramBackend(window())
    prog = {
        "mode": "APPLY", "read_set": [], "write_set": [entry(cloth)],
        "operations": [{"kind": "shape_key_batch", "target": queries.object_handle(cloth),
                        "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.1}, "categories": [],
                                       "query": None, "names": [], "sync_targets": [], "frame": None}}],
        "expected_checks": [],
    }
    stage = backend.create_stage(backend.bind(prog))
    for op in prog["operations"]:
        backend.apply(stage, op)
    suspended = backend.suspend_stage(stage, use_memory=False)
    resumed = backend.resume_stage(suspended)
    resumed_tgts = get_driver_targets(resumed.objects[queries.object_handle(cloth)], "blink")
    check("heldout4_cancel_hydrated_target_intact",
          bool(resumed_tgts) and resumed_tgts[0][1] is not None
          and resumed_tgts[0][1].get(stage_links.REFERENCE) == int(body.data.shape_keys.session_uid),
          targets=str(resumed_tgts))
    backend.discard(resumed)
    check("heldout4_cancel_preserves_live",
          abs(cloth.data.shape_keys.key_blocks["brow"].value - 0.75) < 1e-4
          and get_driver_targets(cloth, "blink") == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')])
    assert_no_leaks("heldout4_cancel", baseline)

    # Rollback on commit failure (failing expected_checks during live verification).
    queries.invalidate()
    cloth = bpy.data.objects["Cloth"]
    res6_rb = production_call(controller, window(), "heldout4_rollback", "angelo_scene_program", {
        "mode": "APPLY", "read_set": [], "write_set": [entry(cloth)],
        "operations": [{"kind": "shape_key_batch", "target": queries.object_handle(cloth),
                        "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.2}}}],
        "expected_checks": [{"kind": "shape_key_audit", "target": queries.object_handle(cloth), "min_keys": 999}],
    })
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    check("heldout4_rollback_clean",
          not res6_rb["ok"]
          and abs(cloth.data.shape_keys.key_blocks["brow"].value - 0.75) < 1e-4
          and get_driver_targets(cloth, "blink") == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')]
          and body.data.shape_keys is not None,
          res={k: res6_rb.get(k) for k in ("ok", "error", "error_code")})
    assert_no_leaks("heldout4_rollback", baseline)

    # Rollback after stage_links.commit has run (live_checks failure triggers commit rollback + stage teardown).
    from angelo_agent import live_checks, program_jobs
    queries.invalidate()
    cloth = bpy.data.objects["Cloth"]
    live_check_calls = []

    def _fail_live(*_a, **_kw):
        live_check_calls.append(True)
        raise program_jobs.ProgramError("Forced live check rollback test", code="CHECK_FAILED")

    with patch.object(live_checks, "verify_live", side_effect=_fail_live):
        res6_commit_rb = production_call(controller, window(), "heldout4_commit_rollback", "angelo_scene_program", {
            "mode": "APPLY", "read_set": [], "write_set": [entry(cloth)],
            "operations": [{"kind": "shape_key_batch", "target": queries.object_handle(cloth),
                            "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.2}}}],
            "expected_checks": [],
        })
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    check("heldout4_post_relink_rollback_clean",
          len(live_check_calls) >= 1 and not res6_commit_rb["ok"]
          and abs(cloth.data.shape_keys.key_blocks["brow"].value - 0.75) < 1e-4
          and get_driver_targets(cloth, "blink") == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')]
          and abs(eval_key_val(cloth, "blink") - 0.5) < 1e-4
          and body.data.shape_keys is not None,
          live_check_calls=len(live_check_calls),
          res={k: res6_commit_rb.get(k) for k in ("ok", "error", "error_code")})
    assert_no_leaks("heldout4_post_relink_rollback", baseline)

    # --- Case 7 (MUST-1): Linked Key driver + yield-before-validation + hydration pointer-loss rejection ---
    queries.invalidate()
    lc = bpy.data.objects["LinkedCloth"]
    lb = bpy.data.objects["LinkedBody"]
    lib_key = lb.data.shape_keys
    lib_key_uid = int(lib_key.session_uid)
    lc_h = queries.object_handle(lc)
    check("linked_key_fixture_is_linked", lib_key.library is not None
          and get_driver_targets(lc, "blink") == [("KEY", lib_key, 'key_blocks["smile"].value')]
          and abs(eval_key_val(lc, "blink") - 0.5) < 1e-4)

    def _inspect_hydrated_linked(hydrated):
        staged = hydrated.objects[lc_h]
        t = get_driver_targets(staged, "blink")
        tid = t[0][1] if t else None
        return (tid is not None and tid.library is None
                and tid.get(stage_links.REFERENCE) == lib_key_uid
                and hydrated.scene.get(stage_links.REF_ANCHORS) is not None)

    res7, obs7 = run_file_backed(controller, "linked_key_batch_yield", [{
        "kind": "shape_key_batch", "target": lc_h,
        "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.75}},
    }], inspect_hydrated=_inspect_hydrated_linked, writes=[lc])
    lc, lb = bpy.data.objects["LinkedCloth"], bpy.data.objects["LinkedBody"]
    lib_key = lb.data.shape_keys
    check("linked_key_hydrated_target_intact", bool(obs7) and all(obs7), observed=obs7)
    check("linked_key_commit_exact",
          res7["ok"] and abs(lc.data.shape_keys.key_blocks["brow"].value - 0.75) < 1e-4
          and get_driver_targets(lc, "blink") == [("KEY", lib_key, 'key_blocks["smile"].value')]
          and lib_key.library == bpy.data.libraries["external_lib.blend"]
          and abs(eval_key_val(lc, "blink") - 0.5) < 1e-4,
          res=res7, targets=str(get_driver_targets(lc, "blink")), eval_blink=eval_key_val(lc, "blink"))
    assert_no_leaks("linked_key_commit", baseline)
    bpy.ops.ed.undo()
    lc, lb = bpy.data.objects["LinkedCloth"], bpy.data.objects["LinkedBody"]
    lib_key = lb.data.shape_keys
    check("linked_key_undo_exact",
          abs(lc.data.shape_keys.key_blocks["brow"].value - 0.2) < 1e-4
          and get_driver_targets(lc, "blink") == [("KEY", lib_key, 'key_blocks["smile"].value')]
          and abs(eval_key_val(lc, "blink") - 0.5) < 1e-4)
    assert_no_leaks("linked_key_undo", baseline)
    bpy.ops.ed.redo()
    lc, lb = bpy.data.objects["LinkedCloth"], bpy.data.objects["LinkedBody"]
    lib_key = lb.data.shape_keys
    check("linked_key_redo_exact",
          abs(lc.data.shape_keys.key_blocks["brow"].value - 0.75) < 1e-4
          and get_driver_targets(lc, "blink") == [("KEY", lib_key, 'key_blocks["smile"].value')]
          and abs(eval_key_val(lc, "blink") - 0.5) < 1e-4)
    assert_no_leaks("linked_key_redo", baseline)

    # Hydration pointer-loss guard: suppressing owner anchors causes Blender to drop Key; resume_stage MUST refuse.
    queries.invalidate()
    cloth = bpy.data.objects["Cloth"]
    backend = native.BlenderProgramBackend(window())
    prog_guard = {
        "mode": "APPLY", "read_set": [], "write_set": [entry(cloth)],
        "operations": [{"kind": "shape_key_batch", "target": queries.object_handle(cloth),
                        "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.3}, "categories": [],
                                       "query": None, "names": [], "sync_targets": [], "frame": None}}],
        "expected_checks": [],
    }
    guard_err = None
    with patch.object(stage_links, "_anchor_references", lambda *_a, **_kw: None):
        st_guard = backend.create_stage(backend.bind(prog_guard))
        backend.apply(st_guard, prog_guard["operations"][0])
        susp_guard = backend.suspend_stage(st_guard, use_memory=False)
        try:
            backend.resume_stage(susp_guard)
        except program_jobs.ProgramError as err:
            guard_err = err
        finally:
            backend.discard(susp_guard)
    check("hydration_guard_rejects_pointer_loss",
          guard_err is not None and guard_err.code == "INTERNAL_ERROR" and "KEY:KEY" in str(guard_err),
          error=str(guard_err))
    assert_no_leaks("hydration_guard", baseline)

    # --- Case 8 (SHOULD-1 & SHOULD-3): Non-driver Mesh.texture_mesh + shade_smooth AND 24-owner rig ---
    queries.invalidate()
    sm = bpy.data.objects["SmoothMesh"]
    tex_owner = bpy.data.objects["TexRefOwner"]
    tex_uid = int(tex_owner.data.session_uid)
    sm_h = queries.object_handle(sm)

    def _inspect_hydrated_texmesh(hydrated):
        staged = hydrated.objects[sm_h]
        tm = staged.data.texture_mesh
        return tm is not None and tm.get(stage_links.REFERENCE) == tex_uid

    res8a, obs8a = run_file_backed(controller, "non_driver_texmesh_shade_smooth", [{
        "kind": "operator_run", "target": sm_h,
        "parameters": {"operator": "object.shade_smooth"},
    }], inspect_hydrated=_inspect_hydrated_texmesh, writes=[sm])
    sm, tex_owner = bpy.data.objects["SmoothMesh"], bpy.data.objects["TexRefOwner"]
    check("texmesh_hydrated_target_intact", bool(obs8a) and all(obs8a), observed=obs8a)
    check("texmesh_shade_smooth_commit",
          res8a["ok"] and all(p.use_smooth for p in sm.data.polygons)
          and sm.data.texture_mesh == tex_owner.data and tex_owner.data.shape_keys is not None,
          res=res8a, tex_mesh=str(sm.data.texture_mesh))
    assert_no_leaks("texmesh_commit", baseline)
    bpy.ops.ed.undo()
    sm, tex_owner = bpy.data.objects["SmoothMesh"], bpy.data.objects["TexRefOwner"]
    check("texmesh_shade_smooth_undo",
          all(not p.use_smooth for p in sm.data.polygons) and sm.data.texture_mesh == tex_owner.data)
    assert_no_leaks("texmesh_undo", baseline)
    bpy.ops.ed.redo()
    sm, tex_owner = bpy.data.objects["SmoothMesh"], bpy.data.objects["TexRefOwner"]
    check("texmesh_shade_smooth_redo",
          all(p.use_smooth for p in sm.data.polygons) and sm.data.texture_mesh == tex_owner.data)
    assert_no_leaks("texmesh_redo", baseline)

    # Multi-owner rig: 24 distinct external Key owners anchored in one batched write.
    queries.invalidate()
    rt = bpy.data.objects["RigTarget"]
    rt_h = queries.object_handle(rt)

    def _inspect_hydrated_rig(hydrated):
        anchors = hydrated.scene.get(stage_links.REF_ANCHORS)
        staged = hydrated.objects[rt_h]
        drvs = staged.data.shape_keys.animation_data.drivers
        return (anchors is not None and len(anchors.keys()) == 24
                and len(drvs) == 24 and all(fc.driver.variables[0].targets[0].id is not None for fc in drvs))

    res8b, obs8b = run_file_backed(controller, "multi_owner_24_rig", [{
        "kind": "shape_key_batch", "target": rt_h,
        "parameters": {"mode": "SET_VALUES", "values": {"free_k": 0.9}},
    }], inspect_hydrated=_inspect_hydrated_rig, writes=[rt])
    rt = bpy.data.objects["RigTarget"]
    all_24_ok = all(
        get_driver_targets(rt, "drv_%02d" % idx) == [
            ("KEY", bpy.data.objects["RigSrc_%02d" % idx].data.shape_keys, 'key_blocks["src_k"].value')
        ] and abs(eval_key_val(rt, "drv_%02d" % idx) - round((idx + 1) / 25.0, 4)) < 1e-3
        for idx in range(24)
    )
    check("multi_owner_24_rig_hydrated_anchors", bool(obs8b) and all(obs8b), observed=obs8b)
    check("multi_owner_24_rig_commit",
          res8b["ok"] and abs(rt.data.shape_keys.key_blocks["free_k"].value - 0.9) < 1e-4 and all_24_ok,
          res=res8b)
    assert_no_leaks("multi_owner_24_rig", baseline)

    # --- Case 9 (MUST + SHOULD 1): Clean Action-slot user cache + non-detachable Lattice first keyframe PREVIEW ---
    from angelo_agent import program_stage_bundle as bundle_mod
    from _bpy import _angelo_stage as native_stage_mod
    for act in bpy.data.actions:
        for sl in getattr(act, "slots", ()):
            _ = sl.users()
    queries.invalidate()
    ae = bpy.data.objects["AnimPreviewLattice"]
    check("action_cache_fixture_is_non_detachable_lattice",
          ae.type == "LATTICE" and ae.data == bpy.data.lattices["AnimPrevLatData"],
          obj_type=ae.type, data=str(ae.data))

    pre_write_loopbacks = []
    orig_link_counts = bundle_mod._link_counts

    def _spy_link_counts_with_loopback(root, blocks, **kw):
        snap = orig_link_counts(root, blocks, **kw)
        if kw.get("renamed") is None:
            staged_acts = [b for b in blocks if isinstance(b, bpy.types.Action)]
            if staged_acts:
                loopbacks = [
                    (o.id_type, t.id_type, f)
                    for o, _h, t, f in native_stage_mod.links(staged_acts)
                    if o.id_type == "ACTION" and t.id_type == "OBJECT"
                    and (f & native_stage_mod.LINK_LOOPBACK)
                ]
                pre_write_loopbacks.append({
                    "loopbacks": len(loopbacks),
                    "counted_action_object": (snap or {}).get("totals", {}).get("ACTION:OBJECT", 0),
                    "counted_object_action": (snap or {}).get("totals", {}).get("OBJECT:ACTION", 0),
                })
        return snap

    with patch.object(bundle_mod, "_link_counts", _spy_link_counts_with_loopback):
        prev_ae = production_call(controller, window(), "preview_anim_empty_kf", "angelo_scene_program", {
            "mode": "PREVIEW", "read_set": [], "write_set": [entry(ae)],
            "operations": [{"kind": "keyframe_insert", "target": queries.object_handle(ae),
                            "parameters": {"property": "location", "frame": 1, "value": [1.0, 2.0, 3.0]}}],
            "expected_checks": [],
        }, commit=False)
    ae = bpy.data.objects["AnimPreviewLattice"]
    check("action_cache_staged_action_exposes_runtime_loopback_pre_write",
          bool(pre_write_loopbacks)
          and any(row["loopbacks"] >= 1 and row["counted_action_object"] == 0
                  and row["counted_object_action"] >= 1 for row in pre_write_loopbacks),
          observations=pre_write_loopbacks)
    check("action_cache_preview_created_and_live_untouched",
          prev_ae.get("status") == "preview" and bool(prev_ae.get("preview_id"))
          and tuple(round(v, 4) for v in ae.location) == (0.0, 0.0, 0.0)
          and ae.animation_data is None and ae.data == bpy.data.lattices["AnimPrevLatData"],
          res=prev_ae)
    acc_ae = production_call(controller, window(), "accept_anim_empty_kf", "angelo_accept_preview", {
        "preview_id": prev_ae["preview_id"],
    })
    ae = bpy.data.objects["AnimPreviewLattice"]
    check("action_cache_accept_committed",
          acc_ae["ok"] and tuple(round(v, 4) for v in ae.location) == (1.0, 2.0, 3.0)
          and ae.animation_data is not None and ae.animation_data.action is not None
          and ae.data == bpy.data.lattices["AnimPrevLatData"],
          res=acc_ae, loc=tuple(ae.location))
    bpy.ops.ed.undo()
    ae = bpy.data.objects["AnimPreviewLattice"]
    check("action_cache_undo",
          tuple(round(v, 4) for v in ae.location) == (0.0, 0.0, 0.0)
          and ae.data == bpy.data.lattices["AnimPrevLatData"])
    bpy.ops.ed.redo()
    ae = bpy.data.objects["AnimPreviewLattice"]
    check("action_cache_redo",
          tuple(round(v, 4) for v in ae.location) == (1.0, 2.0, 3.0)
          and ae.animation_data is not None and ae.animation_data.action is not None
          and ae.data == bpy.data.lattices["AnimPrevLatData"])
    # Also exercise non-detachable Lattice (ID_LT -> naturally forces file-backed even with use_memory=True!)
    # with clean Action-slot user cache on first location keyframe insertion.
    for act in bpy.data.actions:
        for sl in getattr(act, "slots", ()):
            _ = sl.users()
    queries.invalidate()
    al = bpy.data.objects["AnimLattice"]
    backend_al = native.BlenderProgramBackend(window())
    prog_al = {
        "mode": "APPLY", "read_set": [], "write_set": [entry(al)],
        "operations": [{"kind": "keyframe_insert", "target": queries.object_handle(al),
                        "parameters": {"property": "location", "frame": 1, "value": [110.0, 2.0, 4.0]}}],
        "expected_checks": [],
    }
    st_al = backend_al.create_stage(backend_al.bind(prog_al))
    backend_al.apply(st_al, prog_al["operations"][0])
    pre_write_loopbacks.clear()
    with patch.object(bundle_mod, "_link_counts", _spy_link_counts_with_loopback):
        susp_al = backend_al.suspend_stage(st_al, use_memory=True)
    forced_file_backed = susp_al.native_owner is None and bool(susp_al.bundle)
    res_al = backend_al.resume_stage(susp_al)
    backend_al.commit(res_al)
    al = bpy.data.objects["AnimLattice"]
    check("action_cache_non_detachable_lattice_apply_ok",
          forced_file_backed and tuple(round(v, 4) for v in al.location) == (110.0, 2.0, 4.0)
          and al.animation_data is not None and al.animation_data.action is not None
          and any(row["loopbacks"] >= 1 and row["counted_action_object"] == 0 for row in pre_write_loopbacks),
          forced_file_backed=forced_file_backed, loc=tuple(al.location), observations=pre_write_loopbacks)

    # --- Case 10 (SHOULD #3): Explicit PREVIEW -> angelo_accept_preview on Linked Key ---
    from angelo_agent import program_storage as storage
    baseline_after_kf = block_counts()
    queries.invalidate()
    lpc = bpy.data.objects["LinkedPreviewCloth"]
    lb = bpy.data.objects["LinkedBody"]
    lib_key = lb.data.shape_keys
    lib_key_uid = int(lib_key.session_uid)
    lpc_h = queries.object_handle(lpc)
    from angelo_agent import program_preview
    def _headless_capture(_win, scene, _refs, **_kw):
        scene.view_layers[0].update()
        return {"views": [], "preview_note": "headless"}
    with patch.object(program_preview, "capture", _headless_capture):
        prev_lk = production_call(controller, window(), "preview_linked_key", "angelo_scene_program", {
            "mode": "PREVIEW", "read_set": [], "write_set": [entry(lpc)],
            "operations": [{"kind": "shape_key_batch", "target": lpc_h,
                            "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.85}}}],
            "expected_checks": [],
        }, commit=False)
    pid_lk = prev_lk.get("preview_id")
    retained_rec = native.PREVIEWS.records.get(pid_lk) if pid_lk else None
    retained_stage = retained_rec["stage"] if retained_rec else None
    lpc, lb = bpy.data.objects["LinkedPreviewCloth"], bpy.data.objects["LinkedBody"]
    lib_key = lb.data.shape_keys
    check("linked_preview_retained_and_live_unchanged",
          prev_lk.get("status") == "preview" and bool(pid_lk)
          and isinstance(retained_stage, storage.SuspendedStage)
          and retained_stage.native_owner is None and bool(retained_stage.bundle)
          and abs(lpc.data.shape_keys.key_blocks["brow"].value - 0.2) < 1e-4
          and get_driver_targets(lpc, "blink") == [("KEY", lib_key, 'key_blocks["smile"].value')]
          and abs(eval_key_val(lpc, "blink") - 0.5) < 1e-4,
          res=prev_lk)
    assert_no_leaks("linked_preview_before_accept", baseline_after_kf)

    obs_acc_lk = []
    orig_resume = native.BlenderProgramBackend.resume_stage

    def _spy_accept_resume(self, st):
        hyd = orig_resume(self, st)
        staged = hyd.objects.get(lpc_h)
        if staged is not None:
            t = get_driver_targets(staged, "blink")
            tid = t[0][1] if t else None
            obs_acc_lk.append(tid is not None and tid.library is None and tid.get(stage_links.REFERENCE) == lib_key_uid)
        return hyd

    with patch.object(native.BlenderProgramBackend, "resume_stage", _spy_accept_resume):
        acc_lk = production_call(controller, window(), "accept_linked_key_preview", "angelo_accept_preview", {
            "preview_id": pid_lk,
        })
    lpc, lb = bpy.data.objects["LinkedPreviewCloth"], bpy.data.objects["LinkedBody"]
    lib_key = lb.data.shape_keys
    check("linked_preview_accept_hydrated_and_committed",
          bool(obs_acc_lk) and all(obs_acc_lk) and acc_lk["ok"]
          and abs(lpc.data.shape_keys.key_blocks["brow"].value - 0.85) < 1e-4
          and get_driver_targets(lpc, "blink") == [("KEY", lib_key, 'key_blocks["smile"].value')]
          and lib_key.library == bpy.data.libraries["external_lib.blend"]
          and abs(eval_key_val(lpc, "blink") - 0.5) < 1e-4,
          observed=obs_acc_lk, res=acc_lk)
    assert_no_leaks("linked_preview_accept_commit", baseline_after_kf)
    bpy.ops.ed.undo()
    lpc, lb = bpy.data.objects["LinkedPreviewCloth"], bpy.data.objects["LinkedBody"]
    lib_key = lb.data.shape_keys
    check("linked_preview_accept_undo",
          abs(lpc.data.shape_keys.key_blocks["brow"].value - 0.2) < 1e-4
          and get_driver_targets(lpc, "blink") == [("KEY", lib_key, 'key_blocks["smile"].value')]
          and abs(eval_key_val(lpc, "blink") - 0.5) < 1e-4)
    assert_no_leaks("linked_preview_accept_undo", baseline_after_kf)
    bpy.ops.ed.redo()
    lpc, lb = bpy.data.objects["LinkedPreviewCloth"], bpy.data.objects["LinkedBody"]
    lib_key = lb.data.shape_keys
    check("linked_preview_accept_redo",
          abs(lpc.data.shape_keys.key_blocks["brow"].value - 0.85) < 1e-4
          and get_driver_targets(lpc, "blink") == [("KEY", lib_key, 'key_blocks["smile"].value')]
          and abs(eval_key_val(lpc, "blink") - 0.5) < 1e-4)
    assert_no_leaks("linked_preview_accept_redo", baseline_after_kf)

    # --- Case 11 (MUST): Broad held-out sweep across EVERY supported Blender ID kind (0 false INTERNAL_ERRORs) ---
    sweep_targets = {}
    sweep_targets["ACTION"] = (bpy.data.objects["DummyAnim"].animation_data.action, "use_fake_user")
    sweep_targets["ARMATURE"] = (bpy.data.armatures["ArmOut"], "use_mirror_x")
    sweep_targets["BRUSH"] = (bpy.data.brushes.new("SweepBrush"), "use_fake_user")
    sweep_targets["CACHEFILE"] = (bpy.data.cache_files[0], "scale")
    sweep_targets["CAMERA"] = (bpy.data.cameras.new("SweepCam"), "lens")
    sweep_col = bpy.data.collections.new("SweepCol")
    bpy.context.scene.collection.children.link(sweep_col)
    sweep_targets["COLLECTION"] = (sweep_col, "hide_viewport")
    sweep_targets["CURVE"] = (bpy.data.objects["CurveSrc"].data, "resolution_u")
    sweep_targets["CURVES"] = (bpy.data.hair_curves.new("SweepHair"), "use_fake_user")
    sweep_font_curve = bpy.data.curves.new("SweepFontCurve", "FONT")
    sweep_font_curve.use_fake_user = True
    sweep_targets["FONT"] = (sweep_font_curve.font, "use_fake_user")
    sweep_targets["GREASEPENCIL"] = (bpy.data.annotations.new("SweepAnnot"), "use_fake_user")
    sweep_targets["GREASEPENCIL_V3"] = (bpy.data.grease_pencils.new("SweepGPv3"), "use_fake_user")
    sweep_targets["IMAGE"] = (bpy.data.images["PackedRefImg"], "use_fake_user")
    sweep_targets["KEY"] = (bpy.data.objects["Body"].data.shape_keys, 'key_blocks["smile"].value')
    sweep_targets["LATTICE"] = (bpy.data.objects["LatSrc"].data, "points_u")
    sweep_targets["LIGHT"] = (bpy.data.lights.new("SweepLight", "POINT"), "energy")
    sweep_targets["LIGHT_PROBE"] = (bpy.data.lightprobes.new("SweepProbe", "SPHERE"), "clip_start")
    sweep_targets["LINESTYLE"] = (bpy.data.linestyles.new("SweepLine"), "thickness")
    sweep_targets["MASK"] = (bpy.data.masks.new("SweepMask"), "use_fake_user")
    sweep_targets["MATERIAL"] = (bpy.data.materials["ImgTexMat"], "metallic")
    sweep_targets["MESH"] = (bpy.data.objects["MeshWithKey"].data, "use_auto_texspace")
    sweep_targets["META"] = (bpy.data.metaballs.new("SweepMeta"), "resolution")
    sweep_targets["NODETREE"] = (bpy.data.node_groups["NodeTreeOut"], "use_fake_user")
    sweep_targets["OBJECT"] = (bpy.data.objects["InSetObj"], "location[2]")
    sweep_targets["PALETTE"] = (bpy.data.palettes.new("SweepPal"), "use_fake_user")
    sweep_targets["PARTICLE"] = (bpy.data.particles.new("SweepPart"), "count")
    sweep_targets["POINTCLOUD"] = (bpy.data.pointclouds.new("SweepPC"), "use_fake_user")
    sweep_targets["SPEAKER"] = (bpy.data.speakers.new("SweepSpk"), "volume")
    sweep_targets["TEXT"] = (bpy.data.texts.new("SweepTxt"), "use_fake_user")
    sweep_targets["TEXTURE"] = (bpy.data.textures["TexOut"], "noise_scale")
    sweep_targets["VOLUME"] = (bpy.data.volumes.new("SweepVol"), "use_fake_user")
    sweep_targets["WORLD"] = (bpy.data.worlds["WorldOut"], "color[0]")
    for _k, (blk, _dp) in sweep_targets.items():
        if hasattr(blk, "use_fake_user"):
            blk.use_fake_user = True

    sweep_keys = [("Basis", 0.0, 0.0), ("free", 0.1, 0.1)] + [("k_" + k, 0.1, 0.0) for k in sorted(sweep_targets)]
    sweep_obj = add_mesh("AllIdSweepMesh", 120.0, sweep_keys)
    for kind_name, (blk, dp) in sorted(sweep_targets.items()):
        add_driver(sweep_obj.data.shape_keys, "k_" + kind_name, [(kind_name, blk, dp)], driver_type="AVERAGE")
    # Settle the newly created sweep mesh and its 31 drivers before observing its revision
    # (as after an artist edit / redraw), so commit's final-check settle sees the same state.
    window().view_layer.update()
    # Clean Action-slot user cache before the sweep too!
    for act in bpy.data.actions:
        for sl in getattr(act, "slots", ()):
            _ = sl.users()
    baseline_sweep = block_counts()
    queries.invalidate()
    backend_sw = native.BlenderProgramBackend(window())
    in_set = bpy.data.objects["InSetObj"]
    prog_sw = {
        "mode": "APPLY", "read_set": [entry(in_set)], "write_set": [entry(sweep_obj)],
        "operations": [{"kind": "shape_key_batch", "target": queries.object_handle(sweep_obj),
                        "parameters": {"mode": "SET_VALUES", "values": {"free": 0.5}, "categories": [],
                                       "query": None, "names": [], "sync_targets": [], "frame": None}}],
        "expected_checks": [],
    }
    st_sw = backend_sw.create_stage(backend_sw.bind(prog_sw))
    backend_sw.apply(st_sw, prog_sw["operations"][0])
    susp_sw = backend_sw.suspend_stage(st_sw, use_memory=False)
    res_sw = backend_sw.resume_stage(susp_sw)
    backend_sw.commit(res_sw)
    sweep_mismatches = {}
    for kind_name, (blk, dp) in sorted(sweep_targets.items()):
        got = get_driver_targets(sweep_obj, "k_" + kind_name)
        if got != [(kind_name, blk, dp)]:
            sweep_mismatches[kind_name] = (str(got), str([(kind_name, blk, dp)]))
    check("broad_sweep_31_id_kinds_zero_false_errors_and_exact_ids",
          not sweep_mismatches and abs(sweep_obj.data.shape_keys.key_blocks["free"].value - 0.5) < 1e-4,
          count=len(sweep_targets), mismatches=sweep_mismatches)
    assert_no_leaks("broad_sweep_31_id_kinds", baseline_sweep)

    # --- Case 12 (MUST 1 — r4): NLA Tweak Mode class preservation across private bundle hydration ---
    bpy.context.scene.frame_set(1)

    def _make_const_action(id_block, data_path, set_val, act_name, val):
        act = bpy.data.actions.new(act_name)
        adt = id_block.animation_data_create()
        prev_act, prev_slot = adt.action, adt.action_slot
        adt.action = act
        set_val(val)
        id_block.keyframe_insert(data_path, frame=1)
        id_block.keyframe_insert(data_path, frame=10)
        slot = adt.action_slot
        adt.action = prev_act
        if prev_act is not None and prev_slot is not None:
            adt.action_slot = prev_slot
        return act, slot

    def _eval_staged_key(hydrated, staged_obj, kb_name):
        deps = hydrated.view_layer.depsgraph
        assert deps is not None
        return float(staged_obj.evaluated_get(deps).data.shape_keys.key_blocks[kb_name].value)

    # 12a: Exact repro — single-strip NLA Tweak Mode on source Key (tmpact=None), PREVIEW -> accept -> Undo -> Redo.
    nla_src = add_mesh("NlaSrcMesh", 130.0, [("Basis", 0.0, 0.0), ("smile", 0.2, 0.0)])
    nla_src_key = nla_src.data.shape_keys
    nla_act1, nla_slot1 = _make_const_action(
        nla_src_key, 'key_blocks["smile"].value',
        lambda v, k=nla_src_key: setattr(k.key_blocks["smile"], "value", v),
        "NlaSingleStripAct", 0.62,
    )
    nla_adt1 = nla_src_key.animation_data
    nla_tr1 = nla_adt1.nla_tracks.new()
    nla_st1 = nla_tr1.strips.new(nla_act1.name, 1, nla_act1)
    if nla_slot1 is not None:
        nla_st1.action_slot = nla_slot1
    nla_adt1.nla_tracks.active = nla_tr1
    nla_st1.select = True
    nla_adt1.use_tweak_mode = True
    check("nla_single_strip_fixture_in_tweak_mode",
          nla_adt1.use_tweak_mode and nla_adt1.action == nla_act1
          and nla_adt1.action_tweak_storage is None)

    nla_target = add_mesh("NlaTargetCloth", 133.0, [
        ("Basis", 0.0, 0.0), ("brow", 0.15, 0.2), ("blink", 0.12, 0.0),
    ])
    add_driver(nla_target.data.shape_keys, "blink",
               [("KEY", nla_src_key, 'key_blocks["smile"].value')], driver_type="AVERAGE")

    # 12b: Held-out — source Key in NLA Tweak Mode WITH active tmpact (stashed action) AND upper NLA track.
    nla_tmp_src = add_mesh("NlaTmpSrcMesh", 136.0, [("Basis", 0.0, 0.0), ("smile", 0.2, 0.0)])
    nla_tmp_key = nla_tmp_src.data.shape_keys
    act_twk, slot_twk = _make_const_action(
        nla_tmp_key, 'key_blocks["smile"].value',
        lambda v, k=nla_tmp_key: setattr(k.key_blocks["smile"], "value", v),
        "NlaTmpTweakedAct", 0.35,
    )
    act_up, slot_up = _make_const_action(
        nla_tmp_key, 'key_blocks["smile"].value',
        lambda v, k=nla_tmp_key: setattr(k.key_blocks["smile"], "value", v),
        "NlaTmpUpperAct", 0.85,
    )
    act_stash, slot_stash = _make_const_action(
        nla_tmp_key, 'key_blocks["smile"].value',
        lambda v, k=nla_tmp_key: setattr(k.key_blocks["smile"], "value", v),
        "NlaTmpStashedAct", 0.92,
    )
    tmp_adt = nla_tmp_key.animation_data
    tmp_tr0 = tmp_adt.nla_tracks.new()
    tmp_st0 = tmp_tr0.strips.new(act_twk.name, 1, act_twk)
    if slot_twk is not None:
        tmp_st0.action_slot = slot_twk
    tmp_tr1 = tmp_adt.nla_tracks.new()
    tmp_st1 = tmp_tr1.strips.new(act_up.name, 1, act_up)
    if slot_up is not None:
        tmp_st1.action_slot = slot_up
    tmp_st1.select = False
    tmp_adt.action = act_stash
    if slot_stash is not None:
        tmp_adt.action_slot = slot_stash
    tmp_adt.nla_tracks.active = tmp_tr0
    tmp_st0.select = True
    tmp_adt.use_tweak_mode = True
    check("nla_tmpact_fixture_in_tweak_mode",
          tmp_adt.use_tweak_mode and tmp_adt.action == act_twk
          and tmp_adt.action_tweak_storage == act_stash)

    nla_tmp_target = add_mesh("NlaTmpTargetCloth", 139.0, [
        ("Basis", 0.0, 0.0), ("brow", 0.15, 0.2), ("blink", 0.12, 0.0),
    ])
    add_driver(nla_tmp_target.data.shape_keys, "blink",
               [("KEY", nla_tmp_key, 'key_blocks["smile"].value')], driver_type="AVERAGE")

    # 12c: Held-out — Material + embedded ShaderNodeTree + standalone ShaderNodeTree in multi-track NLA Tweak Mode.
    nla_mat = bpy.data.materials.new("NlaTweakMat")
    nla_mat.use_fake_user = True
    if nla_mat.node_tree is None:
        nla_mat.use_nodes = True
    mat_val_node = nla_mat.node_tree.nodes.new("ShaderNodeValue")
    mat_val_node.name = "ValNode"
    m_act0, m_slot0 = _make_const_action(
        nla_mat, "metallic", lambda v, m=nla_mat: setattr(m, "metallic", v), "NlaMatAct0", 0.28)
    m_act1, m_slot1 = _make_const_action(
        nla_mat, "metallic", lambda v, m=nla_mat: setattr(m, "metallic", v), "NlaMatAct1", 0.88)
    m_adt = nla_mat.animation_data
    m_tr0 = m_adt.nla_tracks.new()
    m_st0 = m_tr0.strips.new(m_act0.name, 1, m_act0)
    if m_slot0 is not None:
        m_st0.action_slot = m_slot0
    m_tr1 = m_adt.nla_tracks.new()
    m_st1 = m_tr1.strips.new(m_act1.name, 1, m_act1)
    if m_slot1 is not None:
        m_st1.action_slot = m_slot1
    m_st1.select = False
    m_adt.nla_tracks.active = m_tr0
    m_st0.select = True
    m_adt.use_tweak_mode = True

    emb_nt = nla_mat.node_tree
    ent_act0, ent_slot0 = _make_const_action(
        emb_nt, 'nodes["ValNode"].outputs[0].default_value',
        lambda v, n=mat_val_node: setattr(n.outputs[0], "default_value", v), "NlaEmbNtAct0", 0.44)
    ent_act1, ent_slot1 = _make_const_action(
        emb_nt, 'nodes["ValNode"].outputs[0].default_value',
        lambda v, n=mat_val_node: setattr(n.outputs[0], "default_value", v), "NlaEmbNtAct1", 0.91)
    ent_adt = emb_nt.animation_data
    ent_tr0 = ent_adt.nla_tracks.new()
    ent_st0 = ent_tr0.strips.new(ent_act0.name, 1, ent_act0)
    if ent_slot0 is not None:
        ent_st0.action_slot = ent_slot0
    ent_tr1 = ent_adt.nla_tracks.new()
    ent_st1 = ent_tr1.strips.new(ent_act1.name, 1, ent_act1)
    if ent_slot1 is not None:
        ent_st1.action_slot = ent_slot1
    ent_st1.select = False
    ent_adt.nla_tracks.active = ent_tr0
    ent_st0.select = True
    ent_adt.use_tweak_mode = True

    nla_grp = bpy.data.node_groups.new("NlaTweakGroup", "ShaderNodeTree")
    nla_grp.use_fake_user = True
    grp_val_node = nla_grp.nodes.new("ShaderNodeValue")
    grp_val_node.name = "ValNode"
    g_act0, g_slot0 = _make_const_action(
        nla_grp, 'nodes["ValNode"].outputs[0].default_value',
        lambda v, n=grp_val_node: setattr(n.outputs[0], "default_value", v), "NlaGrpAct0", 0.41)
    g_act1, g_slot1 = _make_const_action(
        nla_grp, 'nodes["ValNode"].outputs[0].default_value',
        lambda v, n=grp_val_node: setattr(n.outputs[0], "default_value", v), "NlaGrpAct1", 0.86)
    g_stash, g_slot_s = _make_const_action(
        nla_grp, 'nodes["ValNode"].outputs[0].default_value',
        lambda v, n=grp_val_node: setattr(n.outputs[0], "default_value", v), "NlaGrpStashedAct", 0.93)
    g_adt = nla_grp.animation_data
    g_tr0 = g_adt.nla_tracks.new()
    g_st0 = g_tr0.strips.new(g_act0.name, 1, g_act0)
    if g_slot0 is not None:
        g_st0.action_slot = g_slot0
    g_tr1 = g_adt.nla_tracks.new()
    g_st1 = g_tr1.strips.new(g_act1.name, 1, g_act1)
    if g_slot1 is not None:
        g_st1.action_slot = g_slot1
    g_st1.select = False
    g_adt.action = g_stash
    if g_slot_s is not None:
        g_adt.action_slot = g_slot_s
    g_adt.nla_tracks.active = g_tr0
    g_st0.select = True
    g_adt.use_tweak_mode = True

    nla_mat_target = add_mesh("NlaMatTarget", 142.0, [
        ("Basis", 0.0, 0.0), ("free", 0.1, 0.1), ("k_mat", 0.1, 0.0), ("k_nt", 0.1, 0.0),
    ])
    add_driver(nla_mat_target.data.shape_keys, "k_mat", [("MATERIAL", nla_mat, "metallic")], driver_type="AVERAGE")
    add_driver(nla_mat_target.data.shape_keys, "k_nt",
               [("NODETREE", nla_grp, 'nodes["ValNode"].outputs[0].default_value')], driver_type="AVERAGE")

    bpy.context.scene.frame_set(1)
    bpy.ops.ed.undo_push(message="Setup NLA tweak mode fixtures")
    baseline_nla = block_counts()
    queries.invalidate()

    # Run 12a: PREVIEW -> angelo_accept_preview -> Undo -> Redo on single-strip NLA Tweak Mode source Key.
    nla_target = bpy.data.objects["NlaTargetCloth"]
    nla_src = bpy.data.objects["NlaSrcMesh"]
    nla_src_uid = int(nla_src.data.shape_keys.session_uid)
    nla_target_h = queries.object_handle(nla_target)
    check("nla_single_strip_live_eval_before", abs(eval_key_val(nla_target, "blink") - 0.62) < 1e-4,
          val=eval_key_val(nla_target, "blink"))
    with patch.object(program_preview, "capture", _headless_capture):
        prev_nla = production_call(controller, window(), "preview_nla_tweak_key", "angelo_scene_program", {
            "mode": "PREVIEW", "read_set": [], "write_set": [entry(nla_target)],
            "operations": [{"kind": "shape_key_batch", "target": nla_target_h,
                            "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.77}}}],
            "expected_checks": [],
        }, commit=False)
    pid_nla = prev_nla.get("preview_id")
    rec_nla = native.PREVIEWS.records.get(pid_nla) if pid_nla else None
    ret_nla = rec_nla["stage"] if rec_nla else None
    nla_target, nla_src = bpy.data.objects["NlaTargetCloth"], bpy.data.objects["NlaSrcMesh"]
    check("nla_single_strip_preview_retained",
          prev_nla.get("status") == "preview" and bool(pid_nla)
          and isinstance(ret_nla, storage.SuspendedStage) and ret_nla.native_owner is None and bool(ret_nla.bundle)
          and bool(ret_nla.extras.get(bundle_mod._BUNDLE_NLA_TWEAK))
          and (ret_nla.extras.get(bundle_mod._BUNDLE_LINKS) or {}).get("totals", {}).get("KEY:ACTION") == 2
          and abs(nla_target.data.shape_keys.key_blocks["brow"].value - 0.2) < 1e-4
          and nla_src.data.shape_keys.animation_data.use_tweak_mode,
          res=prev_nla, extras_links=(ret_nla.extras.get(bundle_mod._BUNDLE_LINKS) if ret_nla else None))
    assert_no_leaks("nla_single_strip_preview", baseline_nla)

    obs_nla_acc = []
    orig_resume_nla = native.BlenderProgramBackend.resume_stage

    def _spy_nla_accept(self, st):
        hyd = orig_resume_nla(self, st)
        staged = hyd.objects.get(nla_target_h)
        if staged is not None:
            t = get_driver_targets(staged, "blink")
            rk = t[0][1] if t else None
            radt = rk.animation_data if rk is not None else None
            ev_s = _eval_staged_key(hyd, staged, "blink")
            obs_nla_acc.append({
                "ref_uid_ok": rk is not None and rk.get(stage_links.REFERENCE) == nla_src_uid,
                "tweak_on": bool(radt and radt.use_tweak_mode),
                "action_matches_strip": bool(radt and radt.action is not None
                                             and radt.action == radt.nla_tracks[0].strips[0].action),
                "tmpact_none": bool(radt and radt.action_tweak_storage is None),
                "eval_blink": ev_s,
            })
        return hyd

    with patch.object(native.BlenderProgramBackend, "resume_stage", _spy_nla_accept):
        acc_nla = production_call(controller, window(), "accept_nla_tweak_key", "angelo_accept_preview", {
            "preview_id": pid_nla,
        })
    nla_target, nla_src = bpy.data.objects["NlaTargetCloth"], bpy.data.objects["NlaSrcMesh"]
    nla_src_key = nla_src.data.shape_keys
    check("nla_single_strip_accept_commit_exact",
          acc_nla["ok"] and bool(obs_nla_acc)
          and all(r["ref_uid_ok"] and r["tweak_on"] and r["action_matches_strip"] and r["tmpact_none"]
                  and abs(r["eval_blink"] - 0.62) < 1e-4 for r in obs_nla_acc)
          and abs(nla_target.data.shape_keys.key_blocks["brow"].value - 0.77) < 1e-4
          and get_driver_targets(nla_target, "blink") == [("KEY", nla_src_key, 'key_blocks["smile"].value')]
          and abs(eval_key_val(nla_target, "blink") - 0.62) < 1e-4
          and nla_src_key.animation_data.use_tweak_mode
          and nla_src_key.animation_data.action == bpy.data.actions["NlaSingleStripAct"],
          observed=obs_nla_acc, res=acc_nla)
    assert_no_leaks("nla_single_strip_commit", baseline_nla)
    bpy.ops.ed.undo()
    nla_target, nla_src = bpy.data.objects["NlaTargetCloth"], bpy.data.objects["NlaSrcMesh"]
    check("nla_single_strip_undo",
          abs(nla_target.data.shape_keys.key_blocks["brow"].value - 0.2) < 1e-4
          and get_driver_targets(nla_target, "blink") == [("KEY", nla_src.data.shape_keys, 'key_blocks["smile"].value')]
          and abs(eval_key_val(nla_target, "blink") - 0.62) < 1e-4
          and nla_src.data.shape_keys.animation_data.use_tweak_mode)
    assert_no_leaks("nla_single_strip_undo", baseline_nla)
    bpy.ops.ed.redo()
    nla_target, nla_src = bpy.data.objects["NlaTargetCloth"], bpy.data.objects["NlaSrcMesh"]
    check("nla_single_strip_redo",
          abs(nla_target.data.shape_keys.key_blocks["brow"].value - 0.77) < 1e-4
          and get_driver_targets(nla_target, "blink") == [("KEY", nla_src.data.shape_keys, 'key_blocks["smile"].value')]
          and abs(eval_key_val(nla_target, "blink") - 0.62) < 1e-4
          and nla_src.data.shape_keys.animation_data.use_tweak_mode)
    assert_no_leaks("nla_single_strip_redo", baseline_nla)

    # Run 12b: File-backed round-trip with active tmpact + upper track suppression on driver source Key.
    queries.invalidate()
    nla_tmp_target = bpy.data.objects["NlaTmpTargetCloth"]
    nla_tmp_src = bpy.data.objects["NlaTmpSrcMesh"]
    nla_tmp_uid = int(nla_tmp_src.data.shape_keys.session_uid)
    nla_tmp_h = queries.object_handle(nla_tmp_target)
    check("nla_tmpact_live_eval_before", abs(eval_key_val(nla_tmp_target, "blink") - 0.35) < 1e-4,
          val=eval_key_val(nla_tmp_target, "blink"))

    def _inspect_hydrated_nla_tmp(hydrated):
        staged = hydrated.objects[nla_tmp_h]
        t = get_driver_targets(staged, "blink")
        rk = t[0][1] if t else None
        radt = rk.animation_data if rk is not None else None
        ev_s = _eval_staged_key(hydrated, staged, "blink")
        return {
            "ref_uid_ok": rk is not None and rk.get(stage_links.REFERENCE) == nla_tmp_uid,
            "tweak_on": bool(radt and radt.use_tweak_mode),
            "action_matches_strip0": bool(radt and radt.action is not None
                                          and radt.action == radt.nla_tracks[0].strips[0].action),
            "tmpact_preserved": bool(radt and radt.action_tweak_storage is not None
                                     and radt.action_tweak_storage != radt.action),
            "eval_blink": ev_s,
        }

    res_nla_tmp, obs_nla_tmp = run_file_backed(controller, "nla_tmpact_batch", [{
        "kind": "shape_key_batch", "target": nla_tmp_h,
        "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.66}},
    }], inspect_hydrated=_inspect_hydrated_nla_tmp, writes=[nla_tmp_target])
    nla_tmp_target = bpy.data.objects["NlaTmpTargetCloth"]
    nla_tmp_src = bpy.data.objects["NlaTmpSrcMesh"]
    t_adt = nla_tmp_src.data.shape_keys.animation_data
    check("nla_tmpact_hydrated_and_committed",
          res_nla_tmp["ok"] and bool(obs_nla_tmp)
          and all(r["ref_uid_ok"] and r["tweak_on"] and r["action_matches_strip0"] and r["tmpact_preserved"]
                  and abs(r["eval_blink"] - 0.35) < 1e-4 for r in obs_nla_tmp)
          and abs(nla_tmp_target.data.shape_keys.key_blocks["brow"].value - 0.66) < 1e-4
          and get_driver_targets(nla_tmp_target, "blink") == [
              ("KEY", nla_tmp_src.data.shape_keys, 'key_blocks["smile"].value')]
          and abs(eval_key_val(nla_tmp_target, "blink") - 0.35) < 1e-4
          and t_adt.use_tweak_mode and t_adt.action == bpy.data.actions["NlaTmpTweakedAct"]
          and t_adt.action_tweak_storage == bpy.data.actions["NlaTmpStashedAct"],
          observed=obs_nla_tmp, res=res_nla_tmp)
    assert_no_leaks("nla_tmpact_commit", baseline_nla)
    bpy.ops.ed.undo()
    nla_tmp_target, nla_tmp_src = bpy.data.objects["NlaTmpTargetCloth"], bpy.data.objects["NlaTmpSrcMesh"]
    check("nla_tmpact_undo",
          abs(nla_tmp_target.data.shape_keys.key_blocks["brow"].value - 0.2) < 1e-4
          and abs(eval_key_val(nla_tmp_target, "blink") - 0.35) < 1e-4
          and nla_tmp_src.data.shape_keys.animation_data.use_tweak_mode
          and nla_tmp_src.data.shape_keys.animation_data.action_tweak_storage == bpy.data.actions["NlaTmpStashedAct"])
    bpy.ops.ed.redo()
    nla_tmp_target, nla_tmp_src = bpy.data.objects["NlaTmpTargetCloth"], bpy.data.objects["NlaTmpSrcMesh"]
    check("nla_tmpact_redo",
          abs(nla_tmp_target.data.shape_keys.key_blocks["brow"].value - 0.66) < 1e-4
          and abs(eval_key_val(nla_tmp_target, "blink") - 0.35) < 1e-4
          and nla_tmp_src.data.shape_keys.animation_data.use_tweak_mode
          and nla_tmp_src.data.shape_keys.animation_data.action_tweak_storage == bpy.data.actions["NlaTmpStashedAct"])
    assert_no_leaks("nla_tmpact_redo", baseline_nla)

    # Run 12c: Material + embedded ShaderNodeTree + standalone ShaderNodeTree in multi-track NLA Tweak Mode.
    queries.invalidate()
    nla_mat_target = bpy.data.objects["NlaMatTarget"]
    nla_mat = bpy.data.materials["NlaTweakMat"]
    nla_grp = bpy.data.node_groups["NlaTweakGroup"]
    nla_mat_h = queries.object_handle(nla_mat_target)
    check("nla_mat_nt_live_eval_before",
          abs(eval_key_val(nla_mat_target, "k_mat") - 0.28) < 1e-4
          and abs(eval_key_val(nla_mat_target, "k_nt") - 0.41) < 1e-4,
          k_mat=eval_key_val(nla_mat_target, "k_mat"), k_nt=eval_key_val(nla_mat_target, "k_nt"))

    def _inspect_hydrated_nla_mat_nt(hydrated):
        staged = hydrated.objects[nla_mat_h]
        rm = (get_driver_targets(staged, "k_mat") or [None])[0][1]
        rn = (get_driver_targets(staged, "k_nt") or [None])[0][1]
        return {
            "mat_tweak": bool(rm and rm.animation_data and rm.animation_data.use_tweak_mode),
            "emb_nt_tweak": bool(rm and rm.node_tree and rm.node_tree.animation_data
                                 and rm.node_tree.animation_data.use_tweak_mode),
            "grp_tweak": bool(rn and rn.animation_data and rn.animation_data.use_tweak_mode
                              and rn.animation_data.action_tweak_storage is not None),
            "eval_mat": _eval_staged_key(hydrated, staged, "k_mat"),
            "eval_nt": _eval_staged_key(hydrated, staged, "k_nt"),
        }

    res_nla_mn, obs_nla_mn = run_file_backed(controller, "nla_mat_nodetree_batch", [{
        "kind": "shape_key_batch", "target": nla_mat_h,
        "parameters": {"mode": "SET_VALUES", "values": {"free": 0.72}},
    }], inspect_hydrated=_inspect_hydrated_nla_mat_nt, writes=[nla_mat_target])
    nla_mat_target = bpy.data.objects["NlaMatTarget"]
    nla_mat, nla_grp = bpy.data.materials["NlaTweakMat"], bpy.data.node_groups["NlaTweakGroup"]
    check("nla_mat_nodetree_hydrated_and_committed",
          res_nla_mn["ok"] and bool(obs_nla_mn)
          and all(r["mat_tweak"] and r["emb_nt_tweak"] and r["grp_tweak"]
                  and abs(r["eval_mat"] - 0.28) < 1e-4 and abs(r["eval_nt"] - 0.41) < 1e-4 for r in obs_nla_mn)
          and abs(nla_mat_target.data.shape_keys.key_blocks["free"].value - 0.72) < 1e-4
          and get_driver_targets(nla_mat_target, "k_mat") == [("MATERIAL", nla_mat, "metallic")]
          and get_driver_targets(nla_mat_target, "k_nt") == [
              ("NODETREE", nla_grp, 'nodes["ValNode"].outputs[0].default_value')]
          and nla_mat.animation_data.use_tweak_mode and nla_mat.node_tree.animation_data.use_tweak_mode
          and nla_grp.animation_data.use_tweak_mode
          and nla_grp.animation_data.action_tweak_storage == bpy.data.actions["NlaGrpStashedAct"],
          observed=obs_nla_mn, res=res_nla_mn)
    assert_no_leaks("nla_mat_nodetree_commit", baseline_nla)
    bpy.ops.ed.undo()
    nla_mat_target = bpy.data.objects["NlaMatTarget"]
    nla_mat, nla_grp = bpy.data.materials["NlaTweakMat"], bpy.data.node_groups["NlaTweakGroup"]
    check("nla_mat_nodetree_undo",
          abs(nla_mat_target.data.shape_keys.key_blocks["free"].value - 0.1) < 1e-4
          and abs(eval_key_val(nla_mat_target, "k_mat") - 0.28) < 1e-4
          and abs(eval_key_val(nla_mat_target, "k_nt") - 0.41) < 1e-4
          and nla_mat.animation_data.use_tweak_mode and nla_mat.node_tree.animation_data.use_tweak_mode
          and nla_grp.animation_data.use_tweak_mode)
    bpy.ops.ed.redo()
    nla_mat_target = bpy.data.objects["NlaMatTarget"]
    nla_mat, nla_grp = bpy.data.materials["NlaTweakMat"], bpy.data.node_groups["NlaTweakGroup"]
    check("nla_mat_nodetree_redo",
          abs(nla_mat_target.data.shape_keys.key_blocks["free"].value - 0.72) < 1e-4
          and abs(eval_key_val(nla_mat_target, "k_mat") - 0.28) < 1e-4
          and abs(eval_key_val(nla_mat_target, "k_nt") - 0.41) < 1e-4
          and nla_mat.animation_data.use_tweak_mode and nla_mat.node_tree.animation_data.use_tweak_mode
          and nla_grp.animation_data.use_tweak_mode)
    assert_no_leaks("nla_mat_nodetree_redo", baseline_nla)

    # Direct bpy.data.libraries.load contract: Object in NLA Tweak Mode + link=True refusal + default stock behavior.
    tmp_obj_blend = OUT / "nla_obj_tweak.blend"
    tmp_obj = bpy.data.objects.new("TmpNlaTweakObj", None)
    bpy.context.scene.collection.objects.link(tmp_obj)
    o_act0, o_slot0 = _make_const_action(
        tmp_obj, "location", lambda v, o=tmp_obj: setattr(o.location, "x", v), "TmpObjAct0", 1.5)
    o_stash, o_slot_s = _make_const_action(
        tmp_obj, "location", lambda v, o=tmp_obj: setattr(o.location, "x", v), "TmpObjStashAct", 9.0)
    o_adt = tmp_obj.animation_data
    o_tr0 = o_adt.nla_tracks.new()
    o_st0 = o_tr0.strips.new(o_act0.name, 1, o_act0)
    if o_slot0 is not None:
        o_st0.action_slot = o_slot0
    o_adt.action = o_stash
    if o_slot_s is not None:
        o_adt.action_slot = o_slot_s
    o_adt.nla_tracks.active = o_tr0
    o_st0.select = True
    o_adt.use_tweak_mode = True
    bpy.data.libraries.write(str(tmp_obj_blend), {tmp_obj}, fake_user=False)
    bpy.data.objects.remove(tmp_obj, do_unlink=True)
    bpy.data.actions.remove(o_act0, do_unlink=True)
    bpy.data.actions.remove(o_stash, do_unlink=True)

    link_err = None
    try:
        with bpy.data.libraries.load(str(tmp_obj_blend), link=True, _angelo_preserve_nla_tweakmode=True):
            pass
    except ValueError as err:
        link_err = str(err)
    with bpy.data.libraries.load(str(tmp_obj_blend), link=False, _angelo_preserve_nla_tweakmode=True) as (_s, dst_p):
        dst_p.objects = ["TmpNlaTweakObj"]
    app_p = dst_p.objects[0]
    p_ok = (app_p is not None and app_p.animation_data is not None and app_p.animation_data.use_tweak_mode
            and app_p.animation_data.action is not None
            and app_p.animation_data.action == app_p.animation_data.nla_tracks[0].strips[0].action
            and app_p.animation_data.action_tweak_storage is not None)
    p_acts = [a for a in (app_p.animation_data.action, app_p.animation_data.action_tweak_storage) if a is not None]
    bpy.data.objects.remove(app_p, do_unlink=True)
    for a in p_acts:
        if a.name in bpy.data.actions:
            bpy.data.actions.remove(a, do_unlink=True)

    with bpy.data.libraries.load(str(tmp_obj_blend), link=False) as (_s, dst_d):
        dst_d.objects = ["TmpNlaTweakObj"]
    app_d = dst_d.objects[0]
    d_ok = (app_d is not None and app_d.animation_data is not None and not app_d.animation_data.use_tweak_mode
            and app_d.animation_data.action_tweak_storage is None)
    d_acts = [a for a in (app_d.animation_data.action, app_d.animation_data.nla_tracks[0].strips[0].action) if a is not None]
    bpy.data.objects.remove(app_d, do_unlink=True)
    for a in d_acts:
        if a.name in bpy.data.actions:
            bpy.data.actions.remove(a, do_unlink=True)
    check("nla_direct_object_append_preserve_and_link_refusal",
          link_err is not None and p_ok and d_ok,
          link_err=link_err, preserve_ok=p_ok, default_stock_ok=d_ok)
    assert_no_leaks("nla_direct_object_append", baseline_nla)

    # Run 12d: Retained lost-Key negative control WITH NLA Tweak Mode active (guard must STILL abort on KEY:KEY loss!).
    queries.invalidate()
    nla_target = bpy.data.objects["NlaTargetCloth"]
    backend_nla_g = native.BlenderProgramBackend(window())
    prog_nla_g = {
        "mode": "APPLY", "read_set": [], "write_set": [entry(nla_target)],
        "operations": [{"kind": "shape_key_batch", "target": queries.object_handle(nla_target),
                        "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.31}, "categories": [],
                                       "query": None, "names": [], "sync_targets": [], "frame": None}}],
        "expected_checks": [],
    }
    nla_guard_err = None
    with patch.object(stage_links, "_anchor_references", lambda *_a, **_kw: None):
        st_ng = backend_nla_g.create_stage(backend_nla_g.bind(prog_nla_g))
        backend_nla_g.apply(st_ng, prog_nla_g["operations"][0])
        susp_ng = backend_nla_g.suspend_stage(st_ng, use_memory=False)
        nla_flag_was_set = bool(susp_ng.extras.get(bundle_mod._BUNDLE_NLA_TWEAK))
        expected_ng_totals = (susp_ng.extras.get(bundle_mod._BUNDLE_LINKS) or {}).get("totals", {})
        try:
            backend_nla_g.resume_stage(susp_ng)
        except program_jobs.ProgramError as err:
            nla_guard_err = err
        finally:
            backend_nla_g.discard(susp_ng)
    check("nla_tweak_mode_retains_lost_key_negative_control",
          nla_flag_was_set and nla_guard_err is not None
          and nla_guard_err.code == "INTERNAL_ERROR"
          and expected_ng_totals.get("KEY:KEY", 0) >= 1
          and expected_ng_totals.get("KEY:ACTION", 0) >= 2
          and any(tok in str(nla_guard_err) for tok in ("KEY:KEY", "KEY:ACTION")),
          nla_flag_was_set=nla_flag_was_set, expected_totals=expected_ng_totals, error=str(nla_guard_err))
    assert_no_leaks("nla_tweak_negative_control", baseline_nla)

    # --- Case 13 (SHOULD 2): Require native counter & compare counter cost across Main sizes on the SAME stage ---
    has_native_counter = callable(getattr(native_stage_mod, "persisted_link_counts", None))
    check("native_persisted_link_counts_available", has_native_counter)

    def _add_unrelated(prefix, count):
        for idx in range(count):
            um = bpy.data.meshes.new("%s_Mesh_%03d" % (prefix, idx))
            um.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
            uo = bpy.data.objects.new("%s_Obj_%03d" % (prefix, idx), um)
            bpy.context.scene.collection.objects.link(uo)

    def _median_counter_us(root, holders, reps=50):
        samples = []
        last_res = None
        for _ in range(reps):
            ts = time.perf_counter()
            last_res = native_stage_mod.persisted_link_counts(root, holders)
            samples.append((time.perf_counter() - ts) * 1e6)
        samples.sort()
        return round(samples[len(samples) // 2], 2), last_res

    _add_unrelated("UnrelatedSmall", 10)
    baseline_small = block_counts()
    queries.invalidate()
    cloth, body = bpy.data.objects["Cloth"], bpy.data.objects["Body"]
    backend_lg = native.BlenderProgramBackend(window())
    prog_lg = {
        "mode": "APPLY", "read_set": [], "write_set": [entry(cloth)],
        "operations": [{"kind": "shape_key_batch", "target": queries.object_handle(cloth),
                        "parameters": {"mode": "SET_VALUES", "values": {"brow": 0.45}, "categories": [],
                                       "query": None, "names": [], "sync_targets": [], "frame": None}}],
        "expected_checks": [],
    }
    st_lg = backend_lg.create_stage(backend_lg.bind(prog_lg))
    backend_lg.apply(st_lg, prog_lg["operations"][0])

    # Unconditionally prove _link_counts invokes native C++ persisted_link_counts without touching .links().
    class _NoLinksProxy:
        persisted_link_counts = staticmethod(native_stage_mod.persisted_link_counts)

        def links(self, *_a, **_kw):
            raise AssertionError("_link_counts must not call _angelo_stage.links when persisted_link_counts exists")

    with patch.object(stage_links, "_module", lambda: _NoLinksProxy()):
        native_snap = bundle_mod._link_counts(st_lg.scene, stage_links._blocks(st_lg))
    for act in bpy.data.actions:
        for sl in getattr(act, "slots", ()):
            _ = sl.users()
    dummy_obj = bpy.data.objects["DummyAnim"]
    dummy_act = dummy_obj.animation_data.action
    anim_totals, _anim_per = native_stage_mod.persisted_link_counts(
        bpy.context.scene, [bpy.context.scene, dummy_obj, dummy_act])
    check("native_persisted_link_counts_active_and_skips_action_cache",
          native_snap is not None and native_snap.get("totals", {}).get("KEY:KEY") == 1
          and len(native_snap.get("per_id", {})) <= 16
          and anim_totals.get("ACTION:OBJECT", 0) == 0 and anim_totals.get("OBJECT:ACTION", 0) >= 1
          and len(_anim_per) <= 2,
          native_totals=native_snap.get("totals") if native_snap else None,
          anim_totals=anim_totals, anim_per_id_len=len(_anim_per))

    # Measure counter cost on the SAME stage at small Main (+10 unrelated) vs large Main (+210 unrelated).
    lg_holders = stage_links._holders(stage_links._blocks(st_lg))
    small_counter_us, (small_totals, small_per) = _median_counter_us(st_lg.scene, lg_holders)
    _add_unrelated("UnrelatedBig", 200)
    baseline_large = dict(baseline_small)
    baseline_large["meshes"] = baseline_large.get("meshes", 0) + 200
    baseline_large["objects"] = baseline_large.get("objects", 0) + 200
    large_counter_us, (large_totals, large_per) = _median_counter_us(st_lg.scene, lg_holders)
    check("native_counter_cost_independent_of_main_size",
          small_totals == large_totals and len(small_per) == len(large_per) and len(small_per) <= 16
          and small_totals.get("KEY:KEY") == 1
          and large_counter_us < 5000.0 and large_counter_us <= max(small_counter_us * 8.0, 1000.0),
          small_counter_us=small_counter_us, large_counter_us=large_counter_us,
          unrelated_small=10, unrelated_large=210, per_id_len=len(small_per))

    t0 = time.perf_counter()
    susp_lg = backend_lg.suspend_stage(st_lg, use_memory=False)
    lg_suspend_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    snap_lg = susp_lg.extras.get(bundle_mod._BUNDLE_LINKS) or {}
    t1 = time.perf_counter()
    res_lg = backend_lg.resume_stage(susp_lg)
    lg_hydrate_ms = round((time.perf_counter() - t1) * 1000.0, 2)
    backend_lg.commit(res_lg)
    check("large_main_small_edit_bounded_counts_and_commit",
          len(snap_lg.get("per_id", {})) <= 16 and snap_lg.get("totals", {}).get("KEY:KEY") == 1
          and abs(cloth.data.shape_keys.key_blocks["brow"].value - 0.45) < 1e-4
          and get_driver_targets(cloth, "blink") == [("KEY", body.data.shape_keys, 'key_blocks["smile"].value')]
          and abs(eval_key_val(cloth, "blink") - 0.5) < 1e-4,
          native_counter=has_native_counter, suspend_ms=lg_suspend_ms, hydrate_ms=lg_hydrate_ms,
          per_id_count=len(snap_lg.get("per_id", {})), totals=snap_lg.get("totals"))
    assert_no_leaks("large_main_small_edit", baseline_large)

    # Separate suspend & hydrate on 24-owner dense rig.
    queries.invalidate()
    rt = bpy.data.objects["RigTarget"]
    prog_dense = {
        "mode": "APPLY", "read_set": [], "write_set": [entry(rt)],
        "operations": [{"kind": "shape_key_batch", "target": queries.object_handle(rt),
                        "parameters": {"mode": "SET_VALUES", "values": {"free_k": 0.55}, "categories": [],
                                       "query": None, "names": [], "sync_targets": [], "frame": None}}],
        "expected_checks": [],
    }
    st_dn = backend_lg.create_stage(backend_lg.bind(prog_dense))
    backend_lg.apply(st_dn, prog_dense["operations"][0])
    t2 = time.perf_counter()
    susp_dn = backend_lg.suspend_stage(st_dn, use_memory=False)
    dn_suspend_ms = round((time.perf_counter() - t2) * 1000.0, 2)
    snap_dn = susp_dn.extras.get(bundle_mod._BUNDLE_LINKS) or {}
    t3 = time.perf_counter()
    res_dn = backend_lg.resume_stage(susp_dn)
    dn_hydrate_ms = round((time.perf_counter() - t3) * 1000.0, 2)
    backend_lg.commit(res_dn)
    check("dense_24_owner_rig_separate_suspend_hydrate",
          snap_dn.get("totals", {}).get("KEY:KEY") == 24
          and snap_dn.get("totals", {}).get("SCENE:MESH", 0) >= 24
          and abs(rt.data.shape_keys.key_blocks["free_k"].value - 0.55) < 1e-4,
          native_counter=has_native_counter, suspend_ms=dn_suspend_ms, hydrate_ms=dn_hydrate_ms,
          totals=snap_dn.get("totals"))
    assert_no_leaks("dense_24_owner_rig", baseline_large)
    print("ANGELO_STAGE_KEY_TIMINGS", json.dumps({
        "native_counter": has_native_counter,
        "counter_only_same_stage_us": {
            "unrelated_10": small_counter_us,
            "unrelated_210": large_counter_us,
            "per_id_count": len(small_per),
        },
        "large_main_small_edit": {
            "suspend_ms": lg_suspend_ms, "hydrate_ms": lg_hydrate_ms,
            "per_id_count": len(snap_lg.get("per_id", {})),
            "note": "suspend_ms/hydrate_ms include .blend write/load and non-scoped hydration Main scans",
        },
        "dense_24_owner_rig": {"suspend_ms": dn_suspend_ms, "hydrate_ms": dn_hydrate_ms,
                               "key_links": snap_dn.get("totals", {}).get("KEY:KEY")},
    }), flush=True)


def run_all():
    classes = []
    try:
        bridge = program_undo.native_bridge()
        check("native_undo_bridge_available", bridge is not None)
        program_undo.keep_background_document()
        build_fixture()
        check("loaded_document_has_undo", program_undo.keep_background_document())
        bpy.context.preferences.edit.use_global_undo = True
        native.register()
        classes = [c for c in agent_workspace_ui.workspace_operators()
                   if getattr(c, "bl_idname", "") == "angelo.commit_native_job"]
        for cls in classes:
            bpy.utils.register_class(cls)
        with production_controller(OUT) as controller:
            run_cases(controller)
        check("no_stage_residue", not any(s.get("_angelo_program_stage") for s in bpy.data.scenes)
              and not native.runtime_is_staging())
        REPORT["success"] = True
    except Exception:
        REPORT.update(success=False, error=traceback.format_exc())
    finally:
        native.cleanup_all()
        for cls in reversed(classes):
            with contextlib.suppress(Exception):
                bpy.utils.unregister_class(cls)
    (OUT / "stage-key-references.json").write_text(json.dumps(REPORT, indent=2, default=str))
    print("ANGELO_STAGE_KEY_REFERENCES", json.dumps({k: REPORT.get(k) for k in ("success", "paid_requests")}),
          flush=True)
    assert REPORT.get("success"), REPORT.get("error")


run_all()
