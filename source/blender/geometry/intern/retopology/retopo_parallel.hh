/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 *
 * Parallel loops for the retopology core. Uses Blender's TBB thread-pool arena (`BLI_task.hh`)
 * when available so graph-colored field smoothing never pays per-call OS thread creation overhead,
 * with a deterministic std::thread fallback for standalone builds.
 */

#pragma once

#include <algorithm>
#include <cstdint>

#if __has_include("BLI_task.hh")
#  include "BLI_task.hh"
#  define ANGELO_RETOPO_USE_BLI_TASK 1
#else
#  include <thread>
#  include <vector>
#  define ANGELO_RETOPO_USE_BLI_TASK 0
#endif

namespace blender::geometry::retopo {

/** Call `fn(i)` for `i` in `[0, size)` on all cores, in chunks of at least `grain`. */
template<typename Fn> void parallel_for(const int64_t size, const int64_t grain, const Fn &fn)
{
  if (size <= 0) {
    return;
  }
  const int64_t g = std::max<int64_t>(grain, 1);
  if (size <= g) {
    for (int64_t i = 0; i < size; i++) {
      fn(i);
    }
    return;
  }
#if ANGELO_RETOPO_USE_BLI_TASK
  blender::threading::parallel_for(blender::IndexRange(size), g, [&](const blender::IndexRange range) {
    for (const int64_t i : range) {
      fn(i);
    }
  });
#else
  const int64_t hw = std::max<int64_t>(1, int64_t(std::thread::hardware_concurrency()));
  const int64_t chunks = std::min<int64_t>(hw, std::max<int64_t>(1, size / g));
  if (chunks <= 1) {
    for (int64_t i = 0; i < size; i++) {
      fn(i);
    }
    return;
  }
  std::vector<std::thread> threads;
  threads.reserve(size_t(chunks));
  for (int64_t c = 0; c < chunks; c++) {
    const int64_t begin = size * c / chunks, end = size * (c + 1) / chunks;
    threads.emplace_back([begin, end, &fn]() {
      for (int64_t i = begin; i < end; i++) {
        fn(i);
      }
    });
  }
  for (std::thread &t : threads) {
    t.join();
  }
#endif
}

}  // namespace blender::geometry::retopo
