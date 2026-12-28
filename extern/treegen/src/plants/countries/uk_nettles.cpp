// Woundwort spikes and leafy whorls of the nettle family. Ported from plants/countries/uk-nettles.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::abs, std::cos, std::max, std::pow, std::sin, std::sqrt;

struct Nettles {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  double line;  // Keep the square stem continuous at one texel on distant cards.
  const Frame radial{up};

  const bool hedge = p.species == "Hedge Woundwort", marsh = p.species == "Marsh Woundwort";
  const bool mother = p.species == "Motherwort", gipsy = p.species == "Gipsywort";
  const bool black = p.species == "Black Horehound", spotted = p.species == "Spotted Dead-Nettle";
  const bool spike = hedge || marsh, creeping = spotted || p.species == "Yellow Archangel (Native Form)";
  const bool clustered = mother || black || gipsy;
  const bool dry = p.variant == "dry", buds = p.variant == "buds" || p.variant == "young";
  const double fade = dry ? .94 : p.variant == "faded" ? .42 : 0;
  const double drift = p.variant == "windswept" ? .22 * p.spread : 0;
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const Colour straw{"#b39254"};
  const Colour leaf = Colour(p.leaf).lerp(straw, fade);
  const Colour tips = Colour(p.tips).lerp(Colour("#e4c5af"), fade);
  const Colour mark = Colour(s.text("core")).lerp(straw, fade);
  const Colour pale = Colour("#fff5ee").lerp(straw, fade);
  const Colour stalk = leaf.lerp(Colour(mother || hedge ? "#83394b" : "#a4b85b"), dry ? 0 : .37);
  const Colour calyx = stalk.lerp(mark, black || spike || spotted ? .57 : .14);
  const Colour silver = leaf.lerp(Colour("#ccd7bf"), .71 * (1 - fade));
  const Colour pollen{spotted ? "#ffa92b" : "#f7d480"};

  double vary(double range = .6) { return 1 + (random() - .5) * p.variation * range; }

  // Use the inset leaf and petal panels for the custom sheets.
  void sheet(V3 pos, Colour colour, int i, int j, int cols, int rows, bool petal = false) {
    draw.sink().vertex(pos * p.height, up, (petal ? .764 : .514) + .222 * i / cols, .514 + .222 * j / rows, colour);
    if (i && j) draw.stitch(draw.sink().count - 1, uint32_t(cols));
  }

  void foliage(V3 node, double angle, double scale, double t) {
    const V3 dir = radial(angle), across = dir.cross(up);
    const double length = blade_length * scale, width = blade_width * scale;
    const bool narrow = marsh || gipsy;
    const double petiole = length * (narrow ? .06 : mother ? .65 : black ? .27 : .41) * (1 - .62 * t);
    const V3 base = node + dir * petiole + up * (petiole * (.19 + .36 * t));
    const double slope = .68 * t - .42 + .66 * (random() - .5) - (dry ? .57 : 0);
    const double rise = max(-.89 * base.y, length * slope);
    const Colour colour = leaf * ((.72 + .45 * t) * vary(.74));
    draw.tube(node, base, max(.0018, line * .75), max(.001, line * .54), stalk, 4);
    if (mother) {
      const int lobes = t < .46 ? 2 : t < .93 ? 1 : 0;
      for (int j = -lobes; j <= lobes; ++j) {
        const double f = 1 - .2 * abs(j);
        draw.blade(base, up, radial(angle + j * .47), length * f, width * f, rise * f, length * .15, colour,
                   {.serration = .3, .shape = .68, .flare = -.18, .rows = 12, .torsion = .24 * j});
      }
      return;
    }
    const double twist = (random() - .5) * 1.38;
    const int rows = gipsy ? 16 : marsh ? 26 : 20;
    const double teeth = gipsy ? .64 - .36 * t : marsh || black ? .11 : .18;
    for (int j = 0; j <= rows; ++j) {
      const double v = double(j) / rows;
      const double edge = 1 - teeth * (j % 2);
      const double half = width * (.018 + pow(sin(PI * v), narrow ? .71 : .48) *
                                             (1 + (narrow ? .27 : 1.17) * (.5 - v))) * edge;
      for (int i = 0; i <= 6; ++i) {
        const double x = i / 3.0 - 1;
        const double back = narrow || !j ? 0 : .23 * x * x * pow(1 - v, 4);
        const double curl = (.23 * x + twist * v + (black ? .17 : .07) * sin(34 * v + 4 * x)) * x;
        const V3 pos = base + dir * (length * (v - back)) + up * (rise * v + length * .19 * sin(PI * v) + half * curl)
                       + across * (half * x);
        Colour shade = colour * (.75 + .32 * v + (i == 3 ? .17 : .05 * cos(j * 3)));
        if (spotted && v > .09 && v < .88 && abs(x) < .31 + .12 * sin(27 * v)) shade = shade.lerp(silver, .84);
        sheet(pos, shade, i, j, 6, rows);
      }
    }
  }

  void flowerLip(V3 mouth, double angle, double r, int pattern) {
    const V3 dir = radial(angle), across = dir.cross(up);
    const double hood = creeping ? .48 : gipsy ? .13 : .26;
    draw.blade(mouth, up, dir, .54 * r, .27 * r, hood * r * .41, hood * r * .83, tips,
               {.panel = 1, .shape = .37, .fold = -.86, .flare = .49, .ripple = .05,
                .rows = clustered ? 6 : 8, .cols = clustered ? 4 : 6});
    for (int sign : {-1, 1}) {
      draw.blade(mouth, up, radial(angle + sign * .83), .34 * r, .119 * r, -.08 * r, .02 * r, tips,
                 {.panel = 1, .shape = .43, .rows = 3, .cols = 2});
      for (int k = 0; k < (gipsy ? 1 : 2); ++k) {
        const V3 anther = mouth + dir * ((gipsy ? .62 : .43 - .13 * k) * r) + up * (hood * r * .61)
                          + across * (sign * (.058 + .056 * k) * r);
        draw.tube(mouth, anther, .021 * r, .012 * r, pale, 3);
        draw.bead(anther, dir, .037 * r, .056 * r, pollen, clustered ? 3 : 4, 2);
      }
    }
    // The flared landing lip ends in a notch in Ballota and L. maculatum.
    const int rows = clustered ? 5 : 8, cols = clustered ? 4 : 8;
    const Colour shade = spotted ? pale : tips, ink = spike ? pale : mark;
    for (int j = 0; j <= rows; ++j) {
      const double v = double(j) / rows;
      for (int i = 0; i <= cols; ++i) {
        const double x = 2.0 * i / cols - 1;
        const double notch = (spotted || black) && x == 0 ? .14 * pow(v, 5) : 0;
        const double rise = r * (gipsy ? -.29 * v : -.53 * v + .11 * pow(v, 3) + .04 * x * x);
        const V3 pos = mouth + dir * (r * (.59 * v - notch)) + up * rise
                       + across * (x * r * (.12 + .21 * v) * (.52 + .57 * pow(sin(PI * v), .38)));
        const bool streak = creeping && !spotted && i % 2 && v < .77;
        const bool dot = gipsy ? x == 0 && j == 3
                               : v > .09 && v < .81 && sin(13 * i + j * 3 + pattern) * cos(i * 4 + j) > .35;
        const double pigment = streak || dot ? 1 : spotted && j < 6 ? .26 : 0;
        sheet(pos, shade.lerp(ink, pigment), i, j, cols, rows, true);
      }
    }
  }

  void whorl(V3 node, double angle, double scale, double level) {
    const double size = max(s.number("size"), 1.48 * line) * scale;
    const int number = int(rounded(s.number("count") * (1 - .36 * pow(level, 3))));
    for (int j = 0; j < number; ++j) {
      const double a = angle + PI / 2 + 2 * PI * (j + .36 * random()) / number;
      const V3 dir = radial(a);
      const double r = size * vary();
      const double reach = black || gipsy ? .83 : mother ? .59 : .36;
      const V3 base = node + dir * (r * reach) + up * (r * ((clustered ? .59 : .2) + .37 * (j % 2)));
      const V3 axis = (dir + up * (.38 + .69 * random() + .61 * level)).normalized();
      const V3 throat = base + axis * (.43 * r);
      const bool closed = random() < (clustered ? .36 : .09) + .43 * pow(level, 3) || buds || level == 1;
      draw.tube(node, base, .105 * r, .13 * r, stalk, 4);
      // A fluted cup with five sharp teeth remains after the corolla falls.
      const Frame ring(axis);
      for (int row = 0; row <= 2; ++row) {
        for (int k = 0; k <= 10; ++k) {
          const bool tooth = row == 2 && k % 2;
          const double length = tooth ? (mother ? .34 : .17) : row == 2 ? .018 : 0;
          const double width = row ? .15 + .016 * (k % 2) + length * .46 : .09;
          const V3 pos = (row ? throat : base) + axis * (length * r) + ring(PI * k / 5) * (width * r);
          sheet(pos, calyx * (.74 + .22 * row), k, row, 10, 2);
        }
      }
      if (dry || closed) {
        draw.bead(throat, axis, .135 * r, (dry ? .09 : .28) * r, dry ? mark : calyx.lerp(tips, .36), 5, 3);
      } else {
        const V3 mouth = throat + axis * (.38 * r);
        draw.tube(throat, mouth, .127 * r, .172 * r, tips, 6);
        flowerLip(mouth, a, r, j);
      }
    }
  }

  void shoot(V3 start, double angle, double reach, double height, bool side) {
    const V3 dir = radial(angle), across = dir.cross(up);
    const double bend = (random() - .5) * height * .16 * p.variation;
    const int pairs = side ? 5 : creeping ? 7 : spike ? (marsh ? 8 : 6) : 11;
    const int tiers = side || creeping ? 3 : marsh ? 8 : mother ? 7 : 6;
    const int nodes = spike ? pairs + tiers : pairs;
    const double scale = side ? .74 : 1;
    const auto girth = [&](double t) { return max(line, (creeping ? .007 : .0045) * scale * (1 - t * .54)); };
    V3 last = start;
    for (int j = 1; j <= nodes; ++j) {
      const double level = double(j - nodes + tiers - 1) / (tiers - 1);
      // Stachys carries a separate spike with progressively shorter internodes.
      const double index = j == nodes ? j : j + (random() - .5) * (side ? .31 : .61) * p.variation;
      double t = 1 - pow(1 - index / nodes, 1.35);
      if (spike) t = j <= pairs ? .72 * index / pairs : 1 - .214 * pow((nodes - index) / (tiers - 1), 1.52);
      const double travel = reach * (t + (creeping ? .31 : .106) * sin(PI * t));
      V3 node = start + dir * travel + up * (height * (creeping ? pow(t, 1.52) : t)) + across * (bend * sin(PI * t));
      node.x += p.lean * height * t + drift * t * t * scale;
      draw.tube(last, node, girth(double(j - 1) / nodes), girth(double(j) / nodes), stalk, 4);
      const double a = angle + j * PI / 2 + .29 * (random() - .5);
      const double size = scale * (1 - (spike ? 1.52 : .59) * pow(t, 4)) * vary(.45);
      for (double offset : {0.0, PI}) {
        if (spike && level >= 0) {
          draw.blade(node, up, radial(a + offset), .017 * scale, .004, .009, .003, leaf, {.rows = 4, .cols = 2});
        } else {
          foliage(node, a + offset, max(.19, size), t);
        }
      }
      if (level >= 0) whorl(node, a, scale * (1 - .3 * pow(level, 3)), level);
      if (!side && (j == 3 || (black && j == 4)) && (clustered || (hedge && random() < .36))) {
        const double branch_height = (height - node.y) * (.56 + .36 * random());
        shoot(node, a + (j == 3 ? 0 : PI), p.spread * .37, branch_height, true);
      }
      last = node;
    }
  }

  void grow() {
    const double density = p.density * (p.variant == "sparse" ? .5 : p.variant == "peak" ? 1.4 : 1);
    const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
    const double phase = 2 * PI * random();
    for (int i = 0; i < count; ++i) {
      const double angle = phase + turn * i + .35 * random();
      const double radius = p.spread * sqrt((i + .13) / count);
      const V3 start = radial(angle) * (radius * (creeping ? .32 : .16));
      if (creeping && i) {
        // Lamium runners root again where the flowering shoots turn upright.
        V3 joint = radial(angle + .18) * (.19 * radius);
        joint.y = .023;
        draw.tube({}, joint, .007, .006, stalk, 4);
        draw.tube(joint, start, .006, .007, stalk, 4);
        foliage(joint, angle + PI / 2, .66, .08);
        foliage(joint, angle - PI / 2, .66, .08);
      }
      const double height = s.number("stature") * (i ? .63 + .33 * random() : 1);
      const double reach = radius * (creeping ? .25 : .32) * vary(.38);
      shoot(start, angle, reach, height, false);
    }
  }
};

}  // namespace

void drawUkNettles(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  const double line = is_picture ? 2.9 * s.number("spread") / p.resolution : 0;
  Nettles{p, s, random, Surfaces(sink, p), line}.grow();
}

}  // namespace treegen
