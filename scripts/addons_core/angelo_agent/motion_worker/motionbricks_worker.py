# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's MotionBricks worker (doc/angelo/ai_motion.rst, "In-between").

Runs in Angelo's private motion runtime (its own Python with ONNX Runtime and NumPy), never in Blender's Python,
started by ``motion_engine`` as ``python -I -s motionbricks_worker.py`` with ``ANGELO_MOTIONBRICKS_ONNX`` (the
installed model file) and ``ANGELO_MOTIONBRICKS_DEVICE`` (``cpu``; ``cuda`` where a CUDA build is installed).
The pose encoding and decoding (``motionbricks_pose``, beside it) are a NumPy port of NVIDIA's Apache-2.0 SOMA engine
at the pinned revision, whose runtime needs TensorRT; the network itself is NVIDIA's ONNX file, unchanged.

Protocol: one JSON object per line each way, like ``kimodo_worker`` (``load``, ``skeleton``, ``generate``, ``quit``;
a failure answers ``{"ok": false, "error": code, "detail": text}`` and the worker keeps serving).

* ``generate``: ``{"id", "context": {"positions": [4][30][3], "rotations": [4][30][3][3]}, "target": {... [K] ...}
  (K = 1 to 4), "frames": G, "seed": int, "out": path}``. Poses are world transforms of the SOMA joints: positions,
  and rotations from rest (identity at ``SOMA_REST``'s T-pose), in the model frame (Y up, meters, 30 fps). ``frames`` is the number of
  model frames from the last context pose to the first target pose (``MIN_GAP`` to ``MAX_GAP``); the token count is
  the one whose length is nearest, and the clip's fps is set so its first and last frames fall exactly on the two
  poses. Writes an Angelo motion clip at ``out`` and answers ``{"clip", "frames", "fps", "tokens", "drift",
  "timing"}``; ``drift`` is the largest distance between the model's own predicted joint positions and the ones
  rebuilt from its rotations on the SOMA skeleton (meters; a convention check: a few centimeters, at the hands,
  where the network's position output and its rotations disagree by its arm proportions; the motion is rebuilt
  from the rotations, as NVIDIA's engine does).
"""
import json
import os
import sys
import time
import traceback

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # Its sibling (``-I`` puts no folder on the path).
from motionbricks_pose import (CONTACTS, FPS, J, JOINTS, MAX_GAP, MIN_GAP, PARENTS, POSES_PER_TOKEN,  # noqa: E402
                               SOMA_REST, correct_endpoints, decode, foot_slide, forward_kinematics, lock_feet,
                               prediction_inputs)


_protocol = None   # The answer channel: the process's own stdout, kept for answers alone (_own_stdout).


def _own_stdout():
    """Answers go to the original stdout; anything a library prints goes to stderr (the engine's log), so a stray
    print can never corrupt or split an answer line (break-it NIT 2)."""
    global _protocol
    _protocol = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr


def _send(message):
    out = _protocol if _protocol is not None else sys.stdout
    out.write(json.dumps(message) + "\n")
    out.flush()


class Worker:
    def __init__(self):
        self.session = None
        self.device = "cpu"

    def load(self, request):
        import onnxruntime as ort
        start = time.perf_counter()
        path = os.environ["ANGELO_MOTIONBRICKS_ONNX"]
        wanted = os.environ.get("ANGELO_MOTIONBRICKS_DEVICE", "cpu")
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if wanted == "cuda" else ["CPUExecutionProvider"]
        options = ort.SessionOptions()
        options.log_severity_level = 3
        self.session = ort.InferenceSession(path, options, providers=providers)
        used = self.session.get_providers()[0]
        self.device = "cuda" if used == "CUDAExecutionProvider" else "cpu"
        return {"ok": True, "op": "load", "seconds": round(time.perf_counter() - start, 3), "device": self.device,
                "provider": used}

    def skeleton(self, request):
        return {"ok": True, "op": "skeleton", "joints": list(JOINTS), "parents": list(PARENTS),
                "rest": SOMA_REST.round(6).tolist(), "fps": FPS, "hands": ["LeftHand", "RightHand"],
                "feet": ["LeftFoot", "RightFoot"]}

    def generate(self, request):
        if self.session is None:
            self.load({})
        gap = request.get("frames")
        if type(gap) is not int or not MIN_GAP <= gap <= MAX_GAP:
            return {"ok": False, "op": "generate", "error": "bad_gap", "detail": "frames is %d to %d" % (MIN_GAP,
                                                                                                         MAX_GAP)}
        context = {k: np.asarray(request["context"][k], dtype=float) for k in ("positions", "rotations")}
        target = {k: np.asarray(request["target"][k], dtype=float) for k in ("positions", "rotations")}
        if context["positions"].shape != (POSES_PER_TOKEN, J, 3) or context["rotations"].shape != (POSES_PER_TOKEN, J,
                                                                                                   3, 3):
            return {"ok": False, "op": "generate", "error": "bad_request", "detail": "four context poses of 30 joints"}
        if not 1 <= len(target["positions"]) <= POSES_PER_TOKEN or target["positions"].shape[1:] != (J, 3):
            return {"ok": False, "op": "generate", "error": "bad_request", "detail": "one to four target poses"}
        start = time.perf_counter()
        inputs, placement, tokens, count = prediction_inputs(context, target, gap, request.get("seed", 0))
        names = [o.name for o in self.session.get_outputs()]
        outputs = dict(zip(names, self.session.run(None, inputs)))
        inferred = time.perf_counter()
        chosen = int(outputs["pred_num_tokens"][0])
        if chosen != tokens:
            return {"ok": False, "op": "generate", "error": "bad_duration", "detail": "unexpected token count"}
        root, rotations, contacts, drift = decode(outputs["pred_global_motions"], chosen, placement)
        root, rotations = correct_endpoints(root, rotations,
                                            (context["positions"][-1, 0], context["rotations"][-1]),
                                            (target["positions"][0, 0], target["rotations"][0]))
        raw_slide = foot_slide(forward_kinematics(root, rotations), contacts > 0.5)
        rotations = lock_feet(root, rotations, contacts > 0.5)
        positions = forward_kinematics(root, rotations)
        fps = FPS * (len(root) - 1) / gap    # The clip's ends exactly on the two poses.
        out = request["out"]
        header = {"format": "angelo-motion-clip", "version": 1, "joints": list(JOINTS), "parents": list(PARENTS),
                  "fps": fps, "up": "Y", "forward": "+Z", "units_per_meter": 1, "contacts": list(CONTACTS),
                  "source": "MotionBricks SOMA-RP-v1 (%s); in-between, %d tokens" % (self.device, chosen)}
        os.makedirs(os.path.dirname(out), exist_ok=True)
        np.savez_compressed(out + ".npz", positions=positions.astype(np.float32), rotations=rotations.astype(np.float32),
                 contacts=contacts > 0.5)
        with open(out + ".json", "w", encoding="utf-8") as handle:
            json.dump(header, handle)
        finished = time.perf_counter()
        return {"ok": True, "op": "generate", "id": request.get("id"), "clip": out, "frames": int(len(root)),
                "fps": round(fps, 4), "tokens": chosen, "target_poses": count, "drift": round(drift, 4),
                "model_foot_slide": round(foot_slide(positions, contacts > 0.5), 4),
                "model_foot_slide_before_lock": round(raw_slide, 4),
                "timing": {"infer_s": round(inferred - start, 4), "total_s": round(finished - start, 4)}}


def main():
    _own_stdout()
    worker = Worker()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
            op = request.get("op") if isinstance(request, dict) else None
        except ValueError:
            _send({"ok": False, "op": None, "error": "bad_request", "detail": "not JSON"})
            continue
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
        except Exception as error:   # One failed request must not end the worker; the engine sees the code.
            traceback.print_exc(file=sys.stderr)
            _send({"ok": False, "op": op, "id": request.get("id"), "error": "failed", "detail": str(error)[:300]})


if __name__ == "__main__":
    main()
