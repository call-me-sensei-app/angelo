// The seed heads of grasses. Ported from `seedHeads` and `seedHead` in plants/seed-heads.js.
#pragma once
#include "maths.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {

// How long something is, and half of its width. In metres.
struct Sliver {
  double length = 0, width = 0;
};

// Every head is a curved axis with branches at its nodes, and spikelets along each branch. This is what tells one from
// another. Its parts are shares of the length of the head. Spikelets, awns and hairs have the same size on any plant.
struct SeedHead {
  explicit SeedHead(const Row& row);

  int nodes, whorl;            // where it branches, and into how many
  double first, last;          // the part of the axis that has branches
  double reach, taper;         // length of the lowest branches, and how much of it is lost by the top
  std::string_view shape;      // empty for a cone
  double open, close;          // angle of the branches to the axis at the bottom and the top
  double sag, nod;             // how much the branches and the axis bend down
  double one_sided;            // pulls all branches to the side that the head leans to
  int grains;                  // spikelets of a branch
  double from;                 // where on it they start
  double twig;                 // stalk of a spikelet, as a share of the branch
  double ranks, comb;          // spikelets in rows close to the branch, or all below it
  double hang, loose;          // pulls the spikelets down, and scatters them
  Sliver spikelet;
  int scales;                  // a flat spikelet of so many pairs of scales
  bool is_solid, is_heart, is_alternate;
  int bends;                   // of a branch, if it is known
  int awns;                    // of a spikelet, bent once at most
  Sliver awn;
  double knee, flare, stream;
  std::string_view awn_colour;
  int hairs;                   // silky ones around a spikelet
  Sliver hair;
  int burr;                    // bracts of a round head that the wind rolls along
  double cylinder;             // radius of a dense head, in metres
  int rows, bristles;
  Sliver bristle;
  double core;
  std::optional<double> scale;
  bool is_stout;
  double line;                 // half the width of the thinnest parts, in metres
  double pale, dark, glow;     // seeds closer to cream, in the shade, and the light that silk holds
  // Where the heads stand on the plant.
  double heads, lean, sweep, low, high;
  std::optional<double> length;
  double green;                // mixes the colour of the leaves into that of the seeds
  int leaves;                  // on the stem of the head
};

// Where one of them grows, on a plant one unit high.
struct HeadPlace {
  V3 base, axis, side;
  double length;
  double height;  // of the plant, in metres
  Colour colour, stem;
  double line;    // the least half width of a stroke that can be seen in the picture, or none in a model
};

void drawSeedHead(Surfaces& draw, const SeedHead& o, const HeadPlace& place, double variation, Random& random);

}  // namespace treegen
