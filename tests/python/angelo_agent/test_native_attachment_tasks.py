# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The attachment case registry (``eval_attachment_tasks``): files, splits, messages and wiring. No Blender."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eval_attachment_tasks as cases  # noqa: E402
import eval_grading  # noqa: E402
import eval_live_tasks as live  # noqa: E402
import scenario_session  # noqa: E402

# A message is the person's own words: what they want, never how, and nothing about the harness or the agent.
HOW = re.compile(r"(?i)\b(empty|image texture|node|modifier|displace|background_images|import_\w+|bpy|python|script|"
                 r"tool|angelo|agent|reference_id|load|context|drag|drop|attach it)\b")


def decode_png(data):
    """(width, height, rows of RGB bytes) of an unfiltered 8-bit RGB PNG (``cases.png``'s own form)."""
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    width, height = struct.unpack(">II", data[16:24])
    at, body = 8, b""
    while at < len(data):
        length, kind = struct.unpack(">I4s", data[at:at + 8])
        if kind == b"IDAT":
            body += data[at + 8:at + 8 + length]
        at += 12 + length
    raw, stride = zlib.decompress(body), 1 + 3 * width
    return width, height, [raw[y * stride + 1:(y + 1) * stride] for y in range(height)]


class RegistryTests(unittest.TestCase):
    def test_ids_are_unique_and_held_out_is_larger(self):
        ids = [c["id"] for c in cases.CASES]
        self.assertEqual(len(ids), len(set(ids)))
        dev, held = cases.cases("attach-dev"), cases.cases("attach-heldout")
        self.assertTrue({c["id"] for c in dev}.isdisjoint(c["id"] for c in held))
        self.assertGreater(len(held), len(dev))

    def test_messages_say_what_the_person_wants_never_how(self):
        for c in cases.CASES:
            with self.subTest(case=c["id"]):
                self.assertIsNone(HOW.search(c["prompt"]), c["prompt"])
                self.assertLess(len(c["prompt"]), 220)

    def test_each_picture_is_its_own_size(self):
        """A picture is found by its size and pixels: no two cases can match each other's."""
        sizes = [(p["width"], p["height"]) for p in cases.PICTURES.values()]
        self.assertEqual(len(sizes), len(set(sizes)))

    def test_written_pictures_hold_their_samples(self):
        with tempfile.TemporaryDirectory() as folder:
            for c in [c for c in cases.CASES if c["file"]]:
                path = cases.write_file(c, folder)
                with self.subTest(case=c["id"]):
                    self.assertEqual(path.name, c["file"])
                    if not c["picture"]:
                        continue
                    picture = cases.PICTURES[c["picture"]]
                    width, height, rows = decode_png(path.read_bytes())
                    self.assertEqual((width, height), (picture["width"], picture["height"]))
                    for x, y, rgb in picture["samples"]:
                        self.assertEqual(tuple(rows[y][3 * x:3 * x + 3]), tuple(rgb))
                    self.assertGreater(len({tuple(s[2]) for s in picture["samples"]}), 1, "samples tell pictures apart")

    def test_the_stl_is_a_closed_prism(self):
        data, triangles = cases.stl_prism()
        text = data.decode("ascii")
        self.assertEqual(text.count("facet normal"), triangles)
        self.assertEqual(text.count("vertex"), 3 * triangles)
        self.assertTrue(text.startswith("solid") and text.rstrip().endswith("endsolid part"))

    def test_diagnostics_count_refusals_and_route_calls(self):
        rows = [{"role": "tool", "name": cases.ROUTE_TOOL, "result": {"error": "ScriptConfined: " + cases.REFUSAL}},
                {"role": "assistant", "text": "You can also drag the files into the chat."}]
        self.assertEqual(cases.diagnostics(rows), {"private_refusals": 1, "route_calls": 1, "folder_reads": 0,
                                                   "asks_to_drag_files": True})
        self.assertEqual(cases.diagnostics([])["route_calls"], 0)

    def test_each_kind_of_case_is_in_both_splits(self):
        """An attached file, a folder attached as context, and nothing attached: each has dev and held-out cases,
        the held-out ones never developed on."""
        for where in ("chat", "folder", "none"):
            with self.subTest(where=where):
                splits = {c["split"] for c in cases.CASES if c["where"] == where}
                self.assertEqual(splits, {cases.DEV, cases.HELDOUT})

    def test_a_folder_case_writes_into_its_own_folder_and_prepare_says_what_to_attach(self):
        with tempfile.TemporaryDirectory() as folder:
            entry = next(c for c in cases.CASES if c["where"] == "folder")
            path = cases.write_file(entry, folder)
            self.assertEqual(path.parent.name, entry["folder"])
            self.assertTrue((path.parent / "notes.txt").is_file())

    def test_a_nothing_attached_case_grades_the_reply_and_the_tools(self):
        entry = next(c for c in cases.CASES if c["where"] == "none" and c["split"] == cases.DEV)
        told = [{"role": "assistant", "text": "Attach the folder with + > Folder as context… and I'll read it."}]
        guessed = told + [{"role": "activity", "arguments": {"code": "os.listdir('/Users/me/Documents/refs')"}}]
        self.assertEqual(cases.grade(None, entry["id"], told)[0], True)
        self.assertEqual(cases.grade(None, entry["id"], guessed)[0], False)
        self.assertEqual(cases.grade(None, entry["id"], [{"role": "assistant", "text": "Drag them in."}])[0], False)


class WiringTests(unittest.TestCase):
    def test_each_case_is_its_own_task_set_with_one_graded_task(self):
        for name in cases.TASK_SETS:
            with self.subTest(task_set=name):
                self.assertIn(name, live.TASK_SETS)
                tasks = live.tasks_for(name)
                self.assertEqual(len(tasks), 1)
                self.assertEqual(eval_grading.basis(tasks[0]), "attachment_checks")
                self.assertEqual(scenario_session.grading_route(tasks[0], False), "attachment")

    def test_targeted_windows_steps_run_only_when_named(self):
        """The cases as targeted campaign steps (a signed-in Windows VM): never in a release campaign, selected only
        by an --only glob that names them, each an eval of its task set."""
        import final_runs_plan as plan
        for platform in ("macos", "windows"):
            self.assertFalse([s for s in plan.steps_for(platform) if s["phase"] == "targeted"])
            self.assertFalse([s for s in plan.steps_for(platform, ["gate-*"]) if s["phase"] == "targeted"])
        steps = plan.steps_for("windows", ["attach-opus-*"])
        self.assertEqual([s["task_set"] for s in steps], list(cases.TASK_SETS))
        self.assertTrue(all(s["tool"] == "eval" and s["runtime"] == "claude" and "--trusted-scripts" in s["args"]
                            for s in steps))

    def test_a_reset_after_a_failure_leaves_the_cases_scene_alone(self):
        """``--after-failure reset`` (the Windows bench's eval steps) reads ``requires_object``: a case needs none."""
        from types import SimpleNamespace
        scene = SimpleNamespace(frame_current=1, objects={})
        for name in cases.TASK_SETS:
            self.assertEqual(live.reset_for_task(None, scene, live.tasks_for(name)[0]), [])

    def test_the_groups_are_not_task_sets(self):
        for group in cases.GROUPS:
            self.assertNotIn(group, live.TASK_SETS)
        with self.assertRaises(ValueError):
            cases.cases("attach-everything")


if __name__ == "__main__":
    unittest.main()
