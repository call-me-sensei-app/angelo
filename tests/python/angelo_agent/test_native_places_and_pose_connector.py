# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Startup Places Card, Pose Connector parity, and macOS Voice Dictation."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import copy
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from test_native_notice_cards import FakeView  # noqa: E402
from test_native_write_roots_collector import FakeGuard, _make_fake_bpy  # noqa: E402
from angelo_agent import (  # noqa: E402
    card_kit as kit,
    motion_combo_preview as preview,
    motion_combo_spec as spec,
    owned_paths,
    places_card,
    script_confinement,
    setup_card,
    start_card,
    voice,
    write_roots,
    write_roots_policy as policy,
)


class _HostStub:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, how="done"):
        self.closed = how

    def redraw(self):
        self.redraws += 1

    def after(self, _seconds, fn):
        fn()


def _actions(plan):
    return [(a, v) for _rect, a, v in plan.hits]


def _texts(plan):
    return [op[1].strip() for op in plan.ops if op[0] in {"text", "mono"}]


class StartupPlacesCardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        self.home = self.base / "home"
        self.home.mkdir()
        self.state_dir = self.base / "state"
        self.state_dir.mkdir()
        self.guard = FakeGuard()
        places_card._reset_for_tests()
        write_roots._reset_for_tests()
        self.addCleanup(places_card._reset_for_tests)
        self.addCleanup(write_roots._reset_for_tests)
        patches = (
            mock.patch.object(script_confinement, "_guard", self.guard),
            mock.patch.object(policy, "_HOME", str(self.home)),
            mock.patch.object(policy, "_ENVIRON", {}),
        )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_default_places_paths_cross_platform_and_valid(self):
        for plat, home, env in (
            ("darwin", str(self.home), {}),
            ("linux", str(self.home), {"XDG_DOCUMENTS_DIR": str(self.home / "Docs")}),
            ("win32", "C:\\Users\\Artist", {}),
        ):
            with self.subTest(platform=plat):
                defaults = places_card.default_places_paths(home=home, environ=env, platform=plat)
                self.assertEqual(tuple(defaults.keys()), places_card.PLACE_KEYS)
                cleaned, errors = places_card.validate_places(defaults, home=home, environ=env, platform=plat)
                self.assertEqual(errors, [], (plat, defaults, errors))
                self.assertEqual(set(cleaned.keys()), set(places_card.PLACE_KEYS))
        custom = places_card.default_places_paths(root=self.base / "StudioA")
        self.assertTrue(custom["working"].endswith(os.path.join("StudioA", "Working")))
        self.assertTrue(custom["renders"].endswith(os.path.join("StudioA", "Renders")))
        self.assertTrue(custom["exports"].endswith(os.path.join("StudioA", "Exports")))
        self.assertTrue(custom["references"].endswith(os.path.join("StudioA", "References")))

    def test_validate_places_rejects_unsafe_hidden_config_and_broad_folders(self):
        bad_paths = [
            "",
            "relative/working",
            str(self.home),
            "/",
            str(self.home / "Documents"),
            str(self.home / "Desktop"),
            str(self.home / "Downloads"),
            str(self.home / ".ssh"),
            str(self.home / "Projects" / ".hidden"),
            "/etc",
            "bad\0path",
        ]
        for bad in bad_paths:
            with self.subTest(bad=bad):
                resolved, err = places_card.validate_place_path(
                    "working", bad, home=str(self.home), environ={}, platform="darwin",
                )
                self.assertIsNone(resolved)
                self.assertIsNotNone(err)

    def test_apply_approved_places_persists_and_wires_write_roots_confinement(self):
        self.assertFalse(places_card.places_configured(state_dir=self.state_dir))
        desired = places_card.default_places_paths(root=self.home / "AngeloShow")
        fake_bpy = _make_fake_bpy(tempdir=self.base / "tmp")
        adopted, registered = [], []
        with mock.patch.object(owned_paths, "adopt", side_effect=lambda p: adopted.append(str(p)) or True), \
                mock.patch.object(owned_paths, "register_writable", side_effect=lambda p: registered.append(str(p)) or True):
            receipt = places_card.apply_approved_places(
                desired,
                state_dir=self.state_dir,
                bpy_module=fake_bpy,
                home=str(self.home),
                environ={},
            )

        self.assertTrue(receipt["configured"])
        self.assertTrue(places_card.places_configured(state_dir=self.state_dir))
        loaded = places_card.load_places(state_dir=self.state_dir, defaults=False)
        self.assertTrue(loaded["configured"])
        self.assertEqual(loaded["places"], receipt["places"])
        for role in places_card.PLACE_KEYS:
            self.assertTrue(Path(receipt["places"][role]).is_dir(), role)

        # Preferences render output directory updated to Renders folder.
        self.assertEqual(fake_bpy.context.preferences.filepaths.render_output_directory, receipt["places"]["renders"])

        # owned_paths honors writable folders ONLY (never read-only References).
        self.assertEqual(set(adopted), set(receipt["writable_roots"]))
        self.assertEqual(set(registered), set(receipt["writable_roots"]))
        self.assertNotIn(receipt["places"]["references"], adopted)

        # write_roots publishes recursive "grant" roots for working, renders, exports — never references.
        shared = self.guard.snapshots[""]
        grant_paths = {path for kind, path, rec, _ident in shared if kind == "grant" and rec}
        for role in places_card.WRITABLE_KEYS:
            self.assertIn(receipt["places"][role], grant_paths)
        self.assertNotIn(receipt["places"]["references"], grant_paths)

        # Path confinement helper permits writes inside approved writable folders only.
        self.assertTrue(places_card.is_approved_write_path(Path(receipt["places"]["working"]) / "hero.blend"))
        self.assertTrue(places_card.is_approved_write_path(Path(receipt["places"]["renders"]) / "frame_001.png"))
        self.assertTrue(places_card.is_approved_write_path(Path(receipt["places"]["exports"]) / "hero.glb"))
        self.assertFalse(places_card.is_approved_write_path(Path(receipt["places"]["references"]) / "ref.png"))
        self.assertFalse(places_card.is_approved_write_path(self.home / "outside.blend"))
        self.assertFalse(places_card.is_approved_write_path(Path(receipt["places"]["working"]) / "evil.py"))
        self.assertFalse(places_card.is_approved_write_path(Path(receipt["places"]["working"]) / ".hidden.blend"))

    def test_places_card_layout_fits_every_scale_and_handles_actions(self):
        saved = []
        picked = []
        test_home = str(self.home)
        defaults = places_card.default_places_paths(root=self.home / "RecProject")

        class _Effects:
            def initial_places(self):
                return dict(defaults)

            def recommended_places(self):
                return dict(defaults)

            def validate(self, role, path):
                return places_card.validate_place_path(role, path, home=test_home, environ={})

            def apply(self, places):
                cleaned, errs = places_card.validate_places(places, home=test_home, environ={})
                if errs:
                    raise ValueError("Invalid folder")
                saved.append(cleaned)
                return {"configured": True, "places": cleaned}

            def pick_folder(self, role, current, _card, _host):
                picked.append((role, current))
                return True

        outcomes = []
        card = places_card.PlacesCard(_Effects(), outcomes.append)
        for w, h, scale in ((1300, 1200, 1.0), (800, 600, 1.0), (800, 600, 2.0), (520, 700, 1.0)):
            plan = card.layout(FakeView(), w, h, scale, kit.UiState())
            x, y, cw, ch = plan.card
            self.assertGreaterEqual(x, 0)
            self.assertLessEqual(x + cw, w)
            self.assertGreaterEqual(y, 0)
            shown = _actions(plan)
            self.assertIn(("save", None), shown)
            self.assertIn(("recommended", None), shown)
            for role in places_card.PLACE_KEYS:
                self.assertIn(("pick", role), plan.focus_order)
            if h >= 1000 and scale <= 1.0:
                for role in places_card.PLACE_KEYS:
                    self.assertIn(("pick", role), shown)
            elif "places" in plan.scroll:
                # Scrolling down reaches the bottom folder rows cleanly.
                box = plan.scroll["places"]
                scrolled_ui = kit.UiState(scroll={"places": max(0.0, box["content"] - box["visible"])})
                scrolled_plan = card.layout(FakeView(), w, h, scale, scrolled_ui)
                self.assertIn(("pick", "references"), _actions(scrolled_plan))

        host = _HostStub()
        card.act("pick", "renders", host)
        self.assertEqual(picked, [("renders", defaults["renders"])])

        # Rejecting an invalid path sets an inline error without overwriting the valid folder.
        card.act("set_folder", ("exports", str(self.home)), host)
        self.assertTrue(card.error)
        self.assertEqual(card.places["exports"], defaults["exports"])

        # Setting a valid custom export folder updates draft and clears error.
        custom_exports = str(self.home / "CustomExports")
        card.act("set_folder", ("exports", custom_exports), host)
        self.assertEqual(card.error, "")
        self.assertEqual(os.path.realpath(card.places["exports"]), os.path.realpath(custom_exports))

        # "Use Recommended Folders" restores recommended defaults.
        card.act("recommended", None, host)
        self.assertEqual(card.places, defaults)

        # "Save & Continue" applies and closes with outcome "save".
        card.act("save", None, host)
        self.assertEqual(host.closed, "done")
        card.closed(host.closed)
        self.assertEqual(outcomes, ["save"])
        self.assertEqual(len(saved), 1)

    def test_startup_cards_integrate_places_without_breaking_defaults(self):
        # StartCard with show_places=True exposes the Project Folders action; default omits it for legacy parity.
        plan_with = start_card.StartCard([], lambda *a: None, show_places=True).layout(
            FakeView(), 1300, 1200, 1.0, kit.UiState(),
        )
        self.assertIn(("places", None), _actions(plan_with))
        plan_without = start_card.StartCard([], lambda *a: None).layout(
            FakeView(), 1300, 1200, 1.0, kit.UiState(),
        )
        self.assertNotIn(("places", None), _actions(plan_without))

        # SetupCard with show_places_hint=True displays the calm next-step hint cleanly.
        from test_native_first_launch_cards import Recorder
        card = setup_card.SetupCard(Recorder(), lambda _o: None, show_places_hint=True)
        plan = card.layout(FakeView(), 1300, 1200, 1.0, kit.UiState())
        self.assertIn("project folders", " ".join(_texts(plan)).lower())

        # splash_setup chains first-launch setup into open_places when unconfigured.
        splash_src = (ADDON / "splash_setup.py").read_text(encoding="utf-8")
        self.assertIn("def open_places(", splash_src)
        self.assertIn("open_places(bpy.context.window, welcome=True)", splash_src)
        self.assertIn('elif action == "places":', splash_src)


class PoseConnectorParityTests(unittest.TestCase):
    def _sample_skeleton(self, x_offset):
        return (
            ((x_offset, 0.0, 0.9), (x_offset, 0.0, 1.45)),
            ((x_offset, 0.0, 1.45), (x_offset, 0.0, 1.7)),
            ((x_offset - 0.15, 0.0, 0.9), (x_offset - 0.15, 0.0, 0.0)),
            ((x_offset + 0.15, 0.0, 0.9), (x_offset + 0.15, 0.0, 0.0)),
        )

    def _sample_timeline(self):
        clip_a = spec.clip_slot(
            "WalkForward",
            start=1,
            duration=20,
            clip_id="clip:walk",
            start_pose={"location": (0.0, 0.0, 0.0), 'pose.bones["Hips"].rotation_quaternion': (1.0, 0.0, 0.0, 0.0)},
            end_pose={"location": (0.0, 2.0, 0.0), 'pose.bones["Hips"].rotation_quaternion': (0.98, 0.0, 0.0, 0.2)},
            start_skeleton=self._sample_skeleton(0.0),
            end_skeleton=self._sample_skeleton(0.5),
            root_samples=[(1, (0.0, 0.0, 0.0)), (10, (0.0, 1.0, 0.0)), (20, (0.0, 2.0, 0.0))],
        )
        pose_mid = spec.pose_slot(
            36,
            hold=4,
            pose_id="pose:crouch",
            ease="FLOW",
            pose={"location": (0.6, 3.2, -0.2), 'pose.bones["Hips"].rotation_quaternion': (0.92, 0.1, 0.0, 0.37)},
            skeleton=self._sample_skeleton(1.2),
            root=(0.6, 3.2, 0.0),
        )
        clip_b = spec.clip_slot(
            "JumpLand",
            start=58,
            duration=23,
            clip_id="clip:jump",
            start_pose={"location": (1.2, 5.0, 0.0), 'pose.bones["Hips"].rotation_quaternion': (0.707, 0.0, 0.0, 0.707)},
            end_pose={"location": (1.8, 7.0, 0.0), 'pose.bones["Hips"].rotation_quaternion': (0.707, 0.0, 0.0, 0.707)},
            start_skeleton=self._sample_skeleton(2.0),
            end_skeleton=self._sample_skeleton(2.5),
            root_samples=[(58, (1.2, 5.0, 0.0)), (70, (1.5, 6.0, 0.6)), (80, (1.8, 7.0, 0.0))],
        )
        pose_end = spec.pose_slot(
            96,
            hold=0,
            pose_id="pose:finish",
            ease="EASE",
            pose={"location": (2.2, 8.5, 0.0), 'pose.bones["Hips"].rotation_quaternion': (1.0, 0.0, 0.0, 0.0)},
            skeleton=self._sample_skeleton(3.0),
            root=(2.2, 8.5, 0.0),
        )
        return spec.timeline_state([clip_a, pose_mid, clip_b, pose_end])

    def test_clip_drop_drag_offset_reorder_and_nla_sync_plan(self):
        tl = self._sample_timeline()
        items = tl["items"]

        # Drop a new clip overlapping ClipA's end -> pushed cleanly after ClipA without overlapping any neighbor.
        extra = spec.clip_slot("SpinKick", start=15, duration=10, clip_id="clip:spin")
        dropped, idx = spec.drop_clip_into_timeline(items, extra, target_frame=15, min_gap=2)
        self.assertEqual(idx, 1)
        for prev, nxt in zip(dropped, dropped[1:]):
            self.assertGreaterEqual(nxt["start"] - prev["end"], 2)
        self.assertEqual(dropped[idx]["duration"], 10)

        # Interactive drag offset slides clip start forward and clamps backward against predecessor.
        slid, delta_fwd = spec.drag_clip_offset(dropped, idx, 6, min_gap=2)
        self.assertEqual(delta_fwd, 6)
        self.assertEqual(slid[idx]["start"], dropped[idx]["start"] + 6)
        self.assertEqual(slid[idx]["duration"], 10)
        clamped, _ = spec.drag_clip_offset(slid, idx, -50, min_gap=2)
        self.assertEqual(clamped[idx]["start"], clamped[idx - 1]["end"] + 2)

        # Reordering preserves durations/holds and keeps NLA sync plan synchronized with clip frame ranges.
        reordered = spec.reorder_timeline_item(items, 2, 0)
        self.assertEqual(reordered[0]["id"], "clip:jump")
        self.assertEqual(reordered[0]["duration"], 23)
        for prev, nxt in zip(reordered, reordered[1:]):
            self.assertGreater(nxt["start"], prev["end"])
        nla = spec.build_nla_sync_plan(reordered)
        clips = [it for it in reordered if it["kind"] == "clip"]
        self.assertEqual(len(nla), len(clips))
        for strip, clip in zip(nla, clips):
            self.assertEqual((strip["frame_start"], strip["frame_end"]), (clip["start"], clip["end"]))
            self.assertEqual(strip["action_name"], clip["action_name"])

    def test_ghost_poses_and_color_coded_root_path_overlay_geometry_and_handlers(self):
        tl = self._sample_timeline()
        # Generate only gap 0 so overlay tests BOTH generated gap lines AND unfilled Hermite preview gap lines!
        partial = spec.revise_single_gap(tl, 0, style="FLOW", seed=2)["timeline"]
        overlay = preview.build_ghost_and_root_path_overlay(
            partial["items"],
            transitions=partial["transitions"],
            samples_per_gap=10,
        )
        # Semi-transparent ghost skeletons at clip starts, clip ends, and user key poses.
        self.assertGreater(len(overlay["ghost_clip_start_lines"]), 0)
        self.assertGreater(len(overlay["ghost_clip_end_lines"]), 0)
        self.assertGreater(len(overlay["ghost_key_pose_lines"]), 0)
        self.assertEqual(len(overlay["ghost_clip_start_lines"]) % 2, 0)
        self.assertEqual(len(overlay["ghost_key_pose_lines"]) % 2, 0)
        self.assertGreater(len(overlay["ghost_joint_points"]), 0)

        # Color-coded 3D root path across clips, generated gaps, unfilled gaps, and key poses.
        self.assertGreater(len(overlay["path_clip_lines"]), 0)
        self.assertGreater(len(overlay["path_generated_gap_lines"]), 0)
        self.assertGreater(len(overlay["path_gap_lines"]), 0)
        self.assertEqual(len(overlay["path_key_pose_points"]), 2)
        self.assertEqual(len(overlay["path_clip_anchor_points"]), 4)
        self.assertEqual(overlay["stats"]["key_pose_count"], 2)
        self.assertEqual(overlay["stats"]["ghost_count"], 6)   # 2 clips * (start + end) + 2 key poses

        # Draw handler registration / teardown lifecycle with fake SpaceView3D.
        added, removed = [], []
        fake_space = SimpleNamespace(
            draw_handler_add=lambda fn, args, region, stage: added.append((fn, region, stage)) or "handle-1",
            draw_handler_remove=lambda h, region: removed.append((h, region)),
        )
        fake_bpy = SimpleNamespace(
            app=SimpleNamespace(background=False),
            types=SimpleNamespace(SpaceView3D=fake_space),
        )
        with mock.patch.object(preview, "bpy", fake_bpy):
            preview.clear_ghost_path_overlay()
            self.assertFalse(preview.ghost_path_overlay_active())
            preview.install_ghost_path_overlay(overlay)
            self.assertTrue(preview.ghost_path_overlay_active())
            self.assertEqual(len(added), 1)
            self.assertEqual(added[0][1:], ("WINDOW", "POST_VIEW"))
            preview.clear_ghost_path_overlay()
            self.assertFalse(preview.ghost_path_overlay_active())
            self.assertEqual(removed, [("handle-1", "WINDOW")])

    def test_generate_all_missing_gaps_cpu_and_single_gap_revision_preserve_clips_and_poses(self):
        tl = self._sample_timeline()
        orig_items = copy.deepcopy(tl["items"])

        # Unified multi-gap CPU generation fills ALL 3 missing gaps in one pass.
        res = spec.generate_all_missing_gaps(tl, default_style="FLOW", seed=1)
        self.assertEqual(res["generated_gaps"], [0, 1, 2])
        self.assertEqual(res["skipped_gaps"], [])
        self.assertEqual(res["total_gaps"], 3)
        filled_tl = res["timeline"]
        self.assertEqual(filled_tl["items"], orig_items, "Clips and key poses must remain locked and intact")

        # Every transition writes strictly interior frames (start_frame < f < end_frame).
        for gap_idx, trans in filled_tl["transitions"].items():
            f0, f1 = trans["start_frame"], trans["end_frame"]
            self.assertTrue(trans["frames"], f"gap {gap_idx} must synthesize interior frames")
            for f in trans["frames"]:
                self.assertTrue(f0 < f < f1, (gap_idx, f0, f, f1))
            # Root points start and end cleanly at boundary frames.
            self.assertEqual(trans["root_points"][0][0], f0)
            self.assertEqual(trans["root_points"][-1][0], f1)

        # Running again without overwrite skips all filled gaps.
        second = spec.generate_all_missing_gaps(filled_tl, overwrite_existing=False)
        self.assertEqual(second["generated_gaps"], [])
        self.assertEqual(second["skipped_gaps"], [0, 1, 2])

        # Single-gap revision regenerates ONLY gap 1 while preserving clips, key poses, gap 0 and gap 2!
        snap_items = copy.deepcopy(filled_tl["items"])
        snap_gap0 = copy.deepcopy(filled_tl["transitions"][0])
        snap_gap1 = copy.deepcopy(filled_tl["transitions"][1])
        snap_gap2 = copy.deepcopy(filled_tl["transitions"][2])

        revised = spec.revise_single_gap(filled_tl, 1, style="EASE", seed=11, timing_bias=0.2)
        rev_tl = revised["timeline"]
        self.assertEqual(revised["gap_index"], 1)
        self.assertEqual(revised["seed"], 11)
        self.assertEqual(revised["style"], "EASE")
        self.assertEqual(revised["revision"], snap_gap1["revision"] + 1)
        self.assertEqual(rev_tl["items"], snap_items, "Clips and user key poses must not be mutated")
        self.assertEqual(rev_tl["transitions"][0], snap_gap0, "Preceding gap must remain unchanged")
        self.assertEqual(rev_tl["transitions"][2], snap_gap2, "Following gap must remain unchanged")
        self.assertNotEqual(rev_tl["transitions"][1]["frames"], snap_gap1["frames"], "Revised gap must update")

    def test_combo_card_source_and_operators_present(self):
        src = (
            (ADDON / "motion_combo_card.py").read_text(encoding="utf-8")
            + "\n"
            + (ADDON / "motion_combo_ops.py").read_text(encoding="utf-8")
        )
        for op_id in (
            "angelo.motion_combo",
            "angelo.motion_combo_drop_clip",
            "angelo.motion_combo_reorder_clip",
            "angelo.motion_combo_drag_strip",
            "angelo.motion_combo_toggle_ghost_overlay",
            "angelo.motion_combo_generate_all_gaps",
            "angelo.motion_combo_revise_gap",
        ):
            self.assertIn(f'bl_idname = "{op_id}"', src)


class VoiceDictationTests(unittest.TestCase):
    def test_dictate_helper_discovery_macos_bundle_override_and_other_platforms(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            app = root / "Angelo.app"
            binary = app / "Contents" / "MacOS" / "Angelo"
            helper = app / "Contents" / "Helpers" / "angelo_dictate"
            binary.parent.mkdir(parents=True)
            helper.parent.mkdir(parents=True)
            binary.write_bytes(b"bin")
            helper.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            helper.chmod(helper.stat().st_mode | stat.S_IXUSR)

            found = voice.dictate_helper_path(platform="darwin", binary=str(binary), environ={})
            self.assertEqual(found, str(helper))

            # Explicit override takes precedence on macOS when absolute and executable.
            override_bin = root / "custom_dictate"
            override_bin.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
            override_bin.chmod(override_bin.stat().st_mode | stat.S_IXUSR)
            self.assertEqual(
                voice.dictate_helper_path(
                    platform="darwin", binary=str(binary),
                    environ={"ANGELO_DICTATE_HELPER": str(override_bin)},
                ),
                str(override_bin),
            )
            # Non-macOS never discovers the macOS Contents/Helpers binary,
            # but discovers their own platform Helpers/angelo_dictate[.exe] when bundled!
            self.assertIsNone(voice.dictate_helper_path(platform="win32", binary=str(binary), environ={}))
            self.assertIsNone(voice.dictate_helper_path(platform="linux", binary=str(binary), environ={}))

            win_dir = root / "AngeloWin"
            win_bin = win_dir / "Angelo.exe"
            win_helper = win_dir / "Helpers" / "angelo_dictate.exe"
            win_helper.parent.mkdir(parents=True)
            win_bin.write_bytes(b"exe")
            win_helper.write_bytes(b"MZ")
            self.assertEqual(
                voice.dictate_helper_path(platform="win32", binary=str(win_bin), environ={}),
                str(win_helper),
            )
            win_info = voice.dictation_backend(platform="win32", binary=str(win_bin), environ={})
            self.assertEqual(win_info["mode"], "windows_on_device_helper")
            self.assertTrue(win_info["on_device"])
            self.assertTrue(win_info["available"])

            lin_dir = root / "AngeloLinux"
            lin_bin = lin_dir / "angelo"
            lin_helper = lin_dir / "Helpers" / "angelo_dictate"
            lin_helper.parent.mkdir(parents=True)
            lin_bin.write_bytes(b"elf")
            lin_helper.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            lin_helper.chmod(lin_helper.stat().st_mode | stat.S_IXUSR)
            self.assertEqual(
                voice.dictate_helper_path(platform="linux", binary=str(lin_bin), environ={}),
                str(lin_helper),
            )
            lin_info = voice.dictation_backend(platform="linux", binary=str(lin_bin), environ={})
            self.assertEqual(lin_info["mode"], "linux_on_device_helper")
            self.assertTrue(lin_info["on_device"])
            self.assertTrue(lin_info["available"])

    def test_honest_cross_platform_dictation_status_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder) / "Angelo.app"
            binary = app / "Contents" / "MacOS" / "Angelo"
            helper = app / "Contents" / "Helpers" / "angelo_dictate"
            binary.parent.mkdir(parents=True)
            helper.parent.mkdir(parents=True)
            binary.write_bytes(b"bin")
            helper.write_text("#!/bin/sh\n", encoding="utf-8")
            helper.chmod(helper.stat().st_mode | stat.S_IXUSR)

            mac_bundled = voice.dictation_backend(platform="darwin", binary=str(binary), environ={})
            self.assertEqual(mac_bundled["mode"], "macos_on_device_helper")
            self.assertTrue(mac_bundled["on_device"])
            self.assertTrue(mac_bundled["available"])
            self.assertIn("macOS Speech", voice.dictation_status_text(platform="darwin", binary=str(binary), environ={}))

            # macOS without bundled helper transparently mentions System Dictation & Helpers/angelo_dictate.
            with mock.patch.object(voice, "dictate_helper_path", return_value=None):
                mac_sys = voice.dictation_backend(platform="darwin", binary=str(binary), environ={})
                self.assertEqual(mac_sys["mode"], "macos_system_dictation")
                self.assertTrue(mac_sys["on_device"])
                self.assertIn("Helpers/angelo_dictate", mac_sys["status"])

            # Windows and Linux honestly report cloud STT fallback status (never claiming on-device macOS Speech).
            for plat in ("win32", "linux"):
                unconf = voice.dictation_backend(platform=plat, cloud_stt_configured=False)
                self.assertEqual(unconf["mode"], "cloud_stt_unconfigured")
                self.assertFalse(unconf["on_device"])
                self.assertFalse(unconf["available"])
                self.assertIn("cloud speech-to-text", unconf["status"].lower())

                conf = voice.dictation_backend(platform=plat, cloud_stt_configured=True)
                self.assertEqual(conf["mode"], "cloud_stt_fallback")
                self.assertFalse(conf["on_device"])
                self.assertTrue(conf["available"])
                self.assertIn("cloud speech-to-text", conf["status"].lower())

    def test_macos_packaging_wires_dictate_helper_and_swift_compiles_cleanly(self):
        swift_src = ROOT / "scripts/angelo/macos/angelo_dictate.swift"
        build_sh = ROOT / "scripts/angelo/macos/build_dictate_helper.sh"
        release_sh = ROOT / "scripts/angelo/build_release_macos.sh"
        self.assertTrue(swift_src.is_file())
        self.assertTrue(build_sh.is_file())
        self.assertIn("build_dictate_helper.sh", release_sh.read_text(encoding="utf-8"))
        self.assertIn("Contents/Helpers/angelo_dictate", release_sh.read_text(encoding="utf-8"))

        if sys.platform == "darwin" and os.access("/usr/bin/swiftc", os.X_OK):
            with tempfile.TemporaryDirectory() as out_dir:
                out_bin = Path(out_dir) / "angelo_dictate"
                proc = subprocess.run(
                    ["/usr/bin/swiftc", "-O", "-warnings-as-errors",
                     "-framework", "Foundation", "-framework", "AVFoundation", "-framework", "Speech",
                     "-o", str(out_bin), str(swift_src)],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
                probe = voice.probe_dictation_helper(str(out_bin))
                self.assertEqual(probe.get("event"), "probe")
                import json
                expected_ver = json.loads((ROOT / "scripts/modules/angelo_identity.json").read_text(encoding="utf-8"))["version"]["label"]
                self.assertEqual(probe.get("version"), expected_ver)
                self.assertIn("on_device", probe)
                self.assertIn("available", probe)


if __name__ == "__main__":
    unittest.main()
