// Scabious pincushions and yellow ray flowers. Ported from plants/countries/uk-rosettes.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::abs, std::ceil, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;
constexpr double circle = PI * 2;

struct Rosettes {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  bool mesh;
  const Frame radial{up};
  const std::string_view form = s.text("form");
  const bool devil = form == "succisa", field = form == "knautia", wine = form == "scabiosa";
  const bool mouse = form == "pilosella", rough = form == "leontodon", cat = form == "hypochaeris";
  const bool goat = form == "tragopogon", autumn = form == "scorzoneroides";
  const bool cushion = devil || field || wine;
  const bool dry = p.variant == "dry", buds = p.variant == "buds" || p.variant == "young";
  const double fade = dry ? .96 : p.variant == "faded" ? .48 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#af8e51"), fade);
  const Colour stalk = leaf.lerp(Colour("#c7d780"), .32);
  const Colour tips = Colour(p.tips).lerp(Colour("#e2b083"), fade);
  const Colour core{s.text("core")}, straw{"#eee4c9"}, stripe{"#a14b32"};
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const double size = s.number("size"), florets = s.number("count");
  // Close-up and mobile cards both project onto half-width tiles.
  const double line = mesh ? 0 : 2.7 * s.number("spread") / p.resolution;
  const double phase = circle * random();

  double vary(double range = .32) { return 1 + (random() - .5) * range * p.variation; }

  // Keep the leaf sinuses and the five teeth of a ligule in the silhouette, on the same panels as Surfaces::blade.
  void point(V3 pos, Colour colour, int i, int j, int cols, int rows, bool petal = false) {
    const double u = (petal ? .76375 : .51375) + .2225 * i / cols;
    draw.sink().vertex(pos * p.height, up, u, .51375 + .2225 * j / rows, colour);
    if (i && j) draw.stitch(draw.sink().count - 1, uint32_t(cols));
  }

  void foliage(V3 base, double angle, double length, double rise, bool upper = false) {
    const V3 dir = radial(angle);
    const double width = blade_width * length / blade_length;
    const Colour colour = leaf * vary(.53);
    if (goat || devil || (cushion && !upper)) {
      draw.blade(base, up, dir, length, width, rise, length * (goat ? .23 : .12), colour,
                 {.serration = wine ? .15 : 0, .shape = goat ? .24 : .63, .fold = goat ? .72 : .24,
                  .flare = goat ? -1.56 : upper ? -.53 : .52, .rows = 14, .torsion = .57 * sin(angle)});
      return;
    }
    const V3 side = dir.cross(up);
    const double depth = mouse ? 0 : cat ? .47 : rough ? .59 : field ? .81 : .94;
    const int lobes = cat ? 4 : wine ? 7 : 5;
    const int rows = depth ? lobes * 8 : 14;
    constexpr int cols = 6;
    std::vector<V3> hairs;
    for (int j = 0; j <= rows; ++j) {
      const double t = double(j) / rows;
      const V3 mid = base + dir * (length * t) + up * (t * (rise + length * .48 * (1 - t)));
      const double flare = 1 + (mouse ? 1.4 : .66) * (t - .5);
      const double span = width * (.012 + pow(sin(t * PI), .64) * flare);
      const double sweep = wine || field ? .53 : autumn ? -.68 : -.32;
      for (int i = 0; i <= cols; ++i) {
        const double x = 2.0 * i / cols - 1;
        const int sign = (x > 0) - (x < 0);
        const double cut = .5 + .5 * cos(circle * lobes * t + sign * .45 + .53 * sin(angle + 9 * t));
        const double y = x * span * (1 - depth * pow(cut, autumn || wine ? .55 : 1.5) * min(1.0, 6 * (1 - t)));
        const double ripple = .04 * sin(angle + t * 9);
        V3 pos = mid + side * y + dir * (sweep * abs(y));
        pos.y += y * (.19 * x + ripple + .24 * t * sin(angle));
        if (mesh && (rough || mouse || cat) && j % 2 && i % 2) hairs.push_back(pos);
        point(pos, colour * (i == cols / 2 ? 1.42 : .75 + .38 * t), i, j, cols, rows);
      }
    }
    for (const V3& start : hairs) {
      const V3 hair = start + dir * (.041 * width) + up * (width * (mouse ? .21 : .105));
      draw.tube(start, hair, width * .009, width * .001, straw, 3);
    }
  }

  void pincushion(V3 base, V3 axis, const Frame& around, double r, bool closed) {
    const double spread = devil ? .76 : .65;
    const double depth = devil ? .86 : wine ? .48 : .24;
    const Colour colour = dry ? Colour("#92633e") : closed ? stalk : tips * .46;
    const V3 centre = base + axis * (r * (devil ? .52 : .18));
    draw.bead(centre, axis, r * spread, r * depth, colour, 12, 6);
    for (int j = 0; j < 9; ++j) {
      draw.blade(base, axis, around(j * circle / 9), .71 * r, .118 * r, -.15 * r, .08 * r, leaf,
                 {.flare = -.7, .rows = 4, .cols = 2});
    }
    // Spiral over a shallow disk in Knautia and beyond the equator in Succisa.
    for (int j = 0; j < florets; ++j) {
      const V3 dir = around(j * turn);
      const double z = 1 - (j + .5) / florets * (devil ? 1.51 : 1);
      const double reach = sqrt(1 - z * z);
      const V3 start = centre + dir * (spread * reach * r) + axis * (depth * z * r);
      const V3 normal = (dir * reach + axis * (z * spread / depth)).normalized();
      const bool rim = !devil && z < .25;
      const V3 mouth = start + normal * (r * (rim ? .146 : .09));
      if (closed || dry) {
        const Colour shell = colour * (.89 + .29 * sin(17 * j));
        draw.bead(mouth, normal, r * .128, r * (dry ? .21 : .135), shell, 7, 4, "cone");
        if (dry) draw.tube(mouth, mouth + normal * (.33 * r), .023 * r, .004 * r, straw, 3);
        continue;
      }
      const Colour throat = tips * (.52 + .13 * z + .16 * sin(j * turn));
      const Colour edge = tips.lerp(core, .09 + .07 * cos(13 * j));
      draw.tube(start, mouth, .085 * r, .115 * r, throat, 5);
      const int lobes = wine ? 5 : 4;
      const V3 tangent = (dir - normal * (normal.dot(dir) / normal.lengthSq())).normalized();
      for (int k = 0; k < lobes; ++k) {
        const V3 petal = tangent.turned(normal, k * circle / lobes);
        const double length = r * (rim && !k ? .34 : rim ? .22 : .163);
        draw.blade(mouth, normal, petal, length, .097 * r, length * .62, -.019 * r, throat,
                   {.panel = 1, .shape = .42, .fold = .32, .flare = .5, .rows = 5, .cols = 2, .tip_colour = edge});
      }
      const V3 anther = mouth + normal * (r * (.255 + .08 * sin(13 * j)));
      draw.tube(mouth, anther, .014 * r, .007 * r, core, 3);
      draw.bead(anther, normal, r * .027, r * .045, core, 4, 2);
    }
  }

  void seedClock(V3 centre, V3 axis, const Frame& around, double r) {
    const int seeds = goat ? 86 : 44;
    for (int j = 0; j < seeds; ++j) {
      const double z = 1 - 1.61 * (j + .5) / seeds;
      const V3 dir = around(turn * j) * sqrt(1 - z * z) + axis * z;
      const V3 seed = centre + dir * ((.54 + .039 * sin(j * 7)) * r);
      draw.tube(centre, seed, .021 * r, .01 * r, stalk, 3);
      const Frame fan(dir);
      for (int k = 0; k < 7; ++k) {
        draw.tube(seed, seed + dir * (.39 * r) + fan(k * circle / 7) * (.23 * r), .012 * r, .006 * r, straw, 3);
      }
    }
  }

  void ligule(V3 centre, V3 axis, const Frame& around, double r, int ring, int j, int count) {
    const double flutter = sin(j * turn + 5 * ring + phase);
    const double angle = (j + .39 * ring + .087 * flutter) * circle / count;
    const V3 dir = around(angle), side = dir.cross(axis);
    const double length = r * (1 - .27 * ring + .079 * flutter);
    const double rise = r * (.16 + .16 * ring + .126 * sin(j * 13 + phase));
    const double width = r * (goat ? .132 : cat ? .097 : .085) * (1 + .12 * flutter);
    const Colour pigment = tips * (.96 + .096 * flutter);
    const bool striped = mesh && ring == 0 && (mouse || rough || autumn);
    std::array<V3, 15> band;
    for (int row = 0; row <= 4; ++row) {
      const double t = row / 4.0;
      V3 mid = centre + dir * (t * length) + axis * (t * (rise - .24 * r * (1 - t)));
      mid += side * (width * .52 * t * t * flutter);
      for (int i = 0; i <= 10; ++i) {
        const double x = i / 5.0 - 1;
        V3 pos = mid + side * (width * x * (.31 + .66 * t + .25 * sin(t * PI)));
        pos += axis * (width * x * (.33 * x + t * flutter * .5));
        if (row == 4 && !(i % 2)) pos += dir * (-.041 * r);
        if (striped && i >= 4 && i <= 6) band[row * 3 + i - 4] = pos + axis * (-.0015 * r);
        const double light = .79 + .26 * t - .11 * x * x + .064 * (i % 2);
        point(pos, core.lerp(pigment, t) * light, i, row, 10, 4, true);
      }
    }
    // Follow the curved underside of the outer ligules with a reddish band.
    if (striped) {
      for (int k = 0; k < 15; ++k) point(band[k], stripe, k % 3, k / 3, 2, 4, true);
    }
    if (ring == 2) {
      const V3 style = centre + dir * (r * .19) + axis * (.39 * r);
      draw.tube(centre, style, .021 * r, .014 * r, core, 4);
      for (int sign : {-1, 1}) {
        draw.tube(style, style + side * (sign * r * .042) + axis * (.068 * r), .014 * r, .008 * r, tips, 3);
      }
    }
  }

  void rays(V3 base, V3 axis, const Frame& around, double r, bool closed) {
    const V3 centre = base + axis * (.47 * r);
    draw.bead(base + axis * (.26 * r), axis, .27 * r, .33 * r, leaf, 9, 5, "ribbed");
    const int bracts = goat ? 8 : 13;
    const double reach = closed ? .16 : goat ? 1.36 : .37;
    const double rise = closed ? (goat ? 1.79 : 1) : goat ? .33 : .62;
    for (int j = 0; j < bracts; ++j) {
      const V3 dir = around(j * circle / bracts);
      draw.blade(base, axis, dir, r * reach, r * (goat ? .138 : .084), r * rise, -.13 * r, stalk,
                 {.fold = .5, .flare = -.87, .rows = 7, .tip_colour = leaf});
    }
    if (dry) return seedClock(centre, axis, around, r * (goat ? 2.04 : .81));
    if (closed) {
      draw.bead(centre, axis, r * .19, r * (goat ? .61 : .39), stalk, 9, 6, "cone");
      return;
    }
    draw.bead(centre, axis, .21 * r, .21 * r, core, 10, 4);
    for (int j = 0; j < 19; ++j) {
      const V3 floret = centre + around(j * turn) * (r * .041 * sqrt(j));
      draw.bead(floret + axis * ((.29 - .004 * j) * r), axis, .043 * r, .161 * r, core, 5, 3, "cone");
    }
    for (int ring = 0; ring < 3; ++ring) {
      const int count = int(rounded(florets * (1 - .23 * ring)));
      for (int j = 0; j < count; ++j) ligule(centre, axis, around, r, ring, j, count);
    }
  }

  void head(V3 base, double angle, double radius, bool lateral) {
    const bool closed = buds || (!dry && lateral && sin(7 * angle) > .54);
    const V3 dir = radial(angle);
    V3 axis = (up + dir * (.21 + .54 * random())).normalized();
    if (rough && closed) {
      V3 neck = base;
      const double width = max(line, .0033);
      for (int k = 1; k <= 5; ++k) {
        const double t = k * .49;
        V3 bend = base + dir * (radius * .42 * (1 - cos(t)));
        bend.y += radius * .42 * sin(t);
        draw.tube(neck, bend, width, width, stalk, 5);
        neck = bend;
      }
      axis.y = -.74;
      axis = axis.normalized();
      base = neck;
    }
    if (autumn) draw.tube(base - up * .005, base + axis * (radius * .37), radius * .1, radius * .29, stalk);
    const Frame around(axis);
    if (cushion) pincushion(base, axis, around, radius, closed);
    else rays(base, axis, around, radius, closed);
  }

  void grow() {
    const double density = p.density * (p.variant == "sparse" ? .5 : p.variant == "peak" ? 1.4 : 1);
    const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
    const int branches = autumn || cat || field || wine ? 2 : 0;
    for (int i = 0; i < count; ++i) {
      const double a = phase + i * turn + .29 * random();
      const double reach = p.spread * sqrt((i + .16) / count);
      const V3 outward = radial(a), side = radial(a + 1.57);
      const V3 root = outward * (reach * (mouse ? .55 : .048));
      const double height = s.number("stature") * (i ? .61 + .29 * random() : 1);
      const double bow = (random() - .5) * .22 * p.spread;
      const auto stem = [&](double t) {
        V3 pos = root + outward * (reach * t * (mouse ? .13 : .55)) + side * (bow * sin(PI * t));
        pos.y = height * t;
        pos.x += p.lean * pos.y + (p.variant == "windswept" ? p.spread * .19 * t * t : 0);
        return pos;
      };
      if (mouse) draw.tube({}, root, .005, .003, stalk, 4);
      if (!i || mouse) {
        const int leaves = mouse ? 7 : 13;
        const double lift = cat || mouse ? .24 : goat ? 1.18 : .59;
        for (int j = 0; j < leaves; ++j) {
          const double length = blade_length * vary(.51) * (1 - .26 * j / leaves);
          foliage(root, a + turn * j, length, length * (.066 + lift * j / leaves));
        }
      }
      const auto radius = [&](double t) { return max(line, (mouse ? .006 : .0045) * (1 - .58 * t)); };
      for (int j = 0; j < 12; ++j) {
        const double t = j / 12.0;
        const V3 joint = stem(t);
        draw.tube(joint, stem((j + 1) / 12.0), radius(t), radius((j + 1) / 12.0), stalk, 6);
        if (j && j < 9 && (goat || (cushion && j % 2))) {
          const double bearing = a + j * (cushion ? PI / 4 : turn);
          const double length = blade_length * (1 - t) * vary();
          foliage(joint, bearing, length, length * (goat ? 1.26 : .38), true);
          if (cushion) foliage(joint, bearing + PI, length, length * .53, true);
        }
      }
      head(stem(1), a, size, i > 0);
      for (int j = 0; j < branches; ++j) {
        const double t = (cat ? .54 : .39) + .17 * j + .06 * sin(a);
        const V3 from = stem(t);
        const double angle = a + (j ? -1.58 : 1.58);
        const V3 dir = radial(angle);
        const double span = p.spread * (cat ? .37 : .28) * vary();
        const V3 tip = stem(t + (1 - t) * (.54 + .36 * random())) + dir * span;
        const V3 elbow = from.lerp(tip, .48) + dir * (span * (cat ? .11 : .21));
        const double width = max(line, .0024);
        const double mid_width = max(line, width * .89);
        draw.tube(from, elbow, width, mid_width, stalk, 5);
        draw.tube(elbow, tip, mid_width, max(line, .0019), stalk, 5);
        if (cushion) foliage(elbow, angle, blade_length * .41, .042, true);
        else draw.blade(from, up, dir, .022, .006, .038, 0, leaf, {.rows = 4, .cols = 2});
        head(tip, angle, size * .87, true);
      }
    }
  }
};

}  // namespace

void drawUkRosettes(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  Rosettes{p, s, random, Surfaces(sink, p), !is_picture}.grow();
}

}  // namespace treegen
