# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Target-local MANIFOLD/EXACT boolean kernel with disjoint solid-cutter batching,
winding/shear/material/weight preservation, coplanar cleanup, and invariant rollback.
"""

import math
import bpy
import bmesh
from mathutils import Matrix

from .action_boolean_invariants import (
    bm_aabb as _bm_aabb,
    bm_invariants,  # noqa: F401 - re-exported for callers & tests.
    bm_invariants_raw as _bm_invariants_raw,
    cleanup_coplanar as _cleanup_coplanar,
    is_single_plane as _is_single_plane,
    mesh_invariants,  # noqa: F401 - re-exported for callers & tests.
    public_invariants as _public_invariants,
)
from .action_boolean_spec import MAX_BOOLEAN_CORNERS, cutter_references, group_disjoint_cutters
from .action_budget import _modifier_bound, _update_stage
from .action_context import _check_counts, _mesh, _readback
from .action_schema_types import MAX_EDGES, MAX_FACES, MAX_VERTICES
from .action_spatial import world_bounds
from . import mesh_transform
from .refusal_codes import RefusalError
from .rna_fields import property_declarations

_SOLVER_COMPILED = {}


def _cleanup_temps(context, temps_obj, temps_mesh):
    """Unlink temporary stage objects, purge them from the stage depsgraph while alive, then remove IDs."""
    from . import stage_routes
    unlinked = False
    for temp_obj in temps_obj:
        try:
            context.render_baselines.pop(temp_obj, None)
        except Exception:  # noqa: BLE001
            pass
        try:
            if context.collection.objects.get(temp_obj.name) == temp_obj:
                context.collection.objects.unlink(temp_obj)
                unlinked = True
        except ReferenceError:
            pass
    flushed = True
    if unlinked:
        try:
            stage_routes.guarded(context, context.view_layer.update)
        except Exception:  # noqa: BLE001
            flushed = False
    if not flushed:
        for block in (*temps_obj, *temps_mesh):
            try:
                if block not in context.created_ids:
                    context.created_ids.append(block)
            except ReferenceError:
                pass
        return
    for temp_obj in temps_obj:
        try:
            context.owned_ids.discard(temp_obj)
        except ReferenceError:
            pass
        try:
            bpy.data.objects.remove(temp_obj, do_unlink=True)
        except ReferenceError:
            pass
    for temp_mesh in temps_mesh:
        try:
            context.owned_ids.discard(temp_mesh)
        except ReferenceError:
            pass
        try:
            bpy.data.meshes.remove(temp_mesh, do_unlink=True)
        except ReferenceError:
            pass


def _solver_compiled(context, solver):
    """Verify real compiled solver support once per process (not just RNA enum membership)."""
    if solver in _SOLVER_COMPILED:
        return _SOLVER_COMPILED[solver]
    temps_obj, temps_mesh = [], []
    try:
        ma = bpy.data.meshes.new('__angelo_bool_probe_a')
        temps_mesh.append(ma)
        context.owned_ids.add(ma)
        mb = bpy.data.meshes.new('__angelo_bool_probe_b')
        temps_mesh.append(mb)
        context.owned_ids.add(mb)
        for m, offset in ((ma, (0.0, 0.0, 0.0)), (mb, (0.5, 0.0, 0.0))):
            bm = bmesh.new()
            try:
                bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation(offset))
                bm.to_mesh(m)
            finally:
                bm.free()
        oa = bpy.data.objects.new('__angelo_bool_probe_oa', ma)
        temps_obj.append(oa)
        context.owned_ids.add(oa)
        ob = bpy.data.objects.new('__angelo_bool_probe_ob', mb)
        temps_obj.append(ob)
        context.owned_ids.add(ob)
        context.collection.objects.link(oa)
        context.collection.objects.link(ob)
        mod = oa.modifiers.new('__angelo_probe', 'BOOLEAN')
        prop = property_declarations(mod.bl_rna).get('solver')
        if prop is None or not any(item.identifier == solver for item in prop.enum_items):
            _SOLVER_COMPILED[solver] = False
            return False
        mod.operation, mod.operand_type, mod.object, mod.solver = 'DIFFERENCE', 'OBJECT', ob, solver
        _update_stage(context)
        eval_a = oa.evaluated_get(context.view_layer.depsgraph)
        em = eval_a.to_mesh()
        try:
            supported = em is not None and len(em.polygons) > 0
        finally:
            eval_a.to_mesh_clear()
        _SOLVER_COMPILED[solver] = supported
        return supported
    except Exception:  # noqa: BLE001
        _SOLVER_COMPILED[solver] = False
        return False
    finally:
        _cleanup_temps(context, temps_obj, temps_mesh)


def default_boolean_solver(modifier):
    """Return modifier's current solver without silently overriding Blender's default."""
    return modifier.solver


def _target_inverse(obj):
    """The target's world inverse: a collapsed target (mesh_transform.collapsed) or one with no inverse is a
    VALIDATION refusal; a thin, full-rank one is kept (mesh_transform.inverse)."""
    if mesh_transform.collapsed(obj):
        raise RefusalError('mesh_boolean target is collapsed (a zero scale)', code='VALIDATION')
    try:
        return mesh_transform.inverse(obj.matrix_world.copy())
    except mesh_transform.SingularTransform:
        raise RefusalError('mesh_boolean target has a singular transform', code='VALIDATION') from None


def _prepare_local_cutter(cutter_obj, target_inv, target_mats, depsgraph):
    """Evaluate cutter (modifiers + shape keys) into target-local space with handedness & material remap."""
    eval_obj = cutter_obj.evaluated_get(depsgraph) if depsgraph is not None else cutter_obj
    # A flat cutter (a zero scale, authored or evaluated) has no winding of its own: refused before its faces are
    # baked, never left to a determinant's rounding residue (mesh_transform.collapsed). A thin one is kept: its
    # relative matrix needs only a finite, non-zero determinant.
    if mesh_transform.collapsed(cutter_obj):
        raise RefusalError('mesh_boolean cutter is collapsed (a zero scale)', code='VALIDATION')
    rel = target_inv @ eval_obj.matrix_world
    det = mesh_transform.determinant(rel)
    if det == 0.0 or not math.isfinite(det):
        raise RefusalError('mesh_boolean cutter has a singular transform', code='VALIDATION')
    src_mesh = eval_obj.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph) if depsgraph is not None else cutter_obj.data
    try:
        if src_mesh is None:
            raise RefusalError('mesh_boolean cutter evaluated to no mesh', code='VALIDATION')
        nv, ne, nf, nl = len(src_mesh.vertices), len(src_mesh.edges), len(src_mesh.polygons), len(src_mesh.loops)
        _check_counts(nv, ne, nf)
        if nl > MAX_BOOLEAN_CORNERS:
            raise RefusalError('mesh_boolean cutter exceeds corner budget', code='LIMIT_EXCEEDED')
        uv_names = list(src_mesh.uv_layers.keys())
        cbm = bmesh.new()
        try:
            cbm.from_mesh(src_mesh)
            mesh_transform.bake(cbm, rel)   # A mirroring cutter keeps its faces out; its normals are fresh after.
            if any(not math.isfinite(val) or abs(val) > 100000 for v in cbm.verts for val in v.co):
                raise RefusalError('mesh_boolean cutter has non-finite or unbounded coordinates', code='VALIDATION')
            mat_to_target = {}
            for ti, tmat in enumerate(target_mats):
                if tmat is not None and tmat not in mat_to_target:
                    mat_to_target[tmat] = ti
            cutter_mats = [slot.material for slot in cutter_obj.material_slots]
            remap = {ci: (mat_to_target.get(cm, 0) if cm is not None else 0) for ci, cm in enumerate(cutter_mats)}
            for face in cbm.faces:
                face.material_index = remap.get(face.material_index, 0)
            inv = _bm_invariants_raw(cbm, normals_fresh=True)   # bake just refreshed them.
            plane = (not inv['watertight']) and _is_single_plane(cbm)
            return cbm, inv, plane, _bm_aabb(cbm), (nv, ne, nf, nl), uv_names
        except Exception:
            cbm.free()
            raise
    finally:
        if depsgraph is not None:
            eval_obj.to_mesh_clear()


def _run_boolean_pass(context, target_obj, current_bm, target_mats, batch_items, operation_type, solver):
    """Execute one isolated target-local boolean pass (identical frame for single and batched cutters)."""
    temps_obj, temps_mesh = [], []
    try:
        work_mesh = bpy.data.meshes.new('__angelo_bool_work_mesh')
        temps_mesh.append(work_mesh)
        context.owned_ids.add(work_mesh)
        current_bm.to_mesh(work_mesh)
        for mat in target_mats:
            work_mesh.materials.append(mat)
        work_mesh.update()

        work_obj = bpy.data.objects.new('__angelo_bool_work', work_mesh)
        temps_obj.append(work_obj)
        context.owned_ids.add(work_obj)
        work_obj.matrix_world = Matrix.Identity(4)
        for vg in target_obj.vertex_groups:
            work_obj.vertex_groups.new(name=vg.name)
        context.collection.objects.link(work_obj)

        operand_mesh = bpy.data.meshes.new('__angelo_bool_operand_mesh')
        temps_mesh.append(operand_mesh)
        context.owned_ids.add(operand_mesh)
        if len(batch_items) == 1:
            batch_items[0][0].to_mesh(operand_mesh)
        else:
            batch_bm = bmesh.new()
            try:
                for item in batch_items:
                    for uv_name in item[5]:
                        if batch_bm.loops.layers.uv.get(uv_name) is None:
                            batch_bm.loops.layers.uv.new(uv_name)
                for item in batch_items:
                    piece = bpy.data.meshes.new('__angelo_bool_piece')
                    temps_mesh.append(piece)
                    context.owned_ids.add(piece)
                    item[0].to_mesh(piece)
                    batch_bm.from_mesh(piece)
                _check_counts(len(batch_bm.verts), len(batch_bm.edges), len(batch_bm.faces))
                batch_bm.to_mesh(operand_mesh)
            finally:
                batch_bm.free()
        for mat in target_mats:
            operand_mesh.materials.append(mat)
        operand_mesh.update()

        operand_obj = bpy.data.objects.new('__angelo_bool_operand', operand_mesh)
        temps_obj.append(operand_obj)
        context.owned_ids.add(operand_obj)
        operand_obj.matrix_world = Matrix.Identity(4)
        context.collection.objects.link(operand_obj)

        mod = work_obj.modifiers.new('__angelo_bool', 'BOOLEAN')
        mod.operation, mod.operand_type, mod.object, mod.solver = operation_type, 'OBJECT', operand_obj, solver

        _update_stage(context)
        deps = context.view_layer.depsgraph
        eval_obj = work_obj.evaluated_get(deps)
        eval_mesh = eval_obj.to_mesh(preserve_all_data_layers=True, depsgraph=deps)
        try:
            if eval_mesh is None or (len(eval_mesh.polygons) == 0 and len(current_bm.faces) > 0 and operation_type != 'INTERSECT'):
                raise RefusalError(
                    'BOOLEAN_EMPTY_RESULT: mesh_boolean (%s, solver=%s) produced an empty mesh; staged mesh rolled back'
                    % (operation_type, solver),
                    code='VALIDATION',
                )
            _check_counts(len(eval_mesh.vertices), len(eval_mesh.edges), len(eval_mesh.polygons))
            out_bm = bmesh.new()
            try:
                out_bm.from_mesh(eval_mesh)
                out_bm.normal_update()
                if any(not math.isfinite(val) or abs(val) > 100000 for v in out_bm.verts for val in v.co):
                    raise RefusalError('mesh_boolean produced non-finite or unbounded coordinates', code='VALIDATION')
                return out_bm
            except Exception:
                out_bm.free()
                raise
        finally:
            eval_obj.to_mesh_clear()
    finally:
        _cleanup_temps(context, temps_obj, temps_mesh)


def apply_mesh_boolean(context, obj, operation):
    """Execute staged target-local mesh_boolean with disjoint solid batching and strict rollback."""
    mesh = _mesh(context, obj, topology=True)
    params = operation['parameters']
    refs = cutter_references(params)
    cutters = []
    for ref in refs:
        cutter = context.resolve(ref)
        if cutter == obj:
            raise RefusalError('mesh_boolean cutter resolves to the target itself', code='VALIDATION')
        _mesh(context, cutter, readonly=True)
        cutters.append(cutter)

    _update_stage(context)
    # On the transforms the update just evaluated (a constraint's influence set before this call counts), and before
    # world_bounds evaluates a collapsed cutter's modifiers (to_mesh): review of 55b7ead2602.
    for cutter in cutters:
        if mesh_transform.collapsed(cutter):
            raise RefusalError('mesh_boolean cutter is collapsed (a zero scale)', code='VALIDATION')
    deps = context.view_layer.depsgraph
    target_inv = _target_inverse(obj)
    target_mats = [slot.material for slot in obj.material_slots]
    aabbs = [world_bounds(cutter, deps, require_geometry=True) for cutter in cutters]

    prepared = []
    current_bm = bmesh.new()
    try:
        current_bm.from_mesh(mesh)
        before_raw = _bm_invariants_raw(current_bm)
        for cutter in cutters:
            prepared.append(_prepare_local_cutter(cutter, target_inv, target_mats, deps))

        op_type = params['operation']
        requested = params['solver']
        manifold_ok = before_raw['watertight'] and all(
            item[1]['watertight'] or (item[2] and op_type == 'DIFFERENCE') for item in prepared
        )
        if requested == 'MANIFOLD':
            if not _solver_compiled(context, 'MANIFOLD'):
                raise RefusalError('BOOLEAN_SOLVER_UNAVAILABLE: MANIFOLD solver is not compiled in this build',
                                   code='UNSUPPORTED')
            if not manifold_ok:
                raise RefusalError(
                    'BOOLEAN_NON_MANIFOLD_INPUT: MANIFOLD solver requires watertight target and solid/plane cutters; '
                    'omit solver or use solver="EXACT" for open/non-manifold meshes',
                    code='VALIDATION',
                )
            solver_used = 'MANIFOLD'
        elif requested is None:
            solver_used = 'MANIFOLD' if (manifold_ok and _solver_compiled(context, 'MANIFOLD')) else 'EXACT'
        else:
            solver_used = requested

        batchable = [bool(item[1]['watertight']) for item in prepared]
        counts = [item[4] for item in prepared]
        batches = group_disjoint_cutters(
            aabbs, operation=op_type, batchable=batchable, counts=counts,
            limits=(MAX_VERTICES, MAX_EDGES, MAX_FACES, MAX_BOOLEAN_CORNERS),
        )

        pass_before_raw = before_raw
        for batch in batches:
            batch_items = [prepared[i] for i in batch]
            next_bm = _run_boolean_pass(context, obj, current_bm, target_mats, batch_items, op_type, solver_used)
            next_raw = _bm_invariants_raw(next_bm)
            if (pass_before_raw['watertight'] and pass_before_raw['finite_volume']
                    and next_raw['watertight'] and next_raw['finite_volume']
                    and all(item[1]['watertight'] for item in batch_items)):
                vol_tol = max(1e-6, 1e-4 * max(abs(pass_before_raw['raw_volume']), 1e-6))
                if op_type in ('DIFFERENCE', 'INTERSECT') and next_raw['raw_volume'] > pass_before_raw['raw_volume'] + vol_tol:
                    next_bm.free()
                    raise RefusalError('BOOLEAN_INVERTED_OPERAND: %s increased solid volume' % op_type, code='VALIDATION')
                if op_type == 'UNION' and next_raw['raw_volume'] + vol_tol < pass_before_raw['raw_volume']:
                    next_bm.free()
                    raise RefusalError('BOOLEAN_INVERTED_OPERAND: UNION decreased solid volume', code='VALIDATION')
            current_bm.free()
            current_bm = next_bm
            pass_before_raw = next_raw

        after_raw = pass_before_raw
        cleaned, dissolved = False, 0
        if params['cleanup_coplanar']:
            cut_boxes = [item[3] for item in prepared if item[3] is not None]
            current_bm, after_raw, cleaned, dissolved = _cleanup_coplanar(current_bm, after_raw, cut_boxes)

        if params['strict_manifold'] and before_raw['watertight']:
            if len(current_bm.faces) == 0:
                raise RefusalError(
                    'BOOLEAN_EMPTY_RESULT: mesh_boolean (%s, solver=%s) produced an empty mesh from a watertight '
                    'input; staged mesh rolled back' % (op_type, solver_used),
                    code='VALIDATION',
                )
            if not after_raw['watertight'] or after_raw['non_manifold_edges'] > 0 or after_raw['boundary_edges'] > 0:
                raise RefusalError(
                    'BOOLEAN_NON_MANIFOLD: mesh_boolean (%s, solver=%s) produced non-manifold or open geometry '
                    'from a watertight input (non_manifold_edges=%d, boundary_edges=%d); staged mesh rolled back'
                    % (op_type, solver_used, after_raw['non_manifold_edges'], after_raw['boundary_edges']),
                    code='VALIDATION',
                )

        _check_counts(len(current_bm.verts), len(current_bm.edges), len(current_bm.faces))
        _modifier_bound(context, obj, shape_override={
            'vertices': len(current_bm.verts), 'edges': len(current_bm.edges), 'faces': len(current_bm.faces),
        })
        current_bm.to_mesh(mesh)
        mesh.update()
        context.topology_versions[obj] = context.topology_versions.get(obj, 0) + 1
    finally:
        current_bm.free()
        for item in prepared:
            item[0].free()

    return _readback(
        obj, operation,
        boolean_operation=params['operation'],
        solver=solver_used,
        cutter_count=len(cutters),
        batches=len(batches),
        coplanar_cleaned=cleaned,
        faces_dissolved=dissolved,
        invariants_before=_public_invariants(before_raw),
        invariants=_public_invariants(after_raw),
        topology_step=context.topology_versions[obj],
    )
