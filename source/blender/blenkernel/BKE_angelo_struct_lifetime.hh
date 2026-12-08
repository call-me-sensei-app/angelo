/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Angelo: a number that names one operator, editor (space) or modifier for as long as it lives.
 *
 * Python code that must find the same operator, editor or modifier again later had only #bpy_struct.as_pointer, and
 * Blender hands a freed struct's memory to the next one it makes. These structs are saved in files (spaces,
 * modifiers) or copied into every space type's header, so their numbers are not kept in the structs: a table beside
 * them maps each live struct's address to its number. A number is assigned on first read; the entry is dropped where
 * the struct is freed (#BKE_spacedata_freelist and the old-space removal in area.cc, #BKE_modifier_free_ex,
 * #WM_operator_free, #WM_operator_free_borrowed and #ScopedStructLifetime), so a struct made at a freed one's
 * address takes a new number. A copy is a new allocation and
 * takes its own number on first read; a struct moved between lists (a space taken to a maximized area) keeps its
 * address and its number. Nothing is written to a file. Numbers are never 0 and never given twice in a session
 * (1 to 2^31 - 1, an RNA int).
 *
 * Thread safe: modifiers of evaluated objects are freed on depsgraph threads. A free looks the table up only while
 * it holds any entry (an atomic count), so a session that never reads these numbers pays one atomic load per free.
 */

#include <cstddef>
#include <cstdint>

namespace blender::bke {

/** The number of the operator, space or modifier at `self` (0 for null), assigned now when it has none. */
uint32_t struct_lifetime_number(const void *self);

/** `self` is being freed: its number is never given again, and the next struct at its address takes a new one. */
void struct_lifetime_forget(const void *self);

/** Retire an RNA-visible temporary struct at scope exit, after restoring its caller's context. */
class ScopedStructLifetime {
  const void *data_;
  std::size_t size_;

 public:
  template<typename T> explicit ScopedStructLifetime(const T &data) : data_(&data), size_(sizeof(T)) {}
  ScopedStructLifetime(const ScopedStructLifetime &) = delete;
  ScopedStructLifetime &operator=(const ScopedStructLifetime &) = delete;
  ~ScopedStructLifetime();
};

/** The last number assigned, and how many structs have one now (tests). */
uint32_t struct_lifetime_last();
int64_t struct_lifetime_count();

}  // namespace blender::bke
