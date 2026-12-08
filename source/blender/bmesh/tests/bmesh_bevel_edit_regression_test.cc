/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bmesh_bevel_edit_test_util.hh"

#include "BLI_math_constants.hh"
#include "BLI_math_rotation_c.hh"

namespace blender {

static Vector<be::ProfileSample> profile_samples(const float profile)
{
  const float diagonal = std::sqrt(profile);
  return {{diagonal, diagonal, 1, 0, 1, 0}, {diagonal, diagonal, 1, 0, 1, 0}};
}

TEST_F(BMeshBevelEditTest, CommonFitUsesEveryInteriorStripAndOneVotePerStrip)
{
  const auto round = profile_samples(0.5f);
  const auto distinct = profile_samples(0.6f);
  auto noisy = profile_samples(0.35f);
  noisy.extend(profile_samples(0.75f));
  EXPECT_LT(be::fit_shared_profile({round, distinct}), 0.0f);
  EXPECT_LT(be::fit_shared_profile({round, noisy, distinct}), 0.0f);

  const auto close = profile_samples(0.51f);
  const float expected = be::fit_shared_profile({round, close});
  ASSERT_GT(expected, 0.5f);
  ASSERT_LT(expected, 0.51f);
  Vector<be::ProfileSample> subdivided;
  for (int i = 0; i < 32; i++) {
    subdivided.extend(round);
  }
  EXPECT_NEAR(be::fit_shared_profile({close, subdivided}), expected, 1e-5f);
}

TEST_F(BMeshBevelEditTest, ProfileFitIncludesTheKernelSquareAndLowEnd)
{
  for (const float p : {0.005f, 0.02f, 0.25f, 0.35f, 0.5f, 0.75f, 0.9f}) {
    SCOPED_TRACE(p);
    const auto samples = profile_samples(p);
    EXPECT_NEAR(be::fit_shared_profile({samples}), p, 1e-4f);
  }
  const Vector<be::ProfileSample> square = {{1, 0.2f, 1, 0, 1, 0}, {0.7f, 1, 1, 0, 1, 0}};
  const Vector<be::ProfileSample> inward = {{0, 0.2f, 1, 0, 1, 0}, {0.7f, 0, 1, 0, 1, 0}};
  EXPECT_FLOAT_EQ(be::fit_shared_profile({square}), 1.0f);
  EXPECT_FLOAT_EQ(be::fit_shared_profile({inward}), 0.0f);
}

TEST_F(BMeshBevelEditTest, ProfileFitAdmitsAFeasibleCompromiseAcrossThreeCleanStrips)
{
  const Vector<be::ProfileSample> round = {{std::sqrt(0.50f), std::sqrt(0.50f), 1, 0, 1, 0}};
  const Vector<be::ProfileSample> wider = {{std::sqrt(0.52f), std::sqrt(0.52f), 1, 0, 1, 0}};
  EXPECT_NEAR(be::fit_shared_profile({round, round, wider}), 0.510f, 0.001f);
  /* The same admission question in a skew frame with shorter, unequal support vectors. */
  const Vector<be::ProfileSample> skew_a = {{std::sqrt(0.36f), std::sqrt(0.36f), 0.85f, 0.3f, 0.65f, 0}};
  const Vector<be::ProfileSample> skew_b = {{std::sqrt(0.38f), std::sqrt(0.38f), 0.85f, 0.3f, 0.65f, 0}};
  EXPECT_NEAR(be::fit_shared_profile({skew_a, skew_b, skew_b, skew_b}), 0.370f, 0.002f);
}

TEST_F(BMeshBevelEditTest, CornerReadingsMustAgreeWithTheGroup)
{
  Vector<be::Strip> strips(3);
  Vector<Vector<be::ProfileSample>> interior(strips.size());
  for (const int i : strips.index_range()) {
    strips[i].segments = 3;
    strips[i].width = 1.0f;
    strips[i].profile = 0.55f + 0.1f * i;
  }
  Set<int> refused;
  EXPECT_EQ(be::choose_rebuild_settings(strips, {0, 0, 0}, interior, {}, refused), 1);
  EXPECT_TRUE(refused.contains(0));
  interior[2] = profile_samples(0.35f);
  refused.clear();
  EXPECT_EQ(be::choose_rebuild_settings(strips, {0, 0, 0}, interior, {}, refused), 1);
  EXPECT_TRUE(refused.contains(0));
  be::RebevelParams chosen;
  chosen.profile = 0.6f;
  refused.clear();
  ASSERT_EQ(be::choose_rebuild_settings(strips, {0, 0, 0}, interior, chosen, refused), 0);
  EXPECT_FLOAT_EQ(strips[0].rebuild_profile, 0.6f);

  strips[0].profile = 0.343f;
  strips[1].profile = 0.363f;
  strips[2].profile = 0.35f;
  ASSERT_EQ(be::choose_rebuild_settings(strips, {0, 0, 0}, interior, {}, refused), 0);
  for (const be::Strip &strip : strips) {
    EXPECT_NEAR(strip.rebuild_profile, 0.35f, 1e-4f);
  }
  interior[2].clear();
  ASSERT_EQ(be::choose_rebuild_settings(strips, {0, 0, 0}, interior, {}, refused), 0);
  EXPECT_NEAR(strips[2].rebuild_profile, 0.35f, 1e-4f);
}

TEST_F(BMeshBevelEditTest, MixedProfileSearchConsidersCornerBoundsBeforeChoosing)
{
  const auto round = profile_samples(0.5f);
  const float raised = be::fit_shared_profile({round}, {0.737f});
  ASSERT_GE(raised, 0.0f);
  EXPECT_GT(raised, 0.5f);
  EXPECT_GE(std::sqrt(raised), 0.737f - 0.025f);

  /* Held out: a lower corner intercept and a skew frame constrain the other end. */
  const float diagonal = std::sqrt(0.35f);
  const Vector<be::ProfileSample> skew = {{diagonal, diagonal, 0.72f, 0.24f, 0.83f, 0}};
  const float corner = diagonal - 0.03f;
  const float lowered = be::fit_shared_profile({skew}, {corner});
  ASSERT_GE(lowered, 0.0f);
  EXPECT_LT(lowered, 0.35f);
  EXPECT_LE(std::sqrt(lowered), corner + 0.025f);
  EXPECT_LT(be::fit_shared_profile({round}, {0.85f}), 0.0f);
}

TEST_F(BMeshBevelEditTest, SupportPlanesAreOrderIndependentAndIncludeOffset)
{
  const float flat = be::DetectParams{}.flat_angle;
  const be::SupportPlane base = {{0, 0, 1}, 0.0f};
  const be::SupportPlane second = {{1, 0, 0}, 0.0f};
  EXPECT_EQ(be::count_support_planes({base, base, second, second}, 1.0f, flat), 2);
  EXPECT_EQ(be::count_support_planes({base, {{0, 0, 1}, 0.01f}, second}, 1.0f, flat), 3);
  const auto tilted = [](const float angle) -> be::SupportPlane {
    return {{std::sin(angle), 0, std::cos(angle)}, 0.0f};
  };
  const std::array planes = {base, tilted(0.75f * flat), tilted(1.5f * flat)};
  std::array order = {0, 1, 2};
  do {
    SCOPED_TRACE(order[0] * 100 + order[1] * 10 + order[2]);
    EXPECT_EQ(be::count_support_planes({planes[order[0]], planes[order[1]], planes[order[2]]}, 1.0f, flat), -1);
  } while (std::next_permutation(order.begin(), order.end()));
}

TEST_F(BMeshBevelEditTest, SupportGroupingRefusesTheSameAmbiguousArcAfterRotation)
{
  const float flat = be::DetectParams{}.flat_angle;
  const std::array angles = {-0.018f, -0.006f, 0.006f, 0.018f};
  const float axes[][3] = {{-1, 0, 0}, {0, 1, 0}, {0, 0, 1}, {1, 2, -3}};
  for (const auto &axis : axes) {
    for (const float turn : {0.0f, 0.51f, 1.64f, 3.5f}) {
      SCOPED_TRACE(::testing::Message() << axis[0] << ',' << axis[1] << ',' << axis[2]
                                        << " turned by " << turn);
      float rotation[3][3];
      axis_angle_to_mat3(rotation, axis, turn);
      std::array<be::SupportPlane, 4> planes;
      for (const int i : IndexRange(planes.size())) {
        const float radians = angles[i] * float(M_PI / 180.0);
        planes[i] = {{0, std::sin(radians), std::cos(radians)}, 0.0f};
        mul_m3_v3(rotation, planes[i].normal.data());
      }
      EXPECT_EQ(be::count_support_planes(planes, 1.0f, flat), -1);

      /* Distinct offsets remove the bridge and leave two unambiguous pairs. */
      planes[2].offset = planes[3].offset = 0.01f;
      EXPECT_EQ(be::count_support_planes(planes, 1.0f, flat), 2);
    }
  }
}

TEST_F(BMeshBevelEditTest, SupportAngleUsesTheSameRangeAfterRigidRotation)
{
  const auto solve = [](const float middle, const float end, const float turn) {
    BMesh *bm = new_bmesh();
    const float origin[3] = {}, vertical[3] = {0, 0, 1};
    BMVert *corner = BM_vert_create(bm, origin, nullptr, BM_CREATE_NOP);
    be::Cluster cluster;
    cluster.verts.append(corner);
    for (const float degrees : {0.0f, middle, end}) {
      const float angle = turn + degrees * float(M_PI / 180.0);
      const float tangent[] = {-std::sin(angle), std::cos(angle), 0.0f};
      BMVert *face[] = {corner,
                       BM_vert_create(bm, tangent, nullptr, BM_CREATE_NOP),
                       BM_vert_create(bm, vertical, nullptr, BM_CREATE_NOP)};
      BM_face_create_verts(bm, face, 3, nullptr, BM_CREATE_NOP, true);
    }
    BM_mesh_normals_update(bm);
    const be::Refusal result = be::solve_cluster(cluster, {}, be::DetectParams{}.flat_angle);
    BM_mesh_free(bm);
    return result;
  };
  for (const float turn : {0.0f, 1.7f, 3.6f, 4.9f}) {
    SCOPED_TRACE(turn);
    EXPECT_EQ(solve(0.015f, 1.005f, turn), be::Refusal::None);
    EXPECT_EQ(solve(0.009f, 1.003f, turn), be::Refusal::None);
    EXPECT_EQ(solve(0.011f, 0.994f, turn), be::Refusal::Parallel);
  }
}

TEST_F(BMeshBevelEditTest, SupportSolveIsIndependentOfCoplanarTessellation)
{
  const auto solve = [](const int subdivisions, const bool mirrored) {
    BMesh *bm = new_bmesh();
    be::Cluster cluster;
    const float sign = mirrored ? -1.0f : 1.0f;
    const std::array<std::array<float, 3>, 3> origins = {
        {{0.0f, -0.12f, 0.0f}, {-0.10f * sign, 0.0f, 0.0f}, {0.03f * sign, 0.03f, 0.0f}}};
    const std::array<std::array<float, 2>, 3> normals = {{{1, 0}, {0, 1}, {sign, 1}}};
    for (int i = 0; i < 3; i++) {
      const auto &p = origins[i];
      const auto &n = normals[i];
      BMVert *corner = BM_vert_create(bm, p.data(), nullptr, BM_CREATE_NOP);
      cluster.verts.append(corner);
      const int faces = i == 0 ? subdivisions : 1;
      BMVert *last = nullptr;
      for (int j = 0; j <= faces; j++) {
        const float along = float(j) / faces;
        const float coords[] = {p[0] + n[1] * along,
                                p[1] - n[0] * along,
                                p[2] + 1.0f - along};
        BMVert *outer = BM_vert_create(bm, coords, nullptr, BM_CREATE_NOP);
        if (last != nullptr) {
          BMVert *verts[] = {corner, last, outer};
          BM_face_create_verts(bm, verts, 3, nullptr, BM_CREATE_NOP, true);
        }
        last = outer;
      }
    }
    BM_mesh_normals_update(bm);
    EXPECT_EQ(be::solve_cluster(cluster, {}, be::DetectParams{}.flat_angle), be::Refusal::None);
    EXPECT_EQ(cluster.support_planes, 3);
    const std::array<float, 3> result = {cluster.co[0], cluster.co[1], cluster.co[2]};
    BM_mesh_free(bm);
    return result;
  };
  for (const bool mirrored : {false, true}) {
    const auto coarse = solve(1, mirrored);
    const auto fan = solve(24, mirrored);
    for (int axis = 0; axis < 3; axis++) {
      EXPECT_NEAR(coarse[axis], fan[axis], 1e-6f);
    }
  }
}

static void add_artist_layers(BMesh *bm)
{
  BM_data_layer_add_named(bm, &bm->ldata, CD_PROP_INT32, "_angelo_bevel_pair");
  BM_data_layer_add_named(bm, &bm->edata, CD_PROP_FLOAT, "_angelo_rebevel_weight");
  BM_data_layer_add_named(bm, &bm->edata, CD_PROP_INT32, "_angelo_rebevel_pass");
  BM_data_layer_add_named(bm, &bm->pdata, CD_PROP_INT32, "_angelo_rebevel_made");
  BM_data_layer_add_named(bm, &bm->vdata, CD_PROP_INT32, "Artist ID");
}

static void expect_artist_layers(BMesh *bm, BMFace *untouched)
{
  const int pair = CustomData_get_offset_named(&bm->ldata, CD_PROP_INT32, "_angelo_bevel_pair");
  const int weight = CustomData_get_offset_named(&bm->edata, CD_PROP_FLOAT, "_angelo_rebevel_weight");
  const int pass = CustomData_get_offset_named(&bm->edata, CD_PROP_INT32, "_angelo_rebevel_pass");
  const int made = CustomData_get_offset_named(&bm->pdata, CD_PROP_INT32, "_angelo_rebevel_made");
  const int artist = CustomData_get_offset_named(&bm->vdata, CD_PROP_INT32, "Artist ID");
  ASSERT_GE(pair, 0);
  ASSERT_GE(weight, 0);
  ASSERT_GE(pass, 0);
  ASSERT_GE(made, 0);
  ASSERT_GE(artist, 0);
  EXPECT_EQ(CustomData_number_of_layers(&bm->ldata, CD_PROP_INT32), 1);
  EXPECT_EQ(CustomData_number_of_layers(&bm->edata, CD_PROP_FLOAT), 1);
  EXPECT_EQ(CustomData_number_of_layers(&bm->edata, CD_PROP_INT32), 1);
  EXPECT_EQ(CustomData_number_of_layers(&bm->pdata, CD_PROP_INT32), 1);
  EXPECT_EQ(CustomData_number_of_layers(&bm->vdata, CD_PROP_INT32), 1);
  ASSERT_NE(untouched, nullptr);
  EXPECT_EQ(BM_ELEM_CD_GET_INT(untouched, made), 41);
  BMLoop *l;
  BMIter iter;
  int corner;
  BM_ITER_ELEM_INDEX (l, &iter, untouched, BM_LOOPS_OF_FACE, corner) {
    /* This quad's artist values even look like valid diagonal/third-corner marks. */
    EXPECT_EQ(BM_ELEM_CD_GET_INT(l, pair), corner % 2 == 0 ? 1 : 4);
    EXPECT_FLOAT_EQ(BM_ELEM_CD_GET_FLOAT(l->e, weight), 0.25f);
    EXPECT_EQ(BM_ELEM_CD_GET_INT(l->e, pass), 1);
    EXPECT_EQ(BM_ELEM_CD_GET_INT(l->v, artist), 73);
  }
}

TEST_F(BMeshBevelEditTest, ArtistAttributesNamedLikeScratchLayersSurviveAllActions)
{
  enum Action { Remove, Rebuild, Soften, Measure, Select, RemoveWithoutPairing };
  for (const Action action : {Remove, Rebuild, Soften, Measure, Select, RemoveWithoutPairing}) {
    SCOPED_TRACE(int(action));
    BMesh *bm = make_box();
    bevel_tagged_or_all(bm, 0.1f, 3, 0.5f);
    if (action != RemoveWithoutPairing) {
      triangulate(bm);
    }
    add_artist_layers(bm);
    const int pair = CustomData_get_offset_named(&bm->ldata, CD_PROP_INT32, "_angelo_bevel_pair");
    const int weight = CustomData_get_offset_named(&bm->edata, CD_PROP_FLOAT, "_angelo_rebevel_weight");
    const int pass = CustomData_get_offset_named(&bm->edata, CD_PROP_INT32, "_angelo_rebevel_pass");
    const int made = CustomData_get_offset_named(&bm->pdata, CD_PROP_INT32, "_angelo_rebevel_made");
    const int artist = CustomData_get_offset_named(&bm->vdata, CD_PROP_INT32, "Artist ID");
    const float coords[4][3] = {{5, 0, 0}, {6, 0, 0}, {6, 1, 0}, {5, 1, 0}};
    BMVert *verts[4];
    for (int i = 0; i < 4; i++) {
      verts[i] = BM_vert_create(bm, coords[i], nullptr, BM_CREATE_NOP);
      BM_ELEM_CD_SET_INT(verts[i], artist, 73);
    }
    BMFace *untouched = BM_face_create_verts(bm, verts, 4, nullptr, BM_CREATE_NOP, true);
    BM_ELEM_CD_SET_INT(untouched, made, 41);
    BMIter iter;
    BMLoop *l;
    int i;
    BM_ITER_ELEM_INDEX (l, &iter, untouched, BM_LOOPS_OF_FACE, i) {
      BM_ELEM_CD_SET_INT(l, pair, i % 2 == 0 ? 1 : 4);
      BM_ELEM_CD_SET_FLOAT(l->e, weight, 0.25f);
      BM_ELEM_CD_SET_INT(l->e, pass, 1);
    }
    BM_mesh_normals_update(bm);
    be::DetectParams params;
    params.pair_triangles = action != RemoveWithoutPairing;
    switch (action) {
      case Remove:
      case RemoveWithoutPairing: {
        const be::Detection found = be::detect(bm, params);
        if (action == Remove) {
          EXPECT_GT(found.pairs_joined, 0);
        }
        EXPECT_GT(be::unbevel(bm, found, {}).strips, 0);
        break;
      }
      case Rebuild: {
        be::RebevelParams rebuild;
        rebuild.segments = 2;
        rebuild.profile = 0.5f;
        EXPECT_GT(be::rebevel(bm, be::detect(bm, params), rebuild).faces_made, 0);
        break;
      }
      case Soften: {
        be::SoftenParams soften;
        soften.width = 0.1f;
        EXPECT_EQ(be::soften(bm, params, soften).edges, 0);
        break;
      }
      case Measure: {
        BMesh *copy = BM_mesh_copy(bm);
        BM_mesh_elem_table_ensure(copy, BM_FACE);
        BMFace *copied_quad = BM_face_at_index(copy, BM_elem_index_get(untouched));
        EXPECT_GT(be::unbevel(copy, be::detect(copy, params), {}).strips, 0);
        expect_artist_layers(copy, copied_quad);
        BM_mesh_free(copy);
        break;
      }
      case Select: {
        const be::BevelFaces found = be::find_bevel_faces(bm, params);
        EXPECT_GT(found.strips, 0);
        for (BMFace *f : found.faces) {
          EXPECT_EQ(f->len, 3);
          BM_face_select_set(bm, f, true);
        }
        break;
      }
    }
    expect_artist_layers(bm, BM_face_exists(verts, 4));
    BM_mesh_free(bm);
  }
}

TEST_F(BMeshBevelEditTest, SoftenPreservesTriangulatedBevelTopologyWhenNothingIsSharp)
{
  BMesh *bm = make_box();
  bevel_tagged_or_all(bm, 0.1f, 3, 0.5f);
  triangulate(bm);
  add_artist_layers(bm);
  Vector<BMLoop *> before;
  BMIter faces, loops;
  BMFace *face;
  BMLoop *loop;
  BM_ITER_MESH (face, &faces, bm, BM_FACES_OF_MESH) {
    BM_ITER_ELEM (loop, &loops, face, BM_LOOPS_OF_FACE) {
      before.append(loop);
    }
  }
  const std::array<int, 3> counts = {bm->totvert, bm->totedge, bm->totface};
  be::DetectParams detect;
  detect.pair_triangles = true;
  be::SoftenParams soften;
  soften.width = 0.1f;
  EXPECT_EQ(be::soften(bm, detect, soften).edges, 0);
  EXPECT_EQ((std::array<int, 3>{bm->totvert, bm->totedge, bm->totface}), counts);
  Vector<BMLoop *> after;
  BM_ITER_MESH (face, &faces, bm, BM_FACES_OF_MESH) {
    BM_ITER_ELEM (loop, &loops, face, BM_LOOPS_OF_FACE) {
      after.append(loop);
    }
  }
  EXPECT_EQ(after, before);
  EXPECT_GE(CustomData_get_offset_named(&bm->ldata, CD_PROP_INT32, "_angelo_bevel_pair"), 0);
  EXPECT_EQ(CustomData_number_of_layers(&bm->ldata, CD_PROP_INT32), 1);
  BM_mesh_free(bm);
}

TEST_F(BMeshBevelEditTest, SelectedDiagonalScopesTheWeldOnTheOriginalTriangles)
{
  BMesh *bm = make_box();
  bevel_tagged_or_all(bm, 0.1f, 3, 0.5f);
  const be::Detection quads = be::detect(bm, {});
  ASSERT_FALSE(quads.strips.is_empty());
  BMLoop *loop = BM_FACE_FIRST_LOOP(quads.strips.first().faces.first());
  BMVert *quad_verts[4] = {loop->v, loop->next->v, loop->next->next->v, loop->prev->v};
  triangulate(bm);
  BMEdge *diagonal = BM_edge_exists(quad_verts[0], quad_verts[2]);
  if (diagonal == nullptr) {
    diagonal = BM_edge_exists(quad_verts[1], quad_verts[3]);
  }
  ASSERT_NE(diagonal, nullptr);
  BM_mesh_elem_hflag_disable_all(bm, BM_VERT | BM_EDGE | BM_FACE, BM_ELEM_SELECT, false);
  BM_edge_select_set(bm, diagonal, true);

  const float coords[3][3] = {{4, 0, 0}, {5, 0, 0}, {5, 1, 0}};
  BMVert *separate[3];
  for (int i = 0; i < 3; i++) {
    separate[i] = BM_vert_create(bm, coords[i], nullptr, BM_CREATE_NOP);
  }
  BMFace *unrelated = BM_face_create_verts(bm, separate, 3, nullptr, BM_CREATE_NOP, true);
  bm->act_face = unrelated;
  BMLoop *unrelated_loop = BM_FACE_FIRST_LOOP(unrelated);
  BM_mesh_normals_update(bm);

  be::DetectParams options;
  options.pair_triangles = true;
  options.only_selected = true;
  BMesh *paired = BM_mesh_copy(bm);
  BM_mesh_normals_update(paired);
  const be::Detection found = be::detect(paired, options);
  EXPECT_GT(found.strips.size(), 0);
  EXPECT_GT(be::unbevel(bm, found, {}, paired).restored_edges, 0);
  BM_mesh_free(paired);
  EXPECT_EQ(BM_face_exists(separate, 3), unrelated);
  EXPECT_EQ(bm->act_face, unrelated);
  if (bm->act_face == unrelated) {
    EXPECT_EQ(BM_FACE_FIRST_LOOP(unrelated), unrelated_loop);
  }
  BM_mesh_free(bm);
}

TEST_F(BMeshBevelEditTest, LongRingsWithWideSupportsAreSkippedWhole)
{
  /* One ring exceeds the stretch search budget, the other the ring walk limit. Each narrow facet
   * has its own coplanar flange that reaches well beyond the rail. */
  for (const int sides : {1024, 4113}) {
    SCOPED_TRACE(sides);
    BMesh *bm = new_bmesh();
    Vector<BMVert *> lower, upper;
    for (int i = 0; i < sides; i++) {
      const float a = 2.0f * float(M_PI) * float(i) / float(sides);
      const float bottom[3] = {std::cos(a), std::sin(a), 0.0f};
      const float top[3] = {bottom[0], bottom[1], 1.0f};
      lower.append(BM_vert_create(bm, bottom, nullptr, BM_CREATE_NOP));
      upper.append(BM_vert_create(bm, top, nullptr, BM_CREATE_NOP));
    }
    for (int i = 0; i < sides; i++) {
      const int j = (i + 1) % sides;
      BMVert *side[4] = {lower[i], lower[j], upper[j], upper[i]};
      BM_face_create_verts(bm, side, 4, nullptr, BM_CREATE_NOP, true);
      float tip[3];
      interp_v3_v3v3(tip, upper[i]->co, upper[j]->co, 4.0f);
      tip[2] += 1.0f;
      BMVert *flange[3] = {upper[i], upper[j], BM_vert_create(bm, tip, nullptr, BM_CREATE_NOP)};
      BM_face_create_verts(bm, flange, 3, nullptr, BM_CREATE_NOP, true);
    }
    BM_mesh_normals_update(bm);
    const be::Detection found = be::detect(bm, {});
    EXPECT_EQ(found.rings_skipped, 1);
    EXPECT_TRUE(found.strips.is_empty());
    BM_mesh_free(bm);
  }
}

TEST_F(BMeshBevelEditTest, HiddenLooseEdgeProtectsTheAttachedBevel)
{
  BMesh *bm = make_box();
  bevel_tagged_or_all(bm, 0.1f, 3, 0.5f);
  const be::Detection visible = be::detect(bm, {});
  ASSERT_FALSE(visible.strips.is_empty());
  BMVert *rail = visible.strips.first().rungs.first()[0]->v1;
  const float far[3] = {4.0f, 4.0f, 4.0f};
  BMVert *end = BM_vert_create(bm, far, nullptr, BM_CREATE_NOP);
  BMEdge *wire = BM_edge_create(bm, rail, end, nullptr, BM_CREATE_NOP);
  BM_elem_flag_enable(wire, BM_ELEM_HIDDEN);
  be::DetectParams params;
  params.skip_hidden = true;
  const be::Detection hidden = be::detect(bm, params);
  EXPECT_TRUE(hidden.strips.is_empty());
  EXPECT_EQ(hidden.groups_hidden, 1);
  EXPECT_TRUE(BM_edge_exists(rail, end) == wire);
  BM_mesh_free(bm);
}

}  // namespace blender
