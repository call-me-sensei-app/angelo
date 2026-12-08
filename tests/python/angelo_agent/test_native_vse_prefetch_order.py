# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The sequencer's prefetch thread hands its job back safely. No Blender.

``prefetch_stop()`` (main thread) spins until the prefetch thread clears ``PrefetchJob::running``; then
``seq_prefetch_free()`` frees the job's evaluated scene, and ``seq_prefetch_start_ex()`` rebuilds it before joining
the old thread. The thread used to clear ``running`` and only then write ``scene_eval->ed->runtime->prefetch_job``:
a write into data the main thread may already have freed, through plain ``bool`` flags (found 12-02 in a review,
SWEEP-2.2.0-EXPOSURE A5; upstream main has the same order). Now every control flag both threads touch is
``std::atomic<bool>``; the thread's only exit is: unlink the evaluated scene, clear ``running`` with release order,
return, and nothing else in the thread touches ``running``. A resume bumps a generation and notifies under the suspend
mutex; the worker decides whether to sleep outside that mutex (the check may evict cache entries, and a preview draw
must never wait for that) and holds it only to compare the generation and enter the wait. Comments and string
literals are removed before anything is parsed.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PREFETCH = ROOT / "source/blender/sequencer/intern/prefetch.cc"


def code_only(source):
    """``source`` without comments, string and character literals (each replaced by a blank)."""
    pattern = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)
    return pattern.sub(lambda m: " " if m.group(0).startswith("/") else '""', source)


def squeeze(text):
    """Whitespace removed, so ``pfjob -> running . store`` reads as ``pfjob->running.store``."""
    return re.sub(r"\s+", "", text)


def function_body(code, name):
    """The body of the top-level function ``name`` in comment-free ``code``."""
    match = re.search(r"^[^\n;]*\b%s\s*\([^;{]*\)\s*\{" % re.escape(name), code, re.M)
    assert match, name
    depth, start = 0, match.end() - 1
    for index in range(start, len(code)):
        depth += {"{": 1, "}": -1}.get(code[index], 0)
        if depth == 0:
            return code[start + 1:index]
    raise AssertionError("unbalanced " + name)


def top_level(body):
    """``body``'s statements at its own depth (nested blocks dropped), squeezed: a statement inside an ``if`` or a
    loop is not one of these."""
    flat, depth = [], 0
    for char in body:
        if char == "{":
            depth += 1
            flat.append(";")
        elif char == "}":
            depth -= 1
        elif depth == 0:
            flat.append(char)
    return [s for s in squeeze("".join(flat)).split(";") if s]


def found(test, text, needle):
    """The position of ``needle`` in ``text``; the test fails when it is missing (a -1 never orders anything)."""
    position = text.find(needle)
    test.assertGreaterEqual(position, 0, "missing: " + needle)
    return position


class PrefetchOrderTests(unittest.TestCase):
    def setUp(self):
        self.code = code_only(PREFETCH.read_text(encoding="utf-8"))

    def test_every_control_flag_is_atomic(self):
        struct = re.search(r"struct PrefetchJob \{(.*?)\n\};", self.code, re.S).group(1)
        declared = {name: kind for kind, name in re.findall(r"^\s*([\w:<>]+)\s+(\w+)\s*=", struct, re.M)}
        for flag in ("running", "waiting", "stop", "is_scrubbing"):
            with self.subTest(flag=flag):
                self.assertEqual(declared.get(flag), "std::atomic<bool>", declared)
        self.assertEqual(declared.get("resume_generation"), "std::atomic<uint64_t>", declared)

    def test_the_threads_only_exit_unlinks_then_releases_then_returns(self):
        body = squeeze(function_body(self.code, "seq_prefetch_frames"))
        statements = top_level(function_body(self.code, "seq_prefetch_frames"))
        self.assertEqual(statements[-3:], ["pfjob->scene_eval->ed->runtime->prefetch_job=nullptr",
                                           "pfjob->running.store(false,std::memory_order_release)",
                                           "returnnullptr"])
        self.assertEqual(len(re.findall(r"\breturn\b", function_body(self.code, "seq_prefetch_frames"))), 1,
                         "one return, the last statement")
        self.assertEqual(body.count("pfjob->running"), 1, "nothing but the final store touches running")

    def test_a_resume_posts_its_generation_and_notifies_under_the_suspend_mutex(self):
        body = squeeze(function_body(self.code, "seq_prefetch_resume"))
        self.assertIn("if(pfjob&&pfjob->running){", body)
        steps = [found(self, body, s) for s in ("BLI_mutex_lock(&pfjob->prefetch_suspend_mutex)",
                                                "pfjob->resume_generation.fetch_add(1,std::memory_order_release)",
                                                "BLI_condition_notify_one(&pfjob->prefetch_suspend_cond)",
                                                "BLI_mutex_unlock(&pfjob->prefetch_suspend_mutex)")]
        self.assertTrue(steps[0] < steps[1] < steps[2] < steps[3], body)

    def test_the_worker_holds_the_suspend_mutex_only_to_check_the_generation_and_wait(self):
        body = squeeze(function_body(self.code, "seq_prefetch_do_suspend"))
        self.assertTrue(body.startswith("while(!pfjob->stop){"), "stop is checked first on every pass")
        lock = found(self, body, "BLI_mutex_lock(&pfjob->prefetch_suspend_mutex)")
        unlock = found(self, body, "BLI_mutex_unlock(&pfjob->prefetch_suspend_mutex)")
        locked = body[lock:unlock]
        self.assertLess(lock, unlock)
        self.assertLess(found(self, body, "seq_prefetch_need_suspend(pfjob)"), lock, "the sleep decision is outside it")
        for outside in ("seq_prefetch_need_suspend", "seq_prefetch_update_area", "seq_prefetch_is_cache_full"):
            self.assertNotIn(outside, locked)
        guard = re.search(r"if\(([^{]*)\)\{BLI_condition_wait\(", locked)
        self.assertIsNotNone(guard, locked)
        self.assertEqual(guard.group(1),
                         "pfjob->resume_generation.load(std::memory_order_relaxed)==generation&&!pfjob->stop")
        decide = re.search(r"if\(([^{]*seq_prefetch_need_suspend\(pfjob\)[^{]*)\)\{break;", body)
        self.assertIsNotNone(decide, body)
        self.assertTrue(decide.group(1).startswith("pfjob->stop||"), "stop before the eviction check")
        self.assertLess(found(self, body, "seq_prefetch_update_area(pfjob)"), lock, "an unseen resume refreshes first")

    def test_the_worker_stays_suspended_across_retries(self):
        body = squeeze(function_body(self.code, "seq_prefetch_do_suspend"))
        lock = found(self, body, "BLI_mutex_lock(&pfjob->prefetch_suspend_mutex)")
        self.assertLess(found(self, body, "pfjob->waiting=true"), lock)
        self.assertEqual(body.count("pfjob->waiting=false"), 1)
        self.assertEqual(top_level(function_body(self.code, "seq_prefetch_do_suspend"))[-1], "pfjob->waiting=false",
                         "cleared only when the suspend loop ends")

    def test_the_caller_stores_the_scrub_state_before_it_resumes(self):
        body = squeeze(function_body(self.code, "seq_prefetch_start"))
        self.assertLess(found(self, body, "seq_prefetch_job_scrubbing_set(scene,scrubbing);"),
                        found(self, body, "seq_prefetch_resume(scene);"))


if __name__ == "__main__":
    unittest.main()
