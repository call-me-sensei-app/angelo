# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Factory-startup exact coverage, COW stability, budgets and real stale gates."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from array import array
import ctypes
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import _bpy
import bmesh
import bpy
from mathutils import Matrix

assert '--factory-startup' in sys.argv and bpy.app.background
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'scripts/addons_core'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
OUT = Path(os.environ.get('ANGELO_QA_DIR') or Path(tempfile.gettempdir(), 'angelo-fingerprint-packing-qa'))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT='1', ANGELO_CONNECTIONS_DIR=str(OUT / 'accounts'),
                  ANGELO_STATE_DIR=str(OUT / 'state'))
from angelo_agent import native_programs as native, scene_queries as queries
from angelo_agent.program_dependencies import _fingerprint, _custom_properties, _RNA_SKIP
from angelo_agent.program_fingerprint_packing import packed_attribute_values
from angelo_agent.program_jobs import ProgramError
from angelo_agent.action_context import StagedActionContext, _mesh
from program_qa_helpers import FullStore, args_for, move

checks = []


def check(name, condition=True):
    assert condition, name
    checks.append(name)


def cube():
    mesh = bpy.data.meshes.new('Exact Coverage Mesh')
    bm = bmesh.new()
    try:
        bmesh.ops.create_cube(bm, size=2)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    obj = bpy.data.objects.new('Exact Coverage Object', mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def different(obj, name, mutation):
    before = _fingerprint(obj)
    mutation()
    check(name, _fingerprint(obj) != before)


def set_field(mesh, name, index, field, value):
    # Never retain value RNA pointers across fingerprint reads/materialization.
    setattr(mesh.attributes[name].data[index], field, value)


def numeric_value(prop, changed=False):
    if prop.type == 'BOOLEAN':
        return changed
    if prop.subtype == 'MATRIX':
        return Matrix.Translation((.25, .5, .75)) if changed else Matrix.Identity(4)
    scalar = (.625 if changed else .25) if prop.type == 'FLOAT' else (8 if changed else 7)
    return [scalar] * prop.array_length if prop.is_array else scalar


def settle(job):
    for _ in range(200):
        result = job.poll()
        if job.closed or job.ready_to_commit:
            return result
    raise AssertionError('Native program did not settle')


def stale(obj, name, mutation):
    args = move_args(obj, (4, 5, 6))
    job = native.begin(bpy.context.window, 'angelo_scene_program', args, store=FullStore)
    result = settle(job)
    assert job.ready_to_commit, result
    location = tuple(obj.location)
    mutation()
    result = job.commit()
    check(name, not result['success'] and job.closed and tuple(obj.location) == location and
          not result.get('partial_changes_possible'))
    native.cleanup_all()


def move_args(obj, location):
    return args_for(bpy.context.window, [{'kind': 'transform', 'target': queries.object_handle(obj),
                                         'parameters': {'location': list(location)}}], writes=[obj], store=FullStore)


def main():
    obj = cube(); mesh = obj.data
    check('unchanged_fresh_fingerprint_stable', _fingerprint(obj) == _fingerprint(obj))
    enum_types = [item.identifier for item in bpy.types.Attribute.bl_rna.properties['data_type'].enum_items]
    numeric_kinds = [kind for kind in enum_types if kind != 'STRING']
    for kind in numeric_kinds:
        name = 'Unused_' + kind
        attr = mesh.attributes.new(name, kind, 'POINT')
        properties = [prop for prop in attr.data[0].bl_rna.properties if prop.identifier not in _RNA_SKIP]
        assert properties and all(prop.type in {'FLOAT', 'INT', 'BOOLEAN'} for prop in properties), kind
        for prop in properties:
            field = prop.identifier
            set_field(mesh, name, 0, field, numeric_value(prop))
            different(obj, kind + '_' + field + '_first',
                      lambda n=name, f=field, p=prop: set_field(mesh, n, 0, f, numeric_value(p, True)))
            different(obj, kind + '_' + field + '_last_unused',
                      lambda n=name, f=field, p=prop: set_field(mesh, n, len(mesh.vertices) - 1, f, numeric_value(p, True)))
        packed = packed_attribute_values(mesh.attributes[name], mesh.attributes[name].data,
                                          budget=[2000000], skip_names=_RNA_SKIP)
        check(kind + '_all_exposed_numeric_fields_packed', packed is not None and
              {field['name'] for field in packed['packed_numeric_attribute_v1']} == {prop.identifier for prop in properties})
    string_name = 'Unused_String'
    mesh.attributes.new(string_name, 'STRING', 'POINT')
    set_field(mesh, string_name, 0, 'value', b'alpha')
    check('string_attribute_retains_exact_fallback', packed_attribute_values(mesh.attributes[string_name],
          mesh.attributes[string_name].data, budget=[2000000], skip_names=_RNA_SKIP) is None)
    different(obj, 'string_attribute_unused_last', lambda: set_field(mesh, string_name, 7, 'value', b'beta'))
    unused = 'Unused_FLOAT'
    set_field(mesh, unused, 0, 'value', 0.)
    different(obj, 'negative_zero_attribute_bits', lambda: set_field(mesh, unused, 0, 'value', -0.))
    for index, bad in enumerate((math.nan, math.inf, -math.inf)):
        set_field(mesh, unused, 0, 'value', bad)
        try:
            _fingerprint(obj)
        except ProgramError:
            check('nonfinite_attribute_' + str(index))
        else:
            raise AssertionError('Nonfinite packed attribute admitted')
    set_field(mesh, unused, 0, 'value', .5)
    for domain in ('EDGE', 'FACE', 'CORNER'):
        name = 'Unused_domain_' + domain
        attr = mesh.attributes.new(name, 'FLOAT', domain)
        last = len(attr.data) - 1
        different(obj, 'unused_' + domain + '_last', lambda n=name, i=last: set_field(mesh, n, i, 'value', .75))
    different(obj, 'unused_attribute_rename', lambda: setattr(mesh.attributes['Unused_domain_EDGE'], 'name', 'RenamedEdge'))

    uv = mesh.uv_layers.new(name='Exact UV')
    different(obj, 'uv_values', lambda: setattr(mesh.uv_layers['Exact UV'].data[-1], 'uv', (.25, .75)))
    different(obj, 'uv_pin', lambda: setattr(mesh.uv_layers['Exact UV'].data[-1], 'pin_uv', True))
    # Current 5.2 exposes UV/pin views, not deprecated MeshUVLoop.select flags.
    # Hidden CORNER boolean storage must still be included with no name filter.
    for name in ('.uv_vertex_selection_probe', '.uv_edge_selection_probe'):
        attr = mesh.attributes.new(name, 'BOOLEAN', 'CORNER')
        last = len(attr.data) - 1
        different(obj, name, lambda n=name, i=last: set_field(mesh, n, i, 'value', True))
    uv2 = mesh.uv_layers.new(name='Exact UV Two')
    different(obj, 'uv_active_render', lambda: setattr(mesh.uv_layers['Exact UV Two'], 'active_render', True))
    for collection_name, fields in [('vertices', ('select', 'hide')), ('edges', ('select', 'hide', 'use_seam', 'use_edge_sharp')),
                                    ('polygons', ('select', 'hide', 'use_smooth', 'material_index'))]:
        for field in fields:
            different(obj, collection_name + '_' + field,
                      lambda c=collection_name, f=field: setattr(getattr(mesh, c)[-1], f, 1 if f == 'material_index' else True))
    positions = array('f', [0]) * (len(mesh.vertices) * 3)
    mesh.vertices.foreach_get('co', positions)
    positions[-1] += .125
    different(obj, 'raw_rna_coordinate_without_graph_update', lambda: mesh.vertices.foreach_set('co', positions))
    positions[0] = 0.
    mesh.vertices.foreach_set('co', positions)
    different(obj, 'negative_zero_coordinate_bits', lambda: setattr(mesh.vertices[0].co, 'x', -0.))
    group = obj.vertex_groups.new(name='Exact weights')
    group.add([0], .25, 'REPLACE')
    different(obj, 'vertex_weight', lambda: group.add([0], .75, 'REPLACE'))
    different(obj, 'unused_vertex_weight', lambda: group.add([7], .5, 'REPLACE'))
    different(obj, 'vertex_group_settings', lambda: setattr(group, 'lock_weight', True))
    obj['values'] = [1., 2., 3.]
    obj['nested'] = {'child': {'values': [1, 2], 'text': 'first'}}
    different(obj, 'custom_property_array', lambda: obj['values'].__setitem__(2, 4.))
    different(obj, 'custom_property_nested', lambda: obj['nested']['child'].__setitem__('text', 'second'))
    mesh['data_property'] = .25
    different(obj, 'mesh_custom_property', lambda: mesh.__setitem__('data_property', .75))
    check('native_custom_array_budget_fails_closed', fails(lambda: _custom_properties(obj, budget=[3])))
    material = bpy.data.materials.new('Exact material')
    mesh.materials.append(material)
    different(obj, 'material_values', lambda: setattr(material, 'diffuse_color', (.1, .2, .3, 1)))
    principled = next(node for node in material.node_tree.nodes if node.type == 'BSDF_PRINCIPLED')
    different(obj, 'material_node_input', lambda: setattr(principled.inputs['Roughness'], 'default_value', .2))
    different(obj, 'material_object_slot_link', lambda: setattr(obj.material_slots[0], 'link', 'OBJECT'))
    replacement = bpy.data.materials.new('Exact object-linked material')
    different(obj, 'material_object_slot_pointer', lambda: setattr(obj.material_slots[0], 'material', replacement))
    different(obj, 'object_material_dependency_content', lambda: setattr(replacement, 'diffuse_color', (.3, .2, .1, 1)))
    obj.shape_key_add(name='Basis')
    unused_key = obj.shape_key_add(name='UnusedShape')
    different(obj, 'unused_shape_key_coordinates', lambda: setattr(unused_key.data[-1].co, 'z', 2.))
    different(obj, 'shape_key_setting', lambda: setattr(unused_key, 'slider_max', 2.))
    before_copy = _fingerprint(obj)
    duplicate = mesh.copy()
    check('mesh_copy_cow_does_not_change_source_digest', _fingerprint(obj) == before_copy)
    bpy.data.meshes.remove(duplicate)
    check('mesh_copy_cleanup_does_not_change_source_digest', _fingerprint(obj) == before_copy)

    validation = cube()
    context = StagedActionContext(bpy.context.scene, bpy.context.scene.collection, objects={'validation': validation})
    mesh2 = validation.data
    for bad in (math.nan, math.inf, -math.inf, 100001., -100001.):
        mesh2.vertices[-1].co.z = bad
        check('fresh_coordinate_guard_' + repr(bad), fails(lambda: _mesh(context, validation), ValueError))
    mesh2.vertices[-1].co.z = -100000.
    check('coordinate_limit_inclusive', _mesh(context, validation) == mesh2)
    mesh2.vertices[-1].co.z = 0.
    mesh2.vertices[0].co.x = -0.
    check('coordinate_negative_zero_valid', _mesh(context, validation) == mesh2)
    # An oversized fake count is enough to prove no numeric allocation occurs.
    huge = SimpleNamespace(vertices=range(100001), edges=(), polygons=(), is_editmode=False, shape_keys=None)
    fake_context = SimpleNamespace(assert_staged=lambda _obj: None, require_private=lambda _data: huge)
    with patch('angelo_agent.action_context.np.empty', side_effect=AssertionError('Allocated before guard')):
        check('coordinate_count_guard_before_allocation', fails(lambda: _mesh(fake_context, SimpleNamespace(type='MESH', data=huge)), ValueError))

    source = cube()
    source.data.attributes.new('UnusedStale', 'FLOAT', 'POINT')
    stale(source, 'public_program_rejects_unused_attribute_edit', lambda: set_field(source.data, 'UnusedStale', 7, 'value', .5))
    stale(source, 'public_program_rejects_raw_coordinate_edit', lambda: setattr(source.data.vertices[7].co, 'x', 2.))
    source['array'] = [1, 2, 3]
    stale(source, 'public_program_rejects_custom_array_edit', lambda: source['array'].__setitem__(2, 4))
    baseline = _fingerprint(source)
    job = native.begin(bpy.context.window, 'angelo_scene_program', move_args(source, (2, 3, 4)), store=FullStore)
    result = settle(job)
    assert job.ready_to_commit and _fingerprint(source) == baseline, result
    result = job.commit()
    check('unchanged_public_program_commits_after_private_cow', result['success'] and tuple(source.location) == (2, 3, 4))
    native.cleanup_all()
    curve_shapekey_padding_regression()
    report = {'count': len(checks), 'checks': checks, 'binary_path': bpy.app.binary_path,
              'version': bpy.app.version_string, 'numeric_attribute_types': numeric_kinds,
              'paid_requests': 0, 'success': True}
    (OUT / 'results.json').write_text(json.dumps(report, indent=2, allow_nan=False))
    print('ANGELO_FINGERPRINT_PACKING_OK', json.dumps(report), flush=True)


def _patch_curve_padding(raw, needle, pad_bytes):
    """Replace the 4-byte trailing padding float right after each exact KeyBlock point prefix."""
    out = bytearray(raw)
    hits, start = 0, 0
    while True:
        pos = out.find(needle, start)
        if pos < 0:
            break
        pad_pos = pos + len(needle)
        assert pad_pos + 4 <= len(out)
        out[pad_pos:pad_pos + 4] = pad_bytes
        hits += 1
        start = pad_pos + 4
    return bytes(out), hits


def curve_shapekey_padding_regression():
    """Curve shape keys have 4-byte trailing padding floats (fp[5] BPoint, fp[11] BezTriple).

    For matched layouts (``total_curve_elems == kb->totelem``), native closure fingerprinting
    walks the owner Curve's spline layout and hashes only defined fields (coordinates, handles,
    tilt, radius), ignoring existing finite or quiet-NaN (0x7FC00000) padding bytes without
    reading them. For mismatched layouts (such as post-Join or scripted spline removal),
    Blender's ``copy_key_float3`` resamples the stored buffer in three-float groups, so native
    fingerprinting hashes all ``kb->totelem * 3`` floats natively (keeping driven Meshes on the
    native packed path under budget) and refuses non-finite values with ``VALIDATION`` naming
    the Curve key. ``BKE_keyblock_update_from_curve`` / ``BKE_keyblock_curve_data_transform``
    zero the padding slots when packing or transforming records.
    """
    cu = bpy.data.curves.new('CurvePadSource_Data', type='CURVE')
    poly = cu.splines.new('POLY')
    poly.points.add(1)
    poly.points[0].co = (11.25, 22.5, 33.75, 1.0)
    poly.points[0].tilt = 0.125
    poly.points[0].radius = 1.5
    poly.points[1].co = (12.25, 23.5, 34.75, 1.0)
    poly.points[1].tilt = 0.25
    poly.points[1].radius = 1.75
    bez = cu.splines.new('BEZIER')
    bez.bezier_points.add(1)
    bez.bezier_points[0].handle_left = (41.25, 51.5, 61.75)
    bez.bezier_points[0].co = (44.25, 55.5, 66.75)
    bez.bezier_points[0].handle_right = (47.25, 57.5, 67.75)
    bez.bezier_points[0].tilt = 0.375
    bez.bezier_points[0].radius = 2.25
    bez.bezier_points[1].handle_left = (42.25, 52.5, 62.75)
    bez.bezier_points[1].co = (45.25, 56.5, 67.75)
    bez.bezier_points[1].handle_right = (48.25, 58.5, 68.75)
    bez.bezier_points[1].tilt = 0.5
    bez.bezier_points[1].radius = 2.5
    curve_src = bpy.data.objects.new('CurvePadSource', cu)
    bpy.context.scene.collection.objects.link(curve_src)
    curve_src.shape_key_add(name='Basis', from_mix=False)
    bend = curve_src.shape_key_add(name='bend', from_mix=False)
    bend.data[1].co.z = 35.75
    bend.value = 0.75
    bpy.context.window.view_layer.update()

    clean_blend = OUT / 'curve_padding_clean.blend'
    nan_blend = OUT / 'curve_padding_nan.blend'
    bpy.data.libraries.write(str(clean_blend), {curve_src}, compress=False)
    raw = clean_blend.read_bytes()

    bp_needle = struct.pack('<5f', 11.25, 22.5, 33.75, 0.125, 1.5)
    bez_needle = struct.pack('<11f', 41.25, 51.5, 61.75, 44.25, 55.5, 66.75, 47.25, 57.5, 67.75, 0.375, 2.25)

    # Force quiet NaN bits (0x7FC00000) into fp[5] (BPoint) and fp[11] (BezTriple) on disk to model legacy saves.
    qnan = struct.pack('<I', 0x7FC00000)
    patched, bp_hits = _patch_curve_padding(raw, bp_needle, qnan)
    patched, bez_hits = _patch_curve_padding(patched, bez_needle, qnan)
    check('curve_shapekey_nan_fixture_patched', bp_hits == 2 and bez_hits == 2)
    nan_blend.write_bytes(patched)

    with bpy.data.libraries.load(str(nan_blend), link=False) as (_src, dst):
        dst.objects = ['CurvePadSource']
    nan_curve = dst.objects[0]
    nan_curve.name = 'CurvePadNanLoaded'
    bpy.context.scene.collection.objects.link(nan_curve)
    bpy.context.window.view_layer.update()

    # Require the native bridge in this native fixture; Curve key hashing must stay native,
    # never raise ValueError: non_finite on padding slots, and ignore finite padding-only edits.
    native_fp = getattr(_bpy, '_angelo_fingerprint', None)
    check('curve_native_fingerprint_bridge_available',
          native_fp is not None and hasattr(native_fp, 'program_closure_digest'))
    native_res = native_fp.program_closure_digest(nan_curve, 2000000, 256000000, 2048)
    check('curve_nan_padding_native_closure_valid',
          isinstance(native_res, tuple) and len(native_res) == 4
          and isinstance(native_res[0], str) and len(native_res[0]) == 32)

    # Mutate ONLY finite trailing padding floats (fp[5] BPoint, fp[11] BezTriple) in-place on
    # the exact same Curve key and verify the native digest is bit-for-bit unchanged.
    curve_nat_before = native_fp.program_closure_digest(curve_src, 2000000, 256000000, 2048)
    curve_fp_before = _fingerprint(curve_src)
    check('curve_finite_native_closure_before_padding_edit',
          isinstance(curve_nat_before, tuple) and len(curve_nat_before) == 4
          and curve_fp_before.startswith('xxh3c:'))
    for kb in curve_src.data.shape_keys.key_blocks:
        bp_arr = (ctypes.c_float * 6).from_address(kb.data[0].as_pointer())
        bez_arr = (ctypes.c_float * 12).from_address(kb.data[2].as_pointer())
        assert bp_arr[3] == 0.125 and bp_arr[4] == 1.5 and bp_arr[5] == 0.0, list(bp_arr)
        assert bez_arr[9] == 0.375 and bez_arr[10] == 2.25 and bez_arr[11] == 0.0, list(bez_arr)
        bp_arr[5] = 1.25
        bez_arr[11] = -3.75
    curve_nat_after = native_fp.program_closure_digest(curve_src, 2000000, 256000000, 2048)
    curve_fp_after = _fingerprint(curve_src)
    check('curve_shapekey_finite_padding_preserves_native_digest',
          curve_nat_after == curve_nat_before and curve_fp_after == curve_fp_before)

    fp_nan = _fingerprint(nan_curve)
    check('curve_nan_padding_fingerprint_succeeds', isinstance(fp_nan, str) and len(fp_nan) >= 32)
    # Real non-finite values in defined Curve key fields (tilt/handle) must still be refused.
    orig_tilt = nan_curve.data.shape_keys.key_blocks['bend'].data[0].tilt
    nan_curve.data.shape_keys.key_blocks['bend'].data[0].tilt = math.nan
    check('curve_defined_nan_field_still_refused', fails(lambda: _fingerprint(nan_curve)))
    nan_curve.data.shape_keys.key_blocks['bend'].data[0].tilt = orig_tilt
    different(nan_curve, 'curve_nan_padding_tracks_real_bpoint_tilt_edit',
              lambda: setattr(nan_curve.data.shape_keys.key_blocks['bend'].data[0], 'tilt', 0.625))
    different(nan_curve, 'curve_nan_padding_tracks_real_beztriple_handle_edit',
              lambda: setattr(nan_curve.data.shape_keys.key_blocks['bend'].data[2].handle_right, 'x', 49.5))
    bpy.context.window.view_layer.update()

    # Real staged commit on the NaN-padded Curve itself must be admitted and commit cleanly.
    job = native.begin(bpy.context.window, 'angelo_scene_program', move(bpy.context.window, nan_curve, (3.0, 4.0, 5.0)))
    settle(job)
    assert job.ready_to_commit, job.result
    res_curve = job.commit()
    check('curve_nan_padding_direct_commit_admitted',
          res_curve['success'] and tuple(round(v, 4) for v in nan_curve.location) == (3.0, 4.0, 5.0))
    native.cleanup_all()

    # Real staged commit on a Mesh whose shape-key driver targets the NaN-padded Curve's Key must also succeed.
    driven = cube()
    driven.name = 'CurvePadDrivenMesh'
    driven.shape_key_add(name='Basis', from_mix=False)
    driven.shape_key_add(name='curve_k', from_mix=False)
    fc = driven.data.shape_keys.driver_add('key_blocks["curve_k"].value')
    fc.driver.type = 'AVERAGE'
    var = fc.driver.variables.new()
    var.name = 'v0'
    var.type = 'SINGLE_PROP'
    var.targets[0].id_type = 'KEY'
    var.targets[0].id = nan_curve.data.shape_keys
    var.targets[0].data_path = 'key_blocks["bend"].value'
    bpy.context.window.view_layer.update()

    check('curve_nan_padding_driven_mesh_fingerprint_succeeds',
          isinstance(_fingerprint(driven), str) and len(_fingerprint(driven)) >= 32)
    job_drv = native.begin(bpy.context.window, 'angelo_scene_program', move(bpy.context.window, driven, (6.0, 7.0, 8.0)))
    settle(job_drv)
    assert job_drv.ready_to_commit, job_drv.result
    res_drv = job_drv.commit()
    check('curve_nan_padding_driven_mesh_commit_admitted',
          res_drv['success'] and tuple(round(v, 4) for v in driven.location) == (6.0, 7.0, 8.0))
    native.cleanup_all()

    # Scale regression: 30,000-vertex mesh with 12 shape-key blocks and an AVERAGE driver reading a legacy Curve key
    # (both finite-padded and quiet-NaN-padded) through production scene revisions must stay native and under budget.
    big_mesh_data = bpy.data.meshes.new('CurveScale30k_Mesh')
    bm = bmesh.new()
    try:
        bmesh.ops.create_grid(bm, x_segments=149, y_segments=199, size=1.0)
        bm.to_mesh(big_mesh_data)
    finally:
        bm.free()
    assert len(big_mesh_data.vertices) == 30000, len(big_mesh_data.vertices)
    big_obj = bpy.data.objects.new('CurveScale30k', big_mesh_data)
    bpy.context.scene.collection.objects.link(big_obj)
    big_obj.shape_key_add(name='Basis', from_mix=False)
    for idx in range(1, 12):
        kb = big_obj.shape_key_add(name='key_%02d' % idx, from_mix=False)
        kb.data[0].co.z = 0.01 * idx
    fc_big = big_obj.data.shape_keys.driver_add('key_blocks["key_01"].value')
    fc_big.driver.type = 'AVERAGE'
    var_big = fc_big.driver.variables.new()
    var_big.name = 'v0'
    var_big.type = 'SINGLE_PROP'
    var_big.targets[0].id_type = 'KEY'
    var_big.targets[0].id = curve_src.data.shape_keys
    var_big.targets[0].data_path = 'key_blocks["bend"].value'
    bpy.context.window.view_layer.update()

    job_big = native.begin(bpy.context.window, 'angelo_scene_program', move(bpy.context.window, big_obj, (1.0, 2.0, 3.0)))
    settle(job_big)
    assert job_big.ready_to_commit, job_big.result
    res_big = job_big.commit()
    check('curve_30k_12key_finite_commit_admitted',
          res_big['success'] and tuple(round(v, 4) for v in big_obj.location) == (1.0, 2.0, 3.0))
    big_nat = native_fp.program_closure_digest(big_obj, 2000000, 256000000, 2048)
    check('curve_30k_12key_finite_stays_native_under_budget',
          isinstance(big_nat, tuple) and len(big_nat) == 4 and big_nat[2] <= 2000000)
    check('curve_30k_12key_finite_fingerprint_native', _fingerprint(big_obj).startswith('xxh3c:'))
    native.cleanup_all()

    # Same 30k-vertex x 12-key mesh reading the quiet-NaN-padded legacy Curve key.
    var_big.targets[0].id = nan_curve.data.shape_keys
    bpy.context.window.view_layer.update()
    job_big_nan = native.begin(bpy.context.window, 'angelo_scene_program', move(bpy.context.window, big_obj, (4.0, 5.0, 6.0)))
    settle(job_big_nan)
    assert job_big_nan.ready_to_commit, job_big_nan.result
    res_big_nan = job_big_nan.commit()
    check('curve_30k_12key_nan_commit_admitted',
          res_big_nan['success'] and tuple(round(v, 4) for v in big_obj.location) == (4.0, 5.0, 6.0))
    big_nan_nat = native_fp.program_closure_digest(big_obj, 2000000, 256000000, 2048)
    check('curve_30k_12key_nan_stays_native_under_budget',
          isinstance(big_nan_nat, tuple) and len(big_nan_nat) == 4 and big_nan_nat[2] <= 2000000)
    check('curve_30k_12key_nan_fingerprint_native', _fingerprint(big_obj).startswith('xxh3c:'))
    native.cleanup_all()

    # Post-Join scale regression: Object-Mode Join appends splines to the driver's Curve while
    # leaving kb->totelem unchanged (totelem < total_curve_elems). Because Blender's
    # copy_key_float3 resamples mismatched key buffers in three-float groups, native hashing reads
    # all kb->totelem * 3 floats natively (keeping the 30k x 12-key Mesh on the native packed path
    # under budget): finite padding commits with finite evaluated geometry, while NaN padding in
    # Basis (which Blender resamples into an evaluated NaN coordinate) is refused with VALIDATION
    # naming the Curve key.
    def _evaluated_verts(obj):
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        try:
            return [tuple(v.co) for v in mesh.vertices]
        finally:
            eval_obj.to_mesh_clear()

    def _make_join_curve(name):
        extra_cu = bpy.data.curves.new(name + '_Data', type='CURVE')
        extra_bez = extra_cu.splines.new('BEZIER')
        extra_bez.bezier_points.add(1)
        extra_bez.bezier_points[0].co = (1.0, 2.0, 3.0)
        extra_bez.bezier_points[1].co = (4.0, 5.0, 6.0)
        extra_poly = extra_cu.splines.new('POLY')
        extra_poly.points.add(1)
        extra_poly.points[0].co = (7.0, 8.0, 9.0, 1.0)
        extra_poly.points[1].co = (10.0, 11.0, 12.0, 1.0)
        extra_obj = bpy.data.objects.new(name, extra_cu)
        bpy.context.scene.collection.objects.link(extra_obj)
        return extra_obj

    # Post-Join on the quiet-NaN-padded legacy Curve: Blender's copy_key_float3 resamples Basis
    # fp[5] NaN into an evaluated Curve coordinate, so bind must refuse with VALIDATION naming
    # the Curve key (and NOT LIMIT_EXCEEDED).
    join_extra_nan = _make_join_curve('CurveJoinExtraNan')
    with bpy.context.temp_override(
        active_object=nan_curve,
        object=nan_curve,
        selected_objects=[nan_curve, join_extra_nan],
        selected_editable_objects=[nan_curve, join_extra_nan],
    ):
        join_nan_res = bpy.ops.object.join()
    check('curve_nan_object_mode_join_finished', join_nan_res == {'FINISHED'})
    var_big.targets[0].id = nan_curve.data.shape_keys
    bpy.context.window.view_layer.update()
    nan_join_eval_verts = _evaluated_verts(nan_curve)
    check('curve_post_join_nan_produces_evaluated_nan_coord',
          any(not math.isfinite(c) for co in nan_join_eval_verts for c in co))
    job_big_join_nan = native.begin(bpy.context.window, 'angelo_scene_program', move(bpy.context.window, big_obj, (8.0, 9.0, 10.0)))
    settle(job_big_join_nan)
    assert not job_big_join_nan.ready_to_commit, job_big_join_nan.result
    nan_err = job_big_join_nan.result
    check('curve_30k_12key_post_join_nan_refused_validation',
          nan_err.get('error_code') == 'VALIDATION'
          and nan_curve.data.shape_keys.name in nan_err.get('error', '')
          and 'Basis' in nan_err.get('error', ''))
    native.cleanup_all()

    join_extra = _make_join_curve('CurveJoinExtra')
    with bpy.context.temp_override(
        active_object=curve_src,
        object=curve_src,
        selected_objects=[curve_src, join_extra],
        selected_editable_objects=[curve_src, join_extra],
    ):
        join_res = bpy.ops.object.join()
    check('curve_object_mode_join_finished', join_res == {'FINISHED'})
    var_big.targets[0].id = curve_src.data.shape_keys
    bpy.context.window.view_layer.update()
    check('curve_post_join_totelem_prefix_smaller_than_splines',
          len(curve_src.data.splines) == 4
          and len(curve_src.data.shape_keys.key_blocks['bend'].data) == 4)

    job_big_join = native.begin(bpy.context.window, 'angelo_scene_program', move(bpy.context.window, big_obj, (7.0, 8.0, 9.0)))
    settle(job_big_join)
    assert job_big_join.ready_to_commit, job_big_join.result
    res_big_join = job_big_join.commit()
    check('curve_30k_12key_post_join_commit_admitted',
          res_big_join['success'] and tuple(round(v, 4) for v in big_obj.location) == (7.0, 8.0, 9.0))
    join_curve_verts = _evaluated_verts(curve_src)
    join_mesh_verts = _evaluated_verts(big_obj)
    check('curve_30k_12key_post_join_evaluated_curve_finite',
          len(join_curve_verts) > 0 and all(math.isfinite(c) for co in join_curve_verts for c in co))
    check('curve_30k_12key_post_join_evaluated_mesh_finite',
          len(join_mesh_verts) == 30000 and all(math.isfinite(c) for co in join_mesh_verts for c in co))
    big_join_nat = native_fp.program_closure_digest(big_obj, 2000000, 256000000, 2048)
    check('curve_30k_12key_post_join_stays_native_under_budget',
          isinstance(big_join_nat, tuple) and len(big_join_nat) == 4 and big_join_nat[2] <= 2000000)
    check('curve_30k_12key_post_join_fingerprint_native', _fingerprint(big_obj).startswith('xxh3c:'))
    # In a mismatched post-Join buffer Blender resamples Basis fp[5] as a real coordinate, so
    # editing Basis fp[5] must return a valid native digest that differs from before (and editing
    # any defined field in the joined Curve's stored key must also update the native digest).
    join_basis_arr = (ctypes.c_float * 6).from_address(curve_src.data.shape_keys.key_blocks['Basis'].data[0].as_pointer())
    join_basis_arr[5] = 9.5
    big_join_nat_after_pad = native_fp.program_closure_digest(big_obj, 2000000, 256000000, 2048)
    check('curve_30k_12key_post_join_tracks_resampled_pad_slot',
          isinstance(big_join_nat_after_pad, tuple) and len(big_join_nat_after_pad) == 4
          and big_join_nat_after_pad[2] <= 2000000
          and big_join_nat_after_pad[0] != big_join_nat[0])
    different(big_obj, 'curve_30k_12key_post_join_tracks_stored_key_edit',
              lambda: setattr(curve_src.data.shape_keys.key_blocks['bend'].data[0], 'tilt', 0.875))
    check('curve_30k_12key_post_join_after_edit_stays_native', _fingerprint(big_obj).startswith('xxh3c:'))
    native.cleanup_all()

    # Scripted spline-removal mismatch (totelem > total_curve_elems): hashed natively as three-float
    # groups so the 30k x 12-key Mesh stays on the native packed path under budget when finite.
    var_big.targets[0].id = curve_src.data.shape_keys
    while len(curve_src.data.splines) > 1:
        curve_src.data.splines.remove(curve_src.data.splines[-1])
    bpy.context.window.view_layer.update()
    job_big_mis = native.begin(bpy.context.window, 'angelo_scene_program', move(bpy.context.window, big_obj, (10.0, 11.0, 12.0)))
    settle(job_big_mis)
    assert job_big_mis.ready_to_commit, job_big_mis.result
    res_big_mis = job_big_mis.commit()
    check('curve_30k_12key_non_prefix_mismatch_commit_admitted',
          res_big_mis['success'] and tuple(round(v, 4) for v in big_obj.location) == (10.0, 11.0, 12.0))
    mis_curve_verts = _evaluated_verts(curve_src)
    check('curve_30k_12key_non_prefix_mismatch_evaluated_curve_finite',
          len(mis_curve_verts) > 0 and all(math.isfinite(c) for co in mis_curve_verts for c in co))
    big_mis_nat = native_fp.program_closure_digest(big_obj, 2000000, 256000000, 2048)
    check('curve_30k_12key_non_prefix_mismatch_stays_native_under_budget',
          isinstance(big_mis_nat, tuple) and len(big_mis_nat) == 4 and big_mis_nat[2] <= 2000000)
    check('curve_30k_12key_non_prefix_mismatch_fingerprint_native', _fingerprint(big_obj).startswith('xxh3c:'))
    different(big_obj, 'curve_30k_12key_non_prefix_mismatch_tracks_key_edit',
              lambda: setattr(curve_src.data.shape_keys.key_blocks['bend'].data[0], 'tilt', 0.9375))
    native.cleanup_all()

    # Verify both Basis and bend KeyBlocks also had zeroed fp[5] / fp[11] padding in the newly written save.
    bp_pads, bez_pads = [], []
    for needle, bucket in ((bp_needle, bp_pads), (bez_needle, bez_pads)):
        pos = 0
        while True:
            idx = raw.find(needle, pos)
            if idx < 0:
                break
            bucket.append(raw[idx + len(needle):idx + len(needle) + 4])
            pos = idx + len(needle) + 4
    check('curve_shapekey_new_save_zeroes_bpoint_padding',
          len(bp_pads) == 2 and all(pad == b'\x00\x00\x00\x00' for pad in bp_pads))
    check('curve_shapekey_new_save_zeroes_beztriple_padding',
          len(bez_pads) == 2 and all(pad == b'\x00\x00\x00\x00' for pad in bez_pads))


def fails(function, expected=ProgramError):
    try:
        function()
    except expected:
        return True
    return False


if __name__ == '__main__':
    main()
