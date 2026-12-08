/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include <atomic>
#include <cstdint>
#include <mutex>
#include <unordered_map>

#include "BKE_angelo_struct_lifetime.hh"
#include "MEM_lifetime.hh"

namespace blender::bke {

namespace {

struct Lifetimes {
  std::mutex mutex;
  /* The standard allocator, not guardedalloc: the table is never freed (frees run until exit), and guardedalloc
   * would report its storage as a leak. */
  std::unordered_map<const void *, uint32_t> numbers;
  uint32_t last = 0;
  std::atomic<int64_t> count = 0;
};

Lifetimes &lifetimes()
{
  /* Never destroyed: operators and spaces are freed after static destructors may have run at exit. */
  static Lifetimes *table = new Lifetimes();
  return *table;
}

}  // namespace

uint32_t struct_lifetime_number(const void *self)
{
  if (self == nullptr) {
    return 0;
  }
  Lifetimes &table = lifetimes();
  std::scoped_lock lock(table.mutex);
  auto [entry, added] = table.numbers.try_emplace(self, 0);
  if (added) {
    /* RNA reads it as an int: after 2^31 - 1 numbers in one session the count starts again at 1, never 0. */
    table.last = table.last >= uint32_t(INT32_MAX) ? 1 : table.last + 1;
    entry->second = table.last;
    table.count.fetch_add(1, std::memory_order_relaxed);
  }
  return entry->second;
}

void struct_lifetime_forget(const void *self)
{
  Lifetimes &table = lifetimes();
  if (self == nullptr || table.count.load(std::memory_order_relaxed) == 0) {
    return;
  }
  std::scoped_lock lock(table.mutex);
  if (table.numbers.erase(self) != 0) {
    table.count.fetch_sub(1, std::memory_order_relaxed);
  }
}

ScopedStructLifetime::~ScopedStructLifetime()
{
  /* The allocator normally expires the watches on Python RNA wrappers. This storage is scoped. */
  mem_lifetime::invalidate(data_, size_);
  struct_lifetime_forget(data_);
}

uint32_t struct_lifetime_last()
{
  Lifetimes &table = lifetimes();
  std::scoped_lock lock(table.mutex);
  return table.last;
}

int64_t struct_lifetime_count()
{
  return lifetimes().count.load(std::memory_order_relaxed);
}

}  // namespace blender::bke
