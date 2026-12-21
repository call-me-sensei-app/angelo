/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup imbuf
 *
 * High-performance FFmpeg helpers for Angelo:
 * - Runtime environment controls for hardware acceleration & fast color conversion.
 * - Platform hardware encoder candidate selection & pixel-format negotiation.
 * - Multi-threaded SIMD fused vertical-flip RGBA <-> NV12 / YUV420P color conversion.
 */

#ifdef WITH_FFMPEG

#  include <cstdint>

extern "C" {
#  include <libavcodec/avcodec.h>
#  include <libavutil/pixfmt.h>
}

namespace blender {

/**
 * Runtime feature toggles (evaluated dynamically so tests can A/B toggle in-process):
 * - ANGELO_FFMPEG_HW       (default 1; 0 disables hardware encoding)
 * - ANGELO_FFMPEG_HW_DEC   (default 1; 0 disables hardware decoding)
 * - ANGELO_FFMPEG_FAST_CSC (default 1; 0 disables SIMD fused flip + color conversion)
 */
bool angelo_ffmpeg_hw_encode_enabled();
bool angelo_ffmpeg_hw_decode_enabled();
bool angelo_ffmpeg_fast_csc_enabled();

enum class AngeloHwEncoderKind {
  None = 0,
  VideoToolbox,
  Nvenc,
  Qsv,
  Amf,
};

struct AngeloHwEncoderCandidate {
  const char *name;
  AngeloHwEncoderKind kind;
};

/**
 * Populate `out_candidates` with platform-ordered hardware encoder names for `codec_id`.
 * Returns the number of candidates written (at most `max_candidates`).
 */
int angelo_ffmpeg_hw_encoder_candidates(AVCodecID codec_id,
                                        AngeloHwEncoderCandidate *out_candidates,
                                        int max_candidates);

/**
 * Select the best CPU-writable software pixel format accepted by a hardware encoder.
 * Prefers AV_PIX_FMT_NV12 (zero-copy native input for VideoToolbox/NVENC/QSV/AMF),
 * falling back to AV_PIX_FMT_YUV420P (or AV_PIX_FMT_P210LE for 10-bit ProRes 422).
 * Returns AV_PIX_FMT_NONE if no supported CPU-writable pixel format is advertised.
 */
AVPixelFormat angelo_ffmpeg_hw_pick_pix_fmt(AVCodecContext *c,
                                            const AVCodec *codec,
                                            AVCodecID codec_id);

/**
 * Ensure `frame` has uniquely owned writable buffers WITHOUT copying stale pixels from the
 * previous frame (eliminates dead 3-12 MB copies when the caller overwrites the entire frame).
 * Preserves format/width/height and returns 0 on success or a negative AVERROR on failure.
 */
int angelo_make_frame_writable_discard(AVFrame *frame);

/**
 * Check whether the fused SIMD bottom-up RGBA -> top-down YUV path can handle the frame.
 */
bool angelo_can_fast_rgba_to_yuv(int width,
                                 int height,
                                 AVPixelFormat dst_pix_fmt,
                                 AVColorSpace color_space);

/**
 * Check whether the fused SIMD top-down YUV -> bottom-up RGBA path can handle the frame.
 */
bool angelo_can_fast_yuv_to_rgba(int width,
                                 int height,
                                 AVPixelFormat src_pix_fmt,
                                 AVColorSpace color_space);

/**
 * Fused vertical flip + RGBA -> NV12 color conversion (8-bit, 2x2 chroma box average).
 * `src_rgba` is Blender's bottom-up RGBA buffer (row 0 = bottom); output planes are top-down.
 */
bool angelo_rgba_to_nv12_flipped(const uint8_t *src_rgba,
                                 int src_stride,
                                 uint8_t *dst_y,
                                 int dst_y_stride,
                                 uint8_t *dst_uv,
                                 int dst_uv_stride,
                                 int width,
                                 int height,
                                 AVColorSpace color_space,
                                 bool full_range);

/**
 * Fused vertical flip + RGBA -> YUV420P color conversion (8-bit, 2x2 chroma box average).
 * `src_rgba` is Blender's bottom-up RGBA buffer (row 0 = bottom); output planes are top-down.
 */
bool angelo_rgba_to_yuv420p_flipped(const uint8_t *src_rgba,
                                    int src_stride,
                                    uint8_t *dst_y,
                                    int dst_y_stride,
                                    uint8_t *dst_u,
                                    int dst_u_stride,
                                    uint8_t *dst_v,
                                    int dst_v_stride,
                                    int width,
                                    int height,
                                    AVColorSpace color_space,
                                    bool full_range);

/**
 * Fused vertical flip + NV12 -> RGBA color conversion (8-bit, sets alpha = 255).
 * Input planes are top-down; `dst_rgba` is Blender's bottom-up RGBA buffer (row 0 = bottom).
 */
bool angelo_nv12_to_rgba_flipped(const uint8_t *src_y,
                                 int src_y_stride,
                                 const uint8_t *src_uv,
                                 int src_uv_stride,
                                 uint8_t *dst_rgba,
                                 int dst_stride,
                                 int width,
                                 int height,
                                 AVColorSpace color_space,
                                 bool full_range);

/**
 * Fused vertical flip + YUV420P/YUVJ420P -> RGBA color conversion (8-bit, sets alpha = 255).
 * Input planes are top-down; `dst_rgba` is Blender's bottom-up RGBA buffer (row 0 = bottom).
 */
bool angelo_yuv420p_to_rgba_flipped(const uint8_t *src_y,
                                    int src_y_stride,
                                    const uint8_t *src_u,
                                    int src_u_stride,
                                    const uint8_t *src_v,
                                    int src_v_stride,
                                    uint8_t *dst_rgba,
                                    int dst_stride,
                                    int width,
                                    int height,
                                    AVColorSpace color_space,
                                    bool full_range);

}  // namespace blender

#endif /* WITH_FFMPEG */
