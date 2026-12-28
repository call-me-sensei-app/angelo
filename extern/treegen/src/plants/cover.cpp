// Grows flowers and grasses: the model and its picture. Ported from `growBase` in grow.js, growTussock in
// plants/tussock.js and paintCover in plants/paint.js.
#include "plants/atlas.hpp"
#include "plants/flower_parts.hpp"
#include "plants/flowers.hpp"
#include "plants/kinds.hpp"
#include "plants/leaf_veins.hpp"
#include "plants/paint.hpp"
#include "plants/wild_plan.hpp"

namespace treegen {

namespace {

bool isHerb(const Row& cover) { return cover.has("tuft") || cover.has("arrangement"); }

// Grass that is swept to one side.
class WindsweptAtlas : public ProjectedAtlas {
 public:
  using ProjectedAtlas::ProjectedAtlas;
  void vertex(const V3& p, const V3& n, double u, double v, const Colour& c) override {
    ProjectedAtlas::vertex({p.x + p.y * 0.3, p.y, p.z}, n, u, v, c);
  }
};

// The whole plant from all sides that there is room for.
void paintPlant(Canvas& canvas, const Recipe& recipe, const Row& cover, bool is_grass) {
  const int views = viewsOf(recipe);
  const double spread = cover.number("spread");
  Random random(recipe.seed);
  if (is_grass && !isHerb(cover)) {
    // From afar, some species are still painted as they were before they had a model.
    const bool is_drawn = cover.has("panicle") || cover.is("form", "paramo") || tables::seed_heads(recipe.species) ||
                          tables::leafy_shoots(recipe.species);
    if (!recipe.isCloseup() && !is_drawn) return strokeGrass(recipe, canvas);
    if (recipe.variant == "windswept") {
      WindsweptAtlas atlas(canvas, recipe, spread, views);
      return drawTussock(recipe, atlas, random, true);
    }
    ProjectedAtlas atlas(canvas, recipe, spread, views);
    return drawTussock(recipe, atlas, random, true);
  }
  Recipe upright = recipe;
  upright.height = 1;
  upright.spread = spread;
  upright.lean = 0;
  if (tables::wild_plans(recipe.species)) {
    ProjectedAtlas atlas(canvas, upright, spread * cutoutReach(recipe.species), views);
    drawWildPlan(upright, cover, atlas, random, true);
  } else if (auto* draw = countryDraw(recipe.species)) {
    ProjectedAtlas atlas(canvas, upright, spread, views);
    draw(upright, cover, atlas, random, true);
  } else if (isHerb(cover)) {
    ProjectedAtlas atlas(canvas, upright, spread, views);
    drawHerb(upright, atlas, random, true);
  } else if (tables::country_flowers(recipe.species) || wildHabit(recipe.species)) {
    ProjectedAtlas atlas(canvas, upright, spread, views);
    drawFlowers(upright, atlas, random);
  } else strokeFlowers(recipe, canvas);
}

Maps paintCover(const Recipe& recipe, const Row& cover, bool is_grass) {
  Canvas canvas(int(recipe.resolution));
  if (recipe.density) {
    paintPlant(canvas, recipe, cover, is_grass);
    padCutouts(canvas, cover.has("arrangement") && cover.number("stems", cover.number("count")) <= 5);
    if (recipe.isCloseup()) paintFlowerSurface(canvas, recipe, cover.text("form"), is_grass);
  }
  if (const LeafVeins* veins = leafVeins(recipe)) paintLeafVeins(canvas, *veins);
  return finishMaps(std::move(canvas), Surface::leaf, false);
}

Plant leafy(Mesh mesh, Maps maps) {
  Plant plant;
  plant.push_back({std::move(mesh), std::move(maps), true});
  return plant;
}

// Thin pale petals let the sky shine through. Without this, their shaded sides only catch the warm light from the
// ground and turn beige.
void brightenPetals(Mesh& mesh) {
  for (size_t i = 0; i < mesh.corners(); i++) {
    if (mesh.uvs[2 * i] < 0.75 || mesh.uvs[2 * i + 1] > 0.75) continue;
    const V3 c = mesh.colour(i);
    const double low = std::min({c.x, c.y, c.z}), high = std::max({c.x, c.y, c.z});
    const double pale = clamp((low / std::max(high, 1e-4) - 0.45) / 0.35);
    const double lift = 1 + 0.34 * pale * std::min(1.0, 2 * high);
    if (pale) mesh.setColour(i, {c.x * lift, c.y * lift * (1 + 0.08 * pale), c.z * lift * (1 + 0.25 * pale)});
  }
}

Mesh flowerModel(const Recipe& recipe, const Row& cover) {
  Batch batch;
  Random random(recipe.seed);
  if (tables::wild_plans(recipe.species)) drawWildPlan(recipe, cover, batch, random, false);
  else if (auto* draw = countryDraw(recipe.species)) draw(recipe, cover, batch, random, false);
  else if (isHerb(cover)) drawHerb(recipe, batch, random, false);
  else drawFlowers(recipe, batch, random);
  Mesh mesh = std::move(batch).geometry();
  brightenPetals(mesh);
  mesh.computeNormals();
  return mesh;
}

Mesh grassModel(const Recipe& recipe, const Row& cover) {
  if (isHerb(cover)) return flowerModel(recipe, cover);
  Batch batch;
  Random random(recipe.seed);
  drawTussock(recipe, batch, random, false);
  Mesh mesh = std::move(batch).geometry();
  const double height = recipe.height * (recipe.variant == "short" ? 0.58 : 1);
  const double width = height * recipe.spread / cover.number("spread");
  const double lean = recipe.lean + (recipe.variant == "windswept" ? 0.3 : 0);
  for (size_t i = 0; i < mesh.corners(); i++) {
    const V3 p = mesh.position(i);
    const double y = p.y * height;
    mesh.setPosition(i, {p.x * width + y * lean, y, p.z * width});
  }
  mesh.computeNormals();
  return mesh;
}

}  // namespace

Plant growFlower(const Recipe& recipe) {
  const Row& cover = tables::cover(recipe.species);
  return leafy(recipe.isCloseup() ? flowerModel(recipe, cover) : growCards(recipe), paintCover(recipe, cover, false));
}

Plant growGrass(const Recipe& recipe) {
  const Row& cover = tables::cover(recipe.species);
  return leafy(recipe.isCloseup() ? grassModel(recipe, cover) : growCards(recipe), paintCover(recipe, cover, true));
}

}  // namespace treegen
