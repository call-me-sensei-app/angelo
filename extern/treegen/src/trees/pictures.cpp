#include "pictures.hpp"

#include "../plants/atlas.hpp"
#include "condition.hpp"
#include "cut_wood.hpp"
#include "native_leaf.hpp"

namespace treegen {

TreeMaps paintTree(const Recipe& recipe) {
  const Recipe p = weathered(recipe);
  Canvas bark(int(p.bark_resolution ? p.bark_resolution : p.resolution));
  paintBark(bark, p);
  Canvas leaves{int(p.resolution)};
  paintTreeLeaves(leaves, p);
  if (isTreeMesh(p)) paintFlowerSurface(leaves, p, p.shape);
  if (const NativeLeaf* own = nativeLeaf(p)) paintLeafPanels(leaves, *own, Colour(p.leaf).toSrgb());
  return {finishMaps(std::move(bark), Surface::bark, false),
          finishMaps(std::move(leaves), Surface::leaf, plantKind(p.species).empty()),
          cutEnds(p) == CutEnds::none ? Maps{} : paintCutWood(p)};
}

}  // namespace treegen
