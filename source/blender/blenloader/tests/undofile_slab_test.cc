/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* First: on Windows, BLI_filereader.hh includes windows.h, whose ERROR macro glog refuses after it. */
#include "testing/testing.h"

#include <cmath>
#include <cstring>
#include <limits>
#include <string>
#include <vector>

#include "BLI_filereader.hh"
#include "BLI_listbase.hh"

#include "BLO_undofile.hh"
#include "BKE_undo_system.hh"

#include "../intern/writefile.hh"

namespace blender::tests {

namespace {

std::string read_all_memfile(MemFile *memfile, const int direction, std::vector<bool> *identicals)
{
  FileReader *reader = BLO_memfile_new_filereader(memfile, direction);
  EXPECT_NE(reader, nullptr);
  std::string out;
  char buf[37];
  size_t total = 0;
  for (const MemFileChunk &chunk : memfile->chunks) {
    total += chunk.size;
  }
  while (out.size() < total) {
    const size_t to_read = std::min(sizeof(buf), total - out.size());
    const int64_t got = reader->read(reader, buf, to_read);
    EXPECT_EQ(got, int64_t(to_read));
    if (got <= 0 || size_t(got) != to_read) {
      break;
    }
    out.append(buf, size_t(got));
    if (identicals != nullptr) {
      identicals->push_back(reinterpret_cast<UndoReader *>(reader)->memchunk_identical);
    }
  }
  reader->close(reader);
  return out;
}

}  // namespace

TEST(UndofileSlabTest, multi_slab_dedup_merge_and_reentrant_readers)
{
  constexpr size_t kNumChunks = 1300; /* Spans 3 slabs (512 chunks/slab). */

  MemFile first{};
  MemFile second{};
  WriteData wd{};

  std::string expected_first;
  std::string expected_second;

  /* Write first memfile (no reference, slab-pooled). */
  MemFileWriteData write1{};
  BLO_memfile_write_init(&wd, &write1, &first, nullptr);
  for (size_t i = 0; i < kNumChunks; i++) {
    write1.current_id_session_uid = uint(i / 4 + 1);
    const std::string payload = "chunk_" + std::to_string(i) + "_v1";
    expected_first += payload;
    BLO_memfile_chunk_add(&write1, payload.data(), payload.size());
  }
  BLO_memfile_write_finalize(&wd, &write1);

  EXPECT_NE(first.chunk_pool, nullptr);
  EXPECT_EQ(BLI_listbase_count(&first.chunks), int(kNumChunks));
  EXPECT_EQ(first.size, expected_first.size());
  /* Undo memory accounting must include slab pool storage on top of payload bytes. */
  EXPECT_GT(BLO_memfile_undo_size(&first), first.size);

  /* Write second memfile with reference = first; mutate every 17th chunk. */
  BLO_memfile_clear_future(&first);
  MemFileWriteData write2{};
  BLO_memfile_write_init(&wd, &write2, &second, &first);
  size_t expected_second_owned_size = 0;
  for (size_t i = 0; i < kNumChunks; i++) {
    write2.current_id_session_uid = uint(i / 4 + 1);
    const std::string payload = (i % 17 == 0) ? ("chunk_" + std::to_string(i) + "_v2_mutated") :
                                                ("chunk_" + std::to_string(i) + "_v1");
    expected_second += payload;
    if (i % 17 == 0) {
      expected_second_owned_size += payload.size();
    }
    BLO_memfile_chunk_add(&write2, payload.data(), payload.size());
  }
  BLO_memfile_write_finalize(&wd, &write2);

  EXPECT_NE(second.chunk_pool, nullptr);
  EXPECT_EQ(second.size, expected_second_owned_size);

  /* Interleave reads on TWO open UndoReaders concurrently (verifies per-reader cursor cache). */
  FileReader *r1 = BLO_memfile_new_filereader(&first, STEP_UNDO);
  FileReader *r2 = BLO_memfile_new_filereader(&second, STEP_REDO);
  std::string got1;
  std::string got2;
  char tmp[53];
  while (got1.size() < expected_first.size() || got2.size() < expected_second.size()) {
    if (got1.size() < expected_first.size()) {
      const size_t n = std::min(sizeof(tmp), expected_first.size() - got1.size());
      ASSERT_EQ(size_t(r1->read(r1, tmp, n)), n);
      got1.append(tmp, n);
    }
    if (got2.size() < expected_second.size()) {
      const size_t n = std::min(sizeof(tmp), expected_second.size() - got2.size());
      ASSERT_EQ(size_t(r2->read(r2, tmp, n)), n);
      got2.append(tmp, n);
    }
  }
  r1->close(r1);
  r2->close(r2);

  EXPECT_EQ(got1, expected_first);
  EXPECT_EQ(got2, expected_second);

  /* Merge first into second (transfers buffer ownership for shared chunks, frees first cleanly). */
  BLO_memfile_merge(&first, &second);
  EXPECT_EQ(first.chunk_pool, nullptr);
  EXPECT_TRUE(BLI_listbase_is_empty(&first.chunks));
  /* Ownership transfer must also account for transferred chunk payload bytes in second.size. */
  EXPECT_EQ(second.size, expected_second.size());
  EXPECT_GT(BLO_memfile_undo_size(&second), second.size);

  /* Second must still read back identically after first was freed. */
  EXPECT_EQ(read_all_memfile(&second, STEP_REDO, nullptr), expected_second);

  BLO_memfile_free(&second);
  EXPECT_EQ(second.chunk_pool, nullptr);
  EXPECT_EQ(second.size, 0u);
}

TEST(UndofileSlabTest, budgeted_and_slab_chunk_paths_are_equivalent)
{
  MemFile slab_ref{}, slab_cur{};
  MemFile budget_ref{}, budget_cur{};
  WriteData wd{};

  MemFileWriteBudget budget{1024 * 1024};
  MemFileWriteData w_slab_ref{}, w_budget_ref{};
  w_budget_ref.budget = &budget;

  BLO_memfile_write_init(&wd, &w_slab_ref, &slab_ref, nullptr);
  BLO_memfile_write_init(&wd, &w_budget_ref, &budget_ref, nullptr);
  for (size_t i = 0; i < 64; i++) {
    const std::string s = "payload_" + std::to_string(i);
    BLO_memfile_chunk_add(&w_slab_ref, s.data(), s.size());
    BLO_memfile_chunk_add(&w_budget_ref, s.data(), s.size());
  }
  BLO_memfile_write_finalize(&wd, &w_slab_ref);
  BLO_memfile_write_finalize(&wd, &w_budget_ref);

  EXPECT_NE(slab_ref.chunk_pool, nullptr);
  EXPECT_EQ(budget_ref.chunk_pool, nullptr);
  EXPECT_FALSE(budget.failed);

  MemFileWriteData w_slab_cur{}, w_budget_cur{};
  w_budget_cur.budget = &budget;
  BLO_memfile_write_init(&wd, &w_slab_cur, &slab_cur, &slab_ref);
  BLO_memfile_write_init(&wd, &w_budget_cur, &budget_cur, &budget_ref);
  for (size_t i = 0; i < 64; i++) {
    const std::string s = (i % 5 == 0) ? ("changed_" + std::to_string(i)) :
                                         ("payload_" + std::to_string(i));
    BLO_memfile_chunk_add(&w_slab_cur, s.data(), s.size());
    BLO_memfile_chunk_add(&w_budget_cur, s.data(), s.size());
  }
  BLO_memfile_write_finalize(&wd, &w_slab_cur);
  BLO_memfile_write_finalize(&wd, &w_budget_cur);

  EXPECT_EQ(slab_cur.size, budget_cur.size);
  std::vector<bool> slab_ident, budget_ident;
  EXPECT_EQ(read_all_memfile(&slab_cur, STEP_REDO, &slab_ident),
            read_all_memfile(&budget_cur, STEP_REDO, &budget_ident));
  EXPECT_EQ(slab_ident, budget_ident);

  BLO_memfile_free(&slab_cur);
  BLO_memfile_free(&slab_ref);
  BLO_memfile_free(&budget_cur);
  BLO_memfile_free(&budget_ref);
}

TEST(UndofileSlabTest, cold_float32_delta_shuffle_compression_roundtrip)
{
  /* Construct realistic mesh/shape-key float3 data (smooth wave + edge-case IEEE-754 patterns:
   * -0.0f, +inf, -inf, quiet NaN) plus a non-multiple-of-12 float4 attribute chunk. */
  constexpr size_t kVerts = 8192;
  std::vector<float> shape_co(kVerts * 3);
  for (size_t i = 0; i < kVerts; i++) {
    const float u = float(i % 128) * 0.03f;
    const float v = float(i / 128) * 0.03f;
    shape_co[i * 3 + 0] = u;
    shape_co[i * 3 + 1] = v;
    shape_co[i * 3 + 2] = 0.05f * std::cos(u * 6.0f) * std::cos(v * 6.0f);
  }
  /* Inject bit-exact IEEE-754 edge cases that float subtraction would corrupt. */
  shape_co[0] = -0.0f;
  shape_co[1] = std::numeric_limits<float>::infinity();
  shape_co[2] = -std::numeric_limits<float>::infinity();
  shape_co[3] = std::numeric_limits<float>::quiet_NaN();

  constexpr size_t kFloat4Count = 4097; /* (4097 * 16) % 12 != 0, % 4 == 0 -> shuffle4 path. */
  std::vector<float> attr_f4(kFloat4Count * 4);
  for (size_t i = 0; i < kFloat4Count; i++) {
    attr_f4[i * 4 + 0] = 0.5f + 0.001f * float(i % 64);
    attr_f4[i * 4 + 1] = 0.25f;
    attr_f4[i * 4 + 2] = 0.75f;
    attr_f4[i * 4 + 3] = 1.0f;
  }

  std::string expected;
  expected.append(reinterpret_cast<const char *>(shape_co.data()),
                  shape_co.size() * sizeof(float));
  expected.append(reinterpret_cast<const char *>(attr_f4.data()), attr_f4.size() * sizeof(float));

  MemFile mf{};
  WriteData wd{};
  MemFileWriteData mw{};
  BLO_memfile_write_init(&wd, &mw, &mf, nullptr);
  BLO_memfile_chunk_add(
      &mw, reinterpret_cast<const char *>(shape_co.data()), shape_co.size() * sizeof(float));
  BLO_memfile_chunk_add(
      &mw, reinterpret_cast<const char *>(attr_f4.data()), attr_f4.size() * sizeof(float));
  BLO_memfile_write_finalize(&wd, &mw);

  /* Mark chunks as not shared with any future step (cold step eligibility). */
  BLO_memfile_clear_future(&mf);
  const size_t raw_size = mf.size;
  const size_t saved = BLO_memfile_compress_cold(&mf);

  EXPECT_TRUE(mf.has_compressed_chunks);
  EXPECT_GT(saved, raw_size / 2); /* Expect > 2x compression across float3 + float4 payloads. */
  EXPECT_EQ(mf.size + saved, raw_size);

  const MemFileChunk *first_chunk = static_cast<const MemFileChunk *>(mf.chunks.first);
  ASSERT_NE(first_chunk, nullptr);
  EXPECT_EQ(first_chunk->compress_codec, MEMFILE_COMPRESS_DELTA3_SHUFFLE4_ZSTD);

  /* Streaming read via UndoReader (37-byte chunks crossing chunk boundaries) must be bit-exact. */
  EXPECT_EQ(read_all_memfile(&mf, STEP_UNDO, nullptr), expected);

  /* In-place decompression must restore exact bytes, sizes, and reset codec flags. */
  BLO_memfile_decompress(&mf);
  EXPECT_FALSE(mf.has_compressed_chunks);
  EXPECT_EQ(mf.size, raw_size);
  EXPECT_EQ(first_chunk->compress_codec, MEMFILE_COMPRESS_NONE);
  EXPECT_EQ(read_all_memfile(&mf, STEP_REDO, nullptr), expected);

  BLO_memfile_free(&mf);
}

TEST(undofile_slab, AsyncColdCompressionMatchesSyncBitForBit)
{
  constexpr size_t kVerts = 4096;
  std::vector<float> shape_co(kVerts * 3);
  for (size_t i = 0; i < kVerts; i++) {
    shape_co[i * 3 + 0] = float(i) * 0.01f;
    shape_co[i * 3 + 1] = std::sin(float(i) * 0.05f);
    shape_co[i * 3 + 2] = std::cos(float(i) * 0.05f);
  }
  std::string expected(reinterpret_cast<const char *>(shape_co.data()),
                       shape_co.size() * sizeof(float));

  MemFile mf{};
  WriteData wd{};
  MemFileWriteData mw{};
  BLO_memfile_write_init(&wd, &mw, &mf, nullptr);
  BLO_memfile_chunk_add(
      &mw, reinterpret_cast<const char *>(shape_co.data()), shape_co.size() * sizeof(float));
  BLO_memfile_write_finalize(&wd, &mw);
  BLO_memfile_clear_future(&mf);

  const size_t raw_size = mf.size;
  BLO_memfile_compress_cold_async(&mf);
  const size_t saved = BLO_memfile_wait_compression(&mf);
  EXPECT_EQ(mf.async_compress, nullptr);
  EXPECT_TRUE(mf.has_compressed_chunks);
  EXPECT_GT(saved, raw_size / 2);
  EXPECT_EQ(mf.size + saved, raw_size);
  EXPECT_EQ(read_all_memfile(&mf, STEP_UNDO, nullptr), expected);

  BLO_memfile_free(&mf);
}

}  // namespace blender::tests
