# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Targeted regression tests for v2.4.0 RC1 write-roots fixes.

Covers: OP1-01, OP1-04, OP1-06 (+ RC1-04), OP1-10, OP1-13, OP1-16 (+ RC1-02),
OP1-21 (+ RC1-03), OP1-22, OP1-24, OP1-27, OP1-28, OP1-36, OP1-37.
"""

import suite_isolation  # noqa: F401  First: no real provider logins.

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    chat_workspace,
    owned_paths,
    script_confinement,
    script_confinement_paths,
    write_grants_store,
    write_roots,
    write_roots_derived as derived,
    write_roots_hooks as hooks,
    write_roots_inner as inner,
    write_roots_named as named,
    write_roots_policy as policy,
    write_roots_scan as scan,
)
from angelo_agent.write_roots_standin import StandinWriteRoots, _KIND_ORDER, _KIND_PRIORITY  # noqa: E402


class _FakeGuard:
    def __init__(self):
        self.running = False
        self.snapshots = {}
        self.publishes = []
        self.clear_count = 0
        self.script_made_files = set()
        self.script_set_props = set()
        self.asset_libs_added = set()

    def confined(self):
        return self.running

    def in_agent_modal(self):
        return False

    def agent_modal_pending(self):
        return False

    def set_write_roots(self, chat_id, roots):
        snap = tuple(roots)
        self.snapshots[chat_id] = snap
        self.publishes.append((chat_id, snap))
        return len(self.publishes)

    def clear_write_roots(self):
        self.snapshots.clear()
        self.clear_count += 1

    def script_wrote(self, path):
        return os.path.realpath(path) in self.script_made_files

    def script_set(self, owner, stype=None, prop=None):
        return (id(owner), stype, prop) in self.script_set_props

    def asset_library_script_added(self, item, path=None):
        return getattr(item, "name", "") in self.asset_libs_added or path in self.asset_libs_added

    def retire_chat(self, *_a):
        return False


def _make_fake_bpy(filepath="", *, images=(), sounds=(), scenes=(), objects=(), collections=(),
                   asset_libraries=(), render_dir="", temp_dir="", restricted_data=False,
                   restricted_context=False):
    class _RestrictData:
        pass

    class _RestrictContext:
        pass

    _RestrictData.__name__ = "_RestrictData"
    _RestrictContext.__name__ = "_RestrictContext"

    data = _RestrictData() if restricted_data else SimpleNamespace(
        filepath=str(filepath),
        images=list(images),
        sounds=list(sounds),
        scenes=list(scenes),
        objects=list(objects),
        collections=list(collections),
        node_groups=[],
        movieclips=[],
        cachefiles=[],
        volumes=[],
        libraries=[],
    )
    filepaths = SimpleNamespace(
        asset_libraries=list(asset_libraries),
        render_output_directory=str(render_dir),
        temporary_directory=str(temp_dir),
        render_cache_directory="",
        texture_directory="",
        sound_directory="",
        script_directories=[],
    )
    context = _RestrictContext() if restricted_context else SimpleNamespace(
        preferences=SimpleNamespace(filepaths=filepaths),
    )
    handlers = SimpleNamespace(
        persistent=lambda fn: fn,
        load_post=[], save_post=[], undo_post=[], redo_post=[],
    )
    timers_registered = []
    timers = SimpleNamespace(
        register=lambda fn, first_interval=0.0: timers_registered.append((fn, first_interval)),
        unregister=lambda fn: None,
        is_registered=lambda fn: any(f is fn for f, _ in timers_registered),
        registered=timers_registered,
    )
    app = SimpleNamespace(handlers=handlers, timers=timers, tempdir=str(temp_dir))
    return SimpleNamespace(data=data, context=context, app=app)


class WriteRootsRC1FixesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        self.home = self.base / "home"
        self.home.mkdir()
        self.guard = _FakeGuard()
        write_roots._reset_for_tests()
        self.addCleanup(write_roots._reset_for_tests)
        for p in (
            mock.patch.object(script_confinement, "_guard", self.guard),
            mock.patch.object(script_confinement, "_hook", {}),
            mock.patch.object(policy, "_HOME", str(self.home)),
            mock.patch.object(policy, "_ENVIRON", {}),
        ):
            p.start()
            self.addCleanup(p.stop)

    # ---- Item 1: OP1-01 ----
    def test_op1_01_asset_libraries_guard_excludes_agent_added_entries(self):
        person_lib = self.home / "PersonAssets"
        evil_lib = self.home / "AgentAddedLib"
        person_lib.mkdir()
        evil_lib.mkdir()
        lib_ok = SimpleNamespace(name="PersonLib", path=str(person_lib))
        lib_evil = SimpleNamespace(name="EvilLib", path=str(evil_lib))
        self.guard.asset_libs_added.add("EvilLib")
        fake_bpy = _make_fake_bpy(asset_libraries=[lib_ok, lib_evil])

        got = list(scan.iter_live_preferences(fake_bpy))
        self.assertEqual(got, [("library", str(person_lib))])

        # Also works via explicit checker callback override.
        got_chk = list(scan.iter_live_preferences(
            fake_bpy, checker=lambda obj, stype=None, prop=None: getattr(obj, "name", "") in ("PersonLib", "EvilLib")))
        self.assertEqual(got_chk, [])

    # ---- Item 2: OP1-04 ----
    def test_op1_04_collection_export_checks_operator_properties_and_subscript_access(self):
        dir_ok = self.home / "ExpOK"
        dir_tainted_op = self.home / "ExpTaintedOp"
        dir_tainted_idp = self.home / "ExpTaintedIdp"
        dir_tainted_col = self.home / "ExpTaintedCol"
        for d in (dir_ok, dir_tainted_op, dir_tainted_idp, dir_tainted_col):
            d.mkdir()

        class _SubscriptProps(dict):
            bl_rna = SimpleNamespace(identifier="IO_FH_custom")

        col_ok = SimpleNamespace(
            name="OkCol",
            exporters=[SimpleNamespace(export_properties=_SubscriptProps(filepath=str(dir_ok / "a.glb")))],
        )
        col_op = SimpleNamespace(
            name="OpCol",
            exporters=[SimpleNamespace(export_properties=SimpleNamespace(
                bl_rna=SimpleNamespace(identifier="OperatorProperties"),
                filepath=str(dir_tainted_op / "b.glb"),
            ))],
        )
        col_idp = SimpleNamespace(
            name="IdpCol",
            exporters=[SimpleNamespace(export_properties=_SubscriptProps(directory=str(dir_tainted_idp)))],
        )
        col_taint = SimpleNamespace(
            name="TaintedCol",
            exporters=[SimpleNamespace(export_properties=SimpleNamespace(filepath=str(dir_tainted_col / "d.glb")))],
        )

        def checker(owner, stype=None, prop=None):
            if owner is col_taint and stype is None:
                return True
            if owner is col_op and stype == "OperatorProperties" and prop == "filepath":
                return True
            if owner is col_idp and stype == "IDPropertyWrapPtr" and prop == "directory":
                return True
            return False

        fake_bpy = _make_fake_bpy(collections=[col_ok, col_op, col_idp, col_taint])
        entries = list(scan.iter_family_entries(fake_bpy, "CollectionExport", checker=checker))
        paths = [raw for _k, raw, _isdir, _base in entries]
        self.assertEqual(paths, [str(dir_ok / "a.glb")])

    # ---- Item 3: OP1-06 & RC1-04 ----
    def test_op1_06_unsaved_anchor_latch_prevents_script_opened_blend_promotion_and_rc1_04_hidden_alias(self):
        # 1. Start on an unsaved document (File > New): _ensure_person_document_anchor initializes to "".
        unsaved_bpy = _make_fake_bpy("")
        write_roots.on_document_load(unsaved_bpy)
        self.assertTrue(derived.STATE.anchor_initialized())
        self.assertIsNone(derived.STATE.person_document_folder())

        # Agent opens a .blend while confined -> sets agent_replaced_document latch!
        victim_dir = self.home / "VictimProject"
        victim_dir.mkdir()
        unsaved_bpy.data.filepath = str(victim_dir / "victim.blend")
        self.guard.running = True
        try:
            self.assertFalse(write_roots.on_document_load(unsaved_bpy))
        finally:
            self.guard.running = False

        self.assertTrue(derived.STATE.agent_replaced_document())
        # Subsequent unconfined refresh / _ensure_person_document_anchor MUST NOT promote victim.blend!
        write_roots.publish_shared(bpy=unsaved_bpy, force=True)
        self.assertIsNone(derived.STATE.person_document_folder())
        self.assertEqual(derived.STATE._base_filepath(unsaved_bpy), "")
        self.assertEqual([r for r in self.guard.snapshots.get("", ()) if r[0] == "document"], [])

        # Even if anchor was NOT yet initialized before agent opened victim.blend:
        write_roots._reset_for_tests()
        self.guard.running = True
        try:
            self.assertFalse(write_roots.on_document_load(unsaved_bpy))
        finally:
            self.guard.running = False
        self.assertTrue(derived.STATE.agent_replaced_document())
        write_roots.publish_shared(bpy=unsaved_bpy, force=True)
        self.assertIsNone(derived.STATE.person_document_folder())

        # Person subsequently opens their own project -> clears latch and anchors cleanly.
        person_dir = self.home / "PersonProject"
        person_dir.mkdir()
        unsaved_bpy.data.filepath = str(person_dir / "hero.blend")
        self.assertTrue(write_roots.on_document_load(unsaved_bpy))
        self.assertFalse(derived.STATE.agent_replaced_document())
        self.assertEqual(derived.STATE.person_document_folder(), str(person_dir))

        # 2. RC1-04: Person opens .blend through a hidden symlink alias -> MUST NOT grant visible target!
        visible = self.home / "VisibleTarget"
        visible.mkdir()
        hidden_alias = self.home / ".secret_link"
        os.symlink(visible, hidden_alias)
        alias_bpy = _make_fake_bpy(hidden_alias / "scene.blend")
        write_roots.on_document_load(alias_bpy)
        self.assertIsNone(derived.STATE.person_document_folder(),
                          "RC1-04: hidden-alias document open spelling must be rejected BEFORE realpath()")

    # ---- Item 4: OP1-10 ----
    def test_op1_10_spelled_and_intermediate_symlink_hidden_and_config_ancestors_rejected(self):
        visible = self.home / "VisibleWork"
        visible.mkdir()
        # Direct hidden symlink -> visible
        hidden_link = self.home / ".hidden_alias"
        os.symlink(visible, hidden_link)
        # Config dir symlink -> visible (macOS ~/Library/Application Support)
        cfg_dir = self.home / "Library" / "Application Support"
        cfg_dir.mkdir(parents=True)
        cfg_link = cfg_dir / "proj_link"
        os.symlink(visible, cfg_link)
        # Multi-hop intermediate symlink: ~/visible_hop -> ~/.mid_secret/hop2 -> ~/VisibleWork
        mid_secret = self.home / ".mid_secret"
        mid_secret.mkdir()
        hop2 = mid_secret / "hop2"
        os.symlink(visible, hop2)
        hop1 = self.home / "visible_hop"
        os.symlink(hop2, hop1)

        # Policy checks
        self.assertTrue(policy.has_hidden_ancestor(str(hidden_link)))
        self.assertTrue(policy.has_hidden_ancestor(str(hop1)))
        self.assertTrue(policy.has_hidden_ancestor(str(self.home / ".dot" / ".." / "VisibleWork")))
        self.assertTrue(policy.is_hidden_or_config_base(str(cfg_link), home=str(self.home), platform="darwin"))
        self.assertTrue(policy.is_hidden_or_config_base(str(hop1), home=str(self.home), platform="darwin"))

        # _make_root rejects all spelled hidden / config / multi-hop aliases
        self.assertIsNone(write_roots._make_root("grant", str(hidden_link), True, home=str(self.home)))
        self.assertIsNone(write_roots._make_root("grant", str(cfg_link), True,
                                                 home=str(self.home), platform="darwin"))
        self.assertIsNone(write_roots._make_root("grant", str(hop1), True, home=str(self.home)))

        # write_roots_named rejects spelled hidden / multi-hop / raw dot-dot
        msg_raw = f"save to {self.home}/.secret/../VisibleWork and {hidden_link} and {hop1}"
        self.assertEqual(named.extract_named_paths(msg_raw, home=str(self.home)), [])

        # write_roots_scan rejects spelled hidden / multi-hop
        self.assertIsNone(scan._resolve_rna_folder(str(hidden_link / "a.png"), is_dir=False, home=str(self.home)))
        self.assertIsNone(scan._resolve_rna_folder(str(hop1 / "a.png"), is_dir=False, home=str(self.home)))

        # StandinWriteRoots.set_write_roots rejects spelled hidden / multi-hop non-exempt roots
        standin = StandinWriteRoots(
            script_confinement_paths.make(), lambda: False,
            lambda r, w="": (_ for _ in ()).throw(PermissionError(r)),
            "guard", home=str(self.home), environ={},
        )
        standin.set_write_roots("c1", [
            ("grant", str(hidden_link), True, policy.stat_dir_identity(visible)),
            ("grant", str(hop1), True, policy.stat_dir_identity(visible)),
        ])
        pin = standin.pin("c1/1")
        self.assertEqual(standin.evaluate_write(str(visible / "out.txt"), pin=pin, record=False), "outside")

        # write_grants_store.grant_write rejects real child folder reached via spelled hidden or multi-hop symlink!
        child_dir = visible / "sub"
        child_dir.mkdir()
        fake_grants = SimpleNamespace(_ready=lambda: None)
        with self.assertRaises(write_grants_store.NonGrantableFolderError):
            write_grants_store.grant_write(fake_grants, "c1", str(hidden_link / "sub"), recursive=True)
        with self.assertRaises(write_grants_store.NonGrantableFolderError):
            write_grants_store.grant_write(fake_grants, "c1", str(hop1 / "sub"), recursive=True)

    # ---- Item 5: OP1-13 ----
    def test_op1_13_standin_refuses_symlink_and_clamps_broad_exempt_roots(self):
        work = self.home / "Work"
        work.mkdir()
        sub = self.home / "SubDir"
        sub.mkdir()
        standin = StandinWriteRoots(
            script_confinement_paths.make(), lambda: False,
            lambda r, w="": (_ for _ in ()).throw(PermissionError(r)),
            "guard", home=str(self.home), environ={},
        )
        # 1. Broad exempt root (TMPDIR=$HOME) MUST be clamped to recursive=False!
        standin.set_write_roots("", [("temp", str(self.home), True, policy.stat_dir_identity(self.home))])
        standin.set_write_roots("c1", [("workspace", str(work), True, policy.stat_dir_identity(work))])
        pin = standin.pin("c1/1")

        # Direct child of $HOME allowed under clamped non-recursive temp, but subdirectory MUST be refused!
        self.assertIsNone(standin.evaluate_write(str(self.home / "top.tmp"), pin=pin, record=False))
        self.assertEqual(standin.evaluate_write(str(sub / "nested.tmp"), pin=pin, record=False), "outside")

        # 2. os.symlink and _winapi.CreateJunction refused even inside workspace, with grantable=False!
        for ev in ("os.symlink", "_winapi.CreateJunction"):
            standin.writes_refused()
            reason = standin.evaluate_write(str(work / "link_name"), event=ev, pin=pin, record=True)
            self.assertEqual(reason, "outside")
            refusals = standin.writes_refused()
            self.assertTrue(refusals, f"{ev} should record a refusal")
            self.assertFalse(refusals[-1][4], f"{ev} refusal must be grantable=False")

    # ---- Item 6: OP1-16 & RC1-02 ----
    def test_op1_16_rc1_02_document_only_shared_and_offscreen_chat_pruned_on_document_switch(self):
        proj_a = self.home / "ProjA"
        proj_b = self.home / "ProjB"
        tex_a = self.home / "TexA"
        ws_off = self.home / "OffscreenWS"
        for d in (proj_a, proj_b, tex_a, ws_off):
            d.mkdir()

        fake_bpy = _make_fake_bpy(proj_a / "a.blend", images=[SimpleNamespace(filepath=str(tex_a / "a.png"))])
        fake_ui = SimpleNamespace(_controllers={}, _restoring_snapshot=False)
        ctrl_off = SimpleNamespace(state={"id": "chat-off", "messages": []}, workspace=str(ws_off))
        fake_ui._controllers["chat-off"] = ctrl_off

        with mock.patch.dict(sys.modules, {"angelo_agent.ui": fake_ui}):
            write_roots.on_document_load(fake_bpy)
            write_roots.publish_all(bpy=fake_bpy, force=True)

            # Document root lives ONLY in shared "", NEVER in chat-off!
            self.assertEqual([r[1] for r in self.guard.snapshots[""] if r[0] == "document"], [str(proj_a)])
            self.assertEqual([r[1] for r in self.guard.snapshots["chat-off"] if r[0] == "document"], [])
            self.assertEqual([r[1] for r in self.guard.snapshots["chat-off"] if r[0] == "derived"], [str(tex_a)])

            # Chat-off leaves ui._controllers (closed / secondary / offscreen) and person switches to ProjB!
            fake_ui._controllers.pop("chat-off")
            fake_bpy.data.filepath = str(proj_b / "b.blend")
            fake_bpy.data.images = []
            write_roots.on_document_load(fake_bpy)

            # Shared switched to ProjB, and offscreen chat-off had stale derived TexA pruned immediately while keeping ws_off!
            self.assertEqual([r[1] for r in self.guard.snapshots[""] if r[0] == "document"], [str(proj_b)])
            self.assertEqual([r[1] for r in self.guard.snapshots["chat-off"] if r[0] == "derived"], [])
            self.assertEqual([r[1] for r in self.guard.snapshots["chat-off"] if r[0] == "workspace"], [str(ws_off)])

    # ---- Item 11: OP1-21 & RC1-03 ----
    def test_op1_21_rc1_03_linked_id_double_slash_resolves_against_owning_library(self):
        main_dir = self.home / "MainScene"
        lib1_dir = self.home / "LibOne"
        lib1_tex = lib1_dir / "textures"
        lib2_dir = lib1_dir / "sub"
        lib2_tex = lib2_dir / "textures"
        evil_lib_dir = self.home / "EvilLib"
        evil_tex = evil_lib_dir / "textures"
        for d in (main_dir, lib1_tex, lib2_tex, evil_tex):
            d.mkdir(parents=True)

        lib1 = SimpleNamespace(filepath=str(lib1_dir / "lib1.blend"), library=None)
        # Chained relative library: lib2.filepath is "//sub/lib2.blend" relative to lib1!
        lib2 = SimpleNamespace(filepath="//sub/lib2.blend", library=lib1)
        evil_lib = SimpleNamespace(filepath=str(evil_lib_dir / "evil.blend"), library=None)
        self.guard.script_made_files.add(os.path.realpath(str(evil_lib_dir / "evil.blend")))

        # Two linked images with IDENTICAL raw "//textures/albedo.png" from two different libraries!
        img1 = SimpleNamespace(filepath="//textures/albedo.png", filepath_raw="", library=lib1)
        img2 = SimpleNamespace(filepath="//textures/albedo.png", filepath_raw="", library=lib2)
        img_evil = SimpleNamespace(filepath="//textures/albedo.png", filepath_raw="", library=evil_lib)

        fake_bpy = _make_fake_bpy(main_dir / "main.blend", images=[img1, img2, img_evil])
        write_roots.on_document_load(fake_bpy)
        found = derived.STATE.collect_live_derived(fake_bpy)
        self.assertIn(str(lib1_tex), found)
        self.assertIn(str(lib2_tex), found, "identical //textures/albedo.png under chained library must also resolve")
        self.assertNotIn(str(evil_tex), found, "script-made library must NOT sponsor derived roots")
        self.assertNotIn(str(main_dir), found)

        # Live confirmation also verifies linked library folders cleanly!
        self.assertTrue(scan.live_source_confirms_folder(
            fake_bpy, "derived", str(lib1_tex), base_filepath=str(main_dir / "main.blend"), home=str(self.home)))
        self.assertTrue(scan.live_source_confirms_folder(
            fake_bpy, "derived", str(lib2_tex), base_filepath=str(main_dir / "main.blend"), home=str(self.home)))
        self.assertFalse(scan.live_source_confirms_folder(
            fake_bpy, "derived", str(evil_tex), base_filepath=str(main_dir / "main.blend"), home=str(self.home)))

    # ---- Item 12: OP1-22 ----
    def test_op1_22_deterministic_priority_case_normalized_standin_and_windows_bases(self):
        # 1. Deterministic _KIND_PRIORITY matches _KIND_ORDER tuple.
        self.assertEqual(tuple(_KIND_PRIORITY.keys()), _KIND_ORDER)
        self.assertEqual([_KIND_PRIORITY[k] for k in _KIND_ORDER], list(range(len(_KIND_ORDER))))

        # 2. Case-normalized prefix stripping in StandinWriteRoots._refusal_folder_and_flags (macOS/Windows).
        mixed = self.home / "MixedCaseProj"
        dot_sub = mixed / ".secret_dir"
        dot_sub.mkdir(parents=True)
        standin = StandinWriteRoots(
            script_confinement_paths.make(), lambda: False,
            lambda r, w="": (_ for _ in ()).throw(PermissionError(r)),
            "guard", home=str(self.home), environ={}, platform="darwin",
        )
        # Pass a differently-cased spelling of the target path under MixedCaseProj/.secret_dir/out.txt
        upper_target = str(self.home / "MIXEDCASEPROJ" / ".secret_dir" / "out.txt")
        _folder, _ident, grantable, _rec = standin._refusal_folder_and_flags(
            upper_target, inner_blocked=False, event="open")
        self.assertFalse(grantable, "OP1-22: case-differing prefix must still recognize .secret_dir as non-grantable")

        # 3. Windows base-list alignment: ProgramW6432, OneDriveCommercial, TEMP/TMP, _WIN_KNOWN_FOLDERS.
        win_env = {
            "USERPROFILE": r"C:\Users\Alice",
            "ProgramW6432": r"C:\Program Files",
            "OneDriveCommercial": r"C:\Users\Alice\OneDrive - Corp",
            "TEMP": r"C:\Users\Alice\AppData\Local\Temp",
        }
        self.assertEqual(
            policy.base_classification(r"C:\Program Files\MyApp",
                                       home=r"C:\Users\Alice", environ=win_env, platform="win32"),
            "config",
        )
        self.assertEqual(
            policy.base_classification(r"C:\Users\Alice\OneDrive - Corp",
                                       home=r"C:\Users\Alice", environ=win_env, platform="win32"),
            "broad",
        )
        self.assertEqual(
            policy.base_classification(r"C:\Users\Alice\AppData\Local\Other",
                                       home=r"C:\Users\Alice", environ=win_env, platform="win32"),
            "config",
        )
        self.assertEqual(
            policy.base_classification(r"C:\Users\Alice\AppData\Local\Temp",
                                       home=r"C:\Users\Alice", environ=win_env, platform="win32"),
            "normal",
        )

    # ---- Item 13: OP1-24 ----
    def test_op1_24_bake_dynamic_paint_nodes_modifier_and_secondary_point_caches(self):
        bake_dir = self.home / "BakeOut"
        dp_img_dir = self.home / "DynPaintImg"
        dp_cache_dir = self.home / "DynPaintCache"
        gn_dir = self.home / "GeoNodesBake"
        cloth_slot0 = self.home / "ClothSlot0"
        cloth_slot1 = self.home / "ClothSlot1"
        for d in (bake_dir, dp_img_dir, dp_cache_dir, gn_dir, cloth_slot0, cloth_slot1):
            d.mkdir()

        scene = SimpleNamespace(
            render=SimpleNamespace(
                filepath="",
                bake=SimpleNamespace(filepath=str(bake_dir / "baked.png")),
            ),
            use_nodes=False,
            node_tree=None,
            sequence_editor=None,
        )
        dp_surface = SimpleNamespace(
            image_output_path=str(dp_img_dir),
            point_cache=SimpleNamespace(
                use_external=True,
                filepath=str(dp_cache_dir),
                point_caches=[],
            ),
        )
        dp_mod = SimpleNamespace(
            type="DYNAMIC_PAINT",
            canvas_settings=SimpleNamespace(canvas_surfaces=[dp_surface]),
        )
        gn_mod = SimpleNamespace(
            type="NODES",
            bake_directory=str(gn_dir),
            bakes=[],
        )
        cloth_pc = SimpleNamespace(
            use_external=True,
            filepath=str(cloth_slot0),
            point_caches=[
                SimpleNamespace(use_external=True, filepath=str(cloth_slot0)),
                SimpleNamespace(use_external=True, filepath=str(cloth_slot1)),
            ],
        )
        cloth_mod = SimpleNamespace(type="CLOTH", point_cache=cloth_pc)
        obj = SimpleNamespace(modifiers=[dp_mod, gn_mod, cloth_mod], particle_systems=[], rigid_body=None)

        fake_bpy = _make_fake_bpy(self.home / "scene.blend", scenes=[scene], objects=[obj])
        write_roots.on_document_load(fake_bpy)
        found = set(derived.STATE.collect_live_derived(fake_bpy))
        for expected in (bake_dir, dp_img_dir, dp_cache_dir, gn_dir, cloth_slot0, cloth_slot1):
            self.assertIn(str(expected), found, f"OP1-24 missing derived root {expected}")
            self.assertTrue(scan.live_source_confirms_folder(
                fake_bpy, "derived", str(expected), base_filepath=str(self.home / "scene.blend"),
                home=str(self.home)))

        # Script-tagged BakeSettings / NodesModifier / DynamicPaintSurface excluded cleanly.
        self.guard.script_set_props.add((id(scene), "BakeSettings", "filepath"))
        self.guard.script_set_props.add((id(obj), "NodesModifier", "bake_directory"))
        self.guard.script_set_props.add((id(obj), "DynamicPaintSurface", "image_output_path"))
        found_after = set(derived.STATE.collect_live_derived(fake_bpy))
        self.assertNotIn(str(bake_dir), found_after)
        self.assertNotIn(str(gn_dir), found_after)
        self.assertNotIn(str(dp_img_dir), found_after)

    # ---- Item 14: OP1-27 ----
    def test_op1_27_unsafe_join_tail_and_long_url_exclusion(self):
        # 1. Unsafe join tails rejected in write_roots_named and write_roots_scan!
        for bad in ("~//tmp/target", "~/D:/target", "~\\D:\\target"):
            self.assertIsNone(named.expand_and_normalize(bad, str(self.home), "darwin"),
                              f"OP1-27: named must reject unsafe tail {bad}")
        for bad in ("~//tmp/target", "~/D:/target", "~\\D:\\target", "//D:/target", "///etc/passwd"):
            self.assertIsNone(scan._resolve_rna_folder(bad, is_dir=True, base_filepath=str(self.home / "a.blend"),
                                                       home=str(self.home)),
                              f"OP1-27: scan must reject unsafe tail {bad}")

        # 2. Long URL (>20 chars before path) does NOT extract embedded path!
        work = self.home / "WorkTarget"
        work.mkdir()
        long_url = f"Check https://very-long-subdomain.example-organization.com/docs/guides/path?dir={work} please"
        self.assertEqual(named.extract_named_paths(long_url, home=str(self.home)), [])
        # Normal path separated by whitespace still works!
        plain_msg = f"Export the renders into {work} please"
        self.assertEqual(named.extract_named_paths(plain_msg, home=str(self.home)), [str(work)])

    # ---- Item 15: OP1-28 ----
    def test_op1_28_startup_temp_alias_and_provenance_strip_fallback_and_inner_rules(self):
        # 1. Mutating tempfile.tempdir does NOT hijack write_roots._temp_dirs() (uses startup-captured policy._TEMP).
        hijack = self.home / "HijackTemp"
        hijack.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(hijack)):
            temps = write_roots._temp_dirs(None)
        self.assertNotIn(str(hijack), temps)
        self.assertIn(os.path.realpath(policy._TEMP), temps)

        # 2. Image & CompositorNodeOutputFile require BOTH aliases untagged (AND semantics).
        tex_dir = self.home / "TexAlias"
        comp_dir = self.home / "CompAlias"
        tex_dir.mkdir()
        comp_dir.mkdir()
        img = SimpleNamespace(filepath=str(tex_dir / "a.png"), filepath_raw=str(tex_dir / "a.png"), library=None)
        node = SimpleNamespace(bl_idname="CompositorNodeOutputFile", name="Out",
                               directory=str(comp_dir), base_path=str(comp_dir))
        tree = SimpleNamespace(nodes=[node])
        scene = SimpleNamespace(use_nodes=True, node_tree=tree, render=None, sequence_editor=None)
        fake_bpy = _make_fake_bpy(self.home / "s.blend", images=[img], scenes=[scene])

        # Tag ONLY filepath_raw on img, ONLY base_path on comp node -> BOTH must be excluded!
        self.guard.script_set_props.add((id(img), "Image", "filepath_raw"))
        self.guard.script_set_props.add((id(scene), "CompositorNodeOutputFile", "base_path"))
        self.assertEqual(list(scan.iter_family_entries(fake_bpy, "Image")), [])
        self.assertEqual(list(scan.iter_family_entries(fake_bpy, "CompositorNodeOutputFile")), [])

        # 3. _is_strip_script_tagged falls back to owned_paths.script_set when _guard is None.
        seq_dir = self.home / "SeqFallback"
        seq_dir.mkdir()
        strip = SimpleNamespace(bl_rna=SimpleNamespace(identifier="ImageStrip"),
                                directory=str(seq_dir), filepath="", proxy=None)
        seq_scene = SimpleNamespace(sequence_editor=SimpleNamespace(
            cache_dir="", proxy_dir="", strips_all=[strip]))
        seq_bpy = _make_fake_bpy(self.home / "s.blend", scenes=[seq_scene])
        with mock.patch.object(script_confinement, "_guard", None), \
                mock.patch.object(owned_paths, "script_set",
                                  side_effect=lambda obj, s, p: s == "ImageStrip" and p == "directory"):
            self.assertEqual(list(scan.iter_family_entries(seq_bpy, "SequenceEditor")), [])

        # 4. write_roots_inner rejects parent code-suffix directory (<work>/evil.py/data.txt).
        work = self.home / "WorkInner"
        code_dir = work / "evil.py"
        code_dir.mkdir(parents=True)
        self.assertEqual(
            inner.inner_rule_refusal(["evil.py", "data.txt"], str(code_dir / "data.txt"),
                                     root_path=str(work), is_dir_op=False),
            "code_suffix",
        )

        # 5. write_roots_inner.raw_path_refusal rejects external symlink with hidden component pointing into work!
        hidden_ext = self.home / ".evil_link"
        os.symlink(work, hidden_ext)
        self.assertEqual(
            inner.raw_path_refusal(str(hidden_ext / "out.txt"), str(work / "out.txt"),
                                   root_id=policy.stat_dir_identity(work), own_root=True),
            "hidden",
        )

    # ---- Item 16: OP1-36 ----
    def test_op1_36_forget_chat_pops_last_published_so_restored_chat_republishes(self):
        ws = self.home / "RestoredWS"
        ws.mkdir()
        cid = "abcdef01-2345-6789-abcd-ef0123456789"
        write_roots.ensure_chat_workspace(cid, str(ws))
        self.assertEqual([r[1] for r in self.guard.snapshots[cid] if r[0] == "workspace"], [str(ws)])

        # Retire chat -> forget_chat publishes () AND pops cid from _last_published!
        chat_workspace.retire(cid)
        self.assertEqual(self.guard.snapshots[cid], ())
        self.assertNotIn(cid, write_roots._last_published)

        # Restoring chat calls ensure_chat_workspace BEFORE controller enters ui._controllers -> MUST republish!
        write_roots.ensure_chat_workspace(cid, str(ws))
        self.assertEqual([r[1] for r in self.guard.snapshots[cid] if r[0] == "workspace"], [str(ws)])

    # ---- Item 17: OP1-37 ----
    def test_op1_37_deferred_init_tracks_prefs_and_data_separately(self):
        proj = self.home / "DeferredProj"
        lib = self.home / "DeferredLib"
        proj.mkdir()
        lib.mkdir()

        # Start with BOTH context and data restricted.
        fake_bpy = _make_fake_bpy(proj / "p.blend", asset_libraries=[SimpleNamespace(path=str(lib))],
                                  restricted_data=True, restricted_context=True)
        hooks.register(fake_bpy)
        self.addCleanup(hooks.unregister, fake_bpy)
        self.assertEqual(len(fake_bpy.app.timers.registered), 1)
        timer_fn = fake_bpy.app.timers.registered[0][0]

        prefs_calls = []
        doc_calls = []
        orig_prefs = write_roots.on_preferences_change
        orig_doc = write_roots.on_document_load

        def spy_prefs(mod=None):
            prefs_calls.append(1)
            return orig_prefs(mod)

        def spy_doc(mod=None):
            doc_calls.append(1)
            return orig_doc(mod)

        with mock.patch.object(write_roots, "on_preferences_change", side_effect=spy_prefs), \
                mock.patch.object(write_roots, "on_document_load", side_effect=spy_doc):
            # Tick 1: context unlocks FIRST while data is STILL _RestrictData!
            unlocked = _make_fake_bpy(proj / "p.blend", asset_libraries=[SimpleNamespace(path=str(lib))])
            fake_bpy.context = unlocked.context
            nxt = timer_fn()
            self.assertEqual(nxt, 0.05, "OP1-37: must keep retrying until bpy.data also unlocks")
            self.assertEqual(len(prefs_calls), 1)
            self.assertEqual(len(doc_calls), 0)

            # Tick 2: data unlocks -> calls on_document_load ONCE without re-calling on_preferences_change!
            fake_bpy.data = unlocked.data
            nxt2 = timer_fn()
            self.assertIsNone(nxt2)
            self.assertEqual(len(prefs_calls), 1)
            self.assertEqual(len(doc_calls), 1)
            self.assertEqual(derived.STATE.person_document_folder(), str(proj))

    # ---- v4.0.1 warm-headless boundary fast path & audit remediations (M2, S1-S7) ----
    def test_v401_alternating_reset_save_fast_path_and_invalidation(self):
        proj_a = self.home / "ProjA"
        proj_b = self.home / "ProjB"
        proj_a.mkdir()
        proj_b.mkdir()
        fake_bpy = _make_fake_bpy("")
        with mock.patch.object(write_roots, "collect_shared", wraps=write_roots.collect_shared) as spy:
            # 1. Warm reset ("") then save into ProjA populates 2 boundary cache slots.
            write_roots.on_document_load(fake_bpy)
            self.assertEqual(spy.call_count, 1)
            self.assertIsNone(derived.STATE.person_document_folder())

            fake_bpy.data.filepath = str(proj_a / "chair_0.blend")
            write_roots.on_document_save(fake_bpy)
            self.assertEqual(spy.call_count, 2)
            self.assertEqual(derived.STATE.person_document_folder(), str(proj_a))

            # 2. Alternating reset ("") <-> save in ProjA hits BOTH cache slots with zero collect_shared!
            for idx in range(1, 5):
                fake_bpy.data.filepath = ""
                write_roots.on_document_load(fake_bpy)
                self.assertIsNone(derived.STATE.person_document_folder())
                self.assertEqual(derived.STATE.person_document_path(), "")
                self.assertEqual([r for r in self.guard.snapshots[""] if r[0] == "document"], [])

                fake_bpy.data.filepath = str(proj_a / f"chair_{idx}.blend")
                write_roots.on_document_save(fake_bpy)
                self.assertEqual(derived.STATE.person_document_folder(), str(proj_a))
                self.assertEqual(derived.STATE.person_document_path(), str(proj_a / f"chair_{idx}.blend"))
                self.assertEqual([r[1] for r in self.guard.snapshots[""] if r[0] == "document"], [str(proj_a)])
            self.assertEqual(spy.call_count, 2)

            # 3. Direct external _publish("", ..., force=True) (like places_store) invalidates cache (S4).
            write_roots._publish("", self.guard.snapshots[""], force=True)
            fake_bpy.data.filepath = str(proj_a / "chair_after_places.blend")
            write_roots.on_document_save(fake_bpy)
            self.assertEqual(spy.call_count, 3)

            # 4. Saving to a different folder ProjB misses and updates anchor + shared roots.
            fake_bpy.data.filepath = str(proj_b / "other.blend")
            write_roots.on_document_save(fake_bpy)
            self.assertEqual(spy.call_count, 4)
            self.assertEqual(derived.STATE.person_document_folder(), str(proj_b))

            # 5. Pre-script refresh_before_script NEVER uses fast path.
            write_roots.refresh_before_script(fake_bpy)
            self.assertEqual(spy.call_count, 5)

    def test_v401_refresh_never_desyncs_anchor_and_worker_switch_resets(self):
        proj_a = self.home / "WorkerPartA"
        proj_b = self.home / "WorkerPartB"
        proj_a.mkdir()
        proj_b.mkdir()
        fake_bpy = _make_fake_bpy(proj_a / "part_a.blend")

        # Boot on Part A via refresh(allow_fast_path=True).
        write_roots.refresh(fake_bpy, allow_fast_path=True)
        self.assertEqual(derived.STATE.person_document_path(), str(proj_a / "part_a.blend"))
        self.assertEqual(derived.STATE.person_document_folder(), str(proj_a))

        # Without invalidate_for_lifecycle, refresh(allow_fast_path=True) on another path MUST NOT desync path/folder!
        fake_bpy.data.filepath = str(proj_b / "part_b1.blend")
        write_roots.refresh(fake_bpy, allow_fast_path=True)
        fake_bpy.data.filepath = str(proj_b / "part_b2.blend")
        write_roots.refresh(fake_bpy, allow_fast_path=True)
        self.assertEqual(derived.STATE.person_document_path(), str(proj_a / "part_a.blend"))
        self.assertEqual(derived.STATE.person_document_folder(), str(proj_a))

        # Simulate worker_switch invalidating lifecycle between Part A and Part B -> both path & folder move to Part B!
        write_roots.invalidate_for_lifecycle()
        fake_bpy.data.filepath = str(proj_b / "part_b.blend")
        write_roots.refresh(fake_bpy, allow_fast_path=True)
        self.assertEqual(derived.STATE.person_document_path(), str(proj_b / "part_b.blend"))
        self.assertEqual(derived.STATE.person_document_folder(), str(proj_b))
        # Repeat load of Part B hits fast path cleanly while keeping path == folder == Part B.
        with mock.patch.object(write_roots, "collect_shared", wraps=write_roots.collect_shared) as spy:
            write_roots.refresh(fake_bpy, allow_fast_path=True)
            self.assertEqual(spy.call_count, 0)
        self.assertEqual(derived.STATE.person_document_path(), str(proj_b / "part_b.blend"))
        self.assertEqual(derived.STATE.person_document_folder(), str(proj_b))

    def test_v401_symlink_repoint_and_restricted_context_and_chat_toggle(self):
        real_a = self.home / "RealA"
        real_b = self.home / "RealB"
        lib_a = self.home / "LibA"
        lib_b = self.home / "LibB"
        for d in (real_a, real_b, lib_a, lib_b):
            d.mkdir()
        doc_link = self.home / "DocLink"
        lib_link = self.home / "LibLink"
        os.symlink(real_a, doc_link)
        os.symlink(lib_a, lib_link)

        # Restricted context on save 1 must NOT poison boundary cache when unlocked on save 2.
        fake_bpy = _make_fake_bpy(doc_link / "s.blend", asset_libraries=[SimpleNamespace(path=str(lib_link))],
                                  restricted_context=True)
        write_roots.on_document_save(fake_bpy)
        self.assertEqual([r for r in self.guard.snapshots[""] if r[0] == "library"], [])

        unlocked = _make_fake_bpy(doc_link / "s.blend", asset_libraries=[SimpleNamespace(path=str(lib_link))])
        fake_bpy.context = unlocked.context
        write_roots.on_document_save(fake_bpy)
        self.assertEqual([r[1] for r in self.guard.snapshots[""] if r[0] == "library"], [str(lib_a)])
        self.assertEqual([r[1] for r in self.guard.snapshots[""] if r[0] == "document"], [str(real_a)])

        # S3: rename/re-point document parent symlink -> MUST miss and refresh to RealB!
        os.unlink(doc_link)
        os.symlink(real_b, doc_link)
        write_roots.on_document_save(fake_bpy)
        self.assertEqual([r[1] for r in self.guard.snapshots[""] if r[0] == "document"], [str(real_b)])

        # S3: re-point library symlink -> MUST miss and refresh to LibB!
        os.unlink(lib_link)
        os.symlink(lib_b, lib_link)
        write_roots.on_document_save(fake_bpy)
        self.assertEqual([r[1] for r in self.guard.snapshots[""] if r[0] == "library"], [str(lib_b)])

        # S6: tampering cache value with non-tuple is ignored cleanly.
        with hooks._cache_lock:
            for k in list(hooks._boundary_cache):
                hooks._boundary_cache[k] = "tampered"
        with mock.patch.object(write_roots, "collect_shared", wraps=write_roots.collect_shared) as spy:
            write_roots.on_document_save(fake_bpy)
            self.assertEqual(spy.call_count, 1)

        # S7: ensure_chat_workspace disables fast path; forget_chat re-enables it after re-populating.
        ws = self.home / "ToggleWS"
        ws.mkdir()
        write_roots.ensure_chat_workspace("chat-toggle", str(ws))
        with mock.patch.object(write_roots, "collect_shared", wraps=write_roots.collect_shared) as spy:
            write_roots.on_document_save(fake_bpy)
            self.assertEqual(spy.call_count, 1)
        write_roots.forget_chat("chat-toggle")
        with mock.patch.object(write_roots, "collect_shared", wraps=write_roots.collect_shared) as spy:
            write_roots.on_document_save(fake_bpy)  # populates
            write_roots.on_document_save(fake_bpy)  # hits!
            self.assertEqual(spy.call_count, 1)

    def test_v401_startup_dedupe_preserves_agent_modal_and_checks_live_handlers(self):
        from angelo_agent import script_confinement, script_confinement_startup as startup
        proj = self.home / "ModalProj"
        proj.mkdir()
        fake_bpy = _make_fake_bpy(proj / "m.blend")
        other_bpy = _make_fake_bpy(proj / "m.blend")
        hooks.register(fake_bpy)
        self.addCleanup(hooks.unregister, fake_bpy)

        # S5: live handlers active on fake_bpy, False on another bpy or if save_post removed.
        self.assertTrue(hooks.document_handlers_active(fake_bpy))
        self.assertFalse(hooks.document_handlers_active(other_bpy))

        # S2: during agent_modal(), refresh_active_roots MUST still register _settle_active_roots timer!
        fake_bpy.app.timers.register = lambda fn, first_interval=0.0, **_kw: fake_bpy.app.timers.registered.append((fn, first_interval))
        with mock.patch.dict(sys.modules, {"bpy": fake_bpy}), \
                mock.patch.object(script_confinement, "confined", return_value=False), \
                mock.patch.object(script_confinement, "agent_modal", return_value=True):
            startup.refresh_active_roots("save_post")
            self.assertTrue(fake_bpy.app.timers.is_registered(startup._settle_active_roots))

        # S5: removing save_post handler makes document_handlers_active return False.
        fake_bpy.app.handlers.save_post.clear()
        self.assertFalse(hooks.document_handlers_active(fake_bpy))


if __name__ == "__main__":
    unittest.main()
