// Fruit that define a tree, but do not sit on the cards of its crown: pods on cords, figs and jackfruit on old wood,
// clusters of berries at the ends of shoots. Ported from plants/tree-fruit.js.
#pragma once
#include "wood.hpp"

namespace treegen {

// Adds the fruit in `design` behind the leaves of a finished tree. They need no pictures, only one bright place in the
// picture of the leaves.
void growFruit(Batch& leaves, const Recipe& recipe, const Row& design, const Wood& wood);

}  // namespace treegen
