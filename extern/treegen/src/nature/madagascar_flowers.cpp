// Flowers of Madagascar: star orchids, the jewel plant and crowns of thorns. Ported from
// nature/madagascar-flowers.js.
#include "nature/forms.hpp"
#include "nature/orchid.hpp"
#include "nature/organs.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour ivory("#fffbea"), pollen("#f6b82e");

// Long-spurred orchids: how long and wide their tepals are, their lip and its width, the spur and the whole flower.
struct Comet {
  std::string_view form;
  double length, width, lip, broad, spur, size, flip = 1;
};
constexpr Comet comets[] = {
    {"sesquipedale", 1, 0.17, 0.82, 0.33, 0.62, 1.05}, {"eburneum", 0.92, 0.105, 0.86, 0.55, 0.12, 1.15, -1},
    {"leonis", 1, 0.15, 0.85, 0.5, 0.34, 0.95},        {"magdalenae", 1, 0.24, 1, 0.46, 0.24, 0.9},
    {"citrata", 0.8, 0.3, 0.85, 0.42, 0.055, 1},       {"articulata", 1, 0.22, 0.95, 0.28, 0.297, 1},
    {"fastuosa", 1, 0.2, 1, 0.27, 0.24, 1.15},         {"viguieri", 1.05, 0.085, 0.85, 0.46, 0.214, 1},
};

void addStar(Brush& b, const V3& at, double a, double r) {
  const Comet& comet = *std::ranges::find(comets, b.form, &Comet::form);
  const V3 axis = polar(a, 1, b.form == "citrata" ? -0.2 : 0.1).normalized(), side = polar(a + PI / 2);
  const bool is_plain = b.form == "viguieri" || b.form == "eburneum";
  addOrchidFlower(b, at, axis, r * comet.size,
                  {.sepal = {comet.length, comet.width, 0.3, 2.3},
                   .petal = {comet.length * 0.92, comet.width * 0.95, 0.3, 1.24}, .lip = "shell",
                   .tint = is_plain ? b.accent : b.accent.lerp(Colour("#ffffff"), 0.5),
                   .lip_tint = Colour("#fffef4"), .curl = 0.05, .flip = comet.flip, .lip_length = comet.lip,
                   .lip_width = comet.broad});
  // The nectar spur leaves the back of the lip and falls in a slow curve.
  b.sweep(
      [&](double t) {
        return at + axis * (-r * 0.4 * sin(PI * pow(t, 0.7)) * (1 - 0.6 * t)) +
               side * (comet.spur * 0.07 * sin(4 * t)) + upward * (-comet.spur * pow(t, 1.2));
      },
      [&](double t) { return r * (0.045 - 0.022 * t); }, ivory.lerp(Colour("#b8c98a"), 0.45),
      {.rows = 11, .cols = 5, .tile = 3});
}

void starOrchids(Brush& b) {
  const std::string_view f = b.form;
  const bool is_tiny = f == "citrata", is_wide = f == "fastuosa", is_chain = is_tiny || is_wide || f == "articulata";
  const bool is_fan = f == "leonis", is_erect = f == "eburneum", is_low = f == "magdalenae";
  const bool is_comet = f == "sesquipedale", is_short = is_chain || is_fan;
  const int leaves = is_fan || is_low ? 9 : is_chain ? 7 : is_erect ? 15 : 12;
  const V3 top = upward * (is_chain ? 0.09 : is_fan ? 0.14 : is_low ? 0.2 : 0.55);
  // The woody lower stem sends silvery roots over its support.
  b.stem({}, top, is_short ? 0.018 : 0.026, 0.016, b.base.lerp(Colour("#8a7f62"), 0.45));
  for (int i = 0; i < (is_short ? 6 : 8); i++) {
    const double a = b.phase + i * golden, h = top.y * (0.1 + 0.5 * b.rng());
    const double reach = (is_short ? 0.12 : 0.17) * (0.7 + 0.6 * b.rng());
    b.sweep(
        [&](double t) {
          return polar(a + 0.5 * sin(4 * t + i), 0.012 + reach * t, h * pow(1 - t, 1.6) + 0.02 * sin(PI * t));
        },
        [](double t) { return 0.0075 * (1 - 0.55 * t); }, Colour("#b9bba2"), {.rows = 7, .cols = 5, .tile = 3});
  }
  for (int i = 0; i < leaves; i++) {
    const double q = double(i) / leaves;
    const V3 at = top * (0.126 + 0.874 * q);
    const double dir =
        b.phase + i % 2 * PI + (is_fan ? 0.05 : 0.18) * b.random() + (is_erect || f == "articulata" ? 1.09 : 0);
    if (is_fan) {
      // Fleshy leaves are flattened sideways and curve like sickles.
      addPulp(b, at, polar(dir, 1, 0.18 + 1.5 * q).normalized(), 0.34 * (0.85 + 0.25 * sin(PI * q)), 0.042, 0.011,
              b.base,
              {.face = polar(b.phase + PI / 2),
               .shape = [](double y) { return (1.02 - 0.25 * y) * sqrt(max(0.0, 1 - pow(y, 2.6))); }, .neck = 0.95,
               .keel = 0, .rows = 9, .cols = 8, .arc = i % 2 ? -0.3 : 0.3});
      continue;
    }
    const double length = (is_chain ? 0.34 : is_low ? 0.4 : 0.52) * (1 - 0.4 * q * q + 0.09 * b.random());
    b.blade(at, dir, length, length * (q * 1.14 - (is_chain ? 0.3 : 0.2)),
            length * (is_chain ? 0.25 : is_low ? 0.13 : 0.105), b.base,
            {.rows = 12, .cols = 6, .arch = length * 0.22, .fold = 0.5, .twist = 0.2 * b.random(), .power = 0.3,
             .flare = is_chain ? 0.43 : 0.05});
  }
  const int sprays = is_tiny ? 3 : f == "viguieri" ? 1 : 2;
  const int flowers = is_fan || is_comet || is_low ? 2 : is_wide ? 3 : b.count;
  const V3 start = top * (is_chain ? 0.5 : is_low ? 0.35 : 0.72);
  const double reach = is_tiny || is_wide ? 0.24 : is_chain || is_low ? 0.34 : is_fan || is_erect ? 0.3 : 0.4;
  const double rise = is_tiny ? -0.697 : is_wide ? 0.03 : is_chain ? -0.5 : is_erect ? 0.62 : 0.24;
  const double spread = is_tiny ? 0.8 : is_chain || is_erect ? 0.72 : 0.42;
  for (int j = 0; j < sprays; j++) {
    const double a = b.phase + 1.19 + j * (sprays == 2 ? 2.6 : 2.32) + (is_low ? 0.4 : 0);
    const auto path = [&](double t) {
      return start + polar(a, reach * sin(t * 1.45),
                           rise * pow(t, is_chain ? 1.5 : 1) + (is_chain ? 0.1 : 0.07) * sin(PI * t));
    };
    b.sweep(path, [](double t) { return 0.0065 - 0.0028 * t; }, b.base.lerp(Colour("#8f9a55"), 0.35),
            {.rows = 14, .cols = 6, .tile = 3});
    for (int i = 0; i < flowers; i++) {
      const V3 at = path(flowers > 1 ? 1 - double(i) / (flowers - 1) * spread : 1);
      const double facing = is_erect ? a + PI / 2 + (i % 2 ? PI : 0) + 0.12 * b.random()
                                     : a + (i % 2 ? 1 : -1) * ((is_chain ? 0.75 : 0.62) + 0.15 * b.random());
      const V3 centre = at + polar(facing, is_tiny ? 0.045 : is_erect ? 0.05 : 0.075, i % 2 ? 0.035 : 0.01);
      b.stem(at, centre, 0.0035, 0.0045, b.base);
      addStar(b, centre, facing, b.width * (1 - 0.07 * i * (is_chain ? 0 : 1)) * (1 + 0.05 * b.random()));
    }
  }
}

// Euphorbia leuconeura. A green, five-angled stem with bristly ridges ends in a crown of broad leaves with bright
// white veins.
void jewelPlant(Brush& b) {
  const auto path = [&](double t) { return polar(b.phase, 0.03 * sin(3 * t), 0.62 * t); };
  const auto radius = [](double t) { return 0.034 * (0.72 + 0.5 * sin(PI * min(1.0, 0.2 + 0.75 * t))); };
  SweepStyle skin{.rows = 22, .cols = 15, .tile = 3};
  skin.sculpt = [](const V3& at, const V3& centre, double, double a) {
    return centre.lerp(at, 1 + 0.2 * cos(5 * a));
  };
  skin.paint = [scar = Colour("#8a7a58")](double t, double a, const Colour& c, const V3&) {
    return (c * (0.9 + 0.16 * cos(5 * a)))
        .lerp(scar, 0.65 * clamp(1 - 3.2 * t) + 0.25 * pow(max(0.0, cos(5 * a)), 8));
  };
  b.sweep(path, radius, b.base.lerp(Colour("#6f8a4c"), 0.55), skin);
  for (int k = 0; k < 5; k++)
    for (int j = 0; j < 17; j++) {
      const double t = 0.12 + 0.86 * j / 17;
      const V3 d = polar(k * 2 * PI / 5), at = path(t) + d * (radius(t) * 1.15);
      for (int i = 0; i < 3; i++) {
        const V3 dir = (d + polar(k * 1.257 + 1.57, i - 1, 0.6 * b.random()) * 0.7).normalized();
        addNeedle(b, at, dir, 0.02, 0.0045, b.varied(Colour("#7b5138")));
      }
    }
  constexpr int leaves = 17;
  for (int i = 0; i < leaves; i++) {
    const double t = (i + 0.3) / leaves, a = b.phase + i * golden;
    const V3 from = path(0.76 + 0.24 * t) + polar(a) * 0.02;
    const V3 at = from + polar(a, 1, 0.2 + 2.2 * t * t).normalized() * 0.08;
    addPetiole(b, from, at, 0.0055, Colour("#a8515a"), {.rows = 3, .cols = 5});
    const double length = b.width * (1 - 0.3 * t) * (0.92 + 0.16 * b.rng());
    LaminaStyle leaf{.rows = 18, .cols = 8, .droop = 0.32, .fold = 0.3, .quilt = 0.006, .wave = 0.05};
    leaf.outline = [](double y, double, double) -> Rim {
      return {y + 0.03 * (1 - y), 0.2 * pow(max(0.0, sin(PI * pow(y, 1.05))), 0.62)};
    };
    leaf.paint = [&](double, double x, const Colour& c, int j) {
      if (abs(x) < 0.03) return c.lerp(b.accent, 0.9);
      return j % 3 == 0 ? c.lerp(b.accent, 0.72 * (1 - 0.75 * abs(x))) : c;
    };
    addLamina(b, at, polar(a, 1, -0.12 + 1.75 * t).normalized(), length, b.varied(b.base, 0.3), leaf);
  }
}

// Ribbed stems, most of them with thorns, and flowers of two round bracts.
void crownOfThorns(Brush& b) {
  const bool is_pink = b.form == "lophogona", is_spiny = b.form == "milii";
  const bool has_thorns = is_pink || is_spiny;
  const int stems = is_pink ? 3 : b.count;
  const Colour wood(is_pink ? "#866950" : is_spiny ? "#725344" : "#713f2b");
  for (int i = 0; i < stems; i++) {
    const double a = b.phase + i * golden, share = double(i) / stems;
    const auto path = [&](double t) {
      return polar(a, share * (is_spiny ? 0.558 : 0.423) * t + 0.038 * sin(t * 5.64),
                   t * (0.826 - 0.29 * share + 0.061 * sin(i * 11)));
    };
    const double r = is_pink ? 0.031 : is_spiny ? 0.021 : 0.013;
    SweepStyle skin{.rows = 21, .cols = 10};
    skin.sculpt = [](const V3& at, const V3& centre, double t, double angle) {
      return centre.lerp(at, 1 + 0.163 * cos(5 * angle + 0.89 * t) + 0.064 * sin(37 * t));
    };
    skin.paint = [](double t, double angle, const Colour& c, const V3&) {
      return c * (0.95 + 0.24 * cos(5 * angle) + 0.14 * cos(63 * t));
    };
    b.sweep(path, [&](double t) { return r * (1 - 0.61 * pow(t, 11)); }, wood, skin);
    for (int j = 0; has_thorns && j < 32; j++) {
      const V3 d = polar(a + j * golden, 1, 0.38), at = path(j / 34.0) + d * (r * 0.73);
      b.stem(at, at + d * (is_spiny ? 0.065 : 0.026), 0.006, 0.00019, wood, {.cols = 4});
    }
    const int leaves = is_pink ? b.count : is_spiny ? 11 : 17;
    for (int j = 0; j < leaves; j++) {
      const double t = double(j) / leaves, dir = a + (has_thorns ? j * golden : j % 2 * PI + PI * 0.5 * (j / 2));
      const double q = is_pink ? 0.611 : is_spiny ? 0.67 : 0.29;
      const V3 root = path(q + (1 - q) * (has_thorns ? t : 2.0 * (j / 2) / leaves));
      const double length = b.width * (1 + 0.14 * b.random() - 0.33 * pow(t, 4));
      const V3 at = root + polar(dir, length * 0.239, length * (0.51 * t - 0.16));
      b.stem(root, at, 0.006, 0.004, b.base);
      b.blade(at, dir, length, length * (t * 1.318 - 0.517), length * (is_pink ? 0.162 : 0.296), b.base,
              {.rows = 10, .cols = 6, .arch = 0.172 * length, .power = 0.677, .flare = 0.589});
    }
    for (int j = 0; j < (is_pink ? 12 : 5); j++) {
      const double dir = a + golden * j, reach = 0.065 + 0.036 * b.random();
      const V3 from = path(0.972), end = from + polar(dir, reach, 0.059 + 0.047 * b.random());
      b.stem(from, end, 0.005, 0.004, b.base);
      const V3 axis = polar(dir, 0.69, 0.738).normalized();
      for (const int sign : {-1, 1})
        b.bead(end + polar(dir + PI * 0.5) * (sign * 0.024), 0.035, 0.006, b.accent,
               {.axis = axis, .rows = 4, .cols = 10, .tile = 2});
      b.bead(end + axis * 0.006, 0.012, 0.012, pollen, {.rows = 4, .cols = 6});
    }
  }
}

}  // namespace

Form madagascarFlowerForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (isOneOf(f, {"sesquipedale", "eburneum", "leonis", "magdalenae", "citrata", "articulata", "fastuosa", "viguieri"}))
    return starOrchids;
  if (f == "leuconeura") return jewelPlant;
  return isOneOf(f, {"milii", "lophogona", "geroldii"}) ? crownOfThorns : nullptr;
}

}  // namespace treegen
