/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <memory>
#include <tuple>

#include "BLI_math_matrix.hh"
#include "BLI_math_vector_types.hh"

#include "BKE_attribute.hh"
#include "BKE_gtest_base.hh"
#include "BKE_lib_id.hh"
#include "BKE_mesh.hh"

#include "DNA_mesh_types.h"

#include "GEO_mesh_boolean.hh"
#include "GEO_mesh_primitive_cuboid.hh"

#include "testing/testing.h"

namespace blender::geometry::tests {

class MeshBooleanTest : public bke::BlenderGTestBase {};

/* A cuboid whose points carry `marker` = `base` + their own index. */
static Mesh *marked_cuboid(const int base)
{
  Mesh *mesh = create_cuboid_mesh(float3(2.0f), 2, 2, 2);
  bke::MutableAttributeAccessor attributes = mesh->attributes_for_write();
  bke::SpanAttributeWriter<int> marker = attributes.lookup_or_add_for_write_only_span<int>(
      "marker", bke::AttrDomain::Point);
  for (const int i : marker.span.index_range()) {
    marker.span[i] = base + i;
  }
  marker.finish();
  return mesh;
}

struct MeshDeleter {
  void operator()(Mesh *mesh) const
  {
    BKE_id_free(nullptr, mesh);
  }
};
using MeshPtr = std::unique_ptr<Mesh, MeshDeleter>;

/* Every output point that sits exactly on an input point keeps that input point's own attribute
 * values, whichever operand it came from (the exact solver's original vertex indices refer to the
 * operands joined in order). */
static void expect_corners_keep_their_markers(const bool transform_second)
{
  const MeshPtr first_owner(marked_cuboid(100));
  const MeshPtr second_owner(marked_cuboid(200));
  Mesh *first = first_owner.get();
  Mesh *second = second_owner.get();
  const float3 shift(1.0f, 1.0f, 1.0f);
  if (!transform_second) {
    MutableSpan<float3> positions = second->vert_positions_for_write();
    for (float3 &position : positions) {
      position += shift;
    }
    second->tag_positions_changed();
  }
  const Array<const Mesh *> meshes = {first, second};
  Array<float4x4> transforms = {float4x4::identity(),
                                transform_second ? math::from_location<float4x4>(shift) :
                                                   float4x4::identity()};
  boolean::BooleanOpParameters params;
  params.boolean_mode = boolean::Operation::Union;
  boolean::BooleanError error;
  const MeshPtr result_owner(boolean::mesh_boolean(
      meshes, transforms, {}, params, boolean::Solver::MeshArr, nullptr, &error));
  if (error.type == boolean::BooleanErrorType::SolverNotAvailable) {
    GTEST_SKIP() << "The exact solver is not built (WITH_GMP off).";
  }
  const Mesh *result = result_owner.get();
  ASSERT_NE(result, nullptr);

  const bke::AttributeAccessor attributes = result->attributes();
  const VArray<int> marker_lookup = *attributes.lookup<int>("marker", bke::AttrDomain::Point);
  ASSERT_TRUE(bool(marker_lookup)) << "the result lost the operands' point attribute";
  const VArraySpan<int> marker = marker_lookup;
  const Span<float3> positions = result->vert_positions();
  int checked_second = 0;
  for (const int out : positions.index_range()) {
    for (const auto [mesh, base, offset] :
         {std::tuple(first, 100, float3(0.0f)), std::tuple(second, 200, shift)})
    {
      const Span<float3> input = mesh->vert_positions();
      for (const int in : input.index_range()) {
        const float3 expected = (transform_second || mesh == first) ? input[in] + offset :
                                                                      input[in];
        if (positions[out] == expected) {
          EXPECT_EQ(marker[out], base + in) << "output point " << out;
          checked_second += mesh == second;
        }
      }
    }
  }
  /* Seven of the second cuboid's eight corners lie outside the first one and survive. */
  EXPECT_EQ(checked_second, 7);
}

TEST_F(MeshBooleanTest, ExactUnionKeepsEachOperandsPointAttributes)
{
  expect_corners_keep_their_markers(false);
}

TEST_F(MeshBooleanTest, ExactUnionKeepsTransformedOperandsPointAttributes)
{
  expect_corners_keep_their_markers(true);
}

}  // namespace blender::geometry::tests
