/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "BLI_math_vector_c.hh"

#include "BKE_customdata.hh"

#include "bmesh.hh"

#include "editmesh_bevel_edit_intern.hh"

namespace blender {

bool bevel_edit_store_normals(BMesh *bm)
{
  /* CD_NORMAL is the native conversion's singleton. Only use it when we can own it. */
  if (CustomData_has_layer(&bm->ldata, CD_NORMAL) ||
      !CustomData_has_layer_named(&bm->ldata, CD_PROP_INT16_2D, "custom_normal"))
  {
    return false;
  }
  BM_lnorspace_invalidate(bm, true);
  if (!BM_custom_loop_normals_to_vector_layer(bm)) {
    return false;
  }
  const int packed = CustomData_get_offset_named(&bm->ldata, CD_PROP_INT16_2D, "custom_normal");
  const int vectors = CustomData_get_offset(&bm->ldata, CD_NORMAL);
  BMIter faces, loops;
  BMFace *face;
  BMLoop *loop;
  BM_ITER_MESH (face, &faces, bm, BM_FACES_OF_MESH) {
    BM_ITER_ELEM (loop, &loops, face, BM_LOOPS_OF_FACE) {
      const auto *value = static_cast<const short *>(BM_ELEM_CD_GET_VOID_P(loop, packed));
      if (value[0] == 0 && value[1] == 0) {
        zero_v3(BM_ELEM_CD_GET_FLOAT_P(loop, vectors));
      }
    }
  }
  return true;
}

void bevel_edit_restore_normals(BMesh *bm, const bool changed)
{
  if (changed) {
    const int packed = CustomData_get_offset_named(&bm->ldata, CD_PROP_INT16_2D, "custom_normal");
    BMIter faces, loops;
    BMFace *face;
    BMLoop *loop;
    BM_ITER_MESH (face, &faces, bm, BM_FACES_OF_MESH) {
      BM_ITER_ELEM (loop, &loops, face, BM_LOOPS_OF_FACE) {
        /* Zero vectors in CD_NORMAL now request normals from the new automatic fans. */
        auto *value = static_cast<short *>(BM_ELEM_CD_GET_VOID_P(loop, packed));
        value[0] = value[1] = 0;
      }
    }
    /* Distinct explicit directions at a welded vertex need distinct smooth fans. Let Blender
     * split them just as setting split normals directly does. */
    BM_custom_loop_normals_from_vector_layer(bm, true);
  }
  BM_data_layer_free_n(bm, &bm->ldata, CD_NORMAL, 0);
}

}  // namespace blender
