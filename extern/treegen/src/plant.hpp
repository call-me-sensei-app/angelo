// A grown plant, and the one function that grows any of them.
#pragma once
#include "mesh.hpp"
#include "pictures.hpp"
#include "recipe.hpp"

namespace treegen {

struct Part {
  Mesh mesh;
  Maps maps;
  bool is_leaf = false;  // thin enough for light to shine through
};

// Bark or stone first, then leaves. Parts without triangles are left out.
using Plant = std::vector<Part>;
Plant grow(const Recipe& recipe);

// --- What the families of plants provide. Each lives in a folder of its own. ---

Plant growRock(const Recipe& recipe);    // rocks/
Plant growNature(const Recipe& recipe);  // nature/: water plants, fungi, logs, shells
Plant growPatch(const Recipe& recipe);   // plants/: flowers, ferns, crops and tall grasses, leaf by leaf or as cards
Plant growTree(const Recipe& recipe);    // trees/: trees and shrubs

// --- Ground -------------------------------------------------------------------

// A piece of land that repeats: what it is made of, and the turf on it. Lengths are metres.
struct Ground {
  std::string soil = "loam";  // or sand, clay, gravel, litter, mud
  std::string quality = "balanced";  // or "mobile" or "high": how many blades there are, and how round
  double seed = 734, size = 4;
  double density = 0;                    // tufts per square metre
  double height = 0, width = 0, bend = 0;  // of the blades
  double patchiness = 0, dryness = 0, variation = 0.68;
  std::string green, tips;
};

// The usual settings of meadow, lawn, pasture, tussock, prairie, sedge, woodland, alpine or dirt. Throws
// std::invalid_argument for anything else.
Ground groundOf(std::string_view preset);

// Turf to walk on. A round piece is thinner toward its rim, so that pieces may overlap without straight edges.
Mesh growGrass(const Ground& ground, bool is_round);
Maps paintGround(const Ground& ground, int texels);

}  // namespace treegen
