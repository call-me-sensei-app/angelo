/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "infos/overlay_edit_mode_infos.hh"

VERTEX_SHADER_CREATE_INFO(overlay_edit_uv_inspect)

#include "draw_view_lib.glsl"

void main()
{
  gl_Position = drw_point_world_to_homogenous(float3(au, 0.0f));

  /* The first shown problem, in order: overlap, too close, flipped, out of bounds. */
  uint shown = flag & uint(show_mask);
  float4 color = float4(0.0f);
  int pattern = 0;
  if ((shown & 1u) != 0u) {
    color = float4(1.0f, 0.08f, 0.08f, 1.0f);
  }
  else if ((shown & 2u) != 0u) {
    /* Cyan, never orange: the editor tints selected faces orange. */
    color = float4(0.0f, 0.8f, 1.0f, 1.0f);
  }
  else if ((shown & 4u) != 0u) {
    color = float4(0.6f, 0.2f, 1.0f, 1.0f);
    pattern = 1;
  }
  else if ((shown & 8u) != 0u) {
    color = float4(1.0f, 0.85f, 0.05f, 1.0f);
    pattern = 2;
  }
  color.a *= opacity;
  final_color = color;
  hatch = pattern;
}
