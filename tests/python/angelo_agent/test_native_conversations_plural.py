# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Conversations popover safety: ``plural_`` call shape, disjoint hover hits, and day-qualified timestamps.

Pins three regressions caught in public PR #2:
1. Passing ``count=`` alongside the positional count to ``plural_()`` raised ``TypeError`` while drawing the Delete
   confirmation row (dropping Cancel/Delete buttons) and the Recently Deleted header.
2. Registering ``open`` across the whole hovered chat row overlapped ``rename``/``delete``, causing C consent-region
   ambiguity refusal.
3. Chat-list labels use day-qualified ``format_when`` and (on Windows) follow the OS time zone rather than ``TZ``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import datetime
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from host_test_policy import environment_skip

ADDONS = Path(__file__).resolve().parents[3] / "scripts/addons_core"
SOURCES = ADDONS / "angelo_agent"
sys.path.insert(0, str(ADDONS))
from angelo_agent import consent_cap, conversations_layout, ui_formats, ui_text  # noqa: E402


def plural_calls(path):
    """Every ``plural_(...)`` call in ``path`` as ``(line, passes_count_keyword, positional_count)``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "")
        if name != "plural_":
            continue
        keyword = any(item.arg == "count" for item in node.keywords)
        found.append((node.lineno, keyword, bool(node.args)))
    return found


class PluralCallShapeTests(unittest.TestCase):
    def test_no_angelo_agent_call_passes_plural_count_twice(self):
        for path in sorted(SOURCES.glob("*.py")):
            for line, keyword, positional_count in plural_calls(path):
                with self.subTest(file=path.name, line=line):
                    self.assertFalse(keyword and positional_count,
                                     "plural_ takes its count first: passing count= too raises TypeError")

    def test_delete_and_header_sentences_format_cleanly(self):
        confirm = ui_text.plural_(30, "It moves to Recently Deleted, where you can restore it for {count} day.",
                                  "It moves to Recently Deleted, where you can restore it for {count} days.")
        header = ui_text.plural_(30, "Chats here are removed after {count} day.",
                                 "Chats here are removed after {count} days.")
        self.assertIn("30 days", confirm)
        self.assertIn("30 days", header)


class PopoverRowGeometryTests(unittest.TestCase):
    def test_chat_row_imports_format_when_and_trims_open_hit_when_pointed(self):
        source = (SOURCES / "conversations_popover.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        chat = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_chat")
        imported = set()
        for node in ast.walk(chat):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("ui_formats"):
                imported.update(alias.name for alias in node.names)
        called = {node.func.id for node in ast.walk(chat)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                  and node.func.id.startswith("format_")}
        self.assertEqual(called, {"format_when"})
        self.assertTrue(called <= imported)
        self.assertIn('(rx, ry, rw - 64, rh) if pointed else rect', source)

    def test_trimmed_open_rect_is_disjoint_from_buttons_in_ltr_and_rtl(self):
        rect = (13.0, 100.0, 390.0, 46.0)
        rx, ry, rw, rh = rect
        open_rect = (rx, ry, rw - 64.0, rh)
        rename, delete = conversations_layout.buttons(rect)
        region_w = 500
        for scale in (1.0, 1.25, 1.5, 2.0):
            for rtl in (False, True):
                boxes = []
                for x, y, w, h in (open_rect, rename, delete):
                    left = (region_w - (x + w) * scale) if rtl else (x * scale)
                    boxes.append(consent_cap.inward(left, y * scale, w * scale, h * scale, exact=False))
                self.assertTrue(all(boxes))
                for i in range(len(boxes)):
                    for j in range(i + 1, len(boxes)):
                        ax, ay, aw, ah = boxes[i]
                        bx, by, bw, bh = boxes[j]
                        overlaps = ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah
                        self.assertFalse(overlaps, f"scale={scale} rtl={rtl} {boxes[i]} vs {boxes[j]}")


class PendingRenameTimerTests(unittest.TestCase):
    """Exercise the actual timer function without importing the Blender operator module."""

    def setUp(self):
        tree = ast.parse((SOURCES / "conversations_ui.py").read_text(encoding="utf-8"))
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_write_owed")
        self.register = mock.Mock()
        self.conversations = SimpleNamespace(write_pending=mock.Mock(), owed=mock.Mock(return_value=True))
        self.namespace = {"bpy": SimpleNamespace(app=SimpleNamespace(timers=SimpleNamespace(register=self.register))),
                          "conversations": self.conversations, "_pending_timer_active": False,
                          "PENDING_INTERVAL": 0.5, "PENDING_SECONDS": 120}
        exec(compile(ast.Module(body=[function], type_ignores=[]), "conversations_ui.py", "exec"), self.namespace)
        self.start = self.namespace["_write_owed"]

    def test_repeated_renames_share_one_timer_and_restart_after_completion(self):
        self.start()
        self.start()
        self.register.assert_called_once()
        retry = self.register.call_args.args[0]
        self.assertEqual(retry(), 0.5)
        self.conversations.owed.return_value = False
        self.assertIsNone(retry())
        self.assertFalse(self.namespace["_pending_timer_active"])
        self.start()
        self.assertEqual(self.register.call_count, 2)

    def test_callback_failure_does_not_leave_the_timer_marked_active(self):
        self.start()
        self.conversations.write_pending.side_effect = OSError("chat write failed")
        self.assertIsNone(self.register.call_args.args[0]())
        self.assertFalse(self.namespace["_pending_timer_active"])

    def test_registration_failure_allows_a_later_rename_to_retry(self):
        self.register.side_effect = RuntimeError("timer unavailable")
        self.start()
        self.assertFalse(self.namespace["_pending_timer_active"])
        self.register.side_effect = None
        self.start()
        self.assertTrue(self.namespace["_pending_timer_active"])
        self.assertEqual(self.register.call_count, 2)


class ClockFormattingTests(unittest.TestCase):
    def test_format_when_includes_day_and_rejects_invalid_values(self):
        now = datetime.datetime(2026, 12, 11, 15, 30).timestamp()
        same_day = datetime.datetime(2026, 12, 11, 9, 5).timestamp()
        yesterday = datetime.datetime(2026, 12, 10, 22, 15).timestamp()
        earlier = datetime.datetime(2026, 12, 7, 14, 20).timestamp()
        self.assertEqual(ui_formats.format_when(same_day, now), "Today 09:05")
        self.assertEqual(ui_formats.format_when(yesterday, now), "Yesterday 22:15")
        self.assertEqual(ui_formats.format_when(earlier, now), "7 December 2026, 14:20")
        for bad in (None, True, False, "today", float("inf"), float("nan")):
            self.assertEqual(ui_formats.format_when(bad, now), "")
            self.assertIsNone(ui_formats.local_date(bad))

    @unittest.skipUnless(sys.platform == "win32", environment_skip("Windows TZ override"))
    def test_labels_and_groups_follow_windows_not_process_tz(self):
        script = (
            "import datetime as d, sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from angelo_agent import conversations_layout, ui_formats\n"
            "utc = d.timezone.utc\n"
            "epoch = d.datetime(2026, 12, 9, 3, 55, tzinfo=utc).timestamp()\n"
            "now = d.datetime(2026, 12, 9, 18, tzinfo=utc).timestamp()\n"
            "print(ui_formats.format_when(epoch, epoch))\n"
            "print(ui_formats.format_when(epoch, now))\n"
            "print(conversations_layout.group(epoch, now))\n"
        )

        def run(tz=None):
            env = {**os.environ, "PYTHONUTF8": "1"}
            env.pop("TZ", None)
            if tz is not None:
                env["TZ"] = tz
            result = subprocess.run([sys.executable, "-c", script, str(ADDONS)], env=env,
                                    capture_output=True, text=True, check=True)
            return result.stdout.splitlines()

        self.assertEqual(run("UTC0"), run(), "UI time and date groups must not depend on the process TZ")


if __name__ == "__main__":
    unittest.main()
