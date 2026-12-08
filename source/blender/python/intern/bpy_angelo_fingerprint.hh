/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <chrono>
#include <cstdint>

struct _object;

namespace blender {
struct bNodeTree;
struct PropertyRNA;
struct StructRNA;

/** Lightweight observation digests opt in only to compiled fields. The program walkers also
 * read the system storage of runtime declarations. */
bool BPY_angelo_fingerprint_native_rna_field(const StructRNA *type, PropertyRNA *prop);

struct AngeloShaderTreeDigest {
  uint64_t low = 0;
  uint64_t high = 0;
  int64_t items = 0;
};

/** Read a compiled shader graph. A false result without a Python error requests the guarded
 * fallback. A budget, deadline, or non-finite value sets the corresponding Python error. */
bool BPY_angelo_fingerprint_shader_tree(bNodeTree &tree,
                                        int64_t max_list,
                                        int64_t max_items,
                                        std::chrono::steady_clock::time_point deadline,
                                        AngeloShaderTreeDigest &r_digest);

/** Blender-owned dispatch suspends only the staged program's getter guard on this thread. */
class ScopedAngeloProgramReadPause {
  const bool previous_;

 public:
  ScopedAngeloProgramReadPause();
  ~ScopedAngeloProgramReadPause();
  ScopedAngeloProgramReadPause(const ScopedAngeloProgramReadPause &) = delete;
  ScopedAngeloProgramReadPause &operator=(const ScopedAngeloProgramReadPause &) = delete;
};

/** Native XXH3-128 exact fingerprinting and collection-membership lookup (`_bpy._angelo_fingerprint`). */
_object *BPY_angelo_fingerprint_module();
}  // namespace blender
