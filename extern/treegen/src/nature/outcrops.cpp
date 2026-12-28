// Aloes and kalanchoes of the rocks of Madagascar. Ported from nature/outcrops.js.
#include "nature/forms.hpp"
#include "nature/organs.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::pow, std::sin, std::sqrt;

namespace {

// Pendant bells are hollow at the mouth. The rim is scalloped into the separate petal tips, visible when looking up
// past the leaf rosette.
void addBell(Brush& b, const V3& at, double a, double size, const Colour& colour, double tilt, double flare) {
  const V3 dir = polar(a, cos(tilt), sin(tilt));
  SweepStyle skin{.rows = 7, .cols = 10, .tile = 2};
  skin.sculpt = [&](const V3& place, const V3&, double t, double x) {
    return place + dir * (size * 0.093 * sin(5 * x) * pow(t, 5));
  };
  skin.paint = [](double t, double x, const Colour& c, const V3&) {
    return c * (0.78 + 0.44 * t + 0.065 * cos(5 * x));
  };
  b.sweep([&](double t) { return at + dir * (t * size) + upward * (0.27 * size * sin(PI * t)); },
          [&](double t) { return size * (0.074 + 0.076 * sin(PI * t) + flare * pow(t, 5)); }, colour, skin);
}

// --- Aloes ------------------------------------------------------------------

const Colour cream("#e0dcb9"), bark("#866342");

struct Aloe {
  const std::string_view form;
  const bool is_tree = form == "vaombe", is_branched = form == "divaricata", has_head = form == "capitata";
  const bool is_bristly = form == "haworthioides", is_single = form == "macroclada", is_snowy = form == "rauhii";
  const bool is_white = form == "albiflora", is_narrow = is_white || form == "bellatula";
};

// Leaf `j` of a rosette, with teeth along both margins.
void addAloeLeaf(Brush& b, const Aloe& kind, int k, int j, int count, const V3& at) {
  const auto& [form, is_tree, is_branched, has_head, is_bristly, is_single, is_snowy, is_white, is_narrow] = kind;
  const double a = j * golden + b.phase + k * 2.41, q = (j + 0.4) / count;
  const double angle = (is_tree ? -1.32 : is_branched ? -0.865 : is_narrow ? -0.41 : -0.185) +
                       q * (is_tree ? 2.88 : is_branched ? 2.33 : 1.59);
  const double length = b.width * (1 - 0.38 * q * q * q + 0.088 * b.random()) * (is_bristly && k ? 0.66 : 1);
  const double wide = length * (is_narrow ? 0.041 : is_snowy ? 0.226 : is_tree ? 0.096 : 0.14);
  const double arch = length * (is_tree ? 0.213 : is_narrow ? 0.226 : 0.073) * (1 - q);
  const V3 foot = at - upward * ((1 - q) * (is_tree ? 0.151 : 0.045));
  const auto mid = [&](double t) {
    return foot + polar(a, length * t * cos(angle), length * t * sin(angle) + 4 * t * (1 - t) * arch);
  };
  LeafStyle leaf{.rows = is_bristly ? 10 : 22, .cols = is_bristly ? 4 : 8, .fold = 0.47, .twist = 0.21 * b.random(),
                 .power = 0.646, .flare = -1.05};
  leaf.mid = mid;
  leaf.edge = [](double t, double x) { return 1 + (abs(x) > 0.85 ? 0.059 * cos(22 * PI * t) : 0); };
  leaf.paint = [&](double t, double x, const Colour& c) {
    if (abs(x) > 0.93) return c.lerp(is_single || is_branched ? bark : cream, 0.65);
    if ((is_snowy || is_narrow || is_bristly) &&
        sin(t * 49 + x * 13.7) * cos(x * 36 + t * 71) > (is_snowy ? 0.24 : 0.67))
      return c.lerp(cream, is_snowy ? 0.87 : 0.67);
    return is_single ? c.lerp(bark, t * t * t * (1 - q)) : c;
  };
  b.blade(foot, a, length, 0, wide, is_tree && q < 0.19 ? bark : b.base, leaf);
  if (q > 0.87 || is_narrow) return;
  for (const int side : {-1, 1}) {
    const V3 dir = polar(a + side * PI / 2);
    for (int i = 2; i < 11; i++) {
      const double t = i / 11.0, w = wide * (0.012 + pow(sin(PI * t), 0.646) * (1 - 1.05 * (t - 0.5)));
      const V3 root = mid(t) + dir * (0.971 * w) + upward * (0.43 * w);
      b.stem(root,
             root + dir * (length * (is_bristly ? 0.088 : 0.023)) + upward * (length * (is_bristly ? 0.112 : 0.017)),
             length * 0.009, 0.0002, is_bristly ? cream : bark, {.cols = 3});
    }
  }
}

// Small nodding bells on hair-thin stalks. The youngest buds stay shut.
void addNoddingBell(Brush& b, const V3& start, double a, double q, bool is_white, double turned) {
  const double tilt = -1.05 + 1.9 * pow(q, 1.5);
  const bool is_bud = q > 0.6;
  const V3 dir = polar(a, cos(tilt), sin(tilt)), at = start + polar(a, 1, 0.1) * (0.022 * (1 - 0.5 * q));
  b.stem(start, at, 0.0016, 0.0013, b.accent, {.cols = 3});
  addTrumpet(b, at, dir, 0.05 * (1 - 0.45 * q), 0.0095 * (1 - 0.4 * q), b.accent,
             {.flare = is_bud ? 0.6 : is_white ? 2.5 : 1.7, .lobes = 6, .rows = 5, .cols = 9, .cut = is_bud ? 0 : 0.7,
              .tip = Colour(is_white ? "#ffffff" : "#ffc9b5")});
  if (!is_white || q >= 0.6) return;
  for (int s = 0; s < 3; s++)
    b.blade(at + dir * 0.03, (dir + polar(s * 2.1 + turned) * 0.3).normalized(), 0.034, 0, 0.0035, Colour("#f0a623"),
            {.rows = 2, .cols = 1, .arch = 0});
}

// Spikes of bells on one stalk.
void addAloeFlowers(Brush& b, const Aloe& kind, const V3& at) {
  const auto& [form, is_tree, is_branched, has_head, is_bristly, is_single, is_snowy, is_white, is_narrow] = kind;
  const V3 top = at + upward * (is_tree ? 0.188 : is_branched ? 0.17 : 0.425);
  b.stem(at, top, is_narrow ? 0.007 : 0.017, is_narrow ? 0.0055 : 0.012,
         is_narrow ? b.base.lerp(b.accent, 0.22) : b.base);
  const int spikes = is_tree ? 8 : is_branched ? 5 : has_head ? 3 : 1;
  const int bells = has_head ? 36 : is_single ? 62 : is_tree ? 27 : is_narrow ? 22 : 19;
  for (int i = 0; i < spikes; i++) {
    const double a = b.phase + golden * i, span = (i ? 0.246 : 0.043) * (1 + b.random() * 0.126);
    const V3 end = top + polar(a, span, is_tree || is_branched ? 0.226 - 0.018 * i : 0.414 + 0.065 * b.random());
    const auto path = [&](double t) { return top.lerp(end, t) + polar(a) * (span * 0.23 * sin(PI * t)); };
    b.sweep(path, [&](double t) { return is_narrow ? 0.0055 - 0.003 * t : 0.012 - 0.006 * t; },
            is_narrow ? b.base.lerp(b.accent, 0.3) : b.base, {.rows = 7, .cols = 5});
    for (int j = 0; j < bells; j++) {
      const double q = double(j) / bells;
      const V3 start = path(1 - (1 - q) * (has_head ? 0.186 : is_single ? 0.966 : 0.648));
      if (is_narrow) addNoddingBell(b, start, a + golden * j, q, is_white, j);
      else
        addBell(b, start, a + golden * j, is_tree || is_branched ? 0.043 : is_single ? 0.064 : has_head ? 0.073 : 0.084,
                has_head ? Colour("#ffcd32").lerp(b.accent, q) : b.accent,
                is_single ? 0.37 + q * 0.86 : has_head ? -1.25 + q * 1.41 : -1.07 + q * q * q * 1.7, 0.081);
    }
  }
}

void aloe(Brush& b) {
  const Aloe kind{b.form};
  const bool is_tree = kind.is_tree, is_branched = kind.is_branched, is_bristly = kind.is_bristly;
  const bool is_narrow = kind.is_narrow;
  const int count = is_bristly ? int(std::ceil(b.count * 0.58)) : b.count;
  for (int k = 0; k < (is_branched ? 3 : is_bristly ? 5 : 1); k++) {
    const V3 at = polar(b.phase + k * golden, is_bristly && k ? 0.37 : is_branched ? 0.179 * k : 0.01,
                        is_tree ? 0.638 : is_branched ? 0.59 - 0.089 * k : is_narrow ? 0.02 : 0.052);
    if (is_tree || is_branched)
      b.sweep([&](double t) { return at * t; },
              [&](double t) { return (is_tree ? 0.061 : 0.042) * (1 + 0.17 * cos(53 * t) - 0.26 * t); }, bark,
              {.rows = 36});
    else b.stem({}, at, is_narrow ? 0.03 : 0.067, is_narrow ? 0.024 : 0.049, b.base);
    for (int j = 0; j < count; j++) addAloeLeaf(b, kind, k, j, count, at);
    if (!is_bristly) addAloeFlowers(b, kind, at);
  }
}

// --- Kalanchoes -------------------------------------------------------------

// Scars of fallen leaves.
Colour scarred(double t, double a, const Colour& c, const V3&) {
  return c * (0.94 + 0.1 * cos(46 * t) + 0.07 * cos(3 * a + 9 * t));
}

// A blunt triangle with two basal ears and shallow marginal lobes.
Rim feltOutline(double t, double, double) {
  if (t < 0.2) return {-0.36 * pow(t / 0.2, 1.4), max(0.01, 0.06 + t / 0.2 * 0.5)};
  const double u = max(0.0, (t - 0.2) / 0.8), w = 0.56 * pow(max(0.0, 1 - pow(u, 1.2)), 0.62);
  return {-0.36 + 1.36 * pow(u, 0.95), max(0.01, w * (1 + (t > 0.2 ? 0.11 * cos(8 * PI * u) * (1 - 0.6 * u) : 0)))};
}

void addFeltLeaf(Brush& b, const V3& at, const V3& axis, double dir, double q) {
  const double size = b.width * (0.68 - 0.34 * q * q) * (0.92 + 0.16 * b.rng());
  const V3 out = polar(dir, 1, -0.12 + 1.5 * pow(q, 1.6)).normalized();
  const V3 joint = at + out * (size * 0.72 * (1 - 0.45 * q)) + axis * (size * 0.1);
  addPetiole(b, at, joint, 0.0105 * (1 - 0.4 * q), b.base.lerp(Colour("#a9b48c"), 0.6),
             {.bow = 0.1, .rows = 4, .cols = 5});
  LaminaStyle leaf{.outline = feltOutline, .rows = b.close ? 34 : 21, .cols = b.close ? 12 : 8, .droop = 0.1,
                   .fold = 0.42, .quilt = 0, .wave = 0.1, .waves = 3};
  leaf.axis_row = [](double t) { return max(0.0, (t - 0.14) / 0.86); };
  leaf.paint = [rim = Colour("#e3e6cf")](double, double x, const Colour& c, int) {
    return abs(x) > 0.95 ? c.lerp(rim, 0.6) : abs(x) < 0.03 ? c * 1.1 : c;
  };
  leaf.tile = 3;
  const Colour tint = (b.base.lerp(Colour("#a9ba92"), 0.65) * 1.1).lerp(Colour("#b9a877"), 0.4 * clamp(q * 1.6 - 0.9));
  addLamina(b, joint, polar(dir, 1, -0.5 + 1.75 * q).normalized(), size, tint, leaf);
}

void feltBush(Brush& b) {
  const Colour wood("#8c7a63");
  const auto trunk = [&](double t) { return polar(b.phase, 0.05 * sin(2.6 * t), 0.34 * t); };
  b.sweep(trunk, [](double t) { return 0.034 * (1 - 0.2 * t) * (1 + 0.4 * pow(1 - t, 5)); }, wood,
          {.rows = 12, .cols = 10, .tile = 3, .paint = scarred});
  for (int k = 0; k < 4; k++) {
    const double a = b.phase + k * golden, reach = k ? 0.27 + 0.05 * b.random() : 0.05;
    const V3 from = trunk(k ? 0.62 + 0.1 * k : 1), top = polar(a, reach, k ? 0.72 - 0.06 * k : 0.86);
    const auto path = [&](double t) { return from.lerp(top, t) + polar(a) * (0.06 * sin(PI * t)); };
    // Old leaf bases leave blunt knobs in opposite pairs.
    b.sweep(path, [](double t) { return 0.026 - 0.009 * t; }, wood,
            {.rows = 14, .cols = 8, .tile = 3,
             .sculpt = [](const V3& at, const V3& centre, double t, double x) {
               return centre.lerp(at, 1 + 0.35 * pow(max(0.0, cos(2 * x)), 6) * square(max(0.0, cos(38 * t))));
             },
             .paint = scarred});
    const V3 axis = (path(1) - path(0.8)).normalized();
    for (int j = 0; j < 7; j++)
      for (const double s : {0.0, PI}) {
        const double q = j / 6.0;
        addFeltLeaf(b, path(0.6 + 0.4 * q), axis, a + s + j * PI / 2 + 0.22 * b.random(), q);
      }
  }
}

// A short stem carries the rosette and its lowest leaves lie on the soil.
void addWalkingRosette(Brush& b, const V3& at, double s, int leaves) {
  const Colour rim("#8e2a24");
  b.stem(at, at + upward * (0.07 * s), 0.05 * s, 0.035 * s, b.base.lerp(b.accent, 0.45), {.rows = 1, .cols = 7});
  for (int j = 0; j < leaves; j++) {
    const double q = double(j) / leaves, size = b.width * s;
    const double length = size * (1 - 0.45 * q) * (0.92 + 0.15 * b.rng());
    const Colour tint = b.base.lerp(b.accent, 0.12 + 0.1 * b.rng());
    PulpStyle leaf{.neck = 0.3, .bend = 0.16 * q - 0.05, .keel = 0.4, .rows = 18, .cols = 12};
    leaf.shape = [](double y) {
      return (0.34 + 0.72 * pow(y, 1.1)) * sqrt(max(0.0, 1 - pow(y, 5))) * (1 + 0.075 * cos(38 * y));
    };
    leaf.paint = [&](double, double x, const Colour& c, double) {
      return abs(x) > 0.93 ? rim : abs(x) > 0.8 ? c.lerp(rim, 0.4) : c;
    };
    addPulp(b, at + upward * (0.035 * s), polar(b.phase + j * golden, 1, -0.02 + 1.15 * pow(q, 1.25)).normalized(),
            length, size * 0.33 * (1 - 0.35 * q), size * 0.035, tint, leaf);
  }
}

// Thin runners arch out of the rosette and set a plantlet on the soil.
void walkingKalanchoe(Brush& b) {
  addWalkingRosette(b, {}, 1, 9);
  for (int k = 0; k < 4; k++) {
    const double a = b.phase + 0.5 + k * 1.67, reach = 0.62 + 0.2 * b.rng();
    const auto path = [&](double t) {
      return polar(a, reach * t, 0.05 + 0.62 * t * (1 - t) - 0.035 * t) +
             polar(a + PI / 2) * (0.08 * sin(PI * t) * (k % 2 ? 1 : -1));
    };
    b.sweep(path, [](double t) { return 0.0065 - 0.002 * t; }, b.base.lerp(b.accent, 0.45), {.rows = 12, .cols = 5});
    V3 end = path(1);
    end.y = 0;
    addWalkingRosette(b, end, 0.3, 5);
  }
}

// A dome of small flowers with four petals each.
void addKatyFlowers(Brush& b, const V3& top, double a, double u, const Colour& wood) {
  const V3 hub = top + polar(a, 0.25 * u, 1) * (0.2 + 0.05 * b.rng());
  b.stem(top, hub, 0.008, 0.006, wood);
  for (int j = 0; j < 30; j++) {
    const double r = sqrt((j + 0.5) / 30), q = a + j * golden;
    const V3 at = hub + polar(q, 0.13 * r, 0.075 * (1 - r * r) + 0.03), axis = polar(q, 0.75 * r, 1).normalized();
    if (j % 2 == 0) b.stem(hub, at, 0.0018, 0.0022, b.base.lerp(b.accent, 0.35), {.cols = 3});
    if (j % 9 == 5) b.bead(at, 0.007, 0.014, b.base.lerp(b.accent, 0.7), {.axis = axis, .rows = 3, .cols = 5});
    else
      addCorolla(b, at, 0.036, b.accent,
                 {.axis = axis, .petals = 4, .cup = 0.18, .width = 0.44, .round = 2.6,
                  .throat = b.accent.lerp(Colour("#ffb347"), 0.35), .rows = 3, .cols = 2, .spin = q});
  }
}

// Thick, felted or glossy leaves in crossed pairs.
void fleshyKalanchoe(Brush& b) {
  const bool is_panda = b.form == "tomentosa", is_copper = b.form == "orgyalis", is_katy = b.form == "blossfeldiana";
  const Colour wood = is_panda    ? Colour("#a39b82")
                      : is_copper ? Colour("#a9774f")
                                  : b.base.lerp(Colour("#8b9a5a"), 0.4);
  PulpStyle leaf{.neck = is_copper ? 0.13 : is_katy ? 0.16 : 0.24, .bend = is_copper ? -0.12 : is_katy ? -0.25 : 0.1,
                 .keel = is_panda ? 0.35 : is_copper ? 0.55 : 0.2, .rows = is_copper ? 8 : 10, .cols = 8};
  leaf.shape = [&](double y) {
    if (is_panda) return (0.3 + 0.76 * pow(y, 0.9)) * sqrt(max(0.0, 1 - pow(y, 5)));
    if (is_copper) return 1.2 * pow(y, 0.8) * sqrt(max(0.0, 1 - pow(y, 5)));
    return 1.12 * pow(y, 0.55) * sqrt(max(0.0, 1 - pow(y, 4))) * (y > 0.35 ? 1 + 0.09 * cos(28 * y) : 1);
  };
  leaf.paint = [&, pale = Colour("#c9c3b0"), rim = Colour("#8f9b45")](double y, double x, const Colour& c, double z) {
    // Chocolate spots line the outer margin of a panda leaf.
    if (is_panda)
      return abs(x) > 0.9 && y > 0.45 ? c.lerp(b.accent, cos(y * 44) > -0.35 || y > 0.93 ? 0.92 : 0.25) : c * 1.12;
    if (is_copper) return z < -0.2 ? c.lerp(pale, 0.5) : c;
    return abs(x) > 0.95 ? c.lerp(rim, 0.4) : c;
  };
  const int stems = is_panda ? 6 : is_copper ? 5 : 7, pairs = is_panda ? 8 : is_copper ? 7 : 5;
  const double first = is_panda ? 0.36 : is_copper ? 0.28 : 0.2;
  for (int k = 0; k < stems; k++) {
    const double a = b.phase + k * golden, u = sqrt(double(k) / stems);
    const double h = (is_panda ? 0.56 : is_copper ? 0.86 : 0.24) *
                     (1 - (is_copper ? 0.42 : 0.38) * u * u + 0.06 * b.random());
    const V3 foot = polar(a, u * (is_katy ? 0.16 : 0.07));
    const V3 top = polar(a, u * (is_panda ? 0.33 : is_copper ? 0.36 : 0.26), h);
    const auto path = [&](double t) { return foot.lerp(top, t) + polar(a) * (0.05 * u * sin(PI * t)); };
    b.sweep(path, [&](double t) { return (is_katy ? 0.013 : 0.015) * (1.1 - 0.4 * t); }, wood,
            {.rows = 10, .cols = 7, .tile = 3, .paint = scarred});
    for (int j = 0; j < pairs; j++)
      for (const double s : {0.0, PI}) {
        const double q = (j + 0.5) / pairs;
        const double turned = a + s + j * (PI / 2) + (is_panda ? j * 0.35 : 0) + 0.15 * b.random();
        const double size = b.width * (is_panda ? 0.82 : is_copper ? 0.86 : 0.78) * (1 - 0.5 * pow(q, 2.4)) *
                            (0.92 + 0.15 * b.rng());
        const double rise = is_panda    ? 0.32 + 1.6 * pow(q, 1.5)
                            : is_copper ? 0.12 + 1.7 * q * q
                                        : 0.1 + 0.7 * q;
        const Colour tint =
            is_copper ? b.base.lerp(Colour("#a8a58d"), 0.4).lerp(b.accent, clamp(q * 1.35 - 0.1)) : b.base;
        addPulp(b, path(first + (1 - first) * q), polar(turned, 1, rise).normalized(), size,
                size * (is_katy ? 0.36 : 0.3), size * (is_panda ? 0.1 : 0.065), tint, leaf);
      }
    if (is_katy && k < 6) addKatyFlowers(b, path(1), a, u, wood);
  }
}

// Mother of thousands and its kin carry plantlets along the margin of their leaves.
void addKalanchoeLeaf(Brush& b, const V3& start, double dir, double q) {
  const bool is_mother = b.form == "daigremontiana", has_tubes = b.form == "delagoensis";
  const bool is_scalloped = !is_mother && !has_tubes;
  const double size = b.width * (1 - 0.396 * q * q * q + 0.071 * b.random());
  const double wide = size * (has_tubes ? 0.053 : is_mother ? 0.238 : 0.401);
  const double rise = size * (0.012 + q * 0.53 + 0.078 * b.random());
  const double arch = size * (is_mother ? 0.15 : has_tubes ? 0.026 : 0.093);
  const double tooth = is_scalloped ? 0.089 : is_mother ? 0.067 : 0.039;
  const auto mid = [&](double t) { return start + polar(dir, t * size, t * rise + 4 * arch * t * (1 - t)); };
  const auto edge = [&](double t, double) { return 1 + tooth * cos(16 * PI * t); };
  const LeafStyle leaf{.rows = 24, .cols = 8, .fold = is_mother ? 0.514 : 0.243, .power = has_tubes ? 0.147 : 0.57,
                       .flare = is_mother ? -0.714 : has_tubes ? 0 : 0.871, .ripple = 0.041, .edge = edge,
                       .paint = [&](double t, double x, const Colour& c) {
                         if (has_tubes && cos(23 * t - 4 * x) * sin(35 * t + 11 * x) > 0.35) return c * 0.28;
                         return is_scalloped && abs(x) > 0.91 ? c.lerp(b.accent, 0.86) : c;
                       },
                       .mid = mid};
  b.blade(start, dir, size, rise, wide, b.base, leaf);
  if (is_scalloped) return;
  const V3 side = polar(dir + PI / 2);
  for (const int sign : {-1, 1})
    for (int r = has_tubes ? 14 : 3; r < 16; r++) {
      const double t = r / 16.0;
      const double w = wide * (0.012 + pow(sin(PI * t), leaf.power) * (1 + leaf.flare * (t - 0.5))) * edge(t, 0);
      const V3 at = mid(t) + side * (sign * w) + upward * (w * leaf.fold);
      for (int z = 0; z < 3; z++)
        b.blade(at, dir + z * golden, size * 0.046, size * 0.066, size * 0.027, z ? b.base : b.accent,
                {.rows = 3, .cols = 2, .flare = 0.9});
    }
}

void kalanchoe(Brush& b) {
  const bool is_scalloped = b.form == "fedtschenkoi", has_tubes = b.form == "delagoensis";
  const int clusters = is_scalloped ? 6 : 1, ring = has_tubes ? 3 : 2;
  for (int k = 0; k < clusters; k++) {
    const double a = b.phase + k * golden, h = 0.594 * (1 - 0.477 * k / clusters + 0.086 * b.random());
    const V3 end = polar(a, pow(double(k) / clusters, 0.66) * 0.329, h);
    b.stem({}, end, 0.018, 0.009, b.base);
    for (int j = 0; j < b.count; j++) {
      const double q = (j + 0.7) / b.count;
      for (int i = 0; i < ring; i++) {
        const double dir = a + PI * (i * 2.0 / ring + j * (has_tubes ? 1.0 / 3 : 0.5)) + 0.138 * b.random();
        addKalanchoeLeaf(b, end * (0.082 + 0.918 * q), dir, q);
      }
    }
    if (!is_scalloped) continue;
    const V3 centre = end + polar(a, 0.076, 0.244);
    b.stem(end, centre, 0.013, 0.008, b.base);
    for (int j = 0; j < 11; j++) {
      const double dir = a + golden * j, r = 0.033 * sqrt(double(j));
      const V3 at = centre + polar(dir, r, 0.092 - 0.5 * r);
      b.stem(centre, at, 0.005, 0.008, b.base);
      addBell(b, at, dir, 0.078, b.accent, -1.12, 0.227);
    }
  }
}

}  // namespace

Form outcropForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (isOneOf(f,
              {"vaombe", "macroclada", "capitata", "haworthioides", "bellatula", "rauhii", "albiflora", "divaricata"}))
    return aloe;
  if (f == "beharensis") return feltBush;
  if (f == "synsepala") return walkingKalanchoe;
  if (isOneOf(f, {"tomentosa", "orgyalis", "blossfeldiana"})) return fleshyKalanchoe;
  return isOneOf(f, {"daigremontiana", "delagoensis", "fedtschenkoi"}) ? kalanchoe : nullptr;
}

}  // namespace treegen
