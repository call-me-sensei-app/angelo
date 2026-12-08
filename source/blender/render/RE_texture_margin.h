/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/** \file
 * \ingroup bke
 */

#include "BLI_array.hh"
#include "BLI_math_vector_types.hh"
#include "BLI_string_ref.hh"
#include "BLI_vector.hh"

#include <string>

namespace blender {

struct ImBuf;
struct Mesh;

/**
 * Generate a margin around the textures uv islands by copying pixels from the adjacent polygon.
 *
 * \param ibuf: the texture image.
 * \param mask: pixels with a mask value of 1 are not written to.
 * \param margin: the size of the margin in pixels.
 * \param me: the mesh to use the polygons of.
 * \param uv_layer: The UV layer to use.
 * \param conservative: if conservative rasterization should be used.
 */
void RE_generate_texturemargin_adjacentfaces(struct ImBuf *ibuf,
                                             char *mask,
                                             int margin,
                                             struct Mesh const *me,
                                             StringRef uv_layer,
                                             const float uv_offset[2],
                                             bool conservative);

/**
 * Angelo: an adjacent-faces margin as found once, to give further images of the same size, mask, mesh and UVs the same
 * margin without finding it again (the passes of one multi-pass bake, `object.bake`'s `angelo_passes`). What it holds
 * depends only on the geometry, never on the pixels: the mask after the faces were rasterized, each margin pixel with
 * the position it takes its value from (in the order the margin was found, which a replay keeps), and the mask after.
 */
struct TextureMarginReplay {
  int width = 0, height = 0;
  int margin = 0;
  /* What it was found from besides the image: the mesh, its UV map, the tile's offset and the rasterization. */
  const void *mesh = nullptr;
  std::string uv_layer;
  float2 uv_offset = float2(0.0f);
  bool conservative = false;
  Array<char> mask_in;       /* The mask it was found from (a replay needs the same). */
  Array<char> raster_mask;   /* After the faces were drawn: the first extend's mask. */
  Vector<int> pixels;        /* Margin pixels, in order... */
  Vector<float2> sources;    /* ...and where each reads its value (bilinear). */
  Array<char> final_mask;    /* After the margin pixels: the last extend's mask. */
};

/**
 * #RE_generate_texturemargin_adjacentfaces, recorded into `replay` when it is empty or was found for another image,
 * else replayed from it: the result is the same as finding the margin again.
 */
void RE_generate_texturemargin_adjacentfaces_replayed(struct ImBuf *ibuf,
                                                      char *mask,
                                                      int margin,
                                                      struct Mesh const *me,
                                                      StringRef uv_layer,
                                                      const float uv_offset[2],
                                                      bool conservative,
                                                      TextureMarginReplay &replay);

}  // namespace blender
