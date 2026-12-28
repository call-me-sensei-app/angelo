// The flowers, fruit and cones of trees as models. Ported from tree-blooms.js and crown-blooms.js.
#pragma once
#include <span>

#include "../mesh.hpp"
#include "../plants/surfaces.hpp"
#include "../recipe.hpp"

namespace treegen {

// A card of the crown that gets replaced by a model. The three directions have length one and are square to each
// other: along the leaf, across it and out of it.
struct LeafCard {
  V3 base{}, dir{}, side{}, axis{};
  double length = 1, width = 0;  // half of it
  Colour tint{}, green{};
  int tile = 0;  // the quarter of the picture
  double phase = 0;
  bool is_organ = false;
};

// One flower or fruit, with all its parts, or with as few as possible. The recipe holds its shape and, as `tips`,
// its colour.
void growBloom(Surfaces& brush, const Recipe& recipe, const LeafCard& card, bool is_compact = false);

// Puts the same simple flower in the place of many cards. All get as many corners. `head` is the design of the tree, if
// it has one.
class FlowerHead;
void appendBlossoms(Batch& crown, const Recipe& recipe, const FlowerHead* head, std::span<const LeafCard> cards);

}  // namespace treegen
