# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Scene paths settings replay admits lie inside the storage the native seal digests.

``write_scene_settings`` (bpy_angelo_settings_storage.hh) digests a projection of the Scene.
``program_preimages`` admits a Scene path only when its RNA holder is one of the projected structs
(or an add-on settings group, stored in ID properties). This pins the two lists together, so a
struct added to one side and not the other fails here. Source-level and dependency-free.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import program_preimages  # noqa: E402
from angelo_agent.program_jobs import ProgramError  # noqa: E402

HEADER = ROOT / "source/blender/python/intern/bpy_angelo_settings_storage.hh"

# Each Scene member the digest writes, by the RNA struct that exposes it. None: RNA exposes the
# member's fields as Scene scalars (audio_volume, use_gravity), which the admission allows.
DNA_TO_RNA = {
    "render": "RenderSettings", "view_settings": "ColorManagedViewSettings",
    "display_settings": "ColorManagedDisplaySettings",
    "sequencer_colorspace_settings": "ColorManagedInputColorspaceSettings", "safe_areas": "DisplaySafeAreas",
    "audio": None, "unit": "UnitSettings", "physics_settings": None, "eevee": "SceneEEVEE",
    "grease_pencil_settings": "SceneGpencil", "hydra": "SceneHydra",
}


def digested_members():
    text = HEADER.read_text(encoding="utf-8")
    body = text[text.index("static void write_scene_settings"):text.index("static bool has_external_mesh_storage")]
    members = set(re.findall(r"write_struct\(&scene\.([a-z_]+)\)", body))
    if "writer.write_struct(&render);" in body:
        members.add("render")
    return members


def struct(identifier, base=None):
    return SimpleNamespace(identifier=identifier, base=base)


def scene(**pointers):
    props = {name: SimpleNamespace(type="POINTER", fixed_type=fixed) for name, fixed in pointers.items()}
    props["frame_end"] = SimpleNamespace(type="INT")
    return SimpleNamespace(bl_rna=SimpleNamespace(properties=props))


def declarations(rna):
    return rna.properties


class SettingsProjectionTests(unittest.TestCase):
    def test_admitted_structs_are_exactly_the_digested_ones(self):
        members = digested_members()
        self.assertEqual(members - set(DNA_TO_RNA), set(), "Map each newly digested Scene member to its RNA struct")
        projected = {DNA_TO_RNA[member] for member in members} - {None}
        self.assertEqual(projected, set(program_preimages.PROJECTED_SCENE_STRUCTS))

    @patch("angelo_agent.rna_fields.property_declarations", side_effect=declarations)
    def test_paths_outside_the_projection_are_refused(self, _declarations):
        live = scene(render=struct("RenderSettings"), display=struct("SceneDisplay"),
                     rigidbody_world=struct("RigidBodyWorld"),
                     cycles=struct("CyclesRenderSettings", struct("PropertyGroup")), camera=struct("Object"))
        for path in ("render.resolution_x", "frame_end", "cycles.samples", "camera"):
            with self.subTest(path=path):
                program_preimages._require_projected(live, path)
        for path in ("display.shading.light", "rigidbody_world.time_scale"):
            with self.subTest(path=path):
                with self.assertRaises(ProgramError) as refusal:
                    program_preimages._require_projected(live, path)
                self.assertEqual(refusal.exception.code, "UNSUPPORTED")



class StagePrivateKeyTests(unittest.TestCase):
    """The seal reads staged owners without staging's own ID properties (``stage_private_keys``). A stage scene's
    evaluation hold missing from the hand-kept list made every Scene settings commit fail its live seal
    (00d1cb46fff: property_set's scene commits, the Studio setup); the class is any marker staging writes."""

    def test_every_stage_marker_the_add_on_defines_is_private_to_the_seal(self):
        defined = set()
        for path in sorted((ROOT / "scripts/addons_core/angelo_agent").glob("*.py")):
            for value in re.findall(r'^[A-Z_]+ = "(_(?:angelo|sensei)_(?:program_)?stage[a-z_]*)"',
                                    path.read_text(encoding="utf-8"), re.M):
                defined.add(value)
        self.assertIn("_angelo_stage_hold", defined)   # The scan reads the constants.
        self.assertEqual(defined - set(program_preimages.stage_private_keys()), set())

    def test_every_side_reads_owners_without_them(self):
        seen = []

        def storage(block, budget, ids, private):
            seen.append(private)
            return "digest"
        scene = SimpleNamespace(id_type="SCENE", camera=None, render=SimpleNamespace(bake=SimpleNamespace(cage_object=None)))
        stage = SimpleNamespace(objects={}, scene=scene, context=SimpleNamespace(aliases={}, created_ids=()), extras={},
                                owned_ids=())
        binding = {"program": {"operations": [{"kind": "property_set", "target": "scn", "parameters": {
            "values": {"render.fps": 30}}}]}, "originals": {}, "scene": {"handle": "scn"},
            "settings_before": {"data": {}, "shape_keys": {}, "scene_links": (0, 0)}}
        backend = SimpleNamespace(scene=scene)
        with patch("angelo_agent.native_fingerprint.settings_storage", storage), \
                patch("angelo_agent.stage_links.originals", lambda _stage: {}), \
                patch("angelo_agent.stage_new_objects.new_objects", lambda _stage: []):
            program_preimages._storage(backend, binding, stage)
            program_preimages._storage(backend, binding, stage, live=True)
        # Staged and live alike: a live owner never holds staging's markers, and the same projection drops an empty
        # ID-property group on both (a live Scene can hold one, a staged one never does).
        self.assertIn("_angelo_stage_hold", seen[0])
        self.assertEqual(seen[0], seen[1])


class CloneIdentityTests(unittest.TestCase):
    """A private clone's session number changes when a retained preview is loaded; the seal names it by its source,
    whatever its type (a hair system's particle settings failed the retained check, 00d1cb46fff)."""

    def test_every_clone_with_a_source_is_named_by_it(self):
        from angelo_agent.program_object_clones import MATERIAL_SOURCE

        class Block(dict):
            def __init__(self, uid, kind, source=None):
                super().__init__({MATERIAL_SOURCE: source} if source else {})
                self.session_uid, self.id_type = uid, kind
        clones = [Block(180, "PARTICLE", 138), Block(181, "MATERIAL", 139), Block(182, "NODETREE", 140), Block(183, "MESH")]
        stage = SimpleNamespace(objects={}, scene=SimpleNamespace(objects=()), owned_ids=clones,
                                context=SimpleNamespace(aliases={}, created_ids=()), extras={})
        binding = {"settings_before": {"data": {}, "shape_keys": {}}, "originals": {}}
        with patch("angelo_agent.stage_links.originals", lambda _stage: {}), \
                patch("angelo_agent.stage_new_objects.new_objects", lambda _stage: []):
            ids = program_preimages._identity(binding, stage, live=False)
        self.assertEqual({uid: ids.get(uid) for uid in (180, 181, 182, 183)}, {180: 138, 181: 139, 182: 140, 183: None})

    def test_newly_created_stage_action_gets_deterministic_token_across_file_reload(self):
        """Stage-created Actions attached to bound objects map to stable stage-local tokens across file reload."""
        class ActionBlock(dict):
            def __init__(self, uid, name="CubeAction"):
                super().__init__()
                self.session_uid, self.id_type, self.name = uid, "ACTION", name

        def make_case(action_uid):
            action = ActionBlock(action_uid)
            data = SimpleNamespace(session_uid=50, shape_keys=None, animation_data=None)
            staged = SimpleNamespace(session_uid=200, data=data, active_material=None,
                                     animation_data=SimpleNamespace(action=action))
            original = SimpleNamespace(session_uid=10, data=data, active_material=None,
                                       animation_data=SimpleNamespace(action=action))
            stage = SimpleNamespace(objects={"ref:cube": staged}, scene=SimpleNamespace(objects=()),
                                    owned_ids=(action,), context=SimpleNamespace(aliases={}, created_ids=()), extras={})
            binding = {"settings_before": {"data": {"ref:cube": 50}, "shape_keys": {}},
                       "originals": {"ref:cube": original}}
            return binding, stage

        with patch("angelo_agent.stage_links.originals", lambda _stage: {}), \
                patch("angelo_agent.stage_new_objects.new_objects", lambda _stage: []):
            b1, s1 = make_case(9001)
            b2, s2 = make_case(9999)   # Fresh session_uid after file-backed stage load.
            ids_before = program_preimages._identity(b1, s1, live=False)
            ids_reloaded = program_preimages._identity(b2, s2, live=False)
            ids_live = program_preimages._identity(b2, s2, live=True)
        expected = (1 << 61)
        self.assertEqual(ids_before[9001], expected)
        self.assertEqual(ids_reloaded[9999], expected)
        self.assertEqual(ids_live[9999], expected)


if __name__ == "__main__":
    unittest.main()
