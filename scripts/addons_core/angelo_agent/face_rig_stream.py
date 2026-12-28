# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A live face & body tracking UDP stream (doc/angelo/face_expressions.rst, "Live"). No Blender: a
receiving thread and packet readers for Live Link Face, iFacialMocap/MeowFace text pairs, JSON
(including Rokoko Studio Live v2/v3), OSC/VMC (XR Animator/VSeeFace/Warudo/Waidayo/SlimeVR), and
OpenSeeFace binary UDP. Names map to ARKit's 52 shapes (``face_rig_spec.canonical``), clamped 0..1.
"""

import json
import math
import socket
import struct
import threading
import time

import numpy as np

from . import mocap_backends
from .face_rig_capture import Take
from .face_rig_spec import SHAPES, canonical

PORT = 11111            # Live Link Face's default target port.
MAX_PACKET = 65507      # The largest UDP payload.
MAX_RECORDED = 60 * 60 * 120   # Frames kept while recording: an hour at 120 per second.
COLUMN = {shape: k for k, shape in enumerate(SHAPES)}   # A recorded row's value per shape (NaN: not sent).
LIVE_LINK = tuple(
    "eyeBlinkLeft eyeLookDownLeft eyeLookInLeft eyeLookOutLeft eyeLookUpLeft eyeSquintLeft eyeWideLeft "
    "eyeBlinkRight eyeLookDownRight eyeLookInRight eyeLookOutRight eyeLookUpRight eyeSquintRight eyeWideRight "
    "jawForward jawRight jawLeft jawOpen mouthClose mouthFunnel mouthPucker mouthRight mouthLeft mouthSmileLeft "
    "mouthSmileRight mouthFrownLeft mouthFrownRight mouthDimpleLeft mouthDimpleRight mouthStretchLeft "
    "mouthStretchRight mouthRollLower mouthRollUpper mouthShrugLower mouthShrugUpper mouthPressLeft mouthPressRight "
    "mouthLowerDownLeft mouthLowerDownRight mouthUpperUpLeft mouthUpperUpRight browDownLeft browDownRight "
    "browInnerUp browOuterUpLeft browOuterUpRight cheekPuff cheekSquintLeft cheekSquintRight noseSneerLeft "
    "noseSneerRight tongueOut".split())
FORMATS = ("Live Link Face", "text", "JSON", "OSC", "OpenSeeFace", "Rokoko")


def _clamp(value):
    value = float(value)
    return min(max(value, 0.0), 1.0) if math.isfinite(value) else None


LIVE_LINK_POSE = (
    "headYaw", "headPitch", "headRoll",
    "leftEyeYaw", "leftEyePitch", "leftEyeRoll",
    "rightEyeYaw", "rightEyePitch", "rightEyeRoll",
)
_POSE_KEY_SET = frozenset(LIVE_LINK_POSE)
_MAX_VMC_BONES = 128


def _live_link_full(data):
    """({shape: value}, {pose_key: float}) of a Live Link Face packet, or (None, None)."""
    try:
        at = 1
        for _name in range(2):   # The device's and the subject's names.
            (length,) = struct.unpack_from(">I", data, at)
            if length > 1024:
                return None, None
            at += 4 + length
        at += 16   # Frame, sub-frame, rate numerator, rate denominator.
        count = data[at]
        at += 1
        if count < len(LIVE_LINK) or len(data) != at + 4 * count:
            return None, None
        values = struct.unpack_from(">%df" % count, data, at)
    except (struct.error, IndexError):
        return None, None
    out = {name: _clamp(v) for name, v in zip(LIVE_LINK, values)}
    shapes = {k: v for k, v in out.items() if v is not None}
    pose = {}
    if count >= len(LIVE_LINK) + len(LIVE_LINK_POSE):
        for name, val in zip(LIVE_LINK_POSE, values[len(LIVE_LINK):len(LIVE_LINK) + len(LIVE_LINK_POSE)]):
            fv = float(val)
            if math.isfinite(fv):
                pose[name] = fv
    return shapes, pose


def _live_link(data):
    """{shape: value} of a Live Link Face packet, or None when the bytes are not one."""
    shapes, _pose = _live_link_full(data)
    return shapes


def _text(text, units=None):
    """{shape: value} of name-value pairs separated by ``|``, or None. Percent or fraction is the stream's, not the
    packet's (``units``, a dict kept per stream, ``{"percent": None}`` at first): any value above 1 makes it percent
    for good; any value with a fraction part while undecided makes it fractions; an undecided packet of whole numbers
    only (a relaxed face's 0s and 1s from a percent sender) is read as percent."""
    units = {"percent": None} if units is None else units
    out, whole = {}, True
    for item in text.replace("\n", "|").split("|"):
        item = item.strip()
        if not item or "#" in item:
            continue
        for mark in ("&", "=", ":", "-"):
            if mark in item:
                name, _, number = item.rpartition(mark)
                break
        else:
            continue
        shape = canonical(name.strip())
        try:
            value = float(number)
        except ValueError:
            continue
        if shape is not None and math.isfinite(value):
            out[shape] = value
            whole = whole and number.strip().lstrip("+-").isdigit()
    if not out:
        return None
    if any(v > 1.0 for v in out.values()):
        units["percent"] = True
    elif units["percent"] is None and not whole:
        units["percent"] = False
    percent = units["percent"] if units["percent"] is not None else whole
    return {k: _clamp(v / 100.0 if percent else v) for k, v in out.items()}


def _json_full(text):
    try:
        found = json.loads(text)
    except (ValueError, RecursionError):   # Deeply nested brackets raise RecursionError, not ValueError.
        return None, {}
    pose = {}
    if isinstance(found, dict) and isinstance(found.get("pose"), dict):
        for pk, pv in found["pose"].items():
            key = str(pk)
            if key in _POSE_KEY_SET and isinstance(pv, (int, float)) and not isinstance(pv, bool) and math.isfinite(pv):
                pose[key] = float(pv)
    if isinstance(found, dict) and isinstance(found.get("blendshapes"), dict):
        found = found["blendshapes"]
    if not isinstance(found, dict):
        return None, {}
    out = {}
    for name, value in found.items():
        shape = canonical(str(name))
        if shape is not None and isinstance(value, (int, float)) and not isinstance(value, bool):
            clamped = _clamp(value)
            if clamped is not None:
                out[shape] = clamped
    return (out or None), pose


def _json(text):
    shapes, _pose = _json_full(text)
    return shapes


def _osc_string(data, at):
    end = data.index(b"\0", at)
    text = data[at:end].decode("utf-8")
    return text, (end + 4) & ~3


def _osc_message(data, out, pose=None):
    address, at = _osc_string(data, 0)
    if at >= len(data) or data[at:at + 1] != b",":
        return
    tags, at = _osc_string(data, at)
    args = []
    for tag in tags[1:]:
        if tag == "f":
            args.append(struct.unpack_from(">f", data, at)[0])
            at += 4
        elif tag == "i":
            args.append(struct.unpack_from(">i", data, at)[0])
            at += 4
        elif tag == "d":
            args.append(struct.unpack_from(">d", data, at)[0])
            at += 8
        elif tag == "s":
            text, at = _osc_string(data, at)
            args.append(text)
        elif tag in "TFNI":
            continue
        else:
            return   # A type it cannot step over: the rest of the message is unreadable.
    numbers = [a for a in args if isinstance(a, (int, float))]
    names = [a for a in args if isinstance(a, str)]
    if pose is not None and address in ("/VMC/Ext/Bone/Pos", "/VMC/Ext/Root/Pos") and names and len(numbers) >= 7:
        vals = [float(v) for v in numbers[:7]]
        bname = names[0][:64]
        if bname and all(math.isfinite(v) for v in vals):
            bones = pose.setdefault("vmc_bones", {})
            if bname in bones or len(bones) < _MAX_VMC_BONES:
                bones[bname] = {"pos": vals[:3], "quat_xyzw": vals[3:7]}
            pose.setdefault("bone_space", "local_lh_yup")
        return
    shape = canonical(names[0]) if names else canonical(address.rstrip("/").rsplit("/", 1)[-1])
    if shape is not None and numbers:
        value = _clamp(numbers[0])
        if value is not None:
            out[shape] = value


def _osc(data, out, depth=0, pose=None):
    if depth > 8:
        raise ValueError("bundles nested too deep")
    if data.startswith(b"#bundle\0"):
        at = 16   # The tag and the time tag.
        while at + 4 <= len(data):
            (size,) = struct.unpack_from(">i", data, at)
            if size <= 0 or at + 4 + size > len(data):
                raise ValueError("a bundle element runs past the packet")
            _osc(data[at + 4:at + 4 + size], out, depth + 1, pose=pose)
            at += 4 + size
    else:
        _osc_message(data, out, pose=pose)


def read_packet_full(data, units=None):
    """(format, {shape: value}, pose_dict) including Live Link, OpenSeeFace, Rokoko v2/v3 & VMC."""
    if not data or len(data) > MAX_PACKET:
        return None, None, {}
    from . import mocap_retarget
    raw = mocap_retarget.unwrap_lz4_packet(bytes(data), units=units)
    if not raw:
        return None, None, {}
    if mocap_backends.is_openseeface_packet_size(len(raw)):
        osf_shapes, osf_pose = mocap_backends.parse_openseeface_packet(raw)
        if osf_shapes or osf_pose:
            return "OpenSeeFace", osf_shapes, osf_pose
    if raw[:1] in (b"/", b"#"):
        out, pose = {}, {}
        try:
            _osc(raw, out, pose=pose)
        except (ValueError, struct.error, UnicodeDecodeError, IndexError):
            out, pose = {}, {}
        return ("OSC", out, pose) if (out or pose) else (None, None, {})
    found, pose = _live_link_full(raw)
    if found:
        return "Live Link Face", found, pose
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None, None, {}
    if text.startswith("{"):
        found, pose = mocap_retarget.try_parse_rokoko_text(text, units=units)
        if found or pose:
            return "Rokoko", found, pose
        found, pose = _json_full(text)
        return ("JSON", found, pose) if found else (None, None, {})
    found = _text(text, units)
    return ("text", found, {}) if found else (None, None, {})


def read_packet(data, units=None):
    """(format, {shape: value}) of one packet's bytes, or (None, None) when it is none of the readable formats.
    ``units`` is the stream's own (``_text``)."""
    kind, shapes, _pose = read_packet_full(data, units)
    return (kind, shapes) if (kind and shapes) else (None, None)


def addresses():
    """This computer's addresses on its local networks, for the phone app's target (no packet is sent)."""
    found = []
    for probe in ("10.255.255.255", "192.168.255.255", "172.31.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((probe, 1))   # A UDP connect only picks the route.
                address = sock.getsockname()[0]
        except OSError:
            continue
        if address and not address.startswith("127.") and address not in found:
            found.append(address)
    return found


class Receiver:
    """Listens for face-tracking packets on a UDP port in a thread of its own; Blender's main thread reads
    ``latest`` and ``status``. ``start`` raises ``OSError`` when the port cannot be opened."""

    def __init__(self, port=PORT, host="0.0.0.0", *, decoder=None, capfile_writer=None):
        self.port, self.host = int(port), host
        self._decoder = decoder
        self._capfile_writer = capfile_writer
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = self._socket = None
        self._values, self._pose, self._frame = {}, {}, 0
        self.packets = self.unreadable = 0
        self.format = self.sender = None
        self.last = None   # time.monotonic() of the last readable packet.
        self._recording = None   # (times, rows, count) while recording: float32 rows of every shape (NaN: not sent).
        self._units = {"percent": None}
        # The first sender after start drives the face; others are counted and left out until ``switch``.
        self.pinned, self.other, self.others = None, None, 0

    def start(self):
        import sys as _sys
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if _sys.platform.startswith("win") and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((self.host, self.port))
        except OSError:
            sock.close()
            raise
        sock.settimeout(0.2)
        self.port = sock.getsockname()[1]   # Port 0 asks the system for a free one.
        self._socket = sock
        self._thread = threading.Thread(target=self._run, name="angelo-face-stream", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        if self._socket is not None:
            self._socket.close()
        self._thread = self._socket = None

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def _run(self):
        while not self._stop.is_set():
            try:
                data, sender = self._socket.recvfrom(MAX_PACKET)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self.accept(data, sender[0] if sender else None)
            except Exception:   # Any packet that breaks reading is unreadable; the receiver never dies of one.
                with self._lock:
                    self.unreadable += 1

    def accept(self, data, sender=None, now=None):
        """One packet's bytes, as the thread receives them (tests feed packets here)."""
        stamp = time.monotonic() if now is None else now
        if self._capfile_writer is not None:
            try:
                self._capfile_writer.write(time.monotonic_ns(), self.format or "stream", data, sender=str(sender or ""))
            except Exception:
                pass
        with self._lock:
            if sender is not None and self.pinned is not None and sender != self.pinned:
                self.other, self.others = sender, self.others + 1   # Another device on the network: left out.
                return
        if self._decoder is not None:
            kind, values, pose = self._decoder(data, self._units)
        else:
            kind, values, pose = read_packet_full(data, self._units)
        with self._lock:
            if values is None and not pose:
                self.unreadable += 1
                return
            if sender is not None and self.pinned is None:
                self.pinned = sender
            if values:
                self._values.update(values)
            if pose:
                if "vmc_bones" in pose:
                    dst = self._pose.setdefault("vmc_bones", {})
                    for bk, bv in pose["vmc_bones"].items():
                        if bk in dst or len(dst) < _MAX_VMC_BONES:
                            dst[bk] = bv
                for pk, pv in pose.items():
                    if pk != "vmc_bones" and (pk in _POSE_KEY_SET or pk == "bone_space"):
                        self._pose[pk] = pv
            self._frame += 1
            self.packets += 1
            self.format, self.sender, self.last = kind, sender, stamp
            if self._recording is not None and values:
                self._keep(stamp, values)

    def ingest_dict(self, shapes, pose=None, sender="webcam", now=None):
        """Ingest pre-parsed blendshapes and pose directly without JSON serialization round-trip."""
        stamp = time.monotonic() if now is None else now
        clean_s = {}
        for k, v in (shapes or {}).items():
            sh = canonical(str(k))
            if sh is not None and isinstance(v, (int, float)) and not isinstance(v, bool):
                cv = _clamp(v)
                if cv is not None:
                    clean_s[sh] = cv
        clean_p = {}
        for k, v in (pose or {}).items():
            sk = str(k)
            if sk in _POSE_KEY_SET and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                clean_p[sk] = float(v)
        if not clean_s and not clean_p:
            return
        with self._lock:
            if sender is not None and self.pinned is not None and sender != self.pinned:
                self.other, self.others = sender, self.others + 1
                return
            if sender is not None and self.pinned is None:
                self.pinned = sender
            if clean_s:
                self._values.update(clean_s)
            if clean_p:
                self._pose.update(clean_p)
            self._frame += 1
            self.packets += 1
            self.format, self.sender, self.last = "JSON", sender, stamp
            if self._recording is not None and clean_s:
                self._keep(stamp, clean_s)

    def _keep(self, stamp, values):
        times, rows, count = self._recording
        if count >= MAX_RECORDED:
            return
        if count == len(times):   # Grown by doubling: memory follows what arrived, up to MAX_RECORDED rows.
            size = min(MAX_RECORDED, max(256, 2 * len(times)))
            times = np.concatenate([times, np.zeros(size - len(times))])
            rows = np.concatenate([rows, np.full((size - len(rows), len(SHAPES)), np.nan, np.float32)])
        times[count] = stamp
        for shape, value in values.items():
            rows[count, COLUMN[shape]] = value
        self._recording = (times, rows, count + 1)

    def switch(self, sender=None):
        """Drive from ``sender`` from now on: the other device the card showed the person (default: the last other
        one). Its units are its own, decided again from its frames (v5 break-it review, N8)."""
        with self._lock:
            chosen = sender if sender is not None else self.other
            if chosen is not None and chosen != self.pinned:
                self.pinned, self.other, self.others = chosen, None, 0
                self._units = {"percent": None}

    def latest(self):
        """(frame number, {shape: value}): the number grows with each readable packet."""
        with self._lock:
            return self._frame, dict(self._values)

    def latest_pose(self):
        """(frame number, pose_dict): latest Live Link head/eye rotations and VMC bone transforms."""
        with self._lock:
            out = dict(self._pose)
            if "vmc_bones" in out:
                out["vmc_bones"] = dict(out["vmc_bones"])
            return self._frame, out

    def status(self, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            return {"port": self.port, "packets": self.packets, "unreadable": self.unreadable, "format": self.format,
                    "sender": self.sender, "since": None if self.last is None else now - self.last,
                    "recording": self._recording is not None,
                    "recorded": self._recording[2] if self._recording is not None else 0,
                    "full": self._recording is not None and self._recording[2] >= MAX_RECORDED,
                    "seconds": float(self._recording[0][self._recording[2] - 1] - self._recording[0][0])
                    if self._recording is not None and self._recording[2] > 1 else 0.0,
                    "pinned": self.pinned, "other": self.other, "others": self.others,
                    "running": self.running, "host": self.host,
                    "last_error": str(self._units.get("last_error") or "")}

    def record(self):
        """Start keeping incoming frames; returns False and preserves the active take when already recording."""
        with self._lock:
            if self._recording is not None:
                return False
            self._recording = (np.zeros(0), np.zeros((0, len(SHAPES)), np.float32), 0)
            return True

    def resume(self, frames):
        """Records on with ``frames`` (``stop_recording``'s (times, rows)) back in front: a take that could not be
        keyed is never lost (v9 break-it review, N6)."""
        times, rows = frames
        with self._lock:
            later = self._recording
            if later is not None:
                count = later[2]
                times = np.concatenate([times, later[0][:count]])
                rows = np.concatenate([rows, later[1][:count]])
            self._recording = (np.array(times, dtype=np.float64), np.array(rows, dtype=np.float32), len(times))

    def stop_recording(self):
        """The frames recorded since ``record`` (and the recording ends): (times, rows), rows float32 per ``SHAPES``
        with NaN where a frame did not send that shape."""
        with self._lock:
            found, self._recording = self._recording, None
        if found is None:
            return np.zeros(0), np.zeros((0, len(SHAPES)), np.float32)
        times, rows, count = found
        return times[:count].copy(), rows[:count].copy()


def take(frames):
    """A ``face_rig_capture.Take`` of recorded frames (``stop_recording``'s (times, rows), or a list of
    (time, {shape: value})): times from the first, each shape's value held from the frame that last sent it (a shape
    no frame sent is left out). None for fewer than two frames. Vectorised: an hour at 120 per second is quick."""
    if isinstance(frames, tuple) and len(frames) == 2 and isinstance(frames[0], np.ndarray):
        times, rows = frames
    else:
        times = np.array([stamp for stamp, _values in frames], float)
        rows = np.full((len(frames), len(SHAPES)), np.nan, np.float32)
        for k, (_stamp, values) in enumerate(frames):
            for shape, value in values.items():
                rows[k, COLUMN[shape]] = value
    if len(times) < 2:
        return None
    keep = np.concatenate([[True], np.diff(times) > 1e-6])   # Packets read in the same instant: the first stands.
    times, rows = times[keep], rows[keep]
    if len(times) < 2:
        return None
    times = times - times[0]
    sent = np.isfinite(rows)
    index = np.where(sent, np.arange(len(rows))[:, None], -1)
    held = np.maximum.accumulate(index, axis=0)   # Per shape: the last row that sent it, at or before each row.
    first = np.argmax(sent, axis=0)   # Before a shape's first value, that first value stands.
    held = np.where(held >= 0, held, first[None, :])
    filled = np.take_along_axis(rows, held, axis=0).astype(float)
    values = {shape: filled[:, k] for k, shape in enumerate(SHAPES) if sent[:, k].any()}
    step = float(np.median(np.diff(times)))
    return Take(times, values, 1.0 / step if step > 0 else 0.0, [])
