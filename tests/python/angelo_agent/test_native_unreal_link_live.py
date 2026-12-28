# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Unreal link's live layer, without Unreal (doc/angelo/unreal_link.rst, "The live layer").

Covered:

* The Angelo Link Live plugin is an editor-only C++ module, MIT, with no Epic code and no path of the machine that
  wrote it; the content plugin never lists it, so the durable layer runs where no binary exists.
* The plugin's Python (``angelo_link.editor`` and ``live``) on a stand-in ``unreal``: without the native library the
  handshake says ``durable`` only; with it, ``live`` too. A live scene is written to an owner-only file in one step
  and shown, and Angelo hears ``previewed`` with the version and how many instances show it; a frame the native
  side can't read keeps the earlier preview and says ``preview_failed``. A save's re-import ends the preview, unless
  a newer live scene arrived after the save; ``ended`` and a broken link end it and restore the throttle.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib
import json
import os
import re
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PLUGINS = ROOT / "scripts/addons_core/angelo_agent/unreal_plugin"
LIVE_PLUGIN = PLUGINS / "AngeloLinkLive"
sys.path.insert(0, str(PLUGINS / "AngeloLink/Content/Python"))


class FakeNative:
    """unreal.AngeloLinkLiveLibrary, as the C++ module exposes it to Python."""

    def __init__(self, version="0.1.0", shown=1):
        self.version, self.shown, self.calls, self.live, self.count = version, shown, [], False, 0

    def live_version(self):
        return self.version

    def show_preview(self, path, package):
        with open(path, "rb") as handle:
            self.calls.append(("show", package, handle.read(), os.stat(os.path.dirname(path)).st_mode & 0o777))
        if self.shown < 0:
            return -1, "Couldn't read Angelo's live scene"
        self.count = self.shown
        return self.shown, ""

    def clear_preview(self):
        self.calls.append(("clear",))
        self.count = 0
        return 1

    def preview_count(self):
        return self.count

    def set_session_live(self, on):
        self.live = on

    def set_preview_material_params(self, name, params_json):
        self.calls.append(("mat_params", name, params_json))
        return 1

    def set_play_sync_collision(self, on):
        self.calls.append(("play_sync", bool(on)))


class FakeClient:
    def __init__(self):
        self.sent, self.ready, self.last_error = [], True, ""

    def is_ready(self):
        return self.ready

    def request(self, header):
        self.sent.append(header)

    def poll(self):
        pass


def fake_unreal(native=None):
    module = types.ModuleType("unreal")
    module.logs = []
    module.log = lambda text: module.logs.append(("log", text))
    module.log_warning = lambda text: module.logs.append(("warning", text))
    module.uclass = lambda: (lambda cls: cls)
    module.ufunction = lambda **_: (lambda function: function)
    module.ToolMenuEntryScript = object
    module.shutdown_callbacks = []
    module.register_python_shutdown_callback = module.shutdown_callbacks.append
    if native is not None:
        module.AngeloLinkLiveLibrary = native
    return module


class LiveGlueTests(unittest.TestCase):
    def load(self, native=None):
        sys.modules["unreal"] = fake_unreal(native)
        package = importlib.import_module("angelo_link")
        for name in ("live", "editor"):   # Fresh modules on this stand-in (``from . import`` reuses attributes).
            sys.modules.pop("angelo_link." + name, None)
            package.__dict__.pop(name, None)
        editor = importlib.import_module("angelo_link.editor")
        self.addCleanup(lambda: [sys.modules.pop(name, None) for name in ("unreal", "angelo_link.editor",
                                                                          "angelo_link.live")])
        self.client = FakeClient()
        editor._state.update(client=self.client, linked="", scene=0, saved_scene=0, saving={})
        self.addCleanup(editor.live.shutdown)
        return editor

    def open(self, editor, package="/Game/Props/SM_Crate"):
        editor._on_message({"type": "opened", "asset": package}, b"")
        return package

    def test_no_native_library_is_durable_only(self):
        editor = self.load()
        self.assertFalse(editor.live.available())
        self.assertEqual(editor.capabilities(), ["durable", "acks", "bidirectional", "materialx"])
        package = self.open(editor)
        editor._on_message({"type": "scene", "asset": package, "version": 1}, b"glb")
        self.assertEqual([item["code"] for item in self.client.sent], ["preview_failed"])

    def test_an_older_native_library_is_not_used(self):
        self.assertFalse(self.load(FakeNative(version="0.0.9")).live.available())

    def test_live_scene_is_shown_and_reported(self):
        native = FakeNative(shown=2)
        editor = self.load(native)
        self.assertTrue(editor.live.available())
        self.assertEqual(editor.capabilities(), ["durable", "live", "acks", "bidirectional", "shaders", "material_v2", "materialx", "blobs", "play_sync"])
        package = self.open(editor)
        self.assertTrue(native.live)
        editor._on_message({"type": "scene", "asset": package, "version": 3}, b"\x00glb-bytes")
        kind, shown_package, data, mode = native.calls[-1]
        self.assertEqual((kind, shown_package, data), ("show", package, b"\x00glb-bytes"))
        if os.name != "nt":   # Windows keeps only the read-only bit; the folder is in the person's own temp folder.
            self.assertEqual(mode, 0o700)
        self.assertEqual(self.client.sent[-1], {"type": "status", "asset": package, "code": "previewed",
                                                "version": 3, "instances": 2})
        folder = editor.live._state["folder"]
        self.assertEqual(os.listdir(folder), ["live.glb"])   # No half-written file is left beside it.
        for callback in sys.modules["unreal"].shutdown_callbacks:   # The editor quits without a Stop.
            callback()
        self.assertFalse(os.path.exists(folder))

    def test_a_scene_for_another_asset_is_ignored(self):
        native = FakeNative()
        editor = self.load(native)
        self.open(editor)
        editor._on_message({"type": "scene", "asset": "/Game/Other/SM_X", "version": 1}, b"glb")
        self.assertEqual(native.calls, [])

    def test_unreadable_frame_keeps_the_preview_and_says_so(self):
        native = FakeNative(shown=-1)
        editor = self.load(native)
        package = self.open(editor)
        editor._on_message({"type": "scene", "asset": package, "version": 1}, b"bad")
        self.assertEqual(self.client.sent[-1]["code"], "preview_failed")
        self.assertNotIn(("clear",), native.calls)

    def finish_save(self, editor):
        """Run the save-from-tick path as if Interchange were idle and the package saved."""
        subsystem = types.SimpleNamespace(load_asset=lambda _: types.SimpleNamespace(get_name=lambda: "SM_Crate"),
                                          save_loaded_asset=lambda *_: True)
        manager = types.SimpleNamespace(is_interchange_active=lambda: False, is_object_being_imported=lambda _: False)
        unreal = sys.modules["unreal"]
        unreal.get_editor_subsystem = lambda _: subsystem
        unreal.EditorAssetSubsystem = object
        unreal.InterchangeManager = types.SimpleNamespace(get_interchange_manager_scripted=lambda: manager)
        editor._dirty = lambda _: False
        for package in list(editor._state["saving"]):
            editor._save_when_built(package)

    def save(self, editor, package, newer_scene=False, covers=None, number=None):
        # As reimport() does once its re-import ran: the package waits on its own, with the save it answers.
        editor.reimport = lambda asset: editor._state["saving"].update({asset: {"tries": 0,
                                                                                 "save": editor._state["save"]}}) or True
        header = {"type": "saved", "asset": package}
        if covers is not None:
            header["scene_version"] = covers
        if number is not None:
            header["save"] = number
        editor._on_message(header, b"")
        if newer_scene:
            editor._on_message({"type": "scene", "asset": package, "version": 9}, b"newer")
        self.finish_save(editor)

    def test_save_reimport_ends_the_preview(self):
        native = FakeNative()
        editor = self.load(native)
        package = self.open(editor)
        editor._on_message({"type": "scene", "asset": package, "version": 1}, b"glb")
        self.save(editor, package)
        self.assertEqual(native.calls[-1], ("clear",))
        self.assertEqual(self.client.sent[-1]["code"], "reimported")

    def test_the_reimport_acknowledges_the_save_it_answers(self):
        """Angelo numbers each ``saved`` (``save``); the acknowledgement echoes it, and an Angelo that doesn't number
        them gets none (doc/angelo/engine_link.rst, "Acknowledgements")."""
        for number, echoed in ((4, {"save": 4}), (None, {})):
            with self.subTest(number=number):
                editor = self.load(FakeNative())
                package = self.open(editor)
                self.save(editor, package, number=number)
                self.assertEqual(self.client.sent[-1], dict({"type": "status", "asset": package,
                                                             "code": "reimported"}, **echoed))

    def test_only_a_request_s_own_answer_ends_its_wait(self):
        """Review r2 MUST 2 of the end-after-write-back fix: Angelo's "opened" for an earlier request can arrive after
        this editor asked for another asset; the newer request keeps waiting until its own answer."""
        editor = self.load(FakeNative())
        editor._state.update(waiting="/Game/Props/SM_Barrel", waiting_id="9")
        editor._on_message({"type": "opened", "id": "7", "asset": "/Game/Props/SM_Crate"}, b"")
        self.assertEqual(editor._state["waiting"], "/Game/Props/SM_Barrel")
        # The same asset asked again across an end: the older request's late "opened" doesn't end the newer wait.
        editor._on_message({"type": "opened", "id": "8", "asset": "/Game/Props/SM_Barrel"}, b"")
        self.assertEqual(editor._state["waiting"], "/Game/Props/SM_Barrel")
        editor._on_message({"type": "refused", "id": "8", "code": "superseded"}, b"")
        self.assertEqual(editor._state["waiting"], "/Game/Props/SM_Barrel")
        editor._on_message({"type": "refused", "id": "9", "code": "declined", "message": "Not now"}, b"")
        self.assertEqual(editor._state["waiting"], "")

    def test_two_assets_saved_in_one_poll_both_save_and_answer_their_own_save(self):
        """Angelo can send one asset's "saved", its "ended", the next asset's "opened" and "saved" in one poll (an
        engine link's end waits for its write-back, 2.3.0): the second re-import never drops the first one's package
        save, and each acknowledgement echoes its own save."""
        editor = self.load(FakeNative())
        first = self.open(editor)
        editor.reimport = lambda asset: editor._state["saving"].update({asset: {"tries": 0,
                                                                                 "save": editor._state["save"]}}) or True
        editor._on_message({"type": "saved", "asset": first, "save": 4}, b"")
        editor._on_message({"type": "ended", "asset": first, "reason": "replaced"}, b"")
        second = "/Game/Props/SM_Barrel"
        editor._on_message({"type": "opened", "asset": second}, b"")
        editor._on_message({"type": "saved", "asset": second, "save": 5}, b"")
        self.assertEqual(sorted(editor._state["saving"]), sorted([first, second]))
        self.finish_save(editor)
        reports = [item for item in self.client.sent if item.get("code") == "reimported"]
        self.assertEqual(sorted((item["asset"], item["save"]) for item in reports), sorted([(first, 4), (second, 5)]))
        self.assertEqual(editor._state["saving"], {})

    def test_a_reimport_that_cannot_run_is_reported(self):
        editor = self.load(FakeNative())
        package = self.open(editor)
        editor.reimport = lambda asset: False
        editor._on_message({"type": "saved", "asset": package, "save": 2}, b"")
        self.assertEqual(self.client.sent[-1], {"type": "status", "asset": package, "code": "reimport_failed",
                                                "save": 2})

    def test_a_newer_scene_after_the_save_keeps_its_preview(self):
        native = FakeNative()
        editor = self.load(native)
        package = self.open(editor)
        editor._on_message({"type": "scene", "asset": package, "version": 1}, b"glb")
        self.save(editor, package, newer_scene=True)
        self.assertEqual(native.calls[-1][0], "show")
        self.assertEqual(native.count, 1)

    def test_a_scene_sent_while_the_save_was_written_keeps_its_preview(self):
        """Angelo writes a save in the background: edits made meanwhile arrive as scenes before its ``saved``."""
        for covers, cleared in ((1, False), (2, True)):
            with self.subTest(covers=covers):
                native = FakeNative()
                editor = self.load(native)
                package = self.open(editor)
                editor._on_message({"type": "scene", "asset": package, "version": 1}, b"saved state")
                editor._on_message({"type": "scene", "asset": package, "version": 2}, b"edited after the save")
                self.save(editor, package, covers=covers)
                self.assertEqual(native.calls[-1] == ("clear",), cleared)

    def test_ended_and_a_broken_link_end_everything_live(self):
        for how in ("ended", "broken"):
            with self.subTest(how=how):
                native = FakeNative()
                editor = self.load(native)
                package = self.open(editor)
                editor._on_message({"type": "scene", "asset": package, "version": 1}, b"glb")
                if how == "ended":
                    editor._on_message({"type": "ended", "asset": package, "reason": "angelo"}, b"")
                else:
                    self.client.ready = False
                    editor._tick(0.0)
                self.assertEqual((native.count, native.live, editor._state["linked"]), (0, False, ""))

    def test_cage_stream_capability_and_delta_updates(self):
        class CageFakeNative(FakeNative):
            def set_preview_cage_topology(self, path, object_name=""):
                with open(path, "rb") as handle:
                    self.calls.append(("cage_topo", object_name, handle.read()))
                return 0, ""

            def update_preview_cage(self, path, subdiv_level):
                with open(path, "rb") as handle:
                    self.calls.append(("cage", subdiv_level, handle.read()))
                if self.shown < 0:
                    return -1, "Bad AGCD frame"
                return self.shown, ""

        from angelo_agent import engine_link_server

        native = CageFakeNative(shown=2)
        editor = self.load(native)
        self.assertTrue(editor.live.supports_cage_stream())
        caps = editor.capabilities()
        self.assertIn("cage_stream", caps)
        # C3 regression: server client_info MUST preserve cage_stream & play_sync without truncating at 8!
        server_info = engine_link_server.client_info({"engine": "unreal", "capabilities": caps})
        self.assertIn("cage_stream", server_info["capabilities"])
        self.assertIn("play_sync", server_info["capabilities"])

        package = self.open(editor)
        topo_bytes = b"AGCT" + b"\x00" * 32
        editor._on_message({"type": "cage_topo", "asset": package, "object": "HeroBody", "topo_crc": 12345}, topo_bytes)
        self.assertEqual(native.calls[-1], ("cage_topo", "HeroBody", topo_bytes))
        self.assertEqual(self.client.sent[-1], {"type": "status", "asset": package, "code": "cage_topo_ready", "topo_crc": 12345})

        frame_bytes = b"AGCD" + b"\x01\x00" + b"\x00" * 30
        editor._on_message(
            {"type": "cage_delta", "asset": package, "frame": 12, "subdiv_level": 2},
            frame_bytes,
        )
        self.assertEqual(native.calls[-1], ("cage", 2, frame_bytes))
        self.assertEqual(
            self.client.sent[-1],
            {"type": "status", "asset": package, "code": "cage_updated", "frame": 12, "instances": 2},
        )
        # Malformed or truncated cage frame reports cage_failed without clearing existing preview.
        native.shown = -1
        editor._on_message({"type": "cage_delta", "asset": package, "frame": 13, "subdiv_level": 1}, frame_bytes)
        self.assertEqual(self.client.sent[-1], {"type": "status", "asset": package, "code": "cage_failed", "frame": 13})
        self.assertNotIn(("clear",), native.calls)
        # Failed topology handshake reports cage_topo_failed (Opus #2 regression).
        editor._on_message({"type": "cage_topo", "asset": package, "object": "HeroBody", "topo_crc": 999}, b"BAD")
        self.assertEqual(self.client.sent[-1], {"type": "status", "asset": package, "code": "cage_topo_failed", "topo_crc": 999})


class LivePluginTests(unittest.TestCase):
    def test_descriptor_is_one_editor_module(self):
        descriptor = json.loads((LIVE_PLUGIN / "AngeloLinkLive.uplugin").read_text(encoding="utf-8"))
        self.assertEqual(descriptor["Modules"], [{"Name": "AngeloLinkLive", "Type": "Editor",
                                                  "LoadingPhase": "PostEngineInit"}])
        self.assertFalse(descriptor["EnabledByDefault"])
        content = json.loads((PLUGINS / "AngeloLink/AngeloLink.uplugin").read_text(encoding="utf-8"))
        self.assertNotIn("Modules", content)   # A missing binary never stops the durable layer loading.

    def test_sources_are_mit_and_ours(self):
        files = sorted(path for path in LIVE_PLUGIN.rglob("*") if path.suffix in {".h", ".cpp", ".cs"})
        self.assertGreaterEqual(len(files), 7)
        self.assertIn("MIT License", (LIVE_PLUGIN / "LICENSE.md").read_text(encoding="utf-8"))
        for path in files:
            with self.subTest(path=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertIn("SPDX-License-Identifier: MIT", text)
                self.assertNotIn("Epic Games, Inc", text)
                self.assertIsNone(re.search(r"/Users/|C:\\\\Users|/home/", text))
                self.assertLessEqual(len(text.splitlines()), 500)
                # Opus #1 regression: UE 5.9 FDynamicMeshAttributeSet has NO EnablePrimaryNormals().
                self.assertNotIn("EnablePrimaryNormals", text)
        cage_cpp = (LIVE_PLUGIN / "Source/AngeloLinkLive/Private/AngeloLinkCage.cpp").read_text(encoding="utf-8")
        # Gemini B3 (Unreal Y-reflection winding), B6 (no bogus FallbackBase), Opus #4 (sibling parts preserved).
        self.assertIn("AppendSiblingPreviewParts", cage_cpp)
        self.assertNotIn("FallbackBase", cage_cpp)
        self.assertIn("static_cast<int32>(A), static_cast<int32>(B), static_cast<int32>(C)", cage_cpp)
        lib_h = (LIVE_PLUGIN / "Source/AngeloLinkLive/Public/AngeloLinkLiveLibrary.h").read_text(encoding="utf-8")
        self.assertIn("static int32 SetPreviewCageTopology", lib_h)

    def test_no_build_output_is_kept(self):
        for folder in ("Binaries", "Intermediate"):
            self.assertFalse((LIVE_PLUGIN / folder).exists())


if __name__ == "__main__":
    unittest.main()
