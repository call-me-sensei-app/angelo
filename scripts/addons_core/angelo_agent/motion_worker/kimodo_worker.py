# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's Kimodo worker (doc/angelo/ai_motion.rst, "The motion worker").

Runs in Angelo's private motion runtime (its own Python with PyTorch and NVIDIA's Apache-2.0 ``kimodo`` package),
never in Blender's Python, started by ``motion_engine`` as ``python -I -s kimodo_worker.py`` with the environment it
sets: ``HF_HUB_CACHE`` (the installed models, laid out as a Hugging Face cache), ``HF_HUB_OFFLINE=1`` and
``LOCAL_CACHE=true`` (no network, ever), ``TEXT_ENCODER_MODE=local`` and ``TEXT_ENCODER_DEVICE`` (``cuda`` or
``cpu``, from the capability check).

Protocol: one JSON object per line on stdin, one per line on stdout (stderr is a log the engine keeps the tail of).

* ``{"op": "load"}`` loads the model and its text encoder once: ``{"ok": true, "op": "load", "seconds": s,
  "device": "cuda:0", "gpu": name, "encoder_device": ...}``.
* ``{"op": "generate", "id": str, "segments": [{"text": str, "seconds": float}, ...], "constraints": [...],
  "seed": int, "steps": int, "cfg": [text, constraint], "postprocess": bool, "out": path, "units": "hips"}``
  generates one motion (``units: "hips"``: the root2d places are in hip heights, turned into this skeleton's
  meters here)
  (several segments are one motion with smooth transitions), writes it as an Angelo motion clip at ``out``
  (``out.json`` + ``out.npz``, ``motion_clip``'s format) and answers ``{"ok": true, "op": "generate", "id": ...,
  "clip": out, "frames": T, "timing": {"encode_s", "denoise_s", "write_s", "total_s"}}``. ``constraints`` are
  Kimodo's own constraint dicts (``root2d``, ``fullbody``, ``end-effector`` types) in Kimodo's frame (Y up, the
  character starting at the origin facing +Z, meters, frames at the model's 30 fps): ``motion_constraints`` makes
  them from the scene.
* While it runs: ``{"op": "progress", "id": ..., "done": i, "total": n}`` per denoising step.
* ``{"op": "skeleton"}`` answers the output skeleton at rest (joint names, parents, rest positions in Kimodo's frame,
  the hand and foot joints), for keyframes and targets made from the person's own pose (``motion_poses``).
* ``{"op": "quit"}`` ends it. Any failure answers ``{"ok": false, "op": ..., "error": code, "detail": text}`` and the
  worker keeps serving; a request it can't parse is ``bad_request``.

The worker reads only the paths it is given and writes only ``out``'s two files.
"""

import json
import os
import sys
import time
import traceback

MAX_SECONDS = 10.0          # Kimodo's longest generation (300 frames at 30 fps); longer motion is chained.
MAX_SEGMENTS = 8
MAX_STEPS = 200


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


def _skip_empty_constraint_sets():
    """Kimodo (e1c219c9) crops each constraint set to each prompt segment of a multi-prompt motion; a segment that
    holds none of a set's frames (a waypoint at the end of the first step, then a second step) gets an empty set,
    and building its conditions fails ("cannot reshape tensor of 0 elements"). An empty set constrains nothing, so
    it is left out before the conditions are built. To report upstream."""
    from kimodo.motion_rep.reps import base
    original = base.MotionRepBase.create_conditions_from_constraints
    if getattr(original, "_angelo_skips_empty", False):
        return

    def create_conditions_from_constraints(self, constraints_lst, length, to_normalize, device):
        kept = [c for c in constraints_lst if getattr(c, "frame_indices", None) is None or len(c.frame_indices)]
        return original(self, kept, length, to_normalize, device)
    create_conditions_from_constraints._angelo_skips_empty = True
    base.MotionRepBase.create_conditions_from_constraints = create_conditions_from_constraints


def pin_root(positions, root, constraints):
    """Put the root exactly on the asked places (Kimodo's root2d constraints, its (x, z) in meters at their frames):
    the diffusion only guides the root toward them (6-28 cm off a 4 m walk on a T4, 3 seeds). A horizontal offset,
    the error at each constrained frame, ramps in linearly from 0 at the first frame (or the previous place's) and
    is held after the last; every joint moves with it, so the body is never deformed. Kimodo's own correction does
    this inside a C++ extension Angelo doesn't ship; retargeting then plants the feet. Returns the positions."""
    import numpy as np
    known = {}
    for c in constraints:
        if c.get("type") != "root2d":
            continue
        for frame, (x, z) in zip(c["frame_indices"], c["smooth_root_2d"]):
            if 0 <= int(frame) < len(positions):
                known[int(frame)] = np.array([x, z], dtype=float) - positions[int(frame), root, [0, 2]]
    if not known:
        return positions
    frames = sorted(known)
    xs = [0] + frames if frames[0] > 0 else frames
    ys = ([np.zeros(2)] if frames[0] > 0 else []) + [known[f] for f in frames]
    t = np.arange(len(positions))
    offset = np.stack([np.interp(t, xs, [y[0] for y in ys]), np.interp(t, xs, [y[1] for y in ys])], axis=1)
    out = positions.copy()
    out[:, :, 0] += offset[:, None, 0]
    out[:, :, 2] += offset[:, None, 1]
    return out


class Worker:
    def __init__(self):
        self.model = None

    def load(self, request):
        import torch
        from kimodo import load_model
        start = time.perf_counter()
        device = "cuda:0" if torch.cuda.is_available() else None
        if device is None:
            return {"ok": False, "op": "load", "error": "no_cuda", "detail": "PyTorch sees no CUDA device"}
        _skip_empty_constraint_sets()
        self.model = load_model(os.environ.get("ANGELO_KIMODO_MODEL", "Kimodo-SOMA-RP-v1.2"), device=device)
        self.torch = torch
        self._time_encoder()
        return {"ok": True, "op": "load", "seconds": round(time.perf_counter() - start, 3), "device": device,
                "gpu": torch.cuda.get_device_name(0), "fps": float(self.model.fps),
                "encoder_device": os.environ.get("TEXT_ENCODER_DEVICE", "auto")}

    def _time_encoder(self):
        """Count the text encoder's seconds per generation (``timing.encode_s``): its forward is wrapped, nothing
        else changes."""
        self.encode_s = None
        encoder = getattr(self.model, "text_encoder", None)
        if encoder is None:
            return
        worker = self

        def timed(call):
            def run(*args, **kwargs):
                start = time.perf_counter()
                try:
                    return call(*args, **kwargs)
                finally:
                    worker.encode_s += time.perf_counter() - start
            return run

        if callable(getattr(encoder, "forward", None)):   # A torch module: its __call__ runs forward.
            encoder.forward = timed(encoder.forward)
        else:   # A plain callable object: a stand-in that times each call and passes everything else through.
            class Timed:
                def __call__(self, *args, **kwargs):
                    return timed(encoder)(*args, **kwargs)

                def __getattr__(self, name):
                    return getattr(encoder, name)
            self.model.text_encoder = Timed()
        self.encode_s = 0.0

    def output_skeleton(self):
        """The skeleton the output is on: Kimodo's Python API expands SOMA's 30 predicted joints to its 77-joint
        presentation skeleton (fingers relaxed) when the model has one."""
        skeleton = self.model.skeleton
        return getattr(skeleton, "somaskel77", None) or skeleton

    def hips_height(self):
        """The output skeleton's hips above its lowest joint at rest, meters: what Angelo's import measures on the
        clip (motion_clip.Clip.rest_positions), so places in hip heights land where retargeting puts the motion
        (the 30-joint skeleton's 0.9887 m put a 4 m waypoint 8 cm short against the clip's 1.0052 m)."""
        joints = self.output_skeleton().neutral_joints
        return float(joints[0, 1] - joints[:, 1].min())

    def skeleton(self, request):
        """The output skeleton at rest, for poses the person sets on their own character (motion_poses): joint
        names, parent indices and rest positions in Kimodo's frame (Y up, facing +Z, meters, root at the origin)."""
        if self.model is None:
            loaded = self.load({})
            if not loaded["ok"]:
                return dict(loaded, op="skeleton")
        skeleton = self.output_skeleton()
        pairs = list(skeleton.bone_order_names_with_parents)
        names = [n for n, _ in pairs]
        return {"ok": True, "op": "skeleton", "joints": names,
                "parents": [-1 if p is None else names.index(p) for _, p in pairs],
                "rest": [[round(float(v), 6) for v in row] for row in skeleton.neutral_joints.tolist()],
                "hands": [list(skeleton.left_hand_joint_names), list(skeleton.right_hand_joint_names)],
                "feet": [list(skeleton.left_foot_joint_names), list(skeleton.right_foot_joint_names)],
                "fps": float(self.model.fps)}

    def _check(self, request):
        segments = request.get("segments")
        if not isinstance(segments, list) or not 1 <= len(segments) <= MAX_SEGMENTS:
            raise ValueError("segments: 1 to %d" % MAX_SEGMENTS)
        for s in segments:
            if not isinstance(s, dict) or not isinstance(s.get("text"), str) or not s["text"].strip() \
                    or len(s["text"]) > 400:
                raise ValueError("each segment needs text (1-400 characters)")
            if not isinstance(s.get("seconds"), (int, float)) or not 0.5 <= s["seconds"] <= MAX_SECONDS:
                raise ValueError("each segment lasts 0.5-%g seconds" % MAX_SECONDS)
        steps = request.get("steps", 100)
        if not isinstance(steps, int) or not 10 <= steps <= MAX_STEPS:
            raise ValueError("steps: 10-%d" % MAX_STEPS)
        out = request.get("out")
        if not isinstance(out, str) or not os.path.isabs(out):
            raise ValueError("out: an absolute path")
        return segments, steps, out

    def generate(self, request):
        if self.model is None:
            loaded = self.load({})
            if not loaded["ok"]:
                return dict(loaded, op="generate", id=request.get("id"))
        try:
            segments, steps, out = self._check(request)
        except ValueError as error:
            return {"ok": False, "op": "generate", "id": request.get("id"), "error": "bad_request",
                    "detail": str(error)}
        import numpy as np
        from kimodo.constraints import load_constraints_lst
        torch, model = self.torch, self.model
        seed = int(request.get("seed", 0)) & 0x7FFFFFFF
        if len(segments) == 1 and segments[0].get("seed") is not None:
            seed = int(segments[0]["seed"]) & 0x7FFFFFFF
        torch.manual_seed(seed)
        np.random.seed(seed)
        fps = float(model.fps)
        texts = [s["text"].strip() for s in segments]
        frames = [max(2, int(round(s["seconds"] * fps))) for s in segments]
        raw = request.get("constraints") or []
        if request.get("units") == "hips":   # Places in hip heights (motion_constraints, "Units"): to meters here.
            hips = self.hips_height()
            raw = [dict(c, smooth_root_2d=[[v * hips for v in p] for p in c["smooth_root_2d"]])
                   if c.get("type") == "root2d" else c for c in raw]
        constraints = load_constraints_lst(raw, model.skeleton) if raw else []
        total = steps * len(texts)
        done = [0]

        def progress(iterable, *args, **kwargs):
            for item in iterable:
                yield item
                done[0] += 1
                _send({"op": "progress", "id": request.get("id"), "done": min(done[0], total), "total": total})

        cfg = request.get("cfg") or [2.0, 2.0]
        if self.encode_s is not None:
            self.encode_s = 0.0
        start = time.perf_counter()
        with torch.inference_mode():
            output = model(texts, frames, num_denoising_steps=steps, multi_prompt=True, num_samples=1,
                           constraint_lst=constraints,
                           cfg_weight=[float(cfg[0]), float(cfg[1])], post_processing=bool(request.get("postprocess",
                                                                                                         False)),
                           return_numpy=True, progress_bar=progress)
        torch.cuda.synchronize()
        generated = time.perf_counter()
        positions, rotations = np.asarray(output["posed_joints"]), np.asarray(output["global_rot_mats"])
        contacts = np.asarray(output.get("foot_contacts")) if "foot_contacts" in output else None
        if positions.ndim == 4:   # A batch of one.
            positions, rotations = positions[0], rotations[0]
            contacts = contacts[0] if contacts is not None else None
        # The skeleton the output is on: Kimodo's Python API expands SOMA's 30 predicted joints to its 77-joint
        # presentation skeleton (fingers relaxed), so the header names whichever skeleton has as many joints.
        skeleton = next((k for k in (self.output_skeleton(), model.skeleton)
                         if len(k.bone_order_names_with_parents) == positions.shape[1]), None)
        if skeleton is None:
            return {"ok": False, "op": "generate", "id": request.get("id"), "error": "unknown_skeleton",
                    "detail": "%d joints in the output" % positions.shape[1]}
        pairs = list(skeleton.bone_order_names_with_parents)
        names = [n for n, _ in pairs]
        parents = [-1 if p is None else names.index(p) for _, p in pairs]
        positions = pin_root(positions, parents.index(-1), raw)
        contact_names = list(skeleton.left_foot_joint_names) + list(skeleton.right_foot_joint_names)
        header = {"format": "angelo-motion-clip", "version": 1, "joints": names, "parents": parents, "fps": fps,
                  "up": "Y", "forward": "+Z", "units_per_meter": 1,
                  "source": "Kimodo %s; %s" % (os.environ.get("ANGELO_KIMODO_MODEL", "Kimodo-SOMA-RP-v1.2"),
                                               " | ".join(texts))[:200]}
        arrays = {"positions": positions.astype(np.float32), "rotations": rotations.astype(np.float32)}
        if contacts is not None and contacts.shape[-1] == len(contact_names):
            header["contacts"] = contact_names
            arrays["contacts"] = contacts.astype(bool)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        np.savez_compressed(out + ".npz", **arrays)
        with open(out + ".json", "w", encoding="utf-8") as handle:
            json.dump(header, handle)
        finished = time.perf_counter()
        return {"ok": True, "op": "generate", "id": request.get("id"), "clip": out, "frames": int(positions.shape[0]),
                "timing": {"generate_s": round(generated - start, 3), "write_s": round(finished - generated, 3),
                           "encode_s": None if self.encode_s is None else round(self.encode_s, 3),
                           "total_s": round(finished - start, 3)},
                "vram_peak_gb": round(torch.cuda.max_memory_allocated() / 2 ** 30, 2)}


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
            reply.setdefault("id", request.get("id"))   # Every answer names its request.
            _send(reply)
        except Exception as error:   # One failed request must not end the worker; the engine sees the code.
            traceback.print_exc(file=sys.stderr)
            code = "out_of_memory" if "out of memory" in str(error).lower() else "failed"
            _send({"ok": False, "op": op, "id": request.get("id"), "error": code, "detail": str(error)[:300]})


if __name__ == "__main__":
    main()
