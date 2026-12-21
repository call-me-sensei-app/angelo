# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Work one thread hands another runs only as ``WorkItem``s (doc/angelo/script_confinement.rst, "Work handed to
another thread"; coordinator, 2026-11-15: one class rule for every Angelo pool and cross-thread consumer).

A thread that already runs (a pool's worker, a chat lane) cannot tell who put a callable on its queue: a builtin a
confined script put there would run unconfined. So:

* ``work(function, *args, **kwargs)`` makes a ``WorkItem``: in the app ``_bpy._angelo_guard.WorkItem``, a C object
  that records, when it is made, whether its maker was confined, with nothing a script can set;
* ``run(item, *extra)`` runs one, confined when its maker was, and refuses anything else;
* ``Pool``: the thread pool every long-lived Angelo pool is (``ThreadPoolExecutor``'s ``submit`` and ``shutdown``).
  Its workers hold ``run`` and the item and future types as locals of the running loop, so rebinding a module name
  changes nothing for a loop already running, and they take only a ``WorkItem`` with a real ``Future``. Its threads
  are daemon threads, so none ever holds the interpreter at exit. A pool whose work in hand should still end at quit
  (``join_at_exit``: the bake writers) is closed at interpreter exit and waited for at most ``EXIT_JOIN_SECONDS``, as
  ``ThreadPoolExecutor``'s exit hook does without a bound. Before 2.2.0 those pools' threads were non-daemon with no
  such hook: a quit while a bake job's pool was open waited for its idle workers forever (2026-12-02, Mac 1).

``test_native_guard_work`` inventories every pool and every cross-thread consumer of callables in Angelo's code and
fails on one that does not go through here. Without ``_bpy._angelo_guard`` (host tests) a Python stand-in records
the same.
"""

import queue
import threading
import time
import traceback
import weakref

from . import script_confinement

_guard = script_confinement._guard
_FUTURE_TYPE = None


def _future_type():
    global _FUTURE_TYPE
    if _FUTURE_TYPE is None:
        from concurrent.futures import Future
        _FUTURE_TYPE = Future
    return _FUTURE_TYPE


class _PythonWorkItem:
    """The stand-in for ``_bpy._angelo_guard.WorkItem`` outside the app."""
    __slots__ = ("function", "args", "kwargs", "made_confined")

    def __init__(self, function, args=(), kwargs=None):
        if not callable(function):
            raise TypeError("WorkItem: not callable")
        self.function, self.args, self.kwargs = function, tuple(args or ()), dict(kwargs or {})
        self.made_confined = script_confinement.confined()


def _python_run(item, *extra):
    if type(item) is not _PythonWorkItem:
        raise script_confinement._PythonConfined(script_confinement.GUARD, "run_work: not a WorkItem")
    function = script_confinement.defer(item.function) if item.made_confined else item.function
    return function(*item.args, *extra, **item.kwargs)


WorkItem = _guard.WorkItem if _guard is not None else _PythonWorkItem
run = _guard.run_work if _guard is not None else _python_run


def work(function, *args, **kwargs):
    """``function(*args, **kwargs)`` as work for another thread."""
    return WorkItem(function, args, kwargs)


def _tracebacks(error, ident=id, base=BaseException,
                read=(BaseException.__traceback__.__get__, BaseException.__cause__.__get__,
                      BaseException.__context__.__get__)):
    """The tracebacks of a failed job's exception and of every exception it chains (cause and context both), taken
    before its future is settled, so a reader's own later frames are never touched. Reads each exception through
    ``BaseException``'s own descriptors (never a subclass's override) with every helper bound when this was defined
    (a confined region's rebinding never reaches a running worker). Best effort: its caller publishes the job's error
    whatever this meets."""
    found = []
    try:
        traceback_of, cause_of, context_of = read
        pending, seen = [error], {}
        while pending:
            error = pending.pop()
            if error is None or ident(error) in seen:
                continue
            seen[ident(error)] = True
            found.append(traceback_of(error))
            pending += [cause_of(error), context_of(error)]
    except base:   # noqa: BLE001 - what was found so far is cleared; the future is settled regardless.
        pass
    return found


def _clear_frames(tracebacks, clear_frames=traceback.clear_frames, base=BaseException):
    """Best effort, after the future is settled: the finished frames of ``tracebacks`` drop their locals (their lines
    stay for a log; the still-running ``_run_next`` frame is skipped). Never raises."""
    for each in tracebacks:
        try:
            clear_frames(each)
        except base:   # noqa: BLE001 - a destructor that raised while a frame let go of its locals.
            pass


def _worker(jobs):
    run_work, item_type, future_type = run, WorkItem, _future_type()   # Fixed for this loop's life.
    run_next, cleanup = _run_next, (_tracebacks, _clear_frames)
    while run_next(jobs, run_work, item_type, future_type, cleanup):
        pass


def _run_next(jobs, run_work, item_type, future_type, cleanup):
    """Take one job and run it; False at the end marker. Everything the job reaches lives in this short frame, never
    in the loop, and is let go of right after its future is settled (never before: letting go can run a destructor
    that waits for that future), before the worker waits for the next job. An idle worker holds nothing of the last
    one. Before 2.2.0 the loop's own ``job``, ``future`` and ``item`` kept a finished unit's arguments and result (a
    texture set's prepared channels) alive until the next job came, while the write queue, its future collected,
    already counted them freed (maintainer's audit of F5final16: 4 MiB of channels left after a 512 px set). A
    failed job's frames are cleared of their locals afterwards, best effort (``_tracebacks``, ``_clear_frames``)."""
    job = jobs.get()
    if job is None:
        return False
    try:
        future, item = job
    except (TypeError, ValueError):
        return True   # Not a job this pool made: dropped, never called.
    job = None
    if type(future) is not future_type or type(item) is not item_type:
        return True
    if not future.set_running_or_notify_cancel():
        return True   # Cancelled: dropped with this frame.
    tracebacks_of, clear_frames = cleanup
    try:
        result = run_work(item)
    except BaseException as error:   # noqa: BLE001 - the caller reads it from the future.
        tracebacks = ()
        try:
            tracebacks = tracebacks_of(error)
        except BaseException:   # noqa: BLE001 - nothing captured (out of memory): the error is published regardless.
            pass
        try:
            future.set_exception(error)
        finally:   # Also when a completion callback raised: the traceback keeps this frame, never the future.
            future = item = error = None
            try:
                clear_frames(tracebacks)
            except BaseException:   # noqa: BLE001 - best effort: the worker always goes on to the next job.
                pass
            tracebacks = None
        return True
    try:
        future.set_result(result)
    finally:
        future = item = result = None
    return True


EXIT_JOIN_SECONDS = 5.0   # One budget a quit shares across every ``join_at_exit`` pool's workers: best effort for
                          # work in hand (a bake writer's file in its job's hidden staging), never a write guarantee.
_JOINED_AT_EXIT = weakref.WeakSet()   # Pools still to close at exit.
_EXIT_THREADS = weakref.WeakSet()     # Their workers, joined at exit while alive, even after their pool's shutdown.


def close_at_exit(seconds=None):
    """Interpreter exit (``threading._register_atexit``, before Python joins non-daemon threads): close every open
    ``join_at_exit`` pool, so an idle worker ends at once, and wait up to ``seconds`` in all for the ones still
    working. Their threads are daemon threads: one still working after that never holds the exit."""
    deadline = time.monotonic() + (EXIT_JOIN_SECONDS if seconds is None else seconds)
    for pool in list(_JOINED_AT_EXIT):   # Work not started yet never starts: only the work in hand gets the budget.
        pool.shutdown(wait=False, cancel_futures=True)
    for thread in list(_EXIT_THREADS):
        if thread is not threading.current_thread():
            thread.join(max(0.0, deadline - time.monotonic()))


try:   # The hook ThreadPoolExecutor uses: it runs before the interpreter joins non-daemon threads.
    threading._register_atexit(close_at_exit)
    EXIT_HOOK = "threading"
except (AttributeError, RuntimeError):   # An interpreter without it, or one already exiting.
    import atexit
    atexit.register(close_at_exit)
    EXIT_HOOK = "atexit"


def _end_workers(jobs, count):
    for _ in range(count):
        jobs.put(None)


class Pool:
    """A few daemon worker threads that run only ``WorkItem``s (``submit`` makes them). ``join_at_exit``: a quit
    closes the pool and waits up to ``EXIT_JOIN_SECONDS`` for its work in hand (``close_at_exit``); otherwise the
    interpreter never waits for it."""

    def __init__(self, workers, name, join_at_exit=False):
        self._jobs, self._threads, self._closed = queue.SimpleQueue(), [], False
        self._lock = threading.Lock()   # submit and shutdown: no job is ever put behind the end markers.
        try:
            for index in range(max(1, int(workers))):
                thread = threading.Thread(target=_worker, args=(self._jobs,), name="%s-%d" % (name, index),
                                          daemon=True)
                thread.start()
                self._threads.append(thread)
        except BaseException:   # A thread that could not start: the ones that did end, never left waiting.
            _end_workers(self._jobs, len(self._threads))
            raise
        # A pool its owner drops without shutting down (a document closed mid-bake) ends its idle workers when it is
        # collected: they never wait on a queue nobody can reach, at quit or before.
        weakref.finalize(self, _end_workers, self._jobs, len(self._threads))
        if join_at_exit:
            _JOINED_AT_EXIT.add(self)
            for thread in self._threads:
                _EXIT_THREADS.add(thread)

    def submit(self, function, *args, **kwargs):
        item = work(function, *args, **kwargs)
        future_type = _future_type()
        with self._lock:   # Checked and queued at once: a shutdown never puts its markers in between.
            if self._closed:
                raise RuntimeError("cannot schedule new futures after shutdown")
            future = future_type()
            self._jobs.put((future, item))
        return future

    def join(self, seconds):
        """After ``shutdown``: wait up to ``seconds`` in all for the workers to end; whether they all did."""
        deadline = time.monotonic() + seconds
        others = [thread for thread in self._threads if thread is not threading.current_thread()]
        for thread in others:
            thread.join(max(0.0, deadline - time.monotonic()))
        return not any(thread.is_alive() for thread in others)

    def shutdown(self, wait=True, cancel_futures=False):
        _JOINED_AT_EXIT.discard(self)
        with self._lock:
            drained = self._close(cancel_futures)
        for future in drained:   # Outside the lock: a cancel runs callbacks, which may submit or shut down here.
            future.cancel()
        if wait:
            for thread in self._threads:
                if thread is not threading.current_thread():
                    thread.join()

    def _close(self, cancel_futures):
        """Closed, its queued jobs drained (``cancel_futures``: their futures, returned for cancelling) and one end
        marker queued per worker."""
        self._closed, drained = True, []
        if cancel_futures:
            while True:
                try:
                    job = self._jobs.get_nowait()
                except queue.Empty:
                    break
                if isinstance(job, tuple) and job and _FUTURE_TYPE is not None and type(job[0]) is _FUTURE_TYPE:
                    drained.append(job[0])
        # One end marker per worker on every call: a drain above may have taken an earlier call's, and a marker more
        # than a worker needs is never read.
        for _ in self._threads:
            self._jobs.put(None)
        return drained

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.shutdown(wait=True)
        return False
