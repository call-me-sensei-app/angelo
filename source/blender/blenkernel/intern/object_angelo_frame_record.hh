/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Angelo: the Detail Kit's frame record as Blender keeps it beside the frames it writes (object_angelo_frame.cc,
 * doc/angelo/detail_kit.rst "Native frame"). One schema, read and written whole and validated on both sides
 * (detail_frame_record.parse is the add-on's reader). Internal to blenkernel.
 */

#include <optional>
#include <string>

#include "BLI_math_matrix_types.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_span.hh"
#include "BLI_vector.hh"

#include "RNA_types.hh"

struct IDProperty;
struct ModifierData;
struct Object;

namespace blender::bke::angelo_frame {

/** The schema's version ("r"). A record without it, or with another, is not read: the add-on keeps the live frames
 * and writes a new one (no frame is reset from a record it cannot read). */
constexpr int RECORD_VERSION = 2;

/** What a modifier's frame inputs are: not a panels modifier, a panels modifier whose axis inputs are generated
 * constant float vectors (usable), or one whose inputs are missing or read from an attribute (unusable). */
enum class InputState { None, Usable, Unusable };
/** The three axis inputs of \a md on \a ob, filled when usable. */
InputState frame_inputs(Object &ob, ModifierData &md, PointerRNA r_inputs[3]);
float3x3 frame_get(PointerRNA inputs[3]);
void frame_set(PointerRNA inputs[3], const float3x3 &frame);

/** detail_frame_record.sample_indices. */
Vector<int> sample_indices(int count);

/** What a record was taken against: the object's own matrix, its mesh (full name, as `ID.name_full`), its vertex
 * count and the sampled positions. */
struct Observation {
  double4x4 basis = double4x4::identity();
  std::string mesh;
  int64_t count = 0;
  Vector<double3> samples;
};

/** One panels modifier's entry: its axes (columns), or pending (its group was assigned where no placement could be
 * resolved: the add-on or the next Apply Modifier places it), with its own observation when it was written at a
 * state the record's observation does not describe (a copy made before the add-on saw an earlier change). */
struct Entry {
  std::optional<double3x3> axes;
  bool pending = false;
  std::optional<Observation> own;
};

struct Record {
  /** nullopt when the saved observation is unreadable: entries are still read (their frames kept). */
  std::optional<Observation> observation;
  Vector<std::pair<int, Entry>> entries;
  /** Every saved entry was read (none unreadable or repeated). */
  bool whole = true;

  Entry *find(int uid);
};

/** The object's record, or nullopt when it has none or it cannot be read as a whole: not a UTF-8 string property
 * (a byte-valued one included), not JSON, or another schema version. */
std::optional<Record> record_read(const Object &ob);
/** The record property's text (a UTF-8 string within the size limit), and reading a record from such text. */
std::optional<std::string> record_text(const Object &ob);
std::optional<Record> record_parse(const std::string &text);
/** \a ob's mesh's full name, as `ID.name_full`. */
std::string mesh_name(const Object &ob);
void record_write(Object &ob, const Record &record);

/** The kept matrix property (#BKE_OBJECT_ANGELO_FRAME_BASIS, 12 finite numbers), and writing it. */
std::optional<double4x4> kept_basis(const Object &ob);
void write_basis(Object &ob, const double4x4 &basis);

/** The object's state now. */
Observation observe(const Object &ob);

/** Whether \a observation still describes \a ob's mesh: same mesh, count and sampled positions, exactly (both are
 * the floats the mesh holds, written as doubles). */
bool observation_matches_mesh(const Observation &observation, const Object &ob);

/** Whether \a ob's record exists and its observation describes the mesh now (nothing unseen happened to it). */
bool record_settled(const Object &ob);

/** The record after \a change (mesh space) moved into the mesh, the object's matrix compensated: each entry in
 * \a written takes the axes its sockets were given (others, such as a modifier whose inputs are unusable, keep theirs).
 * A \a settled record (its samples matched the mesh before the change) is observed afresh; otherwise its observation
 * moves by the change, so an earlier unseen change still shows. An entry's own observation always moves. An object
 * without a readable record is left alone. */
void record_transform(Object &ob,
                      const double4x4 &change,
                      bool settled,
                      Span<std::pair<int, float3x3>> written);

/** The entry of modifier \a uid set to \a axes at the object's state now; a record is made when missing. */
void record_set_entry(Object &ob, int uid, const float3x3 &axes);
/** The entry of modifier \a uid marked pending (no axes yet). */
void record_set_pending(Object &ob, int uid);
/** The entry of modifier \a uid removed (the modifier was removed or given another group). */
void record_drop_entry(Object &ob, int uid);
/** The entry of modifier \a from_uid given to \a to_uid as well, when the record has one. */
void record_copy_entry(Object &ob, int from_uid, int to_uid);
/** Whether modifier \a uid's entry is pending. */
bool record_entry_pending(const Object &ob, int uid);

/** The record and kept matrix properties at the start of a modal operation (copied whatever they hold), to restore
 * before each of its steps. */
struct Snapshot {
  IDProperty *record = nullptr;
  IDProperty *basis = nullptr;

  Snapshot() = default;
  Snapshot(const Snapshot &) = delete;
  Snapshot &operator=(const Snapshot &) = delete;
  Snapshot(Snapshot &&other) noexcept : record(other.record), basis(other.basis)
  {
    other.record = nullptr;
    other.basis = nullptr;
  }
  Snapshot &operator=(Snapshot &&other) noexcept;
  ~Snapshot();
};

Snapshot record_snapshot(const Object &ob);
void record_restore(Object &ob, const Snapshot &snapshot);

}  // namespace blender::bke::angelo_frame
