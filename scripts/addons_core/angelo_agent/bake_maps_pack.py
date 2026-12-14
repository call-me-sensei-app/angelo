# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""From baked arrays to a texture set's files: weights, alpha, emission and height ranges, and packing. numpy only.

A bake leaves one float array per channel (``bake_maps_graph`` sums, see there).
``finish`` turns the sums into the channels a texture set holds:

* base colour, metallic and roughness are divided by the BSDF weight where it is
  not one everywhere (a Mix Shader with a Transparent BSDF, an Add Shader of two
  BSDFs); a texel with no BSDF at all gets the channel's default;
* alpha is one minus the transparent weight;
* emission above 1 in an 8- or 16-bit file is stored divided by its largest value,
  which becomes the baked material's Emission Strength (``facts["emission_strength"]``);
* height (scene units) is stored from 0 to 1 over its own range in a PNG, with the
  Displacement node's midlevel and scale that give the original values back;
* a lighting or node map (``bake_maps_extra``) outside 0 to 1 in an 8- or 16-bit
  file is stored over its range (``stored_range``), whose ``offset`` and ``scale``
  give it back (``facts["stored"]``: ``stored * scale + offset``, after the sRGB
  decode of a colour file).

``compose`` packs the channels into one file's pixels per ``bake_maps_spec.files``.
"""

import numpy

from . import bake_maps_extra as extra
from .bake_maps_spec import LAYERS, MESH_CHANNELS, default_of, width_of

EPSILON = 1e-6


def _reduce_max(values, default=0.0):
    """Order-independent max over per-tile NumPy extrema (propagating NaN identically regardless of UDIM order)."""
    if not values:
        return default
    return float(numpy.max(numpy.asarray(values, dtype=numpy.float64)))


def _reduce_min(values, default=0.0):
    """Order-independent min over per-tile NumPy extrema (propagating NaN identically regardless of UDIM order)."""
    if not values:
        return default
    return float(numpy.min(numpy.asarray(values, dtype=numpy.float64)))


def _array(value, shape, width):
    """A channel's array: a baked one as it is, a constant (an RGB tuple or a float) filled."""
    if isinstance(value, numpy.ndarray):
        return value
    rgb = value if isinstance(value, (tuple, list)) else (value, value, value)
    filled = numpy.empty((*shape, width), dtype=numpy.float32)
    filled[...] = numpy.asarray(rgb[:width], dtype=numpy.float32)
    return filled


def finish(sums, shape, image_format):
    """``(channels, facts)``: the set's channels from the baked or folded sums. A baked sum is an ``(h, w, k)``
    array or a multi-tile ``[(tile, array), ...]`` list (avoiding cross-tile concatenation), a folded one an RGB
    tuple; a channel stays a tuple when everything it is made from is one. The sums are taken out of ``sums`` as
    they are used, so an array the caller no longer holds is freed once its channel is made."""
    channels, facts = {}, {}
    weight = sums.pop("WEIGHT", (1.0, 1.0, 1.0))
    if isinstance(weight, list):
        max_dev = _reduce_max([float(numpy.abs(a[..., :1] - 1.0).max(initial=0.0)) for _t, a in weight], default=0.0)
        weight = (1.0, 1.0, 1.0) if max_dev <= 1e-4 else [(t, a[..., :1]) for t, a in weight]
    elif isinstance(weight, numpy.ndarray):
        weight = weight[..., :1]
        if float(numpy.abs(weight - 1.0).max(initial=0.0)) <= 1e-4:
            weight = (1.0, 1.0, 1.0)
    for channel in ("BASE_COLOR", "METALLIC", "ROUGHNESS", *LAYERS):   # Weighted sums over the BSDFs' share.
        if channel in sums:
            channels[channel] = _divide(sums.pop(channel), weight, channel, shape)
    del weight
    if "TRANSPARENCY" in sums:
        transparency = sums.pop("TRANSPARENCY")
        if isinstance(transparency, list):
            out_tiles = []
            while transparency:
                t, arr = transparency.pop(0)
                alpha = numpy.subtract(1.0, arr[..., :1], dtype=numpy.float32)
                out_tiles.append((t, numpy.clip(alpha, 0.0, 1.0, out=alpha)))
            channels["ALPHA"] = out_tiles
        elif isinstance(transparency, numpy.ndarray):
            alpha = numpy.subtract(1.0, transparency[..., :1], dtype=numpy.float32)
            channels["ALPHA"] = numpy.clip(alpha, 0.0, 1.0, out=alpha)
        else:
            channels["ALPHA"] = (min(1.0, max(0.0, 1.0 - transparency[0])),) * 3
    if "EMISSION" in sums:
        emission = sums.pop("EMISSION")
        if isinstance(emission, list):
            peak = _reduce_max([float(numpy.max(a)) for _t, a in emission], default=0.0)
            if image_format != "OPEN_EXR" and peak > 1.0:
                facts["emission_strength"] = round(peak, 6)
                out_tiles = []
                while emission:
                    t, arr = emission.pop(0)
                    out_tiles.append((t, numpy.divide(arr, peak, dtype=numpy.float32)))
                emission = out_tiles
        else:
            peak = float(numpy.max(emission)) if isinstance(emission, numpy.ndarray) else max(emission)
            if image_format != "OPEN_EXR" and peak > 1.0:
                facts["emission_strength"] = round(peak, 6)
                emission = numpy.divide(emission, peak, dtype=numpy.float32) if isinstance(
                    emission, numpy.ndarray) else tuple(v / peak for v in emission)
        channels["EMISSION"] = emission
    if "HEIGHT" in sums:
        channels["HEIGHT"], facts["height"] = _height(sums.pop("HEIGHT"), image_format)
    for channel in ("NORMAL", "AO", *MESH_CHANNELS):   # As baked (a mesh map's sum is its channel).
        if channel in sums:
            channels[channel] = sums.pop(channel)
    for channel in extra.order(list(sums)):   # Lighting and node maps: as baked, over their range in a PNG.
        channels[channel], stored = stored_range(sums.pop(channel), image_format)
        if stored:
            facts.setdefault("stored", {})[extra.file_name(channel)] = stored
    return {channel: _own(value) for channel, value in channels.items()}, facts


def _scale_stored_array(array, low, span):
    """Scale a finite float32 array over ``[low, low + span]`` using float64 intermediates in chunks."""
    stored = numpy.empty(array.shape, dtype=numpy.float32)
    with numpy.nditer([array, stored], flags=["external_loop", "buffered"],
                      op_flags=[["readonly"], ["writeonly"]]) as chunks:
        for source, dest in chunks:
            offset = numpy.subtract(source, low, dtype=numpy.float64)
            numpy.divide(offset, span, out=dest)
    return stored


def stored_range(value, image_format):
    """A lighting or node map as an 8- or 16-bit file holds it: as it is within 0 to 1, else over its range from
    ``min(0, lowest)`` to ``max(1, highest)``, with ``{"offset", "scale"}`` that give it back (``stored * scale +
    offset``); OpenEXR keeps every value, so None there. A light map above 1 is so stored divided by its peak."""
    if image_format == "OPEN_EXR":
        return value, None
    if isinstance(value, list):
        low = _reduce_min([float(a.min(initial=0.0)) for _t, a in value], default=0.0)
        high = _reduce_max([float(a.max(initial=0.0)) for _t, a in value], default=0.0)
    elif isinstance(value, numpy.ndarray):
        low, high = float(value.min(initial=0.0)), float(value.max(initial=0.0))
    else:
        low, high = float(min(value)), float(max(value))
    low, high = min(0.0, low), max(1.0, high)
    if low >= -EPSILON and high <= 1.0 + EPSILON:
        return value, None
    span = high - low
    if isinstance(value, list):
        stored = []
        while value:
            t, arr = value.pop(0)
            stored.append((t, _scale_stored_array(arr, low, span)))
    elif isinstance(value, numpy.ndarray):
        # A finite float32 image can have a range wider than float32. Keep the wider intermediate in chunks.
        stored = _scale_stored_array(value, low, span)
    else:
        stored = tuple((float(v) - low) / span for v in value)
    return stored, {"offset": low, "scale": span}   # Unrounded: the receipt gives the values back as stored.


def _own(value):
    """A channel that is part of a packed bake's array (a view of one component) as an array of its own, so the
    packed array is freed once every channel of it is made."""
    if isinstance(value, list):
        return [(t, _own(a)) for t, a in value]
    if isinstance(value, numpy.ndarray) and isinstance(value.base, numpy.ndarray) and value.base.nbytes > value.nbytes:
        return value.copy()
    return value


def _divide(value, weight, channel, shape):
    """A weighted sum divided by the BSDF weight; where no BSDF covers a texel, the channel's default."""
    if isinstance(weight, tuple):
        w = weight[0]
        if abs(w - 1.0) <= 1e-6:
            return value
        if w <= EPSILON:
            return (default_of(channel),) * 3
        if isinstance(value, list):
            out = []
            while value:
                t, arr = value.pop(0)
                out.append((t, numpy.divide(arr, w, dtype=numpy.float32)))
            return out
        return numpy.divide(value, w, dtype=numpy.float32) if isinstance(value, numpy.ndarray) else tuple(
            v / w for v in value)
    if isinstance(weight, list):
        if isinstance(value, list):
            out = []
            for idx in range(len(weight)):
                t, va = value[idx]
                value[idx] = (t, None)   # Free source tile as soon as its divided tile is built.
                wa = weight[idx][1]
                out.append((t, _divide(va, wa, channel, wa.shape[:2])))
            return out
        return [(t, _divide(value, wa, channel, wa.shape[:2])) for t, wa in weight]
    covered = weight > EPSILON
    divided = numpy.divide(_array(value, shape, width_of(channel)), numpy.where(covered, weight, numpy.float32(1.0)),
                           dtype=numpy.float32)
    numpy.copyto(divided, numpy.float32(default_of(channel)), where=~covered)
    return divided


def _height(value, image_format):
    """Height in scene units as stored, and the Displacement settings (midlevel, scale) that give it back:
    ``(stored - midlevel) * scale``. OpenEXR keeps the values; a PNG spans 0 to 1 over their range. A height that
    is one value everywhere (a constant, or a flat array) keeps it: stored 1 with midlevel 0 and that value as the
    scale, so a constant offset is never lost (0 stays 0.5 with no scale)."""
    if isinstance(value, list):
        low = _reduce_min([float(a.min()) for _t, a in value])
        high = _reduce_max([float(a.max()) for _t, a in value])
        if high - low > EPSILON:
            if image_format == "OPEN_EXR":
                return value, {"midlevel": 0.0, "scale": 1.0}
            span = high - low
            out = []
            while value:
                t, arr = value.pop(0)
                stored = numpy.subtract(arr, low, dtype=numpy.float32)
                stored /= span
                out.append((t, stored))
            return out, {"midlevel": round(-low / span, 6), "scale": round(span, 6)}
        constant = (low + high) / 2.0
    elif isinstance(value, numpy.ndarray):
        low, high = float(value.min()), float(value.max())
        if high - low > EPSILON:
            if image_format == "OPEN_EXR":
                return value, {"midlevel": 0.0, "scale": 1.0}
            span = high - low
            stored = numpy.subtract(value, low, dtype=numpy.float32)
            stored /= span
            return stored, {"midlevel": round(-low / span, 6), "scale": round(span, 6)}
        constant = (low + high) / 2.0
    else:
        constant = float(value[0])
    if image_format == "OPEN_EXR":
        return (constant,) * 3, {"midlevel": 0.0, "scale": 1.0}
    if abs(constant) <= EPSILON:
        return (0.5, 0.5, 0.5), {"midlevel": 0.5, "scale": 0.0}
    return (1.0, 1.0, 1.0), {"midlevel": 0.0, "scale": round(constant, 6)}


def _component(channels, slot, rows, tile_index=None, bottom=0):
    """One component of a file (``bake_maps_spec`` slot) over ``rows`` (lo, hi): an ``(h, w)`` view or a float."""
    if not isinstance(slot, tuple):
        return float(slot)
    channel, index, _transform = slot
    value = channels.get(channel, default_of(channel))
    if isinstance(value, list):
        arr = value[tile_index][1]
        return arr[rows[0]:rows[1], :, min(index, arr.shape[-1] - 1)]
    if isinstance(value, numpy.ndarray):
        return value[bottom + rows[0]:bottom + rows[1], :, min(index, value.shape[-1] - 1)]
    rgb = value if isinstance(value, (tuple, list)) else (value, value, value)
    return float(rgb[min(index, len(rgb) - 1)])


def compose(channels, slots, shape, rows=None, *, tile_index=None, bottom=0):
    """The ``(h, w, len(slots))`` float32 pixels of one file, or of its rows ``rows`` (lo, hi), row 0 at the bottom:
    written straight into one array, so a band costs only its own pixels."""
    lo, hi = rows or (0, shape[0])
    pixels = numpy.empty((hi - lo, shape[1], len(slots)), dtype=numpy.float32)
    for position, slot in enumerate(slots):
        plane = pixels[..., position]
        plane[...] = _component(channels, slot, (lo, hi), tile_index=tile_index, bottom=bottom)
        if isinstance(slot, tuple) and slot[2] in {"invert", "flip"}:
            numpy.subtract(1.0, plane, out=plane)
    return pixels


def constant_of(values):
    """The one constant all ``values`` share (an RGB tuple), or None when they differ or any is not constant."""
    first = None
    for value in values:
        if not isinstance(value, tuple):
            return None
        if first is None:
            first = value
        elif any(abs(a - b) > 1e-6 for a, b in zip(first, value)):
            return None
    return first


def fill_missed_texels(values, wrote, radius, *, backface_normal=False, neutral=None):
    """Smoothly inpaint missed high-to-low ray texels in ``values`` in-place from 8-connected valid neighbours.

    When ``backface_normal`` is True (tangent-space normal bake from sources), texels with inverted or extreme
    grazing tangent Z (``B < 0.62``, i.e. >76 deg cross-wall/backface hits) are treated as invalid and smoothly
    inpainted (and re-normalized to unit tangent vectors) from valid front-facing neighbours.
    Leaves ``wrote`` unmodified so callers retain exact hit masks for atlas merging.
    """
    steps = int(radius)
    if steps <= 0 or not values.size or not wrote.any():
        return values
    valid, bad = wrote, None
    if backface_normal and values.ndim == 3 and values.shape[2] >= 3:
        bad = wrote & (values[..., 2] < 0.62)
        if bad.any() and (wrote & (~bad)).any():
            valid = wrote & (~bad)
            if neutral is not None:
                values[bad] = neutral
        else:
            bad = None
    if valid.all():
        return values
    filled = valid.copy()
    adj = numpy.empty_like(filled)
    height, width = filled.shape
    offsets = ((-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
               (-1, -1, 0.7), (-1, 1, 0.7), (1, -1, 0.7), (1, 1, 0.7))
    for _ in range(steps):
        adj.fill(False)
        adj[1:, :] |= filled[:-1, :]
        adj[:-1, :] |= filled[1:, :]
        adj[:, 1:] |= filled[:, :-1]
        adj[:, :-1] |= filled[:, 1:]
        adj[1:, 1:] |= filled[:-1, :-1]
        adj[1:, :-1] |= filled[:-1, 1:]
        adj[:-1, 1:] |= filled[1:, :-1]
        adj[:-1, :-1] |= filled[1:, 1:]
        rr, cc = numpy.nonzero(adj & (~filled))
        if not len(rr):
            break
        acc = numpy.zeros((len(rr), values.shape[2]), dtype=numpy.float32)
        cnt = numpy.zeros(len(rr), dtype=numpy.float32)
        for dr, dc, wt in offsets:
            nr, nc = rr + dr, cc + dc
            ok = (nr >= 0) & (nr < height) & (nc >= 0) & (nc < width)
            if not ok.any():
                continue
            idx = numpy.flatnonzero(ok)
            hit = filled[nr[idx], nc[idx]]
            if hit.any():
                hi = idx[hit]
                acc[hi] += wt * values[nr[hi], nc[hi]]
                cnt[hi] += wt
        values[rr, cc] = acc / numpy.maximum(cnt, numpy.float32(1e-6))[:, None]
        filled[rr, cc] = True
    if bad is not None:
        vec = values[bad, :3] * numpy.float32(2.0) - numpy.float32(1.0)
        nrm = numpy.sqrt(numpy.sum(vec * vec, axis=-1, keepdims=True))
        vec = numpy.where(nrm > 1e-6, vec / numpy.maximum(nrm, numpy.float32(1e-6)),
                          numpy.asarray([0.0, 0.0, 1.0], dtype=numpy.float32))
        values[bad, :3] = vec * numpy.float32(0.5) + numpy.float32(0.5)
    return values
