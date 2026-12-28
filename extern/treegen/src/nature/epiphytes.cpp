// Orchids and air plants. Ported from nature/epiphytes.js.
#include "nature/forms.hpp"
#include "nature/orchid.hpp"
#include "nature/organs.hpp"

namespace treegen {

using std::abs, std::cos, std::min, std::pow, std::sin, std::sqrt;

namespace {

const Colour white;

OrchidStyle flowerOf(const Brush& b) {
  const std::string_view f = b.form;
  const Colour& accent = b.accent;
  OrchidStyle o;
  if (f == "moth") {
    o = {.sepal = {0.92, 0.36, 1, 2.45}, .petal = {1, 0.62, 1, 1.32}, .lip = "moth", .curl = 0.06};
    o.tint = accent.lerp(white, 0.9);
    o.lip_tint = white;
  } else if (f == "cooktown") {
    o = {.sepal = {0.98, 0.21, 0.3, 2.55}, .petal = {0.98, 0.45, 1, 1.32}, .lip = "beak", .curl = 0.03};
    o.tint = accent.lerp(Colour("#f08be8"), 0.45);
    o.lip_tint = accent.lerp(Colour("#a01468"), 0.6);
    o.throat = Colour("#4a0a3c");
    o.column = accent.lerp(white, 0.5);
  } else if (f == "oncidium") {
    o = {.sepal = {0.42, 0.11, 0.3, 2.3}, .petal = {0.44, 0.15, 0.3, 1.2}, .lip = "skirt", .tint = accent,
         .curl = 0.12, .is_small = true, .lip_length = 0.98, .lip_spread = 1.15};
    o.blotch = [barred = Colour("#8a4a1c")](const Colour& c, double t, double) {
      return sin(t * 19) > 0.1 ? c.lerp(barred, 0.75) : c;
    };
    o.lip_paint = [barred = Colour("#8a4a1c")](const Colour& c, double t, double x) {
      return t < 0.3 ? barred.lerp(c, clamp(t * 3 - 0.2 + abs(x) * 0.3)) : c;
    };
  } else if (f == "cattleya") {
    o = {.sepal = {1, 0.2, 0.4, 2.35}, .petal = {0.98, 0.5, 1, 1.22}, .lip = "trumpet", .tint = accent,
         .lip_tint = Colour("#b81668"), .throat = Colour("#f6b52c"), .curl = 0.04, .ruffle = 0.05,
         .edge = accent.lerp(white, 0.35)};
  } else if (f == "purpurata") {
    o = {.sepal = {1.36, 0.19, 0.3, 2.35}, .petal = {1.34, 0.34, 0.6, 1.25}, .lip = "trumpet",
         .tint = accent.lerp(white, 0.4), .lip_tint = Colour("#b01a62"), .throat = Colour("#e7b14a"), .curl = 0.05,
         .ruffle = 0.06, .lip_length = 0.75, .edge = Colour("#b04084"), .tube = Colour("#c65b93")};
  } else {  // coccinea
    o = {.sepal = {1.02, 0.2, 0.4, 2.62}, .petal = {0.94, 0.4, 1, 1.38}, .lip = "trumpet", .tint = accent * 0.62,
         .petal_tint = accent, .lip_tint = Colour("#ff9a12"), .throat = Colour("#ffd83a"), .curl = 0.05,
         .column = Colour("#ffc040"), .lip_length = 0.8, .lip_size = 0.5, .edge = Colour("#f2551a"),
         .tube = Colour("#ffa81c")};
    // Darker veins and base keep the five parts apart from a distance.
    o.blotch = [](const Colour& c, double t, double x) {
      return c * (0.7 + 0.34 * t - (abs(abs(x) - 0.5) < 0.1 ? 0.13 : 0) - 0.2 * pow(1 - abs(x), 6));
    };
  }
  return o;
}

// Bulbs or canes with their leaves and roots, and a spike of flowers on most of them.
void orchids(Brush& b) {
  const std::string_view f = b.form;
  const double w = b.width;
  const bool is_moth = f == "moth", is_cane = f == "cooktown", is_dancing = f == "oncidium";
  const bool is_single = f == "purpurata" || f == "coccinea";  // one leaf on every bulb
  const OrchidStyle flower = flowerOf(b);
  const auto addOrchid = [&](const V3& at, double angle, double radius) {
    const V3 axis = polar(angle, 1, (is_moth ? 0.02 : 0.14) + 0.14 * b.random()).normalized();
    addOrchidFlower(b, at, axis, radius * (1 + 0.08 * b.random()), flower);
  };
  const int cluster = is_moth ? 1 : is_dancing ? 5 : b.count;
  for (int i = 0; i < cluster; i++) {
    const double a = b.phase + i * golden, r = 0.148 * sqrt(double(i) / cluster);
    const double h = is_moth ? 0.078 : is_cane ? 0.38 + 0.29 * b.rng() : is_dancing ? 0.145 : 0.273 + 0.074 * b.rng();
    const V3 foot = polar(a, r), tip = polar(a, r + h * 0.32, h);
    if (is_cane)
      b.sweep([&](double t) { return foot.lerp(tip, t); },
              [](double t) { return 0.022 * (0.75 + 0.39 * sin(PI * t) + 0.131 * cos(16 * PI * t)); }, b.varied(b.base),
              {.rows = 32, .cols = 8});
    else if (!is_moth)
      b.bead(foot.lerp(tip, 0.5), h * (is_dancing ? 0.243 : 0.19), h * 0.55, b.base.lerp(Colour("#8fa85c"), 0.35),
             {.axis = (tip - foot).normalized(), .cols = 12,
              .shape = [](double z, double q) { return (1 - 0.32 * z) * (1 + 0.05 * cos(6 * q)); },
              .paint = [](double t, double q, const Colour& c,
                          const V3&) { return c * (0.94 + 0.1 * t + 0.07 * cos(6 * q)); }});
    const int blades = is_single ? 1 : is_moth ? 7 : is_cane ? 6 : is_dancing ? 4 : 2;
    for (int j = 0; j < blades; j++) {
      const double dir = a + j * PI + 0.237 * b.random();
      const double length = (is_moth ? 0.362 : is_cane ? 0.224 : is_dancing ? 0.428 : 0.19) * (0.82 + 0.31 * b.rng());
      b.blade(foot.lerp(tip, is_cane ? 0.31 + j * 0.125 : is_moth ? 0.02 + j * 0.16 : 0.91), dir, length,
              length * (is_moth ? 0.13 * j - 0.19 : is_cane ? 0.32 : is_dancing ? 0.92 : 1.7),
              length * (is_moth ? 0.31 : is_cane ? 0.151 : is_dancing ? 0.066 : 0.3), b.base,
              {.rows = b.close ? 16 : 10, .arch = length * 0.28, .fold = 0.32, .twist = 0.38 * b.random(),
               .power = is_moth ? 0.48 : 0.67, .flare = 0.36});
    }
    for (int j = 0; j < (is_moth ? 8 : 3); j++) {
      const double dir = a + j * golden;
      b.sweep([&](double t) {
        return foot + polar(dir + sin(t * 7 + i) * 0.24) * (t * 0.236) + upward * (0.064 * t * sin(t * PI));
      }, [](double t) { return 0.012 * (1 - 0.87 * t); }, Colour("#98ad89"), {.rows = 10, .cols = 5});
    }
    const int spikes = is_moth ? b.count : i < (is_dancing || is_cane ? 4 : 3) ? 1 : 0;
    for (int j = 0; j < spikes; j++) {
      const double dir = (is_moth ? 0.35 : a) + PI * j + 0.31 * b.random();
      const double reach = (is_moth ? 0.53 : is_dancing ? 0.31 : is_cane ? 0.27 : 0.26) * (0.93 + 0.19 * b.random());
      const double rise = (is_moth ? 0.79 : is_dancing ? 0.86 : is_cane ? 0.38 : 0.52) * (0.94 + 0.16 * b.random());
      const auto path = [&](double t) {
        return tip + polar(dir) * (reach * pow(t, is_moth ? 2.58 : 1.66)) +
               upward * (rise * t * (1 + (is_moth ? 0.64 : 0.19) * (1 - t)));
      };
      b.sweep(path, [](double t) { return 0.0094 * (1 - 0.75 * t); }, b.base * 0.69, {.rows = 14, .cols = 6});
      const int levels = f == "coccinea" ? 2 : is_moth ? 7 : is_dancing ? 11 : is_cane ? 5 : 3;
      const double first = is_moth || is_cane || is_dancing ? 0.39 : 0.66;
      for (int k = 0; k < levels; k++) {
        const double t = first + (0.98 - first) * k / (levels - 1);
        // Moth orchids turn every bloom to one side of the arching spray.
        const double facing = is_moth      ? PI / 2 + (k % 2 ? 0.75 : -0.75)
                              : is_dancing ? dir + k * golden
                                           : dir + (k % 2 ? 1 : -1) * ((is_cane ? 0.93 : 0.5) + 0.29 * b.random());
        const double length = is_dancing ? 0.3 * (1 - 0.68 * t) : w * 0.72;
        const V3 node = path(t), end = node + polar(facing) * length + upward * (0.44 * length);
        b.stem(node, end, 0.004, 0.0023, b.base);
        if (k == levels - 1) {
          b.bead(end, w * 0.17, w * 0.34, b.base.lerp(b.accent, 0.7),
                 {.axis = polar(facing, 0.8, 0.6), .rows = 6, .shape = [](double z, double) { return 1 - 0.25 * z; }});
        } else if (!is_dancing) {
          const double turned = is_moth ? PI / 2 + (k % 2 ? 0.4 : -0.3) + 0.15 * b.random() : facing;
          addOrchid(end, turned, w * (is_moth ? 0.82 : 1) * (1 - 0.23 * t));
        } else {
          for (int m = 0; m < 4; m++) {
            const double side = facing + (m % 2 ? 1 : -1) * 1.14;
            const V3 root = node.lerp(end, 0.34 + m * 0.22), at = root + polar(side) * 0.041 + upward * 0.024;
            b.stem(root, at, 0.0025, 0.001, b.base);
            addOrchid(at, side, w * 0.78);
          }
        }
      }
    }
  }
}

// Tillandsia usneoides. Countless fine, curling threads hang in soft ropes.
void spanishMoss(Brush& b) {
  const Colour silver = b.base.lerp(b.accent, 0.5).lerp(Colour("#d2dccd"), 0.72) * 1.32, green("#8c9a84");
  const int ropes = b.count + 6;
  for (int i = 0; i < ropes; i++) {
    const double a = b.phase + i * golden, h = i ? 0.42 + 0.58 * b.rng() : 1, swing = b.random(),
                 drop = 0.06 * b.rng();
    const V3 root = polar(a, sqrt(double(i) / ropes) * 0.15, 1 - drop);
    const auto path = [&](double t) {
      return root + polar(a) * (0.05 * t + 0.02 * sin(5 * t + i)) +
             polar(a + PI / 2) * (0.045 * swing * sin(3.4 * t) * t) + upward * (-(h - drop) * t);
    };
    b.sweep(path, [](double t) { return 0.0026 * (1 - 0.6 * t); }, silver, {.rows = 9, .cols = 3, .tile = 3});
    const int n = int(rounded(88 * h));
    for (int j = 0; j < n; j++) {
      const V3 at = path((j + b.rng()) / (n + 2));
      const double q = b.rng() * tau, length = 0.075 + 0.08 * b.rng(), loops = 3 + 4 * b.rng(),
                   wide = 0.016 + 0.022 * b.rng(), flip = b.random() > 0 ? 1 : -1;
      const Colour tint = silver.lerp(green, 0.45 * b.rng());
      addStrand(b, [&](double t) {
        return at + polar(q + flip * loops * t, wide * sin(min(1.0, t * 2.2) * PI * 0.5),
                          -length * t + 0.012 * sin(9 * t));
      }, 0.0074, b.varied(tint, 0.5), {.rows = 5, .side = polar(q + 1.2, 1, 0.4)});
    }
  }
}

// Tillandsia ionantha. A tight ball of stiff, silvery, tapering leaves that blush towards the centre, with slim violet
// tubes and long stamens.
void ionantha(Brush& b) {
  const int n = b.count + 14;
  const Colour dull = b.base.lerp(Colour("#a9b7a2"), 0.42), silver("#d9ded2"), violet("#5b34ad");
  for (int i = 0; i < n; i++) {
    const double t = (i + 0.3) / n, a = b.phase + i * golden, length = 0.62 * (1 - 0.36 * t) * (0.9 + 0.2 * b.rng());
    addPulp(b, polar(a, 0.05 * (1 - t)), polar(a, 1, -0.1 + 2.7 * pow(t, 1.5)).normalized(), length,
            0.052 * (1 - 0.3 * t), 0.02, dull.lerp(b.accent, 0.95 * clamp((t - 0.42) * 2.1)),
            {.shape = [](double y) { return pow(1 - y, 0.8) * 0.98 + 0.02; }, .neck = 1,
             .bend = 0.24 + 0.2 * b.random() * (1 - t), .keel = 0.5, .rows = b.close ? 9 : 6, .cols = 6,
             .paint = [&](double y, double x, const Colour& c, double) {
               return c.lerp(silver, 0.22 * (1 - y) + (abs(x) > 0.9 ? 0.2 : 0));
             }});
  }
  for (int i = 0; i < 4; i++) {
    const double a = b.phase + i * golden, reach = 0.29 - 0.03 * i;
    const V3 dir = polar(a, 0.24, 1).normalized(), at = polar(a, 0.025, 0.34), mouth = at + dir * reach;
    addTrumpet(b, at, dir, 0.3 - 0.03 * i, 0.0145, violet,
               {.flare = 1.02, .lobes = 3, .rows = 5, .cols = 7, .cut = 0.35, .tip = Colour("#7a4fd0")});
    for (int k = 0; k < 5; k++) {
      const V3 out = (dir + polar(k * 1.257) * 0.16).normalized(), end = mouth + out * (0.07 + 0.015 * b.rng());
      b.stem(mouth + dir * -0.03, end, 0.0028, 0.0022, k ? violet : white, {.cols = 3});
      b.bead(end, 0.007, 0.012, Colour(k ? "#f2c51f" : "#fbfbf4"), {.axis = out, .rows = 3, .cols = 5});
    }
  }
}

// An air plant of dry places, whose leaves curl up.
void xeric(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, k = double(i) / b.count;
    const Colour tint = b.varied(b.base);
    const double length = (0.97 - 0.42 * k) * (0.9 + 0.19 * b.rng());
    const double curl = (1 - k) * 4.53 + 0.61 + 0.56 * b.random();
    b.blade({}, a, 1, 1, b.width * (1.4 - 0.65 * k), tint,
            {.rows = b.close ? 30 : 18, .fold = 0.62, .twist = curl * 0.67, .power = 0.49, .flare = -0.93,
             .edge = [](double t, double) { return 1.42 - t; },
             .paint = [&](double, double x, const Colour& c) { return c.lerp(b.accent, 0.44 * pow(abs(x), 5)); },
             .mid = [&](double t) {
               return polar(a + curl * t * t * 0.38) * (length * (0.16 * t + 0.84 * (1 - cos(curl * t)) / curl)) +
                      upward * (length * (0.09 * t + 1.22 * sin(t * curl) / curl));
             }});
  }
}

void quill(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + i * golden, k = double(i) / b.count;
    const Colour tint = b.varied(b.base);
    const double length = (0.97 - 0.42 * k) * (0.9 + 0.19 * b.rng());
    LeafStyle leaf{.arch = length * (0.46 - 0.31 * k), .fold = 0.72, .power = 0.46, .flare = -1.23};
    leaf.twist = 0.58 * b.random();
    leaf.curve = 0.157 * b.random();
    b.blade({}, a, length * (1 - 0.93 * k), length * (1.33 * k + 0.25), b.width, tint, leaf);
  }
  // A flat paddle of overlapping bracts in two rows and one plane.
  const Colour violet("#5a35b8"), hot = b.accent.lerp(Colour("#ff4fae"), 0.5), green("#a8c25a"), pink("#ffb3dc");
  const V3 side = polar(b.phase);
  V3 face = polar(b.phase + PI / 2);
  if (face.z < 0) face = -face;
  b.stem({}, {0, 0.66, 0}, 0.0085, 0.0085, b.base.lerp(b.accent, 0.25));
  for (int j = 0; j < 21; j++) {
    const double t = j / 20.0, wide = 0.74 + 0.5 * sin(PI * (0.1 + 0.66 * t));
    const int sign = j % 2 ? 1 : -1;
    const V3 at = V3{0, 0.66 + t * 0.44, 0} + side * (sign * 0.004);
    const V3 dir = (side * (sign * (1.08 - 0.92 * t * t)) + upward * 0.75).normalized();
    // Lower bracts are thicker, so each one laps over the next above it.
    addPulp(b, at, dir, 0.2 * wide, 0.047 * wide, 0.027 - 0.016 * t, b.varied(hot, 0.3),
            {.face = face,
             .shape = [](double y) {
               return (0.8 + 0.35 * sin(PI * min(1.0, y * 1.25))) * sqrt(std::max(0.0, 1 - pow(y, 2.4)));
             },
             .neck = 0.75, .keel = 0, .rows = 6, .cols = 8,
             .paint = [&](double y, double x, const Colour& c, double) {
               return y > 0.95 ? c.lerp(green, 0.35) : (c * (0.62 + 0.5 * y)).lerp(pink, abs(x) > 0.6 ? 0.45 * y : 0);
             }});
    if (j != 6 && j != 11 && j != 14) continue;
    const V3 edge = at + dir * (0.2 * wide * 0.92);
    addTrumpet(b, edge + dir * -0.03, dir, 0.045, 0.008, violet,
               {.flare = 1, .lobes = 3, .rows = 3, .cols = 6, .cut = 0});
    addCorolla(b, edge + dir * 0.012, 0.088, violet,
               {.axis = (side * sign + upward * 0.35 + face * 0.8).normalized(), .petals = 3, .cup = 0.12,
                .width = 0.62, .waist = 0.75, .throat = Colour("#efe6ff"), .spin = j});
  }
}

}  // namespace

Form epiphyteForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (f == "coccinea" || f == "purpurata") return orchids;
  if (!nature.is("collection", "epiphytes")) return nullptr;
  return f == "spanish" ? spanishMoss : f == "xeric" ? xeric : f == "blush" ? ionantha : f == "quill" ? quill : orchids;
}

}  // namespace treegen
