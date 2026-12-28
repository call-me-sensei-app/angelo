# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The motion worker process, from Angelo's side (doc/angelo/ai_motion.rst, "The motion worker").

One worker per engine at a time, started on first use and kept while Angelo runs (loading Kimodo's text encoder is
the slow part, so a second generation reuses it), ended on quit or when the person removes the models. It is a
separate process in Angelo's private runtime, so PyTorch and CUDA never load into Blender, a crash in them never
takes Angelo down, and Cancel can always end it (the process is killed; the next request starts a new one).

``Engine.request`` sends one JSON request and returns a ``Pending``; a reader thread puts each reply line on it, and
the caller (a Background Job's step, on the main thread) polls ``Pending.poll`` for progress and the answer. No bpy.
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from . import essential_environment

WORKERS = {
    "kimodo": "kimodo_worker.py",
    "kimodo_ggml": "kimodo_ggml_worker.py",
    "motionbricks": "motionbricks_worker.py",
    "video_capture": "video_capture_worker.py",
}   # Engine (= its pack) -> script.
STDERR_TAIL = 60   # Lines of the worker's log kept for a failure report (never shown raw to the agent).


class EngineError(Exception):
    def __init__(self, code, detail=""):
        super().__init__("%s: %s" % (code, detail) if detail else code)
        self.code, self.detail = code, detail


class Pending:
    """One request's replies: progress messages, then the answer."""

    def __init__(self, request_id):
        self.id, self.replies, self.answer, self.progress = request_id, queue.Queue(), None, (0, 0)

    def poll(self):
        """Drain what arrived; returns the answer dict once it has come, else None."""
        while self.answer is None:
            try:
                message = self.replies.get_nowait()
            except queue.Empty:
                break
            if message.get("op") == "progress":
                self.progress = (int(message.get("done", 0)), int(message.get("total", 0)))
            else:
                self.answer = message
        return self.answer


WORKER_DIR = Path(__file__).resolve().parent / "motion_worker"   # The workers, and the pose math Blender shares.


def worker_script(engine):
    return WORKER_DIR / WORKERS[engine]


# What a child of the private runtime (pip, the worker) keeps of Angelo's environment: the variables every child keeps
# (essential_environment: on Windows SYSTEMROOT, without which Python's sockets and OpenSSL fail with "[SSL] unknown
# error", the temp and profile folders, program lookup; elsewhere the home and temp folders and the locale), then the
# temp folders Python honours on every system (TEMP and TMP besides TMPDIR, so pip never falls back to a smaller /tmp),
# the language, the person's proxy (either spelling) and GPU choice and a CA bundle they set for pip (not the
# launcher's SSL_CERT_FILE); never Blender's or Angelo's Python settings. Windows names match in any case and are kept
# upper-case.
CHILD_ENV = ("TEMP", "TMP", "LC_ALL", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy",
             "all_proxy", "no_proxy", "CUDA_VISIBLE_DEVICES", "CUDA_DEVICE_ORDER", "PIP_CERT", "REQUESTS_CA_BUNDLE",
             "KIMODO_TEXT_LAYER_CHUNK", "GGML_BACKEND", "ANGELO_KIMODO_GGML_DIR")


def child_environment(environ=None, platform=None):
    """The kept variables of ``environ`` (default ``os.environ``): the essentials and ``CHILD_ENV``."""
    return essential_environment.environment(CHILD_ENV, environ, platform)


class _Generation:
    """One worker process and what belongs to it: the requests sent to it and its log. A process's reader settles only
    its own requests when it ends, so a retired worker's end never fails a request a replacement took (2.2.0 audit
    #294 P2: one shared map let the old reader's EOF answer the new worker's request "worker_exited")."""
    __slots__ = ("process", "pending", "log")

    def __init__(self, process):
        self.process, self.pending, self.log = process, {}, deque(maxlen=STDERR_TAIL)


class Engine:
    def __init__(self, engine, python, environment, popen=subprocess.Popen):
        self.engine, self.python, self.environment, self._popen = engine, str(python), dict(environment), popen
        self.process, self.generation = None, None
        self._lock, self._next = threading.Lock(), 0

    @property
    def pending(self):
        """The current worker's waiting requests."""
        return self.generation.pending if self.generation is not None else {}

    @property
    def log(self):
        """The current worker's last log lines."""
        return self.generation.log if self.generation is not None else deque(maxlen=STDERR_TAIL)

    def _start(self):
        env = child_environment()
        for proxy_key in list(env):
            if proxy_key.upper() in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
                env.pop(proxy_key, None)
        env.update(self.environment)
        env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", HF_HUB_OFFLINE="1",
                   TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", LOCAL_CACHE="true")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        process = self._popen([self.python, "-I", "-s", str(worker_script(self.engine))], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                              bufsize=1, env=env, creationflags=flags)
        generation = _Generation(process)
        with self._lock:
            self.process, self.generation = process, generation
        threading.Thread(target=self._read, args=(generation,), daemon=True, name="angelo-motion-out").start()
        threading.Thread(target=self._drain_log, args=(generation,), daemon=True, name="angelo-motion-err").start()

    def _read(self, generation):
        process = generation.process
        for line in process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            with self._lock:
                target = generation.pending.get(message.get("id"))
                if target is not None and message.get("op") != "progress":
                    del generation.pending[message["id"]]
            if target is not None:
                target.replies.put(message)
        try:   # Reaped first, so the exit code is known (polled before, it read None).
            code = process.wait(timeout=5)
        except Exception:   # noqa: BLE001 - still running: say so.
            code = process.poll()
        with self._lock:   # This worker ended: its own waiting requests fail, with its last log lines.
            for pending in generation.pending.values():
                pending.replies.put({"ok": False, "op": "exit", "error": "worker_exited",
                                     "detail": "exit %s" % code, "log": list(generation.log)[-STDERR_TAIL:]})
            generation.pending.clear()

    def _drain_log(self, generation):
        for line in generation.process.stderr:
            generation.log.append(line.rstrip()[:400])

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def request(self, op, **fields):
        if not self.alive():
            self._start()
        with self._lock:
            self._next += 1
            request_id = "%s-%d-%d" % (op, os.getpid(), self._next)
            pending = Pending(request_id)
            generation = self.generation   # The worker it is sent to settles it, and only that one.
            generation.pending[request_id] = pending
        try:
            generation.process.stdin.write(json.dumps(dict(fields, op=op, id=request_id)) + "\n")
            generation.process.stdin.flush()
        except (OSError, ValueError) as error:
            raise EngineError("worker_unreachable", str(error)) from None
        return pending

    def stop(self, timeout=3.0):
        """End the worker: ask, then kill (Cancel, quit, models removed)."""
        with self._lock:
            process, self.process = self.process, None
        if process is None:
            return
        try:
            if process.poll() is None:
                process.stdin.write('{"op": "quit"}\n')
                process.stdin.flush()
                process.wait(timeout=timeout)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        if process.poll() is None:
            process.kill()
            process.wait(timeout=timeout)

    def wait(self, pending, timeout, sleep=time.sleep, clock=time.monotonic):
        """Block for ``pending``'s answer (tests and the headless runner; the GUI polls instead)."""
        deadline = clock() + timeout
        while pending.poll() is None:
            if clock() > deadline:
                raise EngineError("timeout")
            sleep(0.05)
        return pending.answer
