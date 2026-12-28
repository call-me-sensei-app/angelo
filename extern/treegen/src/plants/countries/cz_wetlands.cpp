// Czech sedges, rushes and wetland grasses. Ported from plants/countries/cz-wetlands.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::max, std::pow, std::sin, std::sqrt;

// The same frame as the spikelets, here around the vertical axis.
const Frame radial(up);

struct Wetland {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  bool is_picture;

  const bool bohemian = s.is("form", "digits");
  const bool slender = s.is("form", "spike");
  const bool tussock = s.is("form", "brush");
  const bool cotton = s.is("form", "silk");
  const bool club = s.is("form", "forked");
  const bool wood = s.is("form", "fine");
  const bool rush = s.is("form", "matRush");
  const bool reed = s.is("form", "fan");
  const bool bent = s.is("form", "cloud");
  const bool marsh = s.is("form", "drooping");
  const bool closed = p.variant == "buds" || p.variant == "young";
  const double fade = p.variant == "dry" ? 0.93 : p.variant == "faded" ? 0.48 : 0;
  const Colour straw{"#be9759"};
  const Colour leaf = Colour(p.leaf).lerp(straw, fade);
  const Colour stalk = leaf.lerp(Colour("#c6bb74"), rush ? 0.09 : 0.28);
  const Colour tips = closed ? stalk : Colour(p.tips).lerp(Colour("#dcbc8a"), fade);
  const Colour husk = Colour(rush ? "#75664a" : tussock ? "#66563f" : "#794629").lerp(straw, fade * 0.58);
  const Colour pale = Colour("#ffe1a0").lerp(stalk, closed ? 0.83 : 0.18);

  const double wind = p.lean + (p.variant == "windswept" ? 0.32 * p.spread : 0);
  const double size = s.number("size");
  const double arch = s.number("arch");
  // Each of the four projected tiles has half the atlas resolution. Keep a continuous
  // hairline on the card without inflating the closeup mesh.
  const double line = is_picture ? 2.24 * s.number("spread") / p.resolution : 0;

  double vary(double scale = 1) { return 1 + (random() - 0.5) * scale * p.variation; }

  void stem(const V3& from, const V3& to, double radius, double tip, const Colour& colour, int sides = 4) {
    draw.tube(from, to, max(line, radius), max(line, tip), colour, sides);
  }

  void ribbon(const V3& base, double a, double reach, double rise, double bow, double width, const Colour& colour) {
    V3 span = radial(a) * reach;
    span.x += wind * rise;
    const double length = span.length();
    const V3 dir = span.normalized();
    const double half = max(width, line * 0.9);
    const double twist = (random() - 0.5) * (wood ? 0.28 : 1.54);
    draw.blade(base, up, dir, length, half, rise, bow, colour,
               {.shape = reed || marsh || club ? 0.21 : 0.39, .fold = club ? 0.76 : bent || cotton ? 0.57 : 0.29,
                .flare = marsh ? -0.13 : -0.61, .ripple = 0.079, .rows = bent ? 7 : 11, .cols = reed || club ? 4 : 2,
                .phase = a, .torsion = twist});

    // Fine hairs follow the folded and twisted edges of white wood-rush leaves.
    if (!wood || is_picture) return;
    const V3 edge = dir.cross(up);
    for (int j = 1; j <= 8; j++) {
      const double t = j / 11.0;
      const V3 mid = base + dir * (length * t) + up * (rise * t + bow * 4 * t * (1 - t));
      const double side = (j % 2 ? -1 : 1) * half * pow(sin(PI * t), 0.39) * (1.21 - 0.61 * t);
      const V3 start = mid + edge * (side * 0.86) + up * (0.21 * half + side * sin(twist * t * t));
      draw.tube(start, start + edge * side + up * 0.013, 0.00036, 0.00005, pale, 3);
    }
  }

  // Round, bladeless shoots keep their brown basal sheaths whether or not they flower.
  void rushStem(const V3& root, const V3& end, const Colour& colour, bool fertile) {
    const double sheath = 0.13 + 0.21 * random();
    const double girth = size * vary(0.75);
    const V3 bend = V3{root.x - end.x + wind * end.y, 0, root.z - end.z} * 0.23;
    const auto at = [&](double t) { return root.lerp(end, t) + bend * (4 * t * (1 - t)); };
    const auto radius = [&](double t) { return girth * (1 - (fertile ? 0.14 : 0.94) * pow(t / 5, 3)); };
    V3 prev = at(sheath);
    stem(root, prev, girth * 1.37, girth * 1.07, husk * (0.53 + 0.79 * sheath), 5);
    for (int k = 1; k <= 5; k++) {
      const V3 next = at(sheath + k / 5.0 * (1 - sheath));
      stem(prev, next, radius(k - 1), radius(k), colour, 6);
      prev = next;
    }
  }

  void foliage(double phase, int count) {
    // Shorten projected runners to keep crossing strips from forming a solid bar at ground level.
    const bool mat = bent && is_picture;
    const double blade_rise = s.number("rise");
    for (int i = 0; i < count; i++) {
      const double a = phase + i * turn;
      const double outer = sqrt((i + random()) / count);
      const double age = pow(outer, 2.6);
      V3 root = radial(a) * (p.spread * outer * (mat ? 0.31 : reed || bent ? 0.439 : 0.18));
      const double reach = p.spread * (0.039 + pow(outer, 1.6) * (0.29 + 0.46 * random())) *
                           (mat ? 0.39 : reed || bent ? 0.57 : 1);
      const double rise = blade_rise * (0.65 + 0.41 * random()) * (1 - age * (rush || slender || mat ? 0.43 : 0.96));
      Colour colour = leaf * vary(1.23);
      if (rush) {
        V3 tip = root + radial(a) * reach + up * rise;
        tip.x += wind * rise;
        rushStem(root, tip, colour, false);
        continue;
      }
      if (tussock || cotton) {
        // Old folded blades form a straw skirt below the living fountain.
        if (age > 0.52 + 0.16 * random()) colour = colour.lerp(husk, 0.27 + age * 0.54);
        else if (tussock) {
          // Dead roots and leaf bases build a broad fibrous trunk under the crown.
          const V3 foot = root * (1.15 + 0.75 * random());
          root *= 1.45;
          root.y = 0.19 * (1 - 0.9 * age) * (0.8 + 0.4 * random());
          root.x += wind * root.y;
          Colour fibre = husk.lerp(straw, 0.35 * random());
          fibre *= vary(2.2);
          draw.tube(foot, root, 0.0085, 0.006, fibre, 3);
          if (i % 2) {
            const V3 out = radial(a + random() - 0.5), from = root + out * 0.012 + up * -0.02;
            const double length = 0.045 + 0.03 * random(), drop = from.y * (0.75 + 0.23 * random());
            draw.strip({from, from + out * 0.035 - up * (0.35 * from.y), from + out * length - up * drop},
                       {0.002, 0.0045, 0.0008}, out.cross(up), fibre * 1.2);
          }
        }
        if (tussock && age > 0.52) {
          root *= 1.3;
          root.y = 0.1 + 0.07 * random();
        }
      }
      if (bent && i % 12 == 0) {
        const V3 end = radial(a) * ((mat ? 0.39 : 0.83) * p.spread);
        stem({}, end, 0.0024, 0.0013, stalk);
        for (int j = 1; j <= 4; j++)
          ribbon(end * (j / 4.0), a + j * turn, 0.071, 0.068, 0.024, size, colour);
      }
      const double angle = a + 0.94 * (random() - 0.5);
      // Spent leaves lie down over the trunk and trail to the mud.
      const bool spent = tussock && age > 0.46 && i % 6 > 0;
      double bow = arch * outer * vary(1.39);
      if (spent) bow *= 0.1 + 0.3 * random();
      const double width = size * vary(0.72);
      ribbon(root, angle, spent ? reach * 0.5 : reach, spent ? 0.012 - root.y : tussock ? rise - root.y : rise, bow,
             width, colour);
    }
  }

  // Outward-facing scales form long beaks on Bohemian sedge and tight rusty heads on compact rush.
  void globe(const V3& base, double radius, const Colour& colour) {
    const int n = bohemian ? 94 : 60;
    draw.bead(base, up, radius * 0.63, radius * 0.69, colour * 0.66, 7, 4);
    for (int j = 0; j < n; j++) {
      const double y = 2 * (j + 0.5) / n - 1;
      V3 dir = radial(j * turn) * sqrt(1 - y * y);
      dir.y = y;
      const double lobes = bohemian ? 1 : 0.96 + 0.1 * std::cos(j * turn * 3) + 0.12 * square(y);
      const V3 tip = base + dir * (radius * lobes * vary(bohemian ? 0.61 : 0.35));
      draw.tube(base + dir * (radius * 0.48), tip, radius * (bohemian ? 0.13 : 0.2), radius * (bohemian ? 0.023 : 0.08),
                colour * vary(), 3);
    }
  }

  // A loose ball of long silky hairs around a small dark flower head.
  void cottonHead(const V3& base, const V3& axis, double length) {
    const Frame around(axis);
    const V3 centre = base + axis * (length * 0.38);
    const Colour white = tips * (closed || is_picture ? 1 : 1.5);
    draw.bead(centre, axis, length * (closed ? 0.15 : 0.33), length * (closed ? 0.3 : 0.34),
              closed ? stalk : white * 0.86, 8, 5);
    const int strands = closed ? 40 : 270;
    for (int j = 0; j < strands; j++) {
      const double z = 1 - 1.72 * (j + 0.5) / strands;
      const V3 dir = around(j * turn) * sqrt(1 - z * z) + axis * z;
      const double reach = length * (closed ? 0.3 : 0.28 + 0.27 * random());
      // Hairs droop a little and spread at the tips, like wet wool drying.
      const V3 root = centre + dir * (length * 0.15), middle = root + dir * (reach * 0.55);
      const V3 across = Frame(dir)(6.28 * random());
      draw.strip({root, middle, root + dir * reach - up * (0.1 * reach)},
                 {length * 0.016, length * 0.017, length * 0.002}, across, closed ? stalk : white * vary(0.5));
    }
    for (int j = 0; j < 7; j++) {
      const V3 dir = around(j * turn);
      draw.strip({base, base + dir * (length * 0.13), base + dir * (length * 0.17) + axis * (length * 0.16)},
                 {length * 0.02, length * 0.045, length * 0.004}, around(j * turn + 1.57), husk);
    }
  }

  // Two levels of rays bear tight grey-green ovoid spikelets or groups of six-pointed ivory flowers.
  void spray(const V3& base, double length, double a) {
    const int n = club ? 10 : 6;
    for (int j = 0; j < n; j++) {
      const double f = (j + 0.5) / n;
      const double angle = a + turn * j;
      const double reach = length * (club ? 0.84 : 0.59) * f * (closed ? 0.37 : 1);
      const V3 fork = base + radial(angle) * reach + up * (length * (0.78 - 0.42 * f) * vary(0.66));
      stem(base, fork, 0.0017, 0.001, stalk, 3);
      for (int k = 0; k < (club ? 6 : 3); k++) {
        const V3 dir = radial(angle + turn * k);
        const double span = length * (0.08 + 0.19 * random());
        const double rise = length * (0.044 + 0.19 * random());
        const V3 end = fork + dir * span + up * rise;
        stem(fork, end, 0.0009, 0.0005, stalk, 3);
        for (int m = 0; m < 4; m++) {
          const V3 axis = (up + radial(m * turn + k) * (0.36 + m * 0.53)).normalized();
          const Colour shade = tips * vary();
          if (club) {
            const V3 tip = end + axis * 0.004;
            draw.tube(end, tip, 0.0013, max(0.0025, line), shade, 4);
            draw.tube(tip, tip + axis * 0.003, max(0.0025, line), 0.0003, shade, 4);
          } else {
            const V3 heart = end + axis * 0.0051;
            draw.tube(end, heart, 0.002, max(0.0027, line), fade ? husk : pale, 4);
            const Frame around(axis);
            for (int petal = 0; petal < 6; petal++) {
              const V3 point = heart + around(petal * PI / 3) * (closed ? 0.001 : 0.0045);
              draw.tube(heart, point + axis * 0.003, 0.0021, 0.00012, shade, 3);
            }
          }
        }
      }
    }
  }

  void sedgeSpike(const V3& base, const V3& axis, double length, double radius, bool male) {
    const Colour colour = male ? tips : tips.lerp(stalk, slender ? 0.36 : 0.12);
    const Frame around(axis);
    stem(base, base + axis * length, radius * 0.76, radius * 0.57, colour, 5);
    const int n = slender ? 39 : 12;
    for (int j = 0; j < n; j++) {
      const V3 node = base + axis * (length * j / n);
      const V3 edge = node + around(turn * j) * (radius * vary(0.54));
      const V3 tip = edge + axis * (length * (slender ? 0.063 : 0.16));
      const Colour shade = (j % 4 ? colour : tips) * vary();
      draw.tube(node, tip, radius * 0.69, radius * 0.13, shade, 3);
      if (!closed && j % 4 == 0 && (male || !slender))
        draw.tube(tip, tip + axis * 0.0037, 0.00056, 0.00019, pale, 3);
    }
  }

  void sedgeHead(const V3& base, const V3& axis, double length, double a) {
    const Frame around(axis);
    const int n = slender ? 6 : 14;
    stem(base, base + axis * (length * 0.92), 0.0022, 0.001, stalk);
    for (int j = 0; j < n; j++) {
      const bool male = slender && j >= 4;
      const V3 dir = around(a + j * turn);
      const double t = double(j) / n;
      const V3 node = base + axis * (length * pow(t, 0.87));
      const double slope = slender ? 0.13 + random() * 0.23 : 0.28 + random() * 0.61;
      const V3 direction = (axis + dir * (slope * (1 - t))).normalized();
      const double span = length * (slender ? (male ? 0.163 : 0.27) : 0.24 - 0.12 * j / n) * vary(0.52);
      sedgeSpike(node, direction, span, male ? 0.0034 : slender ? 0.0051 : 0.0055, male);
      if (tussock && j < 5)
        sedgeSpike(node + direction * (span * 0.46), axis, span * 0.72, 0.0041, false);
      if (slender && j < 3) {
        const double reach = 0.12 * vary();
        ribbon(node, a + j * turn, reach, 0.262 / (j + 1), 0.037, size * 0.73, leaf);
      }
    }
  }

  void panicle(const V3& base, const V3& axis, double length, double a) {
    const Frame around(axis);
    const int tiers = reed ? 9 : 6;
    const double spread = closed ? 0.07 : reed ? 0.157 : bent ? 0.316 : 0.393;
    const Colour rachis = bent ? stalk.lerp(tips, 0.54) : stalk;
    stem(base, base + axis * (length * 0.95), 0.0014, 0.00039, rachis);
    for (int j = 0; j < tiers; j++) {
      const double t = double(j) / tiers;
      const V3 node = base + axis * (t * length);
      const int branches = marsh ? 4 : 3;
      for (int k = 0; k < branches; k++) {
        const double angle = a + turn * j + k * 2 * PI / branches + 0.74 * random();
        const V3 dir = around(angle);
        const double reach = length * spread * (1 - 0.88 * t) * vary();
        const double rise = length * std::min(1 - t, (reed ? 0.268 : 0.31) * vary(1.43));
        const V3 end = node + axis * rise + dir * reach;
        const V3 joint = node.lerp(end, 0.49) + axis * (reach * (marsh ? -0.21 : -0.076));
        stem(node, joint, 0.00079, 0.00051, rachis, 3);
        stem(joint, end, 0.00051, 0.00021, rachis, 3);
        const int spikelets = reed ? 7 : 4;
        for (int m = 0; m < spikelets; m++) {
          const V3 site = end.lerp(joint, double(m) / (spikelets - 1));
          const V3 side = around(angle + m * turn);
          const V3 direction = (axis + side * (reed ? 0.48 : 1.06)).normalized();
          const V3 tip = site + direction * ((reed ? 0.0047 : 0.013) * vary());
          Colour shade = tips * vary();
          if (marsh) {
            stem(site, tip, 0.00041, 0.00024, rachis, 3);
            for (int r = 0; r < 3; r++) {
              const V3 start = tip + direction * (r * 0.0018);
              const V3 point = start + direction * 0.0041 + side * (r % 2 ? -0.0019 : 0.0019);
              draw.tube(start, point, max(0.0016, line * 0.65), 0.00026, r == 2 ? pale : shade, 3);
            }
          } else if (reed) {
            if (m % 3) shade = shade.lerp(stalk, 0.58);
            draw.tube(site, tip, max(0.0018, line * 1.1), 0.00031, shade, 4);
          } else {
            const V3 neck = site.lerp(tip, 0.48);
            stem(site, neck, 0.00039, 0.00021, rachis, 3);
            draw.tube(neck, tip, max(0.0023, line * 1.2), 0.00027, shade, 4);
          }
        }
      }
    }
  }

  // Attach blades and sheaths to the actual segments even on bent stems.
  struct Culm {
    std::array<V3, 6> points;
    V3 at(double t) const {
      const int k = int(std::floor(t * 5));
      return points[k].lerp(points[k + 1], 5 * t - k);
    }
  };

  void stemLeaves(const Culm& culm, double a) {
    const int nodes = reed ? 6 : club ? 4 : 3;
    for (int j = 0; j < nodes; j++) {
      const double f = double(j) / nodes;
      const V3 node = culm.at(0.094 + f * 0.819 + 0.064 * random());
      const double scale = (1 - f * 0.47) * vary(0.92);
      const double angle = a + j * (club ? 2 * PI / 3 : PI) + 0.41 * random();
      const double span = p.spread * (bent ? 0.23 : reed ? 0.54 : 0.469) * scale;
      const double lift = (club ? 0.216 : 0.133) * scale * vary(1.48);
      const double bow = arch * scale * vary();
      const Colour colour = leaf * vary();
      ribbon(node, angle, span, lift, bow, size, colour);
    }
  }

  void bracts(const V3& base, double a) {
    for (int j = 0; j < (wood ? 1 : 3); j++) {
      const double scale = 1 / (1 + j * 0.72);
      const double reach = (wood ? 0.077 : club ? 0.24 : 0.301) * scale * vary();
      const double rise = (wood ? 0.177 : club ? 0.083 : 0.201) * scale * vary(0.72);
      const double bow = 0.049 * vary();
      ribbon(base, a + j * turn, reach, rise, bow, size * 0.87, leaf);
    }
  }

  void floweringStem(double phase, int i, int heads) {
    const double a = phase + turn * i + 0.37 * random();
    const V3 dir = radial(a);
    const double outer = sqrt(double(i) / heads);
    const V3 root = dir * (p.spread * outer * (reed || bent ? 0.38 : slender ? 0.269 : 0.139));
    const double tall = i ? 0.69 + random() * 0.286 : 0.963;
    const double length = s.number("panicle") * vary(0.68);
    const double rise = tall - length - (bohemian ? 0.19 : 0);
    const double reach = p.spread * outer * (bohemian ? 0.39 : reed ? 0.118 : 0.254) * vary(0.97);
    const V3 bend = radial(a + PI / 2) * ((random() - 0.5) * p.spread * 0.19);
    Culm culm;
    for (int k = 0; k <= 5; k++) {
      const double t = k / 5.0;
      V3 point = root + dir * (reach * t * (0.65 + 0.35 * t)) + up * (rise * t);
      point.x += point.y * wind;
      culm.points[k] = point + bend * (4 * t * (1 - t));
    }
    const V3 base = culm.points[5];
    const V3 axis = (base - culm.points[4]).normalized();
    if (rush) {
      const Colour colour = leaf * vary();
      rushStem(root, base, colour, true);
      stem(base, base + axis * length, 0.0026, 0.00019, colour, 6);
      globe(base + dir * 0.009, 0.0125 * vary(), tips.lerp(Colour("#85704a"), 0.72));
      return;
    }
    const double width = bent || marsh ? 0.0016 : reed || club ? 0.0041 : 0.003;
    const int sides = bohemian || slender || tussock || club ? 3 : 5;
    for (int k = 0; k < 5; k++)
      stem(culm.points[k], culm.points[k + 1], width * (1 - 0.09 * k), width * (0.91 - 0.09 * k), stalk, sides);
    if (reed || club || wood || marsh || bent) stemLeaves(culm, a);
    if (bohemian || club || wood) bracts(base, a);

    if (bohemian) globe(base + axis * (length * 0.32), length * 0.51, tips);
    else if (cotton) {
      draw.tube(culm.at(0.53), culm.at(0.68), 0.0039, 0.0083, stalk, 6);
      draw.tube(culm.at(0.68), culm.at(0.717), 0.0083, 0.0034, straw, 6);
      cottonHead(base, axis, length);
    } else if (slender || tussock) sedgeHead(base, axis, length, a);
    else if (club || wood) spray(base, length, a);
    else panicle(base, axis, length, a);
  }
};

}  // namespace

void drawCzWetlands(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  if (!p.density) return;
  const double density = p.density * (p.variant == "sparse" ? 0.45 : 1);
  const bool lush = p.variant == "lush";
  const int count = int(std::ceil(s.number("count") * density * (lush ? 1.29 : 1)));
  const int heads = int(std::ceil(s.number("heads") * density * (lush ? 0.37 : p.variant == "seeded" ? 1.52 : 1)));
  Recipe scaled = p;
  if (!is_picture && p.variant == "short") scaled.height *= 0.58;
  Wetland plant{p, s, random, Surfaces(sink, scaled), is_picture};
  const double phase = random() * PI * 2;
  plant.foliage(phase, count);
  for (int i = 0; i < heads; i++) plant.floweringStem(phase, i, heads);
}

}  // namespace treegen
