// Cliffs, arches and dripstone: where a point of a cube ends up on them. The mesh and the painted stone use the
// same functions, so bedding stays level and grain never stretches along a bent or tapered body. Ported from
// rocks/formations.js.
#pragma once
#include <string_view>

#include "maths.hpp"

namespace treegen {

// Scree is a heap of blocks, which are painted like any stone. The four others have a shape of their own.
enum class Formation { none, cliff, arch, stalagmites, stalactites, scree };
Formation formationOf(std::string_view species);

// A point on the cube, from -1 to 1 along each axis. The faces are numbered as in `project`.
V3 chart(int face, double u, double v);

// Hard and soft beds stand out and weather back at the same level everywhere. From 0 to 1.
double beds(double y, double seed);

struct Spot {
  V3 at;
  double gap = 0;  // how deep it lies in a joint
};
Spot wall(const V3& c, double seed);
V3 span(const V3& c, double seed);
// Calcite column with a flared foot, drip rings and a blunt tip.
V3 drip(const V3& c, double seed, bool hangs);
// The slab that carries the columns.
V3 ceiling(const V3& c, double seed);

}  // namespace treegen
