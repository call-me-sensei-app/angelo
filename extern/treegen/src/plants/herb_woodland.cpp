// Herbs of the forest floor that stand in patches: `woodland` in plants/herb.js.
#include "plants/herb.hpp"

namespace treegen {

using std::abs, std::cos, std::pow, std::sin;

namespace {

void drawStrawberry(Herb& h, const Stalk& stem, double a, int i) {
  const V3 base = stem.start, axis = (ray(a) * 0.36 + up).normalized();
  if (i) {
    // Low, reddish runners join the young plants to the first.
    const Colour runner("#994f37");
    V3 joint = base * 0.5 + ray(a + 1.57) * 0.021;
    joint.y = 0.013;
    h.twig({}, joint, 0.0018, runner);
    h.twig(joint, base, 0.0017, runner);
  }
  for (const double sign : {-1.0, 1.0}) {
    const double angle = a + sign * 1.39;
    const V3 at = stem.at(0.55 + 0.2 * h.random()) + ray(angle) * 0.054;
    h.twig(base, at, 0.0017);
    for (const double side : {-1.12, 0.0, 1.12})
      h.draw.blade(at, up, ray(angle + side), 0.049, 0.016, 0.012, 0.007, h.leaf,
                   {.serration = 0.32, .flare = 0.72, .rows = 16});
  }
  const V3 at = stem.at(0.57 + 0.09 * h.random());
  h.twig(base, at, 0.0012);
  h.flower(at, axis, 0.011, 5);
}

// Two leaves on curved stalks, and a flower that lies on the ground between them.
void drawGinger(Herb& h, const Stalk& stem, double a, int i) {
  const V3 base = stem.start, axis = (ray(a) * 0.36 + up).normalized();
  if (i) h.twig({}, base, 0.0013);
  for (const double sign : {-1.0, 1.0}) {
    const V3 out = ray(a + sign * 1.39);
    const double rise = 0.157 - 0.012 * i - 0.006 * h.random();
    V3 last = base;
    for (int k = 1; k <= 10; k++) {
      const double t = k / 10.0;
      const V3 next = base + out * (0.047 * t * t) + up * (rise * t * (1.58 - 0.58 * t));
      h.draw.tube(last, next, 0.0018, 0.0018, h.leaf, 6);
      last = next;
    }
    h.draw.fanLeaf(last, out, h.leaf * (0.82 + 0.26 * h.random()));
  }
  const V3 at = stem.at(0.07), lip = at + axis * 0.008;
  h.twig(base, at, 0.0012);
  h.draw.bead(at, axis, 0.009, 0.01, h.tips);
  const Frame around(axis);
  for (int k = 0; k < 3; k++) h.draw.blade(lip, axis, around(k * 2.094), 0.014, 0.006, 0.004, 0.004, h.tips);
}

}  // namespace

bool drawForestHerb(Herb& h, const V3& base, const V3& end, double a, int i) {
  const std::string_view head = h.s.head;
  const Stalk stem{base, end};
  if (head == "strawberry") drawStrawberry(h, stem, a, i);
  else if (head == "ginger") drawGinger(h, stem, a, i);
  else return false;
  return true;
}

}  // namespace treegen
