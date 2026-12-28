// What makes the leaves of a few trees and shrubs of the coast of New Zealand their own: blotches, bites, hooks and
// spines. Ported from `leafMarks` in coast-models.js.
#pragma once
#include "leaf_sprays.hpp"

namespace treegen::leaf {

enum class Marks {
  none, horopito, kawakawa, slim, rangiora, ferox, akiraho, holly, kaikomako, kowhai, kanuka, neinei,
};
Marks readMarks(std::string_view name);

struct Marking {
  bool is_leaf = true;
  Colour tint{0, 0, 0};  // sRGB, over that of the leaf
  double amount = 0;     // of it
  double light = 1;
};

// `width` is that of the usual outline there, and `is_leaf` whether that covers the spot.
Marking markLeaf(Marks marks, const Spot& spot, double width, bool is_leaf);

}  // namespace treegen::leaf
