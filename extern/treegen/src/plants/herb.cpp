// Herbs drawn stem by stem from what is known about their species. Ported from plants/herb.js, without its seasons:
// all plants are in full flower.
#include "plants/herb.hpp"

#include "plants/flowers.hpp"

namespace treegen {

using std::sqrt;

HerbRow::HerbRow(const Row& cover)
    : head(cover.text("head")),
      shape(cover.text("shape")),
      arrangement(cover.text("arrangement")),
      tuft(cover.text("tuft")),
      understory(cover.text("understory")),
      height(cover.number("height")),
      spread(cover.number("spread")),
      stems(cover.number("stems", cover.number("count"))),
      nodes(int(cover.number("nodes"))),
      whorl(int(cover.number("whorl", 1))),
      length(cover.number("length")),
      width(cover.number("width")),
      girth(cover.number("girth", 0.003)),
      basal(int(cover.number("basal"))),
      basal_scale(cover.number("basalScale", 1.7)),
      branches(int(cover.number("branches"))),
      reach(cover.number("reach")),
      radius(cover.number("radius")),
      spike(cover.number("spike")),
      florets(int(cover.number("florets"))),
      rays(int(cover.number("rays"))),
      petals(int(cover.number("petals"))),
      cluster(int(cover.number("cluster"))),
      floret_radius(cover.number("floretRadius")),
      satellite(cover.number("satellite")),
      ray_width(cover.number("rayWidth")),
      drop(cover.maybe("drop")),
      divided(int(cover.number("divided"))),
      leaflets(int(cover.number("leaflets"))),
      is_bushy(cover.is("branching", "bushy")),
      is_clasping(cover.has("clasp")),
      is_perfoliate(cover.has("perfoliate")),
      is_jointed(cover.has("jointed")),
      is_spotted(cover.has("spots")),
      is_arched(cover.has("arch")),
      is_threelobed(cover.has("trilobe")),
      stem_colour(cover.text("stemColor")),
      has_habit(cover.has("habit.root")),
      habit{cover.number("habit.root", tuft == "low" ? 0.5 : tuft.empty() ? 0.13 : 0.22),
            cover.number("habit.splay", is_spotted ? 0.34 : 0.22),
            cover.number("habit.low", 0.09),
            cover.number("habit.high", 0.95),
            cover.number("habit.taper", 0.18),
            cover.number("habit.variation", 0.16),
            int(cover.number("habit.sideNodes", 8)),
            cover.number("habit.sideScale", 0.82)} {}

Herb::Herb(const Recipe& recipe, Sink& sink, Random& random, bool is_picture)
    : p(recipe),
      s(tables::cover(recipe.species)),
      random(random),
      is_picture(is_picture),
      has_buds(recipe.variant == "buds"),
      count(int(rounded(s.stems * recipe.density *
                        (recipe.variant == "sparse" ? 0.55
                         : recipe.variant == "peak" ? 1.3
                                                    : 1)))),
      leaf(recipe.leaf),
      tips(recipe.tips),
      core(tables::cover(recipe.species).text("core")),
      phase(random() * 6.28),
      scaled(recipe),
      draw(sink, scaled) {
  scaled.height = recipe.height / s.height;
  if (recipe.variant == "dry" || recipe.variant == "faded") {
    leaf = leaf.lerp(Colour("#b99452"), 0.75);
    tips = tips.lerp(Colour("#dec194"), 0.6);
  }
}

void Herb::fan(const V3& hub, double angle, int florets) {
  const double radius = s.floret_radius;
  for (int i = 0; i < florets; i++) {
    const V3 out = ray(angle + i * turn + 0.35 * random());
    const double r = sqrt((i + 0.5) / florets);
    const V3 root = hub + out * (0.22 * radius * r);
    const V3 mouth = root + out * (0.62 * radius * r) + up * (radius * (0.85 - 0.52 * r * r + 0.26 * random()));
    V3 tip = mouth + out * (radius * (0.12 + 0.36 * random()) * r);
    tip += up * (radius * (0.24 + 0.55 * random()));
    draw.tube(root, mouth, 0.13 * radius, 0.075 * radius, tips * (0.68 + 0.54 * random()), 3);
    draw.tube(mouth, tip, 0.037 * radius, 0.009 * radius, tips * (1.2 + 0.6 * random()), 3);
  }
}

void Herb::flower(const V3& at, const V3& axis, double radius, int petals, const Colour& colour) {
  const Frame around(axis);
  const BladeStyle style{.panel = 1, .notch = s.head == "phlox" ? 0.21 : 0.0, .shape = 0.48, .flare = 0.64, .rows = 6};
  for (int k = 0; k < petals; k++)
    draw.blade(at, axis, around(k * 2 * PI / petals), radius, radius * 0.43, radius * 0.22, radius * 0.08,
               colour, style);
  draw.bead(at, axis, radius * 0.24, radius * 0.26, core);
}

namespace {

// Whorled Milkweed: thin stems with whorls of needles and loose heads near the top.
void drawWhorledMilkweed(Herb& h) {
  const HerbRow& s = h.s;
  Random& random = h.random;
  for (int i = 0; i < h.count; i++) {
    const double a = h.phase + turn * i;
    const V3 out = ray(a), root = out * (s.spread * 0.36 * sqrt(double(i) / h.count));
    V3 top = root + out * (0.11 * random());
    top.y = s.height * (i ? 0.56 + 0.48 * random() : 1);
    h.twig(root, top, s.girth);
    for (int j = 0; j < s.nodes; j++) {
      const double t = (j + 0.5) / s.nodes;
      const V3 at = root.lerp(top, t);
      for (int k = 0; k < s.whorl; k++) {
        const double length = s.length * (0.6 + 0.5 * random()) * (1 - 0.46 * square(square(t)));
        const double rise = length * (t - 0.5 + 0.42 * random());
        h.draw.blade(at, up, ray(a + j * turn + k * 6.28 / s.whorl), length, s.width / 2, rise, 0.012,
                     h.leaf * (0.74 + 0.55 * random()), {.rows = 6, .cols = 2});
      }
    }
    for (int j = 0; j < (i ? 2 : 3); j++) {
      const V3 at = root.lerp(top, 1 - 0.115 * j);
      const V3 hub = at + ray(a + j * turn) * (j ? 0.043 : 0.006) + up * 0.018;
      h.twig(at, hub, 0.001);
      for (int k = 0; k < s.florets; k++) {
        const double r = sqrt(double(k) / s.florets);
        const V3 floret = hub + ray(turn * k) * (s.radius * r) + up * (0.019 - 0.011 * r * r);
        h.twig(hub, floret, 0.00036);
        h.draw.bead(floret, up, 0.0048, 0.0039, k % 4 ? h.tips : Colour("#d8e4b2"), 5, 3);
      }
    }
  }
}

// A stem with its leaves and whatever it ends in, or one of its branches.
void drawShoot(Herb& h, const V3& start, const V3& end, double a, bool is_branch) {
  const HerbRow& s = h.s;
  const Stalk stem{start, end};
  const double r = s.girth * (!is_branch ? 1 : h.p.species == "Gray-headed Coneflower" ? 0.79 : 0.52);
  h.twig(start, end, r, !s.stem_colour.empty() ? Colour(s.stem_colour) : s.is_spotted ? Colour("#806051") : h.leaf);
  if (s.is_spotted)
    for (int k = 0; k < 90; k++)
      h.draw.bead(stem.at(k / 90.0) + ray(k * turn) * (r * (1 - 0.26 * k / 90)), up, r * 0.46, r * 0.85,
                  Colour("#622447"), 4, 2);

  const bool is_basal = s.arrangement == "basal";
  const Stalk below{start, end, 0, 1 - s.spike};  // the flowers
  if (!is_branch) {
    drawLeaves(h, below, s.nodes, a, 1, is_basal);
    if (s.basal && (!s.spike || s.has_habit)) drawLeaves(h, stem, s.basal, a, s.basal_scale, true);
  } else if (!is_basal) drawLeaves(h, below, s.habit.side_nodes, a, s.habit.side_scale, false);
  if (drawInflorescence(h, stem, a)) return;

  for (int j = 0; j < (is_branch ? 0 : s.branches); j++) {
    const double t = double(j) / s.branches, b = a + j * turn;
    const V3 base = stem.at((s.is_bushy ? 0.31 : 0.49) + t * (s.is_bushy ? 0.58 : 0.4));
    const double drop = s.is_perfoliate ? 0.012 + 0.025 * h.random() : 0.04 + 0.19 * h.random();
    const V3 tip = end + ray(b) * (s.reach * (1 - 0.52 * t)) + up * (-s.height * (1 - t) * drop);
    drawShoot(h, base, tip, b, true);
  }
  drawHead(h, end, s.radius);
  if (s.is_jointed)
    for (int i = 0; i < 5; i++) {
      const V3 tip = end + ray(a + i * turn) * 0.025 + up * (0.012 * std::sin(i * turn));
      h.twig(stem.at(0.94), tip, 0.0015);
      if (i == 0) drawHead(h, tip, s.radius);
      else h.draw.bead(tip, up, 0.005, 0.007, h.leaf);
    }
  if (s.satellite)
    // Short stalks from the last whorl of leaves fill the shoulders of the dome.
    for (int i = 0; i < 3; i++) {
      const V3 tip = end + ray(a + i * turn) * 0.137 + up * (-0.056 - 0.045 * h.random());
      h.twig(stem.at(0.87), tip, 0.0035, Colour("#754557"));
      drawHead(h, tip, s.satellite);
    }
  if (s.head == "ray")
    for (int i = 0; i < (s.cluster ? s.cluster : 3); i++) {
      const V3 tip =
          end + ray(a + i * turn) * (s.cluster ? 0.032 + 0.005 * i : 0.044) + up * (0.044 * (h.random() - 0.6));
      h.twig(stem.at(0.82), tip, 0.0009);
      drawHead(h, tip, s.radius);
    }
}

void drawStems(Herb& h) {
  const HerbRow& s = h.s;
  Random& random = h.random;
  // Plants that creep cover all of their patch.
  const double root = s.head == "strawberry" ? 1.39 : s.head == "ginger" ? 0.79 : s.habit.root;
  for (int i = 0; i < h.count; i++) {
    const double a = i * turn + h.phase + 0.24 * random(), f = sqrt(double(i) / h.count);
    const V3 out = ray(a);
    const double spread = s.height * h.p.spread * f;
    const V3 base = out * (spread * root);
    V3 end = base + out * (spread * s.habit.splay) + up * (s.height * (0.96 - f * s.habit.variation * random()));
    end.x += s.height * (h.p.lean + (h.p.variant == "windswept" ? 0.18 : 0));
    if (s.head == "phlox") {
      // Runners without flowers take root between the shoots that have some.
      const V3 tip = base + out * (0.12 + 0.07 * random()) + up * 0.026;
      h.twig(base, tip, 0.0016);
      drawLeaves(h, {base, tip}, 5, a, 0.89, false);
      end += ray(a + 1.57) * (0.11 * (random() - 0.5));
    }
    if (!drawForestHerb(h, base, end, a, i)) drawShoot(h, base, end, a, false);
  }
}

}  // namespace

void drawHerb(const Recipe& recipe, Sink& sink, Random& random, bool is_picture) {
  Herb herb(recipe, sink, random, is_picture);
  if (!herb.s.tuft.empty()) drawTuft(herb);
  else if (herb.s.head == "milkweed") drawWhorledMilkweed(herb);
  else if (!herb.s.understory.empty()) drawUnderstory(herb);
  else drawStems(herb);
}

}  // namespace treegen
