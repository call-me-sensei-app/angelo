# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a Flesh collider's inputs may change and how refusals explain themselves, in the compiled app without a window
(doc/angelo/flesh.rst, "Limits"; review tk-flesh6).

* An empty mesh into an octree Remesh (a Build before its start) evaluates to nothing, alone or as a staged collider.
* A collider's displacement image reloaded between an accepted preview and its commit (its file untouched since the
  preview) refuses the commit: Blender samples the held pixels, not the file.
* A control rig switched to Rest Position changes the body's revision at the same frame.
* A rig the body and a garment collider both follow, declared as a read, is shared, not refused as a write.
* A body whose collider has a free profile handle, or whose colliders take the evaluation budget, refuses a typed
  edit naming the collider input or the colliders' share and the way out; an Apply of Flesh refuses the same way while
  a collider cannot be staged, leaving the live mesh and modifier as they are.

Report: ``results.json``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).
import qa_operator  # noqa: E402

import struct
import tempfile
import zlib
from pathlib import Path

import bpy
import bmesh
import numpy as np

from flesh_reads_support import (check, grid, mesh_object, observed, run, scene_with_body, sphere, stale_after,
                                 typed_programs, world_triangles)

assert bpy.app.background


def _write_solid_png(path, width, height, *, bit_depth=8, value=64):
    """Write a valid RGBA PNG quickly without allocating Blender Image buffers."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, 6, 0, 0, 0)
    pixel = (struct.pack(">HHHH", value * 257, value * 257, value * 257, 65535) if bit_depth == 16
             else bytes((value, value, value, 255)))
    row = b"\x00" + pixel * width
    compressor = zlib.compressobj(level=1)
    compressed = b"".join(compressor.compress(row) for _ in range(height)) + compressor.flush()
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", compressed) + chunk(b"IEND", b""))


def _write_progressive_jpeg(path, width, height, *, header_only=False):
    """Write a progressive JPEG (SOF2). With ``header_only=True``, omits DHT so ``jpeg_start_decompress`` fails
    immediately while ``jpeg_read_header`` + ``jpeg_calc_output_dimensions`` succeed without decoding scans."""
    soi = b"\xff\xd8"
    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    dqt = b"\xff\xdb\x00\x43\x00" + b"\x10" * 64
    sof2 = b"\xff\xc2\x00\x11\x08" + struct.pack(">HH", height, width) + b"\x03\x01\x11\x00\x02\x11\x00\x03\x11\x00"
    sos_dc = b"\xff\xda\x00\x0c\x03\x01\x00\x02\x00\x03\x00\x00\x00\x00"
    if header_only:
        Path(path).write_bytes(soi + app0 + dqt + sof2 + sos_dc + b"\x00" * 8)
        return
    # Valid complete progressive JPEG (solid mid-gray) for width/height multiples of 8:
    dht_dc = b"\xff\xc4\x00\x14\x00\x01" + b"\x00" * 15 + b"\x00"
    dht_ac = b"\xff\xc4\x00\x14\x10\x01" + b"\x00" * 15 + b"\x00"
    mcus = (width // 8) * (height // 8)

    def zero_bits(count):
        full, rem = divmod(count, 8)
        return b"\x00" * full + (bytes(((1 << (8 - rem)) - 1,)) if rem else b"")

    scans = sos_dc + zero_bits(mcus * 3)
    for comp in (1, 2, 3):
        scans += bytes((0xFF, 0xDA, 0x00, 0x08, 0x01, comp, 0x00, 0x01, 0x3F, 0x00)) + zero_bits(mcus)
    Path(path).write_bytes(soi + app0 + dqt + sof2 + dht_dc + dht_ac + scans + b"\xff\xd9")


def _write_multilayer_scalar_exr(path, width, height):
    """Write a valid ZIP-compressed multilayer OpenEXR with two 1-channel scalar passes (ViewLayer.Height.V,
    ViewLayer.Mask.V -> 2 * width * height * 4 bytes as float pass buffers)."""
    def attr(name, kind, payload):
        return name + b"\x00" + kind + b"\x00" + struct.pack("<I", len(payload)) + payload

    chlist = (b"ViewLayer.Height.V\x00" + struct.pack("<iB3sii", 1, 0, b"\x00\x00\x00", 1, 1)
              + b"ViewLayer.Mask.V\x00" + struct.pack("<iB3sii", 1, 0, b"\x00\x00\x00", 1, 1) + b"\x00")
    box = struct.pack("<iiii", 0, 0, width - 1, height - 1)
    header = (struct.pack("<II", 20000630, 2)
              + attr(b"channels", b"chlist", chlist)
              + attr(b"compression", b"compression", b"\x03")   # ZIP_COMPRESSION (16 scanlines/block).
              + attr(b"dataWindow", b"box2i", box)
              + attr(b"displayWindow", b"box2i", box)
              + attr(b"lineOrder", b"lineOrder", b"\x00")
              + attr(b"pixelAspectRatio", b"float", struct.pack("<f", 1.0))
              + attr(b"screenWindowCenter", b"v2f", struct.pack("<ff", 0.0, 0.0))
              + attr(b"screenWindowWidth", b"float", struct.pack("<f", 1.0))
              + b"\x00")
    lines_per_block = 16
    blocks = (height + lines_per_block - 1) // lines_per_block
    raw_len = lines_per_block * width * 2 * 2   # 2 HALF channels per scanline.
    predicted = b"\x00" + b"\x80" * (raw_len - 1)   # OpenEXR ZIP predictor of all-zero pixels.
    compressed = zlib.compress(predicted, level=1)
    data_start = len(header) + blocks * 8
    chunks, offsets = [], []
    cursor = data_start
    for idx in range(blocks):
        y = idx * lines_per_block
        block_lines = min(lines_per_block, height - y)
        payload = compressed if block_lines == lines_per_block else zlib.compress(
            b"\x00" + b"\x80" * (block_lines * width * 2 * 2 - 1), level=1)
        chunk = struct.pack("<iI", y, len(payload)) + payload
        offsets.append(cursor)
        chunks.append(chunk)
        cursor += len(chunk)
    table = struct.pack(f"<{blocks}Q", *offsets)
    Path(path).write_bytes(header + table + b"".join(chunks))


def image_reload_case():
    """Review tk-flesh6 MUST 1, tk-flesh8 MUST 3, tk-flesh9 MUST 1 & SHOULD 3."""
    from angelo_agent import collider_textures, export_baked_images, scene_queries as queries
    from angelo_agent.program_jobs import ProgramError
    from angelo_agent.refusal_codes import refusal_code
    from program_qa_helpers import no_stages
    window, live, body, contact, modifier = scene_with_body()
    folder = Path(tempfile.mkdtemp())
    path = str(folder / "bumps.png")

    def write(value):
        source = bpy.data.images.new("Writer", 16, 16)
        source.pixels.foreach_set([value, value, value, 1.0] * 256)
        source.filepath_raw, source.file_format = path, "PNG"
        source.save()
        bpy.data.images.remove(source)

    write(0.2)
    cold = bpy.data.images.load(path)   # Unchanged and never sampled before the program: stays cold.
    cold_texture = bpy.data.textures.new("Cold Bumps", "IMAGE")
    cold_texture.image = cold
    cold_plate = grid(contact, "Cold Plate")
    cold_plate.location.z = 1.05
    cold_displace = cold_plate.modifiers.new("Displace", "DISPLACE")
    cold_displace.texture, cold_displace.strength = cold_texture, 0.1
    body_flesh = body.modifiers.new("Flesh", "FLESH")
    body_flesh.collection = contact
    bpy.data.use_autopack = True
    try:
        held_before = cold.has_data
        packed_before = len(cold.packed_files)
        export_baked_images._DECODED.clear()
        rev_cold = queries.object_revision(window, body)
        held_after_obs = cold.has_data
        packed_after_obs = len(cold.packed_files)
    finally:
        bpy.data.use_autopack = False
    check("cold_image_observation_preserves_cache_and_autopack_state",
          bool(rev_cold) and not held_before and not held_after_obs and packed_before == 0 and packed_after_obs == 0,
          [bool(rev_cold), held_before, held_after_obs, packed_before, packed_after_obs])
    body.modifiers.remove(body_flesh)
    evict_states = []

    def populate_then_evict():
        _ = cold.pixels[0]   # Populate live ImBuf cache so buffers_free() truly evicts a warm buffer.
        evict_states.append(cold.has_data)
        cold.buffers_free()
        evict_states.append(cold.has_data)

    with typed_programs(window, body) as (begin, commit):
        # Explicit cache eviction (buffers_free) between preview and commit keeps the same sampled pixels: commits!
        evicted = stale_after(window, begin, commit, modifier(colliders=contact.name), populate_then_evict)
    check("an_unchanged_cold_image_commits_across_cache_eviction",
          not held_before and evict_states == [True, False] and evicted == [["FINISHED"], None],
          [held_before, evict_states, evicted])
    flesh = body.modifiers.get("Flesh")
    if flesh is not None:
        body.modifiers.remove(flesh)
    contact.objects.unlink(cold_plate)

    # Review tk-flesh9 MUST 1: cold 16x 4K UDIM set (1 GiB > 256 MB) metered natively before decoding, preserving
    # cold cache and unpacked state even with Automatically Pack Resources enabled.
    udim_dir = folder / "udim_big"
    udim_dir.mkdir()
    for tile_num in range(1001, 1017):
        _write_solid_png(udim_dir / f"disp.{tile_num}.png", 4096, 4096, bit_depth=8, value=32)
    big_udim = bpy.data.images.load(str(udim_dir / "disp.1001.png"))
    big_udim.source = "TILED"
    for tile_num in range(1002, 1017):
        big_udim.tiles.new(tile_number=tile_num)
    big_tex = bpy.data.textures.new("Big UDIM", "IMAGE")
    big_tex.image = big_udim
    bpy.data.use_autopack = True
    real_native = export_baked_images.NATIVE
    big_pixels_calls = []

    class _CountingNative:
        def __getattr__(self, name):
            return getattr(real_native, name)
        def pixels(self, *args):
            big_pixels_calls.append(args[0].name)
            return real_native.pixels(*args)

    export_baked_images.NATIVE = _CountingNative()
    try:
        export_baked_images._DECODED.clear()
        udim_before = big_udim.has_data
        try:
            collider_textures.texture_state(big_tex, window.scene, [10000, 256 * 1024 * 1024])
            udim_code = "ADMITTED"
        except ProgramError as error:
            udim_code = refusal_code(error)
        udim_after = big_udim.has_data
        udim_packed = len(big_udim.packed_files)
    finally:
        export_baked_images.NATIVE = real_native
        bpy.data.use_autopack = False
    check("cold_oversized_udim_refused_before_decoding_or_autopacking",
          udim_code == "LIMIT_EXCEEDED" and not udim_before and not udim_after
          and udim_packed == 0 and len(big_pixels_calls) == 0,
          [udim_code, udim_before, udim_after, udim_packed, big_pixels_calls])

    # Review tk-flesh9 MUST 1: mixed byte (tile 1001, 64x64 8-bit = 16,384 B) + float (tile 1002, 64x64 16-bit PNG
    # loaded as float = 65,536 B) UDIM set charges 81,920 B (not 32,768 B from tile 1001's byte format).
    mix_dir = folder / "udim_mix"
    mix_dir.mkdir()
    _write_solid_png(mix_dir / "mix.1001.png", 64, 64, bit_depth=8, value=50)
    _write_solid_png(mix_dir / "mix.1002.png", 64, 64, bit_depth=16, value=120)
    import time
    settled = time.time() - 10.0   # Settled mtime so change_clock.cache_key populates & hits _DECODED.
    os.utime(mix_dir / "mix.1001.png", (settled, settled))
    os.utime(mix_dir / "mix.1002.png", (settled, settled))
    mix_udim = bpy.data.images.load(str(mix_dir / "mix.1001.png"))
    mix_udim.source = "TILED"
    mix_udim.tiles.new(tile_number=1002)
    mix_tex = bpy.data.textures.new("Mix UDIM", "IMAGE")
    mix_tex.image = mix_udim
    export_baked_images._DECODED.clear()
    try:
        collider_textures.texture_state(mix_tex, window.scene, [10000, 50000])
        mix_tight = "ADMITTED"
    except ProgramError as error:
        mix_tight = refusal_code(error)
    mix_cold_after_refusal = not mix_udim.has_data
    budget_fit = [10000, 100000]
    collider_textures.texture_state(mix_tex, window.scene, budget_fit)
    mix_charged = 100000 - budget_fit[1]
    expected_pixels = 64 * 64 * 4 + 64 * 64 * 4 * 4
    # Tight-budget _DECODED hit (SHOULD 4): verify _DECODED has a live entry and refuses under a tighter budget with
    # ZERO native meter() and ZERO native pixels() calls.
    hit_meter_calls, hit_pixels_calls = [], []

    class _HitCounter:
        def __getattr__(self, name):
            return getattr(real_native, name)
        def meter(self, *args):
            hit_meter_calls.append(args[0].name)
            return real_native.meter(*args)
        def pixels(self, *args):
            hit_pixels_calls.append(args[0].name)
            return real_native.pixels(*args)

    cached_before_hit = len(export_baked_images._DECODED)
    export_baked_images.NATIVE = _HitCounter()
    try:
        try:
            collider_textures.texture_state(mix_tex, window.scene, [10000, 50000])
            mix_cached_tight = "ADMITTED"
        except ProgramError as error:
            mix_cached_tight = refusal_code(error)
    finally:
        export_baked_images.NATIVE = real_native
    check("mixed_byte_and_float_udim_tiles_metered_per_tile",
          mix_tight == "LIMIT_EXCEEDED" and mix_cached_tight == "LIMIT_EXCEEDED"
          and cached_before_hit > 0 and hit_meter_calls == [] and hit_pixels_calls == []
          and mix_cold_after_refusal and expected_pixels <= mix_charged <= expected_pixels + 1024
          and not mix_udim.has_data,
          [mix_tight, mix_cached_tight, cached_before_hit, hit_meter_calls, hit_pixels_calls,
           mix_cold_after_refusal, mix_charged, mix_udim.has_data])

    # Review tk-flesh10 MUST 1: packed UDIM with count mismatch after removing a tile falls back to disk; both Flesh
    # revision and shared export_baked_images.image_digest must detect an on-disk replacement of the remaining tile.
    mm_dir = folder / "udim_mismatch"
    mm_dir.mkdir()
    _write_solid_png(mm_dir / "mm.1001.png", 32, 32, bit_depth=8, value=40)
    _write_solid_png(mm_dir / "mm.1002.png", 32, 32, bit_depth=8, value=80)
    mm_img = bpy.data.images.load(str(mm_dir / "mm.1001.png"))
    mm_img.source = "TILED"
    mm_img.tiles.new(tile_number=1002)
    mm_tex = bpy.data.textures.new("Mismatch UDIM", "IMAGE")
    mm_tex.image = mm_img
    mm_plate = grid(contact, "Mismatch Plate")
    mm_plate.location.z = 1.05
    mm_disp = mm_plate.modifiers.new("Displace", "DISPLACE")
    mm_disp.texture, mm_disp.strength = mm_tex, 0.1
    mm_flesh = body.modifiers.new("Flesh", "FLESH")
    mm_flesh.collection = contact
    window.view_layer.update()
    # Pack, remove tile 1002, and evict buffers AFTER view_layer.update() so viewport Displace does not
    # auto-clear packedfiles before our cold read exercises the packed-count mismatch disk fallback:
    mm_img.pack()
    mm_img.tiles.remove(mm_img.tiles[1])
    mm_img.buffers_free()
    mm_cold_start = (not mm_img.has_data) and len(mm_img.packed_files) == 2 and len(mm_img.tiles) == 1
    export_baked_images._DECODED.clear()
    mm_key = export_baked_images.image_key(mm_img, None, window.scene.frame_current)
    mm_rev_before = queries.object_revision(window, body)
    mm_dig_before = export_baked_images.image_digest(mm_img, mm_key, window.scene.render, None, window.scene.frame_current)
    _write_solid_png(mm_dir / "mm.1001.png", 32, 32, bit_depth=8, value=220)
    mm_rev_after = queries.object_revision(window, body)
    mm_dig_after = export_baked_images.image_digest(mm_img, mm_key, window.scene.render, None, window.scene.frame_current)
    mm_packed_kept = len(mm_img.packed_files)
    body.modifiers.remove(mm_flesh)
    contact.objects.unlink(mm_plate)
    check("packed_udim_count_mismatch_falls_back_to_disk_for_flesh_and_export",
          mm_cold_start and mm_rev_before != mm_rev_after and mm_dig_before != mm_dig_after and mm_packed_kept == 2,
          [mm_cold_start, mm_rev_before == mm_rev_after, mm_dig_before == mm_dig_after, mm_packed_kept])

    # Review tk-flesh10 MUST 2: progressive JPEG probe branches before jpeg_start_decompress() (zero scan decode work).
    # Header-only progressive JPEGs omit DHT so jpeg_start_decompress() fails immediately, while header probing meters
    # 5 * 4096 * 4096 * 4 = 335,544,320 > 256 MB and refuses LIMIT_EXCEEDED cleanly.
    pj_dir = folder / "pjpeg_big"
    pj_dir.mkdir()
    for tile_num in range(1001, 1006):
        _write_progressive_jpeg(pj_dir / f"pj.{tile_num}.jpg", 4096, 4096, header_only=True)
    pj_udim = bpy.data.images.load(str(pj_dir / "pj.1001.jpg"))
    pj_udim.source = "TILED"
    for tile_num in range(1002, 1006):
        pj_udim.tiles.new(tile_number=tile_num)
    pj_tex = bpy.data.textures.new("Big ProgJPEG", "IMAGE")
    pj_tex.image = pj_udim
    export_baked_images._DECODED.clear()
    try:
        collider_textures.texture_state(pj_tex, window.scene, [10000, 256 * 1024 * 1024])
        pj_code = "ADMITTED"
    except ProgramError as error:
        pj_code = refusal_code(error)
    pj_small_path = folder / "small_prog.jpg"
    _write_progressive_jpeg(pj_small_path, 16, 16, header_only=False)
    pj_small = bpy.data.images.load(str(pj_small_path))
    pj_small_tex = bpy.data.textures.new("Small ProgJPEG", "IMAGE")
    pj_small_tex.image = pj_small
    pj_small_budget = [10000, 100000]
    export_baked_images._DECODED.clear()
    collider_textures.texture_state(pj_small_tex, window.scene, pj_small_budget)
    pj_small_charged = 100000 - pj_small_budget[1]
    check("progressive_jpeg_probed_without_start_decompress_and_small_admitted",
          pj_code == "LIMIT_EXCEEDED" and not pj_udim.has_data
          and 1024 <= pj_small_charged <= 2048 and not pj_small.has_data,
          [pj_code, pj_udim.has_data, pj_small_charged, pj_small.has_data])

    # Review tk-flesh10 MUST 3 & tk-flesh11 MUST 2: 4096x4096 multilayer EXR with two 1-channel scalar passes allocates
    # 2*4096*4096*4 = 134,217,728 bytes (one fits under 256 MB, refused under 100 MB; TWO distinct cold EXRs =
    # 268,435,456 > 256 MB must refuse the second before decoding).
    exr_path = folder / "scalar_2ch_4k.exr"
    exr_path_b = folder / "scalar_2ch_4k_b.exr"
    _write_multilayer_scalar_exr(exr_path, 4096, 4096)
    _write_multilayer_scalar_exr(exr_path_b, 4096, 4096)
    exr_img = bpy.data.images.load(str(exr_path))
    exr_img_b = bpy.data.images.load(str(exr_path_b))
    exr_tex = bpy.data.textures.new("Scalar EXR", "IMAGE")
    exr_tex.image = exr_img
    exr_tex_b = bpy.data.textures.new("Scalar EXR B", "IMAGE")
    exr_tex_b.image = exr_img_b
    export_baked_images._DECODED.clear()
    try:
        collider_textures.texture_state(exr_tex, window.scene, [10000, 100 * 1024 * 1024])
        exr_tight = "ADMITTED"
    except ProgramError as error:
        exr_tight = refusal_code(error)
    exr_cold_after_refusal = not exr_img.has_data
    export_baked_images._DECODED.clear()
    exr_pixels_calls = []

    class _ExrCounter:
        def __getattr__(self, name):
            return getattr(real_native, name)
        def pixels(self, *args):
            exr_pixels_calls.append(args[0].name)
            return real_native.pixels(*args)

    shared_budget = [10000, 256_000_000]   # Production MAX_PACKED_BYTES (256,000,000).
    export_baked_images.NATIVE = _ExrCounter()
    try:
        try:
            collider_textures.texture_state(exr_tex, window.scene, shared_budget)
            exr_fit = "ADMITTED"
        except ProgramError as error:
            exr_fit = refusal_code(error)
        rem_after_first = shared_budget[1]
        try:
            collider_textures.texture_state(exr_tex_b, window.scene, shared_budget)
            exr_second = "ADMITTED"
        except ProgramError as error:
            exr_second = refusal_code(error)
    finally:
        export_baked_images.NATIVE = real_native
    # Also verify a _DECODED entry populated first by unbounded baked export (memory path: packed cold EXR, same
    # ImageUser) actually seeds _DECODED with the full >= 134 MB charge and hits _DECODED on the Flesh read:
    exr_img.pack()
    exr_img.buffers_free()
    export_baked_images._DECODED.clear()
    exr_key = export_baked_images.image_key(exr_img, exr_tex.image_user, window.scene.frame_current)
    export_baked_images.image_digest(exr_img, exr_key, window.scene.render, exr_tex.image_user,
                                     window.scene.frame_current)
    seeded_bytes = next(iter(export_baked_images._DECODED.values()))[1] if len(export_baked_images._DECODED) == 1 else 0
    seeded_pixels_calls = []

    class _SeedCounter:
        def __getattr__(self, name):
            return getattr(real_native, name)
        def pixels(self, *args):
            seeded_pixels_calls.append(args[0].name)
            return real_native.pixels(*args)

    export_budget = [10000, 256_000_000]
    export_baked_images.NATIVE = _SeedCounter()
    try:
        collider_textures.texture_state(exr_tex, window.scene, export_budget)
    finally:
        export_baked_images.NATIVE = real_native
    export_charged_full = (seeded_bytes >= 134217728 and seeded_pixels_calls == []
                           and export_budget[1] <= 256_000_000 - 134217728)
    check("two_channel_scalar_multilayer_exr_probed_at_two_channels",
          exr_tight == "LIMIT_EXCEEDED" and exr_cold_after_refusal and exr_fit == "ADMITTED"
          and not exr_img.has_data and rem_after_first <= 256_000_000 - 134217728
          and exr_second == "LIMIT_EXCEEDED" and exr_pixels_calls == [exr_img.name] and not exr_img_b.has_data
          and export_charged_full,
          [exr_tight, exr_cold_after_refusal, exr_fit, exr_img.has_data, rem_after_first,
           exr_second, exr_pixels_calls, exr_img_b.has_data, seeded_bytes, seeded_pixels_calls, export_charged_full])

    image = bpy.data.images.load(path, check_existing=False)
    texture = bpy.data.textures.new("Bumps", "IMAGE")
    texture.image = image
    plate = grid(contact, "Bumped Plate")
    plate.location.z = 1.05
    displace = plate.modifiers.new("Displace", "DISPLACE")
    displace.texture, displace.strength = texture, 0.1
    window.view_layer.update()
    write(0.9)   # The file changes while Blender still holds and samples the old pixels.
    with typed_programs(window, body) as (begin, commit):
        moved = stale_after(window, begin, commit, modifier(colliders=contact.name), image.reload)
    check("refuses_commit_after_the_colliders_image_reloads", moved == [["CANCELLED"], "STALE_DEPENDENCY"]
          and "Flesh" not in body.modifiers and no_stages(), moved)


def empty_remesh_case():
    """Review tk-flesh7 MUST 1 & tk-flesh9 SHOULD 3: Build before Remesh at an empty frame evaluates to nothing in
    every mode, while zero voxel_size / scale still emit their validation diagnostics before the empty return."""
    window, live, body, contact, modifier = scene_with_body()
    window.scene.frame_set(1)

    def built_late(collection, name):
        obj = sphere(collection, name, 0.2)
        obj.location.z = 1.1
        build = obj.modifiers.new("Build", "BUILD")
        build.frame_start, build.frame_duration = 50, 10
        remesh = obj.modifiers.new("Remesh", "REMESH")
        remesh.mode, remesh.octree_depth = "SHARP", 4
        return obj

    plains = {}
    for mode in ("BLOCKS", "SMOOTH", "SHARP", "VOXEL"):   # Review tk-flesh8: every mode, not only Sharp.
        plains[mode] = built_late(live, "Plain Late Build " + mode)
        plains[mode].modifiers["Remesh"].mode = mode
    window.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    counts = {mode: len(obj.evaluated_get(depsgraph).data.vertices) for mode, obj in plains.items()}
    check("an_empty_input_to_remesh_evaluates_to_nothing_in_every_mode", set(counts.values()) == {0}, counts)

    # Assert zero-setting diagnostics fire on an empty frame before the empty pass-through (MOD_remesh.cc:141,154):
    def capture_clog(fn):
        r_fd, w_fd = os.pipe()
        saved_out, saved_err = os.dup(1), os.dup(2)
        try:
            sys.stdout.flush()
            sys.stderr.flush()
            os.dup2(w_fd, 1)
            os.dup2(w_fd, 2)
            os.close(w_fd)
            fn()
            sys.stdout.flush()
            sys.stderr.flush()
        finally:
            os.dup2(saved_out, 1)
            os.dup2(saved_err, 2)
            os.close(saved_out)
            os.close(saved_err)
        chunks = []
        while True:
            part = os.read(r_fd, 4096)
            if not part:
                break
            chunks.append(part)
        os.close(r_fd)
        return b"".join(chunks).decode("utf-8", "replace")

    plains["VOXEL"].modifiers["Remesh"].voxel_size = 0.0
    plains["SHARP"].modifiers["Remesh"].scale = 0.0
    diag = capture_clog(window.view_layer.update)
    check("zero_remesh_settings_report_diagnostics_on_empty_frame",
          "Zero voxel size cannot be solved" in diag and "Zero scale cannot be solved" in diag, diag[:300])
    for obj in plains.values():
        live.objects.unlink(obj)

    built_late(contact, "Late Build Collider")
    window.view_layer.update()
    with typed_programs(window, body) as (begin, commit):
        job, ready = begin(modifier(colliders=contact.name))
        committed = ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
    check("a_collider_whose_remesh_input_is_empty_stages_and_commits", committed, ready)


def locked_key_case():
    """Review tk-flesh8 MUST 2, tk-flesh9 MUST 2 & SHOULD 3: Show Shape Key evaluates actual vertex group weights with
    Blender's missing-group fallback, keeps partial-weight blends bounded, and distinguishes muted extents."""
    from angelo_agent.action_budget import flesh_collider_work
    from angelo_agent.refusal_codes import refusal_code
    window, live, body, contact, modifier = scene_with_body()
    cube = mesh_object(live, "Locked", lambda bm: bmesh.ops.create_cube(bm, size=1.0))
    cube.shape_key_add(name="Basis")
    slide = cube.shape_key_add(name="Slide")
    for point in slide.data:
        point.co.x += 6.0
    stretch = cube.shape_key_add(name="Stretch")
    for point in stretch.data:
        point.co.x *= 7.0
    side = cube.vertex_groups.new(name="Side")
    side.add([v.index for v in cube.data.vertices if v.co.x > 0], 1.0, "REPLACE")
    side.add([v.index for v in cube.data.vertices if v.co.x < 0], 0.0, "REPLACE")
    all_one = cube.vertex_groups.new(name="AllOne")
    all_one.add(range(len(cube.data.vertices)), 1.0, "REPLACE")
    cube.modifiers.new("Remesh", "REMESH").voxel_size = 1 / 16
    cube.show_only_shape_key, cube.active_shape_key_index = True, 1

    # Partial-weight blend genuinely spans 7 units -> refused:
    slide.vertex_group, slide.value = "Side", 1.0
    try:
        weighted = flesh_collider_work([cube])[0]
    except Exception as error:
        weighted = refusal_code(error)
    check("a_locked_weighted_key_is_charged_its_blend", weighted == "LIMIT_EXCEEDED", weighted)

    # Review tk-flesh9 MUST 2: uniform weight-1 group preserves unit cube size (96,000), as does missing group:
    slide.vertex_group = "AllOne"
    uniform = flesh_collider_work([cube])[0]
    window.view_layer.update()
    built_uniform = flesh_collider_work([cube], bpy.context.evaluated_depsgraph_get())[0]
    slide.vertex_group = "NoSuchGroup"
    missing_group = flesh_collider_work([cube])[0]
    window.view_layer.update()
    built_missing = flesh_collider_work([cube], bpy.context.evaluated_depsgraph_get())[0]
    check("a_locked_uniform_or_missing_group_key_preserves_size",
          uniform == 96000 and 0 < built_uniform <= uniform and missing_group == 96000 and 0 < built_missing <= missing_group,
          [uniform, built_uniform, missing_group, built_missing])

    # Review tk-flesh9 SHOULD 3: muted key with DIFFERENT extents (Stretch: 7x unmuted refused, muted -> Basis 96,000):
    cube.active_shape_key_index = 2
    stretch.mute = False
    try:
        unmuted_stretch = flesh_collider_work([cube])[0]
    except Exception as error:
        unmuted_stretch = refusal_code(error)
    stretch.mute = True
    admitted = flesh_collider_work([cube])[0]
    window.view_layer.update()
    built = flesh_collider_work([cube], bpy.context.evaluated_depsgraph_get())[0]
    # Review tk-flesh10 SHOULD 5: weighted relative keys (Show Shape Key OFF) apply vertex weights the same way:
    cube.show_only_shape_key = False
    stretch.mute = True
    slide.mute, slide.value = False, 1.0
    slide.vertex_group = "AllOne"
    rel_uniform = flesh_collider_work([cube])[0]
    slide.vertex_group = "Side"
    try:
        rel_partial = flesh_collider_work([cube])[0]
    except Exception as error:
        rel_partial = refusal_code(error)
    live.objects.unlink(cube)
    check("a_muted_locked_key_is_charged_the_basis",
          unmuted_stretch == "LIMIT_EXCEEDED" and admitted == 96000 and 0 < built <= admitted
          and rel_uniform == 96000 and rel_partial == "LIMIT_EXCEEDED",
          [unmuted_stretch, admitted, built, rel_uniform, rel_partial])


def gasket_curve_case():
    """Review tk-flesh9 MUST 3: closed 4-point profile swept around cyclic 4-point Bezier path at res 64 (2D, Fill Both,
    Delaunay) charges 6,216 units (no 795k plain-path fill) and stages/commits cleanly."""
    from angelo_agent.action_budget import flesh_collider_work
    window, live, body, contact, modifier = scene_with_body()
    prof_data = bpy.data.curves.new("GasketProfile", "CURVE")
    prof_spline = prof_data.splines.new("POLY")
    prof_spline.points.add(3)
    for pt, co in zip(prof_spline.points, ((0.02, 0.0, 0.0, 1.0), (0.04, 0.0, 0.0, 1.0),
                                           (0.04, 0.02, 0.0, 1.0), (0.02, 0.02, 0.0, 1.0))):
        pt.co = co
    prof_spline.use_cyclic_u = True
    profile = bpy.data.objects.new("GasketProfile", prof_data)
    live.objects.link(profile)

    path_data = bpy.data.curves.new("Gasket", "CURVE")
    path_data.dimensions, path_data.fill_mode, path_data.fill_solver = "2D", "BOTH", "CDT"
    path_data.bevel_mode, path_data.bevel_object = "OBJECT", profile
    path_spline = path_data.splines.new("BEZIER")
    path_spline.bezier_points.add(3)
    for bp, co in zip(path_spline.bezier_points, ((0.5, 0.0, 0.0), (0.0, 0.5, 0.0), (-0.5, 0.0, 0.0), (0.0, -0.5, 0.0))):
        bp.co = co
        bp.handle_left_type = bp.handle_right_type = "AUTO"
    path_spline.use_cyclic_u = True
    path_spline.resolution_u = 64
    gasket = bpy.data.objects.new("Gasket", path_data)
    gasket.location.z = 1.05
    contact.objects.link(gasket)
    window.view_layer.update()
    charged = flesh_collider_work([gasket])[0]
    with typed_programs(window, body) as (begin, commit):
        job, ready = begin(modifier(colliders=contact.name))
        committed = ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
    check("a_closed_2d_gasket_sweep_charges_only_its_surface_and_commits",
          charged == 6216 and committed, [charged, ready])


def rig(collection, name, head=(0.0, 0.0, 0.9)):
    data = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, data)
    collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bone = data.edit_bones.new("Bone")
    bone.head, bone.tail = head, (head[0], head[1], head[2] + 0.4)
    bpy.ops.object.mode_set(mode="OBJECT")
    return obj


def skin(obj, armature):
    group = obj.vertex_groups.new(name="Bone")
    group.add(range(len(obj.data.vertices)), 1.0, "REPLACE")
    obj.modifiers.new("Armature", "ARMATURE").object = armature


def rest_position_case():
    """Review tk-flesh6 MUST 2."""
    from angelo_agent import scene_queries as queries
    window, live, body, contact, modifier = scene_with_body()
    deform, control = rig(live, "Deform Rig"), rig(live, "Control Rig")
    plate = grid(contact, "Skinned Plate")
    plate.location.z = 1.05
    skin(plate, deform)
    target = deform.pose.bones["Bone"].constraints.new("ARMATURE").targets.new()
    target.target, target.subtarget = control, "Bone"
    control.pose.bones["Bone"].location.x += 0.2
    body.modifiers.new("Flesh", "FLESH").collection = contact
    window.view_layer.update()
    before = queries.object_revision(window, body)
    control.data.pose_position = "REST"
    window.view_layer.update()
    after = queries.object_revision(window, body)
    check("rest_position_on_the_control_rig_changes_the_bodys_revision", before != after, [before, after])
    # Review tk-flesh8 MUST 4: a B-Bone's curve changes what the rig deforms under the same pose channels.
    deform.data.bones["Bone"].bbone_segments = 8
    window.view_layer.update()
    shape, curved = world_triangles(plate), queries.object_revision(window, body)
    deform.pose.bones["Bone"].bbone_curveinx = 0.3
    window.view_layer.update()
    bent = not np.allclose(world_triangles(plate), shape)
    check("a_b_bone_curve_changes_the_surface_and_the_bodys_revision",
          bent and queries.object_revision(window, body) != curved, bent)


def shared_rig_case():
    """Review tk-flesh6 MUST 3 & tk-flesh9 SHOULD 4: a character and its garment collider skinned to one still rig,
    Flesh after the body's Armature, share the exact same private rig copy on the stage and commit."""
    from angelo_agent.program_verification import ProgramVerificationMixin
    window, live, body, contact, modifier = scene_with_body()
    armature = rig(live, "Character Rig", head=(0.0, 0.0, 0.0))
    skin(body, armature)
    garment = grid(contact, "Garment")
    garment.location.z = 1.05
    skin(garment, armature)
    window.view_layer.update()
    seen_pointers = []
    original_check_stage = ProgramVerificationMixin._check_stage

    def spy_check_stage(self, stage):
        staged_body = next((o for o in stage.objects.values() if o.type == "MESH" and "Armature" in o.modifiers), None)
        staged_garment = next((o for c in stage.collection.children for o in c.objects if "Armature" in o.modifiers), None)
        body_rig = staged_body.modifiers["Armature"].object if staged_body else None
        garment_rig = staged_garment.modifiers["Armature"].object if staged_garment else None
        seen_pointers.append((body_rig.as_pointer() if body_rig else 0,
                              garment_rig.as_pointer() if garment_rig else 0))
        return original_check_stage(self, stage)

    ProgramVerificationMixin._check_stage = spy_check_stage
    try:
        with typed_programs(window, body, reads=[armature]) as (begin, commit):
            job, ready = begin(modifier(colliders=contact.name))
            committed = ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
    finally:
        ProgramVerificationMixin._check_stage = original_check_stage
    same_private = bool(seen_pointers) and all(
        b_ptr and b_ptr == g_ptr and b_ptr != armature.as_pointer() for b_ptr, g_ptr in seen_pointers)
    check("a_rig_the_program_only_reads_is_shared_with_the_collider",
          same_private and committed and "Flesh" in body.modifiers and body.modifiers["Flesh"].collection == contact,
          [seen_pointers, armature.as_pointer(), ready])


def inherited_membership_case():
    """Review tk-flesh8 MUST 1 & tk-flesh9 SHOULD 3: real native entry-point check for a read-set duplicate
    inheriting a protected collider collection + first-in-stack Flesh Apply, vs moving the duplicate out."""
    from angelo_agent import scene_queries as queries
    from program_qa_helpers import no_stages
    window, live, body, contact, _modifier = scene_with_body()
    props = bpy.data.collections.new("Props")
    live.children.link(props)
    plate = grid(contact, "Collider Plate")
    plate.location.z = 1.05
    body.modifiers.new("Flesh", "FLESH").collection = contact
    window.view_layer.update()
    body_h, plate_h = queries.object_handle(body), queries.object_handle(plate)
    dup = {"kind": "object_duplicate", "target": None, "parameters": {"source": plate_h, "alias": "copy"}}
    apply_op = {"kind": "modifier_apply", "target": body_h, "parameters": {"modifier": "Flesh"}}
    with typed_programs(window, body, reads=[plate]) as (begin, commit):
        job, result = begin(dup, apply_op)
        refused = (result.get("error_code") == "VALIDATION"
                   and "would join the collider collection 'Contact'" in (result.get("error") or "")
                   and "Flesh" in body.modifiers and len(contact.objects) == 1 and no_stages())
        if not job.closed:
            job.cancel()
    check("duplicating_read_set_collider_into_protected_collection_refuses", refused, result)
    move_out = {"kind": "collection_link", "target": "$copy",
                "parameters": {"collection": "Props", "mode": "MOVE", "create": False}}
    with typed_programs(window, body, reads=[plate]) as (begin, commit):
        job, ready = begin(dup, move_out, apply_op)
        moved_ok = (ready.get("ready_to_commit") and commit(job) == {"FINISHED"}
                    and "Flesh" not in body.modifiers and len(contact.objects) == 1 and len(props.objects) == 1)
    check("moving_duplicate_out_of_protected_collection_commits", moved_ok, ready)


def refusals_case():
    """Review tk-flesh6 MUST 5, tk-flesh9 MUST 4 & SHOULDs 2/4."""
    from angelo_agent import scene_queries as queries
    from program_qa_helpers import no_stages
    window, live, body, contact, modifier = scene_with_body()
    handle = queries.object_handle(body)
    move = {"kind": "transform", "target": handle, "parameters": {"location": [0.0, 0.0, 0.1]}}
    smooth = body.modifiers.new("Subdivision", "SUBSURF")
    smooth.levels, smooth.render_levels = 2, 2
    plate = grid(contact, "Free Handle Plate")
    plate.location.z = 1.05
    bevel = plate.modifiers.new("Bevel", "BEVEL")
    bevel.profile_type, bevel.segments = "CUSTOM", 2
    flesh = body.modifiers.new("Flesh", "FLESH")
    flesh.collection = contact
    window.view_layer.update()
    revision = queries.object_revision(window, body)   # Exact while every handle is Auto.
    points = bevel.custom_profile.points
    for index, point in enumerate(points):   # The handle-type setter writes every SELECTED point (curveprofile.cc).
        point.select = index == 1
    points[1].handle_type_1 = "FREE"
    window.view_layer.update()
    observation = queries.execute(window, "angelo_scene_object", {"object": handle, "sections": ["MODIFIERS"]})
    blockers = observation.get("flesh_blockers") or {}
    free_in_obs = any(row["object"] == "Free Handle Plate"
                      and any("free or aligned handles" in item for item in row.get("limitations", ()))
                      for row in blockers.get("inputs", ()))
    check("the_observation_names_the_unreadable_collider_and_the_way_out",
          points[1].handle_type_1 == "FREE" and observation.get("object_revision") is None
          and "remove the collider" in blockers.get("note", "") and free_in_obs,
          {key: observation.get(key) for key in ("object_revision", "revision_limitations", "flesh_blockers")})
    with typed_programs(window, body) as (begin, commit):
        job, result = begin(move, write={"handle": handle, "revision": revision})
        error = result.get("error") or ""
        check("a_free_handle_collider_refusal_names_it_and_the_way_out",
              result.get("error_code") == "UNSUPPORTED" and "Free Handle Plate" in error
              and "free or aligned handles" in error and "remove that collider" in error
              and tuple(body.location) == (0.0, 0.0, 0.0) and no_stages(), result)
        if not job.closed:
            job.cancel()
        contact.objects.unlink(plate)

        # SHOULD 2: Both retained-stack and prospective topology budget refusals name 'Contact', charge, and recovery:
        heavy = grid(contact, "Heavy Collider", cuts=170)
        heavy.location.z = 1.05
        divide = heavy.modifiers.new("Subdivision", "SUBSURF")
        divide.levels, divide.render_levels = 0, 1
        window.view_layer.update()
        job, result = begin(move)
        error = result.get("error") or ""
        observed["budget_refusal"] = result
        check("a_budget_refusal_names_the_colliders_share_and_the_way_out",
              result.get("error_code") == "LIMIT_EXCEEDED" and "'Contact'" in error
              and "465,120" in error and "500,000" in error and "Subdivision" in error
              and "remove colliders from the collection" in error and no_stages(), result)
        if not job.closed:
            job.cancel()
        body.modifiers.remove(body.modifiers["Flesh"])
        window.view_layer.update()
        job, result = begin(modifier(colliders=contact.name))
        error = result.get("error") or ""
        check("a_prospective_budget_refusal_names_the_colliders_share_and_recovery",
              result.get("error_code") == "LIMIT_EXCEEDED" and "'Contact'" in error
              and "__angelo_clone_" not in error and "465,120" in error and "500,000" in error
              and "remove colliders from the collection" in error and no_stages(), result)
        if not job.closed:
            job.cancel()
        contact.objects.unlink(heavy)

    # SHOULD 4 & tk-flesh10 SHOULD 5: First-in-stack Flesh Apply + object_place_on_surface with an unstageable
    # collider (Array with start_cap; first-modifier FIT_LENGTH alone is bounded in 2.4.0) leaves live mesh,
    # modifier stack, and location intact:
    body.modifiers.remove(smooth)
    body.modifiers.new("Flesh", "FLESH").collection = contact
    floor = grid(live, "Floor Plane", size=4.0, cuts=2)
    floor.location.z = -1.0
    arr_col = grid(contact, "FitArray Collider")
    arr_col.location.z = 1.05
    arr_mod = arr_col.modifiers.new("Array", "ARRAY")
    arr_mod.fit_type = "FIT_LENGTH"
    arr_mod.start_cap = floor
    window.view_layer.update()
    vertices = len(body.data.vertices)
    orig_mesh = body.data
    # Nonzero offset (0.5) ensures a leaked placement would move body.location.z from 0.0 to 0.5 (tk-flesh11 SHOULD 5).
    place_op = {"kind": "object_place_on_surface", "target": handle,
                "parameters": {"surface": queries.object_handle(floor), "offset": 0.5}}
    apply_op = {"kind": "modifier_apply", "target": handle, "parameters": {"modifier": "Flesh"}}
    with typed_programs(window, body, reads=[floor]) as (begin_place, _commit_place):
        job, result = begin_place(place_op, apply_op)
        check("applying_flesh_refuses_while_a_collider_cannot_be_staged",
              result.get("error_code") == "UNSUPPORTED" and "FitArray Collider" in (result.get("error") or "")
              and body.data is orig_mesh and [m.name for m in body.modifiers] == ["Flesh"]
              and len(body.data.vertices) == vertices
              and tuple(body.location) == (0.0, 0.0, 0.0) and no_stages(), result)
        if not job.closed:
            job.cancel()
    contact.objects.unlink(arr_col)
    live.objects.unlink(floor)

    # Review tk-flesh9 MUST 4: Contact-work refusal recovery guidance (50k-unit body + 5 low-poly colliders ->
    # >8.25M checks > 6.5M limit, topology fits): test BOTH prospective assignment and retained stack!
    window, live, _old, contact, _m = scene_with_body()
    dense_body = grid(live, "Dense Body", size=2.0, cuts=112)   # 25,312 edges -> 50,624 loop-scale units -> 8,352,960 checks.
    for idx in range(5):
        box = mesh_object(contact, f"Box{idx}", lambda bm: bmesh.ops.create_cube(bm, size=0.2))
        box.location = (idx * 0.3 - 0.6, 0.0, 0.2)
    window.view_layer.update()
    dh = queries.object_handle(dense_body)
    add_flesh = {"kind": "modifier_add", "target": dh,
                 "parameters": {"type": "FLESH", "name": "Flesh", "settings": {"colliders": contact.name}}}
    move_dense = {"kind": "transform", "target": dh, "parameters": {"location": [0.0, 0.0, 0.1]}}
    with typed_programs(window, dense_body) as (begin, commit):
        job, result = begin(add_flesh)
        err = result.get("error") or ""
        prospective_ok = (result.get("error_code") == "LIMIT_EXCEEDED" and "'Contact'" in err
                          and "__angelo_clone_" not in err and "8,352,960" in err and "6,500,000" in err
                          and "input density" in err and "collider count" in err and "script" in err and no_stages())
        if not job.closed:
            job.cancel()
        dense_body.modifiers.new("Flesh", "FLESH").collection = contact
        window.view_layer.update()
        job, result2 = begin(move_dense)
        err2 = result2.get("error") or ""
        retained_ok = (result2.get("error_code") == "LIMIT_EXCEEDED" and "'Contact'" in err2
                       and "8,352,960" in err2 and "6,500,000" in err2
                       and "input density" in err2 and "collider count" in err2 and "script" in err2 and no_stages())
        if not job.closed:
            job.cancel()
    check("contact_work_refusal_reports_recovery_for_prospective_and_retained",
          prospective_ok and retained_ok, [result, result2])


def pose_mode_case():
    """G5 & tk-flesh11/12/13 MUSTs: Pose Mode menu call ignores meshes whose Armature modifier is disabled in the
    viewport (even with show_render=True), preserves both local and linked same-name colliders by session_uid across
    the multi-mesh chooser, supports numeric mesh names, card edits, and global Undo."""
    from types import SimpleNamespace
    from angelo_agent import flesh as flesh_ops, flesh_body
    # Build a small external library blend containing a linked 'Chair' object to test same-name collider UIDs:
    lib_dir = Path(tempfile.mkdtemp())
    lib_path = str(lib_dir / "chair_lib.blend")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    lib_chair = grid(bpy.context.scene.collection, "Chair", size=0.5, cuts=2)
    lib_chair.location = (0.4, 0.0, 1.05)
    bpy.ops.wm.save_as_mainfile(filepath=lib_path)

    window, live, body, contact, _modifier = scene_with_body()
    arm = rig(live, "CharacterRig")
    arm_mod = body.modifiers.new("Armature", "ARMATURE")
    arm_mod.object = arm
    # Baked reference mesh with Armature modifier viewport-OFF, render-ON must still be ignored (tk-flesh13 MUST 2):
    ref_mesh = sphere(live, "RefMesh", 0.4)
    ref_mesh.hide_render = True
    ref_arm = ref_mesh.modifiers.new("Armature", "ARMATURE")
    ref_arm.object, ref_arm.show_viewport, ref_arm.show_render = arm, False, True
    # Local 'Chair' + directly linked 'Chair' with the SAME name in the same scene (tk-flesh13 MUST 1):
    local_chair = grid(live, "Chair", size=0.5, cuts=2)
    local_chair.location = (-0.4, 0.0, 1.05)
    with bpy.data.libraries.load(lib_path, link=True) as (data_from, data_to):
        data_to.objects = ["Chair"]
    linked_chair = data_to.objects[0]
    live.objects.link(linked_chair)
    bpy.context.view_layer.objects.active = arm
    arm.select_set(True)
    local_chair.select_set(True)
    linked_chair.select_set(True)
    body.select_set(False)
    ref_mesh.select_set(False)
    bpy.ops.object.mode_set(mode="POSE")
    window.view_layer.update()
    bpy.ops.ed.undo_push(message="Pose Mode baseline")
    in_pose = arm.mode == "POSE" and set(bpy.context.selected_objects) == {arm, local_chair, linked_chair}
    editing_name = flesh_ops.editing(bpy.context)
    try:
        flesh_body.check_mode(body)
        flesh_body.check_mode(arm)
        mode_ok = True
    except flesh_body.Refused:
        mode_ok = False
    registered_here = not hasattr(bpy.ops.angelo, "flesh")
    if registered_here:
        flesh_ops.register()
    try:
        try:
            # Exact menu call with NO body= argument: ignores viewport-off RefMesh, sets up Body + BOTH Chairs:
            add_rc = bpy.ops.angelo.flesh(card=False)
        except RuntimeError as error:
            add_rc = str(error)
        has_flesh = any(m.type == "FLESH" for m in body.modifiers)
        ref_untouched = not any(m.type == "FLESH" for m in ref_mesh.modifiers)
        body_cols = set(flesh_body.colliders(body, window.scene))
        chairs_attached = {local_chair, linked_chair}.issubset(body_cols)
        live_card = flesh_ops.Live([body], None, window.scene)
        applied = live_card.apply("strength", 0.75) if has_flesh else False
        mod = next((m for m in body.modifiers if m.type == "FLESH"), None)
        strength_ok = applied is True and mod is not None and abs(mod.strength - 0.75) < 1e-4 and live_card.editing == ""
        # Global Undo from Pose Mode undoes the card strength edit back to 1.0, then undoes setup:
        undo_ok = False
        if strength_ok:
            bpy.ops.ed.undo()
            b1 = bpy.data.objects.get("Body")
            m1 = next((m for m in b1.modifiers if m.type == "FLESH"), None) if b1 else None
            step1_ok = m1 is not None and abs(m1.strength - 1.0) < 1e-4
            bpy.ops.ed.undo()
            b2 = bpy.data.objects.get("Body")
            step2_ok = b2 is not None and not any(m.type == "FLESH" for m in b2.modifiers)
            undo_ok = step1_ok and step2_ok
        # Multi-mesh rig with numeric name "1001" + viewport-off RefMesh + BOTH local & linked Chairs:
        arm_now = bpy.data.objects["CharacterRig"]
        chairs_now = [o for o in bpy.context.scene.objects if o.name == "Chair"]
        num_mesh = sphere(bpy.context.scene.collection, "1001", 0.5)
        num_mesh.modifiers.new("Armature", "ARMATURE").object = arm_now
        num_mesh.select_set(False)
        bpy.context.view_layer.update()
        multi_sel = flesh_ops.selection(bpy.context)[0]
        offered = []

        class _FakeLayout:
            def operator(self, idname, text="", translate=True):
                item = SimpleNamespace(idname=idname, text=text, translate=translate)
                offered.append(item)
                return item

        popup_ctx = SimpleNamespace(
            view_layer=bpy.context.view_layer, scene=bpy.context.scene, selected_objects=[arm_now, *chairs_now],
            window=None, window_manager=SimpleNamespace(
                popup_menu=lambda draw, title="": draw(SimpleNamespace(layout=_FakeLayout()), None)),
        )
        fake_op = qa_operator.stand_in(
            flesh_ops.ANGELO_OT_flesh,
            bl_idname="angelo.flesh", body="", body_uid="", colliders="", collider_uids="",
            strength=-1.0, collider_influence=-1.0, card=False,
        )
        invoke_rc = flesh_ops.ANGELO_OT_flesh.invoke(fake_op, popup_ctx, None)
        picked = next((item for item in offered if item.text == "1001"), None)
        picked_ok = replay_ok = False
        if picked is not None:
            # Replay the exact operator properties the popup row recorded (matching Blender's Info editor):
            recorded = {k: v for k, v in vars(picked).items()
                        if k in ("body", "colliders", "body_uid", "collider_uids") and v}
            proj_path = str(lib_dir / "pose_project.blend")
            bpy.ops.wm.save_as_mainfile(filepath=proj_path)
            rc_pick = bpy.ops.angelo.flesh(**recorded, card=False)
            picked_cols = set(flesh_body.colliders(num_mesh, bpy.context.scene))
            picked_ok = (rc_pick == {"FINISHED"} and any(m.type == "FLESH" for m in num_mesh.modifiers)
                         and len(chairs_now) == 2 and set(chairs_now).issubset(picked_cols))
            bpy.ops.wm.open_mainfile(filepath=proj_path)
            if not hasattr(bpy.ops.angelo, "flesh"):
                flesh_ops.register()
            try:
                rc_replay = bpy.ops.angelo.flesh(**recorded, card=False)
            except RuntimeError as error:
                rc_replay = str(error)
            reopened_mesh = bpy.data.objects.get("1001")
            reopened_chairs = [o for o in bpy.context.scene.objects if o.name == "Chair"]
            reopened_cols = set(flesh_body.colliders(reopened_mesh, bpy.context.scene)) if reopened_mesh else set()
            replay_ok = (rc_replay == {"FINISHED"} and "body_uid" not in recorded and reopened_mesh is not None
                         and any(m.type == "FLESH" for m in reopened_mesh.modifiers)
                         and len(reopened_chairs) == 2 and set(reopened_chairs).issubset(reopened_cols))
        multi_ok = (multi_sel == [] and invoke_rc == {"INTERFACE"}
                    and {item.text for item in offered} == {"Body", "1001"} and picked_ok and replay_ok)
    finally:
        if bpy.context.view_layer.objects.active is not None:
            bpy.ops.object.mode_set(mode="OBJECT")
        if registered_here:
            flesh_ops.unregister()
    rc_out = sorted(add_rc) if isinstance(add_rc, set) else add_rc
    check("flesh_setup_and_card_edits_succeed_in_pose_mode",
          in_pose and editing_name is None and mode_ok and add_rc == {"FINISHED"}
          and has_flesh and ref_untouched and chairs_attached and strength_ok and undo_ok and multi_ok,
          [in_pose, editing_name, mode_ok, rc_out, has_flesh, ref_untouched, chairs_attached,
           strength_ok, undo_ok, multi_ok])


run("angelo-flesh-inputs", "FLESH_INPUTS_RESULTS",
    (empty_remesh_case, image_reload_case, locked_key_case, gasket_curve_case,
     rest_position_case, shared_rig_case, inherited_membership_case, refusals_case, pose_mode_case))
