// The spiny thicket of Madagascar: zigzag shrubs, octopus trees and bottle shaped pachypodiums. Ported from
// nature/thicket.js.
#include "nature/forms.hpp"
#include "nature/organs.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour bone("#c2ae93");

// A zigzag has an abrupt bend at every node. The short terminal forks of the silver thicket instead taper to a point
// and carry no leaves.
void addZigzag(Brush& b, const V3& start, double a, double span, double r, int depth) {
  const bool is_silver = b.form == "stenoclada", is_comosa = b.form == "comosa";
  const double reach = span * (0.53 + 0.4 * b.random()), rise = span * ((is_comosa ? 0.41 : 0.72) + 0.31 * b.random());
  const V3 end = start + polar(a, reach, rise);
  const V3 joint = start.lerp(end, 0.52) + polar(a + PI * 0.5) * (span * (is_silver ? 0.08 : 0.283));
  b.stem(start, joint, r, 0.76 * r, b.base, {.cols = 5});
  b.stem(joint, end, 0.76 * r, depth ? 0.58 * r : 0.0005, b.base, {.cols = 5});
  if (is_comosa) {
    b.stem(joint, joint + polar(a - 1.3, 0.052, 0.025), 0.005, 0.0001, bone, {.cols = 4});
    if (!depth) b.blade(end, a, 0.032, 0.01, 0.011, b.accent, {.rows = 3, .cols = 2});
  } else if (!is_silver) {
    b.blade(joint, a + 1.5, 0.041, 0.014, 0.015, b.accent, {.rows = 4, .cols = 2, .flare = 0.7});
  } else if (depth <= 1) {
    b.stem(joint, joint + polar(a + 1.9, 0.041, 0.032), 0.007, 0.0002, b.accent, {.cols = 4});
  }
  if (!depth) return;
  addZigzag(b, end, a + 0.91 + 0.62 * b.random(), span * 0.77, 0.693 * r, depth - 1);
  addZigzag(b, joint, a - 1.54 + 0.38 * b.random(), span * 0.78, 0.652 * r, depth - 1);
}

void zigzags(Brush& b) {
  const bool is_silver = b.form == "stenoclada";
  const V3 foot = upward * (is_silver ? 0.26 : b.form == "comosa" ? 0.34 : 0.087);
  b.stem({}, foot, is_silver ? 0.084 : 0.044, 0.034, b.base * 0.62, {.cols = 10});
  for (int i = 0; i < b.count; i++)
    addZigzag(b, foot * (1 - 0.49 * i / b.count), b.phase + golden * i, b.width * (0.651 + 0.18 * b.random()),
              is_silver ? 0.035 : 0.018, b.close ? 5 : 4);
}

// Alluaudia dumosa. A short trunk forks again and again into thick, almost leafless grey rods with blunt tips and
// scattered short spines.
void addRod(Brush& b, const V3& at, const V3& dir, double length, double r, int depth) {
  const Colour grey = b.base.lerp(Colour("#9a8f7c"), 0.45);
  const V3 side = polar(b.phase + r * 5000, 0.14 * b.random());
  const auto path = [&](double t) {
    return at + dir * (length * t) + side * (length * sin(PI * t)) + upward * (0.12 * length * t * t);
  };
  b.sweep(path, [&](double t) { return r * (1 - 0.22 * t) * (depth ? 1 : 1 - 0.6 * max(0.0, (t - 0.86) / 0.14)); },
          b.varied(depth ? grey : grey.lerp(b.accent, 0.25), 0.3),
          {.rows = depth > 2 ? 7 : depth ? 5 : 8, .cols = depth > 2 ? 9 : 6, .tile = depth > 1 ? 0 : 3,
           .paint = [](double t, double a, const Colour& c, const V3&) {
             return c * (0.95 + 0.09 * cos(3 * a + 24 * t));
           }});
  for (int i = 0; depth < 3 && i < (b.close ? 22 : 11); i++) {
    const double t = (i + b.rng()) / 11.5;
    if (t > 0.96) continue;
    const V3 out = polar(i * golden, 1, 0.25).normalized();
    addNeedle(b, path(t) + out * (r * 0.75), out, 0.014, 0.0055, bone);
    if (!depth && i % 2)
      addNeedle(b, path(t) + out * (r * 0.8), (out + upward * 0.8).normalized(), 0.017, 0.013, b.accent);
  }
  if (!depth) return;
  const int n = depth > 1 ? 3 : 2;
  const double spin = b.rng() * PI * 2;
  for (int j = 0; j < n; j++) {
    V3 out = dir + polar(spin + j * 2 * PI / n + 0.5 * b.random(), depth > 3 ? 0.62 : 0.5);
    out.y = max(out.y, 0.72);
    const V3 from = path(j ? 0.98 - 0.2 * b.rng() : 1);
    const double reach = length * (depth == 4 ? 1.05 : 0.95) * (0.82 + 0.3 * b.rng());
    addRod(b, from, out.normalized(), reach, r * (j ? 0.7 : 0.78), depth - 1);
  }
}

void rods(Brush& b) { addRod(b, {}, (upward + polar(b.phase) * 0.06).normalized(), 0.17, 0.034, 4); }

// Tall trees of the spiny forest. Long unbranched arms carry rows of leaves.
void spinyTree(Brush& b) {
  const bool is_octopus = b.form == "didierea";
  const int arms = is_octopus ? b.count : b.count * 2, leaves = (is_octopus ? 330 : 150) * (b.close ? 2 : 1);
  const Colour bark = b.base.lerp(Colour("#a39584"), 0.5);
  const double fork = is_octopus ? 0.17 : 0.33, thick = is_octopus ? 0.05 : 0.024;
  const auto trunk = [&](double t) { return polar(b.phase, 0.012 * sin(4 * t), fork * t); };
  b.sweep(trunk, [&](double t) { return thick * (1.05 - 0.2 * t + 0.35 * pow(1 - t, 6)); }, bark,
          {.rows = 9, .cols = 12});
  for (int i = 0; i < arms; i++) {
    const double a = b.phase + golden * i, q = sqrt((i + 0.3) / arms);
    const V3 start = trunk(1 - (is_octopus ? 0.4 : 0.55) * (double(i) / arms)), side = polar(a + PI / 2);
    const double reach = b.width * (is_octopus ? 0.35 + 0.75 * q : 0.12 + 0.72 * q);
    const double top = is_octopus ? (0.98 - start.y) * (1 - 0.45 * q + 0.24 * b.random())
                                  : (1 - start.y) * (1 - 0.24 * q + 0.07 * b.random());
    const double sway = (is_octopus ? 0.07 : 0.02) * b.random();
    const auto path = [&](double t) {
      return start + (is_octopus ? polar(a, reach * (1.25 * sin(1.9 * t) - 0.18 * t * t), top * pow(t, 1.25))
                                 : polar(a, reach * sin(1.35 * t), top * t)) +
             side * (sway * sin(4.4 * t));
    };
    const double r = (is_octopus ? 0.023 : 0.0125) * (1 + 0.15 * b.random());
    const auto radius = [&](double t) { return r * (1.15 - 0.5 * t) * sqrt(max(0.01, 1 - pow(t, 24))); };
    b.sweep(path, radius, bark,
            {.rows = is_octopus ? 16 : 11, .cols = is_octopus ? 7 : 6,
             .paint = [](double, double x, const Colour& c, const V3&) { return c * (0.92 + 0.1 * cos(5 * x)); }});
    for (int j = 0; j < leaves; j++) {
      const double t = is_octopus ? 0.16 + 0.84 * (j + b.rng()) / leaves : 0.12 + 0.88 * (j + b.rng()) / leaves;
      const double turned = is_octopus ? j * golden : j % 5 * 1.257 + 0.35 * t;
      const V3 out = polar(turned), at = path(min(1.0, t)) + out * (radius(min(0.97, t)) * 0.8);
      const double rise = is_octopus ? 0.15 + 0.9 * b.rng() + 2 * max(0.0, t - 0.9) * 10 : 0.9;
      const V3 dir = (out + upward * rise).normalized();
      const double length = is_octopus ? 0.044 + 0.022 * b.rng() : 0.017;
      if (j % (is_octopus ? 4 : 3) == 0) {
        addNeedle(b, at, (out + upward * (0.2 * b.random())).normalized(), is_octopus ? 0.03 : 0.012, 0.004, bone);
        if (t < 0.24) continue;
      }
      const V3 across = polar(turned + PI / 2);
      const Colour tint = b.varied(b.accent, 0.45);
      b.patch(2, 1, 1, [&](double u, double y, int row, int) -> Brush::Dot {
        const double wide = (is_octopus ? 0.0062 : 0.0145) * (row == 0 ? 0.35 : row == 1 ? 1 : is_octopus ? 0.1 : 0.55);
        return {at + dir * (length * y) + across * ((u - 0.5) * wide) + upward * (is_octopus ? 0.006 * y * y : 0),
                tint * (0.85 + 0.3 * y)};
      });
    }
  }
}

// Tall arms with rows of spines and tiny leaves in pairs.
void columns(Brush& b) {
  const bool is_curved = b.form == "procera", is_small = b.form == "montagnacii", is_trailing = b.form == "trollii";
  const V3 top = upward * (is_curved ? 0.173 : 0.056);
  b.stem({}, top, 0.044, 0.032, b.base, {.cols = 12});
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, q = (i + 0.18) / b.count;
    const V3 start = top * (1 - q * 0.42);
    const double height = (1 - start.y) * (1 - q * (is_trailing ? 0.98 : 0.306) + b.random() * 0.11);
    const double reach = b.width * (0.086 + pow(q, 0.54)), radius = is_small ? 0.025 : 0.02;
    const auto path = [&](double t) {
      return start + polar(a, reach * (is_curved ? sin(1.64 * t) : t), height * t) +
             polar(a + PI / 2) * (sin(t * PI * (is_curved ? 2 : 1)) * q * (is_curved ? 0.048 : 0.087)) +
             upward * (is_trailing ? 0.148 * sin(t * PI) * q : 0);
    };
    const auto thickness = [&](double t) { return radius * (1.14 - 0.43 * t - 0.67 * pow(t, 16)); };
    b.sweep(path, thickness, b.base,
            {.rows = 18, .cols = 9, .paint = [](double t, double angle, const Colour& c, const V3&) {
               return c * (0.81 + 0.17 * cos(5 * angle + t * 12) + 0.23 * t);
             }});
    // Tiny paired blades alternate with ranks of spines.
    const int n = b.close ? 64 : 45;
    for (int j = 0; j < n; j++) {
      const double t = 0.114 + 0.867 * j / n, angle = a + j * (is_small ? 2.76 : golden);
      const V3 root = path(t) + polar(angle) * (0.85 * thickness(t));
      const V3 point = root + polar(angle, 1, 0.274 + b.random() * 0.33) * (is_small ? 0.048 : 0.034);
      b.stem(root, point, 0.0039, 0.00023, bone, {.cols = 3});
      if (t < (is_curved ? 0.153 : 0.09)) continue;
      for (const int sign : {-1, 1}) {
        const double size = (is_trailing ? 0.065 : is_small ? 0.031 : 0.04) * (1 + 0.186 * b.random());
        b.blade(root, angle + sign * 0.48, size * 0.721, size * 0.87, size * (is_trailing ? 0.114 : 0.386), b.accent,
                {.rows = 4, .cols = 2, .arch = size * 0.135, .twist = sign * 0.6, .power = 0.594, .flare = 0.39});
      }
    }
  }
}

// Pachypodium brevicaule. Rounded knobs crowd into one silver-grey mass.
void cobble(Brush& b) {
  constexpr int knobs = 40;
  const Colour grey("#c2bfb4");
  const auto dome = [](double a, double t) {
    const double q = t * PI * 0.5;
    return polar(a, sin(q) * (1 + 0.07 * cos(3 * a + 1) + 0.04 * cos(5 * a)), 0.5 * cos(q));
  };
  b.patch(9, 22, 3, [&](double u, double t) -> Brush::Dot { return {dome(u * PI * 2, max(0.01, t)), grey * 0.5}; },
          true);
  for (int i = 0; i < knobs; i++) {
    const double t = i ? pow((i + 0.3) / knobs, 0.62) : 0.02;
    const V3 at = dome(b.phase + i * golden, t);
    V3 out = at;
    out.y = max(0.1, at.y * 1.7);
    out = out.normalized();
    const double r = (0.25 - 0.045 * t) * (0.86 + 0.3 * b.rng());
    // Coils of old growth circle every knob, darker towards the seams.
    b.bead(at + out * (-r * 0.18), r, r * 0.86, b.varied(grey, 0.25),
           {.axis = out, .rows = b.close ? 11 : 6, .cols = b.close ? 16 : 10,
            .shape = [&](double, double q) { return 1 + 0.07 * cos(2 * q + i) + 0.05 * cos(3 * q - i); },
            .paint = [](double s, double a, const Colour& c, const V3&) {
              return c * (0.58 + 0.46 * pow(s, 0.6) + 0.045 * cos(34 * s + a));
            }});
    const V3 top = at + out * (r * 0.66);
    for (int j = 0; t < 0.93 && j < 3; j++) {
      const V3 dir = (polar(j * 2.1 + i, 0.9) + out * 0.8).normalized();
      addPulp(b, top, dir, 0.1 + 0.03 * b.rng(), 0.034, 0.007, b.base,
              {.face = out, .bend = -0.2, .rows = 4, .cols = 6});
    }
    if (i % 6 != 1 || t > 0.8) continue;
    const V3 lean = (out + upward * 0.7).normalized(), tip = top + lean * 0.16;
    b.stem(top, tip, 0.008, 0.011, b.base.lerp(b.accent, 0.4), {.cols = 6});
    addCorolla(b, tip, 0.12, b.accent,
               {.axis = (lean + polar(i) * 0.35).normalized(), .petals = 5, .cup = 0.18, .width = 0.44, .round = 6,
                .throat = b.accent * 0.72, .rows = 5, .cols = 4});
  }
}

// Pairs of spines all around a stem.
void addPrickles(Brush& b, const Brush::Path& path, double size, int n) {
  for (int i = 0; i < n; i++) {
    const double t = 0.068 + 0.91 * i / n, angle = b.phase + i * golden;
    const V3 at = path(t) + polar(angle) * (size * (1 - 0.38 * t));
    for (const int sign : {-1, 1})
      b.stem(at, at + polar(angle + sign * 0.41, 0.024, 0.015), 0.0048, 0.00018, bone, {.cols = 4});
  }
}

// A swollen trunk with short arms, a tuft of leaves on each, and flowers on some.
void pachypodium(Brush& b) {
  const std::string_view f = b.form;
  const bool is_column = f == "geayi", is_tall = is_column || f == "lamerei" || f == "rutenbergianum";
  const bool is_dense = f == "densiflorum", is_red = f == "baronii", is_swollen = !is_tall && !is_red;
  const Colour grey(is_column ? "#a09186" : is_red ? "#918168" : "#978d7a"), pale("#c5beb0");
  const double height = is_column ? 0.91 : is_tall ? 0.57 : is_red ? 0.327 : 0.241;
  const double radius = is_column ? 0.057 : is_tall ? 0.076 : is_red ? 0.096 : 0.241;
  const auto axis = [&](double t) { return polar(b.phase, is_tall ? 0.025 * square(sin(PI * t)) : 0, height * t); };
  if (is_swollen) {
    // A smooth flask that is widest near the soil and runs into the branches.
    SweepStyle skin{.rows = 18, .cols = 22, .tile = 3};
    skin.sculpt = [&](const V3& at, const V3& centre, double t, double a) {
      return centre.lerp(at, 1 + (0.09 * cos(3 * a + 1.5 * t + b.phase) + 0.05 * cos(5 * a - 3 * t)) *
                                     (0.4 + 0.6 * sin(PI * t)));
    };
    skin.paint = [&](double t, double a, const Colour& c, const V3&) {
      return c.lerp(pale, 0.45 * t) * (0.86 + 0.16 * t + 0.03 * cos(4 * a));
    };
    b.sweep([&](double t) { return axis(1.06 * t); },
            [&](double t) {
              return radius * (0.52 + 0.56 * sin(PI * (0.12 + 0.72 * t)) - 0.12 * t) * sqrt(max(0.001, 1 - pow(t, 6)));
            },
            grey, skin);
  } else {
    b.sweep(axis, [&](double t) { return radius * (1.1 - 0.51 * t + 0.157 * sin(t * PI) - 0.58 * pow(t, 12)); }, grey,
            {.rows = 22, .cols = 17, .sculpt = [](const V3& at, const V3& centre, double t, double a) {
               return centre.lerp(at, 1 + 0.05 * cos(6 * a + 2 * t) + 0.012 * sin(5 * a + 39 * t));
             }});
    addPrickles(b, axis, radius, is_tall ? 123 : 57);
  }
  const double r = is_tall ? 0.033 : is_red ? 0.027 : 0.053;
  const int leaves = is_column ? 48 : is_tall ? 26 : is_dense ? 7 : 11;
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, q = (i + 0.15) / b.count;
    const V3 start = axis(0.975 - q * 0.41);
    const double w = is_column ? 0 : b.width * (0.17 + 0.841 * pow(q, 0.59));
    const double h = is_column ? 0.031 : (is_dense ? 0.534 : 0.382) * (1 - 0.67 * q + 0.22 * b.random());
    const auto path = [&](double t) { return start + polar(a, w * (0.72 * t + 0.28 * sin(t * PI * 0.72)), h * t); };
    b.sweep(path,
            [&](double t) {
              return r * (1.3 - 0.72 * t + (is_swollen ? 1.1 * pow(1 - t, 5) : 0) + 0.02 * sin(44 * t));
            },
            is_swollen ? grey.lerp(pale, 0.3) : grey, {.rows = 14, .cols = 8, .tile = 3});
    addPrickles(b, path, r, is_tall ? 37 : 19);
    const V3 end = path(1);
    for (int j = 0; j < leaves; j++) {
      const double span = (is_tall ? 0.17 : 0.117) * (1 + 0.24 * b.random()), tilt = -0.51 + double(j) / leaves * 1.85;
      b.blade(end, a + j * golden, span * cos(tilt), span * sin(tilt),
              span * (is_column ? 0.052 : is_tall ? 0.096 : is_red ? 0.24 : 0.179), b.base,
              {.arch = 0.19 * span, .twist = 0.331 * b.random(), .power = 0.594, .flare = is_column ? 0 : 0.59,
               .paint = [&](double, double x, const Colour& c) {
                 return abs(x) < 0.061 ? c.lerp(is_column ? Colour("#c9967d") : bone, 0.455) : c;
               }});
    }
    if (is_column || (!is_red && i % 3 == 1)) continue;
    const double rise = is_tall ? 0.076 : is_red ? 0.252 : 0.293 + 0.11 * b.random();
    const V3 spike = end + polar(a + 0.512, 0.069, rise);
    b.stem(end, spike, 0.007, 0.004, b.base);
    // A narrow tube opens into five separate, slightly twisted lobes.
    for (int j = 0; j < (is_tall ? 3 : 4); j++) {
      const V3 dir = polar(a + j * golden, 0.83, 0.66).normalized();
      addTrumpet(b, spike, dir, is_swollen ? 0.076 : 0.06, 0.0125, b.accent.lerp(b.base, 0.15),
                 {.flare = 1.1, .rows = 4, .cols = 6, .cut = 0});
      addCorolla(b, spike + dir * (is_swollen ? 0.07 : 0.052), is_tall ? 0.044 : 0.047, b.accent,
                 {.axis = dir, .petals = 5, .cup = 0.22, .width = 0.42, .round = 4.5, .waist = 0.8,
                  .throat = is_red ? Colour("#fff4d4") : b.accent * 0.7, .curl = 0.25, .rows = 5, .cols = 3,
                  .spin = j});
    }
  }
}

}  // namespace

Form thicketForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (isOneOf(f, {"stenoclada", "decarya", "comosa"})) return zigzags;
  if (isOneOf(f, {"procera", "montagnacii", "trollii"})) return columns;
  if (f == "ascendens" || f == "didierea") return spinyTree;
  if (f == "dumosa") return rods;
  if (f == "brevicaule") return cobble;
  if (isOneOf(
          f, {"lamerei", "geayi", "rutenbergianum", "rosulatum", "densiflorum", "horombense", "baronii"}))
    return pachypodium;
  return nullptr;
}

}  // namespace treegen
