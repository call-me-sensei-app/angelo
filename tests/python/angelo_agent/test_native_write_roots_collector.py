# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for write-roots collection, derived RNA tracking, named paths and base exclusions.

Uses a fake ``_angelo_guard`` (no Blender required).
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import os
import posixpath
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

import angelo_guard_twin  # noqa: E402
import machine_clock  # noqa: E402
from angelo_agent import context_folder_grants as cfg  # noqa: E402
from angelo_agent import grant_guard, script_confinement  # noqa: E402
from angelo_agent import write_roots  # noqa: E402
from angelo_agent import write_roots_derived as derived  # noqa: E402
from angelo_agent import write_roots_named as named  # noqa: E402
from angelo_agent import write_roots_policy as policy  # noqa: E402

angelo_guard_twin.stand_in_for_the_person(globals())


class FakeGuard:
    """Fake ``_angelo_guard`` implementing ``set_write_roots`` and RNA provenance tags."""

    def __init__(self):
        self.published = []        # list of (chat_id, tuple_of_roots)
        self.snapshots = {}        # chat_id -> tuple_of_roots
        self.version = 0
        self.clear_count = 0
        self.running = False
        self.originated_ids = set()
        self.tagged_props = set()  # (id(owner), struct_type, prop)
        self.strip_originated = set()  # id(strip)
        self.strip_props = {}          # (id(strip), prop) -> bool
        self.script_made_paths = set()
        self.observer = None

    def set_write_roots_observer(self, callback):
        if self.running:
            raise PermissionError("confined")
        self.observer = callback

    def clear_write_roots(self):
        if self.running:
            raise PermissionError("confined")
        self.version += 1
        self.clear_count += 1
        self.snapshots.clear()
        return self.version

    def confined(self):
        return self.running

    def in_agent_modal(self):
        return False

    def agent_modal_pending(self):
        return False

    def add_chat_workspaces(self, *_args):
        pass

    def retire_chat(self, *_args):
        return False

    def set_write_roots(self, chat_id, roots):
        if self.running:
            raise PermissionError("confined")
        self.version += 1
        snap = tuple(roots)
        self.snapshots[chat_id] = snap
        self.published.append((chat_id, snap))
        return self.version

    def script_originated(self, owner):
        return id(owner) in self.originated_ids

    def script_set(self, owner, struct_type, prop):
        return id(owner) in self.originated_ids or (id(owner), struct_type, prop) in self.tagged_props

    def strip_script_set(self, strip, prop=None):
        if prop and (id(strip), prop) in self.strip_props:
            return bool(self.strip_props[(id(strip), prop)])
        return id(strip) in self.strip_originated

    def script_made(self, path):
        return os.path.realpath(str(path)) in self.script_made_paths or str(path) in self.script_made_paths


def _make_fake_bpy(filepath="", *, images=(), libraries=(), sounds=(), movieclips=(), scenes=(),
                   objects=(), collections=(), cachefiles=(), volumes=(), node_groups=(),
                   asset_libraries=(), script_directories=(), prefs_defaults=None,
                   recent_files=(), tempdir=""):
    filepaths = SimpleNamespace(
        asset_libraries=[SimpleNamespace(path=str(p)) for p in asset_libraries],
        script_directories=[SimpleNamespace(directory=str(p)) for p in script_directories],
        render_output_directory=str((prefs_defaults or {}).get("render_output_directory", "")),
        render_cache_directory=str((prefs_defaults or {}).get("render_cache_directory", "")),
        texture_directory=str((prefs_defaults or {}).get("texture_directory", "")),
        sound_directory=str((prefs_defaults or {}).get("sound_directory", "")),
    )
    data = SimpleNamespace(
        filepath=str(filepath),
        images=list(images),
        libraries=list(libraries),
        sounds=list(sounds),
        movieclips=list(movieclips),
        scenes=list(scenes),
        objects=list(objects),
        collections=list(collections),
        cachefiles=list(cachefiles),
        volumes=list(volumes),
        node_groups=list(node_groups),
    )
    context = SimpleNamespace(
        preferences=SimpleNamespace(filepaths=filepaths),
        window_manager=SimpleNamespace(recent_files=[SimpleNamespace(filepath=str(p)) for p in recent_files]),
        scene=scenes[0] if scenes else None,
    )
    handlers = SimpleNamespace(load_post=[], save_post=[], undo_post=[], redo_post=[], persistent=lambda fn: fn)
    app = SimpleNamespace(tempdir=str(tempdir), handlers=handlers)
    return SimpleNamespace(data=data, context=context, app=app)


class WriteRootsCollectorTests(unittest.TestCase):
    def setUp(self):
        angelo_guard_twin.strict_for(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        self.home = self.base / "home"
        self.home.mkdir()
        self.guard = FakeGuard()
        write_roots._reset_for_tests()
        self.addCleanup(write_roots._reset_for_tests)
        patches = (
            mock.patch.object(script_confinement, "_guard", self.guard),
            mock.patch.object(policy, "_HOME", str(self.home)),
            mock.patch.object(policy, "_ENVIRON", {}),
        )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_all_seven_root_kinds_and_tuple_shape(self):
        workspace = self.base / "state" / "chats" / "c1" / "workspace"
        doc_dir = self.home / "proj"
        work_grant = self.home / "attached_work"
        ref_folder = self.home / "attached_ref"
        card_grant = self.home / "exports"
        named_dir = self.home / "unity_game" / "Assets"
        tex_dir = self.home / "textures"
        asset_lib = self.home / "AssetLib"
        script_dir = self.home / "BlenderScripts"
        app_temp = self.base / "blender_temp"
        for d in (workspace, doc_dir, work_grant, ref_folder, card_grant, named_dir, tex_dir,
                  asset_lib, script_dir, app_temp):
            d.mkdir(parents=True)
        blend = doc_dir / "scene.blend"
        blend.write_bytes(b"BLENDER")

        store = cfg.Grants(self.base / "state")
        with angelo_guard_twin.harness(lambda: None) or mock.MagicMock():
            pass
        angelo_guard_twin.harness(store.attach, "c1", work_grant)
        angelo_guard_twin.harness(store.attach, "c1", ref_folder)   # Reference folder: MUST NOT be writable.
        angelo_guard_twin.harness(store.grant_write, "c1", card_grant, recursive=True)

        img = SimpleNamespace(filepath=str(tex_dir / "albedo.png"))
        fake_bpy = _make_fake_bpy(
            blend, images=[img], asset_libraries=[asset_lib], script_directories=[script_dir], tempdir=app_temp)
        write_roots.on_preferences_change(fake_bpy)
        write_roots.on_document_load(fake_bpy)

        messages = [
            {"role": "user", "text": f'Please export to "{named_dir}" when done.'},
            {"role": "assistant", "text": f"I would never grant {self.home / 'assistant_only'}."},
        ]
        write_roots.publish_shared(bpy=fake_bpy, force=True)
        write_roots.publish_chat("c1", workspace=workspace, grants_store=store, messages=messages, bpy=fake_bpy)

        shared = self.guard.snapshots[""]
        chat = self.guard.snapshots["c1"]
        for root in shared + chat:
            self.assertEqual(len(root), 4)
            kind, path, rec, ident = root
            self.assertIn(kind, write_roots.ROOT_KINDS)
            self.assertTrue(os.path.isabs(path))
            self.assertIsInstance(rec, bool)
            self.assertTrue(ident is None or (isinstance(ident, tuple) and len(ident) == 2))

        shared_by_kind = {}
        for k, p, r, _i in shared:
            shared_by_kind.setdefault(k, []).append((p, r))
        self.assertIn((str(app_temp), True), shared_by_kind["temp"])
        self.assertIn((str(asset_lib), True), shared_by_kind["library"])
        self.assertNotIn(str(script_dir), [p for _, p, _, _ in shared])

        chat_by_kind = {}
        for k, p, r, _i in chat:
            chat_by_kind.setdefault(k, []).append((p, r))
        self.assertEqual(shared_by_kind["document"], [(str(doc_dir), True)])
        self.assertEqual(chat_by_kind["workspace"], [(str(workspace), True)])
        self.assertNotIn("document", chat_by_kind)
        self.assertIn((str(work_grant), True), chat_by_kind["grant"])
        self.assertIn((str(card_grant), True), chat_by_kind["grant"])
        self.assertNotIn(str(ref_folder), [p for _, p, _, _ in chat])
        self.assertEqual(chat_by_kind["named"], [(str(named_dir), False)])
        self.assertEqual(chat_by_kind["derived"], [(str(tex_dir), False)])

    def test_person_vs_agent_open_and_save_isolation(self):
        person_dir = self.home / "person_proj"
        agent_dir = self.home / "agent_proj"
        person_dir.mkdir()
        agent_dir.mkdir()
        fake_bpy = _make_fake_bpy(person_dir / "hero.blend")
        write_roots.on_document_load(fake_bpy)
        self.assertEqual(derived.STATE.person_document_folder(), str(person_dir))

        # Agent opens or saves a file while confined -> NEVER changes person's document root.
        fake_bpy.data.filepath = str(agent_dir / "sneaky.blend")
        self.guard.running = True
        try:
            self.assertFalse(write_roots.on_document_load(fake_bpy))
            self.assertFalse(write_roots.on_document_save(fake_bpy))
        finally:
            self.guard.running = False
        self.assertEqual(derived.STATE.person_document_folder(), str(person_dir))

        # Even unconfined, a file C marked as script_made NEVER becomes person document.
        self.guard.script_made_paths.add(str(agent_dir / "script_saved.blend"))
        fake_bpy.data.filepath = str(agent_dir / "script_saved.blend")
        write_roots.on_document_load(fake_bpy)
        self.assertEqual(derived.STATE.person_document_folder(), str(person_dir))

        # Inside grant_guard.agent_script() -> refused too.
        fake_bpy.data.filepath = str(agent_dir / "another.blend")
        with grant_guard.agent_script():
            self.assertFalse(write_roots.on_document_save(fake_bpy))
        self.assertEqual(derived.STATE.person_document_folder(), str(person_dir))

        # Person saves to a new folder -> updates cleanly; unsaved document clears it.
        new_dir = self.home / "person_v2"
        new_dir.mkdir()
        fake_bpy.data.filepath = str(new_dir / "hero_v2.blend")
        write_roots.on_document_save(fake_bpy)
        self.assertEqual(derived.STATE.person_document_folder(), str(new_dir))
        fake_bpy.data.filepath = ""
        write_roots.on_document_load(fake_bpy)
        self.assertIsNone(derived.STATE.person_document_folder())

    def test_byte_equal_script_backup_never_taints_persons_document_anchor(self):
        person_dir = self.home / "person_orig"
        backup_dir = self.home / "script_backup"
        person_dir.mkdir()
        backup_dir.mkdir()
        person_blend = str(person_dir / "doc.blend")
        backup_blend = str(backup_dir / "doc.blend")
        # Simulate C's `agent_made` (content-hash match on byte-identical backup) vs `script_wrote` (identity/path only).
        self.guard.script_made_paths.update({person_blend, backup_blend})
        self.guard.script_wrote = lambda path: os.path.realpath(str(path)) == os.path.realpath(backup_blend)

        fake_bpy = _make_fake_bpy(person_blend)
        write_roots.on_document_load(fake_bpy)
        self.assertEqual(derived.STATE.person_document_folder(), str(person_dir))
        shared = write_roots.collect_shared(bpy=fake_bpy, home=str(self.home))
        self.assertIn(("document", str(person_dir), True), [(k, p, r) for k, p, r, _ in shared])

        # The script's own backup copy is still rejected as a person document anchor.
        fake_bpy.data.filepath = backup_blend
        write_roots.on_document_load(fake_bpy)
        self.assertEqual(derived.STATE.person_document_folder(), str(person_dir))

    def test_derived_roots_cover_all_rna_sources_exclude_tagged_and_recent_and_stay_incremental(self):
        doc_dir = self.home / "scene_root"
        dirs = {name: self.home / ("d_" + name) for name in (
            "img", "lib", "snd", "clip", "render", "comp53", "comp_nested", "fluid",
            "pcache", "vse", "alembic", "exporter", "script_img", "script_id", "recent", "inc")}
        for d in [doc_dir, *dirs.values()]:
            d.mkdir()
        (self.home / ".config" / "autostart").mkdir(parents=True)

        good_img = SimpleNamespace(filepath=str(dirs["img"] / "tex.png"))
        tagged_prop_img = SimpleNamespace(filepath=str(dirs["script_img"] / "evil.png"))
        tagged_id_img = SimpleNamespace(filepath=str(dirs["script_id"] / "made.png"))
        traversal_img = SimpleNamespace(filepath="//../.config/autostart/x.png")
        self.guard.tagged_props.add((id(tagged_prop_img), "Image", "filepath"))
        self.guard.originated_ids.add(id(tagged_id_img))

        nested_group = SimpleNamespace(
            nodes=[SimpleNamespace(bl_idname="CompositorNodeOutputFile", directory=str(dirs["comp_nested"]))])
        comp_group = SimpleNamespace(
            nodes=[
                SimpleNamespace(bl_idname="CompositorNodeOutputFile", directory=str(dirs["comp53"])),
                SimpleNamespace(bl_idname="CompositorNodeGroup", node_tree=nested_group),
            ])
        scene = SimpleNamespace(
            render=SimpleNamespace(filepath=str(dirs["render"] / "frame_")),
            compositor_effects=[SimpleNamespace(node_group=comp_group, enable_for_render=True)],
            rigidbody_world=SimpleNamespace(point_cache=SimpleNamespace(filepath=str(dirs["pcache"]))),
            sequence_editor=SimpleNamespace(cache_dir=str(dirs["vse"]), strips_all=[]),
        )
        obj = SimpleNamespace(
            modifiers=[SimpleNamespace(type="FLUID",
                                       domain_settings=SimpleNamespace(cache_directory=str(dirs["fluid"])))],
            particle_systems=[],
        )
        exporter_props = SimpleNamespace(filepath=str(dirs["exporter"] / "prop.glb"))
        col = SimpleNamespace(exporters=[SimpleNamespace(export_properties=exporter_props)])

        # Also add 1,500 images to prove refresh_before_script never rescans per entry!
        bulk_images = [SimpleNamespace(filepath=str(dirs["img"] / f"tile_{i}.png")) for i in range(1500)]
        fake_bpy = _make_fake_bpy(
            doc_dir / "shot.blend",
            images=[good_img, tagged_prop_img, tagged_id_img, traversal_img, *bulk_images],
            libraries=[SimpleNamespace(filepath=str(dirs["lib"] / "rig.blend"))],
            sounds=[SimpleNamespace(filepath=str(dirs["snd"] / "sfx.wav"))],
            movieclips=[SimpleNamespace(filepath=str(dirs["clip"] / "plate.mp4"))],
            cachefiles=[SimpleNamespace(filepath=str(dirs["alembic"] / "sim.abc"))],
            scenes=[scene],
            objects=[obj],
            collections=[col],
            recent_files=[dirs["recent"] / "old.blend"],
        )
        write_roots.on_document_load(fake_bpy)

        found = set(derived.STATE.collect_live_derived(fake_bpy))
        for key in ("img", "lib", "snd", "clip", "render", "comp53", "comp_nested",
                    "fluid", "pcache", "vse", "alembic", "exporter"):
            self.assertIn(str(dirs[key]), found, key)
        for excluded in ("script_img", "script_id", "recent"):
            self.assertNotIn(str(dirs[excluded]), found, excluded)
        self.assertNotIn(str(self.home / ".config" / "autostart"), found)

        # Validate-on-use: updating render filepath live admits the new folder and revokes the old one!
        scene.render.filepath = str(dirs["inc"] / "out_")
        found_after = set(derived.STATE.collect_live_derived(fake_bpy))
        self.assertIn(str(dirs["inc"]), found_after)
        self.assertNotIn(str(dirs["render"]), found_after)

        # Tagged render filepath change is ignored.
        bad_dir = self.home / "d_bad"
        bad_dir.mkdir()
        scene.render.filepath = str(bad_dir / "out_")
        self.guard.tagged_props.add((id(scene), "RenderSettings", "filepath"))
        self.assertNotIn(str(bad_dir), set(derived.STATE.collect_live_derived(fake_bpy)))

    def test_named_path_extraction_person_only_and_edge_cases(self):
        spaced = self.home / "My Game" / "Assets"
        existing_dir = self.home / "Exports"
        existing_file_dir = self.home / "Deliverables"
        existing_file = existing_file_dir / "mesh.glb"
        missing_parent = self.home / "ProjectX"
        hidden_dir = self.home / ".config" / "autostart"
        for d in (spaced, existing_dir, existing_file_dir, missing_parent, hidden_dir):
            d.mkdir(parents=True)
        existing_file.write_text("data")

        text = (
            f'Please export to "{spaced}", also {existing_file}, '
            f'and ~/ProjectX/new_sub/out.fbx! '
            f'Check https://example.com/foo/bar and /plan and relative/path/file.obj '
            f'and \\\\server\\share\\x and ~/.config/autostart/evil.desktop '
            f'and `{existing_dir}`.'
        )
        got = named.extract_named_paths(text, home=str(self.home))
        self.assertEqual(got, [str(spaced), str(existing_dir), str(existing_file_dir), str(missing_parent)])

        # Only person's own words (request_rows.own_words + persons_text) are scanned!
        only_person = self.home / "OnlyPerson"
        ignored_dir = self.home / "Ignored"
        only_person.mkdir()
        ignored_dir.mkdir()
        rows = [
            {"role": "assistant", "text": f"Write to {ignored_dir}"},
            {"role": "activity", "text": f"Tool output {ignored_dir}"},
            {"role": "user", "request_kind": "worker_brief", "text": f"Brief says {ignored_dir}"},
            {"role": "user", "request_kind": "external_task", "text": f"App says {ignored_dir}"},
            {"role": "user", "from_plan": True, "text": f"Copied plan {ignored_dir}"},
            {"role": "user", "plan_choice": {"edited": True, "notes": str(ignored_dir)}, "text": str(ignored_dir)},
            {"role": "user", "text": f"Save into {only_person}"},
        ]
        scanned = named.scan_person_messages("chat-x", rows, home=str(self.home))
        self.assertEqual(scanned, [str(only_person)])

    def test_base_exclusions_across_platforms(self):
        # Broad bases clamp recursive=False; hidden and config bases are dropped.
        for folder_name in ("Documents", "Desktop", "Downloads"):
            folder = self.home / folder_name
            folder.mkdir(exist_ok=True)
            self.assertEqual(policy.base_classification(folder, home=str(self.home)), "broad")
            root = write_roots._make_root("document", folder, True, home=str(self.home))
            self.assertIsNotNone(root)
            self.assertFalse(root[2], f"{folder_name} must be clamped non-recursive")
        self.assertEqual(policy.base_classification(self.home, home=str(self.home)), "broad")

        # macOS Library & Applications excluded, with narrow exceptions strictly below Mobile Documents / CloudStorage.
        for excluded in (
            "/Users/a/Library",
            "/Users/a/Library/LaunchAgents",
            "/Users/a/Library/Application Support/Blender",
            "/Users/a/Library/Preferences",
            "/Users/a/Library/Scripts",
            "/Users/a/Library/Mobile Documents",
            "/Users/a/Library/CloudStorage",
            "/Applications/App.app",
        ):
            self.assertEqual(policy.base_classification(excluded, home="/Users/a", environ={}, platform="darwin"),
                             "config", excluded)
        for synced_proj in (
            "/Users/a/Library/Mobile Documents/com~apple~CloudDocs/Proj",
            "/Users/a/Library/Mobile Documents/com~apple~CloudDocs/Documents/Game",
            "/Users/a/Library/CloudStorage/OneDrive-Personal/Shot01",
            "/Users/a/Library/CloudStorage/Dropbox/AssetPack",
        ):
            self.assertEqual(policy.base_classification(synced_proj, home="/Users/a", environ={}, platform="darwin"),
                             "normal", synced_proj)
        for icloud_broad in (
            "/Users/a/Library/Mobile Documents/com~apple~CloudDocs",
            "/Users/a/Library/Mobile Documents/com~apple~CloudDocs/Documents",
            "/Users/a/Library/Mobile Documents/com~apple~CloudDocs/Desktop",
            "/Users/a/Library/Mobile Documents/com~apple~CloudDocs/Downloads",
        ):
            self.assertEqual(policy.base_classification(icloud_broad, home="/Users/a", environ={}, platform="darwin"),
                             "broad", icloud_broad)
        # Portable simulated Darwin sync-folder, symlink-escape, and redirected-container assertions (all OSes).
        sim_home = "/Users/a"
        sim_launch = "/Users/a/Library/LaunchAgents"
        sim_app_support = "/Users/a/Library/Application Support/Vendor"
        sim_icloud_proj = "/Users/a/Library/Mobile Documents/com~apple~CloudDocs/Proj"
        sim_cloud_proj = "/Users/a/Library/CloudStorage/OneDrive-Personal/Shot"
        sim_escape = "/Users/a/Library/Mobile Documents/escape_link"
        sim_links = {sim_escape: sim_launch}

        def _sim_resolve(path_str, _plat=None):
            norm = posixpath.normpath(str(path_str))
            for src, dst in sim_links.items():
                if norm == src:
                    return dst
                if norm.startswith(src + "/"):
                    return posixpath.normpath(dst + norm[len(src):])
            return norm

        with mock.patch.object(policy, "_HOME", sim_home), \
                mock.patch.object(policy, "_ENVIRON", {}), \
                mock.patch.object(policy, "_platform", lambda p=None: p or "darwin"), \
                mock.patch.object(policy, "_real_path", side_effect=_sim_resolve), \
                mock.patch.object(derived, "_resolve_longest_existing", side_effect=_sim_resolve), \
                mock.patch.object(policy, "stat_dir_identity", return_value=(1, 100)):
            doc_icloud = write_roots._make_root("document", sim_icloud_proj, True, platform="darwin")
            doc_cloud = write_roots._make_root("document", sim_cloud_proj, True, platform="darwin")
            self.assertIsNotNone(doc_icloud)
            self.assertTrue(doc_icloud[2])
            self.assertIsNotNone(doc_cloud)
            self.assertTrue(doc_cloud[2])
            self.assertIsNone(write_roots._make_root("document", sim_launch, True, platform="darwin"))
            self.assertEqual(policy.base_classification(sim_escape, home=sim_home, environ={},
                                                        platform="darwin"), "config")
            self.assertIsNone(write_roots._make_root("document", sim_escape, True, platform="darwin"))
            # SHOULD-2: Redirecting CloudStorage or Mobile Documents itself into ~/Library config subtrees
            # MUST NOT exempt the redirected target!
            sim_links["/Users/a/Library/CloudStorage"] = sim_app_support
            sim_links["/Users/a/Library/Mobile Documents"] = sim_launch
            for redirected in (
                "/Users/a/Library/CloudStorage/Sub",
                sim_app_support + "/Sub",
                "/Users/a/Library/Mobile Documents/Sub",
                sim_launch + "/Sub",
            ):
                self.assertEqual(policy.base_classification(redirected, home=sim_home, environ={},
                                                            platform="darwin"), "config", redirected)
                self.assertIsNone(write_roots._make_root("document", redirected, True, platform="darwin"), redirected)
        # Real-disk macOS sync folder admission, grantability, symlink escape & redirected container (macOS only).
        if sys.platform == "darwin":
            mac_home = self.base / "mac_home"
            mac_launch = mac_home / "Library" / "LaunchAgents"
            mac_app_support = mac_home / "Library" / "Application Support" / "Vendor"
            mac_icloud_proj = mac_home / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "Proj"
            mac_cloud_proj = mac_home / "Library" / "CloudStorage" / "OneDrive-Personal" / "Shot"
            for d in (mac_launch, mac_app_support, mac_icloud_proj, mac_cloud_proj):
                d.mkdir(parents=True)
            mac_store = cfg.Grants(self.base / "state_mac")
            with mock.patch.object(policy, "_HOME", str(mac_home)), \
                    mock.patch.object(policy, "_ENVIRON", {}), \
                    mock.patch.object(policy, "_platform", lambda p=None: p or "darwin"):
                doc_icloud = write_roots._make_root("document", mac_icloud_proj, True)
                doc_cloud = write_roots._make_root("document", mac_cloud_proj, True)
                self.assertIsNotNone(doc_icloud)
                self.assertTrue(doc_icloud[2])
                self.assertIsNotNone(doc_cloud)
                self.assertTrue(doc_cloud[2])
                self.assertIsNone(write_roots._make_root("document", mac_launch, True))
                gid_ic = angelo_guard_twin.harness(mac_store.grant_write, "c-mac", mac_icloud_proj, recursive=True)
                gid_cs = angelo_guard_twin.harness(mac_store.grant_write, "c-mac", mac_cloud_proj, recursive=True)
                self.assertEqual({g["id"] for g in mac_store.write_grants("c-mac")}, {gid_ic, gid_cs})
                with self.assertRaises(ValueError):
                    angelo_guard_twin.harness(mac_store.grant_write, "c-mac", mac_launch, recursive=True)
                escape = mac_home / "Library" / "Mobile Documents" / "escape_link"
                os.symlink(mac_launch, escape)
                self.assertEqual(policy.base_classification(str(escape), home=str(mac_home), environ={},
                                                            platform="darwin"), "config")
                self.assertIsNone(write_roots._make_root("document", escape, True))
            # SHOULD-2 on real macOS filesystem: CloudStorage symlinked to Application Support stays excluded.
            redir_home = self.base / "mac_redir_home"
            redir_app = redir_home / "Library" / "Application Support" / "Sub"
            redir_app.mkdir(parents=True)
            redir_cs = redir_home / "Library" / "CloudStorage"
            os.symlink(redir_home / "Library" / "Application Support", redir_cs)
            self.assertEqual(policy.base_classification(str(redir_cs / "Sub"), home=str(redir_home), environ={},
                                                        platform="darwin"), "config")
            self.assertEqual(policy.base_classification(str(redir_app), home=str(redir_home), environ={},
                                                        platform="darwin"), "config")
        # Windows AppData/Program Files excluded, Temp exempt, OneDrive Documents broad.
        win_env = {"APPDATA": r"C:\Users\a\AppData\Roaming", "LOCALAPPDATA": r"C:\Users\a\AppData\Local",
                   "ProgramFiles": r"C:\Program Files", "OneDrive": r"C:\Users\a\OneDrive"}
        self.assertEqual(policy.base_classification(r"C:\Users\a\AppData\Roaming\Tool",
                                                    home=r"C:\Users\a", environ=win_env, platform="win32"), "config")
        self.assertEqual(policy.base_classification(r"C:\Users\a\AppData\Local\Temp\job",
                                                    home=r"C:\Users\a", environ=win_env, platform="win32",
                                                    temp_dirs=(r"C:\Users\a\AppData\Local\Temp",)), "normal")
        self.assertEqual(policy.base_classification(r"C:\Users\a\OneDrive\Documents",
                                                    home=r"C:\Users\a", environ=win_env, platform="win32"), "broad")
        # Linux XDG bases excluded; canonicalized /var/home/<user> project folders MUST be normal (MUST-4)!
        lin_env = {
            "XDG_CONFIG_HOME": "/var/home/a/custom_cfg",
            "XDG_RUNTIME_DIR": "/run/user/1000",
            "XDG_CONFIG_DIRS": "/etc/xdg:/opt/xdg",
            "XDG_DOCUMENTS_DIR": "/var/home/a/Docs",
        }
        self.assertEqual(policy.base_classification("/var/home/a/projects/game",
                                                    home="/var/home/a", environ=lin_env, platform="linux"), "normal")
        self.assertEqual(policy.base_classification("/var/home/a",
                                                    home="/var/home/a", environ=lin_env, platform="linux"), "broad")
        self.assertEqual(policy.base_classification("/var",
                                                    home="/var/home/a", environ=lin_env, platform="linux"), "broad")
        self.assertEqual(policy.base_classification("/var/home/a/custom_cfg/autostart",
                                                    home="/var/home/a", environ=lin_env, platform="linux"), "config")
        self.assertEqual(policy.base_classification("/run/user/1000/bus",
                                                    home="/var/home/a", environ=lin_env, platform="linux"), "config")
        self.assertEqual(policy.base_classification("/opt/xdg/app",
                                                    home="/var/home/a", environ=lin_env, platform="linux"), "config")
        self.assertEqual(policy.base_classification("/etc/systemd",
                                                    home="/var/home/a", environ=lin_env, platform="linux"), "config")
        self.assertEqual(policy.base_classification("/var/home/a/Docs",
                                                    home="/var/home/a", environ=lin_env, platform="linux"), "broad")
        self.assertEqual(policy.base_classification("/var/home/a/.ssh",
                                                    home="/var/home/a", environ=lin_env, platform="linux"), "hidden")
        # SHOULD-3 / MUST-6: Exercise the grant store with a canonical Linux path actually beginning "/var/home/"
        # using an explicit PurePosixPath double so Windows Path.is_absolute() never rejects POSIX strings.
        from angelo_agent import write_grants_store as wgs
        lin_proj = "/var/home/alice/project"
        lin_cfg = "/var/home/alice/custom_cfg/tool"
        virtual_ids = {lin_proj: (lin_proj, 42, 1001), lin_cfg: (lin_cfg, 42, 1002)}

        class _VirtualPosixPath(PurePosixPath):
            def is_dir(self):
                return str(self) in virtual_ids

            def is_symlink(self):
                return False

        store = cfg.Grants(self.base / "state_linux")
        with mock.patch.object(policy, "_HOME", "/var/home/alice"), \
                mock.patch.object(policy, "_ENVIRON", {"XDG_CONFIG_HOME": "/var/home/alice/custom_cfg"}), \
                mock.patch.object(policy, "_platform", lambda p=None: p or "linux"), \
                mock.patch.object(policy, "_real_path", side_effect=lambda p, _plat=None: posixpath.normpath(str(p))), \
                mock.patch.object(wgs, "Path", _VirtualPosixPath), \
                mock.patch.object(wgs, "_live_identity", side_effect=lambda p: virtual_ids[str(p)]):
            gid = angelo_guard_twin.harness(store.grant_write, "c-lin", lin_proj, recursive=True)
            active = store.write_grants("c-lin")
            self.assertEqual([g["id"] for g in active], [gid])
            self.assertTrue(active[0]["real"].startswith("/var/home/"))
            self.assertTrue(active[0]["recursive"])
            with self.assertRaises(ValueError):
                angelo_guard_twin.harness(store.grant_write, "c-lin", lin_cfg, recursive=True)
        ws_in_hidden = self.home / ".local" / "state" / "angelo" / "workspace"
        ws_in_hidden.mkdir(parents=True)
        ws_root = write_roots._make_root("workspace", ws_in_hidden, True, home=str(self.home))
        self.assertIsNotNone(ws_root)
        self.assertTrue(ws_root[2])

    def test_must1_hidden_ancestors_volume_roots_and_own_root_exemptions(self):
        # Volume roots (C:\, \\server\share\) carrying Windows hidden/system attributes are never "hidden".
        # Stub resolution and identity lookup so synthetic UNC paths never touch the real filesystem or network.
        win_hidden = {r"c:", r"c:\\", r"\\server\share", r"\\server\share\\", r"c:\hiddenbase",
                      r"\\server\share\hiddenbase", r"c:\users\a\appdata"}
        fake_attr = lambda p: p.lower().rstrip("\\") in {k.rstrip("\\") for k in win_hidden}
        win_env = {"APPDATA": r"C:\Users\a\AppData\Roaming", "LOCALAPPDATA": r"C:\Users\a\AppData\Local"}
        fake_real = lambda p, plat: policy._pathmod(plat).normpath(str(p))
        with mock.patch.object(policy, "_windows_hidden_attr", side_effect=fake_attr), \
                mock.patch.object(policy, "_real_path", side_effect=fake_real), \
                mock.patch.object(derived, "_resolve_longest_existing", side_effect=fake_real), \
                mock.patch.object(policy, "stat_dir_identity", return_value=(1, 100)):
            self.assertEqual(policy.base_classification(r"C:\\", home=r"C:\Users\a", environ=win_env, platform="win32"),
                             "broad")
            self.assertEqual(policy.base_classification(r"C:\Projects\Scene", home=r"C:\Users\a",
                                                        environ=win_env, platform="win32"), "normal")
            self.assertEqual(policy.base_classification(r"\\server\share\Projects", home=r"C:\Users\a",
                                                        environ=win_env, platform="win32"), "normal")
            # Non-own roots with a Windows hidden ancestor below the volume root are dropped at admission.
            for kind in ("document", "grant", "named", "derived", "library"):
                self.assertIsNone(write_roots._make_root(kind, r"C:\HiddenBase\Proj", True,
                                                         home=r"C:\Users\a", environ=win_env, platform="win32"), kind)
                self.assertIsNone(write_roots._make_root(kind, r"\\server\share\HiddenBase\Proj", True,
                                                         home=r"C:\Users\a", environ=win_env, platform="win32"), kind)
                self.assertIsNone(write_roots._make_root(kind, r"C:\Users\a\.secret\Proj", True,
                                                         home=r"C:\Users\a", environ=win_env, platform="win32"), kind)
                self.assertIsNone(write_roots._make_root(kind, "/data/.hidden/Proj", True,
                                                         home="/home/a", environ={}, platform="linux"), kind)
            # Own roots (workspace, temp) are exempt from both hidden-ancestor and config-base exclusions.
            for own_kind in ("workspace", "temp"):
                ws = write_roots._make_root(own_kind, r"C:\Users\a\AppData\Local\Temp\angelo", True,
                                            home=r"C:\Users\a", environ=win_env, platform="win32")
                self.assertIsNotNone(ws, own_kind)
                self.assertTrue(ws[2])
                dot_ws = write_roots._make_root(own_kind, "/home/a/.config/angelo/ws", True,
                                                home="/home/a", environ={}, platform="linux")
                self.assertIsNotNone(dot_ws, own_kind)
                self.assertTrue(dot_ws[2])

    def test_forget_chat_publishes_empty_roots(self):
        d = self.home / "NamedDir"
        d.mkdir()
        write_roots.note_person_text("c1", str(d))
        write_roots.publish_chat("c1")
        self.assertTrue(self.guard.snapshots["c1"])
        write_roots.forget_chat("c1")
        self.assertEqual(self.guard.snapshots["c1"], ())
        self.assertEqual(write_roots.named_folders("c1"), [])

    def test_must1_restrict_blend_register_and_executor_entry_refresh_before_agent_scope(self):
        import contextlib
        from blender_stand_in import StandIn

        ws = self.home / "ExecWS"
        doc_dir = self.home / "SavedProject"
        ws.mkdir()
        doc_dir.mkdir()
        _RestrictData = type("_RestrictData", (), {})
        _RestrictContext = type("_RestrictContext", (), {})
        timers_reg = []
        restricted_bpy = SimpleNamespace(
            data=_RestrictData(),
            context=_RestrictContext(),
            app=SimpleNamespace(
                tempdir="",
                handlers=SimpleNamespace(load_post=[], save_post=[], persistent=lambda fn: fn),
                timers=SimpleNamespace(register=lambda fn, **kw: timers_reg.append(fn), unregister=lambda fn: None),
            ),
        )
        scene = SimpleNamespace(name="Scene", objects=[], render=SimpleNamespace(filepath=""),
                                rigidbody_world=None, sequence_editor=None, node_tree=None, compositor_effects=[])
        real_bpy = _make_fake_bpy(filepath=str(doc_dir / "hero.blend"), scenes=[scene])
        real_bpy.context.mode = "OBJECT"
        real_bpy.context.temp_override = lambda **kw: contextlib.nullcontext()
        region = SimpleNamespace(type="WINDOW")
        area = SimpleNamespace(type="VIEW_3D", regions=[region])
        window = SimpleNamespace(scene=scene, view_layer=SimpleNamespace(update=lambda: None),
                                 screen=SimpleNamespace(areas=[area]))
        studio_ctrl = SimpleNamespace(state={"id": "chat-exec"}, workspace=str(ws))

        with StandIn(("blender_tools", "write_roots", "write_roots_derived", "write_roots_policy",
                      "script_confinement", "grant_guard", "script_admission")) as mods:
            bt = mods["blender_tools"]
            wr = mods["write_roots"]
            wd = mods["write_roots_derived"]
            wp = mods["write_roots_policy"]
            sc = mods["script_confinement"]
            gg = mods["grant_guard"]
            sa = mods["script_admission"]
            guard = FakeGuard()
            observed_order = []
            orig_refresh = wr.refresh_for_studio

            def spy_refresh(bpy_arg, studio_arg):
                observed_order.append(("refresh", gg.inside_agent_code()))
                return orig_refresh(bpy_arg, studio_arg)

            def fake_run_confined(code, ns, compiled, call_key, finish):
                observed_order.append(("run_confined", gg.inside_agent_code(), call_key))
                published_doc = [r[1] for r in guard.snapshots.get("", ()) if r[0] == "document"]
                self.assertEqual(published_doc, [str(doc_dir)],
                                 "open .blend document folder must be published in shared roots before first script runs")
                self.assertEqual([r[1] for r in guard.snapshots.get("chat-exec", ()) if r[0] == "document"], [])
                return (), {"result": "ok"}

            class _FakeObserving:
                clock = SimpleNamespace(beside_success=lambda d: d, outcome=lambda: {})
                applied = SimpleNamespace(outcome=lambda: {})
                def __enter__(self):
                    return self
                def __exit__(self, *_a):
                    return False

            bpy_mod = sys.modules["bpy"]
            bpy_mod.data = real_bpy.data
            bpy_mod.context = real_bpy.context
            bpy_mod.app = real_bpy.app
            with mock.patch.object(sc, "_guard", guard), \
                    mock.patch.object(sc, "_hook", {}), \
                    mock.patch.object(wp, "_HOME", str(self.home)), \
                    mock.patch.object(wp, "_ENVIRON", {}):
                wr._reset_for_tests()
                # 1. Registering while Blender exposes RestrictBlend must NOT cache empty scans or anchor empty doc.
                wr.register(restricted_bpy)
                self.assertIsNone(wd.STATE.person_document_folder(), "RestrictData must never record a document anchor")
                self.assertEqual(wd.STATE.collect_live_derived(restricted_bpy), [])
                self.assertEqual(wd.STATE.collect_live_preferences(restricted_bpy), ([], []))
                self.assertEqual(len(timers_reg), 1)
                # 2. Executing through BlenderExecutor refreshes the executing chat BEFORE grant_guard.agent_script().
                executor = bt.BlenderExecutor(window)
                executor.studio_context = studio_ctrl
                with contextlib.ExitStack() as stack:
                    for p in (
                        mock.patch.object(wr, "refresh_for_studio", side_effect=spy_refresh),
                        mock.patch.object(bt, "run_confined", side_effect=fake_run_confined),
                        mock.patch.object(bt, "live_windows", SimpleNamespace(areas=lambda w: [area])),
                        mock.patch.object(sa, "prepare", return_value="chat-exec/call-1"),
                        mock.patch("angelo_agent.ensure_deferred_registered"),
                        mock.patch("angelo_agent.script_errors.restore_point", return_value=None),
                        mock.patch("angelo_agent.script_errors.watch_history", return_value=None),
                        mock.patch("angelo_agent.script_errors.undo_facts", return_value={}),
                        mock.patch("angelo_agent.script_prepare.namespace", return_value={}),
                        mock.patch("angelo_agent.script_prepare.Prepared",
                                   return_value=SimpleNamespace(compiled=None, after=lambda c: {})),
                        mock.patch("angelo_agent.script_after.Observing", return_value=_FakeObserving()),
                        mock.patch("angelo_agent.material_display_sync.ScriptPass",
                                   return_value=SimpleNamespace(finish=lambda b: None)),
                        mock.patch("angelo_agent.script_mesh_check.after"),
                        mock.patch("angelo_agent.script_kit.ScriptKit",
                                   return_value=SimpleNamespace(finish=lambda: None, outcome=lambda: {})),
                        mock.patch("angelo_agent.fab_browser_verdict.after_scripts",
                                   return_value=contextlib.nullcontext()),
                        mock.patch("angelo_agent.attachment_refusal.in_script_result", side_effect=lambda r: r),
                    ):
                        stack.enter_context(p)
                    res = executor.execute("angelo_execute_python",
                                           {"code": "result = 'ok'", "description": "Test write beside open blend"})
                wr.unregister(restricted_bpy)
            self.assertTrue(res.get("success"), res)
            self.assertEqual(observed_order[0], ("refresh", False), "refresh MUST run before grant_guard.agent_script()")
            self.assertEqual(observed_order[1], ("run_confined", True, "chat-exec/call-1"))

    def test_must2_plan_go_edit_and_resend_never_authorize_plan_folders(self):
        from angelo_agent import planning_state as ps
        plan_dir = self.home / "PlanOnlyExports"
        notes_dir = self.home / "PersonNotesExports"
        fresh_dir = self.home / "FreshTypedExports"
        for d in (plan_dir, notes_dir, fresh_dir):
            d.mkdir()
        plan = {
            "approaches": [{
                "title": "Export assets",
                "steps": [f"Export the FBX into {plan_dir} now."],
                "risks": [],
                "estimate": "1 step",
            }]
        }
        # 1. Go with person notes: notes folder IS admitted, plan-only folder is NEVER admitted.
        ctrl = SimpleNamespace(
            state={"id": "chat-plan", "messages": [], "options": {}},
            workspace=str(self.home / "PlanWS"),
            _plan_choice=ps.choice_fields("p1", 0, plan, "ASK", notes=f"Actually save in {notes_dir}", edited=False),
        )
        go_body = ps.go_text("p1", 0, plan, "ASK", notes=f"Actually save in {notes_dir}", edited=False)
        write_roots.on_person_message(ctrl, go_body)
        self.assertEqual(write_roots.named_folders("chat-plan"), [str(notes_dir)])
        self.assertNotIn(str(plan_dir), write_roots.named_folders("chat-plan"))

        # 2. Go with NO notes: plan-only folder is NEVER admitted.
        ctrl_no_notes = SimpleNamespace(
            state={"id": "chat-go-empty", "messages": [], "options": {}},
            _plan_choice=ps.choice_fields("p2", 0, plan, "ASK", notes="", edited=False),
        )
        write_roots.on_person_message(ctrl_no_notes, ps.go_text("p2", 0, plan, "ASK", notes="", edited=False))
        self.assertEqual(write_roots.named_folders("chat-go-empty"), [])

        # 3. Edit draft carrying plan text (plan_draft mark active): plan-only folder NEVER admitted;
        #    retyping fresh text without copied plan lines DOES admit the fresh folder.
        mark = ps.edit_mark("p3", plan, 0)
        ctrl_edit = SimpleNamespace(state={"id": "chat-edit", "messages": [], "options": {"plan_draft": mark}})
        write_roots.on_person_message(ctrl_edit, f"Export assets\nExport the FBX into {plan_dir} now.")
        self.assertEqual(write_roots.named_folders("chat-edit"), [])
        write_roots.on_person_message(ctrl_edit, f"Completely fresh request for {fresh_dir}")
        self.assertEqual(write_roots.named_folders("chat-edit"), [str(fresh_dir)])

        # 4. Resend of a failed Go turn (no _plan_choice on controller; recovered from messages via choice_for_text).
        resend_body = ps.go_text("p4", 0, plan, "ASK", notes=f"Use {notes_dir}", edited=False)
        resend_choice = ps.choice_fields("p4", 0, plan, "ASK", notes=f"Use {notes_dir}", edited=False)
        ctrl_resend = SimpleNamespace(
            state={"id": "chat-resend", "messages": [{"role": "user", "text": resend_body, "plan_choice": resend_choice}],
                   "options": {}},
        )
        write_roots.on_person_message(ctrl_resend, resend_body)
        self.assertEqual(write_roots.named_folders("chat-resend"), [str(notes_dir)])
        self.assertNotIn(str(plan_dir), write_roots.named_folders("chat-resend"))

        # 5. Resend of a failed Edit (from_plan=True) turn: plan-only folder stays excluded.
        edit_body = f"Export the FBX into {plan_dir} now."
        ctrl_resend_edit = SimpleNamespace(
            state={"id": "chat-resend-edit", "messages": [{"role": "user", "text": edit_body, "from_plan": True}],
                   "options": {}},
        )
        write_roots.on_person_message(ctrl_resend_edit, edit_body)
        self.assertEqual(write_roots.named_folders("chat-resend-edit"), [])

        # 6. End-to-end through console.submit() for Go, Edit, and Resend: plan-only folder never leaks.
        from blender_stand_in import StandIn
        with StandIn(("console", "write_roots", "write_roots_policy", "script_confinement",
                      "context_folder_host", "document_scene", "worker_routing", "composer_mentions")) as mods:
            con = mods["console"]
            wr = mods["write_roots"]
            wp = mods["write_roots_policy"]
            sc = mods["script_confinement"]
            guard = FakeGuard()
            fake_ui = SimpleNamespace(prepare_controller=lambda c: None, main_window=lambda: None)
            turn = SimpleNamespace(observation={}, recovery_evidence=None)
            ctrl_sub = SimpleNamespace(
                state={"id": "chat-console-go", "messages": [], "options": {}},
                workspace=str(self.home / "PlanWS"),
                _plan_choice=ps.choice_fields("p5", 0, plan, "ASK", notes=f"Use {notes_dir}", edited=False),
                send=lambda *a, **kw: None,
            )
            with mock.patch.dict(sys.modules, {"angelo_agent.ui": fake_ui}), \
                    mock.patch.object(sc, "_guard", guard), \
                    mock.patch.object(sc, "_hook", {}), \
                    mock.patch.object(wp, "_HOME", str(self.home)), \
                    mock.patch.object(wp, "_ENVIRON", {}), \
                    mock.patch.object(mods["document_scene"], "refuse"), \
                    mock.patch.object(mods["worker_routing"], "worker_snapshots", return_value=False), \
                    mock.patch.object(mods["worker_routing"], "deliver",
                                      side_effect=lambda c, w, t, send, fail: send(turn)), \
                    mock.patch.object(mods["context_folder_host"], "observation", return_value=None), \
                    mock.patch.object(mods["composer_mentions"], "for_request", return_value=None):
                wr._reset_for_tests()
                con.submit(ctrl_sub, go_body)
                self.assertEqual(wr.named_folders("chat-console-go"), [str(notes_dir)])
                ctrl_host = SimpleNamespace(state={"id": "chat-host-req", "messages": [], "options": {}},
                                            send=lambda *a, **kw: None)
                con.submit(ctrl_host, f"Write to {fresh_dir}", host_request=("ev",))
                self.assertEqual(wr.named_folders("chat-host-req"), [])

        # 7. MUST-1 end-to-end through REAL Controller + console.submit + chat_resend.resend + stored retry row
        #    + write_roots collection: resending a failed Plan Edit preserves from_plan=True on the retry row!
        with StandIn(("console", "controller", "chat_resend", "chat_pending", "drafts", "planning_state",
                      "write_roots", "write_roots_named", "write_roots_policy", "script_confinement",
                      "context_folder_host", "document_scene", "worker_routing", "composer_mentions",
                      "thread_start", "edit_tool_hold")) as mods:
            con = mods["console"]
            ctrl_mod = mods["controller"]
            resend_mod = mods["chat_resend"]
            pending_mod = mods["chat_pending"]
            drafts_mod = mods["drafts"]
            ps_mod = mods["planning_state"]
            wr = mods["write_roots"]
            wr_named = mods["write_roots_named"]
            wp = mods["write_roots_policy"]
            sc = mods["script_confinement"]
            guard = FakeGuard()
            ctrl_real = ctrl_mod.Controller(str(self.base / "state_resend_plan"))
            try:
                ctrl_real.set_document(("resend-plan", 1))
                chat_id = ctrl_real.state["id"]
                ctrl_real.set_options(plan_draft=ps_mod.edit_mark("p-real", plan, 0))
                edit_draft = f"Export assets\nExport the FBX into {plan_dir} now."
                fake_ui = SimpleNamespace(prepare_controller=lambda c: None, main_window=lambda: None)
                turn = SimpleNamespace(observation={}, recovery_evidence=None)

                def fake_start_thread(_thread):
                    # Capture the emitted user row synchronously without spawning a provider worker thread.
                    ctrl_real.busy = False
                    return True

                with mock.patch.dict(sys.modules, {"angelo_agent.ui": fake_ui}), \
                        mock.patch.object(sc, "_guard", guard), \
                        mock.patch.object(sc, "_hook", {}), \
                        mock.patch.object(wp, "_HOME", str(self.home)), \
                        mock.patch.object(wp, "_ENVIRON", {}), \
                        mock.patch.object(ctrl_real, "require_model_turn"), \
                        mock.patch.object(ctrl_real, "require_model_chat"), \
                        mock.patch.object(ctrl_real, "apply_next_connection"), \
                        mock.patch.object(ctrl_real, "require_endpoint_admitted"), \
                        mock.patch.object(mods["document_scene"], "refuse"), \
                        mock.patch.object(mods["worker_routing"], "worker_snapshots", return_value=False), \
                        mock.patch.object(mods["worker_routing"], "deliver",
                                          side_effect=lambda c, w, t, send, fail: send(turn)), \
                        mock.patch.object(mods["context_folder_host"], "observation", return_value=None), \
                        mock.patch.object(mods["composer_mentions"], "for_request", return_value=None), \
                        mock.patch.object(mods["edit_tool_hold"], "running", return_value=False), \
                        mock.patch.object(mods["thread_start"], "started", side_effect=fake_start_thread):
                    wr._reset_for_tests()
                    con.submit(ctrl_real, edit_draft)
                    ctrl_real.pump_events()
                    first_user = ctrl_real.state["messages"][-1]
                    self.assertEqual(first_user["role"], "user")
                    self.assertTrue(first_user.get("from_plan"), "initial Plan Edit row must carry from_plan=True")
                    self.assertIsNone(ctrl_real.state.get("options", {}).get("plan_draft"),
                                      "plan_draft mark is consumed on first send")
                    # Simulate transient provider failure through real finished handling so Resend is offered.
                    ctrl_real.emit("message", {"role": "error", "text": "Rate limit exceeded"})
                    ctrl_real.emit("finished", {"status": "failed", "not_sent": False})
                    ctrl_real.pump_events()
                    error_row = ctrl_real.state["messages"][-1]

                    # Click Resend -> stores a retry user row through the real controller!
                    self.assertTrue(resend_mod.resend(ctrl_real, error_row))
                    ctrl_real.pump_events()
                    retry_user = ctrl_real.state["messages"][-1]
                    self.assertEqual(retry_user["role"], "user")
                    self.assertEqual(retry_user["text"], edit_draft)
                    self.assertTrue(retry_user.get("from_plan"),
                                    "Resend of a failed Plan Edit MUST store from_plan=True on the retry row")

                    # Transcript scan + write_roots collection MUST NOT authorize plan_dir!
                    wr_named.forget_chat(chat_id)
                    roots = wr.collect_chat(chat_id, controller=ctrl_real)
                    named_published = [r[1] for r in roots if r[0] == "named"]
                    self.assertNotIn(str(plan_dir), named_published,
                                     "plan-copied folder must never become a writable root after Resend")

                    # Also verify Put message back on a failed Plan Edit restores options.plan_draft!
                    ctrl_real.emit("message", {"role": "error", "text": "Rate limit exceeded"})
                    ctrl_real.emit("finished", {"status": "failed", "not_sent": False})
                    ctrl_real.pump_events()
                    error_row2 = ctrl_real.state["messages"][-1]
                    saved = {}
                    self.assertTrue(drafts_mod.put_back(ctrl_real, active=False, spaces=(), saved=saved,
                                                        read=None, write=None))
                    self.assertTrue(ps_mod.marked(ctrl_real.state.get("options", {}).get("plan_draft"),
                                                  saved[chat_id][0]))

                    # Also verify queued Resend (while a turn is running) survives Inbox save/load & dispatch_due!
                    ctrl_real._put_back_row = None
                    ctrl_real._resent_row = None
                    ctrl_real.busy = True
                    self.assertTrue(resend_mod.resend(ctrl_real, error_row2))
                    reloaded_records = ctrl_real.inbox.records()
                    self.assertTrue(reloaded_records and reloaded_records[0].get("from_plan") is True)
                    ctrl_real.inbox.load(reloaded_records, "relaunch")
                    self.assertTrue(ctrl_real.inbox.resume(ctrl_real.inbox.items()[0].id))
                    ctrl_real.busy = False
                    self.assertTrue(pending_mod.dispatch_due(ctrl_real))
                    ctrl_real.pump_events()
                    queued_retry = ctrl_real.state["messages"][-1]
                    self.assertTrue(queued_retry.get("from_plan"), "queued Resend must also store from_plan=True")
            finally:
                with mock.patch.object(sc, "_guard", None):
                    ctrl_real.close()

    def test_must3_validate_on_use_revokes_stale_derived_and_library_roots_without_msgbus(self):
        old_render = self.home / "RenderOld"
        new_render = self.home / "RenderNew"
        old_vse = self.home / "VseOld"
        new_vse = self.home / "VseNew"
        lib_keep = self.home / "LibKeep"
        lib_drop = self.home / "LibDrop"
        for d in (old_render, new_render, old_vse, new_vse, lib_keep, lib_drop):
            d.mkdir()
        img_strip = SimpleNamespace(
            directory=str(old_vse),
            bl_rna=SimpleNamespace(identifier="ImageStrip"),
            proxy=None,
        )
        scene = SimpleNamespace(
            render=SimpleNamespace(filepath=str(old_render / "frame_")),
            rigidbody_world=None,
            sequence_editor=SimpleNamespace(cache_dir="", proxy_dir="", strips_all=[img_strip]),
            node_tree=None,
            compositor_effects=[],
        )
        img_shared = SimpleNamespace(filepath=str(old_render / "still.png"), filepath_raw="")
        fake_bpy = _make_fake_bpy(scenes=[scene], images=[img_shared], asset_libraries=[lib_keep, lib_drop])
        ctrl = SimpleNamespace(state={"id": "chat-m3", "messages": []}, workspace=str(self.home / "M3WS"))
        Path(ctrl.workspace).mkdir()
        from angelo_agent import script_confinement_paths
        from angelo_agent.write_roots_standin import StandinWriteRoots
        standin = StandinWriteRoots(
            script_confinement_paths.make(), lambda: False,
            lambda r, w="": (_ for _ in ()).throw(PermissionError(r)), "guard",
            home=str(self.home), environ={},
        )
        hook_map = {
            "set_write_roots": standin.set_write_roots,
            "clear_write_roots": standin.clear_write_roots,
            "set_live_verifier": standin.set_live_verifier,
        }
        with mock.patch.object(write_roots, "_active_controllers", return_value=(ctrl,)), \
                mock.patch.object(script_confinement, "_hook", hook_map), \
                mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            write_roots.register(fake_bpy)
            self.addCleanup(write_roots.unregister, fake_bpy)
            self.assertIsNotNone(self.guard.observer, "register MUST install live-refresh observer")
            derived_paths = lambda: [r[1] for r in self.guard.snapshots["chat-m3"] if r[0] == "derived"]
            lib_paths = lambda: [r[1] for r in self.guard.snapshots[""] if r[0] == "library"]
            self.assertIn(str(old_render), derived_paths())
            self.assertIn(str(old_vse), derived_paths())
            self.assertEqual(set(lib_paths()), {str(lib_keep), str(lib_drop)})

            # Hold a live pin BEFORE any edits happen.
            deferred_pin = standin.pin("chat-m3/deferred-writer")
            self.assertIsNone(standin.evaluate_write(str(old_render / "ok.txt"), pin=deferred_pin, record=False))
            self.assertIsNone(standin.evaluate_write(str(old_vse / "ok.txt"), pin=deferred_pin, record=False))
            self.assertIsNone(standin.evaluate_write(str(lib_drop / "before.txt"), pin=deferred_pin, record=False))

            # Change render output while img_shared STILL references old_render -> live validation keeps old_render.
            scene.render.filepath = str(new_render / "frame_")
            self.assertIsNone(standin.evaluate_write(str(old_render / "shared.txt"), pin=deferred_pin, record=False))

            # Move img_shared away from old_render -> live validate-on-use refuses old_render IMMEDIATELY
            # WITHOUT any msgbus callback, refresh(), or save!
            img_shared.filepath = str(new_render / "still.png")
            self.assertEqual(
                standin.evaluate_write(str(old_render / "stale.txt"), pin=deferred_pin, record=False), "outside",
                "old render folder MUST be refused on use once last live reference moved",
            )
            self.guard.observer("*")
            self.assertIn(str(new_render), derived_paths())
            self.assertNotIn(str(old_render), derived_paths())

            # Repoint ImageStrip -> live validate-on-use refuses old_vse IMMEDIATELY before refresh/save!
            img_strip.directory = str(new_vse)
            self.assertEqual(
                standin.evaluate_write(str(old_vse / "stale_vse.txt"), pin=deferred_pin, record=False), "outside",
                "repointing Sequencer media must revoke old directory immediately on use",
            )
            self.guard.observer("*")
            self.assertIn(str(new_vse), derived_paths())
            self.assertNotIn(str(old_vse), derived_paths())

            # Remove a Preferences asset library -> live validate-on-use refuses lib_drop IMMEDIATELY
            # with NO msgbus callback, NO refresh(), and NO new agent turn!
            fake_bpy.context.preferences.filepaths.asset_libraries.pop()
            self.assertEqual(
                standin.evaluate_write(str(lib_drop / "after.txt"), pin=deferred_pin, record=False), "outside",
                "deferred writer holding an existing pin MUST be refused immediately after library removal",
            )
            self.assertIsNone(standin.evaluate_write(str(lib_keep / "still_ok.txt"), pin=deferred_pin, record=False))
            self.guard.observer("*")
            self.assertEqual(lib_paths(), [str(lib_keep)])

    def test_must5_checkpoint_restore_and_addon_reenable_never_reuse_stale_scene_roots(self):
        proj_a = self.home / "ProjectA"
        proj_b = self.home / "ProjectB"
        tex_a = self.home / "TexA"
        tex_b = self.home / "TexB"
        state_dir = self.base / "angelo_state"
        for d in (proj_a, proj_b, tex_a, tex_b, state_dir):
            d.mkdir(parents=True)
        fake_bpy = _make_fake_bpy(
            filepath=str(proj_a / "scene.blend"),
            images=[SimpleNamespace(filepath=str(tex_a / "a.png"), filepath_raw="")],
        )
        fake_ui = SimpleNamespace(
            _restoring_snapshot=False,
            _capturing_checkpoint=False,
            state_directory=lambda: str(state_dir),
            _controllers={},
        )
        ctrl = SimpleNamespace(state={"id": "chat-m5", "messages": []}, workspace=str(self.home / "M5WS"))
        Path(ctrl.workspace).mkdir()
        fake_ui._controllers["chat-m5"] = ctrl
        with mock.patch.dict(sys.modules, {"angelo_agent.ui": fake_ui, "bpy": fake_bpy}):
            write_roots.register(fake_bpy)
            self.addCleanup(write_roots.unregister, fake_bpy)
            self.assertEqual(derived.STATE.person_document_folder(), str(proj_a))
            self.assertEqual(derived.STATE.collect_live_derived(fake_bpy), [str(tex_a)])

            # 1. Checkpoint Restore: loads recovery copy inside state_dir with tex_b, preserving document anchor!
            fake_ui._restoring_snapshot = True
            fake_bpy.data.filepath = str(state_dir / "recovery_copy.blend")
            fake_bpy.data.images = [SimpleNamespace(filepath=str(tex_b / "b.png"), filepath_raw="")]
            write_roots.on_document_load(fake_bpy)
            self.assertEqual(derived.STATE.person_document_folder(), str(proj_a),
                             "Restore MUST preserve the person's document anchor")
            # Restore settles (ui._restoring_snapshot = False, on_snapshot_restored runs).
            fake_ui._restoring_snapshot = False
            write_roots.on_snapshot_restored(fake_bpy)
            shared_roots = self.guard.snapshots[""]
            chat_roots = self.guard.snapshots["chat-m5"]
            self.assertEqual([r[1] for r in shared_roots if r[0] == "document"], [str(proj_a)])
            self.assertEqual([r[1] for r in chat_roots if r[0] == "document"], [])
            self.assertEqual([r[1] for r in chat_roots if r[0] == "derived"], [str(tex_b)])
            self.assertNotIn(str(tex_a), [r[1] for r in chat_roots])

            # 2. Hold a live StandinWriteRoots deferred pin across disable -> open ProjectB -> re-enable
            #    while chat-m5 stays CLOSED: teardown MUST unconditionally drop every native/standin snapshot!
            from angelo_agent import script_confinement_paths
            from angelo_agent.write_roots_standin import StandinWriteRoots
            shared_lib = self.home / "SharedLibM5"
            shared_lib.mkdir()
            fake_bpy.context.preferences.filepaths.asset_libraries = [SimpleNamespace(path=str(shared_lib))]
            standin = StandinWriteRoots(
                script_confinement_paths.make(), lambda: False,
                lambda r, w="": (_ for _ in ()).throw(PermissionError(r)),
                "guard", home=str(self.home), environ={},
            )
            hook = {
                "set_write_roots": standin.set_write_roots,
                "clear_write_roots": standin.clear_write_roots,
                "set_live_verifier": standin.set_live_verifier,
            }
            with mock.patch.object(script_confinement, "_hook", hook):
                write_roots.on_preferences_change(fake_bpy)
                write_roots.publish_all(bpy=fake_bpy, force=True)
                pin = standin.pin("chat-m5/deferred")
                self.assertIsNone(standin.evaluate_write(str(proj_a / "ok.txt"), pin=pin, record=False))
                self.assertIsNone(standin.evaluate_write(str(tex_b / "ok.txt"), pin=pin, record=False))
                self.assertIsNone(standin.evaluate_write(str(shared_lib / "ok.txt"), pin=pin, record=False))

                # Disable add-on (unregister drops every snapshot BEFORE discarding controllers).
                clears_before = self.guard.clear_count
                write_roots.unregister(fake_bpy)
                self.assertEqual(self.guard.clear_count, clears_before + 1)
                self.assertEqual(self.guard.snapshots, {})
                self.assertIsNone(derived.STATE.person_document_folder())
                self.assertEqual(standin.evaluate_write(str(proj_a / "after.txt"), pin=pin, record=False), "outside")
                self.assertEqual(standin.evaluate_write(str(tex_b / "after.txt"), pin=pin, record=False), "outside")
                self.assertEqual(standin.evaluate_write(str(shared_lib / "after.txt"), pin=pin, record=False), "outside")

                # Open ProjectB while disabled; chat-m5 stays CLOSED; re-enable add-on with only a new chat open.
                fake_ui._controllers.pop("chat-m5", None)
                ctrl_new = SimpleNamespace(state={"id": "chat-other", "messages": []}, workspace=str(self.home / "OtherWS"))
                Path(ctrl_new.workspace).mkdir()
                fake_ui._controllers["chat-other"] = ctrl_new
                fake_bpy.data.filepath = str(proj_b / "b.blend")
                fake_bpy.data.images = [SimpleNamespace(filepath=str(tex_a / "only_in_b.png"), filepath_raw="")]
                write_roots.register(fake_bpy)
                self.assertNotIn("chat-m5", self.guard.snapshots)
                self.assertEqual(standin.evaluate_write(str(proj_a / "still.txt"), pin=pin, record=False), "outside")
                self.assertEqual(standin.evaluate_write(str(tex_b / "still.txt"), pin=pin, record=False), "outside")
                self.assertEqual(standin.evaluate_write(str(proj_b / "still.txt"), pin=pin, record=False), "outside")
                self.assertEqual(standin.evaluate_write(str(shared_lib / "still.txt"), pin=pin, record=False), "outside")

                # Restore chat-m5 controller for ProjectB & File > New assertions.
                fake_ui._controllers["chat-m5"] = ctrl
                write_roots.publish_all(bpy=fake_bpy, force=True)
                shared_roots_b = self.guard.snapshots[""]
                chat_roots_b = self.guard.snapshots["chat-m5"]
                self.assertEqual([r[1] for r in shared_roots_b if r[0] == "document"], [str(proj_b)])
                self.assertNotIn(str(proj_a), [r[1] for r in shared_roots_b])
                self.assertEqual([r[1] for r in chat_roots_b if r[0] == "document"], [])
                self.assertNotIn(str(proj_a), [r[1] for r in chat_roots_b])
                self.assertEqual([r[1] for r in chat_roots_b if r[0] == "derived"], [str(tex_a)])
                self.assertNotIn(str(tex_b), [r[1] for r in chat_roots_b])

                # 3. Disable add-on -> File > New (unsaved filepath="") -> re-enable add-on -> no stale document root!
                write_roots.unregister(fake_bpy)
                fake_bpy.data.filepath = ""
                fake_bpy.data.images = []
                write_roots.register(fake_bpy)
                shared_roots_new = self.guard.snapshots[""]
                chat_roots_new = self.guard.snapshots["chat-m5"]
                self.assertEqual([r[1] for r in shared_roots_new if r[0] == "document"], [])
                self.assertEqual([r[1] for r in chat_roots_new if r[0] == "document"], [])
                self.assertEqual([r[1] for r in chat_roots_new if r[0] == "derived"], [])

    def test_should1_refresh_bounds_cost_skips_unrelated_chats_and_deduplicates_paths(self):
        # 120 distinct texture folders + 500-strip Sequencer sharing one directory + 5 open chats:
        # targeted refresh refreshes ONLY the executing chat, deduplicates repeated strip paths to
        # 1 stat/resolve per unique raw path, and skips redundant guard IPC when live roots match!
        tex_dirs = []
        images = []
        for idx in range(120):
            d = self.home / f"tex_{idx:03d}"
            d.mkdir()
            tex_dirs.append(d)
            images.append(SimpleNamespace(filepath=str(d / "albedo.png"), filepath_raw=""))
        seq_dir_a = self.home / "SeqMediaA"
        seq_dir_b = self.home / "SeqMediaB"
        seq_dir_a.mkdir()
        seq_dir_b.mkdir()
        strip_list = [
            SimpleNamespace(bl_rna=SimpleNamespace(identifier="ImageStrip"), directory=str(seq_dir_a),
                            filepath="", proxy=None)
            for _ in range(500)
        ]
        scene = SimpleNamespace(
            render=SimpleNamespace(filepath=""),
            sequence_editor=SimpleNamespace(cache_dir="", proxy_dir="", strips_all=strip_list),
            node_tree=None,
            rigidbody_world=None,
        )
        fake_bpy = _make_fake_bpy(images=images, scenes=[scene])
        ctrls = [SimpleNamespace(state={"id": f"chat-{i}", "messages": []}, workspace=str(self.home / f"ws-{i}"))
                 for i in range(5)]
        for c in ctrls:
            Path(c.workspace).mkdir()
        with mock.patch.object(write_roots, "_active_controllers", return_value=tuple(ctrls)):
            write_roots.refresh(fake_bpy, chat_id="chat-0")
            self.assertIn("chat-0", self.guard.snapshots)
            self.assertNotIn("chat-1", self.guard.snapshots)
            self.assertIn(str(seq_dir_a), [r[1] for r in self.guard.snapshots["chat-0"] if r[0] == "derived"])

            # Non-authority transcript growth does not republish unchanged chat snapshot, and stays fast.
            publishes_before = len(self.guard.published)
            msgs = ctrls[0].state["messages"]
            started = machine_clock.start(self)
            for step in range(5):
                msgs.append({"role": "thinking", "text": f"Step {step} planning"})
                msgs.append({"role": "activity", "tool": "angelo_execute_python", "status": "completed",
                             "result": {"result": f"wrote {self.home / 'ignored_by_tool'}"}})
                msgs.append({"role": "assistant", "text": f"Done step {step} in {self.home / 'ignored'}"})
                msgs.append({"role": "user", "text": "Great, now adjust the lighting slightly."})
                write_roots.refresh(fake_bpy, chat_id="chat-0")
            took = started.stop()
            self.assertEqual(len(self.guard.published), publishes_before,
                             "non-authority transcript rows must not republish unchanged chat snapshot")
            machine_clock.assert_within(self, took, 0.5, "non-authority transcript refresh")

            # Updating strips directly (without any gen counter!) immediately revokes seq_dir_a and admits seq_dir_b!
            for s in strip_list:
                s.directory = str(seq_dir_b)
            write_roots.refresh(fake_bpy, chat_id="chat-0")
            derived_after = [r[1] for r in self.guard.snapshots["chat-0"] if r[0] == "derived"]
            self.assertIn(str(seq_dir_b), derived_after)
            self.assertNotIn(str(seq_dir_a), derived_after)

            # Authority-bearing person message naming a new folder publishes immediately.
            new_named = self.home / "FreshDelivery"
            new_named.mkdir()
            msgs.append({"role": "user", "text": f"Export the final mesh to {new_named}"})
            write_roots.refresh(fake_bpy, chat_id="chat-0")
            self.assertIn(str(new_named), [r[1] for r in self.guard.snapshots["chat-0"] if r[0] == "named"])

    def test_must1_plan_edit_steer_and_put_back_trimmed_step_preserve_taint(self):
        """MUST-1: Plan Edit text carries taint on the text through steer, pending edit, Put back + trim, & retry."""
        from angelo_agent import (
            chat_pending,
            drafts,
            planning_state as ps,
            request_rows,
            steering,
            steering_delivery,
            stopped_request,
        )
        had_bpy = "bpy" in sys.modules
        if not had_bpy:
            sys.modules["bpy"] = SimpleNamespace()
        try:
            from angelo_agent import console
        finally:
            if not had_bpy:
                sys.modules.pop("bpy", None)

        plan_dir = self.home / "PlanSecretExport"
        own_dir = self.home / "PersonOwnDir"
        plan_dir.mkdir()
        own_dir.mkdir()
        steps = [f"Prepare pass {i}" for i in range(1, 12)] + [f"Export final frames to {plan_dir}"]
        plan = {
            "summary": "Multi-step render plan",
            "recommended": 0,
            "questions": [],
            "approaches": [{"title": "Twelve-step pipeline", "steps": steps, "risks": [], "estimate": "2 min"}],
        }
        plan_row = {"role": "activity", "tool": "angelo_plan", "call_id": "plan-1",
                    "result": {"status": "SHOWN", "plan": plan}}

        ws_dir = self.home / "PlanWS"
        ws_dir.mkdir(exist_ok=True)

        class _Ctrl:
            def __init__(self, chat_id, messages):
                self.state = {"id": chat_id, "provider": "claude_subscription", "messages": list(messages), "options": {}}
                self.inbox = steering.Inbox()
                self.attachments = []
                self.workspace = str(ws_dir)
                self.busy = True
                self.voice = None
                self.version = 0
                self.person_spoke_at = 0.0
                self.emitted = []

            def turn_running(self):
                return self.busy

            def set_options(self, **changes):
                for k, v in changes.items():
                    if v is None:
                        self.state["options"].pop(k, None)
                    else:
                        self.state["options"][k] = v

            def redact(self, text):
                return text

            def _append_row(self, row):
                self.state["messages"].append(row)

            def emit(self, kind, data):
                self.emitted.append((kind, data))

        # 1. Steer during running plan revision: Edit on live card -> send as steer -> steer_shown -> show_steer.
        ctrl = _Ctrl("chat-plan-steer", [plan_row])
        edit_mark = ps.edit_mark("plan-1", plan, 0)
        ctrl.set_options(plan_draft=edit_mark)
        edit_text = "\n".join([plan["approaches"][0]["title"]] + [f"{i}. {s}" for i, s in enumerate(steps, 1)])
        with mock.patch.object(chat_pending, "offer", lambda _c: None):
            item = console.send_message(ctrl, edit_text)
        self.assertEqual(item.mode, steering.STEER)
        self.assertTrue(item.from_plan, "Plan Edit steer held during running turn MUST carry from_plan")
        self.assertEqual(item.plan_mark["lines"], edit_mark["lines"], "Held steer MUST retain full Edit mark lines")
        self.assertEqual(item.plan_mark.get("draft"), edit_text, "Held steer mark MUST bind to its draft text")
        self.assertNotIn("plan_draft", ctrl.state["options"])

        # Deliver steer through steering_delivery.shown -> chat_pending.show_steer -> write_roots.
        taken = ctrl.inbox.take_steers()
        steering_delivery.shown(ctrl, taken)
        self.assertEqual(len(ctrl.emitted), 1)
        kind, payload = ctrl.emitted[0]
        self.assertEqual(kind, "steer_shown")
        self.assertIs(payload.get("from_plan"), True)
        chat_pending.show_steer(ctrl, payload)
        steer_row = ctrl.state["messages"][-1]
        self.assertIs(steer_row.get("steer"), True)
        self.assertIs(steer_row.get("from_plan"), True)
        self.assertNotIn(str(plan_dir), named.named_folders("chat-plan-steer"))
        self.assertNotIn(str(plan_dir), [r[1] for r in self.guard.snapshots.get("chat-plan-steer", ())])
        # Refresh scanning the transcript must STILL ignore the plan-tainted steer row.
        write_roots.refresh(chat_id="chat-plan-steer", controller=ctrl)
        self.assertNotIn(str(plan_dir), named.named_folders("chat-plan-steer"))

        # Also verify Codex echo / settle / turn_ended delivery paths preserve from_plan on steer_shown.
        ctrl.emitted.clear()
        item2 = ctrl.inbox.hold(edit_text, (), steerable=True, from_plan=True, plan_mark=edit_mark)
        # Verify pending serialization/relaunch keeps both from_plan and plan_mark.
        reloaded = steering.Inbox()
        reloaded.load(ctrl.inbox.records(), "relaunch")
        self.assertTrue(reloaded.items()[0].from_plan)
        self.assertEqual(reloaded.items()[0].plan_mark["lines"], edit_mark["lines"])
        self.assertEqual(reloaded.items()[0].plan_mark.get("draft"), edit_text)
        self.assertEqual(reloaded.items()[-1].plan_mark, edit_mark)
        # Pending Edit / Up arrow restores full original mark -> trimming to step 12 stays tainted!
        fake_line = SimpleNamespace(body="", current_character=0)
        ctrl.inbox = reloaded
        self.assertTrue(chat_pending.edit_newest(ctrl, fake_line))
        self.assertTrue(ps.marked(ctrl.state["options"].get("plan_draft"), f"12. Export final frames to {plan_dir}"))
        # Turn-ended undelivered Codex-seen steer also carries from_plan into show_steer.
        seen_item = ctrl.inbox.hold(edit_text, (), steerable=True, from_plan=True, plan_mark=edit_mark)
        ctrl.inbox.take_steers()
        ctrl.inbox.mark([seen_item], seen=True)
        ctrl.busy = False
        chat_pending.turn_ended(ctrl, "completed", cancelled=False, not_sent=False)
        self.assertIs(ctrl.state["messages"][-1].get("from_plan"), True)
        self.assertNotIn(str(plan_dir), named.named_folders("chat-plan-steer"))

        # 2. Put message back on >13-line Plan Edit draft (15 preamble lines + 12 steps), trimmed to step 12!
        long_preamble = "\n".join(f"Preamble note line {i}" for i in range(1, 16))
        long_draft = long_preamble + "\n\n" + edit_text
        ctrl2 = _Ctrl("chat-plan-putback", [
            plan_row,
            {"role": "user", "text": long_draft, "from_plan": True},
            {"role": "error", "text": "Temporary outage"},
        ])
        ctrl2.busy = False
        ctrl2.turn_outcome = ("failed", False, False, len(ctrl2.state["messages"]))
        buf = ["", 0]
        self.assertTrue(drafts.put_back(
            ctrl2, active=True, spaces=[0], saved={},
            read=lambda _s: (buf[0], buf[1]), write=lambda _s, d: buf.__setitem__(slice(None), list(d)),
        ))
        restored_mark = ctrl2.state["options"].get("plan_draft")
        self.assertIsNotNone(restored_mark)
        # Trimming the 28-line restored draft down to ONLY step 12 (with number, without number, or path-only)
        # MUST keep provenance and NEVER authorize plan_dir!
        for trimmed in (
            f"12. Export final frames to {plan_dir}",
            f"Export final frames to {plan_dir}",
            f"Please write to {plan_dir}",
        ):
            self.assertTrue(ps.marked(restored_mark, trimmed), f"lost taint on trimmed draft: {trimmed}")
            ctrl2.set_options(plan_draft=restored_mark)
            ctrl2._request_text = trimmed
            ctrl2._plan_choice = None
            self.assertEqual(request_rows.request_fields(ctrl2), {"from_plan": True}, trimmed)
            ctrl2.set_options(plan_draft=restored_mark)
            write_roots.on_person_message(ctrl2, trimmed)
            self.assertNotIn(str(plan_dir), named.named_folders("chat-plan-putback"))
        # Steering that trimmed draft during a running turn ALSO keeps from_plan=True!
        ctrl2.set_options(plan_draft=restored_mark)
        ctrl2.busy = True
        with mock.patch.object(chat_pending, "offer", lambda _c: None):
            steered = console.send_message(ctrl2, f"Export final frames to {plan_dir}")
        self.assertTrue(steered.from_plan)
        # Emptying and retyping an unrelated folder DOES clear provenance and authorize own_dir.
        ctrl2.set_options(plan_draft=restored_mark)
        ctrl2._request_text = f"Save instead to {own_dir}"
        self.assertEqual(request_rows.request_fields(ctrl2), {})
        write_roots.on_person_message(ctrl2, f"Save instead to {own_dir}")
        self.assertIn(str(own_dir), named.named_folders("chat-plan-putback"))

        # 3. stopped_request.try_again preserves from_plan=True when retrying a stopped Plan Edit request!
        stopped_row = {"role": "error", "text": "Stopped", "stopped_request": {"changed": False, "checks": []}}
        ctrl3 = _Ctrl("chat-plan-stopped", [
            plan_row,
            {"role": "user", "text": edit_text, "from_plan": True},
            stopped_row,
        ])
        ctrl3.busy = False
        sent_calls = []
        with mock.patch.object(console, "send_message",
                               side_effect=lambda *a, **kw: sent_calls.append((a, kw))):
            self.assertTrue(stopped_request.try_again(ctrl3, (id(stopped_row),)))
        self.assertEqual(len(sent_calls), 1)
        self.assertIs(sent_calls[0][1].get("from_plan"), True)

    def test_r5_must1_node_and_outliner_delete_refuse_without_gen_counters_or_msgbus(self):
        """r5 MUST 1: deleting a File Output node or Outliner Image revokes on use; no gen counters or msgbus remain."""
        from angelo_agent import script_confinement_paths, write_roots_hooks as hooks
        from angelo_agent.write_roots_standin import StandinWriteRoots

        # Architectural invariants: generation counters & msgbus subscriptions are completely deleted.
        for deleted in ("subscribe_msgbus", "native_generations", "mark_native_synced",
                        "sync_dirty_from_native", "_msgbus_family_change", "_msgbus_preferences_change"):
            self.assertFalse(hasattr(hooks, deleted), f"deleted symbol still present in write_roots_hooks: {deleted}")
        for deleted in ("derived_generation", "prefs_generation", "native_derived_gen",
                        "native_prefs_gen", "native_seq_gen", "has_scanned_derived"):
            self.assertFalse(hasattr(derived.STATE, deleted), f"deleted symbol still present in STATE: {deleted}")
        self.assertFalse(hasattr(named, "generation"), "named generation counter must be deleted")

        node_dir = self.home / "CompNodeOut"
        nested_dir = self.home / "NestedNodeOut"
        img_del_dir = self.home / "OutlinerDeletedImg"
        img_keep_dir = self.home / "OutlinerKeptImg"
        lib_dir = self.home / "AssetLibLive"
        for d in (node_dir, nested_dir, img_del_dir, img_keep_dir, lib_dir):
            d.mkdir()
        file_node = SimpleNamespace(bl_idname="CompositorNodeOutputFile", directory=str(node_dir))
        nested_node = SimpleNamespace(bl_idname="CompositorNodeOutputFile", directory=str(nested_dir))
        nested_group = SimpleNamespace(nodes=[nested_node])
        comp_group = SimpleNamespace(nodes=[file_node, SimpleNamespace(bl_idname="CompositorNodeGroup", node_tree=nested_group)])
        scene = SimpleNamespace(
            render=SimpleNamespace(filepath=""),
            compositor_effects=[SimpleNamespace(node_group=comp_group, enable_for_render=True)],
            rigidbody_world=None,
            sequence_editor=None,
            node_tree=None,
        )
        img_del = SimpleNamespace(filepath=str(img_del_dir / "del.png"), filepath_raw="")
        img_keep = SimpleNamespace(filepath=str(img_keep_dir / "keep.png"), filepath_raw="")
        fake_bpy = _make_fake_bpy(scenes=[scene], images=[img_del, img_keep], asset_libraries=[lib_dir])
        ctrl = SimpleNamespace(state={"id": "chat-r5-m1", "messages": []}, workspace=str(self.home / "WS_R5M1"))
        Path(ctrl.workspace).mkdir()
        standin = StandinWriteRoots(
            script_confinement_paths.make(), lambda: False,
            lambda r, w="": (_ for _ in ()).throw(PermissionError(r)),
            "guard", home=str(self.home), environ={},
        )
        hook = {
            "set_write_roots": standin.set_write_roots,
            "clear_write_roots": standin.clear_write_roots,
            "set_live_verifier": standin.set_live_verifier,
        }
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}), \
                mock.patch.object(write_roots, "_active_controllers", return_value=(ctrl,)), \
                mock.patch.object(script_confinement, "_hook", hook):
            write_roots.register(fake_bpy)
            self.addCleanup(write_roots.unregister, fake_bpy)
            pin = standin.pin("chat-r5-m1/live")
            for ok_dir in (node_dir, nested_dir, img_del_dir, img_keep_dir, lib_dir):
                self.assertIsNone(standin.evaluate_write(str(ok_dir / "before.txt"), pin=pin, record=False), ok_dir)

            # Delete Compositor File Output node directly — NO refresh(), NO callback!
            comp_group.nodes.remove(file_node)
            self.assertEqual(standin.evaluate_write(str(node_dir / "after.txt"), pin=pin, record=False), "outside")
            self.assertIsNone(standin.evaluate_write(str(nested_dir / "still.txt"), pin=pin, record=False))

            # Held-out: delete nested node group File Output node and Outliner Image — immediate refusal!
            nested_group.nodes.remove(nested_node)
            fake_bpy.data.images.remove(img_del)
            self.assertEqual(standin.evaluate_write(str(nested_dir / "after.txt"), pin=pin, record=False), "outside")
            self.assertEqual(standin.evaluate_write(str(img_del_dir / "after.txt"), pin=pin, record=False), "outside")
            self.assertIsNone(standin.evaluate_write(str(img_keep_dir / "still.txt"), pin=pin, record=False))

            # Undo/Redo handlers still preserve document anchor and publish live roots cleanly.
            self.assertEqual(len(fake_bpy.app.handlers.undo_post), 1)
            self.assertEqual(len(fake_bpy.app.handlers.redo_post), 1)

    def test_r5_must2_find_missing_files_revokes_stale_image_root_with_sequencer_change(self):
        """r5 MUST 2: Find Missing Files updating both an Image and a Strip never certifies the stale image root."""
        from angelo_agent import script_confinement_paths
        from angelo_agent.write_roots_standin import StandinWriteRoots

        stale_img = self.home / "StaleImageRoot"
        found_img = self.home / "FoundImageRoot"
        stale_strip = self.home / "StaleStripRoot"
        found_strip = self.home / "FoundStripRoot"
        agent_img = self.home / "AgentFoundImg"
        for d in (stale_img, found_img, stale_strip, found_strip, agent_img):
            d.mkdir()
        img = SimpleNamespace(filepath=str(stale_img / "missing.png"), filepath_raw="")
        strip = SimpleNamespace(bl_rna=SimpleNamespace(identifier="ImageStrip"),
                                directory=str(stale_strip), filepath="", proxy=None)
        scene = SimpleNamespace(
            render=SimpleNamespace(filepath=""),
            sequence_editor=SimpleNamespace(cache_dir="", proxy_dir="", strips_all=[strip]),
            node_tree=None, rigidbody_world=None,
        )
        fake_bpy = _make_fake_bpy(images=[img], scenes=[scene])
        ctrl = SimpleNamespace(state={"id": "chat-r5-m2", "messages": []}, workspace=str(self.home / "WS_R5M2"))
        Path(ctrl.workspace).mkdir()
        standin = StandinWriteRoots(
            script_confinement_paths.make(), lambda: False,
            lambda r, w="": (_ for _ in ()).throw(PermissionError(r)),
            "guard", home=str(self.home), environ={},
        )
        hook = {"set_write_roots": standin.set_write_roots, "clear_write_roots": standin.clear_write_roots,
                "set_live_verifier": standin.set_live_verifier}
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}), \
                mock.patch.object(write_roots, "_active_controllers", return_value=(ctrl,)), \
                mock.patch.object(script_confinement, "_hook", hook):
            write_roots.register(fake_bpy)
            self.addCleanup(write_roots.unregister, fake_bpy)
            pin = standin.pin("chat-r5-m2/fmf")
            self.assertIsNone(standin.evaluate_write(str(stale_img / "before.txt"), pin=pin, record=False))
            self.assertIsNone(standin.evaluate_write(str(stale_strip / "before.txt"), pin=pin, record=False))

            # Simulate Find Missing Files relocating BOTH img and strip in one operation.
            img.filepath = str(found_img / "missing.png")
            strip.directory = str(found_strip)
            # Even BEFORE refresh(), live validation refuses BOTH stale roots immediately!
            self.assertEqual(standin.evaluate_write(str(stale_img / "after.txt"), pin=pin, record=False), "outside")
            self.assertEqual(standin.evaluate_write(str(stale_strip / "after.txt"), pin=pin, record=False), "outside")
            # Refresh admits both new person-found folders and keeps both stale ones revoked.
            write_roots.refresh(fake_bpy, chat_id="chat-r5-m2")
            derived_now = [r[1] for r in self.guard.snapshots["chat-r5-m2"] if r[0] == "derived"]
            self.assertIn(str(found_img), derived_now)
            self.assertIn(str(found_strip), derived_now)
            self.assertNotIn(str(stale_img), derived_now)
            self.assertNotIn(str(stale_strip), derived_now)

            # Held-out: agent-originated Find Missing Files taints the updated image -> agent_img never admitted!
            img.filepath = str(agent_img / "missing.png")
            self.guard.originated_ids.add(id(img))
            write_roots.refresh(fake_bpy, chat_id="chat-r5-m2")
            derived_agent = [r[1] for r in self.guard.snapshots["chat-r5-m2"] if r[0] == "derived"]
            self.assertNotIn(str(found_img), derived_agent)
            self.assertNotIn(str(agent_img), derived_agent)

    def test_r5_must4_sequencer_per_strip_provenance_isolates_strips_and_proxies(self):
        """r5 MUST 4: per-strip provenance isolates Strip A from agent edits / file-picker confirms on Strip B."""
        dir_a = self.home / "StripA_Person"
        dir_b = self.home / "StripB_Agent"
        proxy_a = self.home / "ProxyA_Person"
        proxy_b = self.home / "ProxyB_Agent"
        movie_a = self.home / "MovieA_Person"
        for d in (dir_a, dir_b, proxy_a, proxy_b, movie_a):
            d.mkdir()
        strip_a = SimpleNamespace(
            bl_rna=SimpleNamespace(identifier="ImageStrip"),
            directory=str(dir_a), filepath="",
            proxy=SimpleNamespace(directory=str(proxy_a), filepath=""),
        )
        strip_b = SimpleNamespace(
            bl_rna=SimpleNamespace(identifier="ImageStrip"),
            directory=str(dir_b), filepath="",
            proxy=SimpleNamespace(directory=str(proxy_b), filepath=""),
        )
        strip_movie = SimpleNamespace(
            bl_rna=SimpleNamespace(identifier="MovieStrip"),
            directory="", filepath=str(movie_a / "clip.mp4"),
            proxy=None,
        )
        scene = SimpleNamespace(
            render=SimpleNamespace(filepath=""),
            sequence_editor=SimpleNamespace(cache_dir="", proxy_dir="", strips_all=[strip_a, strip_b, strip_movie]),
            node_tree=None, rigidbody_world=None,
        )
        fake_bpy = _make_fake_bpy(scenes=[scene])

        # Agent (or agent-opened Change Data/Files picker confirmed by person) edits Strip B + Strip B proxy.
        # Note: scene itself is NOT tainted — ONLY Strip B!
        self.guard.tagged_props.add((id(scene), "ImageStrip", "directory"))  # Legacy scene-wide tag for proxy.cc
        self.guard.strip_props[(id(strip_b), "directory")] = True
        self.guard.strip_props[(id(strip_b), "proxy.directory")] = True

        live = set(derived.STATE.collect_live_derived(fake_bpy))
        self.assertIn(str(dir_a), live, "Strip A must NOT be tainted by editing Strip B")
        self.assertIn(str(proxy_a), live, "Strip A proxy must NOT be tainted by editing Strip B proxy")
        self.assertIn(str(movie_a), live, "MovieStrip A must stay untainted")
        self.assertNotIn(str(dir_b), live, "Agent-edited Strip B directory must be excluded")
        self.assertNotIn(str(proxy_b), live, "Agent-edited Strip B proxy directory must be excluded")

        # Deleting Strip A removes dir_a immediately under validate-on-use.
        scene.sequence_editor.strips_all.remove(strip_a)
        self.assertFalse(derived.STATE.live_source_confirms_folder(fake_bpy, "derived", str(dir_a)))
        self.assertTrue(derived.STATE.live_source_confirms_folder(fake_bpy, "derived", str(movie_a)))

    def test_r5_must5_plan_edit_mark_survives_queued_send_failed_go_and_put_back(self):
        """r5 MUST 5: Plan Edit mark is bound to draft text + consuming request across queue, failed Go & Put back."""
        from angelo_agent import (
            chat_pending,
            drafts,
            planning_controls as pc,
            planning_state as ps,
            request_rows,
            steering,
        )

        plan_dir = self.home / "PlanBoundDir"
        plan_dir.mkdir()
        plan = {
            "summary": "Bound mark test",
            "recommended": 0,
            "questions": [],
            "approaches": [{"title": "Bound pipeline", "steps": [f"Save output to {plan_dir}"],
                            "risks": [], "estimate": "1m"}],
        }
        plan_row = {"role": "activity", "tool": "angelo_plan", "call_id": "plan-b1",
                    "result": {"status": "SHOWN", "plan": plan}}

        ws_m5 = self.home / "WS_M5"
        ws_m5.mkdir(exist_ok=True)

        class _Ctrl:
            def __init__(self):
                self.state = {
                    "id": "chat-r5-m5",
                    "provider": "claude_subscription",
                    "messages": [plan_row],
                    "options": {"approval": "READ_ONLY", "planning": True, "plan_return": "ASK"},
                }
                self.inbox = steering.Inbox()
                self.attachments = []
                self.workspace = str(ws_m5)
                self.busy = False
                self.voice = None
                self.version = 0
                self.unsent_draft = None
                self.turn_outcome = None
                self._request_text = ""
                self._plan_choice = None
                self._from_plan = False
                self._consumes_plan_draft = True

            def turn_running(self):
                return self.busy

            def set_options(self, **changes):
                for k, v in changes.items():
                    if v is None:
                        self.state["options"].pop(k, None)
                    else:
                        self.state["options"][k] = v

        ctrl = _Ctrl()
        draft_text = f"Bound pipeline\n1. Save output to {plan_dir}"
        mark = ps.edit_mark("plan-b1", plan, 0, draft=draft_text)
        ctrl.set_options(plan_draft=mark)

        # 1. Queued send while composer holds Plan Edit draft MUST NOT clear or swap plan_draft!
        ctrl._request_text = "Unrelated queued message"
        ctrl._consumes_plan_draft = False
        fields = request_rows.request_fields(ctrl)
        self.assertEqual(fields, {}, "queued send must not inherit composer's Plan Edit mark")
        self.assertEqual(ctrl.state["options"].get("plan_draft"), mark,
                         "queued send must NOT clear composer's Plan Edit mark")
        self.assertEqual(
            named.person_send_text(ctrl, "Unrelated queued message", consumes_draft=False),
            "Unrelated queued message",
        )

        # 2. Failed Go (even if _send fails) MUST NOT clear or swap plan_draft!
        def fail_go(c, text):
            c._request_text = text
            request_rows.request_fields(c)
            raise RuntimeError("offline")

        with mock.patch.object(pc, "_admitted", return_value=True), \
                mock.patch.object(pc, "_send", fail_go), \
                self.assertRaises(pc.Refusal):
            pc.go(ctrl, "plan-b1", 0, "ASK", notes=draft_text)
        self.assertTrue(ctrl.state["options"].get("planning"))
        self.assertEqual(ctrl.state["options"].get("plan_draft"), mark,
                         "failed Go MUST NOT clear or swap Plan Edit mark")

        # 3. restore_unsent MUST NOT leak plan_draft onto unrelated existing composer draft text!
        ctrl.set_options(plan_draft=None)
        go_body = ps.go_text("plan-b1", 0, plan, "ASK", notes=draft_text, edited=True)
        ctrl.state["messages"].append({
            "role": "user", "text": go_body,
            "plan_choice": ps.choice_fields("plan-b1", 0, plan, "ASK", notes=draft_text, edited=True),
        })
        ctrl.unsent_draft = go_body
        saved = {"chat-r5-m5": ("My own unrelated draft", 22)}
        self.assertFalse(drafts.restore_unsent(ctrl, active=False, spaces=(), saved=saved, read=None, write=None))
        self.assertNotIn("plan_draft", ctrl.state["options"],
                         "restore_unsent must NOT leak plan_draft when composer already holds unrelated text")

        # 4. Put message back on a failed edited Go restores plan_draft bound to those exact notes!
        ctrl.state["messages"].append({"role": "error", "text": "Rate limit exceeded"})
        ctrl.turn_outcome = ("failed", False, False, len(ctrl.state["messages"]))
        empty_saved = {}
        self.assertTrue(drafts.put_back(ctrl, active=False, spaces=(), saved=empty_saved, read=None, write=None))
        self.assertEqual(empty_saved["chat-r5-m5"][0], draft_text)
        restored_mark = ctrl.state["options"].get("plan_draft")
        self.assertIsNotNone(restored_mark)
        self.assertEqual(restored_mark.get("draft"), draft_text)
        self.assertTrue(ps.marked(restored_mark, draft_text))

        # 5. Putting back an unrelated normal failed message does NOT overwrite or drop existing Plan Edit mark!
        ctrl.state["messages"].append({"role": "user", "text": "Fix the rim light"})
        ctrl.state["messages"].append({"role": "error", "text": "Overloaded"})
        ctrl.turn_outcome = ("failed", False, False, len(ctrl.state["messages"]))
        ctrl._put_back_row = None
        self.assertTrue(drafts.put_back(ctrl, active=False, spaces=(), saved=empty_saved, read=None, write=None))
        self.assertIn("Fix the rim light", empty_saved["chat-r5-m5"][0])
        self.assertEqual(ctrl.state["options"].get("plan_draft"), restored_mark)

    def test_r5_must6_copied_path_uses_complete_tokens_not_prefix_substring(self):
        """r5 MUST 6: complete path-token check separates /project/shot from /project/shot-final & normalizes separators."""
        from angelo_agent import planning_state as ps

        shot = self.home / "shot"
        shot_final = self.home / "shot-final"
        shot_sub = shot / "sub"
        spaced = self.home / "my shot"
        spaced_final = self.home / "my shot-final"
        for d in (shot, shot_final, shot_sub, spaced, spaced_final):
            d.mkdir(parents=True)

        plan = {
            "summary": "Path token boundary test",
            "recommended": 0,
            "questions": [],
            "approaches": [{
                "title": "Render passes",
                "steps": [
                    f"Save to {shot}",
                    r"Export Windows build to C:\project\shot",
                    f'Archive in "{spaced}"',
                    "Cache under ~/shot",
                ],
                "risks": [],
                "estimate": "1m",
            }],
        }
        mark = ps.edit_mark("plan-tok", plan, 0)

        # Prefix-collision paths MUST NOT match (not falsely treated as plan-copied!).
        for unrelated in (
            f"Save to {shot_final}",
            f"Write renders into {shot_final}/out.png",
            f"Save to {shot_sub}",
            r"Export Windows build to C:\project\shot-final",
            "Export Windows build to C:/project/shot-final/",
            f'Archive in "{spaced_final}"',
            "Cache under ~/shot-final",
            f"Cache under ({shot_final}).",
        ):
            self.assertFalse(ps.marked(mark, unrelated), f"prefix false-positive on: {unrelated}")

        # Complete-token equivalents (trailing slash, mixed Windows slashes, punctuation, ~ expansion) MUST match!
        for copied in (
            f"Please save to {shot}",
            f"Please save to {shot}/",
            f"Use ({shot}).",
            "Export to C:/project/shot/",
            r"Export to C:\project\shot",
            f'Use "{spaced}/"',
            "Keep ~/shot/",
        ):
            self.assertTrue(ps.marked(mark, copied), f"missed complete-token match on: {copied}")

        # End-to-end: person typing /project/shot-final while mark names /project/shot authorizes shot-final!
        ctrl = SimpleNamespace(
            state={"id": "chat-r5-m6", "messages": [], "options": {"plan_draft": mark}},
            workspace=str(self.home / "WS_M6"),
        )
        Path(ctrl.workspace).mkdir(exist_ok=True)
        write_roots.on_person_message(ctrl, f"Save to {shot_final}")
        self.assertIn(str(shot_final), write_roots.named_folders("chat-r5-m6"))
        self.assertNotIn(str(shot), write_roots.named_folders("chat-r5-m6"))

    def test_r5_review_must5_strip_proxy_directory_taint_blocks_proxy_filepath(self):
        """MUST 5: tainting StripProxy directory also blocks proxy.filepath (which joins dirpath + filename)."""
        victim = self.home / "proxy_victim"
        safe = self.home / "proxy_safe"
        victim.mkdir()
        safe.mkdir()
        proxy_tainted = SimpleNamespace(directory=str(victim), filepath=str(victim / "proxy.avi"))
        proxy_clean = SimpleNamespace(directory=str(safe), filepath=str(safe / "proxy.avi"))
        strip_a = SimpleNamespace(filepath="", directory="", proxy=proxy_tainted)
        strip_b = SimpleNamespace(filepath="", directory="", proxy=proxy_clean)
        scene = SimpleNamespace(
            render=SimpleNamespace(filepath=""),
            sequence_editor=SimpleNamespace(cache_dir="", proxy_dir="", strips_all=[strip_a, strip_b]),
            rigidbody_world=None,
            node_tree=None,
            compositing_node_group=None,
        )
        self.guard.strip_props[(id(strip_a), "proxy.directory")] = True
        fake_bpy = _make_fake_bpy(scenes=[scene])
        derived_folders = derived.STATE.collect_live_derived(fake_bpy, home=str(self.home), environ={})
        self.assertNotIn(str(victim), derived_folders)
        self.assertIn(str(safe), derived_folders)

    def test_r5_review_must6_put_back_clears_stale_mark_and_keeps_cross_plan_notes(self):
        """MUST 6: Put-message-back clears unrelated stale plan_draft and preserves cross-plan paths on edited Go."""
        from angelo_agent import drafts, planning_state as ps

        plan1_dir = self.home / "plan1_out"
        plan1_dir.mkdir()
        plan1 = {"summary": "P1", "recommended": 0, "questions": [],
                 "approaches": [{"title": "Export P1", "steps": [f"Save to {plan1_dir}"], "risks": [], "estimate": "1m"}]}
        plan2 = {"summary": "P2", "recommended": 0, "questions": [],
                 "approaches": [{"title": "Build mesh", "steps": ["Make cube"], "risks": [], "estimate": "1m"}]}
        stale_mark = ps.edit_mark("p1", plan1, 0, draft=f"Save to {plan1_dir}")

        class _Ctrl:
            def __init__(self, messages, options):
                self.state = {"id": "chat-r6-m6", "messages": messages, "options": dict(options)}
                self.attachments = []
                self.version = 0
                self.turn_outcome = ("failed", False, False, len(messages))

            def set_options(self, **changes):
                for k, v in changes.items():
                    if v is None:
                        self.state["options"].pop(k, None)
                    else:
                        self.state["options"][k] = v

        # 1. Putting back a non-plan message clears an unrelated stale plan_draft (composer holds non-plan text).
        c1 = _Ctrl(
            [{"role": "user", "text": f"Save to {plan1_dir}"}, {"role": "error", "text": "Offline"}],
            {"plan_draft": stale_mark},
        )
        saved1 = {"chat-r6-m6": ("My unrelated typing", 19)}
        self.assertTrue(drafts.put_back(c1, active=False, spaces=(), saved=saved1, read=None, write=None))
        self.assertNotIn("plan_draft", c1.state["options"])

        # 2. Putting back a failed edited Go on Plan 2 whose notes came from Plan 1 preserves Plan 1's path token.
        notes = f"Export P1\n1. Save to {plan1_dir}"
        go_body = ps.go_text("p2", 0, plan2, "ASK", notes=notes, edited=True)
        msgs2 = [
            {"role": "activity", "call_id": "p1", "tool": "angelo_plan", "arguments": {"action": "PROPOSE", **plan1}, "result": {"ok": True}},
            {"role": "activity", "call_id": "p2", "tool": "angelo_plan", "arguments": {"action": "PROPOSE", **plan2}, "result": {"ok": True}},
            {"role": "user", "text": go_body, "plan_choice": ps.choice_fields("p2", 0, plan2, "ASK", notes=notes, edited=True)},
            {"role": "error", "text": "Overloaded"},
        ]
        c2 = _Ctrl(msgs2, {})
        saved2 = {}
        self.assertTrue(drafts.put_back(c2, active=False, spaces=(), saved=saved2, read=None, write=None))
        restored = c2.state["options"].get("plan_draft")
        self.assertIsNotNone(restored)
        self.assertTrue(ps.marked(restored, notes), "cross-plan path in edited Go notes must stay marked")
        self.assertIn(policy._norm_key(str(plan1_dir), policy._platform()), restored.get("paths") or ())


if __name__ == "__main__":
    unittest.main()
