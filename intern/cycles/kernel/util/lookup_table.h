/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "kernel/globals.h"
#include "kernel/types.h"

CCL_NAMESPACE_BEGIN

/* Interpolated lookup table access */

ccl_device float lookup_table_read(KernelGlobals kg, float x, const int offset, const int size)
{
  x = saturatef(x) * (size - 1);

  const int index = min(float_to_int(x), size - 1);
  const int nindex = min(index + 1, size - 1);
  const float t = x - index;

  const float data0 = kernel_data_fetch(lookup_table, index + offset);
  if (t == 0.0f) {
    return data0;
  }

  const float data1 = kernel_data_fetch(lookup_table, nindex + offset);
  return (1.0f - t) * data0 + t * data1;
}

ccl_device_inline float lookup_table_read_2D(
    KernelGlobals kg, float x, float y, const int offset, const int xsize, const int ysize)
{
  x = saturatef(x) * (xsize - 1);
  const int ix = min(float_to_int(x), xsize - 1);
  const int nx = min(ix + 1, xsize - 1);
  const float tx = x - ix;
  const float om_tx = 1.0f - tx;

  y = saturatef(y) * (ysize - 1);
  const int iy = min(float_to_int(y), ysize - 1);
  const int ny = min(iy + 1, ysize - 1);
  const float ty = y - iy;

  const int row0 = offset + xsize * iy;
  const float data0 = om_tx * kernel_data_fetch(lookup_table, row0 + ix) +
                      tx * kernel_data_fetch(lookup_table, row0 + nx);

  const int row1 = offset + xsize * ny;
  const float data1 = om_tx * kernel_data_fetch(lookup_table, row1 + ix) +
                      tx * kernel_data_fetch(lookup_table, row1 + nx);

  return (1.0f - ty) * data0 + ty * data1;
}

ccl_device_inline float lookup_table_read_3D(KernelGlobals kg,
                                             float x,
                                             float y,
                                             float z,
                                             const int offset,
                                             const int xsize,
                                             const int ysize,
                                             const int zsize)
{
  x = saturatef(x) * (xsize - 1);
  const int ix = min(float_to_int(x), xsize - 1);
  const int nx = min(ix + 1, xsize - 1);
  const float tx = x - ix;
  const float om_tx = 1.0f - tx;

  y = saturatef(y) * (ysize - 1);
  const int iy = min(float_to_int(y), ysize - 1);
  const int ny = min(iy + 1, ysize - 1);
  const float ty = y - iy;
  const float om_ty = 1.0f - ty;

  z = saturatef(z) * (zsize - 1);
  const int iz = min(float_to_int(z), zsize - 1);
  const int nz = min(iz + 1, zsize - 1);
  const float tz = z - iz;

  const int plane_size = xsize * ysize;
  const int z0_y0 = offset + plane_size * iz + xsize * iy;
  const int z0_y1 = offset + plane_size * iz + xsize * ny;
  const float d00 = om_tx * kernel_data_fetch(lookup_table, z0_y0 + ix) +
                    tx * kernel_data_fetch(lookup_table, z0_y0 + nx);
  const float d01 = om_tx * kernel_data_fetch(lookup_table, z0_y1 + ix) +
                    tx * kernel_data_fetch(lookup_table, z0_y1 + nx);
  const float data0 = om_ty * d00 + ty * d01;

  const int z1_y0 = offset + plane_size * nz + xsize * iy;
  const int z1_y1 = offset + plane_size * nz + xsize * ny;
  const float d10 = om_tx * kernel_data_fetch(lookup_table, z1_y0 + ix) +
                    tx * kernel_data_fetch(lookup_table, z1_y0 + nx);
  const float d11 = om_tx * kernel_data_fetch(lookup_table, z1_y1 + ix) +
                    tx * kernel_data_fetch(lookup_table, z1_y1 + nx);
  const float data1 = om_ty * d10 + ty * d11;

  return (1.0f - tz) * data0 + tz * data1;
}

CCL_NAMESPACE_END
