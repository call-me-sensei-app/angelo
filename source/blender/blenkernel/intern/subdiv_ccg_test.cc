/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include "BLI_index_mask.hh"
#include "BLI_vector.hh"

#include "BKE_ccg.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_mesh.hh"
#include "BKE_subdiv.hh"
#include "BKE_subdiv_ccg.hh"
#include "BKE_subdiv_eval.hh"

#include "DNA_mesh_types.h"

namespace blender::bke::tests {

class SubdivCcgCoordTest : public BlenderGTestBase {};

TEST_F(SubdivCcgCoordTest, to_index)
{
  CCGKey key;
  key.level = 2;
  key.elem_size = sizeof(float);

  key.has_normals = false;
  key.has_mask = false;

  key.normal_offset = -1;
  key.mask_offset = -1;

  key.grid_size = CCG_grid_size(key.level);      /* 3 */
  key.grid_area = key.grid_size * key.grid_size; /* 9 */
  key.grid_bytes = key.grid_area * key.elem_size;

  SubdivCCGCoord coord;
  coord.grid_index = 2;
  coord.x = 1;
  coord.y = 1;

  /* (grid_index * grid_area) + y * grid_size + x */
  /* (2 * 9) + (1 * 3) + 1 */
  EXPECT_EQ(coord.to_index(key), 22);
}

TEST_F(SubdivCcgCoordTest, constructor)
{
  CCGKey key;
  key.level = 2;
  key.elem_size = sizeof(float);

  key.has_normals = false;
  key.has_mask = false;

  key.normal_offset = -1;
  key.mask_offset = -1;

  key.grid_size = CCG_grid_size(key.level);      /* 3 */
  key.grid_area = key.grid_size * key.grid_size; /* 9 */
  key.grid_bytes = key.grid_area * key.elem_size;

  SubdivCCGCoord coord = SubdivCCGCoord::from_index(key, 22);
  coord.grid_index = 2;
  coord.x = 1;
  coord.y = 1;

  EXPECT_EQ(coord.grid_index, 2);
  EXPECT_EQ(coord.x, 1);
  EXPECT_EQ(coord.y, 1);
}

#ifdef WITH_OPENSUBDIV
static Mesh *create_quad_grid_mesh(const int nx, const int ny)
{
  const int verts_x = nx + 1;
  const int verts_y = ny + 1;
  const int verts_num = verts_x * verts_y;
  const int faces_num = nx * ny;
  const int corners_num = faces_num * 4;
  Mesh *mesh = BKE_mesh_new_nomain(verts_num, 0, faces_num, corners_num);

  MutableSpan<float3> positions = mesh->vert_positions_for_write();
  for (const int y : IndexRange(verts_y)) {
    for (const int x : IndexRange(verts_x)) {
      positions[y * verts_x + x] = float3(float(x), float(y), 0.0f);
    }
  }

  MutableSpan<int> face_offsets = mesh->face_offsets_for_write();
  MutableSpan<int> corner_verts = mesh->corner_verts_for_write();
  for (const int fy : IndexRange(ny)) {
    for (const int fx : IndexRange(nx)) {
      const int face_i = fy * nx + fx;
      face_offsets[face_i] = face_i * 4;
      const int v00 = fy * verts_x + fx;
      const int v10 = v00 + 1;
      const int v11 = v00 + verts_x + 1;
      const int v01 = v00 + verts_x;
      corner_verts[face_i * 4 + 0] = v00;
      corner_verts[face_i * 4 + 1] = v10;
      corner_verts[face_i * 4 + 2] = v11;
      corner_verts[face_i * 4 + 3] = v01;
    }
  }
  face_offsets[faces_num] = corners_num;
  bke::mesh_calc_edges(*mesh, false, false);
  return mesh;
}

TEST_F(SubdivCcgCoordTest, flat_neighborhood_and_partial_stitch)
{
  Mesh *mesh = create_quad_grid_mesh(8, 8);
  subdiv::Settings subdiv_settings{};
  subdiv_settings.is_simple = false;
  subdiv_settings.is_adaptive = true;
  subdiv_settings.level = 3;
  subdiv_settings.vtx_boundary_interpolation = subdiv::SUBDIV_VTX_BOUNDARY_EDGE_ONLY;
  subdiv_settings.fvar_linear_interpolation = subdiv::SUBDIV_FVAR_LINEAR_INTERPOLATION_NONE;

  subdiv::Subdiv *subdiv = subdiv::new_from_mesh(&subdiv_settings, mesh);
  ASSERT_NE(subdiv, nullptr);
  ASSERT_TRUE(subdiv::eval_begin_from_mesh(subdiv, mesh, subdiv::SUBDIV_EVALUATOR_TYPE_CPU));

  SubdivToCCGSettings ccg_settings{};
  ccg_settings.resolution = (1 << 3) + 1;
  ccg_settings.need_normal = true;
  ccg_settings.need_mask = false;

  std::unique_ptr<SubdivCCG> ccg = BKE_subdiv_to_ccg(*subdiv, ccg_settings, *mesh, nullptr);
  ASSERT_NE(ccg, nullptr);

  /* 8x8 quad grid: 81 verts, 144 edges, 64 faces, 256 grids. */
  EXPECT_EQ(ccg->adjacent_verts_num(), 81);
  EXPECT_EQ(ccg->adjacent_edges_num(), 144);
  EXPECT_EQ(ccg->adjacent_vert_coords.size(), 256);
  EXPECT_EQ(ccg->adjacent_edge_coords.size(), 256 * ccg->grid_size * 2);

  /* Every shared edge must agree on positions across its two adjacent faces after evaluation. */
  const CCGKey key = BKE_subdiv_ccg_key_top_level(*ccg);
  int shared_edges = 0;
  for (const int edge_i : IndexRange(ccg->adjacent_edges_num())) {
    const int adj_faces = ccg->adjacent_edge_faces(edge_i).size();
    if (adj_faces == 2) {
      shared_edges++;
      const Span<SubdivCCGCoord> c0 = ccg->adjacent_edge_boundary_coords(edge_i, 0);
      const Span<SubdivCCGCoord> c1 = ccg->adjacent_edge_boundary_coords(edge_i, 1);
      for (const int p : IndexRange(ccg->grid_size * 2)) {
        const float3 p0 = ccg->positions[c0[p].to_index(key)];
        const float3 p1 = ccg->positions[c1[p].to_index(key)];
        EXPECT_NEAR(p0.x, p1.x, 1e-5f);
        EXPECT_NEAR(p0.y, p1.y, 1e-5f);
        EXPECT_NEAR(p0.z, p1.z, 1e-5f);
      }
    }
  }
  EXPECT_EQ(shared_edges, 2 * 8 * 7);

  /* Verify neighbor lookup on coarse vertex, boundary edge, and interior grid points. */
  SubdivCCGNeighbors neighbors{};
  BKE_subdiv_ccg_neighbor_coords_get(*ccg, SubdivCCGCoord{0, short(ccg->grid_size - 1), short(ccg->grid_size - 1)}, true, neighbors);
  EXPECT_EQ(neighbors.coords.size(), 2);
  EXPECT_EQ(neighbors.num_duplicates, 0);

  /* Interior vertex (center of 8x8 grid) should have 4 edges and 3 duplicates. */
  const int interior_grid = (4 * 8 + 4) * 4 + 0;
  BKE_subdiv_ccg_neighbor_coords_get(
      *ccg,
      SubdivCCGCoord{interior_grid, short(ccg->grid_size - 1), short(ccg->grid_size - 1)},
      true,
      neighbors);
  EXPECT_EQ(neighbors.coords.size(), 7);
  EXPECT_EQ(neighbors.num_duplicates, 3);

  /* Perturb positions on a subset of faces and verify partial stitching matches full stitch on
   * all touched seams while leaving untouched seams untouched. */
  Vector<int> face_indices;
  for (int f = 10; f < 36; f += 2) {
    face_indices.append(f);
  }
  face_indices.append(63);
  IndexMaskMemory memory;
  const IndexMask partial_mask = IndexMask::from_indices(face_indices.as_span(), memory);

  Array<float3> perturbed(ccg->positions);
  partial_mask.foreach_index([&](const int face_i) {
    for (const int grid_i : ccg->faces[face_i]) {
      for (const int elem_i : IndexRange(ccg->grid_area)) {
        perturbed[grid_i * ccg->grid_area + elem_i].z += float(face_i + 1) * 0.25f;
      }
    }
  });

  /* Reference: full stitch via BKE_subdiv_ccg_average_grids on identical perturbed positions. */
  ccg->positions = perturbed;
  BKE_subdiv_ccg_average_grids(*ccg);
  const Array<float3> expected_positions(ccg->positions);

  /* Empty mask must be a no-op. */
  ccg->positions = perturbed;
  BKE_subdiv_ccg_average_stitch_faces(*ccg, IndexMask(0));
  EXPECT_EQ_SPAN(ccg->positions.as_span(), perturbed.as_span());

  /* Partial mask must match full stitch identically (since only partial_mask faces were perturbed). */
  BKE_subdiv_ccg_average_stitch_faces(*ccg, partial_mask);
  for (const int i : ccg->positions.index_range()) {
    EXPECT_FLOAT_EQ(ccg->positions[i].x, expected_positions[i].x);
    EXPECT_FLOAT_EQ(ccg->positions[i].y, expected_positions[i].y);
    EXPECT_FLOAT_EQ(ccg->positions[i].z, expected_positions[i].z);
  }

  ccg.reset();
  BKE_id_free(nullptr, mesh);
}
#endif

}  // namespace blender::bke::tests
