# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for default project folder, per-project override, missing external drive pause, full render paths,
and duplicate render detection (View progress / Open existing result + explicit force_new choice)."""

import suite_isolation  # noqa: F401
import angelo_guard_twin  # noqa: E402

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    approvals,
    file_place,
    grant_guard,
    job_approvals,
    job_host,
    job_spec,
    project_folder,
    providers_page_model,
    ui_text,
)
from angelo_agent.job_store import JobStore, new_record  # noqa: E402


class Translated:
    def __enter__(self):
        self.saved = dict(ui_text._pgettext)
        mark = lambda message, context=None: "‹" + message + "›"  # noqa: E731
        ui_text._pgettext.update(iface=mark, tip=mark, rpt=mark)

    def __exit__(self, *_):
        ui_text._pgettext.clear()
        ui_text._pgettext.update(self.saved)


class ProjectFolderAndRenderPathsTests(unittest.TestCase):
    def setUp(self):
        angelo_guard_twin.strict_for(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.ssd = self.base / "ExternalSSD" / "Projects"
        self.ssd.mkdir(parents=True)
        self.override_dir = self.base / "ClientJob"
        self.override_dir.mkdir(parents=True)
        self.blend_dir = self.base / "SavedBlend"
        self.blend_dir.mkdir(parents=True)
        self.appdata = self.base / "AppData" / "Angelo" / "workspace"
        self.appdata.mkdir(parents=True)

    def test_workspace_resolution_priority_for_unsaved_saved_and_override(self):
        # 1. Unsaved scene + default project folder -> uses external SSD instead of AppData!
        r1 = project_folder.resolve_workspace(
            blend_path="", project_override="", default_folder=str(self.ssd), chat_workspace=self.appdata,
        )
        self.assertTrue(r1.available)
        self.assertEqual(r1.source, "default_project")
        self.assertEqual(r1.root, self.ssd.resolve())

        # 2. Saved .blend + default project folder -> uses saved .blend's folder
        r2 = project_folder.resolve_workspace(
            blend_path=str(self.blend_dir / "scene.blend"),
            project_override="", default_folder=str(self.ssd), chat_workspace=self.appdata,
        )
        self.assertTrue(r2.available)
        self.assertEqual(r2.source, "blend")
        self.assertEqual(r2.root, self.blend_dir.resolve())

        # 3. Per-project override beats both saved .blend and default project folder
        r3 = project_folder.resolve_workspace(
            blend_path=str(self.blend_dir / "scene.blend"),
            project_override=str(self.override_dir), default_folder=str(self.ssd), chat_workspace=self.appdata,
        )
        self.assertTrue(r3.available)
        self.assertEqual(r3.source, "override")
        self.assertEqual(r3.root, self.override_dir.resolve())

        # 4. Unsaved scene with NO default project folder -> falls back to chat workspace
        r4 = project_folder.resolve_workspace(
            blend_path="", project_override="", default_folder="", chat_workspace=self.appdata,
        )
        self.assertTrue(r4.available)
        self.assertEqual(r4.source, "chat")
        self.assertEqual(r4.root, self.appdata)

    def test_unavailable_external_drive_pauses_and_never_silently_uses_appdata(self):
        missing_ssd = "/Volumes/Disconnected_Angelo_Test_SSD_9999/Projects"
        res = project_folder.resolve_workspace(
            blend_path="", project_override="", default_folder=missing_ssd, chat_workspace=self.appdata,
            platform="darwin",
        )
        self.assertFalse(res.available)
        self.assertEqual(res.source, "default_project")
        self.assertEqual(res.reason, "drive_unavailable")

        # Job admission must pause with CHECK_FAILED + folder_unavailable (never save to AppData!)
        with self.assertRaises(job_spec.JobRequestError) as ctx:
            project_folder.require_available_for_job(res)
        self.assertEqual(ctx.exception.code, "CHECK_FAILED")
        self.assertEqual(ctx.exception.details["reason"], "folder_unavailable")
        self.assertEqual(ctx.exception.details["unavailable_reason"], "drive_unavailable")
        self.assertIn("AppData", str(ctx.exception))

        # Symlink configured folder is also refused
        sym = self.base / "link_proj"
        os.symlink(self.ssd, sym)
        res_sym = project_folder.check_available(str(sym))
        self.assertFalse(res_sym.available)
        self.assertEqual(res_sym.reason, "symlink_refused")

    def test_approval_card_shows_full_paths_for_intermediate_frames_and_final_video(self):
        facts = {
            "engine": "CYCLES",
            "resolution": [1920, 1080],
            "samples": 64,
            "frames": [1, 825],
            "video": {"file": "turntable.mp4", "codec": "H.264", "fps": 30.0},
            "outputs": [{"file": "frame_####.png"}],
        }
        full = project_folder.render_output_paths(
            self.ssd, "renders/turntable", facts, kind="RENDER_ANIMATION",
            request={"kind": "RENDER_ANIMATION", "output": "renders/turntable", "format": "MP4"},
        )
        self.assertEqual(full["frames_path"], str(self.ssd / "renders" / "turntable" / "frame_####.png"))
        self.assertEqual(full["video_path"], str(self.ssd / "renders" / "turntable" / "turntable.mp4"))

        # Merge into Precondition.shown -> review_arguments -> job_approvals.message
        prec = job_host.Precondition(("scene", "{}", json.dumps(facts)))
        prec.shown = {"full_paths": full, "workspace_source": "default_project"}
        call = SimpleNamespace(
            name="angelo_job_start",
            arguments={"kind": "RENDER_ANIMATION", "output": "renders/turntable", "format": "MP4"},
            precondition=prec,
        )
        msg = approvals.approval_message("angelo_job_start", approvals.review_arguments(call))
        self.assertIn("Writes renders/turntable in your default project folder", msg["body"])
        self.assertIn("Intermediate frames: " + full["frames_path"], msg["body"])
        self.assertIn("Final video: " + full["video_path"], msg["body"])

        # Every prose line remains translatable! (Raw filename entries from _output_lines are data-only.)
        with Translated():
            tmsg = approvals.approval_message("angelo_job_start", approvals.review_arguments(call))
        self.assertTrue(all("‹" in line for line in tmsg["body"].split("\n") if line != "frame_####.png"))

    def test_duplicate_running_and_finished_renders_require_explicit_choice(self):
        store = JobStore(self.base / "jobs")
        req = job_spec.validate_job("angelo_job_start", {
            "kind": "RENDER_ANIMATION", "output": "renders/turntable",
            "frame_start": 1, "frame_end": 825, "format": "MP4",
        })
        facts = {"engine": "CYCLES", "resolution": [1920, 1080], "samples": 64, "frames": [1, 825],
                 "video": {"file": "turntable.mp4", "codec": "H.264", "fps": 30.0}}
        sig = project_folder.render_signature(req, facts, self.ssd, blend_path="", scene_name="Scene")
        self.assertIsNotNone(sig)

        # 1. Identical render is currently running -> pauses with View progress
        running = new_record("j4", "chat", "c1", req, now=100.0)
        running["status"] = "running"
        running["progress"] = 0.42
        running["detail"].update(facts, render_signature=sig, frames_done=346, frames_total=825)
        store.add(running)

        found_running = project_folder.find_existing_render(store.records, sig)
        self.assertEqual(found_running["state"], "running")
        self.assertEqual(found_running["job"], "j4")
        self.assertEqual(found_running["action_label"], "View progress")
        err_run = project_folder.duplicate_render_error(found_running)
        self.assertEqual(err_run.code, "CHECK_FAILED")
        self.assertEqual(err_run.details["action"], "view_progress")
        self.assertIn("View progress", str(err_run))
        self.assertIn("force_new=true", str(err_run))

        # 2. Identical render already finished -> pauses with Open existing result
        running["status"] = "done"
        running["ended"] = 500.0
        found_done = project_folder.find_existing_render(
            store.records, sig, output_exists=lambda _r: True,
            published_path=lambda _r: self.ssd / "renders" / "turntable",
        )
        self.assertEqual(found_done["state"], "done")
        self.assertEqual(found_done["job"], "j4")
        self.assertEqual(found_done["action_label"], "Open existing result")
        err_done = project_folder.duplicate_render_error(found_done)
        self.assertEqual(err_done.details["action"], "open_existing")
        self.assertIn("Open existing result", str(err_done))

        # 3. If the old output was deleted, duplicate check does NOT block a fresh render
        self.assertIsNone(project_folder.find_existing_render(store.records, sig, output_exists=lambda _r: False))

        # 4. Explicit force_new=True passes validation and surfaces notice on approval card
        req_forced = job_spec.validate_job("angelo_job_start", {
            "kind": "RENDER_ANIMATION", "output": "renders/turntable",
            "frame_start": 1, "frame_end": 825, "format": "MP4", "force_new": True,
        })
        self.assertTrue(req_forced["force_new"])
        self.assertEqual(
            project_folder.render_signature(req_forced, facts, self.ssd, blend_path="", scene_name="Scene"), sig,
        )
        msg = job_approvals.message("angelo_job_start", {
            "kind": "RENDER_ANIMATION", "output": "renders/turntable", "force_new": True,
            "_facts": {**facts, "existing_render": found_done},
        })
        self.assertIn("Open existing result", msg["body"])
        self.assertIn("j4", msg["body"])

    def test_preferences_row_and_widening_guard(self):
        self.assertIn("default_project_folder", grant_guard.WIDENING)
        prefs_unset = SimpleNamespace(default_project_folder="")
        row_unset = project_folder.preferences_row(prefs_unset)
        self.assertEqual(row_unset["name"], "Default project folder")
        self.assertEqual(row_unset["buttons"][0][1], "choose_default_project_folder")

        prefs_set = SimpleNamespace(default_project_folder=str(self.ssd))
        row_set = project_folder.preferences_row(prefs_set)
        self.assertIn(str(self.ssd), row_set["lines"])
        self.assertEqual([b[1] for b in row_set["buttons"]],
                         ["choose_default_project_folder", "clear_default_project_folder"])
        self.assertNotIn("facts", row_set)

        prefs_missing = SimpleNamespace(default_project_folder="/Volumes/Disconnected_Angelo_Test_SSD_9999/Projects")
        row_missing = project_folder.preferences_row(prefs_missing)
        self.assertTrue(any(tone == "amber" for _, _, tone in row_missing.get("facts", ())))

        # Companion per-project override row
        ov_unset = project_folder.project_override_row("", blend_path="")
        self.assertEqual(ov_unset["name"], "This project's save folder")
        self.assertEqual([b[1] for b in ov_unset["buttons"]], ["choose_project_folder"])
        ov_set = project_folder.project_override_row(str(self.override_dir), blend_path=str(self.blend_dir / "a.blend"))
        self.assertEqual([b[1] for b in ov_set["buttons"]], ["choose_project_folder", "clear_project_folder"])

    def test_unnamed_animation_uses_frame_prefix_not_bare_hashes(self):
        facts = {
            "engine": "CYCLES",
            "resolution": [1920, 1080],
            "samples": 64,
            "frames": [1, 120],
            "video": {"file": "turntable.mp4", "codec": "H.264", "fps": 24.0},
        }
        full = project_folder.render_output_paths(
            self.ssd, "renders/turntable", facts, kind="RENDER_ANIMATION",
            request={"kind": "RENDER_ANIMATION", "output": "renders/turntable", "format": "MP4"},
        )
        self.assertTrue(full["frames_path"].endswith("frame_####.png"), full["frames_path"])
        self.assertTrue(full["video_path"].endswith("turntable.mp4"), full["video_path"])

    def test_windows_drive_root_normalization_and_policy_fail_closed(self):
        self.assertEqual(project_folder.normalize_chosen_directory("E:\\", platform="win32"), "E:\\")
        self.assertEqual(project_folder.normalize_chosen_directory("E:/", platform="win32"), "E:\\")
        self.assertEqual(project_folder.normalize_chosen_directory("\\\\nas\\renders\\", platform="win32"), "\\\\nas\\renders\\")
        self.assertEqual(project_folder.normalize_chosen_directory("/Users/alice/Projects/"), "/Users/alice/Projects")

        # policy_deny_read exception must fail closed (never allow silently)
        from angelo_agent import policy_deny_read
        with patch.object(policy_deny_read, "denies", side_effect=RuntimeError("policy boom")):
            res = project_folder.check_available(str(self.ssd))
        self.assertFalse(res.available)
        self.assertEqual(res.reason, "policy_check_failed")

    def test_scene_camera_fps_edit_changes_render_signature(self):
        req = job_spec.validate_job("angelo_job_start", {
            "kind": "RENDER_ANIMATION", "output": "renders/shot", "frame_start": 1, "frame_end": 50, "format": "MP4",
        })
        f24 = {"engine": "CYCLES", "resolution": [1280, 720], "samples": 32, "frames": [1, 50],
               "video": {"file": "shot.mp4", "codec": "H.264", "fps": 24.0}}
        f60 = {**f24, "video": {"file": "shot.mp4", "codec": "H.264", "fps": 60.0}}
        s1 = project_folder.render_signature(req, f24, self.ssd, scene_name="Scene", scene_fingerprint="cam_a")
        s2 = project_folder.render_signature(req, f60, self.ssd, scene_name="Scene", scene_fingerprint="cam_a")
        s3 = project_folder.render_signature(req, f24, self.ssd, scene_name="Scene", scene_fingerprint="cam_b")
        self.assertNotEqual(s1, s2)
        self.assertNotEqual(s1, s3)

        # scene_render_fingerprint changes when camera moves
        cam = SimpleNamespace(name="Camera", location=(0.0, -5.0, 2.0), rotation_euler=(1.2, 0.0, 0.0), data=SimpleNamespace(lens=50.0))
        scene = SimpleNamespace(name="Scene", frame_current=1, camera=cam, world=None, objects=[cam],
                                render=SimpleNamespace(fps=24, fps_base=1.0))
        fp1 = project_folder.scene_render_fingerprint(scene, still=True)
        cam.location = (1.0, -5.0, 2.0)
        fp2 = project_folder.scene_render_fingerprint(scene, still=True)
        self.assertNotEqual(fp1, fp2)

    def test_live_mid_session_unplug_blocks_jobs_web_exports_and_file_tools(self):
        from angelo_agent.refusal_codes import RefusalError

        removable = self.base / "RemovableSSD" / "Proj"
        removable.mkdir(parents=True)
        res = project_folder.resolve_workspace(
            blend_path="", project_override="", default_folder=str(removable), chat_workspace=self.appdata,
        )
        self.assertTrue(res.available)
        ctrl = SimpleNamespace(
            project_folder_resolution=res,
            files=SimpleNamespace(root=res.root, excluded=()),
        )
        # Available right now
        project_folder.require_available_workspace(ctrl)
        project_folder.require_available_workspace(ctrl, as_refusal=True)

        # Simulate mid-session unplug (folder disappears)
        removable.rmdir()
        with self.assertRaises(job_spec.JobRequestError) as jctx:
            project_folder.require_available_workspace(ctrl)
        self.assertEqual(jctx.exception.details["reason"], "folder_unavailable")
        self.assertNotIn(str(self.base), str(jctx.exception))

        # Refusal mode (used by web_host, engine_check_host, and FILE_TOOLS) also refuses without leaking paths
        with self.assertRaises(RefusalError) as wctx:
            project_folder.require_available_workspace(ctrl, as_refusal=True)
        self.assertEqual(wctx.exception.code, "CHECK_FAILED")
        self.assertNotIn(str(self.base), str(wctx.exception))

    def test_consent_guarded_project_folder_store_rejects_tampering(self):
        from angelo_agent import project_folder_store

        state_dir = self.base / "state_pf"
        state_dir.mkdir()
        project_folder_store.reset_for_tests()
        st = project_folder_store.store(state_dir)

        # Outside a human click/grant scope, widening MUST be refused!
        with self.assertRaises(PermissionError):
            st.set_default(self.ssd)

        angelo_guard_twin.press("angelo.choose_default_project_folder", "")
        angelo_guard_twin.grant("angelo.choose_default_project_folder", "", st.set_default, self.ssd)
        angelo_guard_twin.press("angelo.choose_project_folder", "")
        angelo_guard_twin.grant(
            "angelo.choose_project_folder", "", st.set_override, self.override_dir,
            blend_path=str(self.blend_dir / "hero.blend"),
        )

        self.assertEqual(Path(st.get_default()), self.ssd.resolve())
        self.assertEqual(Path(st.get_override(blend_path=str(self.blend_dir / "hero.blend"))), self.override_dir.resolve())

        # Reloading from disk verifies C ledger cleanly
        project_folder_store.reset_for_tests()
        st2 = project_folder_store.store(state_dir)
        self.assertEqual(Path(st2.get_default()), self.ssd.resolve())

        # Tampering with in-memory record (pointing to another folder without C ledger match) fails closed!
        st2._default["real"] = str(self.blend_dir.resolve())
        self.assertEqual(st2.get_default(), "")

        # Clearing revokes cleanly
        st2.clear_default()
        st2.clear_override(blend_path=str(self.blend_dir / "hero.blend"))
        self.assertEqual(st2.get_override(blend_path=str(self.blend_dir / "hero.blend")), "")
        project_folder_store.reset_for_tests()

    def test_clickable_approval_card_buttons_for_render_and_duplicates(self):
        from angelo_agent import chat_cards

        ctrl = SimpleNamespace(
            offers_session_allow=lambda _c: False,
            offers_remember_script=lambda _c: False,
            offers_always_allow=lambda _c: False,
        )
        # Running duplicate -> View progress + Change folder…
        p_run = job_host.Precondition(("s", "{}", "{}"))
        p_run.shown = {"existing_render": {"state": "running", "job": "j4", "progress": 0.4}}
        c_run = SimpleNamespace(name="angelo_job_start", arguments={"kind": "RENDER_ANIMATION", "output": "renders/t"}, precondition=p_run)
        btns_run = chat_cards.always_allow_button(ctrl, c_run)
        self.assertEqual([(b[0], b[1], b[2]) for b in btns_run], [
            ("job_view_progress", "View progress", "j4"),
            ("job_choose_folder", "Change folder…", ""),
        ])

        # Finished duplicate -> Open existing result + Change folder…
        p_done = job_host.Precondition(("s", "{}", "{}"))
        p_done.shown = {"existing_render": {"state": "done", "job": "j4"}}
        c_done = SimpleNamespace(name="angelo_job_start", arguments={"kind": "RENDER_ANIMATION", "output": "renders/t"}, precondition=p_done)
        btns_done = chat_cards.always_allow_button(ctrl, c_done)
        self.assertEqual([(b[0], b[1], b[2]) for b in btns_done], [
            ("job_open", "Open existing result", "j4"),
            ("job_choose_folder", "Change folder…", ""),
        ])

    def test_all_four_file_place_sentences_distinguish_override_and_default_project(self):
        for kind, needle in (
            ("override", "this project's custom save folder"),
            ("default_project", "your default project folder"),
            ("blend", "your .blend file's folder"),
            ("chat", "this chat's own folder"),
        ):
            with patch.object(file_place, "place_kind", return_value=kind):
                msg_w = file_place.approval_message("angelo_write_file", {"path": "notes.txt", "content": "hi"})
                msg_d = file_place.approval_message("angelo_delete_file", {"path": "notes.txt"})
                self.assertIn(needle, msg_w["body"])
                self.assertIn(needle, msg_d["body"])


if __name__ == "__main__":
    unittest.main()
