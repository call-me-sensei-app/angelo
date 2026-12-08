# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A stand-in for Angelo's Kimodo worker in test_blender_motion_job: the same protocol (motion_worker/kimodo_worker.py),
no model. A ``generate`` writes a synthetic walk (motion_clip_fixtures) in Kimodo's frame and units that honours a
``root2d`` waypoint the way a model is asked to: it walks straight to each waypoint by its frame and stands there,
so the suite can prove the whole chain (admission, placement, worker, import, retarget, checks) lands where asked.
Run with -I: its import folders come from ANGELO_TEST_PATHS."""

import json
import math
import os
import sys

sys.path[:0] = [p for p in os.environ.get("ANGELO_TEST_PATHS", "").split(os.pathsep) if p]
import numpy as np  # noqa: E402

from motion_clip_fixtures import skeleton, walk_clip  # noqa: E402


def _hips_height():
    """The fixture skeleton's hips above its lowest joint at rest (what the real worker reads from its model)."""
    names, parents, offsets, up, _ = skeleton()
    rest = np.zeros_like(offsets)
    for j, parent in enumerate(parents):
        rest[j] = offsets[j] if parent < 0 else rest[parent] + offsets[j]
    heights = rest @ up
    return float(heights[0] - heights.min())


HIPS = _hips_height()


def generate(request):
    if "frames" in request and "segments" not in request:
        from motion_clip_fixtures import real_walk
        header, arrays = real_walk()
        total = len(arrays["positions"])
        count = max(2, min(int(request["frames"]), total))
        start = min(11, total - count)
        sub = {k: v[start:start + count].copy() for k, v in arrays.items()}
        header = dict(header, frames=count, format="angelo-motion-clip", version=1, source="stand-in")
        out = request["out"]
        np.savez(out + ".npz", **sub)
        with open(out + ".json", "w", encoding="utf-8") as handle:
            json.dump(header, handle)
        return {"ok": True, "op": "generate", "id": request["id"], "clip": out, "frames": count,
                "timing": {"total_s": 0.01}}
    frames = sum(max(2, int(round(s["seconds"] * 30))) for s in request["segments"])
    speed, yaw0 = np.zeros(frames), 0.0
    for constraint in request.get("constraints") or []:
        if constraint["type"] != "root2d":
            continue
        frame, (x, z) = constraint["frame_indices"][0], constraint["smooth_root_2d"][0]
        if request.get("units") == "hips":   # As the worker does: hip heights to this skeleton's meters.
            x, z = x * HIPS, z * HIPS
        distance = math.hypot(x, z)
        yaw0 = math.atan2(x, z)                            # Left of +Z toward +X, as walk_clip turns.
        speed[:frame] = distance / max(frame / 30.0, 1e-6)   # There by its frame, then standing.
        break
    else:
        speed[:] = 1.2
    for i in range(3):
        print(json.dumps({"op": "progress", "id": request["id"], "done": i + 1, "total": 3}), flush=True)
    header, arrays = walk_clip(up="Y", forward="+Z", frames=frames, speed=speed, yaw0=yaw0)
    header.update(format="angelo-motion-clip", version=1, source="stand-in")
    out = request["out"]
    np.savez(out + ".npz", **arrays)
    with open(out + ".json", "w", encoding="utf-8") as handle:
        json.dump(header, handle)
    return {"ok": True, "op": "generate", "id": request["id"], "clip": out, "frames": frames,
            "timing": {"total_s": 0.01}}


for line in sys.stdin:
    request = json.loads(line)
    if request["op"] == "quit":
        break
    reply = generate(request) if request["op"] == "generate" else {"ok": True, "op": request["op"],
                                                                   "id": request.get("id")}
    print(json.dumps(reply), flush=True)
