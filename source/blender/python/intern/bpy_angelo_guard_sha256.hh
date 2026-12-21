/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * SHA-256 (FIPS 180-4) in C, for `_bpy._angelo_guard`: the digest of a script's text or a file's
 * bytes is computed where no Python can replace the function that computes it.
 */

#include <cstddef>
#include <cstdint>

namespace blender::angelo_guard {

void sha256(const void *data, size_t size, uint8_t r_digest[32]);

/** Fixed-memory streaming SHA-256 context (64-byte internal buffer; zero heap allocation). */
struct Sha256Stream {
  uint32_t state[8];
  uint8_t buf[64];
  size_t buf_len;
  uint64_t total_bytes;

  void init();
  void update(const void *data, size_t size);
  void finalize(uint8_t r_digest[32]);
};

}  // namespace blender::angelo_guard
