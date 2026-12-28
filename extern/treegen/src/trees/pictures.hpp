// The pictures of a tree: bark that repeats, and a picture of leaves with a different one in every quarter. Seen
// from close by the last quarter holds the surfaces of flowers instead, see plants/atlas.hpp.
#pragma once
#include <array>
#include <vector>

#include "../pictures.hpp"
#include "leaves.hpp"

namespace treegen {

struct TreeMaps {
  Maps bark, leaves;
  Maps cut;  // the ends of lopped and broken limbs, empty without any: cut_wood.cpp
};
TreeMaps paintTree(const Recipe& recipe);

void paintBark(Canvas& canvas, const Recipe& recipe);        // bark.cpp
void paintTreeLeaves(Canvas& canvas, const Recipe& recipe);  // leaf_pictures.cpp: `paintLeaves` in maps.js
void paintGumSpray(Canvas& canvas, const Recipe& recipe, const LeafProfile& profile);
void paintSprigs(Canvas& canvas, const Recipe& recipe, const Sprig& sprig);  // leaf_sprig.cpp
void paintShrubBlooms(Canvas& canvas, const Recipe& recipe);  // shrub_pictures.cpp. Nothing for other plants

// Draws the shoots of a conifer into the first `tiles` quarters, in the colours given as sRGB: conifer.cpp.
void paintConifer(Canvas& canvas, const Recipe& recipe, const LeafProfile& profile, const Colour& tint,
                  const Colour& tip, int tiles);

// How far the leaves of the first three quarters reach to the left and right of their middle, from -1 to 1, at
// `rows` + 1 heights: `bladeContours` in maps.js.
using Contour = std::vector<std::array<double, 2>>;
std::array<Contour, 3> bladeContours(const Recipe& recipe, int rows);

}  // namespace treegen
