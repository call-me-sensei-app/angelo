# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Long main-thread work in time slices, so putting a motion on a character never holds Angelo still (2.2.0
break-it S14; the maintainer's target: no single main-thread gap over about 100 ms; doc/angelo/ai_motion.rst,
"The job").

A *step generator* does its work in pieces, each well under the budget, and yields between them (a number it yields is
its progress, 0 to 1). ``drain`` runs one to its end on the spot (tests, small callers). ``Slices`` runs one on a
Blender timer: each tick runs pieces until ``BUDGET_S`` has passed and gives the event loop back, so Angelo redraws
and takes input between ticks; ``context`` (a motion job's work scene, motion_workspace) is entered around every
tick; a piece that sets the scene's frame to read a pose sets it back to the person's frame
before the tick ends. ``longest`` is the longest tick: the longest main-thread gap the work caused. ``cancel`` closes
the generator, so every ``finally`` in it runs (temporary objects removed) before the caller rolls back.
"""

import time

from . import live_target

BUDGET_S = 0.04


def drain(steps):
    """Run a step generator to its end; returns its value."""
    while True:
        try:
            next(steps)
        except StopIteration as done:
            return done.value


def scaled(steps, low, high, count):
    """``steps`` with its yields turned into progress from ``low`` to ``high`` over ``count`` pieces."""
    done = 0
    while True:
        try:
            next(steps)
        except StopIteration as finished:
            return finished.value
        done += 1
        yield low + (high - low) * min(1.0, done / max(count, 1))


class Slices:
    scene = live_target.SceneAttribute()   # By identity: a load or a deleted scene between ticks reads as None.

    def __init__(self, steps, on_done=None, scene=None, budget=BUDGET_S, clock=time.perf_counter, context=None):
        self.steps, self.on_done, self.scene, self.budget, self.clock = steps, on_done, scene, budget, clock
        self.context = context   # A callable giving the context manager every slice runs in (a work scene's).
        self.longest, self.ticks, self.progress, self.busy_s, self.longest_step = 0.0, 0, 0.0, 0.0, 0.0
        self.done, self.result, self.error = False, None, None
        self.longest_at = ""

    def start(self):
        """On a timer, each slice through ``edit_tool_hold.guarded``: while the person's own operation is in progress
        (a drag, a modal tool) a slice waits and the status bar says Angelo's work is waiting; it never edits Blender's
        data under that operation."""
        import bpy
        from . import edit_tool_hold, timer_jobs
        self.steps = timer_jobs.track(self.steps)   # A load, a quit or unregister closes it (timer_jobs).
        self.guarded_tick = edit_tool_hold.guarded(self.tick, waiting=True)
        bpy.app.timers.register(self.guarded_tick, first_interval=0.0)
        return self

    def tick(self):
        """One slice; the timer's next interval, or None once finished."""
        if self.done:
            return None
        from . import timer_jobs
        if timer_jobs.aborted(self.steps):   # Closed by a load, a quit or unregister: never read as finished.
            self.done, self.error = True, RuntimeError("the file it worked on was closed")
            return None
        start = self.clock()
        try:
            scene = self.scene
            frame = (scene.frame_current, scene.frame_subframe) if scene is not None else None
        except ReferenceError:
            frame = None
        entered = None
        try:
            if self.context is not None:
                manager = self.context()
                manager.__enter__()
                entered = manager   # Only once entered: a context that failed to enter is never exited.
            while True:
                before = self.clock()
                value = next(self.steps)
                took = self.clock() - before
                if took > self.longest_step:   # Where the longest step ended (its yield), for the receipt.
                    self.longest_step, self.longest_at = took, _where(self.steps)
                if isinstance(value, (int, float)):
                    self.progress = float(value)
                if self.clock() - start >= self.budget:
                    break
        except StopIteration as finished:
            self.done, self.result = True, finished.value
        except Exception as error:   # noqa: BLE001 - handed to the caller, which rolls back and says so.
            self.done, self.error = True, error
            try:   # Failed before or between its steps (its work scene gone): its cleanups run now, never later.
                getattr(self.steps, "close", lambda: None)()
            except Exception:   # noqa: BLE001 - the slice's own error is the one reported.
                pass
        finally:
            if entered is not None:
                entered.__exit__(None, None, None)
            try:
                scene = self.scene
                if frame is not None and scene is not None and (scene.frame_current, scene.frame_subframe) != frame:
                    scene.frame_set(frame[0], subframe=frame[1])
            except ReferenceError:
                pass
            spent = self.clock() - start
            self.ticks, self.busy_s, self.longest = self.ticks + 1, self.busy_s + spent, max(self.longest, spent)
        if self.done:
            if self.on_done is not None:
                self.on_done(self)
            return None
        return 0.0

    def cancel(self):
        """Stop: the generator is closed (its ``finally`` blocks run); the timer ends."""
        import bpy
        if not self.done:
            self.done = True
            entered = None
            try:   # The work scene gone: the generator closes all the same, outside it.
                if self.context is not None:
                    manager = self.context()
                    manager.__enter__()
                    entered = manager
            except RuntimeError:
                entered = None
            try:
                self.steps.close()
            finally:
                if entered is not None:
                    entered.__exit__(None, None, None)
        timer = getattr(self, "guarded_tick", None)
        if timer is not None and bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)

    def run_here(self):
        """Every slice back to back, measured alike, without a timer (background runs and tests)."""
        while self.tick() is not None:
            pass
        return self

    def stats(self):
        return {"longest_tick_s": round(self.longest, 4), "longest_step_s": round(self.longest_step, 4),
                "longest_step_at": self.longest_at,
                "ticks": self.ticks, "busy_s": round(self.busy_s, 3)}


def _where(steps):
    """``module:line`` of the innermost generator a step generator is suspended in (``yield from`` followed)."""
    import types
    frame = None
    while steps is not None:
        if not hasattr(steps, "gi_frame") and hasattr(steps, "generator"):   # A timer job (timer_jobs.Job): its own.
            steps = steps.generator
        frame = getattr(steps, "gi_frame", None) or frame
        inner = getattr(steps, "gi_yieldfrom", None)
        if inner is None and frame is not None:   # ``scaled`` drives its steps with next(): follow them too.
            inner = frame.f_locals.get("steps")
            inner = inner if isinstance(inner, types.GeneratorType) and inner is not steps else None
        steps = inner
    if frame is None:
        return ""
    return "%s:%d" % (frame.f_code.co_filename.replace("\\", "/").rsplit("/", 1)[-1], frame.f_lineno)
