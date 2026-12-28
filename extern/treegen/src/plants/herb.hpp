// What the parts of a herb have in common: its species, its colours and the brush. Herbs are described with lengths in
// metres at their usual height, and are drawn at any other by scaling the whole plant.
#pragma once
#include "plants/directions.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {

// How the stems of a patch stand. Level lengths are shares of its width, the others shares of the stem below its
// flowers.
struct Habit {
  double root, splay;       // where a stem starts, and how far it leans out
  double low, high;         // between which its leaves grow
  double taper, variation;  // how much smaller the last leaves are, and how much stems differ in height
  int side_nodes;           // leaves on a branch
  double side_scale;        // and their size
};

// What tables::cover knows about a herb. What a species does not have is zero or empty.
struct HerbRow {
  explicit HerbRow(const Row& cover);
  std::string_view head, shape, arrangement;   // of its flowers and leaves
  std::string_view tuft, understory;          // plants with a drawing function of their own
  double height, spread;
  double stems;
  int nodes, whorl;             // leaves along a stem, and how many share a place
  double length, width, girth;  // of a leaf, and of the stem
  int basal;                    // leaves at the ground
  double basal_scale;
  int branches;
  double reach;          // of the branches
  double radius, spike;  // of a head, and which share of the stem is covered with flowers
  int florets, rays, petals, cluster;
  double floret_radius, satellite, ray_width;
  std::optional<double> drop;  // how far petals hang down
  int divided, leaflets;
  bool is_bushy, is_clasping, is_perfoliate, is_jointed, is_spotted, is_arched, is_threelobed;
  std::string_view stem_colour;
  bool has_habit;  // of its own, instead of the usual one
  Habit habit;
};

// A straight piece of stem, of which only a part may be covered with leaves.
struct Stalk {
  V3 start, end;
  double from = 0, reach = 1;
  V3 at(double t) const { return start.lerp(end, from + reach * t); }
};

struct Herb {
  Herb(const Recipe& recipe, Sink& sink, Random& random, bool is_picture);

  void twig(const V3& from, const V3& to, double radius, const Colour& colour) {
    draw.tube(from, to, radius, radius * 0.74, colour, 4);
  }
  void twig(const V3& from, const V3& to, double radius) { twig(from, to, radius, leaf); }
  // Florets of a blazing star. They fan out from inside their cup, and their thin styles reach beyond its rim.
  void fan(const V3& hub, double angle, int florets);
  // A flat flower with a few petals around a centre.
  void flower(const V3& at, const V3& axis, double radius, int petals, const Colour& colour);
  void flower(const V3& at, const V3& axis, double radius, int petals) { flower(at, axis, radius, petals, tips); }

  const Recipe& p;
  const HerbRow s;
  Random& random;
  const bool is_picture;
  const bool has_buds;  // that are all still closed
  const int count;      // of stems
  Colour leaf, tips, core;
  double phase;   // the angle at which the first stem stands
  Recipe scaled;  // what the brush goes by
  Surfaces draw;
};

// Leaves at `nodes` places along a stalk, or all from its foot.
void drawLeaves(Herb& herb, const Stalk& stalk, int nodes, double angle, double scale,
                bool is_basal);  // herb_leaves.cpp

// A head that ends a stem or a branch.
void drawHead(Herb& herb, const V3& at, double radius);  // herb_heads.cpp
// Flowers along the upper part of a stem. False if the species has others.
bool drawInflorescence(Herb& herb, const Stalk& stem, double angle);  // herb_spikes.cpp
// A whole stem of a plant that covers the floor of a forest. False if the species is none of those.
bool drawForestHerb(Herb& herb, const V3& base, const V3& end, double angle, int index);  // herb_woodland.cpp
void drawUnderstory(Herb& herb);                                                          // herb_understory.cpp
void drawTuft(Herb& herb);  // herb_tufts.cpp: grasses and sedges

}  // namespace treegen
