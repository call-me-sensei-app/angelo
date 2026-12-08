/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Angelo: edits of one entry of the Detail Kit's frame record (doc/angelo/detail_kit.rst, "Native frame") and the
 * snapshot a modal operation restores before each step. The schema is object_angelo_frame_record.cc's.
 */

#include <optional>

#include "BKE_idprop.hh"
#include "BKE_object_angelo_frame.hh"

#include "DNA_ID.h"
#include "DNA_object_types.h"

#include "object_angelo_frame_record.hh"

namespace blender::bke::angelo_frame {

/** The object's record, or a new one observed now (with no entries) when it has none readable. */
static Record record_or_new(Object &ob, bool &r_new)
{
  std::optional<Record> record = record_read(ob);
  r_new = !record.has_value();
  if (!record) {
    record = Record();
    record->observation = observe(ob);
  }
  return std::move(*record);
}

static void finish(Object &ob, const Record &record, const bool made)
{
  record_write(ob, record);
  if (made || !kept_basis(ob)) {
    write_basis(ob, record.observation ? record.observation->basis : observe(ob).basis);
  }
}

static void put(Record &record, const int uid, Entry entry)
{
  if (Entry *existing = record.find(uid)) {
    *existing = std::move(entry);
  }
  else {
    record.entries.append({uid, std::move(entry)});
  }
}

void record_set_entry(Object &ob, const int uid, const float3x3 &axes)
{
  bool made = false;
  Record record = record_or_new(ob, made);
  Entry entry;
  entry.axes = double3x3(axes);
  if (!(record.observation && observation_matches_mesh(*record.observation, ob))) {
    /* Written at a state the record does not describe: the entry keeps its own, so an earlier change the add-on
     * has not seen is never applied to it. */
    entry.own = observe(ob);
  }
  put(record, uid, std::move(entry));
  finish(ob, record, made);
}

void record_set_pending(Object &ob, const int uid)
{
  bool made = false;
  Record record = record_or_new(ob, made);
  Entry entry;
  entry.pending = true;
  put(record, uid, std::move(entry));
  finish(ob, record, made);
}

void record_drop_entry(Object &ob, const int uid)
{
  std::optional<Record> record = record_read(ob);
  if (!record || record->find(uid) == nullptr) {
    return;
  }
  record->entries.remove_if([&](const std::pair<int, Entry> &item) { return item.first == uid; });
  record_write(ob, *record);
}

void record_copy_entry(Object &ob, const int from_uid, const int to_uid)
{
  std::optional<Record> record = record_read(ob);
  const Entry *source = record ? record->find(from_uid) : nullptr;
  if (source == nullptr) {
    return; /* The source was not recorded: the add-on keeps both as it finds them. */
  }
  Entry copy = *source;
  put(*record, to_uid, std::move(copy));
  record_write(ob, *record);
}

bool record_entry_pending(const Object &ob, const int uid)
{
  std::optional<Record> record = record_read(ob);
  const Entry *entry = record ? record->find(uid) : nullptr;
  return entry != nullptr && entry->pending;
}

static IDProperty *copy_of(const Object &ob, const char *name)
{
  const IDProperty *stored = ob.id.properties ? IDP_GetPropertyFromGroup(ob.id.properties, name) : nullptr;
  return stored ? IDP_CopyProperty(stored) : nullptr;
}

Snapshot record_snapshot(const Object &ob)
{
  Snapshot snapshot;
  snapshot.record = copy_of(ob, BKE_OBJECT_ANGELO_FRAME_RECORD);
  snapshot.basis = copy_of(ob, BKE_OBJECT_ANGELO_FRAME_BASIS);
  return snapshot;
}

void record_restore(Object &ob, const Snapshot &snapshot)
{
  IDProperty *group = IDP_EnsureProperties(&ob.id);
  for (const char *name : {BKE_OBJECT_ANGELO_FRAME_RECORD, BKE_OBJECT_ANGELO_FRAME_BASIS}) {
    if (IDProperty *old = IDP_GetPropertyFromGroup(group, name)) {
      IDP_FreeFromGroup(group, old);
    }
  }
  for (const IDProperty *saved : {snapshot.record, snapshot.basis}) {
    if (saved) {
      IDP_AddToGroup(group, IDP_CopyProperty(saved));
    }
  }
}

Snapshot &Snapshot::operator=(Snapshot &&other) noexcept
{
  if (this != &other) {
    for (IDProperty *owned : {record, basis}) {
      if (owned) {
        IDP_FreeProperty(owned);
      }
    }
    record = other.record;
    basis = other.basis;
    other.record = nullptr;
    other.basis = nullptr;
  }
  return *this;
}

Snapshot::~Snapshot()
{
  for (IDProperty *owned : {record, basis}) {
    if (owned) {
      IDP_FreeProperty(owned);
    }
  }
}

}  // namespace blender::bke::angelo_frame
