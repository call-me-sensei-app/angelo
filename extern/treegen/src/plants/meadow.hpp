// Tufts of grass with their flowering stems, one unit high. Ported from plants/meadow.js.
#pragma once
#include "mesh.hpp"
#include "recipe.hpp"
#include "table.hpp"

namespace treegen {

// `recipe` has to be one unit high. `cover` is the row of its species in tables::cover.
void drawMeadow(const Recipe& recipe, const Row& cover, Sink& sink, Random& random, bool is_picture);

}  // namespace treegen
