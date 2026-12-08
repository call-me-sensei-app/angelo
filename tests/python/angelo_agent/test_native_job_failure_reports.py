# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A failed job's own errors reach the agent and the person (doc/angelo/long_jobs.rst, "Why a job failed").

From the 2.2.0 Cycles bake review: a failed bake told the agent "Angelo ended the bake without baking; see its Info
log", and the Info log is not the agent's to read. Every job kind's runner (found by scanning the add-on, so a new
kind is covered) puts the job's own ERROR and WARNING reports into a failed result's receipt; the agent's jobs block
and failed start answer carry them in English, the person's chat card in the words they read. The runners are real;
no Blender job runs (a stand-in ``_angelo_jobs.job_reports`` answers as bpy_angelo_jobs.cc does).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDON))
PACKAGE = ADDON / "angelo_agent"
REPORTS = [("WARNING", "No UV map on 'Ball', a default is used", "No UV map on 'Ball', a default is used"),
           ("ERROR", "Uninitialized image \"Bake\" from object \"Ball\"", "Bild \"Bake\" von Objekt \"Ball\" ist leer")]


def runner_modules():
    """The add-on modules that define a class deriving from a ``…Runner`` (job runners)."""
    found = []
    for path in sorted(PACKAGE.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and any(
                    (getattr(base, "id", None) or getattr(base, "attr", "")).endswith("Runner") for base in node.bases):
                found.append(path.stem)
                break
    return found


class Native:
    """``_bpy._angelo_jobs`` as far as finishing a job reads it."""

    def __init__(self, reports):
        self.reports, self.asked = list(reports), []

    def job_reports(self, scene, job_type):
        self.asked.append(job_type)
        found, self.reports = self.reports, []   # Reading them removes them (bpy_angelo_jobs.cc).
        return found


class RunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from blender_stand_in import StandIn   # Blender's modules stood in, put back after this class.
        cls.stand_in = StandIn(("job_runners", "job_failure_reports", *runner_modules()))
        cls.addClassCleanup(cls.stand_in.__exit__, None, None, None)
        found = cls.stand_in.__enter__()
        cls.runners = found["job_runners"]
        cls.modules = [found[name] for name in runner_modules()]
        cls.classes = sorted({value for module in cls.modules for value in vars(module).values()
                              if isinstance(value, type) and issubclass(value, cls.runners.Runner)
                              and value is not cls.runners.Runner and value.__module__ == module.__name__},
                             key=lambda value: value.__qualname__)

    def test_every_job_kind_is_found(self):
        names = {value.__name__ for value in self.classes}
        for expected in ("RenderRunner", "TextureBakeRunner", "TextureSetRunner", "FluidBakeRunner",
                         "PhysicsBakeRunner", "SimulationBakeRunner", "ExportRunner", "UvLayoutRunner",
                         "RetopologyRunner", "RegionRenderRunner"):
            self.assertIn(expected, names)

    def finished(self, cls, status, reports):
        runner = cls.__new__(cls)
        runner.__dict__.update(overrides=None, moved=None, restored_early=None, staging=None)
        if cls.__name__ == "LookRunner":   # It finishes on its own: an image written, or none (status).
            runner.__dict__.update(check=None, began=None, over=False, progress=0.0, scene_check=None,
                                   _restore=lambda: None, written=lambda: status == "done")
            catch_up = mock.patch.object(cls.finish.__globals__["job_deadline"], "catch_up", lambda runner: None)
        else:
            catch_up = mock.patch.dict({})
        if not getattr(cls, "job_type", ""):
            runner.job_type = "RENDER"   # Set per request by some kinds (an export's USD or Alembic job).
        scene = SimpleNamespace(name="Scene")
        native = Native(reports)
        bpy_module = ModuleType("_bpy")
        bpy_module._angelo_jobs = native
        with mock.patch.dict(sys.modules, {"_bpy": bpy_module}), \
                mock.patch.object(cls, "scene", scene, create=True), \
                mock.patch.object(cls, "_finish", lambda self, stopped: (status, "a fixed reason", {"note": "n"})), \
                mock.patch.object(cls, "_release", lambda self: None, create=True), catch_up:
            # An override that wraps the base (its own clean-up around super().finish, proven by the AST test below)
            # is run as the base it reaches, with this kind's job type; LookRunner finishes on its own.
            own = cls.__name__ == "LookRunner" or getattr(cls.finish, "__qualname__", "") == "Runner.finish"
            return (runner.finish(False) if own else self.runners.Runner.finish(runner, False)), native

    def test_each_kind_carries_its_reports_when_it_fails(self):
        for cls in self.classes:
            with self.subTest(runner=cls.__name__):
                (status, reason, receipt), native = self.finished(cls, "failed", REPORTS)
                self.assertEqual(status, "failed")
                if cls.__name__ != "LookRunner":   # Its own reason and receipt; the others' come from _finish.
                    self.assertEqual((reason, receipt["note"]), ("a fixed reason", "n"))
                self.assertEqual([report["type"] for report in receipt["reports"]], ["ERROR", "WARNING"])
                self.assertEqual(len(native.asked), 1)   # Read once, as the job ends.

    def test_a_job_that_did_not_fail_reads_none(self):
        for cls in self.classes:
            for status in ("done",) if cls.__name__ == "LookRunner" else ("done", "cancelled"):
                with self.subTest(runner=cls.__name__, status=status):
                    (_status, _reason, receipt), native = self.finished(cls, status, REPORTS)
                    self.assertNotIn("reports", receipt)
                    self.assertEqual(native.asked, [])


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from blender_stand_in import StandIn
        cls.stand_in = StandIn(("job_failure_reports",))
        cls.addClassCleanup(cls.stand_in.__exit__, None, None, None)
        cls.reports = cls.stand_in.__enter__()["job_failure_reports"]

    def test_errors_first_clipped_and_bounded(self):
        many = REPORTS + [("ERROR", "x" * 900, "y" * 900)] * 4
        taken = self.reports.take(object(), "OBJECT_BAKE", lambda scene, kind: many)
        self.assertEqual(len(taken), self.reports.LISTED)
        self.assertEqual([report["type"] for report in taken], ["ERROR"] * 3)
        self.assertEqual(taken[0]["text"], REPORTS[1][1])   # The first error stays first.
        self.assertTrue(all(len(report["text"]) <= self.reports.CHARS for report in taken))

    def test_english_for_the_agent_the_persons_words_for_the_person(self):
        receipt = self.reports.attach({"note": "n"}, self.reports.take(object(), "OBJECT_BAKE",
                                                                         lambda scene, kind: REPORTS))
        self.assertEqual(self.reports.for_agent(receipt)[0], "Blender reported during the job: ERROR: " + REPORTS[1][1])
        self.assertEqual(self.reports.for_person(receipt), REPORTS[1][2])

    def test_a_warning_is_never_shown_as_the_cause(self):
        # A runner can fail after its Blender job succeeded (a write, a deadline): Blender's WARNINGs then stay the
        # agent's (labelled as reported during the job), and the person's card says no cause of Blender's.
        receipt = self.reports.attach({"note": "n"}, self.reports.take(object(), "OBJECT_BAKE",
                                                                         lambda scene, kind: [REPORTS[0]]))
        self.assertEqual(self.reports.for_person(receipt), "")
        self.assertEqual(self.reports.for_agent(receipt), ["Blender reported during the job: WARNING: " + REPORTS[0][1]])

    def test_discard_drops_an_earlier_runs_reports(self):
        native = Native(REPORTS)
        self.reports.discard(object(), "OBJECT_BAKE", native.job_reports)
        self.assertEqual(self.reports.take(object(), "OBJECT_BAKE", native.job_reports), [])

    def test_older_builds_and_unreadable_jobs_add_nothing(self):
        older = self.reports.take(object(), "OBJECT_BAKE", lambda scene, kind: [("ERROR", "No camera")])
        self.assertEqual(older, [{"type": "ERROR", "text": "No camera", "shown": "No camera"}])

        def refuses(scene, kind):
            raise ValueError("unknown job type")
        self.assertEqual(self.reports.take(object(), "NOPE", refuses), [])
        self.assertEqual(self.reports.take(None, "OBJECT_BAKE", lambda scene, kind: REPORTS), [])
        self.assertEqual(self.reports.attach({"note": "n"}, []), {"note": "n"})
        with mock.patch.dict(sys.modules, {"_bpy": ModuleType("_bpy")}):   # No _angelo_jobs: an older build.
            self.assertEqual(self.reports.take(object(), "OBJECT_BAKE"), [])


class StartTests(unittest.TestCase):
    def test_every_runner_drops_an_earlier_runs_reports_before_blenders_job_starts(self):
        # The store holds the last run of a job type for a scene (the person's own bake, an earlier job): a runner
        # discards it once admitted, so a failure's reports are only its own Blender runs'.
        for name, method in (("job_runners", "start"), ("view_render_runner", "start")):
            tree = ast.parse((PACKAGE / (name + ".py")).read_text(encoding="utf-8"))
            starts = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == method]
            with self.subTest(module=name):
                self.assertTrue(starts)
                body = ast.unparse(starts[0])
                discard, admit = body.find("failure_reports.discard(self.scene, self.job_type)"), body.find("self.admit()")
                started = min(i for i in (body.find("self._start()"), body.find("self._invoke(")) if i >= 0)
                self.assertTrue(0 <= admit < discard < started, body)


class JobListTests(unittest.TestCase):
    def test_every_type_the_reader_accepts_is_captured(self):
        # One list (WM_angelo_job_reports.hh, job_keeps_reports): a type in _angelo_jobs' table that wm_jobs.cc did not
        # keep read as [] for ever (2.2.0 review: RETOPOLOGY and UV_PACK).
        import re
        root = Path(__file__).resolve().parents[3] / "source/blender"
        kept = (root / "windowmanager/intern/wm_angelo_job_reports.cc").read_text(encoding="utf-8")
        kept = kept[kept.index("bool job_keeps_reports("):]
        kept = set(re.findall(r"WM_JOB_TYPE_\w+", kept[:kept.index("}")]))
        table = (root / "python/intern/bpy_angelo_jobs.cc").read_text(encoding="utf-8")
        table = table[table.index("static const AngeloJobType job_types[] = {"):]
        table = set(re.findall(r"WM_JOB_TYPE_\w+", table[:table.index("};")]))
        self.assertEqual(kept, table)
        self.assertIn("RETOPOLOGY", " ".join(kept))
        jobs = (root / "windowmanager/intern/wm_jobs.cc").read_text(encoding="utf-8")
        self.assertIn("wm::angelo::job_keeps_reports(job_type)", jobs)
        self.assertNotIn("wm_job_angelo_keeps_reports", jobs)


class ReaderTests(unittest.TestCase):
    def test_the_agent_and_the_person_read_them(self):
        store = (PACKAGE / "job_store.py").read_text(encoding="utf-8")
        self.assertIn('entry["reports"] = said', store)
        self.assertIn('result["reports"] = said', (PACKAGE / "job_host.py").read_text(encoding="utf-8"))
        chat = (PACKAGE / "job_chat.py").read_text(encoding="utf-8")
        self.assertIn("failure_reports.for_person(receipt)", chat)

    def test_a_runner_that_finishes_on_its_own_reads_them_too(self):
        # An override either defers to Runner.finish or reads the reports itself (LookRunner: angelo_view's look,
        # whose failure reaches the agent as view_render's error result).
        for name in runner_modules():
            tree = ast.parse((PACKAGE / (name + ".py")).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == "finish" and name != "job_runners":
                    with self.subTest(module=name):
                        body = ast.unparse(node)
                        self.assertTrue("super().finish(" in body or "failure_reports.take(" in body, body)
        self.assertIn('result["reports"] = said', (PACKAGE / "view_render.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
