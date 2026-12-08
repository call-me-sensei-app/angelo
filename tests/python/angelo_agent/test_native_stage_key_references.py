# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Q3-4: staging reference preservation, commit relink safety, and driver cleanup defense."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDON))

from angelo_agent import (  # noqa: E402
    program_cleanup,
    program_dependencies as deps,
    program_stage_bundle as bundle_mod,
    program_storage as storage,
    stage_links,
    stage_routes,
)
from angelo_agent.program_jobs import ProgramError  # noqa: E402


class _ID(dict):
    _next_ptr = 1000

    def __init__(self, name, id_type, *, uid=None, rna_id=None, library=None, embedded=False, users=1):
        super().__init__()
        _ID._next_ptr += 16
        self._ptr = _ID._next_ptr
        self.name = name
        self.id_type = id_type
        self.session_uid = uid if uid is not None else self._ptr
        self.library = library
        self.is_embedded_data = embedded
        self.users = users
        self.bl_rna = SimpleNamespace(identifier=rna_id or id_type.title(), name=rna_id or id_type.title(), base=None)
        self.shape_keys = None
        self.user = None
        self.node_tree = None
        self.override_library = None

    def is_property_readonly(self, _prop):
        return False

    def as_pointer(self):
        return self._ptr

    def __hash__(self):
        return self._ptr

    def __eq__(self, other):
        return self is other

    def __ne__(self, other):
        return self is not other


class _Mesh(_ID):
    def __init__(self, name, **kw):
        super().__init__(name, "MESH", rna_id="Mesh", **kw)
        self.vertices = ()


class _Key(_ID):
    def __init__(self, name, owner=None, **kw):
        super().__init__(name, "KEY", rna_id="Key", **kw)
        self.user = owner
        if owner is not None:
            owner.shape_keys = self


class _Scene(_ID):
    def __init__(self, name="StageScene", **kw):
        super().__init__(name, "SCENE", rna_id="Scene", **kw)


class _Collection(_ID):
    def __init__(self, name="StageCol", **kw):
        super().__init__(name, "COLLECTION", rna_id="Collection", **kw)


class _Object(_ID):
    def __init__(self, name, data=None, **kw):
        super().__init__(name, "OBJECT", rna_id="Object", **kw)
        self.data = data


class _Library(_ID):
    def __init__(self, name="Lib", **kw):
        super().__init__(name, "LIBRARY", rna_id="Library", **kw)


class _Image(_ID):
    def __init__(self, name="Img", **kw):
        super().__init__(name, "IMAGE", rna_id="Image", **kw)


class _VectorFont(_ID):
    def __init__(self, name="Font", **kw):
        super().__init__(name, "FONT", rna_id="VectorFont", **kw)


class _Text(_ID):
    def __init__(self, name="Txt", **kw):
        super().__init__(name, "TEXT", rna_id="Text", **kw)


class _DummyType:
    pass


class _FakeCol(list):
    def get(self, name):
        return next((b for b in self if b.name == name), None)


def _fake_bpy(*, meshes=(), shape_keys=(), objects=(), scenes=(), collections=(), cache_files=(), paint_curves=()):
    props = [
        SimpleNamespace(type="COLLECTION", identifier="meshes", fixed_type=SimpleNamespace(identifier="Mesh")),
        SimpleNamespace(type="COLLECTION", identifier="shape_keys", fixed_type=SimpleNamespace(identifier="Key")),
        SimpleNamespace(type="COLLECTION", identifier="objects", fixed_type=SimpleNamespace(identifier="Object")),
        SimpleNamespace(type="COLLECTION", identifier="scenes", fixed_type=SimpleNamespace(identifier="Scene")),
        SimpleNamespace(type="COLLECTION", identifier="collections", fixed_type=SimpleNamespace(identifier="Collection")),
    ]
    data = SimpleNamespace(
        bl_rna=SimpleNamespace(properties=props),
        meshes=_FakeCol(meshes),
        shape_keys=_FakeCol(shape_keys),
        objects=_FakeCol(objects),
        scenes=_FakeCol(scenes),
        collections=_FakeCol(collections),
        cache_files=_FakeCol(cache_files),
        paint_curves=_FakeCol(paint_curves),
    )
    types = SimpleNamespace(
        ID=_ID, Mesh=_Mesh, Key=_Key, Object=_Object, Scene=_Scene, Collection=_Collection,
        Library=_Library, Image=_Image, VectorFont=_VectorFont, Text=_Text,
        WindowManager=_DummyType, Screen=_DummyType, WorkSpace=_DummyType,
        NodeTree=_DummyType, Curve=_DummyType, Lattice=_DummyType, Material=_DummyType,
    )
    return SimpleNamespace(data=data, types=types)


class StageLinksKeyReferenceTests(unittest.TestCase):
    def setUp(self):
        stage_links._COLLECTIONS.clear()

    def tearDown(self):
        stage_links._COLLECTIONS.clear()

    def test_reference_anchors_key_owner_on_stage_scene(self):
        live_mesh = _Mesh("BodyMesh", uid=101)
        live_key = _Key("BodyKey", owner=live_mesh, uid=102)
        copy_mesh = _Mesh("BodyMesh.001", uid=201)
        copy_key = _Key("BodyKey.001", owner=copy_mesh, uid=202)
        plain_mesh = _Mesh("PlainMesh", uid=103)
        plain_copy = _Mesh("PlainMesh.001", uid=203)
        stage_scene = _Scene("Stage")
        stage = SimpleNamespace(scene=stage_scene, owned_ids=[stage_scene], extras={})
        backend = SimpleNamespace(_track=lambda st, blk: (st.owned_ids.append(blk), blk)[1])
        bpy = _fake_bpy(meshes=[live_mesh, copy_mesh, plain_mesh, plain_copy], shape_keys=[live_key, copy_key])
        copies = {live_mesh.as_pointer(): copy_mesh, plain_mesh.as_pointer(): plain_copy}
        native_mod = SimpleNamespace(copy_plain=lambda blk: copies[blk.as_pointer()])

        with patch.object(stage_links, "_bpy", return_value=bpy), \
             patch.object(stage_links, "_module", return_value=native_mod):
            refs, pairs = {}, []
            stage_links._reference(backend, stage, live_key, refs, pairs)
            self.assertIn(live_mesh.session_uid, refs)   # Keyed by session number (stage_links._reference).
            self.assertIn(live_key.session_uid, refs)
            self.assertEqual(copy_mesh[stage_links.REFERENCE], 101)
            self.assertEqual(copy_key[stage_links.REFERENCE], 102)
            anchors = stage_scene.get(stage_links.REF_ANCHORS)
            self.assertIsNotNone(anchors)
            self.assertIs(anchors[str(copy_mesh.session_uid)], copy_mesh)

            # Plain mesh without shape keys needs no owner anchor.
            stage_links._reference(backend, stage, plain_mesh, refs, pairs)
            self.assertNotIn(str(plain_copy.session_uid), anchors)

            # Direct reference copy of a Mesh that owns shape keys also anchors the mesh copy.
            mesh2 = _Mesh("DirectMeshWithKeys", uid=104)
            key2 = _Key("DirectKey", owner=mesh2, uid=105)
            copy2 = _Mesh("DirectMeshWithKeys.001", uid=204)
            copy2_key = _Key("DirectKey.001", owner=copy2, uid=205)
            bpy.data.meshes.extend([mesh2, copy2])
            bpy.data.shape_keys.extend([key2, copy2_key])
            copies[mesh2.as_pointer()] = copy2
            stage_links._reference(backend, stage, mesh2, refs, pairs)
            anchors = stage_scene.get(stage_links.REF_ANCHORS)
            self.assertIs(anchors[str(copy2.session_uid)], copy2)
            self.assertEqual(copy2_key[stage_links.REFERENCE], 105)

    def test_commit_remaps_reference_key_to_replaced_live_key_when_owner_is_retired(self):
        old_mesh = _Mesh("BodyMesh", uid=51, users=0)
        old_key = _Key("BodyKey", owner=old_mesh, uid=52)
        new_mesh = _Mesh("BodyMeshNew", uid=53, users=1)
        new_key = _Key("BodyKeyNew", owner=new_mesh, uid=54)
        ref_mesh = _Mesh("__ref_BodyMesh", uid=61)
        ref_key = _Key("__ref_BodyKey", owner=ref_mesh, uid=62)
        ref_mesh[stage_links.REFERENCE] = 51
        ref_key[stage_links.REFERENCE] = 52
        staged_target_key = _Key("__staged_ClothKey", uid=63)
        stage_scene = _Scene("Stage", uid=64)
        stage = SimpleNamespace(
            scene=stage_scene,
            objects={},
            owned_ids=[stage_scene, ref_mesh, ref_key, staged_target_key],
            created_ids=[],
            extras={stage_links.SOURCES: {"51": ["meshes", "BodyMesh"], "52": ["shape_keys", "BodyKey"]}},
        )
        bpy = _fake_bpy(
            meshes=[old_mesh, new_mesh, ref_mesh],
            shape_keys=[old_key, new_key, ref_key, staged_target_key],
            scenes=[stage_scene],
        )
        captured = []

        with patch.object(stage_links, "_bpy", return_value=bpy), \
             patch.object(stage_links, "available", return_value=True), \
             patch.object(stage_links, "relink", side_effect=lambda h, p: (captured.append((h, p)), ([], []))[1]):
            stage_links.commit(stage, replaced=[(old_mesh, new_mesh), (old_key, new_key, old_mesh)], source_map={})
            pair_map = {src.as_pointer(): dst for src, dst in captured[-1][1]}
            self.assertIs(pair_map[ref_key.as_pointer()], new_key)
            self.assertIs(pair_map[ref_mesh.as_pointer()], new_mesh)

            # When old_mesh still has live users, keep pointing at old_key/old_mesh.
            old_mesh.users = 2
            stage_links.commit(stage, replaced=[(old_mesh, new_mesh), (old_key, new_key, old_mesh)], source_map={})
            pair_map2 = {src.as_pointer(): dst for src, dst in captured[-1][1]}
            self.assertIs(pair_map2[ref_key.as_pointer()], old_key)
            self.assertIs(pair_map2[ref_mesh.as_pointer()], old_mesh)

    def test_close_batches_owner_anchor_assignments_into_one_scene_write(self):
        """Model idprop_py_api.cc:1552: every ID-bearing write (outer OR nested group) tags Main relations."""
        def _id_ptrs(val):
            if isinstance(val, _ID):
                return {val.as_pointer()}
            if isinstance(val, dict):
                out = set()
                for item in val.values():
                    out |= _id_ptrs(item)
                return out
            return set()

        class _TrackingGroup(dict):
            def __init__(self, initial, on_tag):
                super().__init__(initial)
                self._on_tag = on_tag

            def __setitem__(self, k, v):
                before = _id_ptrs(self.get(k))
                after = _id_ptrs(v)
                super().__setitem__(k, v)
                if before != after:
                    self._on_tag()

        class _CountingScene(_Scene):
            def __init__(self, name):
                super().__init__(name)
                self.relation_tags = 0

            def _tag(self):
                self.relation_tags += 1

            def __setitem__(self, k, v):
                before = _id_ptrs(self.get(k))
                wrapped = _TrackingGroup(v, self._tag) if isinstance(v, dict) else v
                after = _id_ptrs(wrapped)
                super().__setitem__(k, wrapped)
                if before != after:
                    self._tag()

        stage_scene = _CountingScene("Stage")
        stage = SimpleNamespace(scene=stage_scene, objects={}, originals={}, owned_ids=[stage_scene], extras={})
        backend = SimpleNamespace(_track=lambda st, blk: (st.owned_ids.append(blk), blk)[1])
        live_keys, copies, meshes, keys = [], {}, [], []
        for idx in range(25):
            lm = _Mesh(f"SrcMesh{idx}", uid=1000 + idx * 2)
            lk = _Key(f"SrcKey{idx}", owner=lm, uid=1001 + idx * 2)
            cm = _Mesh(f"CopyMesh{idx}", uid=2000 + idx * 2)
            ck = _Key(f"CopyKey{idx}", owner=cm, uid=2001 + idx * 2)
            copies[lm.as_pointer()] = cm
            live_keys.append(lk)
            meshes.extend([lm, cm])
            keys.extend([lk, ck])

        bpy = _fake_bpy(meshes=meshes, shape_keys=keys, scenes=[stage_scene])
        native_mod = SimpleNamespace(copy_plain=lambda blk: copies[blk.as_pointer()])
        rounds = [list(live_keys), []]

        with patch.object(stage_links, "_bpy", return_value=bpy), \
             patch.object(stage_routes, "_bpy", return_value=bpy), \
             patch.object(stage_links, "_module", return_value=native_mod), \
             patch.object(stage_links, "available", return_value=True), \
             patch.object(stage_links, "relink", side_effect=lambda _h, _p: (rounds.pop(0), [])):
            stage_links.close(backend, stage)

        # Batched write triggers exactly 1 relation tag (vs 25 tags if written per owner into nested group).
        self.assertEqual(stage_scene.relation_tags, 1)
        anchors = stage_scene.get(stage_links.REF_ANCHORS)
        self.assertEqual(len(anchors), 25)
        for cm in copies.values():
            self.assertIs(anchors[str(cm.session_uid)], cm)

        # Control: per-owner nested writes (base c37fb10f4bd behavior) trigger 25 relation tags.
        unbatched_scene = _CountingScene("UnbatchedStage")
        unbatched_scene[stage_links.REF_ANCHORS] = {}
        grp = unbatched_scene[stage_links.REF_ANCHORS]
        for cm in copies.values():
            grp[str(cm.session_uid)] = cm
        self.assertEqual(unbatched_scene.relation_tags, 25)

    def test_commit_excludes_reference_copies_and_stand_ins_from_relink_holders(self):
        live_other_mesh = _Mesh("OtherMesh", uid=11)
        live_other_key = _Key("OtherKey", owner=live_other_mesh, uid=12)
        ref_other_mesh = _Mesh("__ref_OtherMesh", uid=21)
        ref_other_key = _Key("__ref_OtherKey", owner=ref_other_mesh, uid=22)
        ref_other_mesh[stage_links.REFERENCE] = 11
        ref_other_key[stage_links.REFERENCE] = 12
        stand_in = _Mesh("__standin", uid=23)
        stand_in[stage_links.STAND_IN] = 11

        live_target_obj = _Object("Target", uid=30)
        staged_target_obj = _Object("__staged_Target", uid=31)
        staged_target_mesh = _Mesh("__staged_TargetMesh", uid=32)
        staged_target_key = _Key("__staged_TargetKey", owner=staged_target_mesh, uid=33)
        kernel_copy = _Mesh("KernelCreated", uid=34)
        kernel_copy[stage_links.REFERENCE] = 11  # Inherited from ID.copy(); must be stripped and kept as holder.

        stage_scene = _Scene("Stage", uid=40)
        stage_col = _Collection("StageCol", uid=41)
        stage = SimpleNamespace(
            scene=stage_scene,
            objects={"h:target": staged_target_obj},
            owned_ids=[stage_scene, stage_col, staged_target_obj, staged_target_mesh, staged_target_key,
                       ref_other_mesh, ref_other_key, stand_in],
            created_ids=[kernel_copy],
            extras={stage_links.SOURCES: {"11": ["meshes", "OtherMesh"], "12": ["shape_keys", "OtherKey"]}},
        )
        bpy = _fake_bpy(
            meshes=[live_other_mesh, ref_other_mesh, stand_in, staged_target_mesh, kernel_copy],
            shape_keys=[live_other_key, ref_other_key, staged_target_key],
            objects=[live_target_obj, staged_target_obj],
            scenes=[stage_scene],
            collections=[stage_col],
        )
        captured = []

        def fake_relink(holders, pairs):
            captured.append((list(holders), list(pairs)))
            return ([], [("j",)])

        with patch.object(stage_links, "_bpy", return_value=bpy), \
             patch.object(stage_links, "available", return_value=True), \
             patch.object(stage_links, "relink", side_effect=fake_relink):
            stage_links.commit(stage, replaced=[], source_map={staged_target_obj.session_uid: live_target_obj})

        self.assertEqual(len(captured), 1)
        holders, pairs = captured[0]
        holder_ptrs = {b.as_pointer() for b in holders}
        self.assertIn(staged_target_mesh.as_pointer(), holder_ptrs)
        self.assertIn(staged_target_key.as_pointer(), holder_ptrs)
        self.assertIn(kernel_copy.as_pointer(), holder_ptrs)
        self.assertNotIn(stage_links.REFERENCE, kernel_copy)
        # Reference copies, stand-ins, staged objects, scenes, and collections must NOT be relinked as holders.
        for excluded in (ref_other_mesh, ref_other_key, stand_in, staged_target_obj, stage_scene, stage_col):
            self.assertNotIn(excluded.as_pointer(), holder_ptrs)
        pair_map = {src.as_pointer(): dst for src, dst in pairs}
        self.assertIs(pair_map[ref_other_key.as_pointer()], live_other_key)
        self.assertIs(pair_map[ref_other_mesh.as_pointer()], live_other_mesh)


class StageRoutesLibraryTests(unittest.TestCase):
    def test_library_is_refused_and_never_routed_live(self):
        bpy = _fake_bpy()
        stage = SimpleNamespace(owned_ids=[], objects={}, originals={}, extras={})
        lib = _Library("External.blend", uid=500)
        linked_mesh = _Mesh("LinkedMesh", uid=501, library=lib)
        img = _Image("Tex.png", uid=502)

        with patch.object(stage_routes, "_bpy", return_value=bpy):
            self.assertNotIn(_Library, stage_routes.live_types())
            self.assertIn(_Library, stage_routes._never_types())
            router = stage_routes.Router(stage)
            route, refusal = router.route(lib, walk=False)
            self.assertEqual(route, "refused")
            self.assertIsNotNone(refusal)
            # Linked linkable datablocks still route live; images remain live_types.
            self.assertEqual(router.route(linked_mesh, walk=False), ("live", None))
            self.assertEqual(router.route(img, walk=False), ("live", None))
            # Linked Keys are unlinkable (IDTYPE_FLAGS_NO_LIBLINKING), so they must route to private_copy.
            linked_key = _Key("LinkedKey", owner=linked_mesh, uid=503, library=lib)
            self.assertEqual(router.route(linked_key, walk=False), ("private_copy", None))


class BundleHydrationParityTests(unittest.TestCase):
    def test_verify_hydrated_links_rejects_unexplained_pointer_loss_and_ignores_runtime_loopbacks(self):
        scene = _Scene("Stage")
        obj = _Object("ImgEmpty")
        action = _ID("ImgEmptyAction", "ACTION", rna_id="Action")
        cloth_mesh = _Mesh("ClothMesh")
        cloth_key = _Key("ClothKey", owner=cloth_mesh)
        ref_key = _Key("RefKey")
        blocks = [scene, obj, action, cloth_mesh, cloth_key, ref_key]

        LOOPBACK = 1 << 6
        EMBEDDED = 1 << 4
        WRITEFILE_IGNORE = 1 << 11

        links_before = [
            (scene, scene, obj, 0),
            (scene, scene, cloth_mesh, 0),
            (obj, obj, action, 0),
            # Action-slot runtime cache (IDWALK_CB_LOOPBACK) — omitted on save/load; MUST NOT be counted!
            (action, action, obj, LOOPBACK),
            (action, action, obj, LOOPBACK),
            # Collection/runtime cache (WRITEFILE_IGNORE) & embedded — MUST NOT be counted!
            (scene, scene, obj, WRITEFILE_IGNORE),
            (scene, scene, cloth_mesh, EMBEDDED),
            (cloth_mesh, cloth_mesh, cloth_key, 0),
            (cloth_key, cloth_key, ref_key, 0),  # Persisted driver target pointer
            (cloth_key, cloth_key, cloth_mesh, LOOPBACK),
        ]
        # Intact hydration: runtime Action-slot cache links vanish, all persisted links survive!
        links_after_intact = [
            (scene, scene, obj, 0),
            (scene, scene, cloth_mesh, 0),
            (obj, obj, action, 0),
            (cloth_mesh, cloth_mesh, cloth_key, 0),
            (cloth_key, cloth_key, ref_key, 0),
            (cloth_key, cloth_key, cloth_mesh, LOOPBACK),
        ]
        # Broken hydration: persisted cloth_key -> ref_key pointer disappears!
        links_after_loss = [row for row in links_after_intact if row[2] is not ref_key]

        mod_before = SimpleNamespace(LINK_LOOPBACK=LOOPBACK, links=lambda _h: links_before)
        mod_ok = SimpleNamespace(LINK_LOOPBACK=LOOPBACK, links=lambda _h: links_after_intact)
        mod_loss = SimpleNamespace(LINK_LOOPBACK=LOOPBACK, links=lambda _h: links_after_loss)

        with patch.object(stage_links, "available", return_value=True):
            with patch.object(stage_links, "_module", return_value=mod_before):
                snap = bundle_mod._link_counts(scene, blocks)
            self.assertEqual(snap["totals"]["KEY:KEY"], 1)
            self.assertEqual(snap["totals"]["OBJECT:ACTION"], 1)
            self.assertNotIn("ACTION:OBJECT", snap["totals"])

            # Intact bundle with vanished runtime Action-slot cache MUST pass (zero false INTERNAL_ERROR).
            with patch.object(stage_links, "_module", return_value=mod_ok):
                bundle_mod._verify_hydrated_links(scene, blocks, {}, snap)

            # Lost persisted KEY:KEY pointer MUST still fail closed with INTERNAL_ERROR.
            with patch.object(stage_links, "_module", return_value=mod_loss):
                with self.assertRaises(ProgramError) as caught:
                    bundle_mod._verify_hydrated_links(scene, blocks, {}, snap)
            self.assertEqual(caught.exception.code, "INTERNAL_ERROR")
            self.assertIn("KEY:KEY", str(caught.exception))

    def test_link_counts_prefers_native_persisted_link_counts_without_calling_links(self):
        scene = _Scene("Stage")
        cloth_key = _Key("ClothKey")
        calls = []

        def fake_native(root, holders):
            calls.append((root, len(holders)))
            return ({"KEY:KEY": 1}, {cloth_key.as_pointer(): {"KEY": 1}})

        def forbidden_links(_holders):
            raise AssertionError("links() must not be called when native persisted_link_counts is available")

        mod = SimpleNamespace(persisted_link_counts=fake_native, links=forbidden_links)
        with patch.object(stage_links, "available", return_value=True), \
             patch.object(stage_links, "_module", return_value=mod):
            snap = bundle_mod._link_counts(scene, [scene, cloth_key])
        self.assertEqual(len(calls), 1)
        self.assertEqual(snap["totals"], {"KEY:KEY": 1})
        self.assertEqual(snap["per_id"], {"KEY:ClothKey": {"KEY": 1}})

    def test_has_nla_tweak_mode_detects_key_material_embedded_nodetree_and_scene_tweak_flags(self):
        plain_mesh = _Mesh("PlainMesh")
        plain_key = _Key("PlainKey", owner=plain_mesh)
        plain_key.animation_data = SimpleNamespace(use_tweak_mode=False)
        scene = _Scene("Stage")
        scene.is_nla_tweakmode = False
        self.assertFalse(bundle_mod._has_nla_tweak_mode([scene, plain_mesh, plain_key]))

        # Key directly in tweak mode (and reachable through its mesh owner).
        tweak_mesh = _Mesh("TweakMesh")
        tweak_key = _Key("TweakKey", owner=tweak_mesh)
        tweak_key.animation_data = SimpleNamespace(use_tweak_mode=True)
        self.assertTrue(bundle_mod._has_nla_tweak_mode([scene, tweak_key]))
        self.assertTrue(bundle_mod._has_nla_tweak_mode([scene, tweak_mesh]))

        # Embedded node_tree on a Material in tweak mode.
        mat = _ID("TweakMat", "MATERIAL", rna_id="Material")
        ntree = _ID("Shader Nodetree", "NODETREE", rna_id="ShaderNodeTree", embedded=True)
        ntree.animation_data = SimpleNamespace(use_tweak_mode=True)
        mat.node_tree = ntree
        self.assertTrue(bundle_mod._has_nla_tweak_mode([scene, mat]))

        # Scene flag SCE_NLA_EDIT_ON (is_nla_tweakmode).
        scene.is_nla_tweakmode = True
        self.assertTrue(bundle_mod._has_nla_tweak_mode([scene, plain_mesh]))

    def test_resume_stage_passes_preserve_nla_tweakmode_only_when_marked_and_strips_extra(self):
        seen_kwargs = []
        stage_scene = _Scene("Stage")
        stage_scene[storage.PROGRAM_STAGE[0]] = "stage-tag"
        col = _Collection("StageCol")
        stage_scene.collection = SimpleNamespace(children=[col])
        stage_scene.objects = _FakeCol()
        stage_scene.view_layers = [SimpleNamespace()]

        class _Backend(bundle_mod.ProgramStageBundleMixin):
            def check_context(self, _binding):
                return None

            def validate_stage(self, _stage):
                return None

        @contextlib.contextmanager
        def fake_load(_path, **kwargs):
            seen_kwargs.append(dict(kwargs))
            dest = SimpleNamespace(scenes=[])
            yield SimpleNamespace(scenes=["Stage"]), dest
            dest.scenes = [stage_scene]

        fake_bpy = _fake_bpy(scenes=[stage_scene], collections=[col])
        fake_bpy.data.libraries = SimpleNamespace(load=fake_load)
        fake_kernels = SimpleNamespace(
            StagedActionContext=lambda *a, **kw: SimpleNamespace(topology_versions={}, node_bounds={}, extras=kw.get("extras", {})),
            restore_node_metadata=lambda *_a: None,
        )
        main_calls = [0]

        def fake_main_ids():
            main_calls[0] += 1
            return {} if main_calls[0] % 2 == 1 else {stage_scene.session_uid: stage_scene, col.session_uid: col}

        backend = _Backend()
        from angelo_agent import (
            program_commit_scope,
            program_material_facts,
            stage_borrowing,
            stage_new_objects,
        )
        with tempfile.TemporaryDirectory(prefix="angelo-nla-tweak-") as folder:
            bundle = Path(folder) / "stage.blend"
            bundle.write_text("dummy")
            desc_plain = storage.SuspendedStage(str(bundle), "Stage", {"originals": {}}, {}, {}, {}, {}, extras={})
            desc_tweak = storage.SuspendedStage(
                str(bundle), "Stage", {"originals": {}}, {}, {}, {}, {},
                extras={bundle_mod._BUNDLE_NLA_TWEAK: True, "keep": 1},
            )
            with patch.object(storage, "_bpy", return_value=fake_bpy), \
                 patch.object(storage, "_main_ids", side_effect=fake_main_ids), \
                 patch.object(program_cleanup, "require_cleanup_complete", return_value=None), \
                 patch.object(stage_links, "available", return_value=False), \
                 patch.object(program_commit_scope, "for_backend", return_value=None), \
                 patch.object(program_material_facts, "restore_provenance", return_value=None), \
                 patch.object(stage_borrowing, "restore", return_value=None), \
                 patch.object(stage_new_objects, "loaded", return_value={}), \
                 patch.object(stage_new_objects, "follow", return_value=None), \
                 patch.dict(sys.modules, {"angelo_agent.action_kernels": fake_kernels}):
                hyd_plain = backend.resume_stage(desc_plain)
                hyd_tweak = backend.resume_stage(desc_tweak)

        self.assertEqual(seen_kwargs, [
            {"link": False},
            {"link": False, "_angelo_preserve_nla_tweakmode": True},
        ])
        self.assertNotIn(bundle_mod._BUNDLE_NLA_TWEAK, hyd_plain.extras)
        self.assertNotIn(bundle_mod._BUNDLE_NLA_TWEAK, hyd_tweak.extras)
        self.assertEqual(hyd_tweak.extras.get("keep"), 1)
        # Descriptor retains marker for repeated preview hydrations.
        self.assertTrue(desc_tweak.extras.get(bundle_mod._BUNDLE_NLA_TWEAK))


class BatchOnlyCollectionStorageTests(unittest.TestCase):
    def test_main_ids_and_unchecked_remove_cover_cache_files_and_paint_curves(self):
        cf = _ID("abc.abc", "CACHEFILE", uid=601, rna_id="CacheFile")
        pc = _ID("Stroke", "PAINTCURVE", uid=602, rna_id="PaintCurve")
        mesh = _Mesh("TempMesh", uid=603)

        removed_meshes = []

        class _Removable(_FakeCol):
            def remove(self, block, do_unlink=True):
                removed_meshes.append(block)
                super().remove(block)

        class _NoRemoveCol:
            def __init__(self, items):
                self._items = list(items)

            def __iter__(self):
                return iter(self._items)

            def __len__(self):
                return len(self._items)

        mesh_col = _Removable([mesh])
        cf_col = _NoRemoveCol([cf])  # No .remove() method, matching Blender's bpy.data.cache_files.
        pc_col = _NoRemoveCol([pc])  # No .remove() method, matching Blender's bpy.data.paint_curves.
        batch_calls = []

        def fake_batch_remove(ids=()):
            batch_calls.append(list(ids))

        fake_data = SimpleNamespace(
            bl_rna=SimpleNamespace(properties=[
                SimpleNamespace(type="COLLECTION", identifier="meshes"),
                SimpleNamespace(type="COLLECTION", identifier="cache_files"),
                SimpleNamespace(type="COLLECTION", identifier="paint_curves"),
            ]),
            meshes=mesh_col,
            cache_files=cf_col,
            paint_curves=pc_col,
            objects=_FakeCol(),
            collections=_FakeCol(),
            batch_remove=fake_batch_remove,
        )
        fake_bpy = SimpleNamespace(
            data=fake_data,
            types=SimpleNamespace(Object=_Object, Scene=_Scene),
        )

        # 1. _main_ids() includes cache_files and paint_curves (even though they lack .remove()).
        with patch.object(deps, "_bpy", return_value=fake_bpy):
            found = deps._main_ids()
        self.assertIn(cf.session_uid, found)   # Keyed by session number (program_dependencies._main_ids).
        self.assertIn(pc.session_uid, found)
        self.assertIn(mesh.session_uid, found)

        # 2. Small-scene _remove_ids_unchecked removes mesh via .remove() and batch-only IDs via batch_remove.
        backend = storage.ProgramStorageMixin()
        with patch.object(storage, "_bpy", return_value=fake_bpy), \
             patch.object(deps, "_bpy", return_value=fake_bpy):
            backend._remove_ids_unchecked([mesh, cf, pc])
        self.assertEqual(removed_meshes, [mesh])
        self.assertEqual(batch_calls, [[cf, pc]])

        # 3. Large-scene branch (>= 32 blocks) includes batch-only IDs in batch_remove.
        batch_calls.clear()
        many_meshes = [_Mesh(f"M{i}", uid=700 + i) for i in range(33)]
        fake_data.meshes = _Removable(many_meshes)
        with patch.object(storage, "_bpy", return_value=fake_bpy), \
             patch.object(deps, "_bpy", return_value=fake_bpy):
            backend._remove_ids_unchecked(many_meshes + [cf, pc])
        self.assertEqual(len(batch_calls), 1)
        self.assertIn(cf, batch_calls[0])
        self.assertIn(pc, batch_calls[0])

        # 4. _ID_COLLECTIONS distinguishes legacy annotations vs GPv3.
        self.assertEqual(storage._ID_COLLECTIONS["GREASEPENCIL"], "annotations")
        self.assertEqual(storage._ID_COLLECTIONS["GREASEPENCIL_V3"], "grease_pencils")


class ShapeKeyDriverDefenseTests(unittest.TestCase):
    def _load_drivers_module(self, fake_bpy):
        saved = sys.modules.pop("angelo_agent.shape_key_drivers", None)
        try:
            with patch.dict(sys.modules, {"bpy": fake_bpy}):
                import angelo_agent.shape_key_drivers as mod
                return mod
        finally:
            if saved is not None:
                sys.modules["angelo_agent.shape_key_drivers"] = saved

    def _make_key(self, name, blocks, drivers=(), uid=None):
        key = _Key(name, uid=uid)
        key.key_blocks = {b: SimpleNamespace(name=b, value=0.0) for b in blocks}

        def path_resolve(path):
            if path.startswith('key_blocks["') and path.endswith('"].value'):
                kname = path[len('key_blocks["'):-len('"].value')]
                if kname in key.key_blocks:
                    return key.key_blocks[kname].value
            raise ValueError("cannot resolve " + path)

        key.path_resolve = path_resolve
        key.animation_data = SimpleNamespace(drivers=list(drivers), action=None, action_slot=None, nla_tracks=[])
        return key

    def _make_driver(self, dst_path, *, target_id, data_path, id_type="KEY", var_type="SINGLE_PROP", var_name="v"):
        ptr = _ID._next_ptr + 16
        _ID._next_ptr = ptr
        target = SimpleNamespace(id=target_id, id_type=id_type, data_path=data_path, use_fallback_value=False)
        var = SimpleNamespace(type=var_type, name=var_name, targets=[target])
        drv = SimpleNamespace(variables=[var])
        return SimpleNamespace(data_path=dst_path, array_index=0, driver=drv, as_pointer=lambda p=ptr: p)

    def test_defense_in_depth_protects_staging_cleared_and_placeholder_targets_while_catching_real_breaks(self):
        live_other = self._make_key("OtherKey", ["Basis", "smile"], uid=801)
        ref_other = self._make_key("__ref_OtherKey", ["Basis", "smile"], uid=802)
        ref_other["_angelo_stage_reference_uid"] = 801
        stand_in_resolved = self._make_key("__sub_OtherKey", ["Basis"], uid=803)  # Opaque placeholder lacks 'smile'
        stand_in_resolved["_angelo_stage_substitute_uid"] = 801
        stand_in_orphan = self._make_key("__sub_Missing", ["Basis"], uid=804)
        stand_in_orphan["_angelo_stage_stand_in_uid"] = 999999

        # Live driver has valid live_other target; staged driver had target.id cleared to None.
        live_d_cleared = self._make_driver('key_blocks["cleared_by_stage"].value',
                                           target_id=live_other, data_path='key_blocks["smile"].value')
        live_d_genuinely_none = self._make_driver('key_blocks["really_none"].value',
                                                  target_id=None, data_path='key_blocks["smile"].value')
        live_key = self._make_key("LiveTargetKey", ["Basis", "cleared_by_stage", "really_none", "sub_valid",
                                                    "sub_bad_path", "sub_unresolved", "ref_bad_path"],
                                  drivers=[live_d_cleared, live_d_genuinely_none], uid=810)

        staged_d_cleared = self._make_driver('key_blocks["cleared_by_stage"].value',
                                             target_id=None, data_path='key_blocks["smile"].value')
        staged_d_really_none = self._make_driver('key_blocks["really_none"].value',
                                                 target_id=None, data_path='key_blocks["smile"].value')
        staged_d_sub_valid = self._make_driver('key_blocks["sub_valid"].value',
                                               target_id=stand_in_resolved, data_path='key_blocks["smile"].value')
        staged_d_sub_bad = self._make_driver('key_blocks["sub_bad_path"].value',
                                             target_id=stand_in_resolved, data_path='key_blocks["nonexistent"].value')
        staged_d_sub_unresolved = self._make_driver('key_blocks["sub_unresolved"].value',
                                                    target_id=stand_in_orphan, data_path='key_blocks["anything"].value')
        staged_d_ref_bad = self._make_driver('key_blocks["ref_bad_path"].value',
                                             target_id=ref_other, data_path='key_blocks["missing_kb"].value')
        staged_d_dest_missing = self._make_driver('key_blocks["deleted_dest"].value',
                                                  target_id=ref_other, data_path='key_blocks["smile"].value')
        staged_key = self._make_key(
            "StagedTargetKey",
            ["Basis", "cleared_by_stage", "really_none", "sub_valid", "sub_bad_path", "sub_unresolved", "ref_bad_path"],
            drivers=[staged_d_cleared, staged_d_really_none, staged_d_sub_valid, staged_d_sub_bad,
                     staged_d_sub_unresolved, staged_d_ref_bad, staged_d_dest_missing],
            uid=811,
        )

        fake_bpy = _fake_bpy(shape_keys=[live_other, ref_other, stand_in_resolved, stand_in_orphan, live_key, staged_key])
        # Remove bl_rna so _collection_for_block exercises its fallback path cleanly under fake_bpy too.
        del fake_bpy.data.bl_rna
        drv_mod = self._load_drivers_module(fake_bpy)
        stage_originals = {staged_key.session_uid: (staged_key, live_key)}

        broken = drv_mod.find_broken_drivers(staged_key, stage_originals=stage_originals)
        by_path = {fc.data_path: reason for fc, reason in broken}

        # Staging-cleared target, resolvable valid stand-in, and unresolvable stand-in are NEVER deleted.
        self.assertNotIn('key_blocks["cleared_by_stage"].value', by_path)
        self.assertNotIn('key_blocks["sub_valid"].value', by_path)
        self.assertNotIn('key_blocks["sub_unresolved"].value', by_path)

        # Genuinely broken drivers ARE detected with exact reasons.
        self.assertEqual(by_path.get('key_blocks["really_none"].value'), "missing_target_id")
        self.assertEqual(by_path.get('key_blocks["sub_bad_path"].value'), "missing_source_key_block")
        self.assertEqual(by_path.get('key_blocks["ref_bad_path"].value'), "missing_source_key_block")
        self.assertEqual(by_path.get('key_blocks["deleted_dest"].value'), "missing_key_block")

        # animated_key_names keeps protected keys as driven and excludes genuinely broken ones.
        driven, _keyframed = drv_mod.animated_key_names(staged_key, stage_originals=stage_originals)
        self.assertIn("cleared_by_stage", driven)
        self.assertIn("sub_valid", driven)
        self.assertIn("sub_unresolved", driven)
        self.assertNotIn("really_none", driven)
        self.assertNotIn("ref_bad_path", driven)

    def test_find_broken_drivers_defers_and_indexes_live_target_lookup(self):
        class _CountingDrivers:
            def __init__(self, items):
                self._items = list(items)
                self.iterations = 0
                self.visited = 0

            def __iter__(self):
                self.iterations += 1
                for item in self._items:
                    self.visited += 1
                    yield item

        n = 300
        names = ["Basis"] + [f"k{i}" for i in range(n)]
        live_other = self._make_key("OtherKey", ["Basis", "smile"], uid=901)
        ref_other = self._make_key("__ref_OtherKey", ["Basis", "smile"], uid=902)
        ref_other["_angelo_stage_reference_uid"] = 901

        live_drivers = _CountingDrivers([
            self._make_driver(f'key_blocks["k{i}"].value', target_id=live_other, data_path='key_blocks["smile"].value')
            for i in range(n)
        ])
        live_key = self._make_key("LiveRigKey", names, uid=910)
        live_key.animation_data.drivers = live_drivers

        staged_valid = self._make_key(
            "StagedValidKey", names,
            drivers=[self._make_driver(f'key_blocks["k{i}"].value', target_id=ref_other,
                                       data_path='key_blocks["smile"].value') for i in range(n)],
            uid=911,
        )
        staged_cleared = self._make_key(
            "StagedClearedKey", names,
            drivers=[self._make_driver(f'key_blocks["k{i}"].value', target_id=None,
                                       data_path='key_blocks["smile"].value') for i in range(n)],
            uid=912,
        )

        fake_bpy = _fake_bpy(shape_keys=[live_other, ref_other, live_key, staged_valid, staged_cleared])
        del fake_bpy.data.bl_rna
        drv_mod = self._load_drivers_module(fake_bpy)

        # 1. All 300 valid drivers: live_key.animation_data.drivers is NEVER iterated (0 visits).
        broken_valid = drv_mod.find_broken_drivers(
            staged_valid, stage_originals={staged_valid.session_uid: (staged_valid, live_key)},
        )
        self.assertEqual(broken_valid, [])
        self.assertEqual(live_drivers.iterations, 0)
        self.assertEqual(live_drivers.visited, 0)

        # 2. All 300 cleared drivers: live_key.animation_data.drivers is indexed ONCE (O(N), not O(N^2)).
        broken_cleared = drv_mod.find_broken_drivers(
            staged_cleared, stage_originals={staged_cleared.session_uid: (staged_cleared, live_key)},
        )
        self.assertEqual(broken_cleared, [])
        self.assertEqual(live_drivers.iterations, 1)
        self.assertEqual(live_drivers.visited, n)


if __name__ == "__main__":
    unittest.main()
