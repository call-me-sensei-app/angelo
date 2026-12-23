# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's native GGML (kimodo.cpp) motion worker.

Speaks the same JSON-lines protocol as ``kimodo_worker.py`` (``load``, ``skeleton``, ``generate``, ``quit``
with streaming ``progress``), wrapping a vouched ``kimodo.cpp`` binary (``kmd-generate`` or compatible CLI)
in its own process group so Cancel reaps the generator cleanly with zero orphaned processes.
"""

import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback

try:
    from .kimodo_ggml_math import (
        MODEL_FPS, SOMA30_JOINTS, SOMA30_LEFT_FOOT, SOMA30_LEFT_HAND, SOMA30_PARENTS,
        SOMA30_REST, SOMA30_RIGHT_FOOT, SOMA30_RIGHT_HAND,
        apply_pose_endpoints, detect_foot_contacts, parse_f32_streams,
        parse_glb_skeleton_animation, pin_root, stitch_segments,
    )
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from kimodo_ggml_math import (  # noqa: F401
        MODEL_FPS, SOMA30_JOINTS, SOMA30_LEFT_FOOT, SOMA30_LEFT_HAND, SOMA30_PARENTS,
        SOMA30_REST, SOMA30_RIGHT_FOOT, SOMA30_RIGHT_HAND,
        apply_pose_endpoints, detect_foot_contacts, parse_f32_streams,
        parse_glb_skeleton_animation, pin_root, stitch_segments,
    )

MAX_SECONDS = 10.0
MAX_SEGMENTS = 8
MAX_STEPS = 200
_PROXY_KEYS = frozenset({"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"})
_GPU_RETRY_HINTS = ("metal", "vulkan", "vk_", "gpu", "memory", "oom", "device", "alloc", "ggml_backend")
_protocol = None
_send_lock = threading.Lock()


def _own_stdout():
    global _protocol
    _protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr


def _send(message):
    out = _protocol if _protocol is not None else sys.stdout
    with _send_lock:
        out.write(json.dumps(message) + "\n")
        out.flush()


def _kill_proc_tree(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass


def _load_clip_output(path, seg_dir, target_frames):
    import numpy as np
    p = Path(path)
    if p.suffix.lower() == ".npz" and p.is_file():
        data = np.load(p, allow_pickle=False)
        return np.asarray(data["positions"], dtype=np.float64), np.asarray(data["rotations"], dtype=np.float64)
    if p.suffix.lower() == ".json" and p.is_file():
        payload = json.loads(p.read_text(encoding="utf-8"))
        return np.asarray(payload["positions"], dtype=np.float64), np.asarray(payload["rotations"], dtype=np.float64)
    if p.is_file():
        return parse_glb_skeleton_animation(p, target_frames=target_frames)
    rp = Path(seg_dir) / "root_positions.f32"
    lr = Path(seg_dir) / "local_rotations_xyzw.f32"
    if rp.is_file() and lr.is_file():
        return parse_f32_streams(rp, lr, target_frames=target_frames)
    raise FileNotFoundError("kimodo.cpp produced no output clip in %s" % seg_dir)


def _slice_constraints(constraints, seg_start, seg_frames):
    """Remap global constraints into segment-local frame indices ``[0, seg_frames)``."""
    seg_end = seg_start + seg_frames
    sliced = []
    for c in constraints or ():
        indices = c.get("frame_indices") or ()
        keep = [i for i, f in enumerate(indices) if seg_start <= int(f) < seg_end]
        if not keep:
            continue
        item = dict(c)
        item["frame_indices"] = [int(indices[i]) - seg_start for i in keep]
        for key in ("smooth_root_2d", "local_joints_rot", "root_positions", "joint_positions"):
            if isinstance(c.get(key), list) and len(c[key]) == len(indices):
                item[key] = [c[key][i] for i in keep]
        sliced.append(item)
    return sliced


def _should_retry_cpu(tail):
    low = (tail or "").lower()
    return any(tok in low for tok in _GPU_RETRY_HINTS)


class Worker:
    def __init__(self):
        self.bundle = None
        self.backend = os.environ.get("GGML_BACKEND", "cpu")
        try:
            self.chunk = max(1, min(32, int(os.environ.get("KIMODO_TEXT_LAYER_CHUNK", "8") or "8")))
        except ValueError:
            self.chunk = 8
        self._cancel = threading.Event()
        self._proc_lock = threading.Lock()
        self._active_proc = None

    def cancel_active(self):
        self._cancel.set()
        with self._proc_lock:
            _kill_proc_tree(self._active_proc)

    def _inspect(self):
        raw_dir = os.environ.get("ANGELO_KIMODO_GGML_DIR", "").strip()
        if not raw_dir:
            return None, "missing_bundle_env"
        root = Path(raw_dir)
        if not root.is_dir():
            return None, "missing_bundle"
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from angelo_agent import motion_ggml
        bundle = motion_ggml.inspect_ggml_bundle(root, verify_hashes=False)
        if not bundle.ok or not bundle.binary:
            return None, "invalid_bundle: " + ", ".join(bundle.errors or ("missing_runtime_binary",))
        return bundle, ""

    def load(self, request):
        del request
        start = time.perf_counter()
        bundle, err = self._inspect()
        if bundle is None:
            return {"ok": False, "op": "load", "error": "no_ggml_bundle", "detail": err}
        self.bundle = bundle
        return {
            "ok": True,
            "op": "load",
            "seconds": round(time.perf_counter() - start, 3),
            "device": self.backend,
            "gpu": self.backend.upper(),
            "fps": MODEL_FPS,
            "encoder_device": self.backend,
            "engine": "kimodo_ggml",
        }

    def skeleton(self, request):
        del request
        return {
            "ok": True,
            "op": "skeleton",
            "joints": list(SOMA30_JOINTS),
            "parents": list(SOMA30_PARENTS),
            "rest": [list(row) for row in SOMA30_REST],
            "hands": [list(SOMA30_LEFT_HAND), list(SOMA30_RIGHT_HAND)],
            "feet": [list(SOMA30_LEFT_FOOT), list(SOMA30_RIGHT_FOOT)],
            "fps": MODEL_FPS,
        }

    def _clean_env(self, backend):
        env = {k: v for k, v in os.environ.items() if k.upper() not in _PROXY_KEYS}
        env["KIMODO_TEXT_LAYER_CHUNK"] = str(self.chunk)
        env["GGML_BACKEND"] = backend
        env["KIMODO_BACKEND"] = backend
        if backend == "cpu":
            env["TEXT_ENCODER_DEVICE"] = "cpu"
        return env

    def _build_cmd(self, text, frames, seed, backend, out_file, seg_dir, constraints_path, steps):
        bin_name = Path(self.bundle.binary).name.lower()
        if bin_name.startswith("kmd-generate"):
            cmd = [
                self.bundle.binary,
                "--text-encoder", self.bundle.text_encoder,
                "--motion-model", self.bundle.motion_model,
                "--tokenizer", self.bundle.tokenizer,
                "--prompt", text,
                "--frames", str(frames),
                "--seed", str(seed),
                "--steps", str(steps),
                "--output-dir", str(seg_dir),
                "--output", str(out_file),
            ]
        else:
            cmd = [
                self.bundle.binary,
                "--text-encoder", self.bundle.text_encoder,
                "--motion-model", self.bundle.motion_model,
                "--tokenizer", self.bundle.tokenizer,
                "--prompt", text,
                "--frames", str(frames),
                "--seed", str(seed),
                "--backend", backend,
                "--output", str(out_file),
            ]
        if constraints_path is not None and self.bundle.supports_constraints:
            cmd += ["--constraints", str(constraints_path)]
        return cmd

    def _run_cli(self, text, frames, seed, backend, out_file, seg_dir, constraints_path=None,
                 steps=100, req_id=None, seg_idx=0, seg_total=1):
        cmd = self._build_cmd(text, frames, seed, backend, out_file, seg_dir, constraints_path, steps)
        kwargs = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "env": self._clean_env(backend),
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)
        with self._proc_lock:
            self._active_proc = proc
        started = time.monotonic()
        last_beat = started
        try:
            while proc.poll() is None:
                if self._cancel.is_set():
                    _kill_proc_tree(proc)
                    return -9, "cancelled"
                if time.monotonic() - started > 600.0:
                    _kill_proc_tree(proc)
                    return -1, "generation timed out after 600s"
                if req_id is not None and time.monotonic() - last_beat >= 1.5:
                    last_beat = time.monotonic()
                    frac = min(0.95, (time.monotonic() - started) / 30.0)
                    _send({"op": "progress", "id": req_id,
                           "done": round(seg_idx + frac, 2), "total": seg_total})
                time.sleep(0.1)
            out_txt, err_txt = proc.communicate(timeout=5)
            return proc.returncode, (err_txt or out_txt or "")[-400:]
        finally:
            with self._proc_lock:
                if self._active_proc is proc:
                    self._active_proc = None

    def generate(self, request):
        import numpy as np
        self._cancel.clear()
        if self.bundle is None:
            loaded = self.load({})
            if not loaded["ok"]:
                return dict(loaded, op="generate", id=request.get("id"))
        segments = request.get("segments")
        if not isinstance(segments, list) or not 1 <= len(segments) <= MAX_SEGMENTS:
            return {"ok": False, "op": "generate", "id": request.get("id"), "error": "bad_request",
                    "detail": "segments: 1 to %d" % MAX_SEGMENTS}
        out = request.get("out")
        if not isinstance(out, str) or not os.path.isabs(out):
            return {"ok": False, "op": "generate", "id": request.get("id"), "error": "bad_request",
                    "detail": "out: an absolute path"}
        steps = max(10, min(MAX_STEPS, int(request.get("steps", 100))))
        base_seed = int(request.get("seed", 0)) & 0x7FFFFFFF
        raw_constraints = list(request.get("constraints") or [])
        if request.get("units") == "hips":
            rest = np.asarray(SOMA30_REST, dtype=np.float64)
            hips = float(rest[0, 1] - rest[:, 1].min())
            raw_constraints = [
                dict(c, smooth_root_2d=[[v * hips for v in p] for p in c["smooth_root_2d"]])
                if c.get("type") == "root2d" else c for c in raw_constraints
            ]
        start = time.perf_counter()
        segment_clips = []
        used_seeds = []
        used_backend = self.backend
        frame_cursor = 0
        with tempfile.TemporaryDirectory(prefix="angelo-ggml-") as tmp:
            for idx, seg in enumerate(segments):
                text = str(seg.get("text", "")).strip()
                secs = float(seg.get("seconds", 3.0))
                if not text or len(text) > 400 or not (0.5 <= secs <= MAX_SECONDS):
                    return {"ok": False, "op": "generate", "id": request.get("id"), "error": "bad_request",
                            "detail": "invalid segment text or duration"}
                seg_frames = max(2, int(round(secs * MODEL_FPS)))
                seg_seed = int(seg.get("seed", base_seed + idx)) & 0x7FFFFFFF
                used_seeds.append(seg_seed)
                seg_dir = Path(tmp) / ("seg_%d" % idx)
                seg_dir.mkdir(parents=True, exist_ok=True)
                seg_out = seg_dir / ("seg_%d.glb" % idx)
                c_path = None
                if raw_constraints and self.bundle.supports_constraints:
                    local_c = _slice_constraints(raw_constraints, frame_cursor, seg_frames)
                    if local_c:
                        c_path = seg_dir / "constraints.json"
                        c_path.write_text(json.dumps(local_c), encoding="utf-8")
                code, tail = self._run_cli(text, seg_frames, seg_seed, used_backend, seg_out, seg_dir,
                                           c_path, steps, request.get("id"), idx, len(segments))
                if code != 0 and used_backend != "cpu" and not self._cancel.is_set() and _should_retry_cpu(tail):
                    used_backend = "cpu"
                    code, tail = self._run_cli(text, seg_frames, seg_seed, "cpu", seg_out, seg_dir,
                                               c_path, steps, request.get("id"), idx, len(segments))
                if code != 0:
                    err_code = "cancelled" if self._cancel.is_set() else (
                        "out_of_memory" if "memory" in tail.lower() else "failed")
                    return {"ok": False, "op": "generate", "id": request.get("id"), "error": err_code, "detail": tail}
                actual = seg_out if seg_out.exists() else next(seg_dir.glob("seg_%d.*" % idx), seg_out)
                segment_clips.append(_load_clip_output(actual, seg_dir, seg_frames))
                frame_cursor += seg_frames
                _send({"op": "progress", "id": request.get("id"), "done": idx + 1, "total": len(segments)})

        positions, rotations = stitch_segments(segment_clips, parents=SOMA30_PARENTS)
        if raw_constraints and not self.bundle.supports_constraints:
            positions, rotations = apply_pose_endpoints(positions, rotations, SOMA30_PARENTS, raw_constraints)
        positions = pin_root(positions, 0, raw_constraints)
        contact_names = list(SOMA30_LEFT_FOOT) + list(SOMA30_RIGHT_FOOT)
        contact_indices = [SOMA30_JOINTS.index(n) for n in contact_names]
        contacts = detect_foot_contacts(positions, contact_indices, MODEL_FPS, SOMA30_REST)
        texts = [str(s.get("text", "")).strip() for s in segments]
        model_label = "Kimodo-GGML (%s)" % used_backend.upper()
        header = {
            "format": "angelo-motion-clip", "version": 1,
            "joints": list(SOMA30_JOINTS), "parents": list(SOMA30_PARENTS),
            "fps": MODEL_FPS, "up": "Y", "forward": "+Z", "units_per_meter": 1,
            "contacts": contact_names,
            "source": ("%s; %s" % (model_label, " | ".join(texts)))[:200],
        }
        os.makedirs(os.path.dirname(out), exist_ok=True)
        np.savez_compressed(
            out + ".npz",
            positions=positions.astype(np.float32),
            rotations=rotations.astype(np.float32),
            contacts=contacts.astype(bool),
        )
        Path(out + ".json").write_text(json.dumps(header), encoding="utf-8")
        elapsed = round(time.perf_counter() - start, 3)
        return {
            "ok": True, "op": "generate", "id": request.get("id"), "clip": out,
            "frames": int(positions.shape[0]), "backend": used_backend,
            "engine": "kimodo_ggml", "model": model_label, "segment_seeds": used_seeds,
            "timing": {"generate_s": elapsed, "write_s": 0.0, "total_s": elapsed},
        }


def main():
    _own_stdout()
    worker = Worker()
    inbox = queue.Queue()

    def _on_signal(_signum, _frame):
        worker.cancel_active()
        inbox.put(None)

    for sig in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGINT", None)):
        if sig is not None:
            try:
                signal.signal(sig, _on_signal)
            except (OSError, ValueError):
                pass

    def _reader():
        try:
            for raw in sys.stdin:
                line = raw.strip()
                if not line:
                    continue
                try:
                    req = json.loads(line)
                except ValueError:
                    _send({"ok": False, "op": None, "error": "bad_request", "detail": "not JSON"})
                    continue
                if isinstance(req, dict) and req.get("op") == "quit":
                    worker.cancel_active()
                    inbox.put(req)
                    return
                inbox.put(req)
        finally:
            worker.cancel_active()
            inbox.put(None)

    threading.Thread(target=_reader, daemon=True, name="angelo-ggml-stdin").start()
    while True:
        request = inbox.get()
        if request is None:
            return
        op = request.get("op") if isinstance(request, dict) else None
        if op == "quit":
            _send({"ok": True, "op": "quit"})
            return
        handler = {"load": worker.load, "generate": worker.generate, "skeleton": worker.skeleton}.get(op)
        if handler is None:
            _send({"ok": False, "op": op, "error": "bad_request", "detail": "unknown op"})
            continue
        try:
            reply = handler(request)
            reply.setdefault("id", request.get("id"))
            _send(reply)
        except Exception as error:
            traceback.print_exc(file=sys.stderr)
            code = "out_of_memory" if "out of memory" in str(error).lower() else "failed"
            _send({"ok": False, "op": op, "id": request.get("id"), "error": code, "detail": str(error)[:300]})


if __name__ == "__main__":
    main()
