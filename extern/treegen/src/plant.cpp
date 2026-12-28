#include "plant.hpp"

namespace treegen {

Plant grow(const Recipe& recipe) {
  Plant plant = recipe.asset == "rock"     ? growRock(recipe)
                : recipe.asset == "nature" ? growNature(recipe)
                : isCard(recipe.species)   ? growPatch(recipe)
                                           : growTree(recipe);
  std::erase_if(plant, [](const Part& part) { return part.mesh.index.empty(); });
  return plant;
}

}  // namespace treegen
