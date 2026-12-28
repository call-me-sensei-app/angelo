// UK mints with paired leaves and whorls of hooded flowers. Ported from plants/countries/uk-mints.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::max, std::min, std::pow, std::sin, std::sqrt;

// In these plants the first leaf points down the negative Z axis.
const Frame radial(up);

V3 at(const V3& point, double angle, double reach, double rise) {
  return point + radial(angle) * reach + up * rise;
}

struct Mint {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  double line;

  const std::string_view form = s.text("form");
  const bool basil = form == "basil", selfheal = form == "selfheal", hyssop = form == "hyssop";
  const bool bugle = form == "bugle", betony = form == "betony", sage = form == "woodSage";
  const bool skullcap = form == "skullcap", balm = form == "balm", creeping = selfheal || bugle;
  const bool dry = p.variant == "dry", buds = p.variant == "buds" || p.variant == "young";
  const double fade = dry ? 0.94 : p.variant == "faded" ? 0.48 : 0;
  const Colour leaf = Colour(p.leaf).lerp(Colour("#bb9451"), fade);
  const Colour tips = Colour(p.tips).lerp(Colour("#ddb683"), fade);
  const Colour core = Colour(s.text("core")).lerp(Colour("#835329"), fade);
  const Colour stalk = leaf.lerp(creeping || basil || dry ? core : Colour("#c6cb85"), 0.36);
  const Colour throat = tips.lerp(Colour("#fffbf1"), skullcap || selfheal || bugle ? 0.9 : 0.38);
  const Colour filament = sage ? Colour("#744356") : bugle ? tips : throat;
  const Colour margin = skullcap || selfheal ? tips.lerp(throat, 0.51) : tips;

  const int tiers = int(s.number("count"));
  const double size = s.number("size"), stature = s.number("stature");
  const double blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");
  const double girth = bugle ? 0.012 : selfheal ? 0.008 : sage ? 0.005 : 0.0039;
  const double wind = p.variant == "windswept" ? p.spread * 0.19 : 0;
  const double phase = random() * 2 * PI;

  double vary(double range = 0.5) { return 1 + (random() - 0.5) * range * p.variation; }

  void foliage(const V3& node, double a, double scale, double rise, bool basal = false);
  void floret(const V3& node, double a, double r, double lift, bool closed);
  void tier(const V3& node, double a, int level, double scale, bool focus);
  void shoot(const V3& root, double angle, double reach, double height, int index, bool lateral);
  void grow();
};

void Mint::foliage(const V3& node, double a, double scale, double rise, bool basal) {
  const double length = blade_length * scale * vary();
  const double width = blade_width * scale * vary(0.32);
  const double petiole = basal && betony ? 0.72 : skullcap || bugle || betony ? 0.07 : 0.23;
  const V3 foot = at(node, a, length * petiole, length * petiole * (basal ? 0.44 : 0.24));
  const double radius = max(line * 0.56, girth * 0.47 * scale);
  draw.tube(node, foot, radius, radius * 0.77, stalk, 4);
  Colour shade = leaf * (vary(0.93) * (basal ? 0.98 : 1));
  if (bugle) shade = shade.lerp(core, basal ? 0.14 : 0.51);
  const BladeStyle style{.serration = selfheal || basil ? 0.045 : hyssop ? 0.2 : 0.126,
                         .shape = bugle || betony ? 0.43 : 0.62,
                         .flare = bugle && basal ? 1.04 : balm || sage || hyssop ? -0.95 : -0.36,
                         .ripple = balm || sage ? 0.19 : 0.072,
                         .rows = 18,
                         .cols = balm || sage ? 6 : 4,
                         .phase = a,
                         .torsion = (random() - 0.5) * 1.85};
  draw.blade(foot, up, radial(a), length, width, max(-0.81 * foot.y, length * (rise - 0.31 * fade)),
             length * (basal ? 0.11 : 0.17), shade, style);
}

// A persistent calyx surrounds each tubular corolla. The hood above its three-lobed lip is
// reduced in Ajuga and split all the way back to the stamens in Teucrium.
void Mint::floret(const V3& node, double a, double r, double lift, bool closed) {
  const V3 dir = radial(a);
  const V3 cup = at(node, a, (balm || selfheal ? 0.56 : 0.39) * r, lift * r);
  const Colour calyx = core * vary(0.82);
  draw.tube(node, cup, 0.127 * r, 0.18 * r, calyx, 5);
  if (skullcap) draw.bead(at(cup, a, -0.12 * r, 0.14 * r), dir, 0.127 * r, 0.067 * r, calyx, 7, 4);
  if (basil || betony || hyssop)
    draw.blade(node, up, dir, (basil ? 0.93 : 0.72) * r, (basil ? 0.048 : 0.16) * r, (lift + 0.09) * r,
               -0.12 * r, calyx, {.fold = 0.43, .flare = -1.37, .rows = 4, .cols = 2});
  if (dry || buds || closed) {
    const Colour colour = dry ? core * 0.63 : calyx.lerp(buds ? leaf : tips, 0.44);
    draw.bead(cup, (dir + up).normalized(), 0.151 * r, (dry ? 0.12 : 0.31) * r, colour, 6, 3);
    return;
  }
  const V3 mouth = at(cup, a, 0.44 * r, (skullcap ? 0.37 : 0.21) * r);
  draw.tube(cup, mouth, 0.126 * r, 0.197 * r, tips, 6);
  draw.bead(mouth, dir, 0.195 * r, 0.093 * r, tips * 0.49, 6, 3);
  const BladeStyle petal{.panel = 1, .shape = 0.41, .flare = 0.69, .rows = 4, .cols = 2, .tip_colour = tips};
  BladeStyle large = petal;
  large.rows = 6;
  large.cols = 4;
  if (!sage) {
    BladeStyle hood = large;
    hood.fold = -0.91;
    draw.blade(at(mouth, a, -0.11 * r, 0.087 * r), up, dir, (bugle ? 0.2 : 0.53) * r, 0.238 * r, -0.034 * r,
               (selfheal || skullcap ? 0.235 : 0.168) * r, tips, hood);
  }
  const bool broad = bugle || skullcap || sage;
  const V3 lip = at(mouth, a, -0.056 * r, -0.098 * r);
  large.notch = bugle ? 0.16 : 0;
  large.ripple = 0.08;
  large.tip_colour = margin;
  draw.blade(lip, up, dir, (broad ? 0.59 : 0.43) * r, (broad ? 0.285 : 0.192) * r, -0.24 * r, -0.035 * r,
             throat, large);
  for (int sign : {-1, 1}) {
    draw.blade(mouth, up, radial(a + sign * 0.83), 0.31 * r, 0.114 * r, -0.126 * r, 0, throat, petal);
    if (skullcap)
      for (double d : {0.16, 0.26, 0.36}) {
        const V3 spot = at(lip, a + sign * 0.36, d * r, (-0.38 * d - 0.022) * r);
        draw.bead(spot, up, 0.034 * r, 0.021 * r, tips, 6, 3);
      }
    if (sage || hyssop || bugle)
      for (double length : {0.7, 1.0}) {
        const V3 end = at(mouth, a + sign * (0.69 - 0.49 * length), (bugle ? 0.31 : 0.56) * r * length,
                          (sage ? 0.46 : 0.21) * r * length);
        draw.tube(mouth, end, 0.02 * r, 0.014 * r, filament, 3);
        draw.bead(end, dir, 0.036 * r, 0.053 * r, bugle ? throat : filament, 4, 2);
      }
  }
}

void Mint::tier(const V3& node, double a, int level, double scale, bool focus) {
  const double t = double(level) / (tiers - 1);
  const double r = (size + min(0.32 * size, 0.58 * line)) * scale * (1 - 0.31 * pow(t, 5));
  const int per_side = basil ? 8 : 3;
  // Overlapping calyces make the persistent dark axis of each head.
  if (basil || selfheal || hyssop || betony)
    draw.bead(node + up * (0.37 * r), up, 0.33 * r, 0.56 * r, core, 9, 5, "cone");
  for (double side : {0.0, PI}) {
    if (selfheal || hyssop || sage || betony)
      draw.blade(node, up, radial(a + side), r * 0.68, r * (selfheal ? 0.57 : 0.22), r * 0.71, -0.14 * r,
                 core, {.shape = selfheal ? 0.33 : 0.67, .fold = 0.43, .rows = 6});
    // Skullcap keeps full-size leaves and turns the blooms across the leaf pair at each node.
    if (sage || skullcap) {
      const V3 joint = at(node, a + side, 0.23 * r, 0.17 * r);
      draw.tube(node, joint, 0.077 * r, 0.068 * r, stalk, 4);
      const double facing = sage ? phase : a + PI / 2;
      const bool closed = random() < (t == 1 ? 0.93 : 0.13);
      const double radius = r * vary();
      const double lift = 0.23 + 0.28 * random();
      floret(joint, facing + (side ? 0.24 : -0.24), radius, lift, closed && !focus);
      continue;
    }
    for (int k = 0; k < per_side; ++k) {
      const double angle = a + side + (k - (per_side - 1) / 2.0) * PI / per_side;
      const bool front = focus && !side && k == per_side / 2;
      const bool closed = random() < (t == 1 && !basil ? 0.9 : hyssop ? 0.28 : 0.15);
      const double lift = basil ? 0.19 + 0.92 * random() : 0.21 + 0.37 * random();
      const double direction = angle + 0.34 * (random() - 0.5);
      const double radius = r * vary(0.76);
      floret(node, direction, radius, lift, closed && !front);
    }
  }
}

void Mint::shoot(const V3& root, double angle, double reach, double height, int index, bool lateral) {
  const double bend = (0.5 - random()) * 0.14;
  const double scale = lateral ? 0.74 : 1;
  const int levels = lateral ? 3 : betony || bugle ? 2 : creeping ? 4 : 7;
  const bool branching = balm || (sage && index % 2 == 0) || ((hyssop || skullcap) && !index);
  // Betony's lower whorl is separated from the main spike.
  const int gap = betony ? 2 : 0;
  V3 last = root;
  for (int j = 0; j < levels + tiers; ++j) {
    const int level = j - levels;
    const double progress = double(level + (level > 0 ? gap : 0)) / (tiers - 1 + gap);
    const double t = level < 0 ? stature * (j + 0.42 + 0.37 * random()) / (levels + 0.54)
                               : stature + (1 - stature) * progress;
    V3 node = at(root, angle, reach * (t + 0.22 * sin(PI * t)), t * height);
    node += radial(angle + PI / 2) * (bend * sin(PI * t));
    node.x += p.lean * height * t + wind * height * t * t;
    const double width = max(line, girth * scale * (1 - 0.55 * t));
    draw.tube(last, node, width, width, level > 0 && (hyssop || selfheal) ? core : stalk, 4);
    last = node;
    const double b = angle + j * PI / 2 + 0.47 * random();
    if (level < 0 || basil || skullcap || balm || bugle || (selfheal && !level)) {
      const double taper = balm || skullcap || basil || selfheal ? 0.58 : 0.78;
      const double leaf_scale = scale * (betony ? 0.58 : bugle ? 0.73 : 1.15) * (1 - taper * pow(t, 3));
      for (double d : {b, b + PI}) {
        const double rise = 0.29 * t - 0.24 + 0.63 * (random() - 0.5);
        foliage(node, d, leaf_scale, rise);
      }
    }
    // Keep the front flower of the central whorl open.
    if (level >= 0) tier(node, b, level, scale, !index && !lateral && level == tiers / 2);
    if (!lateral && branching && j == levels - 3)
      for (double d : {b, b + PI}) {
        const double side_reach = p.spread * 0.254 * vary();
        const double side_height = height * (1 - t) * 0.79 * vary(0.28);
        shoot(node, d, side_reach, side_height, index, true);
      }
  }
}

void Mint::grow() {
  const double density = p.density * (p.variant == "sparse" ? 0.5 : p.variant == "peak" ? 1.4 : 1);
  const int count = density ? max(1, int(rounded(s.number("stems") * density))) : 0;
  for (int i = 0; i < count; ++i) {
    const double a = phase + turn * i + 0.31 * random();
    const double spread = p.spread * sqrt(double(i) / count) * (wind ? 0.86 : 1);
    const V3 foot = radial(a) * (spread * (creeping ? 0.54 : betony ? 0.21 : 0.1));
    if (creeping && i) {
      const V3 runner = at(foot, a + PI, spread * 0.25, 0.029);
      draw.tube({}, runner, girth, girth, stalk, 4);
      draw.tube(runner, foot, girth, girth, stalk, 4);
      foliage(runner, a + PI / 2, 0.47, 0.24);
    }
    if (bugle || betony || selfheal)
      for (int j = 0; j < 8; ++j) foliage(foot, a + turn * j, 1 - 0.046 * j, 0.031 + 0.135 * j, true);
    const double reach = spread * (creeping ? 0.13 : betony ? 0.33 : 0.52);
    const double top = 1 - size * (balm ? 2.35 : basil ? 1.7 : 0.95);
    const double height = top * (i ? 0.66 + 0.32 * random() : 1);
    shoot(foot, a, reach, height, i, false);
  }
}

}  // namespace

void drawUkMints(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  // Sub-pixel square stems would disappear between rows on a small atlas tile.
  const double line = is_picture ? 2.8 * s.number("spread") / p.resolution : 0;
  Mint{p, s, random, Surfaces(sink, p), line}.grow();
}

}  // namespace treegen
