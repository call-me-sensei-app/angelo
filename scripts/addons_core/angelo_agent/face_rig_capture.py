# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face capture: a recorded face-tracking take read into per-shape curves (doc/angelo/face_expressions.rst). No
Blender, no numpy needed by callers (numpy inside).

Reads comma-separated takes whose columns are named after ARKit's shapes, in any spelling ``face_rig_spec.canonical``
reads (``EyeBlinkLeft``, ``eyeBlink_L``...), with time from either

* a ``Timecode`` column ``HH:MM:SS:FF`` or ``HH:MM:SS:FF.fff`` (frames at the take's rate, counted from the first
  row; the rate is read from the frame numbers' range when the take is at least a second long, else passed), or
* a seconds column (``time``, ``seconds``, ``timestamp``, ``t``), or a frame column (``frame``) at a passed rate.

Values are read as 0..1 strengths and clamped. ``curves`` turns a take into keys on the scene's frames: resampled to
whole frames, optionally smoothed (a Gaussian over time, so no lag), scaled by a strength per shape and thinned to the
keys a straight line between neighbours cannot stand in for. Columns that are not shapes (head and eye angles, counts)
are reported, not guessed at.
"""

import csv
import io
import math

import numpy as np

from .display_text import Text
from .face_rig_spec import canonical
from .ui_text import n_

RATES = (24.0, 25.0, 30.0, 48.0, 50.0, 60.0, 90.0, 100.0, 120.0)
TIME_COLUMNS = ("time", "seconds", "timestamp", "t", "times", "timesec")
FRAME_COLUMNS = ("frame", "frames", "framenumber")
MAX_ROWS = 2_000_000
MAX_BYTES = 256 * 1024 * 1024
MAX_SECONDS = 60 * 60   # A take lasts at most an hour (Live keeps as much): a longer one is a misread time column.
ROW_RATES = (1.0, 1000.0)   # Rows per second a face tracker writes; outside this the time column is in other units.
GAP = 100.0   # Median row steps: a step this long BACK in time is a broken row; forward it is a pause, held.
DAY = 24 * 60 * 60


class CaptureError(ValueError):
    pass


def _key(name):
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _timecode(text):
    parts = text.strip().split(":")
    if len(parts) != 4:
        raise CaptureError(Text(n_("A timecode must read HH:MM:SS:FF, not {text}"), text=repr(text[:40])))
    hours, minutes, seconds = (int(x) for x in parts[:3])
    frames = float(parts[3])
    return hours * 3600 + minutes * 60 + seconds, frames


class Take:
    """A read take: ``times`` in seconds from its first row, ``values`` {shape: array}, ``rate`` the rows' rate."""

    def __init__(self, times, values, rate, ignored):
        self.times, self.values, self.rate, self.ignored = times, values, rate, ignored

    @property
    def duration(self):
        return float(self.times[-1] - self.times[0]) if len(self.times) else 0.0


def read(text, rate=None):
    """A ``Take`` from the take's text; ``rate`` (rows per second) when the time column is in frames or the timecode
    rate cannot be read from the take."""
    if len(text) > MAX_BYTES:
        raise CaptureError(Text(n_("The take is larger than {size} MB"), size=MAX_BYTES // (1024 * 1024)))
    rows = csv.reader(io.StringIO(text))
    try:
        header = next(rows)
    except StopIteration:
        raise CaptureError(Text(n_("The take is empty"))) from None
    header = [h.strip() for h in header]
    keys = [_key(h) for h in header]
    shapes, ignored = {}, []
    time_col = frame_col = code_col = None
    for index, (name, key) in enumerate(zip(header, keys)):
        shape = canonical(name)
        if key == "timecode":
            code_col = index
        elif key in TIME_COLUMNS:
            time_col = index
        elif key in FRAME_COLUMNS:
            frame_col = index
        elif shape is not None and shape not in shapes:
            shapes[shape] = index
        elif name:
            ignored.append(name)
    if not shapes:
        raise CaptureError(Text(n_("No column is named after a face shape (eyeBlinkLeft, jawOpen...)")))
    if code_col is None and time_col is None and frame_col is None:
        raise CaptureError(Text(n_("No time column: Timecode, time (seconds) or frame")))
    data, stamps, lines = {s: [] for s in shapes}, [], []
    for line_no, row in enumerate(rows, start=2):
        if not row or not any(cell.strip() for cell in row):
            continue
        if len(stamps) >= MAX_ROWS:
            raise CaptureError(Text(n_("The take has more than {rows} rows"), rows=MAX_ROWS))
        try:
            if code_col is not None:
                stamps.append(_timecode(row[code_col]))
            elif time_col is not None:
                stamps.append(float(row[time_col]))
            else:
                stamps.append(float(row[frame_col]))
            lines.append(line_no)   # The file's own line, blank lines counted (v9 break-it review, N5).
            for shape, index in shapes.items():
                value = float(row[index]) if index < len(row) and row[index].strip() else math.nan
                data[shape].append(value)
        except (ValueError, IndexError) as error:
            raise CaptureError(Text(n_("Row {row} cannot be read"), row=line_no)) from None
    if len(stamps) < 2:
        raise CaptureError(Text(n_("The take needs at least two rows")))
    if code_col is not None:
        whole = np.array([s for s, _ in stamps], float)
        # A take across midnight: its clock runs back a day, so each turn adds one (in the rows' own order).
        whole = whole + DAY * np.concatenate([[0], np.cumsum(np.diff(whole) < -DAY / 2)])
        frames = np.array([f for _, f in stamps], float)
        if rate is None:
            longest = whole.max() - whole.min()
            if longest < 1.0:
                raise CaptureError(Text(n_("The take is under a second: pass its frame rate")))
            rate = min(RATES, key=lambda r: abs(r - (math.floor(frames.max()) + 1.0)))
        times = whole + frames / rate
    elif time_col is not None:
        times = np.array(stamps, float)
        if rate is None:
            step = float(np.median(np.diff(times)))
            rate = 1.0 / step if step > 0 else 0.0
    else:
        if rate is None:
            raise CaptureError(Text(n_("The take's time is in frames: pass its frame rate")))
        times = np.array(stamps, float) / rate
    if not np.all(np.isfinite(times)):
        raise CaptureError(Text(n_("The take's times are not all numbers")))
    _check_times(times, rate, header[time_col] if time_col is not None else None, lines)
    order = np.argsort(times, kind="stable")
    times = times[order] - times[order][0]
    keep = np.concatenate([[True], np.diff(times) > 1e-9])   # A repeated time keeps its first row.
    values = {}
    for shape, column in data.items():
        v = np.asarray(column, float)[order][keep]
        good = np.isfinite(v)
        if not good.any():
            continue
        v = np.interp(np.arange(len(v)), np.flatnonzero(good), v[good])
        values[shape] = np.clip(v, 0.0, 1.0)
    times, values = hold_pauses(times[keep], values, np.asarray(lines)[order][keep])
    return Take(times, values, float(rate), ignored)


def hold_pauses(times, values, lines=None):
    """A pause (a step over ``GAP`` median steps; shorter steps blend) holds the last values until the row after it,
    never blends across it (a tracker that lost the face kept its last frame; v7 break-it review, N4). A single row cut
    off by a pause at either end of the take, the first or the last, is a broken row (a stray time), refused naming
    its file line (``lines``; none for a live recording, which is never refused); a single row between two pauses is
    a face seen for one frame, kept (v9 break-it review, N4)."""
    steps = np.diff(times)
    if not len(steps):
        return times, values
    step = float(np.median(steps))
    gaps = np.flatnonzero(steps > GAP * step) if step > 0.0 else np.zeros(0, int)
    if lines is not None and len(gaps):
        for row, gap in ((0, gaps[0]), (len(times) - 1, gaps[-1])):
            if (row == 0 and gap == 0) or (row == len(times) - 1 and gap == len(times) - 2):
                raise CaptureError(Text(n_("Row {row} stands alone, {seconds} s from the rest of the take: a broken "
                                           "row"), row=int(lines[row]), seconds="%g" % float(steps[gap])))
    if not len(gaps):
        return times, values
    held = times[gaps + 1] - step   # One step before the row after each pause: the last values, held.
    times = np.insert(times, gaps + 1, held)
    return times, {shape: np.insert(v, gaps + 1, v[gaps]) for shape, v in values.items()}


def _check_times(times, rate, column, lines):
    """Refuses times that cannot be a face tracker's, naming what was found: a step per row no tracker writes (a
    column in milliseconds reads 1000 times too long), a broken row out of order with its neighbours, or a take past
    ``MAX_SECONDS``. A long step forward is a pause (trackers that log only while they see a face write those): the
    values are held across it (``_hold_pauses``)."""
    steps = np.abs(np.diff(times))
    step = float(np.median(steps))
    if column is not None and step > 0.0:
        rows_per_second = 1.0 / step
        if not ROW_RATES[0] <= rows_per_second <= ROW_RATES[1]:
            raise CaptureError(Text(n_("The {column} column steps {step} per row, so it is not in seconds (in "
                                       "milliseconds?): convert it, or use a frame column and pass the rate"),
                                    column=column, step="%g" % step))
        if rate is not None and not 0.1 <= rows_per_second / rate <= 10.0:
            raise CaptureError(Text(n_("The {column} column gives {found} rows per second, not the {rate} passed"),
                                    column=column, found="%.3g" % rows_per_second, rate="%g" % rate))
    signed = np.diff(times)
    back = np.flatnonzero(signed < -GAP * step) if step > 0.0 else ()
    if len(back):
        i = int(back[0])
        spike = i > 0 and signed[i - 1] > GAP * step   # A row far ahead of both neighbours, else one far behind.
        row = int(lines[i if spike else i + 1])   # The file's own line.
        raise CaptureError(Text(n_("Row {row}'s time is {seconds} s out of order with the rows around it: a broken "
                                   "row"), row=row, seconds="%g" % float(-signed[i])))
    if float(times.max() - times.min()) > MAX_SECONDS:
        raise CaptureError(Text(n_("The take lasts {hours} hours: a take is at most an hour"),
                                hours="%.1f" % (float(times.max() - times.min()) / 3600.0)))


def _smooth(values, sigma_frames):
    if sigma_frames <= 0.0 or len(values) < 3:
        return values
    radius = int(math.ceil(3.0 * sigma_frames))
    x = np.arange(-radius, radius + 1, dtype=float)
    kernel = np.exp(-0.5 * (x / sigma_frames) ** 2)
    kernel /= kernel.sum()
    padded = np.pad(values, radius, mode="edge")
    return np.convolve(padded, kernel, mode="valid")


def _thin(frames, values, tolerance):
    """Keys a straight line between the kept neighbours cannot stand in for (within ``tolerance``)."""
    if tolerance <= 0.0 or len(frames) <= 2:
        return frames, values
    keep = np.zeros(len(frames), dtype=bool)
    keep[[0, -1]] = True
    stack = [(0, len(frames) - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi - lo < 2:
            continue
        inner = np.arange(lo + 1, hi)
        line = values[lo] + (values[hi] - values[lo]) * (frames[inner] - frames[lo]) / (frames[hi] - frames[lo])
        error = np.abs(values[inner] - line)
        worst = int(np.argmax(error))
        if error[worst] > tolerance:
            middle = int(inner[worst])
            keep[middle] = True
            stack += [(lo, middle), (middle, hi)]
    return frames[keep], values[keep]


def curves(
    take,
    scene_rate,
    start_frame=1.0,
    smoothing=0.0,
    strength=None,
    tolerance=0.002,
    shapes=None,
    smoothing_mode="GAUSSIAN",
):
    """{shape: (frames, values)} on the scene's whole frames from ``start_frame``; ``smoothing`` in seconds,
    ``strength`` {shape: gain} (1 by default), ``shapes`` a subset to keep, ``smoothing_mode`` in
    ``"GAUSSIAN"`` (uniform zero-phase), ``"ADAPTIVE"`` (blink/mouth-preserving zero-phase), or ``"NONE"``."""
    if scene_rate <= 0.0:
        raise CaptureError(Text(n_("The scene's frame rate must be positive")))
    count = int(math.floor(take.duration * scene_rate + 1e-6)) + 1
    local = np.arange(count, dtype=float)
    sample_times = local / scene_rate
    mode = str(smoothing_mode or "GAUSSIAN").strip().upper()

    selected = {
        shape: np.asarray(values, dtype=np.float64)
        for shape, values in take.values.items()
        if shapes is None or shape in shapes
    }

    if mode == "ADAPTIVE" and smoothing > 0.0 and selected:
        from .studios.mocap_studio.solve.face_smooth import _is_primary_blink, stabilize_face_curves

        # Smooth at native take rate BEFORE downsampling so 60->30 fps decimation never drops a fast blink
        native_n = len(take.times)
        if native_n >= 3:
            dt = np.diff(take.times)
            pos_dt = dt[dt > 1e-6]
            src_rate = float(take.rate) if (take.rate and take.rate > 0.0) else (
                float(1.0 / np.median(pos_dt)) if len(pos_dt) else float(scene_rate)
            )
            src_rate = float(np.clip(src_rate, 1.0, 240.0))
            # Strictly continuous, monotonic mapping from smoothing seconds -> adaptive preset/strength
            if smoothing <= 0.025:
                s_val = float(np.clip(smoothing / 0.02, 0.0, 1.0))
                smoothed_native, _stats = stabilize_face_curves(
                    selected, fps=src_rate, preset="ADAPTIVE", strength=s_val, clamp_unit=False,
                )
            else:
                # Smoothly blend ADAPTIVE -> STRONG as smoothing increases from 0.025s to 0.06s
                alpha = float(np.clip((smoothing - 0.025) / 0.035, 0.0, 1.0))
                a_curves, _ = stabilize_face_curves(
                    selected, fps=src_rate, preset="ADAPTIVE", strength=1.0, clamp_unit=False,
                )
                s_curves, _ = stabilize_face_curves(
                    selected, fps=src_rate, preset="STRONG", strength=1.0, clamp_unit=False,
                )
                smoothed_native = {
                    k: (1.0 - alpha) * a_curves[k] + alpha * s_curves[k] for k in selected
                }
        else:
            smoothed_native = selected

        resampled = {}
        half_dt = 0.5 / float(scene_rate)
        downsampling = bool(native_n >= 3 and len(take.times) > count * 1.2)
        for shape, vals in smoothed_native.items():
            rv = np.interp(sample_times, take.times, vals)
            # Peak-preserving downsampling for primary blink channels so 1-source-frame 60fps blinks stay crisp at 30fps
            if downsampling and _is_primary_blink(shape) is not None:
                hi_idx = np.flatnonzero(vals >= 0.35)
                for idx in hi_idx:
                    v_src = float(vals[idx])
                    left_ok = (idx == 0) or (v_src >= float(vals[idx - 1]) - 1e-6)
                    right_ok = (idx == native_n - 1) or (v_src > float(vals[idx + 1]) - 1e-6)
                    if left_ok and right_ok:
                        t_pk = float(take.times[idx])
                        k_near = int(round(t_pk * scene_rate))
                        if 0 <= k_near < count and abs(t_pk - sample_times[k_near]) <= half_dt + 1e-6:
                            if v_src > rv[k_near]:
                                rv[k_near] = v_src
            resampled[shape] = rv
    else:
        resampled = {shape: np.interp(sample_times, take.times, values) for shape, values in selected.items()}
        if mode != "NONE" and smoothing > 0.0:
            for shape, v in resampled.items():
                resampled[shape] = _smooth(v, smoothing * scene_rate)

    out = {}
    for shape, v in resampled.items():
        gain = (strength or {}).get(shape, 1.0)
        v = np.clip(v * gain, 0.0, 1.0)
        out[shape] = _thin(local + start_frame, v, tolerance)
    return out
