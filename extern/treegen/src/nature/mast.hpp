// What falls from trees: cones, acorns and the husks of beech nuts. Ported from nature/mast.js.
//
//   cone  addCone     acorn  addAcorn     husk  addHusk
#pragma once
#include "nature/brush.hpp"

namespace treegen {

void addCone(Brush& b, const V3& foot, const V3& axis, double length, double girth);
// Rests on the ground at any tilt.
void addAcorn(Brush& b, const V3& at, const V3& axis, double length);
void addHusk(Brush& b, const V3& at, const V3& axis, double size, double spin);

}  // namespace treegen
