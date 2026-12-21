/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edundo
 *
 * Whether two MemFile snapshots hold the same document, apart from what records when each was
 * written or UI/no-undo state that MemFile Undo never restores. A settings commit's Before is
 * hidden in history only when it holds what the active MemFile step would restore
 * (angelo_undo.cc): then landing on that step is landing on Before. Two snapshots of one unchanged
 * document still differ in bytes that are bookkeeping or not restored by Undo:
 * - every ID's `recalc`, `recalc_up_to_undo_push` and `recalc_after_undo_push` (DNA_ID.h: what
 *   changed since the previous push, saved to undo memory by design), embedded IDs and bare ID
 *   link placeholders included;
 * - the `old` pointer of the file-level REND and GLOB blocks (a temporary written per snapshot);
 * - `FileGlobal::curscreen` inside the GLOB block (Undo keeps the live screen under `LOAD_UNDO`,
 *   so switching workspaces without an Undo push does not alter restored state, while `curscene`,
 *   `cur_view_layer`, `filepath`, colorspace and flags stay compared);
 * - local IDs whose type has `IDTYPE_FLAGS_NO_MEMFILE_UNDO` (WM, Screen, WorkSpace, Brush), which
 *   `read_libblock_undo_restore` always skips and keeps from the live Main (switching workspaces,
 *   orbiting a viewport, splitting an area or editing UI state pushes no Undo step and is never
 *   restored by Undo);
 * - heap-address changes after an Undo/Redo decode: re-reading an ID allocates its owned DATA
 *   blocks (and unserialized runtime pointers such as `Scene::runtime` or
 *   `IDPropertyData::children_map`) at fresh heap addresses without altering the restored document.
 *   When the fast byte pass sees a difference, a second pass compares the block streams up to a
 *   strict 1-to-1 bijection of serialized `BHead::old` addresses (global for IDs, per-ID for DATA
 *   blocks, plus `FileGlobal::cur_view_layer` in `curscene`), checking every non-pointer byte
 *   bit-for-bit and treating only pointers absent from all serialized blocks, skipped no-undo IDs,
 *   and `shared_storage` (which the file reader clears to null) as equivalent to null.
 * Every other byte (including persistent Outliner custom sort ranks and all shared geometry
 * storage) must match, so any change Main took without an Undo push (Save As rebasing relative
 * paths, a new file path, or any collection/geometry/attribute edit) keeps Before visible. A chunk
 * whose blocks cannot be read is treated as different.
 */

#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <memory>
#include <mutex>

#include "BKE_blender.hh"
#include "BKE_idtype.hh"

#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

#include "BLO_undofile.hh"

#include "DNA_ID.h"
#include "DNA_fileglobal_types.h"
#include "DNA_genfile.h"
#include "DNA_scene_types.h"
#include "DNA_sdna_pointers.hh"
#include "DNA_sdna_types.h"

#include "../../blenloader_core/BLO_core_bhead.hh"

namespace blender::ed::undo::angelo_compare {

struct Ignored {
  size_t begin, end;
};

struct CarryState {
  size_t payload_left = 0;
  size_t ignore_begin = 0;
  size_t ignore_end = 0;

  bool operator==(const CarryState &other) const = default;
};

struct HeaderInfo {
  int code = 0;
  int sdn_anr = 0;
  int64_t len = 0;
  int64_t nr = 0;
  uint64_t old = 0;
  size_t header_size = 0;
  size_t old_offset = 0;
  size_t old_size = 0;
};

static bool is_id_struct(const SDNA &sdna, const int nr)
{
  if (nr < 0 || nr >= int(sdna.structs.size())) {
    return false;
  }
  const SDNA_Struct *info = sdna.structs[nr];
  if (sdna.types[info->type_index] == "ID") {
    return true;
  }
  return info->members_num > 0 && sdna.types[info->members[0].type_index] == "ID";
}

static bool is_no_memfile_undo_code(const int code)
{
  /* Only IDs whose IDTypeInfo sets IDTYPE_FLAGS_NO_MEMFILE_UNDO (WM, Screen, WorkSpace, Brush).
   * `read_libblock_undo_restore` always skips them and keeps the live Main's copy. */
  if (code == ID_WM || code == ID_SCR || code == ID_SCRN || code == ID_WS) {
    return true;
  }
  if (code == ID_LINK_PLACEHOLDER || code <= 0 || code > 0xFFFF ||
      !BKE_idtype_idcode_is_valid(short(code)))
  {
    return false;
  }
  const IDTypeInfo *info = BKE_idtype_get_info_from_idcode(short(code));
  return info != nullptr && (info->flags & IDTYPE_FLAGS_NO_MEMFILE_UNDO) != 0;
}

static bool detect_file_header(const char *buf,
                               const size_t size,
                               size_t &r_pos,
                               BHeadType &r_type)
{
  /* Current format: 17-byte header (`BLENDER17-01v0503` -> LargeBHead8).
   * Legacy formats: 12-byte header (`BLENDER-v...` -> SmallBHead8, `BLENDER_v...` -> BHead4). */
  if (size < 12 || std::memcmp(buf, "BLENDER", 7) != 0) {
    return false;
  }
  if (buf[7] == '-') {
    r_type = BHeadType::SmallBHead8;
    r_pos = 12;
    return true;
  }
  if (buf[7] == '_') {
    r_type = BHeadType::BHead4;
    r_pos = 12;
    return true;
  }
  if (buf[7] >= '0' && buf[7] <= '9' && buf[8] >= '0' && buf[8] <= '9') {
    const size_t header_len = size_t((buf[7] - '0') * 10 + (buf[8] - '0'));
    if (header_len != 17 || size < header_len || buf[9] != '-') {
      return false;
    }
    r_type = BHeadType::LargeBHead8;
    r_pos = header_len;
    return true;
  }
  return false;
}

static bool read_header(const char *buf,
                        const size_t avail,
                        const BHeadType head_type,
                        HeaderInfo &r_info)
{
  switch (head_type) {
    case BHeadType::LargeBHead8: {
      if (avail < sizeof(LargeBHead8)) {
        return false;
      }
      LargeBHead8 head;
      std::memcpy(&head, buf, sizeof(head));
      if (head.len < 0 || head.nr < 0) {
        return false;
      }
      r_info.code = head.code;
      r_info.sdn_anr = head.SDNAnr;
      r_info.len = head.len;
      r_info.nr = head.nr;
      r_info.old = head.old;
      r_info.header_size = sizeof(LargeBHead8);
      r_info.old_offset = offsetof(LargeBHead8, old);
      r_info.old_size = sizeof(head.old);
      return true;
    }
    case BHeadType::SmallBHead8: {
      if (avail < sizeof(SmallBHead8)) {
        return false;
      }
      SmallBHead8 head;
      std::memcpy(&head, buf, sizeof(head));
      if (head.len < 0 || head.nr < 0) {
        return false;
      }
      r_info.code = head.code;
      r_info.sdn_anr = head.SDNAnr;
      r_info.len = head.len;
      r_info.nr = head.nr;
      r_info.old = head.old;
      r_info.header_size = sizeof(SmallBHead8);
      r_info.old_offset = offsetof(SmallBHead8, old);
      r_info.old_size = sizeof(head.old);
      return true;
    }
    case BHeadType::BHead4: {
      if (avail < sizeof(BHead4)) {
        return false;
      }
      BHead4 head;
      std::memcpy(&head, buf, sizeof(head));
      if (head.len < 0 || head.nr < 0) {
        return false;
      }
      r_info.code = head.code;
      r_info.sdn_anr = head.SDNAnr;
      r_info.len = head.len;
      r_info.nr = head.nr;
      r_info.old = uint64_t(head.old);
      r_info.header_size = sizeof(BHead4);
      r_info.old_offset = offsetof(BHead4, old);
      r_info.old_size = sizeof(head.old);
      return true;
    }
  }
  return false;
}

static void append_payload_ignore(const size_t data_offset,
                                  const size_t chunk_avail,
                                  const size_t total_len,
                                  const size_t rel_begin,
                                  const size_t rel_end,
                                  CarryState &r_carry,
                                  Vector<Ignored> &r_ignored)
{
  const size_t take = std::min(total_len, chunk_avail);
  if (rel_begin < rel_end) {
    const size_t here_begin = std::min(rel_begin, take);
    const size_t here_end = std::min(rel_end, take);
    if (here_begin < here_end) {
      r_ignored.append({data_offset + here_begin, data_offset + here_end});
    }
  }
  if (total_len > chunk_avail) {
    r_carry.payload_left = total_len - chunk_avail;
    if (rel_end > take) {
      r_carry.ignore_begin = (rel_begin > take) ? (rel_begin - take) : 0;
      r_carry.ignore_end = rel_end - take;
    }
    else {
      r_carry.ignore_begin = 0;
      r_carry.ignore_end = 0;
    }
  }
}

/**
 * The bookkeeping and non-restored ranges of `chunk`, read as the blocks it holds. `carry` tracks
 * how many bytes (and any remaining ignored slice) of a block that started in an earlier chunk
 * remain. False when the chunk does not read as whole block headers.
 */
static bool bookkeeping_ranges(const MemFileChunk &chunk,
                               const bool first,
                               BHeadType &head_type,
                               CarryState &carry,
                               Vector<Ignored> &r_ignored)
{
  const char *buf = chunk.buf;
  const size_t size = chunk.size;
  size_t pos = 0;
  if (first) {
    if (!detect_file_header(buf, size, pos, head_type)) {
      return false;
    }
  }
  else if (carry.payload_left > 0) {
    const size_t take = std::min(carry.payload_left, size);
    if (carry.ignore_begin < carry.ignore_end) {
      const size_t here_begin = std::min(carry.ignore_begin, take);
      const size_t here_end = std::min(carry.ignore_end, take);
      if (here_begin < here_end) {
        r_ignored.append({here_begin, here_end});
      }
      carry.ignore_begin = (carry.ignore_begin > take) ? (carry.ignore_begin - take) : 0;
      carry.ignore_end = (carry.ignore_end > take) ? (carry.ignore_end - take) : 0;
    }
    carry.payload_left -= take;
    pos = take;
  }
  static const SDNA *sdna = DNA_sdna_current_get();
  static const int toolsettings_sdna_nr = DNA_struct_find_index_without_alias(sdna, "ToolSettings");
  while (pos < size) {
    HeaderInfo head;
    if (!read_header(buf + pos, size - pos, head_type, head)) {
      return false; /* A block header split across chunks or negative length: not read here. */
    }
    const size_t data = pos + head.header_size;
    const size_t avail = size - data;
    size_t rel_ignore_begin = 0;
    size_t rel_ignore_end = 0;
    if (head.code == BLO_CODE_REND) {
      r_ignored.append({pos + head.old_offset, pos + head.old_offset + head.old_size});
    }
    else if (head.code == BLO_CODE_GLOB) {
      r_ignored.append({pos + head.old_offset, pos + head.old_offset + head.old_size});
      constexpr size_t kCurScreenEnd =
          offsetof(FileGlobal, curscreen) + sizeof(FileGlobal::curscreen);
      if (size_t(head.len) >= kCurScreenEnd) {
        rel_ignore_begin = offsetof(FileGlobal, curscreen);
        rel_ignore_end = kCurScreenEnd;
      }
    }
    else if (head.sdn_anr == toolsettings_sdna_nr && toolsettings_sdna_nr >= 0) {
      /* `scene_blend_read_data` unconditionally clears `particle.scene` and `particle.object`
       * to null on every undo/file read, so their values before the first read are never restored. */
      constexpr size_t kParticleSceneBegin =
          offsetof(ToolSettings, particle) + offsetof(ParticleEditSettings, scene);
      constexpr size_t kParticleObjectEnd =
          offsetof(ToolSettings, particle) + offsetof(ParticleEditSettings, object) +
          sizeof(ParticleEditSettings::object);
      static_assert(kParticleSceneBegin < kParticleObjectEnd &&
                    kParticleObjectEnd - kParticleSceneBegin ==
                        sizeof(ParticleEditSettings::scene) + sizeof(ParticleEditSettings::object));
      if (size_t(head.len) >= kParticleObjectEnd) {
        rel_ignore_begin = kParticleSceneBegin;
        rel_ignore_end = kParticleObjectEnd;
      }
    }
    else if (is_id_struct(*sdna, head.sdn_anr)) {
      constexpr size_t kRecalcEnd = offsetof(ID, recalc_after_undo_push) + sizeof(uint);
      if (size_t(head.len) >= kRecalcEnd) {
        rel_ignore_begin = offsetof(ID, recalc);
        rel_ignore_end = kRecalcEnd;
      }
    }
    append_payload_ignore(
        data, avail, size_t(head.len), rel_ignore_begin, rel_ignore_end, carry, r_ignored);
    if (size_t(head.len) > avail) {
      return true;
    }
    pos = data + size_t(head.len);
  }
  return true;
}

/**
 * If `chunk` begins a local `IDTYPE_FLAGS_NO_MEMFILE_UNDO` ID (WM, Screen, WorkSpace, Brush),
 * advance `chunk` past every contiguous chunk of that ID and return true. Undo never restores
 * those IDs (`read_libblock_undo_restore`), so changes or additions/removals among them do not
 * alter what Undo restores.
 */
static bool skip_no_memfile_undo_id(const MemFileChunk *&chunk,
                                    const bool first,
                                    const BHeadType head_type,
                                    const CarryState &carry)
{
  if (first || chunk == nullptr || chunk->id_session_uid == MAIN_ID_SESSION_UID_UNSET ||
      carry.payload_left != 0)
  {
    return false;
  }
  HeaderInfo head;
  if (!read_header(chunk->buf, chunk->size, head_type, head) ||
      !is_no_memfile_undo_code(head.code))
  {
    return false;
  }
  const uint uid = chunk->id_session_uid;
  while (chunk != nullptr && chunk->id_session_uid == uid) {
    chunk = static_cast<const MemFileChunk *>(chunk->next);
  }
  return true;
}

static bool equal_outside(const MemFileChunk &a,
                          const MemFileChunk &b,
                          const Vector<Ignored> &ignored)
{
  size_t pos = 0;
  for (const Ignored &range : ignored) {
    if (range.begin > pos && std::memcmp(a.buf + pos, b.buf + pos, range.begin - pos) != 0) {
      return false;
    }
    pos = range.end;
  }
  return std::memcmp(a.buf + pos, b.buf + pos, a.size - pos) == 0;
}

/** Fast path: compare chunk lists assuming unchanged heap addresses. */
static bool same_document_chunks_exact(const MemFile &a, const MemFile &b)
{
  const MemFileChunk *x = static_cast<const MemFileChunk *>(a.chunks.first());
  const MemFileChunk *y = static_cast<const MemFileChunk *>(b.chunks.first());
  BHeadType head_x = BHeadType::LargeBHead8, head_y = BHeadType::LargeBHead8;
  CarryState carry_x{}, carry_y{};
  bool first = true;
  while (x || y) {
    while (skip_no_memfile_undo_id(x, first, head_x, carry_x)) {}
    while (skip_no_memfile_undo_id(y, first, head_y, carry_y)) {}
    if (!x || !y) {
      return x == nullptr && y == nullptr;
    }
    if (x->id_session_uid != y->id_session_uid || x->size != y->size) {
      return false;
    }
    if (x->buf == y->buf && head_x == head_y && carry_x == carry_y) {
      Vector<Ignored> ignored;
      if (!bookkeeping_ranges(*x, first, head_x, carry_x, ignored)) {
        return false;
      }
      head_y = head_x;
      carry_y = carry_x;
    }
    else {
      const bool identical = x->size == 0 || std::memcmp(x->buf, y->buf, x->size) == 0;
      Vector<Ignored> ignored_x, ignored_y;
      if (!bookkeeping_ranges(*x, first, head_x, carry_x, ignored_x) ||
          !bookkeeping_ranges(*y, first, head_y, carry_y, ignored_y) || head_x != head_y ||
          !(carry_x == carry_y))
      {
        return false;
      }
      if (!identical) {
        if (ignored_x.size() != ignored_y.size()) {
          return false;
        }
        for (const int64_t i : ignored_x.index_range()) {
          if (ignored_x[i].begin != ignored_y[i].begin || ignored_x[i].end != ignored_y[i].end) {
            return false;
          }
        }
        if (!equal_outside(*x, *y, ignored_x)) {
          return false;
        }
      }
    }
    first = false;
    x = static_cast<const MemFileChunk *>(x->next);
    y = static_cast<const MemFileChunk *>(y->next);
  }
  return true;
}

struct CachedComparePointers {
  std::mutex mutex;
  const SDNA *sdna = nullptr;
  std::shared_ptr<dna::pointers::PointersInDNA> pointers;
  bool atexit_registered = false;
};

static CachedComparePointers &cached_compare_pointers_storage()
{
  static CachedComparePointers storage;
  return storage;
}

static void cached_compare_pointers_atexit(void * /*user_data*/)
{
  CachedComparePointers &storage = cached_compare_pointers_storage();
  std::lock_guard<std::mutex> lock(storage.mutex);
  storage.pointers.reset();
  storage.sdna = nullptr;
  storage.atexit_registered = false;
}

static std::shared_ptr<dna::pointers::PointersInDNA> get_cached_compare_pointers(const SDNA *sdna)
{
  CachedComparePointers &storage = cached_compare_pointers_storage();
  std::lock_guard<std::mutex> lock(storage.mutex);
  if (storage.sdna != sdna || !storage.pointers) {
    storage.pointers = std::make_shared<dna::pointers::PointersInDNA>(*sdna);
    storage.sdna = sdna;
    if (!storage.atexit_registered) {
      BKE_blender_atexit_register(cached_compare_pointers_atexit, nullptr);
      storage.atexit_registered = true;
    }
  }
  return storage.pointers;
}

static bool is_structural_global_code(const int code)
{
  return code == BLO_CODE_REND || code == BLO_CODE_GLOB || code == BLO_CODE_DNA1 ||
         code == BLO_CODE_ENDB || code == BLO_CODE_TEST || code == BLO_CODE_USER;
}

static uint64_t read_pointer_value(const char *bytes)
{
  uintptr_t ptr = 0;
  std::memcpy(&ptr, bytes, sizeof(ptr));
  return uint64_t(ptr);
}

static bool record_bijection(Map<uint64_t, uint64_t> &a_to_b,
                             Map<uint64_t, uint64_t> &b_to_a,
                             const uint64_t addr_a,
                             const uint64_t addr_b)
{
  if (const uint64_t *existing = a_to_b.lookup_ptr(addr_a)) {
    return *existing == addr_b;
  }
  if (b_to_a.contains(addr_b)) {
    return false;
  }
  a_to_b.add(addr_a, addr_b);
  b_to_a.add(addr_b, addr_a);
  return true;
}

static bool equal_segment_outside(const char *a,
                                  const char *b,
                                  const size_t seg_begin,
                                  const size_t seg_end,
                                  const size_t ig_begin,
                                  const size_t ig_end)
{
  if (seg_begin >= seg_end) {
    return true;
  }
  if (ig_begin >= ig_end || seg_end <= ig_begin || seg_begin >= ig_end) {
    return std::memcmp(a + seg_begin, b + seg_begin, seg_end - seg_begin) == 0;
  }
  if (seg_begin < ig_begin &&
      std::memcmp(a + seg_begin, b + seg_begin, ig_begin - seg_begin) != 0)
  {
    return false;
  }
  if (ig_end < seg_end && std::memcmp(a + ig_end, b + ig_end, seg_end - ig_end) != 0) {
    return false;
  }
  return true;
}

struct BlockView {
  HeaderInfo head;
  uint uid = MAIN_ID_SESSION_UID_UNSET;
  Span<char> data;
};

struct BlockStream {
  const MemFileChunk *chunk = nullptr;
  size_t pos = 0;
  BHeadType head_type = BHeadType::LargeBHead8;
  Vector<std::unique_ptr<Vector<char>>> owned_buffers;

  enum class Status { Ok, Eof, Error };

  bool init(const MemFile &mf)
  {
    chunk = static_cast<const MemFileChunk *>(mf.chunks.first());
    pos = 0;
    if (!chunk) {
      return false;
    }
    return detect_file_header(chunk->buf, chunk->size, pos, head_type);
  }

  Status next(BlockView &r_block, Set<uint64_t> &r_noundo_ids)
  {
    while (chunk != nullptr) {
      if (pos == chunk->size) {
        chunk = static_cast<const MemFileChunk *>(chunk->next);
        pos = 0;
        continue;
      }
      if (pos == 0 && chunk->id_session_uid != MAIN_ID_SESSION_UID_UNSET) {
        HeaderInfo peek;
        if (read_header(chunk->buf, chunk->size, head_type, peek) &&
            is_no_memfile_undo_code(peek.code))
        {
          if (peek.old != 0) {
            r_noundo_ids.add(peek.old);
          }
          const uint skip_uid = chunk->id_session_uid;
          while (chunk != nullptr && chunk->id_session_uid == skip_uid) {
            chunk = static_cast<const MemFileChunk *>(chunk->next);
          }
          continue;
        }
      }
      HeaderInfo head;
      if (!read_header(chunk->buf + pos, chunk->size - pos, head_type, head)) {
        return Status::Error;
      }
      const uint uid = chunk->id_session_uid;
      pos += head.header_size;
      const size_t total = size_t(head.len);
      if (pos + total <= chunk->size) {
        r_block.head = head;
        r_block.uid = uid;
        r_block.data = Span<char>(chunk->buf + pos, int64_t(total));
        pos += total;
        return Status::Ok;
      }
      auto buf = std::make_unique<Vector<char>>();
      buf->resize(int64_t(total));
      size_t copied = 0;
      while (copied < total) {
        if (chunk == nullptr) {
          return Status::Error;
        }
        if (uid != MAIN_ID_SESSION_UID_UNSET && chunk->id_session_uid != uid) {
          return Status::Error;
        }
        const size_t avail = chunk->size - pos;
        const size_t take = std::min(total - copied, avail);
        if (take > 0) {
          std::memcpy(buf->data() + copied, chunk->buf + pos, take);
          copied += take;
          pos += take;
        }
        if (pos == chunk->size) {
          chunk = static_cast<const MemFileChunk *>(chunk->next);
          pos = 0;
        }
      }
      r_block.head = head;
      r_block.uid = uid;
      r_block.data = Span<char>(buf->data(), int64_t(total));
      owned_buffers.append(std::move(buf));
      return Status::Ok;
    }
    return Status::Eof;
  }
};

/**
 * Fallback comparison when heap addresses changed (e.g. after Undo/Redo decoded an ID into fresh
 * heap allocations). Verifies identical block structure, strict 1-to-1 bijection of serialized
 * `BHead::old` addresses, bit-for-bit equality of all non-pointer bytes (outside bookkeeping), and
 * pointer-graph isomorphism across all DNA pointer fields and pointer arrays.
 */
static bool same_document_chunks_isomorphic(const MemFile &a, const MemFile &b)
{
  static const SDNA *sdna = DNA_sdna_current_get();
  if (!sdna || sdna->pointer_size != int(sizeof(void *))) {
    return false;
  }
  BlockStream sa, sb;
  if (!sa.init(a) || !sb.init(b) || sa.head_type != sb.head_type) {
    return false;
  }
  if (sa.head_type == BHeadType::BHead4 && sizeof(void *) != 4) {
    return false;
  }

  struct BlockPair {
    BlockView a;
    BlockView b;
    bool differs = false;
  };
  Vector<BlockPair> pairs;
  Set<uint64_t> noundo_ids_a, noundo_ids_b;
  Map<uint64_t, uint64_t> id_a_to_b, id_b_to_a;
  Map<uint64_t, uint> id_uid_a;
  Map<uint, Map<uint64_t, uint64_t>> data_a_to_b, data_b_to_a;
  Set<uint> uid_has_diff;
  uint64_t glob_curscene_a = 0;

  while (true) {
    BlockView ba, bb;
    const BlockStream::Status st_a = sa.next(ba, noundo_ids_a);
    const BlockStream::Status st_b = sb.next(bb, noundo_ids_b);
    if (st_a == BlockStream::Status::Error || st_b == BlockStream::Status::Error) {
      return false;
    }
    if (st_a == BlockStream::Status::Eof || st_b == BlockStream::Status::Eof) {
      if (st_a != st_b) {
        return false;
      }
      break;
    }
    if (ba.uid != bb.uid || ba.head.code != bb.head.code || ba.head.sdn_anr != bb.head.sdn_anr ||
        ba.head.nr != bb.head.nr || ba.head.len != bb.head.len)
    {
      return false;
    }
    if (!is_structural_global_code(ba.head.code)) {
      if ((ba.head.old == 0) != (bb.head.old == 0)) {
        return false;
      }
      if (ba.head.old != 0) {
        if (ba.head.code == BLO_CODE_DATA) {
          if (ba.uid == MAIN_ID_SESSION_UID_UNSET) {
            return false;
          }
          if (!record_bijection(data_a_to_b.lookup_or_add_default(ba.uid),
                                data_b_to_a.lookup_or_add_default(ba.uid),
                                ba.head.old,
                                bb.head.old))
          {
            return false;
          }
        }
        else {
          if (!record_bijection(id_a_to_b, id_b_to_a, ba.head.old, bb.head.old)) {
            return false;
          }
          id_uid_a.add_overwrite(ba.head.old, ba.uid);
        }
      }
    }
    if (ba.head.code == BLO_CODE_GLOB &&
        ba.data.size() >= int64_t(offsetof(FileGlobal, curscene) + sizeof(void *)))
    {
      glob_curscene_a = read_pointer_value(ba.data.data() + offsetof(FileGlobal, curscene));
    }
    const bool differs = ba.data.data() != bb.data.data() && !ba.data.is_empty() &&
                         std::memcmp(ba.data.data(), bb.data.data(), size_t(ba.data.size())) != 0;
    if (differs) {
      uid_has_diff.add(ba.uid);
    }
    pairs.append({ba, bb, differs});
  }

  const uint curscene_uid = glob_curscene_a ?
                                id_uid_a.lookup_default(glob_curscene_a,
                                                        MAIN_ID_SESSION_UID_UNSET) :
                                MAIN_ID_SESSION_UID_UNSET;
  const std::shared_ptr<dna::pointers::PointersInDNA> pointers = get_cached_compare_pointers(sdna);
  static const int idprop_sdna_nr = DNA_struct_find_index_without_alias(sdna, "IDProperty");
  static const int toolsettings_sdna_nr = DNA_struct_find_index_without_alias(sdna, "ToolSettings");

  auto is_shared_a = [&](const uint64_t addr) {
    return a.shared_storage != nullptr &&
           a.shared_storage->sharing_info_by_address_id.contains(addr);
  };
  auto is_shared_b = [&](const uint64_t addr) {
    return b.shared_storage != nullptr &&
           b.shared_storage->sharing_info_by_address_id.contains(addr);
  };

  enum class PtrKind { Null, OwnedData, GlobalID, NoUndoID, SharedData };
  auto classify = [&](const uint64_t ptr,
                      const bool side_a,
                      const uint owner_uid,
                      const bool is_glob,
                      uint64_t &r_mapped) -> PtrKind {
    if (ptr == 0) {
      r_mapped = 0;
      return PtrKind::Null;
    }
    const uint data_uid = is_glob ? curscene_uid : owner_uid;
    if (data_uid != MAIN_ID_SESSION_UID_UNSET) {
      const auto &data_map = side_a ? data_a_to_b : data_b_to_a;
      if (const auto *per_id = data_map.lookup_ptr(data_uid)) {
        if (const uint64_t *mapped = per_id->lookup_ptr(ptr)) {
          r_mapped = *mapped;
          return PtrKind::OwnedData;
        }
      }
    }
    const auto &id_map = side_a ? id_a_to_b : id_b_to_a;
    if (const uint64_t *mapped = id_map.lookup_ptr(ptr)) {
      r_mapped = *mapped;
      return PtrKind::GlobalID;
    }
    const auto &noundo = side_a ? noundo_ids_a : noundo_ids_b;
    if (noundo.contains(ptr)) {
      r_mapped = ptr;
      return PtrKind::NoUndoID;
    }
    if (side_a ? is_shared_a(ptr) : is_shared_b(ptr)) {
      r_mapped = ptr;
      return PtrKind::SharedData;
    }
    /* Pointer absent from every serialized block, skipped no-undo ID, and shared storage:
     * `readfile` clears it to null (runtime caches such as Scene::runtime or children_map). */
    r_mapped = 0;
    return PtrKind::Null;
  };

  auto pointers_equal = [&](const uint64_t ptr_a,
                            const uint64_t ptr_b,
                            const uint owner_uid,
                            const bool is_glob) -> bool {
    uint64_t map_a = 0, map_b = 0;
    const PtrKind kind_a = classify(ptr_a, true, owner_uid, is_glob, map_a);
    const PtrKind kind_b = classify(ptr_b, false, owner_uid, is_glob, map_b);
    if (kind_a != kind_b) {
      return false;
    }
    switch (kind_a) {
      case PtrKind::Null:
        return true;
      case PtrKind::OwnedData:
      case PtrKind::GlobalID:
        return map_a == ptr_b && map_b == ptr_a;
      case PtrKind::NoUndoID:
      case PtrKind::SharedData:
        return ptr_a == ptr_b;
    }
    return false;
  };

  /* Pass 2a: identify raw pointer-array targets within IDs that have differing blocks. */
  Map<uint, Set<uint64_t>> ptr_array_a;
  for (const BlockPair &pair : pairs) {
    if (pair.a.uid == MAIN_ID_SESSION_UID_UNSET || !uid_has_diff.contains(pair.a.uid) ||
        pair.a.head.sdn_anr <= 0)
    {
      continue;
    }
    if (pair.a.head.sdn_anr >= int(sdna->structs.size()) || pair.a.head.nr <= 0) {
      return false;
    }
    const dna::pointers::StructInfo &layout = pointers->get_for_struct(pair.a.head.sdn_anr);
    if (layout.size_in_bytes <= 0 ||
        size_t(pair.a.data.size()) != size_t(pair.a.head.nr) * size_t(layout.size_in_bytes))
    {
      return false;
    }
    const bool is_idprop = pair.a.head.sdn_anr == idprop_sdna_nr &&
                           size_t(layout.size_in_bytes) == sizeof(IDProperty);
    for (int64_t elem = 0; elem < pair.a.head.nr; ++elem) {
      const char *base_a = pair.a.data.data() + elem * layout.size_in_bytes;
      for (const dna::pointers::PointerInfo &pinfo : layout.pointers) {
        if (pinfo.name.startswith("**")) {
          const uint64_t target = read_pointer_value(base_a + pinfo.offset);
          if (target != 0) {
            ptr_array_a.lookup_or_add_default(pair.a.uid).add(target);
          }
        }
      }
      if (is_idprop) {
        IDProperty prop;
        std::memcpy(&prop, base_a, sizeof(prop));
        if (prop.type == IDP_ARRAY && prop.subtype == IDP_GROUP && prop.data.pointer != nullptr) {
          ptr_array_a.lookup_or_add_default(pair.a.uid)
              .add(uint64_t(reinterpret_cast<uintptr_t>(prop.data.pointer)));
        }
      }
    }
  }

  /* Pass 2b: verify every differing block. */
  for (const BlockPair &pair : pairs) {
    if (!pair.differs) {
      continue;
    }
    const HeaderInfo &head = pair.a.head;
    if (head.sdn_anr == SDNA_RAW_DATA_STRUCT_INDEX) {
      const Set<uint64_t> *arr_targets = ptr_array_a.lookup_ptr(pair.a.uid);
      if (!arr_targets || !arr_targets->contains(head.old) ||
          (pair.a.data.size() % int64_t(sizeof(void *))) != 0)
      {
        return false;
      }
      for (int64_t off = 0; off < pair.a.data.size(); off += int64_t(sizeof(void *))) {
        const uint64_t pa = read_pointer_value(pair.a.data.data() + off);
        const uint64_t pb = read_pointer_value(pair.b.data.data() + off);
        if (!pointers_equal(pa, pb, pair.a.uid, false)) {
          return false;
        }
      }
      continue;
    }
    if (head.sdn_anr < 0 || head.sdn_anr >= int(sdna->structs.size()) || head.nr <= 0) {
      return false;
    }
    const dna::pointers::StructInfo &layout = pointers->get_for_struct(head.sdn_anr);
    if (layout.size_in_bytes <= 0 ||
        size_t(pair.a.data.size()) != size_t(head.nr) * size_t(layout.size_in_bytes))
    {
      return false;
    }
    const bool is_glob = head.code == BLO_CODE_GLOB;
    size_t first_ig_begin = 0, first_ig_end = 0;
    if (is_glob) {
      constexpr size_t kCurScreenEnd =
          offsetof(FileGlobal, curscreen) + sizeof(FileGlobal::curscreen);
      if (size_t(layout.size_in_bytes) >= kCurScreenEnd) {
        first_ig_begin = offsetof(FileGlobal, curscreen);
        first_ig_end = kCurScreenEnd;
      }
    }
    else if (head.sdn_anr == toolsettings_sdna_nr && toolsettings_sdna_nr >= 0) {
      constexpr size_t kParticleSceneBegin =
          offsetof(ToolSettings, particle) + offsetof(ParticleEditSettings, scene);
      constexpr size_t kParticleObjectEnd =
          offsetof(ToolSettings, particle) + offsetof(ParticleEditSettings, object) +
          sizeof(ParticleEditSettings::object);
      if (size_t(layout.size_in_bytes) >= kParticleObjectEnd) {
        first_ig_begin = kParticleSceneBegin;
        first_ig_end = kParticleObjectEnd;
      }
    }
    else if (is_id_struct(*sdna, head.sdn_anr)) {
      constexpr size_t kRecalcEnd = offsetof(ID, recalc_after_undo_push) + sizeof(uint);
      if (size_t(layout.size_in_bytes) >= kRecalcEnd) {
        first_ig_begin = offsetof(ID, recalc);
        first_ig_end = kRecalcEnd;
      }
    }
    const size_t struct_size = size_t(layout.size_in_bytes);
    for (int64_t elem = 0; elem < head.nr; ++elem) {
      const char *ea = pair.a.data.data() + elem * layout.size_in_bytes;
      const char *eb = pair.b.data.data() + elem * layout.size_in_bytes;
      const size_t ig_begin = (elem == 0) ? first_ig_begin : 0;
      const size_t ig_end = (elem == 0) ? first_ig_end : 0;
      size_t cursor = 0;
      for (const dna::pointers::PointerInfo &pinfo : layout.pointers) {
        const size_t poff = size_t(pinfo.offset);
        if (poff < cursor || poff + sizeof(void *) > struct_size) {
          return false;
        }
        if (!equal_segment_outside(ea, eb, cursor, poff, ig_begin, ig_end)) {
          return false;
        }
        const bool ignored_ptr = (ig_begin < ig_end) && (poff >= ig_begin) &&
                                 (poff + sizeof(void *) <= ig_end);
        if (!ignored_ptr) {
          const uint64_t pa = read_pointer_value(ea + poff);
          const uint64_t pb = read_pointer_value(eb + poff);
          if (!pointers_equal(pa, pb, pair.a.uid, is_glob)) {
            return false;
          }
        }
        cursor = poff + sizeof(void *);
      }
      if (!equal_segment_outside(ea, eb, cursor, struct_size, ig_begin, ig_end)) {
        return false;
      }
    }
  }
  return true;
}

/** Whether the chunk lists of `a` and `b` hold the same restored document (see file comment). */
static bool same_document_chunks(const MemFile &a, const MemFile &b)
{
  if (a.has_compressed_chunks) {
    BLO_memfile_decompress(const_cast<MemFile *>(&a));
  }
  if (b.has_compressed_chunks) {
    BLO_memfile_decompress(const_cast<MemFile *>(&b));
  }
  return same_document_chunks_exact(a, b) || same_document_chunks_isomorphic(a, b);
}

}  // namespace blender::ed::undo::angelo_compare
