# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Export routing, closed results and staging with a stand-in Blender."""

import suite_isolation  # noqa: F401

import errno
import hashlib
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from functools import wraps
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from host_test_policy import environment_skip
import file_times  # A stamp put back exactly, or an error (file_times.py).

ADDONS = Path(__file__).resolve().parents[3] / "scripts/addons_core"


def isolated_confinement(test):
    """Install Python's permanent audit hook only in a process dedicated to this case."""
    @wraps(test)
    def run(self):
        selector = f"{type(self).__name__}.{test.__name__}"
        if __name__ == "__main__" and sys.argv[1:] == [selector]:
            return test(self)
        child = subprocess.run([sys.executable, str(Path(__file__).resolve()), selector],
                               capture_output=True, text=True, timeout=60)
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
    return run


class RoutesTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(sys, "path", [str(ADDONS), *sys.path]))
        from blender_stand_in import StandIn
        modules = self.enterContext(StandIn(("engine_check_host", "engine_export", "engine_export_card",
                                             "engine_export_files", "web_host", "owned_paths", "script_confinement",
                                             "files", "private_roots")))
        bpy = sys.modules["bpy"]
        context = SimpleNamespace(mode="OBJECT", temp_override=lambda **_: nullcontext())
        self.enterContext(mock.patch.object(bpy, "context", context))
        self.enterContext(mock.patch.object(bpy.app, "background", True))
        self.engine, self.export = modules["engine_check_host"], modules["engine_export"]
        self.card, self.files, self.web = modules["engine_export_card"], modules["engine_export_files"], modules["web_host"]
        self.owned, self.confinement = modules["owned_paths"], modules["script_confinement"]
        if not self.files.cf.anchored_files_supported():
            self.skipTest(environment_skip("This platform has no descriptor-relative file tools"))
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.directory / "project"
        self.project.mkdir()
        (self.project / "scene.blend").touch()
        self.scratch = self.directory / "private"
        self.scratch.mkdir()
        self.request = {"target": "UNITY", "format": "FBX", "output": "deliveries/scene.fbx"}
        self.controller = SimpleNamespace(files=modules["files"].FileWorkspace(self.project))
        self.window = SimpleNamespace(scene=object(), view_layer=object())
        self.enterContext(mock.patch.object(self.engine, "_link_params", return_value=None))
        self.enterContext(mock.patch.object(modules["private_roots"], "scratch_root", return_value=self.scratch))

    def _guard_after_script(self):
        self.confinement.install(private=(str(self.scratch),))
        namespace = {}
        self.confinement.run_confined("confined = True", namespace)
        self.assertTrue(namespace["confined"])

        # Stand in for C's writer authority while the actual Python hook protects the stage from scripts.
        staging = {}
        writer_staging = self.owned.writer_staging

        def register(path, descriptor, add, *, adopt=False, retire=False):
            allowed = writer_staging(path, descriptor, add, adopt=adopt, retire=retire)
            if allowed and descriptor is not None:
                if add and not adopt:
                    staging[Path(path)] = descriptor
                elif not add:
                    staging.pop(Path(path), None)
            return allowed

        def may_write(name):
            path = Path(name)
            return path.is_relative_to(self.scratch) or any(
                path.is_relative_to(folder) and os.path.samestat(folder.lstat(), os.fstat(descriptor))
                for folder, descriptor in staging.items())

        self.enterContext(mock.patch.object(self.owned, "writer_staging", side_effect=register))
        self.enterContext(mock.patch.object(self.owned, "_MAY_WRITE", side_effect=may_write))

    def _engine_report(self, path):
        with self.files.witness_readback(path, Path(path).stat().st_size):
            pass  # This fixture stands in for the comparison over the unchanged file.
        return {"target": "UNITY", "format": "FBX", "verified": True, "verdict": "clean",
                "preflight": {"target": "UNITY", "format": "FBX", "findings": [], "counts": {}},
                "readback": {"findings": [], "importer": "PYTHON", "ms": 10, "clips": []}}

    def _checked_write(self, path):
        path = Path(self.owned.require_writable(path))
        self.assertTrue(path.is_relative_to(self.scratch))
        with self.assertRaises(self.confinement.ScriptConfined):
            self.confinement.run_confined("open(output, 'wb')", {"output": str(path)})
        path.write_bytes(b"complete")
        return path

    @isolated_confinement
    def test_approved_engine_export_after_confined_script_publishes_checked_bytes(self):
        from angelo_agent import engine_preflight
        self._guard_after_script()
        target = self.project / self.request["output"]
        target.parent.mkdir()
        target.write_bytes(b"existing")

        def export(window, path, request, params):
            self._checked_write(path)
            return self._engine_report(path)

        with mock.patch.object(self.export, "export", side_effect=export), \
                mock.patch.object(engine_preflight, "for_agent", side_effect=dict):
            result = self.engine._export(self.controller, None, self.request)
        self.assertTrue(result["published"] and result["verified"])
        self.assertEqual(target.read_bytes(), b"existing")
        self.assertEqual((self.project / result["output"]).read_bytes(), b"complete")
        self.assertNotIn(str(self.directory), json.dumps(result))

    @isolated_confinement
    def test_approved_web_export_after_confined_script_starts_snapshot_with_published_path(self):
        self._guard_after_script()

        def pending(_window, _scene, _view_layer, path, _request, *, preflight):
            self._checked_write(path)
            return SimpleNamespace(step=lambda: {"preflight": {"findings": []},
                                                  "_readback": {"source": {}, "merged": False}})

        def start_readback(_controller, path, _written, _source, _merged):
            self.assertEqual(Path(path).read_bytes(), b"complete")
            return "running", 11

        with mock.patch.object(self.web.web_export, "pending_export", side_effect=pending), \
                mock.patch.object(self.web.web_export, "for_agent", side_effect=dict), \
                mock.patch("angelo_agent.web_readback.start", side_effect=start_readback) as start:
            result = self.web._export(self.controller, self.window, {"output": "web/scene.glb"})
        path = self.project / result["output"]
        self.assertEqual(path.read_bytes(), b"complete")
        start.assert_called_once_with(self.controller, str(path), result["output"], {}, False)
        self.assertEqual((result["preflight"]["readback"], result["preflight"]["readback_revision"]), ("running", 11))

    @isolated_confinement
    def test_staging_directory_refuses_confined_writes(self):
        from angelo_agent.job_outputs import Staging
        self._guard_after_script()
        staging = Staging(self.project, self.project / "render" / "shot.png", "still").create()
        try:
            with self.assertRaises(self.confinement.ScriptConfined):
                self.confinement.run_confined("open(output, 'wb')", {"output": str(staging.path / "shot.png")})
        finally:
            staging.close()

    def test_engine_failures_report_only_closed_reasons_and_relative_receipts(self):
        from angelo_agent import activity_text, engine_preflight
        from angelo_agent.engine_export_errors import REASONS
        from angelo_agent.refusal_codes import CODES
        from angelo_agent.job_outputs import Staging
        error = OSError(5, f"writer diagnostic {Path.home()} {self.project}", str(self.scratch / "stage" / "raw.fbx"))

        def write(window, path, request, params):
            Path(path).write_bytes(b"file")
            return self._engine_report(path)

        for phase, target, method in (("prepare", self.files.StagedExport, "create"), ("write", self.export, "export"),
                                      ("publish", Staging, "publish_file"), ("report", self.export, "for_agent")):
            with self.subTest(phase=phase):
                with mock.patch.object(self.export, "export", side_effect=write), \
                        mock.patch.object(target, method, side_effect=error):
                    result = self.engine._export(self.controller, None, self.request)
                self.assertIn(result["error_code"], CODES)
                self.assertEqual(result["phase"], phase)
                self.assertEqual(result["published"], phase == "report")
                self.assertEqual(result["verified"], True if phase == "report" else "skipped")
                if result["published"]:
                    self.assertEqual((self.project / result["output"]).read_bytes(), b"file")
                card = self.card.from_step(result, None, self.controller)
                shown = json.dumps(result) + card.text()
                for hidden in (str(Path.home()), str(self.project), str(self.scratch), "writer diagnostic"):
                    self.assertNotIn(hidden, shown)
                with mock.patch.object(activity_text, "iface_", side_effect=lambda msg: "translated " + msg):
                    self.assertEqual(activity_text.refusal(result["error"]), "translated " + REASONS[phase])

        with mock.patch.object(self.export, "export", side_effect=write), \
                mock.patch.object(engine_preflight, "for_agent", side_effect=dict):
            result = self.engine._export(self.controller, None, self.request)
        self.assertTrue(result["published"])

    def test_cleanup_failure_keeps_the_verified_publication_receipt(self):
        from angelo_agent import step_reports

        def write(_window, path, _request, _params):
            Path(path).write_bytes(b"file")
            return self._engine_report(path)

        parent = self.project / "deliveries"
        with mock.patch.object(self.export, "export", side_effect=write), self._late_staging_entry():
            result = self.engine._export(self.controller, None, self.request)
        self.assertTrue(result["published"] and result["verified"])
        self.assertEqual(result["phase"], "cleanup")
        self.assertEqual(result["error_code"], "CLEANUP_FAILED")
        self.assertEqual((self.project / result["output"]).read_bytes(), b"file")
        self.assertEqual(len(list(parent.glob(".angelo-job-*/late.glb"))), 1)
        row = {"tool": "angelo_engine_export", "call_id": "write", "status": "failed", "result": result}
        self.assertEqual(step_reports.card_name(row), "engine_export_card")
        card = self.card.from_step(result, None, self.controller)
        self.assertNotIn(str(self.scratch), json.dumps(result) + card.text())

    def test_failed_installed_verification_reports_an_unconfirmed_rollback(self):
        from angelo_agent.engine_export_errors import REASONS

        cf = self.files.cf
        link_into = cf.link_into

        def write(_window, path, _request, _params):
            Path(path).write_bytes(b"checked export")
            return self._engine_report(path)

        for fault, code, output, copy in (("entry_info", errno.EIO, "deliveries/car.fbx", False),
                                          ("remove_entry", errno.EACCES, "releases/city park.glb", False),
                                          ("entry_info", errno.ENOENT, "packages/sign.fbx", True),
                                          (None, None, "deliveries/ship.glb", False)):
            with self.subTest(fault=fault, output=output, copy=copy):
                requested = self.project / output
                requested.parent.mkdir(exist_ok=True)
                requested.write_bytes(b"prior asset")
                installed, failed, copied = None, [], False
                request = dict(self.request, output=output, target="GODOT", format=requested.suffix[1:].upper())

                def fail_verification(_folder, name, _descriptor, _digest, *, links):
                    nonlocal installed
                    installed = requested.with_name(name)
                    raise OSError(errno.EIO, "Installed-file check failed", str(installed))

                def fail_rollback(folder, name):
                    if installed is not None and name == installed.name:
                        failed.append(name)
                        raise OSError(code, "Rollback interrupted", str(installed))
                    return original(folder, name)

                def transfer(*args):
                    nonlocal copied
                    if copy and not copied:
                        copied = True
                        raise OSError(errno.EXDEV, "Transfer needs a copy")
                    return link_into(*args)

                original = getattr(cf, fault) if fault else None
                injected_fault = mock.patch.object(cf, fault, side_effect=fail_rollback) if fault else nullcontext()
                with (mock.patch.object(self.export, "export", side_effect=write),
                      mock.patch.object(self.files, "_verify_placed", side_effect=fail_verification),
                      mock.patch.object(cf, "link_into", side_effect=transfer), injected_fault,
                      self._counted_rollbacks() as rollbacks):
                    result = self.engine._export(self.controller, None, request)
                self.assertEqual(rollbacks, [{"record_unconfirmed": True}])   # One rollback, never a second pass.
                self.assertIsNotNone(installed)
                self.assertNotEqual(installed, requested)
                self.assertEqual(requested.read_bytes(), b"prior asset")
                self.assertNotIn(str(self.directory), json.dumps(result))
                if fault:
                    # Within that one rollback, a vanished entry (ENOENT) is checked once more (job_output_once.
                    # still_there, 2.2.0 job-publish e5c864e19fc); it is still named as left published below.
                    self.assertEqual(failed, [installed.name] * (2 if code == errno.ENOENT else 1))
                    self.assertEqual(installed.read_bytes(), b"checked export")
                    self.assertIs(result["published"], True)
                    self.assertIs(result["verified"], False)
                    self.assertEqual(result["left_published"], [installed.relative_to(self.project).as_posix()])
                    self.assertNotIn("output", result)
                    self.assertEqual((self.project / result["kept_folder"] / requested.name).read_bytes(),
                                     b"checked export")
                    self.assertEqual((result["phase"], result["error_code"]), ("unpublish_unconfirmed", "CLEANUP_FAILED"))
                    self.assertEqual(result["error"], REASONS["unpublish_unconfirmed"])
                    card = self.card.from_step(result, None, self.controller)
                    self.assertNotIn(self.card.UNPUBLISHED, card.text())
                    self.assertIn(installed.relative_to(self.project).as_posix(), card.text())
                    self.assertNotIn("cleanup_error", result)
                else:
                    self.assertFalse(installed.exists())
                    self.assertFalse(result["published"])
                    self.assertEqual(result["verified"], "skipped")
                    self.assertNotIn("left_published", result)
                    self.assertEqual(result["phase"], "readback_changed")

    def test_unconfirmed_publication_survives_a_staging_cleanup_failure(self):
        from angelo_agent.engine_export_errors import REASONS
        from angelo_agent.job_outputs import STAGING_PREFIX

        cf = self.files.cf
        entry_info, list_names = cf.entry_info, cf.list_names
        cases = (("engine", "models/lamp.fbx", errno.EIO),
                 ("web", "island/shore.glb", errno.EACCES),
                 ("deferred web", "turntables/stone arch.glb", errno.EIO))
        for route, output, fault in cases:
            with self.subTest(route=route):
                requested = self.project / output
                requested.parent.mkdir()
                requested.write_bytes(b"prior asset")
                installed, failures = None, []

                def write(_window, path, *_args):
                    Path(path).write_bytes(b"checked export")
                    return self._engine_report(path)

                def pending(window, _scene, _layer, path, *_args, **_kwargs):
                    steps = iter((False, True) if route == "deferred web" else (True,))
                    return SimpleNamespace(step=lambda: write(window, path) if next(steps) else None)

                def fail_verification(_folder, name, _descriptor, _digest, *, links):
                    nonlocal installed
                    installed = requested.with_name(name)
                    raise OSError(fault, "Installed-file verification interrupted", str(installed))

                def fail_installed_entry(folder, name):
                    if installed is not None and name == installed.name:
                        failures.append("rollback")
                        raise OSError(fault, "Rollback interrupted", str(installed))
                    return entry_info(folder, name)

                def fail_staging_list(folder):
                    if installed is not None:
                        # After the installed entry fails, only the keep decision lists staging.
                        failures.append("staging")
                        raise OSError(fault, "Staging directory unavailable", str(requested.parent))
                    return list_names(folder)

                with (mock.patch.object(self.export, "export", side_effect=write),
                      mock.patch.object(self.web.web_export, "pending_export", side_effect=pending),
                      mock.patch.object(self.files, "_verify_placed", side_effect=fail_verification),
                      mock.patch.object(cf, "entry_info", side_effect=fail_installed_entry),
                      mock.patch.object(cf, "list_names", side_effect=fail_staging_list),
                      mock.patch.object(self.web, "_annotate") as annotate,
                      self._counted_rollbacks() as rollbacks):
                    if route == "engine":
                        result = self.engine._export(self.controller, None, dict(self.request, output=output))
                        receipt = result
                    else:
                        result = self._web_result({"output": output})
                        receipt = result["refusal_details"]

                annotate.assert_not_called()
                self.assertEqual(rollbacks, [{"record_unconfirmed": True}])
                # A staging folder that can't be listed is kept and named, never taken for an empty one and removed
                # (2.2.0 job-publish, job_manager.kept_outputs): one listing, no clean-up attempted or failed.
                self.assertEqual(failures, ["rollback", "staging"])
                self.assertIsNotNone(installed)
                self.assertNotEqual(installed, requested)
                self.assertEqual(requested.read_bytes(), b"prior asset")
                self.assertEqual(installed.read_bytes(), b"checked export")
                self.assertEqual(result["error_code"], "CLEANUP_FAILED")
                self.assertEqual(result["error"], REASONS["unpublish_unconfirmed"])
                self.assertEqual(receipt["phase"], "unpublish_unconfirmed")
                self.assertIs(receipt["published"], True)
                self.assertIs(receipt["verified"], False)
                self.assertNotIn("cleanup_error", receipt)
                self.assertEqual(receipt["left_published"], [installed.relative_to(self.project).as_posix()])
                self.assertNotIn("output", receipt)
                self.assertTrue(receipt["kept_folder"].startswith(
                    requested.parent.relative_to(self.project).as_posix() + "/" + STAGING_PREFIX))
                self.assertEqual((self.project / receipt["kept_folder"] / requested.name).read_bytes(),
                                 b"checked export")   # Kept whole: never deleted.
                self.assertNotIn(str(self.directory), json.dumps(result))

    @contextmanager
    def _counted_rollbacks(self):
        """Every unpublish (rollback) a publication runs, by its keyword arguments."""
        staging = self.files.Staging
        unpublish, calls = staging.unpublish, []

        def counted(publication, **kwargs):
            calls.append(kwargs)
            return unpublish(publication, **kwargs)

        with mock.patch.object(staging, "unpublish", counted):
            yield calls

    def _late_staging_entry(self):
        cf = self.files.cf
        owner = cf if cf._windows_api() is None else self.files.anchored_windows.WindowsDirectory
        remove = owner.remove_entry

        def fill_then_remove(folder, name, **options):
            if name.startswith(".angelo-job-"):
                with cf._private_child(folder, name) as staging:
                    os.close(cf._open_file(staging, "late.glb", os.O_WRONLY | os.O_CREAT | os.O_EXCL))
            return remove(folder, name, **options)  # The directory removal now fails with ENOTEMPTY.

        return mock.patch.object(owner, "remove_entry", new=fill_then_remove)

    def _web_result(self, request):
        from angelo_agent.refusal_codes import RefusalError, error_result
        try:
            result = self.web._export(self.controller, self.window, request)
        except RefusalError as error:
            return error_result(error)
        return result.poll() if hasattr(result, "poll") else result

    def test_web_scratch_creation_failure_never_exposes_its_path(self):
        from angelo_agent import private_roots
        with mock.patch.object(private_roots, "scratch_root", return_value=self.scratch / "missing-root"):
            result = self._web_result({"output": "web/create.glb"})
        self.assertEqual(result["error_code"], "EXPORT_FAILED")
        self.assertNotIn(str(self.scratch), json.dumps(result))
        self.assertFalse(list((self.project / "web").glob(".angelo-job-*")))

    def test_web_immediate_and_pending_failures_close_filesystem_errors_and_keep_receipts(self):
        from angelo_agent import activity_text, chat_rows_under

        for deferred in (False, True):
            for phase in ("write", "publish", "cleanup", "report"):
                with self.subTest(deferred=deferred, phase=phase):
                    parent = self.project / ("%s-%s" % (phase, deferred))
                    request = {"output": parent.name + "/scene.glb"}
                    failure_path = self.scratch / "unavailable" / "secret.glb"

                    def pending(_window, _scene, _layer, path, _request, **_kwargs):
                        steps = iter((None, True) if deferred else (True,))

                        def step():
                            if next(steps) is None:
                                return None
                            if phase == "write":
                                failure_path.read_bytes()  # OS: missing source.
                            if phase != "publish":
                                Path(path).write_bytes(b"web file")
                            return {}

                        return SimpleNamespace(step=step)

                    def summarize(report):
                        if phase == "report":
                            failure_path.read_bytes()  # OS: missing report input after publication.
                        return report

                    context = self._late_staging_entry() if phase == "cleanup" else nullcontext()
                    with mock.patch.object(self.web.web_export, "pending_export", side_effect=pending), \
                            mock.patch.object(self.web.web_export, "for_agent", side_effect=summarize), context:
                        result = self._web_result(request)
                    self.assertEqual(result["error_code"], "CLEANUP_FAILED" if phase == "cleanup" else "EXPORT_FAILED")
                    self.assertNotIn(str(self.scratch), json.dumps(result))
                    self.assertNotIn(str(self.project), json.dumps(result))
                    row = {"role": "activity", "status": "failed", "tool": "angelo_web_export", "result": result}
                    view = SimpleNamespace(wrap=lambda reason, *_args: [reason], _font=0)
                    with mock.patch.object(chat_rows_under, "_view", return_value=view), \
                            mock.patch.object(activity_text, "iface_", side_effect=lambda text: "Translated " + text):
                        payload = chat_rows_under.line(row, 640, 14)
                    self.assertEqual(payload["reason"], ("Translated " + result["error"],))
                    receipt = result.get("refusal_details", {}).get("output")
                    if phase in {"cleanup", "report"}:
                        self.assertEqual(receipt, request["output"])
                        self.assertEqual((self.project / receipt).read_bytes(), b"web file")
                    else:
                        self.assertIsNone(receipt)
                        self.assertFalse((self.project / request["output"]).exists())
                    self.assertEqual(len(list(parent.glob(".angelo-job-*/late.glb"))), int(phase == "cleanup"))

    def test_a_failed_or_skipped_verification_still_has_a_file_and_never_says_it_matches(self):
        from angelo_agent import engine_preflight
        from angelo_agent.engine_export_state import UnsupportedMode
        context = SimpleNamespace(scene=object())
        preflight = {"target": "UNITY", "format": "FBX", "findings": []}
        source_evidence = self.export.SourceEvidence({}, {}, {}, {}, {}, {})

        def write(_window, path, _fmt, _options, _selection):
            return Path(path).write_bytes(b"file"), []   # The byte size and the writer's skipped tracks.

        errors = (OSError(5, "Import failed", str(self.scratch / "raw.fbx")), UnsupportedMode("POSE"))
        for verified, error in zip((False, "skipped"), errors):
            with self.subTest(verified=verified):
                with mock.patch.object(self.export, "preserve", side_effect=lambda *args, **kwargs: nullcontext(context)), \
                        mock.patch.object(self.export, "_source", return_value=source_evidence), \
                        mock.patch.object(self.export, "_write", side_effect=write), \
                        mock.patch.object(self.export.animation, "file_takes", return_value={}), \
                        mock.patch.object(self.export.engine_reimport, "read_back", side_effect=error), \
                        mock.patch.object(self.export, "preset", return_value={}), \
                        mock.patch.object(engine_preflight, "run", return_value=(preflight, {"exported": []}, {})):
                    result = self.engine._export(self.controller, None, self.request)
                self.assertTrue(result["published"])
                self.assertEqual(result["verified"], verified)
                self.assertNotEqual(result["verdict"], "clean")
                card = self.card.from_step(result, None, self.controller)
                self.assertIn(self.card.VERIFICATION[verified], card.text())
                self.assertNotIn(self.card.VERDICT["clean"][1], card.text())
                self.assertNotIn(str(self.scratch), json.dumps(result) + card.text())

    def test_same_size_edit_after_readback_refuses_publication_on_both_routes(self):
        from angelo_agent import engine_preflight
        from angelo_agent.engine_export_errors import ExportFailure, REASONS

        export = self.export.export
        original, modified = b"original asset", b"modified asset"
        scene = SimpleNamespace(render=SimpleNamespace(fps=24, fps_base=1.0))
        context = SimpleNamespace(scene=scene)
        source = self.export.SourceEvidence({}, {}, {}, {}, {}, {})
        data = SimpleNamespace(objects={}, filepath="")
        output = self.project / self.request["output"]
        output.parent.mkdir()
        output.write_bytes(b"existing asset")
        observed = []

        def read(path, *_args, **_kwargs):
            observed.append(Path(path).read_bytes())
            return {}, ({}, {}, {}, {}, {})

        def edit_after_export(window, path, request, *args):
            report = export(window, path, request, *args)
            self.assertIs(report["verified"], True)
            staged = Path(path)
            before = staged.stat()
            staged.write_bytes(modified)
            file_times.set_path_times(staged, ns=(before.st_atime_ns, before.st_mtime_ns))   # Exact, or raises.
            after = staged.stat()
            self.assertEqual((after.st_size, after.st_mtime_ns), (before.st_size, before.st_mtime_ns))
            return report

        with (mock.patch.object(sys.modules["bpy"], "data", data),
              mock.patch.object(self.export, "preserve", side_effect=lambda *a, **k: nullcontext(context)),
              mock.patch.object(self.export, "_source", return_value=source),
              mock.patch.object(self.export, "_write", side_effect=lambda _w, path, *_a: (Path(path).write_bytes(original), [])),
              mock.patch.object(self.export.animation, "file_takes", return_value={}),
              mock.patch.object(self.export.engine_reimport, "read_back", side_effect=read),
              mock.patch.object(engine_preflight, "run", return_value=({"findings": []}, {"exported": []}, {})),
              mock.patch.object(self.export, "export", side_effect=edit_after_export)):
            with self.assertRaises(ExportFailure) as caught:
                self.files.export_chosen(None, output, self.request)
            self.assertEqual((caught.exception.phase, caught.exception.code), ("readback_changed", "EXPORT_FAILED"))
            for copy in (False, True):
                with self.subTest(copy=copy):
                    transfer = (mock.patch.object(self.files.cf, "link_into", side_effect=OSError(errno.EXDEV, "Copy"))
                                if copy else nullcontext())
                    with transfer:
                        result = self.engine._export(self.controller, None, self.request)
                    self.assertEqual(result["phase"], "readback_changed")
                    self.assertEqual(result["error_code"], "EXPORT_FAILED")
                    self.assertEqual(result["error"], REASONS["readback_changed"])
                    self.assertFalse(result["published"])
                    self.assertIsNot(result["verified"], True)
        self.assertEqual(observed, [original] * 3)
        self.assertEqual(output.read_bytes(), b"existing asset")
        self.assertEqual(list(output.parent.iterdir()), [output])

    def test_direct_failed_export_keeps_the_file_in_the_browser_pick(self):
        from angelo_agent.engine_export_errors import ExportFailure
        output = self.project / "selected.fbx"
        output.write_bytes(b"prior file")

        def fail(window, path, request):
            staged = Path(path)
            self.assertTrue(staged.is_relative_to(self.scratch))
            staged.write_bytes(b"incomplete")
            raise OSError(5, "Blender report", path)

        with mock.patch.object(self.export, "export", side_effect=fail):
            with self.assertRaises(ExportFailure) as caught:
                self.files.export_chosen(None, output, self.request)
        self.assertEqual(caught.exception.phase, "write")
        self.assertNotIn(os.fspath(output.parent), str(caught.exception))
        self.assertEqual(output.read_bytes(), b"prior file")
        self.assertFalse(list(output.parent.glob(".angelo-engine-*")))

    def test_operator_translates_verification_failure_after_publication(self):
        from angelo_agent import engine_export_ui
        from angelo_agent.engine_export_errors import ExportFailure, REASONS

        operator = self._browser_operator(self.project / "chosen.fbx")
        failure = ExportFailure("published_unverified", cleanup_error={"staging_cleanup": {}})
        translate = mock.Mock(side_effect=("Translated report", "Translated cleanup"))
        with (mock.patch.object(self.files, "export_chosen", side_effect=failure),
              mock.patch.object(engine_export_ui, "rpt_", translate)):
            self.assertEqual(operator.execute(SimpleNamespace(window=self.window)), {'CANCELLED'})
        self.assertEqual(translate.call_args_list, [mock.call(REASONS["published_unverified"]),
                                                    mock.call(REASONS["staging_cleanup"])])
        operator.report.assert_called_once_with({'ERROR'}, "Translated report Translated cleanup")
        operator._show_report.assert_not_called()

    def test_execute_refuses_a_name_without_the_selected_suffix(self):
        from angelo_agent import engine_export_ui
        from angelo_agent.engine_export_errors import REASONS

        output = self.project / "garden.glb"
        operator = self._browser_operator(output)
        with (mock.patch.object(self.files, "export_chosen") as publish,
              mock.patch.object(engine_export_ui, "rpt_", return_value="Translated report") as translate):
            self.assertEqual(operator.execute(SimpleNamespace(window=self.window)), {'CANCELLED'})
        publish.assert_not_called()
        translate.assert_called_once_with(REASONS["filename"], extension=".fbx")

    def test_keyboard_selection_without_another_check_uses_the_current_filepath(self):
        initial = self.project / "Draft.fbx"
        selected = self.project / "Survey.FBX"
        operator = self._browser_operator(initial)
        context = SimpleNamespace(window=self.window)
        self.assertFalse(operator.check(context))
        operator.filepath = str(selected)
        report = {"verdict": "clean"}
        with mock.patch.object(self.files, "export_chosen", return_value=report) as publish:
            self.assertEqual(operator.execute(context), {'FINISHED'})
        publish.assert_called_once_with(self.window, str(selected),
                                        {"target": "UNITY", "format": "FBX", "selection_only": False})
        operator._show_report.assert_called_once_with(context, report, selected.name, str(selected.parent))

    def _browser_operator(self, output):
        from angelo_agent.engine_export_ui import ANGELO_OT_engine_export
        from qa_operator import stand_in

        return stand_in(ANGELO_OT_engine_export, filepath=str(output), target="UNITY",
                        file_format="FBX", selection_only=False, report=mock.Mock(), _show_report=mock.Mock())

    def _browser_write(self, _window, path, _request):
        Path(path).write_bytes(b"verified")
        return self._engine_report(path)

    def test_browser_refuses_posix_targets_the_effective_user_cannot_write(self):
        from angelo_agent.engine_export_errors import ExportFailure

        if os.name != "posix" or os.geteuid() == 0:
            self.skipTest(environment_skip("This check needs an ordinary POSIX user without root write access"))
        for name, mode in (("pose.fbx", 0o444), ("night view.glb", 0o464)):
            with self.subTest(name=name, mode=oct(mode)):
                output = self.project / name
                output.write_bytes(b"prior asset")
                output.chmod(mode)
                request = dict(self.request, target="GODOT", format=output.suffix[1:].upper())
                with mock.patch.object(self.export, "export", side_effect=self._browser_write):
                    with self.assertRaises(ExportFailure) as caught:
                        self.files.export_chosen(None, output, request)
                self.assertEqual((caught.exception.phase, caught.exception.code), ("destination_write", "READ_ONLY"))
                self.assertEqual(output.read_bytes(), b"prior asset")
                self.assertEqual(stat.S_IMODE(output.stat().st_mode), mode)
                self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_overwrites_a_writable_file_in_a_read_only_posix_directory(self):
        if os.name != "posix" or os.geteuid() == 0:
            self.skipTest(environment_skip("This check needs an ordinary POSIX user subject to directory mode bits"))
        output = self.project / "approved mesh.fbx"
        output.write_bytes(b"prior asset")
        output.chmod(0o600)
        original = output.stat()
        directory_mode = stat.S_IMODE(self.project.stat().st_mode)
        self.project.chmod(0o555)
        try:
            if os.access(self.project, os.W_OK):
                self.skipTest(environment_skip("This process can create files in a mode 0555 directory"))
            with mock.patch.object(self.export, "export", side_effect=self._browser_write):
                report = self.files.export_chosen(None, output, self.request)
            self.assertEqual(report["verdict"], "clean")
            self.assertEqual(output.read_bytes(), b"verified")
            self.assertTrue(os.path.samestat(original, output.stat()))
            self.assertCountEqual(self.project.iterdir(), [output, self.project / "scene.blend"])
        finally:
            self.project.chmod(directory_mode)

    def test_browser_new_name_uses_one_anchored_rename_and_the_umask(self):
        if os.name != "posix":
            self.skipTest(environment_skip("POSIX file modes and process umask do not apply to Windows"))
        cf = self.files.cf
        open_file, read_bytes, rename_at = cf._open_file, self.files._read_bytes, os.rename
        for mask in (0o022, 0o077, 0o002, 0o000, 0o027):
            with self.subTest(umask=oct(mask)):
                output = self.project / "scène dock.fbx"
                expected = 0o666 & ~mask
                observed = []

                def observe_open(folder, name, flags, mode=0o600):
                    staging_create = name.startswith(".angelo-engine-") and flags & os.O_CREAT
                    if staging_create:
                        self.assertTrue(os.path.samestat(os.fstat(folder), self.project.stat()))
                        self.assertEqual(flags, os.O_RDWR | os.O_CREAT | os.O_EXCL)
                    descriptor = open_file(folder, name, flags, mode)
                    if staging_create:
                        observed.append(("create", mode, stat.S_IMODE(os.fstat(descriptor).st_mode)))
                    return descriptor

                def observe_read(descriptor, witness, destination=None):
                    if destination is not None:
                        observed.append(("copy", stat.S_IMODE(os.fstat(destination.fileno()).st_mode)))
                    elif next(self.project.glob(".angelo-engine-*"), None) is not None:
                        observed.append(("verify", stat.S_IMODE(witness.st_mode)))
                    return read_bytes(descriptor, witness, destination)

                def observe_rename(source, target, *, src_dir_fd, dst_dir_fd):
                    self.assertEqual(target, output.name)
                    self.assertEqual(src_dir_fd, dst_dir_fd)
                    self.assertTrue(os.path.samestat(os.fstat(dst_dir_fd), self.project.stat()))
                    self.assertFalse(output.exists())
                    self.assertEqual((self.project / source).read_bytes(), b"verified")
                    observed.append(("rename", stat.S_IMODE((self.project / source).stat().st_mode)))
                    rename_at(source, target, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

                old_mask = os.umask(mask)
                try:
                    with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
                          mock.patch.object(cf, "_open_file", side_effect=observe_open),
                          mock.patch.object(self.files, "_read_bytes", side_effect=observe_read),
                          mock.patch.object(os, "rename", new=observe_rename),
                          mock.patch.object(os, "supports_dir_fd", os.supports_dir_fd | {observe_rename})):
                        self.files.export_chosen(None, output, self.request)
                finally:
                    os.umask(old_mask)
                self.assertEqual(observed, [("create", 0o666, expected), ("copy", 0o600), ("verify", 0o600),
                                            ("rename", expected)])
                self.assertEqual(stat.S_IMODE(output.stat().st_mode), expected)
                self.assertEqual(output.read_bytes(), b"verified")
                output.unlink()
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_new_name_inherits_the_destination_posix_default_acl(self):
        setfacl = shutil.which("setfacl") if sys.platform.startswith("linux") else None
        if setfacl is None:
            self.skipTest(environment_skip("This fixture needs Linux POSIX default ACLs and setfacl"))
        principal = 65534 if self.project.stat().st_uid != 65534 else 65533
        acls = (("owner", "d:u::rwx,d:g::---,d:o::---", 0o600),
                ("named reader", f"d:u::rwx,d:u:{principal}:r--,d:g::---,d:m::r--,d:o::---", 0o640))
        for name, acl, mode in acls:
            with self.subTest(name=name):
                folder = self.project / name
                folder.mkdir()
                added = subprocess.run([setfacl, "-m", acl, str(folder)], capture_output=True, text=True,
                                       env={**os.environ, "LC_ALL": "C"})
                if added.returncode and "not supported" in added.stderr.lower():
                    self.skipTest(environment_skip("The test volume does not support POSIX default ACLs"))
                self.assertEqual(added.returncode, 0, added.stderr)
                reference, output = folder / "ordinary.fbx", folder / "new asset.fbx"
                mask = os.umask(0o022)
                try:
                    reference.touch()
                    with mock.patch.object(self.export, "export", side_effect=self._browser_write):
                        self.files.export_chosen(None, output, self.request)
                finally:
                    os.umask(mask)
                self.assertEqual(stat.S_IMODE(reference.stat().st_mode), mode)
                self.assertEqual(stat.S_IMODE(output.stat().st_mode), mode)
                if name == "named reader":
                    self.assertEqual(os.getxattr(output, "system.posix_acl_access"),
                                     os.getxattr(reference, "system.posix_acl_access"))
                self.assertEqual(output.read_bytes(), b"verified")
                self.assertCountEqual(folder.iterdir(), [output, reference])

    def test_partial_browser_copy_stays_private_when_copy_and_cleanup_fail(self):
        from angelo_agent.engine_export_errors import ExportFailure

        if os.name != "posix":
            self.skipTest(environment_skip("POSIX file modes and process umask do not apply to Windows"))
        output = self.project / "private asset.fbx"
        cf = self.files.cf
        read_bytes, remove_entry = self.files._read_bytes, cf.remove_entry

        def interrupt_copy(descriptor, witness, destination=None):
            if destination is not None:
                destination.write(b"part")
                raise OSError(errno.EIO, "Copy interrupted")
            return read_bytes(descriptor, witness)

        def refuse_cleanup(folder, name):
            if name.startswith(".angelo-engine-"):
                raise OSError(errno.EIO, "Temporary entry unavailable")
            return remove_entry(folder, name)

        old_mask = os.umask(0o022)
        try:
            with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
                  mock.patch.object(self.files, "_read_bytes", side_effect=interrupt_copy),
                  mock.patch.object(cf, "remove_entry", side_effect=refuse_cleanup)):
                with self.assertRaises(ExportFailure) as caught:
                    self.files.export_chosen(None, output, self.request)
        finally:
            os.umask(old_mask)
        temporary, = self.project.glob(".angelo-engine-*")
        self.assertEqual(caught.exception.phase, "publish")
        self.assertEqual(caught.exception.cleanup_error, {"temporary_cleanup": {"file": temporary.name}})
        self.assertEqual(temporary.read_bytes(), b"part")
        self.assertEqual(stat.S_IMODE(temporary.stat().st_mode), 0o600)
        self.assertFalse(output.exists())

    def test_browser_preserves_posix_modes_and_ownership(self):
        if os.name != "posix":
            self.skipTest(environment_skip("POSIX file modes and ownership do not apply to Windows"))
        for mode in (0o640, 0o604):
            with self.subTest(mode=oct(mode)):
                output = self.project / ("team-%o.fbx" % mode)
                output.write_bytes(b"prior asset")
                output.chmod(mode)
                before = output.stat()
                with mock.patch.object(self.export, "export", side_effect=self._browser_write):
                    self.files.export_chosen(None, output, self.request)
                after = output.stat()
                self.assertTrue(os.path.samestat(before, after))
                self.assertEqual((after.st_uid, after.st_gid), (before.st_uid, before.st_gid))
                self.assertEqual(stat.S_IMODE(after.st_mode), mode)
                self.assertEqual(output.read_bytes(), b"verified")
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_preserves_an_extra_posix_acl_entry(self):
        output = self.project / "shared rig.fbx"
        output.write_bytes(b"previous")
        output.chmod(0o600)
        if sys.platform == "darwin":
            entry = "group:everyone allow read"
            added = subprocess.run(["/bin/chmod", "+a", entry, str(output)], capture_output=True, text=True)
            if added.returncode and "not supported" in added.stderr.lower():
                self.skipTest(environment_skip("The test volume does not support macOS ACLs"))
            self.assertEqual(added.returncode, 0, added.stderr)

            def read_acl():
                listed = subprocess.run(["/bin/ls", "-le", str(output)], capture_output=True, text=True, check=True)
                return "\n".join(listed.stdout.splitlines()[1:])

            before = read_acl()
            self.assertIn(entry, before)
        elif sys.platform.startswith("linux"):
            # Linux exposes the access ACL as a version-2 xattr. Add a named user and its effective mask.
            principal = 65534 if output.stat().st_uid != 65534 else 65533
            entries = ((0x01, 6, -1), (0x02, 4, principal), (0x04, 0, -1), (0x10, 4, -1), (0x20, 0, -1))
            acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHi", *entry) for entry in entries)
            attribute = "system.posix_acl_access"
            try:
                os.setxattr(output, attribute, acl)
            except OSError as error:
                if error.errno in {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}:
                    self.skipTest(environment_skip("The test volume does not support POSIX ACLs"))
                raise

            def read_acl():
                return os.getxattr(output, attribute)

            before = read_acl()
            self.assertEqual(before, acl)
        else:
            self.skipTest(environment_skip("This fixture uses macOS or Linux file ACLs"))

        with mock.patch.object(self.export, "export", side_effect=self._browser_write):
            self.files.export_chosen(None, output, self.request)
        self.assertEqual(read_acl(), before)
        self.assertEqual(output.read_bytes(), b"verified")

    def test_browser_updates_every_hard_link_without_changing_the_link_count(self):
        output = self.project / "character.fbx"
        alias = self.project / "library alias.fbx"
        output.write_bytes(b"previous asset with a longer payload")
        try:
            os.link(output, alias)
        except OSError as error:
            self.skipTest(environment_skip("The test volume cannot create a hard link (%s)" % error.errno))
        before = output.stat()
        self.assertEqual(before.st_nlink, 2)

        with mock.patch.object(self.export, "export", side_effect=self._browser_write):
            self.files.export_chosen(None, output, self.request)
        for path in (output, alias):
            after = path.stat()
            self.assertTrue(os.path.samestat(before, after))
            self.assertEqual(after.st_nlink, before.st_nlink)
            self.assertEqual(path.read_bytes(), b"verified")
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_writer_cannot_follow_a_substituted_sibling(self):
        from angelo_agent.engine_export_errors import ExportFailure
        output = self.project / "selected.fbx"
        sentinel = self.project / "unrelated.fbx"
        sentinel.write_bytes(b"unrelated")
        temporary = self.project / ".angelo-engine-fixed.tmp"
        try:
            temporary.symlink_to(sentinel)
        except OSError as error:
            self.skipTest(environment_skip("This filesystem cannot create the test link (%s)" % error.errno))

        def write(_window, path, _request):
            self.assertTrue(Path(path).is_relative_to(self.scratch))
            return self._browser_write(_window, path, _request)

        fixed = SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="fixed"))
        with mock.patch.object(self.files, "uuid", fixed), mock.patch.object(self.export, "export", side_effect=write):
            with self.assertRaises(ExportFailure) as caught:
                self.files.export_chosen(None, output, self.request)
        self.assertEqual(caught.exception.phase, "publish")
        self.assertTrue(temporary.is_symlink())
        self.assertEqual(sentinel.read_bytes(), b"unrelated")
        self.assertFalse(output.exists())

    def test_browser_rejects_a_destination_stamp_changed_since_the_pick(self):
        from angelo_agent.engine_export_errors import ExportFailure
        output = self.project / "selected.fbx"
        output.write_bytes(b"prior file")
        before = output.stat()
        checked = []
        read_bytes = self.files._read_bytes

        def change_stamp_after_scratch_check(descriptor, witness, destination=None):
            digest = read_bytes(descriptor, witness, destination)
            checked.append(descriptor)
            if len(checked) == 2:  # First hash belongs to the importer read-back.
                os.utime(output, ns=(before.st_atime_ns, before.st_mtime_ns - 10_000_000_000))
            return digest

        with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files, "_read_bytes", side_effect=change_stamp_after_scratch_check),
              mock.patch.object(os, "ftruncate", wraps=os.ftruncate) as truncate):
            with self.assertRaises(ExportFailure) as caught:
                self.files.export_chosen(None, output, self.request)
        self.assertEqual(caught.exception.phase, "publish")
        self.assertEqual(len(checked), 2)
        self.assertNotEqual(output.stat().st_mtime_ns, before.st_mtime_ns)
        truncate.assert_not_called()
        self.assertEqual(output.read_bytes(), b"prior file")
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_rejects_a_substituted_temp_and_preserves_the_other_file(self):
        from angelo_agent.engine_export_errors import ExportFailure
        output = self.project / "selected.fbx"
        check_entry = self.files._require_entry
        replaced = []

        def substitute_after_transfer(*args):
            temporary = next(self.project.glob(".angelo-engine-*"), None)
            if not replaced and temporary is not None:
                temporary.rename(self.project / "moved-copy.fbx")
                temporary.write_bytes(b"other file")
                replaced.append(temporary)
            return check_entry(*args)

        with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files, "_require_entry", side_effect=substitute_after_transfer)):
            with self.assertRaises(ExportFailure) as caught:
                self.files.export_chosen(None, output, self.request)
        self.assertEqual(caught.exception.phase, "publish")
        self.assertFalse(output.exists())
        self.assertEqual(len(replaced), 1)
        self.assertEqual(replaced[0].read_bytes(), b"other file")

    def test_browser_rejects_a_same_size_change_to_the_completed_copy(self):
        from angelo_agent.engine_export_errors import ExportFailure
        output = self.project / "selected.fbx"
        read_bytes = self.files._read_bytes

        def corrupt_copy(descriptor, witness, destination=None):
            digest = read_bytes(descriptor, witness, destination)
            if destination is not None:
                # Alter the bytes sent to the temporary file, keeping the scratch digest and copy length.
                destination.seek(0)
                destination.write(b"modified")
            return digest

        with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files, "_read_bytes", side_effect=corrupt_copy)):
            with self.assertRaises(ExportFailure) as caught:
                self.files.export_chosen(None, output, self.request)
        self.assertEqual(caught.exception.phase, "publish")
        self.assertFalse(output.exists())
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def _refuse_scratch_cleanup(self):
        from angelo_agent.private_roots import TemporaryDirectory

        def refuse(directory):
            self.addCleanup(cleanup, directory)
            raise OSError(errno.EIO, "Scratch removal failed", directory.name)

        cleanup = TemporaryDirectory.cleanup
        return mock.patch.object(TemporaryDirectory, "cleanup", refuse)

    def test_browser_reports_an_interrupted_in_place_copy_alongside_failed_scratch_cleanup(self):
        from angelo_agent import engine_export_ui
        from angelo_agent.engine_export_errors import REASONS

        output = self.project / "landscape.fbx"
        output.write_bytes(b"the previous file had more bytes")
        before = output.stat()
        read_bytes = self.files._read_bytes

        def fail_target_copy(descriptor, witness, destination=None):
            if destination is not None and os.path.samestat(before, os.fstat(destination.fileno())):
                destination.write(b"ver")
                destination.flush()
                raise OSError(errno.EIO, "Target write interrupted", str(output))
            return read_bytes(descriptor, witness, destination)

        operator = self._browser_operator(output)
        with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files, "_read_bytes", side_effect=fail_target_copy),
              mock.patch.object(engine_export_ui, "rpt_", side_effect=lambda message: message) as translate,
              self._refuse_scratch_cleanup()):
            self.assertEqual(operator.execute(SimpleNamespace(window=self.window)), {'CANCELLED'})
        phases = ("destination_copy", "staging_cleanup")
        self.assertEqual(translate.call_args_list, [mock.call(REASONS[phase]) for phase in phases])
        operator.report.assert_called_once_with({'ERROR'}, " ".join(REASONS[phase] for phase in phases))
        operator._show_report.assert_not_called()
        self.assertEqual(output.read_bytes(), b"ver")
        self.assertTrue(os.path.samestat(before, output.stat()))
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_writes_a_write_only_target_and_reports_that_readback_was_unavailable(self):
        from angelo_agent.engine_export_errors import ExportFailure

        if os.name != "posix" or os.geteuid() == 0:
            self.skipTest(environment_skip("This check needs an ordinary POSIX user subject to file mode bits"))
        output = self.project / "write-only.fbx"
        output.write_bytes(b"previous")
        output.chmod(0o200)
        with mock.patch.object(self.export, "export", side_effect=self._browser_write):
            with self.assertRaises(ExportFailure) as caught:
                self.files.export_chosen(None, output, self.request)
        self.assertEqual(caught.exception.phase, "published_unverified")
        self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o200)
        output.chmod(0o600)
        self.assertEqual(output.read_bytes(), b"verified")
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_rechecks_confinement_after_copying(self):
        from angelo_agent.engine_export_errors import ExportFailure
        output = self.project / "selected.fbx"
        denied = []

        def may_write(path):
            if Path(path) == output and next(self.project.glob(".angelo-engine-*"), None) is not None:
                denied.append(path)
                return False
            return True

        with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.owned, "_MAY_WRITE", side_effect=may_write)):
            with self.assertRaises(ExportFailure) as caught:
                self.files.export_chosen(None, output, self.request)
        self.assertEqual(caught.exception.phase, "publish")
        self.assertEqual(denied, [str(output)])
        self.assertFalse(output.exists())
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_new_name_keeps_a_file_that_arrives_after_the_copy(self):
        from angelo_agent.engine_export_errors import ExportFailure
        output = self.project / "new.glb"
        check_entry = self.files._require_entry

        def after_transfer(*args):
            if next(self.project.glob(".angelo-engine-*"), None) is not None and not output.exists():
                output.write_bytes(b"other export")
            return check_entry(*args)

        with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files, "_require_entry", side_effect=after_transfer)):
            with self.assertRaises(ExportFailure) as caught:
                self.files.export_chosen(None, output, self.request)
        self.assertEqual(caught.exception.phase, "publish")
        self.assertEqual(output.read_bytes(), b"other export")
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_renames_the_verified_windows_handle_once_for_a_new_name(self):
        from fake_nt_files import FakeNtApi

        output = self.project / "selected.fbx"
        api = FakeNtApi()
        rename_at = api.rename_at

        def publish(fd, directory, name, replace):
            self.assertEqual((api.paths[directory], name, replace), (self.project, output.name, False))
            self.assertTrue(api.access[fd] & self.files.anchored_windows.DELETE)
            self.assertEqual(api.paths[fd].parent, self.project)
            self.assertEqual(api.paths[fd].read_bytes(), b"verified")
            self.assertFalse(output.exists())
            rename_at(fd, directory, name, replace)

        with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files.cf, "_windows_api", return_value=api),
              mock.patch.object(api, "rename_at", side_effect=publish) as rename):
            self.files.export_chosen(None, output, self.request)
        rename.assert_called_once()
        self.assertEqual(output.read_bytes(), b"verified")
        self.assertFalse(any(call[0] in {"link_at", "delete"} for call in api.calls))
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_keeps_the_windows_file_acl_without_creating_a_sibling(self):
        from fake_nt_files import FakeNtApi

        output = self.project / "animation.fbx"
        output.write_bytes(b"previous")
        api = FakeNtApi()
        before = output.stat()
        marker = "per-file permission for build group"
        api.set_acl_marker(output, marker)
        api.held.add(str(output))  # Another handle shares writes, but not deletion.
        open_at = api.open_at
        aw = self.files.anchored_windows
        creates = []

        def deny_create(directory, name, access, disposition, options):
            if api.paths[directory] == self.project and disposition in {aw.FILE_CREATE, aw.FILE_OPEN_IF}:
                creates.append(name)
                raise PermissionError(errno.EACCES, "The chosen file is writable but this folder denies creation", name)
            return open_at(directory, name, access, disposition, options)

        with (mock.patch.object(api, "open_at", side_effect=deny_create),
              mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files.cf, "_windows_api", return_value=api)):
            self.files.export_chosen(None, output, self.request)
        self.assertEqual(creates, [])
        self.assertEqual(output.read_bytes(), b"verified")
        self.assertTrue(os.path.samestat(before, output.stat()))
        self.assertEqual(api.acl_marker(output), marker)
        self.assertFalse(any(call[0] == "rename_at" for call in api.calls))
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_writes_windows_data_reparse_files_through_the_provider(self):
        from fake_nt_files import FakeNtApi

        output = self.project / "cloud rig.fbx"
        output.write_bytes(b"previous placeholder data")
        before = output.stat()
        api = FakeNtApi(data_reparse=[output])
        aw, cf = self.files.anchored_windows, self.files.cf

        with mock.patch.object(cf, "_windows_api", return_value=api):
            with cf._private_directory(self.project) as folder:
                with self.assertRaises(OSError) as caught:
                    cf._open_file(folder, output.name, os.O_WRONLY | os.O_TRUNC)
                self.assertEqual(caught.exception.errno, errno.EPERM)
                self.assertEqual(output.read_bytes(), b"previous placeholder data")
            with mock.patch.object(self.export, "export", side_effect=self._browser_write):
                self.files.export_chosen(None, output, self.request)

        self.assertEqual(output.read_bytes(), b"verified")
        self.assertTrue(os.path.samestat(before, output.stat()))
        self.assertEqual([call for call in api.calls if call[0] == "reopen"], [
            ("reopen", output.name, aw.FILE_GENERIC_WRITE | aw.FILE_READ_ATTRIBUTES),
            ("reopen", output.name, aw.FILE_GENERIC_READ),
        ])
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_refuses_windows_name_surrogates_and_provider_identity_changes(self):
        from fake_nt_files import FakeNtApi
        from angelo_agent.engine_export_errors import ExportFailure

        sentinel = self.project / "other asset.fbx"
        sentinel.write_bytes(b"other bytes")
        for entry in ("name surrogate", "redirected placeholder"):
            with self.subTest(entry=entry):
                output = self.project / (entry + ".fbx")
                if entry == "name surrogate":
                    api = FakeNtApi()
                    try:
                        output.symlink_to(sentinel)
                    except OSError as error:
                        self.skipTest(environment_skip("The test volume cannot create a symlink (%s)" % error.errno))
                else:
                    output.write_bytes(b"previous")
                    api = FakeNtApi(data_reparse=[output], redirect={output: sentinel})

                with (mock.patch.object(self.files.cf, "_windows_api", return_value=api),
                      mock.patch.object(self.export, "export", side_effect=self._browser_write) as export):
                    with self.assertRaises(ExportFailure) as caught:
                        self.files.export_chosen(None, output, self.request)
                self.assertEqual(caught.exception.phase, "prepare")
                export.assert_not_called()
                self.assertEqual(sentinel.read_bytes(), b"other bytes")
                if entry == "name surrogate":
                    self.assertTrue(output.is_symlink())
                    self.assertFalse(any(call[0] == "reopen" for call in api.calls))
                else:
                    self.assertEqual(output.read_bytes(), b"previous")
                    self.assertTrue(any(call[0] == "reopen" for call in api.calls))

    def test_browser_refuses_windows_read_only_attributes_and_write_denials(self):
        from fake_nt_files import FakeNtApi
        from angelo_agent.engine_export_errors import ExportFailure

        aw = self.files.anchored_windows
        api = FakeNtApi()
        output = self.project / "selected.fbx"
        output.write_bytes(b"prior asset")
        read_attributes, open_at = api.attributes, api.open_at

        def with_readonly_attribute(fd):
            attributes, tag = read_attributes(fd)
            if api.paths[fd] == output:
                attributes |= aw.FILE_ATTRIBUTE_READONLY
            return attributes, tag

        def deny_write(directory, name, access, disposition, options):
            if api.paths[directory] / name == output and access & aw.FILE_GENERIC_WRITE == aw.FILE_GENERIC_WRITE:
                raise PermissionError(errno.EACCES, "File write access denied", name)
            return open_at(directory, name, access, disposition, options)

        for method, denied in (("attributes", with_readonly_attribute), ("open_at", deny_write)):
            with (self.subTest(method=method), mock.patch.object(api, method, side_effect=denied),
                  mock.patch.object(self.files.cf, "_windows_api", return_value=api),
                  mock.patch.object(self.export, "export", side_effect=self._browser_write)):
                with self.assertRaises(ExportFailure) as caught:
                    self.files.export_chosen(None, output, self.request)
                self.assertEqual((caught.exception.phase, caught.exception.code), ("destination_write", "READ_ONLY"))
                self.assertEqual(output.read_bytes(), b"prior asset")
                self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_windows_delete_denial_fails_at_exclusive_creation(self):
        from fake_nt_files import FakeNtApi
        from angelo_agent.engine_export_errors import ExportFailure

        aw = self.files.anchored_windows
        api = FakeNtApi()
        output = self.project / "selected.fbx"
        open_at = api.open_at
        denied = []

        def deny_delete(directory, name, access, disposition, options):
            if name.startswith(".angelo-engine-") and access & aw.DELETE:
                denied.append(disposition)
                raise PermissionError(errno.EACCES, "File deletion denied", name)
            return open_at(directory, name, access, disposition, options)

        with (mock.patch.object(api, "open_at", side_effect=deny_delete),
              mock.patch.object(self.files.cf, "_windows_api", return_value=api),
              mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files, "_read_bytes", wraps=self.files._read_bytes) as read):
            with self.assertRaises(ExportFailure) as caught:
                self.files.export_chosen(None, output, self.request)
        self.assertEqual(caught.exception.phase, "publish")
        self.assertEqual(denied, [aw.FILE_CREATE])
        self.assertFalse(any(len(call.args) > 2 for call in read.call_args_list))
        self.assertFalse(output.exists())
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_windows_cleans_with_the_created_handle_and_reports_failed_removal(self):
        from fake_nt_files import FakeNtApi
        from angelo_agent import engine_export_ui
        from angelo_agent.engine_export_errors import REASONS

        aw = self.files.anchored_windows
        read_bytes = self.files._read_bytes

        def interrupt_copy(descriptor, witness, destination=None):
            if destination is not None:
                destination.write(b"part")
                raise OSError(errno.EIO, "Staged write interrupted")
            return read_bytes(descriptor, witness)

        for failure in (None, errno.EIO):
            with self.subTest(delete_error=failure):
                api = FakeNtApi()
                output = self.project / "selected.fbx"
                operator = self._browser_operator(output)
                open_at, delete = api.open_at, api.delete
                created = []

                def deny_another_delete_handle(directory, name, access, disposition, options):
                    is_temporary = name.startswith(".angelo-engine-")
                    if is_temporary and access & aw.DELETE and disposition == aw.FILE_OPEN:
                        raise PermissionError(errno.EACCES, "Additional delete access denied", name)
                    fd = open_at(directory, name, access, disposition, options)
                    if is_temporary and disposition == aw.FILE_CREATE:
                        created.append((fd, name))
                    return fd

                def delete_temp(fd):
                    original_fd, name = created[0]
                    self.assertEqual(fd, original_fd)
                    self.assertTrue(api.access[fd] & aw.DELETE)
                    if failure:
                        raise OSError(failure, "Volume unavailable", str(self.project / name))
                    delete(fd)

                translate = mock.Mock(side_effect=lambda msg, **fields: msg.format(**fields))
                with (mock.patch.object(api, "open_at", side_effect=deny_another_delete_handle),
                      mock.patch.object(api, "delete", side_effect=delete_temp) as removed,
                      mock.patch.object(self.files.cf, "_windows_api", return_value=api),
                      mock.patch.object(self.export, "export", side_effect=self._browser_write),
                      mock.patch.object(self.files, "_read_bytes", side_effect=interrupt_copy),
                      mock.patch.object(engine_export_ui, "rpt_", translate)):
                    outcome = operator.execute(SimpleNamespace(window=None))
                self.assertEqual(outcome, {'CANCELLED'})
                removed.assert_called_once()
                self.assertFalse(output.exists())
                temporary = self.project / created[0][1]
                if failure:
                    self.assertEqual(temporary.read_bytes(), b"part")
                    cleanup = REASONS["temporary_cleanup"]
                    self.assertEqual(translate.call_args_list,
                                     [mock.call(REASONS["publish"]), mock.call(cleanup, file=temporary.name)])
                    operator.report.assert_called_once_with(
                        {'ERROR'}, " ".join((REASONS["publish"], cleanup.format(file=temporary.name))))
                    temporary.unlink()
                else:
                    self.assertFalse(temporary.exists())
                    translate.assert_called_once_with(REASONS["publish"])

    def test_browser_reports_failed_verification_after_publication(self):
        from angelo_agent.engine_export_errors import ExportFailure, REASONS
        verify = self.files._verify_placed

        def fail_check(folder, name, descriptor, digest, *, links=1):
            if changed == "identity":
                with mock.patch.object(self.files.cf, "entry_info", return_value=(self.project / "scene.blend").stat()):
                    verify(folder, name, descriptor, digest, links=links)
            else:
                output.write_bytes(b"modified")
                verify(folder, name, descriptor, digest, links=links)

        for changed, previous in (("identity", None), ("digest", b"previous")):
            with self.subTest(changed=changed):
                output = self.project / (changed + ".fbx")
                if previous is not None:
                    output.write_bytes(previous)
                with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
                      mock.patch.object(self.files, "_verify_placed", side_effect=fail_check),
                      mock.patch.object(self.files, "_discard", wraps=self.files._discard) as discard):
                    with self.assertRaises(ExportFailure) as caught:
                        self.files.export_chosen(None, output, self.request)
                self.assertEqual(caught.exception.phase, "published_unverified")
                self.assertEqual(caught.exception.code, "EXPORT_FAILED")
                self.assertEqual(str(caught.exception), REASONS["published_unverified"])
                self.assertEqual(caught.exception.details, {})
                self.assertEqual(output.read_bytes(), b"verified" if changed == "identity" else b"modified")
                discard.assert_not_called()
                self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_keeps_verified_or_unverified_publication_alongside_failed_scratch_cleanup(self):
        from angelo_agent.engine_export_errors import ExportFailure, REASONS

        for previously_exists in (False, True):
            for verify_fails in (False, True):
                with self.subTest(previously_exists=previously_exists, verify_fails=verify_fails):
                    output = self.project / f"export-{previously_exists}-{verify_fails}.fbx"
                    if previously_exists:
                        output.write_bytes(b"previous")
                    fault = (mock.patch.object(self.files, "_verify_placed", side_effect=OSError(errno.EIO, "Read back"))
                             if verify_fails else nullcontext())
                    with (mock.patch.object(self.export, "export", side_effect=self._browser_write), fault,
                          self._refuse_scratch_cleanup(), self.assertRaises(ExportFailure) as caught):
                        self.files.export_chosen(None, output, self.request)
                    phase = "published_unverified" if verify_fails else "published"
                    self.assertEqual(caught.exception.phase, phase)
                    self.assertEqual(str(caught.exception), REASONS[phase])
                    self.assertEqual(caught.exception.cleanup_error, {"staging_cleanup": {}})
                    self.assertEqual(output.read_bytes(), b"verified")
                    self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_overwrites_an_existing_file_with_an_appledouble_companion(self):
        output, companion = self.project / "asset.fbx", self.project / "._asset.fbx"
        metadata = b"metadata to preserve"
        output.write_bytes(b"previous")
        companion.write_bytes(metadata)
        picked = output.stat()

        with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files.job_output_links, "_paired_platform", return_value=True)):
            report = self.files.export_chosen(None, output, self.request)
        self.assertEqual(report["verdict"], "clean")
        self.assertTrue(os.path.samestat(picked, output.stat()))
        self.assertEqual(output.read_bytes(), b"verified")
        self.assertEqual(companion.read_bytes(), metadata)
        self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_refuses_an_occupied_appledouble_companion_at_a_new_name(self):
        from angelo_agent.engine_export_errors import ExportFailure

        metadata = b"metadata to preserve"
        copy = self.files._copy_readback

        def copy_then_add_companion(*args, **kwargs):
            copy(*args, **kwargs)
            companion.write_bytes(metadata)

        with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files.job_output_links, "_paired_platform", return_value=True)):
            for name, appears_during_copy in (("new.fbx", False), ("ridge.v2.FBX", True)):
                with self.subTest(appears_during_copy=appears_during_copy):
                    output, companion = self.project / name, self.project / ("._" + name)
                    copy_hook = nullcontext()
                    if appears_during_copy:
                        copy_hook = mock.patch.object(self.files, "_copy_readback", side_effect=copy_then_add_companion)
                    else:
                        companion.write_bytes(metadata)
                    with copy_hook, self.assertRaises(ExportFailure) as caught:
                        self.files.export_chosen(None, output, self.request)
                    self.assertEqual(caught.exception.phase, "publish")
                    self.assertEqual(companion.read_bytes(), metadata)
                    self.assertFalse(output.exists())
                    self.assertFalse(list(self.project.glob(".angelo-engine-*")))

    def test_browser_verifies_a_new_file_with_a_companion_created_after_rename(self):
        output, companion = self.project / "placed.fbx", self.project / "._placed.fbx"
        metadata = b"metadata after publication"
        publish = self.files._publish_browser_new

        def publish_then_add_companion(*args, **kwargs):
            descriptor = publish(*args, **kwargs)
            companion.write_bytes(metadata)
            return descriptor

        with (mock.patch.object(self.export, "export", side_effect=self._browser_write),
              mock.patch.object(self.files.job_output_links, "_paired_platform", return_value=True),
              mock.patch.object(self.files, "_publish_browser_new", side_effect=publish_then_add_companion)):
            report = self.files.export_chosen(None, output, self.request)
        self.assertEqual(report["verdict"], "clean")
        self.assertEqual(output.read_bytes(), b"verified")
        self.assertEqual(companion.read_bytes(), metadata)

    def test_browser_writes_and_syncs_from_the_held_readback_file_into_the_original_file(self):
        output = self.project / "selected.fbx"
        output.write_bytes(b"previous")
        before = output.stat()
        open_payload, read_bytes = self.files._open_payload, self.files._read_bytes
        truncate, sync = os.ftruncate, os.fsync
        observed = set()
        readback_descriptor = None

        @contextmanager
        def observe_payload(folder, name):
            nonlocal readback_descriptor
            with open_payload(folder, name) as (descriptor, witness):
                readback_descriptor = descriptor
                try:
                    yield descriptor, witness
                finally:
                    readback_descriptor = None

        def write(_window, path, _request):
            nonlocal phase
            Path(path).write_bytes(payload)
            with mock.patch.object(self.files, "_open_payload", side_effect=observe_payload):
                report = self._engine_report(path)
            phase = "before truncate"
            return report

        def observe_read(descriptor, witness, destination=None):
            digest = read_bytes(descriptor, witness, destination)
            if os.path.samestat(before, witness):
                observed.add((phase, "installed hash", digest))
            elif descriptor == readback_descriptor:
                observed.add((phase, "scratch hash" if destination is None else "scratch copy", digest))
            return digest

        def truncate_target(descriptor, length):
            nonlocal phase
            truncate(descriptor, length)
            if os.path.samestat(before, os.fstat(descriptor)):
                phase = "after truncate"

        def sync_target(descriptor):
            nonlocal phase
            sync(descriptor)
            info = os.fstat(descriptor)
            if os.path.samestat(before, info) and info.st_size == len(payload):
                phase = "after sync"

        with (mock.patch.object(self.export, "export", side_effect=write),
              mock.patch.object(os, "ftruncate", side_effect=truncate_target),
              mock.patch.object(os, "fsync", side_effect=sync_target),
              mock.patch.object(self.files, "_read_bytes", side_effect=observe_read)):
            for payload in (bytes(range(256)) * 6000, b"updated file"):
                with self.subTest(size=len(payload)):
                    phase = "read-back"
                    observed.clear()
                    result = self.files.export_chosen(None, output, self.request)
                    self.assertEqual(result["verdict"], "clean")
                    digest = hashlib.sha256(payload).digest()
                    self.assertIn(("read-back", "scratch hash", digest), observed)
                    self.assertIn(("before truncate", "scratch hash", digest), observed)
                    self.assertIn(("after truncate", "scratch copy", digest), observed)
                    self.assertIn(("after sync", "installed hash", digest), observed)
                    self.assertTrue(os.path.samestat(before, output.stat()))
                    self.assertEqual(output.read_bytes(), payload)
        self.assertFalse(list(output.parent.glob(".angelo-engine-*")))


if __name__ == "__main__":
    unittest.main()
