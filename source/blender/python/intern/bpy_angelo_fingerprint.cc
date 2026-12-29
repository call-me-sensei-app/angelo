/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Native C++ XXH3-128 exact fingerprinting and `users_collection` lookup
 * (`_bpy._angelo_fingerprint`, consumed by `native_fingerprint.py` with full Python fallback).
 *
 * Eliminates Python per-element wrapper allocation, dict/JSON construction, and multi-pass
 * hashing on hot observation/verification paths:
 * - `collection_memberships(wanted_uids, max_links=-1, timeout_s=-1.0)`: single C++ scan over
 *   `Main::collections` and each scene's `master_collection` (snapshotting links before wrapping
 *   any Python objects so reentrant callbacks cannot invalidate Main iteration), matching
 *   `Object.users_collection` order.
 * - `transform_digest(obj)`: exact XXH3-128 over all `Object` transform fields with `-0.0f`
 *   canonicalization and finite-float validation.
 * - `mesh_digest(obj, max_bytes=-1, max_elements=-1, timeout_s=-1.0)`: exact XXH3-128 directly
 *   over `Mesh` spans (`vert_positions`, `edges`, `face_offsets`, `corner_verts`, `corner_edges`,
 *   `deform_verts`, UV pins, stored attributes, and shape keys) with C++ budget & deadline checks.
 * - `material_nodes_digest(material, max_list=4096, max_items=-1, timeout_s=-1.0)`: exact XXH3-128
 *   over `Material` settings and callback-free native `ShaderNodeTree` graphs.
 *
 * Main thread only. All inputs are strictly validated via `BPy_StructRNA` + `pyrna_struct_validity_check`
 * and evaluated IDs are rejected.
 */

#include <Python.h>

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <limits>
#include <list>
#include <memory>
#include <string>
#include <type_traits>
#include <unordered_map>
#include <unordered_set>
#include <utility>

#include <xxhash.h>

#include "MEM_guardedalloc.h"

#include "BLI_function_ref.hh"
#include "BLI_generic_array.hh"
#include "BLI_implicit_sharing_ptr.hh"
#include "BLI_listbase_iterator.hh"
#include "BLI_map.hh"
#include "BLI_math_color_c.hh"
#include "BLI_math_matrix_types.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_memory_utils.hh"
#include "BLI_set.hh"
#include "BLI_string_ref.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"
#include "BLI_vector_set.hh"

#include "BKE_attribute.h"
#include "BKE_attribute.hh"
#include "BKE_attribute_storage.hh"
#include "BKE_collection.hh"
#include "BKE_global.hh"
#include "BKE_idprop.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BKE_main.hh"
#include "BKE_material.hh"
#include "BKE_mesh.hh"
#include "BKE_mesh_types.hh"
#include "BKE_node_runtime.hh"

#include "DEG_depsgraph_query.hh"

#include "DNA_ID.h"
#include "DNA_collection_types.h"
#include "DNA_colorband_types.h"
#include "DNA_customdata_types.h"
#include "DNA_image_types.h"
#include "DNA_curve_types.h"
#include "DNA_key_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_meshdata_types.h"
#include "DNA_node_tree_interface_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_packedFile_types.h"
#include "DNA_scene_types.h"
#include "DNA_texture_types.h"

#include "IMB_colormanagement.hh"

#include "RE_engine.h"

#include "RNA_access.hh"
#include "RNA_define.hh"
#include "RNA_prototypes.hh"
#include "RNA_types.hh"

#include "intern/rna_internal_types.hh"

#include "bpy_angelo_settings_storage.hh"
#include "bpy_angelo_fingerprint.hh"
#include "bpy_angelo_fingerprint_wrapper.hh"
#include "bpy_props.hh"
#include "bpy_rna.hh"

namespace blender {

bool BPY_angelo_fingerprint_native_rna_field(const StructRNA *type, PropertyRNA *prop)
{
  return type != nullptr && (type->flag & STRUCT_RUNTIME) == 0 && !RNA_property_is_idprop(prop) &&
         !RNA_property_is_runtime(prop) && RNA_property_py_data_get(prop) == nullptr &&
         (RNA_property_flag(prop) & PROP_IDPROPERTY) == 0;
}

static bool skip_storage_less_python_getter(PropertyRNA *prop)
{
  return BPY_rna_property_has_python_getter(prop) &&
         (RNA_property_flag(prop) & PROP_IDPROPERTY) == 0;
}

static const ID *fingerprint_original_id(const ID *id)
{
  return id != nullptr ? DEG_get_original_id(id) : nullptr;
}

static bool fingerprint_require_main_thread()
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Native fingerprinting requires Blender's main thread");
    return false;
  }
  return true;
}

/**
 * Strictly validate that `py_obj` is a live, original (non-evaluated) `BPy_StructRNA` wrapper
 * owning an ID of `expected_srna` / `expected_id_type`. Preserves `ReferenceError` on freed
 * wrappers and never trusts arbitrary Python objects or `as_pointer()` methods.
 */
template<typename T>
static const T *validated_original_id(PyObject *py_obj,
                                      const StructRNA *expected_srna,
                                      const ID_Type expected_id_type,
                                      const char *expected_name)
{
  if (!BPy_StructRNA_Check(py_obj)) {
    PyErr_Format(PyExc_TypeError, "Expected a Blender %s", expected_name);
    return nullptr;
  }
  BPy_StructRNA *pyrna = reinterpret_cast<BPy_StructRNA *>(py_obj);
  if (pyrna_struct_validity_check(pyrna) == -1) {
    /* Preserves Blender's ReferenceError on freed StructRNA wrappers. */
    return nullptr;
  }
  if (!pyrna->ptr.has_value()) {
    PyErr_Format(PyExc_TypeError, "Expected a live Blender %s", expected_name);
    return nullptr;
  }
  const PointerRNA &ptr = *pyrna->ptr;
  if (ptr.type == nullptr || ptr.data == nullptr || !RNA_struct_is_a(ptr.type, expected_srna)) {
    PyErr_Format(PyExc_TypeError, "Expected a Blender %s", expected_name);
    return nullptr;
  }
  const ID *id = ptr.owner_id;
  if (id == nullptr || ptr.data != id || GS(id->name) != expected_id_type) {
    PyErr_Format(PyExc_TypeError, "Expected an owning Blender %s ID", expected_name);
    return nullptr;
  }
  if ((id->tag & ID_TAG_COPIED_ON_EVAL) != 0 || DEG_is_evaluated_id(id)) {
    PyErr_Format(PyExc_TypeError,
                 "Evaluated %s IDs cannot provide an original revision",
                 expected_name);
    return nullptr;
  }
  return static_cast<const T *>(ptr.data);
}

/* -------------------------------------------------------------------- */
/** \name Native Budget & Deadline Guard
 * \{ */

struct NativeBudget {
  int64_t max_bytes = -1;
  int64_t max_elements = -1;
  int64_t max_items = -1;
  int64_t used_bytes = 0;
  int64_t used_elements = 0;
  int64_t used_items = 0;
  mutable uint32_t clock_ticks = 0;
  bool has_deadline = false;
  std::chrono::steady_clock::time_point deadline{};

  void set_timeout(const double timeout_s)
  {
    if (timeout_s >= 0.0 && std::isfinite(timeout_s)) {
      has_deadline = true;
      const auto dur = std::chrono::duration_cast<std::chrono::steady_clock::duration>(
          std::chrono::duration<double>(timeout_s));
      deadline = std::chrono::steady_clock::now() + dur;
    }
  }

  bool expired() const
  {
    return has_deadline && std::chrono::steady_clock::now() > deadline;
  }

  bool check_time(const bool force = true) const
  {
    if (!has_deadline) {
      return true;
    }
    if (!force && ((clock_ticks++ & 31u) != 0u)) {
      return true;
    }
    if (std::chrono::steady_clock::now() > deadline) {
      PyErr_SetString(PyExc_TimeoutError, "deadline");
      return false;
    }
    return true;
  }

  bool charge_bytes(const int64_t bytes)
  {
    if (bytes < 0) {
      PyErr_SetString(PyExc_OverflowError, "budget");
      return false;
    }
    if (max_bytes >= 0 && (bytes > max_bytes || used_bytes > max_bytes - bytes)) {
      PyErr_SetString(PyExc_OverflowError, "budget");
      return false;
    }
    used_bytes += bytes;
    return check_time(bytes >= 65536);
  }

  bool charge_elements(const int64_t elements)
  {
    if (elements < 0) {
      PyErr_SetString(PyExc_OverflowError, "budget");
      return false;
    }
    if (max_elements >= 0 && (elements > max_elements || used_elements > max_elements - elements)) {
      PyErr_SetString(PyExc_OverflowError, "budget");
      return false;
    }
    used_elements += elements;
    return check_time(elements >= 4096);
  }

  bool charge_items(const int64_t items)
  {
    if (items < 0) {
      PyErr_SetString(PyExc_OverflowError, "budget");
      return false;
    }
    if (max_items >= 0 && (items > max_items || used_items > max_items - items)) {
      PyErr_SetString(PyExc_OverflowError, "budget");
      return false;
    }
    used_items += items;
    return check_time(items >= 256);
  }
};

/** \} */

/* -------------------------------------------------------------------- */
/** \name XXH3-128 Streaming Hasher
 * \{ */

class ExactHasher {
  XXH3_state_t *state_ = nullptr;

 public:
  ExactHasher() : state_(XXH3_createState())
  {
    if (state_ != nullptr) {
      XXH3_128bits_reset(state_);
    }
  }

  ~ExactHasher()
  {
    if (state_ != nullptr) {
      XXH3_freeState(state_);
    }
  }

  ExactHasher(const ExactHasher &) = delete;
  ExactHasher &operator=(const ExactHasher &) = delete;

  bool ok() const
  {
    return state_ != nullptr;
  }

  void update(const void *data, const size_t size)
  {
    if (size > 0) {
      XXH3_128bits_update(state_, data, size);
    }
  }

  template<typename T> void update_pod(const T &value)
  {
    XXH3_128bits_update(state_, &value, sizeof(T));
  }

  void update_str(const StringRef str)
  {
    const uint32_t len = uint32_t(str.size());
    update_pod(len);
    update(str.data(), size_t(len));
  }

  bool update_float(float value, const bool keep_signed_zero = false)
  {
    if (!std::isfinite(value)) {
      return false;
    }
    if (!keep_signed_zero && value == 0.0f) {
      value = 0.0f;
    }
    update_pod(value);
    return true;
  }

  bool update_double(double value, const bool keep_signed_zero = false)
  {
    if (!std::isfinite(value)) {
      return false;
    }
    if (!keep_signed_zero && value == 0.0) {
      value = 0.0;
    }
    update_pod(value);
    return true;
  }

  enum class FloatStatus { Ok, NonFinite, Expired };

  /** GIL-free chunked finite check + `-0.0f` canonicalization over contiguous floats. */
  template<bool KeepSignedZero>
  FloatStatus update_floats_status_impl(const float *data,
                                        const size_t count,
                                        const NativeBudget *budget = nullptr)
  {
    static constexpr size_t kChunkFloats = 65536;
    size_t offset = 0;
    while (offset < count) {
      if (budget != nullptr && offset > 0 && budget->expired()) {
        return FloatStatus::Expired;
      }
      const size_t span = std::min<size_t>(count - offset, kChunkFloats);
      const float *ptr = data + offset;
      bool has_neg_zero = false;
      for (size_t i = 0; i < span; i++) {
        const float v = ptr[i];
        if (!std::isfinite(v)) {
          return FloatStatus::NonFinite;
        }
        if constexpr (!KeepSignedZero) {
          if (v == 0.0f && std::signbit(v)) {
            has_neg_zero = true;
          }
        }
      }
      if constexpr (!KeepSignedZero) {
        if (!has_neg_zero) {
          update(ptr, span * sizeof(float));
        }
        else {
          float norm[256];
          size_t pos = 0;
          while (pos < span) {
            const size_t n = std::min<size_t>(span - pos, 256);
            for (size_t i = 0; i < n; i++) {
              const float v = ptr[pos + i];
              norm[i] = (v == 0.0f) ? 0.0f : v;
            }
            update(norm, n * sizeof(float));
            pos += n;
          }
        }
      }
      else {
        update(ptr, span * sizeof(float));
      }
      offset += span;
    }
    return FloatStatus::Ok;
  }

  FloatStatus update_floats_status(const float *data,
                                   const size_t count,
                                   const NativeBudget *budget = nullptr,
                                   const bool keep_signed_zero = false)
  {
    return keep_signed_zero ? update_floats_status_impl<true>(data, count, budget) :
                              update_floats_status_impl<false>(data, count, budget);
  }

  /** Fast chunked finite check + `-0.0f` canonicalization over contiguous floats. */
  bool update_floats(const float *data,
                     const size_t count,
                     const NativeBudget *budget = nullptr,
                     const bool keep_signed_zero = false)
  {
    const FloatStatus status = update_floats_status(data, count, budget, keep_signed_zero);
    if (status == FloatStatus::NonFinite) {
      PyErr_SetString(PyExc_ValueError, "non_finite");
      return false;
    }
    if (status == FloatStatus::Expired) {
      PyErr_SetString(PyExc_TimeoutError, "deadline");
      return false;
    }
    return true;
  }

  PyObject *hexdigest_py() const
  {
    const XXH128_hash_t hash = digest();
    XXH128_canonical_t canonical;
    XXH128_canonicalFromHash(&canonical, hash);
    static constexpr char kHex[] = "0123456789abcdef";
    char hex[32];
    for (int i = 0; i < 16; i++) {
      const uint8_t byte = canonical.digest[i];
      hex[i * 2] = kHex[byte >> 4];
      hex[i * 2 + 1] = kHex[byte & 0x0f];
    }
    return PyUnicode_FromStringAndSize(hex, 32);
  }

  XXH128_hash_t digest() const
  {
    return XXH3_128bits_digest(state_);
  }
};

/** \} */

/* -------------------------------------------------------------------- */
/** \name Collection Memberships Lookup
 * \{ */

struct CollectionLinkSnapshot {
  uint32_t ob_uid;
  int32_t col_index;
};

static bool snapshot_collection_objects(Collection *collection,
                                        const Set<uint32_t> &wanted,
                                        const int64_t max_links,
                                        const NativeBudget &budget,
                                        int64_t &scanned,
                                        int64_t &links,
                                        Vector<Collection *> &unique_cols,
                                        Vector<CollectionLinkSnapshot> &snapshots,
                                        bool &exceeded)
{
  if (collection == nullptr || collection->gobject.is_empty()) {
    return true;
  }
  int32_t col_idx = -1;
  for (CollectionObject &cob : collection->gobject) {
    if ((scanned & 4095) == 0 && budget.expired()) {
      exceeded = true;
      return true;
    }
    scanned++;
    if (cob.ob == nullptr) {
      continue;
    }
    const uint32_t uid = cob.ob->id.session_uid;
    if (!wanted.contains(uid)) {
      continue;
    }
    links++;
    if (max_links >= 0 && links > max_links) {
      exceeded = true;
      return true;
    }
    if (col_idx < 0) {
      col_idx = int32_t(unique_cols.size());
      unique_cols.append(collection);
    }
    snapshots.append({uid, col_idx});
  }
  return true;
}

static PyObject *fingerprint_collection_memberships(PyObject * /*self*/, PyObject *args)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *py_wanted = nullptr;
  Py_ssize_t max_links = -1;
  double timeout_s = -1.0;
  if (!PyArg_ParseTuple(
          args, "O|nd:collection_memberships", &py_wanted, &max_links, &timeout_s))
  {
    return nullptr;
  }
  NativeBudget budget;
  budget.set_timeout(timeout_s);

  PyObject *iter = PyObject_GetIter(py_wanted);
  if (iter == nullptr) {
    return nullptr;
  }
  Set<uint32_t> wanted;
  while (PyObject *item = PyIter_Next(iter)) {
    const unsigned long uid = PyLong_AsUnsignedLong(item);
    Py_DECREF(item);
    if (uid == static_cast<unsigned long>(-1) && PyErr_Occurred()) {
      Py_DECREF(iter);
      return nullptr;
    }
    wanted.add(uint32_t(uid));
  }
  Py_DECREF(iter);
  if (PyErr_Occurred()) {
    return nullptr;
  }

  if (wanted.is_empty() || G_MAIN == nullptr) {
    return PyDict_New();
  }

  /* Phase 1: Pure C++ snapshot across Main::collections and scene master collections with ZERO
   * Python API calls so reentrant Python callbacks cannot invalidate ListBase iteration. */
  Vector<Collection *> unique_cols;
  Vector<CollectionLinkSnapshot> snapshots;
  int64_t scanned = 0;
  int64_t links = 0;
  bool exceeded = false;
  for (Collection &collection : G_MAIN->collections) {
    snapshot_collection_objects(
        &collection, wanted, int64_t(max_links), budget, scanned, links, unique_cols, snapshots, exceeded);
    if (exceeded) {
      Py_RETURN_NONE;
    }
  }
  for (Scene &scene : G_MAIN->scenes) {
    snapshot_collection_objects(scene.master_collection,
                                wanted,
                                int64_t(max_links),
                                budget,
                                scanned,
                                links,
                                unique_cols,
                                snapshots,
                                exceeded);
    if (exceeded) {
      Py_RETURN_NONE;
    }
  }

  /* Phase 2: Construct Python RNA wrappers and result dict AFTER Main iteration has finished. */
  Vector<PyObject *> py_cols;
  py_cols.reserve(unique_cols.size());
  BLI_SCOPED_DEFER([&]() {
    for (PyObject *obj : py_cols) {
      Py_XDECREF(obj);
    }
  });
  for (Collection *col : unique_cols) {
    PyObject *wrapped = pyrna_id_CreatePyObject(&col->id);
    if (wrapped == nullptr) {
      return nullptr;
    }
    py_cols.append(wrapped);
  }

  PyObject *result = PyDict_New();
  if (result == nullptr) {
    return nullptr;
  }
  for (const CollectionLinkSnapshot &entry : snapshots) {
    PyObject *py_col = py_cols[entry.col_index];
    PyObject *py_uid = PyLong_FromUnsignedLong(entry.ob_uid);
    if (py_uid == nullptr) {
      Py_DECREF(result);
      return nullptr;
    }
    PyObject *bucket = PyDict_GetItemWithError(result, py_uid);
    if (bucket == nullptr) {
      if (PyErr_Occurred()) {
        Py_DECREF(py_uid);
        Py_DECREF(result);
        return nullptr;
      }
      bucket = PyList_New(1);
      if (bucket == nullptr) {
        Py_DECREF(py_uid);
        Py_DECREF(result);
        return nullptr;
      }
      Py_INCREF(py_col);
      PyList_SET_ITEM(bucket, 0, py_col);
      const int rc = PyDict_SetItem(result, py_uid, bucket);
      Py_DECREF(bucket);
      Py_DECREF(py_uid);
      if (rc == -1) {
        Py_DECREF(result);
        return nullptr;
      }
    }
    else {
      Py_DECREF(py_uid);
      if (PyList_Append(bucket, py_col) == -1) {
        Py_DECREF(result);
        return nullptr;
      }
    }
  }
  return result;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Object Transform Exact Digest
 * \{ */

static PyObject *fingerprint_transform_digest(PyObject * /*self*/, PyObject *py_obj)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  const Object *ob = validated_original_id<Object>(py_obj, RNA_Object, ID_OB, "Object");
  if (ob == nullptr) {
    return nullptr;
  }
  ExactHasher hasher;
  if (!hasher.ok()) {
    return PyErr_NoMemory();
  }
  hasher.update_str("angelo:transform:v1");
  const float4x4 &world = ob->object_to_world();
  if (!hasher.update_floats(ob->loc, 3) || !hasher.update_floats(ob->rot, 3) ||
      !hasher.update_floats(ob->quat, 4) || !hasher.update_floats(ob->rotAxis, 3) ||
      !hasher.update_floats(ob->scale, 3) || !hasher.update_floats(&world[0][0], 16) ||
      !hasher.update_floats(&ob->parentinv[0][0], 16) || !hasher.update_floats(ob->dloc, 3) ||
      !hasher.update_floats(ob->drot, 3) || !hasher.update_floats(ob->dquat, 4) ||
      !hasher.update_floats(ob->dscale, 3))
  {
    return nullptr;
  }
  if (!hasher.update_float(ob->rotAngle)) {
    PyErr_SetString(PyExc_ValueError, "non_finite");
    return nullptr;
  }
  hasher.update_pod(ob->rotmode);
  const uint32_t parent_uid = ob->parent ? ob->parent->id.session_uid : 0;
  hasher.update_pod(parent_uid);
  if (ob->parent != nullptr) {
    hasher.update_str(ob->parent->id.name + 2);
  }
  hasher.update_pod(int32_t(ob->partype));
  hasher.update_str(ob->parsubstr);
  const uint32_t locks = uint32_t(ob->protectflag) &
                         uint32_t(OB_LOCK_LOC | OB_LOCK_ROT | OB_LOCK_SCALE | OB_LOCK_ROTW |
                                  OB_LOCK_ROT4D);
  hasher.update_pod(locks);
  return hasher.hexdigest_py();
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Mesh Geometry Exact Digest
 * \{ */

static bool attr_type_is_float_based(const bke::AttrType type)
{
  switch (type) {
    case bke::AttrType::Float:
    case bke::AttrType::Float2:
    case bke::AttrType::Float3:
    case bke::AttrType::Float4:
    case bke::AttrType::ColorFloat:
    case bke::AttrType::Quaternion:
    case bke::AttrType::Float4x4:
      return true;
    default:
      return false;
  }
}

static bool hash_attribute_bytes(ExactHasher &hasher,
                                 const bke::AttrType data_type,
                                 const void *bytes,
                                 const size_t byte_size,
                                 const NativeBudget &budget)
{
  if (byte_size == 0) {
    return true;
  }
  if (attr_type_is_float_based(data_type)) {
    return hasher.update_floats(
        static_cast<const float *>(bytes), byte_size / sizeof(float), &budget);
  }
  static constexpr size_t kChunkBytes = 262144;
  const uint8_t *ptr = static_cast<const uint8_t *>(bytes);
  size_t offset = 0;
  while (offset < byte_size) {
    if (offset > 0 && !budget.check_time()) {
      return false;
    }
    const size_t n = std::min<size_t>(byte_size - offset, kChunkBytes);
    hasher.update(ptr + offset, n);
    offset += n;
  }
  return true;
}

static bool hash_repeated_single(ExactHasher &hasher,
                                 const bke::AttrType data_type,
                                 const uint8_t *single_bytes,
                                 const size_t elem_size,
                                 const size_t count,
                                 const NativeBudget &budget)
{
  if (count == 0 || elem_size == 0) {
    return true;
  }
  alignas(16) uint8_t norm_single[64];
  const uint8_t *src = single_bytes;
  if (attr_type_is_float_based(data_type)) {
    const size_t floats_per_elem = elem_size / sizeof(float);
    const float *fsrc = reinterpret_cast<const float *>(single_bytes);
    float *fdst = reinterpret_cast<float *>(norm_single);
    for (size_t i = 0; i < floats_per_elem; i++) {
      const float v = fsrc[i];
      if (!std::isfinite(v)) {
        PyErr_SetString(PyExc_ValueError, "non_finite");
        return false;
      }
      fdst[i] = (v == 0.0f) ? 0.0f : v;
    }
    src = norm_single;
  }
  /* Tile the single element into a 4 KB aligned stack buffer so SINGLE and ARRAY storage produce
   * the exact same byte stream and XXH3-128 digest without heap allocation. */
  alignas(16) uint8_t tile[4096];
  const size_t elems_per_tile = std::max<size_t>(1, sizeof(tile) / elem_size);
  const size_t first_batch = std::min<size_t>(count, elems_per_tile);
  for (size_t i = 0; i < first_batch; i++) {
    std::memcpy(tile + i * elem_size, src, elem_size);
  }
  size_t remaining = count;
  size_t iter = 0;
  while (remaining > 0) {
    if ((iter & 63) == 63 && !budget.check_time()) {
      return false;
    }
    const size_t batch = std::min<size_t>(remaining, first_batch);
    hasher.update(tile, batch * elem_size);
    remaining -= batch;
    iter++;
  }
  return true;
}

static bool hash_varray(ExactHasher &hasher,
                        const bke::AttrType data_type,
                        const GVArray &varray,
                        NativeBudget &budget,
                        int64_t &total_bytes)
{
  const CPPType &type = varray.type();
  const int64_t elem_size = type.size;
  const int64_t count = varray.size();
  if (count <= 0 || elem_size <= 0) {
    return true;
  }
  const int64_t byte_size = count * elem_size;
  if (!budget.charge_bytes(byte_size)) {
    return false;
  }
  total_bytes += byte_size;
  if (varray.is_span()) {
    const GSpan span = varray.get_internal_span();
    return hash_attribute_bytes(
        hasher, data_type, span.data(), size_t(span.size_in_bytes()), budget);
  }
  if (varray.is_single() && elem_size <= 64 && type.alignment <= 16 && type.is_trivial) {
    alignas(16) uint8_t single_buf[64];
    varray.get_internal_single_to_uninitialized(single_buf);
    return hash_repeated_single(
        hasher, data_type, single_buf, size_t(elem_size), size_t(count), budget);
  }
  GArray<> materialized(type, count);
  varray.materialize(materialized.data());
  return hash_attribute_bytes(hasher, data_type, materialized.data(), size_t(byte_size), budget);
}

static bool is_builtin_defaultable_mesh_attr(const StringRef name)
{
  return name == ".select_vert" || name == ".select_edge" || name == ".select_poly" ||
         name == ".hide_vert" || name == ".hide_edge" || name == ".hide_poly" ||
         name == "material_index" || name == "sharp_face";
}

static bool cpp_cached_digest_enabled()
{
  const char *val = std::getenv("ANGELO_P1_CACHED_DIGEST");
  if (val == nullptr || val[0] == '\0') {
    return true;
  }
  std::string lowered(val);
  for (char &ch : lowered) {
    ch = char(std::tolower(static_cast<unsigned char>(ch)));
  }
  if (lowered == "0" || lowered == "false" || lowered == "no" || lowered == "off") {
    return false;
  }
  return true;
}

static size_t attr_type_fixed_bytes(const bke::AttrType data_type)
{
  switch (data_type) {
    case bke::AttrType::Bool:
    case bke::AttrType::Int8:
      return 1;
    case bke::AttrType::Int16_2D:
    case bke::AttrType::Float:
    case bke::AttrType::Int32:
    case bke::AttrType::ColorByte:
      return 4;
    case bke::AttrType::Float2:
    case bke::AttrType::Int32_2D:
      return 8;
    case bke::AttrType::Float3:
      return 12;
    case bke::AttrType::ColorFloat:
    case bke::AttrType::Quaternion:
      return 16;
    case bke::AttrType::Float4x4:
      return 64;
    default:
      return 0;
  }
}

static void format_xxh128_hex(const XXH128_hash_t &hash, char out_hex[32])
{
  XXH128_canonical_t canonical;
  XXH128_canonicalFromHash(&canonical, hash);
  static constexpr char kHex[] = "0123456789abcdef";
  for (int i = 0; i < 16; i++) {
    const uint8_t byte = canonical.digest[i];
    out_hex[i * 2] = kHex[byte >> 4];
    out_hex[i * 2 + 1] = kHex[byte & 0x0f];
  }
}

struct MeshDigestCacheKey {
  uint64_t epoch = 0;
  uintptr_t mesh_ptr = 0;
  uint32_t session_uid = 0;
  int32_t verts_num = 0;
  int32_t edges_num = 0;
  int32_t faces_num = 0;
  int32_t corners_num = 0;
  int16_t shapenr = 0;
  int16_t shapeflag = 0;
  uint64_t sig_lo = 0;
  uint64_t sig_hi = 0;

  bool operator==(const MeshDigestCacheKey &o) const
  {
    return epoch == o.epoch && mesh_ptr == o.mesh_ptr && session_uid == o.session_uid &&
           verts_num == o.verts_num && edges_num == o.edges_num && faces_num == o.faces_num &&
           corners_num == o.corners_num && shapenr == o.shapenr && shapeflag == o.shapeflag &&
           sig_lo == o.sig_lo && sig_hi == o.sig_hi;
  }
};

struct MeshDigestCacheKeyHash {
  size_t operator()(const MeshDigestCacheKey &k) const
  {
    uint64_t h = k.sig_lo ^ (k.sig_hi * 0x9e3779b97f4a7c15ULL);
    h ^= k.epoch * 0xbf58476d1ce4e5b9ULL;
    h ^= uint64_t(k.mesh_ptr) ^ (uint64_t(k.session_uid) << 32);
    h ^= uint64_t(uint32_t(k.verts_num)) ^ (uint64_t(uint32_t(k.faces_num)) << 32);
    h ^= (uint64_t(uint16_t(k.shapenr)) << 16) ^ uint64_t(uint16_t(k.shapeflag));
    return size_t(h);
  }
};

struct MeshDigestCacheEntry {
  MeshDigestCacheKey key;
  uint32_t mesh_uid = 0;
  uint32_t object_uid = 0;
  char digest_hex[32] = {};
  int64_t total_bytes = 0;
  int32_t verts_num = 0;
  int32_t edges_num = 0;
  int32_t faces_num = 0;
  int32_t corners_num = 0;
  int32_t shape_key_count = 0;
};

struct MeshDigestCache {
  static constexpr size_t kCapacity = 512;

  uint64_t epoch = 1;
  uint64_t hits = 0;
  uint64_t misses = 0;
  std::list<MeshDigestCacheEntry> lru;
  std::unordered_map<MeshDigestCacheKey,
                     std::list<MeshDigestCacheEntry>::iterator,
                     MeshDigestCacheKeyHash>
      index;

  const MeshDigestCacheEntry *lookup(const MeshDigestCacheKey &key)
  {
    auto it = index.find(key);
    if (it == index.end()) {
      return nullptr;
    }
    lru.splice(lru.begin(), lru, it->second);
    hits++;
    return &(*it->second);
  }

  void insert(const MeshDigestCacheEntry &entry)
  {
    auto it = index.find(entry.key);
    if (it != index.end()) {
      *it->second = entry;
      lru.splice(lru.begin(), lru, it->second);
      return;
    }
    if (lru.size() >= kCapacity) {
      const MeshDigestCacheKey &oldest_key = lru.back().key;
      index.erase(oldest_key);
      lru.pop_back();
    }
    lru.push_front(entry);
    index.emplace(entry.key, lru.begin());
  }

  void clear_all()
  {
    epoch++;
    index.clear();
    lru.clear();
  }

  void evict_uids(const std::unordered_set<uint32_t> &uids)
  {
    if (uids.empty() || lru.empty()) {
      return;
    }
    for (auto it = lru.begin(); it != lru.end();) {
      if (uids.count(it->mesh_uid) != 0 || uids.count(it->object_uid) != 0) {
        index.erase(it->key);
        it = lru.erase(it);
      }
      else {
        ++it;
      }
    }
  }
};

static MeshDigestCache g_mesh_digest_cache;

/* O(attr_count + shape_key_count) structural storage signature — never scans vertices/corners.
 * Combined with monotonic `g_mesh_digest_cache.epoch` and explicit UID eviction on depsgraph
 * updates / Undo / file loads so single-user in-place mutations can never yield stale digests. */
static bool compute_mesh_digest_cache_key(const Object &ob,
                                          const Mesh &mesh,
                                          MeshDigestCacheKey &r_key)
{
  ExactHasher sig;
  if (!sig.ok()) {
    return false;
  }

  const Span<float3> positions = mesh.vert_positions();
  const Span<int2> edges = mesh.edges();
  const Span<int> face_offsets = mesh.face_offsets();
  const Span<int> corner_verts = mesh.corner_verts();
  const Span<int> corner_edges = mesh.corner_edges();
  const Span<MDeformVert> dverts = mesh.deform_verts();

  const uintptr_t ptrs[6] = {
      reinterpret_cast<uintptr_t>(positions.data()),
      reinterpret_cast<uintptr_t>(edges.data()),
      reinterpret_cast<uintptr_t>(face_offsets.data()),
      reinterpret_cast<uintptr_t>(corner_verts.data()),
      reinterpret_cast<uintptr_t>(corner_edges.data()),
      reinterpret_cast<uintptr_t>(dverts.data()),
  };
  sig.update_pod(ptrs);
  sig.update_pod(int64_t(dverts.size()));
  sig.update_pod(mesh.id.recalc);

  sig.update_str(mesh.active_uv_map_name());
  sig.update_str(mesh.default_uv_map_name());

  if (mesh.runtime != nullptr) {
    sig.update_pod(int32_t(mesh.runtime->wrapper_type));
    sig.update_pod(reinterpret_cast<uintptr_t>(mesh.runtime->face_offsets_sharing_info));
    sig.update_pod(uint8_t(mesh.runtime->topology_seal.is_set ? 1 : 0));
    sig.update_pod(mesh.runtime->topology_seal.positions_version);
    const bool has_bounds = mesh.runtime->bounds_cache.is_cached();
    sig.update_pod(uint8_t(has_bounds ? 1 : 0));
    if (has_bounds) {
      const Bounds<float3> &b = mesh.runtime->bounds_cache.data();
      uint32_t bbits[6];
      std::memcpy(&bbits[0], &b.min.x, sizeof(float));
      std::memcpy(&bbits[1], &b.min.y, sizeof(float));
      std::memcpy(&bbits[2], &b.min.z, sizeof(float));
      std::memcpy(&bbits[3], &b.max.x, sizeof(float));
      std::memcpy(&bbits[4], &b.max.y, sizeof(float));
      std::memcpy(&bbits[5], &b.max.z, sizeof(float));
      sig.update_pod(bbits);
    }
  }
  else {
    sig.update_pod(uint8_t(0));
  }

  /* O(attr_count) attribute storage metadata & ImplicitSharingInfo pointers. */
  const bke::AttributeStorage &storage = mesh.attribute_storage.wrap();
  const int attr_count = storage.count();
  sig.update_pod(attr_count);
  for (int i = 0; i < attr_count; ++i) {
    const bke::Attribute &attr = storage.at_index(i);
    sig.update_str(attr.name());
    sig.update_pod(int8_t(attr.domain()));
    sig.update_pod(int16_t(attr.data_type()));
    sig.update_pod(int8_t(attr.storage_type()));
    if (const auto *arr = std::get_if<bke::Attribute::ArrayData>(&attr.data())) {
      sig.update_pod(uint8_t(1));
      sig.update_pod(reinterpret_cast<uintptr_t>(arr->data));
      sig.update_pod(arr->size);
      sig.update_pod(reinterpret_cast<uintptr_t>(arr->sharing_info.get()));
    }
    else if (const auto *single = std::get_if<bke::Attribute::SingleData>(&attr.data())) {
      sig.update_pod(uint8_t(2));
      sig.update_pod(reinterpret_cast<uintptr_t>(single->value));
      sig.update_pod(reinterpret_cast<uintptr_t>(single->sharing_info.get()));
      const size_t val_bytes = attr_type_fixed_bytes(attr.data_type());
      if (single->value != nullptr && val_bytes > 0) {
        sig.update(single->value, val_bytes);
      }
    }
  }

  /* O(shape_key_count) Key & KeyBlock pointers and scalar metadata. */
  sig.update_pod(reinterpret_cast<uintptr_t>(mesh.key));
  if (const Key *key = mesh.key) {
    sig.update_pod(key->totkey);
    sig.update_pod(int32_t(key->type));
    sig.update_pod(key->elemsize);
    uint32_t ctime_bits = 0;
    std::memcpy(&ctime_bits, &key->ctime, sizeof(float));
    sig.update_pod(ctime_bits);
    for (const KeyBlock &kb : key->block) {
      sig.update_str(kb.name);
      sig.update_str(kb.vgroup);
      sig.update_pod(int32_t(kb.type));
      sig.update_pod(kb.relative);
      sig.update_pod(int32_t(kb.flag));
      sig.update_pod(kb.totelem);
      sig.update_pod(reinterpret_cast<uintptr_t>(kb.data));
      uint32_t fbits[4];
      std::memcpy(&fbits[0], &kb.pos, sizeof(float));
      std::memcpy(&fbits[1], &kb.curval, sizeof(float));
      std::memcpy(&fbits[2], &kb.slidermin, sizeof(float));
      std::memcpy(&fbits[3], &kb.slidermax, sizeof(float));
      sig.update_pod(fbits);
    }
  }

  const XXH128_hash_t h = sig.digest();
  r_key.epoch = g_mesh_digest_cache.epoch;
  r_key.mesh_ptr = reinterpret_cast<uintptr_t>(&mesh);
  r_key.session_uid = mesh.id.session_uid;
  r_key.verts_num = mesh.verts_num;
  r_key.edges_num = mesh.edges_num;
  r_key.faces_num = mesh.faces_num;
  r_key.corners_num = mesh.corners_num;
  r_key.shapenr = ob.shapenr;
  r_key.shapeflag = ob.shapeflag;
  r_key.sig_lo = h.low64;
  r_key.sig_hi = h.high64;
  return true;
}

static bool collect_evict_uid_from_pyobj(PyObject *item,
                                         std::unordered_set<uint32_t> &r_uids,
                                         bool &r_force_clear_all)
{
  if (PyLong_Check(item)) {
    int overflow = 0;
    const long long val = PyLong_AsLongLongAndOverflow(item, &overflow);
    if (overflow == 0 && val >= 0 && val <= static_cast<long long>(UINT32_MAX)) {
      r_uids.insert(uint32_t(val));
      return true;
    }
    if (val == -1 && PyErr_Occurred()) {
      PyErr_Clear();
    }
    if (overflow != 0) {
      const unsigned long long uval = PyLong_AsUnsignedLongLong(item);
      if (PyErr_Occurred()) {
        PyErr_Clear();
      }
      else if (uval <= UINT32_MAX) {
        r_uids.insert(uint32_t(uval));
      }
    }
    return true;
  }
  if (BPy_StructRNA_Check(item)) {
    auto *pyrna = reinterpret_cast<BPy_StructRNA *>(item);
    if (pyrna_struct_validity_check(pyrna) == -1) {
      /* Freed ID wrapper: conservatively clear all so nothing stale can survive. */
      PyErr_Clear();
      r_force_clear_all = true;
      return true;
    }
    if (!pyrna->ptr.has_value() || pyrna->ptr->type == nullptr || pyrna->ptr->data == nullptr) {
      return false;
    }
    const PointerRNA &ptr = *pyrna->ptr;
    if (RNA_struct_is_ID(ptr.type)) {
      const ID *id = fingerprint_original_id(static_cast<const ID *>(ptr.data));
      if (id != nullptr) {
        r_uids.insert(id->session_uid);
        if (GS(id->name) == ID_OB) {
          const auto *ob = reinterpret_cast<const Object *>(id);
          if (ob->type == OB_MESH && ob->data != nullptr) {
            const ID *data_id = fingerprint_original_id(reinterpret_cast<const ID *>(ob->data));
            if (data_id != nullptr) {
              r_uids.insert(data_id->session_uid);
            }
          }
        }
      }
      return true;
    }
    return false;
  }
  return false;
}

static PyObject *fingerprint_invalidate_mesh_cache(PyObject * /*self*/, PyObject *args)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *target = Py_None;
  if (!PyArg_ParseTuple(args, "|O:invalidate_mesh_cache", &target)) {
    return nullptr;
  }
  if (target == Py_None) {
    g_mesh_digest_cache.clear_all();
    Py_RETURN_NONE;
  }

  std::unordered_set<uint32_t> evict_uids;
  bool force_clear_all = false;
  if (PyLong_Check(target) || BPy_StructRNA_Check(target)) {
    if (!collect_evict_uid_from_pyobj(target, evict_uids, force_clear_all)) {
      PyErr_SetString(PyExc_TypeError,
                      "invalidate_mesh_cache expects None, an int session_uid, a Blender ID, or an iterable of them");
      return nullptr;
    }
  }
  else {
    PyObject *iter = PyObject_GetIter(target);
    if (iter == nullptr) {
      PyErr_SetString(PyExc_TypeError,
                      "invalidate_mesh_cache expects None, an int session_uid, a Blender ID, or an iterable of them");
      return nullptr;
    }
    while (PyObject *item = PyIter_Next(iter)) {
      const bool ok = collect_evict_uid_from_pyobj(item, evict_uids, force_clear_all);
      Py_DECREF(item);
      if (!ok) {
        Py_DECREF(iter);
        PyErr_SetString(PyExc_TypeError,
                        "invalidate_mesh_cache iterable elements must be int session_uids or Blender IDs");
        return nullptr;
      }
    }
    Py_DECREF(iter);
    if (PyErr_Occurred()) {
      return nullptr;
    }
  }

  if (force_clear_all) {
    g_mesh_digest_cache.clear_all();
  }
  else {
    g_mesh_digest_cache.evict_uids(evict_uids);
  }
  Py_RETURN_NONE;
}

static PyObject *fingerprint_mesh_cache_stats(PyObject * /*self*/, PyObject * /*args*/)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *dict = PyDict_New();
  if (dict == nullptr) {
    return nullptr;
  }
  auto set_u64 = [&](const char *key, uint64_t val) -> bool {
    PyObject *o = PyLong_FromUnsignedLongLong(static_cast<unsigned long long>(val));
    if (o == nullptr) {
      return false;
    }
    const int rc = PyDict_SetItemString(dict, key, o);
    Py_DECREF(o);
    return rc == 0;
  };
  const bool enabled = cpp_cached_digest_enabled();
  if (!set_u64("hits", g_mesh_digest_cache.hits) ||
      !set_u64("misses", g_mesh_digest_cache.misses) ||
      !set_u64("entries", uint64_t(g_mesh_digest_cache.lru.size())) ||
      !set_u64("epoch", g_mesh_digest_cache.epoch) ||
      !set_u64("capacity", uint64_t(MeshDigestCache::kCapacity)) ||
      PyDict_SetItemString(dict, "enabled", enabled ? Py_True : Py_False) != 0)
  {
    Py_DECREF(dict);
    return nullptr;
  }
  return dict;
}

static PyObject *fingerprint_mesh_digest(PyObject * /*self*/, PyObject *args)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *py_obj = nullptr;
  long long max_bytes = -1;
  long long max_elements = -1;
  double timeout_s = -1.0;
  if (!PyArg_ParseTuple(
          args, "O|LLd:mesh_digest", &py_obj, &max_bytes, &max_elements, &timeout_s))
  {
    return nullptr;
  }
  const Object *ob = validated_original_id<Object>(py_obj, RNA_Object, ID_OB, "Object");
  if (ob == nullptr) {
    return nullptr;
  }
  if (ob->type != OB_MESH || ob->data == nullptr || ob->mode == OB_MODE_EDIT) {
    Py_RETURN_NONE;
  }
  const Mesh &mesh = *reinterpret_cast<const Mesh *>(ob->data);

  NativeBudget budget;
  budget.max_bytes = int64_t(max_bytes);
  budget.max_elements = int64_t(max_elements);
  budget.set_timeout(timeout_s);
  if (!budget.charge_elements(int64_t(mesh.faces_num) + int64_t(mesh.corners_num))) {
    return nullptr;
  }

  const bool use_cache = cpp_cached_digest_enabled();
  MeshDigestCacheKey cache_key;
  bool cache_key_ok = false;
  if (use_cache) {
    cache_key_ok = compute_mesh_digest_cache_key(*ob, mesh, cache_key);
    if (cache_key_ok) {
      if (const MeshDigestCacheEntry *hit = g_mesh_digest_cache.lookup(cache_key)) {
        if (!budget.charge_bytes(hit->total_bytes)) {
          return nullptr;
        }
        PyObject *py_digest = PyUnicode_FromStringAndSize(hit->digest_hex, 32);
        if (py_digest == nullptr) {
          return nullptr;
        }
        return Py_BuildValue("(NLiiiii)",
                             py_digest,
                             static_cast<long long>(hit->total_bytes),
                             hit->verts_num,
                             hit->edges_num,
                             hit->faces_num,
                             hit->corners_num,
                             hit->shape_key_count);
      }
      g_mesh_digest_cache.misses++;
    }
  }

  ExactHasher hasher;
  if (!hasher.ok()) {
    return PyErr_NoMemory();
  }
  hasher.update_str("angelo:mesh:v2");
  const int32_t counts[4] = {mesh.verts_num, mesh.edges_num, mesh.faces_num, mesh.corners_num};
  hasher.update_pod(counts);

  int64_t total_bytes = 0;

  const Span<float3> positions = mesh.vert_positions();
  const Span<int2> edges = mesh.edges();
  const Span<int> face_offsets = mesh.face_offsets();
  const Span<int> corner_verts = mesh.corner_verts();
  const Span<int> corner_edges = mesh.corner_edges();

  if (!budget.charge_bytes(positions.size_in_bytes()) ||
      !budget.charge_bytes(edges.size_in_bytes()) ||
      !budget.charge_bytes(face_offsets.size_in_bytes()) ||
      !budget.charge_bytes(corner_verts.size_in_bytes()) ||
      !budget.charge_bytes(corner_edges.size_in_bytes()))
  {
    return nullptr;
  }
  const int64_t bulk_bytes = positions.size_in_bytes() + edges.size_in_bytes() +
                             face_offsets.size_in_bytes() + corner_verts.size_in_bytes() +
                             corner_edges.size_in_bytes();
  PyThreadState *saved_thread = (bulk_bytes >= 65536) ? PyEval_SaveThread() : nullptr;
  const ExactHasher::FloatStatus pos_status = hasher.update_floats_status_impl<false>(
      reinterpret_cast<const float *>(positions.data()), size_t(positions.size()) * 3, &budget);
  if (pos_status == ExactHasher::FloatStatus::Ok) {
    hasher.update(edges.data(), size_t(edges.size_in_bytes()));
    hasher.update(face_offsets.data(), size_t(face_offsets.size_in_bytes()));
    hasher.update(corner_verts.data(), size_t(corner_verts.size_in_bytes()));
    hasher.update(corner_edges.data(), size_t(corner_edges.size_in_bytes()));
  }
  if (saved_thread != nullptr) {
    PyEval_RestoreThread(saved_thread);
  }
  if (pos_status == ExactHasher::FloatStatus::NonFinite) {
    PyErr_SetString(PyExc_ValueError, "non_finite");
    return nullptr;
  }
  if (pos_status == ExactHasher::FloatStatus::Expired) {
    PyErr_SetString(PyExc_TimeoutError, "deadline");
    return nullptr;
  }
  total_bytes += bulk_bytes;

  /* Sparse vertex-group deform weights in exact vertex order. */
  hasher.update_str("deform_verts");
  const Span<MDeformVert> dverts = mesh.deform_verts();
  for (const int64_t v_idx : dverts.index_range()) {
    if ((v_idx & 16383) == 16383 && !budget.check_time()) {
      return nullptr;
    }
    const MDeformVert &dv = dverts[v_idx];
    if (dv.totweight <= 0 || dv.dw == nullptr) {
      continue;
    }
    const int64_t row_bytes = int64_t(dv.totweight) * 12;
    if (!budget.charge_bytes(row_bytes)) {
      return nullptr;
    }
    const int32_t vert_i = int32_t(v_idx);
    for (int j = 0; j < dv.totweight; j++) {
      const MDeformWeight &dw = dv.dw[j];
      hasher.update_pod(vert_i);
      hasher.update_pod(dw.def_nr);
      if (!hasher.update_float(dw.weight)) {
        PyErr_SetString(PyExc_ValueError, "non_finite");
        return nullptr;
      }
    }
    total_bytes += row_bytes;
  }

  /* Active and render-active UV map names. */
  hasher.update_str("uv_active");
  hasher.update_str(mesh.active_uv_map_name());
  hasher.update_str(mesh.default_uv_map_name());

  const bke::AttributeAccessor attrs = mesh.attributes();

  /* Hash each UV map's `.pn.<uv>` pin bits in corner order, canonicalized so absent == all-false. */
  hasher.update_str("uv_pins");
  const VectorSet<StringRefNull> uv_map_set = mesh.uv_map_names();
  Vector<StringRefNull> uv_names(uv_map_set.begin(), uv_map_set.end());
  std::sort(uv_names.begin(), uv_names.end(), [](const StringRefNull a, const StringRefNull b) {
    return a < b;
  });
  const int64_t corner_count = std::max<int64_t>(0, mesh.corners_num);
  for (const StringRefNull uv_name : uv_names) {
    std::string pin_name = ".pn.";
    pin_name.append(uv_name.data(), uv_name.size());
    hasher.update_str(pin_name);
    hasher.update_pod(corner_count);
    const bke::GAttributeReader pin_reader = attrs.lookup(
        pin_name, bke::AttrDomain::Corner, bke::AttrType::Bool);
    if (pin_reader) {
      if (!hash_varray(hasher, bke::AttrType::Bool, pin_reader.varray, budget, total_bytes)) {
        return nullptr;
      }
    }
    else {
      const int64_t zero_bytes = corner_count * int64_t(sizeof(bool));
      if (!budget.charge_bytes(zero_bytes)) {
        return nullptr;
      }
      alignas(16) const uint8_t zero[16] = {};
      if (!hash_repeated_single(
              hasher, bke::AttrType::Bool, zero, sizeof(bool), size_t(corner_count), budget))
      {
        return nullptr;
      }
      total_bytes += zero_bytes;
    }
  }

  /* Canonicalize built-in defaultable flag/material attributes so absent vs SINGLE(0) vs ARRAY(0)
   * always yield the exact same digest (matching scene_geometry.MESH_ATTRIBUTE_SOURCES). */
  struct DefaultableSpec {
    const char *name;
    bke::AttrDomain domain;
    bke::AttrType data_type;
    size_t elem_size;
  };
  static const DefaultableSpec kDefaultables[] = {
      {".select_vert", bke::AttrDomain::Point, bke::AttrType::Bool, sizeof(bool)},
      {".select_edge", bke::AttrDomain::Edge, bke::AttrType::Bool, sizeof(bool)},
      {".select_poly", bke::AttrDomain::Face, bke::AttrType::Bool, sizeof(bool)},
      {".hide_vert", bke::AttrDomain::Point, bke::AttrType::Bool, sizeof(bool)},
      {".hide_edge", bke::AttrDomain::Edge, bke::AttrType::Bool, sizeof(bool)},
      {".hide_poly", bke::AttrDomain::Face, bke::AttrType::Bool, sizeof(bool)},
      {"material_index", bke::AttrDomain::Face, bke::AttrType::Int32, sizeof(int32_t)},
      {"sharp_face", bke::AttrDomain::Face, bke::AttrType::Bool, sizeof(bool)},
  };
  for (const DefaultableSpec &spec : kDefaultables) {
    hasher.update_str(spec.name);
    const int64_t domain_count = std::max<int64_t>(0, attrs.domain_size(spec.domain));
    hasher.update_pod(domain_count);
    const bke::GAttributeReader reader = attrs.lookup(spec.name, spec.domain, spec.data_type);
    if (reader) {
      if (!hash_varray(hasher, spec.data_type, reader.varray, budget, total_bytes)) {
        return nullptr;
      }
    }
    else {
      const int64_t zero_bytes = domain_count * int64_t(spec.elem_size);
      if (!budget.charge_bytes(zero_bytes)) {
        return nullptr;
      }
      alignas(16) const uint8_t zero[16] = {};
      if (!hash_repeated_single(
              hasher, spec.data_type, zero, spec.elem_size, size_t(domain_count), budget))
      {
        return nullptr;
      }
      total_bytes += zero_bytes;
    }
  }

  /* Collect remaining stored UV and custom attributes in canonical sorted order.
   * Skip virtual attributes (`!iter.storage_type.has_value()`, e.g., vertex groups) so we avoid
   * O(V*G) dense materialization AND read directly via `iter.get()` so a vertex group can never
   * shadow a stored Point Float attribute of the same name. */
  struct ExtraAttr {
    StringRefNull name;
    bke::AttrDomain domain;
    bke::AttrType data_type;
    bke::GAttributeReader reader;
  };
  Vector<ExtraAttr> extras;
  bool unsupported_attr = false;
  attrs.foreach_attribute([&](const bke::AttributeIter &iter) {
    if (unsupported_attr) {
      iter.stop();
      return;
    }
    if (!iter.storage_type.has_value()) {
      return;
    }
    const StringRef name = iter.name;
    if (name == "position" || name == ".edge_verts" || name == ".corner_vert" ||
        name == ".corner_edge" || name.startswith(".pn.") || is_builtin_defaultable_mesh_attr(name))
    {
      return;
    }
    if (iter.data_type == bke::AttrType::String) {
      /* Defer to Python so exact `unread_mesh_attribute_type:STRING` limitation is emitted. */
      unsupported_attr = true;
      iter.stop();
      return;
    }
    extras.append({iter.name, iter.domain, iter.data_type, iter.get()});
  });
  if (unsupported_attr) {
    Py_RETURN_NONE;
  }
  std::sort(extras.begin(), extras.end(), [](const ExtraAttr &a, const ExtraAttr &b) {
    if (a.name != b.name) {
      return a.name < b.name;
    }
    if (a.domain != b.domain) {
      return int(a.domain) < int(b.domain);
    }
    return int(a.data_type) < int(b.data_type);
  });
  for (const ExtraAttr &extra : extras) {
    if (!extra.reader) {
      continue;
    }
    hasher.update_str(extra.name);
    hasher.update_pod(int8_t(extra.domain));
    hasher.update_pod(int16_t(extra.data_type));
    hasher.update_pod(int64_t(extra.reader.varray.size()));
    if (!hash_varray(hasher, extra.data_type, extra.reader.varray, budget, total_bytes)) {
      return nullptr;
    }
  }

  /* Shape keys and owner shape-key display settings (excluding UI-only Key::flag / KEY_DS_EXPAND). */
  hasher.update_str("shape_keys");
  hasher.update_pod(ob->shapenr);
  hasher.update_pod(int32_t(ob->shapeflag));
  int shape_key_count = 0;
  if (const Key *key = mesh.key) {
    hasher.update_pod(int8_t(1));
    hasher.update_pod(int32_t(key->type));
    if (!hasher.update_float(key->ctime)) {
      PyErr_SetString(PyExc_ValueError, "non_finite");
      return nullptr;
    }
    for (const KeyBlock &kb : key->block) {
      shape_key_count++;
      if (!budget.check_time()) {
        return nullptr;
      }
      hasher.update_str(kb.name);
      hasher.update_str(kb.vgroup);
      hasher.update_pod(int32_t(kb.type));
      hasher.update_pod(kb.relative);
      hasher.update_pod(int32_t(kb.flag));
      hasher.update_pod(kb.totelem);
      if (!hasher.update_float(kb.pos) || !hasher.update_float(kb.curval) ||
          !hasher.update_float(kb.slidermin) || !hasher.update_float(kb.slidermax))
      {
        PyErr_SetString(PyExc_ValueError, "non_finite");
        return nullptr;
      }
      if (kb.data != nullptr && kb.totelem > 0 && key->elemsize == sizeof(float) * 3) {
        const size_t float_count = size_t(kb.totelem) * 3;
        const int64_t kb_bytes = int64_t(float_count * sizeof(float));
        if (!budget.charge_bytes(kb_bytes)) {
          return nullptr;
        }
        if (!hasher.update_floats(static_cast<const float *>(kb.data), float_count, &budget)) {
          return nullptr;
        }
        total_bytes += kb_bytes;
      }
    }
  }
  else {
    hasher.update_pod(int8_t(0));
  }

  char digest_hex[32];
  format_xxh128_hex(hasher.digest(), digest_hex);

  if (use_cache && cache_key_ok) {
    MeshDigestCacheEntry entry;
    entry.key = cache_key;
    entry.mesh_uid = mesh.id.session_uid;
    entry.object_uid = ob->id.session_uid;
    std::memcpy(entry.digest_hex, digest_hex, sizeof(digest_hex));
    entry.total_bytes = total_bytes;
    entry.verts_num = mesh.verts_num;
    entry.edges_num = mesh.edges_num;
    entry.faces_num = mesh.faces_num;
    entry.corners_num = mesh.corners_num;
    entry.shape_key_count = shape_key_count;
    g_mesh_digest_cache.insert(entry);
  }

  PyObject *digest = PyUnicode_FromStringAndSize(digest_hex, 32);
  if (digest == nullptr) {
    return nullptr;
  }
  return Py_BuildValue("(NLiiiii)",
                       digest,
                       static_cast<long long>(total_bytes),
                       mesh.verts_num,
                       mesh.edges_num,
                       mesh.faces_num,
                       mesh.corners_num,
                       shape_key_count);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Material & Shader Node-Tree Exact Digest
 * \{ */

static bool is_fast_known_shader_node(const StringRef idname)
{
  /* Compiled nodes whose mutable inputs are covered by RNA fields, embedded ColorRamp /
   * TexMapping / ColorMapping structs, and stored sockets. The guarded reader owns image
   * dependencies, curve mappings, OSL scripts, external ID pointers, and group recursion. */
  static const char *const kFastNodes[] = {
      "ShaderNodeBsdfPrincipled",
      "ShaderNodeBsdfDiffuse",
      "ShaderNodeBsdfGlossy",
      "ShaderNodeBsdfGlass",
      "ShaderNodeBsdfTransparent",
      "ShaderNodeBsdfTranslucent",
      "ShaderNodeBsdfAnisotropic",
      "ShaderNodeBsdfRefraction",
      "ShaderNodeBsdfSheen",
      "ShaderNodeBsdfToon",
      "ShaderNodeSubsurfaceScattering",
      "ShaderNodeHoldout",
      "ShaderNodeVolumeAbsorption",
      "ShaderNodeVolumePrincipled",
      "ShaderNodeVolumeScatter",
      "ShaderNodeOutputMaterial",
      "ShaderNodeOutputWorld",
      "ShaderNodeNewGeometry",
      "ShaderNodeObjectInfo",
      "ShaderNodeLightPath",
      "ShaderNodeCameraData",
      "ShaderNodeAttribute",
      "ShaderNodeUVMap",
      "ShaderNodeVertexColor",
      "ShaderNodeMath",
      "ShaderNodeVectorMath",
      "ShaderNodeVectorRotate",
      "ShaderNodeVectorTransform",
      "ShaderNodeMapRange",
      "ShaderNodeClamp",
      "ShaderNodeMixRGB",
      "ShaderNodeMix",
      "ShaderNodeRGB",
      "ShaderNodeRGBToBW",
      "ShaderNodeValToRGB",
      "ShaderNodeValue",
      "ShaderNodeTexCoord",
      "ShaderNodeMapping",
      "ShaderNodeTexNoise",
      "ShaderNodeTexVoronoi",
      "ShaderNodeTexWave",
      "ShaderNodeTexBrick",
      "ShaderNodeTexChecker",
      "ShaderNodeTexGradient",
      "ShaderNodeTexMagic",
      "ShaderNodeTexWhiteNoise",
      "ShaderNodeTexGabor",
      "ShaderNodeAmbientOcclusion",
      "ShaderNodeBrightContrast",
      "ShaderNodeGamma",
      "ShaderNodeHueSaturation",
      "ShaderNodeInvert",
      "ShaderNodeBlackbody",
      "ShaderNodeShaderToRGB",
      "ShaderNodeSeparateRGB",
      "ShaderNodeCombineRGB",
      "ShaderNodeSeparateColor",
      "ShaderNodeCombineColor",
      "ShaderNodeSeparateXYZ",
      "ShaderNodeCombineXYZ",
      "ShaderNodeNormalMap",
      "ShaderNodeBump",
      "ShaderNodeDisplacement",
      "ShaderNodeVectorDisplacement",
      "ShaderNodeWavelength",
      "ShaderNodeFresnel",
      "ShaderNodeLayerWeight",
      "ShaderNodeEmission",
      "ShaderNodeBackground",
      "ShaderNodeMixShader",
      "ShaderNodeAddShader",
      "NodeReroute",
      "NodeFrame",
      "ShaderNodeOutputLight",
  };
  for (const char *candidate : kFastNodes) {
    if (idname == candidate) {
      return true;
    }
  }
  return false;
}

static bool hash_rna_scalar_property(ExactHasher &hasher,
                                     PointerRNA *ptr,
                                     PropertyRNA *prop,
                                     NativeBudget &budget,
                                     int64_t &packed_bytes,
                                     bool runtime = false);

static bool has_dynamic_array_length(PropertyRNA *prop)
{
  return RNA_property_array_check(prop) && (prop->getlength || (prop->flag & PROP_DYNAMIC) != 0);
}

static bool hash_color_band(ExactHasher &hasher, const ColorBand &coba, NativeBudget &budget)
{
  constexpr int kMaxStops = int(sizeof(coba.data) / sizeof(coba.data[0]));
  const int tot = std::clamp<int>(coba.tot, 0, kMaxStops);
  if (!budget.charge_items(1 + tot)) {
    return false;
  }
  hasher.update_str("color_band");
  hasher.update_pod(int16_t(tot));
  hasher.update_pod(coba.cur);
  hasher.update_pod(int8_t(coba.ipotype));
  hasher.update_pod(int8_t(coba.ipotype_hue));
  hasher.update_pod(int8_t(coba.color_mode));
  for (int i = 0; i < tot; i++) {
    const CBData &cb = coba.data[i];
    if (!hasher.update_float(cb.r) || !hasher.update_float(cb.g) || !hasher.update_float(cb.b) ||
        !hasher.update_float(cb.a) || !hasher.update_float(cb.pos))
    {
      PyErr_SetString(PyExc_ValueError, "non_finite");
      return false;
    }
    hasher.update_pod(cb.cur);
  }
  return true;
}

static bool hash_tex_mapping(ExactHasher &hasher, const TexMapping &tm, NativeBudget &budget)
{
  if (tm.ob != nullptr) {
    /* External Object ID dependency: defer to the guarded Python reader. */
    return false;
  }
  if (!budget.charge_items(1)) {
    return false;
  }
  hasher.update_str("tex_mapping");
  if (!hasher.update_floats(tm.loc, 3) || !hasher.update_floats(tm.rot, 3) ||
      !hasher.update_floats(tm.size, 3) || !hasher.update_floats(&tm.mat[0][0], 16) ||
      !hasher.update_floats(tm.min, 3) || !hasher.update_floats(tm.max, 3))
  {
    return false;
  }
  hasher.update_pod(int32_t(tm.flag));
  hasher.update_pod(int8_t(tm.projx));
  hasher.update_pod(int8_t(tm.projy));
  hasher.update_pod(int8_t(tm.projz));
  hasher.update_pod(tm.mapping);
  hasher.update_pod(int32_t(tm.type));
  return true;
}

static bool hash_color_mapping(ExactHasher &hasher, const ColorMapping &cm, NativeBudget &budget)
{
  if (!budget.charge_items(1)) {
    return false;
  }
  hasher.update_str("color_mapping");
  if (!hasher.update_float(cm.bright) || !hasher.update_float(cm.contrast) ||
      !hasher.update_float(cm.saturation) || !hasher.update_float(cm.blend_factor))
  {
    PyErr_SetString(PyExc_ValueError, "non_finite");
    return false;
  }
  if (!hasher.update_floats(cm.blend_color, 3)) {
    return false;
  }
  hasher.update_pod(int32_t(cm.flag));
  hasher.update_pod(cm.blend_type);
  return hash_color_band(hasher, cm.coba, budget);
}

struct ShaderFieldSpec {
  Vector<PropertyRNA *> fields;
  PropertyRNA *prop_color_ramp = nullptr;
  PropertyRNA *prop_tex_mapping = nullptr;
  PropertyRNA *prop_color_mapping = nullptr;
};

using ShaderFieldCache = Map<StructRNA *, ShaderFieldSpec>;

static bool hash_shader_fields(ExactHasher &hasher,
                               PointerRNA ptr,
                               NativeBudget &budget,
                               ShaderFieldCache &cache)
{
  if (ptr.type == nullptr || (ptr.type->flag & STRUCT_RUNTIME) != 0) {
    return false;
  }
  const ShaderFieldSpec &spec = cache.lookup_or_add_cb(ptr.type, [&]() {
    ShaderFieldSpec out;
    for (StructRNA *type = ptr.type; type && type != RNA_ID; type = RNA_struct_base(type)) {
      for (PropertyRNA &prop : type->cont.properties) {
        if ((prop.flag & PROP_EDITABLE) != 0 && (prop.flag & PROP_REGISTER) == 0 &&
            RNA_struct_find_property(&ptr, prop.identifier) == &prop)
        {
          out.fields.append(&prop);
        }
      }
    }
    if (RNA_struct_is_a(ptr.type, RNA_Node)) {
      PropertyRNA *cr = RNA_struct_find_property(&ptr, "color_ramp");
      if (cr != nullptr && cr->type == PROP_POINTER &&
          BPY_angelo_fingerprint_native_rna_field(ptr.type, cr))
      {
        out.prop_color_ramp = cr;
      }
      PropertyRNA *tm = RNA_struct_find_property(&ptr, "texture_mapping");
      if (tm != nullptr && tm->type == PROP_POINTER &&
          BPY_angelo_fingerprint_native_rna_field(ptr.type, tm))
      {
        out.prop_tex_mapping = tm;
      }
      PropertyRNA *cm = RNA_struct_find_property(&ptr, "color_mapping");
      if (cm != nullptr && cm->type == PROP_POINTER &&
          BPY_angelo_fingerprint_native_rna_field(ptr.type, cm))
      {
        out.prop_color_mapping = cm;
      }
    }
    return out;
  });

  hasher.update_str(RNA_struct_identifier(ptr.type));
  hasher.update_pod(int64_t(spec.fields.size()));
  int64_t packed_bytes = 0;
  for (PropertyRNA *prop : spec.fields) {
    if (!BPY_angelo_fingerprint_native_rna_field(ptr.type, prop) ||
        has_dynamic_array_length(prop))
    {
      return false;
    }
    hasher.update_str(prop->identifier.ref());
    if (prop->type == PROP_POINTER) {
      if (!budget.charge_items(1)) {
        return false;
      }
      const PointerRNA target = RNA_property_pointer_get_never_create(&ptr, prop);
      if (target.data == nullptr) {
        hasher.update_pod(uint8_t(0));
      }
      else if (prop->identifier == "parent" && RNA_struct_is_a(ptr.type, RNA_Node) &&
               RNA_struct_is_a(target.type, RNA_Node) && target.owner_id == ptr.owner_id)
      {
        /* The parent is a link within this graph. Its state is hashed in its own node row. */
        hasher.update_pod(uint8_t(1));
        hasher.update_str(static_cast<const bNode *>(target.data)->name);
      }
      else {
        return false;
      }
    }
    else if (prop->type == PROP_COLLECTION ||
             !hash_rna_scalar_property(hasher, &ptr, prop, budget, packed_bytes))
    {
      return false;
    }
  }
  if (spec.prop_color_ramp != nullptr) {
    const PointerRNA target = RNA_property_pointer_get_never_create(&ptr, spec.prop_color_ramp);
    if (target.data == nullptr || !RNA_struct_is_a(target.type, RNA_ColorRamp) ||
        !hash_color_band(hasher, *static_cast<const ColorBand *>(target.data), budget))
    {
      return false;
    }
  }
  if (spec.prop_tex_mapping != nullptr) {
    const PointerRNA target = RNA_property_pointer_get_never_create(&ptr, spec.prop_tex_mapping);
    if (target.data == nullptr || !RNA_struct_is_a(target.type, RNA_TexMapping) ||
        !hash_tex_mapping(hasher, *static_cast<const TexMapping *>(target.data), budget))
    {
      return false;
    }
  }
  if (spec.prop_color_mapping != nullptr) {
    const PointerRNA target = RNA_property_pointer_get_never_create(&ptr, spec.prop_color_mapping);
    if (target.data == nullptr || !RNA_struct_is_a(target.type, RNA_ColorMapping) ||
        !hash_color_mapping(hasher, *static_cast<const ColorMapping *>(target.data), budget))
    {
      return false;
    }
  }
  return true;
}

static bool hash_shader_interface_item(ExactHasher &hasher,
                                       bNodeTree &tree,
                                       const bNodeTreeInterfaceItem &item,
                                       const int64_t max_list,
                                       NativeBudget &budget,
                                       ShaderFieldCache &fields,
                                       const int depth)
{
  /* Hash the hierarchy in sibling order. Looking up each RNA parent/index would rescan it. */
  if (!budget.charge_items(1)) {
    return false;
  }
  if (depth > 32) {
    PyErr_SetString(PyExc_OverflowError, "budget");
    return false;
  }
  PointerRNA ptr = RNA_pointer_create_id_subdata(
      tree.id, RNA_NodeTreeInterfaceItem, const_cast<bNodeTreeInterfaceItem *>(&item));
  if (!hash_shader_fields(hasher, ptr, budget, fields)) {
    return false;
  }
  switch (item.item_type) {
    case NodeTreeInterfaceItemType::Socket: {
      const auto &socket = *reinterpret_cast<const bNodeTreeInterfaceSocket *>(&item);
      /* These facts also determine the generated sockets and are not writable RNA. */
      hasher.update_str(socket.socket_type ? socket.socket_type : "");
      hasher.update_str(socket.identifier ? socket.identifier : "");
      hasher.update_pod(socket.flag);
      return true;
    }
    case NodeTreeInterfaceItemType::Panel: {
      const auto &panel = *reinterpret_cast<const bNodeTreeInterfacePanel *>(&item);
      const Span<const bNodeTreeInterfaceItem *> children = panel.items();
      if (children.size() > max_list) {
        PyErr_SetString(PyExc_OverflowError, "budget");
        return false;
      }
      hasher.update_pod(panel.identifier);
      hasher.update_pod(int64_t(children.size()));
      for (const bNodeTreeInterfaceItem *child : children) {
        if (!child || !hash_shader_interface_item(
                          hasher, tree, *child, max_list, budget, fields, depth + 1))
        {
          return false;
        }
      }
      return true;
    }
  }
  return false;
}

static bool hash_socket(ExactHasher &hasher, const bNodeSocket &socket, const bool is_input)
{
  hasher.update_str(socket.name);
  hasher.update_str(socket.identifier);
  hasher.update_pod(int16_t(socket.type));
  if (is_input) {
    hasher.update_pod(uint8_t(socket.is_directly_linked() ? 1 : 0));
  }
  const void *dv = socket.default_value;
  switch (socket.type) {
    case SOCK_FLOAT:
      if (dv != nullptr) {
        if (!hasher.update_float(static_cast<const bNodeSocketValueFloat *>(dv)->value)) {
          PyErr_SetString(PyExc_ValueError, "non_finite");
          return false;
        }
      }
      break;
    case SOCK_INT:
      if (dv != nullptr) {
        hasher.update_pod(static_cast<const bNodeSocketValueInt *>(dv)->value);
      }
      break;
    case SOCK_BOOLEAN:
      if (dv != nullptr) {
        hasher.update_pod(uint8_t(static_cast<const bNodeSocketValueBoolean *>(dv)->value ? 1 : 0));
      }
      break;
    case SOCK_VECTOR:
      if (dv != nullptr) {
        const auto *vec = static_cast<const bNodeSocketValueVector *>(dv);
        const int dims = (vec->dimensions >= 2 && vec->dimensions <= 4) ? vec->dimensions : 3;
        hasher.update_pod(dims);
        if (!hasher.update_floats(vec->value, size_t(dims))) {
          return false;
        }
      }
      break;
    case SOCK_INT_VECTOR:
      if (dv != nullptr) {
        const auto *vec = static_cast<const bNodeSocketValueIntVector *>(dv);
        const int dims = (vec->dimensions >= 2 && vec->dimensions <= 3) ? vec->dimensions : 3;
        hasher.update_pod(dims);
        hasher.update(vec->value, size_t(dims) * sizeof(int));
      }
      break;
    case SOCK_RGBA:
      if (dv != nullptr) {
        if (!hasher.update_floats(static_cast<const bNodeSocketValueRGBA *>(dv)->value, 4)) {
          return false;
        }
      }
      break;
    case SOCK_ROTATION:
      if (dv != nullptr) {
        if (!hasher.update_floats(static_cast<const bNodeSocketValueRotation *>(dv)->value_euler,
                                  3))
        {
          return false;
        }
      }
      break;
    case SOCK_STRING:
      return !is_input;
    case SOCK_OBJECT:
      return !is_input || !dv || !static_cast<const bNodeSocketValueObject *>(dv)->value;
    case SOCK_MATERIAL:
      return !is_input || !dv || !static_cast<const bNodeSocketValueMaterial *>(dv)->value;
    case SOCK_COLLECTION:
      return !is_input || !dv || !static_cast<const bNodeSocketValueCollection *>(dv)->value;
    case SOCK_IMAGE:
      return !is_input || !dv || !static_cast<const bNodeSocketValueImage *>(dv)->value;
    default:
      break;
  }
  return true;
}

bool BPY_angelo_fingerprint_shader_tree(bNodeTree &tree,
                                        const int64_t max_list,
                                        const int64_t max_items,
                                        const std::chrono::steady_clock::time_point deadline,
                                        AngeloShaderTreeDigest &r_digest)
{
  if (tree.adt != nullptr || tree.type != NTREE_SHADER || tree.typeinfo == nullptr) {
    return false;
  }
  NativeBudget budget;
  budget.max_items = max_items;
  budget.has_deadline = deadline != std::chrono::steady_clock::time_point::max();
  budget.deadline = deadline;
  if (!budget.check_time()) {
    return false;
  }
  tree.ensure_topology_cache();
  const bNodeTree &const_tree = tree;
  const Span<const bNode *> nodes = const_tree.all_nodes();
  const Span<const bNodeLink *> links = const_tree.all_links();
  if (nodes.size() > max_list || links.size() > max_list) {
    PyErr_SetString(PyExc_OverflowError, "budget");
    return false;
  }

  ExactHasher hasher;
  if (!hasher.ok()) {
    PyErr_NoMemory();
    return false;
  }
  hasher.update_str("angelo:shader_tree:v1");
  hasher.update_pod(tree.id.session_uid);
  hasher.update_str(tree.id.name + 2);
  hasher.update_pod(tree.tree_interface.active_index);
  ShaderFieldCache fields;
  if (!hash_shader_fields(hasher, RNA_id_pointer_create(&tree.id), budget, fields) ||
      !hash_shader_interface_item(
          hasher, tree, tree.tree_interface.root_panel.item, max_list, budget, fields, 0))
  {
    return false;
  }

  hasher.update_pod(int64_t(nodes.size()));
  for (const bNode *node : nodes) {
    if (!node || node->id != nullptr || node->typeinfo == nullptr ||
        !is_fast_known_shader_node(node->idname))
    {
      return false;
    }
    const Span<const bNodeSocket *> inputs = node->input_sockets();
    const Span<const bNodeSocket *> outputs = node->output_sockets();
    if (inputs.size() > max_list || outputs.size() > max_list) {
      PyErr_SetString(PyExc_OverflowError, "budget");
      return false;
    }
    if (!budget.charge_items(1 + inputs.size() + outputs.size())) {
      return false;
    }
    hasher.update_str(node->idname);
    const PointerRNA ptr = RNA_pointer_create_id_subdata(
        tree.id, RNA_Node, const_cast<bNode *>(node));
    if (!hash_shader_fields(hasher, ptr, budget, fields)) {
      return false;
    }

    auto hash_sockets = [&](const Span<const bNodeSocket *> sockets, const bool is_input) {
      hasher.update_pod(int64_t(sockets.size()));
      for (const bNodeSocket *socket : sockets) {
        if (!socket || !hash_socket(hasher, *socket, is_input)) {
          return false;
        }
      }
      return true;
    };
    if (!hash_sockets(inputs, true) || !hash_sockets(outputs, false)) {
      return false;
    }
  }

  hasher.update_pod(int64_t(links.size()));
  for (const bNodeLink *link : links) {
    if (!link || !link->fromnode || !link->tonode || !link->fromsock || !link->tosock) {
      return false;
    }
    if (!budget.charge_items(1)) {
      return false;
    }
    hasher.update_str(link->fromnode->name);
    hasher.update_str(link->fromsock->identifier);
    hasher.update_str(link->tonode->name);
    hasher.update_str(link->tosock->identifier);
    hasher.update_pod(uint8_t((link->flag & NODE_LINK_VALID) != 0));
    hasher.update_pod(uint8_t(link->is_muted()));
  }
  const XXH128_hash_t digest = hasher.digest();
  r_digest = {digest.low64, digest.high64, budget.used_items};
  return true;
}

static PyObject *fingerprint_material_nodes_digest(PyObject * /*self*/, PyObject *args)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *py_mat = nullptr;
  Py_ssize_t max_list = 4096;
  long long max_items = -1;
  double timeout_s = -1.0;
  if (!PyArg_ParseTuple(
          args, "O|nLd:material_nodes_digest", &py_mat, &max_list, &max_items, &timeout_s))
  {
    return nullptr;
  }
  const Material *mat = validated_original_id<Material>(py_mat, RNA_Material, ID_MA, "Material");
  if (mat == nullptr) {
    return nullptr;
  }
  if (mat->gp_style != nullptr) {
    Py_RETURN_NONE;
  }

  NativeBudget budget;
  budget.max_items = int64_t(max_items);
  budget.set_timeout(timeout_s);
  if (!budget.charge_items(1)) {
    return nullptr;
  }

  ExactHasher hasher;
  if (!hasher.ok()) {
    return PyErr_NoMemory();
  }
  hasher.update_str("angelo:material:v2");
  hasher.update_pod(mat->id.session_uid);
  hasher.update_str(mat->id.name + 2);
  if (!hasher.update_float(mat->r) || !hasher.update_float(mat->g) ||
      !hasher.update_float(mat->b) || !hasher.update_float(mat->a) ||
      !hasher.update_float(mat->metallic) || !hasher.update_float(mat->roughness) ||
      !hasher.update_float(mat->inflate_bounds))
  {
    PyErr_SetString(PyExc_ValueError, "non_finite");
    return nullptr;
  }
  hasher.update_pod(int32_t(mat->surface_render_method));
  hasher.update_pod(int32_t(mat->displacement_method));
  hasher.update_pod(int32_t(mat->blend_flag));
  hasher.update_pod(int32_t(mat->thickness_mode));
  hasher.update_pod(int32_t(mat->volume_intersection_method));
  hasher.update_pod(mat->index);

  int64_t work_items = 1;
  uint32_t tree_uid = 0;

  /* In Blender 5.3+ all materials use nodes (`Material::use_nodes` is deprecated/0 in DNA). */
  if (mat->nodetree != nullptr) {
    AngeloShaderTreeDigest tree_digest;
    const int64_t remaining_items = max_items >= 0 ? max_items - budget.used_items : -1;
    const auto deadline = budget.has_deadline ? budget.deadline :
                                                std::chrono::steady_clock::time_point::max();
    if (!BPY_angelo_fingerprint_shader_tree(
            *mat->nodetree, max_list, remaining_items, deadline, tree_digest))
    {
      if (PyErr_Occurred()) {
        return nullptr;
      }
      Py_RETURN_NONE;
    }
    tree_uid = mat->nodetree->id.session_uid;
    hasher.update_pod(tree_digest.high);
    hasher.update_pod(tree_digest.low);
    work_items += tree_digest.items;
  }

  PyObject *digest = hasher.hexdigest_py();
  if (digest == nullptr) {
    return nullptr;
  }
  return Py_BuildValue("(NLk)", digest, static_cast<long long>(work_items), (unsigned long)tree_uid);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Staged Program Closure Fingerprinting, Custom-Link & Isolation Checks
 * \{ */

static const ID *validated_original_any_id(PyObject *py_obj)
{
  if (!BPy_StructRNA_Check(py_obj)) {
    PyErr_SetString(PyExc_TypeError, "Expected a Blender ID");
    return nullptr;
  }
  BPy_StructRNA *pyrna = reinterpret_cast<BPy_StructRNA *>(py_obj);
  if (pyrna_struct_validity_check(pyrna) == -1) {
    /* Preserves Blender's ReferenceError on freed StructRNA wrappers. */
    return nullptr;
  }
  if (!pyrna->ptr.has_value()) {
    PyErr_SetString(PyExc_TypeError, "Expected a live Blender ID");
    return nullptr;
  }
  const PointerRNA &ptr = *pyrna->ptr;
  if (ptr.type == nullptr || ptr.data == nullptr || !RNA_struct_is_ID(ptr.type)) {
    PyErr_SetString(PyExc_TypeError, "Expected a Blender ID");
    return nullptr;
  }
  const ID *id = ptr.owner_id;
  if (id == nullptr || ptr.data != id) {
    PyErr_SetString(PyExc_TypeError, "Expected an owning Blender ID");
    return nullptr;
  }
  if ((id->tag & ID_TAG_COPIED_ON_EVAL) != 0 || DEG_is_evaluated_id(id)) {
    PyErr_SetString(PyExc_TypeError, "Evaluated IDs cannot provide an original revision");
    return nullptr;
  }
  return id;
}

static PyObject *fingerprint_settings_storage(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_owner, *py_identities, *py_private_keys;
  Py_ssize_t limit;
  int include_frame;
  if (!fingerprint_require_main_thread() ||
      !PyArg_ParseTuple(args, "OOO!np:settings_storage", &py_owner, &py_identities,
                        &PyTuple_Type, &py_private_keys, &limit, &include_frame))
  {
    return nullptr;
  }
  const ID *owner = validated_original_any_id(py_owner);
  if (!owner) {
    return nullptr;
  }
  if (!PyDict_CheckExact(py_identities) || limit <= 0) {
    PyErr_SetString(PyExc_ValueError, "Expected a settings digest budget and ID correspondence");
    return nullptr;
  }
  Map<uint32_t, uint64_t> identity;
  PyObject *key, *value;
  Py_ssize_t index = 0;
  while (PyDict_Next(py_identities, &index, &key, &value)) {
    const unsigned long uid = PyLong_AsUnsignedLong(key);
    const unsigned long long token = PyLong_AsUnsignedLongLong(value);
    if (PyErr_Occurred() || uid > UINT32_MAX) {
      if (!PyErr_Occurred()) {
        PyErr_SetString(PyExc_ValueError, "Invalid settings digest ID correspondence");
      }
      return nullptr;
    }
    identity.add(uint32_t(uid), uint64_t(token));
  }
  Vector<std::string> private_keys;
  for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(py_private_keys); i++) {
    const char *name = PyUnicode_AsUTF8(PyTuple_GET_ITEM(py_private_keys, i));
    if (!name) {
      return nullptr;
    }
    private_keys.append(name);
  }
  ExactHasher digest;
  MemFileWriteBudget budget{size_t(limit)};
  if (!digest.ok() || !angelo::settings_storage::digest(
                          digest, *const_cast<ID *>(owner), identity, private_keys, include_frame, budget))
  {
    PyErr_SetString(budget.failed ? PyExc_OverflowError : PyExc_ValueError,
                    "The owned settings storage could not be encoded");
    return nullptr;
  }
  return Py_BuildValue("(Nk)", digest.hexdigest_py(), static_cast<unsigned long>(budget.accounted));
}

static bool parse_uid_set(PyObject *py_obj, Set<uint32_t> &out_set)
{
  if (py_obj == nullptr || py_obj == Py_None) {
    return true;
  }
  PyObject *iter = PyObject_GetIter(py_obj);
  if (iter == nullptr) {
    return false;
  }
  while (PyObject *item = PyIter_Next(iter)) {
    const unsigned long uid = PyLong_AsUnsignedLong(item);
    Py_DECREF(item);
    if (uid == static_cast<unsigned long>(-1) && PyErr_Occurred()) {
      Py_DECREF(iter);
      return false;
    }
    out_set.add(uint32_t(uid));
  }
  Py_DECREF(iter);
  return !PyErr_Occurred();
}

struct RnaStructKey {
  const void *data;
  const StructRNA *type;

  bool operator==(const RnaStructKey &other) const
  {
    return data == other.data && type == other.type;
  }

  uint64_t hash() const
  {
    const uint64_t a = uint64_t(uintptr_t(data));
    const uint64_t b = uint64_t(uintptr_t(type));
    return (a * 0x9e3779b97f4a7c15ULL) ^ (b + 0x9e3779b97f4a7c15ULL + (a << 6) + (a >> 2));
  }
};

static bool is_dag_memoizable_rna_struct(const StructRNA *type)
{
  /* Persistent heap-allocated DNA structs that form cross-linked DAGs within an ID
   * (e.g. Bone/PoseBone parent/children/children_recursive/bone, Node/NodeSocket/NodeLink).
   * Never includes transient iterator-owned buffers (material_slots, uv_layers, etc.). */
  return type != nullptr &&
         (RNA_struct_is_a(type, RNA_Bone) || RNA_struct_is_a(type, RNA_PoseBone) ||
          RNA_struct_is_a(type, RNA_EditBone) || RNA_struct_is_a(type, RNA_BoneCollection) ||
          RNA_struct_is_a(type, RNA_Node) || RNA_struct_is_a(type, RNA_NodeSocket) ||
          RNA_struct_is_a(type, RNA_NodeLink) || RNA_struct_is_a(type, RNA_Constraint) ||
          RNA_struct_is_a(type, RNA_Modifier) || RNA_struct_is_a(type, RNA_FCurve) ||
          RNA_struct_is_a(type, RNA_FModifier) || RNA_struct_is_a(type, RNA_NlaTrack) ||
          RNA_struct_is_a(type, RNA_NlaStrip) || RNA_struct_is_a(type, RNA_ActionLayer) ||
          RNA_struct_is_a(type, RNA_ActionStrip) || RNA_struct_is_a(type, RNA_ActionChannelbag) ||
          RNA_struct_is_a(type, RNA_ActionSlot) || RNA_struct_is_a(type, RNA_ShapeKey));
}

struct RnaCollectionGuard {
  CollectionPropertyIterator iter{};
  bool active = false;

  void begin(PointerRNA *ptr, PropertyRNA *prop)
  {
    RNA_property_collection_begin(ptr, prop, &iter);
    active = true;
  }

  ~RnaCollectionGuard()
  {
    if (active) {
      RNA_property_collection_end(&iter);
    }
  }
};

static bool is_rna_skip_prop(const StringRef ident)
{
  /* Exact match to `rna_fields._RNA_SKIP`. */
  static const char *const kSkip[] = {
      "rna_type",
      "users",
      "users_collection",
      "users_scene",
      "original",
      "id_data",
      "library",
      "override_library",
      "asset_data",
      "preview",
      "is_evaluated",
      "is_runtime_data",
      "is_updated",
      "is_updated_data",
      "is_updated_transform",
      "tag",
      "session_uid",
      "is_embedded_data",
      "is_missing",
      "is_library_indirect",
      "is_editable",
      "is_editmode",
      "dimensions",
      "bound_box",
      "matrix_world",
      "matrix_local",
      "dimensions_max",
      "depsgraph",
      "object_instances",
      "evaluated_geometry",
      "storage_type",
      "info",
      "gpu_subdivision_status",
      "angelo_vertex_group_weights",
  };
  for (const char *candidate : kSkip) {
    if (ident == candidate) {
      return true;
    }
  }
  return false;
}

static bool is_mesh_dna_covered_collection(const StringRef ident)
{
  return ident == "vertices" || ident == "edges" || ident == "loops" || ident == "polygons" ||
         ident == "vertex_normals" || ident == "polygon_normals" || ident == "corner_normals" ||
         ident == "loop_triangles" || ident == "loop_triangle_polygons" ||
         ident == "attributes" || ident == "color_attributes";
}

static bool struct_inherits_named(const StructRNA *srna, const StringRef target)
{
  StructRNA *cur = const_cast<StructRNA *>(srna);
  while (cur != nullptr) {
    const char *name = RNA_struct_identifier(cur);
    if (name != nullptr && StringRef(name) == target) {
      return true;
    }
    cur = RNA_struct_base(cur);
  }
  return false;
}

static bool is_element_view_prop(const StructRNA *srna, const StringRef ident)
{
  /* Exact match to `rna_fields.ELEMENT_VIEWS`. */
  const char *srna_name_c = srna ? RNA_struct_identifier(srna) : nullptr;
  const StringRef srna_name = srna_name_c ? StringRef(srna_name_c) : StringRef();
  if (srna_name == "Curves") {
    return ident == "curves" || ident == "points" || ident == "position_data" ||
           ident == "curve_offset_data" || ident == "normals";
  }
  if (srna_name == "PointCloud") {
    return ident == "points";
  }
  if (srna_name == "GreasePencilDrawing") {
    return ident == "curve_offsets";
  }
  if (srna_name == "FCurve") {
    return ident == "keyframe_points" || ident == "sampled_points";
  }
  if (srna_name == "ShapeKey") {
    return ident == "data" || ident == "points";
  }
  if (ident == "data" && struct_inherits_named(srna, "Attribute")) {
    return true;
  }
  return false;
}

static bool is_mutable_closure_id_type(const ID_Type type)
{
  switch (type) {
    case ID_MA:
    case ID_NT:
    case ID_AC:
    case ID_KE:
    case ID_PA:
    case ID_ME:
    case ID_CU_LEGACY:
    case ID_MB:
    case ID_GP:
    case ID_CV:
    case ID_PT:
    case ID_VO:
    case ID_LT:
    case ID_AR:
    case ID_CA:
    case ID_LA:
    case ID_LP:
    case ID_SPK:
      return true;
    default:
      return false;
  }
}

static bool hash_idproperty_node(ExactHasher &hasher,
                                 const IDProperty *idp,
                                 const int depth,
                                 NativeBudget &budget,
                                 int64_t &packed_bytes,
                                 const bool keep_signed_zero = false)
{
  if (depth > 16) {
    PyErr_SetString(PyExc_OverflowError, "budget");
    return false;
  }
  if (!budget.charge_items(1)) {
    return false;
  }
  hasher.update_str(idp->name);
  hasher.update_pod(int8_t(idp->type));
  hasher.update_pod(int8_t(idp->subtype));

  IDProperty *mut_idp = const_cast<IDProperty *>(idp);
  switch (idp->type) {
    case IDP_STRING: {
      const char *str = IDP_string_get(mut_idp);
      const int len = std::max(0, idp->len);
      hasher.update_pod(int32_t(len));
      if (str != nullptr && len > 0) {
        if (!budget.charge_bytes(len)) {
          return false;
        }
        packed_bytes += len;
        hasher.update(str, size_t(len));
      }
      break;
    }
    case IDP_INT:
      hasher.update_pod(int32_t(IDP_int_get(mut_idp)));
      break;
    case IDP_BOOLEAN:
      hasher.update_pod(uint8_t(IDP_bool_get(mut_idp) ? 1 : 0));
      break;
    case IDP_FLOAT:
      if (!hasher.update_float(IDP_float_get(mut_idp), keep_signed_zero)) {
        PyErr_SetString(PyExc_ValueError, "non_finite");
        return false;
      }
      break;
    case IDP_DOUBLE:
      if (!hasher.update_double(IDP_double_get(mut_idp), keep_signed_zero)) {
        PyErr_SetString(PyExc_ValueError, "non_finite");
        return false;
      }
      break;
    case IDP_ID: {
      const ID *ref = fingerprint_original_id(IDP_ID_get(mut_idp));
      if (ref != nullptr) {
        hasher.update_pod(uint8_t(1));
        hasher.update_pod(int16_t(GS(ref->name)));
        hasher.update_pod(ref->session_uid);
      }
      else {
        hasher.update_pod(uint8_t(0));
      }
      break;
    }
    case IDP_ARRAY: {
      const int len = std::max(0, idp->len);
      hasher.update_pod(int32_t(len));
      if (len == 0 || idp->data.pointer == nullptr) {
        break;
      }
      if (idp->subtype == IDP_INT) {
        const int64_t bytes = int64_t(len) * int64_t(sizeof(int));
        if (!budget.charge_bytes(bytes)) {
          return false;
        }
        packed_bytes += bytes;
        hasher.update(IDP_array_int_get(mut_idp), size_t(bytes));
      }
      else if (idp->subtype == IDP_FLOAT) {
        const int64_t bytes = int64_t(len) * int64_t(sizeof(float));
        if (!budget.charge_bytes(bytes)) {
          return false;
        }
        packed_bytes += bytes;
        if (!hasher.update_floats(
                IDP_array_float_get(mut_idp), size_t(len), &budget, keep_signed_zero))
        {
          return false;
        }
      }
      else if (idp->subtype == IDP_DOUBLE) {
        const int64_t bytes = int64_t(len) * int64_t(sizeof(double));
        if (!budget.charge_bytes(bytes)) {
          return false;
        }
        packed_bytes += bytes;
        const double *vals = IDP_array_double_get(mut_idp);
        for (int i = 0; i < len; i++) {
          if ((i & 16383) == 16383 && !budget.check_time()) {
            return false;
          }
          if (!hasher.update_double(vals[i], keep_signed_zero)) {
            PyErr_SetString(PyExc_ValueError, "non_finite");
            return false;
          }
        }
      }
      else if (idp->subtype == IDP_BOOLEAN) {
        const int64_t bytes = int64_t(len) * int64_t(sizeof(int8_t));
        if (!budget.charge_bytes(bytes)) {
          return false;
        }
        packed_bytes += bytes;
        hasher.update(IDP_array_bool_get(mut_idp), size_t(bytes));
      }
      break;
    }
    case IDP_GROUP: {
      Vector<const IDProperty *> children;
      for (const IDProperty &child : idp->data.group) {
        children.append(&child);
      }
      std::sort(children.begin(),
                children.end(),
                [](const IDProperty *a, const IDProperty *b) {
                  return StringRef(a->name) < StringRef(b->name);
                });
      hasher.update_pod(int64_t(children.size()));
      for (const IDProperty *child : children) {
        if (!hash_idproperty_node(hasher, child, depth + 1, budget, packed_bytes, keep_signed_zero)) {
          return false;
        }
      }
      break;
    }
    case IDP_IDPARRAY: {
      const int len = std::max(0, idp->len);
      hasher.update_pod(int32_t(len));
      const IDProperty *arr = IDP_property_array_get(mut_idp);
      if (arr != nullptr) {
        for (int i = 0; i < len; i++) {
          if (!hash_idproperty_node(
                  hasher, &arr[i], depth + 1, budget, packed_bytes, keep_signed_zero))
          {
            return false;
          }
        }
      }
      break;
    }
    default:
      break;
  }
  return true;
}

static bool visit_idproperty_id_links(const IDProperty *idp,
                                     const int depth,
                                     NativeBudget &budget,
                                     const FunctionRef<bool(const ID &)> visit)
{
  if (idp == nullptr) {
    return true;
  }
  if (depth > 16) {
    PyErr_SetString(PyExc_OverflowError, "budget");
    return false;
  }
  if (!budget.charge_items(1)) {
    return false;
  }
  IDProperty *mut_idp = const_cast<IDProperty *>(idp);
  switch (idp->type) {
    case IDP_ID: {
      const ID *target = IDP_ID_get(mut_idp);
      return target == nullptr || visit(*target);
    }
    case IDP_GROUP:
      for (const IDProperty &child : idp->data.group) {
        if (!visit_idproperty_id_links(&child, depth + 1, budget, visit)) {
          return false;
        }
      }
      break;
    case IDP_IDPARRAY: {
      const IDProperty *arr = IDP_property_array_get(mut_idp);
      if (arr != nullptr) {
        for (int i = 0; i < idp->len; i++) {
          if (!visit_idproperty_id_links(&arr[i], depth + 1, budget, visit)) {
            return false;
          }
        }
      }
      break;
    }
    case IDP_ARRAY:
      if (idp->len > 0 && !budget.charge_items(idp->len)) {
        return false;
      }
      break;
    default:
      break;
  }
  return true;
}

static bool program_group_type(StructRNA *type)
{
  if (type == RNA_PropertyGroup) {
    return true;
  }
  if (!RNA_struct_is_a(type, RNA_PropertyGroup)) {
    return false;
  }
  /* Registered groups are private, so RNA_struct_find cannot find them by name. The native
   * walkers all run on the main thread. Do not reuse membership past a registration change. */
  static uint64_t cached_generation = 0;
  static std::unordered_set<const StructRNA *> registered_groups;
  const uint64_t generation = RNA_runtime_declaration_generation();
  if (cached_generation != generation) {
    registered_groups.clear();
    for (const std::unique_ptr<StructRNA> &entry : RNA_blender_rna_get().structs) {
      if (RNA_struct_is_a(entry.get(), RNA_PropertyGroup)) {
        registered_groups.insert(entry.get());
      }
    }
    cached_generation = generation;
  }
  return registered_groups.contains(type);
}

static bool program_stored_field(const PointerRNA &owner, PropertyRNA *prop)
{
  return (RNA_property_flag(prop) & PROP_IDPROPERTY) != 0 &&
         (RNA_property_is_runtime(prop) || RNA_struct_is_a(owner.type, RNA_PropertyGroup));
}

static bool program_field_error(const char *reason, const PointerRNA &owner, PropertyRNA *prop)
{
  PyObject *args = Py_BuildValue(
      "(ssz)", reason, RNA_struct_identifier(owner.type), prop ? RNA_property_identifier(prop) : nullptr);
  if (args) {
    PyErr_SetObject(PyExc_ValueError, args);
    Py_DECREF(args);
  }
  return false;
}

static bool program_field_readable(const PointerRNA &owner, PropertyRNA *prop)
{
  return (!BPY_rna_property_has_python_getter(prop) &&
          (!BPY_rna_property_has_python_enum_items(prop) || program_stored_field(owner, prop))) ||
         program_field_error("rna_python_read", owner, prop);
}

static bool program_dynamic_array_has_storage_reader(const PropertyRNA &prop)
{
  using Role = RNAReadCallbackRole;
  using State = RNAReadCallbackState;
  const RNAReadCallbackSource length = RNA_property_read_callback_source(&prop, Role::ARRAY_LENGTH);
  const RNAReadCallbackSource values = RNA_property_read_callback_source(&prop, Role::GET_ARRAY);
  if (length.state != State::MATCHED || values.state != State::MATCHED || !length.source_file ||
      !values.source_file || !length.source_identifier || !values.source_identifier ||
      (prop.flag & PROP_IDPROPERTY) != 0 ||
      RNA_property_read_callback_source(&prop, Role::GET_ARRAY_EX).state != State::ABSENT ||
      RNA_property_read_callback_source(&prop, Role::GET_ARRAY_TRANSFORM).state != State::ABSENT)
  {
    return false;
  }
  if (length.origin == RNAReadCallbackOrigin::GENERATED_DNA &&
      values.origin == RNAReadCallbackOrigin::GENERATED_DNA)
  {
    return true;
  }
  if (length.origin != RNAReadCallbackOrigin::MANUAL ||
      values.origin != RNAReadCallbackOrigin::MANUAL)
  {
    return false;
  }
  /* These pairs read the size and elements of the same in-memory storage. A compiled
   * callback alone is insufficient: e.g. asking for Image.pixels can load a file. */
  static constexpr struct {
    StringRef file;
    StringRef length;
    StringRef values;
  } storage_readers[] = {
      {"rna_constraint.cc",
       "rna_SplineIKConstraint_joint_bindings_get_length",
       "rna_SplineIKConstraint_joint_bindings_get"},
      {"rna_fcurve.cc",
       "rna_FModifierGenerator_coefficients_get_length",
       "rna_FModifierGenerator_coefficients_get"},
      {"rna_mesh.cc", "rna_MeshPoly_vertices_get_length", "rna_MeshPoly_vertices_get"},
      {"rna_modifier.cc",
       "rna_HookModifier_vertex_indices_get_length",
       "rna_HookModifier_vertex_indices_get"},
      {"rna_nodetree.cc", "rna_NodeInputVector_vector_get_array_length", "rna_NodeInputVector_vector_get"},
      {"rna_nodetree.cc",
       "rna_NodeInputIntVector_vector_get_array_length",
       "rna_NodeInputIntVector_vector_get"},
  };
  for (const auto &reader : storage_readers) {
    if (reader.file == length.source_file && reader.file == values.source_file &&
        reader.length == length.source_identifier && reader.values == values.source_identifier)
    {
      return true;
    }
  }
  return false;
}

template<typename T>
static bool hash_program_dynamic_array(ExactHasher &hasher,
                                       PointerRNA &owner,
                                       const int length,
                                       void (*get)(PointerRNA *, T *),
                                       NativeBudget &budget,
                                       int64_t &packed_bytes)
{
  const int64_t bytes = int64_t(length) * int64_t(sizeof(T));
  if (!budget.charge_items(length) || !budget.charge_bytes(bytes)) {
    return false;
  }
  hasher.update_pod(int32_t(length));
  if (length == 0) {
    return true;
  }
  T small[64];
  Vector<T> large;
  T *values = small;
  if (length > 64) {
    large.resize(length);
    values = large.data();
  }
  get(&owner, values);
  packed_bytes += bytes;
  if constexpr (std::is_same_v<T, float>) {
    return hasher.update_floats(values, size_t(length), &budget);
  }
  else if constexpr (std::is_same_v<T, bool>) {
    for (int i = 0; i < length; i++) {
      hasher.update_pod(uint8_t(values[i]));
    }
  }
  else {
    hasher.update(values, size_t(bytes));
  }
  return budget.check_time();
}

static bool hash_program_dynamic_property(ExactHasher &hasher,
                                          PointerRNA &owner,
                                          PropertyRNA *prop,
                                          NativeBudget &budget,
                                          int64_t &packed_bytes)
{
  if (!program_dynamic_array_has_storage_reader(*prop)) {
    return program_field_error("rna_dynamic_array", owner, prop);
  }
  int dimensions[RNA_MAX_ARRAY_DIMENSION] = {};
  const int length = prop->getlength(&owner, dimensions);
  switch (prop->type) {
    case PROP_BOOLEAN:
      return hash_program_dynamic_array(
          hasher, owner, length, static_cast<BoolPropertyRNA *>(prop)->getarray, budget, packed_bytes);
    case PROP_INT:
      return hash_program_dynamic_array(
          hasher, owner, length, static_cast<IntPropertyRNA *>(prop)->getarray, budget, packed_bytes);
    case PROP_FLOAT:
      return hash_program_dynamic_array(
          hasher, owner, length, static_cast<FloatPropertyRNA *>(prop)->getarray, budget, packed_bytes);
    default:
      return program_field_error("rna_dynamic_array", owner, prop);
  }
}

/** Validate before RNA has an opportunity to remove old storage or cast it as another type. */
static bool compatible_runtime_storage(PointerRNA &owner, PropertyRNA *prop, const IDProperty &value)
{
  if (RNA_property_array_check(prop)) {
    if (has_dynamic_array_length(prop) || value.type != IDP_ARRAY ||
        value.len != prop->totarraylength ||
        value.len < 0 || value.totallen < value.len || (value.len && !value.data.pointer))
    {
      return false;
    }
    return (prop->type == PROP_BOOLEAN && ELEM(value.subtype, IDP_BOOLEAN, IDP_INT)) ||
           (prop->type == PROP_INT && value.subtype == IDP_INT) ||
           (prop->type == PROP_FLOAT && ELEM(value.subtype, IDP_FLOAT, IDP_DOUBLE));
  }
  switch (prop->type) {
    case PROP_BOOLEAN:
      return ELEM(value.type, IDP_BOOLEAN, IDP_INT);
    case PROP_INT:
    case PROP_ENUM:
      return value.type == IDP_INT;
    case PROP_FLOAT:
      return ELEM(value.type, IDP_FLOAT, IDP_DOUBLE);
    case PROP_STRING:
      return value.type == IDP_STRING && value.data.pointer &&
             value.len >= (value.subtype != IDP_STRING_SUB_BYTE);
    case PROP_POINTER: {
      const StructRNA *target = RNA_property_pointer_type(&owner, prop);
      if (target && RNA_struct_is_ID(target)) {
        /* Blender accepts a group as the historical representation of a null ID. */
        return ELEM(value.type, IDP_ID, IDP_GROUP);
      }
      return RNA_struct_is_a(target, RNA_PropertyGroup) && value.type == IDP_GROUP;
    }
    case PROP_COLLECTION:
      return value.type == IDP_IDPARRAY && value.len >= 0 && value.totallen >= value.len &&
             (value.len == 0 || value.data.pointer);
    default:
      return false;
  }
}

static bool program_runtime_storage(PointerRNA &owner,
                                    PropertyRNA *prop,
                                    const IDProperty *&stored)
{
  stored = nullptr;
  const IDProperty *group = RNA_struct_system_idprops(&owner, false);
  if (group && group->type != IDP_GROUP) {
    return program_field_error("rna_storage", owner, prop);
  }
  if (group) {
    stored = IDP_GetPropertyFromGroup(group, RNA_property_identifier(prop));
  }
  return !stored || compatible_runtime_storage(owner, prop, *stored) ||
         program_field_error("rna_storage", owner, prop);
}

/** The native and Python walkers share the raw storage preflight on directly read fields. */
static PyObject *fingerprint_validate_runtime_storage(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_owner, *py_prop;
  if (!fingerprint_require_main_thread() ||
      !PyArg_ParseTuple(args, "OO:validate_runtime_storage", &py_owner, &py_prop))
  {
    return nullptr;
  }
  const PointerRNA *owner = pyrna_struct_as_ptr(py_owner, RNA_AnyType);
  if (!owner) {
    return nullptr;
  }
  const PointerRNA *declaration = pyrna_struct_as_ptr(py_prop, RNA_Property);
  if (!declaration) {
    return nullptr;
  }
  PointerRNA holder = *owner;
  auto *prop = static_cast<PropertyRNA *>(declaration->data);
  if (!prop || RNA_property_is_idprop(prop) ||
      RNA_struct_find_property(&holder, prop->identifier) != prop)
  {
    PyErr_SetString(PyExc_TypeError, "Expected the effective RNA declaration");
    return nullptr;
  }
  const IDProperty *stored;
  if (program_stored_field(holder, prop) && !program_runtime_storage(holder, prop, stored)) {
    return nullptr;
  }
  Py_RETURN_NONE;
}

/** Property sets are stable throughout a callback-free native walk. Reuse effective declarations
 * across collection rows, links and datablocks in this check. */
class ProgramRnaDeclarations {
  Map<StructRNA *, std::unique_ptr<Vector<PropertyRNA *>>> fields_;
  Map<StructRNA *, bool> wrappers_;

  static bool uses_native_wrapper(StructRNA *type)
  {
    auto *wrapper = static_cast<PyTypeObject *>(RNA_struct_py_type_get(type));
    if (!wrapper) {
      /* Generated layouts can be read from their data without a Python class. */
      return !program_group_type(type);
    }
    return program_wrapper_slots_readable(wrapper, angelo_exact_compiled_base(type));
  }

 public:
  bool wrapper_readable(const PointerRNA &holder)
  {
    /* Check the wrapper's construction and read hooks without dispatching them. Cache the
     * result only for this native walk, while declarations cannot change. */
    if ((holder.type->flag & STRUCT_RUNTIME) == 0 ||
        wrappers_.lookup_or_add_cb(holder.type, [&]() { return uses_native_wrapper(holder.type); }))
    {
      return true;
    }
    return PyErr_Occurred() ? false : program_field_error("rna_python_read", holder, nullptr);
  }

  const Vector<PropertyRNA *> &fields(PointerRNA &holder)
  {
    return *fields_.lookup_or_add_cb(holder.type, [&]() {
      auto fields = std::make_unique<Vector<PropertyRNA *>>();
      PointerRNA definition{nullptr, RNA_Struct, holder.type};
      RnaCollectionGuard iter;
      iter.begin(&definition, RNA_struct_find_property(&definition, "properties"));
      for (; iter.iter.valid; RNA_property_collection_next(&iter.iter)) {
        auto *prop = static_cast<PropertyRNA *>(iter.iter.ptr.data);
        if (prop && !RNA_property_is_idprop(prop) &&
            RNA_struct_find_property(&holder, prop->identifier) == prop &&
            !skip_storage_less_python_getter(prop))
        {
          fields->append(prop);
        }
      }
      return fields;
    });
  }
};

static bool program_pointer(PointerRNA &holder, PropertyRNA *prop, PointerRNA &child)
{
  if (!program_field_readable(holder, prop)) {
    return false;
  }
  if (!program_stored_field(holder, prop)) {
    child = RNA_property_pointer_get_never_create(&holder, prop);
    return true;
  }
  const IDProperty *stored;
  if (!program_runtime_storage(holder, prop, stored)) {
    return false;
  }
  if (!stored) {
    return true;
  }
  StructRNA *target = RNA_property_pointer_type(&holder, prop);
  if (RNA_struct_is_ID(target)) {
    if (stored->type == IDP_ID) {
      child = RNA_id_pointer_create(IDP_ID_get(stored));
    }
  }
  else {
    child = RNA_pointer_create_with_parent(holder, target, const_cast<IDProperty *>(stored));
  }
  return true;
}

template<typename Visit>
static bool visit_program_collection(PointerRNA &holder, PropertyRNA *prop, const Visit &visit)
{
  if (!program_field_readable(holder, prop)) {
    return false;
  }
  if (!program_stored_field(holder, prop)) {
    RnaCollectionGuard iter;
    iter.begin(&holder, prop);
    for (; iter.iter.valid; RNA_property_collection_next(&iter.iter)) {
      if (!visit(iter.iter.ptr)) {
        return false;
      }
    }
    return true;
  }
  const IDProperty *stored;
  if (!program_runtime_storage(holder, prop, stored)) {
    return false;
  }
  if (stored && stored->len) {
    auto *row = IDP_property_array_get(const_cast<IDProperty *>(stored));
    StructRNA *type = static_cast<CollectionPropertyRNA *>(prop)->item_type;
    for (int i = 0; i < stored->len; i++) {
      if (row[i].type != IDP_GROUP || !RNA_struct_is_a(type, RNA_PropertyGroup)) {
        return program_field_error("rna_storage", holder, prop);
      }
      if (!visit(RNA_pointer_create_with_parent(holder, type, &row[i]))) {
        return false;
      }
    }
  }
  return true;
}

template<typename Visit>
static bool visit_program_links(PointerRNA &holder,
                                ProgramRnaDeclarations &declarations,
                                const bool include_mesh_materials,
                                const bool &fallback_needed,
                                const Visit &visit)
{
  const bool group = program_group_type(holder.type);
  const bool mesh = RNA_struct_is_a(holder.type, RNA_Mesh);
  for (PropertyRNA *prop : declarations.fields(holder)) {
    const PropertyType type = RNA_property_type(prop);
    if (type != PROP_POINTER && type != PROP_COLLECTION) {
      continue;
    }
    const StringRef name = prop->identifier.ref();
    const bool runtime = RNA_property_is_runtime(prop);
    if (is_rna_skip_prop(name) && !(group && runtime)) {
      continue;
    }
    bool ok;
    if (type == PROP_POINTER) {
      PointerRNA child;
      ok = program_pointer(holder, prop, child) && visit(child);
    }
    else {
      const bool skip_mesh = mesh && !(include_mesh_materials && name == "materials");
      if (!runtime && (skip_mesh || is_element_view_prop(holder.type, name))) {
        continue;
      }
      ok = visit_program_collection(holder, prop, [&](const PointerRNA &child) {
        return !fallback_needed && visit(child);
      });
    }
    if (!ok || fallback_needed) {
      return ok || (fallback_needed && !PyErr_Occurred());
    }
  }
  return true;
}

static bool collect_block_embedded_links(const ID *block,
                                         NativeBudget &budget,
                                         Vector<const ID *> &out_links,
                                         ProgramRnaDeclarations &declarations,
                                         bool &fallback_needed)
{
  /* Declared RNA cannot enumerate stored links whose declaration was removed or shadowed.
   * Both IDProperty maps still own those references and Blender keeps them in saved files. */
  auto collect_link = [&](const ID &target) {
    out_links.append(fingerprint_original_id(&target));
    return true;
  };
  if (!visit_idproperty_id_links(block->properties, 0, budget, collect_link) ||
      !visit_idproperty_id_links(block->system_properties, 0, budget, collect_link))
  {
    return false;
  }
  PointerRNA root = RNA_id_pointer_create(const_cast<ID *>(block));
  if (root.type == nullptr || root.data == nullptr) {
    return true;
  }

  /* Inline DFS while RnaCollectionGuard iterators remain alive so collection items backed by
   * iterator-owned temporary arrays (e.g. material_slots, action_suitable_slots) never dangle. */
  Vector<RnaStructKey> active_stack;
  Set<RnaStructKey> visited_dag;
  auto visit = [&](auto &&self, PointerRNA holder, const int depth) -> bool {
    if (holder.type == nullptr || holder.data == nullptr) {
      return true;
    }
    if (!declarations.wrapper_readable(holder)) {
      return false;
    }
    if (depth > 32) {
      fallback_needed = true;
      return true;
    }
    const RnaStructKey key{holder.data, holder.type};
    for (const RnaStructKey &anc : active_stack) {
      if (anc == key) {
        return true;
      }
    }
    const bool memoizable = is_dag_memoizable_rna_struct(holder.type);
    if (memoizable && visited_dag.contains(key)) {
      return true;
    }
    if (!budget.charge_items(1)) {
      return false;
    }
    active_stack.append(key);
    auto handle_child = [&](const PointerRNA &child) {
      if (child.data == nullptr || child.type == nullptr) {
        return true;
      }
      if (RNA_struct_is_ID(child.type) && child.data == child.owner_id) {
        out_links.append(fingerprint_original_id(child.owner_id));
        return true;
      }
      return self(self, child, depth + 1);
    };
    const bool ok = visit_program_links(holder, declarations, false, fallback_needed, handle_child);
    if (ok && !fallback_needed && memoizable) {
      visited_dag.add(key);
    }
    active_stack.pop_last();
    return ok;
  };

  if (!visit(visit, root, 0)) {
    return false;
  }
  /* Material pointers live in a Mesh RNA collection skipped above for topology speed. */
  if (OB_DATA_SUPPORT_ID(GS(block->name))) {
    short *totcol_p = BKE_id_material_len_p(const_cast<ID *>(block));
    Material ***matar_p = BKE_id_material_array_p(const_cast<ID *>(block));
    if (totcol_p != nullptr && matar_p != nullptr && *matar_p != nullptr) {
      const short totcol = *totcol_p;
      Material **matar = *matar_p;
      for (short i = 0; i < totcol; i++) {
        if (matar[i] != nullptr) {
          out_links.append(&matar[i]->id);
        }
      }
    }
  }
  return true;
}

static bool collect_stage_serialized_links(const ID &block,
                                           NativeBudget &budget,
                                           Vector<const ID *> &out_links)
{
  /* Walk what the .blend keeps, including IDProperties on embedded nodes and sockets.
   * A declaration can be removed without releasing its saved reference. */
  const auto collect = [&](LibraryIDLinkCallbackData *link) -> int {
    if (!budget.charge_items(1)) {
      return IDWALK_RET_STOP_ITER;
    }
    if (*link->id_pointer != nullptr &&
        (link->cb_flag & (IDWALK_CB_EMBEDDED | IDWALK_CB_LOOPBACK | IDWALK_CB_INTERNAL |
                          IDWALK_CB_READFILE_IGNORE | IDWALK_CB_WRITEFILE_IGNORE |
                          IDWALK_CB_HASH_IGNORE)) == 0)
    {
      const ID *target = fingerprint_original_id(*link->id_pointer);
      if (target != nullptr) {
        out_links.append(target);
      }
    }
    return IDWALK_RET_NOP;
  };
  BKE_library_foreach_ID_link_bounded(
      const_cast<ID *>(&block), collect, [&](const int depth, const int64_t items) {
        if (depth > 16) {
          PyErr_SetString(PyExc_OverflowError, "budget");
          return false;
        }
        return budget.charge_items(items);
      });
  return !PyErr_Occurred();
}

static bool discover_mutable_closure(const Object *root_obj,
                                     const Set<uint32_t> *borrowed_uids,
                                     const int64_t max_ids,
                                     NativeBudget &budget,
                                     Vector<const ID *> &out_blocks,
                                     ProgramRnaDeclarations &declarations,
                                     bool &fallback_needed)
{
  Set<uint32_t> seen;
  Vector<const ID *> stack;
  stack.append(&root_obj->id);

  while (!stack.is_empty()) {
    const ID *block = fingerprint_original_id(stack.pop_last());
    if (block == nullptr) {
      continue;
    }
    if (borrowed_uids != nullptr && borrowed_uids->contains(block->session_uid)) {
      continue;
    }
    if (!seen.add(block->session_uid)) {
      continue;
    }
    out_blocks.append(block);
    if (max_ids >= 0 && int64_t(out_blocks.size()) > max_ids) {
      PyErr_SetString(PyExc_OverflowError, "max_ids");
      return false;
    }
    Vector<const ID *> links;
    if (!collect_block_embedded_links(block, budget, links, declarations, fallback_needed)) {
      return false;
    }
    if (fallback_needed) {
      return true;
    }
    for (const ID *dep : links) {
      if (dep != nullptr && is_mutable_closure_id_type(GS(dep->name))) {
        stack.append(dep);
      }
    }
  }
  return true;
}

static bool hash_mesh_closure_dna(ExactHasher &hasher,
                                  const Mesh &mesh,
                                  NativeBudget &budget,
                                  int64_t &packed_bytes,
                                  bool &fallback_needed)
{
  hasher.update_str("angelo:mesh_closure_dna:v1");
  const int32_t counts[4] = {mesh.verts_num, mesh.edges_num, mesh.faces_num, mesh.corners_num};
  hasher.update_pod(counts);

  const Span<float3> positions = mesh.vert_positions();
  if (!budget.charge_bytes(positions.size_in_bytes())) {
    return false;
  }
  if (!hasher.update_floats(reinterpret_cast<const float *>(positions.data()),
                            size_t(positions.size()) * 3,
                            &budget))
  {
    return false;
  }
  packed_bytes += positions.size_in_bytes();

  const Span<int2> edges = mesh.edges();
  if (!budget.charge_bytes(edges.size_in_bytes())) {
    return false;
  }
  hasher.update(edges.data(), size_t(edges.size_in_bytes()));
  packed_bytes += edges.size_in_bytes();

  const Span<int> face_offsets = mesh.face_offsets();
  if (!budget.charge_bytes(face_offsets.size_in_bytes())) {
    return false;
  }
  hasher.update(face_offsets.data(), size_t(face_offsets.size_in_bytes()));
  packed_bytes += face_offsets.size_in_bytes();

  const Span<int> corner_verts = mesh.corner_verts();
  if (!budget.charge_bytes(corner_verts.size_in_bytes())) {
    return false;
  }
  hasher.update(corner_verts.data(), size_t(corner_verts.size_in_bytes()));
  packed_bytes += corner_verts.size_in_bytes();

  const Span<int> corner_edges = mesh.corner_edges();
  if (!budget.charge_bytes(corner_edges.size_in_bytes())) {
    return false;
  }
  hasher.update(corner_edges.data(), size_t(corner_edges.size_in_bytes()));
  packed_bytes += corner_edges.size_in_bytes();

  hasher.update_str("deform_verts");
  const Span<MDeformVert> dverts = mesh.deform_verts();
  for (const int64_t v_idx : dverts.index_range()) {
    if ((v_idx & 16383) == 16383 && !budget.check_time()) {
      return false;
    }
    const MDeformVert &dv = dverts[v_idx];
    if (dv.totweight <= 0 || dv.dw == nullptr) {
      continue;
    }
    const int64_t row_bytes = int64_t(dv.totweight) * 12;
    if (!budget.charge_items(dv.totweight) || !budget.charge_bytes(row_bytes)) {
      return false;
    }
    const int32_t vert_i = int32_t(v_idx);
    for (int j = 0; j < dv.totweight; j++) {
      const MDeformWeight &dw = dv.dw[j];
      hasher.update_pod(vert_i);
      hasher.update_pod(dw.def_nr);
      if (!hasher.update_float(dw.weight)) {
        PyErr_SetString(PyExc_ValueError, "non_finite");
        return false;
      }
    }
    packed_bytes += row_bytes;
  }

  hasher.update_str("uv_active");
  hasher.update_str(mesh.active_uv_map_name());
  hasher.update_str(mesh.default_uv_map_name());

  const bke::AttributeAccessor attrs = mesh.attributes();
  struct ClosureAttr {
    StringRefNull name;
    bke::AttrDomain domain;
    bke::AttrType data_type;
    bke::GAttributeReader reader;
  };
  Vector<ClosureAttr> stored;
  bool has_string_attr = false;
  attrs.foreach_attribute([&](const bke::AttributeIter &iter) {
    if (has_string_attr) {
      iter.stop();
      return;
    }
    if (!iter.storage_type.has_value()) {
      return;
    }
    const StringRef name = iter.name;
    if (name == "position" || name == ".edge_verts" || name == ".corner_vert" ||
        name == ".corner_edge")
    {
      return;
    }
    if (iter.data_type == bke::AttrType::String) {
      has_string_attr = true;
      iter.stop();
      return;
    }
    stored.append({iter.name, iter.domain, iter.data_type, iter.get()});
  });
  if (has_string_attr) {
    fallback_needed = true;
    return true;
  }
  std::sort(stored.begin(), stored.end(), [](const ClosureAttr &a, const ClosureAttr &b) {
    if (a.name != b.name) {
      return a.name < b.name;
    }
    if (a.domain != b.domain) {
      return int(a.domain) < int(b.domain);
    }
    return int(a.data_type) < int(b.data_type);
  });
  hasher.update_pod(int64_t(stored.size()));
  for (const ClosureAttr &entry : stored) {
    if (!entry.reader) {
      continue;
    }
    hasher.update_str(entry.name);
    hasher.update_pod(int8_t(entry.domain));
    hasher.update_pod(int16_t(entry.data_type));
    hasher.update_pod(int64_t(entry.reader.varray.size()));
    if (!hash_varray(hasher, entry.data_type, entry.reader.varray, budget, packed_bytes)) {
      return false;
    }
  }
  return true;
}

static bool hash_rna_scalar_property(ExactHasher &hasher,
                                     PointerRNA *ptr,
                                     PropertyRNA *prop,
                                     NativeBudget &budget,
                                     int64_t &packed_bytes,
                                     const bool runtime)
{
  const PropertyType ptype = RNA_property_type(prop);
  const bool is_array = RNA_property_array_check(prop);
  BLI_assert(!has_dynamic_array_length(prop));
  switch (ptype) {
    case PROP_BOOLEAN:
      if (is_array) {
        const int len = prop->totarraylength;
        hasher.update_pod(int32_t(len));
        if (len > 0) {
          if (!budget.charge_items(len)) {
            return false;
          }
          bool stack_buf[64];
          Vector<bool> heap_buf;
          bool *vals = stack_buf;
          if (len > 64) {
            heap_buf.resize(len);
            vals = heap_buf.data();
          }
          RNA_property_boolean_get_array(ptr, prop, vals);
          for (int i = 0; i < len; i++) {
            hasher.update_pod(uint8_t(vals[i] ? 1 : 0));
          }
        }
      }
      else {
        if (!budget.charge_items(1)) {
          return false;
        }
        hasher.update_pod(uint8_t(RNA_property_boolean_get(ptr, prop) ? 1 : 0));
      }
      break;
    case PROP_INT:
      if (is_array) {
        const int len = prop->totarraylength;
        hasher.update_pod(int32_t(len));
        if (len > 0) {
          if (!budget.charge_items(len)) {
            return false;
          }
          int stack_buf[64];
          Vector<int> heap_buf;
          int *vals = stack_buf;
          if (len > 64) {
            heap_buf.resize(len);
            vals = heap_buf.data();
          }
          RNA_property_int_get_array(ptr, prop, vals);
          hasher.update(vals, size_t(len) * sizeof(int));
        }
      }
      else {
        if (!budget.charge_items(1)) {
          return false;
        }
        hasher.update_pod(int32_t(RNA_property_int_get(ptr, prop)));
      }
      break;
    case PROP_FLOAT:
      if (is_array) {
        const int len = prop->totarraylength;
        hasher.update_pod(int32_t(len));
        if (len > 0) {
          if (!budget.charge_items(len)) {
            return false;
          }
          float stack_buf[64];
          Vector<float> heap_buf;
          float *vals = stack_buf;
          if (len > 64) {
            heap_buf.resize(len);
            vals = heap_buf.data();
          }
          RNA_property_float_get_array(ptr, prop, vals);
          if (!hasher.update_floats(vals, size_t(len), &budget, runtime)) {
            return false;
          }
        }
      }
      else {
        if (!budget.charge_items(1)) {
          return false;
        }
        if (!hasher.update_float(RNA_property_float_get(ptr, prop), runtime)) {
          PyErr_SetString(PyExc_ValueError, "non_finite");
          return false;
        }
      }
      break;
    case PROP_ENUM:
      if (!budget.charge_items(1)) {
        return false;
      }
      hasher.update_pod(int32_t(RNA_property_enum_get(ptr, prop)));
      break;
    case PROP_STRING: {
      if (!budget.charge_items(1)) {
        return false;
      }
      char fixed_buf[256];
      int len = 0;
      char *str = RNA_property_string_get_alloc(ptr, prop, fixed_buf, sizeof(fixed_buf), &len);
      if (str != nullptr) {
        const int safe_len = std::max(0, len);
        if (safe_len > 0) {
          if (!budget.charge_bytes(safe_len)) {
            if (str != fixed_buf) {
              MEM_delete(str);
            }
            return false;
          }
          packed_bytes += safe_len;
        }
        hasher.update_str(StringRef(str, safe_len));
        if (str != fixed_buf) {
          MEM_delete(str);
        }
      }
      else {
        hasher.update_pod(uint32_t(0));
      }
      break;
    }
    default:
      break;
  }
  return true;
}

static StringRef runtime_string(const IDProperty &stored)
{
  return StringRef(IDP_string_get(&stored), stored.len - (stored.subtype != IDP_STRING_SUB_BYTE));
}

static bool same_declared_value(const double stored, const double value)
{
  return stored == value && std::isfinite(stored) && std::signbit(stored) == std::signbit(value);
}

template<typename T, typename Declaration>
static bool stored_array_is_default(const T *values, const Declaration &prop)
{
  for (unsigned int i = 0; i < prop.totarraylength; i++) {
    const auto value = prop.defaultarray ? prop.defaultarray[i] : prop.defaultvalue;
    if (!same_declared_value(values[i], value)) {
      return false;
    }
  }
  return true;
}

static bool stored_scalar_is_default(PropertyRNA *prop, const IDProperty &stored)
{
  switch (prop->type) {
    case PROP_BOOLEAN: {
      const auto &decl = *static_cast<BoolPropertyRNA *>(prop);
      if (stored.type == IDP_ARRAY) {
        return stored.subtype == IDP_BOOLEAN ?
                   stored_array_is_default(IDP_array_bool_get(&stored), decl) :
                   stored_array_is_default(IDP_array_int_get(&stored), decl);
      }
      return IDP_int_or_bool_get(&stored) == decl.defaultvalue;
    }
    case PROP_INT: {
      const auto &decl = *static_cast<IntPropertyRNA *>(prop);
      return stored.type == IDP_ARRAY ?
                 stored_array_is_default(IDP_array_int_get(&stored), decl) :
                 IDP_int_get(&stored) == decl.defaultvalue;
    }
    case PROP_FLOAT: {
      const auto &decl = *static_cast<FloatPropertyRNA *>(prop);
      if (stored.type == IDP_ARRAY) {
        return stored.subtype == IDP_FLOAT ?
                   stored_array_is_default(IDP_array_float_get(&stored), decl) :
                   stored_array_is_default(IDP_array_double_get(&stored), decl);
      }
      return same_declared_value(stored.type == IDP_FLOAT ? IDP_float_get(&stored) :
                                                           IDP_double_get(&stored),
                                 decl.defaultvalue);
    }
    case PROP_ENUM:
      return IDP_int_get(&stored) == RNA_property_enum_get_declared_default(prop);
    case PROP_STRING: {
      const char *value = static_cast<StringPropertyRNA *>(prop)->defaultvalue;
      return runtime_string(stored) == (value ? StringRef(value) : StringRef());
    }
    case PROP_POINTER:
      return stored.type == IDP_ID ? IDP_ID_get(&stored) == nullptr : stored.len == 0;
    case PROP_COLLECTION:
      return stored.len == 0;
    default:
      return false;
  }
}

static void hash_group_enum(ExactHasher &hasher, PropertyRNA *prop, const int value)
{
  if (BPY_rna_property_has_python_enum_items(prop)) {
    hasher.update_pod(value);
    return;
  }
  const auto &decl = *static_cast<EnumPropertyRNA *>(prop);
  const bool flags = (prop->flag & PROP_ENUM_FLAG) != 0;
  Vector<StringRef, 4> identifiers;
  for (int i = 0; decl.item && i < decl.totitem; i++) {
    const EnumPropertyItem &item = decl.item[i];
    if (item.identifier && item.identifier[0] &&
        (flags ? (value & item.value) != 0 : value == item.value))
    {
      identifiers.append(item.identifier);
      if (!flags) {
        break;
      }
    }
  }
  std::sort(identifiers.begin(), identifiers.end());
  const auto end = std::unique(identifiers.begin(), identifiers.end());
  hasher.update_pod(int32_t(end - identifiers.begin()));
  for (auto it = identifiers.begin(); it != end; ++it) {
    hasher.update_str(*it);
  }
}

template<typename Declaration>
static bool hash_declared_number(ExactHasher &hasher, const Declaration &prop)
{
  const unsigned int count = std::max(1u, prop.totarraylength);
  for (unsigned int i = 0; i < count; i++) {
    const auto number = prop.defaultarray && prop.totarraylength ? prop.defaultarray[i] :
                                                                  prop.defaultvalue;
    if constexpr (std::is_same_v<decltype(prop.defaultvalue), float>) {
      if (!hasher.update_float(number, true)) {
        PyErr_SetString(PyExc_ValueError, "non_finite");
        return false;
      }
    }
    else {
      hasher.update_pod(number);
    }
  }
  return true;
}

/** Hash each group's declaration once, including pointer defaults. Stored overrides are a second,
 * sparse layer. A group allocated by an RNA read has the same fingerprint as an unset pointer. */
class ProgramGroupHash {
  ProgramRnaDeclarations &declarations_;
  NativeBudget &budget_;
  int64_t &packed_bytes_;
  Map<StructRNA *, XXH128_hash_t> defaults_;

  bool hash_defaults(ExactHasher &destination, StructRNA *type)
  {
    if (const XXH128_hash_t *known = defaults_.lookup_ptr(type)) {
      destination.update_pod(*known);
      return true;
    }
    ExactHasher hasher;
    if (!hasher.ok()) {
      PyErr_NoMemory();
      return false;
    }
    VectorSet<StructRNA *> types;
    types.add(type);
    for (int64_t i = 0; i < types.size(); i++) {
      PointerRNA definition{nullptr, types[i], nullptr};
      hasher.update_str(RNA_struct_identifier(definition.type));
      for (PropertyRNA *prop : declarations_.fields(definition)) {
        if (!budget_.charge_items(1 + prop->totarraylength)) {
          return false;
        }
        hasher.update_str(prop->identifier.ref());
        hasher.update_pod(int8_t(prop->type));
        hasher.update_pod(prop->arraydimension);
        for (unsigned int dimension = 0; dimension < prop->arraydimension; dimension++) {
          hasher.update_pod(prop->arraylength[dimension]);
        }
        switch (prop->type) {
          case PROP_POINTER: {
            StructRNA *target = static_cast<PointerPropertyRNA *>(prop)->pointer_type;
            int64_t ordinal = -1;
            if (RNA_property_is_runtime(prop) && program_group_type(target)) {
              types.add(target);
              ordinal = types.index_of(target);
            }
            hasher.update_pod(ordinal);
            break;
          }
          case PROP_BOOLEAN:
            if (!hash_declared_number(hasher, *static_cast<BoolPropertyRNA *>(prop))) {
              return false;
            }
            break;
          case PROP_INT:
            if (!hash_declared_number(hasher, *static_cast<IntPropertyRNA *>(prop))) {
              return false;
            }
            break;
          case PROP_FLOAT:
            if (!hash_declared_number(hasher, *static_cast<FloatPropertyRNA *>(prop))) {
              return false;
            }
            break;
          case PROP_ENUM:
            hash_group_enum(hasher, prop, RNA_property_enum_get_declared_default(prop));
            break;
          case PROP_STRING: {
            const char *value = static_cast<StringPropertyRNA *>(prop)->defaultvalue;
            const StringRef str = value ? StringRef(value) : StringRef();
            if (!budget_.charge_bytes(str.size())) {
              return false;
            }
            packed_bytes_ += str.size();
            hasher.update_str(str);
            break;
          }
          default:
            break;
        }
      }
      hasher.update_str("");
    }
    const XXH128_hash_t digest = hasher.digest();
    defaults_.add(type, digest);
    destination.update_pod(digest);
    return true;
  }

 public:
  ProgramGroupHash(ProgramRnaDeclarations &declarations, NativeBudget &budget, int64_t &packed_bytes)
      : declarations_(declarations), budget_(budget), packed_bytes_(packed_bytes)
  {
  }

  bool hash(ExactHasher &destination,
            StructRNA *type,
            PointerRNA group,
            const int depth,
            const bool collection_row,
            bool *r_has_overrides = nullptr);
};

bool ProgramGroupHash::hash(ExactHasher &destination,
                           StructRNA *type,
                           PointerRNA group,
                           const int depth,
                           const bool collection_row,
                           bool *r_has_overrides)
{
  if ((group.data && !declarations_.wrapper_readable(group)) || !hash_defaults(destination, type)) {
    return false;
  }
  const auto *storage = static_cast<const IDProperty *>(group.data);
  bool has_overrides = false;
  Vector<const IDProperty *> keys;
  if (storage && storage->len) {
    if (depth > 32 || !budget_.charge_items(1 + storage->len)) {
      PyErr_SetString(PyExc_OverflowError, "budget");
      return false;
    }
    for (const IDProperty &stored : storage->data.group) {
      keys.append(&stored);
    }
    std::sort(keys.begin(), keys.end(), [](const IDProperty *a, const IDProperty *b) {
      return StringRef(a->name) < StringRef(b->name);
    });
  }
  for (const IDProperty *stored : keys) {
    PropertyRNA *prop = RNA_struct_find_property(&group, UString(stored->name));
    if (!prop || !program_stored_field(group, prop)) {
      has_overrides = true;
      destination.update_pod(uint8_t(1));
      if (!hash_idproperty_node(destination, stored, 0, budget_, packed_bytes_, true)) {
        return false;
      }
      continue;
    }
    if (!compatible_runtime_storage(group, prop, *stored)) {
      return program_field_error("rna_storage", group, prop);
    }
    if (prop->type == PROP_POINTER) {
      StructRNA *target = RNA_property_pointer_type(&group, prop);
      if (program_group_type(target)) {
        PointerRNA child = RNA_pointer_create_with_parent(
            group, target, const_cast<IDProperty *>(stored));
        ExactHasher overrides;
        if (!overrides.ok()) {
          PyErr_NoMemory();
          return false;
        }
        bool child_has_overrides = false;
        if (!hash(overrides, target, child, depth + 1, false, &child_has_overrides)) {
          return false;
        }
        if (child_has_overrides) {
          has_overrides = true;
          destination.update_pod(uint8_t(2));
          destination.update_str(prop->identifier.ref());
          destination.update_pod(overrides.digest());
        }
        continue;
      }
    }
    if (stored_scalar_is_default(prop, *stored)) {
      continue;
    }
    has_overrides = true;
    if (prop->type == PROP_COLLECTION) {
      destination.update_pod(uint8_t(3));
      destination.update_str(prop->identifier.ref());
      destination.update_pod(stored->len);
      if (!visit_program_collection(group, prop, [&](const PointerRNA &row) {
            return hash(destination, row.type, row, depth + 1, true);
          }))
      {
        return false;
      }
    }
    else {
      destination.update_pod(uint8_t(1));
      if (!hash_idproperty_node(destination, stored, 0, budget_, packed_bytes_, true)) {
        return false;
      }
      if (prop->type == PROP_ENUM) {
        hash_group_enum(destination, prop, IDP_int_get(stored));
      }
    }
  }
  if (collection_row || has_overrides) {
    for (PropertyRNA *prop : declarations_.fields(group)) {
      const StringRef name = prop->identifier.ref();
      const bool ignored = is_rna_skip_prop(name) ||
                           ((prop->flag & PROP_EDITABLE) == 0 && name.startswith("is_"));
      if ((!ignored || RNA_property_is_runtime(prop)) && !program_field_readable(group, prop)) {
        return false;
      }
    }
  }
  if (r_has_overrides) {
    *r_has_overrides = has_overrides;
  }
  destination.update_str("");
  return true;
}

static bool hash_runtime_scalar(ExactHasher &hasher,
                                PointerRNA &owner,
                                PropertyRNA *prop,
                                NativeBudget &budget,
                                int64_t &packed_bytes)
{
  const IDProperty *stored = nullptr;
  if (program_stored_field(owner, prop) && !program_runtime_storage(owner, prop, stored)) {
    return false;
  }
  if (prop->type != PROP_ENUM) {
    return hash_rna_scalar_property(hasher, &owner, prop, budget, packed_bytes, true);
  }
  if (!budget.charge_items(1)) {
    return false;
  }
  if (BPY_rna_property_has_python_enum_items(prop)) {
    hasher.update_pod(stored ? IDP_int_get(stored) : RNA_property_enum_get_declared_default(prop));
    return true;
  }

  /* A static runtime enum's Python value is an identifier or flag set, including Blender's
   * treatment of obsolete numbers. Let RNA convert just this field, after ruling out Python
   * getters and item callbacks and verifying any backing storage above. */
  PyObject *value = pyrna_prop_to_py(&owner, prop);
  if (!value) {
    return false;
  }
  PyObject *items = PyUnicode_CheckExact(value) ? PyTuple_Pack(1, value) : PySequence_List(value);
  Py_DECREF(value);
  if (!items) {
    return false;
  }
  bool ok = !PyList_CheckExact(items) || PyList_Sort(items) == 0;
  const Py_ssize_t count = PySequence_Size(items);
  if (ok && count >= 0 && budget.charge_items(count)) {
    hasher.update_pod(int64_t(count));
    for (Py_ssize_t i = 0; i < count; i++) {
      PyObject *item = PySequence_Fast_GET_ITEM(items, i);
      Py_ssize_t length;
      const char *text = PyUnicode_AsUTF8AndSize(item, &length);
      if (!text || !budget.charge_bytes(length)) {
        ok = false;
        break;
      }
      packed_bytes += length;
      hasher.update_str(StringRef(text, length));
    }
  }
  else {
    ok = false;
  }
  Py_DECREF(items);
  return ok;
}

static bool hash_curve_keyblock_data(ExactHasher &hasher,
                                     const Key *owner_key,
                                     const Curve *cu,
                                     const KeyBlock *kb,
                                     NativeBudget &budget,
                                     int64_t &packed_bytes)
{
  if (cu == nullptr) {
    PyErr_SetString(PyExc_ReferenceError, "curve_keyblock_invalid_nurb");
    return false;
  }
  auto enrich_non_finite = [&]() {
    if (PyErr_ExceptionMatches(PyExc_ValueError)) {
      PyErr_Clear();
      PyErr_Format(PyExc_ValueError,
                   "non_finite:Curve shape key '%s' block '%s' on '%s'",
                   owner_key->id.name + 2,
                   kb->name,
                   cu->id.name + 2);
    }
  };

  int64_t total_curve_elems = 0;
  int64_t defined_floats = 0;
  for (const Nurb &nu : cu->nurb) {
    if (nu.bezt != nullptr) {
      if (nu.pntsu < 0) {
        PyErr_SetString(PyExc_ReferenceError, "curve_keyblock_invalid_nurb");
        return false;
      }
      const int64_t spline_pts = int64_t(nu.pntsu);
      total_curve_elems += spline_pts * KEYELEM_ELEM_LEN_BEZTRIPLE;
      defined_floats += spline_pts * 11;
    }
    else {
      if (nu.pntsu < 0 || nu.pntsv < 0 || (nu.bp == nullptr && nu.pntsu > 0 && nu.pntsv > 0)) {
        PyErr_SetString(PyExc_ReferenceError, "curve_keyblock_invalid_nurb");
        return false;
      }
      const int64_t spline_pts = (nu.bp != nullptr) ? (int64_t(nu.pntsu) * int64_t(nu.pntsv)) : 0;
      total_curve_elems += spline_pts * KEYELEM_ELEM_LEN_BPOINT;
      defined_floats += spline_pts * 5;
    }
  }

  if (total_curve_elems != int64_t(kb->totelem)) {
    /* Mismatched layout (e.g. post-Join or scripted spline removal): Blender's `copy_key_float3`
     * resamples `kb->data` in three-float groups across all `kb->totelem` elements, turning former
     * padding floats into evaluated coordinates. Hash all `kb->totelem * 3` floats natively with
     * normal non-finite checking so the closure stays on the native packed path and budget while
     * refusing any NaN/Inf that evaluation would expose. */
    const size_t float_count = size_t(kb->totelem) * 3;
    const int64_t kb_bytes = int64_t(float_count * sizeof(float));
    if (!budget.charge_bytes(kb_bytes)) {
      return false;
    }
    hasher.update_pod(uint8_t(2));
    hasher.update_pod(int64_t(kb->totelem));
    if (!hasher.update_floats(static_cast<const float *>(kb->data), float_count, &budget)) {
      enrich_non_finite();
      return false;
    }
    packed_bytes += kb_bytes;
    return true;
  }

  /* Matched layout: walk `cu->nurb` and hash only defined fields (coordinates, handles, tilt,
   * radius), never reading trailing padding floats (`fp[11]` per BezTriple, `fp[5]` per BPoint). */
  const int64_t kb_bytes = defined_floats * int64_t(sizeof(float));
  if (!budget.charge_bytes(kb_bytes)) {
    return false;
  }
  hasher.update_pod(uint8_t(1));
  hasher.update_pod(int64_t(kb->totelem));

  const float *fp = static_cast<const float *>(kb->data);
  int64_t point_idx = 0;
  for (const Nurb &nu : cu->nurb) {
    if (nu.bezt != nullptr) {
      const int64_t spline_pts = int64_t(nu.pntsu);
      hasher.update_pod(uint8_t(1));
      hasher.update_pod(spline_pts);
      for (int64_t a = 0; a < spline_pts; a++, fp += KEYELEM_FLOAT_LEN_BEZTRIPLE, point_idx++) {
        if ((point_idx & 4095) == 4095 && !budget.check_time()) {
          return false;
        }
        /* Hash only defined BezTriple fields (vec[0..2], tilt, radius); never read fp[11]. */
        if (!hasher.update_floats(fp, 11, nullptr)) {
          enrich_non_finite();
          return false;
        }
      }
    }
    else {
      const int64_t spline_pts = (nu.bp != nullptr) ? (int64_t(nu.pntsu) * int64_t(nu.pntsv)) : 0;
      hasher.update_pod(uint8_t(0));
      hasher.update_pod(spline_pts);
      for (int64_t a = 0; a < spline_pts; a++, fp += KEYELEM_FLOAT_LEN_BPOINT, point_idx++) {
        if ((point_idx & 4095) == 4095 && !budget.check_time()) {
          return false;
        }
        /* Hash only defined BPoint fields (vec[0..2], tilt, radius); never read fp[5]. */
        if (!hasher.update_floats(fp, 5, nullptr)) {
          enrich_non_finite();
          return false;
        }
      }
    }
  }

  packed_bytes += kb_bytes;
  return true;
}

static bool hash_block_rna_graph(ExactHasher &hasher,
                                 const ID *block,
                                 NativeBudget &budget,
                                 int64_t &packed_bytes,
                                 ProgramRnaDeclarations &declarations,
                                 ProgramGroupHash &groups,
                                 bool &fallback_needed)
{
  PointerRNA root = RNA_id_pointer_create(const_cast<ID *>(block));
  if (root.type == nullptr || root.data == nullptr) {
    return true;
  }
  const char *root_type_name = RNA_struct_identifier(root.type);
  hasher.update_str(root_type_name ? StringRef(root_type_name) : StringRef());
  hasher.update_pod(block->session_uid);

  /* Inline DFS while RnaCollectionGuard iterators remain alive so collection items backed by
   * iterator-owned temporary buffers (material_slots, action_suitable_slots, uv_layers, etc.)
   * are never dereferenced after RNA_property_collection_end frees them. */
  Vector<RnaStructKey> active_stack;
  Map<RnaStructKey, uint32_t> visited_dag;
  uint32_t next_dag_id = 0;

  auto visit = [&](auto &&self, PointerRNA cur, const int depth) -> bool {
    if (cur.type == nullptr || cur.data == nullptr) {
      hasher.update_pod(uint8_t(0));
      return true;
    }
    if (!declarations.wrapper_readable(cur)) {
      return false;
    }
    if (program_group_type(cur.type)) {
      return groups.hash(hasher, cur.type, cur, depth, true);
    }
    if (depth > 32) {
      fallback_needed = true;
      return true;
    }
    const RnaStructKey key{cur.data, cur.type};
    for (const int64_t i : active_stack.index_range()) {
      if (active_stack[i] == key) {
        hasher.update_pod(uint8_t(3));
        hasher.update_pod(uint32_t(i));
        return true;
      }
    }
    const bool memoizable = is_dag_memoizable_rna_struct(cur.type);
    if (memoizable) {
      if (const uint32_t *prev = visited_dag.lookup_ptr(key)) {
        hasher.update_pod(uint8_t(4));
        hasher.update_pod(*prev);
        return true;
      }
    }
    if (!budget.charge_items(1)) {
      return false;
    }
    active_stack.append(key);

    const char *cur_srna_c = RNA_struct_identifier(cur.type);
    const StringRef cur_srna = cur_srna_c ? StringRef(cur_srna_c) : StringRef();
    hasher.update_pod(uint8_t(2));
    hasher.update_str(cur_srna);

    if (struct_inherits_named(cur.type, "Attribute")) {
      fallback_needed = true;
      active_stack.pop_last();
      return true;
    }

    const bool is_mesh = RNA_struct_is_a(cur.type, RNA_Mesh);
    const bool is_uv_layer = (cur_srna == "MeshUVLoopLayer");
    const bool is_color_layer = (cur_srna == "MeshLoopColorLayer");
    const bool is_shape_key = (cur_srna == "ShapeKey");

    for (PropertyRNA *prop : declarations.fields(cur)) {
      const StringRef ident = prop->identifier.ref();
      const int flag = RNA_property_flag(prop);
      if (is_rna_skip_prop(ident) || ((flag & PROP_EDITABLE) == 0 && ident.startswith("is_")))
      {
        continue;
      }
      if (!program_field_readable(cur, prop)) {
        active_stack.pop_last();
        return false;
      }

      const PropertyType ptype = RNA_property_type(prop);
      const bool runtime = RNA_property_is_runtime(prop);
      hasher.update_str(ident);
      hasher.update_pod(int8_t(ptype));

      if (has_dynamic_array_length(prop)) {
        if (!hash_program_dynamic_property(hasher, cur, prop, budget, packed_bytes)) {
          active_stack.pop_last();
          return false;
        }
      }
      else if (ptype == PROP_POINTER) {
        PointerRNA child;
        if (!program_pointer(cur, prop, child)) {
          active_stack.pop_last();
          return false;
        }
        StructRNA *declared_group = runtime && program_stored_field(cur, prop) ?
                                        RNA_property_pointer_type(&cur, prop) :
                                        nullptr;
        if (program_group_type(declared_group)) {
          if (!groups.hash(hasher, declared_group, child, depth + 1, false)) {
            active_stack.pop_last();
            return false;
          }
          continue;
        }
        if (child.data == nullptr || child.type == nullptr) {
          hasher.update_pod(uint8_t(0));
        }
        else if (RNA_struct_is_ID(child.type) && child.data == child.owner_id) {
          const ID *ref_id = fingerprint_original_id(child.owner_id);
          const char *ref_srna = RNA_struct_identifier(child.type);
          hasher.update_pod(uint8_t(1));
          hasher.update_str(ref_srna ? StringRef(ref_srna) : StringRef());
          hasher.update_pod(ref_id->session_uid);
        }
        else {
          if (!self(self, child, depth + 1)) {
            active_stack.pop_last();
            return false;
          }
          if (fallback_needed) {
            active_stack.pop_last();
            return true;
          }
        }
      }
      else if (ptype == PROP_COLLECTION) {
        if (!runtime && is_mesh && is_mesh_dna_covered_collection(ident)) {
          continue;
        }
        if (!runtime && is_uv_layer && (ident == "data" || ident == "uv" || ident == "pin")) {
          continue;
        }
        if (!runtime && is_color_layer && ident == "data") {
          continue;
        }
        if (!runtime && is_shape_key && ident == "points") {
          continue;
        }
        if (!runtime && is_shape_key && ident == "data") {
          const KeyBlock *kb = static_cast<const KeyBlock *>(cur.data);
          const Key *owner_key = (cur.owner_id != nullptr && GS(cur.owner_id->name) == ID_KE) ?
                                     reinterpret_cast<const Key *>(cur.owner_id) :
                                     nullptr;
          if (kb != nullptr && kb->data != nullptr && kb->totelem > 0 && owner_key != nullptr) {
            /* Supported keys require a valid owner (`owner_key->from != nullptr`; Blender's RNA
             * `.points`/`.data` iterators dereference `from`). Mesh and Lattice pack every element
             * as initialized float[3] coords; legacy Curve (`ID_CU_LEGACY`) also uses
             * `elemsize == sizeof(float[3])` but has 4-byte trailing padding floats per point
             * (`fp[5]` per BPoint, `fp[11]` per BezTriple) that must never be read or hashed. */
            if (owner_key->elemsize != int(sizeof(float) * 3) || owner_key->from == nullptr) {
              fallback_needed = true;
              active_stack.pop_last();
              return true;
            }
            const ID_Type owner_type = GS(owner_key->from->name);
            if (ELEM(owner_type, ID_ME, ID_LT)) {
              const size_t float_count = size_t(kb->totelem) * 3;
              const int64_t kb_bytes = int64_t(float_count * sizeof(float));
              if (!budget.charge_bytes(kb_bytes)) {
                active_stack.pop_last();
                return false;
              }
              hasher.update_pod(int64_t(kb->totelem));
              if (!hasher.update_floats(
                      static_cast<const float *>(kb->data), float_count, &budget))
              {
                active_stack.pop_last();
                return false;
              }
              packed_bytes += kb_bytes;
              continue;
            }
            if (owner_type == ID_CU_LEGACY) {
              const Curve *cu = reinterpret_cast<const Curve *>(owner_key->from);
              if (!hash_curve_keyblock_data(hasher, owner_key, cu, kb, budget, packed_bytes)) {
                active_stack.pop_last();
                return false;
              }
              continue;
            }
            else {
              fallback_needed = true;
              active_stack.pop_last();
              return true;
            }
          }
          else {
            hasher.update_pod(int64_t(0));
            continue;
          }
        }
        int64_t count = 0;
        const bool ok = visit_program_collection(cur, prop, [&](const PointerRNA &child) {
          if (fallback_needed) {
            return false;
          }
          count++;
          if (child.data == nullptr || child.type == nullptr) {
            hasher.update_pod(uint8_t(0));
          }
          else if (RNA_struct_is_ID(child.type) && child.data == child.owner_id) {
            const ID *ref_id = fingerprint_original_id(child.owner_id);
            const char *ref_srna = RNA_struct_identifier(child.type);
            hasher.update_pod(uint8_t(1));
            hasher.update_str(ref_srna ? StringRef(ref_srna) : StringRef());
            hasher.update_pod(ref_id->session_uid);
          }
          else if (!self(self, child, depth + 1)) {
            return false;
          }
          return true;
        });
        if (!ok || fallback_needed) {
          active_stack.pop_last();
          return ok || (fallback_needed && !PyErr_Occurred());
        }
        hasher.update_pod(count);
      }
      else {
        const bool ok = runtime ? hash_runtime_scalar(hasher, cur, prop, budget, packed_bytes) :
                                  hash_rna_scalar_property(hasher, &cur, prop, budget, packed_bytes);
        if (!ok) {
          active_stack.pop_last();
          return false;
        }
      }
    }

    if (RNA_struct_idprops_check(cur.type)) {
      const IDProperty *user_props = RNA_struct_idprops(&cur, false);
      const bool has_values = user_props != nullptr &&
                              (user_props->type != IDP_GROUP || user_props->len != 0);
      hasher.update_str("#custom");
      hasher.update_pod(uint8_t(has_values));
      if (has_values && !hash_idproperty_node(hasher, user_props, 0, budget, packed_bytes)) {
        active_stack.pop_last();
        return false;
      }
    }
    if (memoizable) {
      visited_dag.add(key, next_dag_id++);
    }
    active_stack.pop_last();
    return true;
  };

  if (!visit(visit, root, 0)) {
    return false;
  }
  if (fallback_needed) {
    return true;
  }

  if (GS(block->name) == ID_ME) {
    const Mesh &mesh = *reinterpret_cast<const Mesh *>(block);
    if (!hash_mesh_closure_dna(hasher, mesh, budget, packed_bytes, fallback_needed)) {
      return false;
    }
  }
  return true;
}

static PyObject *fingerprint_program_closure_digest(PyObject * /*self*/, PyObject *args)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *py_obj = nullptr;
  long long max_items = 2000000;
  long long max_bytes = 256000000;
  long long max_ids = 2048;
  double timeout_s = -1.0;
  if (!PyArg_ParseTuple(args,
                        "O|LLLd:program_closure_digest",
                        &py_obj,
                        &max_items,
                        &max_bytes,
                        &max_ids,
                        &timeout_s))
  {
    return nullptr;
  }
  const Object *ob = validated_original_id<Object>(py_obj, RNA_Object, ID_OB, "Object");
  if (ob == nullptr) {
    return nullptr;
  }

  NativeBudget budget;
  budget.max_items = int64_t(max_items);
  budget.max_bytes = int64_t(max_bytes);
  budget.set_timeout(timeout_s);

  Vector<const ID *> closure;
  ProgramRnaDeclarations declarations;
  bool fallback_needed = false;
  if (!discover_mutable_closure(
          ob, nullptr, int64_t(max_ids), budget, closure, declarations, fallback_needed))
  {
    return nullptr;
  }
  if (fallback_needed) {
    Py_RETURN_NONE;
  }

  /* Non-Mesh attribute-based geometry types defer cleanly to Python's packed attribute reader. */
  for (const ID *block : closure) {
    const ID_Type code = GS(block->name);
    if (ELEM(code, ID_CV, ID_PT, ID_GP)) {
      Py_RETURN_NONE;
    }
  }

  std::sort(closure.begin(), closure.end(), [](const ID *a, const ID *b) {
    PointerRNA pa = RNA_id_pointer_create(const_cast<ID *>(a));
    PointerRNA pb = RNA_id_pointer_create(const_cast<ID *>(b));
    const StringRef na = pa.type ? StringRef(RNA_struct_identifier(pa.type)) : StringRef();
    const StringRef nb = pb.type ? StringRef(RNA_struct_identifier(pb.type)) : StringRef();
    if (na != nb) {
      return na < nb;
    }
    return a->session_uid < b->session_uid;
  });

  ExactHasher hasher;
  if (!hasher.ok()) {
    return PyErr_NoMemory();
  }
  hasher.update_str("angelo:closure:v2");
  hasher.update_pod(int64_t(closure.size()));

  int64_t packed_bytes = 0;
  ProgramGroupHash groups(declarations, budget, packed_bytes);
  for (const ID *block : closure) {
    if (!hash_block_rna_graph(
            hasher, block, budget, packed_bytes, declarations, groups, fallback_needed))
    {
      return nullptr;
    }
    if (fallback_needed) {
      Py_RETURN_NONE;
    }
  }

  PyObject *digest = hasher.hexdigest_py();
  if (digest == nullptr) {
    return nullptr;
  }
  PyObject *uids_tuple = PyTuple_New(Py_ssize_t(closure.size()));
  if (uids_tuple == nullptr) {
    Py_DECREF(digest);
    return nullptr;
  }
  for (const int64_t i : closure.index_range()) {
    PyObject *py_uid = PyLong_FromUnsignedLong(closure[i]->session_uid);
    if (py_uid == nullptr) {
      Py_DECREF(uids_tuple);
      Py_DECREF(digest);
      return nullptr;
    }
    PyTuple_SET_ITEM(uids_tuple, Py_ssize_t(i), py_uid);
  }
  return Py_BuildValue("(NNLL)",
                       digest,
                       uids_tuple,
                       static_cast<long long>(budget.used_items),
                       static_cast<long long>(packed_bytes));
}

static PyObject *fingerprint_program_mutable_closures(PyObject * /*self*/, PyObject *args)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *py_objs = nullptr;
  long long max_items = 2000000;
  long long max_ids = 2048;
  double timeout_s = -1.0;
  if (!PyArg_ParseTuple(
          args, "O|LLd:program_mutable_closures", &py_objs, &max_items, &max_ids, &timeout_s))
  {
    return nullptr;
  }
  PyObject *seq = PySequence_Fast(py_objs, "program_mutable_closures expects a sequence of Objects");
  if (seq == nullptr) {
    return nullptr;
  }
  const Py_ssize_t count = PySequence_Fast_GET_SIZE(seq);
  PyObject **items = PySequence_Fast_ITEMS(seq);

  Vector<const Object *> objs;
  objs.reserve(size_t(count));
  for (Py_ssize_t i = 0; i < count; i++) {
    const Object *ob = validated_original_id<Object>(items[i], RNA_Object, ID_OB, "Object");
    if (ob == nullptr) {
      Py_DECREF(seq);
      return nullptr;
    }
    objs.append(ob);
  }
  Py_DECREF(seq);

  PyObject *out = PyList_New(count);
  if (out == nullptr) {
    return nullptr;
  }

  NativeBudget deadline_ref;
  deadline_ref.set_timeout(timeout_s);
  ProgramRnaDeclarations declarations;
  struct CachedBlockLinks {
    Vector<const ID *> links;
    int64_t items_used = 0;
    bool fallback_needed = false;
  };
  Map<const ID *, CachedBlockLinks> links_cache;
  Map<const ID *, PyObject *> py_id_cache;
  BLI_SCOPED_DEFER([&]() {
    for (PyObject *wrapped : py_id_cache.values()) {
      Py_XDECREF(wrapped);
    }
  });
  auto wrap_id = [&](const ID *block) -> PyObject * {
    PyObject **slot = py_id_cache.lookup_ptr(block);
    if (slot != nullptr) {
      Py_INCREF(*slot);
      return *slot;
    }
    PyObject *wrapped = pyrna_id_CreatePyObject(const_cast<ID *>(block));
    if (wrapped == nullptr) {
      return nullptr;
    }
    py_id_cache.add_new(block, wrapped);
    Py_INCREF(wrapped);
    return wrapped;
  };

  for (Py_ssize_t i = 0; i < count; i++) {
    NativeBudget budget;
    budget.max_items = int64_t(max_items);
    budget.has_deadline = deadline_ref.has_deadline;
    budget.deadline = deadline_ref.deadline;

    Set<uint32_t> seen;
    Set<uint32_t> seen_ob_refs;
    Vector<const ID *> stack;
    Vector<const ID *> closure;
    Vector<const ID *> ob_refs;
    stack.append(&objs[i]->id);
    bool fallback_needed = false;

    while (!stack.is_empty()) {
      const ID *block = fingerprint_original_id(stack.pop_last());
      if (block == nullptr || !seen.add(block->session_uid)) {
        continue;
      }
      closure.append(block);
      if (max_ids >= 0 && int64_t(closure.size()) > max_ids) {
        Py_DECREF(out);
        PyErr_SetString(PyExc_OverflowError, "max_ids");
        return nullptr;
      }
      CachedBlockLinks *cached = links_cache.lookup_ptr(block);
      if (cached == nullptr) {
        CachedBlockLinks entry;
        const int64_t before = budget.used_items;
        if (!collect_block_embedded_links(
                block, budget, entry.links, declarations, entry.fallback_needed))
        {
          Py_DECREF(out);
          return nullptr;
        }
        entry.items_used = budget.used_items - before;
        links_cache.add_new(block, std::move(entry));
        cached = links_cache.lookup_ptr(block);
      }
      else if (!budget.check_time() || !budget.charge_items(cached->items_used)) {
        Py_DECREF(out);
        return nullptr;
      }
      if (cached->fallback_needed) {
        fallback_needed = true;
        break;
      }
      for (const ID *dep : cached->links) {
        if (dep == nullptr) {
          continue;
        }
        const ID_Type dep_type = GS(dep->name);
        if (dep_type == ID_OB) {
          if (dep->session_uid != objs[i]->id.session_uid && seen_ob_refs.add(dep->session_uid)) {
            ob_refs.append(dep);
          }
        }
        else if (is_mutable_closure_id_type(dep_type)) {
          stack.append(dep);
        }
      }
    }

    if (fallback_needed) {
      Py_INCREF(Py_None);
      PyList_SET_ITEM(out, i, Py_None);
      continue;
    }

    PyObject *blocks_tuple = PyTuple_New(Py_ssize_t(closure.size()));
    PyObject *refs_tuple = PyTuple_New(Py_ssize_t(ob_refs.size()));
    PyObject *pair = PyTuple_New(2);
    if (blocks_tuple == nullptr || refs_tuple == nullptr || pair == nullptr) {
      Py_XDECREF(blocks_tuple);
      Py_XDECREF(refs_tuple);
      Py_XDECREF(pair);
      Py_DECREF(out);
      return nullptr;
    }
    for (const int64_t j : closure.index_range()) {
      PyObject *py_id = wrap_id(closure[j]);
      if (py_id == nullptr) {
        Py_DECREF(blocks_tuple);
        Py_DECREF(refs_tuple);
        Py_DECREF(pair);
        Py_DECREF(out);
        return nullptr;
      }
      PyTuple_SET_ITEM(blocks_tuple, Py_ssize_t(j), py_id);
    }
    for (const int64_t j : ob_refs.index_range()) {
      PyObject *py_ob = wrap_id(ob_refs[j]);
      if (py_ob == nullptr) {
        Py_DECREF(blocks_tuple);
        Py_DECREF(refs_tuple);
        Py_DECREF(pair);
        Py_DECREF(out);
        return nullptr;
      }
      PyTuple_SET_ITEM(refs_tuple, Py_ssize_t(j), py_ob);
    }
    PyTuple_SET_ITEM(pair, 0, blocks_tuple);
    PyTuple_SET_ITEM(pair, 1, refs_tuple);
    PyList_SET_ITEM(out, i, pair);
  }
  return out;
}

static PyObject *fingerprint_check_custom_links(PyObject * /*self*/, PyObject *args)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *py_obj = nullptr;
  long long max_items = 2000000;
  long long max_ids = 2048;
  double timeout_s = -1.0;
  if (!PyArg_ParseTuple(
          args, "O|LLd:check_custom_links", &py_obj, &max_items, &max_ids, &timeout_s))
  {
    return nullptr;
  }
  const ID *root_id = validated_original_any_id(py_obj);
  if (root_id == nullptr) {
    return nullptr;
  }

  NativeBudget budget;
  budget.max_items = int64_t(max_items);
  budget.set_timeout(timeout_s);

  Set<uint32_t> seen_ids;
  Vector<const ID *> id_stack;
  id_stack.append(root_id);

  ProgramRnaDeclarations declarations;
  bool fallback_needed = false;
  auto visit_sub = [&](auto &&self,
                       PointerRNA holder,
                       Vector<RnaStructKey> &active_stack,
                       Set<RnaStructKey> &visited_dag,
                       const int depth) -> bool {
    if (holder.data == nullptr || holder.type == nullptr) {
      return true;
    }
    if (!declarations.wrapper_readable(holder)) {
      return false;
    }
    if (depth > 32) {
      fallback_needed = true;
      return true;
    }
    const RnaStructKey key{holder.data, holder.type};
    for (const RnaStructKey &anc : active_stack) {
      if (anc == key) {
        return true;
      }
    }
    const bool memoizable = is_dag_memoizable_rna_struct(holder.type);
    if (memoizable && visited_dag.contains(key)) {
      return true;
    }
    if (!budget.charge_items(1)) {
      return false;
    }
    active_stack.append(key);

    if (RNA_struct_idprops_check(holder.type)) {
      const IDProperty *group = RNA_struct_idprops(&holder, false);
      if (group != nullptr && group->type == IDP_GROUP) {
        for (const IDProperty &child_idp : group->data.group) {
          if (!visit_idproperty_id_links(&child_idp, 0, budget, [](const ID &) {
                PyErr_SetString(PyExc_ValueError, "id_custom_property");
                return false;
              }))
          {
            active_stack.pop_last();
            return false;
          }
        }
      }
    }

    auto handle_child = [&](const PointerRNA &child) -> bool {
      if (child.data == nullptr || child.type == nullptr) {
        return true;
      }
      if (RNA_struct_is_ID(child.type) && child.data == child.owner_id) {
        const ID *cid = fingerprint_original_id(child.owner_id);
        const ID_Type code = GS(cid->name);
        if (!ELEM(code, ID_OB, ID_SCE, ID_GR)) {
          id_stack.append(cid);
        }
        return true;
      }
      return self(self, child, active_stack, visited_dag, depth + 1);
    };

    const bool ok = visit_program_links(holder, declarations, true, fallback_needed, handle_child);
    if (ok && !fallback_needed && memoizable) {
      visited_dag.add(key);
    }
    active_stack.pop_last();
    return ok;
  };

  while (!id_stack.is_empty()) {
    const ID *cur_id = fingerprint_original_id(id_stack.pop_last());
    if (cur_id == nullptr || !seen_ids.add(cur_id->session_uid)) {
      continue;
    }
    if (max_ids >= 0 && int64_t(seen_ids.size()) > max_ids) {
      PyErr_SetString(PyExc_OverflowError, "max_ids");
      return nullptr;
    }
    PointerRNA root = RNA_id_pointer_create(const_cast<ID *>(cur_id));
    Vector<RnaStructKey> active_stack;
    Set<RnaStructKey> visited_dag;
    if (!visit_sub(visit_sub, root, active_stack, visited_dag, 0)) {
      return nullptr;
    }
    if (fallback_needed) {
      Py_RETURN_NONE;
    }
  }

  Py_RETURN_TRUE;
}

static PyObject *check_stage_isolation(PyObject *args, const bool serialized_only)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *py_scene = nullptr;
  PyObject *py_owned_uids = Py_None;
  long long max_items = 2000000;
  PyObject *py_original_uids = Py_None;
  PyObject *py_admitted_uids = Py_None;
  long long max_verts = -1;
  long long max_edges = -1;
  long long max_faces = -1;
  long long max_total_verts = -1;
  long long max_ids = 2048;
  PyObject *py_roots = Py_None;
  PyObject *py_exempt_uids = Py_None;
  if (!PyArg_ParseTuple(args,
                        "O|OLOOLLLLLOO:check_stage_isolation",
                        &py_scene,
                        &py_owned_uids,
                        &max_items,
                        &py_original_uids,
                        &py_admitted_uids,
                        &max_verts,
                        &max_edges,
                        &max_faces,
                        &max_total_verts,
                        &max_ids,
                        &py_roots,
                        &py_exempt_uids))
  {
    return nullptr;
  }
  const bool check_owned = (py_owned_uids != nullptr && py_owned_uids != Py_None);
  Set<uint32_t> owned_uids;
  Set<uint32_t> original_uids;
  Set<uint32_t> admitted_uids;
  Set<uint32_t> exempt_uids;
  if (!parse_uid_set(py_owned_uids, owned_uids) ||
      !parse_uid_set(py_original_uids, original_uids) ||
      !parse_uid_set(py_admitted_uids, admitted_uids) ||
      !parse_uid_set(py_exempt_uids, exempt_uids))
  {
    return nullptr;
  }

  const Scene *scene = validated_original_id<Scene>(py_scene, RNA_Scene, ID_SCE, "Scene");
  if (scene == nullptr) {
    return nullptr;
  }

  NativeBudget budget;
  budget.max_items = int64_t(max_items);

  Set<uint32_t> stage_objects;
  Vector<const Object *> ordered_objects;
  FOREACH_SCENE_OBJECT_BEGIN (const_cast<Scene *>(scene), ob) {
    if (ob != nullptr && stage_objects.add(ob->id.session_uid)) {
      if (!budget.charge_items(1)) {
        break;
      }
      ordered_objects.append(ob);
    }
  }
  FOREACH_SCENE_OBJECT_END;
  if (PyErr_Occurred()) {
    return nullptr;
  }

  /* Every private owner is checked, including detached creations from the ownership ledger.
   * Only direct links admitted by stage routing may leave that ledger. */
  Vector<const ID *> roots{&scene->id};
  for (const Object *ob : ordered_objects) {
    roots.append(&ob->id);
  }
  if (py_roots != Py_None) {
    if (!PyTuple_CheckExact(py_roots)) {
      PyErr_SetString(PyExc_TypeError, "Expected a tuple of stage roots");
      return nullptr;
    }
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(py_roots); i++) {
      if (!budget.charge_items(1)) {
        return nullptr;
      }
      const ID *root = validated_original_any_id(PyTuple_GET_ITEM(py_roots, i));
      if (root == nullptr) {
        return nullptr;
      }
      roots.append(root);
    }
  }

  const auto owning_id = [](const ID *block) -> const ID * {
    return (block->flag & ID_FLAG_EMBEDDED_DATA) ? BKE_id_owner_get(const_cast<ID *>(block), false) :
                                                 block;
  };
  const auto is_private = [&](const ID *block) {
    const ID *owner = owning_id(block);
    return owner != nullptr && owned_uids.contains(owner->session_uid);
  };
  const auto is_admitted = [&](const ID *block) {
    return admitted_uids.contains(block->session_uid) && !is_private(block);
  };
  Set<uint32_t> serialized_ids;
  Vector<const ID *> links;
  while (!roots.is_empty()) {
    const ID *block = roots.pop_last();
    const uint32_t uid = block->session_uid;
    if (serialized_ids.contains(uid)) {
      continue;
    }
    if (original_uids.contains(uid) || (check_owned && !is_private(block))) {
      PyErr_SetString(PyExc_ValueError, "stage_aliased_dependency");
      return nullptr;
    }
    if (max_ids >= 0 && int64_t(serialized_ids.size()) >= max_ids) {
      PyErr_SetString(PyExc_OverflowError, "max_ids");
      return nullptr;
    }
    serialized_ids.add(uid);
    links.clear();
    if (!collect_stage_serialized_links(*block, budget, links)) {
      return nullptr;
    }
    for (const ID *target : links) {
      const uint32_t target_uid = target->session_uid;
      if (is_admitted(target)) {
        continue;
      }
      if (GS(target->name) == ID_OB && !stage_objects.contains(target_uid)) {
        PyErr_SetString(PyExc_ValueError, "stage_external_object");
        return nullptr;
      }
      /* The owning ID's walk already visits the storage and links of its embedded ID. */
      const ID *owner = owning_id(target);
      roots.append(owner != nullptr ? owner : target);
    }
  }

  int64_t total_verts = 0;
  Set<uint32_t> checked_blocks;
  Map<uint32_t, Vector<const ID *>> link_cache;
  ProgramRnaDeclarations declarations;
  bool needs_python_walk = false;

  for (const Object *ob : ordered_objects) {
    if (ID_IS_LINKED(&ob->id) || ob->mode != OB_MODE_OBJECT ||
        original_uids.contains(ob->id.session_uid))
    {
      PyErr_SetString(PyExc_ValueError, "stage_isolation");
      return nullptr;
    }
    if (check_owned && !owned_uids.contains(ob->id.session_uid)) {
      PyErr_SetString(PyExc_ValueError, "stage_isolation");
      return nullptr;
    }
    const bool private_data = ob->data != nullptr && !is_admitted(ob->data);
    if (private_data) {
      if (original_uids.contains(ob->data->session_uid)) {
        PyErr_SetString(PyExc_ValueError, "stage_shared_data");
        return nullptr;
      }
      if (check_owned && is_mutable_closure_id_type(GS(ob->data->name)) &&
          (ob->data->flag & ID_FLAG_EMBEDDED_DATA) == 0 &&
          !owned_uids.contains(ob->data->session_uid))
      {
        PyErr_SetString(PyExc_ValueError, "stage_shared_data");
        return nullptr;
      }
    }

    if (serialized_only) {
      continue;
    }
    if (ob->type == OB_MESH && ob->data != nullptr) {
      const Mesh *mesh = reinterpret_cast<const Mesh *>(ob->data);
      if (!exempt_uids.contains(ob->id.session_uid)) {
        if ((max_verts >= 0 && mesh->verts_num > max_verts) ||
            (max_edges >= 0 && mesh->edges_num > max_edges) ||
            (max_faces >= 0 && mesh->faces_num > max_faces))
        {
          PyErr_SetString(PyExc_OverflowError, "topology_limit");
          return nullptr;
        }
        total_verts += mesh->verts_num;
        if (max_total_verts >= 0 && total_verts > max_total_verts) {
          PyErr_SetString(PyExc_OverflowError, "total_vertices");
          return nullptr;
        }
      }
      if (private_data) {
        const Span<float3> positions = mesh->vert_positions();
        for (const float3 &p : positions) {
          if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z)) {
            PyErr_SetString(PyExc_ValueError, "non_finite_geometry");
            return nullptr;
          }
        }
      }
    }

    const float4x4 &world = ob->object_to_world();
    const float *m = &world[0][0];
    for (int i = 0; i < 16; i++) {
      if (!std::isfinite(m[i])) {
        PyErr_SetString(PyExc_ValueError, "non_finite_transform");
        return nullptr;
      }
    }

    /* Walk mutable dependency closure for this staged object, sharing `link_cache` &
     * `checked_blocks` across the stage scene. */
    Set<uint32_t> local_seen;
    Vector<const ID *> stack;
    stack.append(&ob->id);
    int64_t local_count = 0;
    while (!stack.is_empty()) {
      const ID *block = fingerprint_original_id(stack.pop_last());
      if (block == nullptr || is_admitted(block)) {
        continue;
      }
      if (!local_seen.add(block->session_uid)) {
        continue;
      }
      local_count++;
      if (max_ids >= 0 && local_count > max_ids) {
        PyErr_SetString(PyExc_OverflowError, "max_ids");
        return nullptr;
      }
      if (original_uids.contains(block->session_uid)) {
        PyErr_SetString(PyExc_ValueError, "stage_aliased_dependency");
        return nullptr;
      }
      if (check_owned && !is_private(block)) {
        PyErr_SetString(PyExc_ValueError, "stage_aliased_dependency");
        return nullptr;
      }
      const bool first_visit = checked_blocks.add(block->session_uid);
      Vector<const ID *> *cached_links = link_cache.lookup_ptr(block->session_uid);
      if (cached_links == nullptr) {
        Vector<const ID *> links;
        bool fallback_needed = false;
        if (!collect_block_embedded_links(block, budget, links, declarations, fallback_needed)) {
          return nullptr;
        }
        /* Finish checking the links we can see, even if the remainder needs the Python walk. */
        needs_python_walk |= fallback_needed;
        cached_links = &link_cache.lookup_or_add_default(block->session_uid);
        *cached_links = std::move(links);
      }
      for (const ID *dep : *cached_links) {
        if (dep == nullptr || is_admitted(dep)) {
          continue;
        }
        if (first_visit && GS(dep->name) == ID_OB &&
            !stage_objects.contains(dep->session_uid))
        {
          PyErr_SetString(PyExc_ValueError, "stage_external_object");
          return nullptr;
        }
        if (is_mutable_closure_id_type(GS(dep->name))) {
          stack.append(dep);
        }
      }
    }
  }

  if (needs_python_walk) {
    Py_RETURN_NONE;
  }
  const int64_t checked_count = serialized_only ? serialized_ids.size() : checked_blocks.size();
  return Py_BuildValue(
      "(LL)", static_cast<long long>(total_verts), static_cast<long long>(checked_count));
}

static PyObject *fingerprint_check_stage_isolation(PyObject * /*self*/, PyObject *args)
{
  return check_stage_isolation(args, false);
}

static PyObject *fingerprint_check_stage_serialized_links(PyObject * /*self*/, PyObject *args)
{
  return check_stage_isolation(args, true);
}

struct PackedFileToken {
  ImplicitSharingPtr<ImplicitSharingInfo, false> sharing;
  const void *data;
  int size;
  uint32_t image_uid;
};

static constexpr char packed_file_token_type[] = "angelo.PackedFileToken";

static void packed_file_token_free(PyObject *capsule)
{
  delete static_cast<PackedFileToken *>(PyCapsule_GetPointer(capsule, packed_file_token_type));
}

static PyObject *fingerprint_packed_file_token(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_image, *previous = Py_None;
  if (!fingerprint_require_main_thread() ||
      !PyArg_ParseTuple(args, "O|O:packed_file_token", &py_image, &previous))
  {
    return nullptr;
  }
  const Image *image = validated_original_id<Image>(py_image, RNA_Image, ID_IM, "Image");
  if (!image) {
    return nullptr;
  }
  const ImagePackedFile *entry = image->packedfiles.first();
  const PackedFile *file = entry ? entry->packedfile : nullptr;
  if (!file || !file->sharing_info) {
    Py_RETURN_NONE;
  }
  const ImplicitSharingInfo *sharing = file->sharing_info;
  if (PyCapsule_IsValid(previous, packed_file_token_type)) {
    const auto *token = static_cast<const PackedFileToken *>(
        PyCapsule_GetPointer(previous, packed_file_token_type));
    if (token->image_uid == image->id.session_uid && token->sharing.get() == sharing &&
        token->data == file->data && token->size == file->size)
    {
      return Py_NewRef(previous);
    }
  }
  /* The packed bytes are immutable. A weak owner reserves the sharing record's identity without
   * keeping any bytes alive. A repack takes a fresh record even if it reuses the old data address. */
  sharing->add_weak_user();
  auto token = std::make_unique<PackedFileToken>(PackedFileToken{
      ImplicitSharingPtr<ImplicitSharingInfo, false>(sharing),
      file->data,
      file->size,
      image->id.session_uid});
  PyObject *capsule = PyCapsule_New(token.get(), packed_file_token_type, packed_file_token_free);
  if (capsule) {
    token.release();
  }
  return capsule;
}

/** \} */

static bool parse_attr_domain(const StringRef domain_str, bke::AttrDomain &r_domain)
{
  if (domain_str == "POINT") {
    r_domain = bke::AttrDomain::Point;
    return true;
  }
  if (domain_str == "EDGE") {
    r_domain = bke::AttrDomain::Edge;
    return true;
  }
  if (domain_str == "FACE") {
    r_domain = bke::AttrDomain::Face;
    return true;
  }
  if (domain_str == "CORNER") {
    r_domain = bke::AttrDomain::Corner;
    return true;
  }
  return false;
}

static bool parse_attr_type(const StringRef type_str,
                            bke::AttrType &r_type,
                            size_t &r_src_elem_bytes,
                            size_t &r_out_elem_bytes)
{
  if (type_str == "FLOAT") {
    r_type = bke::AttrType::Float;
    r_src_elem_bytes = sizeof(float);
    r_out_elem_bytes = sizeof(float);
    return true;
  }
  if (type_str == "INT") {
    r_type = bke::AttrType::Int32;
    r_src_elem_bytes = sizeof(int32_t);
    r_out_elem_bytes = sizeof(int32_t);
    return true;
  }
  if (type_str == "INT8") {
    r_type = bke::AttrType::Int8;
    r_src_elem_bytes = sizeof(int8_t);
    r_out_elem_bytes = sizeof(int8_t);
    return true;
  }
  if (type_str == "BOOLEAN") {
    r_type = bke::AttrType::Bool;
    r_src_elem_bytes = sizeof(bool);
    r_out_elem_bytes = sizeof(int8_t);
    return true;
  }
  if (type_str == "FLOAT_VECTOR") {
    r_type = bke::AttrType::Float3;
    r_src_elem_bytes = 3 * sizeof(float);
    r_out_elem_bytes = 3 * sizeof(float);
    return true;
  }
  if (type_str == "FLOAT2") {
    r_type = bke::AttrType::Float2;
    r_src_elem_bytes = 2 * sizeof(float);
    r_out_elem_bytes = 2 * sizeof(float);
    return true;
  }
  if (type_str == "FLOAT4") {
    r_type = bke::AttrType::Float4;
    r_src_elem_bytes = 4 * sizeof(float);
    r_out_elem_bytes = 4 * sizeof(float);
    return true;
  }
  if (type_str == "FLOAT_COLOR") {
    r_type = bke::AttrType::ColorFloat;
    r_src_elem_bytes = 4 * sizeof(float);
    r_out_elem_bytes = 4 * sizeof(float);
    return true;
  }
  if (type_str == "BYTE_COLOR") {
    r_type = bke::AttrType::ColorByte;
    r_src_elem_bytes = 4 * sizeof(uint8_t);
    r_out_elem_bytes = 4 * sizeof(float);
    return true;
  }
  if (type_str == "QUATERNION") {
    r_type = bke::AttrType::Quaternion;
    r_src_elem_bytes = 4 * sizeof(float);
    r_out_elem_bytes = 4 * sizeof(float);
    return true;
  }
  if (type_str == "INT16_2D") {
    r_type = bke::AttrType::Int16_2D;
    r_src_elem_bytes = 2 * sizeof(int16_t);
    r_out_elem_bytes = 2 * sizeof(int32_t);
    return true;
  }
  if (type_str == "INT32_2D") {
    r_type = bke::AttrType::Int32_2D;
    r_src_elem_bytes = 2 * sizeof(int32_t);
    r_out_elem_bytes = 2 * sizeof(int32_t);
    return true;
  }
  if (type_str == "FLOAT4X4") {
    r_type = bke::AttrType::Float4x4;
    r_src_elem_bytes = 16 * sizeof(float);
    r_out_elem_bytes = 16 * sizeof(float);
    return true;
  }
  return false;
}

static void convert_attr_element(const bke::AttrType data_type,
                                 const size_t out_elem_bytes,
                                 const void *src,
                                 void *dst)
{
  switch (data_type) {
    case bke::AttrType::ColorByte: {
      const auto *rgba = static_cast<const unsigned char *>(src);
      float linear[4];
      srgb_to_linearrgb_uchar4(linear, rgba);
      IMB_colormanagement_rec709_to_scene_linear(linear, linear);
      std::memcpy(dst, linear, sizeof(linear));
      return;
    }
    case bke::AttrType::Int16_2D: {
      int16_t raw[2];
      std::memcpy(raw, src, sizeof(raw));
      const int32_t widened[2] = {int32_t(raw[0]), int32_t(raw[1])};
      std::memcpy(dst, widened, sizeof(widened));
      return;
    }
    case bke::AttrType::Bool: {
      bool value = false;
      std::memcpy(&value, src, sizeof(value));
      const int8_t out = value ? 1 : 0;
      std::memcpy(dst, &out, sizeof(out));
      return;
    }
    default:
      std::memcpy(dst, src, out_elem_bytes);
      return;
  }
}

struct WritableBufferGuard {
  Py_buffer view{};
  bool active = false;

  bool acquire(PyObject *target_buf)
  {
    if (PyObject_GetBuffer(target_buf, &view, PyBUF_WRITABLE) != 0) {
      PyErr_Clear();
      return false;
    }
    active = true;
    if (!PyBuffer_IsContiguous(&view, 'C') || view.len < 0) {
      release();
      return false;
    }
    return true;
  }

  void release()
  {
    if (active) {
      PyBuffer_Release(&view);
      active = false;
    }
  }

  ~WritableBufferGuard()
  {
    release();
  }
};

/* Read a stored Mesh attribute into an already-acquired writable buffer strictly read-only:
 * preserves ImplicitSharingInfo (never detaches shared buffers on duplicated meshes) and
 * preserves Attribute::SingleData (never expands single-value storage into arrays). */
static bool read_mesh_stored_attribute(const Mesh &mesh,
                                       const StringRef name,
                                       const bke::AttrDomain domain,
                                       const bke::AttrType data_type,
                                       const size_t src_elem_bytes,
                                       const size_t out_elem_bytes,
                                       const Py_buffer &view)
{
  if (mesh.runtime->edit_mesh != nullptr) {
    return false;
  }
  const bke::AttributeStorage &storage = mesh.attribute_storage.wrap();
  const bke::Attribute *attr = storage.lookup(name);
  if (attr == nullptr || attr->domain() != domain || attr->data_type() != data_type) {
    return false;
  }
  const int64_t domain_size = mesh.attributes().domain_size(domain);
  if (domain_size < 0 || size_t(domain_size) > std::numeric_limits<size_t>::max() / out_elem_bytes)
  {
    return false;
  }
  const size_t expected_bytes = size_t(domain_size) * out_elem_bytes;
  if (size_t(view.len) != expected_bytes) {
    return false;
  }
  if (domain_size == 0) {
    return true;
  }
  char *dst = static_cast<char *>(view.buf);
  const bool needs_convert = data_type == bke::AttrType::ColorByte ||
                             data_type == bke::AttrType::Int16_2D ||
                             data_type == bke::AttrType::Bool;
  if (const auto *arr = std::get_if<bke::Attribute::ArrayData>(&attr->data())) {
    if (arr->data != nullptr && arr->size == domain_size) {
      if (!needs_convert) {
        std::memcpy(dst, arr->data, expected_bytes);
      }
      else {
        const char *src = static_cast<const char *>(arr->data);
        for (int64_t i = 0; i < domain_size; i++) {
          convert_attr_element(
              data_type, out_elem_bytes, src + size_t(i) * src_elem_bytes,
              dst + size_t(i) * out_elem_bytes);
        }
      }
      return true;
    }
  }
  else if (const auto *single = std::get_if<bke::Attribute::SingleData>(&attr->data())) {
    if (single->value != nullptr) {
      alignas(16) char elem[64];
      convert_attr_element(data_type, out_elem_bytes, single->value, elem);
      for (int64_t i = 0; i < domain_size; i++) {
        std::memcpy(dst + size_t(i) * out_elem_bytes, elem, out_elem_bytes);
      }
      return true;
    }
  }
  return false;
}

static PyObject *fingerprint_mesh_attribute_read(PyObject * /*self*/, PyObject *args)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *py_mesh = nullptr;
  const char *name = nullptr;
  const char *domain_str = nullptr;
  const char *type_str = nullptr;
  PyObject *target_buf = nullptr;
  if (!PyArg_ParseTuple(args,
                        "OsssO:mesh_attribute_read",
                        &py_mesh,
                        &name,
                        &domain_str,
                        &type_str,
                        &target_buf))
  {
    return nullptr;
  }
  bke::AttrDomain domain;
  bke::AttrType data_type;
  size_t src_elem_bytes = 0;
  size_t out_elem_bytes = 0;
  if (!parse_attr_domain(domain_str, domain) ||
      !parse_attr_type(type_str, data_type, src_elem_bytes, out_elem_bytes))
  {
    Py_RETURN_FALSE;
  }
  /* Acquire the Python buffer before validating and borrowing Mesh so a custom buffer exporter
   * cannot mutate or free the Mesh while its raw pointers are borrowed. */
  WritableBufferGuard guard;
  if (!guard.acquire(target_buf)) {
    Py_RETURN_FALSE;
  }
  const Mesh *mesh = validated_original_id<Mesh>(py_mesh, RNA_Mesh, ID_ME, "Mesh");
  if (mesh == nullptr) {
    return nullptr;
  }
  return PyBool_FromLong(read_mesh_stored_attribute(
      *mesh, name, domain, data_type, src_elem_bytes, out_elem_bytes, guard.view));
}

static PyObject *fingerprint_mesh_uv_pin_read(PyObject * /*self*/, PyObject *args)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *py_mesh = nullptr;
  const char *uv_name = nullptr;
  PyObject *target_buf = nullptr;
  if (!PyArg_ParseTuple(args, "OsO:mesh_uv_pin_read", &py_mesh, &uv_name, &target_buf)) {
    return nullptr;
  }
  WritableBufferGuard guard;
  if (!guard.acquire(target_buf)) {
    Py_RETURN_FALSE;
  }
  const Mesh *mesh = validated_original_id<Mesh>(py_mesh, RNA_Mesh, ID_ME, "Mesh");
  if (mesh == nullptr) {
    return nullptr;
  }
  char pin_buf[MAX_CUSTOMDATA_LAYER_NAME];
  const StringRef pin_name = BKE_uv_map_pin_name_get(uv_name, pin_buf);
  return PyBool_FromLong(read_mesh_stored_attribute(
      *mesh, pin_name, bke::AttrDomain::Corner, bke::AttrType::Bool, sizeof(bool), 1, guard.view));
}

static PyObject *fingerprint_mesh_polygon_sizes_read(PyObject * /*self*/, PyObject *args)
{
  if (!fingerprint_require_main_thread()) {
    return nullptr;
  }
  PyObject *py_mesh = nullptr;
  PyObject *target_buf = nullptr;
  if (!PyArg_ParseTuple(args, "OO:mesh_polygon_sizes_read", &py_mesh, &target_buf)) {
    return nullptr;
  }
  WritableBufferGuard guard;
  if (!guard.acquire(target_buf)) {
    Py_RETURN_FALSE;
  }
  const Mesh *mesh = validated_original_id<Mesh>(py_mesh, RNA_Mesh, ID_ME, "Mesh");
  if (mesh == nullptr) {
    return nullptr;
  }
  if (mesh->runtime->edit_mesh != nullptr || mesh->faces_num < 0) {
    Py_RETURN_FALSE;
  }
  const size_t faces_num = size_t(mesh->faces_num);
  if (faces_num > std::numeric_limits<size_t>::max() / sizeof(int32_t) ||
      size_t(guard.view.len) != faces_num * sizeof(int32_t))
  {
    Py_RETURN_FALSE;
  }
  if (faces_num > 0) {
    const OffsetIndices<int> faces = mesh->faces();
    char *dst = static_cast<char *>(guard.view.buf);
    for (const int64_t i : faces.index_range()) {
      const int32_t face_size = int32_t(faces[i].size());
      std::memcpy(dst + size_t(i) * sizeof(int32_t), &face_size, sizeof(face_size));
    }
  }
  Py_RETURN_TRUE;
}

static PyMethodDef methods[] = {
    {"collection_memberships",
     fingerprint_collection_memberships,
     METH_VARARGS,
     "collection_memberships(wanted_uids, max_links=-1, timeout_s=-1.0) -> dict | None\n"
     "Single-pass C++ collection membership index matching Object.users_collection order."},
    {"transform_digest",
     fingerprint_transform_digest,
     METH_O,
     "transform_digest(obj) -> str\n"
     "Exact XXH3-128 hex digest over all Object transform fields."},
    {"mesh_digest",
     fingerprint_mesh_digest,
     METH_VARARGS,
     "mesh_digest(obj, max_bytes=-1, max_elements=-1, timeout_s=-1.0) -> tuple | None\n"
     "Exact XXH3-128 digest over Mesh geometry, weights, UV pins, attributes, and shape keys."},
    {"invalidate_mesh_cache",
     fingerprint_invalidate_mesh_cache,
     METH_VARARGS,
     "invalidate_mesh_cache(obj_or_uid=None) -> None\n"
     "Evict one/many session_uids or IDs, or bump epoch & clear the O(1) mesh digest cache."},
    {"mesh_cache_stats",
     fingerprint_mesh_cache_stats,
     METH_NOARGS,
     "mesh_cache_stats() -> dict\n"
     "Return O(1) mesh digest cache telemetry ({hits, misses, entries, enabled, epoch, capacity})."},
    {"material_nodes_digest",
     fingerprint_material_nodes_digest,
     METH_VARARGS,
     "material_nodes_digest(material, max_list=4096, max_items=-1, timeout_s=-1.0) -> tuple | None\n"
     "Exact XXH3-128 digest over Material settings and callback-free native shader node graphs."},
    {"program_closure_digest",
     fingerprint_program_closure_digest,
     METH_VARARGS,
     "program_closure_digest(obj, max_items=2000000, max_bytes=256000000, max_ids=2048, timeout_s=-1.0) -> tuple | None\n"
     "Exact XXH3-128 digest over an Object's mutable dependency closure."},
    {"program_mutable_closures",
     fingerprint_program_mutable_closures,
     METH_VARARGS,
     "program_mutable_closures(objs, max_items=2000000, max_ids=2048, timeout_s=-1.0) -> list\n"
     "Batch C++ mutable closure blocks and referenced Object IDs per input Object."},
    {"check_custom_links",
     fingerprint_check_custom_links,
     METH_VARARGS,
     "check_custom_links(obj, max_items=2000000, max_ids=2048, timeout_s=-1.0) -> bool | None\n"
     "Single-pass C++ admission check rejecting non-null ID-valued custom properties in closure."},
    {"check_stage_isolation",
     fingerprint_check_stage_isolation,
     METH_VARARGS,
     "check_stage_isolation(stage_scene, owned_uids=None, max_items=2000000, original_uids=None, admitted_uids=None, ..., roots=()) -> tuple | None\n"
     "Tight C++ stage isolation, topology, and finite-geometry/transform verification."},
    {"check_stage_serialized_links",
     fingerprint_check_stage_serialized_links,
     METH_VARARGS,
     "Check serialized stage ID links before RNA validation uses the Python fallback."},
    {"validate_runtime_storage",
     fingerprint_validate_runtime_storage,
     METH_VARARGS,
     "Check the backing type of one effective RNA declaration without changing storage."},
    {"settings_storage", fingerprint_settings_storage, METH_VARARGS,
     "Digest one owner's stored settings using DNA, without RNA getters."},
    {"packed_file_token",
     fingerprint_packed_file_token,
     METH_VARARGS,
     "Return the previous token only while an image still shares the same immutable packed bytes."},
    {"mesh_attribute_read",
     fingerprint_mesh_attribute_read,
     METH_VARARGS,
     "Read a stored Mesh attribute into a writable buffer without detaching implicit sharing or expanding SingleData."},
    {"mesh_uv_pin_read",
     fingerprint_mesh_uv_pin_read,
     METH_VARARGS,
     "Read a Mesh UV layer's pin attribute into a writable buffer without mutating Mesh storage."},
    {"mesh_polygon_sizes_read",
     fingerprint_mesh_polygon_sizes_read,
     METH_VARARGS,
     "Read Mesh polygon loop_total sizes into an int32 buffer without detaching face_offsets sharing."},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef module = {
    PyModuleDef_HEAD_INIT,
    "_bpy._angelo_fingerprint",
    nullptr,
    0,
    methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

PyObject *BPY_angelo_fingerprint_module()
{
  return PyModule_Create(&module);
}

}  // namespace blender
