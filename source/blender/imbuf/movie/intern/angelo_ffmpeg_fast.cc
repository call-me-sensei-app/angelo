/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup imbuf
 */

#ifdef WITH_FFMPEG

#  include "angelo_ffmpeg_fast.hh"

#  include <algorithm>
#  include <cctype>
#  include <cstdlib>
#  include <cstring>

#  include "BLI_index_range.hh"
#  include "BLI_task.hh"
#  include "BLI_utildefines.hh"

#  if defined(_M_ARM64) && defined(_MSC_VER)
#    include <arm64_neon.h>
#    define ANGELO_CSC_NEON 1
#  elif defined(__aarch64__) || defined(_M_ARM64)
#    include <arm_neon.h>
#    define ANGELO_CSC_NEON 1
#  elif defined(__AVX2__)
#    include <immintrin.h>
#    define ANGELO_CSC_AVX2 1
#  elif defined(__SSE2__) || defined(_M_X64)
#    include <emmintrin.h>
#    define ANGELO_CSC_SSE2 1
#  endif

extern "C" {
#  include "ffmpeg_compat.h"
}

namespace blender {

/* -------------------------------------------------------------------- */
/** \name Runtime Environment Toggles
 * \{ */

static bool env_flag_enabled(const char *name, const bool default_value)
{
  const char *val = std::getenv(name);
  if (val == nullptr || val[0] == '\0') {
    return default_value;
  }
  /* Case-insensitive check for explicit falsey strings: "0", "false", "no", "off". */
  if (val[0] == '0' && val[1] == '\0') {
    return false;
  }
  auto eq_ci = [](const char *a, const char *b) {
    while (*a != '\0' && *b != '\0') {
      if (std::tolower(static_cast<unsigned char>(*a)) !=
          std::tolower(static_cast<unsigned char>(*b)))
      {
        return false;
      }
      a++;
      b++;
    }
    return *a == '\0' && *b == '\0';
  };
  if (eq_ci(val, "false") || eq_ci(val, "no") || eq_ci(val, "off")) {
    return false;
  }
  return true;
}

bool angelo_ffmpeg_hw_encode_enabled()
{
  return env_flag_enabled("ANGELO_FFMPEG_HW", true);
}

bool angelo_ffmpeg_hw_decode_enabled()
{
  return env_flag_enabled("ANGELO_FFMPEG_HW_DEC", true);
}

bool angelo_ffmpeg_fast_csc_enabled()
{
  return env_flag_enabled("ANGELO_FFMPEG_FAST_CSC", true);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Hardware Encoder Probing & Pixel Format Selection
 * \{ */

int angelo_ffmpeg_hw_encoder_candidates(const AVCodecID codec_id,
                                        AngeloHwEncoderCandidate *out_candidates,
                                        const int max_candidates)
{
  if (out_candidates == nullptr || max_candidates <= 0) {
    return 0;
  }
  int count = 0;
  auto push = [&](const char *name, const AngeloHwEncoderKind kind) {
    if (count < max_candidates) {
      out_candidates[count++] = {name, kind};
    }
  };

#  if defined(__APPLE__)
  switch (codec_id) {
    case AV_CODEC_ID_H264:
      push("h264_videotoolbox", AngeloHwEncoderKind::VideoToolbox);
      break;
    case AV_CODEC_ID_H265:
      push("hevc_videotoolbox", AngeloHwEncoderKind::VideoToolbox);
      break;
    case AV_CODEC_ID_PRORES:
      push("prores_videotoolbox", AngeloHwEncoderKind::VideoToolbox);
      break;
    default:
      break;
  }
#  else
  switch (codec_id) {
    case AV_CODEC_ID_H264:
      push("h264_nvenc", AngeloHwEncoderKind::Nvenc);
      push("h264_qsv", AngeloHwEncoderKind::Qsv);
      push("h264_amf", AngeloHwEncoderKind::Amf);
      break;
    case AV_CODEC_ID_H265:
      push("hevc_nvenc", AngeloHwEncoderKind::Nvenc);
      push("hevc_qsv", AngeloHwEncoderKind::Qsv);
      push("hevc_amf", AngeloHwEncoderKind::Amf);
      break;
    default:
      break;
  }
#  endif

  return count;
}

AVPixelFormat angelo_ffmpeg_hw_pick_pix_fmt(AVCodecContext *c,
                                            const AVCodec *codec,
                                            const AVCodecID codec_id)
{
  const enum AVPixelFormat *pix_fmts = ffmpeg_get_pix_fmts(c, codec);
  if (pix_fmts == nullptr) {
    return (codec_id == AV_CODEC_ID_PRORES) ? AV_PIX_FMT_NONE : AV_PIX_FMT_NV12;
  }

  auto supports = [&](const AVPixelFormat fmt) {
    for (int i = 0; pix_fmts[i] != AV_PIX_FMT_NONE; i++) {
      if (pix_fmts[i] == fmt) {
        return true;
      }
    }
    return false;
  };

  if (codec_id == AV_CODEC_ID_PRORES) {
    /* 10-bit 4:2:2 semi-planar format accepted directly by prores_videotoolbox. */
    if (supports(AV_PIX_FMT_P210LE)) {
      return AV_PIX_FMT_P210LE;
    }
    return AV_PIX_FMT_NONE;
  }

  /* Prefer NV12: native zero-copy semi-planar layout for Apple Media Engine, NVENC, QSV, AMF. */
  if (supports(AV_PIX_FMT_NV12)) {
    return AV_PIX_FMT_NV12;
  }
  if (supports(AV_PIX_FMT_YUV420P)) {
    return AV_PIX_FMT_YUV420P;
  }
  return AV_PIX_FMT_NONE;
}

int angelo_make_frame_writable_discard(AVFrame *frame)
{
  if (frame == nullptr) {
    return AVERROR(EINVAL);
  }
  if (av_frame_is_writable(frame)) {
    return 0;
  }
  const int fmt = frame->format;
  const int w = frame->width;
  const int h = frame->height;
  av_frame_unref(frame);
  frame->format = fmt;
  frame->width = w;
  frame->height = h;
  return av_frame_get_buffer(frame, int(ffmpeg_get_buffer_alignment()));
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Color Conversion Coefficients & Eligibility
 * \{ */

namespace {

enum class FastMatrix {
  Unsupported = 0,
  BT709,
  BT601,
};

FastMatrix resolve_fast_matrix(const AVColorSpace color_space)
{
  switch (color_space) {
    case AVCOL_SPC_BT709:
      return FastMatrix::BT709;
    case AVCOL_SPC_BT470BG:
    case AVCOL_SPC_SMPTE170M:
    case AVCOL_SPC_UNSPECIFIED:
      /* Matches libswscale sws_getCoefficients() which maps UNSPECIFIED to SWS_CS_DEFAULT (BT.601). */
      return FastMatrix::BT601;
    default:
      return FastMatrix::Unsupported;
  }
}

/* Forward RGB [0..255] -> YCbCr [0..255] coefficients scaled by 256 (>> 8 with +128 rounding).
 * Exact sums:
 *   cyr + cyg + cyb = 220 (limited: 220*255 -> 219 + 16 = 235) or 256 (full: 256*255 -> 255)
 *   cur + cug = cub and cvg + cvb = cvr (guarantees neutral gray R=G=B maps to exact U=128, V=128).
 */
struct FwdCoeffs {
  uint8_t cyr, cyg, cyb;
  uint8_t y_off;
  uint8_t cur, cug, cub;
  uint8_t cvr, cvg, cvb;
};

constexpr FwdCoeffs get_fwd_coeffs(const FastMatrix matrix, const bool full_range)
{
  if (matrix == FastMatrix::BT709) {
    if (full_range) {
      return {54, 184, 18, 0, 29, 99, 128, 128, 116, 12};
    }
    return {47, 157, 16, 16, 26, 86, 112, 112, 102, 10};
  }
  /* BT.601 */
  if (full_range) {
    return {77, 150, 29, 0, 43, 85, 128, 128, 107, 21};
  }
  return {66, 129, 25, 16, 38, 74, 112, 112, 94, 18};
}

/* Inverse YCbCr [0..255] -> RGB [0..255] coefficients scaled by 2^13 (8192).
 * Used with Q15 rounding multiply-high (vqrdmulhq_n_s16 / _mm256_mulhrs_epi16) on (x << 6)
 * producing exact Q4 intermediates (max |val| <= 16320, zero int16 overflow) rounded by >> 4.
 * Max error vs IEEE-754 floating-point BT.709/BT.601 across all 256^3 YUV inputs: <= 1 LSB.
 */
struct InvCoeffs {
  int16_t y_off;
  int16_t cy;
  int16_t crv;
  int16_t cgu;
  int16_t cgv;
  int16_t cbu;
};

constexpr InvCoeffs get_inv_coeffs(const FastMatrix matrix, const bool full_range)
{
  if (matrix == FastMatrix::BT709) {
    if (full_range) {
      return {0, 8192, 12901, 1535, 3835, 15201};
    }
    return {16, 9539, 14686, 1747, 4366, 17305};
  }
  /* BT.601 */
  if (full_range) {
    return {0, 8192, 11485, 2819, 5850, 14516};
  }
  return {16, 9539, 13075, 3209, 6660, 16525};
}

inline uint8_t clamp_u8(const int v)
{
  return static_cast<uint8_t>(v < 0 ? 0 : (v > 255 ? 255 : v));
}

inline int16_t qrdmulh_s16_scalar(const int16_t a, const int16_t b)
{
  return static_cast<int16_t>((static_cast<int32_t>(a) * static_cast<int32_t>(b) + 16384) >> 15);
}

/* Scalar 2x2 pixel block helpers (also used for SIMD tails and non-SIMD targets). */
template<bool IsNV12>
inline void rgba_to_yuv_2x2_scalar(const uint8_t *src0,
                                   const uint8_t *src1,
                                   uint8_t *dst_y0,
                                   uint8_t *dst_y1,
                                   uint8_t *dst_u_or_uv,
                                   uint8_t *dst_v,
                                   const int x,
                                   const FwdCoeffs &c)
{
  const uint8_t *p00 = src0 + x * 4;
  const uint8_t *p01 = p00 + 4;
  const uint8_t *p10 = src1 + x * 4;
  const uint8_t *p11 = p10 + 4;

  auto calc_y = [&](const uint8_t *p) -> uint8_t {
    const int y = ((int(c.cyr) * p[0] + int(c.cyg) * p[1] + int(c.cyb) * p[2] + 128) >> 8) +
                  int(c.y_off);
    return clamp_u8(y);
  };

  dst_y0[x] = calc_y(p00);
  dst_y0[x + 1] = calc_y(p01);
  dst_y1[x] = calc_y(p10);
  dst_y1[x + 1] = calc_y(p11);

  const int r_avg = (int(p00[0]) + int(p01[0]) + int(p10[0]) + int(p11[0]) + 2) >> 2;
  const int g_avg = (int(p00[1]) + int(p01[1]) + int(p10[1]) + int(p11[1]) + 2) >> 2;
  const int b_avg = (int(p00[2]) + int(p01[2]) + int(p10[2]) + int(p11[2]) + 2) >> 2;

  const int u = ((int(c.cub) * b_avg - int(c.cur) * r_avg - int(c.cug) * g_avg + 128) >> 8) + 128;
  const int v = ((int(c.cvr) * r_avg - int(c.cvg) * g_avg - int(c.cvb) * b_avg + 128) >> 8) + 128;

  if constexpr (IsNV12) {
    dst_u_or_uv[x] = clamp_u8(u);
    dst_u_or_uv[x + 1] = clamp_u8(v);
  }
  else {
    dst_u_or_uv[x >> 1] = clamp_u8(u);
    dst_v[x >> 1] = clamp_u8(v);
  }
}

template<bool IsNV12>
inline void yuv_to_rgba_2x2_scalar(const uint8_t *src_y0,
                                   const uint8_t *src_y1,
                                   const uint8_t *src_u_or_uv,
                                   const uint8_t *src_v,
                                   uint8_t *dst0,
                                   uint8_t *dst1,
                                   const int x,
                                   const InvCoeffs &c)
{
  int u_raw, v_raw;
  if constexpr (IsNV12) {
    u_raw = src_u_or_uv[x];
    v_raw = src_u_or_uv[x + 1];
  }
  else {
    u_raw = src_u_or_uv[x >> 1];
    v_raw = src_v[x >> 1];
  }

  const int16_t u16 = static_cast<int16_t>((u_raw - 128) << 6);
  const int16_t v16 = static_cast<int16_t>((v_raw - 128) << 6);
  const int cr = qrdmulh_s16_scalar(v16, c.crv);
  const int cg = -(int(qrdmulh_s16_scalar(u16, c.cgu)) + int(qrdmulh_s16_scalar(v16, c.cgv)));
  const int cb = qrdmulh_s16_scalar(u16, c.cbu);

  auto write_px = [&](uint8_t *dst, const uint8_t y_raw) {
    const int16_t y16 = static_cast<int16_t>((int(y_raw) - int(c.y_off)) << 6);
    const int yt = qrdmulh_s16_scalar(y16, c.cy);
    dst[0] = clamp_u8((yt + cr + 8) >> 4);
    dst[1] = clamp_u8((yt + cg + 8) >> 4);
    dst[2] = clamp_u8((yt + cb + 8) >> 4);
    dst[3] = 255;
  };

  write_px(dst0 + x * 4, src_y0[x]);
  write_px(dst0 + (x + 1) * 4, src_y0[x + 1]);
  write_px(dst1 + x * 4, src_y1[x]);
  write_px(dst1 + (x + 1) * 4, src_y1[x + 1]);
}

/* -------------------------------------------------------------------- */
/* ARM64 NEON Row-Pair Kernels                                          */
/* -------------------------------------------------------------------- */
#  if defined(ANGELO_CSC_NEON)

template<bool IsNV12>
void rgba_to_yuv_row_pair_simd(const uint8_t *src0,
                               const uint8_t *src1,
                               uint8_t *dst_y0,
                               uint8_t *dst_y1,
                               uint8_t *dst_u_or_uv,
                               uint8_t *dst_v,
                               const int width,
                               const FwdCoeffs &c)
{
  const uint8x8_t v_cyr = vdup_n_u8(c.cyr);
  const uint8x8_t v_cyg = vdup_n_u8(c.cyg);
  const uint8x8_t v_cyb = vdup_n_u8(c.cyb);
  const uint8x16_t v_cyr16 = vdupq_n_u8(c.cyr);
  const uint8x16_t v_cyg16 = vdupq_n_u8(c.cyg);
  const uint8x16_t v_cyb16 = vdupq_n_u8(c.cyb);
  const uint8x16_t v_yoff = vdupq_n_u8(c.y_off);

  const uint8x8_t v_cur = vdup_n_u8(c.cur);
  const uint8x8_t v_cug = vdup_n_u8(c.cug);
  const uint8x8_t v_cub = vdup_n_u8(c.cub);
  const uint8x8_t v_cvr = vdup_n_u8(c.cvr);
  const uint8x8_t v_cvg = vdup_n_u8(c.cvg);
  const uint8x8_t v_cvb = vdup_n_u8(c.cvb);
  const int16x8_t v_128 = vdupq_n_s16(128);

  int x = 0;
  for (; x + 16 <= width; x += 16) {
    const uint8x16x4_t p0 = vld4q_u8(src0 + x * 4);
    const uint8x16x4_t p1 = vld4q_u8(src1 + x * 4);

    /* Row 0 luma (16 pixels). */
    uint16x8_t y0_lo = vmull_u8(vget_low_u8(p0.val[0]), v_cyr);
    y0_lo = vmlal_u8(y0_lo, vget_low_u8(p0.val[1]), v_cyg);
    y0_lo = vmlal_u8(y0_lo, vget_low_u8(p0.val[2]), v_cyb);

    uint16x8_t y0_hi = vmull_high_u8(p0.val[0], v_cyr16);
    y0_hi = vmlal_high_u8(y0_hi, p0.val[1], v_cyg16);
    y0_hi = vmlal_high_u8(y0_hi, p0.val[2], v_cyb16);

    const uint8x16_t y0 = vaddq_u8(vcombine_u8(vrshrn_n_u16(y0_lo, 8), vrshrn_n_u16(y0_hi, 8)),
                                   v_yoff);
    vst1q_u8(dst_y0 + x, y0);

    /* Row 1 luma (16 pixels). */
    uint16x8_t y1_lo = vmull_u8(vget_low_u8(p1.val[0]), v_cyr);
    y1_lo = vmlal_u8(y1_lo, vget_low_u8(p1.val[1]), v_cyg);
    y1_lo = vmlal_u8(y1_lo, vget_low_u8(p1.val[2]), v_cyb);

    uint16x8_t y1_hi = vmull_high_u8(p1.val[0], v_cyr16);
    y1_hi = vmlal_high_u8(y1_hi, p1.val[1], v_cyg16);
    y1_hi = vmlal_high_u8(y1_hi, p1.val[2], v_cyb16);

    const uint8x16_t y1 = vaddq_u8(vcombine_u8(vrshrn_n_u16(y1_lo, 8), vrshrn_n_u16(y1_hi, 8)),
                                   v_yoff);
    vst1q_u8(dst_y1 + x, y1);

    /* 2x2 rounded box average of R, G, B -> 8 chroma samples. */
    const uint8x8_t r_avg = vrshrn_n_u16(vaddq_u16(vpaddlq_u8(p0.val[0]), vpaddlq_u8(p1.val[0])),
                                         2);
    const uint8x8_t g_avg = vrshrn_n_u16(vaddq_u16(vpaddlq_u8(p0.val[1]), vpaddlq_u8(p1.val[1])),
                                         2);
    const uint8x8_t b_avg = vrshrn_n_u16(vaddq_u16(vpaddlq_u8(p0.val[2]), vpaddlq_u8(p1.val[2])),
                                         2);

    /* U = 128 + round((cub*B - cur*R - cug*G) / 256).
     * Exact two's-complement arithmetic in [-32640, +32640]; SRSHR rounds in wider precision. */
    uint16x8_t u_acc = vmull_u8(b_avg, v_cub);
    u_acc = vmlsl_u8(u_acc, r_avg, v_cur);
    u_acc = vmlsl_u8(u_acc, g_avg, v_cug);
    const int16x8_t u_s16 = vaddq_s16(vrshrq_n_s16(vreinterpretq_s16_u16(u_acc), 8), v_128);
    const uint8x8_t u8 = vqmovun_s16(u_s16);

    /* V = 128 + round((cvr*R - cvg*G - cvb*B) / 256). */
    uint16x8_t v_acc = vmull_u8(r_avg, v_cvr);
    v_acc = vmlsl_u8(v_acc, g_avg, v_cvg);
    v_acc = vmlsl_u8(v_acc, b_avg, v_cvb);
    const int16x8_t v_s16 = vaddq_s16(vrshrq_n_s16(vreinterpretq_s16_u16(v_acc), 8), v_128);
    const uint8x8_t v8 = vqmovun_s16(v_s16);

    if constexpr (IsNV12) {
      const uint8x8x2_t uv = {{u8, v8}};
      vst2_u8(dst_u_or_uv + x, uv);
    }
    else {
      vst1_u8(dst_u_or_uv + (x >> 1), u8);
      vst1_u8(dst_v + (x >> 1), v8);
    }
  }

  for (; x < width; x += 2) {
    rgba_to_yuv_2x2_scalar<IsNV12>(src0, src1, dst_y0, dst_y1, dst_u_or_uv, dst_v, x, c);
  }
}

template<bool IsNV12>
void yuv_to_rgba_row_pair_simd(const uint8_t *src_y0,
                               const uint8_t *src_y1,
                               const uint8_t *src_u_or_uv,
                               const uint8_t *src_v,
                               uint8_t *dst0,
                               uint8_t *dst1,
                               const int width,
                               const InvCoeffs &c)
{
  const int16x8_t v_128 = vdupq_n_s16(128);
  const int16x8_t v_yoff = vdupq_n_s16(c.y_off);
  const uint8x16_t v_alpha = vdupq_n_u8(255);

  int x = 0;
  for (; x + 16 <= width; x += 16) {
    uint8x8_t u8, v8;
    if constexpr (IsNV12) {
      const uint8x8x2_t uv = vld2_u8(src_u_or_uv + x);
      u8 = uv.val[0];
      v8 = uv.val[1];
    }
    else {
      u8 = vld1_u8(src_u_or_uv + (x >> 1));
      v8 = vld1_u8(src_v + (x >> 1));
    }

    const int16x8_t u16 = vshlq_n_s16(vsubq_s16(vreinterpretq_s16_u16(vmovl_u8(u8)), v_128), 6);
    const int16x8_t v16 = vshlq_n_s16(vsubq_s16(vreinterpretq_s16_u16(vmovl_u8(v8)), v_128), 6);

    const int16x8_t cr = vqrdmulhq_n_s16(v16, c.crv);
    const int16x8_t cg = vnegq_s16(
        vaddq_s16(vqrdmulhq_n_s16(u16, c.cgu), vqrdmulhq_n_s16(v16, c.cgv)));
    const int16x8_t cb = vqrdmulhq_n_s16(u16, c.cbu);

    /* Duplicate chroma horizontally for 2x2 luma pairs (matches SWS_POINT). */
    const int16x8_t cr_lo = vzip1q_s16(cr, cr);
    const int16x8_t cr_hi = vzip2q_s16(cr, cr);
    const int16x8_t cg_lo = vzip1q_s16(cg, cg);
    const int16x8_t cg_hi = vzip2q_s16(cg, cg);
    const int16x8_t cb_lo = vzip1q_s16(cb, cb);
    const int16x8_t cb_hi = vzip2q_s16(cb, cb);

    auto convert_row = [&](const uint8_t *src_y, uint8_t *dst_rgba) {
      const uint8x16_t y8 = vld1q_u8(src_y + x);
      int16x8_t y_lo = vshlq_n_s16(
          vsubq_s16(vreinterpretq_s16_u16(vmovl_u8(vget_low_u8(y8))), v_yoff), 6);
      int16x8_t y_hi = vshlq_n_s16(vsubq_s16(vreinterpretq_s16_u16(vmovl_high_u8(y8)), v_yoff), 6);
      y_lo = vqrdmulhq_n_s16(y_lo, c.cy);
      y_hi = vqrdmulhq_n_s16(y_hi, c.cy);

      const uint8x16_t r8 = vcombine_u8(vqrshrun_n_s16(vaddq_s16(y_lo, cr_lo), 4),
                                        vqrshrun_n_s16(vaddq_s16(y_hi, cr_hi), 4));
      const uint8x16_t g8 = vcombine_u8(vqrshrun_n_s16(vaddq_s16(y_lo, cg_lo), 4),
                                        vqrshrun_n_s16(vaddq_s16(y_hi, cg_hi), 4));
      const uint8x16_t b8 = vcombine_u8(vqrshrun_n_s16(vaddq_s16(y_lo, cb_lo), 4),
                                        vqrshrun_n_s16(vaddq_s16(y_hi, cb_hi), 4));
      const uint8x16x4_t rgba = {{r8, g8, b8, v_alpha}};
      vst4q_u8(dst_rgba + x * 4, rgba);
    };

    convert_row(src_y0, dst0);
    convert_row(src_y1, dst1);
  }

  for (; x < width; x += 2) {
    yuv_to_rgba_2x2_scalar<IsNV12>(src_y0, src_y1, src_u_or_uv, src_v, dst0, dst1, x, c);
  }
}

/* -------------------------------------------------------------------- */
/* x86_64 AVX2 Row-Pair Kernels                                         */
/* -------------------------------------------------------------------- */
#  elif defined(ANGELO_CSC_AVX2)

template<bool IsNV12>
void rgba_to_yuv_row_pair_simd(const uint8_t *src0,
                               const uint8_t *src1,
                               uint8_t *dst_y0,
                               uint8_t *dst_y1,
                               uint8_t *dst_u_or_uv,
                               uint8_t *dst_v,
                               const int width,
                               const FwdCoeffs &c)
{
  const __m256i mask_u8 = _mm256_set1_epi32(0xFF);
  const __m256i v_cyr = _mm256_set1_epi16(c.cyr);
  const __m256i v_cyg = _mm256_set1_epi16(c.cyg);
  const __m256i v_cyb = _mm256_set1_epi16(c.cyb);
  const __m256i v_128_16 = _mm256_set1_epi16(128);
  const __m256i v_yoff = _mm256_set1_epi16(c.y_off);

  const __m256i v_cur32 = _mm256_set1_epi32(c.cur);
  const __m256i v_cug32 = _mm256_set1_epi32(c.cug);
  const __m256i v_cub32 = _mm256_set1_epi32(c.cub);
  const __m256i v_cvr32 = _mm256_set1_epi32(c.cvr);
  const __m256i v_cvg32 = _mm256_set1_epi32(c.cvg);
  const __m256i v_cvb32 = _mm256_set1_epi32(c.cvb);
  const __m256i v_128_32 = _mm256_set1_epi32(128);
  const __m256i v_2_32 = _mm256_set1_epi32(2);

  auto load_rgb16 = [&](const uint8_t *src, __m256i &r16, __m256i &g16, __m256i &b16) {
    const __m256i lo = _mm256_loadu_si256(reinterpret_cast<const __m256i *>(src));
    const __m256i hi = _mm256_loadu_si256(reinterpret_cast<const __m256i *>(src + 32));
    const __m256i r_lo = _mm256_and_si256(lo, mask_u8);
    const __m256i r_hi = _mm256_and_si256(hi, mask_u8);
    const __m256i g_lo = _mm256_and_si256(_mm256_srli_epi32(lo, 8), mask_u8);
    const __m256i g_hi = _mm256_and_si256(_mm256_srli_epi32(hi, 8), mask_u8);
    const __m256i b_lo = _mm256_and_si256(_mm256_srli_epi32(lo, 16), mask_u8);
    const __m256i b_hi = _mm256_and_si256(_mm256_srli_epi32(hi, 16), mask_u8);
    /* _mm256_packs_epi32 interleaves 128-bit lanes; permute to restore linear pixel order 0..15. */
    r16 = _mm256_permute4x64_epi64(_mm256_packs_epi32(r_lo, r_hi), _MM_SHUFFLE(3, 1, 2, 0));
    g16 = _mm256_permute4x64_epi64(_mm256_packs_epi32(g_lo, g_hi), _MM_SHUFFLE(3, 1, 2, 0));
    b16 = _mm256_permute4x64_epi64(_mm256_packs_epi32(b_lo, b_hi), _MM_SHUFFLE(3, 1, 2, 0));
  };

  auto compute_y = [&](const __m256i r16, const __m256i g16, const __m256i b16) -> __m128i {
    __m256i acc = _mm256_add_epi16(_mm256_mullo_epi16(r16, v_cyr), _mm256_mullo_epi16(g16, v_cyg));
    acc = _mm256_add_epi16(acc, _mm256_mullo_epi16(b16, v_cyb));
    acc = _mm256_add_epi16(acc, v_128_16);
    acc = _mm256_add_epi16(_mm256_srli_epi16(acc, 8), v_yoff);
    const __m128i lo = _mm256_castsi256_si128(acc);
    const __m128i hi = _mm256_extracti128_si256(acc, 1);
    return _mm_packus_epi16(lo, hi);
  };

  const __m256i ones16 = _mm256_set1_epi16(1);

  int x = 0;
  for (; x + 16 <= width; x += 16) {
    __m256i r0, g0, b0, r1, g1, b1;
    load_rgb16(src0 + x * 4, r0, g0, b0);
    load_rgb16(src1 + x * 4, r1, g1, b1);

    _mm_storeu_si128(reinterpret_cast<__m128i *>(dst_y0 + x), compute_y(r0, g0, b0));
    _mm_storeu_si128(reinterpret_cast<__m128i *>(dst_y1 + x), compute_y(r1, g1, b1));

    /* Pairwise horizontal sum into 8 x int32, then average 2x2 with +2 rounding. */
    const __m256i r_avg = _mm256_srai_epi32(
        _mm256_add_epi32(_mm256_madd_epi16(_mm256_add_epi16(r0, r1), ones16), v_2_32), 2);
    const __m256i g_avg = _mm256_srai_epi32(
        _mm256_add_epi32(_mm256_madd_epi16(_mm256_add_epi16(g0, g1), ones16), v_2_32), 2);
    const __m256i b_avg = _mm256_srai_epi32(
        _mm256_add_epi32(_mm256_madd_epi16(_mm256_add_epi16(b0, b1), ones16), v_2_32), 2);

    const __m256i u32 = _mm256_add_epi32(
        _mm256_srai_epi32(
            _mm256_add_epi32(
                _mm256_sub_epi32(
                    _mm256_sub_epi32(_mm256_mullo_epi32(b_avg, v_cub32),
                                     _mm256_mullo_epi32(r_avg, v_cur32)),
                    _mm256_mullo_epi32(g_avg, v_cug32)),
                v_128_32),
            8),
        v_128_32);

    const __m256i v32 = _mm256_add_epi32(
        _mm256_srai_epi32(
            _mm256_add_epi32(
                _mm256_sub_epi32(
                    _mm256_sub_epi32(_mm256_mullo_epi32(r_avg, v_cvr32),
                                     _mm256_mullo_epi32(g_avg, v_cvg32)),
                    _mm256_mullo_epi32(b_avg, v_cvb32)),
                v_128_32),
            8),
        v_128_32);

    const __m128i u16 = _mm_packs_epi32(_mm256_castsi256_si128(u32), _mm256_extracti128_si256(u32, 1));
    const __m128i v16 = _mm_packs_epi32(_mm256_castsi256_si128(v32), _mm256_extracti128_si256(v32, 1));
    const __m128i u8 = _mm_packus_epi16(u16, u16);
    const __m128i v8 = _mm_packus_epi16(v16, v16);

    if constexpr (IsNV12) {
      const __m128i uv = _mm_unpacklo_epi8(u8, v8);
      _mm_storeu_si128(reinterpret_cast<__m128i *>(dst_u_or_uv + x), uv);
    }
    else {
      _mm_storel_epi64(reinterpret_cast<__m128i *>(dst_u_or_uv + (x >> 1)), u8);
      _mm_storel_epi64(reinterpret_cast<__m128i *>(dst_v + (x >> 1)), v8);
    }
  }

  for (; x < width; x += 2) {
    rgba_to_yuv_2x2_scalar<IsNV12>(src0, src1, dst_y0, dst_y1, dst_u_or_uv, dst_v, x, c);
  }
}

template<bool IsNV12>
void yuv_to_rgba_row_pair_simd(const uint8_t *src_y0,
                               const uint8_t *src_y1,
                               const uint8_t *src_u_or_uv,
                               const uint8_t *src_v,
                               uint8_t *dst0,
                               uint8_t *dst1,
                               const int width,
                               const InvCoeffs &c)
{
  const __m128i v_128 = _mm_set1_epi16(128);
  const __m256i v_yoff = _mm256_set1_epi16(c.y_off);
  const __m256i v_cy = _mm256_set1_epi16(c.cy);
  const __m128i v_crv = _mm_set1_epi16(c.crv);
  const __m128i v_cgu = _mm_set1_epi16(c.cgu);
  const __m128i v_cgv = _mm_set1_epi16(c.cgv);
  const __m128i v_cbu = _mm_set1_epi16(c.cbu);
  const __m256i v_8 = _mm256_set1_epi16(8);
  const __m128i v_alpha = _mm_set1_epi8(static_cast<char>(0xFF));
  const __m128i shuf_u = _mm_setr_epi8(0, 2, 4, 6, 8, 10, 12, 14, -1, -1, -1, -1, -1, -1, -1, -1);
  const __m128i shuf_v = _mm_setr_epi8(1, 3, 5, 7, 9, 11, 13, 15, -1, -1, -1, -1, -1, -1, -1, -1);

  int x = 0;
  for (; x + 16 <= width; x += 16) {
    __m128i u8, v8;
    if constexpr (IsNV12) {
      const __m128i uv = _mm_loadu_si128(reinterpret_cast<const __m128i *>(src_u_or_uv + x));
      u8 = _mm_shuffle_epi8(uv, shuf_u);
      v8 = _mm_shuffle_epi8(uv, shuf_v);
    }
    else {
      u8 = _mm_loadl_epi64(reinterpret_cast<const __m128i *>(src_u_or_uv + (x >> 1)));
      v8 = _mm_loadl_epi64(reinterpret_cast<const __m128i *>(src_v + (x >> 1)));
    }

    const __m128i u16 = _mm_slli_epi16(_mm_sub_epi16(_mm_cvtepu8_epi16(u8), v_128), 6);
    const __m128i v16 = _mm_slli_epi16(_mm_sub_epi16(_mm_cvtepu8_epi16(v8), v_128), 6);

    const __m128i cr = _mm_mulhrs_epi16(v16, v_crv);
    const __m128i cg = _mm_sub_epi16(
        _mm_setzero_si128(),
        _mm_add_epi16(_mm_mulhrs_epi16(u16, v_cgu), _mm_mulhrs_epi16(v16, v_cgv)));
    const __m128i cb = _mm_mulhrs_epi16(u16, v_cbu);

    const __m256i cr16 = _mm256_set_m128i(_mm_unpackhi_epi16(cr, cr), _mm_unpacklo_epi16(cr, cr));
    const __m256i cg16 = _mm256_set_m128i(_mm_unpackhi_epi16(cg, cg), _mm_unpacklo_epi16(cg, cg));
    const __m256i cb16 = _mm256_set_m128i(_mm_unpackhi_epi16(cb, cb), _mm_unpacklo_epi16(cb, cb));

    auto convert_row = [&](const uint8_t *src_y, uint8_t *dst_rgba) {
      const __m128i y8 = _mm_loadu_si128(reinterpret_cast<const __m128i *>(src_y + x));
      __m256i y16 = _mm256_slli_epi16(_mm256_sub_epi16(_mm256_cvtepu8_epi16(y8), v_yoff), 6);
      y16 = _mm256_mulhrs_epi16(y16, v_cy);

      const __m256i r16 = _mm256_srai_epi16(_mm256_add_epi16(_mm256_add_epi16(y16, cr16), v_8), 4);
      const __m256i g16 = _mm256_srai_epi16(_mm256_add_epi16(_mm256_add_epi16(y16, cg16), v_8), 4);
      const __m256i b16 = _mm256_srai_epi16(_mm256_add_epi16(_mm256_add_epi16(y16, cb16), v_8), 4);

      const __m128i r8 = _mm_packus_epi16(_mm256_castsi256_si128(r16),
                                          _mm256_extracti128_si256(r16, 1));
      const __m128i g8 = _mm_packus_epi16(_mm256_castsi256_si128(g16),
                                          _mm256_extracti128_si256(g16, 1));
      const __m128i b8 = _mm_packus_epi16(_mm256_castsi256_si128(b16),
                                          _mm256_extracti128_si256(b16, 1));

      const __m128i rg_lo = _mm_unpacklo_epi8(r8, g8);
      const __m128i rg_hi = _mm_unpackhi_epi8(r8, g8);
      const __m128i ba_lo = _mm_unpacklo_epi8(b8, v_alpha);
      const __m128i ba_hi = _mm_unpackhi_epi8(b8, v_alpha);

      _mm_storeu_si128(reinterpret_cast<__m128i *>(dst_rgba + x * 4 + 0),
                       _mm_unpacklo_epi16(rg_lo, ba_lo));
      _mm_storeu_si128(reinterpret_cast<__m128i *>(dst_rgba + x * 4 + 16),
                       _mm_unpackhi_epi16(rg_lo, ba_lo));
      _mm_storeu_si128(reinterpret_cast<__m128i *>(dst_rgba + x * 4 + 32),
                       _mm_unpacklo_epi16(rg_hi, ba_hi));
      _mm_storeu_si128(reinterpret_cast<__m128i *>(dst_rgba + x * 4 + 48),
                       _mm_unpackhi_epi16(rg_hi, ba_hi));
    };

    convert_row(src_y0, dst0);
    convert_row(src_y1, dst1);
  }

  for (; x < width; x += 2) {
    yuv_to_rgba_2x2_scalar<IsNV12>(src_y0, src_y1, src_u_or_uv, src_v, dst0, dst1, x, c);
  }
}

/* -------------------------------------------------------------------- */
/* x86_64 Baseline SSE2 Row-Pair Kernels                                */
/* -------------------------------------------------------------------- */
#  elif defined(ANGELO_CSC_SSE2)

template<bool IsNV12>
void rgba_to_yuv_row_pair_simd(const uint8_t *src0,
                               const uint8_t *src1,
                               uint8_t *dst_y0,
                               uint8_t *dst_y1,
                               uint8_t *dst_u_or_uv,
                               uint8_t *dst_v,
                               const int width,
                               const FwdCoeffs &c)
{
  const __m128i mask_u8 = _mm_set1_epi32(0xFF);
  const __m128i v_cyr = _mm_set1_epi16(c.cyr);
  const __m128i v_cyg = _mm_set1_epi16(c.cyg);
  const __m128i v_cyb = _mm_set1_epi16(c.cyb);
  const __m128i v_128_16 = _mm_set1_epi16(128);
  const __m128i v_yoff = _mm_set1_epi16(c.y_off);
  const __m128i ones16 = _mm_set1_epi16(1);
  const __m128i v_2_32 = _mm_set1_epi32(2);

  auto load_rgb16 = [&](const uint8_t *src, __m128i &r16, __m128i &g16, __m128i &b16) {
    const __m128i lo = _mm_loadu_si128(reinterpret_cast<const __m128i *>(src));
    const __m128i hi = _mm_loadu_si128(reinterpret_cast<const __m128i *>(src + 16));
    r16 = _mm_packs_epi32(_mm_and_si128(lo, mask_u8), _mm_and_si128(hi, mask_u8));
    g16 = _mm_packs_epi32(_mm_and_si128(_mm_srli_epi32(lo, 8), mask_u8),
                          _mm_and_si128(_mm_srli_epi32(hi, 8), mask_u8));
    b16 = _mm_packs_epi32(_mm_and_si128(_mm_srli_epi32(lo, 16), mask_u8),
                          _mm_and_si128(_mm_srli_epi32(hi, 16), mask_u8));
  };

  auto compute_y = [&](const __m128i r16, const __m128i g16, const __m128i b16) -> __m128i {
    __m128i acc = _mm_add_epi16(_mm_mullo_epi16(r16, v_cyr), _mm_mullo_epi16(g16, v_cyg));
    acc = _mm_add_epi16(acc, _mm_mullo_epi16(b16, v_cyb));
    acc = _mm_add_epi16(acc, v_128_16);
    acc = _mm_add_epi16(_mm_srli_epi16(acc, 8), v_yoff);
    return _mm_packus_epi16(acc, acc);
  };

  int x = 0;
  for (; x + 8 <= width; x += 8) {
    __m128i r0, g0, b0, r1, g1, b1;
    load_rgb16(src0 + x * 4, r0, g0, b0);
    load_rgb16(src1 + x * 4, r1, g1, b1);

    _mm_storel_epi64(reinterpret_cast<__m128i *>(dst_y0 + x), compute_y(r0, g0, b0));
    _mm_storel_epi64(reinterpret_cast<__m128i *>(dst_y1 + x), compute_y(r1, g1, b1));

    const __m128i r_avg = _mm_srai_epi32(
        _mm_add_epi32(_mm_madd_epi16(_mm_add_epi16(r0, r1), ones16), v_2_32), 2);
    const __m128i g_avg = _mm_srai_epi32(
        _mm_add_epi32(_mm_madd_epi16(_mm_add_epi16(g0, g1), ones16), v_2_32), 2);
    const __m128i b_avg = _mm_srai_epi32(
        _mm_add_epi32(_mm_madd_epi16(_mm_add_epi16(b0, b1), ones16), v_2_32), 2);

    alignas(16) int32_t ra[4], ga[4], ba[4];
    _mm_store_si128(reinterpret_cast<__m128i *>(ra), r_avg);
    _mm_store_si128(reinterpret_cast<__m128i *>(ga), g_avg);
    _mm_store_si128(reinterpret_cast<__m128i *>(ba), b_avg);

    for (int i = 0; i < 4; i++) {
      const int u =
          ((int(c.cub) * ba[i] - int(c.cur) * ra[i] - int(c.cug) * ga[i] + 128) >> 8) + 128;
      const int v =
          ((int(c.cvr) * ra[i] - int(c.cvg) * ga[i] - int(c.cvb) * ba[i] + 128) >> 8) + 128;
      if constexpr (IsNV12) {
        dst_u_or_uv[x + i * 2] = clamp_u8(u);
        dst_u_or_uv[x + i * 2 + 1] = clamp_u8(v);
      }
      else {
        dst_u_or_uv[(x >> 1) + i] = clamp_u8(u);
        dst_v[(x >> 1) + i] = clamp_u8(v);
      }
    }
  }

  for (; x < width; x += 2) {
    rgba_to_yuv_2x2_scalar<IsNV12>(src0, src1, dst_y0, dst_y1, dst_u_or_uv, dst_v, x, c);
  }
}

template<bool IsNV12>
void yuv_to_rgba_row_pair_simd(const uint8_t *src_y0,
                               const uint8_t *src_y1,
                               const uint8_t *src_u_or_uv,
                               const uint8_t *src_v,
                               uint8_t *dst0,
                               uint8_t *dst1,
                               const int width,
                               const InvCoeffs &c)
{
  const __m128i zero = _mm_setzero_si128();
  const __m128i v_128 = _mm_set1_epi16(128);
  const __m128i v_yoff = _mm_set1_epi16(c.y_off);
  const __m128i v_cy = _mm_set1_epi16(c.cy);
  const __m128i v_crv = _mm_set1_epi16(c.crv);
  const __m128i v_cgu = _mm_set1_epi16(c.cgu);
  const __m128i v_cgv = _mm_set1_epi16(c.cgv);
  const __m128i v_cbu = _mm_set1_epi16(c.cbu);
  const __m128i v_8 = _mm_set1_epi16(8);
  const __m128i v_alpha = _mm_set1_epi8(static_cast<char>(0xFF));

  int x = 0;
  for (; x + 8 <= width; x += 8) {
    __m128i u16, v16;
    if constexpr (IsNV12) {
      const __m128i uv = _mm_loadl_epi64(reinterpret_cast<const __m128i *>(src_u_or_uv + x));
      u16 = _mm_and_si128(uv, _mm_set1_epi16(0x00FF));
      v16 = _mm_srli_epi16(uv, 8);
    }
    else {
      uint32_t u32, v32;
      std::memcpy(&u32, src_u_or_uv + (x >> 1), sizeof(u32));
      std::memcpy(&v32, src_v + (x >> 1), sizeof(v32));
      u16 = _mm_unpacklo_epi8(_mm_cvtsi32_si128(static_cast<int>(u32)), zero);
      v16 = _mm_unpacklo_epi8(_mm_cvtsi32_si128(static_cast<int>(v32)), zero);
    }

    /* Shift left by 7 so _mm_mulhi_epi16 computes (val * 2^7 * coeff_2^13) >> 16 = val * c * 16. */
    u16 = _mm_slli_epi16(_mm_sub_epi16(u16, v_128), 7);
    v16 = _mm_slli_epi16(_mm_sub_epi16(v16, v_128), 7);

    const __m128i cr = _mm_mulhi_epi16(v16, v_crv);
    const __m128i cg = _mm_sub_epi16(
        zero, _mm_add_epi16(_mm_mulhi_epi16(u16, v_cgu), _mm_mulhi_epi16(v16, v_cgv)));
    const __m128i cb = _mm_mulhi_epi16(u16, v_cbu);

    const __m128i cr8 = _mm_unpacklo_epi16(cr, cr);
    const __m128i cg8 = _mm_unpacklo_epi16(cg, cg);
    const __m128i cb8 = _mm_unpacklo_epi16(cb, cb);

    auto convert_row = [&](const uint8_t *src_y, uint8_t *dst_rgba) {
      const __m128i y8 = _mm_loadl_epi64(reinterpret_cast<const __m128i *>(src_y + x));
      __m128i y16 = _mm_slli_epi16(_mm_sub_epi16(_mm_unpacklo_epi8(y8, zero), v_yoff), 7);
      y16 = _mm_mulhi_epi16(y16, v_cy);

      const __m128i r8 = _mm_packus_epi16(_mm_srai_epi16(_mm_add_epi16(_mm_add_epi16(y16, cr8), v_8), 4),
                                          zero);
      const __m128i g8 = _mm_packus_epi16(_mm_srai_epi16(_mm_add_epi16(_mm_add_epi16(y16, cg8), v_8), 4),
                                          zero);
      const __m128i b8 = _mm_packus_epi16(_mm_srai_epi16(_mm_add_epi16(_mm_add_epi16(y16, cb8), v_8), 4),
                                          zero);

      const __m128i rg = _mm_unpacklo_epi8(r8, g8);
      const __m128i ba = _mm_unpacklo_epi8(b8, v_alpha);
      _mm_storeu_si128(reinterpret_cast<__m128i *>(dst_rgba + x * 4 + 0),
                       _mm_unpacklo_epi16(rg, ba));
      _mm_storeu_si128(reinterpret_cast<__m128i *>(dst_rgba + x * 4 + 16),
                       _mm_unpackhi_epi16(rg, ba));
    };

    convert_row(src_y0, dst0);
    convert_row(src_y1, dst1);
  }

  for (; x < width; x += 2) {
    yuv_to_rgba_2x2_scalar<IsNV12>(src_y0, src_y1, src_u_or_uv, src_v, dst0, dst1, x, c);
  }
}

/* -------------------------------------------------------------------- */
/* Portable Scalar Fallback Row-Pair Kernels                            */
/* -------------------------------------------------------------------- */
#  else

template<bool IsNV12>
void rgba_to_yuv_row_pair_simd(const uint8_t *src0,
                               const uint8_t *src1,
                               uint8_t *dst_y0,
                               uint8_t *dst_y1,
                               uint8_t *dst_u_or_uv,
                               uint8_t *dst_v,
                               const int width,
                               const FwdCoeffs &c)
{
  for (int x = 0; x < width; x += 2) {
    rgba_to_yuv_2x2_scalar<IsNV12>(src0, src1, dst_y0, dst_y1, dst_u_or_uv, dst_v, x, c);
  }
}

template<bool IsNV12>
void yuv_to_rgba_row_pair_simd(const uint8_t *src_y0,
                               const uint8_t *src_y1,
                               const uint8_t *src_u_or_uv,
                               const uint8_t *src_v,
                               uint8_t *dst0,
                               uint8_t *dst1,
                               const int width,
                               const InvCoeffs &c)
{
  for (int x = 0; x < width; x += 2) {
    yuv_to_rgba_2x2_scalar<IsNV12>(src_y0, src_y1, src_u_or_uv, src_v, dst0, dst1, x, c);
  }
}

#  endif /* SIMD selection */

template<typename Fn>
inline void run_chroma_rows(const int chroma_height,
                            const int width,
                            const int height,
                            const Fn &fn)
{
  /* Avoid parallel_for dispatch overhead for small frames (< 256x256). */
  if (int64_t(width) * int64_t(height) < 65536) {
    fn(IndexRange(chroma_height));
  }
  else {
    threading::parallel_for(IndexRange(chroma_height), 16, fn);
  }
}

}  // namespace

/* -------------------------------------------------------------------- */
/** \name Public Fast CSC Entry Points
 * \{ */

bool angelo_can_fast_rgba_to_yuv(const int width,
                                 const int height,
                                 const AVPixelFormat dst_pix_fmt,
                                 const AVColorSpace color_space)
{
  if (!angelo_ffmpeg_fast_csc_enabled()) {
    return false;
  }
  if (width < 16 || height < 2 || (width & 1) != 0 || (height & 1) != 0) {
    return false;
  }
  if (!ELEM(dst_pix_fmt, AV_PIX_FMT_NV12, AV_PIX_FMT_YUV420P)) {
    return false;
  }
  return resolve_fast_matrix(color_space) != FastMatrix::Unsupported;
}

bool angelo_can_fast_yuv_to_rgba(const int width,
                                 const int height,
                                 const AVPixelFormat src_pix_fmt,
                                 const AVColorSpace color_space)
{
  if (!angelo_ffmpeg_fast_csc_enabled()) {
    return false;
  }
  if (width < 16 || height < 2 || (width & 1) != 0 || (height & 1) != 0) {
    return false;
  }
  if (!ELEM(src_pix_fmt, AV_PIX_FMT_NV12, AV_PIX_FMT_YUV420P, AV_PIX_FMT_YUVJ420P)) {
    return false;
  }
  return resolve_fast_matrix(color_space) != FastMatrix::Unsupported;
}

bool angelo_rgba_to_nv12_flipped(const uint8_t *src_rgba,
                                 const int src_stride,
                                 uint8_t *dst_y,
                                 const int dst_y_stride,
                                 uint8_t *dst_uv,
                                 const int dst_uv_stride,
                                 const int width,
                                 const int height,
                                 const AVColorSpace color_space,
                                 const bool full_range)
{
  const FastMatrix matrix = resolve_fast_matrix(color_space);
  if (matrix == FastMatrix::Unsupported || src_rgba == nullptr || dst_y == nullptr ||
      dst_uv == nullptr || width < 16 || height < 2 || (width & 1) != 0 || (height & 1) != 0 ||
      int64_t(src_stride) < int64_t(width) * 4 || dst_y_stride < width || dst_uv_stride < width)
  {
    return false;
  }

  const FwdCoeffs coeffs = get_fwd_coeffs(matrix, full_range);
  const int chroma_height = height >> 1;

  run_chroma_rows(chroma_height, width, height, [&](const IndexRange cy_range) {
    for (const int64_t cy : cy_range) {
      const int64_t dst_row0 = cy * 2;
      const int64_t dst_row1 = dst_row0 + 1;
      /* Blender ImBuf is bottom-up (row 0 = bottom), FFmpeg AVFrame is top-down (row 0 = top). */
      const uint8_t *src0 = src_rgba + (int64_t(height) - 1 - dst_row0) * src_stride;
      const uint8_t *src1 = src_rgba + (int64_t(height) - 1 - dst_row1) * src_stride;
      uint8_t *y0 = dst_y + dst_row0 * dst_y_stride;
      uint8_t *y1 = dst_y + dst_row1 * dst_y_stride;
      uint8_t *uv = dst_uv + cy * dst_uv_stride;

      rgba_to_yuv_row_pair_simd<true>(src0, src1, y0, y1, uv, nullptr, width, coeffs);
    }
  });
  return true;
}

bool angelo_rgba_to_yuv420p_flipped(const uint8_t *src_rgba,
                                    const int src_stride,
                                    uint8_t *dst_y,
                                    const int dst_y_stride,
                                    uint8_t *dst_u,
                                    const int dst_u_stride,
                                    uint8_t *dst_v,
                                    const int dst_v_stride,
                                    const int width,
                                    const int height,
                                    const AVColorSpace color_space,
                                    const bool full_range)
{
  const FastMatrix matrix = resolve_fast_matrix(color_space);
  const int chroma_width = width >> 1;
  if (matrix == FastMatrix::Unsupported || src_rgba == nullptr || dst_y == nullptr ||
      dst_u == nullptr || dst_v == nullptr || width < 16 || height < 2 || (width & 1) != 0 ||
      (height & 1) != 0 || int64_t(src_stride) < int64_t(width) * 4 || dst_y_stride < width ||
      dst_u_stride < chroma_width || dst_v_stride < chroma_width)
  {
    return false;
  }

  const FwdCoeffs coeffs = get_fwd_coeffs(matrix, full_range);
  const int chroma_height = height >> 1;

  run_chroma_rows(chroma_height, width, height, [&](const IndexRange cy_range) {
    for (const int64_t cy : cy_range) {
      const int64_t dst_row0 = cy * 2;
      const int64_t dst_row1 = dst_row0 + 1;
      const uint8_t *src0 = src_rgba + (int64_t(height) - 1 - dst_row0) * src_stride;
      const uint8_t *src1 = src_rgba + (int64_t(height) - 1 - dst_row1) * src_stride;
      uint8_t *y0 = dst_y + dst_row0 * dst_y_stride;
      uint8_t *y1 = dst_y + dst_row1 * dst_y_stride;
      uint8_t *u = dst_u + cy * dst_u_stride;
      uint8_t *v = dst_v + cy * dst_v_stride;

      rgba_to_yuv_row_pair_simd<false>(src0, src1, y0, y1, u, v, width, coeffs);
    }
  });
  return true;
}

bool angelo_nv12_to_rgba_flipped(const uint8_t *src_y,
                                 const int src_y_stride,
                                 const uint8_t *src_uv,
                                 const int src_uv_stride,
                                 uint8_t *dst_rgba,
                                 const int dst_stride,
                                 const int width,
                                 const int height,
                                 const AVColorSpace color_space,
                                 const bool full_range)
{
  const FastMatrix matrix = resolve_fast_matrix(color_space);
  if (matrix == FastMatrix::Unsupported || src_y == nullptr || src_uv == nullptr ||
      dst_rgba == nullptr || width < 16 || height < 2 || (width & 1) != 0 || (height & 1) != 0 ||
      src_y_stride < width || src_uv_stride < width || int64_t(dst_stride) < int64_t(width) * 4)
  {
    return false;
  }

  const InvCoeffs coeffs = get_inv_coeffs(matrix, full_range);
  const int chroma_height = height >> 1;

  run_chroma_rows(chroma_height, width, height, [&](const IndexRange cy_range) {
    for (const int64_t cy : cy_range) {
      const int64_t src_row0 = cy * 2;
      const int64_t src_row1 = src_row0 + 1;
      const uint8_t *y0 = src_y + src_row0 * src_y_stride;
      const uint8_t *y1 = src_y + src_row1 * src_y_stride;
      const uint8_t *uv = src_uv + cy * src_uv_stride;
      uint8_t *dst0 = dst_rgba + (int64_t(height) - 1 - src_row0) * dst_stride;
      uint8_t *dst1 = dst_rgba + (int64_t(height) - 1 - src_row1) * dst_stride;

      yuv_to_rgba_row_pair_simd<true>(y0, y1, uv, nullptr, dst0, dst1, width, coeffs);
    }
  });
  return true;
}

bool angelo_yuv420p_to_rgba_flipped(const uint8_t *src_y,
                                    const int src_y_stride,
                                    const uint8_t *src_u,
                                    const int src_u_stride,
                                    const uint8_t *src_v,
                                    const int src_v_stride,
                                    uint8_t *dst_rgba,
                                    const int dst_stride,
                                    const int width,
                                    const int height,
                                    const AVColorSpace color_space,
                                    const bool full_range)
{
  const FastMatrix matrix = resolve_fast_matrix(color_space);
  const int chroma_width = width >> 1;
  if (matrix == FastMatrix::Unsupported || src_y == nullptr || src_u == nullptr ||
      src_v == nullptr || dst_rgba == nullptr || width < 16 || height < 2 || (width & 1) != 0 ||
      (height & 1) != 0 || src_y_stride < width || src_u_stride < chroma_width ||
      src_v_stride < chroma_width || int64_t(dst_stride) < int64_t(width) * 4)
  {
    return false;
  }

  const InvCoeffs coeffs = get_inv_coeffs(matrix, full_range);
  const int chroma_height = height >> 1;

  run_chroma_rows(chroma_height, width, height, [&](const IndexRange cy_range) {
    for (const int64_t cy : cy_range) {
      const int64_t src_row0 = cy * 2;
      const int64_t src_row1 = src_row0 + 1;
      const uint8_t *y0 = src_y + src_row0 * src_y_stride;
      const uint8_t *y1 = src_y + src_row1 * src_y_stride;
      const uint8_t *u = src_u + cy * src_u_stride;
      const uint8_t *v = src_v + cy * src_v_stride;
      uint8_t *dst0 = dst_rgba + (int64_t(height) - 1 - src_row0) * dst_stride;
      uint8_t *dst1 = dst_rgba + (int64_t(height) - 1 - src_row1) * dst_stride;

      yuv_to_rgba_row_pair_simd<false>(y0, y1, u, v, dst0, dst1, width, coeffs);
    }
  });
  return true;
}

/** \} */

}  // namespace blender

#endif /* WITH_FFMPEG */
