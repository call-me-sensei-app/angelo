// Close up, the outer leaves of a crown are models instead of cards. Ported from canopy.js.
#pragma once
#include "foliage.hpp"

namespace treegen {

// Takes the cards of the best-placed leaves and flowers out of the crown and puts models behind it, until 64,000
// triangles are spent. All corners of the cards stay where they are.
void modelOuterLeaves(const Recipe& recipe, Foliage& crown);

}  // namespace treegen
