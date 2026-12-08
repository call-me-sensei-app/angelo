/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Bevel edit (`doc/angelo/bevel_edit.rst`): bevels made by Blender's own bevel on solids of
 * different kinds (box, L-shaped prism with a concave edge, cylinder, single edge) are found with
 * their segment count, width and profile, removed back to the exact sharp solid, and rebuilt to
 * match what Blender's bevel makes from the sharp solid directly. Surfaces with no bevel (a sharp
 * box, a cylinder, a sphere, a box cut into a grid) yield none; a straight chamfer cut into
 * segments is one bevel. Attributes, triangulated meshes, hidden geometry, mixed
 * bevels and dense meshes: `bmesh_bevel_edit_attrs_test.cc`.
 */

#include "bmesh_bevel_edit_test_util.hh"

namespace blender {

TEST_F(BMeshBevelEditTest, BoxChamferRemovedToSharpBox)
{
  BMesh *bm = make_box();
  bevel_tagged_or_all(bm, 0.1f, 1, 0.5f);
  const be::Detection found = be::detect(bm, {});
  EXPECT_EQ(found.strips.size(), 12);
  EXPECT_EQ(found.corner_faces.size(), 8);
  for (const be::Strip &strip : found.strips) {
    EXPECT_EQ(strip.segments, 1);
    EXPECT_GT(strip.turn, 0.0f);
  }
  const be::UnbevelResult done = be::unbevel(bm, found, {});
  EXPECT_EQ(done.groups_refused, 0);
  EXPECT_EQ(done.restored_edges, 12);
  EXPECT_EQ(done.non_manifold_after, 0);
  BMesh *sharp = make_box();
  expect_same_counts(bm, sharp);
  expect_same_positions(bm, sharp, 1e-4f);
  for (const be::Strip &strip : done.measured) {
    EXPECT_NEAR(strip.width, 0.1f, 1e-4f);
    EXPECT_LT(strip.profile, 0.0f); /* One segment: nothing to fit. */
  }
  BM_mesh_free(bm);
  BM_mesh_free(sharp);
}

TEST_F(BMeshBevelEditTest, BoxRoundFilletMeasuredAndRemoved)
{
  for (const float profile : {0.5f, 0.3f, 0.8f}) {
    BMesh *bm = make_box();
    bevel_tagged_or_all(bm, 0.15f, 4, profile);
    const be::Detection found = be::detect(bm, {});
    EXPECT_EQ(found.strips.size(), 12) << "profile " << profile;
    for (const be::Strip &strip : found.strips) {
      EXPECT_EQ(strip.segments, 4);
    }
    const be::UnbevelResult done = be::unbevel(bm, found, {});
    EXPECT_EQ(done.groups_refused, 0);
    for (const be::Strip &strip : done.measured) {
      EXPECT_NEAR(strip.width, 0.15f, 1e-3f);
      EXPECT_NEAR(strip.profile, profile, 0.02f);
    }
    BMesh *sharp = make_box();
    expect_same_counts(bm, sharp);
    expect_same_positions(bm, sharp, 1e-4f);
    BM_mesh_free(bm);
    BM_mesh_free(sharp);
  }
}

TEST_F(BMeshBevelEditTest, ConcaveEdgeOfLPrism)
{
  BMesh *bm = make_l_prism();
  bevel_tagged_or_all(bm, 0.1f, 3, 0.5f);
  const be::Detection found = be::detect(bm, {});
  int concave = 0;
  for (const be::Strip &strip : found.strips) {
    concave += strip.turn < 0.0f ? 1 : 0;
  }
  EXPECT_EQ(found.strips.size(), 18);
  EXPECT_EQ(concave, 1); /* The inner vertical edge; the 12 rim edges and 5 others are convex. */
  const be::UnbevelResult done = be::unbevel(bm, found, {});
  EXPECT_EQ(done.groups_refused, 0);
  BMesh *sharp = make_l_prism();
  expect_same_counts(bm, sharp);
  expect_same_positions(bm, sharp, 1e-4f);
  BM_mesh_free(bm);
  BM_mesh_free(sharp);
}

/* Few segments: where the concave edge meets the rims' convex bevels, Blender fills the corner with
 * one face about twice the bevels' width, enclosed by their ends; it is a corner, not a support
 * (found on the held-out oneshot-bevel-remove bracket, whose inner corners came back 2 mm off). */
TEST_F(BMeshBevelEditTest, ConcaveCornersWithFewSegments)
{
  for (const int segments : {1, 2}) {
    for (const float offset : {0.1f, 0.02f}) {
      BMesh *bm = make_l_prism();
      bevel_tagged_or_all(bm, offset, segments, 0.5f);
      const be::Detection found = be::detect(bm, {});
      EXPECT_EQ(found.strips.size(), 18) << segments << " segments, offset " << offset;
      const be::UnbevelResult done = be::unbevel(bm, found, {});
      EXPECT_EQ(done.groups_refused, 0);
      EXPECT_LT(done.max_plane_error, 1e-4f) << segments << " segments, offset " << offset;
      BMesh *sharp = make_l_prism();
      expect_same_counts(bm, sharp);
      expect_same_positions(bm, sharp, 1e-4f);
      BM_mesh_free(bm);
      BM_mesh_free(sharp);
    }
  }
}

TEST_F(BMeshBevelEditTest, CylinderCapFilletsRemoved)
{
  /* Only the cap rims: a fillet between a curved side and a flat cap. */
  BMesh *bm = make_cylinder(24);
  BMIter iter;
  BMEdge *e;
  BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
    const bool rim = std::fabs(e->v1->co[2] - e->v2->co[2]) < 1e-6f;
    BM_elem_flag_set(e, BM_ELEM_SELECT, rim);
  }
  bevel_tagged_or_all(bm, 0.1f, 3, 0.5f, false);
  const be::Detection found = be::detect(bm, {});
  EXPECT_EQ(found.strips.size(), 2);
  EXPECT_TRUE(found.corner_faces.is_empty());
  const be::UnbevelResult done = be::unbevel(bm, found, {});
  EXPECT_EQ(done.groups_refused, 0);
  BMesh *sharp = make_cylinder(24);
  expect_same_counts(bm, sharp);
  expect_same_positions(bm, sharp, 1e-4f);
  BM_mesh_free(bm);
  BM_mesh_free(sharp);
}

TEST_F(BMeshBevelEditTest, SingleEdgeBevelEndsOnSideFaces)
{
  BMesh *bm = make_box();
  BMIter iter;
  BMEdge *e;
  bool picked = false;
  BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
    BM_elem_flag_set(e, BM_ELEM_SELECT, !picked);
    picked = true;
  }
  bevel_tagged_or_all(bm, 0.2f, 5, 0.5f, false);
  const be::Detection found = be::detect(bm, {});
  ASSERT_EQ(found.strips.size(), 1);
  EXPECT_EQ(found.strips[0].segments, 5);
  const be::UnbevelResult done = be::unbevel(bm, found, {});
  BMesh *sharp = make_box();
  expect_same_counts(bm, sharp);
  expect_same_positions(bm, sharp, 1e-4f);
  EXPECT_EQ(done.restored_edges, 1);
  BM_mesh_free(bm);
  BM_mesh_free(sharp);
}

TEST_F(BMeshBevelEditTest, RebevelMatchesBevelFromSharp)
{
  BMesh *bm = make_box();
  bevel_tagged_or_all(bm, 0.1f, 2, 0.5f);
  be::RebevelParams params;
  params.width = 0.25f;
  params.segments = 3;
  params.profile = 0.7f;
  const be::RebevelResult done = be::rebevel(bm, be::detect(bm, {}), params);
  EXPECT_EQ(done.bevel_calls, 1);
  EXPECT_GT(done.new_faces.size(), 0);
  BMesh *direct = make_box();
  bevel_tagged_or_all(direct, 0.25f, 3, 0.7f);
  expect_same_counts(bm, direct);
  expect_same_positions(bm, direct, 1e-4f);
  BM_mesh_free(bm);
  BM_mesh_free(direct);
}

TEST_F(BMeshBevelEditTest, RebevelKeepsWhatIsNotChanged)
{
  BMesh *bm = make_box();
  bevel_tagged_or_all(bm, 0.12f, 3, 0.6f);
  be::RebevelParams params;
  params.segments = 6; /* Width and profile kept. */
  be::rebevel(bm, be::detect(bm, {}), params);
  BMesh *direct = make_box();
  bevel_tagged_or_all(direct, 0.12f, 6, 0.6f);
  expect_same_counts(bm, direct);
  expect_same_positions(bm, direct, 2e-3f);
  BM_mesh_free(bm);
  BM_mesh_free(direct);
}

TEST_F(BMeshBevelEditTest, SelectionPicksOneGroup)
{
  BMesh *bm = make_l_prism();
  /* Bevel two separate edges: both outer vertical edges at x = 3. */
  BMIter iter;
  BMEdge *e;
  BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
    const bool vertical_at_3 = e->v1->co[0] == 3.0f && e->v2->co[0] == 3.0f &&
                               e->v1->co[2] != e->v2->co[2];
    BM_elem_flag_set(e, BM_ELEM_SELECT, vertical_at_3);
  }
  bevel_tagged_or_all(bm, 0.1f, 2, 0.5f, false);
  EXPECT_EQ(be::detect(bm, {}).strips.size(), 2);
  BM_mesh_elem_hflag_disable_all(bm, BM_VERT | BM_EDGE | BM_FACE, BM_ELEM_SELECT, false);
  /* Select one face of the strip on the y = 0 side. */
  BMFace *f;
  BM_ITER_MESH (f, &iter, bm, BM_FACES_OF_MESH) {
    float c[3];
    BM_face_calc_center_median(f, c);
    if (c[0] > 2.9f && c[1] < 0.1f && f->len == 4) { /* Inside the y = 0 strip only. */
      BM_face_select_set(bm, f, true);
      break;
    }
  }
  EXPECT_EQ(bm->totfacesel, 1);
  EXPECT_EQ(bm->totedgesel, 4);
  be::DetectParams params;
  params.only_selected = true;
  EXPECT_EQ(be::detect(bm, params).strips.size(), 1);
  BM_mesh_free(bm);
}

TEST_F(BMeshBevelEditTest, StraightChamferInSegmentsIsOneBevel)
{
  /* Profile 0.25 is a straight line: its segments lie in one plane, joined by flat edges. On the
   * cylinder, only the cap rims (its side edges beveled too would leave sides as narrow as the
   * chamfers, which no shape can tell apart). */
  for (const bool cylinder : {false, true}) {
    BMesh *bm = cylinder ? make_cylinder(16) : make_box();
    if (cylinder) {
      BMIter iter;
      BMEdge *e;
      BM_ITER_MESH (e, &iter, bm, BM_EDGES_OF_MESH) {
        BM_elem_flag_set(e, BM_ELEM_SELECT, std::fabs(e->v1->co[2] - e->v2->co[2]) < 1e-6f);
      }
    }
    bevel_tagged_or_all(bm, 0.1f, 3, 0.25f, !cylinder);
    const be::Detection found = be::detect(bm, {});
    EXPECT_EQ(found.strips.size(), cylinder ? 2 : 12) << "cylinder " << cylinder;
    for (const be::Strip &strip : found.strips) {
      EXPECT_EQ(strip.segments, 3);
    }
    const be::UnbevelResult done = be::unbevel(bm, found, {});
    EXPECT_EQ(done.groups_refused, 0);
    for (const be::Strip &strip : done.measured) {
      EXPECT_NEAR(strip.width, 0.1f, 1e-3f);
      EXPECT_NEAR(strip.profile, 0.25f, 0.02f);
    }
    BMesh *sharp = cylinder ? make_cylinder(16) : make_box();
    expect_same_counts(bm, sharp);
    expect_same_positions(bm, sharp, 1e-4f);
    BM_mesh_free(bm);
    BM_mesh_free(sharp);
  }
}

TEST_F(BMeshBevelEditTest, SubdividedFacesAreNoBevels)
{
  /* Rings cross flat edges: a box whose sides are cut into a grid of coplanar quads still has no
   * bevel (a side, one facet, is as wide as the sides holding it). */
  BMesh *bm = make_box();
  BMO_op_callf(bm, BMO_FLAG_DEFAULTS, "subdivide_edges edges=%ae cuts=%i use_grid_fill=%b", 3, true);
  BM_mesh_normals_update(bm);
  const be::Detection found = be::detect(bm, {});
  EXPECT_EQ(found.strips.size(), 0);
  EXPECT_EQ(found.corner_faces.size(), 0);
  BM_mesh_free(bm);
}

TEST_F(BMeshBevelEditTest, NothingFoundWithoutBevels)
{
  for (BMesh *bm : {make_box(), make_cylinder(32), make_sphere(), make_l_prism()}) {
    const be::Detection found = be::detect(bm, {});
    EXPECT_EQ(found.strips.size(), 0) << "faces " << bm->totface;
    EXPECT_EQ(found.corner_faces.size(), 0);
    BM_mesh_free(bm);
  }
}

TEST_F(BMeshBevelEditTest, MaxWidthFilters)
{
  BMesh *bm = make_box();
  bevel_tagged_or_all(bm, 0.1f, 3, 0.5f);
  be::DetectParams params;
  params.max_width = 0.05f; /* Narrower than any strip (about 0.157 across). */
  EXPECT_EQ(be::detect(bm, params).strips.size(), 0);
  params.max_width = 0.5f;
  EXPECT_EQ(be::detect(bm, params).strips.size(), 12);
  BM_mesh_free(bm);
}

TEST_F(BMeshBevelEditTest, ProfileFromPoint)
{
  /* The middle of a circle quadrant: a = b = 1/sqrt(2) -> r = 2 -> profile 0.5. */
  EXPECT_NEAR(be::profile_from_point(0.70710678f, 0.70710678f), 0.5f, 1e-4f);
  /* A straight chamfer's middle: a = b = 0.5 -> r = 1 -> 0.25. */
  EXPECT_NEAR(be::profile_from_point(0.5f, 0.5f), 0.25f, 1e-4f);
  EXPECT_LT(be::profile_from_point(-0.1f, 0.5f), 0.0f);
}

static BMesh *make_prism(const int sides, const float height)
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
               sides,
               1.0f,
               1.0f,
               height);
  BM_mesh_normals_update(bm);
  return bm;
}

TEST_F(BMeshBevelEditTest, ReproductionGateKeepsReproducedBevelsAndRefusesTheRest)
{
  /* Right-angled corners: rebuilding each bevel as it is gives it back, at any profile. */
  for (const float profile : {0.5f, 0.7f, 0.3f}) {
    BMesh *box = make_box();
    bevel_tagged_or_all(box, 0.15f, 3, profile);
    const be::ReproductionGate gate = be::reproduction_gate(box, {}, {});
    EXPECT_TRUE(gate.unreproduced.is_empty()) << profile;
    EXPECT_TRUE(gate.unverified.is_empty()) << profile;
    BM_mesh_free(box);
  }
  /* As Now's own-profile check refuses its groups under the shared-settings reason, and a set
   * Shape (which does not keep the reading) is not affected by it. */
  BMesh *marked = make_box();
  bevel_tagged_or_all(marked, 0.15f, 3, 0.5f);
  const Vector<int> all = [&]() {
    Vector<int> indices;
    for (int i = 0; i < marked->totvert; i++) {
      indices.append(i);
    }
    return indices;
  }();
  be::RebevelParams as_now;
  as_now.unverified_vertices = all;
  const int faces = marked->totface;
  be::RebevelResult result = be::rebevel(marked, be::detect(marked, {}), as_now);
  EXPECT_GT(result.unbevel.refused_by[int(be::Refusal::RebuildSettings)], 0);
  EXPECT_EQ(marked->totface, faces);
  be::RebevelParams shape;
  shape.profile = 0.25f;
  shape.unverified_vertices = all;
  result = be::rebevel(marked, be::detect(marked, {}), shape);
  EXPECT_EQ(result.unbevel.groups_refused, 0);
  EXPECT_GT(result.faces_made, 0);
  BM_mesh_free(marked);

  /* A triangular prism's 60-degree corners beveled square-ish: rebuilt as it is, its bevel faces
   * do not come back (a corner reading of that profile is biased too), so it refuses outright. */
  BMesh *prism = make_prism(3, 2.0f);
  bevel_tagged_or_all(prism, 0.15f, 3, 0.75f);
  const be::ReproductionGate biased = be::reproduction_gate(prism, {}, {});
  EXPECT_FALSE(biased.unreproduced.is_empty());
  BM_mesh_free(prism);

  /* A hexagonal prism's 120-degree corners beveled round: its corner reading is biased, so As Now
   * (which would keep that reading) refuses, but a profile 0.1 from the true one in diagonal
   * intercept brings every vertex back, so the edges and widths are right and a set Shape rebuilds. */
  BMesh *hexagon = make_prism(6, 1.5f);
  bevel_tagged_or_all(hexagon, 0.08f, 3, 0.5f);
  const be::ReproductionGate own = be::reproduction_gate(hexagon, {}, {});
  EXPECT_FALSE(own.unverified.is_empty() && own.unjudged.is_empty());
  be::RebevelParams round;
  round.profile = 0.5f;
  EXPECT_TRUE(be::reproduction_gate(hexagon, {}, round).unreproduced.is_empty());
  BM_mesh_free(hexagon);

  /* A near-square bevel's outer facets turn by about the flat threshold: its reading is ambiguous,
   * whatever float noise decided this time. A round one's is not. */
  BMesh *square_ish = make_prism(6, 1.3f);
  bevel_tagged_or_all(square_ish, 0.06f, 3, 0.9f);
  EXPECT_FALSE(be::ambiguous_reading(square_ish, {}).is_empty());
  BM_mesh_free(square_ish);
  BMesh *rounded = make_box();
  bevel_tagged_or_all(rounded, 0.15f, 3, 0.5f);
  EXPECT_TRUE(be::ambiguous_reading(rounded, {}).is_empty());
  BM_mesh_free(rounded);

  /* An octagonal prism, taller than wide: its rebuild as it is does not give the bevel faces back
   * (strips found 22 of 24), so every Rebuild of that group refuses, a set Shape included. */
  BMesh *octagon = make_prism(8, 1.6f);
  bevel_tagged_or_all(octagon, 0.05f, 3, 0.35f);
  /* As Now first (it may skip the retries and cache), then a set Shape must still refuse. */
  be::reproduction_gate(octagon, {}, {});
  be::RebevelParams set;
  set.profile = 0.5f;
  const be::ReproductionGate missed = be::reproduction_gate(octagon, {}, set);
  EXPECT_FALSE(missed.unreproduced.is_empty());
  set.unreproduced_vertices = missed.unreproduced;
  const int octagon_faces = octagon->totface;
  result = be::rebevel(octagon, be::detect(octagon, {}), set);
  EXPECT_GT(result.unbevel.refused_by[int(be::Refusal::NotReproduced)], 0);
  EXPECT_EQ(octagon->totface, octagon_faces);
  BM_mesh_free(octagon);
}

}  // namespace blender
