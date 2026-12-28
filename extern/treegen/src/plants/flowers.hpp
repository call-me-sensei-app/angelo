// The ways in which flowers and grasses are drawn. Those with a sink make a model or a picture, whichever it is, and
// the same seed gives the same plant in both. The others make pictures with strokes of a brush.
#pragma once
#include "mesh.hpp"
#include "pictures.hpp"
#include "recipe.hpp"

namespace treegen {

class Row;
using CountryDraw = void(const Recipe&, const Row&, Sink&, Random&, bool is_picture);
CountryDraw* countryDraw(std::string_view species);

void drawFlowers(const Recipe& recipe, Sink& sink, Random& random);                // flowers.cpp
void drawHerb(const Recipe& recipe, Sink& sink, Random& random, bool is_picture);  // herb.cpp
void drawTussock(const Recipe& recipe, Sink& sink, Random& random, bool is_picture);  // tussock.cpp: one unit high
void strokeFlowers(const Recipe& recipe, Canvas& canvas);                          // flower_strokes.cpp
void strokeGrass(const Recipe& recipe, Canvas& canvas);                            // grass_strokes.cpp: from afar

}  // namespace treegen
