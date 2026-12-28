// The leaves of two herbs whose veins are drawn one by one. Ported from plants/native-leaves.js, which does the same
// for the leaves of some trees.
#pragma once
#include "mesh.hpp"
#include "pictures.hpp"
#include "recipe.hpp"

namespace treegen {

struct LeafVeins {
  bool is_palmate;  // veins and lobes spread from one point, instead of leaving a midrib in pairs
  double roughness;
};
// Null for all species but the two, and for those when they are seen from afar.
const LeafVeins* leafVeins(const Recipe& recipe);

// Draws the leaf into the panel of the picture that is kept for leaves. The strip below it stays as it is, for stalks.
void paintLeafVeins(Canvas& canvas, const LeafVeins& veins);

}  // namespace treegen
