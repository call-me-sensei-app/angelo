# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Parity, fallback safety, and performance benchmark suite for Angelo's native FFmpeg pipeline.

Run via:
    Angelo --background --factory-startup --python-exit-code 1 \
        --python tests/python/angelo_agent/test_blender_ffmpeg_perf.py
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from contextlib import contextmanager
import math
import platform
import tempfile
import time
import unittest

import bpy
import numpy as np


@contextmanager
def ffmpeg_env(**overrides):
    """Temporarily set ANGELO_FFMPEG_* environment toggles and restore cleanly afterward."""
    keys = ("ANGELO_FFMPEG_HW", "ANGELO_FFMPEG_HW_DEC", "ANGELO_FFMPEG_FAST_CSC")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        for k, v in overrides.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        yield
    finally:
        for k, old in saved.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old


def make_asymmetric_quadrant_pattern(width: int, height: int, frame_idx: int = 0) -> np.ndarray:
    """Create a bottom-up float32 (H, W, 4) sRGB test pattern with asymmetric quadrants.

    Layout in Blender's bottom-up coordinates (y=0 bottom, y=H-1 top):
      - Top-Left     (y >= H/2, x <  W/2): Vivid Red + gentle horizontal gradient
      - Top-Right    (y >= H/2, x >= W/2): Vivid Green + 16x16 checkerboard
      - Bottom-Left  (y <  H/2, x <  W/2): Vivid Blue + gentle vertical gradient
      - Bottom-Right (y <  H/2, x >= W/2): Vivid Yellow top-left patch + neutral gray ramp

    Any vertical flip, horizontal flip, R/B swap, or U/V swap immediately fails quadrant checks.
    """
    arr = np.empty((height, width, 4), dtype=np.float32)
    yy, xx = np.mgrid[0:height, 0:width]
    mid_y = max(1, (height // 2) & ~1) if height >= 4 else height // 2
    mid_x = max(1, (width // 2) & ~1) if width >= 4 else width // 2

    top = yy >= mid_y
    right = xx >= mid_x
    shift = (frame_idx * 3) % 24

    r = np.zeros((height, width), dtype=np.float32)
    g = np.zeros((height, width), dtype=np.float32)
    b = np.zeros((height, width), dtype=np.float32)

    # Top-Left: Vivid Red + horizontal gradient
    tl = top & ~right
    r[tl] = (205.0 + ((xx[tl] * 30.0) / max(mid_x, 1)) + shift * 0.5) / 255.0
    g[tl] = 28.0 / 255.0
    b[tl] = 32.0 / 255.0

    # Top-Right: Vivid Green + subtle 16x16 checkerboard
    tr = top & right
    chk = (((xx[tr] + frame_idx * 2) // 16) ^ (yy[tr] // 16)) & 1
    r[tr] = np.where(chk == 1, 36.0, 22.0) / 255.0
    g[tr] = np.where(chk == 1, 224.0, 184.0) / 255.0
    b[tr] = np.where(chk == 1, 44.0, 28.0) / 255.0

    # Bottom-Left: Vivid Blue + vertical gradient
    bl = ~top & ~right
    r[bl] = 32.0 / 255.0
    g[bl] = (40.0 + ((yy[bl] * 24.0) / max(mid_y, 1))) / 255.0
    b[bl] = (210.0 + ((yy[bl] * 30.0) / max(mid_y, 1))) / 255.0

    # Bottom-Right: Vivid Yellow patch in inner quadrant + neutral gray ramp in outer half
    br = ~top & right
    br_split = mid_x + ((((width - mid_x) // 2) & ~1) if (width - mid_x) >= 4 else (width - mid_x) // 2)
    yellow_patch = br & (xx < br_split)
    gray_ramp = br & ~yellow_patch
    r[yellow_patch] = 232.0 / 255.0
    g[yellow_patch] = 212.0 / 255.0
    b[yellow_patch] = (24.0 + shift) / 255.0

    ramp_span = max(width - br_split, 1)
    gray_val = np.clip((xx[gray_ramp] - br_split) / ramp_span, 0.0, 1.0)
    gray_u8 = 32.0 + gray_val * 192.0
    r[gray_ramp] = gray_u8 / 255.0
    g[gray_ramp] = gray_u8 / 255.0
    b[gray_ramp] = gray_u8 / 255.0

    arr[..., 0] = np.clip(r, 0.0, 1.0)
    arr[..., 1] = np.clip(g, 0.0, 1.0)
    arr[..., 2] = np.clip(b, 0.0, 1.0)
    arr[..., 3] = 1.0
    return arr


def save_rgba_bmp(arr: np.ndarray, filepath: str) -> None:
    """Save a (H, W, 4) float32 bottom-up RGBA array to an uncompressed BMP via Blender."""
    height, width, _ = arr.shape
    img = bpy.data.images.new("_angelo_tmp_bmp", width, height, alpha=False)
    try:
        img.pixels.foreach_set(arr.ravel())
        img.filepath_raw = filepath
        img.file_format = "BMP"
        img.save()
    finally:
        bpy.data.images.remove(img)


def setup_vse_ffmpeg_scene(
    width: int,
    height: int,
    num_frames: int,
    container: str,
    codec: str,
    crf: str,
    preset: str = "GOOD",
    video_bitrate: int = 6000,
    fps: int = 30,
):
    """Reset to clean factory scene configured for 1:1 Standard sRGB VSE FFmpeg output."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.fps = fps
    scene.render.fps_base = 1.0
    scene.frame_start = 1
    scene.frame_end = num_frames
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0
    scene.render.use_sequencer = True
    scene.render.use_compositing = False
    scene.render.use_file_extension = False

    im = scene.render.image_settings
    if hasattr(im, "media_type"):
        im.media_type = "VIDEO"
    im.file_format = "FFMPEG"
    im.color_mode = "RGB"
    im.color_depth = "8"

    ff = scene.render.ffmpeg
    ff.format = container
    ff.codec = codec
    ff.constant_rate_factor = crf
    ff.ffmpeg_preset = preset
    ff.video_bitrate = video_bitrate
    ff.gopsize = 18
    ff.use_max_b_frames = False
    ff.audio_codec = "NONE"
    return scene


def get_vse_strips(scene):
    se = scene.sequence_editor or scene.sequence_editor_create()
    return se.strips if hasattr(se, "strips") else se.sequences


def set_strip_duration(strip, duration: int) -> None:
    if hasattr(strip, "duration"):
        strip.duration = duration
    else:
        strip.frame_final_duration = duration


def encode_image_sequence(
    bmp_dir: str,
    bmp_names: list[str],
    out_path: str,
    width: int,
    height: int,
    num_frames: int,
    container: str = "MPEG4",
    codec: str = "H264",
    crf: str = "HIGH",
    preset: str = "GOOD",
    video_bitrate: int = 6000,
) -> float:
    """Encode a cached BMP sequence via Blender's native FFmpeg movie writer. Returns wall ms."""
    scene = setup_vse_ffmpeg_scene(
        width=width,
        height=height,
        num_frames=num_frames,
        container=container,
        codec=codec,
        crf=crf,
        preset=preset,
        video_bitrate=video_bitrate,
    )
    strips = get_vse_strips(scene)
    strip = strips.new_image("seq", os.path.join(bmp_dir, bmp_names[0]), 1, 1)
    for i in range(1, num_frames):
        strip.elements.append(bmp_names[i % len(bmp_names)])
    set_strip_duration(strip, num_frames)

    scene.render.filepath = out_path
    t0 = time.perf_counter()
    bpy.ops.render.render(animation=True)
    return (time.perf_counter() - t0) * 1000.0


def decode_movie_frame0_and_meta(movie_path: str) -> tuple[np.ndarray, int, int, int]:
    """Decode frame 0 and container metadata via Blender's native MovieReader (`bpy.data.images`)."""
    img = bpy.data.images.load(movie_path, check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        dur = int(img.frame_duration)
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        return px.reshape((h, w, 4)), w, h, dur
    finally:
        bpy.data.images.remove(img)


def decode_movie_frame_via_vse(movie_path: str, frame_number: int, width: int, height: int) -> np.ndarray:
    """Decode an arbitrary 1-based frame via Blender's VSE MovieStrip to test seeking & decode."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.render.use_sequencer = True
    scene.render.use_compositing = False
    scene.render.use_file_extension = False
    im = scene.render.image_settings
    if hasattr(im, "media_type"):
        im.media_type = "IMAGE"
    im.file_format = "BMP"
    im.color_mode = "RGB"

    strips = get_vse_strips(scene)
    strips.new_movie("mov", movie_path, 1, 1)
    scene.frame_set(frame_number)

    with tempfile.TemporaryDirectory() as tmpd:
        out_bmp = os.path.join(tmpd, "decoded.bmp")
        scene.render.filepath = out_bmp
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(out_bmp, check_existing=False)
        try:
            px = np.empty(width * height * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            return px.reshape((height, width, 4))
        finally:
            bpy.data.images.remove(img)


def compute_rgb_psnr_and_mae(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """Return (PSNR in dB, MAE in [0..255] units) comparing two float32 [0..1] RGBA arrays."""
    diff = (a[..., :3] - b[..., :3]) * 255.0
    mae = float(np.mean(np.abs(diff)))
    mse = float(np.mean(diff * diff))
    psnr = 99.0 if mse < 1e-9 else 10.0 * math.log10((255.0 * 255.0) / mse)
    return psnr, mae


class TestAngeloFFmpegPerfAndParity(unittest.TestCase):
    def _assert_quadrant_colors(self, decoded: np.ndarray, label: str, tol_u8: float = 14.0):
        """Assert bottom-up quadrant centers match expected Red/Green/Blue/Yellow+Gray colors."""
        h, w, _ = decoded.shape
        u8 = decoded[..., :3] * 255.0

        # Sample interior patches (avoiding edges/borders) in Blender's bottom-up coordinates:
        tl = u8[(3 * h) // 4, w // 4]  # Top-Left: Red (~220, 28, 32)
        tr = u8[(3 * h) // 4, (3 * w) // 4]  # Top-Right: Green (~29, 204, 36)
        bl = u8[h // 4, w // 4]  # Bottom-Left: Blue (~32, 52, 225)
        br_yel = u8[h // 4, (5 * w) // 8]  # Bottom-Right inner: Yellow (~232, 212, 24+)
        br_gray = u8[h // 4, (7 * w) // 8]  # Bottom-Right outer: Neutral gray (R ~= G ~= B)

        self.assertGreater(tl[0], 180.0, f"{label}: TL not Red (got {tl}) - possible flip or channel swap!")
        self.assertLess(tl[1], 60.0, f"{label}: TL G too high (got {tl})")
        self.assertLess(tl[2], 60.0, f"{label}: TL B too high (got {tl})")

        self.assertGreater(tr[1], 160.0, f"{label}: TR not Green (got {tr}) - possible flip or channel swap!")
        self.assertLess(tr[0], 70.0, f"{label}: TR R too high (got {tr})")
        self.assertLess(tr[2], 70.0, f"{label}: TR B too high (got {tr})")

        self.assertGreater(bl[2], 180.0, f"{label}: BL not Blue (got {bl}) - possible flip or channel swap!")
        self.assertLess(bl[0], 70.0, f"{label}: BL R too high (got {bl})")
        self.assertLess(bl[1], 90.0, f"{label}: BL G too high (got {bl})")

        self.assertGreater(br_yel[0], 190.0, f"{label}: BR Yellow R too low (got {br_yel})")
        self.assertGreater(br_yel[1], 175.0, f"{label}: BR Yellow G too low (got {br_yel})")
        self.assertLess(br_yel[2], 80.0, f"{label}: BR Yellow B too high (got {br_yel})")

        # Neutral gray check ensures zero chroma drift / U-V swap.
        self.assertLess(
            float(np.max(br_gray) - np.min(br_gray)),
            tol_u8,
            f"{label}: BR neutral gray has chroma tint (got {br_gray})",
        )

    def _run_codec_parity_test(self, codec: str, width: int = 1920, height: int = 1080, num_frames: int = 8):
        with tempfile.TemporaryDirectory() as tmpd:
            ref_frames = []
            bmp_names = []
            for i in range(num_frames):
                arr = make_asymmetric_quadrant_pattern(width, height, frame_idx=i)
                ref_frames.append(arr)
                fn = f"ref_{i:03d}.bmp"
                save_rgba_bmp(arr, os.path.join(tmpd, fn))
                bmp_names.append(fn)

            mp4_hw = os.path.join(tmpd, f"{codec.lower()}_hw.mp4")
            mp4_sw = os.path.join(tmpd, f"{codec.lower()}_sw.mp4")

            with ffmpeg_env(ANGELO_FFMPEG_HW=1, ANGELO_FFMPEG_FAST_CSC=1):
                encode_image_sequence(
                    tmpd, bmp_names, mp4_hw, width, height, num_frames, "MPEG4", codec, "HIGH", "GOOD"
                )
            with ffmpeg_env(ANGELO_FFMPEG_HW=0, ANGELO_FFMPEG_FAST_CSC=0):
                encode_image_sequence(
                    tmpd, bmp_names, mp4_sw, width, height, num_frames, "MPEG4", codec, "HIGH", "GOOD"
                )

            self.assertTrue(os.path.isfile(mp4_hw) and os.path.getsize(mp4_hw) > 0)
            self.assertTrue(os.path.isfile(mp4_sw) and os.path.getsize(mp4_sw) > 0)

            # Decode both MP4s with fast HW+SIMD decode AND pure SW+swscale decode.
            decoded_hw_fast = None
            decoded_hw_swdec = None
            for label, path, dec_hw, dec_csc in [
                (f"{codec} HW-enc/HW-dec", mp4_hw, 1, 1),
                (f"{codec} HW-enc/SW-dec", mp4_hw, 0, 0),
                (f"{codec} SW-enc/HW-dec", mp4_sw, 1, 1),
                (f"{codec} SW-enc/SW-dec", mp4_sw, 0, 0),
            ]:
                with ffmpeg_env(ANGELO_FFMPEG_HW_DEC=dec_hw, ANGELO_FFMPEG_FAST_CSC=dec_csc):
                    px, dw, dh, dur = decode_movie_frame0_and_meta(path)
                self.assertEqual((dw, dh), (width, height), f"{label}: dimension mismatch")
                self.assertEqual(dur, num_frames, f"{label}: frame count mismatch")
                self._assert_quadrant_colors(px, label)
                psnr, mae = compute_rgb_psnr_and_mae(px, ref_frames[0])
                print(f"  [PARITY] {label:22s} ({width}x{height}): PSNR={psnr:.2f} dB, MAE={mae:.2f}/255")
                self.assertGreaterEqual(psnr, 33.0, f"{label}: PSNR too low ({psnr:.2f} dB)")
                self.assertLessEqual(mae, 4.0, f"{label}: MAE too high ({mae:.2f}/255)")
                if label.endswith("HW-enc/HW-dec"):
                    decoded_hw_fast = px
                elif label.endswith("HW-enc/SW-dec"):
                    decoded_hw_swdec = px

            # Verify fast SIMD NV12/YUV420P decode matches libswscale decode within ~1 LSB!
            dec_psnr, dec_mae = compute_rgb_psnr_and_mae(decoded_hw_fast, decoded_hw_swdec)
            print(f"  [DEC-PARITY] {codec} fast-vs-sws decode: PSNR={dec_psnr:.2f} dB, MAE={dec_mae:.3f}/255")
            self.assertGreaterEqual(dec_psnr, 44.0, f"{codec}: fast decode drifted from swscale")
            self.assertLessEqual(dec_mae, 1.5, f"{codec}: fast decode MAE too high vs swscale")

            # Verify multi-frame seek/decode on a later frame (frame N-1) via VSE MovieStrip.
            target_idx = num_frames - 1
            with ffmpeg_env(ANGELO_FFMPEG_HW_DEC=1, ANGELO_FFMPEG_FAST_CSC=1):
                late_px = decode_movie_frame_via_vse(mp4_hw, target_idx + 1, width, height)
            self._assert_quadrant_colors(late_px, f"{codec} frame {target_idx + 1}")
            late_psnr, late_mae = compute_rgb_psnr_and_mae(late_px, ref_frames[target_idx])
            self.assertGreaterEqual(late_psnr, 32.0, f"{codec}: late frame PSNR too low ({late_psnr:.2f})")
            self.assertLessEqual(late_mae, 4.5, f"{codec}: late frame MAE too high ({late_mae:.2f})")

    def test_h264_orientation_and_color_parity_1080p(self):
        self._run_codec_parity_test("H264", width=1920, height=1080, num_frames=8)

    def test_hevc_orientation_and_color_parity_1080p(self):
        self._run_codec_parity_test("H265", width=1920, height=1080, num_frames=8)

    def test_non_multiple_of_16_simd_tail_parity(self):
        """322x182 is even but not divisible by 16, exercising both NEON/AVX2 body and scalar tail."""
        self._run_codec_parity_test("H264", width=322, height=182, num_frames=6)

    def test_lossless_h264_fallback_safety(self):
        """CRF='LOSSLESS' (YUV444P) must transparently fall back to software encode & decode."""
        width, height, num_frames = 320, 180, 6
        with tempfile.TemporaryDirectory() as tmpd:
            ref = make_asymmetric_quadrant_pattern(width, height, 0)
            fn = "lossless_ref.bmp"
            save_rgba_bmp(ref, os.path.join(tmpd, fn))
            out_mp4 = os.path.join(tmpd, "lossless_h264.mp4")

            with ffmpeg_env(ANGELO_FFMPEG_HW=1, ANGELO_FFMPEG_HW_DEC=1, ANGELO_FFMPEG_FAST_CSC=1):
                encode_image_sequence(
                    tmpd, [fn], out_mp4, width, height, num_frames, "MPEG4", "H264", "LOSSLESS", "GOOD"
                )
                self.assertTrue(os.path.isfile(out_mp4) and os.path.getsize(out_mp4) > 0)
                px, dw, dh, dur = decode_movie_frame0_and_meta(out_mp4)

            self.assertEqual((dw, dh), (width, height))
            self.assertEqual(dur, num_frames)
            self._assert_quadrant_colors(px, "H264 LOSSLESS")
            psnr, mae = compute_rgb_psnr_and_mae(px, ref)
            print(f"  [LOSSLESS] H264 4:4:4 fallback: PSNR={psnr:.2f} dB, MAE={mae:.3f}/255")
            self.assertGreaterEqual(psnr, 42.0, f"Lossless H.264 PSNR unexpectedly low ({psnr:.2f} dB)")

    def test_cbr_small_and_odd_dimension_fallbacks(self):
        """Verify CBR bitrate mode, tiny (<64px) H.264, and odd-dimension FFV1 fall back safely."""
        with tempfile.TemporaryDirectory() as tmpd:
            # 1) CBR bitrate mode with HW=1 (CRF='NONE').
            ref_cbr = make_asymmetric_quadrant_pattern(640, 360, 0)
            fn_cbr = "cbr.bmp"
            save_rgba_bmp(ref_cbr, os.path.join(tmpd, fn_cbr))
            out_cbr = os.path.join(tmpd, "cbr_h264.mp4")
            with ffmpeg_env(ANGELO_FFMPEG_HW=1, ANGELO_FFMPEG_HW_DEC=1, ANGELO_FFMPEG_FAST_CSC=1):
                encode_image_sequence(
                    tmpd, [fn_cbr], out_cbr, 640, 360, 6, "MPEG4", "H264", "NONE", "GOOD", video_bitrate=8000
                )
                px, dw, dh, dur = decode_movie_frame0_and_meta(out_cbr)
            self.assertEqual((dw, dh, dur), (640, 360, 6))
            self._assert_quadrant_colors(px, "H264 CBR")

            # 2) Small dimensions (48x48 < 64) -> software encoder fallback.
            ref_small = make_asymmetric_quadrant_pattern(48, 48, 0)
            fn_small = "small.bmp"
            save_rgba_bmp(ref_small, os.path.join(tmpd, fn_small))
            out_small = os.path.join(tmpd, "small_h264.mp4")
            with ffmpeg_env(ANGELO_FFMPEG_HW=1, ANGELO_FFMPEG_HW_DEC=1, ANGELO_FFMPEG_FAST_CSC=1):
                encode_image_sequence(
                    tmpd, [fn_small], out_small, 48, 48, 4, "MPEG4", "H264", "HIGH", "GOOD"
                )
                _, dw, dh, dur = decode_movie_frame0_and_meta(out_small)
            self.assertEqual((dw, dh, dur), (48, 48, 4))

            # 3) Odd dimensions (127x63) with FFV1/MKV -> swscale + software fallback, zero crash.
            ref_odd = make_asymmetric_quadrant_pattern(127, 63, 0)
            fn_odd = "odd.bmp"
            save_rgba_bmp(ref_odd, os.path.join(tmpd, fn_odd))
            out_odd = os.path.join(tmpd, "odd_ffv1.mkv")
            with ffmpeg_env(ANGELO_FFMPEG_HW=1, ANGELO_FFMPEG_HW_DEC=1, ANGELO_FFMPEG_FAST_CSC=1):
                encode_image_sequence(
                    tmpd, [fn_odd], out_odd, 127, 63, 4, "MKV", "FFV1", "NONE", "GOOD"
                )
                px_odd, dw, dh, dur = decode_movie_frame0_and_meta(out_odd)
            self.assertEqual((dw, dh, dur), (127, 63, 4))
            self._assert_quadrant_colors(px_odd, "Odd 127x63 FFV1")

    def test_performance_benchmark_1080p(self):
        """Benchmark 120 frames of 1920x1080 H.264 (and 60 frames HEVC): stock vs optimized."""
        width, height = 1920, 1080
        h264_frames = 120
        hevc_frames = 60

        def _bench_animated_strip(bmp_path, out_path, nframes, codec, preset):
            setup_vse_ffmpeg_scene(width, height, nframes, "MPEG4", codec, "MEDIUM", preset)
            scene = bpy.context.scene
            strips = get_vse_strips(scene)
            st = strips.new_image("bench_tex", bmp_path, 1, 1)
            set_strip_duration(st, nframes)
            st.transform.offset_x = 0.0
            st.transform.keyframe_insert("offset_x", frame=1)
            st.transform.offset_x = 240.0
            st.transform.keyframe_insert("offset_x", frame=nframes)
            st.transform.offset_y = 0.0
            st.transform.keyframe_insert("offset_y", frame=1)
            st.transform.offset_y = 120.0
            st.transform.keyframe_insert("offset_y", frame=nframes)
            scene.render.filepath = out_path
            t0 = time.perf_counter()
            bpy.ops.render.render(animation=True)
            return (time.perf_counter() - t0) * 1000.0

        with tempfile.TemporaryDirectory() as tmpd:
            # Generate 1 high-detail textured 1080p BMP and animate its VSE pan/offset so every
            # frame has unique moving pixels without thrashing 90+ MB of disk BMP I/O per run.
            rng = np.random.default_rng(1337)
            yy, xx = np.mgrid[0:height, 0:width]
            grain = rng.uniform(0.0, 0.08, size=(height, width)).astype(np.float32)
            arr = np.empty((height, width, 4), dtype=np.float32)
            arr[..., 0] = np.clip((xx / width) * 0.70 + ((xx // 16 ^ yy // 16) & 1) * 0.20 + grain, 0.0, 1.0)
            arr[..., 1] = np.clip((yy / height) * 0.70 + (((xx + yy) // 24) & 1) * 0.20 + grain, 0.0, 1.0)
            arr[..., 2] = np.clip((((xx ^ yy) % 128) / 128.0) * 0.70 + grain, 0.0, 1.0)
            arr[..., 3] = 1.0
            bmp_path = os.path.join(tmpd, "bench_tex.bmp")
            save_rgba_bmp(arr, bmp_path)

            # Warmup (populates VideoToolbox session daemon / OS filesystem page cache).
            with ffmpeg_env(ANGELO_FFMPEG_HW=1, ANGELO_FFMPEG_FAST_CSC=1):
                _bench_animated_strip(bmp_path, os.path.join(tmpd, "warmup.mp4"), 8, "H264", "GOOD")

            # --- H.264 120 frames 1080p ---
            out_h264_stock = os.path.join(tmpd, "bench_h264_stock.mp4")
            out_h264_opt = os.path.join(tmpd, "bench_h264_opt.mp4")

            with ffmpeg_env(ANGELO_FFMPEG_HW=0, ANGELO_FFMPEG_FAST_CSC=0):
                h264_stock_ms = _bench_animated_strip(bmp_path, out_h264_stock, h264_frames, "H264", "GOOD")
            with ffmpeg_env(ANGELO_FFMPEG_HW=1, ANGELO_FFMPEG_FAST_CSC=1):
                h264_opt_ms = _bench_animated_strip(bmp_path, out_h264_opt, h264_frames, "H264", "GOOD")

            h264_stock_fps = h264_frames * 1000.0 / max(h264_stock_ms, 1e-6)
            h264_opt_fps = h264_frames * 1000.0 / max(h264_opt_ms, 1e-6)
            h264_speedup = h264_stock_ms / max(h264_opt_ms, 1e-6)

            print(
                f"\n[BENCH H.264 {h264_frames}x 1080p]\n"
                f"  Stock (HW=0, FAST_CSC=0):     {h264_stock_ms:7.1f} ms ({h264_stock_fps:6.1f} fps) "
                f"size={os.path.getsize(out_h264_stock) / 1024.0:.1f} KB\n"
                f"  Optimized (HW=1, FAST_CSC=1): {h264_opt_ms:7.1f} ms ({h264_opt_fps:6.1f} fps) "
                f"size={os.path.getsize(out_h264_opt) / 1024.0:.1f} KB\n"
                f"  Speedup: {h264_speedup:.2f}x"
            )

            _, dw, dh, dur = decode_movie_frame0_and_meta(out_h264_opt)
            self.assertEqual((dw, dh, dur), (width, height, h264_frames))

            # --- HEVC (H.265) 60 frames 1080p (BEST preset highlights HEVC HW acceleration) ---
            out_hevc_stock = os.path.join(tmpd, "bench_hevc_stock.mp4")
            out_hevc_opt = os.path.join(tmpd, "bench_hevc_opt.mp4")

            with ffmpeg_env(ANGELO_FFMPEG_HW=0, ANGELO_FFMPEG_FAST_CSC=0):
                hevc_stock_ms = _bench_animated_strip(bmp_path, out_hevc_stock, hevc_frames, "H265", "BEST")
            with ffmpeg_env(ANGELO_FFMPEG_HW=1, ANGELO_FFMPEG_FAST_CSC=1):
                hevc_opt_ms = _bench_animated_strip(bmp_path, out_hevc_opt, hevc_frames, "H265", "BEST")

            hevc_stock_fps = hevc_frames * 1000.0 / max(hevc_stock_ms, 1e-6)
            hevc_opt_fps = hevc_frames * 1000.0 / max(hevc_opt_ms, 1e-6)
            hevc_speedup = hevc_stock_ms / max(hevc_opt_ms, 1e-6)

            print(
                f"[BENCH HEVC  {hevc_frames}x 1080p]\n"
                f"  Stock (HW=0, FAST_CSC=0):     {hevc_stock_ms:7.1f} ms ({hevc_stock_fps:6.1f} fps) "
                f"size={os.path.getsize(out_hevc_stock) / 1024.0:.1f} KB\n"
                f"  Optimized (HW=1, FAST_CSC=1): {hevc_opt_ms:7.1f} ms ({hevc_opt_fps:6.1f} fps) "
                f"size={os.path.getsize(out_hevc_opt) / 1024.0:.1f} KB\n"
                f"  Speedup: {hevc_speedup:.2f}x\n"
            )

            _, dw, dh, dur = decode_movie_frame0_and_meta(out_hevc_opt)
            self.assertEqual((dw, dh, dur), (width, height, hevc_frames))

            if platform.system() == "Darwin" and platform.machine() == "arm64":
                # Conservative thresholds to avoid flakiness under concurrent load while still
                # proving real hardware + SIMD acceleration is active.
                self.assertGreaterEqual(
                    h264_speedup, 1.35, f"Expected meaningful H.264 speedup on Apple Silicon, got {h264_speedup:.2f}x"
                )
                self.assertGreaterEqual(
                    hevc_speedup, 2.50, f"Expected major HEVC speedup on Apple Silicon, got {hevc_speedup:.2f}x"
                )


def main():
    # Strip Blender's own CLI arguments so unittest sees only script args after '--'.
    argv = [sys.argv[0]]
    if "--" in sys.argv:
        argv.extend(sys.argv[sys.argv.index("--") + 1 :])
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestAngeloFFmpegPerfAndParity)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("ANGELO_FFMPEG_PERF_TEST_OK", flush=True)


if __name__ == "__main__":
    main()
