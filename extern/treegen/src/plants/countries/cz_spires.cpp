// Czech flower spikes, bells and primulas. Ported from plants/countries/cz-spires.js.
#include "plants/directions.hpp"
#include "plants/flowers.hpp"
#include "plants/surfaces.hpp"
#include "table.hpp"

namespace treegen {
namespace {

using std::abs, std::cos, std::max, std::pow, std::sin;

// Here the azimuth starts along the first direction in the frame of an upright stem.
const Frame horizontal(up);

// Axial distance and radius in units of corolla length. The last ring follows the lobes.
struct Ring {
  double z, width;
};

std::span<const Ring> profile(std::string_view form) {
  static constexpr Ring patula[] = {{0, .09}, {.24, .19}, {.44, .33}, {.51, .39}};
  static constexpr Ring peach[] = {{0, .11}, {.22, .36}, {.5, .49}, {.76, .54}, {.81, .55}};
  static constexpr Ring digitalis[] = {{0, .09}, {.21, .15}, {.42, .295}, {.63, .343}, {.81, .317}, {.86, .32}};
  static constexpr Ring echium[] = {{0, .09}, {.39, .155}, {.69, .287}, {.8, .302}};
  static constexpr Ring officinale[] = {{0, .09}, {.38, .161}, {.71, .237}, {.93, .202}, {.96, .213}};
  static constexpr Ring pannonica[] = {{0, .11}, {.26, .197}, {.52, .236}, {.78, .246}, {.82, .238}};
  if (form == "patula") return patula;
  if (form == "peach") return peach;
  if (form == "digitalis") return digitalis;
  if (form == "echium") return echium;
  if (form == "officinale") return officinale;
  if (form == "pannonica") return pannonica;
  return {};
}

struct Shoot {
  const Recipe& p;
  bool primula;
  double angle, extent, height, curve;
  V3 dir = horizontal(angle), side = horizontal(angle + PI / 2);

  V3 at(double t) const {
    const double reach = (primula ? .052 : .159) + .391 * t + .087 * sin(t * PI);
    V3 point = dir * (extent * reach) + up * (height * t) + side * (curve * sin(PI * t));
    if (p.variant == "windswept") point.x = point.x * (1 - .26 * t) + .226 * p.spread * t * t;
    point.x += p.lean * point.y;
    return point;
  }
};

struct Spires {
  const Recipe& p;
  const Row& s;
  Random& random;
  Surfaces draw;
  double stroke;  // At least a texel to keep fine pedicels continuous on small cards.
  bool fine = !stroke || p.resolution >= 1024;

  std::string_view form = s.text("form");
  std::span<const Ring> rings = profile(form);
  bool spreading = form == "patula", peach = form == "peach", fox = form == "digitalis";
  bool sage = form == "clary", viper = form == "echium", mullein = form == "nigrum";
  bool comfrey = form == "officinale", gentian = form == "pannonica";
  bool cowslip = form == "veris", primula = cowslip || form == "elatior";
  bool buds = p.variant == "buds", dry = p.variant == "dry";
  double fade = dry ? .95 : p.variant == "faded" ? .47 : 0;
  Colour leaf = Colour(p.leaf).lerp(Colour("#b59453"), fade);
  Colour tips = Colour(p.tips).lerp(Colour("#c89562"), fade);
  Colour core = Colour(s.text("core")).lerp(Colour("#925735"), fade);
  Colour stalk = leaf.lerp(Colour(mullein ? "#572439" : "#d4d882"), mullein ? .67 : .21);
  int count = int(s.number("count"));
  double size = s.number("size"), blade_length = s.number("bladeLength"), blade_width = s.number("bladeWidth");

  double vary(double range = .48) { return 1 + (random() - .5) * range * p.variation; }
  void stem(const V3& a, const V3& b, double width, double end) {
    draw.tube(a, b, max(width, stroke), max(end, stroke), stalk, sage ? 4 : 5);
  }
  void stem(const V3& a, const V3& b, double width) { stem(a, b, width, width); }
  void broadLeaf(const V3& root, const V3& side, double length, double width, double rise, double arch,
                 double angle, const Colour& colour);
  void foliage(const V3& base, double angle, double scale, double slope);
  void bell(const V3& base, const V3& axis, double r, const Colour& colour);
  void lips(const V3& base, const V3& axis, double r, const Colour& colour);
  void openFace(const V3& base, const V3& axis, double r, const Colour& colour);
  void bloom(const V3& base, const V3& axis, bool closed = false, double scale = 1);
  void umbel(const V3& head, double angle);
  void raceme(const Shoot& shoot);
  void whorls(const Shoot& shoot);
  void coils(const Shoot& shoot);
  void spike(const Shoot& shoot);
  void grow(const Shoot& shoot, int index);
};

// Puckered rosettes, heart-shaped mullein bases and the gentian's pleats share a continuous central rib.
void Spires::broadLeaf(const V3& root, const V3& side, double length, double width, double rise, double arch,
                       double angle, const Colour& colour) {
  const V3 across = side.cross(up);
  const int rows = fine ? (gentian ? 10 : 18) : 8;
  const int cols = fine && gentian ? 8 : 4;
  const double flare = primula ? .97 : gentian ? -.12 : -.86;
  for (int j = 0; j <= rows; ++j) {
    const double t = double(j) / rows;
    const double w = width * (.014 + pow(sin(t * PI), gentian ? .83 : .49) * (1 + flare * (t - .5)));
    const V3 mid = root + side * (length * t) + up * (rise * t + 4 * arch * t * (1 - t));
    for (int i = 0; i <= cols; ++i) {
      const double x = i * 2.0 / cols - 1, edge = abs(x);
      const bool rib = !x || (gentian && i % 2 == 0);
      const double pleat = gentian ? .36 * x * x + (rib ? -.055 : .041)
                                   : .22 * edge + .091 * sin(17 * t + angle + 5 * x) * edge;
      const double tooth = gentian || j % 2 ? 1 : 1 - .09 * edge;
      V3 point = mid + across * (w * x * tooth) + up * (w * (pleat + .27 * t * x * sin(angle)));
      if (mullein || sage) point += side * (-w * edge * pow(1 - t, 4));
      const Colour shade = colour * (.72 + .39 * t + (rib ? .47 : .084 * sin(j + i)));
      draw.sink().vertex(point * p.height, up, .514 + .222 * i / cols, .514 + .222 * t, shade);
      if (i && j) draw.stitch(draw.sink().count - 1, cols);
    }
  }
}

void Spires::foliage(const V3& base, double angle, double scale, double slope) {
  const V3 side = horizontal(angle);
  const double length = blade_length * scale * vary();
  const double width = blade_width * scale * vary();
  const double rise = length * (slope + .36 * random());
  const Colour colour = leaf * vary(1.25);
  const bool broad = primula || sage || mullein;
  const double petiole = broad ? (mullein ? .34 : .2) : 0;
  const V3 root = base + side * (length * petiole) + up * (rise * petiole);
  if (petiole) stem(base, root, width * .093, width * .071);
  const double reach = length * (1 - petiole), lift = rise * (1 - petiole);
  const double arch = length * (gentian || comfrey ? .26 : .17);
  if (broad || gentian) return broadLeaf(root, side, reach, width, lift, arch, angle, colour);
  draw.blade(root, up, side, reach, width, lift, arch, colour,
             {.serration = fox ? .091 : 0, .shape = .71, .fold = .23, .flare = peach ? .22 : -.36,
              .ripple = comfrey ? .18 : .056, .rows = fox && fine ? 14 : 8, .cols = fine ? 4 : 2,
              .phase = angle, .torsion = .43 * sin(angle)});
}

void Spires::bell(const V3& base, const V3& axis, double r, const Colour& colour) {
  const V3 across = axis.cross(up).normalized();
  const V3 down = axis.cross(across);
  const auto around = [&](double a) { return across * sin(a) + down * cos(a); };
  const int sides = count * (fine && !viper && !comfrey ? 6 : 4);
  for (size_t j = 0; j < rings.size(); ++j) {
    const auto [z, width] = rings[j];
    const bool rim = j + 1 == rings.size();
    for (int i = 0; i <= sides; ++i) {
      const double a = 2 * PI * i / sides, ridge = cos(count * a);
      double h = z, radius = width * (1 + .05 * ridge);
      if (rim) {
        const double lobe = pow(.5 + .5 * ridge, spreading || gentian ? 1.51 : .68);
        h += lobe * (1 - z);
        radius += lobe * (spreading ? .38 : peach ? .083 : .042);
        if (fox) h += .146 * pow(max(0.0, cos(a)), 5);
        if (viper) h -= .148 * cos(a);
      }
      const V3 point = base + axis * (h * r) + around(a) * (r * radius);
      Colour shade = colour * (.65 + .46 * z + .11 * ridge);
      if (spreading || peach) shade = shade.lerp(core, .52 * pow(1 - z, 3));
      if (!j) shade *= .44;
      if (comfrey && rim) shade = shade.lerp(core, .68);
      draw.sink().vertex(point * p.height, up, .764 + .222 * i / sides, .514 + .222 * z, shade);
      if (i && j) draw.stitch(draw.sink().count - 1, sides);
    }
  }
  if (spreading || peach) {
    const V3 style = base + axis * (r * (spreading ? .58 : .77));
    draw.tube(base, style, .035 * r, .021 * r, core, 5);
    for (int i = 0; i < 3; ++i) {
      const V3 fork = style + axis * (r * .141) + around(2 * PI * i / 3) * (r * .089);
      draw.tube(style, fork, .025 * r, .018 * r, core, 4);
    }
  }
  if (viper) {
    for (int i = 0; i < 4; ++i) {
      const V3 side = around((i - 1.5) * .88);
      const V3 tip = base + axis * (r * (1.19 + .116 * (i % 2))) + side * (.32 * r);
      draw.tube(base + axis * (.12 * r), tip, .019 * r, .012 * r, core, 4);
      if (fine) draw.bead(tip, axis, .032 * r, .053 * r, Colour("#ded4bf"), 4, 2);
    }
  }
  if (gentian) {
    const V3 style = base + axis * (.684 * r);
    draw.tube(base, style, .03 * r, .014 * r, Colour("#e3bd8c"), 4);
    draw.bead(style, axis, .044 * r, .071 * r, Colour("#f1dfaf"), 5, 3);
  }

  // Follow the corolla wall so the veins and spots stay on its surface.
  if (!fine || !(fox || gentian)) return;
  const auto wall = [&](int index, double a, double t) {
    const auto [z, w] = rings[index];
    const auto [next_z, next_w] = rings[index + 1];
    const double width = mix(w, next_w, t) * ((fox ? .948 : 1) + .05 * cos(count * a));
    return base + axis * (r * mix(z, next_z, t)) + around(a) * (width * r);
  };
  if (fox) {
    for (int i = -4; i <= 4; ++i) {
      const double a = .361 * i;
      V3 prev = wall(1, a, .33 + .21 * sin(i));
      for (int j = 1; j <= 6; ++j) {
        const double bend = .094 * sin(j * 1.94 + i * 5);
        const V3 point = wall((j + 1) / 2, a + bend, j % 2 ? .45 : 1);
        draw.tube(prev, point, .008 * r, .005 * r, core, 3);
        prev = point;
      }
    }
  } else {
    for (int i = 0; i < 18; ++i)
      draw.bead(wall(1 + i / 6, i * turn, .34 + .32 * sin(i * 8)), axis, .016 * r, .025 * r, core, 4, 2);
  }
}

void Spires::lips(const V3& base, const V3& axis, double r, const Colour& colour) {
  const V3 throat = base + axis * (.41 * r);
  const V3 vertical = (up - axis * axis.y).normalized();
  draw.tube(base, throat, .08 * r, .137 * r, colour, 7);
  draw.tube(throat, throat + axis * (.054 * r), .137 * r, .019 * r, colour * .55, 7);
  draw.blade(throat + vertical * (.111 * r), vertical, axis, .531 * r, .172 * r, .169 * r, .307 * r, colour,
             {.panel = 1, .shape = .39, .fold = -.87, .rows = 6});
  for (int j : {-1, 0, 1}) {
    const V3 dir = axis.turned(vertical, j * .65);
    draw.blade(throat - vertical * (.104 * r), vertical, dir, (j ? .236 : .421) * r, .134 * r, -.052 * r,
               -.083 * r, colour,
               {.panel = 1, .notch = .14, .shape = .52, .fold = .37, .rows = 4, .cols = 2, .tip_colour = core});
  }
}

void Spires::openFace(const V3& base, const V3& axis, double r, const Colour& colour) {
  const Frame around(axis);
  const V3 centre = base + axis * (primula ? .76 * r : .19 * r);
  if (mullein) draw.tube(base, centre, .17 * r, .136 * r, colour, 5);
  if (primula) {
    const V3 shoulder = base + axis * (.375 * r);
    const Colour pale = leaf.lerp(Colour("#fff5b7"), cowslip ? .54 : .13);
    const double width = r * (cowslip ? .287 : .179);
    draw.tube(base, shoulder, .086 * r, width, pale, 5);
    draw.tube(shoulder, base + axis * (.624 * r), width, .139 * r, pale, 5);
    draw.tube(shoulder, centre, .098 * r, .144 * r, colour, 8);
    for (int i = 0; i < 5; ++i)
      draw.blade(base, around(i * .4 * PI), axis, .711 * r, .047 * r, .147 * r, width * .66, leaf,
                 {.shape = .54, .rows = 5, .cols = 2});
  }
  draw.bead(centre, axis, r * (mullein ? .213 : .118), .073 * r, core, 7, 3);
  if (primula) draw.bead(centre + axis * (.074 * r), axis, .045 * r, .027 * r, colour, 6, 3);
  for (int j = 0; j < 5; ++j) {
    const V3 dir = around(j * 2 * PI / 5);
    const double length = mullein ? 1 - .16 * cos(j * 2 * PI / 5) : cowslip ? .376 : .59;
    draw.blade(centre, axis, dir, r * length, r * length * .472, (cowslip ? .279 : .114) * r,
               r * (mullein ? .08 : -.018), colour,
               {.panel = 1, .notch = primula ? .134 : 0, .shape = .48, .fold = .29, .flare = .87,
                .ripple = mullein ? .17 : .04, .rows = fine && primula ? 8 : 4, .cols = 4, .phase = double(j)});
    if (mullein) {
      const V3 filament = centre + dir * (.242 * r) + axis * (r * (.326 + .061 * (j % 2)));
      draw.tube(centre, filament, .094 * r, .063 * r, core, 5);
      if (fine) draw.bead(filament, dir, .062 * r, .084 * r, Colour("#ff8d19"), 5, 3);
    } else if (cowslip) {
      draw.blade(centre + axis * (.024 * r), axis, dir, .206 * r, .054 * r, .155 * r, -.018 * r,
                 core, {.panel = 1, .rows = 4, .cols = 2});
    }
  }
}

void Spires::bloom(const V3& base, const V3& axis, bool closed, double scale) {
  const double r = size * vary(.34) * scale;
  const Colour colour = tips * vary(.81);
  const bool bud = closed || buds;
  const double calyx = primula ? .156 : mullein ? .27 : .142;
  draw.bead(base - axis * (calyx * r * .31), axis, calyx * r, calyx * r, leaf, 5, 2);
  if (!bud && !dry && !rings.empty())
    draw.bead(base + axis * (.151 * r), axis, .149 * r, .046 * r, colour * .41, 8, 2);
  if (fine && !rings.empty() && !viper) {
    const Frame around(axis);
    for (int j = 0; j < 5; ++j)
      draw.blade(base, around(j * .4 * PI), axis, (peach ? .162 : .28) * r, .072 * r,
                 (gentian || peach ? .354 : .221) * r, .081 * r, leaf, {.flare = -.68, .rows = 3, .cols = 2});
  }
  if (dry || bud) {
    const Colour shade = dry ? core : viper ? core.lerp(leaf, .19) : colour.lerp(leaf, .32);
    draw.bead(base + axis * (r * (dry ? .17 : .27)), axis, calyx * r, r * (dry ? .226 : .363),
              shade, 5, 3, dry ? "ribbed" : "cone");
  } else if (primula || mullein) openFace(base, axis, r, colour);
  else if (sage) lips(base, axis, r, colour);
  else bell(base, axis, r, colour);
}

// Cowslip pedicels bend through a narrower fan than the more outward-facing oxlip flowers.
void Spires::umbel(const V3& head, double angle) {
  const int flowers = cowslip ? 9 : 7;
  for (int j = 0; j < flowers; ++j) {
    const double t = double(j) / (flowers - 1);
    const V3 dir = horizontal(angle + sin(j * turn) * (cowslip ? 1.36 : 2.24));
    const V3 elbow = head + dir * .039 + up * (.064 + .07 * t);
    const V3 base = elbow + dir * (.069 - .042 * t) + up * (.089 * t - .054);
    stem(head, elbow, .0054, .004);
    stem(elbow, base, .004, .0034);
    const double pitch = dry ? 1.7 : (cowslip ? -1.45 : -.89) + t * 1.69;
    bloom(base, (dir + up * pitch).normalized(), j == flowers - 1);
  }
}

void Spires::raceme(const Shoot& shoot) {
  const int flowers = fox ? 13 : spreading ? 6 : 5;
  for (int j = 0; j < flowers; ++j) {
    const double t = double(j) / (flowers - 1);
    const double angle = shoot.angle + (fox ? sin(j * turn) * 1.04 : j * turn) + .27 * sin(5 * j + shoot.angle);
    const V3 dir = horizontal(angle);
    const V3 root = shoot.at(1 - (1 - t) * (spreading ? .422 : .351) * (1 - .24 * t));
    const double reach = (spreading ? .174 - .132 * t : fox ? .039 : .061) * vary();
    const double lift = spreading ? .271 * (1 - t) + .018 : .021 - .007 * cos(j * 5);
    const V3 joint = root + dir * (reach * .49) + up * (lift * .55 + (spreading ? -.009 : .018));
    const V3 base = root + dir * reach + up * lift;
    stem(root, joint, .002, .0016);
    stem(joint, base, .0016, .0013);
    draw.blade(root, up, dir, .046, .005, .029, .009, leaf, {.rows = 4, .cols = 2});
    const double pitch = spreading ? .37 + random() : fox ? -.98 + t * .61 : -.75 + .89 * t;
    bloom(base, (dir + up * pitch).normalized(), j == flowers - 1, 1 - .13 * t);
    if (spreading && j % 2 == 0) {
      const V3 fork = horizontal(shoot.angle + j * turn + 1.32);
      const V3 tip = joint + fork * .074 + up * (.113 - .074 * t);
      stem(joint, tip, .0014);
      bloom(tip, (fork + up * 1.24).normalized(), j == 4, .91);
    }
  }
}

void Spires::whorls(const Shoot& shoot) {
  const int levels = gentian ? 3 : 7;
  for (int j = 0; j < levels; ++j) {
    const double t = double(j) / (levels - 1), angle = shoot.angle + j * PI / 2;
    const V3 root = shoot.at(1 - (1 - t) * (gentian ? .298 : .44) * (1 - t * .32));
    for (double a : {angle, angle + PI})
      foliage(root, a, gentian ? .53 - .25 * t : .18 - .09 * t, .42);
    const int flowers = gentian && j < 2 ? 4 : count;
    for (int i = 0; i < flowers; ++i) {
      const V3 dir = horizontal(angle + 2 * PI * i / flowers + random() * .15);
      const V3 base = root + dir * (gentian ? .028 : .008) + up * .006;
      stem(root, base, .0026);
      const double pitch = gentian ? 1.63 + random() * 1.09 : .13 + random() * .48;
      const bool closed = !gentian && (j == levels - 1 || (i + j * 3) % 7 == 0);
      bloom(base, (dir + up * pitch).normalized(), closed, 1 - .102 * t);
    }
    if (gentian && j == levels - 1) bloom(root, (up + horizontal(angle) * .09).normalized(), true);
  }
}

// Successive cymes shorten towards the top of the bugloss spike.
// Comfrey carries drooping coils on longer axillary branches.
void Spires::coils(const Shoot& shoot) {
  const int clusters = comfrey ? 4 : 13;
  const double rise = comfrey ? .082 : .029;
  for (int i = 0; i < clusters; ++i) {
    const double t = double(i) / (clusters - 1), angle = shoot.angle + i * turn;
    const V3 dir = horizontal(angle), cross = dir.cross(up);
    const V3 root = shoot.at(1 - (1 - t) * (comfrey ? .34 : .493));
    const double length = (comfrey ? .122 : .067 - t * .042) * (1 + .13 * sin(angle));
    V3 prev = root + dir * (length * .47) + up * rise;
    stem(root, prev, comfrey ? .004 : .0028);
    foliage(root, angle, comfrey ? .358 : .35 - .21 * t, comfrey ? .22 : .74);
    const int flowers = comfrey ? 8 : 5;
    for (int j = 0; j < flowers; ++j) {
      const double u = (j + 1.0) / flowers;
      const V3 joint = root + dir * (length * (.47 + .67 * sin(2.18 * u)))
                     + up * (rise + length * (.44 * u - .56 * u * u));
      stem(prev, joint, .0023);
      prev = joint;
      const double pitch = comfrey ? -2.43 : .76 + .37 * cos(j + i);
      const V3 axis = (dir + cross * (j % 2 ? .83 : -.83) + up * pitch).normalized();
      const V3 base = joint + axis * (comfrey ? .014 : .008);
      stem(joint, base, .0016);
      const bool closed = j >= flowers - (comfrey ? 3 : 2) || (viper && i == clusters - 1);
      bloom(base, axis, closed, 1.1 - .35 * u);
    }
  }
}

void Spires::spike(const Shoot& shoot) {
  for (int j = 0; j < 47; ++j) {
    const double t = j / 46.0;
    const V3 root = shoot.at(.54 + .46 * t);
    const V3 dir = horizontal(shoot.angle + j * turn);
    const V3 base = root + dir * (.014 - .009 * t) + up * .014;
    stem(root, base, .0021);
    bloom(base, (dir + up * (.21 + .46 * t)).normalized(), t > .82 || j % 4 == 0);
    draw.bead(base + up * .003, dir, .0046, .0058, leaf * 1.35, 5, 3);
  }
}

void Spires::grow(const Shoot& shoot, int index) {
  const double radius = primula ? .011 : spreading || peach ? .0029 : comfrey || gentian ? .0076 : .0051;
  for (int j = 0; j < 8; ++j)
    stem(shoot.at(j / 8.0), shoot.at((j + 1) / 8.0), radius * (1 - j / 16.0), radius * (1 - (j + 1) / 16.0));
  if (viper && fine) {
    const Colour bristle = leaf.lerp(Colour("#e5d7a2"), .67);
    for (int j = 0; j < 74; ++j) {
      const double t = (j + 1) / 75.0;
      const V3 side = horizontal(shoot.angle + j * turn);
      const V3 start = shoot.at(t) + side * (radius * (.84 - .42 * t));
      draw.tube(start, start + side * .004 + up * .005, .00093, .00014, bristle, 3);
    }
  }
  const int basal = primula ? (index ? 0 : 13) : mullein ? 9 : 5;
  for (int j = 0; j < basal; ++j)
    foliage(shoot.at(.016), shoot.angle + j * turn, 1 - .29 * j / basal, .012 + .67 * j / basal);
  if (primula) return umbel(shoot.at(1), shoot.angle);

  const bool pairs = sage || gentian;
  const int nodes = pairs ? (sage ? 2 : 4) : peach ? 13 : 9;
  for (int j = 0; j < nodes; ++j) {
    const double t = (j + .92 + .08 * sin(j * turn + shoot.angle)) / nodes;
    const double level = t * (sage ? .386 : mullein ? .463 : .57);
    const V3 root = shoot.at(level);
    const double angle = shoot.angle + j * (pairs ? PI / 2 : turn) + .21 * cos(j + shoot.angle);
    const double scale = (gentian ? .95 : .98) - (gentian ? .28 : mullein ? .69 : .49) * t;
    foliage(root, angle, scale, .06 + .52 * t);
    if (pairs) foliage(root, angle + PI, scale, .06 + .52 * t);
    if (comfrey) {
      // A decurrent margin continues down the internode as a narrow wing.
      const V3 internode = shoot.at(max(0.0, level - .09)) - root;
      draw.blade(root, horizontal(angle), internode, 1, .002, 0, .014 * scale, leaf, {.rows = 5, .cols = 2});
    }
  }
  if (pairs) whorls(shoot);
  else if (comfrey || viper) coils(shoot);
  else if (mullein) spike(shoot);
  else raceme(shoot);
}

}  // namespace

void drawCzSpires(const Recipe& p, const Row& s, Sink& sink, Random& random, bool is_picture) {
  const double stroke = is_picture ? 2.3 * s.number("spread") / (p.resolution - 8) : 0;
  Spires plant{p, s, random, Surfaces(sink, p), stroke};
  const double density = p.density * (p.variant == "sparse" ? .5 : p.variant == "peak" ? 1.4 : 1);
  const int stems = density ? std::max(1, int(rounded(s.number("stems") * density))) : 0;
  const double phase = random() * 2 * PI;
  for (int i = 0; i < stems; ++i) {
    const double angle = phase + i * turn + .26 * random();
    const double extent = p.spread * std::sqrt((i + .37) / stems);
    const double height = s.number("stature") * (i ? .747 + .25 * random() : .958 + .042 * random());
    const double curve = .39 * extent * p.variation * (2 * random() - 1);
    plant.grow({p, plant.primula, angle, extent, height, curve}, i);
  }
}

}  // namespace treegen
