# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The face's regions, measured from its landmarks (doc/angelo/face_expressions.rst). numpy only, no Blender.

``Face`` holds a head's points in face units (``face_rig_frame``) with the landmarks, the derived ones, the parts
the person or the finder named (eyeballs, tongue, rigid inner parts such as teeth) and the proportions every region
is scaled by: the mouth's half width, the eye-to-mouth height and the eye's radius are read from this face, so a wide
cartoon mouth or large anime eyes get regions of their own size, never a human head's.

Region weights are 0..1 per point. Skin regions leave eyeballs out; a rigid part takes the weight at its centre, so
teeth move whole and never bend.
"""

import numpy as np

from .face_rig_frame import Frame, falloff, smoothstep

HUMAN_MOUTH_HALF = 0.40   # Face units (the eye spacing is 1): an adult's mouth corners, eye spacing ~63 mm.
HUMAN_EYE_MOUTH = 1.10    # Eye line to mouth line.
HUMAN_EYE_RADIUS = 0.19   # A 12 mm eyeball.
LIMIT = (0.5, 2.0)        # A face's proportion against the human one is read within these bounds.
LIDS = (0.35, -0.35)      # Upper and lower lid edges above the eye's axis (radians) when the openings aren't measured.
LID_HALF = 1.25           # Eye radii: the opening's half width across the eye when not measured (30 mm on a 12 mm eye).


def _ratio(value, human):
    return float(np.clip(value / human, *LIMIT))


class Face:
    def __init__(self, points, landmarks, parts=None, eye_radius=None, lids=None):
        self.frame = Frame.from_landmarks(landmarks)
        self.notes = []
        self.p = self.frame.to_local(points)
        n = len(self.p)
        L = {name: self.frame.to_local(point) for name, point in landmarks.items()}
        self.mouth = 0.5 * (L["MOUTH_L"] + L["MOUTH_R"])
        self.mouth_half = max(0.5 * (L["MOUTH_L"][0] - L["MOUTH_R"][0]), 1e-3)
        self.height = max(-self.mouth[1], 1e-3)
        self.kx = _ratio(self.mouth_half, HUMAN_MOUTH_HALF)
        self.ky = _ratio(self.height, HUMAN_EYE_MOUTH)
        radius = eye_radius / self.frame.scale if eye_radius else None
        if radius is None:
            radius = HUMAN_EYE_RADIUS
            self.notes.append("the eyes' size was not measured (no eyeballs): lids use a human eye's proportions")
        self.eye_radius = float(radius)
        self.radii = (parts or {}).get("EYE_RADII", {})
        lip_up = L.get("LIP_UPPER")
        lip_low = L.get("LIP_LOWER")
        front = max(self.mouth[2] + 0.12 * self.kx, L["CHIN"][2])
        if lip_up is None:
            lip_up = np.array([0.0, self.mouth[1] + 0.07 * self.ky, front])
            self.notes.append("LIP_UPPER derived from the mouth's corners")
        if lip_low is None:
            lip_low = np.array([0.0, self.mouth[1] - 0.08 * self.ky, front])
            self.notes.append("LIP_LOWER derived from the mouth's corners")
        L["LIP_UPPER"], L["LIP_LOWER"] = lip_up, lip_low
        self.seam = 0.5 * (lip_up + lip_low)
        for tag, sign in (("L", 1.0), ("R", -1.0)):
            if "BROW_" + tag not in L:
                r = self.radius(sign)
                lift = np.array([0.05 * sign, 2.1 * r, 1.1 * r])
                L["BROW_" + tag] = L["EYE_" + tag] + lift
                self.notes.append("BROW_%s derived from the eye" % tag)
        if "JAW" not in L:
            L["JAW"] = np.array([0.0, L["NOSE_TIP"][1] - 0.05 * self.ky, -1.15 * self.ky])
            self.notes.append("JAW (the hinge) derived from the face's proportions")
        self.L = L
        self.lids = {}
        for tag in "LR":
            measured = (lids or {}).get(tag)
            self.lids[tag] = measured if measured else LIDS
        if not lids:
            self.notes.append("the eye openings were not measured: blinks close a human eye's opening")
        self.mouth_open = bool((parts or {}).get("MOUTH_OPEN", True))
        self.lip_surfaces = (parts or {}).get("LIP_SURFACES")
        self.role = np.zeros(n, dtype=np.int8)   # 0 skin, 1 left eyeball, 2 right eyeball, 3 tongue, 4 rigid.
        self.rigid = []
        parts = parts or {}
        for key, code in (("EYE_L", 1), ("EYE_R", 2), ("TONGUE", 3)):
            self.role[np.asarray(parts.get(key, ()), dtype=np.int64)] = code
        for index in parts.get("RIGID", ()):
            index = np.asarray(index, int)
            self.role[index] = 4
            self.rigid.append(index)
        for key in ("EYE_L", "EYE_R"):
            if not len(parts.get(key, ())):
                side = "left" if key == "EYE_L" else "right"
                self.notes.append("no %s eyeball: eye-look shapes move the lids only" % side)
        if not len(parts.get("TONGUE", ())):
            self.notes.append("no tongue: tongueOut is left empty (place the TONGUE marker on one)")
        self.skin = (self.role == 0).astype(float)   # Soft regions move skin; the jaw moves tongue and rigid too.
        self.anime_kit = parts.get("ANIME_KIT") or None
        self.brow_mask = np.zeros(n, dtype=bool)
        self.kit_eye_mask = np.zeros(n, dtype=bool)
        if isinstance(self.anime_kit, dict):
            for tag in ("L", "R"):
                sd = self.anime_kit.get(tag)
                if not isinstance(sd, dict):
                    continue
                for key in ("brows",):
                    idx = np.asarray(sd.get(key, ()), dtype=np.int64)
                    if len(idx):
                        self.brow_mask[idx] = True
                for key in ("sclera", "iris", "lashes"):
                    idx = np.asarray(sd.get(key, ()), dtype=np.int64)
                    if len(idx):
                        self.kit_eye_mask[idx] = True
        self.sample = self.p.copy()   # Where each point's weight is read: a rigid part's centre for all its points.
        for index in self.rigid:
            self.sample[index] = self.p[index].mean(axis=0)

    # -- shared regions ------------------------------------------------------------------------------------------
    def side_x(self, sign):
        """Lateral position measured outward on one side (+ on that side of the middle line)."""
        return sign * self.sample[:, 0]

    def seam_y(self, x):
        """The mouth line's height at lateral x: a curve through the corners and the lips' meeting point."""
        corner = np.where(x >= 0.0, self.L["MOUTH_L"][1], self.L["MOUTH_R"][1])
        t = np.clip(np.abs(x) / self.mouth_half, 0.0, 1.0) ** 2
        return self.seam[1] + (corner - self.seam[1]) * t

    def lower(self, seam=0.025):
        """0..1: below the mouth line, read about the jaw's hinge from the side so the line runs on to the hinge."""
        s = self.sample
        J = self.L["JAW"]
        x = s[:, 0]
        seam_z = self.seam[2] + (self.mouth[2] - self.seam[2]) * np.clip(np.abs(x) / self.mouth_half, 0.0, 1.0) ** 2
        sy, sz = self.seam_y(x) - J[1], seam_z - J[2]
        dy, dz = s[:, 1] - J[1], s[:, 2] - J[2]
        angle = np.arctan2(dy, dz) - np.arctan2(sy, sz)
        angle = (angle + np.pi) % (2.0 * np.pi) - np.pi
        distance = np.maximum(np.hypot(dy, dz), 1e-6)
        # Soften the corner transition starting inside mouth_half so jawOpen curves organically (no nutcracker box).
        soft = (seam * self.ky + 0.16 * smoothstep(0.55 * self.mouth_half, 1.15 * self.mouth_half, np.abs(x))) / distance
        out = smoothstep(soft, -soft, angle)
        if self.lip_surfaces is not None:
            labels, half = self.lip_surfaces
            # Opposing lips can touch in space. Follow the connected sheet through the fold, with
            # a soft handoff at the cheeks and inside the mouth. Keep jaw slides partially blended.
            strength = smoothstep(half, 0.6 * half, np.abs(x - self.mouth[0]))
            strength *= smoothstep(0.40, 0.20, np.abs(s[:, 1] - self.mouth[1]))
            strength *= smoothstep(-0.36, -0.14, s[:, 2] - self.mouth[2])
            strength *= smoothstep(0.49, 0.30, s[:, 2] - self.mouth[2])
            strength *= (labels != 0) * min(1.0, 0.025 / max(seam, 1e-6))
            out += strength * ((labels < 0) - out)
        if self.rigid:
            # Classify rigid inner teeth/gums vertically vs seam_y so upper teeth stay pinned to the maxilla.
            rigid_low = smoothstep(0.015 * self.ky, -0.015 * self.ky, s[:, 1] - self.seam_y(x))
            out = np.where(self.role == 4, rigid_low, out)
        return out

    def jaw_weight(self, seam=0.025):
        """The jaw's region: below the mouth line, in front of the hinge, fading under the chin and at the ears."""
        s = self.sample
        J, C = self.L["JAW"], self.L["CHIN"]
        # Keep the wide fade under sharp chins. At the back of the jaw,
        # stop diagonally towards the hinge so short necks don't pull the collar.
        front = smoothstep(-0.15 * self.ky, 0.95 * self.ky, s[:, 2] - J[2])
        neck = smoothstep(C[1] - 0.65 * self.ky, C[1] - 0.02 * self.ky, s[:, 1])
        depth = max(C[2] - J[2], 0.1 * self.ky)
        throat = (s[:, 1] - C[1]) / self.ky + (s[:, 2] - J[2]) / depth
        neck *= np.where(self.skin, smoothstep(-0.25, 0.15, throat), 1.)
        ears = smoothstep(1.22, 0.88, np.abs(s[:, 0]))
        weight = self.lower(seam) * front * neck * ears
        weight[(self.role == 1) | (self.role == 2)] = 0.0
        return weight

    def lips(self, scale=1.0):
        """The lips and the skin around them."""
        centre = np.array([0.0, self.seam[1], self.seam[2] - 0.05 * self.kx])
        radii = np.array([1.25 * self.mouth_half, 0.42 * self.ky, 0.55 * self.kx]) * scale
        return falloff(self.sample, centre, radii) * self.skin

    def corner(self, sign, radii=(0.48, 0.45, 0.45)):
        K = self.L["MOUTH_L" if sign > 0 else "MOUTH_R"]
        r = np.array(radii) * np.array([self.kx, self.ky, self.kx])
        return falloff(self.sample, K, r) * smoothstep(-0.15 * self.mouth_half, 0.2 * self.mouth_half,
                                                      self.side_x(sign)) * self.skin

    def lip_side(self, sign):
        """One half of the lips (the middle shared half and half)."""
        return smoothstep(-0.25 * self.mouth_half, 0.35 * self.mouth_half, self.side_x(sign))

    def blob(self, centre, radii, scale_x=1.0, scale_y=1.0):
        r = np.array(radii) * np.array([scale_x, scale_y, max(scale_x, scale_y)])
        return falloff(self.sample, centre, r) * self.skin

    # -- the eyes ------------------------------------------------------------------------------------------------
    def eye(self, sign):
        return self.L["EYE_L" if sign > 0 else "EYE_R"]

    def radius(self, sign):
        return self.radii.get("L" if sign > 0 else "R", self.eye_radius)

    def eye_scale(self, sign):
        return _ratio(self.radius(sign), HUMAN_EYE_RADIUS)

    def eyeball(self, sign):
        return (self.role == (1 if sign > 0 else 2)).astype(float)

    def has_eyeball(self, sign):
        return bool(np.any(self.role == (1 if sign > 0 else 2)))

    def kit_side(self, sign):
        """Anime eye kit vertex groups for side ``sign`` (``L`` / ``R``), or None."""
        if not isinstance(self.anime_kit, dict):
            return None
        sd = self.anime_kit.get("L" if sign > 0 else "R")
        if not isinstance(sd, dict) or not len(sd.get("sclera", ())):
            return None
        return sd

    def lid_frame(self, sign):
        """Around one eye: each point's angle above the eye's axis (``theta``), the opening's upper and lower edge and
        middle line at its place across the eye (``up``, ``low``, ``mid``), and the mask of what lids may move
        (skin near the eye, in front of its centre, strictly below the brow)."""
        E = self.eye(sign)
        r = self.radius(sign)
        q = self.sample - E
        distance = np.linalg.norm(q, axis=1)
        theta = np.arctan2(q[:, 1], q[:, 2])
        edges = self.lids["L" if sign > 0 else "R"]
        if isinstance(edges, dict):   # Measured: the opening's own top and bottom edges across the eye.
            (ux, ut), (lx, lt) = edges["upper"], edges["lower"]
            lo, hi = max(ux.min(), lx.min()), min(ux.max(), lx.max())
            corner = (0.5 * (np.interp(lo, ux, ut) + np.interp(lo, lx, lt)),
                      0.5 * (np.interp(hi, ux, ut) + np.interp(hi, lx, lt)))
            inside = (q[:, 0] > lo) & (q[:, 0] < hi)
            mid = np.interp(q[:, 0], [lo, hi], corner)
            up = np.where(inside, np.interp(q[:, 0], ux, ut), mid)
            low = np.where(inside, np.interp(q[:, 0], lx, lt), mid)
        else:
            top, bottom = edges[0], edges[1]
            shape = np.sqrt(np.clip(1.0 - (q[:, 0] / (LID_HALF * r)) ** 2, 0.0, 1.0))
            mid = np.full(len(q), 0.5 * (top + bottom))
            up, low = mid + (top - mid) * shape, mid - (mid - bottom) * shape
        up, low = np.maximum(up, mid), np.minimum(low, mid)
        near = smoothstep(2.65 * r, 1.60 * r, distance)
        if isinstance(edges, dict) and edges.get("socket"):
            # Leave the inner wall and the ridge above the folded-back lids in place.
            near = smoothstep(2.1 * r, 1.35 * r, distance) * smoothstep(0.5 * r, 0.85 * r, distance)
        front = smoothstep(-0.35, 0.25, q[:, 2] / np.maximum(distance, 1e-9))
        B = self.L["BROW_L" if sign > 0 else "BROW_R"]
        brow_gap = max(float(B[1] - E[1]), 1.2 * r)
        below_brow = smoothstep(E[1] + 0.90 * brow_gap, E[1] + 0.56 * brow_gap, self.sample[:, 1])
        mask = near * front * below_brow * self.skin
        if self.brow_mask.any():
            mask = np.where(self.brow_mask, 0.0, mask)
        if self.kit_eye_mask.any():
            mask = np.where(self.kit_eye_mask, 0.0, mask)
        return {"theta": theta, "up": up, "low": low, "mid": mid, "mask": mask, "open": isinstance(edges, dict)}
