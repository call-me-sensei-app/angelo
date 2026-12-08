/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Angelo: the Detail Kit's frame record kept by Blender alongside the frame it writes (doc/angelo/detail_kit.rst,
 * "Native frame"). The add-on keeps, per holder, the object's own matrix, a few mesh positions and each panels
 * modifier's axes as it last saw them (the JSON object ID property #BKE_OBJECT_ANGELO_FRAME_RECORD, and the kept
 * matrix #BKE_OBJECT_ANGELO_FRAME_BASIS). When Blender changes a frame itself it changes the record the same way, so
 * the add-on finds the two consistent. The record is read as a whole into #Record and validated (a byte-valued or
 * malformed property is no record), and written whole; detail_frame_record.parse reads the same schema.
 */

#include <cmath>
#include <cstring>
#include <optional>
#include <sstream>
#include <string>

#include "BLI_math_matrix.hh"
#include "BLI_serialize.hh"
#include "BLI_string_ref.hh"
#include "BLI_utildefines.hh"

#include "BKE_idprop.hh"
#include "BKE_lib_id.hh"
#include "BKE_object.hh"
#include "BKE_object_angelo_frame.hh"

#include "DNA_ID.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"

#include "object_angelo_frame_record.hh"

namespace blender::bke::angelo_frame {

using namespace io::serialize;

/** Larger saved text is no record of ours (one record holds a few hundred numbers per modifier). */
static constexpr size_t RECORD_MAX_BYTES = size_t(4) << 20;

Entry *Record::find(const int uid)
{
  for (std::pair<int, Entry> &item : entries) {
    if (item.first == uid) {
      return &item.second;
    }
  }
  return nullptr;
}

/** A UTF-8 string property's text within its stored length; never a byte array, which has no terminator. */
static std::optional<std::string> idp_text(const Object &ob, const char *name)
{
  const IDProperty *property = ob.id.properties ? IDP_GetPropertyFromGroup(ob.id.properties, name) : nullptr;
  if (property == nullptr || property->type != IDP_STRING || property->subtype != IDP_STRING_SUB_UTF8 ||
      property->len <= 0 || size_t(property->len) > RECORD_MAX_BYTES)
  {
    return std::nullopt;
  }
  const char *data = IDP_string_get(property);
  if (data == nullptr) {
    return std::nullopt;
  }
  return std::string(data, strnlen(data, size_t(property->len)));
}

static std::optional<double> number(const Value &value)
{
  if (const DoubleValue *as_double = value.as_double_value()) {
    return as_double->value();
  }
  if (const IntValue *as_int = value.as_int_value()) {
    return double(as_int->value());
  }
  return std::nullopt;
}

/** A rows x columns array of finite numbers, row-major, or nullopt. */
static std::optional<Vector<double>> numbers(const Value *value, const int64_t rows, const int columns)
{
  const ArrayValue *outer = value ? value->as_array_value() : nullptr;
  if (outer == nullptr || int64_t(outer->elements().size()) != rows) {
    return std::nullopt;
  }
  Vector<double> result;
  for (const std::shared_ptr<Value> &row : outer->elements()) {
    const ArrayValue *inner = row->as_array_value();
    if (inner == nullptr || int(inner->elements().size()) != columns) {
      return std::nullopt;
    }
    for (const std::shared_ptr<Value> &item : inner->elements()) {
      const std::optional<double> v = number(*item);
      if (!v || !std::isfinite(*v)) {
        return std::nullopt;
      }
      result.append(*v);
    }
  }
  return result;
}

static const Value *field(const DictionaryValue &dict, const StringRef key)
{
  const std::shared_ptr<Value> *found = dict.lookup(key);
  return found ? found->get() : nullptr;
}

Vector<int> sample_indices(const int count)
{
  /* detail_frame_record.sample_indices: up to eight vertices spread over the index range, sorted, no repeats. */
  Vector<int> indices;
  if (count <= 0) {
    return indices;
  }
  for (int i = 0; i < 8; i++) {
    const int index = int((int64_t(count - 1) * i) / 7);
    if (indices.is_empty() || indices.last() != index) {
      indices.append(index);
    }
  }
  return indices;
}

static std::optional<Observation> read_observation(const DictionaryValue &dict)
{
  const std::optional<Vector<double>> b = numbers(field(dict, "b"), 4, 4);
  const Value *m = field(dict, "m");
  const Value *n = field(dict, "n");
  if (!b || m == nullptr || m->as_string_value() == nullptr || n == nullptr || n->as_int_value() == nullptr) {
    return std::nullopt;
  }
  const int64_t count = n->as_int_value()->value();
  if (count < 0 || count > int64_t(INT32_MAX)) {
    return std::nullopt;
  }
  const std::optional<Vector<double>> v = numbers(field(dict, "v"), sample_indices(int(count)).size(), 3);
  if (!v) {
    return std::nullopt;
  }
  Observation observation;
  for (int r = 0; r < 4; r++) {
    for (int c = 0; c < 4; c++) {
      observation.basis[c][r] = (*b)[r * 4 + c];
    }
  }
  observation.mesh = m->as_string_value()->value();
  observation.count = count;
  for (int64_t i = 0; i + 2 < v->size(); i += 3) {
    observation.samples.append(double3((*v)[i], (*v)[i + 1], (*v)[i + 2]));
  }
  return observation;
}

static std::optional<Entry> read_entry(const Value &value)
{
  const DictionaryValue *dict = value.as_dictionary_value();
  if (dict == nullptr) {
    return std::nullopt;
  }
  Entry entry;
  if (const Value *p = field(*dict, "p")) {
    const BooleanValue *flag = p->as_boolean_value();
    if (flag == nullptr || !flag->value()) {
      return std::nullopt;
    }
    entry.pending = true;
  }
  else {
    const std::optional<Vector<double>> a = numbers(field(*dict, "a"), 3, 3);
    if (!a) {
      return std::nullopt;
    }
    double3x3 axes;
    for (int r = 0; r < 3; r++) {
      for (int c = 0; c < 3; c++) {
        axes[c][r] = (*a)[r * 3 + c];
      }
    }
    entry.axes = axes;
  }
  if (const Value *s = field(*dict, "s")) {
    const DictionaryValue *own = s->as_dictionary_value();
    entry.own = own ? read_observation(*own) : std::nullopt;
    if (!entry.own) {
      return std::nullopt; /* An entry whose own state is unreadable cannot be followed: no entry (kept live). */
    }
  }
  return entry;
}

static std::optional<int> read_uid(const std::string &key)
{
  if (key.empty() || key.size() > 11) {
    return std::nullopt;
  }
  const bool negative = key[0] == '-';
  const size_t first = negative ? 1 : 0;
  /* Canonical decimal only, as Python's str(int) writes it: no sign alone, no leading zero, no "-0". */
  if (key.size() == first || (key[first] == '0' && (key.size() > first + 1 || negative))) {
    return std::nullopt;
  }
  int64_t value = 0;
  for (size_t i = negative ? 1 : 0; i < key.size(); i++) {
    if (key[i] < '0' || key[i] > '9') {
      return std::nullopt;
    }
    value = value * 10 + (key[i] - '0');
  }
  value = negative ? -value : value;
  if (value < INT32_MIN || value > INT32_MAX) {
    return std::nullopt;
  }
  return int(value);
}

std::optional<std::string> record_text(const Object &ob)
{
  return idp_text(ob, BKE_OBJECT_ANGELO_FRAME_RECORD);
}

std::optional<Record> record_read(const Object &ob)
{
  const std::optional<std::string> text = record_text(ob);
  return text ? record_parse(*text) : std::nullopt;
}

std::optional<Record> record_parse(const std::string &text)
{
  std::istringstream stream(text);
  JsonFormatter json;
  std::unique_ptr<Value> value = json.deserialize(stream);
  const DictionaryValue *dict = value ? value->as_dictionary_value() : nullptr;
  if (dict == nullptr || !(stream >> std::ws).eof()) {
    return std::nullopt; /* Not one complete JSON object (json.loads refuses trailing text too). */
  }
  const Value *version = field(*dict, "r");
  if (version == nullptr || version->as_int_value() == nullptr ||
      version->as_int_value()->value() != RECORD_VERSION)
  {
    return std::nullopt;
  }
  const Value *mods = field(*dict, "mods");
  const DictionaryValue *entries = mods ? mods->as_dictionary_value() : nullptr;
  if (entries == nullptr) {
    return std::nullopt;
  }
  Record record;
  record.observation = read_observation(*dict);
  for (const DictionaryValue::Item &item : entries->elements()) {
    const std::optional<int> uid = read_uid(item.first);
    std::optional<Entry> entry = uid ? read_entry(*item.second) : std::nullopt;
    if (entry && record.find(*uid) == nullptr) {
      record.entries.append({*uid, std::move(*entry)});
    }
  }
  /* detail_frame_record.parse's "whole": every entry read (a repeated key reads as not whole, never as whole). */
  record.whole = record.entries.size() == entries->elements().size();
  return record;
}

static std::shared_ptr<ArrayValue> rows_value(const Span<double> values, const int rows, const int columns)
{
  auto outer = std::make_shared<ArrayValue>();
  for (int r = 0; r < rows; r++) {
    std::shared_ptr<ArrayValue> inner = outer->append_array();
    for (int c = 0; c < columns; c++) {
      inner->append_double(values[r * columns + c]);
    }
  }
  return outer;
}

static void write_observation(DictionaryValue &dict, const Observation &observation)
{
  Vector<double> b;
  for (int r = 0; r < 4; r++) {
    for (int c = 0; c < 4; c++) {
      b.append(observation.basis[c][r]);
    }
  }
  Vector<double> v;
  for (const double3 &p : observation.samples) {
    v.extend({p.x, p.y, p.z});
  }
  dict.append("b", rows_value(b, 4, 4));
  dict.append_str("m", observation.mesh);
  dict.append_int("n", observation.count);
  dict.append("v", rows_value(v, int(observation.samples.size()), 3));
}

static void replace_property(Object &ob, IDProperty *property)
{
  IDProperty *group = IDP_EnsureProperties(&ob.id);
  if (IDProperty *old = IDP_GetPropertyFromGroup(group, property->name)) {
    IDP_FreeFromGroup(group, old);
  }
  IDP_AddToGroup(group, property);
}

void record_write(Object &ob, const Record &record)
{
  DictionaryValue dict;
  dict.append_int("r", RECORD_VERSION);
  /* An unreadable observation is replaced by the state now: nothing older can be followed from it. */
  write_observation(dict, record.observation ? *record.observation : observe(ob));
  std::shared_ptr<DictionaryValue> mods = dict.append_dict("mods");
  for (const std::pair<int, Entry> &item : record.entries) {
    std::shared_ptr<DictionaryValue> entry = mods->append_dict(std::to_string(item.first));
    if (item.second.pending || !item.second.axes) {
      entry->append_bool("p", true);
    }
    else {
      Vector<double> a;
      for (int r = 0; r < 3; r++) {
        for (int c = 0; c < 3; c++) {
          a.append((*item.second.axes)[c][r]);
        }
      }
      entry->append("a", rows_value(a, 3, 3));
    }
    if (item.second.own) {
      write_observation(*entry->append_dict("s"), *item.second.own);
    }
  }
  std::ostringstream stream;
  JsonFormatter json;
  json.serialize(stream, dict);
  replace_property(ob, bke::idprop::create(BKE_OBJECT_ANGELO_FRAME_RECORD, stream.str()).release());
}

void write_basis(Object &ob, const double4x4 &basis)
{
  double rows[12];
  for (int r = 0; r < 3; r++) {
    for (int c = 0; c < 4; c++) {
      rows[r * 4 + c] = basis[c][r];
    }
  }
  replace_property(ob, bke::idprop::create(BKE_OBJECT_ANGELO_FRAME_BASIS, Span<double>(rows, 12)).release());
}

/** The kept matrix (#BKE_OBJECT_ANGELO_FRAME_BASIS, 12 finite numbers), else nullopt. */
std::optional<double4x4> kept_basis(const Object &ob)
{
  const IDProperty *stored = ob.id.properties ?
                                 IDP_GetPropertyFromGroup(ob.id.properties, BKE_OBJECT_ANGELO_FRAME_BASIS) :
                                 nullptr;
  if (stored == nullptr || stored->type != IDP_ARRAY || stored->len != 12 ||
      !ELEM(stored->subtype, IDP_FLOAT, IDP_DOUBLE))
  {
    return std::nullopt;
  }
  double4x4 m = double4x4::identity();
  for (int r = 0; r < 3; r++) {
    for (int c = 0; c < 4; c++) {
      const int i = r * 4 + c;
      m[c][r] = stored->subtype == IDP_DOUBLE ? IDP_array_double_get(stored)[i] :
                                                double(IDP_array_float_get(stored)[i]);
      if (!std::isfinite(m[c][r])) {
        return std::nullopt;
      }
    }
  }
  return m;
}

std::string mesh_name(const Object &ob)
{
  char name[MAX_ID_FULL_NAME];
  BKE_id_full_name_get(name, static_cast<const ID *>(ob.data), 0); /* As `ID.name_full`. */
  return name;
}

Observation observe(const Object &ob)
{
  float basis[4][4];
  BKE_object_to_mat4(&ob, basis);
  const Mesh &mesh = *id_cast<const Mesh *>(ob.data);
  const Span<float3> positions = mesh.vert_positions();
  Observation observation;
  observation.basis = double4x4(float4x4(basis));
  observation.mesh = mesh_name(ob);
  observation.count = positions.size();
  for (const int index : sample_indices(int(positions.size()))) {
    observation.samples.append(double3(positions[index]));
  }
  return observation;
}

bool observation_matches_mesh(const Observation &observation, const Object &ob)
{
  const Mesh &mesh = *id_cast<const Mesh *>(ob.data);
  const Span<float3> positions = mesh.vert_positions();
  if (observation.count != positions.size() || observation.mesh != mesh_name(ob)) {
    return false;
  }
  const Vector<int> indices = sample_indices(int(positions.size()));
  if (indices.size() != observation.samples.size()) {
    return false;
  }
  for (const int i : indices.index_range()) {
    if (observation.samples[i] != double3(positions[indices[i]])) {
      return false;
    }
  }
  return true;
}

bool record_settled(const Object &ob)
{
  const std::optional<Record> record = record_read(ob);
  return record && record->observation && observation_matches_mesh(*record->observation, ob);
}

static void move_observation(Observation &observation, const double4x4 &change, const double4x4 &inverse)
{
  observation.basis = observation.basis * inverse;
  for (double3 &p : observation.samples) {
    p = math::transform_point(change, p);
  }
}

void record_transform(Object &ob,
                      const double4x4 &change,
                      const bool settled,
                      const Span<std::pair<int, float3x3>> written)
{
  std::optional<Record> record = record_read(ob);
  if (!record) {
    return; /* No readable record: the add-on records the live frames as it finds them. */
  }
  const double4x4 inverse = math::invert(change);
  for (std::pair<int, Entry> &item : record->entries) {
    for (const std::pair<int, float3x3> &frame : written) {
      if (frame.first == item.first && item.second.axes) {
        item.second.axes = double3x3(frame.second); /* Exactly the floats the sockets now hold. */
      }
    }
    if (item.second.own) {
      move_observation(*item.second.own, change, inverse);
    }
  }
  if (settled || !record->observation) {
    record->observation = observe(ob);
    write_basis(ob, record->observation->basis);
  }
  else {
    /* The kept matrix (or, without one, the observation's own) before the change, moved once. */
    const double4x4 before = kept_basis(ob).value_or(record->observation->basis);
    move_observation(*record->observation, change, inverse);
    write_basis(ob, before * inverse);
  }
  record_write(ob, *record);
}

}  // namespace blender::bke::angelo_frame
