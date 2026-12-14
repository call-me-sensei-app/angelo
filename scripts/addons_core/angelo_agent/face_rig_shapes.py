# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions' 52 shapes, generated from a face's landmarks (doc/angelo/face_expressions.rst). No Blender.

``generate`` returns, for each ARKit shape, every point's offset in head space at full strength (value 1). Each
shape is a few motions written in the face's own frame (``face_rig_frame``) over regions measured from this face
(``face_rig_regions``): the jaw turns about its hinge, lids turn about the eye's centre so they slide over the
eyeball, eyeballs turn whole, rigid parts move whole, skin moves by smooth weights. A side's shape is the other
side's mirror by construction (the same function with the side's sign), measured on that side's own landmarks.

The motions are Angelo's own generic descriptions of each expression's public meaning (Apple's one-line definition
of each coefficient), sized by this face's proportions; the person refines them in Sculpt Mode on the shape key.
"""

import numpy as np

from .face_rig_frame import rotate_about, smoothstep
from .face_rig_regions import Face
from .face_rig_spec import SHAPES

X, Y, Z = np.eye(3)
JAW_OPEN = 0.40          # Radians at jawOpen 1: a wide-open mouth.
SLIDE_SEAM = 0.12        # Face units: how wide the jaw's slides blend across the lips' meeting line.
EYE_TURN_UP, EYE_TURN_SIDE = 0.42, 0.60   # Radians an eyeball turns at eyeLook* 1 (up/down, in/out).
LID_FLOOR = 0.08         # A closing lid's surface is squeezed to no less than this of its span (never to nothing).
LID_FADE = 0.7           # Radians beyond a lid's edge over which its travel fades (at least twice the travel).


def _move(weight, vector):
    return weight[:, None] * np.asarray(vector, float)[None, :]


class _Shapes:
    def __init__(self, face):
        self.f = face
        self.zero = np.zeros_like(face.p)
        self._jaw = self._slide = None

    def turn(self, pivot, axis, angles):
        """Offsets of every point turned about a line by its own angle."""
        return rotate_about(self.f.p, pivot, axis, angles) - self.f.p

    # -- jaw -----------------------------------------------------------------------------------------------------
    def seam(self):
        """How wide the jaw's weight blends across the lips' meeting line: parted at it when the mouth has an opening;
        joined lips are blended over their height (``SLIDE_SEAM``) so they stretch instead of splitting into a panel."""
        return 0.025 if self.f.mouth_open else SLIDE_SEAM

    def jaw(self):
        """The jaw's weight for opening, blended across the lips' meeting line by ``seam``."""
        if self._jaw is None:
            self._jaw = self.f.jaw_weight(self.seam())
        return self._jaw

    def jawOpen(self):
        return self.turn(self.f.L["JAW"], X, JAW_OPEN * self.jaw())

    def sliding_jaw(self):
        """The jaw's weight for sliding it (forward, sideways): blended over the lips' height across their meeting
        line, so closed lips shear without folding (a narrow blend folded the crease between them)."""
        if self._slide is None:
            self._slide = self.f.jaw_weight(SLIDE_SEAM)
        return self._slide

    def jawForward(self):
        return _move(self.sliding_jaw(), (0.0, 0.0, 0.12 * self.f.ky))

    def jaw_side(self, sign):
        return _move(self.sliding_jaw(), (0.13 * sign * self.f.kx, 0.0, 0.0))

    def mouthClose(self):
        """Lips together while the jaw is open: flat-topped horizontal plateau across the full lip width so
        jawOpen + mouthClose seals cleanly across the entire mouth with zero side gaps or lip folds."""
        f = self.f
        x = f.sample[:, 0]
        dy = f.sample[:, 1] - f.seam_y(x)
        dz = f.sample[:, 2] - f.seam[2]
        across = smoothstep(1.50 * f.mouth_half, 0.98 * f.mouth_half, np.abs(x))
        vert = smoothstep(0.62 * f.ky, 0.16 * f.ky, np.abs(dy))
        depth = smoothstep(0.68 * f.kx, 0.25 * f.kx, np.abs(dz))
        lips = across * vert * depth * f.skin
        return -lips[:, None] * self.jawOpen()

    # -- mouth ---------------------------------------------------------------------------------------------------
    def mouth_side(self, sign):
        f = self.f
        region = f.lips(1.35)
        return _move(region, (0.13 * sign * f.kx, 0.0, 0.0))

    def smile(self, s):
        f = self.f
        K = f.L["MOUTH_L" if s > 0 else "MOUTH_R"]
        cheek = f.blob(K + np.array([0.22 * s * f.kx, 0.32 * f.ky, -0.08 * f.kx]), (0.38, 0.34, 0.38), f.kx, f.ky)
        return (_move(f.corner(s, (0.55, 0.5, 0.5)), (0.10 * s * f.kx, 0.13 * f.ky, -0.06 * f.kx)) +
                _move(cheek * smoothstep(-0.1, 0.2, f.side_x(s)), (0.0, 0.07 * f.ky, 0.045 * f.kx)))

    def frown(self, s):
        f = self.f
        return _move(f.corner(s), (0.02 * s * f.kx, -0.10 * f.ky, -0.01 * f.kx))

    def dimple(self, s):
        f = self.f
        return _move(f.corner(s, (0.42, 0.4, 0.4)), (0.05 * s * f.kx, 0.0, -0.06 * f.kx))

    def stretch(self, s):
        f = self.f
        lower = f.lips() * f.lower() * f.lip_side(s)
        return (_move(f.corner(s), (0.10 * s * f.kx, -0.05 * f.ky, -0.02 * f.kx)) +
                _move(lower, (0.0, -0.05 * f.ky, 0.0)))

    def press(self, s):
        f = self.f
        lips = f.lips(0.85) * f.lip_side(s)
        low = f.lower()
        return (_move(lips * (1.0 - low), (0.0, -0.025 * f.ky, -0.02 * f.kx)) +
                _move(lips * low, (0.0, 0.025 * f.ky, -0.02 * f.kx)))

    def lower_down(self, s):
        f = self.f
        return _move(f.lips() * f.lower() * f.lip_side(s), (0.0, -0.10 * f.ky, 0.01 * f.kx))

    def upper_up(self, s):
        f = self.f
        return _move(f.lips() * (1.0 - f.lower()) * f.lip_side(s), (0.0, 0.09 * f.ky, 0.01 * f.kx))

    def _edge(self, low):
        """Lip weight peaking at the lips' meeting line (where a roll turns the lip in)."""
        f = self.f
        near = smoothstep(0.30 * f.ky, 0.02 * f.ky, np.abs(f.sample[:, 1] - f.seam_y(f.sample[:, 0])))
        side = f.lower() if low else 1.0 - f.lower()
        return f.lips(0.9) * side * near

    def mouthFunnel(self):
        f = self.f
        lips, low = f.lips(), f.lower()
        dx = f.sample[:, 0] - f.mouth[0]
        across = -0.35 * dx
        arch = np.cos(0.5 * np.pi * np.clip(np.abs(dx) / (1.12 * f.mouth_half), 0.0, 1.0)) ** 1.2
        return (_move(lips, (0.0, 0.0, 0.13 * f.kx)) + (lips * across)[:, None] * X[None, :] +
                _move(lips * (1.0 - low) * arch, (0.0, 0.065 * f.ky, 0.0)) +
                _move(lips * low * arch, (0.0, -0.075 * f.ky, 0.0)))

    def mouthPucker(self):
        f = self.f
        lips, low = f.lips(1.15), f.lower()
        dx = f.sample[:, 0] - f.mouth[0]
        across = -0.50 * dx
        center = np.exp(-0.5 * (dx / max(0.85 * f.mouth_half, 1e-3)) ** 2)
        return (_move(lips * (0.45 + 0.55 * center), (0.0, 0.0, 0.19 * f.kx)) +
                (lips * across)[:, None] * X[None, :] +
                _move(lips * (1.0 - low), (0.0, -0.012 * f.ky, 0.0)) +
                _move(lips * low, (0.0, 0.012 * f.ky, 0.0)))

    def mouthRollLower(self):
        return _move(self._edge(True), (0.0, 0.03 * self.f.ky, -0.07 * self.f.kx))

    def mouthRollUpper(self):
        return _move(self._edge(False), (0.0, -0.03 * self.f.ky, -0.07 * self.f.kx))

    def mouthShrugLower(self):
        f = self.f
        chin = f.blob(f.L["CHIN"], (0.5, 0.35, 0.4), f.kx, f.ky)
        weight = np.maximum(f.lips() * f.lower(), chin * f.lower())
        return _move(weight, (0.0, 0.05 * f.ky, 0.03 * f.kx))

    def mouthShrugUpper(self):
        f = self.f
        return _move(f.lips() * (1.0 - f.lower()), (0.0, 0.04 * f.ky, 0.03 * f.kx))

    # -- brows, cheeks, nose ---------------------------------------------------------------------------------------
    def brow(self, s):
        return self.f.L["BROW_L" if s > 0 else "BROW_R"]

    def brow_scale(self, s):
        # Blend eye size and interocular spacing so a
        # large stylized eye does not drag the forehead and crown along with the brow.
        return np.sqrt(self.f.eye_scale(s))

    def brow_down(self, s):
        f = self.f
        k = self.brow_scale(s)
        region = f.blob(self.brow(s) + np.array([0.0, 0.05, 0.0]), (0.55, 0.42, 0.5), k, k)
        return _move(region * smoothstep(-0.05, 0.12, f.side_x(s)), (-0.05 * s, -0.09 * k, 0.02))

    def brow_outer_up(self, s):
        f = self.f
        k = self.brow_scale(s)
        region = f.blob(self.brow(s) + np.array([0.2 * s, 0.05, -0.05]), (0.4, 0.45, 0.5), k, k)
        return _move(region * smoothstep(0.0, 0.15, f.side_x(s)), (0.0, 0.10 * k, 0.0))

    def browInnerUp(self):
        f = self.f
        total = self.zero.copy()
        for s in (1.0, -1.0):
            B = self.brow(s)
            k = self.brow_scale(s)
            centre = np.array([0.36 * B[0], B[1] + 0.05, B[2]])
            region = f.blob(centre, (0.35, 0.45, 0.5), k, k) * smoothstep(-0.12, 0.05, f.side_x(s))
            total += _move(region, (-0.02 * s, 0.10 * k, 0.0))
        return total

    def cheekPuff(self):
        f = self.f
        total = self.zero.copy()
        for s in (1.0, -1.0):
            K = f.L["MOUTH_L" if s > 0 else "MOUTH_R"]
            centre = K + np.array([0.34 * s * f.kx, 0.34 * f.ky, -0.22 * f.kx])
            region = f.blob(centre, (0.48, 0.48, 0.48), f.kx, f.ky) * smoothstep(0.0, 0.25, f.side_x(s))
            total += _move(region, (0.14 * s * f.kx, 0.015 * f.ky, 0.09 * f.kx))
        return total

    def cheek_squint(self, s):
        f = self.f
        E = f.eye(s)
        k = f.eye_scale(s)
        centre = E + np.array([0.12 * s, -2.5 * f.radius(s), 0.9 * f.radius(s)])
        region = f.blob(centre, (0.38, 0.28, 0.4), k, k) * smoothstep(0.0, 0.15, f.side_x(s))
        return _move(region, (0.0, 0.06 * k, 0.02 * k))

    def sneer(self, s):
        f = self.f
        N = f.L["NOSE_TIP"]
        centre = N + np.array([0.17 * s * f.kx, 0.12 * f.ky, -0.18 * f.kx])
        region = f.blob(centre, (0.28, 0.32, 0.35), f.kx, f.ky) * smoothstep(-0.05, 0.1, f.side_x(s))
        return _move(region, (0.015 * s, 0.06 * f.ky, 0.0))

    # -- eyes ----------------------------------------------------------------------------------------------------
    def lids_remap(self, s, remap):
        """Lids moved as a monotonic remap of each point's angle about the eye's side-to-side axis, with outward-only
        radial clearance over the eyeball so closed and half-closed lids never clip the iris or pupil."""
        frame = self.f.lid_frame(s)
        turn = (frame["theta"] - remap(frame)) * frame["mask"]   # Positive: the front goes down.
        eye = self.f.eye(s)
        moved = rotate_about(self.f.p, eye, X, turn)
        if self.f.has_eyeball(s):
            q = moved - eye
            rad = np.linalg.norm(q, axis=1)
            safe_r = np.maximum(rad, 1e-9)
            front = smoothstep(0.05, 0.35, q[:, 2] / safe_r)
            moving = smoothstep(0.0, 0.08, np.abs(turn)) * front * frame["mask"]
            # At half blink the key interpolates along a chord. Compensate for that dip on this eye only.
            r_clear = self.f.radius(s) * (1.015 / np.cos(0.5 * np.clip(turn, -1.2, 1.2)) ** 2)
            push = moving * np.maximum(0.0, r_clear - rad)
            if np.any(push > 1e-12):
                moved = moved + (push / safe_r)[:, None] * q
        return moved - self.f.p

    def _anime_eye_surface(self, sc_pts):
        """Fit smooth 5-term quadratic z(x, y) to the anime sclera dish so sliding iris/lashes hug the curved face."""
        xm, ym = float(sc_pts[:, 0].mean()), float(sc_pts[:, 1].mean())
        dx, dy = sc_pts[:, 0] - xm, sc_pts[:, 1] - ym
        A = np.column_stack([np.ones(len(sc_pts)), dx, dy, dx * dx, dy * dy])
        coef, *_ = np.linalg.lstsq(A, sc_pts[:, 2], rcond=None)
        def eval_z(x, y):
            ux, uy = x - xm, y - ym
            return coef[0] + coef[1] * ux + coef[2] * uy + coef[3] * ux * ux + coef[4] * uy * uy
        return eval_z

    def _anime_lid_motion(self, s, mode):
        """Clean blink / wide / squint on Angelo's layered Anime Eye Kit (zero brow yank, zero folded triangles)."""
        sd = self.f.kit_side(s)
        out = self.zero.copy()
        p = self.f.p
        sc = np.asarray(sd["sclera"], dtype=np.int64)
        ir = np.asarray(sd.get("iris", ()), dtype=np.int64)
        la = np.asarray(sd.get("lashes", ()), dtype=np.int64)
        sc_p = p[sc]
        y_lo, y_hi = float(sc_p[:, 1].min()), float(sc_p[:, 1].max())
        x_lo, x_hi = float(sc_p[:, 0].min()), float(sc_p[:, 0].max())
        h, w = max(y_hi - y_lo, 0.12), max(x_hi - x_lo, 0.15)
        x_mid = 0.5 * (x_lo + x_hi)
        surf_z = self._anime_eye_surface(sc_p)
        y_close = y_lo + 0.18 * h
        if mode == "blink":
            # Compress sclera & iris cleanly inside the closed seam (positive scale -> 0 flipped tris) and tuck back.
            for idx in (sc, ir):
                if not len(idx):
                    continue
                q = p[idx]
                ny = y_close + 0.05 * (q[:, 1] - y_close)
                out[idx, 1] = ny - q[:, 1]
                out[idx, 2] = (surf_z(q[:, 0], ny) - surf_z(q[:, 0], q[:, 1])) - 0.10 * h
            if len(la):
                l_low = np.asarray(sd.get("lash_low", ()), dtype=np.int64)
                l_up = np.asarray(sd.get("lash_up", ()), dtype=np.int64)
                l_cr = np.asarray(sd.get("lash_crease", ()), dtype=np.int64)
                if not (len(l_low) or len(l_up) or len(l_cr)):
                    q = p[la]
                    l_low = la[q[:, 1] < y_lo + 0.35 * h]
                    l_cr = la[q[:, 1] > y_hi + 0.06 * h]
                    l_up = la[(q[:, 1] >= y_lo + 0.35 * h) & (q[:, 1] <= y_hi + 0.06 * h)]
                if len(l_low):
                    q = p[l_low]
                    dy = 0.08 * h
                    out[l_low, 1] = dy
                    out[l_low, 2] = (surf_z(q[:, 0], q[:, 1] + dy) - surf_z(q[:, 0], q[:, 1])) + 0.010 * h
                if len(l_up):
                    q = p[l_up]
                    u = np.clip((q[:, 0] - x_mid) / (0.55 * w), -1.0, 1.0)
                    arc = y_close + 0.04 * h * (1.0 - u * u)
                    u_arch = y_hi - 0.16 * h * (u ** 2)
                    dy = arc - u_arch
                    out[l_up, 1] = dy
                    out[l_up, 2] = (surf_z(q[:, 0], q[:, 1] + dy) - surf_z(q[:, 0], q[:, 1])) + 0.014 * h
                if len(l_cr):
                    q = p[l_cr]
                    u = np.clip((q[:, 0] - x_mid) / (0.55 * w), -1.0, 1.0)
                    arc = y_close + 0.04 * h * (1.0 - u * u)
                    c_arch = y_hi + 0.20 * h - 0.14 * h * (u ** 2)
                    dy = (arc + 0.14 * h) - c_arch
                    out[l_cr, 1] = dy
                    out[l_cr, 2] = (surf_z(q[:, 0], q[:, 1] + dy) - surf_z(q[:, 0], q[:, 1])) + 0.010 * h
            # Gentle upper-socket skin follow strictly below BROW_L/R.
            frame = self.f.lid_frame(s)
            upper = smoothstep(y_close, y_hi, p[:, 1]) * frame["mask"]
            out += _move(upper, (0.0, -0.14 * h, 0.0))
        elif mode == "wide":
            for idx, scale in ((sc, 0.12), (la, 0.16)):
                if not len(idx):
                    continue
                q = p[idx]
                up_w = smoothstep(y_lo + 0.25 * h, y_hi, q[:, 1])
                low_w = smoothstep(y_lo + 0.35 * h, y_lo, q[:, 1])
                dy = scale * h * up_w - 0.05 * h * low_w
                out[idx, 1] = dy
                out[idx, 2] = surf_z(q[:, 0], q[:, 1] + dy) - surf_z(q[:, 0], q[:, 1])
        elif mode == "squint":
            for idx in (sc, la):
                if not len(idx):
                    continue
                q = p[idx]
                low_w = smoothstep(y_lo + 0.55 * h, y_lo, q[:, 1])
                up_w = smoothstep(y_lo + 0.45 * h, y_hi, q[:, 1])
                dy = 0.22 * h * low_w - 0.10 * h * up_w
                out[idx, 1] = dy
                out[idx, 2] = surf_z(q[:, 0], q[:, 1] + dy) - surf_z(q[:, 0], q[:, 1])
        return out

    def _anime_look(self, s, axis, angle, lids):
        """Slide the anime parallax iris smoothly across the curved sclera dish with gentle lash follow."""
        sd = self.f.kit_side(s)
        out = self.zero.copy()
        p = self.f.p
        sc = np.asarray(sd["sclera"], dtype=np.int64)
        ir = np.asarray(sd.get("iris", ()), dtype=np.int64)
        la = np.asarray(sd.get("lashes", ()), dtype=np.int64)
        sc_p = p[sc]
        y_lo, y_hi = float(sc_p[:, 1].min()), float(sc_p[:, 1].max())
        x_lo, x_hi = float(sc_p[:, 0].min()), float(sc_p[:, 0].max())
        h, w = max(y_hi - y_lo, 0.12), max(x_hi - x_lo, 0.15)
        surf_z = self._anime_eye_surface(sc_p)
        dx = dy = 0.0
        if abs(float(axis @ Y)) > 0.5:
            # Rotation about +Y by +angle moves front (+Z) toward +X.
            dx = np.sign(angle) * 0.16 * w
        elif abs(float(axis @ X)) > 0.5:
            # Rotation about +X by -angle moves front (+Z) toward +Y (up).
            dy = -np.sign(angle) * 0.14 * h
        if len(ir):
            q = p[ir]
            nx, ny = q[:, 0] + dx, q[:, 1] + dy
            out[ir, 0] = dx
            out[ir, 1] = dy
            # Small forward clearance prevents discrete sclera triangles clipping the sliding iris edge.
            out[ir, 2] = (surf_z(nx, ny) - surf_z(q[:, 0], q[:, 1])) + (0.030 * h if (dx or dy) else 0.0)
        if lids and len(la):
            q = p[la]
            shift_y = np.sign(lids) * 0.08 * h
            out[la, 1] = shift_y
            out[la, 2] = surf_z(q[:, 0], q[:, 1] + shift_y) - surf_z(q[:, 0], q[:, 1])
        return out

    @staticmethod
    def _close(frame, meet, upper, lower):
        """Angles with the upper lid closed ``upper`` (fraction, negative opens) and the lower ``lower`` of the way to
        the line at fraction ``meet`` up the opening. Between the edges the surface is squeezed (or stretched)
        toward that line; beyond them the travel fades over a span long enough to keep every slope positive."""
        t, up, low = frame["theta"], frame["up"], frame["low"]
        line = low + meet * (up - low)
        out = t.copy()
        for edge, amount, sign in ((up, upper, 1.0), (low, lower, -1.0)):
            gap = (edge - line) * sign                     # >= 0: the edge's distance from the line.
            # The squeeze between line and edge: an opening has no surface there, so its edges may meet; a closed
            # eye's surface is kept from collapsing to nothing.
            scale = np.maximum(1.0 - amount, 0.0 if frame["open"] else LID_FLOOR)
            travel = (1.0 - scale) * gap                   # How far the edge moves toward the line (where it lands).
            fade = np.maximum(LID_FADE, 2.0 * np.abs(travel))
            beyond = (t - edge) * sign                     # >= 0 past the edge, on this lid's side.
            inner = ((t - line) * sign >= 0.0) & (beyond < 0.0)
            outer = beyond >= 0.0
            out = np.where(inner, line + (t - line) * scale, out)
            f = 1.0 - smoothstep(0.0, 1.0, np.clip(beyond / fade, 0.0, 1.0))
            out = np.where(outer, t - sign * travel * f, out)
        return out

    @staticmethod
    def _shift(frame, delta):
        """Angles with both lids shifted by ``delta`` (radians, positive up), fading beyond them."""
        t, up, low = frame["theta"], frame["up"], frame["low"]
        fade = max(LID_FADE, 2.0 * abs(delta))
        away = np.maximum(t - up, low - t)                 # > 0 outside the opening, either side.
        return t + delta * (1.0 - smoothstep(0.0, 1.0, np.clip(away / fade, 0.0, 1.0)))

    def blink(self, s):   # The lids meet a quarter of the way up the opening, as in a real blink.
        if self.f.kit_side(s) is not None:
            return self._anime_lid_motion(s, "blink")
        return self.lids_remap(s, lambda f: self._close(f, 0.25, 1.0, 1.0))

    def wide(self, s):
        if self.f.kit_side(s) is not None:
            return self._anime_lid_motion(s, "wide")
        return self.lids_remap(s, lambda f: self._close(f, 0.5, -0.45, -0.15))

    def squint(self, s):
        if self.f.kit_side(s) is not None:
            return self._anime_lid_motion(s, "squint") + self.cheek_squint(s)
        return self.lids_remap(s, lambda f: self._close(f, 0.5, 0.12, 0.40)) + self.cheek_squint(s)

    def look(self, s, axis, angle, lids):
        """An eyeball turned about its centre with the lids following ``lids`` radians (up positive)."""
        if self.f.kit_side(s) is not None:
            return self._anime_look(s, axis, angle, lids)
        ball = self.f.eyeball(s)
        moved = self.turn(self.f.eye(s), axis, angle * ball)
        return moved + self.lids_remap(s, lambda f: self._shift(f, lids)) if lids else moved

    def tongueOut(self):
        f = self.f
        tongue = f.role == 3
        if not tongue.any():
            return self.zero.copy()
        z = f.p[tongue, 2]
        weight = np.zeros(len(f.p))
        weight[tongue] = smoothstep(z.min(), z.max(), z) ** 0.7
        return _move(weight, (0.0, -0.05 * f.ky, 0.45 * f.kx))


def _table(s):
    up, side = EYE_TURN_UP, EYE_TURN_SIDE
    table = {}
    for name, sign in (("Left", 1.0), ("Right", -1.0)):
        table.update({
            "eyeBlink" + name: lambda sign=sign: s.blink(sign),
            "eyeLookDown" + name: lambda sign=sign: s.look(sign, X, up, -0.35 * up),
            "eyeLookUp" + name: lambda sign=sign: s.look(sign, X, -up, 0.25 * up),
            "eyeLookIn" + name: lambda sign=sign: s.look(sign, Y, -sign * side, 0.0),
            "eyeLookOut" + name: lambda sign=sign: s.look(sign, Y, sign * side, 0.0),
            "eyeSquint" + name: lambda sign=sign: s.squint(sign),
            "eyeWide" + name: lambda sign=sign: s.wide(sign),
            "mouthSmile" + name: lambda sign=sign: s.smile(sign),
            "mouthFrown" + name: lambda sign=sign: s.frown(sign),
            "mouthDimple" + name: lambda sign=sign: s.dimple(sign),
            "mouthStretch" + name: lambda sign=sign: s.stretch(sign),
            "mouthPress" + name: lambda sign=sign: s.press(sign),
            "mouthLowerDown" + name: lambda sign=sign: s.lower_down(sign),
            "mouthUpperUp" + name: lambda sign=sign: s.upper_up(sign),
            "browDown" + name: lambda sign=sign: s.brow_down(sign),
            "browOuterUp" + name: lambda sign=sign: s.brow_outer_up(sign),
            "cheekSquint" + name: lambda sign=sign: s.cheek_squint(sign),
            "noseSneer" + name: lambda sign=sign: s.sneer(sign),
        })
    table.update({
        "jawOpen": s.jawOpen, "jawForward": s.jawForward, "jawLeft": lambda: s.jaw_side(1.0),
        "jawRight": lambda: s.jaw_side(-1.0), "mouthClose": s.mouthClose, "mouthFunnel": s.mouthFunnel,
        "mouthPucker": s.mouthPucker, "mouthLeft": lambda: s.mouth_side(1.0), "mouthRight": lambda: s.mouth_side(-1.0),
        "mouthRollLower": s.mouthRollLower, "mouthRollUpper": s.mouthRollUpper, "mouthShrugLower": s.mouthShrugLower,
        "mouthShrugUpper": s.mouthShrugUpper, "browInnerUp": s.browInnerUp, "cheekPuff": s.cheekPuff,
        "tongueOut": s.tongueOut,
    })
    assert set(table) == set(SHAPES)
    return table


def generate(points, landmarks, parts=None, eye_radius=None, lids=None, only=None):
    """({shape: (N, 3) head-space offsets at value 1}, notes). ``landmarks`` validated (``face_rig_spec.validate``);
    ``parts`` {"EYE_L"/"EYE_R"/"TONGUE": point indices, "RIGID": [point indices per part]}; ``eye_radius`` in head
    units; ``lids`` {"L"/"R": measured openings (``face_rig_parts.measure_lids``)}; ``only`` a subset."""
    face = Face(np.asarray(points, float), landmarks, parts, eye_radius, lids)
    shapes = _Shapes(face)
    table = _table(shapes)
    out = {}
    for name in SHAPES:
        if only is not None and name not in only:
            continue
        out[name] = face.frame.vectors_to_head(table[name]())
    return out, list(face.notes)
