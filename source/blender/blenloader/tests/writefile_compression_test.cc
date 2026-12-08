/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* First: on Windows, BLI_filereader.hh includes windows.h, whose ERROR macro glog refuses after it. */
#include "testing/testing.h"

#include <cstring>
#include <limits>
#include <vector>
#include <zstd.h>

#include "BLI_filereader.hh"
#include "MEM_guardedalloc.h"

#include "../intern/writefile_compression.hh"

namespace blender::tests {

class TestWriteWrap : public WriteWrap {
 public:
  std::string bytes, path;
  int opens = 0, closes = 0, writes = 0;
  bool fail_open = false, fail_write = false, fail_close = false;

  bool open(const char *filepath) override
  {
    opens++;
    path = filepath;
    bytes.clear();
    return !fail_open;
  }
  bool write(const void *data, size_t size) override
  {
    writes++;
    if (fail_write) {
      return false;
    }
    if (size) {
      bytes.append(static_cast<const char *>(data), size);
    }
    return true;
  }
  bool close() override
  {
    closes++;
    return !fail_close;
  }
};

TEST(StageCompression, SizeBoundariesPreserveEveryByte)
{
  for (const int size : {0, 1, 7, 8, 9, 31}) {
    TestWriteWrap raw, compressed;
    MinimumSizeWriteWrap writer(raw, compressed, 8);
    ASSERT_TRUE(writer.open("temporary.blend@"));
    std::string expected;
    for (int i = 0; i < size; i++) {
      const char byte = char(i);
      expected += byte;
      ASSERT_TRUE(writer.write(&byte, 1));
    }
    ASSERT_TRUE(writer.close());
    EXPECT_EQ(size > 8 ? compressed.bytes : raw.bytes, expected);
    EXPECT_EQ(compressed.opens, int(size > 8));
    EXPECT_EQ(raw.closes, 1);
    EXPECT_EQ(compressed.closes, int(size > 8));
  }
}

TEST(StageCompression, LargeFirstWriteDoesNotNeedPrefixAllocation)
{
  TestWriteWrap raw, compressed;
  MinimumSizeWriteWrap writer(raw, compressed, 8);
  ASSERT_TRUE(writer.open("temporary.blend@"));
  const std::string input(1024 * 1024 + 13, 'a');
  ASSERT_TRUE(writer.write(input.data(), input.size()));
  ASSERT_TRUE(writer.close());
  EXPECT_EQ(compressed.bytes, input);
  EXPECT_EQ(raw.writes, 0);
}

TEST(StageCompression, BufferedPrefixIsReplayedInBoundedChunks)
{
  TestWriteWrap raw, compressed;
  const std::string input(2 * 1024 * 1024 + 5, 'p');
  MinimumSizeWriteWrap writer(raw, compressed, input.size());
  ASSERT_TRUE(writer.open("temporary.blend@"));
  ASSERT_TRUE(writer.write(input.data(), input.size()));
  ASSERT_TRUE(writer.write("end", 3));
  ASSERT_TRUE(writer.close());
  EXPECT_EQ(compressed.bytes, input + "end");
  EXPECT_EQ(compressed.writes, 4);
}

TEST(StageCompression, RawWriteFailureRetriesSameFileCompressed)
{
  TestWriteWrap raw, compressed;
  raw.fail_write = true;
  MinimumSizeWriteWrap writer(raw, compressed, 8);
  ASSERT_TRUE(writer.open("temporary.blend@"));
  ASSERT_TRUE(writer.write("12345678", 8));
  ASSERT_TRUE(writer.close());
  EXPECT_EQ(compressed.bytes, "12345678");
  EXPECT_EQ(compressed.path, raw.path);
  EXPECT_EQ(raw.closes, 1);
  EXPECT_EQ(compressed.closes, 1);
}

TEST(StageCompression, ErrorsPropagateAndOpenedStreamsAlwaysClose)
{
  for (int scenario = 0; scenario < 5; scenario++) {
    TestWriteWrap raw, compressed;
    MinimumSizeWriteWrap writer(raw, compressed, 8);
    ASSERT_TRUE(writer.open("temporary.blend@"));
    raw.fail_write = scenario != 4;
    raw.fail_close = scenario == 0 || scenario == 4;
    compressed.fail_open = scenario == 1;
    compressed.fail_write = scenario == 2;
    compressed.fail_close = scenario == 3;
    ASSERT_TRUE(writer.write("prefix", 6));
    EXPECT_FALSE(writer.close());
    EXPECT_EQ(raw.closes, 1);
    EXPECT_EQ(compressed.closes, int(scenario == 2 || scenario == 3));
  }
}

TEST(StageCompression, FailedTransitionRejectsLaterWrites)
{
  TestWriteWrap raw, compressed;
  MinimumSizeWriteWrap writer(raw, compressed, 8);
  ASSERT_TRUE(writer.open("temporary.blend@"));
  ASSERT_TRUE(writer.write("prefix", 6));
  compressed.fail_open = true;
  EXPECT_FALSE(writer.write("suffix", 6));
  EXPECT_FALSE(writer.write("x", 1));
  EXPECT_FALSE(writer.close());
  EXPECT_EQ(raw.closes, 1);
  EXPECT_EQ(compressed.closes, 0);
}

TEST(StageCompression, FailedInitialOpenDoesNotOpenCompressor)
{
  TestWriteWrap raw, compressed;
  raw.fail_open = true;
  MinimumSizeWriteWrap writer(raw, compressed, 8);
  EXPECT_FALSE(writer.open("temporary.blend@"));
  EXPECT_EQ(compressed.opens, 0);
}

namespace {

struct CountingMemoryReader {
  FileReader reader = {};
  const std::string *data = nullptr;
  int read_calls = 0;
  size_t bytes_read = 0;
};

int64_t counting_mem_read(FileReader *r, void *buf, size_t size)
{
  auto *mr = reinterpret_cast<CountingMemoryReader *>(r);
  mr->read_calls++;
  if (mr->reader.offset < 0 || size_t(mr->reader.offset) >= mr->data->size()) {
    return 0;
  }
  const size_t avail = mr->data->size() - size_t(mr->reader.offset);
  const size_t to_read = std::min(size, avail);
  memcpy(buf, mr->data->data() + mr->reader.offset, to_read);
  mr->reader.offset += off64_t(to_read);
  mr->bytes_read += to_read;
  return int64_t(to_read);
}

off64_t counting_mem_seek(FileReader *r, off64_t offset, int whence)
{
  auto *mr = reinterpret_cast<CountingMemoryReader *>(r);
  off64_t next = 0;
  if (whence == SEEK_SET) {
    next = offset;
  }
  else if (whence == SEEK_END) {
    next = off64_t(mr->data->size()) + offset;
  }
  else {
    next = mr->reader.offset + offset;
  }
  if (next < 0 || next > off64_t(mr->data->size())) {
    return -1;
  }
  mr->reader.offset = next;
  return next;
}

void counting_mem_close(FileReader *r)
{
  MEM_delete(reinterpret_cast<CountingMemoryReader *>(r));
}

std::string build_seekable_zstd_stream(const int num_frames,
                                       const size_t frame_bytes,
                                       std::string &r_uncompressed)
{
  r_uncompressed.clear();
  r_uncompressed.reserve(size_t(num_frames) * frame_bytes);
  std::string compressed;
  std::vector<std::pair<uint32_t, uint32_t>> table;
  table.reserve(size_t(num_frames));

  ZSTD_CCtx *cctx = ZSTD_createCCtx();
  std::string frame_in(frame_bytes, '\0');
  std::string frame_out(ZSTD_compressBound(frame_bytes), '\0');

  for (int f = 0; f < num_frames; f++) {
    for (size_t i = 0; i < frame_bytes; i++) {
      frame_in[i] = char((f * 31 + int(i) * 7) & 0xFF);
    }
    r_uncompressed.append(frame_in);
    const size_t csize = ZSTD_compressCCtx(
        cctx, frame_out.data(), frame_out.size(), frame_in.data(), frame_in.size(), 1);
    EXPECT_FALSE(ZSTD_isError(csize));
    compressed.append(frame_out.data(), csize);
    table.emplace_back(uint32_t(csize), uint32_t(frame_bytes));
  }
  ZSTD_freeCCtx(cctx);

  auto push_u32 = [&](uint32_t v) {
    const size_t old = compressed.size();
    compressed.resize(old + 4);
    memcpy(compressed.data() + old, &v, 4);
  };
  push_u32(0x184D2A5E);
  push_u32(uint32_t(num_frames) * 8 + 9);
  for (const auto &[csize, usize] : table) {
    push_u32(csize);
    push_u32(usize);
  }
  push_u32(uint32_t(num_frames));
  compressed.push_back(char(0));
  push_u32(0x8F92EAB1);
  return compressed;
}

}  // namespace

TEST(ZstdSeekableReader, MultiPassHitsLruCacheWithoutRedundantReads)
{
  std::string expected;
  const std::string zstd_bytes = build_seekable_zstd_stream(24, 32 * 1024, expected);

  auto *mem_reader = MEM_new<CountingMemoryReader>(__func__);
  mem_reader->data = &zstd_bytes;
  mem_reader->reader.read = counting_mem_read;
  mem_reader->reader.seek = counting_mem_seek;
  mem_reader->reader.close = counting_mem_close;

  FileReader *reader = BLI_filereader_new_zstd(reinterpret_cast<FileReader *>(mem_reader));
  ASSERT_NE(reader, nullptr);
  ASSERT_NE(reader->seek, nullptr);

  /* Pass 1: read entire stream across frame boundaries (simulates DNA scan). */
  std::string pass1(expected.size(), '\0');
  ASSERT_EQ(reader->read(reader, pass1.data(), pass1.size()), int64_t(expected.size()));
  EXPECT_EQ(pass1, expected);

  const int reads_after_pass1 = mem_reader->read_calls;
  const size_t bytes_after_pass1 = mem_reader->bytes_read;

  /* Pass 2: rewind and read again in unaligned chunks — must be 100% cache hits (0 base reads). */
  ASSERT_EQ(reader->seek(reader, 0, SEEK_SET), 0);
  std::string pass2;
  char chunk[4099];
  while (pass2.size() < expected.size()) {
    const int64_t got = reader->read(
        reader, chunk, std::min(sizeof(chunk), expected.size() - pass2.size()));
    ASSERT_GT(got, 0);
    pass2.append(chunk, size_t(got));
  }
  EXPECT_EQ(pass2, expected);
  EXPECT_EQ(mem_reader->read_calls, reads_after_pass1);
  EXPECT_EQ(mem_reader->bytes_read, bytes_after_pass1);

  /* Random cross-frame seeks must also stay exact and cache-resident. */
  const size_t probe_ofs = 15 * 32 * 1024 - 123;
  char probe[512];
  ASSERT_EQ(reader->seek(reader, off64_t(probe_ofs), SEEK_SET), off64_t(probe_ofs));
  ASSERT_EQ(reader->read(reader, probe, sizeof(probe)), int64_t(sizeof(probe)));
  EXPECT_EQ(memcmp(probe, expected.data() + probe_ofs, sizeof(probe)), 0);
  EXPECT_EQ(mem_reader->read_calls, reads_after_pass1);

  reader->close(reader);
}

TEST(ZstdSeekableReader, BoundedEvictionAndRecyclingAcrossManyFrames)
{
  /* 300 frames exceeds the 256-entry LRU bound, exercising eviction and buffer recycling. */
  std::string expected;
  const std::string zstd_bytes = build_seekable_zstd_stream(300, 4096, expected);

  auto *mem_reader = MEM_new<CountingMemoryReader>(__func__);
  mem_reader->data = &zstd_bytes;
  mem_reader->reader.read = counting_mem_read;
  mem_reader->reader.seek = counting_mem_seek;
  mem_reader->reader.close = counting_mem_close;

  FileReader *reader = BLI_filereader_new_zstd(reinterpret_cast<FileReader *>(mem_reader));
  ASSERT_NE(reader, nullptr);
  ASSERT_NE(reader->seek, nullptr);

  std::string pass1(expected.size(), '\0');
  ASSERT_EQ(reader->read(reader, pass1.data(), pass1.size()), int64_t(expected.size()));
  EXPECT_EQ(pass1, expected);

  /* Re-read evicted early frames AND hot tail frames to prove exactness after eviction. */
  ASSERT_EQ(reader->seek(reader, 0, SEEK_SET), 0);
  std::string pass2(expected.size(), '\0');
  ASSERT_EQ(reader->read(reader, pass2.data(), pass2.size()), int64_t(expected.size()));
  EXPECT_EQ(pass2, expected);

  reader->close(reader);
}

TEST(ZstdSeekableReader, BoundedGlobalMemoryAcross20ConcurrentReaders)
{
  /* 20 concurrent seekable readers each reading 4 MiB (16 frames x 256 KiB = 80 MiB total across
   * all readers) must stay within the global cache soft budget (~64 MiB + small overhead), NOT
   * 20 x 128 MiB = 2.5 GiB. */
  std::string expected;
  const std::string zstd_bytes = build_seekable_zstd_stream(16, 256 * 1024, expected);

  const size_t mem_before = MEM_get_memory_in_use();
  std::vector<FileReader *> readers;
  readers.reserve(20);

  for (int r = 0; r < 20; r++) {
    auto *mem_reader = MEM_new<CountingMemoryReader>(__func__);
    mem_reader->data = &zstd_bytes;
    mem_reader->reader.read = counting_mem_read;
    mem_reader->reader.seek = counting_mem_seek;
    mem_reader->reader.close = counting_mem_close;
    FileReader *reader = BLI_filereader_new_zstd(reinterpret_cast<FileReader *>(mem_reader));
    ASSERT_NE(reader, nullptr);
    std::string out(expected.size(), '\0');
    ASSERT_EQ(reader->read(reader, out.data(), out.size()), int64_t(expected.size()));
    ASSERT_EQ(out, expected);
    readers.push_back(reader);
  }

  const size_t mem_after = MEM_get_memory_in_use();
  const size_t retained_delta = (mem_after > mem_before) ? (mem_after - mem_before) : 0;
  /* Global cap is 64 MiB + modest per-reader DCtx/metadata overhead (< 76 MiB total). */
  EXPECT_LT(retained_delta, size_t(76) * 1024 * 1024);

  for (FileReader *reader : readers) {
    reader->close(reader);
  }
}

TEST(ZstdSeekableReader, MalformedSeekTableOverflowSeekAndStreamingEofSafety)
{
  /* 1. Seek overflow checks on a valid seekable stream. */
  std::string expected;
  const std::string zstd_bytes = build_seekable_zstd_stream(4, 4096, expected);
  {
    auto *mem_reader = MEM_new<CountingMemoryReader>(__func__);
    mem_reader->data = &zstd_bytes;
    mem_reader->reader.read = counting_mem_read;
    mem_reader->reader.seek = counting_mem_seek;
    mem_reader->reader.close = counting_mem_close;
    FileReader *reader = BLI_filereader_new_zstd(reinterpret_cast<FileReader *>(mem_reader));
    ASSERT_NE(reader, nullptr);
    ASSERT_EQ(reader->seek(reader, 100, SEEK_SET), 100);
    EXPECT_EQ(reader->seek(reader, std::numeric_limits<off64_t>::max(), SEEK_CUR), -1);
    EXPECT_EQ(reader->seek(reader, std::numeric_limits<off64_t>::max(), SEEK_END), -1);
    EXPECT_EQ(reader->seek(reader, -1000000, SEEK_END), -1);
    EXPECT_EQ(reader->seek(reader, 0, 999), -1);
    /* Offset must remain unchanged after rejected seeks. */
    EXPECT_EQ(reader->offset, 100);
    reader->close(reader);
  }

  /* 2. Malformed seek table (frames_num = 0x7FFFFFFF) must fail safely without OOM/crash. */
  {
    std::string bad_stream = zstd_bytes;
    const uint32_t huge_frames = 0x7FFFFFFFu;
    /* Seek table footer layout: [num_frames:4][desc:1][magic:4] at tail. */
    memcpy(bad_stream.data() + bad_stream.size() - 9, &huge_frames, 4);
    auto *mem_reader = MEM_new<CountingMemoryReader>(__func__);
    mem_reader->data = &bad_stream;
    mem_reader->reader.read = counting_mem_read;
    mem_reader->reader.seek = counting_mem_seek;
    mem_reader->reader.close = counting_mem_close;
    FileReader *reader = BLI_filereader_new_zstd(reinterpret_cast<FileReader *>(mem_reader));
    /* Must either reject cleanly (nullptr) or fall back safely to streaming without crashing. */
    if (reader != nullptr) {
      EXPECT_EQ(reader->seek, nullptr);
      reader->close(reader);
    }
  }

  /* 3. Non-seekable streaming fallback must NOT replay stale bytes after EOF. */
  {
    const std::string plain = "Streaming Zstd payload for EOF non-replay verification 0123456789!";
    std::string raw_zstd(ZSTD_compressBound(plain.size()), '\0');
    const size_t csize = ZSTD_compress(raw_zstd.data(), raw_zstd.size(), plain.data(), plain.size(), 1);
    ASSERT_FALSE(ZSTD_isError(csize));
    raw_zstd.resize(csize);

    auto *mem_reader = MEM_new<CountingMemoryReader>(__func__);
    mem_reader->data = &raw_zstd;
    mem_reader->reader.read = counting_mem_read;
    mem_reader->reader.seek = nullptr; /* Force streaming path. */
    mem_reader->reader.close = counting_mem_close;
    FileReader *reader = BLI_filereader_new_zstd(reinterpret_cast<FileReader *>(mem_reader));
    ASSERT_NE(reader, nullptr);
    ASSERT_EQ(reader->seek, nullptr);

    std::string decoded(plain.size(), '\0');
    ASSERT_EQ(reader->read(reader, decoded.data(), decoded.size()), int64_t(plain.size()));
    EXPECT_EQ(decoded, plain);

    /* Subsequent reads after EOF must strictly return 0, never replaying old in_buf bytes. */
    char extra[32];
    EXPECT_EQ(reader->read(reader, extra, sizeof(extra)), 0);
    EXPECT_EQ(reader->read(reader, extra, sizeof(extra)), 0);
    reader->close(reader);
  }
}

}  // namespace blender::tests
