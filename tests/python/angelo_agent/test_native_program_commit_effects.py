# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Commit field transfer contracts independent of Blender and provider runtimes."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent import exact_fence
from angelo_agent.program_commit import _settings, _set_settings, _set_transforms, _CURRENT_TRANSFORM_EFFECTS, ProgramCommitMixin
from angelo_agent.program_transfers import transfer_active_shape_key
from angelo_agent.operator_state import commit_object_state, object_state
from angelo_agent.program_jobs import ProgramError
from angelo_agent.program_fields import TRANSFORM_FIELDS, remap_parent
from angelo_agent.native_programs import BlenderProgramBackend
from angelo_agent.scene_read_values import SceneQueryError, revision_omission


class CommitEffectTests(unittest.TestCase):
    def test_pointer_and_enum_properties_do_not_require_is_array(self):
        pointer = SimpleNamespace(as_pointer=lambda: 91, session_uid=91)
        properties = [SimpleNamespace(identifier='object', type='POINTER', is_readonly=False),
                      SimpleNamespace(identifier='operation', type='ENUM', is_readonly=False),
                      SimpleNamespace(identifier='axes', type='BOOLEAN', is_readonly=False, is_array=True)]
        holder = SimpleNamespace(bl_rna=SimpleNamespace(properties=properties), object=pointer,
                                 operation='INTERSECT', axes=[True, False, True])
        values = _settings(holder)
        self.assertIs(values['object'], pointer)
        self.assertEqual(values['operation'], 'INTERSECT')
        self.assertEqual(values['axes'], (True, False, True))

    def test_pointer_transfer_remaps_staged_object_identity(self):
        staged = SimpleNamespace(as_pointer=lambda: 11, session_uid=11)
        original = SimpleNamespace(as_pointer=lambda: 12, session_uid=12)
        target = SimpleNamespace(object=None, axes=[False, False, False])
        _set_settings(target, {'object': staged, 'axes': (True, False, True)}, {11: original})
        self.assertIs(target.object, original)
        self.assertEqual(tuple(target.axes), (True, False, True))

    def test_silent_setting_transfer_failure_is_not_success(self):
        class IgnoredPointer:
            @property
            def object(self):
                return None
            @object.setter
            def object(self, _value):
                pass
        with self.assertRaisesRegex(ProgramError, 'did not retain'):
            _set_settings(IgnoredPointer(), {'object': SimpleNamespace(as_pointer=lambda: 11, session_uid=11)}, {})

    def test_rotation_mode_is_copied_before_current_channels_and_rollback(self):
        class ConvertingMode:
            def __init__(self):
                self.order = []
            def __setattr__(self, name, value):
                if name != 'order':
                    self.order.append(name)
                if name == 'rotation_mode':
                    object.__setattr__(self, 'rotation_euler', (0., 0., 0.))
                object.__setattr__(self, name, value)
        target = ConvertingMode()
        values = {'rotation_euler': (0., 0., 1.5), 'rotation_mode': 'XYZ', 'location': (1., 2., 3.)}
        _set_transforms(target, values)
        self.assertEqual(target.order[0], 'rotation_mode')
        self.assertEqual(target.rotation_euler, values['rotation_euler'])
        self.assertIn('kind:keyframe_insert', _CURRENT_TRANSFORM_EFFECTS)
        self.assertIn('transforms', _CURRENT_TRANSFORM_EFFECTS)

    def test_modifier_ui_active_and_expansion_flags_are_not_semantic_settings(self):
        fields = [('is_active', 'BOOLEAN'), ('show_expanded', 'BOOLEAN'), ('show_viewport', 'BOOLEAN')]
        holder = SimpleNamespace(bl_rna=SimpleNamespace(properties=[SimpleNamespace(identifier=name,type=kind,is_readonly=False)
                                 for name,kind in fields]), is_active=True, show_expanded=False, show_viewport=True)
        self.assertEqual(_settings(holder), {'show_viewport':True})

    def test_parent_identity_remap_preserves_inverse_and_local_fields(self):
        class Inverse:
            def __init__(self, value):
                self.value = value
            def copy(self):
                return Inverse(self.value)
        class Child:
            def __setattr__(self, name, value):
                if name == 'parent':
                    object.__setattr__(self, 'matrix_parent_inverse', Inverse(0))
                object.__setattr__(self, name, value)
        from angelo_agent.program_fields import TRANSFORM_FIELDS
        child = Child()
        for name in TRANSFORM_FIELDS:
            setattr(child, name, 'XYZ' if name == 'rotation_mode' else (1.,2.,3.))
        child.parent_type, child.parent_bone = 'BONE', 'Bone'
        child.matrix_parent_inverse = Inverse(42)
        parent = object()
        remap_parent(child, parent)
        self.assertIs(child.parent, parent)
        self.assertEqual(child.matrix_parent_inverse.value, 42)
        self.assertEqual(child.parent_type, 'BONE')
        self.assertEqual(child.parent_bone, 'Bone')
        self.assertEqual(child.location, (1.,2.,3.))


class LiveRevisionTests(unittest.TestCase):
    """Post-commit handles/revisions come from the backend's production revision path."""

    class Backend(ProgramCommitMixin):
        _revision = BlenderProgramBackend._revision

        def __init__(self, store):
            self.store, self.window = store, 'window'

    @staticmethod
    def obj(uid, name, kind='MESH'):
        return SimpleNamespace(name=name, type=kind, as_pointer=lambda: uid, session_uid=uid)

    def setUp(self):
        self.written, self.made, self.curve = self.obj(1, 'Written'), self.obj(2, 'Made\nName' * 20), self.obj(3, 'Curve', 'CURVE')
        calls = self.calls = []

        def revision(window, obj):
            calls.append(obj.name)
            if obj.type == 'CURVE':
                raise SceneQueryError('Exact program revision unavailable: unfingerprinted_data:CURVE')
            return 'r%d' % obj.as_pointer()

        self.store = SimpleNamespace(object_revision=revision, object_handle=lambda obj: 'scn:e:%d' % obj.as_pointer(),
                                     document_epoch=lambda: 'e', SceneQueryError=SceneQueryError)
        self.stage = SimpleNamespace(originals={'scn:e:1': self.written}, binding={'writes': ('scn:e:1',)},
                                     context=SimpleNamespace(aliases={'made': self.made}))

    def test_written_and_created_objects_report_exact_revisions_roles_and_aliases(self):
        result = self.Backend(self.store).post_commit_revisions(self.stage, [self.made, self.curve], clock=lambda: 0.)
        written, made, curve = result['objects']
        self.assertEqual((result['status'], result['truncated']), ('COMMITTED', False))
        self.assertEqual(written, {'handle': 'scn:e:1', 'name': 'Written', 'type': 'MESH', 'role': 'WRITTEN',
                                   'object_revision': 'r1'})
        self.assertEqual((made['role'], made['alias'], made['object_revision']), ('CREATED', '$made', 'r2'))
        self.assertEqual(len(made['name']), 128, 'Names are bounded untrusted labels')
        self.assertEqual(curve['revision_omitted'], {'reason': 'UNSUPPORTED', 'detail': 'unfingerprinted_data:CURVE'})
        self.assertNotIn('object_revision', curve)

    def test_budget_is_cooperative_and_never_skips_the_first_object(self):
        ticks = iter([0., 1., 2.])
        result = self.Backend(self.store).post_commit_revisions(self.stage, [self.made, self.curve], clock=lambda: next(ticks))
        self.assertEqual(result['objects'][0]['object_revision'], 'r1')
        self.assertEqual([row['revision_omitted']['reason'] for row in result['objects'][1:]], ['BUDGET', 'BUDGET'])
        self.assertEqual(self.calls, ['Written'], 'An exhausted budget starts no further revision')

    def test_a_non_string_revision_is_an_omission_not_an_invented_value(self):
        self.store.object_revision = lambda window, obj: {'uncertain': True}
        row = self.Backend(self.store).post_commit_revisions(self.stage, [], clock=lambda: 0.)['objects'][0]
        self.assertEqual(row['revision_omitted']['reason'], 'UNSUPPORTED')
        self.assertTrue(row['revision_omitted']['detail'].startswith('revision_error:'))


class RevisionOmissionTests(unittest.TestCase):
    def test_closed_codes_budget_and_unknown_errors_name_only_their_type(self):
        self.assertEqual(revision_omission(SceneQueryError('Exact program revision unavailable: original_state_work_budget')),
                         {'reason': 'BUDGET', 'detail': 'original_state_work_budget'})
        self.assertEqual(revision_omission(SceneQueryError('No codes here')), {'reason': 'UNSUPPORTED', 'detail': 'No codes here'})
        self.assertEqual(revision_omission(RuntimeError('secret /path/name')),
                         {'reason': 'UNSUPPORTED', 'detail': 'revision_error:RuntimeError'})


class _ShapeKeyBlocks(list):
    def find(self, name):
        return next((index for index, block in enumerate(self) if block.name == name), -1)


class _ShapeKeyObject:
    """Stand-in matching Blender's Object.shapenr / active_shape_key[_index] RNA semantics."""

    class _Matrix(tuple):
        def copy(self):
            return _ShapeKeyObject._Matrix(self)

    class _Modifiers(list):
        active = None

    def __init__(self, key_names=(), shapenr=0, ptr=1):
        blocks = _ShapeKeyBlocks(SimpleNamespace(name=name) for name in key_names)
        self.data = SimpleNamespace(shape_keys=SimpleNamespace(key_blocks=blocks) if key_names else None, users=1)
        self._shapenr = shapenr
        self._ptr = ptr
        self.session_uid = ptr   # The session number this branch's commit keys objects by.
        self.name = 'Obj'
        self.type = 'MESH'
        self.active_material_index = 0
        self.show_only_shape_key = False
        self.use_shape_key_edit_mode = False
        self.field = None
        for field_name in TRANSFORM_FIELDS:
            setattr(self, field_name, 'XYZ' if field_name == 'rotation_mode' else (
                (1., 0., 0., 0.) if 'quaternion' in field_name or 'axis_angle' in field_name else
                (1., 1., 1.) if 'scale' in field_name else (0., 0., 0.)))
        self.parent = None
        self.parent_type = 'OBJECT'
        self.parent_bone = ''
        self.matrix_parent_inverse = self._Matrix(((1., 0., 0., 0.), (0., 1., 0., 0.),
                                                   (0., 0., 1., 0.), (0., 0., 0., 1.)))
        self.animation_data = None
        self.modifiers = self._Modifiers()
        self.constraints = ()
        self.material_slots = ()
        self.children = ()
        self.bl_rna = SimpleNamespace(properties={'active_shape_key_index': SimpleNamespace(type='INT')})

    def as_pointer(self):
        return self._ptr

    def animation_data_clear(self):
        self.animation_data = None

    @property
    def active_shape_key_index(self):
        return max(self._shapenr - 1, 0)

    @active_shape_key_index.setter
    def active_shape_key_index(self, value):
        self._shapenr = int(value) + 1

    @property
    def active_shape_key(self):
        keys = getattr(self.data, 'shape_keys', None)
        if keys is None or self._shapenr <= 0 or self._shapenr > len(keys.key_blocks):
            return None
        return keys.key_blocks[self._shapenr - 1]


class ActiveShapeKeyTransferTests(unittest.TestCase):
    def test_transfers_basis_over_none_when_both_indices_read_zero(self):
        live = _ShapeKeyObject(('Basis', 'Commit smile'), shapenr=0)
        staged = _ShapeKeyObject(('Basis', 'Commit smile'), shapenr=1)
        self.assertEqual((live.active_shape_key_index, staged.active_shape_key_index), (0, 0))
        self.assertIsNone(live.active_shape_key)
        self.assertEqual(staged.active_shape_key.name, 'Basis')

        journal = []
        transfer_active_shape_key(live, staged, journal)
        self.assertEqual((live._shapenr, live.active_shape_key_index, live.active_shape_key.name), (1, 0, 'Basis'))
        self.assertEqual(journal, [(live, 'active_shape_key_index', -1)])

        # Replaying the rollback journal restores exact ob->shapenr == 0 (None active key).
        for holder, name, value in reversed(journal):
            setattr(holder, name, value)
        self.assertEqual(live._shapenr, 0)
        self.assertIsNone(live.active_shape_key)

    def test_same_active_key_name_is_a_noop(self):
        for shapenr in (0, 1, 2):
            live = _ShapeKeyObject(('Basis', 'Smile'), shapenr=shapenr)
            staged = _ShapeKeyObject(('Basis', 'Smile'), shapenr=shapenr)
            journal = []
            transfer_active_shape_key(live, staged, journal)
            self.assertEqual(journal, [])
            self.assertEqual(live._shapenr, shapenr)

    def test_transfers_by_name_after_reorder_or_key_removal_and_journals_prior_index(self):
        # Live had 'Frown' at index 2 (shapenr=3), then swapped in 2-key staged mesh where 'Frown' is index 1:
        # live.active_shape_key is now None (out of range) while active_shape_key_index is 2.
        live = _ShapeKeyObject(('Basis', 'Frown'), shapenr=3)
        staged = _ShapeKeyObject(('Basis', 'Frown'), shapenr=2)
        self.assertIsNone(live.active_shape_key)
        self.assertEqual(live.active_shape_key_index, 2)
        journal = []
        transfer_active_shape_key(live, staged, journal)
        self.assertEqual((live._shapenr, live.active_shape_key.name), (2, 'Frown'))
        self.assertEqual(journal, [(live, 'active_shape_key_index', 2)])

        # Reordered keys: live shapenr=2 points to 'Frown', staged wants 'Smile' at index 2.
        live2 = _ShapeKeyObject(('Basis', 'Frown', 'Smile'), shapenr=2)
        staged2 = _ShapeKeyObject(('Basis', 'Frown', 'Smile'), shapenr=3)
        journal2 = []
        transfer_active_shape_key(live2, staged2, journal2)
        self.assertEqual((live2._shapenr, live2.active_shape_key.name), (3, 'Smile'))
        self.assertEqual(journal2, [(live2, 'active_shape_key_index', 1)])

    def test_staged_none_clears_live_active_key_and_missing_or_no_keys_noop(self):
        live = _ShapeKeyObject(('Basis', 'Smile'), shapenr=1)
        staged = _ShapeKeyObject(('Basis', 'Smile'), shapenr=0)
        journal = []
        transfer_active_shape_key(live, staged, journal)
        self.assertEqual((live._shapenr, live.active_shape_key), (0, None))
        self.assertEqual(journal, [(live, 'active_shape_key_index', 0)])

        no_keys = _ShapeKeyObject((), shapenr=0)
        journal_none = []
        transfer_active_shape_key(no_keys, _ShapeKeyObject(('Basis',), shapenr=1), journal_none)
        self.assertEqual(journal_none, [])

        missing = _ShapeKeyObject(('Basis',), shapenr=1)
        journal_missing = []
        transfer_active_shape_key(missing, _ShapeKeyObject(('Basis', 'Ghost'), shapenr=2), journal_missing)
        self.assertEqual((missing._shapenr, journal_missing), (1, []))

    def test_unretained_active_shape_key_raises(self):
        class IgnoredActiveKey(_ShapeKeyObject):
            @property
            def active_shape_key_index(self):
                return 0

            @active_shape_key_index.setter
            def active_shape_key_index(self, _value):
                pass

        live = IgnoredActiveKey(('Basis',), shapenr=0)
        staged = _ShapeKeyObject(('Basis',), shapenr=1)
        with self.assertRaisesRegex(ProgramError, 'active shape key did not retain'):
            transfer_active_shape_key(live, staged, [])

    def test_operator_commit_object_state_and_object_state_distinguish_none_vs_basis(self):
        live = _ShapeKeyObject(('Basis',), shapenr=0)
        staged = _ShapeKeyObject(('Basis',), shapenr=1)
        self.assertNotEqual(object_state(live), object_state(staged))
        journal = []
        commit_object_state(live, staged, journal, RuntimeError)
        self.assertEqual((live._shapenr, live.active_shape_key.name), (1, 'Basis'))
        self.assertEqual(journal, [(live, 'active_shape_key_index', -1)])

    def test_transfer_journals_minus_one_for_shapenr_zero(self):
        # R12 pinned this on the generic settings transfer; this branch replays settings writes under the memfile
        # Undo of a settings commit instead (no per-field journal), so the journaled shape-key transfer carries it.
        live = _ShapeKeyObject(('Basis', 'Smile'), shapenr=0)
        staged = _ShapeKeyObject(('Basis', 'Smile'), shapenr=2)
        journal = []
        transfer_active_shape_key(live, staged, journal)
        self.assertEqual((live._shapenr, live.active_shape_key.name), (2, 'Smile'))
        self.assertEqual(journal, [(live, 'active_shape_key_index', -1)])

    @staticmethod
    def _commit_requires_proof():
        return 'require_proof_current' in ProgramCommitMixin.commit.__code__.co_names

    def _run_commit(self, live, staged, resources, *, fail_after_writes=False, observed=None,
                    after_final_checks=None, proof_calls=None):
        backend = ProgramCommitMixin()
        ends = getattr(exact_fence, 'ends', None)
        calls = proof_calls if proof_calls is not None else []

        def final_checks(_stage, before=None):
            backend.final_proof_ends = None
            proof = ends() if ends is not None else 0
            if before is not None:
                before()
            backend.final_proof_ends = proof

        def require_proof_current():
            current = ends() if ends is not None else 0
            calls.append((getattr(backend, 'final_proof_ends', None), current))
            real_require = getattr(BlenderProgramBackend, 'require_proof_current', None)
            if real_require is not None:
                real_require(backend)
            elif getattr(backend, 'final_proof_ends', None) != current:
                raise ProgramError(
                    "A step that can run scene callbacks ran after the commit's final checks; nothing was written",
                    code='INTERNAL_ERROR',
                )

        backend.final_checks = final_checks
        backend.require_proof_current = require_proof_current
        backend.scene = SimpleNamespace(objects=(), collection=SimpleNamespace(children=(), objects=()))
        backend.view_layer = SimpleNamespace(update=lambda: None)
        backend._world_before = lambda: None
        backend._world_after = lambda _world: {}
        backend._motion_after = lambda _stage, _new: {}
        backend._committed_rows = lambda _stage: []
        backend._commit_notes = lambda *args: {}
        backend._create_collections = lambda _stage, _journal: None
        backend._apply_collection_intents = lambda _stage, _journal: None
        backend._remove_stage_ids = lambda _stage, _keep: None
        backend.post_commit_revisions = lambda _stage, _new: {}
        stage = SimpleNamespace(
            binding={'writes': ('h1',)},
            originals={'h1': live},
            objects={'h1': staged},
            logical_names={'h1': 'Obj'},
            changes={'h1': set(resources)} if resources else {},
            scene=SimpleNamespace(objects=(staged,)),
            extras={},
            owned_ids=[],
            context=SimpleNamespace(aliases={}, created_ids=[]),
            bundle=None,
        )

        def verify_live(*_args):
            if observed is not None:
                observed.append((live._shapenr, live.active_shape_key.name if live.active_shape_key else None))
            if fail_after_writes:
                raise RuntimeError('injected live verify failure')
            return []

        noop = lambda *args, **kwargs: None
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch('angelo_agent.program_commit._bpy',
                                      return_value=SimpleNamespace(types=SimpleNamespace(Object=object))))
            stack.enter_context(patch('angelo_agent.stage_routes.disarm', noop))
            stack.enter_context(patch('angelo_agent.stage_links.originals', lambda _s: {}))
            stack.enter_context(patch('angelo_agent.stage_links.commit', noop))
            stack.enter_context(patch('angelo_agent.stage_links.verify', noop))
            stack.enter_context(patch('angelo_agent.stage_links.rollback', noop))
            stack.enter_context(patch('angelo_agent.program_commit.commit_fidelity',
                                      SimpleNamespace(capture=lambda *a: [], verify=lambda *a: 0,
                                                      verify_links=lambda *a: 0, dependents=lambda *a: [])))
            stack.enter_context(patch('angelo_agent.program_commit.camera_guards',
                                      SimpleNamespace(prepare=noop, written=noop, before_deletions=noop,
                                                      frame_update=noop, verify=noop, measure=noop, annotate=noop,
                                                      rolled_back=noop, replaced=lambda *a: '')))
            seal = (lambda *_a, **_kw: after_final_checks()) if after_final_checks is not None else noop
            stack.enter_context(patch('angelo_agent.program_commit.commit_orphans',
                                      SimpleNamespace(seal=seal, free_replaced=lambda r, s: (r, {}))))
            stack.enter_context(patch('angelo_agent.program_commit.kept_values',
                                      SimpleNamespace(keep=noop, rolled_back=noop)))
            stack.enter_context(patch('angelo_agent.program_commit._restore_source_identities', noop))
            stack.enter_context(patch('angelo_agent.program_commit.restore_sources', noop))
            stack.enter_context(patch('angelo_agent.program_commit._assign_images', noop))
            stack.enter_context(patch('angelo_agent.program_commit._adopt_names', noop))
            stack.enter_context(patch('angelo_agent.program_commit.capture_cleanup_identities', lambda _ids: {}))
            stack.enter_context(patch('angelo_agent.program_commit._dependency_closure', lambda _roots: []))
            stack.enter_context(patch('angelo_agent.program_commit.link_new_objects', noop))
            stack.enter_context(patch('angelo_agent.program_commit.verify_new_memberships', noop))
            stack.enter_context(patch('angelo_agent.anim_commit.replaced_actions', lambda *a: []))
            stack.enter_context(patch('angelo_agent.anim_commit.apply_renames', noop))
            stack.enter_context(patch('angelo_agent.anim_commit.rollback', noop))
            stack.enter_context(patch('angelo_agent.stage_names.publish', noop))
            stack.enter_context(patch('angelo_agent.program_names.apply_names', noop))
            stack.enter_context(patch('angelo_agent.program_identities._repoint_lineart_collections', noop))
            stack.enter_context(patch('angelo_agent.action_visibility.apply_intents', noop))
            stack.enter_context(patch('angelo_agent.live_checks.verify_live', verify_live))
            prior_sync = sys.modules.get('angelo_agent.shape_key_sync')
            sys.modules['angelo_agent.shape_key_sync'] = SimpleNamespace(remap_staged_drivers=noop)
            try:
                result = backend.commit(stage)
            finally:
                if prior_sync is None:
                    sys.modules.pop('angelo_agent.shape_key_sync', None)
                else:
                    sys.modules['angelo_agent.shape_key_sync'] = prior_sync
            if self._commit_requires_proof():
                self.assertEqual(calls, [(backend.final_proof_ends, backend.final_proof_ends)])
            else:
                self.assertEqual(calls, [])
            return result

    def test_program_commit_transfers_active_shape_key_for_data_swaps_and_explicit_state_transfers_only(self):
        # 1. Data-swap commits (shape_key_add and arbitrary non-cleanup/batch data kinds) activate staged key.
        for resources in ({'object', 'mesh', 'kind:shape_key_add'}, {'object', 'data', 'kind:custom_data_write'}):
            live = _ShapeKeyObject((), shapenr=0, ptr=10)
            staged = _ShapeKeyObject(('Basis', 'Smile'), shapenr=1, ptr=11)
            self._run_commit(live, staged, resources)
            self.assertIs(live.data, staged.data)
            self.assertEqual((live._shapenr, live.active_shape_key.name), (1, 'Basis'))

        # 2. Explicit operator_run state transfer activates Basis even without a data swap.
        live_op = _ShapeKeyObject(('Basis', 'Smile'), shapenr=0, ptr=20)
        staged_op = _ShapeKeyObject(('Basis', 'Smile'), shapenr=1, ptr=21)
        self._run_commit(live_op, staged_op, {'object', 'kind:operator_run'})
        self.assertEqual((live_op._shapenr, live_op.active_shape_key.name), (1, 'Basis'))

        # 3. A property_set write of the active key is a settings write: it commits only through the checked replay
        # log under the settings commit's memfile Undo (program_transfers.SettingsReplay), never as a per-field
        # transfer. A stage whose write is missing from that log is refused before any live write.
        live_prop = _ShapeKeyObject(('Basis', 'Smile'), shapenr=0, ptr=30)
        staged_prop = _ShapeKeyObject(('Basis', 'Smile'), shapenr=2, ptr=31)
        seen = []
        with self.assertRaises(ProgramError) as caught:
            self._run_commit(live_prop, staged_prop,
                             {'object', 'properties', 'prop:active_shape_key_index', 'kind:property_set'},
                             fail_after_writes=True, observed=seen)
        self.assertEqual(caught.exception.code, 'OWNERSHIP')
        self.assertIn('missing from the replay log: active_shape_key_index', str(caught.exception))
        self.assertEqual(seen, [])
        self.assertEqual((live_prop._shapenr, live_prop.active_shape_key), (0, None))

        # 4. No-op commit (e.g. no-op shape_key_cleanup on linked duplicate), non-data-swap transforms,
        # and unrelated property_set commits MUST NOT mutate live active_shape_key even if staged differs.
        for resources in (set(), {'transforms', 'kind:transform'},
                          {'object', 'properties', 'prop:pass_index', 'kind:property_set'}):
            live_noop = _ShapeKeyObject(('Basis', 'Smile'), shapenr=0, ptr=40)
            staged_noop = _ShapeKeyObject(('Basis', 'Smile'), shapenr=1, ptr=41)
            live_noop.pass_index, staged_noop.pass_index = 0, 3
            live_noop.bl_rna.properties['pass_index'] = SimpleNamespace(type='INT')
            staged_noop.bl_rna.properties['pass_index'] = SimpleNamespace(type='INT')
            if 'kind:property_set' in resources:   # Unlogged settings write: refused before any live write (case 3).
                with self.assertRaises(ProgramError):
                    self._run_commit(live_noop, staged_noop, resources)
            else:
                self._run_commit(live_noop, staged_noop, resources)
            self.assertEqual((live_noop._shapenr, live_noop.active_shape_key), (0, None))

        # 5. Under r14's proof fence, a callback-capable step after final_checks refuses before any live write.
        if self._commit_requires_proof():
            live_stale = _ShapeKeyObject((), shapenr=0, ptr=50)
            staged_stale = _ShapeKeyObject(('Basis', 'Smile'), shapenr=1, ptr=51)
            stale_proof_calls = []
            with self.assertRaises(ProgramError) as stale:
                self._run_commit(live_stale, staged_stale, {'object', 'mesh', 'kind:shape_key_add'},
                                 after_final_checks=exact_fence.end, proof_calls=stale_proof_calls)
            self.assertEqual(stale.exception.code, 'INTERNAL_ERROR')
            self.assertEqual(len(stale_proof_calls), 1)
            self.assertNotEqual(stale_proof_calls[0][0], stale_proof_calls[0][1])
            self.assertIsNot(live_stale.data, staged_stale.data)
            self.assertEqual((live_stale._shapenr, live_stale.active_shape_key), (0, None))


if __name__ == '__main__':
    unittest.main()
