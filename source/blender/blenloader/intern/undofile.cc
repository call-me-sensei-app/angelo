/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blenloader
 */

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <zstd.h>

/* open/close */
#ifndef _WIN32
#  include <unistd.h>
#else
#  include <io.h>
#endif

#include "MEM_guardedalloc.h"

#include "DNA_listBase.h"

#include "BLI_implicit_sharing.hh"
#include "BLI_listbase.hh"
#include "BLI_vector.hh"

#include "BLO_readfile.hh"
#include "BLO_undofile.hh"

#include "BKE_lib_id.hh"
#include "BKE_main.hh"
#include "BKE_undo_system.hh"

#include "BLI_strict_flags.hh" /* IWYU pragma: keep. Keep last. */

#include "writefile.hh"

namespace blender {

/* **************** support for memory-write, for undo buffers *************** */

struct MemFileChunkPool {
  static constexpr size_t kSlabChunks = 512;

  Vector<MemFileChunk *> slabs;
  MemFileChunk *current_slab = nullptr;
  size_t next_index = kSlabChunks;

  ~MemFileChunkPool()
  {
    for (MemFileChunk *slab : slabs) {
      MEM_delete(slab);
    }
  }

  MemFileChunk *alloc()
  {
    if (next_index == kSlabChunks) {
      current_slab = MEM_new_array_uninitialized<MemFileChunk>(kSlabChunks, "MemFileChunkSlab");
      slabs.append(current_slab);
      next_index = 0;
    }
    return &current_slab[next_index++];
  }

  size_t memory_size() const
  {
    return sizeof(MemFileChunkPool) + size_t(slabs.capacity()) * sizeof(MemFileChunk *) +
           size_t(slabs.size()) * kSlabChunks * sizeof(MemFileChunk);
  }
};

void BLO_memfile_free(MemFile *memfile)
{
  if (memfile->chunk_pool != nullptr) {
    for (MemFileChunk &chunk : memfile->chunks) {
      if (chunk.is_identical == false) {
        MEM_delete(chunk.buf);
      }
    }
    BLI_listbase_clear(&memfile->chunks);
    MEM_delete(memfile->chunk_pool);
    memfile->chunk_pool = nullptr;
  }
  else {
    while (MemFileChunk *chunk = static_cast<MemFileChunk *>(BLI_pophead(&memfile->chunks))) {
      if (chunk->is_identical == false) {
        MEM_delete(chunk->buf);
      }
      MEM_delete(chunk);
    }
  }
  MEM_SAFE_DELETE(memfile->shared_storage);
  MEM_SAFE_DELETE(memfile->stored_ids);
  memfile->size = 0;
  memfile->has_compressed_chunks = false;
}

namespace {

/* Bit-exact 4-byte transpose: packs byte lane k of every 32-bit word into contiguous plane k. */
void shuffle4_encode(const char *src, char *dst, const size_t size)
{
  const size_t n = size / 4;
  uint8_t *p0 = reinterpret_cast<uint8_t *>(dst);
  uint8_t *p1 = p0 + n;
  uint8_t *p2 = p1 + n;
  uint8_t *p3 = p2 + n;
  const auto *in = reinterpret_cast<const uint8_t *>(src);
  for (size_t i = 0; i < n; i++) {
    p0[i] = in[i * 4 + 0];
    p1[i] = in[i * 4 + 1];
    p2[i] = in[i * 4 + 2];
    p3[i] = in[i * 4 + 3];
  }
}

void shuffle4_decode(const char *src, char *dst, const size_t size)
{
  const size_t n = size / 4;
  const auto *p0 = reinterpret_cast<const uint8_t *>(src);
  const uint8_t *p1 = p0 + n;
  const uint8_t *p2 = p1 + n;
  const uint8_t *p3 = p2 + n;
  auto *out = reinterpret_cast<uint8_t *>(dst);
  for (size_t i = 0; i < n; i++) {
    out[i * 4 + 0] = p0[i];
    out[i * 4 + 1] = p1[i];
    out[i * 4 + 2] = p2[i];
    out[i * 4 + 3] = p3[i];
  }
}

/* Bit-exact 3-lane wrapping uint32 delta + 4-byte transpose.
 * Lossless for all 2^32 bit patterns (including NaN, -0.0f, denormals, and non-float structs)
 * while achieving 2x-4x Zstd-1 compression on float3 mesh/shape-key/normal undo chunks. */
void delta3_shuffle4_encode(const char *src, char *dst, const size_t size)
{
  const size_t n = size / 4;
  uint8_t *p0 = reinterpret_cast<uint8_t *>(dst);
  uint8_t *p1 = p0 + n;
  uint8_t *p2 = p1 + n;
  uint8_t *p3 = p2 + n;
  uint32_t prev[3] = {0, 0, 0};
  size_t lane = 0;
  for (size_t idx = 0; idx < n; idx++) {
    uint32_t cur = 0;
    memcpy(&cur, src + idx * 4, 4);
    const uint32_t diff = cur - prev[lane];
    prev[lane] = cur;
    p0[idx] = uint8_t(diff & 0xFFu);
    p1[idx] = uint8_t((diff >> 8) & 0xFFu);
    p2[idx] = uint8_t((diff >> 16) & 0xFFu);
    p3[idx] = uint8_t((diff >> 24) & 0xFFu);
    lane = (lane == 2) ? 0 : (lane + 1);
  }
}

void delta3_shuffle4_decode(const char *src, char *dst, const size_t size)
{
  const size_t n = size / 4;
  const auto *p0 = reinterpret_cast<const uint8_t *>(src);
  const uint8_t *p1 = p0 + n;
  const uint8_t *p2 = p1 + n;
  const uint8_t *p3 = p2 + n;
  uint32_t acc[3] = {0, 0, 0};
  size_t lane = 0;
  for (size_t idx = 0; idx < n; idx++) {
    const uint32_t diff = uint32_t(p0[idx]) | (uint32_t(p1[idx]) << 8) |
                          (uint32_t(p2[idx]) << 16) | (uint32_t(p3[idx]) << 24);
    acc[lane] += diff;
    memcpy(dst + idx * 4, &acc[lane], 4);
    lane = (lane == 2) ? 0 : (lane + 1);
  }
}

bool memfile_chunk_decompress_into(const MemFileChunk &chunk,
                                   char *dst,
                                   char *&tmp_buf,
                                   size_t &tmp_cap)
{
  if (chunk.compress_codec == MEMFILE_COMPRESS_ZSTD ||
      chunk.compress_codec == MEMFILE_COMPRESS_NONE)
  {
    const size_t decoded = ZSTD_decompress(dst, chunk.size, chunk.buf, chunk.compressed_size);
    return !ZSTD_isError(decoded) && decoded == chunk.size;
  }
  if (chunk.size > tmp_cap) {
    MEM_SAFE_DELETE(tmp_buf);
    tmp_buf = MEM_new_array_uninitialized<char>(chunk.size, "MemFileDecodeTmp");
    tmp_cap = chunk.size;
  }
  const size_t decoded = ZSTD_decompress(tmp_buf, chunk.size, chunk.buf, chunk.compressed_size);
  if (ZSTD_isError(decoded) || decoded != chunk.size) {
    return false;
  }
  if (chunk.compress_codec == MEMFILE_COMPRESS_DELTA3_SHUFFLE4_ZSTD) {
    delta3_shuffle4_decode(tmp_buf, dst, chunk.size);
    return true;
  }
  if (chunk.compress_codec == MEMFILE_COMPRESS_SHUFFLE4_ZSTD) {
    shuffle4_decode(tmp_buf, dst, chunk.size);
    return true;
  }
  return false;
}

}  // namespace

size_t BLO_memfile_compress_cold(MemFile *memfile)
{
  if (memfile == nullptr || memfile->has_compressed_chunks) {
    return 0;
  }
  constexpr size_t kMinCompressBytes = 4096;
  size_t total_saved = 0;
  bool any_compressed = false;
  char *scratch_best = nullptr;
  char *scratch_alt = nullptr;
  char *filter_buf = nullptr;
  size_t scratch_cap = 0;
  size_t filter_cap = 0;

  for (MemFileChunk &chunk : memfile->chunks) {
    /* Only compress chunks exclusively owned by this step and NOT aliased by any future step.
     * `!is_identical` guarantees this step owns `buf`; `!is_identical_future` guarantees the next
     * step did not reuse `buf`, so replacing `buf` cannot dangle any pointer in another step. */
    if (chunk.is_identical || chunk.is_identical_future || chunk.compressed_size != 0 ||
        chunk.size < kMinCompressBytes || chunk.buf == nullptr)
    {
      continue;
    }
    const size_t bound = ZSTD_compressBound(chunk.size);
    if (bound > scratch_cap) {
      MEM_SAFE_DELETE(scratch_best);
      MEM_SAFE_DELETE(scratch_alt);
      scratch_best = MEM_new_array_uninitialized<char>(bound, "MemFileZstdScratch");
      scratch_alt = MEM_new_array_uninitialized<char>(bound, "MemFileZstdScratchAlt");
      scratch_cap = bound;
    }

    size_t best_csize = ZSTD_compress(scratch_best, bound, chunk.buf, chunk.size, 1);
    uint8_t best_codec = MEMFILE_COMPRESS_ZSTD;
    if (ZSTD_isError(best_csize)) {
      best_csize = chunk.size;
    }

    /* When raw Zstd does not already achieve >= 4x compression (typical for dense float32 mesh,
     * shape-key, normal, UV, and weight arrays), try bit-exact byte-shuffle / 3-lane delta
     * preconditioning and keep whichever produces the smaller payload. */
    if (best_csize * 4 > chunk.size && (chunk.size % 4) == 0) {
      if (chunk.size > filter_cap) {
        MEM_SAFE_DELETE(filter_buf);
        filter_buf = MEM_new_array_uninitialized<char>(chunk.size, "MemFileFilterScratch");
        filter_cap = chunk.size;
      }
      /* Blender's writefile.cc splits large float3 arrays into MEM_CHUNK_SIZE (~32 KiB) pieces
       * whose byte length is divisible by 4 (not necessarily 12), so run 3-lane delta whenever
       * chunk.size % 4 == 0 (rotated 3-float chunks still stay 3-lane correlated). */
      delta3_shuffle4_encode(chunk.buf, filter_buf, chunk.size);
      const size_t d3_csize = ZSTD_compress(scratch_alt, bound, filter_buf, chunk.size, 3);
      if (!ZSTD_isError(d3_csize) && d3_csize > 0 && d3_csize < best_csize) {
        std::swap(scratch_best, scratch_alt);
        best_csize = d3_csize;
        best_codec = MEMFILE_COMPRESS_DELTA3_SHUFFLE4_ZSTD;
      }
      if (best_codec == MEMFILE_COMPRESS_ZSTD || best_csize * 2 > chunk.size) {
        shuffle4_encode(chunk.buf, filter_buf, chunk.size);
        const size_t alt_csize = ZSTD_compress(scratch_alt, bound, filter_buf, chunk.size, 3);
        if (!ZSTD_isError(alt_csize) && alt_csize > 0 && alt_csize < best_csize) {
          std::swap(scratch_best, scratch_alt);
          best_csize = alt_csize;
          best_codec = MEMFILE_COMPRESS_SHUFFLE4_ZSTD;
        }
      }
    }

    if (best_csize == 0 || best_csize + 64 >= (chunk.size * 7) / 8) {
      continue;
    }
    char *packed = MEM_new_array_uninitialized<char>(best_csize, "MemFileChunkZstd");
    memcpy(packed, scratch_best, best_csize);
    MEM_delete(chunk.buf);
    chunk.buf = packed;
    chunk.compressed_size = best_csize;
    chunk.compress_codec = best_codec;
    const size_t saved = chunk.size - best_csize;
    memfile->size = (memfile->size >= saved) ? (memfile->size - saved) : 0;
    total_saved += saved;
    any_compressed = true;
  }

  MEM_SAFE_DELETE(scratch_best);
  MEM_SAFE_DELETE(scratch_alt);
  MEM_SAFE_DELETE(filter_buf);
  if (any_compressed) {
    memfile->has_compressed_chunks = true;
  }
  return total_saved;
}

void BLO_memfile_decompress(MemFile *memfile)
{
  if (memfile == nullptr || !memfile->has_compressed_chunks) {
    return;
  }
  char *tmp_buf = nullptr;
  size_t tmp_cap = 0;
  for (MemFileChunk &chunk : memfile->chunks) {
    if (chunk.compressed_size == 0 || chunk.buf == nullptr) {
      continue;
    }
    BLI_assert(!chunk.is_identical);
    char *raw = MEM_new_array_uninitialized<char>(chunk.size, "Chunk buffer");
    const bool ok = memfile_chunk_decompress_into(chunk, raw, tmp_buf, tmp_cap);
    BLI_assert(ok);
    UNUSED_VARS_NDEBUG(ok);
    MEM_delete(chunk.buf);
    chunk.buf = raw;
    memfile->size += (chunk.size - chunk.compressed_size);
    chunk.compressed_size = 0;
    chunk.compress_codec = MEMFILE_COMPRESS_NONE;
  }
  MEM_SAFE_DELETE(tmp_buf);
  memfile->has_compressed_chunks = false;
}

void BLO_memfile_stored_id_add(MemFile *memfile, const ID &id)
{
  if (memfile->stored_ids == nullptr) {
    memfile->stored_ids = MEM_new<MemFileStoredIDs>(__func__);
  }
  memfile->stored_ids->session_uids.add(id.session_uid);
}

size_t BLO_memfile_undo_size(const MemFile *memfile)
{
  return memfile->size +
         (memfile->stored_ids ? size_t(memfile->stored_ids->session_uids.size_in_bytes()) : 0) +
         (memfile->chunk_pool ? memfile->chunk_pool->memory_size() : 0);
}

MemFileSharedStorage::~MemFileSharedStorage()
{
  for (const ImplicitSharingInfoAndData &data : sharing_info_by_address_id.values()) {
    /* Removing the user makes sure shared data is freed when the undo step was its last owner. */
    data.sharing_info->remove_user_and_delete_if_last();
  }
}

void BLO_memfile_merge(MemFile *first, MemFile *second)
{
  /* We use this mapping to store the memory buffers from second memfile chunks which are not owned
   * by it (i.e. shared with some previous memory steps). */
  Map<const char *, MemFileChunk *> buffer_to_second_memchunk;

  /* First, detect all memchunks in second memfile that are not owned by it. */
  for (MemFileChunk &sc : second->chunks) {
    if (sc.is_identical) {
      buffer_to_second_memchunk.add(sc.buf, &sc);
    }
  }

  /* Now, check all chunks from first memfile (the one we are removing), and if a memchunk owned by
   * it is also used by the second memfile, transfer the ownership. */
  for (MemFileChunk &fc : first->chunks) {
    if (!fc.is_identical) {
      if (MemFileChunk *sc = buffer_to_second_memchunk.lookup_default(fc.buf, nullptr)) {
        BLI_assert(sc->is_identical);
        BLI_assert(fc.compressed_size == 0);
        sc->is_identical = false;
        fc.is_identical = true;
        second->size += sc->size;
      }
      /* Note that if the second memfile does not use that chunk, we assume that the first one
       * fully owns it without sharing it with any other memfile, and hence it should be freed with
       * it. */
    }
  }

  BLO_memfile_free(first);
}

void BLO_memfile_clear_future(MemFile *memfile)
{
  for (MemFileChunk &chunk : memfile->chunks) {
    chunk.is_identical_future = false;
  }
}

void BLO_memfile_write_init(WriteData *wd,
                            MemFileWriteData *mem_data,
                            MemFile *written_memfile,
                            MemFile *reference_memfile)
{
  wd->use_memfile = true;

  if (reference_memfile != nullptr && reference_memfile->has_compressed_chunks) {
    BLO_memfile_decompress(reference_memfile);
  }

  mem_data->written_memfile = written_memfile;
  mem_data->reference_memfile = reference_memfile;
  /* Angelo: a step stores about the IDs the previous one did: size its record once. */
  if (reference_memfile != nullptr && reference_memfile->stored_ids != nullptr) {
    if (written_memfile->stored_ids == nullptr) {
      written_memfile->stored_ids = MEM_new<MemFileStoredIDs>(__func__);
    }
    written_memfile->stored_ids->session_uids.reserve(
        reference_memfile->stored_ids->session_uids.size());
  }
  mem_data->reference_current_chunk = reference_memfile ? static_cast<MemFileChunk *>(
                                                              reference_memfile->chunks.first_) :
                                                          nullptr;

  /* If we have a reference memfile, we generate a mapping between the session_uid's of the
   * IDs stored in that previous undo step, and its first matching memchunk. This will allow
   * us to easily find the existing undo memory storage of IDs even when some re-ordering in
   * current Main data-base broke the order matching with the memchunks from previous step.
   */
  if (reference_memfile != nullptr) {
    if (mem_data->budget == nullptr && reference_memfile->stored_ids != nullptr) {
      mem_data->id_session_uid_mapping.reserve(reference_memfile->stored_ids->session_uids.size());
    }
    uint current_session_uid = MAIN_ID_SESSION_UID_UNSET;
    for (MemFileChunk &mem_chunk : reference_memfile->chunks) {
      if (!ELEM(mem_chunk.id_session_uid, MAIN_ID_SESSION_UID_UNSET, current_session_uid)) {
        current_session_uid = mem_chunk.id_session_uid;
        if (!BLO_memfile_budget_reserve(mem_data->id_session_uid_mapping, mem_data->budget,
                                        mem_data->id_session_uid_mapping.size() + 1))
        {
          wd->validation_data.critical_error = true;
          break;
        }
        mem_data->id_session_uid_mapping.add_new(current_session_uid, &mem_chunk);
      }
    }
  }
}

void BLO_memfile_write_finalize(WriteData * /*wd*/, MemFileWriteData *mem_data)
{
  mem_data->id_session_uid_mapping.clear();
}

void BLO_memfile_chunk_add(MemFileWriteData *mem_data, const char *buf, size_t size)
{
  MemFile *memfile = mem_data->written_memfile;
  MemFileChunk **compchunk_step = &mem_data->reference_current_chunk;
  MemFileChunk *compchunk = *compchunk_step;
  const bool identical = compchunk != nullptr && compchunk->size == size &&
                         memcmp(compchunk->buf, buf, size) == 0;

  if (mem_data->budget) {
    if (!identical && size > SIZE_MAX - memfile->size) {
      mem_data->budget->failed = true;
      return;
    }
    if (!mem_data->budget->charge(sizeof(MemFileChunk)) ||
        (!identical && !mem_data->budget->charge(size)))
    {
      return;
    }
  }

  MemFileChunk *curchunk;
  if (mem_data->budget != nullptr) {
    curchunk = MEM_new_uninitialized<MemFileChunk>("MemFileChunk");
  }
  else {
    if (memfile->chunk_pool == nullptr) {
      memfile->chunk_pool = MEM_new<MemFileChunkPool>(__func__);
    }
    curchunk = memfile->chunk_pool->alloc();
  }
  curchunk->size = size;
  curchunk->compressed_size = 0;
  curchunk->compress_codec = MEMFILE_COMPRESS_NONE;
  curchunk->buf = nullptr;
  curchunk->is_identical = false;
  /* This is unsafe in the sense that an app handler or other code that does not
   * perform an undo push may make changes after the last undo push that
   * will then not be undo. Though it's not entirely clear that is wrong behavior. */
  curchunk->is_identical_future = true;
  curchunk->id_session_uid = mem_data->current_id_session_uid;
  BLI_addtail(&memfile->chunks, curchunk);

  if (compchunk != nullptr) {
    if (identical) {
      curchunk->buf = compchunk->buf;
      curchunk->is_identical = true;
      compchunk->is_identical_future = true;
    }
    *compchunk_step = static_cast<MemFileChunk *>(compchunk->next);
  }

  /* not equal... */
  if (curchunk->buf == nullptr) {
    char *buf_new = MEM_new_array_uninitialized<char>(size, "Chunk buffer");
    memcpy(buf_new, buf, size);
    curchunk->buf = buf_new;
    memfile->size += size;
  }
}

Main *BLO_memfile_main_get(MemFile *memfile, Main *bmain, Scene **r_scene)
{
  Main *bmain_undo = nullptr;
  BlendFileReadParams read_params{};
  BlendFileData *bfd = BLO_read_from_memfile(
      bmain, BKE_main_blendfile_path(bmain), memfile, &read_params, nullptr);

  if (bfd) {
    bmain_undo = bfd->main;
    if (r_scene) {
      *r_scene = bfd->curscene;
    }

    MEM_delete(bfd);
  }

  return bmain_undo;
}

static int64_t undo_read(FileReader *reader, void *buffer, size_t size)
{
  UndoReader *undo = reinterpret_cast<UndoReader *>(reader);

  size_t &seek = undo->cached_seek;      /* The current position. */
  size_t &offset = undo->cached_offset;  /* Size of previous chunks. */
  MemFileChunk *&chunk = undo->cached_chunk;
  size_t chunkoffset, readsize, totread;

  undo->memchunk_identical = true;

  if (size == 0) {
    return 0;
  }

  if (seek != size_t(undo->reader.offset)) {
    chunk = undo->memfile->chunks.first();
    seek = 0;

    while (chunk) {
      if (seek + chunk->size > size_t(undo->reader.offset)) {
        break;
      }
      seek += chunk->size;
      chunk = static_cast<MemFileChunk *>(chunk->next);
    }
    offset = seek;
    seek = size_t(undo->reader.offset);
  }

  if (chunk) {
    totread = 0;

    do {
      /* First check if it's on the end if current chunk. */
      if (seek - offset == chunk->size) {
        offset += chunk->size;
        chunk = static_cast<MemFileChunk *>(chunk->next);
      }

      /* Debug, should never happen. */
      if (chunk == nullptr) {
        printf("illegal read, chunk zero\n");
        return 0;
      }

      chunkoffset = seek - offset;
      readsize = size - totread;

      /* Data can be spread over multiple chunks, so clamp size
       * to within this chunk, and then it will read further in
       * the next chunk. */
      if (chunkoffset + readsize > chunk->size) {
        readsize = chunk->size - chunkoffset;
      }

      const char *src_buf = chunk->buf;
      if (chunk->compressed_size != 0) {
        if (undo->decompressed_chunk != chunk) {
          if (chunk->size > undo->decompressed_cap) {
            MEM_SAFE_DELETE(undo->decompressed_buf);
            undo->decompressed_buf = MEM_new_array_uninitialized<char>(
                chunk->size, "UndoReaderZstdScratch");
            undo->decompressed_cap = chunk->size;
          }
          if (!memfile_chunk_decompress_into(
                  *chunk, undo->decompressed_buf, undo->decode_tmp_buf, undo->decode_tmp_cap))
          {
            printf("illegal zstd undo chunk read\n");
            return 0;
          }
          undo->decompressed_chunk = chunk;
        }
        src_buf = undo->decompressed_buf;
      }

      memcpy(POINTER_OFFSET(buffer, totread), src_buf + chunkoffset, readsize);
      totread += readsize;
      undo->reader.offset += off64_t(readsize);
      seek += readsize;

      /* `is_identical` of current chunk represents whether it changed compared to previous undo
       * step. this is fine in redo case, but not in undo case, where we need an extra flag
       * defined when saving the next (future) step after the one we want to restore, as we are
       * supposed to 'come from' that future undo step, and not the one before current one. */
      undo->memchunk_identical &= undo->undo_direction == STEP_REDO ? chunk->is_identical :
                                                                      chunk->is_identical_future;
    } while (totread < size);

    return int64_t(totread);
  }

  return 0;
}

static void undo_close(FileReader *reader)
{
  UndoReader *undo = reinterpret_cast<UndoReader *>(reader);
  MEM_SAFE_DELETE(undo->decompressed_buf);
  MEM_SAFE_DELETE(undo->decode_tmp_buf);
  MEM_delete(undo);
}

FileReader *BLO_memfile_new_filereader(MemFile *memfile, int undo_direction)
{
  UndoReader *undo = MEM_new_zeroed<UndoReader>(__func__);

  undo->memfile = memfile;
  undo->undo_direction = undo_direction;
  undo->cached_seek = SIZE_MAX;
  undo->cached_offset = 0;
  undo->cached_chunk = nullptr;

  undo->reader.read = undo_read;
  undo->reader.seek = nullptr;
  undo->reader.close = undo_close;

  return reinterpret_cast<FileReader *>(undo);
}

}  // namespace blender
