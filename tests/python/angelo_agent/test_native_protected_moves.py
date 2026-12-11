# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A confined move never carries a protected folder to a new path, through the Python stand-in of the confinement
(``script_confinement_hook``'s ``move`` role; the C guard runs the same cases in test_blender_script_confinement).
The cases are ``confinement_protected_move_cases``: a fresh interpreter (audit hooks are permanent) installs the
confinement over folders it makes in a temporary folder, runs each move as agent code and reports; this test asserts.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]

CHILD = r'''
import json, os, sys
WORK, ROOT, HERE = (os.path.realpath(value) for value in sys.argv[1:4])
sys.path[:0] = [os.path.join(ROOT, "scripts", "addons_core"), HERE]
from angelo_agent import script_confinement as confinement
from confinement_attacks_admit import admit
from confinement_protected_move_cases import CALL, fixture, run_protected_move_cases

roots, paths = fixture(WORK)
confinement.install(private=roots["private"], write_only=roots["write_only"], families=roots["families"],
                    trusted=[sys.prefix, sys.base_prefix, os.path.join(ROOT, "scripts", "addons_core")],
                    tool_output=roots["tool_output"])
for folder, names in roots["chat_parents"]:
    confinement.open_chat_workspaces(folder, names)
report = {"native": confinement.native(), "checks": {}, "details": {}, "skipped": {}}

def run(source, **names):
    admit(CALL, source)
    try:
        confinement.run_confined(source, {"__name__": "__angelo_script__", **names}, None, CALL)
        return {"refused": None}
    except confinement.ScriptConfined as error:
        return {"refused": confinement.reason_of(error) or str(error)}
    except Exception as error:
        return {"refused": None, "error": repr(error)[:300]}

def check(name, ok, detail=None):
    report["checks"][name] = bool(ok)
    if not ok:
        report["details"][name] = str(detail)[:400]

def skip(name, why):
    report["skipped"][name] = why

run_protected_move_cases(run, check, skip, WORK)
print(json.dumps(report))
'''


class ProtectedMovesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory(prefix="protected-moves-") as work:
            done = subprocess.run([sys.executable, "-I", "-c", CHILD, work, str(ROOT), str(HERE)],
                                  capture_output=True, text=True, timeout=240, cwd=work)
            if done.returncode != 0:
                raise AssertionError("child failed:\n" + done.stdout[-3000:] + done.stderr[-5000:])
            cls.report = json.loads(done.stdout.strip().splitlines()[-1])

    def test_the_python_stand_in_judged_the_moves(self):
        self.assertFalse(self.report["native"], "outside the app the Python stand-in judges")
        self.assertGreater(len(self.report["checks"]), 60)

    def test_a_move_carrying_a_protected_folder_is_refused(self):
        cases = {name: ok for name, ok in self.report["checks"].items() if "refused" in name}
        self.assertGreaterEqual(len(cases), 49)   # 7 folders x 7 ways, and another case's spelling where it folds.
        failed = {name: self.report["details"].get(name) for name, ok in cases.items() if not ok}
        self.assertEqual(failed, {})

    def test_ordinary_moves_still_work(self):
        cases = {name: ok for name, ok in self.report["checks"].items() if "refused" not in name}
        self.assertGreaterEqual(len(cases), 12)   # 13 where a folder may be renamed over an empty one.
        failed = {name: self.report["details"].get(name) for name, ok in cases.items() if not ok}
        self.assertEqual(failed, {})

    def test_every_skip_says_why(self):
        for name, why in self.report["skipped"].items():
            self.assertTrue(why, name)


class SourcePinTests(unittest.TestCase):
    """The entry points the cases above can't reach from a script: Blender's own moves and the trash."""

    def text(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_blenders_moves_ask_what_they_carry_first(self):
        fileops = self.text("source/blender/blenlib/intern/fileops_c.cc")
        move = fileops[fileops.index("static bool gate_refuses_move("):]
        move = move[:move.index("\n}\n")]
        remove_source = "gate_refuses_structure(from, BLI_FileOperation::Remove)"
        write_destination = "gate_refuses_structure(to, BLI_FileOperation::WriteExisting)"
        self.assertLess(move.index("file_gate_move_destination_refused(from, to, r_rename_only)"),
                        move.index(remove_source))
        self.assertLess(move.index("gate_refuses_carrying(from)"), move.index(remove_source))
        self.assertLess(move.index(remove_source), move.index(write_destination))
        native = self.text("source/blender/python/intern/bpy_angelo_guard_confine_file_gate.cc")
        self.assertIn("folders().move_refusal(from, -1) != nullptr", native)
        combined = native[native.index("bool BPY_angelo_guard_move_destination_refused("):]
        self.assertLess(combined.index("folders().move_refusal(from, -1, to ? to : \"\", -1, &intent, r_rename_only)"),
                        combined.index("folders().judge(to, true"))
        native_move = fileops[fileops.rindex("int BLI_path_move("):]
        self.assertLess(native_move.index("return rename(path_src, path_dst)"),
                        native_move.index("recursive_operation(path_src"))

    def test_the_trash_is_a_move_on_every_system(self):
        fileops = self.text("source/blender/blenlib/intern/fileops_c.cc")
        self.assertEqual(fileops.count("if (BLI_fileops_gate_refuses_trash("), 2)   # Windows and Linux.
        apple = self.text("source/blender/blenlib/intern/fileops_apple.mm")
        body = apple[apple.index("int BLI_delete_soft("):]
        self.assertLess(body.index("BLI_fileops_gate_refuses_trash(filepath)"), body.index("trashItemAtURL"))

    def test_native_copy_checks_the_mode_it_will_apply(self):
        fileops = self.text("source/blender/blenlib/intern/fileops_c.cc")
        body = fileops[fileops.index("static int copy_single_file("):]
        body = body[:body.index("\n}\n")]
        checked = body.index("gate_refuses(to, BLI_FileOperation::Copy, st.st_mode)")
        self.assertLess(body.index("lstat(from, &st)"), checked)
        self.assertLess(body.index("if (confined && S_ISLNK(st.st_mode))"), body.index("if (stat(from, &st)"))
        self.assertLess(body.index("if (stat(from, &st)"), checked)
        self.assertLess(checked, body.index("file_gate_open_descriptor(to, open_flags, open_mode)"))
        self.assertLess(checked, body.index("open(to, open_flags, 0666)"))
        self.assertLess(checked, body.index("fchmod(fd, st.st_mode)", checked))
        self.assertLess(checked, body.index("set_permissions(to, &st)", checked))
        windows = fileops[fileops.index("int BLI_copy("):]
        windows = windows[:windows.index("\n}\n")]
        self.assertLess(windows.index("gate_refuses(path_dst_with_filename, BLI_FileOperation::Copy, 0)"),
                        windows.index("CopyFileW("))

    def test_cycles_file_functions_are_judged(self):
        self.assertIn('{"_cycles", nullptr, "osl_compile",',
                      self.text("source/blender/python/intern/bpy_angelo_guard_confine_wrap_native.cc"))
        cycles = self.text("source/blender/python/intern/bpy_angelo_guard_confine_wrap_cycles.cc")
        self.assertIn('{"denoise", "merge", "maketx"}', cycles)
        # The values judged are the values Cycles gets: the call passes the wrapper's own copy of the arguments.
        self.assertIn("PyObject_Call(originals[function], arguments.args, arguments.kwargs)", cycles)
        # The function's own gate (the render-internal seal) decides before any path is judged: an empty call reaches
        # it, and only Cycles' own argument error (TypeError) lets the judging run.
        call = cycles[cycles.index("PyObject *cycles_call("):]
        probe = call.index("PyObject_CallNoArgs(originals[function])")
        self.assertLess(call.index("if (!confined_now())"), probe)
        self.assertLess(probe, call.index("PyErr_ExceptionMatches(PyExc_TypeError)"))
        self.assertLess(call.index("PyErr_ExceptionMatches(PyExc_TypeError)"), call.index("Arguments arguments("))

    def test_cycles_denoise_and_merge_are_closed_to_confined_callers(self):
        # Each writes through a temporary file beside the path it is given and renames it onto that path, so no path
        # judged before the call binds where it writes: past the seal's probe, a confined call is refused as native
        # code before its arguments are copied, read or handed to Cycles; only maketx is judged.
        cycles = self.text("source/blender/python/intern/bpy_angelo_guard_confine_wrap_cycles.cc")
        call = cycles[cycles.index("PyObject *cycles_call("):]
        call = call[:call.index("\n}\n")]
        closed = call.index("if (function == DENOISE || function == MERGE)")
        self.assertLess(call.index("PyErr_Clear();"), closed)
        self.assertLess(closed, call.index("refuse(NATIVE, what.c_str());"))
        self.assertLess(call.index("refuse(NATIVE, what.c_str());"), call.index("Arguments arguments("))
        self.assertEqual(call.count("PyObject_Call(originals[function], arguments.args"), 1)
        self.assertIn("judge_maketx(arguments)", call)
        for gone in ("judge_list(", "flat_paths(", "judge_paths("):
            self.assertNotIn(gone, cycles)

    def test_a_move_asks_the_network_before_anything_looks(self):
        moves = self.text("source/blender/python/intern/bpy_angelo_guard_confine_moves.cc")
        body = moves[moves.index("const char *Folders::move_refusal("):]
        network = body.index("network_lookup(move_lookup_spelling(path, dir_fd), dir_fd, false)")
        self.assertLess(network, body.index("last_component_links(path, dir_fd)"))
        self.assertLess(body.index("last_component_links(path, dir_fd)"),
                        body.index("resolve_unfollowed(path, dir_fd, from_trace)"))
        self.assertIn("final_path(source)", moves)   # Windows: the source as given, named by an unfollowed handle.
        hook = self.text("source/blender/python/intern/bpy_angelo_guard_confine_hook_files.cc")
        moved = hook[hook.index("static int move_refused("):]
        self.assertLess(moved.index("network_lookup(move_lookup_spelling(entry, dir_fd), dir_fd, false)"),
                        moved.index("last_component_links("))
        self.assertLess(moved.index("last_component_links("), moved.index("folders().move_refusal("))

    def test_shutil_move_gets_text_paths(self):
        confine = self.text("source/blender/python/intern/bpy_angelo_guard_confine_module.cc")
        self.assertIn("install_wrappers_move() == 0", confine)
        wrap = self.text("source/blender/python/intern/bpy_angelo_guard_confine_wrap_move.cc")
        self.assertIn('put_in("shutil", "move", wrapper, original_move);', wrap)
        self.assertLess(wrap.index("shutil_move_preflight(paths, rename_to)"),
                        wrap.index("PyObject_CallFunctionObjArgs(original_rename"))
        self.assertIn("else if (copy)", wrap)


if __name__ == "__main__":
    unittest.main()
