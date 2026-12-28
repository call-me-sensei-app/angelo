// Trees and shrubs, from the roots to the last leaf. Ported from `growBase` in grow.js and from height.js.
#include <algorithm>
#include <future>

#include "../bands.hpp"
#include "../plant.hpp"
#include "../plants/surfaces.hpp"
#include "branches.hpp"
#include "canopy.hpp"
#include "condition.hpp"
#include "pictures.hpp"
#include "tree_fruit.hpp"

namespace treegen {

namespace {

// Only for trees of another height than their species has. Curves relative to the usual one.
HeightResponse heightResponse(const Recipe& p, const Recipe& asked, const Kind& kind) {
  const double ratio = asked.height_mode == "natural" ? asked.height / recipeOf(p.species).height : 1;
  if (ratio == 1) return {};
  // A palm gets a longer stem below its fronds. Shrubs fill out sideways more than trees.
  const double lateral = std::min(1.65, std::pow(ratio, (kind.palm ? 0.18 : kind.bush ? 0.75 : 0.51) - 1));
  // Leaves keep their size, but not on very small trees.
  const double blade = std::min(1 / ratio, kind.palm ? 2.5 : 5);
  if (kind.palm) return {lateral, blade, std::min(1.6, std::max(0.5, ratio * lateral)), 0};
  // Longer shoots get more leaves, and new shoots grow between them, within what can be paid for. Only what shapes
  // the wood may set this limit, or a change of density would move branches.
  const double capacity = clamp(3600 / (asked.branches * asked.forks * Branches::shootsPerFork(kind)), 1, 3.4);
  const double spacing = std::min({std::sqrt(capacity), 1.8, std::max(0.18, std::pow(ratio, 0.78))});
  return {lateral, blade, spacing, std::max(0.0, std::min({1.0, capacity / spacing - 1, std::pow(ratio, 0.6) - 1}))};
}

// How high the trunk reaches, as a share of the height of the tree.
double stemHeight(const Recipe& p, const Kind& k, const HeightResponse& response) {
  double height = k.crown ? k.crown->stem : 0.97;
  if (k.grandidier) height = 0.804;
  if (k.pohutukawa || k.silk || k.palo || k.fever) height = 0.68;
  if (k.palm) height = 0.55 + p.start * 0.31;
  if (k.wax_palm) height = 0.79 + 0.13 * p.start;
  if (k.feather && k.feather->has("frond")) height = k.feather->number("trunk");
  if (k.traveller) height = 0.348;
  if (k.royal) height = 0.698 + 0.133 * p.start;
  if (k.date) height = 0.514 + 0.26 * p.start;
  if (k.washingtonia) height = 0.727 + 0.11 * p.start;
  if (k.yew) height = 0.689;
  if (k.silver_fern) height = 0.72;
  if (k.mountain_birch || k.argan || k.sea_grape || k.andean) height = 0.61;
  if (k.rhodo || k.apple || k.orange || k.ghaf) height = 0.68;
  if (k.doum) height = 0.29 + 0.22 * p.start;
  if (k.quiver) height = 0.406;
  if (k.guanacaste || p.species == "Desert Ironwood") height = 0.66;
  if (k.kauri || k.brazil || k.tualang) height = 0.84;
  if (k.cork || k.fig || k.marula) height = 0.67;
  if (k.floss || k.black_pine) height = 0.79;
  if (k.stone || k.kapok) height = 0.83;
  if (k.mangrove || k.redbud || k.chain) height = 0.74;
  if (k.joshua) height = 0.64;
  if (k.umbrella) height = 0.78;
  if (k.oak) height = 0.82;
  if (k.baobab || k.olive || k.banyan) height = 0.68;
  if (k.dragon) height = 0.53;
  if (k.poinciana) height = 0.76;
  if (k.coast) height = 0.9 - 0.29 * p.coastal_exposure.value_or(0);
  if (k.bush) height = k.bush->number("caudex", 0.028);
  if (k.leaders) height = k.leaders->height;
  if (!k.palm && p.habit == "pollarded") height = 0.51;
  if (p.habit == "charred") height *= 0.85;
  if (k.palm && response.lateral != 1) height = std::max(0.18, 1 - (1 - height) * response.lateral);
  return height;
}

// Moves some corners of a mesh, and the triangles between them, into a mesh of their own.
Mesh takeCorners(Mesh& mesh, const std::vector<char>& chosen) {
  Mesh taken;
  if (std::ranges::find(chosen, char(true)) == chosen.end()) return taken;
  Mesh rest;
  std::vector<uint32_t> number;
  for (size_t i = 0; i < mesh.corners(); i++) {
    Mesh& to = chosen[i] ? taken : rest;
    number.push_back(uint32_t(to.corners()));
    const auto copy = [&](std::vector<float>& list, const std::vector<float>& from, size_t parts) {
      list.insert(list.end(), from.begin() + ptrdiff_t(i * parts), from.begin() + ptrdiff_t((i + 1) * parts));
    };
    copy(to.positions, mesh.positions, 3);
    copy(to.normals, mesh.normals, 3);
    copy(to.colours, mesh.colours, 3);
    copy(to.uvs, mesh.uvs, 2);
  }
  for (const uint32_t i : mesh.index) (chosen[i] ? taken : rest).index.push_back(number[i]);
  mesh = std::move(rest);
  return taken;
}

class Tree {
 public:
  explicit Tree(const Recipe& recipe)
      : p(specimenOf(recipe)), kind(p), response(heightResponse(p, recipe, kind)), lateral_height(p.height * response.lateral), leaf_size(p.leaf_size), noise(p.seed + 13) {
    p.spread *= response.lateral;
    p.leaf_size *= response.blade;
    stem = stemHeight(p, kind, response);
    if (kind.palm && response.lateral != 1 && (p.shape == "frond" || kind.feather || kind.wax_palm)) p.density *= response.spacing;
  }
  Plant grow();

 private:
  double r() { return wood.r(); }

  void growTrunk();
  void growUprootedPlate();
  void growRoots();
  void growStilts();
  void growRopes();
  void growStems();
  void growKnees();
  void growCrown();
  void growCannonballs();
  void shade();

  // In the order in which they depend on each other.
  Recipe p;
  Kind kind;
  HeightResponse response;
  double lateral_height, leaf_size, stem = 0;
  Noise noise;
  Wood wood{p, kind, noise};
  Foliage leaves{p, kind, noise, response, leaf_size};
  Grower grower{p, kind, wood, leaves, Random(p.seed + 6131)};
  Limb trunk;
  std::vector<Limb> leaders;
  std::vector<double> stem_angles;  // of a thicket
};

void Tree::growTrunk() {
  const double h = p.height;
  V3 leader{h * p.lean * (kind.bush ? 0.14 : 1), h * stem, 0};
  if (kind.coast) leader += *kind.coast * (h * 0.24 * p.coastal_exposure.value_or(0));
  trunk = wood.limb(V3{}, leader, p.radius, 36, 32, 0, 0,
                    p.habit == "pollarded" ? 0.62 : kind.bush && kind.bush->number("caudex") ? 0.42 : 0);
  leaders = {trunk};
  leaves.trunk = &trunk;
}

// The roots of a tree that the wind has thrown.
void Tree::growUprootedPlate() {
  Random random(p.seed + 719);
  for (int i = 0; i < 17; i++) {
    const double a = i * 2.39996, size = p.height * (0.092 + 0.092 * random());
    const V3 step = radial(a) * size + up * (-size * (0.26 + 0.51 * random()));
    const Limb root = wood.limb(trunk.at(0.019), step, p.radius * (0.19 + 0.24 * random()), 13, 9, 1, -0.04, 0.11);
    for (int q = 0; q < 5; q++) {
      const double angle = a + (q % 2 ? 1 : -1) * (0.38 + 0.91 * random());
      V3 tip = radial(angle) * (size * (0.21 + 0.45 * random()));
      tip.y = -size * random() * 0.42;
      wood.limb(root.at(0.42 + 0.13 * q), tip, p.radius * (0.084 - 0.011 * q), 6, 5, 2, -0.085);
    }
  }
}

void Tree::growRoots() {
  const int count = kind.has_canes ? 0 : kind.palm ? 5 : 9;
  for (int i = 0; i < count; i++) {
    const double d = (i + 0.16 * r()) * PI * 2 / count;
    const Node base = trunk.at((kind.wax_palm ? 0.002 : 0.015) + (kind.wax_palm ? 0.004 : 0.026) * wood.random());
    const V3 step = radial(d) * (p.radius * (1.72 + p.flare + r() * 0.48)) + up * (-p.radius * leaves.scale * 0.63);
    // Palms stand on a mat of fine roots, mangroves and swamp cypresses on stilts and knees.
    const bool is_bare = (kind.palm || kind.mangrove || kind.bald) && p.habit != "uprooted";
    if (kind.is_grounded) wood.surfaceRoot(base, step);
    else if (is_bare) wood.skipLimb(8);
    else wood.limb(base, step, p.radius * (0.24 + p.flare * 0.21), 8, 10, 1, -0.06);
  }
}

// Roots above the ground: pillars, breathing roots, and stilts that carry the trunk.
void Tree::growStilts() {
  const double h = p.height;
  if (kind.pillared) {
    Random& props = grower.props;
    for (int i = 0; i < 4; i++) {
      const Node top = trunk.at(0.3 + 0.3 * props());
      const V3 out = radial(i * 1.7 + 0.9 * props());
      const V3 foot = out * (p.radius * (2.6 + 1.8 * props()));
      growPillar(grower, top, foot, p.radius * (0.1 + 0.24 * square(props())));
    }
  }
  if (kind.grey_mangrove && p.habit != "uprooted") {
    for (int ray = 0; ray < 17; ray++) {
      const double a = ray * 2.39996 + 0.17 * r(), reach = h * p.spread * (0.65 + 0.46 * wood.random());
      for (int i = 0; i < 10; i++) {
        const V3 out = radial(a + 0.105 * r());
        const V3 base = out * (p.radius * 1.4 + reach * (i + wood.random()) / 10);
        const double height = h * (0.025 + 0.054 * wood.random());
        const V3 step = V3{0.09 * r(), 1, 0.09 * r()} * height;
        wood.limb(base, step, h * (0.0021 + 0.0011 * wood.random()), 4, 5, 2, 0, 0.22, false, Landing::up);
      }
    }
  }
  if (kind.stilts) {
    const size_t first = wood.batch.count;
    for (int i = 0; i < 15; i++) {
      const Node from = trunk.at(0.076 + (i % 5) * 0.044);
      V3 to = radial(i * 2.4) * (h * (0.052 + 0.036 * (i % 3)));
      to.y = -0.008 * h;
      wood.limb(from, to - from, p.radius * (0.41 + 0.05 * (i % 4)), 8, 6, 1, 0.036, 0.62, false, Landing::down);
    }
    // Thinner ones close the cone, on a stream of their own.
    const Random saved = wood.random;
    wood.random = Random(p.seed + 6151);
    for (int i = 0; i < 17; i++) {
      const Node from = trunk.at(0.09 + 0.2 * wood.random());
      const V3 out = radial(i * 2.4 + 1.1 + 0.4 * r());
      V3 to = out * (h * (0.034 + 0.075 * wood.random()));
      to.y = -0.008 * h;
      wood.limb(from, to - from, p.radius * (0.26 + 0.16 * wood.random()), 8, 6, 1, 0.03, 0.7, false, Landing::down);
    }
    wood.random = saved;
    Mesh& mesh = wood.batch.mesh;
    for (size_t i = first; i < wood.batch.count; i++) {
      const V3 c = mesh.colour(i);
      mesh.setColour(i, {c.x * 0.5, c.y * 0.42, c.z * 0.38});
    }
  }
  if (!kind.mangrove) return;
  // They start well above the ground and divide on their way down.
  for (int i = 0; i < 11; i++) {
    const Node top = trunk.at(kind.loop_root ? 0.09 + 0.24 * wood.random() : 0.17 + 0.35 * wood.random());
    const double a = i * 2.39996 + 0.33 * r(), span = h * p.spread * (0.27 + 0.32 * wood.random());
    const Limb root = wood.limb(top, radial(a) * span + up * (-top.y - 0.04), p.radius * (0.31 + 0.15 * wood.random()), 14, 8, 1,
                                kind.loop_root ? 0.36 : 0.21, 0.42, false, Landing::down);
    for (const double side : {-1, 1}) {
      const Node fork = root.at(0.4 + 0.31 * wood.random());
      const V3 out = radial(a + side * (0.56 + 0.52 * wood.random()));
      V3 step = out * (span * (0.4 + 0.29 * wood.random()));
      step.y = -fork.y - 0.04;
      wood.limb(fork, step, p.radius * 0.16, 9, 6, 2, 0.12, 0.4, false, Landing::down);
    }
  }
}

// The roots of a tree that began life on another one, fused around its trunk: `ropeRoots` in giants-models.js. Each
// climbs in a slow twist, now sinking into the wood and now standing clear of it.
void Tree::growRopes() {
  const int count = kind.crown ? kind.crown->ropes : 0;
  Random random(p.seed + 5531);
  for (int k = 0; k < count; k++) {
    const double phase = (k + 0.7 * random()) / count * 2 * PI;
    const double tightness = 0.5 + 0.9 * random(), twist = tightness * (random() < 0.5 ? 1 : -1);
    const double top = p.start * (0.62 + 0.5 * random());
    const double radius = p.radius * (0.17 + 0.17 * random()), wave = 2 * PI * random();
    std::vector<V3> points;
    for (int i = 0; i <= 18; i++) {
      const double u = i / 18.0, t = 0.002 + top * std::pow(u, 1.25);
      const double flare = 1.75 * std::exp(-u * 9) + 0.5 * std::exp(-u * 3);
      const double depth = p.radius * std::pow(1 - t, 0.76) * (0.96 + flare + 0.16 * std::sin(7 * u + wave)) - radius * (0.35 + 1.2 * std::pow(u, 6));
      V3 point = trunk.at(t) + radial(phase + twist * u + 0.13 * std::sin(9 * u + wave)) * depth;
      if (!i) point.y = -0.02 * p.height;
      points.push_back(point);
    }
    wood.rope(std::move(points), radius, 9, 2, 0.62);
  }
}

// More stems from the same root, for thickets, birches, alders and clumps of palms.
void Tree::growStems() {
  const double h = p.height;
  if (const int stems = kind.crown && p.habit != "pollarded" ? kind.crown->stems : 0) {
    // The outer ones lean over the ground, so that the crown is full down to its skirt.
    const double turn = r() * PI;
    stem_angles.assign(size_t(stems), 0);
    for (int k = 1; k < stems; k++) {
      const double heading = turn + k * 2 * PI / (stems - 1) + 0.3 * r();
      V3 step = radial(heading) * (h * p.spread * (0.4 + 0.24 * wood.random()));
      step.y = h * stem * (0.68 + 0.27 * wood.random());
      step.x += h * p.lean;
      stem_angles[size_t(k)] = heading;
      // They leave the ground a little apart.
      Node foot = trunk.at(0.004);
      static_cast<V3&>(foot) += V3{step.x, 0, step.z}.normalized() * (p.radius * (1.6 + 2.6 * wood.random()));
      foot.y = -0.01 * h;
      leaders.push_back(wood.limb(foot, step, p.radius * (0.7 + 0.22 * wood.random()), 16, 12, 1, 0.1));
    }
  }
  growRopes();
  if (kind.grey_mangrove) {
    const double angle = r() * PI;
    for (const double a : {angle, angle + 2.87}) {
      V3 step = radial(a) * (h * p.spread * 0.45);
      step.y = h * (0.52 + 0.065 * r());
      leaders.push_back(wood.limb(trunk.at(0.115), step, p.radius * 0.71, 15, 12, 1, -0.12));
    }
  }
  // Clumps of palms branch below the ground, so every stem comes up on its own.
  const auto foot = [&](const V3& step, double spread) { return V3{step.x, 0, step.z}.normalized() * (p.radius * spread); };
  if (const int canes = kind.feather ? int(kind.feather->number("canes")) : 0) {
    for (int k = 1; k < canes; k++) {
      V3 step = radial(k * 2.4 + 0.2 * r());
      step *= h * p.spread * (0.29 + 0.24 * wood.random()) * kind.feather->number("splay", 1);
      step.y = h * stem * (1 - 0.53 * k / canes);
      leaders.push_back(wood.limb(foot(step, 1.9 + 0.8 * k), step, p.radius * 0.84, 16, 9, 1, -0.11, 0.82));
    }
  }
  if (kind.birch || kind.alder || kind.acai || kind.andean || kind.mountain_birch) {
    for (const double a : {0.27, 3.26}) {
      if (kind.river_birch || kind.himalayan) {
        const bool is_river = kind.river_birch;
        V3 side = radial(a + (is_river ? 0.56 : 0.29) * r()) * (p.spread * h * (is_river ? 0.68 : 0.51));
        side.y = h * (0.62 + 0.19 * r());
        side.x += p.lean * h;
        leaders.push_back(wood.limb(trunk.at(is_river ? 0.04 : 0.021), side, p.radius * (is_river ? 0.69 : 0.79), 21, 14, 1, 0.082));
        continue;
      }
      V3 delta = radial(a + 0.34 * r());
      delta *= h * p.spread * (0.42 + 0.08 * r());
      delta.y = h * (kind.acai ? 0.54 + 0.1 * r() : kind.mountain_birch || kind.andean ? 0.55 + 0.12 * r() : 0.81 + 0.09 * r());
      delta.x += h * p.lean;
      if (kind.quadrijuga) {
        // Forks at different heights keep the red stems in sight below the crowns.
        delta *= 0.78 + 0.4 * wood.random();
        const Node fork = trunk.at(0.095 + 0.22 * wood.random());
        // A stem that reached the outline of the crown would turn there at a right angle.
        if (kind.crown && crownDome(*kind.crown, p)) delta = CrownShell(p, trunk, kind.crown->flat).trim(delta + fork, 0.7) - fork;
        leaders.push_back(wood.limb(fork, delta, p.radius * 0.8, 22, 15, 1, -0.048));
      } else {
        leaders.push_back(wood.limb(kind.acai ? Node{foot(delta, 3.1)} : trunk.at(0.017), delta, p.radius * 0.79, 24, 16, 1, -0.038,
                                    kind.acai ? 0.78 : 0));
      }
    }
  }
  if (kind.doum) {
    // Forks twice, and every end carries fans of its own.
    leaders.clear();
    const double angle = r() * PI;
    for (const double sign : {-1, 1}) {
      const V3 out = radial(angle) * (h * p.spread * 0.42 * sign) + up * (h * (0.22 + 0.035 * r()));
      const Limb arm = wood.limb(trunk.at(0.95), out, p.radius * 0.72, 12, 10, 1, -0.075, 0.78);
      for (const double side : {-1, 1}) {
        V3 step = radial(angle + side * 1.21) * (h * p.spread * 0.39 * sign);
        step.y = h * (0.203 + 0.073 * r());
        leaders.push_back(wood.limb(arm.at(0.97), step, p.radius * 0.53, 9, 8, 1, -0.06, 0.81));
      }
    }
  }
}

// The roots of a bald cypress send up knees in small groups.
void Tree::growKnees() {
  for (int i = 0; i < 14; i++) {
    const double a = 2 * PI * i / 14 + r() * 0.21;
    const V3 origin = radial(a) * (p.radius * (2.2 + 2.8 * wood.random()));
    const double size = p.radius * (0.57 + 1.47 * wood.random());
    const V3 step{0.08 * r(), size, 0.08 * r()};
    wood.limb(origin, step, p.radius * 0.24, 7, 8, 1, 0, 0, false, Landing::up);
  }
}

void Tree::growCrown() {
  Branches branches(grower, trunk, leaders, stem_angles, response, lateral_height);
  const auto& storeys = branches.storeys();
  if (kind.joshua || (kind.crown && kind.crown->tuft)) leaves.rosette(trunk.at(1), 0, 0);
  std::optional<Scaffold> scaffold;
  if (kind.leaders) scaffold.emplace(grower, trunk);
  const double offset = r() * PI;
  const bool is_bare = kind.crown && !kind.crown->draw.empty();
  if (is_bare) growBareCrown(grower, trunk, leaders);
  const int count = is_bare ? 0 : int(p.branches);
  for (int i = 0; i < count; i++) {
    const double rank = std::fmod(i * 0.754877666, 1);  // another order than that around the trunk
    const double u = (i + 0.5 + r() * 0.32) / p.branches;
    double a = !storeys.empty() ? storeys[size_t(i)].angle + offset + r() * 0.22 : i * 2.39996 + offset + r() * 0.44;
    if (kind.has_canes) {
      growCane(grower, trunk, i, a);
      continue;
    }
    std::optional<Scaffold::Fork> fork;
    if (scaffold) {
      fork = scaffold->branch(i, a);
      a = fork->direction;
    }
    if (!kind.bush && !kind.palm && p.habit == "pollarded") growPollard(grower, trunk, a, u);
    else if (kind.palm && ((p.habit == "pollarded" && i % 3 != 0) || (p.habit == "pruned" && u < 0.28))) continue;
    else if (!kind.bush && isBroken(p.habit, u, a, rank)) growStump(grower, trunk, a, u);
    else if (kind.bush) growShrubStem(grower, trunk, i, a);
    else if (kind.coast) growMontereyBranch(grower, trunk, a, u);
    else if (kind.quiver || kind.joshua || kind.dragon) growRosetteArm(grower, trunk, a, u);
    else if (kind.crown && kind.crown->tuft) growOffset(grower, trunk, i, a, u);
    else if (kind.norfolk || kind.parana || kind.puzzle) growAraucaria(grower, trunk, i, offset, u);
    else if (kind.feather && kind.feather->has("frond")) growTreeFern(grower, leaders, i, a);
    else if (kind.palm || kind.feather) growFrond(grower, trunk, leaders, i, a, u, lateral_height);
    else branches.grow(i, u, a, fork);
  }
  branches.growTip();
  leaves.openShoots();
  const Row* flower = leaves.blossoms;
  if (!flower) return;
  const auto onBark = [&](double share) {
    return [this, share](double t) { return share * taperRadius(p.radius, t, 0, 0.027); };
  };
  if (const double heads = flower->number("apex"))
    for (const Limb& leader : leaders)
      leaves.heads(leader, heads, flower->number("apexAt.0", 0.93), flower->number("apexAt.1", 0.965), leader[0],
                   onBark(0.8));
  if (const double heads = flower->number("trunk")) leaves.heads(trunk, heads, 0.03, 0.62, trunk[0], onBark(0.94));
}

// The fruit of the cannonball tree hang from its trunk. Their stalks stay when the leaves are thinned out.
void Tree::growCannonballs() {
  const int stalks = 30;
  for (int i = 0; i < stalks; i++) {
    const double angle = i * 2.4;
    const Node foot = trunk.at(0.15 + 0.49 * (i + 0.5) / stalks);
    V3 step = radial(angle) * (p.radius * (1.52 + 0.14 * (i % 3)));
    step.y = -p.radius * (0.71 + 0.76 * (i % 4));
    const V3 tip = wood.limb(foot, step, p.radius * 0.062, 6, 4, 1, 0.22, 0.76).end();
    if (i * 17 % stalks >= p.density * 24) continue;
    for (int plane = 0; plane < (isTreeMesh(p) ? 1 : 2); plane++)
      leaves.blade(tip, {0, -1, 0}, radial(angle + plane * PI / 2), p.radius * (0.692 + 0.118 * leaves.j()), foot, 1.1, 0.49, true);
  }
}

// Counts leaves in a coarse grid and darkens whatever lies below and inside of them.
void Tree::shade() {
  constexpr size_t N = 48, layer = N * N;
  const double h = p.height;
  std::vector<float> grid(N * N * N);
  const auto cell = [&](double v, double shift) { return size_t(clamp(std::floor((v / h + shift) * N / 1.7), 0, N - 1)); };
  const auto index = [&](const V3& at) { return cell(at.x, 0.85) + N * cell(at.z, 0.85) + layer * cell(at.y, 0.08); };
  const uint32_t stride = leaves.cornersPerLeaf();
  const double size = leaves.adult_gum_length ? *leaves.adult_gum_length / leaves.scale : p.leaf_size;
  for (uint32_t i = 0; i < leaves.batch.count; i += stride) {
    float& here = grid[index(leaves.batch.mesh.position(i))];
    here = float(here + size * size * 0.48);
  }
  for (size_t y = N - 1; y-- > 0;)
    for (size_t z = 1; z < N - 1; z++)
      for (size_t x = 1; x < N - 1; x++) {
        const size_t i = x + z * N + y * layer, above = i + layer;
        grid[i] = float(grid[i] + 0.86 * (grid[above] * 0.4 + 0.15 * (double(grid[above - 1]) + grid[above + 1] + grid[above - N] + grid[above + N])));
      }
  if (isTreeMesh(p)) modelOuterLeaves(p, leaves);
  wood.peel();
  wood.growArmour();
  wood.growPrickles();
  const std::vector<Cap> caps = wood.closeTips();
  for (Mesh* mesh : {&wood.batch.mesh, &leaves.batch.mesh})
    for (size_t i = 0; i < mesh->corners(); i++) {
      const double open = 0.18 + 0.82 * std::exp(-grid[index(mesh->position(i))] * 1.28);
      mesh->setColour(i, mesh->colour(i) * (kind.is_woody ? 0.48 + 0.52 * open : open));
    }
  // Fresh wood shows at the closed ends. Open ones have colours of their own, and only get some of their light back.
  Mesh& mesh = wood.batch.mesh;
  for (const Cap& cap : caps)
    for (uint32_t i = cap.first; i <= cap.first + uint32_t(cap.sides + cap.is_cut); i++)
      mesh.setColour(i, cap.is_cut ? V3{0.45, 0.45, 0.45} + mesh.colour(i) * 0.55 : mesh.colour(i) * 0.42 + V3{1.35, 1.05, 0.72} * 0.58);
  // Fruit hang from the bark itself, not from the moss or snow on it.
  if (const Row* fruit = treeFruit(p)) growFruit(leaves.batch, p, *fruit, wood);
  deposit(p, mesh, false, caps);
  deposit(p, leaves.batch.mesh, true);
}

Plant Tree::grow() {
  growTrunk();
  if (p.habit == "uprooted") growUprootedPlate();
  growRoots();
  growStilts();
  growStems();
  if (kind.bald) growKnees();
  growCrown();
  if (leaves.is_fruit && p.species == "Cannonball Tree") growCannonballs();
  shade();
  Plant plant(2);
  plant[0].mesh = std::move(wood.batch).geometry();
  plant[1].mesh = std::move(leaves.batch).geometry();
  plant[1].is_leaf = true;
  if (p.habit == "uprooted")
    for (Part& part : plant) topple(p, part.mesh);
  if (Mesh cut = takeCorners(plant[0].mesh, wood.cut_corners); cut.corners()) plant.push_back({std::move(cut), {}});
  return plant;
}

}  // namespace

Plant growTree(const Recipe& recipe) {
  if (!recipe.resolution) return Tree(recipe).grow();
  auto pictures = std::async(threadsPerPlant() > 1 ? std::launch::async : std::launch::deferred, [&] { return paintTree(recipe); });
  Plant plant = Tree(recipe).grow();
  TreeMaps maps = pictures.get();
  plant[0].maps = std::move(maps.bark);
  plant[1].maps = std::move(maps.leaves);
  if (plant.size() > 2) plant[2].maps = std::move(maps.cut);
  return plant;
}

}  // namespace treegen
