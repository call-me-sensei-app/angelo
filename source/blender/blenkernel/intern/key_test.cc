/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <cstdint>
#include <cstring>

#include "BKE_curve.hh"
#include "BKE_gtest_base.hh"
#include "BKE_idtype.hh"
#include "BKE_key.hh"
#include "BKE_main.hh"
#include "BKE_mesh.h"
#include "BKE_mesh.hh"
#include "BKE_object.hh"

#include "BLI_listbase.hh"

#include "DNA_curve_types.h"
#include "DNA_key_types.h"
#include "DNA_object_types.h"

#include "testing/testing.h"

#include "MEM_guardedalloc.h"
namespace blender {

class ShapekeyTest : public bke::BlenderGTestBase {
 public:
  Main *bmain = nullptr;
  Object *ob = nullptr;
  Mesh *mesh = nullptr;

  void SetUp() override
  {
    bmain = BKE_main_new();
    ob = BKE_object_add_only_object(bmain, OB_MESH, "Object");
    mesh = BKE_mesh_add(bmain, "Test Mesh");
    ob->data = &mesh->id;

    mesh->verts_num = 4;
    bke::mesh_ensure_required_data_layers(*mesh);
    /* Shapekeys don't affect edges and faces so they can be ignored here. */
    Vector<blender::float3> verts = {
        {0, 0, 0},
        {1, 0, 0},
        {1, 1, 0},
        {0, 1, 0},
    };
    mesh->vert_positions_for_write().copy_from(verts);
  }

  void TearDown() override
  {
    BKE_main_free(bmain);
  }
};

namespace bke::tests {

/* Test that creating a shapekey from a mesh has the correct data. */
TEST_F(ShapekeyTest, mesh_key_creation)
{
  Key *key = BKE_key_add(bmain, &mesh->id);
  ASSERT_EQ(key->from, &mesh->id);
  /* Assignment to the mesh does not happen automatically by adding it. */
  mesh->key = key;
  EXPECT_EQ(BKE_key_from_object(ob), key);
  KeyBlock *base = BKE_keyblock_add(key, "base");
  /* This should be set automatically after adding the first key. */
  ASSERT_EQ(key->refkey, base);
  /* The elemsize stores how many bytes one element has (vertex in this case). */
  ASSERT_EQ(key->elemsize, sizeof(float[3]));
  /* Adding the keyblock does not actually allocate any data for it. */
  EXPECT_EQ(base->data, nullptr);
  BKE_keyblock_convert_from_mesh(mesh, key, base);
  ASSERT_NE(base->data, nullptr);
  EXPECT_EQ(base->totelem, 4);
  float3 *data = reinterpret_cast<float3 *>(base->data);
  Array<float3> expected = {
      {0, 0, 0},
      {1, 0, 0},
      {1, 1, 0},
      {0, 1, 0},
  };
  EXPECT_EQ_ARRAY(expected.data(), data, 4);
}

TEST_F(ShapekeyTest, mesh_key_evaluation_relative)
{
  Key *key = BKE_key_add(bmain, &mesh->id);
  mesh->key = key;
  key->type = KEY_RELATIVE;
  KeyBlock *base = BKE_keyblock_add(key, "base");
  BKE_keyblock_convert_from_mesh(mesh, key, base);

  KeyBlock *key1 = BKE_keyblock_add(key, "one");
  BKE_keyblock_convert_from_mesh(mesh, key, key1);
  float3 *key1_data = reinterpret_cast<float3 *>(key1->data);
  key1_data[0] = {1, 1, 1};

  key1->curval = 1.0;
  int totelem = 0;
  float3 *ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  ASSERT_NE(ob_eval, nullptr);
  ASSERT_EQ(totelem, mesh->verts_num);
  Array<float3> expected = {
      {1, 1, 1},
      {1, 0, 0},
      {1, 1, 0},
      {0, 1, 0},
  };
  EXPECT_EQ_ARRAY(expected.data(), ob_eval, 4);
  MEM_delete(ob_eval);

  KeyBlock *key2 = BKE_keyblock_add(key, "two");
  BKE_keyblock_convert_from_mesh(mesh, key, key2);
  float3 *key2_data = reinterpret_cast<float3 *>(key2->data);
  key2_data[0] = {2, 2, 2};
  key2_data[1] = {-1, -1, -1};

  key2->curval = 1.0;
  ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  expected = {
      {3, 3, 3},
      {-1, -1, -1},
      {1, 1, 0},
      {0, 1, 0},
  };
  EXPECT_EQ_ARRAY(expected.data(), ob_eval, 4);
  MEM_delete(ob_eval);

  /* Blend in halfway. */
  key2->curval = 0.5;
  ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  expected = {
      {2, 2, 2},
      {0, -0.5, -0.5},
      {1, 1, 0},
      {0, 1, 0},
  };
  EXPECT_EQ_ARRAY(expected.data(), ob_eval, 4);
  MEM_delete(ob_eval);

  /* Blend in double. */
  key2->curval = 2.0;
  ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  expected = {
      {5, 5, 5},
      {-3, -2, -2},
      {1, 1, 0},
      {0, 1, 0},
  };
  EXPECT_EQ_ARRAY(expected.data(), ob_eval, 4);
  MEM_delete(ob_eval);
}

TEST_F(ShapekeyTest, mesh_key_evaluation_absolute)
{
  Key *key = BKE_key_add(bmain, &mesh->id);
  mesh->key = key;
  key->type = KEY_NORMAL;
  KeyBlock *base = BKE_keyblock_add(key, "base");
  BKE_keyblock_convert_from_mesh(mesh, key, base);

  KeyBlock *key1 = BKE_keyblock_add(key, "one");
  key1->pos = 1.0;
  BKE_keyblock_convert_from_mesh(mesh, key, key1);
  float3 *key1_data = reinterpret_cast<float3 *>(key1->data);
  key1_data[1] = {1, 1, 1};

  KeyBlock *key2 = BKE_keyblock_add(key, "two");
  key2->pos = 2.0;
  BKE_keyblock_convert_from_mesh(mesh, key, key2);
  float3 *key2_data = reinterpret_cast<float3 *>(key2->data);
  key2_data[1] = {0, 0, 0};
  key2_data[2] = {5, 5, 5};

  /* At 0 this should be the base. */
  key->ctime = 0.0;
  int totelem = 0;
  float3 *ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  Array<float3> expected = {
      {0, 0, 0},
      {1, 0, 0},
      {1, 1, 0},
      {0, 1, 0},
  };
  EXPECT_EQ_ARRAY(expected.data(), ob_eval, 4);
  MEM_delete(ob_eval);

  /* At 1 this should be at key1. */
  key->ctime = 100.0;
  ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  expected = {
      {0, 0, 0},
      {1, 1, 1},
      {1, 1, 0},
      {0, 1, 0},
  };
  EXPECT_EQ_ARRAY(expected.data(), ob_eval, 4);
  MEM_delete(ob_eval);

  /* At 2 this should be at key2. */
  key->ctime = 200.0;
  ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  expected = {
      {0, 0, 0},
      {0, 0, 0},
      {5, 5, 5},
      {0, 1, 0},
  };
  EXPECT_EQ_ARRAY(expected.data(), ob_eval, 4);
  MEM_delete(ob_eval);

  /* This should be a linear blend between key1 and key2; */
  key->ctime = 150.0;
  ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  expected = {
      {0, 0, 0},
      {0.5, 0.5, 0.5},
      {3, 3, 2.5},
      {0, 1, 0},
  };
  EXPECT_EQ_ARRAY(expected.data(), ob_eval, 4);
  EXPECT_NEAR(3.0, 0.5 * key1_data[2][0] + 0.5 * key2_data[2][0], 0.001);
  MEM_delete(ob_eval);
}

/* For historical reasons, keyblocks can end up having an element count that does not match the
 * element count of the source data (unequal vertex count in the case of meshes). This is not
 * supported in relative evaluation, so that should ignore the shape key, regardless of its weight.
 */
TEST_F(ShapekeyTest, mesh_key_evaluation_relative_uneqal_element_count)
{
  Key *key = BKE_key_add(bmain, &mesh->id);
  mesh->key = key;
  key->type = KEY_RELATIVE;
  KeyBlock *base = BKE_keyblock_add(key, "base");
  BKE_keyblock_convert_from_mesh(mesh, key, base);

  KeyBlock *key1 = BKE_keyblock_add(key, "one");
  ASSERT_EQ(mesh->verts_num, 4);
  ASSERT_EQ(key->elemsize, sizeof(float[3]));
  /* The mesh has 4 vertices, but this shapekey will only have 3. */
  constexpr int SHAPEKEY_VERTEX_COUNT = 3;
  float3 *key1_data = reinterpret_cast<float3 *>(
      MEM_new_array_uninitialized(size_t(SHAPEKEY_VERTEX_COUNT), size_t(key->elemsize), __func__));
  key1->data = key1_data;
  key1->totelem = SHAPEKEY_VERTEX_COUNT;
  key1_data[1] = {5, 5, 5};

  key1->curval = 1.0;
  int totelem = 0;
  float3 *ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  /* Despite having the key at full influence, it should do nothing since the element count does
   * not match. */
  Array<float3> expected = {
      {0, 0, 0},
      {1, 0, 0},
      {1, 1, 0},
      {0, 1, 0},
  };
  EXPECT_EQ_ARRAY(expected.data(), ob_eval, 4);
  MEM_delete(ob_eval);
}

/* Same as mesh_key_evaluation_relative_uneqal_element_count but with absolute shapekeys. This is
 * somewhat supported but there is no known way to get Blender into such a state. */
TEST_F(ShapekeyTest, mesh_key_evaluation_absolute_uneqal_element_count)
{
  Key *key = BKE_key_add(bmain, &mesh->id);
  mesh->key = key;
  key->type = KEY_NORMAL;
  KeyBlock *base = BKE_keyblock_add(key, "base");
  BKE_keyblock_convert_from_mesh(mesh, key, base);
  float3 *base_data = reinterpret_cast<float3 *>(base->data);

  KeyBlock *key1 = BKE_keyblock_add(key, "one");
  ASSERT_EQ(mesh->verts_num, 4);
  ASSERT_EQ(key->elemsize, 12);
  /* The mesh has 4 vertices, but this shapekey will only have 2. */
  float3 *key1_data = reinterpret_cast<float3 *>(
      MEM_new_array_uninitialized(size_t(2), size_t(key->elemsize), __func__));
  key1->data = key1_data;
  key1->totelem = 2;
  key1_data[0] = {1, 0, 0};
  key1_data[1] = {2, 0, 0};

  key1->pos = 1.0;
  key->ctime = 100.0;

  int totelem = 0;
  float3 *ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  ASSERT_EQ(totelem, 4);
  /* Vertices are skipped in this case. */
  Array<float3> expected = {
      {1, 0, 0},
      {1, 0, 0},
      {2, 0, 0},
      {2, 0, 0},
  };
  EXPECT_NEAR_ARRAY_ND(expected.data(), ob_eval, 4, 3, 0.001);
  MEM_delete(ob_eval);

  /* Causing blending with the base key. */
  key->ctime = 95.0;

  totelem = 0;
  ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  ASSERT_EQ(totelem, 4);
  expected = {
      {0.95, 0, 0},
      {1, 0, 0},
      {1.95, 0.05, 0},
      {1.9, 0.05, 0},
  };
  EXPECT_NEAR_ARRAY_ND(expected.data(), ob_eval, 4, 3, 0.001);
  MEM_delete(ob_eval);

  MEM_delete(key1_data);

  key->ctime = 100.0;
  /* Testing with more vertices than the mesh. */
  key1_data = reinterpret_cast<float3 *>(
      MEM_new_array_uninitialized(size_t(8), size_t(key->elemsize), __func__));
  key1->data = key1_data;
  key1->totelem = 8;
  key1_data[0] = {1, 0, 0};
  key1_data[1] = {2, 0, 0};
  key1_data[2] = {3, 0, 0};
  key1_data[3] = {4, 0, 0};
  key1_data[4] = {5, 0, 0};
  key1_data[5] = {6, 0, 0};
  key1_data[6] = {7, 0, 0};
  key1_data[7] = {8, 0, 0};

  totelem = 0;
  ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  ASSERT_EQ(totelem, 4);
  /* The evaluation ignores any vertices that are extra. */
  expected = {
      {1, 0, 0},
      {3, 0, 0},
      {5, 0, 0},
      {7, 0, 0},
  };
  EXPECT_NEAR_ARRAY_ND(expected.data(), ob_eval, 4, 3, 0.001);
  MEM_delete(ob_eval);

  /* Causing blending with the base key. */
  key->ctime = 95.0;

  totelem = 0;
  ob_eval = reinterpret_cast<float3 *>(BKE_key_evaluate_object(ob, &totelem));
  ASSERT_EQ(totelem, 4);
  expected = {
      {0.95, 0, 0},
      {2.9, 0, 0},
      {4.8, 0.05, 0},
      {6.65, 0.05, 0},
  };
  EXPECT_NEAR_ARRAY_ND(expected.data(), ob_eval, 4, 3, 0.001);
  /* The values should be a linear interpolation between base and key1 at 95%. */
  EXPECT_NEAR(6.65, 0.95 * key1_data[6][0] + 0.05 * base_data[3][0], 0.001);
  MEM_delete(ob_eval);
}

TEST_F(ShapekeyTest, curve_bpoint_update_and_transform_zero_padding)
{
  Curve *cu = BKE_curve_add(bmain, "Test Poly Curve", OB_CURVES_LEGACY);
  Nurb *nu = MEM_new<Nurb>(__func__);
  nu->type = CU_POLY;
  nu->pntsu = 2;
  nu->pntsv = 1;
  nu->bp = MEM_new_array_zeroed<BPoint>(2, __func__);
  nu->bp[0].vec[0] = 1.0f;
  nu->bp[0].vec[1] = 2.0f;
  nu->bp[0].vec[2] = 3.0f;
  nu->bp[0].vec[3] = 1.0f;
  nu->bp[0].tilt = 0.25f;
  nu->bp[0].radius = 1.5f;
  nu->bp[1].vec[0] = 4.0f;
  nu->bp[1].vec[1] = 5.0f;
  nu->bp[1].vec[2] = 6.0f;
  nu->bp[1].vec[3] = 1.0f;
  nu->bp[1].tilt = -0.5f;
  nu->bp[1].radius = 2.0f;
  BLI_addtail(&cu->nurb, nu);

  Key *key = BKE_key_add(bmain, &cu->id);
  cu->key = key;
  KeyBlock *kb = BKE_keyblock_add(key, "Basis");
  const int tot = BKE_keyblock_curve_element_count(&cu->nurb);
  ASSERT_EQ(tot, 2 * KEYELEM_ELEM_LEN_BPOINT);
  const size_t byte_size = size_t(tot) * size_t(key->elemsize);
  kb->data = MEM_new_array_uninitialized(size_t(tot), size_t(key->elemsize), __func__);
  kb->totelem = tot;
  /* Poison every byte with 0xFF (quiet NaN floats) before updating from curve. */
  std::memset(kb->data, 0xFF, byte_size);

  BKE_keyblock_update_from_curve(cu, kb, &cu->nurb);
  const float *fp = static_cast<const float *>(kb->data);
  for (int i = 0; i < 2; i++, fp += KEYELEM_FLOAT_LEN_BPOINT) {
    EXPECT_FLOAT_EQ(fp[0], nu->bp[i].vec[0]);
    EXPECT_FLOAT_EQ(fp[1], nu->bp[i].vec[1]);
    EXPECT_FLOAT_EQ(fp[2], nu->bp[i].vec[2]);
    EXPECT_FLOAT_EQ(fp[3], nu->bp[i].tilt);
    EXPECT_FLOAT_EQ(fp[4], nu->bp[i].radius);
    uint32_t pad_bits = 1u;
    std::memcpy(&pad_bits, &fp[5], sizeof(pad_bits));
    EXPECT_EQ(pad_bits, 0u);
  }

  /* BKE_keyblock_curve_data_transform must also zero fp[5] in a poisoned destination buffer. */
  void *dst_raw = MEM_new_array_uninitialized(size_t(tot), size_t(key->elemsize), __func__);
  std::memset(dst_raw, 0xFF, byte_size);
  float mat[4][4] = {
      {1.0f, 0.0f, 0.0f, 0.0f},
      {0.0f, 1.0f, 0.0f, 0.0f},
      {0.0f, 0.0f, 1.0f, 0.0f},
      {0.0f, 0.0f, 0.0f, 1.0f},
  };
  BKE_keyblock_curve_data_transform(&cu->nurb, mat, kb->data, dst_raw);
  const float *dst = static_cast<const float *>(dst_raw);
  for (int i = 0; i < 2; i++, dst += KEYELEM_FLOAT_LEN_BPOINT) {
    EXPECT_FLOAT_EQ(dst[0], nu->bp[i].vec[0]);
    EXPECT_FLOAT_EQ(dst[1], nu->bp[i].vec[1]);
    EXPECT_FLOAT_EQ(dst[2], nu->bp[i].vec[2]);
    EXPECT_FLOAT_EQ(dst[3], nu->bp[i].tilt);
    EXPECT_FLOAT_EQ(dst[4], nu->bp[i].radius);
    uint32_t pad_bits = 1u;
    std::memcpy(&pad_bits, &dst[5], sizeof(pad_bits));
    EXPECT_EQ(pad_bits, 0u);
  }
  MEM_delete_void(dst_raw);
}

TEST_F(ShapekeyTest, curve_beztriple_update_and_transform_zero_padding)
{
  Curve *cu = BKE_curve_add(bmain, "Test Bezier Curve", OB_CURVES_LEGACY);
  Nurb *nu = MEM_new<Nurb>(__func__);
  nu->type = CU_BEZIER;
  nu->pntsu = 2;
  nu->pntsv = 1;
  nu->bezt = MEM_new_array_zeroed<BezTriple>(2, __func__);
  for (int i = 0; i < 2; i++) {
    for (int h = 0; h < 3; h++) {
      nu->bezt[i].vec[h][0] = float(i * 10 + h * 3 + 1);
      nu->bezt[i].vec[h][1] = float(i * 10 + h * 3 + 2);
      nu->bezt[i].vec[h][2] = float(i * 10 + h * 3 + 3);
    }
    nu->bezt[i].tilt = 0.375f + float(i) * 0.25f;
    nu->bezt[i].radius = 1.25f + float(i) * 0.5f;
  }
  BLI_addtail(&cu->nurb, nu);

  Key *key = BKE_key_add(bmain, &cu->id);
  cu->key = key;
  KeyBlock *kb = BKE_keyblock_add(key, "Basis");
  const int tot = BKE_keyblock_curve_element_count(&cu->nurb);
  ASSERT_EQ(tot, 2 * KEYELEM_ELEM_LEN_BEZTRIPLE);
  const size_t byte_size = size_t(tot) * size_t(key->elemsize);
  kb->data = MEM_new_array_uninitialized(size_t(tot), size_t(key->elemsize), __func__);
  kb->totelem = tot;
  /* Poison every byte with 0xFF (quiet NaN floats) before updating from curve. */
  std::memset(kb->data, 0xFF, byte_size);

  BKE_keyblock_update_from_curve(cu, kb, &cu->nurb);
  const float *fp = static_cast<const float *>(kb->data);
  for (int i = 0; i < 2; i++, fp += KEYELEM_FLOAT_LEN_BEZTRIPLE) {
    for (int h = 0; h < 3; h++) {
      EXPECT_FLOAT_EQ(fp[h * 3 + 0], nu->bezt[i].vec[h][0]);
      EXPECT_FLOAT_EQ(fp[h * 3 + 1], nu->bezt[i].vec[h][1]);
      EXPECT_FLOAT_EQ(fp[h * 3 + 2], nu->bezt[i].vec[h][2]);
    }
    EXPECT_FLOAT_EQ(fp[9], nu->bezt[i].tilt);
    EXPECT_FLOAT_EQ(fp[10], nu->bezt[i].radius);
    uint32_t pad_bits = 1u;
    std::memcpy(&pad_bits, &fp[11], sizeof(pad_bits));
    EXPECT_EQ(pad_bits, 0u);
  }

  /* BKE_keyblock_curve_data_transform must also zero fp[11] in a poisoned destination buffer. */
  void *dst_raw = MEM_new_array_uninitialized(size_t(tot), size_t(key->elemsize), __func__);
  std::memset(dst_raw, 0xFF, byte_size);
  float mat[4][4] = {
      {1.0f, 0.0f, 0.0f, 0.0f},
      {0.0f, 1.0f, 0.0f, 0.0f},
      {0.0f, 0.0f, 1.0f, 0.0f},
      {0.0f, 0.0f, 0.0f, 1.0f},
  };
  BKE_keyblock_curve_data_transform(&cu->nurb, mat, kb->data, dst_raw);
  const float *dst = static_cast<const float *>(dst_raw);
  for (int i = 0; i < 2; i++, dst += KEYELEM_FLOAT_LEN_BEZTRIPLE) {
    EXPECT_FLOAT_EQ(dst[9], nu->bezt[i].tilt);
    EXPECT_FLOAT_EQ(dst[10], nu->bezt[i].radius);
    uint32_t pad_bits = 1u;
    std::memcpy(&pad_bits, &dst[11], sizeof(pad_bits));
    EXPECT_EQ(pad_bits, 0u);
  }
  MEM_delete_void(dst_raw);
}

}  // namespace bke::tests
}  // namespace blender
