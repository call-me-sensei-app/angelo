/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Bevel edit (`doc/angelo/bevel_edit.rst`) beyond plain solids: UVs carried to the restored edge,
 * triangulated meshes read and given back with every attribute and flag, hidden geometry left
 * alone, mixed bevels each keeping their own values, softened edges, and a dense ruled surface
 * read in bounded time.
 */

#include "BLI_math_constants.hh"
#include "BLI_time.hh"

#include "bmesh_bevel_edit_test_util.hh"

namespace blender {

static void expect_same_corners_and_uvs(BMesh *got_mesh, BMesh *want_mesh)
{
  const Vector<std::array<float, 5>> got = corners_with_uvs(got_mesh), want = corners_with_uvs(want_mesh);
  ASSERT_EQ(got.size(), want.size());
  for (const int i : got.index_range()) {
    for (int k = 0; k < 5; k++) {
      EXPECT_NEAR(got[i][k], want[i][k], 1.0f) << "corner " << i; /* 1e-3 after scaling. */
    }
  }
}

TEST_F(BMeshBevelEditTest, RemoveKeepsTheSupportsUVs)
{
  /* Without the fit, the supports' corners keep the UVs of the rails they came from: every face's
   * UV square would shrink by the bevel's width. */
  BMesh *bm = make_box_with_uvs();
  bevel_tagged_or_all(bm, 0.2f, 3, 0.5f);
  be::unbevel(bm, be::detect(bm, {}), {});
  BMesh *sharp = make_box_with_uvs();
  expect_same_corners_and_uvs(bm, sharp);
  BM_mesh_free(bm);
  BM_mesh_free(sharp);
}

TEST_F(BMeshBevelEditTest, SoftenKeepsUVs)
{
  /* Soften is Blender's bevel on the sharp edges: the same corners and UVs as the Bevel tool's. */
  BMesh *bm = make_box_with_uvs();
  be::SoftenParams params;
  params.width = 0.1f;
  params.segments = 3;
  EXPECT_EQ(be::soften(bm, {}, params).edges, 12);
  BMesh *direct = make_box_with_uvs();
  bevel_tagged_or_all(direct, 0.1f, 3, 0.5f);
  expect_same_corners_and_uvs(bm, direct);
  BM_mesh_free(bm);
  BM_mesh_free(direct);
}

/** Per face (its corners' positions, material, smooth, hidden, selected) and per edge (its ends,
 * seam, smooth, selected), sorted: equal for meshes with the same faces, edges and flags. */
static Vector<std::array<int, 12>> face_and_edge_signature(BMesh *bm)
{
  Vector<std::array<int, 12>> out;
  auto q = [](const float v) { return int(std::lround(v * 1e3f)); };
  BMIter iter;
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    float c[3];
    BM_face_calc_center_median(f, c);
    out.append({0, f->len, q(c[0]), q(c[1]), q(c[2]), f->mat_nr,
                BM_elem_flag_test(f, BM_ELEM_SMOOTH) ? 1 : 0, BM_elem_flag_test(f, BM_ELEM_HIDDEN) ? 1 : 0,
                BM_elem_flag_test(f, BM_ELEM_SELECT) ? 1 : 0, 0, 0, 0});
  }
  BMEdge *e;
  BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
    float mid[3];
    mid_v3_v3v3(mid, e->v1->co, e->v2->co);
    out.append({1, 0, q(mid[0]), q(mid[1]), q(mid[2]), 0, BM_elem_flag_test(e, BM_ELEM_SMOOTH) ? 1 : 0,
                BM_elem_flag_test(e, BM_ELEM_SEAM) ? 1 : 0, BM_elem_flag_test(e, BM_ELEM_SELECT) ? 1 : 0, 0,
                0, 0});
  }
  std::sort(out.begin(), out.end());
  return out;
}

/** A triangulated beveled box whose triangles differ: materials, smooth shading, seams and sharp
 * edges on some diagonals, and some triangles selected. */
static BMesh *make_marked_triangulated_box()
{
  BMesh *bm = make_box();
  bevel_tagged_or_all(bm, 0.1f, 3, 0.5f);
  triangulate(bm);
  BMIter iter;
  BMFace *f;
  int i = 0;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    f->mat_nr = (i % 5 == 0) ? 1 : 0;
    BM_elem_flag_set(f, BM_ELEM_SMOOTH, i % 3 != 0);
    if (i % 7 == 0) {
      BM_face_select_set(bm, f, true);
    }
    i++;
  }
  BMEdge *e;
  i = 0;
  BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
    BM_elem_flag_set(e, BM_ELEM_SEAM, i % 11 == 0);
    BM_elem_flag_set(e, BM_ELEM_SMOOTH, i % 13 != 0);
    i++;
  }
  return bm;
}

TEST_F(BMeshBevelEditTest, PairingGivesEveryTriangleBack)
{
  /* Pairing to read the bevels, then splitting back (what Select Bevels and Measure do), leaves
   * every triangle with its own material, flags and selection, and every diagonal with its seam,
   * shading and selection. */
  BMesh *bm = make_marked_triangulated_box();
  const Vector<std::array<int, 12>> before = face_and_edge_signature(bm);
  const int selected_faces = bm->totfacesel, selected_edges = bm->totedgesel;
  be::DetectParams params;
  params.pair_triangles = true;
  const be::Detection found = be::detect(bm, params);
  EXPECT_GT(found.pairs_joined, 0);
  be::split_pairs(bm, found);
  EXPECT_EQ(face_and_edge_signature(bm), before);
  EXPECT_EQ(bm->totfacesel, selected_faces);
  EXPECT_EQ(bm->totedgesel, selected_edges);
  EXPECT_EQ(CustomData_get_offset_named(&bm->ldata, CD_PROP_INT32, "_angelo_bevel_pair"), -1);
  BM_mesh_free(bm);
}

TEST_F(BMeshBevelEditTest, PairingLeavesOtherTrianglesAlone)
{
  /* A triangulated sphere has no bevel: pairing must leave every triangle as it was. */
  BMesh *bm = make_sphere();
  triangulate(bm);
  const Vector<std::array<int, 12>> before = face_and_edge_signature(bm);
  be::DetectParams params;
  params.pair_triangles = true;
  const be::Detection found = be::detect(bm, params);
  EXPECT_EQ(found.strips.size(), 0);
  be::split_pairs(bm, found);
  EXPECT_EQ(face_and_edge_signature(bm), before);
  BM_mesh_free(bm);
}

TEST_F(BMeshBevelEditTest, TriangulatedBevelsFoundAndRemoved)
{
  /* An exported or generated model: every face triangulated, each bevel quad split in two. */
  BMesh *bm = make_box();
  bevel_tagged_or_all(bm, 0.1f, 3, 0.5f);
  triangulate(bm);
  be::DetectParams quads_only;
  EXPECT_EQ(be::detect(bm, quads_only).strips.size(), 0); /* Without pairing, triangles are no strip. */
  be::DetectParams params;
  params.pair_triangles = true;
  const be::Detection found = be::detect(bm, params);
  EXPECT_EQ(found.strips.size(), 12);
  for (const be::Strip &strip : found.strips) {
    EXPECT_EQ(strip.segments, 3);
  }
  const be::UnbevelResult done = be::unbevel(bm, found, {});
  EXPECT_EQ(done.groups_refused, 0);
  BMesh *sharp = make_box();
  EXPECT_EQ(bm->totvert, sharp->totvert);
  expect_same_positions(bm, sharp, 1e-4f);
  /* The supports stay triangles, and the pairing leaves nothing behind. */
  BMIter iter;
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    EXPECT_EQ(f->len, 3);
  }
  EXPECT_EQ(CustomData_get_offset_named(&bm->ldata, CD_PROP_INT32, "_angelo_bevel_pair"), -1);
  for (const be::Strip &strip : done.measured) {
    EXPECT_TRUE(strip.faces.is_empty()); /* Welded away: never handed back. */
  }
  BM_mesh_free(bm);
  BM_mesh_free(sharp);
}

TEST_F(BMeshBevelEditTest, SoftenBevelsSharpEdgesOnly)
{
  /* A sharp box: every edge softened, as Blender's bevel would. */
  BMesh *bm = make_box();
  be::SoftenParams params;
  params.width = 0.1f;
  params.segments = 3;
  be::DetectParams detect_params;
  detect_params.pair_triangles = true; /* As the operator detects. */
  const be::SoftenResult done = be::soften(bm, detect_params, params);
  EXPECT_EQ(done.edges, 12);
  BMesh *direct = make_box();
  bevel_tagged_or_all(direct, 0.1f, 3, 0.5f);
  expect_same_counts(bm, direct);
  expect_same_positions(bm, direct, 1e-4f);
  /* Softened again: its edges are all in bevels now, so nothing changes. */
  const int faces = bm->totface;
  EXPECT_EQ(be::soften(bm, detect_params, params).edges, 0);
  EXPECT_EQ(bm->totface, faces);
  BM_mesh_free(bm);
  BM_mesh_free(direct);
}

/** Two boxes in one mesh, at x = -3 and x = 3, beveled with different widths and segment counts. */
static BMesh *make_two_beveled_boxes(const float width_a, const int segments_a, const float width_b,
                                     const int segments_b)
{
  BMesh *bm = new_bmesh();
  for (const float x : {-3.0f, 3.0f}) {
    float mat[4][4];
    unit_m4(mat);
    mat[3][0] = x;
    BMO_op_callf(bm, BMO_FLAG_DEFAULTS, "create_cube matrix=%m4 size=%f", mat, 2.0f);
  }
  BM_mesh_normals_update(bm);
  for (const bool left : {true, false}) {
    BMIter iter;
    BMEdge *e;
    BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
      BM_elem_flag_set(e, BM_ELEM_SELECT, (e->v1->co[0] < 0.0f) == left);
    }
    bevel_tagged_or_all(
        bm, left ? width_a : width_b, left ? segments_a : segments_b, 0.5f, false);
  }
  BM_mesh_elem_hflag_disable_all(bm, BM_VERT | BM_EDGE | BM_FACE, BM_ELEM_SELECT, false);
  return bm;
}

/** Each strip's measured (side, width, segments), sorted: side 0 for the box at x < 0. */
static Vector<std::array<float, 3>> measure_each(BMesh *bm)
{
  BMesh *copy = BM_mesh_copy(bm);
  BM_mesh_normals_update(copy);
  const be::Detection found = be::detect(copy, {});
  Vector<float> sides;
  for (const be::Strip &strip : found.strips) {
    float c[3];
    BM_face_calc_center_median(strip.faces[0], c);
    sides.append(c[0] < 0.0f ? 0.0f : 1.0f);
  }
  const be::UnbevelResult done = be::unbevel(copy, found, {});
  Vector<std::array<float, 3>> out;
  for (const int i : done.measured.index_range()) {
    out.append({sides[i], done.measured[i].width, float(done.measured[i].segments)});
  }
  BM_mesh_free(copy);
  std::sort(out.begin(), out.end());
  return out;
}

TEST_F(BMeshBevelEditTest, MixedBevelsKeepTheirOwnValues)
{
  /* A narrow 2-segment box and a wide 4-segment box in one mesh. Changing only the shape keeps
   * each one's width and segments; scaling the widths keeps their proportion. */
  {
    BMesh *bm = make_two_beveled_boxes(0.05f, 2, 0.15f, 4);
    be::RebevelParams params;
    params.profile = 0.25f;
    be::rebevel(bm, be::detect(bm, {}), params);
    for (const std::array<float, 3> &m : measure_each(bm)) {
      EXPECT_NEAR(m[1], m[0] == 0.0f ? 0.05f : 0.15f, 1e-3f) << "side " << m[0];
      EXPECT_EQ(int(m[2]), m[0] == 0.0f ? 2 : 4) << "side " << m[0];
    }
    BM_mesh_free(bm);
  }
  {
    BMesh *bm = make_two_beveled_boxes(0.05f, 2, 0.15f, 4);
    be::RebevelParams params;
    params.width_scale = 2.0f;
    be::rebevel(bm, be::detect(bm, {}), params);
    for (const std::array<float, 3> &m : measure_each(bm)) {
      EXPECT_NEAR(m[1], m[0] == 0.0f ? 0.1f : 0.3f, 2e-3f) << "side " << m[0];
    }
    BM_mesh_free(bm);
  }
}

TEST_F(BMeshBevelEditTest, HiddenBevelsLeftAlone)
{
  /* One face of the left box hidden: its bevels would move it, so the left box is left out (and
   * counted), and the right box's bevels are still found. */
  BMesh *bm = make_two_beveled_boxes(0.1f, 3, 0.1f, 3);
  BMIter iter;
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    float c[3];
    BM_face_calc_center_median(f, c);
    if (c[0] < -3.9f) { /* The left box's -X face. */
      BM_elem_hide_set(bm, f, true);
    }
  }
  be::DetectParams params;
  params.skip_hidden = true;
  const be::Detection found = be::detect(bm, params);
  EXPECT_EQ(found.strips.size(), 12);
  EXPECT_EQ(found.groups_hidden, 1);
  for (const be::Strip &strip : found.strips) {
    float c[3];
    BM_face_calc_center_median(strip.faces[0], c);
    EXPECT_GT(c[0], 0.0f);
  }
  EXPECT_EQ(be::detect(bm, {}).strips.size(), 24); /* Object Mode has nothing hidden to respect. */
  BM_mesh_free(bm);
}

TEST_F(BMeshBevelEditTest, DenseRuledSurfaceIsQuick)
{
  /* A 512-sided prism, 256 faces tall: every horizontal ring closes and turns one way, and every
   * flat column is a candidate support (a lathe or an extrusion). Reading it must stay well under
   * a second (an earlier walk measured the flat region behind each rail anew: minutes). */
  constexpr int around = 512, tall = 256;
  BMesh *bm = new_bmesh();
  Vector<BMVert *> verts;
  for (int k = 0; k <= tall; k++) {
    for (int i = 0; i < around; i++) {
      const float a = 2.0f * float(M_PI) * float(i) / float(around);
      const float co[3] = {std::cos(a), std::sin(a), 4.0f * float(k) / float(tall)};
      verts.append(BM_vert_create(bm, co, nullptr, BM_CREATE_NOP));
    }
  }
  for (int k = 0; k < tall; k++) {
    for (int i = 0; i < around; i++) {
      const int j = (i + 1) % around;
      BMVert *quad[4] = {verts[k * around + i], verts[k * around + j], verts[(k + 1) * around + j],
                         verts[(k + 1) * around + i]};
      BM_face_create_verts(bm, quad, 4, nullptr, BM_CREATE_NOP, true);
    }
  }
  BM_mesh_normals_update(bm);
  const double start = BLI_time_now_seconds();
  const be::Detection found = be::detect(bm, {});
  const double seconds = BLI_time_now_seconds() - start;
  EXPECT_EQ(found.strips.size(), 0);
  /* Generous for unoptimized and sanitized builds; the optimized build takes a small fraction. */
  EXPECT_LT(seconds, 10.0) << "detection took " << seconds << " s on " << bm->totface << " faces";
  BM_mesh_free(bm);
}

}  // namespace blender
