/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The grant authority tests' shared fixture: a window, another one, an Approve region and an
 * authority with the clock in the test's hands.
 */

#pragma once

#include "testing/testing.h"

#include "bpy_angelo_guard_authority_core.hh"

namespace blender::angelo_guard::tests {

inline constexpr WindowKey W = 0x1000;
inline constexpr WindowKey OTHER = 0x2000;

inline RegionSpec approve(int x = 100, int y = 100, const char *digest = "d1")
{
  RegionSpec region;
  region.x = x;
  region.y = y;
  region.width = 80;
  region.height = 24;
  region.idname = "angelo.approve";
  region.digest = digest;
  return region;
}

class AuthorityTest : public testing::Test {
 protected:
  Authority a;

  /** Drawn at t=0 under nothing; the pointer below it, then into it once the shield passed. */
  void arm(WindowKey window = W, double at = SHIELD_SECONDS + 0.1)
  {
    a.set_regions(window, "chat", {approve()}, 0.0);
    a.note_move(window, 140, 90, at - 0.05);
    a.note_move(window, 140, 110, at);
  }
};

}  // namespace blender::angelo_guard::tests
