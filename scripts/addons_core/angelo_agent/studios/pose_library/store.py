# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python Pose & Multi-Frame Clip Library Store, L/R Mirror & Cross-Rig Bone Matcher (NO_NUMPY_OK)."""

import json
import math
from pathlib import Path
import re
import time

LIBRARY_FILE = "angelo_pose_library.json"

# Canonical semantic bone aliases across Rigify, Mixamo, VRM, Unreal Mannequin & Unity Humanoid.
_CANON_SYNONYMS = {
    "hips": ("hips", "pelvis", "mixamorig:hips", "root", "bip01_pelvis"),
    "spine": ("spine", "spine_01", "mixamorig:spine"),
    "chest": ("chest", "upperchest", "spine_02", "spine_03", "mixamorig:spine2"),
    "neck": ("neck", "neck_01", "mixamorig:neck"),
    "head": ("head", "mixamorig:head"),
    "upper_arm_l": ("upper_arm.l", "leftarm", "upperarm_l", "mixamorig:leftarm", "leftupperarm"),
    "upper_arm_r": ("upper_arm.r", "rightarm", "upperarm_r", "mixamorig:rightarm", "rightupperarm"),
    "forearm_l": ("forearm.l", "leftforearm", "lowerarm_l", "mixamorig:leftforearm", "leftlowerarm"),
    "forearm_r": ("forearm.r", "rightforearm", "lowerarm_r", "mixamorig:rightforearm", "rightlowerarm"),
    "hand_l": ("hand.l", "lefthand", "hand_l", "mixamorig:lefthand"),
    "hand_r": ("hand.r", "righthand", "hand_r", "mixamorig:righthand"),
    "thigh_l": ("thigh.l", "leftupleg", "thigh_l", "mixamorig:leftupleg", "leftupperleg"),
    "thigh_r": ("thigh.r", "rightupleg", "thigh_r", "mixamorig:rightupleg", "rightupperleg"),
    "shin_l": ("shin.l", "leftleg", "calf_l", "mixamorig:leftleg", "leftlowerleg"),
    "shin_r": ("shin.r", "rightleg", "calf_r", "mixamorig:rightleg", "rightlowerleg"),
    "foot_l": ("foot.l", "leftfoot", "foot_l", "mixamorig:leftfoot"),
    "foot_r": ("foot.r", "rightfoot", "foot_r", "mixamorig:rightfoot"),
}
_SYNONYM_TO_CANON = {alias: canon for canon, aliases in _CANON_SYNONYMS.items() for alias in aliases}


def _norm_bone(name):
    return str(name or "").strip().lower().replace(" ", "")


def mirror_bone_name(name):
    """Flip left/right suffix/prefix cleanly across Rigify, Mixamo, Unreal, and Unity naming (never corrupting TAIL_01)."""
    s = str(name or "")
    for a, b in ((".L", ".R"), ("_L", "_R"), (".l", ".r"), ("_l", "_r"), ("Left", "Right"), ("left", "right")):
        if s.endswith(a):
            return s[: -len(a)] + b
        if s.endswith(b):
            return s[: -len(b)] + a
    for a, b in (("Left", "Right"), ("left", "right")):
        if a in s:
            return s.replace(a, b, 1)
        if b in s:
            return s.replace(b, a, 1)
    m = re.search(r"(^|[._:\-])([LRlr])(_|\.)", s)
    if m:
        side = m.group(2)
        flipped = {"L": "R", "R": "L", "l": "r", "r": "l"}[side]
        return s[: m.start(2)] + flipped + s[m.end(2):]
    return s


def resolve_cross_rig_bone(src_name, target_bones):
    """Match ``src_name`` to a bone in ``target_bones`` (exact -> case-insensitive -> semantic cross-rig alias)."""
    if src_name in target_bones:
        return src_name
    low_map = {_norm_bone(b): b for b in target_bones}
    n_src = _norm_bone(src_name)
    if n_src in low_map:
        return low_map[n_src]
    canon = _SYNONYM_TO_CANON.get(n_src)
    if canon:
        for alias in _CANON_SYNONYMS[canon]:
            if alias in low_map:
                return low_map[alias]
    return None


def slerp_quat(q0, q1, t):
    """Exact unit quaternion spherical linear interpolation (w, x, y, z)."""
    w0, x0, y0, z0 = (float(v) for v in q0)
    w1, x1, y1, z1 = (float(v) for v in q1)
    dot = w0 * w1 + x0 * x1 + y0 * y1 + z0 * z1
    if dot < 0.0:
        w1, x1, y1, z1, dot = -w1, -x1, -y1, -z1, -dot
    dot = min(1.0, max(-1.0, dot))
    if dot > 0.9995:
        res = (w0 + (w1 - w0) * t, x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, z0 + (z1 - z0) * t)
    else:
        theta = math.acos(dot)
        sin_t = max(1e-6, math.sin(theta))
        s0 = math.sin((1.0 - t) * theta) / sin_t
        s1 = math.sin(t * theta) / sin_t
        res = (w0 * s0 + w1 * s1, x0 * s0 + x1 * s1, y0 * s0 + y1 * s1, z0 * s0 + z1 * s1)
    nrm = max(1e-6, math.sqrt(sum(c * c for c in res)))
    return tuple(c / nrm for c in res)


class PoseClipLibrary:
    """Cross-platform JSON Pose & Multi-Frame Clip library store."""

    def __init__(self, root_dir):
        self.root = Path(root_dir).expanduser().resolve()
        self.path = self.root / LIBRARY_FILE

    def _load(self, *, strict=False):
        if not self.path.is_file():
            return {"version": 1, "entries": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                return data
            raise ValueError("Invalid pose library schema")
        except Exception as exc:
            # Preserve corrupt library before refusing overwrite so artist poses are never lost!
            backup = self.path.with_suffix(f".corrupt.{int(time.time())}.json")
            try:
                if not backup.exists():
                    backup.write_bytes(self.path.read_bytes())
            except Exception:
                pass
            if strict:
                raise RuntimeError(
                    f"Pose library '{self.path.name}' is corrupt (backed up to '{backup.name}'); refusing to overwrite."
                ) from exc
            return {"version": 1, "entries": {}, "corrupt_backup": str(backup)}

    def _save(self, data):
        import os
        import tempfile

        self.root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".pose_lib_", suffix=".tmp", dir=str(self.root))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_name, str(self.path))
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def save_entry(self, name, *, kind, bones, frames=None, tags=(), thumbnail_path=""):
        data = self._load(strict=True)
        entry = {
            "name": str(name),
            "kind": str(kind).upper(),  # "POSE" or "CLIP"
            "bone_count": len(bones),
            "bones": bones,
            "frames": frames or [],
            "tags": list(tags or ()),
            "thumbnail_path": str(thumbnail_path or ""),
            "updated_unix": round(time.time(), 2),
        }
        data["entries"][str(name)] = entry
        self._save(data)
        return entry

    def get(self, name):
        return self._load()["entries"].get(str(name))

    def list_entries(self):
        entries = self._load()["entries"]
        return [
            {
                "name": e["name"],
                "kind": e["kind"],
                "bone_count": e["bone_count"],
                "frame_count": len(e.get("frames") or ()),
                "tags": e.get("tags") or [],
            }
            for e in sorted(entries.values(), key=lambda x: x["name"])
        ]

    def delete(self, name):
        data = self._load()
        existed = data["entries"].pop(str(name), None) is not None
        if existed:
            self._save(data)
        return existed
