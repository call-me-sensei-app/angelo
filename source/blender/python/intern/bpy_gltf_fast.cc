/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * `_bpy._gltf_fast`: Native C++ bulk mesh primitive extractor for `io_scene_gltf2`.
 *
 * Extracts triangle-split, deduplicated, glTF-ready contiguous attribute and index byte buffers
 * directly from Blender's Mesh spans (`vert_positions`, `corner_verts`, `corner_tris`,
 * `corner_tri_faces`, `corner_normals`, UV maps, `material_index`) using parallel transforms,
 * O(1) per-vertex chain deduplication with high-degree hash spillover, and single-pass AABB
 * min/max computation.
 */

#include <Python.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <new>
#include <string>

#include "BLI_array.hh"
#include "BLI_enumerable_thread_specific.hh"
#include "BLI_hash.hh"
#include "BLI_index_range.hh"
#include "BLI_map.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_set.hh"
#include "BLI_sort.hh"
#include "BLI_span.hh"
#include "BLI_task.hh"
#include "BLI_threads.hh"
#include "BLI_vector.hh"

#include "BKE_attribute.hh"
#include "BKE_mesh.hh"

#include "DNA_mesh_types.h"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "bpy_gltf_fast.hh"
#include "bpy_rna.hh"

/* Every float here must round as the stock exporter's NumPy code does, one rounding per
 * operation: no multiply-add may be fused into one (clang contracts within an expression by
 * default, GCC across them when the target has FMA). */
#if defined(__clang__)
#  pragma clang fp contract(off)
#elif defined(__GNUC__)
#  pragma GCC optimize("fp-contract=off")
#elif defined(_MSC_VER)
#  pragma fp_contract(off)
#endif

namespace blender {

namespace {

constexpr int GLTF_COMPONENT_UNSIGNED_SHORT = 5123;
constexpr int GLTF_COMPONENT_UNSIGNED_INT = 5125;
constexpr int VERT_CHAIN_SPILLOVER_LIMIT = 16;

struct PyObjectDeleter {
  void operator()(PyObject *obj) const
  {
    Py_XDECREF(obj);
  }
};
using ScopedPyObject = std::unique_ptr<PyObject, PyObjectDeleter>;

inline bool is_finite_float2(const float2 &v)
{
  return std::isfinite(v.x) && std::isfinite(v.y);
}

inline bool is_finite_float3(const float3 &v)
{
  return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
}

inline float canonicalize_zero(const float v)
{
  return (v == 0.0f) ? 0.0f : v;
}

inline uint32_t canonical_float_bits(const float v)
{
  const float clean = (v == 0.0f) ? 0.0f : v;
  uint32_t bits = 0;
  std::memcpy(&bits, &clean, sizeof(bits));
  return bits;
}

/* Positions are written as the stock exporter writes them (`zup2yup`: x, z, -y), signed zeros
 * included: unlike normals and UVs, they never pass through its deduplication, which is what makes
 * -0.0 into 0.0 there. */
/* A subnormal float, read from its bits: a comparison would see zero where the CPU treats
 * subnormal operands as zero (Blender enables that), which is exactly the case to find. */
inline bool is_subnormal(const float v)
{
  uint32_t bits = 0;
  std::memcpy(&bits, &v, sizeof(bits));
  return (bits & 0x7f800000u) == 0 && (bits & 0x007fffffu) != 0;
}

inline float3 transform_position(const float3 &p, const bool yup)
{
  if (yup) {
    return float3(p.x, p.z, -p.y);
  }
  return p;
}

inline float3 transform_normal(const float3 &n_in, const bool yup)
{
  /* Match `io_scene_gltf2`: `np.round(normals, ROUNDING_DIGIT=4)` -> normalize -> zero normal
   * fallback to (0, 0, 1) -> `zup2yup`. Division by 10000.0f matches NumPy's float32 `rint(x*1e4)/1e4`
   * bit-for-bit. */
  float x = std::rint(n_in.x * 10000.0f) / 10000.0f;
  float y = std::rint(n_in.y * 10000.0f) / 10000.0f;
  float z = std::rint(n_in.z * 10000.0f) / 10000.0f;
  /* `np.linalg.norm(axis=1)`: each square rounded, then summed left to right, never fused (the
   * file turns contraction off): one rounding per operation, as NumPy's separate ufuncs do. */
  const float xx = x * x;
  const float yy = y * y;
  const float zz = z * z;
  const float sum_xy = xx + yy;
  const float sum = sum_xy + zz;
  const float len = std::sqrt(sum);
  if (len != 0.0f) {
    x /= len;
    y /= len;
    z /= len;
  }
  /* Stock then makes an all-zero normal +Z: a zero vector, and one whose length overflowed to
   * infinity (each part divided by it is zero). */
  if (x == 0.0f && y == 0.0f && z == 0.0f) {
    x = 0.0f;
    y = 0.0f;
    z = 1.0f;
  }
  if (yup) {
    return float3(canonicalize_zero(x), canonicalize_zero(z), canonicalize_zero(-y));
  }
  return float3(canonicalize_zero(x), canonicalize_zero(y), canonicalize_zero(z));
}

inline float2 transform_uv(const float2 &uv)
{
  return float2(canonicalize_zero(uv.x), canonicalize_zero(1.0f - uv.y));
}

/* Spillover hash key used ONLY when a single vertex has > VERT_CHAIN_SPILLOVER_LIMIT distinct
 * attribute combinations (e.g. high-segment flat-shaded sphere pole). */
struct CornerKey {
  int32_t vert_idx = 0;
  uint32_t norm_bits[3] = {0, 0, 0};
  Vector<uint32_t, 4> uv_bits;

  uint64_t hash() const
  {
    uint64_t h = get_default_hash(vert_idx, norm_bits[0], norm_bits[1], norm_bits[2]);
    for (const uint32_t b : uv_bits) {
      h = get_default_hash(h, b);
    }
    return h;
  }

  bool operator==(const CornerKey &other) const
  {
    if (vert_idx != other.vert_idx || norm_bits[0] != other.norm_bits[0] ||
        norm_bits[1] != other.norm_bits[1] || norm_bits[2] != other.norm_bits[2] ||
        uv_bits.size() != other.uv_bits.size())
    {
      return false;
    }
    for (const int64_t i : uv_bits.index_range()) {
      if (uv_bits[i] != other.uv_bits[i]) {
        return false;
      }
    }
    return true;
  }
};

struct PrecomputedMeshData {
  Span<float3> positions;
  Span<int> corner_verts;
  Span<int3> corner_tris;
  Span<int> corner_tri_faces;
  bool use_normals = false;
  bool yup = true;
  Array<float3> proc_normals;
  Vector<Array<float2>> proc_uvs;

  inline bool corners_equal(const int32_t c_a, const int32_t c_b) const
  {
    if (use_normals) {
      const float3 &na = proc_normals[c_a];
      const float3 &nb = proc_normals[c_b];
      if (canonical_float_bits(na.x) != canonical_float_bits(nb.x) ||
          canonical_float_bits(na.y) != canonical_float_bits(nb.y) ||
          canonical_float_bits(na.z) != canonical_float_bits(nb.z))
      {
        return false;
      }
    }
    for (const int64_t u : proc_uvs.index_range()) {
      const float2 &uva = proc_uvs[u][c_a];
      const float2 &uvb = proc_uvs[u][c_b];
      if (canonical_float_bits(uva.x) != canonical_float_bits(uvb.x) ||
          canonical_float_bits(uva.y) != canonical_float_bits(uvb.y))
      {
        return false;
      }
    }
    return true;
  }

  CornerKey make_key(const int32_t vert_idx, const int32_t corner_idx) const
  {
    CornerKey key;
    key.vert_idx = vert_idx;
    if (use_normals) {
      const float3 &n = proc_normals[corner_idx];
      key.norm_bits[0] = canonical_float_bits(n.x);
      key.norm_bits[1] = canonical_float_bits(n.y);
      key.norm_bits[2] = canonical_float_bits(n.z);
    }
    if (!proc_uvs.is_empty()) {
      key.uv_bits.reserve(proc_uvs.size() * 2);
      for (const int64_t u : proc_uvs.index_range()) {
        const float2 &uv = proc_uvs[u][corner_idx];
        key.uv_bits.append(canonical_float_bits(uv.x));
        key.uv_bits.append(canonical_float_bits(uv.y));
      }
    }
    return key;
  }
};

struct ExtractedAttributes {
  uint32_t vertex_count = 0;
  Vector<float3> positions;
  Vector<float3> normals;
  Vector<Vector<float2>> uvs;
  bool has_non_finite = false;
};

struct ExtractedPrimitive {
  int material_index = 0;
  uint32_t index_count = 0;
  int index_component_type = GLTF_COMPONENT_UNSIGNED_SHORT;
  Vector<uint16_t> indices_u16;
  Vector<uint32_t> indices_u32;
  ExtractedAttributes attrs; /* Populated only when shared_accessors == false. */
  bool overflow = false;
};

static bool emit_attributes_from_reps(const PrecomputedMeshData &data,
                                      const Span<int32_t> out_corner_reps,
                                      ExtractedAttributes &r_attrs)
{
  const int64_t num_out = out_corner_reps.size();
  if (num_out > int64_t(std::numeric_limits<uint32_t>::max())) {
    return false;
  }
  r_attrs.vertex_count = uint32_t(num_out);
  r_attrs.positions.resize(num_out);
  if (data.use_normals) {
    r_attrs.normals.resize(num_out);
  }
  const int64_t num_uvs = data.proc_uvs.size();
  r_attrs.uvs.resize(num_uvs);
  for (const int64_t u : IndexRange(num_uvs)) {
    r_attrs.uvs[u].resize(num_out);
  }

  if (num_out == 0) {
    return true;
  }

  /* The bounds are taken in Python from the written positions, with the stock exporter's own
   * NumPy reduction (signed zeros as it gives them): none are computed here. */
  for (const int64_t i : IndexRange(num_out)) {
    const int32_t c = out_corner_reps[i];
    const int32_t v = data.corner_verts[c];
    const float3 p_raw = data.positions[v];
    if (!is_finite_float3(p_raw)) {
      r_attrs.has_non_finite = true;
      return false;
    }
    const float3 p = transform_position(p_raw, data.yup);
    if (!is_finite_float3(p)) {
      r_attrs.has_non_finite = true;
      return false;
    }
    r_attrs.positions[i] = p;
    if (data.use_normals) {
      r_attrs.normals[i] = data.proc_normals[c];
    }
    for (const int64_t u : IndexRange(num_uvs)) {
      r_attrs.uvs[u][i] = data.proc_uvs[u][c];
    }
  }

  return true;
}

static void pack_indices(const Span<uint32_t> raw_indices,
                         const uint32_t max_index,
                         ExtractedPrimitive &r_prim)
{
  if (raw_indices.size() > int64_t(std::numeric_limits<uint32_t>::max()) ||
      max_index >= 4294967295u)
  {
    r_prim.overflow = true;
    return;
  }
  r_prim.index_count = uint32_t(raw_indices.size());
  if (max_index < 65535u) {
    r_prim.index_component_type = GLTF_COMPONENT_UNSIGNED_SHORT;
    r_prim.indices_u16.resize(raw_indices.size());
    for (const int64_t i : raw_indices.index_range()) {
      r_prim.indices_u16[i] = uint16_t(raw_indices[i]);
    }
  }
  else {
    r_prim.index_component_type = GLTF_COMPONENT_UNSIGNED_INT;
    r_prim.indices_u32.resize(raw_indices.size());
    std::memcpy(
        r_prim.indices_u32.data(), raw_indices.data(), size_t(raw_indices.size()) * sizeof(uint32_t));
  }
}

class VertexDeduplicator {
 private:
  const PrecomputedMeshData &data_;
  /* Flat mode borrows a reusable per-worker `-1`-filled array and resets only touched entries.
   * Compact mode uses `vert_head_map_` so small material buckets stay O(bucket_verts) in memory
   * and time rather than O(num_verts). */
  MutableSpan<int32_t> vert_head_flat_;
  Vector<int32_t> touched_verts_;
  Map<int32_t, int32_t> vert_head_map_;
  bool use_flat_ = false;
  Vector<int32_t> next_in_vert_;
  Vector<int32_t> out_corner_reps_;
  Map<CornerKey, uint32_t> spillover_;

  inline int32_t lookup_head(const int32_t v) const
  {
    if (use_flat_) {
      return vert_head_flat_[v];
    }
    const int32_t *ptr = vert_head_map_.lookup_ptr(v);
    return (ptr != nullptr) ? *ptr : -1;
  }

  inline void set_head(const int32_t v, const int32_t new_head, const bool was_empty)
  {
    if (use_flat_) {
      if (was_empty) {
        touched_verts_.append(v);
      }
      vert_head_flat_[v] = new_head;
    }
    else if (was_empty) {
      vert_head_map_.add_new(v, new_head);
    }
    else {
      vert_head_map_.add_overwrite(v, new_head);
    }
  }

 public:
  /* Flat mode constructor: caller supplies a `-1`-initialized span of length `num_verts`. */
  VertexDeduplicator(const PrecomputedMeshData &data,
                     MutableSpan<int32_t> reusable_vert_head,
                     const int64_t reserve_out)
      : data_(data), vert_head_flat_(reusable_vert_head), use_flat_(true)
  {
    next_in_vert_.reserve(reserve_out);
    out_corner_reps_.reserve(reserve_out);
    touched_verts_.reserve(reserve_out);
  }

  /* Compact map mode constructor: O(bucket_verts) memory for small buckets on large meshes. */
  VertexDeduplicator(const PrecomputedMeshData &data, const int64_t reserve_out)
      : data_(data), use_flat_(false)
  {
    vert_head_map_.reserve(reserve_out);
    next_in_vert_.reserve(reserve_out);
    out_corner_reps_.reserve(reserve_out);
  }

  ~VertexDeduplicator()
  {
    if (use_flat_) {
      for (const int32_t v : touched_verts_) {
        vert_head_flat_[v] = -1;
      }
    }
  }

  inline uint32_t get_or_insert(const int32_t corner_idx)
  {
    const int32_t v = data_.corner_verts[corner_idx];
    const int32_t head = lookup_head(v);

    if (head == -1) {
      const uint32_t out_idx = uint32_t(out_corner_reps_.size());
      out_corner_reps_.append(corner_idx);
      next_in_vert_.append(-1);
      set_head(v, int32_t(out_idx), true);
      return out_idx;
    }

    if (head == -2) {
      const CornerKey key = data_.make_key(v, corner_idx);
      if (const uint32_t *existing = spillover_.lookup_ptr(key)) {
        return *existing;
      }
      const uint32_t out_idx = uint32_t(out_corner_reps_.size());
      out_corner_reps_.append(corner_idx);
      next_in_vert_.append(-1);
      spillover_.add_new(key, out_idx);
      return out_idx;
    }

    int32_t cur = head;
    int chain_len = 0;
    while (cur != -1) {
      if (data_.corners_equal(out_corner_reps_[cur], corner_idx)) {
        return uint32_t(cur);
      }
      cur = next_in_vert_[cur];
      ++chain_len;
    }

    const uint32_t out_idx = uint32_t(out_corner_reps_.size());
    out_corner_reps_.append(corner_idx);

    if (chain_len < VERT_CHAIN_SPILLOVER_LIMIT) {
      next_in_vert_.append(head);
      set_head(v, int32_t(out_idx), false);
    }
    else {
      next_in_vert_.append(-1);
      /* Migrate existing chain for this high-degree vertex into spillover map. */
      int32_t mig = head;
      while (mig != -1) {
        const int32_t next_mig = next_in_vert_[mig];
        spillover_.add_new(data_.make_key(v, out_corner_reps_[mig]), uint32_t(mig));
        mig = next_mig;
      }
      spillover_.add_new(data_.make_key(v, corner_idx), out_idx);
      set_head(v, -2, false);
    }
    return out_idx;
  }

  Span<int32_t> corner_reps() const
  {
    return out_corner_reps_.as_span();
  }

  MutableSpan<int32_t> corner_reps_for_write()
  {
    return out_corner_reps_.as_mutable_span();
  }

  Vector<int32_t> take_corner_reps()
  {
    return std::move(out_corner_reps_);
  }
};

/* The stock exporter's vertex order. `fast_structured_np_unique` sorts its rows by their bytes
 * read as 32-bit words: (vertex index, normal bits, UV bits...), signed zeros already made 0.0,
 * compared word by word as unsigned integers. Puts `reps` (one corner per output vertex) in that
 * order and renumbers every index list in `index_lists` to match, so the output is the stock
 * exporter's, byte for byte. */
static void order_like_stock(const PrecomputedMeshData &data,
                             MutableSpan<int32_t> reps,
                             const Span<MutableSpan<uint32_t>> index_lists)
{
  const int64_t n = reps.size();
  if (n < 2) {
    return;
  }
  const int64_t words = 1 + (data.use_normals ? 3 : 0) + 2 * data.proc_uvs.size();
  Array<uint32_t> keys(n * words);
  threading::parallel_for(IndexRange(n), 4096, [&](const IndexRange range) {
    for (const int64_t i : range) {
      const int32_t c = reps[i];
      uint32_t *key = &keys[i * words];
      *key++ = uint32_t(data.corner_verts[c]);
      if (data.use_normals) {
        const float3 &nrm = data.proc_normals[c];
        *key++ = canonical_float_bits(nrm.x);
        *key++ = canonical_float_bits(nrm.y);
        *key++ = canonical_float_bits(nrm.z);
      }
      for (const int64_t u : data.proc_uvs.index_range()) {
        const float2 &uv = data.proc_uvs[u][c];
        *key++ = canonical_float_bits(uv.x);
        *key++ = canonical_float_bits(uv.y);
      }
    }
  });
  Array<int32_t> order(n);
  for (const int64_t i : IndexRange(n)) {
    order[i] = int32_t(i);
  }
  parallel_sort(order.begin(), order.end(), [&](const int32_t a, const int32_t b) {
    const uint32_t *key_a = &keys[int64_t(a) * words];
    const uint32_t *key_b = &keys[int64_t(b) * words];
    for (int64_t w = 0; w < words; w++) {
      if (key_a[w] != key_b[w]) {
        return key_a[w] < key_b[w];
      }
    }
    return false;
  });
  Array<uint32_t> renumber(n);
  Array<int32_t> sorted_reps(n);
  for (const int64_t i : IndexRange(n)) {
    renumber[order[i]] = uint32_t(i);
    sorted_reps[i] = reps[order[i]];
  }
  reps.copy_from(sorted_reps);
  for (MutableSpan<uint32_t> indices : index_lists) {
    threading::parallel_for(indices.index_range(), 16384, [&](const IndexRange range) {
      for (const int64_t k : range) {
        indices[k] = renumber[indices[k]];
      }
    });
  }
}

struct MaterialBucket {
  int material_index = 0;
  Vector<int3> tris;
};

static const Mesh *extract_validated_mesh_ptr(PyObject *py_mesh, bool &r_error_set)
{
  r_error_set = false;
  if (!BPy_StructRNA_Check(py_mesh)) {
    PyErr_SetString(PyExc_TypeError, "expected a bpy.types.Mesh");
    r_error_set = true;
    return nullptr;
  }
  BPy_StructRNA *srna = reinterpret_cast<BPy_StructRNA *>(py_mesh);
  if (pyrna_struct_validity_check(srna) == -1) {
    r_error_set = true;
    return nullptr;
  }
  if (!RNA_struct_is_a(srna->ptr->type, RNA_Mesh)) {
    PyErr_SetString(PyExc_TypeError, "expected a bpy.types.Mesh");
    r_error_set = true;
    return nullptr;
  }
  return static_cast<const Mesh *>(srna->ptr->data);
}

static bool validate_mesh_base_topology(const Mesh &mesh, const bool use_normals)
{
  const int64_t num_verts = mesh.verts_num;
  const int64_t num_corners = mesh.corners_num;
  const int64_t num_faces = mesh.faces_num;
  const int64_t num_edges = mesh.edges_num;

  if (num_verts < 0 || num_corners < 0 || num_faces < 0 || num_edges < 0) {
    return false;
  }
  if (num_verts > std::numeric_limits<int32_t>::max() ||
      num_corners > std::numeric_limits<int32_t>::max())
  {
    return false;
  }
  if (num_verts == 0 || num_corners == 0 || num_faces == 0) {
    return true;
  }

  const Span<float3> positions = mesh.vert_positions();
  const Span<int> corner_verts = mesh.corner_verts();
  const Span<int> face_offsets = mesh.face_offsets();
  if (positions.size() != num_verts || corner_verts.size() != num_corners ||
      face_offsets.size() != num_faces + 1)
  {
    return false;
  }
  if (face_offsets[0] != 0 || face_offsets[num_faces] != num_corners) {
    return false;
  }

  std::atomic<bool> valid{true};
  threading::parallel_for(IndexRange(num_faces), 8192, [&](const IndexRange range) {
    if (!valid.load(std::memory_order_relaxed)) {
      return;
    }
    for (const int64_t f : range) {
      const int start = face_offsets[f];
      const int end = face_offsets[f + 1];
      if (start < 0 || end < start + 3 || end > num_corners) {
        valid.store(false, std::memory_order_relaxed);
        return;
      }
    }
  });
  if (!valid.load(std::memory_order_relaxed)) {
    return false;
  }

  threading::parallel_for(IndexRange(num_corners), 8192, [&](const IndexRange range) {
    if (!valid.load(std::memory_order_relaxed)) {
      return;
    }
    for (const int64_t c : range) {
      const int v = corner_verts[c];
      if (v < 0 || v >= num_verts) {
        valid.store(false, std::memory_order_relaxed);
        return;
      }
    }
  });
  if (!valid.load(std::memory_order_relaxed)) {
    return false;
  }

  if (use_normals) {
    const Span<int2> edges = mesh.edges();
    const Span<int> corner_edges = mesh.corner_edges();
    if (num_edges == 0 || edges.size() != num_edges || corner_edges.size() != num_corners) {
      return false;
    }
    threading::parallel_for(IndexRange(num_edges), 8192, [&](const IndexRange range) {
      if (!valid.load(std::memory_order_relaxed)) {
        return;
      }
      for (const int64_t e : range) {
        const int2 edge = edges[e];
        if (edge[0] < 0 || edge[0] >= num_verts || edge[1] < 0 || edge[1] >= num_verts) {
          valid.store(false, std::memory_order_relaxed);
          return;
        }
      }
    });
    if (!valid.load(std::memory_order_relaxed)) {
      return false;
    }
    threading::parallel_for(IndexRange(num_corners), 8192, [&](const IndexRange range) {
      if (!valid.load(std::memory_order_relaxed)) {
        return;
      }
      for (const int64_t c : range) {
        const int e = corner_edges[c];
        if (e < 0 || e >= num_edges) {
          valid.store(false, std::memory_order_relaxed);
          return;
        }
      }
    });
    if (!valid.load(std::memory_order_relaxed)) {
      return false;
    }
  }

  return true;
}

static PyObject *bytes_from_raw(const void *src, const size_t nbytes)
{
  if (nbytes > size_t(std::numeric_limits<Py_ssize_t>::max())) {
    PyErr_NoMemory();
    return nullptr;
  }
  return PyBytes_FromStringAndSize(static_cast<const char *>(src), Py_ssize_t(nbytes));
}

static PyObject *build_attrs_dict(const ExtractedAttributes &attrs, const bool has_normals)
{
  PyObject *pos_bytes = bytes_from_raw(attrs.positions.data(),
                                       size_t(attrs.positions.size()) * sizeof(float3));
  if (pos_bytes == nullptr) {
    return nullptr;
  }

  PyObject *norm_bytes = nullptr;
  if (has_normals) {
    norm_bytes = bytes_from_raw(attrs.normals.data(),
                                size_t(attrs.normals.size()) * sizeof(float3));
    if (norm_bytes == nullptr) {
      Py_DECREF(pos_bytes);
      return nullptr;
    }
  }
  else {
    norm_bytes = Py_NewRef(Py_None);
  }

  PyObject *uv_list = PyList_New(Py_ssize_t(attrs.uvs.size()));
  if (uv_list == nullptr) {
    Py_DECREF(pos_bytes);
    Py_DECREF(norm_bytes);
    return nullptr;
  }
  for (const int64_t u : attrs.uvs.index_range()) {
    PyObject *ub = bytes_from_raw(attrs.uvs[u].data(),
                                  size_t(attrs.uvs[u].size()) * sizeof(float2));
    if (ub == nullptr) {
      Py_DECREF(uv_list);
      Py_DECREF(pos_bytes);
      Py_DECREF(norm_bytes);
      return nullptr;
    }
    PyList_SET_ITEM(uv_list, Py_ssize_t(u), ub);
  }

  return Py_BuildValue("{s:K,s:N,s:N,s:N}",
                       "vertex_count",
                       (unsigned long long)attrs.vertex_count,
                       "pos_bytes",
                       pos_bytes,
                       "norm_bytes",
                       norm_bytes,
                       "uv_bytes",
                       uv_list);
}

static PyObject *py_get_used_material_indices(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_mesh = nullptr;
  if (!PyArg_ParseTuple(args, "O:get_used_material_indices", &py_mesh)) {
    return nullptr;
  }
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "_bpy._gltf_fast.get_used_material_indices must run on the main thread");
    return nullptr;
  }

  bool error_set = false;
  const Mesh *mesh = extract_validated_mesh_ptr(py_mesh, error_set);
  if (error_set) {
    return nullptr;
  }
  if (mesh == nullptr || mesh->faces_num < 0) {
    Py_RETURN_NONE;
  }
  if (mesh->faces_num == 0 || mesh->verts_num == 0 || mesh->corners_num == 0) {
    return PyList_New(0);
  }

  try {
    const bke::AttributeAccessor attributes = mesh->attributes();
    const VArray<int> mat_varray = *attributes.lookup<int>("material_index",
                                                           bke::AttrDomain::Face);
    if (!mat_varray) {
      PyObject *list = PyList_New(1);
      if (list == nullptr) {
        return nullptr;
      }
      PyObject *zero = PyLong_FromLong(0);
      if (zero == nullptr) {
        Py_DECREF(list);
        return nullptr;
      }
      PyList_SET_ITEM(list, 0, zero);
      return list;
    }

    if (mat_varray.size() != mesh->faces_num) {
      Py_RETURN_NONE;
    }

    if (mat_varray.is_single()) {
      const int val = mat_varray.get_internal_single();
      if (val < 0) {
        Py_RETURN_NONE;
      }
      PyObject *list = PyList_New(1);
      if (list == nullptr) {
        return nullptr;
      }
      PyObject *item = PyLong_FromLong(val);
      if (item == nullptr) {
        Py_DECREF(list);
        return nullptr;
      }
      PyList_SET_ITEM(list, 0, item);
      return list;
    }

    const VArraySpan<int> mat_span(mat_varray);
    bool seen_small[256] = {};
    Set<int> seen_large;
    for (const int m : mat_span) {
      if (m < 0) {
        Py_RETURN_NONE;
      }
      if (m < 256) {
        seen_small[m] = true;
      }
      else {
        seen_large.add(m);
      }
    }

    Vector<int> sorted_mats;
    for (int m = 0; m < 256; ++m) {
      if (seen_small[m]) {
        sorted_mats.append(m);
      }
    }
    if (!seen_large.is_empty()) {
      const int64_t large_start = sorted_mats.size();
      for (const int m : seen_large) {
        sorted_mats.append(m);
      }
      std::sort(sorted_mats.begin() + large_start, sorted_mats.end());
    }

    PyObject *list = PyList_New(Py_ssize_t(sorted_mats.size()));
    if (list == nullptr) {
      return nullptr;
    }
    for (const int64_t i : sorted_mats.index_range()) {
      PyObject *item = PyLong_FromLong(sorted_mats[i]);
      if (item == nullptr) {
        Py_DECREF(list);
        return nullptr;
      }
      PyList_SET_ITEM(list, Py_ssize_t(i), item);
    }
    return list;
  }
  catch (const std::bad_alloc &) {
    PyErr_NoMemory();
    return nullptr;
  }
  catch (...) {
    Py_RETURN_NONE;
  }
}

static PyObject *py_extract_mesh_primitives(PyObject * /*self*/, PyObject *args)
{
  PyObject *py_mesh = nullptr;
  int use_normals_i = 1;
  PyObject *py_uv_names = nullptr;
  int yup_i = 1;
  int split_by_material_i = 1;
  int shared_accessors_i = 0;

  if (!PyArg_ParseTuple(args,
                        "OpOppp:extract_mesh_primitives",
                        &py_mesh,
                        &use_normals_i,
                        &py_uv_names,
                        &yup_i,
                        &split_by_material_i,
                        &shared_accessors_i))
  {
    return nullptr;
  }

  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "_bpy._gltf_fast.extract_mesh_primitives must run on the main thread");
    return nullptr;
  }

  try {
    /* Finish ALL Python argument parsing (which can execute arbitrary Python via `__iter__`,
     * `__next__`, `__bool__`) BEFORE validating `py_mesh` and borrowing `Mesh *`! */
    Vector<std::string> uv_names;
    {
      ScopedPyObject uv_seq(PySequence_Fast(py_uv_names, "uv_layer_names must be a sequence"));
      if (!uv_seq) {
        return nullptr;
      }
      const Py_ssize_t num_uvs = PySequence_Fast_GET_SIZE(uv_seq.get());
      uv_names.reserve(num_uvs);
      for (Py_ssize_t i = 0; i < num_uvs; ++i) {
        PyObject *item = PySequence_Fast_GET_ITEM(uv_seq.get(), i);
        const char *name = PyUnicode_AsUTF8(item);
        if (name == nullptr) {
          return nullptr;
        }
        uv_names.append(std::string(name));
      }
    }

    const bool use_normals = (use_normals_i != 0);
    const bool yup = (yup_i != 0);
    const bool split_by_material = (split_by_material_i != 0);
    const bool shared_accessors = (shared_accessors_i != 0);

    bool error_set = false;
    const Mesh *mesh = extract_validated_mesh_ptr(py_mesh, error_set);
    if (error_set) {
      return nullptr;
    }
    if (mesh == nullptr) {
      Py_RETURN_NONE;
    }

    /* Keep the GIL held for the entire read of borrowed Mesh spans. TBB worker threads never
     * acquire the GIL, so full multi-core parallelism is preserved while concurrent Python
     * threads are prevented from mutating or freeing the Mesh mid-extraction. */
    if (!validate_mesh_base_topology(*mesh, use_normals)) {
      Py_RETURN_NONE;
    }

    const Span<float3> positions = mesh->vert_positions();
    /* Stock negates Y-up's Y with a multiply by -1, which reads a subnormal Y as zero where
     * Blender treats subnormal operands as zero; a native negation keeps it. A mesh with any
     * subnormal Y goes through the stock path, which writes what it writes on that machine.
     * Scanned before the empty-mesh return below, so a mesh with no faces (loose vertices only)
     * is judged too. */
    if (yup) {
      std::atomic<bool> subnormal{false};
      threading::parallel_for(positions.index_range(), 16384, [&](const IndexRange range) {
        for (const int64_t v : range) {
          if (is_subnormal(positions[v].y)) {
            subnormal.store(true, std::memory_order_relaxed);
            return;
          }
        }
      });
      if (subnormal.load(std::memory_order_relaxed)) {
        Py_RETURN_NONE;
      }
    }
    if (mesh->verts_num == 0 || mesh->corners_num == 0 || mesh->faces_num == 0) {
      PyObject *empty_list = PyList_New(0);
      if (empty_list == nullptr) {
        return nullptr;
      }
      return Py_BuildValue("(NO)", empty_list, Py_None);
    }
    const Span<int> corner_verts = mesh->corner_verts();
    /* Corner normals before the triangulation, in the stock exporter's order: computing them can
     * fill the mesh's face normal cache, which the triangulation of a concave face reads. */
    Span<float3> raw_normals;
    if (use_normals) {
      raw_normals = mesh->corner_normals();
      if (raw_normals.size() != corner_verts.size()) {
        Py_RETURN_NONE;
      }
    }
    const Span<int3> corner_tris = mesh->corner_tris();
    const Span<int> corner_tri_faces = mesh->corner_tri_faces();

    if (corner_tris.is_empty()) {
      PyObject *empty_list = PyList_New(0);
      if (empty_list == nullptr) {
        return nullptr;
      }
      return Py_BuildValue("(NO)", empty_list, Py_None);
    }

    const int64_t num_verts = positions.size();
    const int64_t num_corners = corner_verts.size();
    const int64_t num_faces = mesh->faces_num;
    const int64_t num_tris = corner_tris.size();

    if (corner_tri_faces.size() != num_tris ||
        num_tris > int64_t(std::numeric_limits<uint32_t>::max()) / 3)
    {
      Py_RETURN_NONE;
    }

    {
      std::atomic<bool> tris_valid{true};
      threading::parallel_for(IndexRange(num_tris), 8192, [&](const IndexRange range) {
        if (!tris_valid.load(std::memory_order_relaxed)) {
          return;
        }
        for (const int64_t t : range) {
          const int3 tri = corner_tris[t];
          const int face_i = corner_tri_faces[t];
          if (tri.x < 0 || tri.x >= num_corners || tri.y < 0 || tri.y >= num_corners ||
              tri.z < 0 || tri.z >= num_corners || face_i < 0 || face_i >= num_faces)
          {
            tris_valid.store(false, std::memory_order_relaxed);
            return;
          }
        }
      });
      if (!tris_valid.load(std::memory_order_relaxed)) {
        Py_RETURN_NONE;
      }
    }

    const bke::AttributeAccessor attributes = mesh->attributes();
    VArraySpan<int> material_indices;
    if (split_by_material) {
      if (const VArray<int> mat_varray = *attributes.lookup<int>("material_index",
                                                                 bke::AttrDomain::Face))
      {
        if (mat_varray.size() != num_faces) {
          Py_RETURN_NONE;
        }
        material_indices = VArraySpan<int>(mat_varray);
      }
    }

    Vector<VArraySpan<float2>> raw_uv_spans;
    raw_uv_spans.reserve(uv_names.size());
    for (const std::string &uv_name : uv_names) {
      const VArray<float2> uv_varray = *attributes.lookup<float2>(uv_name,
                                                                  bke::AttrDomain::Corner);
      if (!uv_varray || uv_varray.size() != num_corners) {
        Py_RETURN_NONE;
      }
      raw_uv_spans.append(VArraySpan<float2>(uv_varray));
    }

    PrecomputedMeshData data;
    data.positions = positions;
    data.corner_verts = corner_verts;
    data.corner_tris = corner_tris;
    data.corner_tri_faces = corner_tri_faces;
    data.use_normals = use_normals;
    data.yup = yup;

    std::atomic<bool> has_non_finite{false};
    Vector<ExtractedPrimitive> out_primitives;
    ExtractedAttributes shared_attrs;
    bool any_fallback = false;

    /* Pure C++/TBB compute on read-only mesh spans: release the GIL for dense meshes
     * so background Python threads (RPC/heartbeat/UI polling) are never blocked. */
    struct ScopedGilRelease {
      PyThreadState *saved = nullptr;
      explicit ScopedGilRelease(const bool release)
      {
        if (release) {
          saved = PyEval_SaveThread();
        }
      }
      ~ScopedGilRelease()
      {
        if (saved != nullptr) {
          PyEval_RestoreThread(saved);
        }
      }
      ScopedGilRelease(const ScopedGilRelease &) = delete;
      ScopedGilRelease &operator=(const ScopedGilRelease &) = delete;
    };

    {
      ScopedGilRelease gil_guard(num_corners >= 4096);

      if (use_normals) {
        data.proc_normals.reinitialize(num_corners);
        threading::parallel_for(IndexRange(num_corners), 4096, [&](const IndexRange range) {
          if (has_non_finite.load(std::memory_order_relaxed)) {
            return;
          }
          for (const int64_t i : range) {
            const float3 n_raw = raw_normals[i];
            if (!is_finite_float3(n_raw)) {
              has_non_finite.store(true, std::memory_order_relaxed);
              return;
            }
            const float3 n_proc = transform_normal(n_raw, yup);
            if (!is_finite_float3(n_proc)) {
              has_non_finite.store(true, std::memory_order_relaxed);
              return;
            }
            data.proc_normals[i] = n_proc;
          }
        });
        if (has_non_finite.load(std::memory_order_relaxed)) {
          any_fallback = true;
        }
      }

      if (!any_fallback) {
        data.proc_uvs.resize(raw_uv_spans.size());
        for (const int64_t u : raw_uv_spans.index_range()) {
          const Span<float2> src_uv = raw_uv_spans[u];
          data.proc_uvs[u].reinitialize(num_corners);
          MutableSpan<float2> dst_uv = data.proc_uvs[u];
          threading::parallel_for(IndexRange(num_corners), 4096, [&](const IndexRange range) {
            if (has_non_finite.load(std::memory_order_relaxed)) {
              return;
            }
            for (const int64_t i : range) {
              const float2 uv_raw = src_uv[i];
              if (!is_finite_float2(uv_raw)) {
                has_non_finite.store(true, std::memory_order_relaxed);
                return;
              }
              const float2 uv_proc = transform_uv(uv_raw);
              if (!is_finite_float2(uv_proc)) {
                has_non_finite.store(true, std::memory_order_relaxed);
                return;
              }
              dst_uv[i] = uv_proc;
            }
          });
          if (has_non_finite.load(std::memory_order_relaxed)) {
            any_fallback = true;
            break;
          }
        }
      }

      /* Bucket triangles by material index (ascending order to match `np.unique`).
       * Negative material indices fall back to stock for exact material-slot parity. */
      Vector<MaterialBucket> buckets;
      if (!any_fallback) {
        if (!split_by_material) {
          buckets.resize(1);
          buckets[0].material_index = -1;
          buckets[0].tris.resize(num_tris);
          std::memcpy(buckets[0].tris.data(), corner_tris.data(), size_t(num_tris) * sizeof(int3));
        }
        else if (material_indices.is_empty()) {
          buckets.resize(1);
          buckets[0].material_index = 0;
          buckets[0].tris.resize(num_tris);
          std::memcpy(buckets[0].tris.data(), corner_tris.data(), size_t(num_tris) * sizeof(int3));
        }
        else {
          int max_mat = 0;
          for (const int64_t t : IndexRange(num_tris)) {
            const int m = material_indices[corner_tri_faces[t]];
            if (m < 0) {
              any_fallback = true;
              break;
            }
            if (m > max_mat) {
              max_mat = m;
            }
          }

          if (!any_fallback && max_mat < 256) {
            int64_t counts[256] = {};
            for (const int64_t t : IndexRange(num_tris)) {
              counts[material_indices[corner_tri_faces[t]]]++;
            }
            int mat_to_bucket[256];
            std::fill_n(mat_to_bucket, 256, -1);
            for (int m = 0; m <= max_mat; ++m) {
              if (counts[m] > 0) {
                mat_to_bucket[m] = int(buckets.size());
                MaterialBucket b;
                b.material_index = m;
                b.tris.reserve(counts[m]);
                buckets.append(std::move(b));
              }
            }
            for (const int64_t t : IndexRange(num_tris)) {
              const int m = material_indices[corner_tri_faces[t]];
              buckets[mat_to_bucket[m]].tris.append(corner_tris[t]);
            }
          }
          else if (!any_fallback) {
            Map<int, Vector<int3>> mat_map;
            for (const int64_t t : IndexRange(num_tris)) {
              const int m = material_indices[corner_tri_faces[t]];
              mat_map.lookup_or_add_default(m).append(corner_tris[t]);
            }
            Vector<int> sorted_mats;
            sorted_mats.reserve(mat_map.size());
            for (const int m : mat_map.keys()) {
              sorted_mats.append(m);
            }
            std::sort(sorted_mats.begin(), sorted_mats.end());
            buckets.reserve(sorted_mats.size());
            for (const int m : sorted_mats) {
              MaterialBucket b;
              b.material_index = m;
              b.tris = std::move(mat_map.lookup(m));
              buckets.append(std::move(b));
            }
          }
        }
      }

      if (!any_fallback) {
        out_primitives.resize(buckets.size());

        if (!shared_accessors) {
          threading::EnumerableThreadSpecific<Array<int32_t>> tls_vert_head;

          auto extract_bucket = [&](const int64_t b_idx) {
            const MaterialBucket &bucket = buckets[b_idx];
            ExtractedPrimitive &prim = out_primitives[b_idx];
            prim.material_index = bucket.material_index;

            const int64_t b_tris = bucket.tris.size();
            if (b_tris > int64_t(std::numeric_limits<uint32_t>::max()) / 3) {
              prim.overflow = true;
              return;
            }
            const int64_t est_verts = std::min(num_verts, b_tris * 3);

            /* Use compact O(bucket_verts) map for small buckets on multi-material meshes, avoiding
             * O(materials * num_verts) memory and fill overhead. For dense buckets, reuse a single
             * per-worker flat array with O(touched) cleanup. */
            const bool use_compact = (buckets.size() > 1 && b_tris * 16 < num_verts);

            Vector<uint32_t> raw_indices(b_tris * 3);
            uint32_t max_idx = 0;

            Vector<int32_t> reps;
            auto run_dedup = [&](VertexDeduplicator &dedup) {
              for (const int64_t t : IndexRange(b_tris)) {
                const int3 tri = bucket.tris[t];
                const uint32_t i0 = dedup.get_or_insert(tri.x);
                const uint32_t i1 = dedup.get_or_insert(tri.y);
                const uint32_t i2 = dedup.get_or_insert(tri.z);
                raw_indices[t * 3 + 0] = i0;
                raw_indices[t * 3 + 1] = i1;
                raw_indices[t * 3 + 2] = i2;
                max_idx = std::max({max_idx, i0, i1, i2});
              }
              reps = dedup.take_corner_reps();
            };

            if (use_compact) {
              VertexDeduplicator dedup(data, est_verts);
              run_dedup(dedup);
            }
            else {
              Array<int32_t> &worker_head = tls_vert_head.local();
              if (worker_head.is_empty()) {
                worker_head.reinitialize(num_verts);
                worker_head.fill(-1);
              }
              VertexDeduplicator dedup(data, worker_head.as_mutable_span(), est_verts);
              run_dedup(dedup);
            }
            /* The deduplicator is gone, so this worker's table is clean again before the nested
             * parallel work below: a bucket this thread picks up while it waits starts from `-1`s. */
            const MutableSpan<uint32_t> bucket_indices = raw_indices.as_mutable_span();
            order_like_stock(data, reps.as_mutable_span(), Span(&bucket_indices, 1));
            pack_indices(raw_indices.as_span(), max_idx, prim);
            if (!prim.overflow) {
              if (!emit_attributes_from_reps(data, reps.as_span(), prim.attrs)) {
                prim.overflow = true;
              }
            }
          };

          if (buckets.size() > 1 && num_tris >= 4096) {
            threading::parallel_for(buckets.index_range(), 1, [&](const IndexRange range) {
              for (const int64_t b_idx : range) {
                extract_bucket(b_idx);
              }
            });
          }
          else {
            for (const int64_t b_idx : buckets.index_range()) {
              extract_bucket(b_idx);
            }
          }

          for (const ExtractedPrimitive &prim : out_primitives) {
            if (prim.overflow || prim.attrs.has_non_finite) {
              any_fallback = true;
              break;
            }
          }
        }
        else {
          /* Shared accessors across all material primitives. */
          Array<int32_t> vert_head(num_verts, -1);
          VertexDeduplicator dedup(
              data, vert_head.as_mutable_span(), std::min(num_verts, num_tris * 3));
          Array<Vector<uint32_t>> bucket_indices(buckets.size());
          for (const int64_t b_idx : buckets.index_range()) {
            const MaterialBucket &bucket = buckets[b_idx];
            out_primitives[b_idx].material_index = bucket.material_index;

            const int64_t b_tris = bucket.tris.size();
            if (b_tris > int64_t(std::numeric_limits<uint32_t>::max()) / 3) {
              any_fallback = true;
              break;
            }
            Vector<uint32_t> &raw_indices = bucket_indices[b_idx];
            raw_indices.resize(b_tris * 3);
            for (const int64_t t : IndexRange(b_tris)) {
              const int3 tri = bucket.tris[t];
              raw_indices[t * 3 + 0] = dedup.get_or_insert(tri.x);
              raw_indices[t * 3 + 1] = dedup.get_or_insert(tri.y);
              raw_indices[t * 3 + 2] = dedup.get_or_insert(tri.z);
            }
          }
          if (!any_fallback) {
            /* The stock exporter deduplicates every corner of the mesh at once, then indexes each
             * material's corners into that one list. */
            Vector<MutableSpan<uint32_t>> lists;
            for (Vector<uint32_t> &raw_indices : bucket_indices) {
              lists.append(raw_indices.as_mutable_span());
            }
            order_like_stock(data, dedup.corner_reps_for_write(), lists);
            for (const int64_t b_idx : buckets.index_range()) {
              const Span<uint32_t> raw_indices = bucket_indices[b_idx];
              uint32_t max_idx = 0;
              for (const uint32_t i : raw_indices) {
                max_idx = std::max(max_idx, i);
              }
              pack_indices(raw_indices, max_idx, out_primitives[b_idx]);
              if (out_primitives[b_idx].overflow) {
                any_fallback = true;
                break;
              }
            }
          }
          if (!any_fallback && !out_primitives.is_empty()) {
            if (!emit_attributes_from_reps(data, dedup.corner_reps(), shared_attrs)) {
              any_fallback = true;
            }
          }
        }
      }
    }

    if (any_fallback) {
      Py_RETURN_NONE;
    }

    PyObject *py_prims = PyList_New(Py_ssize_t(out_primitives.size()));
    if (py_prims == nullptr) {
      return nullptr;
    }

    for (const int64_t i : out_primitives.index_range()) {
      const ExtractedPrimitive &prim = out_primitives[i];
      PyObject *idx_bytes =
          (prim.index_component_type == GLTF_COMPONENT_UNSIGNED_SHORT) ?
              bytes_from_raw(prim.indices_u16.data(),
                             size_t(prim.indices_u16.size()) * sizeof(uint16_t)) :
              bytes_from_raw(prim.indices_u32.data(),
                             size_t(prim.indices_u32.size()) * sizeof(uint32_t));
      if (idx_bytes == nullptr) {
        Py_DECREF(py_prims);
        return nullptr;
      }

      PyObject *prim_dict = nullptr;
      if (!shared_accessors) {
        PyObject *attrs_dict = build_attrs_dict(prim.attrs, use_normals);
        if (attrs_dict == nullptr) {
          Py_DECREF(idx_bytes);
          Py_DECREF(py_prims);
          return nullptr;
        }
        prim_dict = Py_BuildValue("{s:i,s:K,s:i,s:N,s:N}",
                                  "material",
                                  prim.material_index,
                                  "index_count",
                                  (unsigned long long)prim.index_count,
                                  "index_component_type",
                                  prim.index_component_type,
                                  "indices_bytes",
                                  idx_bytes,
                                  "attrs",
                                  attrs_dict);
      }
      else {
        prim_dict = Py_BuildValue("{s:i,s:K,s:i,s:N}",
                                  "material",
                                  prim.material_index,
                                  "index_count",
                                  (unsigned long long)prim.index_count,
                                  "index_component_type",
                                  prim.index_component_type,
                                  "indices_bytes",
                                  idx_bytes);
      }

      if (prim_dict == nullptr) {
        Py_DECREF(py_prims);
        return nullptr;
      }
      PyList_SET_ITEM(py_prims, Py_ssize_t(i), prim_dict);
    }

    PyObject *py_shared = Py_NewRef(Py_None);
    if (shared_accessors && !out_primitives.is_empty()) {
      Py_DECREF(py_shared);
      py_shared = build_attrs_dict(shared_attrs, use_normals);
      if (py_shared == nullptr) {
        Py_DECREF(py_prims);
        return nullptr;
      }
    }

    return Py_BuildValue("(NN)", py_prims, py_shared);
  }
  catch (const std::bad_alloc &) {
    PyErr_NoMemory();
    return nullptr;
  }
  catch (...) {
    Py_RETURN_NONE;
  }
}

static PyMethodDef gltf_fast_methods[] = {
    {"get_used_material_indices",
     py_get_used_material_indices,
     METH_VARARGS,
     "Return sorted unique face material indices on a Blender Mesh, or None on invalid/negative indices."},
    {"extract_mesh_primitives",
     py_extract_mesh_primitives,
     METH_VARARGS,
     "Extract glTF-ready deduplicated mesh primitive byte buffers directly from a Blender Mesh."},
    {"encode_images_batch",
     py_gltf_fast_encode_images_batch,
     METH_VARARGS,
     "Encode a batch of glTF texture images in parallel in-memory with stock-identical output."},
    {nullptr, nullptr, 0, nullptr},
};

static PyModuleDef gltf_fast_module_def = {
    PyModuleDef_HEAD_INIT,
    "_bpy._gltf_fast",
    "Native C++ glTF mesh primitive extraction fast path.",
    0,
    gltf_fast_methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

}  // namespace

PyObject *BPY_gltf_fast_module()
{
  return PyModule_Create(&gltf_fast_module_def);
}

}  // namespace blender
