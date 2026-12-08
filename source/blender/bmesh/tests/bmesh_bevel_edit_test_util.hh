/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * Shared fixtures of the bevel edit tests (`bmesh_bevel_edit_test.cc`,
 * `bmesh_bevel_edit_attrs_test.cc`): solids beveled by Blender's own bevel, and ways to compare
 * two meshes regardless of element order.
 */

#include <algorithm>
#include <array>
#include <cmath>

#include "testing/testing.h"

#include "BLI_math_matrix_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_vector.hh"

#include "BKE_customdata.hh"
#include "BKE_gtest_base.hh"

#include "DNA_scene_types.h"

#include "bmesh.hh"
#include "tools/bmesh_bevel_edit.hh"
#include "tools/bmesh_bevel_edit_intern.hh"

namespace blender {

namespace be = bmesh::bevel_edit;

class BMeshBevelEditTest : public bke::BlenderGTestBase {};

inline BMesh *new_bmesh()
{
  BMeshCreateParams params{};
  params.use_toolflags = true;
  BMesh *bm = BM_mesh_create(&bm_mesh_allocsize_default, &params);
  bm->selectmode = SCE_SELECT_EDGE;
  return bm;
}

inline BMesh *make_box()
{
  BMesh *bm = new_bmesh();
  float mat[4][4];
  unit_m4(mat);
  BMO_op_callf(bm, BMO_FLAG_DEFAULTS, "create_cube matrix=%m4 size=%f", mat, 2.0f);
  BM_mesh_normals_update(bm);
  return bm;
}

inline BMesh *make_cylinder(const int segments)
{
  BMesh *bm = new_bmesh();
  float mat[4][4];
  unit_m4(mat);
  BMO_op_callf(bm,
               BMO_FLAG_DEFAULTS,
               "create_cone matrix=%m4 cap_ends=%b cap_tris=%b segments=%i radius1=%f "
               "radius2=%f depth=%f",
               mat,
               true,
               false,
               segments,
               1.0f,
               1.0f,
               2.0f);
  BM_mesh_normals_update(bm);
  return bm;
}

inline BMesh *make_sphere()
{
  BMesh *bm = new_bmesh();
  float mat[4][4];
  unit_m4(mat);
  BMO_op_callf(bm,
               BMO_FLAG_DEFAULTS,
               "create_uvsphere matrix=%m4 u_segments=%i v_segments=%i radius=%f",
               mat,
               32,
               16,
               1.0f);
  BM_mesh_normals_update(bm);
  return bm;
}

/** An L-shaped prism (one concave vertical edge), outline counter-clockwise seen from +Z. */
inline BMesh *make_l_prism()
{
  BMesh *bm = new_bmesh();
  const float outline[6][2] = {{0, 0}, {3, 0}, {3, 1}, {1, 1}, {1, 2.5f}, {0, 2.5f}};
  BMVert *bottom[6], *top[6];
  for (int i = 0; i < 6; i++) {
    const float lo[3] = {outline[i][0], outline[i][1], 0.0f};
    const float hi[3] = {outline[i][0], outline[i][1], 1.5f};
    bottom[i] = BM_vert_create(bm, lo, nullptr, BM_CREATE_NOP);
    top[i] = BM_vert_create(bm, hi, nullptr, BM_CREATE_NOP);
  }
  BMVert *bottom_rev[6];
  for (int i = 0; i < 6; i++) {
    bottom_rev[i] = bottom[5 - i];
  }
  BM_face_create_verts(bm, top, 6, nullptr, BM_CREATE_NOP, true);
  BM_face_create_verts(bm, bottom_rev, 6, nullptr, BM_CREATE_NOP, true);
  for (int i = 0; i < 6; i++) {
    const int j = (i + 1) % 6;
    BMVert *side[4] = {bottom[i], bottom[j], top[j], top[i]};
    BM_face_create_verts(bm, side, 4, nullptr, BM_CREATE_NOP, true);
  }
  BM_mesh_normals_update(bm);
  return bm;
}

inline void bevel_tagged_or_all(BMesh *bm, const float offset, const int segments,
                                const float profile, const bool all = true)
{
  if (all) {
    BMO_op_callf(bm,
                 BMO_FLAG_DEFAULTS,
                 "bevel geom=%ae offset=%f segments=%i profile=%f affect=%i offset_type=%i",
                 offset,
                 segments,
                 profile,
                 BEVEL_AFFECT_EDGES,
                 BEVEL_AMT_OFFSET);
  }
  else {
    BMO_op_callf(bm,
                 BMO_FLAG_DEFAULTS,
                 "bevel geom=%he offset=%f segments=%i profile=%f affect=%i offset_type=%i",
                 BM_ELEM_SELECT,
                 offset,
                 segments,
                 profile,
                 BEVEL_AFFECT_EDGES,
                 BEVEL_AMT_OFFSET);
  }
  BM_mesh_normals_update(bm);
}

/** Vertex positions, sorted, for comparing two meshes regardless of element order. */
inline Vector<std::array<float, 3>> sorted_positions(BMesh *bm)
{
  Vector<std::array<float, 3>> out;
  BMIter iter;
  BMVert *v;
  BM_ITER_MESH (v, &iter, bm, BM_VERTS_OF_MESH) {
    /* Round so sorting is stable against float noise. */
    out.append({roundf(v->co[0] * 1e4f) / 1e4f,
                roundf(v->co[1] * 1e4f) / 1e4f,
                roundf(v->co[2] * 1e4f) / 1e4f});
  }
  std::sort(out.begin(), out.end());
  return out;
}

inline void expect_same_positions(BMesh *a, BMesh *b, const float tolerance)
{
  const Vector<std::array<float, 3>> pa = sorted_positions(a), pb = sorted_positions(b);
  ASSERT_EQ(pa.size(), pb.size());
  for (const int i : pa.index_range()) {
    for (int k = 0; k < 3; k++) {
      EXPECT_NEAR(pa[i][k], pb[i][k], tolerance) << "vertex " << i;
    }
  }
}

inline void expect_same_counts(BMesh *a, BMesh *b)
{
  EXPECT_EQ(a->totvert, b->totvert);
  EXPECT_EQ(a->totedge, b->totedge);
  EXPECT_EQ(a->totface, b->totface);
}

/** A box with the cube primitive's UVs. */
inline BMesh *make_box_with_uvs()
{
  BMesh *bm = new_bmesh();
  BM_data_layer_add_named(bm, &bm->ldata, CD_PROP_FLOAT2, "UVMap");
  float mat[4][4];
  unit_m4(mat);
  BMO_op_callf(bm, BMO_FLAG_DEFAULTS, "create_cube matrix=%m4 size=%f calc_uvs=%b", mat, 2.0f, true);
  BM_mesh_normals_update(bm);
  return bm;
}

/** Every corner as (position, UV), sorted: equal for two meshes whose faces carry the same UVs. */
inline Vector<std::array<float, 5>> corners_with_uvs(BMesh *bm)
{
  const int offset = CustomData_get_offset(&bm->ldata, CD_PROP_FLOAT2);
  Vector<std::array<float, 5>> out;
  BMIter iter;
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    BMLoop *l = BM_FACE_FIRST_LOOP(f), *first = l;
    do {
      const float *uv = BM_ELEM_CD_GET_FLOAT_P(l, offset);
      out.append({roundf(l->v->co[0] * 1e3f), roundf(l->v->co[1] * 1e3f), roundf(l->v->co[2] * 1e3f),
                  roundf(uv[0] * 1e3f), roundf(uv[1] * 1e3f)});
    } while ((l = l->next) != first);
  }
  std::sort(out.begin(), out.end());
  return out;
}

inline void triangulate(BMesh *bm)
{
  BMO_op_callf(bm, BMO_FLAG_DEFAULTS, "triangulate faces=%af quad_method=%i ngon_method=%i", 0, 0);
  BM_mesh_normals_update(bm);
}

}  // namespace blender
