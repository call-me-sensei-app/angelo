/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Angelo (2.3.0, bake follow-ups review r39): code that calls handlers it does not control (Python
 * application handlers, a preview request's evaluation) and then resumes using a scene, its
 * depsgraph or an ID can find them freed by that handler (`bpy.data.scenes.remove()` in a
 * `depsgraph_update_post` handler frees the scene and its graphs under the update that called it).
 * Such a caller watches what it resumes in with a #FreeWatch across the call and stops if
 * #FreeWatch::freed() says one was freed: every ID free (#BKE_id_free_ex) and every depsgraph free
 * (#DEG_graph_free) marks the watches on it (#free_watch_notify). Watches are per thread (the
 * handlers run on the thread that called them); with none active, a free costs one thread-local
 * load. (Whether any ID left a Main is Main::angelo_id_free_generation.)
 */

namespace blender::bke::angelo {

class FreeWatch;
/** The innermost active watch of this thread (a stack linked through #FreeWatch::outer_). */
inline thread_local FreeWatch *free_watch_innermost = nullptr;

/** Watches up to three pointers (an ID, a depsgraph, ...; null entries are ignored). */
class FreeWatch {
  const void *watched_[3];
  bool freed_ = false;
  FreeWatch *outer_;

 public:
  explicit FreeWatch(const void *a, const void *b = nullptr, const void *c = nullptr)
      : watched_{a, b, c}, outer_(free_watch_innermost)
  {
    free_watch_innermost = this;
  }
  ~FreeWatch()
  {
    free_watch_innermost = outer_;
  }
  FreeWatch(const FreeWatch &) = delete;
  FreeWatch &operator=(const FreeWatch &) = delete;

  /** Whether a watched pointer was freed since the watch began. */
  bool freed() const
  {
    return freed_;
  }

  friend void free_watch_notify(const void *pointer);
};

/** \a pointer is being freed: marks every active watch of this thread on it. */
inline void free_watch_notify(const void *pointer)
{
  for (FreeWatch *watch = free_watch_innermost; watch != nullptr; watch = watch->outer_) {
    for (const void *watched : watch->watched_) {
      if (watched != nullptr && watched == pointer) {
        watch->freed_ = true;
      }
    }
  }
}

}  // namespace blender::bke::angelo
