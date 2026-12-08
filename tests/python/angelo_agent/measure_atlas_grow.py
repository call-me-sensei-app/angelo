# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Peak memory of ``bake_maps_atlas.grow`` and of applying its result, per tile texel, measured with tracemalloc
(numpy's buffers are traced): the source of ``GROW_TEXEL_BYTES`` and ``GROW_APPLY_COMPONENT_BYTES`` (2.3.0 W-19).
Run by hand with the Python the host tests use; prints one JSON row per case.

    python3 tests/python/angelo_agent/measure_atlas_grow.py [--held-out | --small]
"""
import importlib.util, json, sys, tracemalloc
from pathlib import Path

import numpy

ATLAS = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent/bake_maps_atlas.py"
spec = importlib.util.spec_from_file_location("bake_maps_atlas_measured", ATLAS)
atlas = importlib.util.module_from_spec(spec); spec.loader.exec_module(atlas)
rng = numpy.random.default_rng(7)

def pattern(name, h, w):
    f = numpy.zeros((h, w), dtype=bool)
    if name == "island":            # one UV island, 60% of the tile
        f[h // 5: h * 4 // 5, w // 5: w * 4 // 5] = True
    elif name == "islands":         # a grid of small islands with gaps
        for r in range(0, h, 64):
            f[r + 8: r + 48, :] = True
        for c in range(0, w, 64):
            f[:, c + 48: c + 64] = False
    elif name == "noise50":         # fragmented: every other texel on average
        f[:] = rng.random((h, w)) < 0.5
    elif name == "sparse2":         # 2% scattered texels: the most growth
        f[:] = rng.random((h, w)) < 0.02
    elif name == "strips":          # held out: 3 px stripes, 9 px gaps
        for r in range(0, h, 12):
            f[r: r + 3, :] = True
    elif name == "checker":         # held out: 1 px checkerboard (frontier = every filled texel)
        f[::2, ::2] = True; f[1::2, 1::2] = True
    elif name == "corner":          # held out: a filled corner only (crop at the edge)
        f[: h // 8, : w // 8] = True
    elif name == "diamonds":        # review r34: seeds whose radius-2 diamonds tile the tile (most grown last step)
        rows, cols = numpy.indices((h, w))
        f[:] = (cols + 5 * rows) % 13 == 0
    elif name == "stripes21":       # review r36: rows two filled, one empty (two thirds of the texels frontier)
        f[:] = True
        f[2::3] = False
    elif name == "cols110":         # review r37: columns two filled, one empty (on thin tiles)
        f[:] = True
        f[:, 2::3] = False
    elif name == "holes":           # review r36: one unfilled texel in five, (r + 2c) % 5 == 0 (four fifths frontier)
        rows, cols = numpy.indices((h, w))
        f[:] = (rows + 2 * cols) % 5 != 0
    return f

def measure(h, w, margin, name, width=4):
    filled = pattern(name, h, w)
    acc = numpy.zeros((h, w, width), dtype=numpy.float32)
    tracemalloc.start(); tracemalloc.reset_peak()
    base = tracemalloc.get_traced_memory()[0]
    source = atlas.grow(filled, margin)
    grow_peak = tracemalloc.get_traced_memory()[1] - base
    kept = 0 if source is None else source[0].nbytes + source[1].nbytes
    grown = 0 if source is None else int(source[0].size)
    tracemalloc.reset_peak()
    base2 = tracemalloc.get_traced_memory()[0]
    if source is not None:
        flat = acc.reshape(-1, acc.shape[-1]); targets, origins = source; flat[targets] = flat[origins]
    apply_peak = tracemalloc.get_traced_memory()[1] - base2
    tracemalloc.stop()
    tile = h * w
    return {"size": [w, h], "margin": margin, "pattern": name, "grown": grown,
            "grow_peak_per_texel": round(grow_peak / tile, 3), "kept_per_texel": round(kept / tile, 3),
            "workspace_per_texel": round((grow_peak - kept) / tile, 3),
            "kept_per_grown": round(kept / grown, 3) if grown else None,
            "apply_per_texel": round(apply_peak / tile, 3),
            "apply_per_grown_component": round(apply_peak / grown / width, 3) if grown else None}

held = "--held-out" in sys.argv
# --small: tiles whose arrays stay under NumPy's 256 KiB temporary-elision threshold, so a temporary an expression
# makes is measured on every platform (elision happens only on builds with backtrace(): not Windows; review r35 S4).
small = "--small" in sys.argv
sizes = [(1536, 3072), (2048, 2048), (1024, 4096)] if held else [(512, 512), (1024, 1024), (1024, 2048), (2048, 2048)]
margins = [2, 3, 7, 24] if held else [1, 2, 8, 16, 32]
patterns = ["strips", "checker", "corner", "diamonds", "stripes21", "holes"] if held else \
    ["island", "islands", "noise50", "sparse2"]
if small:
    sizes, margins = [(96, 96), (128, 160), (176, 176), (1, 3000), (2, 3000), (3000, 1)], [1, 2, 7, 32]
    patterns = ["island", "islands", "noise50", "sparse2", "strips", "checker", "corner", "diamonds", "stripes21",
                "holes", "cols110"]
rows = [measure(h, w, m, p) for (h, w) in sizes for m in margins for p in patterns]
print(json.dumps(rows))
