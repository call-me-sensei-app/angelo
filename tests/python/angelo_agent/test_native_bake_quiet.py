# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An Angelo bake shows one progress and no stock bake report (doc/angelo/long_jobs.rst, "Texture sets", Responsive).

The UI/UX audit (2.2.0, BK-2) found Blender's own "Baking texture… 0%" status bar progress beside Angelo's "Baking a
texture set · 30%", and Blender's "Baking map saved to internal image, save it externally or pack it", which is about
the job's scratch image. ``object.bake`` takes a hidden ``angelo_quiet``: its job carries ``WM_JOB_QUIET`` (progress
still read by Angelo, drawn neither in the status bar's running jobs nor as the window's progress) and the info
reports are not made. The texture set passes it when the build has it (``bake_maps_steps.quiet``): it bakes into a
scratch image it writes and removes. The single-map texture bake never does: it bakes into the person's own image,
and Blender's "save it externally or pack it" is the notice a save would otherwise lose it (2.2.0 bake review, S3).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))


def read(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


class NativeTests(unittest.TestCase):
    def test_the_bake_operator_takes_a_hidden_quiet_property(self):
        text = read("source/blender/editors/object/object_bake_api.cc")
        self.assertRegex(text, r'RNA_def_boolean\(\s*ot->srna,\s*"angelo_quiet",\s*false')
        self.assertIn("RNA_def_property_flag(quiet, PropertyFlag(PROP_HIDDEN | PROP_SKIP_SAVE));", text)
        self.assertIn('bkr->is_quiet = RNA_boolean_get(op->ptr, "angelo_quiet");', text)
        self.assertIn("(bkr->is_quiet ? WM_JOB_QUIET : eWM_JobFlag(0))", text)

    def test_a_quiet_bake_makes_neither_info_report(self):
        text = read("source/blender/editors/object/object_bake_api.cc")
        for report in ('"Baking map saved to internal image, save it externally or pack it"',
                       '"Baking map written to \\"%s\\""'):
            at = text.index(report)
            self.assertIn("if (!bkr->is_quiet) {", text[max(0, at - 260):at], report)   # Guarded (else-if or not).

    def test_a_quiet_job_is_read_but_never_drawn(self):
        self.assertIn("WM_JOB_QUIET = (1 << 4),", read("source/blender/windowmanager/WM_api.hh"))
        jobs = read("source/blender/windowmanager/intern/wm_jobs.cc")
        test = jobs[jobs.index("bool WM_jobs_progress_test("):jobs.index("float WM_jobs_progress(")]
        self.assertIn("!(wm_job.flag & WM_JOB_QUIET)", test)   # The status bar's running jobs (its drawing caller).
        bars = jobs[jobs.index("static void wm_jobs_update_progress_bars("):]
        self.assertIn("!(wm_job.flag & WM_JOB_QUIET)", bars[:bars.index("WM_progress_set")])
        reader = jobs[jobs.index("float WM_jobs_progress_type("):jobs.index("static void wm_jobs_update_progress_bars(")]
        self.assertNotIn("WM_JOB_QUIET", reader)   # Angelo still reads its progress (bpy_angelo_jobs).
        callers = [path for path in (ROOT / "source").rglob("*.cc")
                   if "WM_jobs_progress_test(" in path.read_text(encoding="utf-8", errors="replace")]
        # The status bar draws by it; _angelo_jobs.progress_shown only asks it (the suites' behavioural check).
        self.assertEqual(sorted(path.name for path in callers),
                         ["bpy_angelo_jobs.cc", "interface_template_running_jobs.cc", "wm_jobs.cc"])
        probe = read("source/blender/python/intern/bpy_angelo_jobs.cc")
        probe = probe[probe.index("static PyObject *jobs_progress_shown("):]
        self.assertIn("return PyBool_FromLong(WM_jobs_progress_test(wm, scene, type->type));",
                      probe[:probe.index("\n}\n")])   # A read, with exactly the status bar's arguments' kind.


class PythonTests(unittest.TestCase):
    def test_quiet_follows_the_build(self):
        # The function itself, compiled against a stand-in bpy (the module needs a running app to import).
        tree = ast.parse(read("scripts/addons_core/angelo_agent/bake_maps_steps.py"))
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "quiet")
        for properties, expected in (({"angelo_quiet": object(), "type": object()}, {"angelo_quiet": True}),
                                     ({"type": object()}, {})):
            bpy = mock.MagicMock()
            bpy.ops.object.bake.get_rna_type.return_value = mock.Mock(properties=properties)
            namespace = {"bpy": bpy}
            exec(compile(ast.Module([function], []), "bake_maps_steps.py", "exec"), namespace)
            self.assertEqual(namespace["quiet"](), expected)

    def test_only_the_texture_set_is_quiet_and_the_note_steps_aside(self):
        addon = "scripts/addons_core/angelo_agent/"
        self.assertRegex(read(addon + "bake_maps_steps.py"), r'"use_selected_to_active": sources, \*\*quiet\(\)\}')
        self.assertNotIn("quiet()", read(addon + "job_bakes.py"))   # The person's own image: Blender's notice stays.
        note = read(addon + "job_bake_maps.py")
        self.assertTrue(re.search(r"or steps\.quiet\(\):", note), "the per-bake note only replaces a stock report")


if __name__ == "__main__":
    unittest.main()
