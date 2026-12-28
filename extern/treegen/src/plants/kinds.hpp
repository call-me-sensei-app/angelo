// The four kinds of small plants. `growPatch` picks the right one.
#pragma once
#include "plant.hpp"

namespace treegen {

Plant growFlower(const Recipe& recipe);  // cover.cpp
Plant growGrass(const Recipe& recipe);   // cover.cpp
Plant growCrop(const Recipe& recipe);    // crop.cpp
Plant growFern(const Recipe& recipe);    // fern.cpp

// The cards that take the place of all leaves when one of them is seen from afar.
Mesh growCards(const Recipe& recipe);  // cards.cpp
// From how many sides its picture shows it. From close by, a quarter is needed for the surfaces of its leaves.
inline int viewsOf(const Recipe& recipe) { return recipe.isCloseup() ? 3 : 4; }

}  // namespace treegen
