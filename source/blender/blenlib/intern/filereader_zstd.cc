/* SPDX-FileCopyrightText: 2021 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 */

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <limits>
#include <zstd.h>

#include "BLI_fileops.hh"
#include "BLI_filereader.hh"
#include "BLI_map.hh"
#include "BLI_vector.hh"

#include "MEM_guardedalloc.h"

namespace blender {

namespace {

/* Bound per-reader LRU cache to 16 MiB and enforce a process-wide 64 MiB soft budget across
 * concurrently open readers so opening a scene with 20+ linked compressed libraries stays
 * well within memory limits. */
constexpr size_t kZstdReaderCacheMaxBytes = 16 * 1024 * 1024;
constexpr size_t kZstdGlobalCacheMaxBytes = 64 * 1024 * 1024;
constexpr int64_t kZstdCacheMaxEntries = 64;
/* Independent cap on retained compressed scratch buffer per reader. Larger frames use a
 * temporary buffer or bounded streaming decompression. */
constexpr size_t kZstdRetainedCompressedScratchMax = 4 * 1024 * 1024;

std::atomic<size_t> g_zstd_cache_total_bytes{0};

struct ZstdCachedFrame {
  int frame = -1;
  char *data = nullptr;
  size_t capacity = 0;
  uint64_t last_used = 0;
};

struct ZstdSeekState {
  int frames_num = 0;
  size_t *compressed_ofs = nullptr;
  size_t *uncompressed_ofs = nullptr;

  /** Bounded multi-frame LRU cache for decompressed frames. */
  Vector<ZstdCachedFrame> cache_slots;
  Map<int, int64_t> frame_to_slot;
  size_t cached_bytes = 0;
  uint64_t lru_clock = 0;

  /** Fast-path pointer to the most recently accessed frame. */
  int last_frame = -1;
  const char *last_data = nullptr;

  /** Reusable scratch buffer for reading compressed frames from the base reader. */
  char *compressed_buf = nullptr;
  size_t compressed_buf_cap = 0;

  void clear_cache()
  {
    for (ZstdCachedFrame &slot : cache_slots) {
      MEM_SAFE_DELETE(slot.data);
    }
    if (cached_bytes > 0) {
      g_zstd_cache_total_bytes.fetch_sub(cached_bytes, std::memory_order_relaxed);
    }
    cache_slots.clear();
    frame_to_slot.clear();
    cached_bytes = 0;
    lru_clock = 0;
    last_frame = -1;
    last_data = nullptr;
    MEM_SAFE_DELETE(compressed_buf);
    compressed_buf_cap = 0;
  }

  void clear_all()
  {
    clear_cache();
    MEM_SAFE_DELETE(compressed_ofs);
    MEM_SAFE_DELETE(uncompressed_ofs);
    frames_num = 0;
  }
};

}  // namespace

struct ZstdReader {
  FileReader reader = {};

  FileReader *base = nullptr;

  ZSTD_DCtx *ctx = nullptr;
  ZSTD_inBuffer in_buf = {};
  size_t in_buf_max_size = 0;
  bool stream_eof = false;
  bool stream_error = false;

  ZstdSeekState seek;
};

static bool zstd_read_u32(FileReader *base, uint32_t *val)
{
  if (base->read(base, val, sizeof(uint32_t)) != sizeof(uint32_t)) {
    return false;
  }
  /* NOTE: this is endianness-sensitive.
   * `val` would need to be switched on a big endian system. */
  return true;
}

static bool zstd_read_seek_table(ZstdReader *zstd)
{
  FileReader *base = zstd->base;
  if (base->seek == nullptr) {
    return false;
  }

  /* The seek table frame is at the end of the file, so seek there
   * and verify that there is enough data. */
  if (base->seek(base, -4, SEEK_END) < 13) {
    return false;
  }
  uint32_t magic;
  if (!zstd_read_u32(base, &magic) || magic != 0x8F92EAB1) {
    return false;
  }

  uint8_t flags;
  if (base->seek(base, -5, SEEK_END) < 0 || base->read(base, &flags, 1) != 1) {
    return false;
  }
  /* Bit 7 indicates check-sums. Bits 5 and 6 must be zero. */
  const bool has_checksums = (flags & 0x80) != 0;
  if (flags & 0x60) {
    return false;
  }

  uint32_t frames_num;
  if (base->seek(base, -9, SEEK_END) < 0 || !zstd_read_u32(base, &frames_num)) {
    return false;
  }

  /* Reject empty or absurd frame counts before arithmetic and allocation. */
  if (frames_num == 0 || frames_num > uint32_t(std::numeric_limits<int32_t>::max() / 2)) {
    return false;
  }

  /* Each frame has either 2 or 3 uint32_t, and after that we have
   * frames_num, flags and magic for another 9 bytes. Compute in uint64_t to avoid wrap. */
  const uint64_t entry_size = has_checksums ? 12ULL : 8ULL;
  const uint64_t expected_frame_length_u64 = uint64_t(frames_num) * entry_size + 9ULL;
  if (expected_frame_length_u64 > std::numeric_limits<uint32_t>::max()) {
    return false;
  }
  const uint32_t expected_frame_length = uint32_t(expected_frame_length_u64);

  /* The frame starts with another magic number and its length, but these
   * two fields are not included when counting length. */
  const uint64_t frame_start_ofs_u64 = 8ULL + expected_frame_length_u64;
  if (frame_start_ofs_u64 > uint64_t(std::numeric_limits<off64_t>::max())) {
    return false;
  }
  const off64_t frame_start_ofs = off64_t(frame_start_ofs_u64);

  /* Sanity check: Before the start of the seek table frame,
   * there must be frames_num frames, each of which at least 8 bytes long. */
  const off64_t seek_frame_start = base->seek(base, -frame_start_ofs, SEEK_END);
  if (seek_frame_start < 0 || uint64_t(seek_frame_start) < uint64_t(frames_num) * 8ULL) {
    return false;
  }

  if (!zstd_read_u32(base, &magic) || magic != 0x184D2A5E) {
    return false;
  }

  uint32_t frame_length;
  if (!zstd_read_u32(base, &frame_length) || frame_length != expected_frame_length) {
    return false;
  }

  const size_t table_entries = size_t(frames_num) + 1;
  size_t *compressed_ofs_arr = MEM_new_array_uninitialized<size_t>(table_entries, __func__);
  size_t *uncompressed_ofs_arr = MEM_new_array_uninitialized<size_t>(table_entries, __func__);
  if (compressed_ofs_arr == nullptr || uncompressed_ofs_arr == nullptr) {
    MEM_SAFE_DELETE(compressed_ofs_arr);
    MEM_SAFE_DELETE(uncompressed_ofs_arr);
    return false;
  }

  zstd->seek.frames_num = int(frames_num);
  zstd->seek.compressed_ofs = compressed_ofs_arr;
  zstd->seek.uncompressed_ofs = uncompressed_ofs_arr;

  /* Batch-read seek table entries to avoid 2*frames_num individual read syscalls. */
  constexpr uint32_t kBatchEntries = 4096;
  Vector<uint8_t> entry_buf;
  entry_buf.resize(size_t(std::min(frames_num, kBatchEntries)) * size_t(entry_size));

  const uint64_t max_off = std::min(uint64_t(std::numeric_limits<off64_t>::max()),
                                    uint64_t(std::numeric_limits<size_t>::max()));
  uint64_t compressed_ofs = 0;
  uint64_t uncompressed_ofs = 0;
  uint32_t i = 0;
  bool valid = true;
  while (i < frames_num && valid) {
    const uint32_t batch = std::min(frames_num - i, kBatchEntries);
    const size_t batch_bytes = size_t(batch) * size_t(entry_size);
    if (base->read(base, entry_buf.data(), batch_bytes) != int64_t(batch_bytes)) {
      valid = false;
      break;
    }
    const uint8_t *ptr = entry_buf.data();
    for (uint32_t j = 0; j < batch; j++, i++, ptr += entry_size) {
      uint32_t compressed_size, uncompressed_size;
      memcpy(&compressed_size, ptr, sizeof(uint32_t));
      memcpy(&uncompressed_size, ptr + sizeof(uint32_t), sizeof(uint32_t));
      if (compressed_size == 0 ||
          compressed_size > uint64_t(seek_frame_start) - compressed_ofs ||
          uncompressed_size > max_off - uncompressed_ofs)
      {
        valid = false;
        break;
      }
      zstd->seek.compressed_ofs[i] = size_t(compressed_ofs);
      zstd->seek.uncompressed_ofs[i] = size_t(uncompressed_ofs);
      compressed_ofs += compressed_size;
      uncompressed_ofs += uncompressed_size;
    }
  }
  zstd->seek.compressed_ofs[frames_num] = size_t(compressed_ofs);
  zstd->seek.uncompressed_ofs[frames_num] = size_t(uncompressed_ofs);

  /* Seek to the end of the previous frame for the following #BHead frame detection. */
  if (!valid || i != frames_num || compressed_ofs != uint64_t(seek_frame_start) ||
      base->seek(base, seek_frame_start, SEEK_SET) < 0)
  {
    zstd->seek.clear_all();
    return false;
  }

  return true;
}

/* Find out which frame contains the given position in the uncompressed stream.
 * Basically just bisection. */
static int zstd_frame_from_pos(ZstdReader *zstd, size_t pos)
{
  int low = 0, high = zstd->seek.frames_num;

  if (pos >= zstd->seek.uncompressed_ofs[zstd->seek.frames_num]) {
    return -1;
  }

  while (low + 1 < high) {
    int mid = low + ((high - low) >> 1);
    if (zstd->seek.uncompressed_ofs[mid] <= pos) {
      low = mid;
    }
    else {
      high = mid;
    }
  }

  return low;
}

/* Bounded streaming decompression for frames that exceed the LRU cache budget, avoiding giant
 * per-frame allocations on oversized or malformed frames while preserving full seek support. */
static bool zstd_read_frame_streaming(ZstdReader *zstd,
                                      const int frame,
                                      const size_t offset_in_frame,
                                      void *dst,
                                      const size_t read_len)
{
  if (read_len == 0) {
    return true;
  }

  const ZstdSeekState &seek = zstd->seek;
  const size_t compressed_size = seek.compressed_ofs[frame + 1] - seek.compressed_ofs[frame];
  const size_t uncompressed_size = seek.uncompressed_ofs[frame + 1] - seek.uncompressed_ofs[frame];
  if (offset_in_frame > uncompressed_size || read_len > uncompressed_size - offset_in_frame) {
    return false;
  }

  if (zstd->base->seek(zstd->base, off64_t(seek.compressed_ofs[frame]), SEEK_SET) < 0) {
    return false;
  }

  ZSTD_DCtx_reset(zstd->ctx, ZSTD_reset_session_only);

  const size_t in_chunk = std::min(compressed_size, ZSTD_DStreamInSize());
  const size_t out_chunk = ZSTD_DStreamOutSize();
  char *in_mem = MEM_new_array_uninitialized<char>(in_chunk, __func__);
  char *out_mem = MEM_new_array_uninitialized<char>(out_chunk, __func__);
  if (in_mem == nullptr || out_mem == nullptr) {
    MEM_SAFE_DELETE(in_mem);
    MEM_SAFE_DELETE(out_mem);
    return false;
  }

  size_t comp_remaining = compressed_size;
  size_t decoded_pos = 0;
  size_t copied = 0;
  ZSTD_inBuffer in_buf = {in_mem, 0, 0};
  bool ok = true;

  while (copied < read_len) {
    if (in_buf.pos == in_buf.size) {
      if (comp_remaining == 0) {
        ok = false;
        break;
      }
      const size_t to_read = std::min(comp_remaining, in_chunk);
      if (zstd->base->read(zstd->base, in_mem, to_read) != int64_t(to_read)) {
        ok = false;
        break;
      }
      in_buf.pos = 0;
      in_buf.size = to_read;
      comp_remaining -= to_read;
    }

    ZSTD_outBuffer out_buf = {out_mem, out_chunk, 0};
    const size_t ret = ZSTD_decompressStream(zstd->ctx, &out_buf, &in_buf);
    if (ZSTD_isError(ret)) {
      ok = false;
      break;
    }

    if (out_buf.pos > 0) {
      const size_t chunk_start = decoded_pos;
      const size_t chunk_end = decoded_pos + out_buf.pos;
      const size_t want_start = offset_in_frame + copied;
      const size_t want_end = offset_in_frame + read_len;
      if (chunk_end > want_start && chunk_start < want_end) {
        const size_t copy_from = std::max(chunk_start, want_start) - chunk_start;
        const size_t copy_to = std::min(chunk_end, want_end) - chunk_start;
        const size_t copy_len = copy_to - copy_from;
        memcpy(static_cast<char *>(dst) + copied, out_mem + copy_from, copy_len);
        copied += copy_len;
      }
      decoded_pos = chunk_end;
    }

    if (ret == 0 && copied < read_len) {
      /* Frame finished before producing the expected bytes. */
      ok = false;
      break;
    }
  }

  ZSTD_DCtx_reset(zstd->ctx, ZSTD_reset_session_only);
  MEM_delete(in_mem);
  MEM_delete(out_mem);
  return ok && copied == read_len;
}

/* Ensure that the requested frame is decompressed and resident in the bounded LRU cache.
 * Caller guarantees `uncompressed_size <= kZstdReaderCacheMaxBytes` and
 * `compressed_size <= kZstdReaderCacheMaxBytes`. */
static const char *zstd_ensure_cache(ZstdReader *zstd, int frame)
{
  ZstdSeekState &seek = zstd->seek;

  /* Fast path: repeated sequential access inside the most recently used frame. */
  if (seek.last_frame == frame) {
    return seek.last_data;
  }

  /* Multi-frame LRU lookup: avoids re-decompressing frames across multi-pass .blend reads. */
  if (const int64_t *slot_idx_ptr = seek.frame_to_slot.lookup_ptr(frame)) {
    ZstdCachedFrame &slot = seek.cache_slots[*slot_idx_ptr];
    slot.last_used = ++seek.lru_clock;
    seek.last_frame = frame;
    seek.last_data = slot.data;
    return slot.data;
  }

  const size_t compressed_size = seek.compressed_ofs[frame + 1] - seek.compressed_ofs[frame];
  const size_t uncompressed_size = seek.uncompressed_ofs[frame + 1] - seek.uncompressed_ofs[frame];
  if (uncompressed_size == 0) {
    return nullptr;
  }

  /* Acquire compressed scratch buffer, capping retained scratch size independently so a single
   * large compressed frame never stays resident for the lifetime of the reader. */
  char *compressed_ptr = nullptr;
  char *temp_compressed_buf = nullptr;
  if (compressed_size <= kZstdRetainedCompressedScratchMax) {
    if (seek.compressed_buf_cap < compressed_size) {
      MEM_SAFE_DELETE(seek.compressed_buf);
      seek.compressed_buf_cap = 0;
      char *new_buf = MEM_new_array_uninitialized<char>(compressed_size, __func__);
      if (new_buf == nullptr) {
        return nullptr;
      }
      seek.compressed_buf = new_buf;
      seek.compressed_buf_cap = compressed_size;
    }
    compressed_ptr = seek.compressed_buf;
  }
  else {
    temp_compressed_buf = MEM_new_array_uninitialized<char>(compressed_size, __func__);
    if (temp_compressed_buf == nullptr) {
      return nullptr;
    }
    compressed_ptr = temp_compressed_buf;
  }

  if (zstd->base->seek(zstd->base, off64_t(seek.compressed_ofs[frame]), SEEK_SET) < 0 ||
      zstd->base->read(zstd->base, compressed_ptr, compressed_size) != int64_t(compressed_size))
  {
    MEM_SAFE_DELETE(temp_compressed_buf);
    return nullptr;
  }

  /* Evict LRU frames as needed to stay within per-reader and global memory budgets, recycling a
   * suitably sized buffer when available to avoid heap churn. */
  char *uncompressed_data = nullptr;
  size_t uncompressed_cap = 0;

  while (!seek.cache_slots.is_empty() &&
         (seek.cached_bytes + uncompressed_size > kZstdReaderCacheMaxBytes ||
          seek.cache_slots.size() >= kZstdCacheMaxEntries ||
          g_zstd_cache_total_bytes.load(std::memory_order_relaxed) + uncompressed_size >
              kZstdGlobalCacheMaxBytes))
  {
    int64_t victim_idx = 0;
    uint64_t oldest_tick = seek.cache_slots[0].last_used;
    for (int64_t idx = 1; idx < seek.cache_slots.size(); idx++) {
      if (seek.cache_slots[idx].last_used < oldest_tick) {
        oldest_tick = seek.cache_slots[idx].last_used;
        victim_idx = idx;
      }
    }

    ZstdCachedFrame victim = seek.cache_slots[victim_idx];
    if (seek.last_frame == victim.frame) {
      seek.last_frame = -1;
      seek.last_data = nullptr;
    }
    seek.frame_to_slot.remove_contained(victim.frame);
    seek.cached_bytes -= victim.capacity;
    g_zstd_cache_total_bytes.fetch_sub(victim.capacity, std::memory_order_relaxed);

    const int64_t last_idx = seek.cache_slots.size() - 1;
    if (victim_idx != last_idx) {
      seek.cache_slots[victim_idx] = seek.cache_slots[last_idx];
      seek.frame_to_slot.lookup(seek.cache_slots[victim_idx].frame) = victim_idx;
    }
    seek.cache_slots.pop_last();

    if (uncompressed_data == nullptr && victim.capacity >= uncompressed_size &&
        victim.capacity <= uncompressed_size * 2)
    {
      uncompressed_data = victim.data;
      uncompressed_cap = victim.capacity;
    }
    else {
      MEM_delete(victim.data);
    }
  }

  if (uncompressed_data == nullptr) {
    uncompressed_data = MEM_new_array_uninitialized<char>(uncompressed_size, __func__);
    if (uncompressed_data == nullptr) {
      MEM_SAFE_DELETE(temp_compressed_buf);
      return nullptr;
    }
    uncompressed_cap = uncompressed_size;
  }

  const size_t res = ZSTD_decompressDCtx(
      zstd->ctx, uncompressed_data, uncompressed_size, compressed_ptr, compressed_size);
  MEM_SAFE_DELETE(temp_compressed_buf);
  if (ZSTD_isError(res) || res < uncompressed_size) {
    MEM_delete(uncompressed_data);
    return nullptr;
  }

  const int64_t slot_idx = seek.cache_slots.size();
  seek.cache_slots.append({frame, uncompressed_data, uncompressed_cap, ++seek.lru_clock});
  seek.frame_to_slot.add_new(frame, slot_idx);
  seek.cached_bytes += uncompressed_cap;
  g_zstd_cache_total_bytes.fetch_add(uncompressed_cap, std::memory_order_relaxed);
  seek.last_frame = frame;
  seek.last_data = uncompressed_data;
  return uncompressed_data;
}

static int64_t zstd_read_seekable(FileReader *reader, void *buffer, size_t size)
{
  ZstdReader *zstd = reinterpret_cast<ZstdReader *>(reader);
  const size_t total_size = zstd->seek.uncompressed_ofs[zstd->seek.frames_num];

  if (zstd->reader.offset < 0 || size_t(zstd->reader.offset) >= total_size) {
    return 0;
  }

  const size_t remaining = total_size - size_t(zstd->reader.offset);
  const size_t clamped_size = std::min(size, std::min(remaining, size_t(INT64_MAX)));
  const size_t end_offset = size_t(zstd->reader.offset) + clamped_size;
  size_t read_len = 0;

  while (size_t(zstd->reader.offset) < end_offset) {
    const int frame = zstd_frame_from_pos(zstd, size_t(zstd->reader.offset));
    if (frame < 0) {
      /* EOF is reached, so return as much as we can. */
      break;
    }

    const size_t frame_end_offset = std::min(zstd->seek.uncompressed_ofs[frame + 1], end_offset);
    const size_t frame_read_len = frame_end_offset - size_t(zstd->reader.offset);
    const size_t offset_in_frame = size_t(zstd->reader.offset) -
                                   zstd->seek.uncompressed_ofs[frame];

    const size_t compressed_size = zstd->seek.compressed_ofs[frame + 1] -
                                   zstd->seek.compressed_ofs[frame];
    const size_t uncompressed_size = zstd->seek.uncompressed_ofs[frame + 1] -
                                     zstd->seek.uncompressed_ofs[frame];

    if (uncompressed_size > kZstdReaderCacheMaxBytes ||
        compressed_size > kZstdReaderCacheMaxBytes)
    {
      if (!zstd_read_frame_streaming(zstd,
                                     frame,
                                     offset_in_frame,
                                     static_cast<char *>(buffer) + read_len,
                                     frame_read_len))
      {
        break;
      }
    }
    else {
      const char *framedata = zstd_ensure_cache(zstd, frame);
      if (framedata == nullptr) {
        /* Error while reading the frame, so return as much as we can. */
        break;
      }
      memcpy(
          static_cast<char *>(buffer) + read_len, framedata + offset_in_frame, frame_read_len);
    }

    read_len += frame_read_len;
    zstd->reader.offset = off64_t(frame_end_offset);
  }

  return int64_t(read_len);
}

static off64_t zstd_seek(FileReader *reader, off64_t offset, int whence)
{
  ZstdReader *zstd = reinterpret_cast<ZstdReader *>(reader);
  const off64_t file_size = off64_t(zstd->seek.uncompressed_ofs[zstd->seek.frames_num]);

  off64_t base_pos = 0;
  if (whence == SEEK_SET) {
    base_pos = 0;
  }
  else if (whence == SEEK_CUR) {
    base_pos = zstd->reader.offset;
  }
  else if (whence == SEEK_END) {
    base_pos = file_size;
  }
  else {
    return -1;
  }

  /* Validate displacement before adding to prevent signed overflow. */
  if (offset < 0) {
    if (offset < -base_pos) {
      return -1;
    }
  }
  else {
    if (offset > file_size - base_pos) {
      return -1;
    }
  }

  zstd->reader.offset = base_pos + offset;
  return zstd->reader.offset;
}

static int64_t zstd_read(FileReader *reader, void *buffer, size_t size)
{
  ZstdReader *zstd = reinterpret_cast<ZstdReader *>(reader);
  if (zstd->stream_error) {
    return 0;
  }

  ZSTD_outBuffer output = {buffer, size, 0};

  while (output.pos < output.size) {
    if (zstd->in_buf.pos == zstd->in_buf.size) {
      /* Clear both cursor fields before refilling so EOF/error can never replay old bytes. */
      zstd->in_buf.pos = 0;
      zstd->in_buf.size = 0;
      if (zstd->stream_eof) {
        break;
      }

      const int64_t readsize = zstd->base->read(
          zstd->base, const_cast<void *>(zstd->in_buf.src), zstd->in_buf_max_size);

      if (readsize > 0) {
        /* We got some data, so mark the buffer as refilled. */
        zstd->in_buf.size = size_t(readsize);
      }
      else {
        if (readsize < 0) {
          zstd->stream_error = true;
        }
        else {
          zstd->stream_eof = true;
        }
        break;
      }
    }

    if (ZSTD_isError(ZSTD_decompressStream(zstd->ctx, &output, &zstd->in_buf))) {
      zstd->stream_error = true;
      zstd->in_buf.pos = 0;
      zstd->in_buf.size = 0;
      break;
    }
  }

  zstd->reader.offset += off64_t(output.pos);
  return int64_t(output.pos);
}

static void zstd_destroy(ZstdReader *zstd)
{
  if (zstd->ctx != nullptr) {
    ZSTD_freeDCtx(zstd->ctx);
    zstd->ctx = nullptr;
  }
  zstd->seek.clear_all();
  if (zstd->in_buf.src != nullptr) {
    MEM_delete(static_cast<const std::byte *>(zstd->in_buf.src));
    zstd->in_buf.src = nullptr;
  }
  if (zstd->base != nullptr) {
    zstd->base->close(zstd->base);
    zstd->base = nullptr;
  }
  MEM_delete(zstd);
}

static void zstd_close(FileReader *reader)
{
  zstd_destroy(reinterpret_cast<ZstdReader *>(reader));
}

FileReader *BLI_filereader_new_zstd(FileReader *base)
{
  ZstdReader *zstd = MEM_new<ZstdReader>(__func__);
  if (zstd == nullptr) {
    base->close(base);
    return nullptr;
  }

  zstd->base = base;
  zstd->ctx = ZSTD_createDCtx();
  if (zstd->ctx == nullptr) {
    zstd_destroy(zstd);
    return nullptr;
  }

  if (zstd_read_seek_table(zstd)) {
    zstd->reader.read = zstd_read_seekable;
    zstd->reader.seek = zstd_seek;
  }
  else {
    zstd->reader.read = zstd_read;
    zstd->reader.seek = nullptr;

    zstd->in_buf_max_size = ZSTD_DStreamInSize();
    zstd->in_buf.src = MEM_new_array_uninitialized<std::byte>(zstd->in_buf_max_size,
                                                              "zstd in buf");
    if (zstd->in_buf.src == nullptr) {
      zstd_destroy(zstd);
      return nullptr;
    }
    zstd->in_buf.size = 0;
    zstd->in_buf.pos = 0;
  }
  zstd->reader.close = zstd_close;

  /* Rewind after the seek table check so that zstd_read starts at the file's start. */
  if (zstd->base->seek != nullptr && zstd->base->seek(zstd->base, 0, SEEK_SET) < 0) {
    zstd_destroy(zstd);
    return nullptr;
  }

  return reinterpret_cast<FileReader *>(zstd);
}

}  // namespace blender
