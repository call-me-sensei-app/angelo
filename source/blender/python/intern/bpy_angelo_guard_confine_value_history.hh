/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The values confined scripts stored on one declared writer input, and which chat stored each
 * (bpy_angelo_guard_confine_tagged.cc, doc/angelo/script_confinement.rst).
 */

#pragma once

#include <cstdint>
#include <optional>

#include "BLI_angelo_writers.hh"
#include "BLI_map.hh"

#include "bpy_angelo_guard_confine_intern.hh"

namespace blender::angelo_guard {

/* A value's identity in a record: the first 64 bits of its digest (writer_property_value: scalars and ID pointers
 * keep their whole 8-byte value; strings are SHA-256, so string equality here is probabilistic). */
inline uint64_t value_fingerprint(const WriterValueDigest &value)
{
  uint64_t key = 0;
  for (int i = 0; i < 8; i++) {
    key = (key << 8) | value[i];
  }
  return key;
}

/* Each committed value on one declared instance votes for its chat. Shared values and changed rejections vote 0. */
struct ValueHistory {
  /* Past this many distinct values the history stops growing and an unrecorded value answers 0 (judged). A map
   * slot is about 24 bytes and the map at most half full: about 768 KiB at 10,000 values, 3 MiB at the cap. */
  static constexpr int64_t max_values = int64_t(1) << 16;

  void record_vote(const uint64_t key, const int chat)
  {
    ++revision_;
    unresolved_any_ = false;
    if (int *vote = votes_.lookup_ptr(key)) {
      *vote = *vote == chat ? chat : 0;
    }
    else if (votes_.size() == max_values) {
      overflowed_ = true;
    }
    else {
      votes_.add_new(key, chat);
    }
  }

  void record_rejection(const std::optional<WriterValueDigest> &observed)
  {
    if (observed) {
      record_vote(value_fingerprint(*observed), 0);
    }
    else {
      ++revision_;
      unresolved_any_ = true;
    }
  }

  std::optional<int> entry_vote(const uint64_t key) const
  {
    if (const int *vote = votes_.lookup_ptr(key)) {
      return *vote;
    }
    return std::nullopt;
  }

  bool unresolved() const
  {
    return unresolved_any_;
  }

  uint64_t revision() const
  {
    return revision_;
  }

  /* Only the exact entry changes. Other values and the history's fail-closed bounds survive. */
  bool restore_entry_vote(const uint64_t key, const std::optional<int> prior_vote)
  {
    if (!prior_vote) {
      if (!votes_.remove(key)) {
        return false;
      }
    }
    else if (int *current = votes_.lookup_ptr(key); current && *current != *prior_vote) {
      *current = *prior_vote;
    }
    else {
      return false;
    }
    ++revision_;
    return true;
  }

  int vote(const WriterValueDigest &value) const
  {
    if (unresolved_any_) {
      return 0;
    }
    if (const auto vote = entry_vote(value_fingerprint(value))) {
      return *vote;
    }
    return overflowed_ ? 0 : angelo_writers::NOT_STEERED;
  }

 private:
  RawMap<uint64_t, int, 1> votes_;
  uint64_t revision_ = 0;
  bool overflowed_ = false;
  bool unresolved_any_ = false;
};

}  // namespace blender::angelo_guard
