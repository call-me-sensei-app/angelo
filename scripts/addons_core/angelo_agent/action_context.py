# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Disposable staged ID ownership, base-mesh guards and bounded selections.

The executor supplies copies only. This module never resolves global names or
evaluates a dependency graph; action_budget owns pre-evaluation work limits."""

import copy
import math
import re
import weakref
import bpy
import numpy as np
from mathutils import Vector
from .refusal_codes import RefusalError
from .action_schema_types import MAX_VERTICES, MAX_EDGES, MAX_FACES
from .action_schemas import INDEXED_KINDS
from .action_topology import topology_digest
from .action_selectors import SELECTION_OVER, select_edges, select_faces
from . import mesh_buffers


def _local(block):
    if block is None or block.library is not None or getattr(block, 'override_library', None) is not None:
        raise RefusalError('Native actions require local non-linked staged IDs', code='INTERNAL_ERROR')



def _require_subdivision(level):
    if level and not bpy.app.build_options.opensubdiv:
        raise RefusalError('Subdivision is unavailable: this Blender build lacks OpenSubdiv', code='UNSUPPORTED')



class StagedActionContext:
    """Concrete executor/kernel contract. Constructor objects MUST be copies.

    objects maps document handles to staged objects; aliases maps ``$name`` to
    creations in this program. private single-user object data is required for
    mutation. owned_ids can additionally contain copied Actions/node groups.
    The collection and its scene must be disposable staging resources.
    """

    def __init__(self, scene, collection, objects=None, aliases=None, owned_ids=None, view_layer=None,
                 scene_handles=(), extras=None, operations=None):
        _local(scene)
        _local(collection)
        self.scene, self.collection = scene, collection
        # Document handles of the bound live scene. Its allow-listed settings
        # were copied into this private stage scene, which stands in for it.
        self.scene_handles = frozenset(scene_handles)
        # Small JSON state kernels hand to commit, persisted with the stage
        # (world_configure's intended environment image).
        self.extras = {} if extras is None else extras
        raw_ops = operations if operations is not None else (self.extras.get('program_operations') or ())
        self.operations = tuple(copy.deepcopy(op) for op in raw_ops)
        self._stage_owned_ids = None
        self.live_scene = None
        self.view_layer = view_layer or scene.view_layers[0]
        if self.view_layer.id_data != scene:
            raise RefusalError('The staged view layer must belong to the staged scene', code='INTERNAL_ERROR')
        self.objects, self.aliases = {}, {}
        self.created_ids = []
        self.owned_ids = set(owned_ids or ()) | {scene, collection}
        self.node_bounds = {}
        self.node_graphs = {}
        # Each staged object's render-time bound when first seen: a program never raises one past
        # MAX_RENDER_VERTICES, and an object already above it can still be edited or lowered (action_budget).
        self.render_baselines = {}
        self.members = None  # Session numbers of the stage collection's objects during action_budget.assert_stage_budgets.
        self.borrowing = None  # Live materials the stage reads in place (stage_borrowing), set by the backend.
        self.topology_versions = {}
        self.result_sets = {}
        for reference, staged in (objects or {}).items():
            self.admit_object(reference, staged)
        for alias, staged in (aliases or {}).items():
            reference = alias if alias.startswith('$') else '$' + alias
            self.aliases[reference] = staged
            self.owned_ids.add(staged)
            if staged.data is not None:
                self.owned_ids.add(staged.data)
            self.assert_staged(staged)
            self.topology_versions[staged] = 0
        global _LAST_CONTEXT
        _LAST_CONTEXT = weakref.ref(self)

    def admit_object(self, reference, staged):
        if type(reference) is not str or not reference or reference.startswith('$') or reference in self.objects:
            raise RefusalError('Staged objects require unique document handles', code='INTERNAL_ERROR')
        self.objects[reference] = staged
        self.owned_ids.add(staged)
        if staged.data is not None:
            self.owned_ids.add(staged.data)
        self.assert_staged(staged)
        self.topology_versions[staged] = 0
        return staged

    def track_id(self, block):
        _local(block)
        if block not in self.owned_ids:
            self.owned_ids.add(block)
            self.created_ids.append(block)
        return block

    def track_reference_id(self, block):
        """Record a reference copy in owned_ids ONLY (not created_ids) so stage_links.references keeps its marker."""
        _local(block)
        self.owned_ids.add(block)
        if self._stage_owned_ids is not None and block not in self._stage_owned_ids:
            self._stage_owned_ids.append(block)
        return block

    def untrack_id(self, block):
        """Forget a created ID the document came to use (``wrapped_op_guards.claim``): the stage's cleanup never
        removes it. Only an ID this stage created, never one it was given."""
        if block in self.created_ids:
            self.created_ids[:] = [other for other in self.created_ids if other != block]
            self.owned_ids.discard(block)

    def refresh_id(self, previous, current):
        """Replace an owned RNA wrapper after its ID changes RNA subtype.

        Refined wrappers compare unequal even though they address the same ID.
        Preserve the exact ID identity and ledger size; this grants no ownership
        of a different ID and does not count a subtype change as a creation.
        """
        _local(current)
        identity = lambda block: (block.as_pointer(), block.session_uid, block.id_type)
        if previous not in self.owned_ids or identity(previous) != identity(current):
            raise RefusalError('Only the same already-owned ID may refresh its RNA wrapper', code='INTERNAL_ERROR')
        if previous != current:
            self.owned_ids.remove(previous)
            self.owned_ids.add(current)
            self.created_ids[:] = [current if block == previous else block for block in self.created_ids]
        return current

    def add_object(self, staged, alias=None):
        self.track_id(staged)
        if staged.data is not None and staged.data not in self.owned_ids:
            raise RefusalError('New staged object data must be journaled before linking', code='INTERNAL_ERROR')
        if alias and ('$' + alias) in self.aliases:
            raise RefusalError('A staged alias cannot be redefined', code='VALIDATION')
        self.collection.objects.link(staged)
        if alias:
            self.aliases['$' + alias] = staged
        self.topology_versions[staged] = 0
        self.assert_staged(staged)
        return staged

    def add_copy(self, staged, alias):
        """Link a new object a kernel just made (already tracked) under ``alias`` ('$name').

        ``add_object`` without its scan of the stage collection: the caller made
        ``staged`` and links it here, so the scan could only confirm this call.
        """
        if staged not in self.owned_ids or (staged.data is not None and staged.data not in self.owned_ids):
            raise RefusalError('New staged object data must be journaled before linking', code='INTERNAL_ERROR')
        if alias in self.aliases:
            raise RefusalError('A staged alias cannot be redefined', code='VALIDATION')
        _local(staged)
        self.collection.objects.link(staged)
        self.aliases[alias] = staged
        self.topology_versions[staged] = 0
        return staged

    def resolve(self, reference):
        global _LAST_CONTEXT
        _LAST_CONTEXT = weakref.ref(self)
        if type(reference) is not str:
            raise RefusalError('A native target requires a staged reference', code='VALIDATION')
        if reference in self.scene_handles:
            raise RefusalError('The scene handle addresses scene settings (property_set), not an object', code='VALIDATION')
        if reference in self.extras.get('deleted', ()):
            raise RefusalError('This object is deleted earlier in the same program', code='VALIDATION')
        from .program_temporaries import USED_UP, used_up
        if used_up(self.extras, reference):
            raise RefusalError(USED_UP % reference, code='VALIDATION')
        staged = self.aliases.get(reference) if reference.startswith('$') else self.objects.get(reference)
        if staged is None:
            raise RefusalError('Target is outside this staged program', code='VALIDATION')
        return self.assert_staged(staged)

    def assert_staged(self, staged):
        _local(staged)
        if staged not in self.owned_ids or not isinstance(staged, bpy.types.Object):
            raise RefusalError('A native action cannot mutate a non-staged object', code='INTERNAL_ERROR')
        # Names are unique among local objects, so the collection's member of this name is the object or nothing.
        # During one pass over the whole collection (members), its own snapshot answers without a lookup each.
        if (int(staged.session_uid) not in self.members if self.members is not None
                else self.collection.objects.get(staged.name) != staged):
            raise RefusalError('Object is not linked to the disposable stage collection', code='INTERNAL_ERROR')
        # Every collection link adds a user, so a single-user object linked to
        # the stage collection has no other link. Object.users_collection scans
        # every collection in the file, so it is only the multi-user fallback.
        if staged.users != 1 and any(collection != self.collection for collection in staged.users_collection):
            raise RefusalError('Staged objects must not also be linked to a live collection', code='INTERNAL_ERROR')
        if staged.mode != 'OBJECT':
            raise RefusalError('Native action targets must be in Object mode', code='INTERNAL_ERROR')
        return staged

    def require_private(self, block):
        _local(block)
        if block not in self.owned_ids:
            raise RefusalError('Native mutation requires a private single-user staged data ID', code='INTERNAL_ERROR')
        if block.users > 1:
            raise RefusalError('Native mutation requires a private single-user staged data ID: linked copies made '
                               'earlier in this program share this data; edit it before copying, or in a later program',
                               code='INTERNAL_ERROR')
        return block

    def require_group_slots(self, block):
        """Staged mesh data a material kind gives a material, shared or not.

        A batch's linked copies share their unit's staged mesh. ``program_rules``
        admits a material write to such a group only when every member gets the
        same material on every face from a state without slots, so writing the
        shared data once is the write of each of them, and what commit keeps.
        """
        if block.users > 1:  # Only a group of this program's linked copies, every user one of them.
            linked = getattr(self, 'extras', {}).get('linked_duplicates', {})
            members = {'$' + reference.lstrip('$') if not reference.startswith('scn:') else reference
                       for reference in list(linked) + list(linked.values())}
            users = {('$' + reference.lstrip('$') if not str(reference).startswith('scn:') else reference)
                     for reference, obj in list(getattr(self, 'objects', {}).items()) + list(getattr(self, 'aliases', {}).items())
                     if getattr(obj, 'data', None) == block}
            if len(users) != block.users or not users <= members:
                return self.require_private(block)  # Refused in its own words.
        _local(block)
        if block not in self.owned_ids:
            raise RefusalError('Native mutation requires a private single-user staged data ID', code='INTERNAL_ERROR')
        return block

    def require_owned(self, block):
        """Staged data a kernel only reads (its counts, for a bound): owned by the stage, shared or not."""
        _local(block)
        if block not in self.owned_ids:
            raise RefusalError('Native actions read only staged data', code='INTERNAL_ERROR')
        return block



def _counts(mesh):
    return {'vertices': len(mesh.vertices), 'edges': len(mesh.edges), 'faces': len(mesh.polygons)}



def _check_counts(vertices, edges, faces, max_vertices=None):
    v_lim = MAX_VERTICES if max_vertices is None else max(MAX_VERTICES, int(max_vertices))
    e_lim = MAX_EDGES if max_vertices is None else max(MAX_EDGES, v_lim * 3)
    f_lim = MAX_FACES if max_vertices is None else max(MAX_FACES, v_lim * 2)
    if vertices > v_lim or edges > e_lim or faces > f_lim:
        raise RefusalError('Native base mesh topology exceeds the bounded work limits', code='LIMIT_EXCEEDED')



def _mesh(context, obj, topology=False, readonly=False, slots=False, max_vertices=None):
    """The staged object's bounded, finite mesh; ``readonly`` admits data linked copies share (never to edit it), and
    ``slots`` a material kind's write to it (``require_group_slots``)."""
    context.assert_staged(obj)
    if obj.type != 'MESH':
        raise RefusalError('This native action requires a staged mesh object', code='VALIDATION')
    require = (getattr(context, 'require_owned', context.require_private) if readonly
               else getattr(context, 'require_group_slots', context.require_private) if slots else context.require_private)
    mesh = require(obj.data)
    _check_counts(len(mesh.vertices), len(mesh.edges), len(mesh.polygons), max_vertices=max_vertices)
    if mesh.is_editmode:
        raise RefusalError('Staged mesh data must not be in Edit mode', code='INTERNAL_ERROR')
    if topology and mesh.shape_keys is not None:
        raise RefusalError('Topology edits on shape-key meshes are not supported by this kernel', code='UNSUPPORTED')
    # Counts are bounded above before allocation. Read *all* coordinates fresh
    # from original storage without detaching implicit sharing on preflight reads.
    positions = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    from . import native_fingerprint
    if not native_fingerprint.mesh_attribute_read(mesh, 'position', 'POINT', 'FLOAT_VECTOR', positions):
        mesh_buffers.read_positions(mesh, positions)
    if not np.isfinite(positions).all() or not (np.abs(positions) <= 100000).all():
        raise RefusalError('Staged mesh coordinates must be finite and bounded', code='VALIDATION')
    return mesh



def _selected(sequence, indexes, all_if_empty=False):
    if not indexes and all_if_empty:
        return list(sequence)
    if any(index >= len(sequence) for index in indexes):
        raise RefusalError('A topology index is outside the staged base mesh', code='VALIDATION')
    return [sequence[index] for index in indexes]



def _guard_index_scope(context, obj, operation):
    if operation['kind'] not in INDEXED_KINDS:
        return
    params = operation['parameters']
    specific = any(params.get(name) for name in ('face_indices', 'edge_indices', 'vertex_indices', 'seam_edge_indices'))
    specific |= operation['kind'] == 'armature_bind'
    if not specific:
        return
    generation = context.topology_versions.get(obj, 0)
    wanted = 0 if params['index_scope'] == 'INITIAL' else params['topology_step']
    if generation != wanted:
        raise RefusalError('Stale topology indexes: bind CURRENT indexes to the exact observed topology_step', code='STALE_REVISION')
    expected_digest = params.get('topology_digest')
    if expected_digest is not None and topology_digest(obj.data) != expected_digest:
        raise RefusalError('Planned topology selection no longer matches the exact post-merge base mesh; inspect and expand again',
                           code='STALE_REVISION')



def _face_selection(mesh, params):
    selector = params.get('face_selector')
    if selector is None:
        return _selected(mesh.polygons, params['face_indices'], all_if_empty=True)
    return select_faces(mesh, selector, max_faces=MAX_FACES)


def _edge_selection(bm, params):
    selector = params.get('edge_selector')
    if selector is None:
        return _selected(bm.edges, params['edge_indices'])
    return select_edges(bm, selector, max_edges=MAX_EDGES)



_STAGED_COPY_RE = re.compile(r'__angelo_copy_[0-9a-fA-F]+_')
_LAST_CONTEXT = None


def _live_name_map(context=None):
    ctx = context if context is not None else (_LAST_CONTEXT() if _LAST_CONTEXT is not None else None)
    if ctx is None:
        return {}
    live = ctx.extras.get('live_names') or {}
    renames = ctx.extras.get('renames') or {}
    mapping = {}
    for handle, staged in ctx.objects.items():
        try:
            staged_name = staged.name
        except ReferenceError:
            continue
        actual = renames.get(handle) or live.get(handle)
        if actual and staged_name.startswith('__angelo_copy_'):
            mapping[staged_name] = actual
    return mapping


def _scrub_staging(value, mapping):
    """Scrub ``__angelo_copy_<hex>_`` prefixes recursively using live-name resolution first."""
    if isinstance(value, str):
        if '__angelo_copy_' not in value:
            return value
        if value in mapping:
            return mapping[value]
        for staged_name, actual in sorted(mapping.items(), key=lambda kv: len(kv[0]), reverse=True):
            if staged_name in value:
                value = value.replace(staged_name, actual)
        return _STAGED_COPY_RE.sub('', value)
    if isinstance(value, list):
        return [_scrub_staging(item, mapping) for item in value]
    if isinstance(value, tuple):
        return [_scrub_staging(item, mapping) for item in value]
    if isinstance(value, dict):
        return {key: _scrub_staging(val, mapping) for key, val in value.items()}
    return value


def _readback(obj, operation, **extra):
    mapping = _live_name_map()
    name = mapping.get(obj.name, _STAGED_COPY_RE.sub('', obj.name))
    result = {'kind': operation['kind'], 'target': operation['target'], 'object': name,
              'object_type': obj.type}
    if obj.type == 'MESH':
        result.update(_counts(obj.data))
    if extra:
        result.update(_scrub_staging(extra, mapping))
    return result



def _set_initial_transform(obj, params):
    obj.location = params['location']
    obj.rotation_mode = 'XYZ'
    obj.rotation_euler = params['rotation']
    obj.scale = params['scale']
