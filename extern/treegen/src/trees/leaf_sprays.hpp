// Leaves that are made of many leaflets, and shoots of needles or scales. Ported from foliage.js.
#pragma once
#include "leaf_design.hpp"

namespace treegen::leaf {

// What a spot of a picture shows.
struct Mark {
  bool is_leaf = false;  // or air
  double cover = 1;      // how much of the spot the leaf fills
  double vein = 0;
  double tone = 0;    // moves the colour from the leaves towards the tips
  double pollen = 0;  // of flowers
  double width = 0;   // of the blade
};

void drawLeaflets(const Design& design, const Spot& spot, Mark& mark);  // `leaflet`
void drawNeedles(const Design& design, const Spot& spot, Mark& mark);   // `needles`

}  // namespace treegen::leaf
