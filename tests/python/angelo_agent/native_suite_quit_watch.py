# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parent-side quit watchdog for a native suite: diagnostic only (stdlib only).

A suite that finished (its completion marker in its log, or its JSON receipt written) and is still alive
``QUIT_GRACE`` seconds later is hanging in its quit. The runner then samples its native stacks once into
``quit-hang-sample.txt`` in the suite's folder; once the process has ended the runner notes it at the end of the
suite's log (``note``: the child still writes that file until then). It never changes the suite's
status: the run's own timeout still ends it, and the outcome is classified as before. Each suite may also sample
itself (the attachment suite does), but a child whose quit wedges its own timers cannot be relied on to; the parent
can (the 2026-12-01 audit, #311: the attachment suite's intermittent quit hang, recheck 2 and 5 of b6edc4dae33, with
no Python frame).
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

QUIT_GRACE = 60.0    # Seconds from a suite's finish to its sample; its own quit deadline (wm.quit_blender) is less.
SAMPLE_NAME = "quit-hang-sample.txt"


def sampler(pid, out, platform=None, which=shutil.which):
    """The command that writes ``pid``'s native stacks to ``out``, or None where no sampler exists. ``out`` is passed
    as an argument (macOS ``sample``) or the command's stdout is redirected there (``stdout_to_file``)."""
    platform = sys.platform if platform is None else platform
    if platform == "darwin" and os.path.exists("/usr/bin/sample"):
        return ["/usr/bin/sample", str(pid), "3", "-file", str(out)], False
    if platform.startswith("linux"):
        if (tool := which("eu-stack")):
            return [tool, "-p", str(pid)], True
        if (tool := which("gdb")):
            return [tool, "-p", str(pid), "-batch", "-ex", "thread apply all bt"], True
    return None, False


class QuitWatch:
    """Polled by the runner while it waits on a suite (``native_suite_process._wait``)."""

    def __init__(self, plan, started, grace=QUIT_GRACE, run=subprocess.run, clock=time.monotonic, platform=None,
                 command=sampler):
        suite = plan["suite"]
        self.marker = suite.marker or None
        has_report = getattr(suite, "report", None) is not None and plan.get("report")
        self.report = Path(plan["report"]) if has_report else None
        self.log, self.out = Path(plan["log"]), Path(plan["directory"]) / SAMPLE_NAME
        self.started, self.grace, self.run, self.clock, self.platform = started, grace, run, clock, platform
        self.command = command
        self.offset, self.tail, self.finished_at, self.sampled, self.note = 0, "", None, False, None

    def watching(self):
        return self.marker is not None or self.report is not None

    def _finished(self):
        if self.report is not None:
            try:
                if self.report.stat().st_mtime >= self.started:
                    return True
            except OSError:
                pass
        if self.marker is None:
            return False
        try:
            with open(self.log, "rb") as log:
                log.seek(self.offset)
                chunk = log.read()
        except OSError:
            return False
        self.offset += len(chunk)
        text = self.tail + chunk.decode("utf-8", errors="replace")
        self.tail = text[-len(self.marker):]   # A marker split across two reads is still seen.
        return self.marker in text

    def poll(self, pid, remaining=None):
        """Called about once a second while the suite runs, ``remaining`` seconds before its deadline. Returns the
        sample's path once taken, else None."""
        if self.sampled or not self.watching():
            return None
        if self.finished_at is None:
            if self._finished():
                self.finished_at = self.clock()
            return None
        if self.clock() - self.finished_at < self.grace:
            return None
        self.sampled = True
        command, to_stdout = self.command(pid, self.out, self.platform)
        if command is None:
            note = "no native sampler on this platform"
        elif remaining is not None and remaining < 10.0:
            note = "not sampled: %.0f s left before the suite's deadline" % remaining   # Never past it.
        else:
            try:   # Within the suite's own deadline: the sample never holds the runner past it.
                limit = 120.0 if remaining is None else min(120.0, remaining - 5.0)
                with open(self.out, "w", encoding="utf-8") as out:
                    done = self.run(command, stdin=subprocess.DEVNULL, stdout=out if to_stdout else subprocess.DEVNULL,
                                    stderr=subprocess.STDOUT if to_stdout else subprocess.DEVNULL, timeout=limit,
                                    check=False)
                code = getattr(done, "returncode", None)
                size = self.out.stat().st_size if self.out.exists() else 0
                usable = code == 0 and size > 0   # A usable sample only from a clean exit that wrote stacks.
                note = ("native stacks in %s" % self.out.name if usable else
                        "sampler exit %s, %d bytes in %s (no usable sample)" % (code, size, self.out.name))
            except (OSError, subprocess.SubprocessError) as error:
                note = "sampling failed: %s" % error
        self.note = "quit watchdog (runner): still running %.0f s after the suite finished; %s" % (self.grace, note)
        return self.out

    def write_note(self):
        """After the process ended: the sample's note at the end of the suite's log, where its reader looks."""
        if self.note is None:
            return
        try:
            with open(self.log, "a", encoding="utf-8") as log:
                log.write("\n%s\n" % self.note)
        except OSError:
            pass
