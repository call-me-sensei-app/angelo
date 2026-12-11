# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Existing-object staged effects, pointer settings, local rollback and real Undo.

Use the exact Angelo binary with --factory-startup (GUI, not --background).
No provider process, account, user project, builds or paid calls are used.
Stated limit (the anim_layer cases): layer snapshots round key coordinates and influence to six decimal places and
cover Bezier handle coordinates through sampled playback only; Merge All compares playback at whole-frame bake
samples, including both scene margins.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import contextlib
import json
import math
import os
import sys
import tempfile
import traceback
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import bpy

assert '--factory-startup' in sys.argv and not bpy.app.background
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get('ANGELO_QA_DIR') or Path(tempfile.gettempdir(), 'angelo-program-commit-effects'))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT='1', ANGELO_CONNECTIONS_DIR=str(OUT/'accounts'),
                  ANGELO_STATE_DIR=str(OUT/'state'))
sys.path.insert(0, str(ROOT/'scripts/addons_core'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import native_programs as native, scene_queries as queries
from angelo_agent import scene_settings  # noqa: E402
from angelo_agent import program_commit, stage_links
from angelo_agent.action_catalog import OPERATION_SCHEMAS
from program_qa_helpers import args_for, FullStore, no_stages, checked_settings_commit
import program_commit_waves_cases as waves_cases  # noqa: E402  The Waves typed operations' cases.

STORAGE_MODE = os.environ.get('ANGELO_QA_STAGE_STORAGE', 'native')
assert STORAGE_MODE in {'native', 'file'}
report = {'binary': bpy.app.binary_path, 'storage': STORAGE_MODE, 'checks': {}, 'cases': {}, 'paid_requests': 0}
seen = set()


def check(name, value, detail=None):
    report['checks'][name] = bool(value)
    if detail is not None and not value:
        report.setdefault('details', {})[name] = detail   # What the check looked for, in the report (ask-why).
    assert value, (name, detail) if detail is not None else name


def settle(job):
    for _ in range(200):
        result = job.poll()
        assert not result.get('error'), result
        if result.get('final') or result.get('ready_to_commit'):
            job.qa_poll_count = _ + 1
            return result
    raise AssertionError('Job did not settle')


def vector(value):
    return [round(float(item), 6) for item in value]


def curves(action):
    if action is None:
        return []
    return [curve for layer in action.layers for strip in layer.strips
            for bag in getattr(strip, 'channelbags', []) for curve in bag.fcurves]


NODE_BASE_PROPERTIES = {prop.identifier for prop in bpy.types.Node.bl_rna.properties}


def node_settings(node):
    """A node's own enum settings (a Voronoi node's feature, a Math node's operation), its unlinked colour and vector
    inputs (a Mix node's palette) and a colour ramp's stops, which decide what the node computes."""
    settings = []
    for prop in node.bl_rna.properties:
        if prop.type == 'ENUM' and not prop.is_readonly and prop.identifier not in NODE_BASE_PROPERTIES:
            value = getattr(node, prop.identifier)
            settings.append([prop.identifier, sorted(value) if isinstance(value, set) else value])
    for socket in node.inputs:
        if socket.type in {'RGBA', 'VECTOR'} and not socket.is_linked and hasattr(socket, 'default_value'):
            settings.append(['input:' + socket.identifier, [round(v, 5) for v in socket.default_value]])
    ramp = getattr(node, 'color_ramp', None)
    if ramp is not None:
        settings.append(['ramp', ramp.interpolation,
                         [[round(e.position, 5), [round(v, 5) for v in e.color]] for e in ramp.elements]])
    return sorted(settings, key=repr)


def graph(tree):
    """A node tree's nodes (name, type, frame, mute, label, hide, own enum settings, value inputs) and links, by name."""
    if tree is None:
        return None
    nodes = sorted([node.name, node.bl_idname, node.parent.name if node.parent else None, node.mute, node.label, node.hide,
                    node_settings(node),
                    [round(socket.default_value, 5) for socket in node.inputs if socket.type == 'VALUE' and not socket.is_linked]]
                   for node in tree.nodes)
    links = sorted([link.from_node.name, link.from_socket.identifier, link.to_node.name, link.to_socket.identifier,
                    link.is_muted] for link in tree.links)
    return [nodes, links]


def stage_reference_uid(value):
    """The live ID's session UID recorded on a staged reference copy or stand-in, else None."""
    if value is None or not hasattr(value, 'get'):
        return None
    for marker in (stage_links.REFERENCE, stage_links.REFERENCE_STAND_IN):
        uid = value.get(marker)
        if uid is not None:
            return int(uid)
    return None


def live_id(value, sources=None, owned=(), created=()):
    """The live ID a staged reference copy or stand-in stands for (via ``stage_links.SOURCES``), else ``value``."""
    if value is None or not sources or value.as_pointer() in created:
        return value
    uid = stage_reference_uid(value)
    if uid is None:
        return value
    collection_name, name = sources.get(str(uid), (None, None))
    items = getattr(bpy.data, collection_name, None) if collection_name else None
    if items is None:
        return value
    found = items.get(name) if name is not None else None
    if found is not None and int(found.session_uid) == uid and found.as_pointer() not in owned:
        return found
    return next((item for item in items if int(item.session_uid) == uid and item.as_pointer() not in owned), value)


def id_ref(value, references, sources=None, owned=(), created=(), owner=None):
    """An ID by what it stands for: the snapshotted ``owner`` object's own data or shape Key by its relationship
    to ``owner`` (so a linked-duplicate split to ``FaceMesh.001`` matches staged ``self:data`` while a stale link
    back to the original shared ``FaceMesh`` does not), another staged copy of a bound object or data by its
    original's name, a marked reference copy or stand-in by the live ID resolved through ``stage_links.SOURCES``,
    and any other shape Key (a staged Key and the live Key after commit are different IDs) by its owner (a mesh,
    lattice or curve), resolved the same way."""
    if value is None:
        return None
    own_data = getattr(owner, 'data', None) if owner is not None else None
    own_key = getattr(own_data, 'shape_keys', None) if own_data is not None else None
    if own_data is not None and value.as_pointer() == own_data.as_pointer():
        return 'self:data'
    if own_key is not None and value.as_pointer() == own_key.as_pointer():
        return 'self:key'
    if isinstance(value, bpy.types.Key) and value.user is not None:
        if own_data is not None and value.user.as_pointer() == own_data.as_pointer():
            return 'self:key'
    if value.as_pointer() in references:
        return references[value.as_pointer()]
    value = live_id(value, sources, owned, created)
    if isinstance(value, bpy.types.Key) and value.user is not None:
        key_owner = live_id(value.user, sources, owned, created)
        if own_data is not None and key_owner.as_pointer() == own_data.as_pointer():
            return 'self:key'
        return 'key:' + references.get(value.user.as_pointer(), key_owner.name)
    return value.name


def stage_reference_context(stage):
    """Read-only reference-resolution context for a staged snapshot: (bound_map, sources, owned, created).

    Known limit (file-backed comparison): bundle hydration (``program_stage_bundle.py``) constructs a fresh
    ``StagedActionContext`` with an empty ``created_ids`` list, so the ``created`` exclusion for kernel-copied
    IDs that inherit a reference marker is unproven through file hydration and is verified via host comparator
    tests supplying ``created`` directly.
    """
    mapping = {obj.as_pointer(): stage.originals[handle].name for handle, obj in stage.objects.items()}
    mapping.update({obj.data.as_pointer(): stage.originals[handle].data.name for handle, obj in stage.objects.items()
                    if obj.data is not None and stage.originals[handle].data is not None})
    sources = (getattr(stage, 'extras', None) or {}).get(stage_links.SOURCES, {})
    owned = {block.as_pointer() for block in stage_links._blocks(stage)}
    created_blocks = getattr(stage, 'created_ids', None)
    if created_blocks is None:
        created_blocks = getattr(getattr(stage, 'context', None), 'created_ids', ())
    created = {block.as_pointer() for block in (created_blocks or ()) if block is not None}
    return mapping, sources, owned, created


def slot_curves(action, slot):
    """The F-Curves of ``slot`` on ``action`` (Blender 5 layered channelbags); empty when ``slot`` is unassigned."""
    if action is None or slot is None:
        return []
    result = []
    for layer in action.layers:
        for strip in layer.strips:
            bag = strip.channelbag(slot) if hasattr(strip, 'channelbag') else None
            if bag is not None:
                result.extend(bag.fcurves)
    return result


def keyframe_signature(key):
    """Everything on a keyframe that decides interpolation between keys, including easing parameters
    (``back`` overshoot for BACK; ``amplitude`` and ``period`` for ELASTIC).

    Known limit: fields such as ``easing``, Bézier handles, ``back``, ``amplitude`` and ``period`` are compared
    verbatim even on segments whose interpolation mode ignores them (e.g., LINEAR or CONSTANT).
    """
    return [*vector(key.co), key.interpolation, key.easing,
            *vector(key.handle_left), *vector(key.handle_right),
            key.handle_left_type, key.handle_right_type,
            round(float(getattr(key, 'back', 0.0)), 6),
            round(float(getattr(key, 'amplitude', 0.0)), 6),
            round(float(getattr(key, 'period', 0.0)), 6)]


def curve_signature(curve):
    """Everything on an F-Curve that decides playback (modifier types only, not their settings)."""
    return [curve.data_path, curve.array_index, curve.mute, curve.extrapolation,
            [m.type for m in curve.modifiers],
            [keyframe_signature(key) for key in curve.keyframe_points]]


def action_content(action, slot):
    """An Action's assigned slot by what it plays (that slot's curves, including interpolation, easing and handles),
    not the Action's name (a staged copy is published renamed)."""
    if action is None:
        return None
    return sorted(curve_signature(curve) for curve in slot_curves(action, slot))


def nla_strip_signature(strip):
    """Everything on an NLA strip that decides playback: assigned slot curves, frame and action ranges, timing,
    blend mode/extrapolation, blend-in/blend-out/auto-blend, animated influence/time controls and values, strip
    control F-Curves, and strip modifier types (modifier types only, not their settings)."""
    slot = getattr(strip, 'action_slot', None)
    return [strip.name, strip.type, strip.mute,
            action_content(strip.action, slot),
            getattr(slot, 'identifier', None),
            round(strip.frame_start, 5), round(strip.frame_end, 5),
            round(getattr(strip, 'action_frame_start', 0.0), 5),
            round(getattr(strip, 'action_frame_end', 0.0), 5),
            round(getattr(strip, 'scale', 1.0), 5),
            round(getattr(strip, 'repeat', 1.0), 5),
            bool(getattr(strip, 'use_reverse', False)),
            strip.blend_type, strip.extrapolation,
            round(getattr(strip, 'blend_in', 0.0), 5),
            round(getattr(strip, 'blend_out', 0.0), 5),
            bool(getattr(strip, 'use_auto_blend', False)),
            bool(getattr(strip, 'use_animated_influence', False)),
            round(strip.influence, 5),
            bool(getattr(strip, 'use_animated_time', False)),
            bool(getattr(strip, 'use_animated_time_cyclic', False)),
            round(getattr(strip, 'strip_time', 0.0), 5),
            sorted(curve_signature(curve) for curve in getattr(strip, 'fcurves', ())),
            [m.type for m in getattr(strip, 'modifiers', ())]]


def snapshot(obj, references=None, sources=None, owned=(), created=()):
    if obj is None:
        return None
    references = references or {}
    ref = lambda value: id_ref(value, references, sources, owned, created, owner=obj)
    value = {'type': obj.type, 'mode': obj.rotation_mode, 'location': vector(obj.location),
             'euler': vector(obj.rotation_euler), 'quaternion': vector(obj.rotation_quaternion),
             'axis_angle': vector(obj.rotation_axis_angle), 'scale': vector(obj.scale),
             'matrix': [vector(row) for row in obj.matrix_world], 'parent': ref(obj.parent),
             'parent_type': obj.parent_type, 'parent_bone': obj.parent_bone,
             'groups': [group.name for group in obj.vertex_groups],
             'modifiers': [{'name': mod.name, 'type': mod.type, 'object': ref(getattr(mod, 'object', None)),
                            'node_group': sorted(node.bl_idname for node in mod.node_group.nodes) if getattr(mod, 'node_group', None) else None,
                            'graph': graph(getattr(mod, 'node_group', None)),
                            'width': round(mod.width, 6) if hasattr(mod, 'width') else None,
                            'axes': list(mod.use_axis) if hasattr(mod, 'use_axis') else None}
                           for mod in obj.modifiers],
             'constraints': [{'name': con.name, 'type': con.type, 'target': ref(getattr(con, 'target', None)),
                              'influence': con.influence} for con in obj.constraints],
             'action': [[curve.data_path, curve.array_index,
                         [[*vector(key.co), key.interpolation] for key in curve.keyframe_points]]
                        for curve in curves(obj.animation_data.action if obj.animation_data else None)],
             'particles': [[psys.name, psys.seed, psys.settings.type, psys.settings.count,
                            round(psys.settings.hair_length, 6), psys.settings.render_type,
                            ref(psys.settings.instance_object)] for psys in getattr(obj, 'particle_systems', ())]}
    if obj.type == 'MESH':
        value.update(vertices=[vector(vertex.co) for vertex in obj.data.vertices],
                     edges=sorted(sorted(edge.vertices) for edge in obj.data.edges),
                     faces=[[list(face.vertices), face.material_index, face.use_smooth] for face in obj.data.polygons],
                     uv={layer.name: [vector(corner.uv) for corner in layer.data] for layer in obj.data.uv_layers},
                     weights=[[[obj.vertex_groups[group.group].name, round(group.weight, 6)] for group in vertex.groups]
                              for vertex in obj.data.vertices],
                     materials=[None if slot.material is None else [slot.link, vector(slot.material.diffuse_color),
                                sorted(node.bl_idname for node in slot.material.node_tree.nodes),
                                graph(slot.material.node_tree)] for slot in obj.material_slots])
        keys = obj.data.shape_keys
        if keys is not None:   # Shape keys: each block's state, shape and the keys' own animation and drivers.
            value['active_shape_key'] = [obj.active_shape_key_index,
                                         obj.active_shape_key.name if obj.active_shape_key else None]
            anim = keys.animation_data
            slot = getattr(anim, 'action_slot', None) if anim else None
            value['shape_keys'] = {
                'blocks': [[block.name, round(block.value, 6), block.mute, block.relative_key.name,
                            round(block.slider_min, 6), round(block.slider_max, 6),
                            [vector(point.co) for point in block.data]] for block in keys.key_blocks],
                'action': sorted(curve_signature(curve) for curve in slot_curves(anim.action, slot)) if anim else [],
                'nla': [[track.name, track.mute, [nla_strip_signature(strip) for strip in track.strips]]
                        for track in (anim.nla_tracks if anim else ())],
                'action_slot': slot.identifier if slot is not None else None,
                # Everything that decides a driver's value; its targets by identity (id_ref: own data/Key by
                # relationship to ``obj``, staged copies/reference copies by what they stand for).
                'drivers': sorted(([curve.data_path, curve.mute, curve.driver.type, curve.driver.expression,
                                   curve.driver.use_self, [m.type for m in curve.modifiers],
                                   [keyframe_signature(key) for key in curve.keyframe_points],
                                   [[variable.name, variable.type,
                                     [[target.id_type, ref(target.id), target.data_path,
                                       target.transform_type, target.transform_space, target.rotation_mode,
                                       target.bone_target] for target in variable.targets]]
                                    for variable in curve.driver.variables]]
                                   for curve in (anim.drivers if anim else ())), key=repr)}
    if obj.type == 'ARMATURE':
        value['bones'] = [[bone.name, vector(bone.head_local), vector(bone.tail_local),
                           bone.parent.name if bone.parent else None, vector(bone.matrix_local.col[2]),
                           bone.use_deform, bone.bbone_segments] for bone in obj.data.bones]
        value['pose'] = [[bone.name, bone.rotation_mode, vector(bone.location), vector(bone.rotation_quaternion),
                          vector(bone.rotation_euler), vector(bone.scale), round(bone.ik_stretch, 6)]
                         for bone in obj.pose.bones]
    if obj.type in {'CAMERA', 'LIGHT'}:
        from angelo_agent.action_camera_light import object_settings
        settings = next(iter(object_settings(obj).values()))
        value['data_settings'] = {key: vector(item) if isinstance(item, list) else round(item, 6) if isinstance(item, float) else item
                                  for key, item in settings.items()}
    return value


class EffectCommit(bpy.types.Operator):
    bl_idname = 'angelo.commit_effects_qa'
    bl_label = 'Commit validated effects QA'
    bl_options = {'REGISTER', 'UNDO'}
    program_id: bpy.props.StringProperty()

    def execute(self, context):
        result = native.commit_job(self.program_id, context.window)
        report['last_result'] = result
        return {'FINISHED'} if result.get('success') else {'CANCELLED'}


def commit_effects(job):
    from angelo_agent.program_preimages import written_settings

    if written_settings(job.program):
        return {'FINISHED'} if checked_settings_commit(job).get('success') else {'CANCELLED'}
    return bpy.ops.angelo.commit_effects_qa('EXEC_DEFAULT', True, program_id=job.id)


@contextlib.contextmanager
def staged_snapshot(job, native_expected):
    """Read expected values without silently switching the native commit to a file.

    Production job_context intentionally materializes an immutable file copy.
    The native audit instead resumes and re-suspends the actual stage read-only,
    preserving the ownership route being tested. Run a separate process with
    test_blender_program_commit_file.py to exercise and compare the original path.
    """
    if not native_expected:
        with native.job_context(job.id) as stage:
            yield stage
        return
    assert job.stage.native_owner is not None, 'Native fixture unexpectedly used file fallback'
    job.stage = job.backend.resume_stage(job.stage)
    try:
        yield job.stage
    finally:
        job.stage = job.backend.suspend_stage(job.stage)


def execute_case(label, operations, *, target='Cube', writes=(), reads=(), checks=(), intended=None,
                 file_fallback=False, intended_after_redo=False, restored=None):
    """``intended(target)`` checks the declared effect after commit (and after Redo with ``intended_after_redo``);
    ``restored()`` checks state beyond the target (another object the program created) after Undo."""
    window = bpy.context.window_manager.windows[0]
    names = [obj.name for obj in writes]
    before = snapshot(window.scene.objects.get(target))
    fingerprints = [native._fingerprint(obj) for obj in [*writes, *reads]]
    bpy.ops.ed.undo_push(message='Commit effect baseline ' + label)
    value = args_for(window, operations, writes=writes, reads=reads, checks=checks, store=FullStore())
    job = native.begin(window, 'angelo_scene_program', value, store=FullStore())
    intent = settle(job)
    check(label + '_ready_without_live_effects', intent.get('ready_to_commit') and no_stages() and
          [native._fingerprint(obj) for obj in [*writes, *reads]] == fingerprints)
    native_expected = STORAGE_MODE == 'native' and not file_fallback
    check(label + '_uses_expected_storage', (job.stage.native_owner is not None) == native_expected)
    with staged_snapshot(job, native_expected) as stage:
        mapping, sources, owned, created = stage_reference_context(stage)
        obj = next((obj for handle, obj in stage.objects.items() if stage.originals[handle].name == target),
                   stage.scene.objects.get(target))
        expected = snapshot(obj, mapping, sources, owned, created)
    native_commit = job.stage.native_owner is not None
    check(label + '_commits_through_requested_storage', native_commit == native_expected)
    result = commit_effects(job)
    actual = snapshot(window.scene.objects.get(target))
    report['cases'][label] = {'expected': expected, 'actual': actual, 'result': job.result.get('status'),
                              'native_commit': native_commit, 'poll_count': job.qa_poll_count}
    check(label + '_commits_staged_effects', 'FINISHED' in result and job.result['success'] and actual == expected and no_stages())
    if intended:
        check(label + '_requested_live_effect', intended(window.scene.objects[target]))
    bpy.ops.ed.undo()
    queries.invalidate()
    window = bpy.context.window_manager.windows[0]
    check(label + '_one_undo_restores_original', snapshot(window.scene.objects.get(target)) == before and no_stages())
    if restored:
        check(label + '_one_undo_restores_the_rest', restored())
    bpy.ops.ed.redo()
    queries.invalidate()
    window = bpy.context.window_manager.windows[0]
    check(label + '_one_redo_restores_all_effects', snapshot(window.scene.objects.get(target)) == expected and no_stages())
    if intended and intended_after_redo:
        check(label + '_redo_keeps_the_requested_effect', intended(window.scene.objects[target]))
    bpy.ops.ed.undo()
    queries.invalidate()
    seen.update(operation['kind'] for operation in operations)


def wrapped_kinds_ready():
    """Before a case runs a wrapped kind (body_pose, rig_retarget, anime_*, ...): a wrapped kind runs only an operator
    the add-on's own registration sealed (wrapped_op_seal: else NOT_SEALED), and this suite registers only what it
    needs, so the add-on is enabled once, on the first such case, and the seal is checked. Native cases before it run
    exactly as they did."""
    import addon_utils
    from angelo_agent import wrapped_op_seal
    if not wrapped_op_seal.sealed():
        addon_utils.enable('angelo_agent', default_set=False, persistent=False)
        queries.invalidate()
    check('wrapped_kinds_sealed', bool(wrapped_op_seal.sealed()), {'sealed': sorted(wrapped_op_seal.sealed())})


def cube():
    return bpy.context.window_manager.windows[0].scene.objects['Cube']


def handle(obj):
    return queries.object_handle(obj)


def op(kind, target, parameters):
    return {'kind': kind, 'target': target, 'parameters': parameters}


def rotations():
    for mode in ('QUATERNION', 'AXIS_ANGLE', 'ZYX'):
        source = cube()
        source.rotation_mode = mode
        source.rotation_quaternion = (1, 0, 0, 0)
        source.rotation_axis_angle = (0, 0, 1, 0)
        source.rotation_euler = (0, 0, 0)
        bpy.context.window_manager.windows[0].view_layer.update()
        h = handle(source)
        operations = [op('keyframe_insert', h, {'property':'rotation_euler', 'value':[0,0,math.pi/2], 'frame':1})]
        checks = [{'kind':'transform', 'target':h, 'property':'rotation_euler', 'expected':[0,0,math.pi/2], 'tolerance':.00001}]
        execute_case('euler_key_from_' + mode, operations, writes=[source], checks=checks,
                     intended=lambda obj: obj.rotation_mode == 'XYZ' and abs(obj.matrix_world[0][0]) < .00001)
    for property_name, value in (('location', [2,3,4]), ('scale', [1.5,2,2.5])):
        source = cube()
        source.rotation_mode = 'QUATERNION'
        execute_case('key_' + property_name, [op('keyframe_insert', handle(source), {'property':property_name, 'value':value, 'frame':1})],
                     writes=[source], intended=lambda obj: obj.rotation_mode == 'QUATERNION')


def mesh_and_material_effects():
    for kind, params in (
        ('transform', {'location':[1,2,3], 'rotation':[.1,.2,.3], 'scale':[1.2,1.3,1.4]}),
        ('mesh_extrude', {'face_indices':[0], 'translation':[0,0,.2]}),
        ('mesh_inset', {'face_indices':[0], 'thickness':.1}),
        ('mesh_bevel', {'edge_indices':[0], 'offset':.03}),
        ('mesh_merge_by_distance', {'vertex_indices':[0,1], 'distance':.001}),
        ('mesh_recalculate_normals', {}),
        ('uv_project', {'uv_map':'Commit projected UV'}),
        ('uv_unwrap', {'uv_map':'Commit unwrapped UV'}),
        ('material_principled', {'name':'Commit material', 'inputs':{'Base Color':[.2,.3,.4,1], 'Roughness':.23}}),
        ('shader_nodes', {'name':'Commit shader', 'nodes':[{'id':'shader','type':'BSDF_PRINCIPLED'}, {'id':'out','type':'OUTPUT_MATERIAL'}],
                          'links':[{'from_node':'shader','from_socket':'BSDF','to_node':'out','to_socket':'Surface'}]})):
        source = cube()
        if kind == 'mesh_merge_by_distance':
            source.data.vertices[1].co = source.data.vertices[0].co
            source.data.update()
        execute_case(kind, [op(kind, handle(source), params)], writes=[source])
    # The bend cuts even slices along X, then lifts the middle by rise; the ends stay where they were.
    execute_case('mesh_bend', [op('mesh_bend', handle(cube()), {'rise': .2, 'axis': 'X', 'segments': 4})],
                 writes=[cube()], intended=lambda obj: bent(obj, .2))


def bent(obj, rise):
    top = [v.co for v in obj.data.vertices if v.co.z > 0]
    middle = max(co.z for co in top if abs(co.x) < 1e-4)
    ends = [co.z for co in top if abs(abs(co.x) - 1) < 1e-4]
    return abs(middle - (1 + rise)) < 1e-4 and ends and all(abs(z - 1) < 1e-4 for z in ends)


def pointer_effects():
    window = bpy.context.window_manager.windows[0]
    source = cube()
    operand = source.copy(); operand.data = source.data.copy(); operand.name = 'Commit operand'
    window.scene.collection.objects.link(operand)
    operand.location = (.5, 0, 0)
    execute_case('boolean_add', [op('modifier_add', handle(source), {'type':'BOOLEAN', 'name':'Commit Boolean',
                 'settings':{'operand':handle(operand), 'operation':'UNION'}})], writes=[source], reads=[operand],
                 intended=lambda obj: obj.modifiers['Commit Boolean'].object == bpy.context.window_manager.windows[0].scene.objects['Commit operand'])
    source, operand = cube(), bpy.context.window_manager.windows[0].scene.objects['Commit operand']
    modifier = source.modifiers.new('Commit existing Boolean', 'BOOLEAN'); modifier.object = operand
    execute_case('boolean_configure', [op('modifier_configure', handle(source), {'type':'BOOLEAN', 'modifier':modifier.name,
                 'settings':{'operand':handle(operand), 'operation':'INTERSECT'}})], writes=[source], reads=[operand])
    source, operand = cube(), bpy.context.window_manager.windows[0].scene.objects['Commit operand']
    source.modifiers.remove(source.modifiers['Commit existing Boolean'])
    execute_case('constraint_pointer', [op('constraint_add', handle(source), {'type':'COPY_LOCATION', 'name':'Commit Copy',
                 'target':handle(operand), 'influence':.5})], writes=[source], reads=[operand],
                 intended=lambda obj: obj.constraints['Commit Copy'].target == bpy.context.window_manager.windows[0].scene.objects['Commit operand'])
    source, operand = cube(), bpy.context.window_manager.windows[0].scene.objects['Commit operand']
    execute_case('parent_pointer', [op('parent_set', handle(source), {'parent':handle(operand), 'keep_transform':True})],
                 writes=[source], reads=[operand], intended=lambda obj: obj.parent == bpy.context.window_manager.windows[0].scene.objects['Commit operand'])
    source = cube()
    graph = {'name':'Commit Geometry', 'nodes':[{'id':'input','type':'GROUP_INPUT'},
             {'id':'move','type':'TRANSFORM_GEOMETRY','inputs':{'Translation':[.2,.3,.4]}}, {'id':'output','type':'GROUP_OUTPUT'}],
             'links':[{'from_node':'input','from_socket':'Geometry','to_node':'move','to_socket':'Geometry'},
                      {'from_node':'move','from_socket':'Geometry','to_node':'output','to_socket':'Geometry'}]}
    execute_case('geometry_pointer', [op('geometry_nodes', handle(source), graph)], writes=[source],
                 intended=lambda obj: obj.modifiers['Commit Geometry'].node_group is not None)


def creation_and_weights():
    execute_case('create_primitive', [op('create_primitive', None, {'primitive':'CUBE', 'name':'Commit new cube', 'alias':'created'})], target='Commit new cube')
    execute_case('armature_create', [op('armature_create', None, {'name':'Commit new rig', 'alias':'created',
                 'bones':[{'name':'Bone','head':[0,0,0],'tail':[0,0,1]}]})], target='Commit new rig')
    bpy.ops.object.armature_add()
    rig = bpy.context.object; rig.name = 'Commit existing rig'
    source = cube()
    execute_case('armature_bind_existing', [op('armature_bind', handle(source), {'armature':handle(rig), 'name':'Commit skin',
                 'groups':[{'bone':rig.data.bones[0].name, 'weights':[{'vertex':i,'weight':.5} for i in range(8)]}]})],
                 writes=[source], reads=[rig], intended=lambda obj: obj.modifiers['Commit skin'].object == bpy.context.window_manager.windows[0].scene.objects['Commit existing rig'])


def camera_light_effects():
    execute_case('camera_create', [op('camera_create', None, {'name':'Commit new camera', 'alias':'created', 'location':[4,-4,3],
                 'look_at':[0,0,0], 'settings':{'lens':35}})], target='Commit new camera')
    execute_case('light_create', [op('light_create', None, {'name':'Commit new light', 'alias':'created',
                 'settings':{'light_type':'AREA', 'energy':300}})], target='Commit new light')
    window = bpy.context.window_manager.windows[0]
    camera = window.scene.objects['Camera']
    execute_case('camera_configure', [op('camera_configure', handle(camera), {'settings':{'lens':70, 'clip_end':250}, 'look_at':[0,0,0]})],
                 target='Camera', writes=[camera], intended=lambda obj: abs(obj.data.lens - 70) < .00001)
    light = bpy.context.window_manager.windows[0].scene.objects['Light']
    execute_case('light_configure', [op('light_configure', handle(light), {'settings':{'light_type':'SPOT', 'spot_size':.7, 'energy':500},
                 'look_at':[0,0,0]})], target='Light', writes=[light], intended=lambda obj: obj.data.type == 'SPOT')
    light = bpy.context.window_manager.windows[0].scene.objects['Light']
    execute_case('light_repeated_subtype_configure', [
                 op('light_configure', handle(light), {'settings':{'light_type':'SPOT','spot_size':.4}}),
                 op('light_configure', handle(light), {'settings':{'light_type':'AREA','shape':'DISK','size':2}}),
                 op('light_configure', handle(light), {'settings':{'energy':350}})],
                 target='Light', writes=[light], intended=lambda obj: obj.data.type == 'AREA' and obj.data.energy == 350)
    execute_case('created_light_subtype_configure', [
                 op('light_create', None, {'name':'Commit retyped light','alias':'retyped','settings':{'light_type':'POINT'}}),
                 op('light_configure', '$retyped', {'settings':{'light_type':'SPOT','spot_size':.4}}),
                 op('light_configure', '$retyped', {'settings':{'light_type':'AREA','shape':'DISK','size':2}}),
                 op('light_configure', '$retyped', {'settings':{'energy':350}})],
                 target='Commit retyped light', intended=lambda obj: obj.data.type == 'AREA' and obj.data.energy == 350)


def next_turn_with_existing_node_pointer():
    window, source = bpy.context.window_manager.windows[0], cube()
    graph = {'name':'Commit retained Geometry', 'nodes':[{'id':'input','type':'GROUP_INPUT'},
             {'id':'move','type':'TRANSFORM_GEOMETRY','inputs':{'Translation':[.2,.3,.4]}}, {'id':'output','type':'GROUP_OUTPUT'}],
             'links':[{'from_node':'input','from_socket':'Geometry','to_node':'move','to_socket':'Geometry'},
                      {'from_node':'move','from_socket':'Geometry','to_node':'output','to_socket':'Geometry'}]}
    job = native.begin(window, 'angelo_scene_program', args_for(window, [op('geometry_nodes', handle(source), graph)],
                       writes=[source], store=FullStore()), store=FullStore())
    settle(job)
    check('first_geometry_program_commits_existing_target', 'FINISHED' in bpy.ops.angelo.commit_effects_qa('EXEC_DEFAULT', True, program_id=job.id))
    group = source.modifiers['Commit retained Geometry'].node_group
    second = native.begin(window, 'angelo_scene_program', args_for(window, [op('transform', handle(source), {'location':[2,3,4]})],
                          writes=[source], store=FullStore()), store=FullStore())
    settle(second)
    check('next_turn_pointer_journal_is_readable', 'FINISHED' in bpy.ops.angelo.commit_effects_qa('EXEC_DEFAULT', True, program_id=second.id) and
          second.result['success'] and vector(source.location) == [2,3,4] and source.modifiers['Commit retained Geometry'].node_group == group and no_stages())
    evaluated = source.evaluated_get(window.view_layer.depsgraph)
    mesh = evaluated.to_mesh()
    try:
        check('committed_geometry_group_has_actual_effect', len(mesh.vertices) == len(source.data.vertices) and
              all(abs(mesh.vertices[0].co[i] - source.data.vertices[0].co[i] - [.2,.3,.4][i]) < .00001 for i in range(3)))
    finally:
        evaluated.to_mesh_clear()


def shade_stack_and_parent_hydration():
    source = cube()
    shade = {'name':'Commit smooth shading', 'nodes':[{'id':'input','type':'GROUP_INPUT'},
             {'id':'smooth','type':'SET_SHADE_SMOOTH'}, {'id':'output','type':'GROUP_OUTPUT'}],
             'links':[{'from_node':'input','from_socket':'Geometry','to_node':'smooth','to_socket':'Geometry'},
                      {'from_node':'smooth','from_socket':'Geometry','to_node':'output','to_socket':'Geometry'}]}
    execute_case('bevel_and_shade_existing_stack', [op('modifier_add', handle(source), {'type':'BEVEL','name':'Commit bevel','settings':{'width':.02}}),
                 op('geometry_nodes', handle(source), shade)], writes=[source])
    for parenting in ('OBJECT', 'BONE'):
        window, source = bpy.context.window_manager.windows[0], cube()
        parent = window.scene.objects['Commit operand' if parenting == 'OBJECT' else 'Commit existing rig']
        parent.location, parent.rotation_euler, parent.scale = (5,-2,1), (.2,.3,.4), (2.1,.6,1.4)
        source.parent = None
        source.rotation_mode = 'XYZ'
        source.location, source.rotation_euler, source.scale = (1.2,.3,.4), (.1,.2,.3), (1.2,.8,1)
        window.view_layer.update()
        goal = source.matrix_world.copy()
        source.parent, source.parent_type = parent, parenting
        source.parent_bone = parent.data.bones[0].name if parenting == 'BONE' else ''
        source.matrix_parent_inverse = parent.matrix_world.inverted()
        source.matrix_world = goal
        window.view_layer.update()
        before, inverse = source.matrix_world.copy(), source.matrix_parent_inverse.copy()
        args = args_for(window, [op('parent_set', handle(source), {'parent':None,'keep_transform':True})],
                        writes=[source], reads=[parent], store=FullStore())
        job = native.begin(window, 'angelo_scene_program', args, store=FullStore())
        # Inspect the serialized preparation result before applying the action. A normal fused
        # poll may also execute it on a fast machine (and reject bone keep-world unparenting).
        # A zero-work clock makes this check independent of machine speed; normal fused execution
        # is still exercised by execute_case below.
        job.backend.fuse_phases = False
        job.backend.operation_quantum_clock = lambda: 0.0
        job.poll()
        check(parenting + '_preparation_phase_only', job.phase == 'OPERATIONS' and not job.closed)
        with native.job_context(job.id) as stage:
            staged = stage.objects[handle(source)]
            close = lambda a,b: max(abs(a[i][j]-b[i][j]) for i in range(4) for j in range(4)) < .00001
            check(parenting + '_copy_hydration_preserves_parent_inverse_world', staged.parent != parent and
                  staged.parent_type == parenting and staged.parent_bone == source.parent_bone and
                  close(staged.matrix_world, before) and close(staged.matrix_parent_inverse, inverse))
        job.cancel()
        if parenting == 'OBJECT':
            execute_case(parenting + '_unparent_preserves_world', [op('parent_set', handle(source), {'parent':None,'keep_transform':True})],
                         writes=[source], reads=[parent], intended=lambda obj: obj.parent is None and close(obj.matrix_world, before))
        else:
            # The action owner intentionally rejects keep-world bone/vertex
            # reparenting. Copy/hydration must still preserve these inputs for
            # supported operations, not silently turn them into Object parents.
            execute_case('BONE_parented_local_transform', [op('transform', handle(source), {'location':[1,.5,.3]})],
                         writes=[source], reads=[parent], intended=lambda obj: obj.parent_type == 'BONE')
        source = cube()
        source.parent = None


def custom_case(label, operations, applied, restored, *, writes=(), reads=(), scene=False, file_fallback=False):
    """Commit, Undo and Redo for kinds whose effect is not on the target object's own state."""
    window = bpy.context.window_manager.windows[0]
    bpy.ops.ed.undo_push(message='Commit effect baseline ' + label)
    value = args_for(window, operations, writes=writes, reads=reads, store=FullStore())
    if scene:
        settings = scene_settings.execute(window, {})
        value['write_set'].append({'handle': settings['handle'], 'revision': settings['revision']})
    job = native.begin(window, 'angelo_scene_program', value, store=FullStore())
    settle(job)
    native_expected = STORAGE_MODE == 'native' and not file_fallback
    check(label + '_uses_expected_storage', (job.stage.native_owner is not None) == native_expected)
    result = commit_effects(job)
    check(label + '_commits_staged_effects', 'FINISHED' in result and job.result['success'] and applied() and no_stages())
    bpy.ops.ed.undo()
    queries.invalidate()
    check(label + '_one_undo_restores_original', restored() and no_stages())
    bpy.ops.ed.redo()
    queries.invalidate()
    check(label + '_one_redo_restores_all_effects', applied() and no_stages())
    bpy.ops.ed.undo()
    queries.invalidate()
    seen.update(operation['kind'] for operation in operations)


def native_coverage_effects():
    """Every kind added for native coverage, through the same commit/Undo/Redo harness."""
    window = bpy.context.window_manager.windows[0]
    source = cube()
    source.parent = None
    for constraint in list(source.constraints):
        source.constraints.remove(constraint)
    source.modifiers.clear()
    source.animation_data_clear()
    source.rotation_mode = 'XYZ'
    source.location, source.rotation_euler, source.scale = (0, 0, 0), (0, 0, 0), (1, 1, 1)
    window.view_layer.update()
    execute_case('property_set_object', [op('property_set', handle(cube()), {'values': {'hide_render': True, 'pass_index': 4}})],
                 writes=[source], intended=lambda obj: obj.hide_render and obj.pass_index == 4)
    source = cube()
    execute_case('modifier_stack_edits', [
        op('modifier_add', handle(cube()), {'type': 'ARRAY', 'name': 'Commit array', 'settings': {'count': 3}}),
        op('modifier_add', handle(cube()), {'type': 'WEIGHTED_NORMAL', 'name': 'Commit weighted'}),
        op('modifier_move', handle(cube()), {'modifier': 'Commit weighted', 'index': 0}),
        op('modifier_remove', handle(cube()), {'modifier': 'Commit array'})], writes=[source],
        intended=lambda obj: [mod.name for mod in obj.modifiers] == ['Commit weighted'])
    source = cube()
    execute_case('modifier_apply', [op('modifier_add', handle(cube()), {'type': 'SUBSURF', 'name': 'Commit sub', 'settings': {'levels': 1}}),
                                    op('modifier_apply', handle(cube()), {'modifier': 'Commit sub'})], writes=[source],
                 intended=lambda obj: len(obj.data.vertices) == 26 and not obj.modifiers)
    source = cube()
    execute_case('transform_and_origin', [op('transform', handle(cube()), {'scale': [2, 1, 1]}),
                                          op('transform_apply', handle(cube()), {'scale': True}),
                                          op('origin_set', handle(cube()), {'mode': 'POINT', 'point': [0, 0, 1]})], writes=[source],
                 intended=lambda obj: vector(obj.scale) == [1, 1, 1] and vector(obj.location) == [0, 0, 1])
    source = cube()
    execute_case('collection_link', [op('collection_link', handle(cube()), {'collection': 'Commit collection', 'create': True, 'mode': 'MOVE'})],
                 writes=[source], intended=lambda obj: [c.name for c in obj.users_collection] == ['Commit collection'])
    source = cube()
    execute_case('key_edits', [op('keyframe_insert', handle(cube()), {'property': 'location', 'value': [0, 0, 0], 'frame': 1}),
                               op('keyframe_insert', handle(cube()), {'property': 'location', 'value': [1, 0, 0], 'frame': 10}),
                               op('keyframe_configure', handle(cube()), {'property': 'location', 'frames': [1, 10], 'interpolation': 'LINEAR'}),
                               op('keyframe_delete', handle(cube()), {'property': 'location', 'frame': 10})], writes=[source],
                 intended=lambda obj: len(curves(obj.animation_data.action)[0].keyframe_points) == 1)
    source = cube()
    execute_case('property_keyframe', [op('property_keyframe', handle(cube()), {'values': {'pass_index': 2}, 'frame': 3})],
                 writes=[source], intended=lambda obj: obj.pass_index == 2 and obj.animation_data.action is not None)
    source = cube()
    execute_case('shape_keys', [op('shape_key_add', handle(cube()), {'name': 'Commit smile', 'value': .2}),
                                op('shape_key_value', handle(cube()), {'name': 'Commit smile', 'value': .5})], writes=[source],
                 # Keys are owned through their mesh; the removable-Main scan excludes them.
                 file_fallback=True, intended=lambda obj: abs(obj.data.shape_keys.key_blocks['Commit smile'].value - .5) < 1e-6)
    source = cube()
    execute_case('nla_push_down', [op('keyframe_insert', handle(cube()), {'property': 'location', 'value': [0, 0, 0], 'frame': 1}),
                                   op('nla_push_down', handle(cube()), {'track': 'Commit track'})], writes=[source],
                 intended=lambda obj: obj.animation_data.action is None and obj.animation_data.nla_tracks[0].name == 'Commit track')
    source = cube()
    execute_case('uv_tools', [op('uv_smart_project', handle(cube()), {'uv_map': 'Commit smart UV'}),
                              op('uv_pack', handle(cube()), {'uv_map': 'Commit smart UV', 'margin': .02})], writes=[source],
                 intended=lambda obj: 'Commit smart UV' in obj.data.uv_layers)
    source = cube()
    execute_case('mesh_tools', [op('mesh_subdivide', handle(cube()), {'face_indices': [0], 'cuts': 1}),
                                op('mesh_delete', handle(cube()), {'face_selector': {'normal': [0, 0, 1], 'normal_angle': .1}})],
                 writes=[source], intended=lambda obj: len(obj.data.polygons) < 9)
    source = cube()
    execute_case('operator_run', [op('operator_run', handle(cube()), {'operator': 'mesh.subdivide'}),
                                  op('operator_run', handle(cube()), {'operator': 'object.vertex_group_add'}),
                                  op('operator_run', handle(cube()), {'operator': 'object.vertex_group_assign'}),
                                  op('operator_run', handle(cube()), {'operator': 'object.shade_smooth'}),
                                  op('operator_run', handle(cube()), {'operator': 'object.material_slot_add'})],
                 writes=[source], intended=lambda obj: len(obj.data.vertices) == 26
                 and [group.name for group in obj.vertex_groups] == ['Group'] and obj.active_material_index == len(obj.material_slots) - 1)
    source = cube()
    execute_case('object_duplicate', [op('object_duplicate', None, {'source': handle(cube()), 'alias': 'twin', 'name': 'Commit twin',
                                                                    'location': [3, 0, 0]})],
                 target='Commit twin', reads=[source], intended=lambda obj: obj.data != cube().data)
    execute_case('create_object', [op('create_object', None, {'type': 'TEXT', 'name': 'Commit text', 'alias': 'text',
                                                              'body': 'Commit'})], target='Commit text',
                 file_fallback=True, intended=lambda obj: obj.data.body == 'Commit')  # Curve/text IDs stay file-backed.
    scene_objects = lambda: bpy.context.window_manager.windows[0].scene.objects
    # A new child of a new parent keeps the place it was staged at: commit keeps the parent inverse.
    custom_case('new_child_keeps_its_place', [
        op('create_primitive', None, {'primitive': 'CUBE', 'name': 'Commit lamp', 'alias': 'lamp', 'location': [4, 1, 0]}),
        op('create_primitive', None, {'primitive': 'CUBE', 'name': 'Commit lantern', 'alias': 'lantern', 'location': [4, 1, 2]}),
        op('parent_set', '$lantern', {'parent': '$lamp', 'keep_transform': True})],
        lambda: scene_objects()['Commit lantern'].parent == scene_objects()['Commit lamp']
        and vector(scene_objects()['Commit lantern'].matrix_world.translation) == [4, 1, 2],
        lambda: 'Commit lantern' not in scene_objects() and 'Commit lamp' not in scene_objects())
    source = cube()
    custom_case('material_assign', [
        op('material_principled', handle(cube()), {'name': 'Commit shared', 'inputs': {'Base Color': [.1, .2, .3, 1]}}),
        op('create_primitive', None, {'primitive': 'CUBE', 'name': 'Commit user', 'alias': 'user', 'location': [0, 4, 0]}),
        op('material_assign', '$user', {'material': 'Commit shared', 'source': handle(cube())})],
        lambda: scene_objects()['Commit user'].data.materials[0].name == 'Commit shared'
        and scene_objects()['Commit user'].data.materials[0] in list(scene_objects()['Cube'].data.materials),
        lambda: 'Commit user' not in scene_objects() and 'Commit shared' not in bpy.data.materials, writes=[source])
    posts = lambda: [scene_objects().get('Commit post %d' % index) for index in range(1, 9)]
    custom_case('batch', [
        op('create_primitive', None, {'primitive': 'CUBE', 'name': 'Commit post 1', 'alias': 'post', 'location': [0, 5, 0]}),
        op('batch', None, {'sources': ['$post'], 'array': [{'step': [2, 0, 0], 'count': 4}], 'mirror': 'Y'})],
        lambda: all(posts()) and len({post.data for post in posts()}) == 1 and vector(posts()[7].location) == [6, -5, 0],
        lambda: not any(posts()))
    source = cube()
    custom_case('object_rename', [op('object_rename', handle(cube()), {'name': 'Commit renamed'})],
                lambda: 'Commit renamed' in window.scene.objects and 'Cube' not in window.scene.objects,
                lambda: 'Cube' in bpy.context.window_manager.windows[0].scene.objects, writes=[source])
    light = window.scene.objects['Light']
    custom_case('object_delete', [op('object_delete', handle(light), {})],
                lambda: 'Light' not in bpy.data.objects, lambda: 'Light' in bpy.context.window_manager.windows[0].scene.objects,
                writes=[light])
    source, operand = cube(), window.scene.objects['Commit operand']
    live = lambda: bpy.context.window_manager.windows[0].scene.objects
    custom_case('join_and_separate', [op('object_join', handle(source), {'sources': [handle(operand)]}),
                                      op('mesh_separate', handle(source), {'mode': 'LOOSE'})],
                lambda: 'Commit operand' not in bpy.data.objects and len(live()['Cube'].data.vertices) == 8
                and len(live()['Cube.001'].data.vertices) == 8,
                lambda: 'Commit operand' in live() and 'Cube.001' not in live(), writes=[source, operand])
    path_data = bpy.data.curves.new('Commit path', 'CURVE')
    path_data.splines.new('POLY').points.add(1)
    path = bpy.data.objects.new('Commit path', path_data)
    window.scene.collection.objects.link(path)
    queries.invalidate()
    points = lambda: len(live()['Commit path'].data.splines[0].points)
    custom_case('curves', [op('curve_points', handle(path), {'points': [[0, 0, 0], [1, 0, 0], [1, 1, 0]],
                                                             'spline_type': 'POLY'}),
                           op('object_convert', None, {'source': handle(path), 'alias': 'wire', 'name': 'Commit wire'})],
                lambda: 'Commit wire' in live() and live()['Commit wire'].type == 'MESH' and points() == 3,
                # Curve data stages natively since Wave 4 (aebee0dca83 admits ID_CU_LEGACY and ID_CV to the native
                # detach), so the case expects the run's storage like every other one.
                lambda: 'Commit wire' not in live() and points() == 2, writes=[path])
    scene_handle = scene_settings.execute(window, {})['handle']
    source = cube()
    layer = lambda: bpy.context.window_manager.windows[0].view_layer.layer_collection.children['Collection']
    custom_case('visibility', [op('visibility_set', handle(source), {'hidden': True}),
                               op('visibility_set', scene_handle, {'collection': 'Collection', 'hide_render': True,
                                                                   'hidden': True})],
                lambda: live()['Cube'].hide_get() and layer().hide_viewport and layer().collection.hide_render,
                lambda: not live()['Cube'].hide_get() and not layer().hide_viewport, writes=[source], scene=True)
    scene_handle = scene_settings.execute(window, {})['handle']  # Undo gave the scene a new handle.
    custom_case('scene_settings_and_world', [
        op('property_set', scene_handle, {'values': {'render.resolution_x': 1234, 'frame_end': 77}}),
        op('world_configure', scene_handle, {'strength': 2.5})],
        lambda: window.scene.render.resolution_x == 1234 and window.scene.frame_end == 77
        and abs(window.scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value - 2.5) < 1e-6,
        lambda: bpy.context.window_manager.windows[0].scene.render.resolution_x != 1234, scene=True,
        file_fallback=True)  # Worlds keep their existing file-backed resource lifetime.
    source = cube()
    execute_case('particle_system', [
        op('modifier_add', handle(cube()), {'type': 'PARTICLE_SYSTEM', 'name': 'Commit hair'}),
        op('particle_set', handle(cube()), {'modifier': 'Commit hair', 'settings': {'type': 'HAIR', 'count': 50,
                                                                                   'hair_length': .3}})],
        writes=[source], file_fallback=True,  # Simulation caches are deliberately excluded from native detachment.
        intended=lambda obj: obj.particle_systems['Commit hair'].settings.count == 50)
    cube().modifiers.new('Commit existing hair', 'PARTICLE_SYSTEM')
    operand = window.scene.objects['Commit operand']
    execute_case('particle_set_existing', [op('particle_set', handle(cube()), {
        'modifier': 'Commit existing hair', 'settings': {'count': 40, 'render_type': 'OBJECT',
                                                         'instance_object': {'object': handle(operand)}}}),
        op('modifier_configure', handle(cube()), {'type': 'PARTICLE_SYSTEM', 'modifier': 'Commit existing hair',
                                                  'settings': {'particle_system.seed': 3}})],
        writes=[cube()], reads=[operand], file_fallback=True,
        intended=lambda obj: obj.particle_systems[0].settings.instance_object == window.scene.objects['Commit operand'])
    cube().modifiers.remove(cube().modifiers['Commit existing hair'])
    queries.invalidate()
    live_limit = cube().constraints.new('LIMIT_LOCATION')
    live_limit.name = 'Commit live limit'
    queries.invalidate()
    execute_case('constraint_configure', [op('constraint_configure', handle(cube()), {
        'constraint': 'Commit live limit', 'influence': .25, 'settings': {'use_min_x': True, 'min_x': -1}})],
        writes=[cube()], intended=lambda obj: abs(obj.constraints['Commit live limit'].influence - .25) < 1e-6
        and obj.constraints['Commit live limit'].use_min_x)
    # operator_run's constraints family beside the typed kinds: the stack commits by name, before typed appends.
    execute_case('operator_run_constraints', [
        op('constraint_add', handle(cube()), {'type': 'LIMIT_ROTATION', 'name': 'Commit added limit'}),
        op('operator_run', handle(cube()), {'operator': 'constraint.copy', 'properties': {'constraint': 'Commit live limit'}}),
        op('operator_run', handle(cube()), {'operator': 'constraint.move_to_index',
                                            'properties': {'constraint': 'Commit live limit.001', 'index': 0}}),
        op('operator_run', handle(cube()), {'operator': 'constraint.delete', 'properties': {'constraint': 'Commit added limit'}})],
        writes=[cube()], intended=lambda obj: [item.name for item in obj.constraints] == ['Commit live limit.001',
                                                                                          'Commit live limit'])
    execute_case('operator_run_transforms', [
        op('operator_run', handle(cube()), {'operator': 'transform.translate', 'properties': {'value': [0, 0, 1]}}),
        op('operator_run', handle(cube()), {'operator': 'transform.rotate', 'select': 'INDICES', 'face_indices': [0],
                                            'properties': {'value': .5, 'orient_axis': 'Z', 'center_override': [1, 0, 0]}})],
        writes=[cube()], intended=lambda obj: abs(min(vertex.co.z for vertex in obj.data.vertices)) < 1e-5)
    cube().constraints.remove(cube().constraints['Commit live limit'])
    queries.invalidate()
    node_edit_effects()
    bpy.ops.object.armature_add()
    rig = bpy.context.object
    rig.name = 'Commit bone rig'
    queries.invalidate()
    execute_case('bone_set', [
        op('bone_set', handle(rig), {'bone': 'Bone', 'tail': [0, .5, 1.5], 'roll': .2,
                                     'settings': {'use_deform': False, 'bbone_segments': 3}}),
        op('bone_set', handle(rig), {'bone': 'Bone', 'rotation_mode': 'XYZ', 'rotation': [.3, 0, 0],
                                     'location': [0, .1, 0], 'pose_settings': {'ik_stretch': .25}})],
        target='Commit bone rig', writes=[rig],
        intended=lambda obj: vector(obj.data.bones['Bone'].tail_local) == [0, .5, 1.5] and not obj.data.bones['Bone'].use_deform
        and obj.pose.bones['Bone'].rotation_mode == 'XYZ' and abs(obj.pose.bones['Bone'].rotation_euler[0] - .3) < 1e-6)


def hand_grab_prop_effects():
    """hand_grab_prop in a program: the pose staged is the pose committed (the harness's snapshot of every bone's
    pose), the grab happened (finger joints turned, and on the mesh Blender evaluates some finger is within the
    contact band of the rod and no deeper in it than the clearance allows, measured here), one Undo puts the rig
    back and Redo re-applies it (orchestrator 12-04: no committed-state case covered it). A skinned metaball hand bound with heat
    weights and a rod across the fingers at an ordinary placement. Selection is isolated before the setup and the
    fixture and its own datablocks removed after the case."""
    import numpy as np
    import hand_fixture_scenes as scenes
    import hand_fixtures as fixtures
    from mathutils import Vector
    from angelo_agent import hand_prop_contact as P
    from angelo_agent.rig_read import Rig
    window = bpy.context.window_manager.windows[0]
    selected = [obj.name for obj in window.view_layer.objects if obj.select_get(view_layer=window.view_layer)]
    active = window.view_layer.objects.active.name if window.view_layer.objects.active else None
    for obj in window.view_layer.objects:   # _metaball_hand converts the selection: nothing else may be in it
        obj.select_set(False, view_layer=window.view_layer)
    owned = ("meshes", "armatures", "metaballs", "materials")   # by name: Undo replaces Main and its collections
    existing = {kind: {item.name for item in getattr(bpy.data, kind)} for kind in owned}
    bones = fixtures.hand_bones(side="Right", roll_seed=1)
    rig = scenes._armature([bones], name='Commit hand rig')
    skin = scenes._metaball_hand(bones, 'Commit hand skin', 0.0075, 0.024)
    bpy.ops.object.select_all(action='DESELECT')
    skin.select_set(True)
    rig.select_set(True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.parent_set(type='ARMATURE_AUTO')
    bpy.context.view_layer.update()

    class _Win:
        scene = property(lambda self: window.scene)
        view_layer = property(lambda self: window.view_layer)
    read = Rig.of(_Win(), rig, skin, {})
    hs = read.skins[0]
    knuckles = [read.skeleton.heads[f.joints[0]] for f in hs.hand.fingers]
    centre = np.mean(knuckles, axis=0)
    across = (knuckles[-1] - knuckles[0]) / np.linalg.norm(knuckles[-1] - knuckles[0])
    normal = hs.hand.palm_normal / np.linalg.norm(hs.hand.palm_normal)
    along = hs.hand.axis() - normal * float(hs.hand.axis() @ normal)
    along /= np.linalg.norm(along)
    # Across the fingers, 0.44 middle-finger lengths off the palm and 0.39 along it, radius 1.37 finger radii.
    world = rig.matrix_world
    at = world @ Vector(centre + normal * 0.44 * 0.06 + along * 0.39 * 0.06)
    turn = (world.to_3x3() @ Vector(across)).to_track_quat('Z', 'Y').to_euler()
    bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=hs.finger_radius * 1.37 * world.to_scale()[0],
                                        depth=0.24, location=at, rotation=turn)
    rod = bpy.context.active_object
    rod.name = 'Commit hand rod'
    bpy.context.view_layer.update()
    queries.invalidate()
    fingers = [read.skeleton.names[j] for digit in hs.hand.digits for j in digit.joints]

    def grabbed(obj):
        turned = [name for name in fingers if obj.pose.bones[name].matrix_basis.to_quaternion().angle > 1e-3]
        shown = Rig.of(_Win(), obj, window.scene.objects['Commit hand skin'], {})
        hand = shown.skins[0]
        positions = hand.skin.rest.copy()
        positions[hand.vertices] = shown.blender_positions[hand.mesh_index[hand.vertices]]
        live_rod = window.scene.objects['Commit hand rod']
        to_rig = np.linalg.inv(np.array(obj.matrix_world)) @ np.array(live_rod.matrix_world)
        co = np.array([v.co for v in live_rod.data.vertices]) @ to_rig[:3, :3].T + to_rig[:3, 3]
        live_rod.data.calc_loop_triangles()
        tris = np.array([t.vertices[:] for t in live_rod.data.loop_triangles])
        measured = P.PropContact(hand, P.PropSurface([(co, tris)], strict=True)).measure_hand(positions)
        # Touching: within the contact band (clearance 0.02 + 0.2 finger radii) and no deeper than the default
        # clearance allows (0.02 + 0.05 bisection precision) plus 0.03 of measuring tolerance: a digit driven deep
        # into the rod is not a grab.
        touching = [m["role"] for m in measured.values()
                    if m["contact_sd_radii"] <= 0.02 + 0.2 and m["max_vertex_depth_finger_radii"] <= 0.1]
        deepest = max(m["max_vertex_depth_finger_radii"] for m in measured.values())
        report.setdefault('details', {})['hand_grab_prop'] = {'turned': len(turned), 'touching': touching,
                                                               'deepest_r': round(deepest, 4)}
        return len(turned) >= 3 and bool(touching) and deepest <= 0.1
    execute_case('hand_grab_prop', [op('hand_grab_prop', handle(rig), {
        'props': [handle(rod)], 'mesh': handle(skin), 'side': 'RIGHT', 'mode': 'WRAP'})],
        target=rig.name, writes=[rig], reads=[skin, rod], intended=grabbed)
    for name in ('Commit hand rod', 'Commit hand skin', 'Commit hand rig'):   # live objects, after the final Undo
        obj = bpy.data.objects.get(name)
        if obj is not None:
            bpy.data.objects.remove(obj)
    for kind in owned:   # the fixture's own meshes, armature, metaball and materials, once nothing uses them
        store = getattr(bpy.data, kind)
        for item in [item for item in store if item.name not in existing[kind] and not item.users]:
            store.remove(item)
    for obj in window.view_layer.objects:
        obj.select_set(obj.name in selected, view_layer=window.view_layer)
    window.view_layer.objects.active = window.view_layer.objects.get(active) if active else None
    queries.invalidate()


BODY_ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]


def body_pose_effects():
    """body_pose (a wrapped kind) in a program: the pose staged is the pose committed (every bone's channels), it
    reaches what it declared (the hand on its target, the planted feet where they were), one Undo puts the rig back
    and Redo re-applies it (orchestrator 12-04: no committed-state case covered it)."""
    from mathutils import Vector
    from qa_humanoid import humanoid
    from angelo_agent import wrapped_op_seal
    wrapped_kinds_ready()
    check('body_pose_operator_sealed', 'angelo.pose_body' in wrapped_op_seal.sealed())
    names = {role: 'cbp_' + role for role in BODY_ROLES}
    rig = humanoid('Commit body rig', names, 1.8, 0, clavicles=True, root=True)
    bpy.context.view_layer.update()
    queries.invalidate()
    world = rig.matrix_world
    aim = world @ rig.pose.bones[names['RightHand']].head + Vector((0.05, -0.2, 0.15))
    feet = {side: (world @ rig.pose.bones[names[side + 'Foot']].head).copy() for side in ('Left', 'Right')}

    def reached(obj):
        bpy.context.view_layer.update()
        hand = (obj.matrix_world @ obj.pose.bones[names['RightHand']].head - aim).length
        planted = max((obj.matrix_world @ obj.pose.bones[names[side + 'Foot']].head - at).length
                      for side, at in feet.items())
        report.setdefault('details', {})['body_pose_reach'] = {'hand': round(hand, 5), 'feet': round(planted, 5)}
        return hand < 0.01 * 1.8 and planted < 0.005 * 1.8
    execute_case('body_pose', [op('body_pose', handle(rig), {'targets': ['RIGHT_HAND'], 'right_hand': list(aim)})],
                 target=rig.name, writes=[rig], intended=reached)


def node_edit_effects():
    """node_edit on a material tree, a Geometry Nodes catalog graph and the World: staged equals committed."""
    window = bpy.context.window_manager.windows[0]
    cube().data.materials.append(bpy.data.materials.new('Commit wood'))
    queries.invalidate()
    execute_case('node_edit_material', [op('node_edit', handle(cube()), {'material': 'Commit wood', 'edits': [
        {'op': 'add', 'node': 'Commit noise', 'type': 'ShaderNodeTexNoise', 'inputs': {'Scale': 3}},
        {'op': 'link', 'from_node': 'Commit noise', 'from_socket': 'Fac', 'to_node': 'Principled BSDF', 'to_socket': 'Roughness'},
        {'op': 'add', 'node': 'Commit frame', 'type': 'NodeFrame'},
        {'op': 'parent', 'nodes': ['Commit noise'], 'frame': 'Commit frame'},
        {'op': 'set', 'node': 'Principled BSDF', 'settings': {'label': 'Commit', 'hide': True}, 'inputs': {'Metallic': .5}}]})],
        writes=[cube()], intended=lambda obj: obj.material_slots[-1].material.name == 'Commit wood'
        and obj.material_slots[-1].material.node_tree.nodes['Commit noise'].parent is not None)
    cube().data.materials.pop()
    queries.invalidate()
    execute_case('node_edit_geometry', [
        op('geometry_nodes', handle(cube()), {'name': 'Commit scatter', 'nodes': [
            {'id': 'inp', 'type': 'NodeGroupInput'},
            {'id': 'scatter', 'type': 'GeometryNodeDistributePointsOnFaces', 'inputs': {'Density': 3}},
            {'id': 'out', 'type': 'NodeGroupOutput'}], 'links': [
            {'from_node': 'inp', 'from_socket': 'Geometry', 'to_node': 'scatter', 'to_socket': 'Mesh'},
            {'from_node': 'scatter', 'from_socket': 'Points', 'to_node': 'out', 'to_socket': 'Geometry'}]}),
        op('node_edit', handle(cube()), {'modifier': 'Commit scatter', 'edits': [
            {'op': 'set', 'node': 'scatter', 'inputs': {'Density': 2}},
            {'op': 'add', 'node': 'lift', 'type': 'GeometryNodeSetPosition'},
            {'op': 'insert', 'node': 'lift', 'from_node': 'scatter', 'from_socket': 'Points', 'to_node': 'out',
             'to_socket': 'Geometry'}]})],
        writes=[cube()], intended=lambda obj: 'lift' in obj.modifiers['Commit scatter'].node_group.nodes)
    scene_handle = scene_settings.execute(window, {})['handle']
    world = lambda: bpy.context.window_manager.windows[0].scene.world.node_tree
    custom_case('node_edit_world', [op('node_edit', scene_handle, {'world': True, 'edits': [
        {'op': 'add', 'node': 'Commit gain', 'type': 'ShaderNodeValue'},
        {'op': 'set', 'node': 'Commit gain', 'outputs': {'Value': 1.5}},
        {'op': 'link', 'from_node': 'Commit gain', 'from_socket': 'Value', 'to_node': 'Background', 'to_socket': 'Strength'}]})],
        lambda: 'Commit gain' in world().nodes and world().nodes['Background'].inputs['Strength'].is_linked,
        lambda: 'Commit gain' not in world().nodes, scene=True, file_fallback=True)


def silent_rotation_mode_mismatch_rolls_back():
    window, source = bpy.context.window_manager.windows[0], cube()
    source.rotation_mode = 'QUATERNION'
    before = native._fingerprint(source)
    value = args_for(window, [op('keyframe_insert', handle(source), {'property':'rotation_euler','value':[0,0,1.2],'frame':1})],
                     writes=[source], store=FullStore())
    job = native.begin(window, 'angelo_scene_program', value, store=FullStore()); settle(job)
    setter, calls = program_commit._set_transforms, []
    def omit_mode_once(obj, values):
        calls.append(1)
        if len(calls) == 1:
            for name, value in values.items():
                if name != 'rotation_mode':
                    setattr(obj, name, value)
        else:
            setter(obj, values)
    with patch.object(program_commit, '_set_transforms', side_effect=omit_mode_once):
        result = job.commit()
    check('silent_current_mode_mismatch_is_not_false_success', not result['success'] and
          'does not match' in result['error'] and not result['partial_changes_possible'] and
          native._fingerprint(source) == before and no_stages())


def rollback_after_transform_and_pointer():
    window = bpy.context.window_manager.windows[0]
    source, operand = cube(), window.scene.objects['Commit operand']
    source.rotation_mode = 'QUATERNION'
    modifier = source.modifiers.new('Commit rollback Boolean', 'BOOLEAN'); modifier.object = operand
    before = native._fingerprint(source)
    values = args_for(window, [op('keyframe_insert', handle(source), {'property':'rotation_euler','value':[0,0,1.2],'frame':1}),
                     op('modifier_configure', handle(source), {'type':'BOOLEAN','modifier':modifier.name,
                        'settings':{'operand':handle(operand),'operation':'UNION'}})], writes=[source], reads=[operand], store=FullStore())
    job = native.begin(window, 'angelo_scene_program', values, store=FullStore()); settle(job)
    original_setter = native._set_settings
    calls = []
    def fail_after_settings(target, settings, mapping):
        original_setter(target, settings, mapping)
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError('injected after current mode and pointer transfer')
    with patch.object(native, '_set_settings', side_effect=fail_after_settings):
        result = job.commit()
    check('rotation_pointer_failure_rolls_back_local_journal', not result['success'] and not result['partial_changes_possible'] and
          source.rotation_mode == 'QUATERNION' and native._fingerprint(source) == before and no_stages())


def animation_editing_effects():
    """The animation editing kinds (phase 5): keys, F-Curve modifiers, key copy, Actions, NLA and markers."""
    window = bpy.context.window_manager.windows[0]
    live = lambda: bpy.context.window_manager.windows[0].scene.objects
    source, camera = cube(), window.scene.objects['Camera']
    source.animation_data_clear()
    camera.animation_data_clear()
    for frame, x in ((1, 0), (10, 2), (20, 1)):
        source.location = camera.location = (x, 0, 0)
        source.keyframe_insert('location', frame=frame)
        camera.keyframe_insert('location', frame=frame)
    window.scene.frame_set(1)
    queries.invalidate()
    execute_case('key_editing', [op('keyframe_configure', handle(cube()), {'interpolation': 'LINEAR'}),
                                 op('keyframe_edit', handle(cube()), {'operation': 'OFFSET', 'property': 'location',
                                                                      'frame_range': [10, 20], 'offset': 5}),
                                 op('keyframe_edit', handle(cube()), {'operation': 'INSERT', 'property': 'location',
                                                                      'frames': [3]}),
                                 op('fcurve_modifier', handle(cube()), {'property': 'location', 'index': 0,
                                                                        'type': 'CYCLES', 'name': 'Commit loop'})],
                 writes=[source], intended=lambda obj: len(curves(obj.animation_data.action)[0].keyframe_points) == 4
                 and curves(obj.animation_data.action)[0].modifiers[0].name == 'Commit loop')
    source = cube()
    execute_case('keyframe_copy', [op('keyframe_copy', handle(cube()), {'source': handle(window.scene.objects['Camera']),
                                                                        'property': 'location', 'offset': 30})],
                 writes=[source], reads=[window.scene.objects['Camera']],
                 intended=lambda obj: len(curves(obj.animation_data.action)[0].keyframe_points) == 6)
    original = cube().animation_data.action.name
    custom_case('action_set', [op('action_set', handle(cube()), {'mode': 'NEW', 'name': 'Commit idle',
                                                                 'stash_previous': True})],
                lambda: live()['Cube'].animation_data.action.name == 'Commit idle'
                and live()['Cube'].animation_data.nla_tracks[0].strips[0].action.name == original,
                lambda: live()['Cube'].animation_data.action.name == original
                and not len(live()['Cube'].animation_data.nla_tracks), writes=[cube()])
    action = 'dat:%s:ACTION:%d' % (queries.document_epoch(), cube().animation_data.action.session_uid)
    custom_case('nla_edit', [op('nla_edit', handle(cube()), {'operation': 'TRACK_ADD', 'track': 'Commit base'}),
                             op('nla_edit', handle(cube()), {'operation': 'STRIP_ADD', 'track': 'Commit base',
                                                             'action': action, 'frame': 40, 'settings': {'repeat': 2.0}})],
                lambda: live()['Cube'].animation_data.nla_tracks['Commit base'].strips[0].action
                == live()['Cube'].animation_data.action,
                lambda: not len(live()['Cube'].animation_data.nla_tracks), writes=[cube()])
    scene_handle = scene_settings.execute(window, {})['handle']
    markers = lambda: [(m.name, m.frame, m.camera.name if m.camera else None)
                       for m in bpy.context.window_manager.windows[0].scene.timeline_markers]
    custom_case('marker_edit', [op('marker_edit', scene_handle, {'operation': 'ADD', 'name': 'Commit marker', 'frame': 7,
                                                                 'camera': handle(window.scene.objects['Camera'])})],
                lambda: markers() == [('Commit marker', 7, 'Camera')], lambda: markers() == [],
                reads=[window.scene.objects['Camera']], scene=True)


def merged_track_effects():
    """Phase-5 tracks in one program each: keys, a material tree and an operator on one object; markers and the World."""
    window = bpy.context.window_manager.windows[0]
    cube().data.materials.append(bpy.data.materials.new('Commit merged'))
    queries.invalidate()
    execute_case('keys_and_nodes', [
        op('keyframe_edit', handle(cube()), {'operation': 'OFFSET', 'property': 'location', 'offset': 2}),
        op('node_edit', handle(cube()), {'material': 'Commit merged', 'edits': [
            {'op': 'set', 'node': 'Principled BSDF', 'inputs': {'Roughness': .25}}]})],
        writes=[cube()], intended=lambda obj: curves(obj.animation_data.action)[0].keyframe_points[0].co[0] == 3
        and abs(obj.material_slots[-1].material.node_tree.nodes['Principled BSDF'].inputs['Roughness'].default_value
                - .25) < 1e-6)
    # operator_run swaps the mesh data the material slot is linked to; node_edit's tree follows the swapped data.
    execute_case('nodes_and_operator', [
        op('operator_run', handle(cube()), {'operator': 'transform.translate', 'properties': {'value': [0, 0, 1]}}),
        op('node_edit', handle(cube()), {'material': 'Commit merged', 'edits': [
            {'op': 'set', 'node': 'Principled BSDF', 'inputs': {'Metallic': .75}}]})],
        writes=[cube()], intended=lambda obj: abs(min(vertex.co.z for vertex in obj.data.vertices)) < 1e-5
        and abs(obj.material_slots[-1].material.node_tree.nodes['Principled BSDF'].inputs['Metallic'].default_value
                - .75) < 1e-6)
    cube().data.materials.pop()
    queries.invalidate()
    execute_case('keys_and_operator', [
        op('keyframe_edit', handle(cube()), {'operation': 'OFFSET', 'property': 'location', 'offset': 2}),
        op('operator_run', handle(cube()), {'operator': 'transform.translate', 'properties': {'value': [0, 0, 1]}})],
        writes=[cube()], intended=lambda obj: curves(obj.animation_data.action)[0].keyframe_points[0].co[0] == 3
        and abs(min(vertex.co.z for vertex in obj.data.vertices)) < 1e-5)
    scene_handle = scene_settings.execute(window, {})['handle']
    scene = lambda: bpy.context.window_manager.windows[0].scene
    custom_case('markers_and_world', [
        op('marker_edit', scene_handle, {'operation': 'ADD', 'name': 'Commit merged marker', 'frame': 9}),
        op('node_edit', scene_handle, {'world': True, 'edits': [{'op': 'add', 'node': 'Commit merged gain',
                                                                  'type': 'ShaderNodeValue'}]})],
        lambda: [m.name for m in scene().timeline_markers] == ['Commit merged marker']
        and 'Commit merged gain' in scene().world.node_tree.nodes,
        lambda: not len(scene().timeline_markers) and 'Commit merged gain' not in scene().world.node_tree.nodes,
        scene=True, file_fallback=True)


def eased_at_5(location):
    """X (subtracted, so negative) and Z both eased at frame 5 between keys at 1 and 20: X is -Z, Z above 0 and below
    the linear 4/19."""
    x, y, z = location
    return abs(x + z) < 1e-4 and y == 0.0 and 0.0 < z < 4 / 19 - 0.01


def anim_layer_effects():
    """The anim_layer kind (doc/angelo/animation_layers.rst): a layer a program adds commits as it declared (its name,
    mix mode, influence, keys, the active layer, what the stack plays); Merge All commits one layer playing what the
    stack played; one Undo and one Redo each."""
    window = bpy.context.window_manager.windows[0]
    live = lambda: bpy.context.window_manager.windows[0].scene.objects['Cube']
    source = cube()
    source.animation_data_clear()
    for frame, z in ((1, 0.0), (20, 1.0)):
        source.location = (0.0, 0.0, z)
        source.keyframe_insert('location', frame=frame)
    window.scene.frame_set(1)
    queries.invalidate()

    def played_at(obj, frames):
        """What ``obj`` plays at each frame (a float frame through its subframe), then back to frame 1."""
        scene = bpy.context.window_manager.windows[0].scene
        out = []
        for frame in frames:
            scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
            out.append(tuple(round(v, 5) for v in obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).location))
        scene.frame_set(1)   # Back to the frame the programs key at.
        return out

    def played(obj, frame):
        return played_at(obj, [frame])[0]

    def layer_state(obj):
        """Every layer as a person edits it: name, mix mode, influence, mute, solo and each curve's keys, plus the
        active layer (an Undo must bring all of it back, not only what plays). Stated limit: Bezier handle coordinates
        are covered only through sampled playback (their types are compared)."""
        action = obj.animation_data.action
        slot = obj.animation_data.action_slot
        layers = []
        for layer in action.layers:
            bag = layer.strips[0].channelbag(slot) if len(layer.strips) and slot is not None else None
            curves = sorted((c.data_path, c.array_index,
                             tuple((tuple(round(v, 6) for v in k.co), k.interpolation, k.handle_left_type,
                                    k.handle_right_type) for k in c.keyframe_points))
                            for c in (bag.fcurves if bag else ()))
            layers.append((layer.name, layer.mix_mode, round(layer.influence, 6), layer.mute, layer.solo, curves))
        return layers, action.layers.active.name if action.layers.active else None

    base_names = [layer.name for layer in source.animation_data.action.layers]
    base_state = layer_state(source)   # The existing layer as edited, before ADD: commit, Undo and Redo keep it.
    # A mix mode other than ADD's default (Offset), so an adapter that dropped it fails: Subtract plays -X.
    declared = {'operation': 'ADD', 'layer': 'Commit sway', 'mix_mode': 'SUBTRACT', 'influence': 0.5, 'keys': [
        {'property': 'location', 'index': 0, 'frames': [{'frame': 1, 'value': 0.0}, {'frame': 20, 'value': 2.0}]}]}

    def added():
        action = live().animation_data.action
        layer = action.layers.get('Commit sway')
        if layer is None:
            return False
        slot = live().animation_data.action_slot
        bag = layer.strips[0].channelbag(slot) if len(layer.strips) and slot is not None else None
        # Exactly what was declared: one curve, location[0], with its two keys (nothing else committed).
        keyed = sorted((c.data_path, c.array_index, tuple(tuple(k.co) for k in c.keyframe_points))
                       for c in (bag.fcurves if bag else ()))
        return (keyed == [('location', 0, ((1.0, 0.0), (20.0, 2.0)))]
                # The existing layer exactly as it was (its X, Y and Z curves, keys and interpolation): base X is
                # already keyed, so ADD writes no anchor there.
                and layer_state(live())[0][:len(base_state[0])] == base_state[0]
                and [item.name for item in action.layers] == base_names + ['Commit sway']
                and action.layers.active.name == 'Commit sway' and layer.mix_mode == 'SUBTRACT'
                and abs(layer.influence - 0.5) < 1e-6
                # What the stack plays: the base's Z, and half the layer's X subtracted from the already-keyed base X
                # (0), at the keys and between them. Both curves are two keys 19 frames apart with Blender's default
                # easing (Bezier, auto-clamped: flat at both ends), the layer's 0 to 2 at half influence and the
                # base's 0 to 1, so at frame 5 X plays minus Z's eased value, strictly between 0 and the linear 4/19
                # (eased slower at the start); a linear or constant layer key, or a base Z that lost its easing,
                # misses.
                and played(live(), 20) == (-1.0, 0.0, 1.0) and played(live(), 1) == (0.0, 0.0, 0.0)
                and eased_at_5(played(live(), 5)))

    custom_case('anim_layer_add', [op('anim_layer', handle(cube()), declared)], added,
                lambda: layer_state(live()) == base_state and played(live(), 20) == (0.0, 0.0, 1.0)
                and 0.0 < played(live(), 5)[2] < 4 / 19 - 0.01, writes=[cube()])

    anim_layers = __import__('angelo_agent.anim_layers', fromlist=['run'])
    live_params = dict(declared, keys=[dict(declared['keys'][0], frames=[[1, 0.0], [20, 2.0]])])   # Operator shape.
    anim_layers.run(bpy.context, cube(), live_params)   # The two-layer stack Merge All merges, live this time.
    # A post-roll base X key past the scene's range (the bake interval ends at frame_end + 1), with a distinctive
    # value: Merge All must keep it exactly, frame and value.
    post_roll = (float(window.scene.frame_end + 50), 0.25)
    merged = cube().animation_data.action
    base_bag = merged.layers[0].strips[0].channelbag(cube().animation_data.action_slot)
    base_bag.fcurves.find('location', index=0).keyframe_points.insert(*post_roll)
    bpy.ops.ed.undo_push(message='Commit effect anim_layer stack')
    queries.invalidate()
    # Every whole frame Merge All bakes (with no frame_range, the scene's range and its margin: 0 to 251 for 1-250),
    # so a wrong baked sample anywhere in it shows.
    start, end = anim_layers.frame_range(window.scene, {})
    frames = range(int(math.floor(start)), int(math.ceil(end)) + 1)
    # The bake's frames themselves, from the scene's bounds (the doc's default: every whole frame from one before its
    # start to one after its end), not from frame_range: X keyed at exactly those frames, and the base-only Y and Z
    # curves kept as they were (only what the upper layer animates is baked).
    expected_frames = [float(f) for f in range(window.scene.frame_start - 1, window.scene.frame_end + 2)]

    def base_rows(obj):
        layers, _active = layer_state(obj)
        return [row for row in layers[0][5] if row[:2] in (('location', 1), ('location', 2))]
    kept_rows = base_rows(cube())

    def baked_exactly():
        action = live().animation_data.action
        slot = live().animation_data.action_slot
        bag = action.layers[0].strips[0].channelbag(slot) if len(action.layers[0].strips) else None
        x = bag.fcurves.find('location', index=0) if bag else None
        keys = [tuple(k.co) for k in x.keyframe_points] if x else []
        # The bake interval exactly, and the post-roll key past it kept, frame and value.
        return [k[0] for k in keys] == expected_frames + [post_roll[0]] and keys[-1] == post_roll and \
            base_rows(live()) == kept_rows

    def plays(expected):
        return all(max(abs(a - b) for a, b in zip(got, want)) < 1e-4
                   for got, want in zip(played_at(live(), frames), expected))
    stack = played_at(cube(), frames)
    before = layer_state(cube())
    custom_case('anim_layer_merge_all', [op('anim_layer', handle(cube()), {'operation': 'FLATTEN'})],
                lambda: len(live().animation_data.action.layers) == 1 and baked_exactly() and plays(stack),
                lambda: layer_state(live()) == before and plays(stack), writes=[cube()])


def curve_moves_never_roll_back():
    """Regression: with the window's active depsgraph, moving a curve, lattice or text after an Undo,
    or while disabled or hidden, rolled back on stale cached bounds. Each commits and is checked live."""
    window = bpy.context.window_manager.windows[0]
    outcomes = {}
    for kind in ('poly', 'bezier', 'lattice', 'text'):
        for state in ('after_undo', 'disabled', 'hidden'):
            if kind == 'lattice':
                data = bpy.data.lattices.new('QA Fidelity ' + kind)
            elif kind == 'text':
                data = bpy.data.curves.new('QA Fidelity ' + kind, 'FONT')
                data.body = 'Hi'
            else:
                data = bpy.data.curves.new('QA Fidelity ' + kind, 'CURVE')
                data.dimensions = '3D'
                spline = data.splines.new('BEZIER' if kind == 'bezier' else 'POLY')
                points = spline.bezier_points if kind == 'bezier' else spline.points
                points.add(2)
                for index, point in enumerate(points):
                    point.co = (index, 0, 0.5 * index) if kind == 'bezier' else (index, 0, 0.5 * index, 1)
            obj = bpy.data.objects.new('QA Fidelity T', data)
            window.scene.collection.objects.link(obj)
            if state == 'disabled':
                obj.hide_viewport = True
            elif state == 'hidden':
                obj.hide_set(True)
            bpy.context.evaluated_depsgraph_get()
            bpy.ops.ed.undo_push(message='QA fidelity baseline')
            if state == 'after_undo':
                obj.location.x += 1
                bpy.ops.ed.undo_push(message='QA fidelity plain move')
                bpy.ops.ed.undo()
                obj = window.scene.objects['QA Fidelity T']
            queries.invalidate()
            value = args_for(window, [op('transform', handle(obj), {'location': [2, 0, 0]})], writes=[obj])
            job = native.begin(window, 'angelo_scene_program', value)
            if settle(job).get('ready_to_commit'):
                bpy.ops.angelo.commit_effects_qa('EXEC_DEFAULT', True, program_id=job.id)
            obj = window.scene.objects['QA Fidelity T']
            outcomes[kind + '_' + state] = job.result.get('status') == 'committed' and abs(obj.location.x - 2) < 1e-6
            report.setdefault('fidelity_errors', {})[kind + '_' + state] = job.result.get('error')
            window.scene.collection.objects.unlink(obj)
            bpy.data.objects.remove(obj)
            queries.invalidate()
    report['cases']['curve_moves'] = outcomes
    check('curve_lattice_and_text_moves_commit_with_the_active_depsgraph', all(outcomes.values()))


def settings_refuse_outside_object_mode():
    from angelo_agent import live_checks

    window = bpy.context.window
    scene = window.scene
    active = window.view_layer.objects.active
    bpy.ops.mesh.primitive_cube_add()
    obj = window.view_layer.objects.active
    mesh = obj.data
    baseline = scene.render.resolution_percentage
    window.view_layer.objects.active = obj
    try:
        for mode in ('EDIT', 'SCULPT', 'TEXTURE_PAINT', 'VERTEX_PAINT', 'WEIGHT_PAINT'):
            observed = scene_settings.execute(window, {})
            entry = {key: observed[key] for key in ('handle', 'revision')}
            arguments = args_for(window, [op('property_set', entry['handle'], {
                'values': {'render.resolution_percentage': 72 if baseline != 72 else 73}})])
            arguments['write_set'] = [entry]
            job = native.begin(window, 'angelo_scene_program', arguments)
            try:
                check(mode + '_settings_job_ready', settle(job).get('ready_to_commit'))
                check(mode + '_entered', 'FINISHED' in bpy.ops.object.mode_set(mode=mode) and obj.mode == mode)
                with patch.object(live_checks, 'verify_live') as verify:
                    result = checked_settings_commit(job)
                check(mode + '_settings_commit_refuses_before_live_write',
                      result.get('error_code') == 'UNSUPPORTED' and 'Object or Pose Mode' in result.get('error', '')
                      and result.get('scene_changed') is False and result.get('partial_changes_possible') is False
                      and scene.render.resolution_percentage == baseline and not verify.called and no_stages())
            finally:
                if obj.mode != 'OBJECT':
                    bpy.ops.object.mode_set(mode='OBJECT')
                job.cancel()
    finally:
        window.view_layer.objects.active = active
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def anime_effects():
    """Every anime_* kind commits what its program declared, through the same commit/Undo/Redo harness (2.3.0: the
    coverage check named all twelve as uncovered). Character parts are made on a base made in the same program."""
    wrapped_kinds_ready()
    window = bpy.context.window_manager.windows[0]
    live = lambda: bpy.context.window_manager.windows[0].scene.objects
    scene = lambda: scene_settings.execute(bpy.context.window_manager.windows[0], {})['handle']
    base = op('anime_character_base', None, {'name': 'QA Anime Base', 'alias': 'qab', 'subdiv_levels': 0})

    def made(*names):
        return lambda: all(name in live() for name in names)

    def gone(*names):
        return lambda: not any(name in live() for name in names)

    custom_case('anime_character_base', [base], lambda: 'QA Anime Base' in live() and live()['QA Anime Base'].type == 'MESH',
                gone('QA Anime Base'), scene=True)
    custom_case('anime_eye_kit', [base, op('anime_eye_kit', '$qab', {'name_prefix': 'QA Eyes', 'alias': 'qae'})],
                lambda: 'QA Anime Base' in live() and any(obj.name.startswith('QA Eyes') for obj in live()),
                lambda: not any(obj.name.startswith('QA Eyes') for obj in live()) and 'QA Anime Base' not in live(),
                scene=True)
    custom_case('anime_hair_style', [base, op('anime_hair_style', '$qab', {'name': 'QA Hair', 'alias': 'qah', 'seed': 7})],
                made('QA Anime Base', 'QA Hair'), gone('QA Anime Base', 'QA Hair'), scene=True)
    custom_case('anime_garment_fit', [base, op('anime_garment_fit', '$qab', {'garment_preset': 'TUNIC_TOP',
                                                                             'name': 'QA Top', 'alias': 'qat'})],
                made('QA Anime Base', 'QA Top'), gone('QA Anime Base', 'QA Top'), scene=True)

    def shadowed():
        body = live().get('QA Anime Base')
        return body is not None and any(
            slot.material is not None and slot.material.name.endswith('_FaceSDF')
            and slot.material.node_tree is not None
            and slot.material.node_tree.nodes.get('AnimeFaceSDF') is not None
            for slot in body.material_slots)
    custom_case('anime_face_sdf_shader', [
        base, op('light_create', None, {'name': 'QA Anime Sun', 'alias': 'qas', 'settings': {'light_type': 'SUN'},
                                        'location': [2.0, -3.0, 3.0], 'look_at': [0.0, 0.0, 1.4]}),
        op('anime_face_sdf_shader', '$qab', {'light_target': '$qas', 'sdf_resolution': 128})],
        shadowed, gone('QA Anime Base', 'QA Anime Sun'), scene=True, file_fallback=True)
    custom_case('anime_character_check', [base, op('anime_character_check', '$qab', {})],
                made('QA Anime Base'), gone('QA Anime Base'), scene=True)
    custom_case('anime_hair_strand', [op('anime_hair_strand', None, {'name': 'QA Strand', 'alias': 'qastr'})],
                made('QA Strand'), gone('QA Strand'), scene=True)

    source = cube()
    slots = len(source.material_slots)
    custom_case('anime_cel_shader', [op('anime_cel_shader', handle(source), {'base_color': [0.3, 0.5, 0.8, 1.0],
                                                                              'material_name': 'QA Cel'})],
                lambda: any(slot.material is not None and slot.material.name.startswith('QA Cel')
                            for slot in live()['Cube'].material_slots),
                lambda: len(live()['Cube'].material_slots) == slots
                and not any(slot.material is not None and slot.material.name.startswith('QA Cel')
                            for slot in live()['Cube'].material_slots), writes=[source])
    source = cube()
    custom_case('anime_outline', [op('anime_outline', handle(source), {'modifier_name': 'QA Outline'})],
                lambda: live()['Cube'].modifiers.get('QA Outline') is not None,
                lambda: live()['Cube'].modifiers.get('QA Outline') is None, writes=[source])
    source = cube()
    custom_case('anime_face_normals', [op('anime_face_normals', handle(source), {'apply': False})],
                lambda: any(mod.type == 'DATA_TRANSFER' for mod in live()['Cube'].modifiers)
                or live()['Cube'].data.has_custom_normals,
                lambda: not any(mod.type == 'DATA_TRANSFER' for mod in live()['Cube'].modifiers)
                and not live()['Cube'].data.has_custom_normals, writes=[source])
    source = cube()
    custom_case('anime_lineart', [op('anime_lineart', handle(source), {'name': 'QA Line Art', 'alias': 'qala'})],
                made('QA Line Art'), gone('QA Line Art'), writes=[source], scene=True)
    before = bpy.context.window_manager.windows[0].scene.view_settings.view_transform
    other = 'Standard' if before != 'Standard' else 'AgX'
    custom_case('anime_lighting', [op('anime_lighting', scene(), {'view_transform': other})],
                lambda: bpy.context.window_manager.windows[0].scene.view_settings.view_transform == other,
                lambda: bpy.context.window_manager.windows[0].scene.view_settings.view_transform == before, scene=True)

    c1 = [[-0.05, -0.15, 0.10], [-0.05, -0.15, 0.0], [-0.05, -0.15, -0.10]]
    c2 = [[0.05, -0.15, 0.10], [0.05, -0.15, 0.0], [0.05, -0.15, -0.10]]
    custom_case('stylized_hair_panel',
                [op('stylized_hair_panel', None, {'preset': 'FRONT_BANGS', 'name': 'QA HairPanel', 'alias': 'qhp'})],
                made('QA HairPanel'), gone('QA HairPanel'), scene=True)
    custom_case('stylized_hair_wall_and_highlight', [
        op('stylized_hair_wall', None, {'guide_points': [c1, c2], 'profile': 'CRESCENT', 'extrude_thickness': 0.018,
                                        'name': 'QA HairWall', 'alias': 'qhw'}),
        op('stylized_hair_highlight', '$qhw', {'preset': 'DOUBLE_HALO', 'material_name': 'QA HairHighlight'}),
    ], lambda: 'QA HairWall' in live() and any(
        slot.material is not None and slot.material.name.startswith('QA HairHighlight')
        for slot in live()['QA HairWall'].material_slots),
        gone('QA HairWall'), scene=True)
    custom_case('stylized_hair_braid',
                [op('stylized_hair_braid', None, {
                    'guide_points': [[0.14, 0.0, 0.06], [0.15, 0.02, -0.10], [0.14, 0.0, -0.26]],
                    'link_count': 6, 'strands': 3, 'name': 'QA HairBraid', 'alias': 'qhb'})],
                made('QA HairBraid'), gone('QA HairBraid'), scene=True)
    hair_spec_payload = json.dumps({
        'img_w': 256, 'img_h': 256,
        'scalp_cap': {'layer': 'L1_Scalp', 'clearance_mm': 2.0, 'thickness_mm': 1.0},
        'layers': [{
            'name': 'L5_OuterBase', 'dome_offset_mm': 14.0, 'max_width_px': 32.0, 'thickness_mm': 4.0,
            'locks': [{'id': 'QA_HS_01', 'view': '000', 'center_px': [[128, 72], [124, 130], [128, 178]], 'widths_px': [18, 14, 2]}],
        }],
    })
    custom_case('stylized_hair_spec', [
        op('create_primitive', None, {'primitive': 'UV_SPHERE', 'radius': 0.11, 'location': [0, 0, 0.12], 'name': 'QA HairHead', 'alias': 'qhh'}),
        op('camera_create', None, {'name': 'QA HairCam', 'alias': 'qhc', 'location': [0, -0.75, 0.12], 'look_at': [0, 0, 0.12],
                                   'settings': {'lens': 85}}),
        op('stylized_hair_spec', None, {
            'head_object': '$qhh', 'cameras': ['$qhc'], 'camera_views': ['000'],
            'spec_json': hair_spec_payload, 'name': 'QA HairSpec', 'alias': 'qhs',
        }),
    ], lambda: 'QA HairSpec' in live() and 'angelo_hair_spec_json' in live()['QA HairSpec'] and len(live()['QA HairSpec'].children) == 2,
        gone('QA HairSpec', 'QA HairHead', 'QA HairCam'), scene=True)

    cloth_body = op('anime_character_base', None, {'name': 'QA ClothBody', 'alias': 'qcb', 'subdiv_levels': 0})
    cloth_top = op('anime_garment_fit', '$qcb', {'garment_preset': 'TUNIC_TOP', 'name': 'QA ClothTop', 'alias': 'qct'})
    custom_case('cloth_refit_pipeline', [
        cloth_body, cloth_top,
        op('cloth_refit_avatar', '$qct', {'body_object': '$qcb', 'sim_steps': 6, 'transfer_weights': False}),
        op('cloth_refit_clipping_fix', '$qct', {'body_object': '$qcb', 'fix_mode': 'REST_PUSH', 'max_iterations': 2}),
        op('cloth_refit_export_toggle', '$qct', {'body_object': '$qcb', 'export_mode': 'BOTH'}),
    ], lambda: 'QA ClothTop' in live() and live()['QA ClothTop'].data.shape_keys is not None
               and 'QA ClothBody' in live() and 'cloth_QA_ClothTop' in live()['QA ClothBody'],
        gone('QA ClothBody', 'QA ClothTop'), scene=True, file_fallback=True)


def run():
    try:
        native.register(); bpy.utils.register_class(EffectCommit)
        bpy.context.preferences.edit.use_global_undo = True
        bpy.context.preferences.filepaths.file_preview_type = 'NONE'
        # Separate preparation, operation, validation and read-back yields so
        # each feature must survive multiple ownership transfers before commit.
        with patch.object(native.BlenderProgramBackend, 'memory_staging', STORAGE_MODE == 'native'), \
                patch.object(native.BlenderProgramBackend, 'fuse_phases', False):
            rotations(); mesh_and_material_effects(); pointer_effects(); creation_and_weights(); camera_light_effects()
            next_turn_with_existing_node_pointer(); shade_stack_and_parent_hydration()
            silent_rotation_mode_mismatch_rolls_back(); rollback_after_transform_and_pointer()
            native_coverage_effects()
            animation_editing_effects()
            merged_track_effects()
            anim_layer_effects()
            curve_moves_never_roll_back()
            hand_grab_prop_effects()
            waves_cases.run(SimpleNamespace(**globals()))   # This script's own helpers (not sys.modules' __main__).
            anime_effects()
            body_pose_effects()
            settings_refuse_outside_object_mode()
        check('every_current_closed_kind_has_committed_state_coverage', seen == set(OPERATION_SCHEMAS),
              {'missing': sorted(set(OPERATION_SCHEMAS) - seen), 'unknown': sorted(seen - set(OPERATION_SCHEMAS))})
        report['success'] = True
    except Exception:
        report.update(success=False, error=traceback.format_exc())
    finally:
        native.cleanup_all()
        (OUT/'results.json').write_text(json.dumps(report, indent=2))
        print('ANGELO_COMMIT_EFFECTS', json.dumps(report), flush=True)
        bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(run, first_interval=1)
