/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * SHA-256 (FIPS 180-4), a direct implementation of the standard's algorithm.
 */

#include <cstring>

#include "bpy_angelo_guard_sha256.hh"

namespace blender::angelo_guard {

static const uint32_t K[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
};

static inline uint32_t rotr(uint32_t x, int n)
{
  return (x >> n) | (x << (32 - n));
}

static void block(uint32_t state[8], const uint8_t chunk[64])
{
  uint32_t w[64];
  for (int i = 0; i < 16; i++) {
    w[i] = (uint32_t(chunk[i * 4]) << 24) | (uint32_t(chunk[i * 4 + 1]) << 16) |
           (uint32_t(chunk[i * 4 + 2]) << 8) | uint32_t(chunk[i * 4 + 3]);
  }
  for (int i = 16; i < 64; i++) {
    const uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
    const uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
    w[i] = w[i - 16] + s0 + w[i - 7] + s1;
  }
  uint32_t a = state[0], b = state[1], c = state[2], d = state[3];
  uint32_t e = state[4], f = state[5], g = state[6], h = state[7];
  for (int i = 0; i < 64; i++) {
    const uint32_t s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
    const uint32_t ch = (e & f) ^ (~e & g);
    const uint32_t t1 = h + s1 + ch + K[i] + w[i];
    const uint32_t s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
    const uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
    const uint32_t t2 = s0 + maj;
    h = g;
    g = f;
    f = e;
    e = d + t1;
    d = c;
    c = b;
    b = a;
    a = t1 + t2;
  }
  state[0] += a;
  state[1] += b;
  state[2] += c;
  state[3] += d;
  state[4] += e;
  state[5] += f;
  state[6] += g;
  state[7] += h;
}

void Sha256Stream::init()
{
  state[0] = 0x6a09e667;
  state[1] = 0xbb67ae85;
  state[2] = 0x3c6ef372;
  state[3] = 0xa54ff53a;
  state[4] = 0x510e527f;
  state[5] = 0x9b05688c;
  state[6] = 0x1f83d9ab;
  state[7] = 0x5be0cd19;
  buf_len = 0;
  total_bytes = 0;
}

void Sha256Stream::update(const void *data, size_t size)
{
  if (size == 0) {
    return;
  }
  const uint8_t *bytes = static_cast<const uint8_t *>(data);
  total_bytes += uint64_t(size);
  if (buf_len > 0) {
    const size_t take = (64 - buf_len < size) ? (64 - buf_len) : size;
    memcpy(buf + buf_len, bytes, take);
    buf_len += take;
    bytes += take;
    size -= take;
    if (buf_len == 64) {
      block(state, buf);
      buf_len = 0;
    }
  }
  while (size >= 64) {
    block(state, bytes);
    bytes += 64;
    size -= 64;
  }
  if (size > 0) {
    memcpy(buf, bytes, size);
    buf_len = size;
  }
}

void Sha256Stream::finalize(uint8_t r_digest[32])
{
  uint8_t tail[128] = {0};
  if (buf_len > 0) {
    memcpy(tail, buf, buf_len);
  }
  tail[buf_len] = 0x80;
  const size_t tail_size = buf_len < 56 ? 64 : 128;
  const uint64_t bits = total_bytes * 8;
  for (int i = 0; i < 8; i++) {
    tail[tail_size - 1 - i] = uint8_t(bits >> (8 * i));
  }
  block(state, tail);
  if (tail_size == 128) {
    block(state, tail + 64);
  }
  for (int i = 0; i < 8; i++) {
    r_digest[i * 4] = uint8_t(state[i] >> 24);
    r_digest[i * 4 + 1] = uint8_t(state[i] >> 16);
    r_digest[i * 4 + 2] = uint8_t(state[i] >> 8);
    r_digest[i * 4 + 3] = uint8_t(state[i]);
  }
  buf_len = 0;
}

void sha256(const void *data, size_t size, uint8_t r_digest[32])
{
  Sha256Stream ctx;
  ctx.init();
  ctx.update(data, size);
  ctx.finalize(r_digest);
}

}  // namespace blender::angelo_guard
