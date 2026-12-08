/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Angelo: the Detail Kit frame check's quiet case without Python (doc/angelo/detail_kit.rst, "Native frame"). A
 * move, turn or scale alone (no geometry update) of an object whose record is whole, holds nothing pending or of its
 * own state, and still describes the mesh needs only its kept matrix to follow: detail_frame._quiet, here so that
 * moving thousands of holders at once does not pay a Python visit each. Anything else is the add-on's full check.
 */

#include <algorithm>
#include <cmath>
#include <string>
#include <unordered_map>
#include <vector>

#include "BLI_assert.hh"
#include "BLI_math_matrix.hh"
#include "BLI_threads.hh"

#include "BKE_idprop.hh"
#include "BKE_object.hh"
#include "BKE_object_angelo_frame.hh"

#include "DNA_ID.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"

#include "object_angelo_frame_record.hh"

namespace blender::bke::angelo_frame {

/** What a record's text says for the quiet case: whether it is whole, has entries and none is pending or carries
 * its own observation, and then its observation. Plain std containers: the cache lives until exit, after Blender's
 * own allocations are counted. */
struct QuietRecord {
  bool quiet = false;
  std::string mesh;
  int64_t count = 0;
  std::vector<double3> samples;
};

/** Parsed once per distinct text (texts stay the same while objects only move), as detail_frame._parsed. */
static const QuietRecord &quiet_record(const std::string &text)
{
  static std::unordered_map<std::string, QuietRecord> cache;
  const auto found = cache.find(text);
  if (found != cache.end()) {
    return found->second;
  }
  if (cache.size() >= 4096) {
    cache.clear();
  }
  QuietRecord quiet;
  if (const std::optional<Record> record = record_parse(text)) {
    quiet.quiet = record->whole && record->observation && !record->entries.is_empty();
    for (const std::pair<int, Entry> &item : record->entries) {
      quiet.quiet &= !item.second.pending && !item.second.own.has_value();
    }
    if (quiet.quiet) {
      quiet.mesh = record->observation->mesh;
      quiet.count = record->observation->count;
      quiet.samples.assign(record->observation->samples.begin(), record->observation->samples.end());
    }
  }
  return cache.emplace(text, std::move(quiet)).first->second;
}

/** Whether the kept matrix property already holds \a rows: any numeric array of twelve equal values, as the
 * add-on's comparison of `to_list()` with the matrix rows. */
static bool kept_equals(const Object &ob, const double rows[12])
{
  const IDProperty *stored = ob.id.properties ?
                                 IDP_GetPropertyFromGroup(ob.id.properties, BKE_OBJECT_ANGELO_FRAME_BASIS) :
                                 nullptr;
  if (stored == nullptr || stored->type != IDP_ARRAY || stored->len != 12) {
    return false;
  }
  for (int i = 0; i < 12; i++) {
    double value;
    switch (stored->subtype) {
      case IDP_DOUBLE:
        value = IDP_array_double_get(stored)[i];
        break;
      case IDP_FLOAT:
        value = double(IDP_array_float_get(stored)[i]);
        break;
      case IDP_INT:
        value = double(IDP_array_int_get(stored)[i]);
        break;
      case IDP_BOOLEAN:
        value = IDP_array_bool_get(stored)[i] ? 1.0 : 0.0;
        break;
      default:
        return false;
    }
    if (!(value == rows[i])) {
      return false;
    }
  }
  return true;
}

/** The kept matrix written as the add-on writes it: an existing twelve-number double or float array takes the values
 * in place (its UI data and any retained Python wrapper stay valid, as an `obj[key] = rows` assignment keeps them);
 * anything else is replaced by a double array. */
static void keep_rows(Object &ob, const double rows[12], const float4x4 &basis)
{
  IDProperty *stored = ob.id.properties ?
                           IDP_GetPropertyFromGroup(ob.id.properties, BKE_OBJECT_ANGELO_FRAME_BASIS) :
                           nullptr;
  if (stored != nullptr && stored->type == IDP_ARRAY && stored->len == 12) {
    if (stored->subtype == IDP_DOUBLE) {
      std::copy_n(rows, 12, IDP_array_double_get(stored));
      return;
    }
    if (stored->subtype == IDP_FLOAT) {
      for (int i = 0; i < 12; i++) {
        IDP_array_float_get(stored)[i] = float(rows[i]);
      }
      return;
    }
  }
  write_basis(ob, double4x4(basis));
}

}  // namespace blender::bke::angelo_frame

namespace blender {

bool BKE_object_angelo_frame_quiet(Object &ob)
{
  using namespace bke::angelo_frame;
  BLI_assert(BLI_thread_is_main());
  if (ob.type != OB_MESH || ob.data == nullptr || !BKE_object_angelo_frame_eligible(ob)) {
    return false;
  }
  const std::optional<std::string> text = record_text(ob);
  if (!text) {
    return false;
  }
  const QuietRecord &record = quiet_record(*text);
  if (!record.quiet) {
    return false;
  }
  const Mesh &mesh = *id_cast<const Mesh *>(ob.data);
  const Span<float3> positions = mesh.vert_positions();
  if (record.count != positions.size() || record.mesh != mesh_name(ob)) {
    return false;
  }
  const Vector<int> indices = sample_indices(int(positions.size()));
  if (size_t(indices.size()) != record.samples.size()) {
    return false;
  }
  for (const int i : indices.index_range()) {
    if (record.samples[i] != double3(positions[indices[i]])) {
      return false; /* Changed without a geometry update (a data-API edit): the full check reports it. */
    }
  }
  float basis[4][4];
  BKE_object_to_mat4(&ob, basis);
  double rows[12];
  for (int r = 0; r < 3; r++) {
    for (int c = 0; c < 4; c++) {
      rows[r * 4 + c] = double(basis[c][r]);
    }
  }
  if (!kept_equals(ob, rows)) {
    keep_rows(ob, rows, float4x4(basis));
  }
  return true;
}

}  // namespace blender
