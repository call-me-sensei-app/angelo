/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "infos/overlay_edit_mode_infos.hh"

FRAGMENT_SHADER_CREATE_INFO(overlay_edit_uv_inspect)

void main()
{
  frag_color = final_color;
  if (hatch != 0) {
    /* Stripes, one diagonal per pattern, so the categories differ without relying on colour alone. */
    float d = (hatch == 1) ? (gl_FragCoord.x + gl_FragCoord.y) : (gl_FragCoord.x - gl_FragCoord.y);
    if (mod(floor(d / 6.0f), 2.0f) == 0.0f) {
      frag_color.a *= 0.25f;
    }
  }
}
