# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every live-eval task set (``eval_live_tasks.TASK_SETS``) gives each task the fields the in-app driver reads
(``eval_live_tasks.TASK_FIELDS``), so no billed run launches Angelo only to stop at its first task: the light-sky sets
had no "source" (2.2.0, 11-27). Without Blender."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import eval_live_tasks  # noqa: E402


class TaskFieldTests(unittest.TestCase):
    def test_every_set_gives_every_task_the_fields_the_driver_reads(self):
        for name in eval_live_tasks.TASK_SETS:
            with self.subTest(task_set=name):
                tasks = eval_live_tasks.tasks_for(name)
                self.assertTrue(tasks)
                for task in tasks:
                    self.assertEqual([f for f in eval_live_tasks.TASK_FIELDS if f not in task], [], task.get("id"))

    def test_a_task_without_one_is_refused_naming_it(self):
        from unittest.mock import patch
        with patch.object(eval_live_tasks, "_tasks_for", lambda *args: [{"id": "t1", "kind": "x", "prompt": "p"}]):
            with self.assertRaisesRegex(ValueError, "t1 of set default has no source"):
                eval_live_tasks.tasks_for("default")

    def test_the_driver_reads_no_other_field_of_every_task(self):
        """A field the driver reads unguarded from every task is in TASK_FIELDS (``task["name"]`` outside a kind's
        own branch)."""
        import re
        source = (HERE / "eval_live_agent_session.py").read_text(encoding="utf-8")
        record = re.search(r"self\.record = \{(.*?)\}", source, re.S).group(1)
        self.assertEqual(set(re.findall(r'task\["(\w+)"\]', record)) - set(eval_live_tasks.TASK_FIELDS), set())


if __name__ == "__main__":
    unittest.main()
