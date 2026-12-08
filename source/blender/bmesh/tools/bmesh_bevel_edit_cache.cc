/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bmesh
 *
 * The reproduction gate's cache (`bmesh_bevel_edit_verify.cc`): one answer, for the last mesh and
 * settings it was computed for.
 */

#include <cstdint>
#include <mutex>
#include <optional>
#include <vector>

#include "BLI_span.hh"
#include "BLI_utildefines.hh"
#include "BLI_vector.hh"

#include "BKE_customdata.hh"

#include "bmesh.hh"
#include "bmesh_bevel_edit_intern.hh"

namespace blender::bmesh::bevel_edit {

namespace {

/** FNV-1a over everything the gate reads: positions, topology, the selection and hidden flags
 * detection honours, and the settings. The card previews each choice on a fresh copy of the same
 * mesh, so its later choices find the first one's answer. */
struct Key {
  uint64_t hash = 1469598103934665603ull;
  void add(const void *data, const size_t size)
  {
    const unsigned char *bytes = static_cast<const unsigned char *>(data);
    for (size_t i = 0; i < size; i++) {
      hash = (hash ^ bytes[i]) * 1099511628211ull;
    }
  }
  template<typename T> void add(const T &value)
  {
    add(&value, sizeof(T));
  }
};

/** The flags detection, pairing and the weld read: selection, hiding, seams, smoothing. */
constexpr char read_flags = BM_ELEM_SELECT | BM_ELEM_HIDDEN | BM_ELEM_SEAM | BM_ELEM_SMOOTH;

/** Every value layer of an element (UVs, colors, creases, sharp flags, strings, which are stored
 * inline and compared by pairing, the original index), by type, name and bytes. Deform weights hold
 * pointers, whose bytes differ between copies of one mesh, and nothing the gate reads uses them. */
void add_layers(Key &key, const CustomData &data, const void *block)
{
  for (const CustomDataLayer &layer : Span(data.layers, data.totlayer)) {
    if (layer.type == CD_MDEFORMVERT || block == nullptr) {
      continue;
    }
    key.add(layer.type);
    key.add(layer.name, sizeof(layer.name));
    key.add(POINTER_OFFSET(block, layer.offset), CustomData_sizeof(eCustomDataType(layer.type)));
  }
}

uint64_t key_of(BMesh *bm, const DetectParams &detect_params, const RebevelParams &params)
{
  Key key;
  BM_mesh_elem_index_ensure(bm, BM_VERT);
  key.add(bm->totvert);
  key.add(bm->totedge);
  key.add(bm->totface);
  key.add(bm->selectmode);
  BMIter iter;
  BMVert *v;
  BM_ITER_MESH (v, &iter, bm, BM_VERTS_OF_MESH) {
    key.add(v->co, sizeof(float[3]));
    key.add(char(v->head.hflag & read_flags));
    add_layers(key, bm->vdata, v->head.data);
  }
  BMEdge *e;
  BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
    key.add(BM_elem_index_get(e->v1));
    key.add(BM_elem_index_get(e->v2));
    key.add(char(e->head.hflag & read_flags));
    add_layers(key, bm->edata, e->head.data);
  }
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    key.add(char(f->head.hflag & read_flags));
    key.add(f->mat_nr);
    key.add(f->len);
    add_layers(key, bm->pdata, f->head.data);
    BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
    do {
      key.add(BM_elem_index_get(l->v));
      add_layers(key, bm->ldata, l->head.data);
    } while ((l = l->next) != first);
  }
  key.add(detect_params.flat_angle);
  key.add(detect_params.max_turn);
  key.add(detect_params.support_ratio);
  key.add(detect_params.max_width);
  key.add(detect_params.only_selected);
  key.add(detect_params.skip_hidden);
  key.add(detect_params.pair_triangles);
  key.add(params.clamp_overlap);
  for (const int index : params.parent_vertices) {
    key.add(index);
  }
  return key.hash;
}

/* Standard containers: a static holding guarded allocations would read as a leak at exit. */
std::mutex cache_mutex;
std::optional<uint64_t> cache_key;
std::vector<int> cache_unreproduced, cache_unverified, cache_unjudged;

Vector<int> to_vector(const std::vector<int> &values)
{
  return Vector<int>(Span<int>(values.data(), int64_t(values.size())));
}

}  // namespace

std::optional<ReproductionGate> cached_reproduction(BMesh *bm,
                                                    const DetectParams &detect_params,
                                                    const RebevelParams &params)
{
  const uint64_t key = key_of(bm, detect_params, params);
  std::lock_guard lock(cache_mutex);
  if (cache_key != key) {
    return std::nullopt;
  }
  return ReproductionGate{
      to_vector(cache_unreproduced), to_vector(cache_unverified), to_vector(cache_unjudged), {}};
}

void remember_reproduction(BMesh *bm,
                           const DetectParams &detect_params,
                           const RebevelParams &params,
                           const ReproductionGate &gate)
{
  const uint64_t key = key_of(bm, detect_params, params);
  std::lock_guard lock(cache_mutex);
  cache_key = key;
  cache_unreproduced.assign(gate.unreproduced.begin(), gate.unreproduced.end());
  cache_unverified.assign(gate.unverified.begin(), gate.unverified.end());
  cache_unjudged.assign(gate.unjudged.begin(), gate.unjudged.end());
}

}  // namespace blender::bmesh::bevel_edit
