// Vetch, ground ivy, dead-nettle, mullein and teasel. Ported from plants/countries/uk-spires.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

struct Spires {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;

  bool ivy = s.is("form", "groundIvy"), pea = s.is("form", "vetch");
  bool spike = s.is("form", "mullein"), burr = s.is("form", "teasel");
  bool mint = ivy || s.is("form", "deadNettle");
  bool sparse = p.variant == "sparse", wind = p.variant == "windswept";
  bool dry = p.variant == "dry", buds = p.variant == "buds";
  double fade = dry ? .92 : p.variant == "faded" ? .49 : 0;
  Colour leaf = Colour(p.leaf).lerp(Colour("#af894d"), fade);
  Colour tips = Colour(p.tips).lerp(Colour("#d0a56d"), fade);
  Colour core = Colour(s.text("core"));
  double length = s.number("bladeLength"), width = s.number("bladeWidth"), size = s.number("size");
  int count = int(s.number("count"));

  // Keep projected stems at least one texel wide on small cards.
  double minimum = p.isCloseup() ? 0 : 2.4 * p.spread / p.resolution;
  double girth = max(minimum, ivy ? .011 : spike ? .009 : pea ? .004 : .006);

  void vetchLeaf(const V3& node, double angle, double scale, const Colour& colour);
  void axil(const V3& node, double angle, double r);
  void mullein(const V3& base, double angle);
  void teasel(const V3& base, double angle, double r);
  void pairedLeaves(const V3& node, double angle, double scale, const Colour& colour, double t, int level);
  void stem(double angle, double spread, double height);
};

// The tendril curls beyond the last pair of leaflets.
void Spires::vetchLeaf(const V3& node, double angle, double scale, const Colour& colour) {
  const double len = length * scale;
  const V3 end = beside(node, angle, len, .54 * len);
  draw.tube(node, end, max(.002, minimum), max(.001, minimum * .76), colour, 4);
  for (int i = 1; i <= 5; ++i) {
    const V3 base = node.lerp(end, i / 5.6);
    for (int sign : {-1, 1})
      draw.blade(base, up, ray(angle + sign * (1.19 - .085 * i)), .29 * len, width * scale, .16 * len, .005,
                 colour, {.shape = .51, .flare = .33, .rows = 5, .cols = 2});
  }
  V3 last = end;
  for (int i = 1; i <= 14; ++i) {
    const double t = i / 14.0;
    const V3 tip = beside(end, angle, len * (.28 * t + .1 * sin(8 * t)), len * (.31 * t + .1 * (1 - cos(8 * t))));
    draw.tube(last, tip, .001, .0008, colour, 3);
    last = tip;
  }
}

void Spires::axil(const V3& node, double angle, double r) {
  const V3 dir = ray(angle);
  const V3 mouth = beside(node, angle, (ivy ? .91 : .58) * r, (pea ? .61 : .73) * r);
  draw.tube(node, mouth, .084 * r, .177 * r, dry || buds || pea ? leaf : tips);
  if (dry && pea) {
    const V3 pod = beside(mouth, angle, r, -.33 * r);
    draw.bead(pod, (pod - mouth).normalized(), .19 * r, 1.11 * r, leaf * .26);
  } else if (dry || buds) {
    draw.bead(mouth, dir, .19 * r, .31 * r, buds ? leaf.lerp(tips, .24) : leaf);
  } else if (pea) {
    draw.blade(mouth, dir, up, .81 * r, .45 * r, .13 * r, -.12 * r, tips,
               {.panel = 1, .notch = .09, .shape = .51, .fold = .31, .flare = .6, .ripple = .11, .tip_colour = core});
    draw.bead(mouth + dir * (.28 * r), dir, .13 * r, .31 * r, core);
    for (int sign : {-1, 1})
      draw.blade(mouth, up, ray(angle + sign * .24), .68 * r, .19 * r, .18 * r, .11 * r, core,
                 {.panel = 1, .torsion = sign * 1.23, .tip_colour = core * 1.35});
  } else {
    // The arched hood dominates in dead-nettle, the broad lobed lower lip in ground ivy.
    draw.blade(mouth, up, dir, .54 * r, .23 * r, .08 * r, (ivy ? .11 : .28) * r, tips,
               {.panel = 1, .shape = .44, .fold = -.67, .flare = .53, .ripple = .08, .cols = 6});
    for (int j : {-1, 0, 1})
      draw.blade(mouth, up, ray(angle + j * .76), (j ? .41 : .59) * r, (ivy && !j ? .27 : .13) * r,
                 -.22 * r, -.043 * r, ivy ? core : tips,
                 {.panel = 1, .shape = .45, .flare = .4, .rows = 6, .tip_colour = tips});
    draw.bead(mouth, dir, .143 * r, .17 * r, ivy ? core : tips * .69, 6, 4);
    for (int sign : {-1, 1}) {
      if (ivy) {
        draw.blade(mouth, up, ray(angle + sign * .18), .38 * r, .037 * r, -.16 * r, 0, core,
                   {.panel = 1, .rows = 3, .cols = 2});
      } else {
        const V3 anther = beside(mouth, angle + sign * .23, .33 * r, .19 * r);
        draw.tube(mouth, anther, .028 * r, .019 * r, tips, 4);
        draw.bead(anther, dir, .046 * r, .085 * r, core, 5, 3);
      }
    }
  }
}

void Spires::mullein(const V3& base, double angle) {
  draw.tube(base, base + up * .31, .014, .007, leaf, 9);
  for (int i = 0; i < 160; ++i) {
    const double t = i / 160.0;
    const V3 dir = ray(angle + i * turn);
    const double r = size * (1 - .48 * pow(t, 5));
    const V3 bud = base + dir * (1.18 * r) + up * (.31 * t);
    // Draw the same random numbers at each stage so later stems stay rooted in place.
    const bool opening = t > .23 && t < .69 && (i % 7 == 0 || random() < .24);
    const Colour shade = leaf * (.74 + random() * .58);
    draw.bead(bud, up, .51 * r, .78 * r, shade, 6, 4);
    if (!opening || buds || dry) {
      draw.blade(bud, up, dir, .54 * r, .38 * r, r, -.18 * r, leaf, {.rows = 4, .cols = 2});
      continue;
    }
    const V3 axis = (dir + up * .37).normalized();
    const Frame around(axis);
    const V3 centre = bud + axis * (.48 * r);
    for (int j = 0; j < count; ++j) {
      const V3 petal = around(j * 2 * PI / count);
      draw.blade(centre, axis, petal, r, .53 * r, .33 * r, -.08 * r, tips,
                 {.panel = 1, .shape = .46, .rows = 6});
      draw.bead(centre + petal * (.21 * r) + axis * (.24 * r), axis, .068 * r, .17 * r, core, 4, 3);
    }
    draw.bead(centre, axis, .24 * r, .31 * r, core, 5, 3);
  }
}

void Spires::teasel(const V3& base, double angle, double r) {
  const V3 centre = base + up * (1.93 * r);
  const Colour husk = dry ? leaf : leaf.lerp(core, buds ? .23 : .67);
  draw.bead(centre, up, r, 2 * r, husk, 13, 10);
  for (int j = 0; j < count; ++j)
    draw.blade(base, up, ray(angle + j * turn), (2.46 + .62 * sin(j)) * r, .151 * r, (3.2 + 1.55 * cos(j)) * r,
               -1.09 * r, leaf * 1.27, {.flare = -.81, .cols = 2});
  for (int i = 0; i < 480; ++i) {
    const double t = i / 240.0 - 1;
    const V3 dir = ray(angle + i * turn);
    const V3 point = centre + dir * (.91 * r * sqrt(1 - t * t)) + up * (1.92 * r * t);
    draw.blade(point, up, dir, (.46 - .21 * t * t + .08 * sin(19 * i)) * r, .059 * r, (.22 + .45 * t) * r,
               0, husk * (1.54 + .46 * sin(i)), {.flare = -1.5, .rows = 3, .cols = 1});
    if (!dry && !buds && abs(t + .043 * sin(i)) < .28)
      draw.bead(point + dir * (.31 * r), dir, .132 * r, .31 * r, tips * (1 + .32 * sin(i)), 4, 3);
  }
}

void Spires::pairedLeaves(const V3& node, double angle, double scale, const Colour& colour, double t, int level) {
  const double len = length * scale;
  for (double a : {angle, angle + PI}) {
    const V3 dir = ray(a);
    const V3 foot = burr ? node : beside(node, a, len * .32, len * (ivy ? .22 : .09));
    if (!burr) draw.tube(node, foot, girth * .62, girth * .45, leaf, 4);
    const double rise = max(-foot.y * .86, len * (.29 * t - .21 + .24 * (random() - .5)));
    if (ivy) {
      // Loft back to the petiole to put the notch between the basal lobes.
      draw.blade(beside(foot, a, len, rise), up, -dir, 1.25 * len, width * scale, -rise, .12 * len, colour,
                 {.notch = .2, .serration = .12, .shape = .41, .flare = .67, .ripple = .09, .rows = 16, .cols = 6});
    } else {
      const double torsion = .78 * (random() - .5);
      draw.blade(foot, up, dir, len, width * scale, rise, .17 * len, colour,
                 {.serration = .17, .fold = burr ? .4 : .18, .flare = burr ? -.26 : -.77,
                  .ripple = .11, .rows = 18, .torsion = torsion});
    }
    if (burr && (level == 6 || (level == 5 && !sparse))) {
      const V3 bend = beside(node, a, p.spread * .36, .108);
      const double reach = p.spread * (.13 + random() * .13);
      const double lift = .145 + random() * .1;
      const V3 end = beside(bend, a, reach, lift);
      const double radius = max(minimum, .0034);
      draw.tube(node, bend, radius * 1.24, radius, leaf);
      draw.tube(bend, end, radius, radius, leaf);
      for (int sign : {-1, 1})
        draw.blade(bend, up, ray(a + sign * 1.44), len * .53, .013, .043, .02, colour, {.serration = .15});
      teasel(end, a, size * .79);
    }
  }
}

void Spires::stem(double angle, double spread, double height) {
  const int nodes = spike ? 24 : burr ? 9 : 8;
  const auto at = [&](double t) {
    const double reach = spike || burr ? .19 : ivy ? .09 + .57 * min(1.0, 2 * t) : .24 + .39 * t;
    V3 point = beside(ray(angle, spread * reach), angle + PI / 2, (pea ? .064 : .018) * sin(PI * t * 2),
                      height * (ivy ? max(.1 * t, t * t) : t));
    point.x += p.lean * point.y + (wind ? .1 * t * t : 0);
    return point;
  };

  V3 last = at(0);
  for (int j = 1; j <= nodes; ++j) {
    const double t = double(j) / nodes;
    const double level = spike ? max(.007 * j, (j - 8) / 16.0) : burr ? pow(t, 1.43) : t;
    const V3 node = at(level);
    draw.tube(last, node, girth, girth, leaf, mint ? 4 : 6);
    const double a = angle + j * (burr || mint ? PI / 2 : turn) + .36 * random() + (ivy ? PI / 5 : 0);
    const Colour colour = leaf * (.83 + .39 * random());
    if (burr)
      for (int k = 1; k < 13; ++k)
        draw.blade(last.lerp(node, k / 13.0), up, ray(a + k * turn), .01, .0019, -.005, 0, colour,
                   {.flare = -1.5, .rows = 2, .cols = 2});
    last = node;
    if (spike) {
      const double len = length * (1 - .72 * t) * (.91 + .21 * random());
      if (!sparse || j % 3)
        draw.blade(node, up, ray(a), len * (1 - .55 * t), width * (1 - .75 * t), len * (.09 + .89 * t),
                   .17 * len, colour, {.shape = .56, .fold = .34, .ripple = .16, .rows = 14, .cols = 6});
      continue;
    }
    if (burr && j == nodes) continue;
    const double scale = (1.11 - .59 * t * t) * (.89 + random() * .21);
    if (pea) vetchLeaf(node, a, scale, colour);
    else pairedLeaves(node, a, scale, colour, t, j);

    if (!burr && j >= 5 && j < nodes) {
      for (int k = 0; k < count; ++k) {
        const double b = ivy ? angle + .71 * (k - 1) + .39 * cos(a)
                             : pea ? a + (k ? .84 : -.84) : a + (k + .25) * 2 * PI / count;
        const double r = size * (.87 + random() * .23);
        axil(node, b, r);
      }
    }
  }
  if (spike) mullein(last, angle);
  if (burr) teasel(last, angle, size);
}

}  // namespace

void drawUkSpires(const Recipe& p, const Row& s, Sink& sink, Random& random, bool /*is_picture*/) {
  Spires plant{p, s, random, Surfaces(sink, p)};
  const double density = p.density * (plant.sparse ? .5 : p.variant == "peak" ? 1.55 : 1);
  const int stems = density ? std::max(1, int(rounded(s.number("stems") * density))) : 0;
  const double phase = random() * 2 * PI;
  for (int i = 0; i < stems; ++i) {
    const double angle = phase + i * turn + random() * .26;
    const double spread = std::sqrt(double(i) / stems) * p.spread * (plant.wind ? .87 : 1);
    const double height = s.number("stature") * (1 - random() * p.variation * (i ? .56 : .07));
    plant.stem(angle, spread, height);
  }
}

}  // namespace treegen
