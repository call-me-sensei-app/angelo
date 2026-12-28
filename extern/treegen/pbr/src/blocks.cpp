// BC3 and BC5 encoders. Colour endpoints lie on the main axis of the sixteen colours of a block (the direction along
// which they spread most), single channels between their extremes: simple, fast, and close to what slower encoders
// reach on the soft pictures that TreeGen paints.
#include "blocks.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace treegen::pbr {

namespace {

// The sixteen texels of a block, repeating edge texels where the picture is smaller than four.
void gather(const uint8_t* rgba, uint32_t width, uint32_t height, uint32_t bx, uint32_t by, uint8_t (&block)[16][4]) {
  for (uint32_t y = 0; y < 4; y++)
    for (uint32_t x = 0; x < 4; x++) {
      const uint32_t sx = std::min(bx * 4 + x, width - 1), sy = std::min(by * 4 + y, height - 1);
      std::memcpy(block[y * 4 + x], rgba + (size_t(sy) * width + sx) * 4, 4);
    }
}

uint16_t to565(const float (&c)[3]) {
  const auto q = [](float v, int bits) { return uint16_t(std::clamp(std::lround(v / 255.0f * ((1 << bits) - 1)), 0L, long((1 << bits) - 1))); };
  return uint16_t(q(c[0], 5) << 11 | q(c[1], 6) << 5 | q(c[2], 5));
}

void from565(uint16_t v, float (&c)[3]) {
  c[0] = float((v >> 11) & 31) * 255.0f / 31;
  c[1] = float((v >> 5) & 63) * 255.0f / 63;
  c[2] = float(v & 31) * 255.0f / 31;
}

// Eight bytes of colour: two endpoints in 5:6:5 and a two-bit index for each texel, in four-colour mode.
void colourBlock(const uint8_t (&block)[16][4], uint8_t* out) {
  float mean[3] = {};
  for (const auto& t : block)
    for (int c = 0; c < 3; c++) mean[c] += t[c] / 16.0f;
  float cov[6] = {};
  for (const auto& t : block) {
    const float d[3] = {t[0] - mean[0], t[1] - mean[1], t[2] - mean[2]};
    cov[0] += d[0] * d[0], cov[1] += d[0] * d[1], cov[2] += d[0] * d[2];
    cov[3] += d[1] * d[1], cov[4] += d[1] * d[2], cov[5] += d[2] * d[2];
  }
  // The main axis by a few steps of power iteration.
  float axis[3] = {1, 1, 1};
  for (int i = 0; i < 6; i++) {
    const float next[3] = {cov[0] * axis[0] + cov[1] * axis[1] + cov[2] * axis[2],
                           cov[1] * axis[0] + cov[3] * axis[1] + cov[4] * axis[2],
                           cov[2] * axis[0] + cov[4] * axis[1] + cov[5] * axis[2]};
    const float length = std::sqrt(next[0] * next[0] + next[1] * next[1] + next[2] * next[2]);
    if (length < 1e-6f) break;
    for (int c = 0; c < 3; c++) axis[c] = next[c] / length;
  }
  float low = 1e9f, high = -1e9f;
  for (const auto& t : block) {
    const float p = (t[0] - mean[0]) * axis[0] + (t[1] - mean[1]) * axis[1] + (t[2] - mean[2]) * axis[2];
    low = std::min(low, p), high = std::max(high, p);
  }
  float a[3], b[3];
  for (int c = 0; c < 3; c++) {
    a[c] = std::clamp(mean[c] + axis[c] * high, 0.0f, 255.0f);
    b[c] = std::clamp(mean[c] + axis[c] * low, 0.0f, 255.0f);
  }
  uint16_t c0 = to565(a), c1 = to565(b);
  if (c0 < c1) std::swap(c0, c1);
  float palette[4][3];
  from565(c0, palette[0]);
  from565(c1, palette[1]);
  for (int c = 0; c < 3; c++) {
    palette[2][c] = (2 * palette[0][c] + palette[1][c]) / 3;
    palette[3][c] = (palette[0][c] + 2 * palette[1][c]) / 3;
  }
  uint32_t indices = 0;
  if (c0 != c1)
    for (int i = 0; i < 16; i++) {
      int best = 0;
      float nearest = 1e30f;
      for (int k = 0; k < 4; k++) {
        float d = 0;
        for (int c = 0; c < 3; c++) d += (block[i][c] - palette[k][c]) * (block[i][c] - palette[k][c]);
        if (d < nearest) nearest = d, best = k;
      }
      indices |= uint32_t(best) << (i * 2);
    }
  std::memcpy(out, &c0, 2);
  std::memcpy(out + 2, &c1, 2);
  std::memcpy(out + 4, &indices, 4);
}

// Eight bytes of one channel: two endpoints and a three-bit index for each texel, in eight-value mode.
void channelBlock(const uint8_t (&block)[16][4], int channel, uint8_t* out) {
  uint8_t low = 255, high = 0;
  for (const auto& t : block) low = std::min(low, t[channel]), high = std::max(high, t[channel]);
  out[0] = high;
  out[1] = low;
  uint64_t indices = 0;
  if (high != low)
    for (int i = 0; i < 16; i++) {
      // Value k of the eight: 0 is high, 1 is low, 2 to 7 lie between, from high towards low.
      const float t = float(high - block[i][channel]) / float(high - low) * 7;
      const int step = std::clamp(int(std::lround(t)), 0, 7);
      const int index = step == 0 ? 0 : step == 7 ? 1 : step + 1;
      indices |= uint64_t(index) << (i * 3);
    }
  for (int k = 0; k < 6; k++) out[2 + k] = uint8_t(indices >> (8 * k));
}

}  // namespace

template <typename Block>
void compressBlocks(const uint8_t* rgba, uint32_t width, uint32_t height, std::vector<uint8_t>& out, const Block& block) {
  const uint32_t bw = (width + 3) / 4, bh = (height + 3) / 4;
  const size_t start = out.size();
  out.resize(start + size_t(bw) * bh * 16);
  for (uint32_t by = 0; by < bh; by++)
    for (uint32_t bx = 0; bx < bw; bx++) {
      uint8_t texels[16][4];
      gather(rgba, width, height, bx, by, texels);
      block(texels, out.data() + start + (size_t(by) * bw + bx) * 16);
    }
}

void compressBc3(const uint8_t* rgba, uint32_t width, uint32_t height, std::vector<uint8_t>& out) {
  compressBlocks(rgba, width, height, out, [](const uint8_t (&texels)[16][4], uint8_t* at) {
    channelBlock(texels, 3, at);  // alpha first, then colour
    colourBlock(texels, at + 8);
  });
}

void compressBc5(const uint8_t* rgba, uint32_t width, uint32_t height, std::vector<uint8_t>& out) {
  compressBlocks(rgba, width, height, out, [](const uint8_t (&texels)[16][4], uint8_t* at) {
    channelBlock(texels, 0, at);
    channelBlock(texels, 1, at + 8);
  });
}

}  // namespace treegen::pbr
