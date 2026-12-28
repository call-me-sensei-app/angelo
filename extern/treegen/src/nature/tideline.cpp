// What the sea leaves behind: shells, barnacles, driftwood and wrack. Ported from nature/tideline.js.
#include "nature/forms.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// A cockle: two halves that meet.
void addValves(Brush& b, const V3& foot, double angle, double size) {
  constexpr double rise = 0.076;
  constexpr int ribs = 21;
  const double length = size * 1.84;
  const V3 forward = polar(angle, cos(rise), sin(rise)), side = polar(angle + PI / 2), normal = side.cross(forward);
  const Colour tint = b.varied(b.base, 0.58);
  const double phase = b.rng() * tau;
  for (const int sign : {1, -1})
    b.patch(b.close ? 32 : 18, b.close ? 84 : 48, 3, [&](double u, double t) -> Brush::Dot {
      const double x = 2 * u - 1, rib = 0.5 + 0.5 * cos(u * tau * ribs), ripple = 0.066 * (rib - 0.5);
      const double y = 0.206 * sqrt(max(0.0, sin(t * PI))) * (1 - x * x);
      const double w = pow(0.001 + sin(PI * t), 0.43) * (0.56 + t * 0.52);
      const double z = t * (1 - 0.097 * x * x + ripple * 0.51);
      const double bands = sin(79 * t + 1.4 * sin(7 * u) + phase);
      const double mark = clamp(0.12 + 0.31 * rib + 0.13 * bands + 0.44 * pow(t, 7) + 0.08 * cos(u * 24));
      return {foot + forward * (length * z) + side * (length * 0.594 * x * w) +
                  normal * (length * (sign * (y + w * ripple) + 0.164)),
              tint.lerp(b.accent, mark) * (0.62 + 0.54 * t)};
    });
}

// Convex disc with rounded ribs, a gently scalloped edge and two hinge ears.
void addScallop(Brush& b, const V3& foot, double angle, double size) {
  const V3 forward = polar(angle), side = polar(angle + PI / 2);
  const Colour tint = b.varied(b.base, 0.58);
  const double phase = b.rng() * tau, length = size * 1.75;
  b.patch(b.close ? 34 : 20, b.close ? 120 : 76, 3, [&](double u, double t) -> Brush::Dot {
    const double x = 2 * u - 1, a = x * 0.93, rib = 0.5 + 0.5 * cos(x * PI * 19);
    const double r = t * length * pow(cos(a), 0.62) * (1 + 0.022 * (rib - 0.5) * t * t * t);
    const double dome =
        pow(1 - pow(t, 2.6), 0.8) * pow(min(1.0, t * 3.2), 0.7) * sqrt(max(0.0, 1 - 0.96 * pow(x, 6)));
    V3 place = foot + forward * (cos(a) * r) + side * (sin(a) * r);
    place.y += length * (0.22 * dome + 0.017 * rib * min(1.0, 4 * t) * (1 - 0.5 * t) + 0.006);
    const double ring = 0.5 + 0.5 * sin(16 * pow(t, 1.4) + phase + 0.2 * rib);
    return {place, tint.lerp(b.accent, clamp(0.1 + 0.3 * rib + 0.34 * ring * t + 0.4 * pow(1 - t, 5))) *
                       (0.88 + 0.16 * rib)};
  });
  for (const int s : {-1, 1})
    b.patch(4, 5, 3, [&](double u, double t) -> Brush::Dot {
      const double wide = length * ((1 - u) * 0.27 * t + u * (0.27 - 0.03 * sin(PI * t)));
      V3 place = foot + forward * (length * 0.21 * t) + side * (s * wide);
      place.y += length * (0.05 * (1 - u * 0.6) + 0.006 * cos(u * 16) + 0.004);
      return {place, tint.lerp(b.accent, 0.45) * (0.86 + 0.1 * t)};
    });
}

// Closed, lopsided teardrop: narrow at the beak, straight below and round at the end.
void addMussel(Brush& b, const V3& foot, const V3& axis, double spin, double size) {
  const V3 flat = (abs(axis.y) > 0.9 ? polar(spin) : upward).cross(axis).normalized();
  const V3 wide = flat * cos(spin) + axis.cross(flat) * sin(spin), thick = axis.cross(wide);
  const Colour tint = b.varied(b.base, 0.7), worn = b.base.lerp(Colour("#6f5f7a"), 0.5 * b.rng());
  b.patch(b.close ? 24 : 13, b.close ? 32 : 18, 3, [&](double u, double s) -> Brush::Dot {
    const double a = u * tau, t = 1 - pow(1 - s, 2.2), body = pow(t, 0.52) * sqrt(max(0.0, 1 - pow(t, 5)));
    const double x = cos(a), y = (sin(a) < 0 ? -1 : 1) * pow(abs(sin(a)), 0.8);
    const double w = size * (0.235 + 0.06 * (x > 0 ? 1 : 0)) * body;
    const double seam = 1 - abs(sin(a)), growth = 0.5 + 0.5 * sin(52 * t * (1 - 0.05 * x));
    const Colour shell = tint.lerp(worn, square(1 - t))
                             .lerp(b.accent, 0.05 * growth + 0.4 * pow(seam, 14) * t + 0.3 * pow(1 - t, 8));
    return {foot + axis * (size * t * (1 - 0.05 * x * body)) + wide * (w * x + size * 0.07 * sin(PI * t)) +
                thick * (size * 0.17 * body * (1 - 0.25 * t) * y),
            shell * (0.86 + 0.14 * growth)};
  }, true);
}

// Logarithmic coil, of a turret or of a moon snail. `growth` is the expansion of each turn.
void addSpiral(Brush& b, const V3& foot, const V3& axis, const V3& end, double r, bool is_long) {
  const V3 side = (end + axis * -end.dot(axis)).normalized(), cross = side.cross(axis);
  const int turns = is_long ? 12 : 5, cols = b.close || !is_long ? 28 : 14;
  const double growth = is_long ? 1.21 : 1.75, length = is_long ? 7.4 : 1.3;
  const double centre = is_long ? 0.53 : 0.66, across = is_long ? 0.47 : 0.63, along = is_long ? 0.74 : 0.84;
  const auto profile = [&](double t, double u, double inner) {
    const double theta = (t - 1) * turns * tau, g = pow(growth, (t - 1) * turns);
    const V3 out = side * cos(theta) + cross * sin(theta);
    // Spiral cords on the turret, only fine growth lines on the moon snail.
    const double cord = is_long ? 1 + 0.045 * cos(5 * u) : 1 + 0.004 * sin(31 * theta);
    const double flare = 1 + (is_long ? 0.05 : 0.03) * clamp((t - 0.985) * 66);
    return foot + axis * (r * length * (1 - g)) + out * (r * g * (centre + across * cos(u) * cord * inner * flare)) +
           axis * (r * g * along * sin(u) * cord * inner * flare);
  };
  b.patch(is_long ? (b.close ? 250 : 170) : b.close ? 150 : 92, cols, 3, [&](double u, double t) -> Brush::Dot {
    const double a = u * tau, g = pow(growth, (t - 1) * turns), band = 0.5 + 0.5 * cos(3 * a + 0.6);
    const double streak = 0.5 + 0.5 * sin(t * turns * tau * (is_long ? 4 : 5) + 1.2 * cos(2 * a));
    const double mark = is_long ? 0.12 + 0.42 * band + 0.26 * streak
                                : 0.2 + 0.24 * band + 0.1 * streak + 0.5 * square(clamp(-sin(a)));
    return {profile(t, a, 1), b.base.lerp(b.accent, clamp(mark)) * (is_long ? 0.8 + 0.2 * g : 0.94)};
  }, true);
  // A pale lip turns in and darkens into the mouth.
  b.patch(is_long ? 7 : 16, cols, 3, [&](double u, double t) -> Brush::Dot {
    const double inner = (1 - 0.13 * pow(t, 0.3)) * (is_long && t == 1 ? 0.02 : 1);
    return {profile(1 - (is_long ? 0.02 : 0.085) * t, u * tau, inner),
            b.accent.lerp(b.base, clamp(t * 1.6)) * (1.04 - (is_long ? 0.86 : 0.62) * pow(t, 0.7))};
  }, true);
}

// Low cone of six overlapping plates. Two inner plates close the diamond opening.
void addBarnacle(Brush& b, const V3& at, double r, double h, double seed) {
  const Colour pale = b.accent.lerp(Colour("#ffffff"), 0.35);
  const auto ridge = [&](double a) { return pow(abs(sin(3 * (a + 0.16 * sin(a * 2 + seed)) + seed)), 0.4); };
  const auto mouth = [&](double a) {
    return 0.4 / (pow(abs(cos(a - seed)), 1.1) + 1.45 * pow(abs(sin(a - seed)), 1.1));
  };
  const int cols = b.close ? 48 : 30;
  b.patch(b.close ? 9 : 5, cols, 3, [&](double u, double t) -> Brush::Dot {
    const double a = (1 - u) * tau, plate = ridge(a), fine = sin(13 * a + seed), q = pow(t, 0.8);
    V3 place = at + polar(a) * (r * ((1 - q) * (0.96 + 0.05 * sin(5 * a + seed) + 0.03 * fine) + q * mouth(a)) *
                                (0.9 + 0.1 * plate));
    place.y += h * (q * (0.86 + 0.14 * plate) - 0.12);
    return {place, b.base.lerp(pale, 0.45 + 0.55 * plate) * (0.72 + 0.26 * t + 0.06 * fine)};
  }, true);
  b.patch(3, cols, 3, [&](double u, double t) -> Brush::Dot {
    const double a = u * tau, slit = abs(cos(a - seed)), k = min(1.0, t * 3);
    V3 place = at + polar(a) * (r * mouth(a) * (0.94 - 0.92 * t));
    // The closing plates rise into a ridge that is split along its length.
    place.y += h * ((0.86 + 0.14 * ridge(a)) * (1 - k) + k * (0.52 + 0.16 * t) - 0.12);
    return {place, t < 0.2 ? pale * 0.7
                           : b.base.lerp(pale, 0.25) * (t > 0.9 || slit > 0.985 ? 0.22 : 0.42 + 0.2 * t)};
  }, true);
}

// The stone below a colony. Returns how high it is at a place.
std::function<double(const V3&)> addRock(Brush& b, double radius, double height, const Colour& tint, int cols,
                                         int rows) {
  const auto lift = [=, phase = b.phase](const V3& at) {
    const double q = std::hypot(at.x, at.z) / radius;
    return height * (pow(max(0.0, 1 - q * q), 0.6) + 0.12 * sin(4.1 * at.x + phase) * cos(3.7 * at.z) * (1 - q));
  };
  b.patch(rows, cols, 1, [&](double u, double t) -> Brush::Dot {
    const double a = (1 - u) * tau;
    V3 place = polar(a, radius * (1 - t) * (1 + 0.07 * sin(3 * a + b.phase) + 0.04 * sin(7 * a - b.phase)));
    if (t > 0) place.y = lift(place);
    return {place, tint * (0.85 + 0.12 * sin(5 * a + 9 * t))};
  }, true);
  return [=](const V3& at) { return max(0.0, lift(at)); };
}

// Crowded cones of mixed size on their own dark stone.
void barnacles(Brush& b) {
  const double w = b.width, radius = w * 5.6;
  const int n = int(rounded(b.count * 1.5));
  const auto ground = addRock(b, radius, w * 1.9, Colour("#565450"), b.close ? 48 : 30, b.close ? 14 : 9);
  for (int i = 0; i < n; i++) {
    const double a = i * golden + b.phase, q = sqrt((i + 0.4) / n) * 0.93;
    const double r = w * (i % 5 == 3 ? 0.42 : 0.62 + 0.36 * b.rng());
    V3 at = polar(a, radius * q * (1 + 0.03 * b.random()));
    at.y = ground(at);
    addBarnacle(b, at, r, r * (0.72 + 0.32 * b.rng()), i * 1.7 + b.phase);
  }
}

// A tight bed. The beaks point down and the rounded ends face up and out.
void mussels(Brush& b) {
  const double w = b.width, radius = w * 3;
  const int n = int(rounded(b.count * 2.4));
  const auto ground = addRock(b, radius * 1.22, w * 1.2, Colour("#66625a"), b.close ? 40 : 26, b.close ? 10 : 7);
  for (int i = 0; i < n; i++) {
    const double a = i * golden + b.phase, q = sqrt((i + 0.3) / n);
    V3 at = polar(a, radius * q);
    const double tilt = 0.42 + 0.55 * b.rng() + 0.3 * (1 - q), dir = a + 1.5 * b.random() * (1.15 - q * 0.5);
    // Byssus threads hold the beak in the rock, so sink it a little.
    at.y = ground(at) - w * 0.16;
    const double spin = b.rng() * PI, size = w * (2 + 1.1 * b.rng());
    addMussel(b, at, polar(dir, cos(tilt), sin(tilt)), spin, size);
  }
}

void driftwood(Brush& b) {
  const double w = b.width;
  const auto path = [&](double t) {
    return V3{(t - 0.5) * 3.46, 0.18 + 0.189 * t + 0.089 * sin(t * 7), 0.23 * cos(t * 6 + b.phase)};
  };
  SweepStyle grain{.rows = b.close ? 40 : 22, .cols = b.close ? 44 : 24};
  grain.sculpt = [&](const V3& at, const V3& centre, double t, double a) {
    return centre.lerp(at, 1 + 0.12 * sin(11 * a + 4 * t) + 0.053 * sin(23 * a + 7 * t + b.phase));
  };
  grain.paint = [&](double t, double a, const Colour&, const V3&) {
    return b.base.lerp(b.accent, clamp(0.36 + 0.21 * sin(a * 11 + t * 4) + 0.16 * cos(a * 17 - 2 * t) + 0.44 * t));
  };
  SweepStyle fine = grain;
  fine.rows = 7;
  fine.cols = 12;
  b.sweep(path, [&](double t) { return w * (1.24 - 0.68 * t) * (1 - 0.91 * pow(t, 13)); }, b.base, grain);
  b.bead(path(0), w * 1.23, w * 0.18, b.base, {.axis = {1, 0, 0}, .rows = 6, .cols = 17});
  for (int j = 0; j < b.count; j++) {
    const V3 root = path((j + 0.23) / b.count);
    const double a = b.phase + golden * j, length = (1 + 0.52 * b.random()) * (j % 3 ? 0.553 : 1.06);
    const auto branch = [&](double t) {
      return root + polar(a + t * 0.38) * (length * t) + upward * (length * (0.46 * t + 0.136 * sin(t * 6)));
    };
    b.sweep(branch, [&](double t) { return w * (0.73 - 0.69 * t); }, b.accent, grain);
    if (j % 2) continue;
    const V3 from = branch(0.56), tip = from + polar(a - 0.67) * (length * 0.45) + upward * 0.143;
    b.sweep([&](double t) { return from.lerp(tip, t); }, [&](double t) { return w * (0.38 - 0.36 * t); }, b.accent,
            fine);
  }
}

// Limp kelp thrown up in a line: ruffled straps, round stipes and floats.
void kelpLine(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double lift = 0.02 + 0.03 * b.rng();
    const V3 at{(double(i) / (b.count - 1) - 0.5) * 2.5, lift, 0.24 * b.random()};
    for (int j = 0; j < 3; j++) {
      const double length = 0.62 + 0.5 * b.rng(), back = b.rng() < 0.5 ? 0 : PI, a = back + 0.75 * b.random();
      const double bend = 1.1 * b.random(), phase = b.rng() * tau, hump = 0.06 + 0.1 * b.rng();
      const double wide = b.width * (0.95 + 0.55 * b.rng());
      const Colour tint = b.varied(j == 1 ? b.base.lerp(b.accent, 0.65) : b.base, 0.5);
      b.blade(at, a, length, 0, wide, tint,
              {.rows = b.close ? 34 : 20, .cols = b.close ? 8 : 4, .fold = 0.06, .twist = 0.6 * b.random(),
               .power = 0.22, .ripple = 0.24,
               .edge = [&](double t, double x) { return 1 + 0.09 * sin(34 * t + 3 * x + phase); },
               .mid = [&](double t) {
                 V3 place = at + polar(a + bend * t) * (length * t);
                 place.y = max(0.008, at.y + hump * sin(PI * t) * (1 + 0.6 * sin(9 * t + phase)) + 0.03 * j - 0.03 * t);
                 return place;
               }});
      if (j) continue;
      const auto stipe = [&](double t) {
        V3 place = at + polar(a + 2.6 + bend * 1.3 * t) * (length * 0.95 * t);
        place.y = 0.022 + 0.05 * sin(PI * t) + 0.018 * sin(8 * t + phase);
        return place;
      };
      b.sweep(stipe, [](double t) { return 0.0115 * (1 - 0.4 * t); }, b.base.lerp(b.accent, 0.45),
              {.rows = 13, .cols = 6, .tile = 3});
      if (i % 2) continue;
      for (const double t : {0.5, 0.78})
        b.bead(stipe(t) + polar(phase, 0.02, 0.012), 0.022, 0.034, b.accent,
               {.axis = polar(phase), .rows = 6, .cols = 8});
    }
  }
}

// Turrets rest on their last whorl and on the tip of the spire. Each lies clear of the ones before it.
void turrets(Brush& b) {
  using Line = std::array<V3, 9>;
  struct Shell {
    Line line;
    double size;
  };
  std::vector<Shell> laid;
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, dir = a + b.random() * 0.49, slope = 0.128;
    const double s = b.width * (0.76 + 0.44 * b.rng()) * 0.62;
    const V3 point = polar(dir + 1.2, cos(slope), -sin(slope));
    const auto place = [&](double distance) {
      Line line;
      for (int k = 0; k < 9; k++) {
        line[size_t(k)] = polar(a, distance) + point * ((k - 4) * 0.95 * s);
        line[size_t(k)].y = 0;
      }
      return line;
    };
    const auto touches = [&](const Line& line, const Shell& other) {
      for (size_t k = 0; k < 9; k++)
        for (size_t h = 0; h < 9; h++)
          if (line[k].distanceTo(other.line[h]) < (s * (12 - double(k)) + other.size * (12 - double(h))) * 0.115)
            return true;
      return false;
    };
    double far = sqrt(double(i)) * 2.2 * b.width;
    while (std::ranges::any_of(laid, [&](const Shell& other) { return touches(place(far), other); }))
      far += 0.2 * b.width;
    laid.push_back({place(far), s});
    addSpiral(b, polar(a, far, s * 1.02) + point * (-3.4 * s), point, polar(dir - 0.37, 0.8, 0.6), s, true);
  }
}

void shells(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = i * golden + b.phase, dir = a + b.random() * 0.49, q = sqrt(double(i));
    const double r = b.width * (0.76 + 0.44 * b.rng());
    if (b.form == "snail")
      addSpiral(b, {0, r * 1.7, 0}, V3{-0.36, 0.9, -0.22}.normalized(), {0.95, 0.1, 0.28}, r, false);
    else if (b.form == "scallop") addScallop(b, polar(a, q * r * 1.35), dir + PI * 0.36, r);
    else addValves(b, polar(a, q * r * 1.21), dir + PI * 0.36, r);
  }
}

}  // namespace

Form tidelineForm(const Row& nature) {
  if (!nature.is("collection", "tideline")) return nullptr;
  const std::string_view f = nature.text("form");
  if (f == "drift") return driftwood;
  if (f == "barnacle") return barnacles;
  if (f == "mussel") return mussels;
  if (f == "wrackline") return kelpLine;
  return f == "turret" ? turrets : shells;
}

}  // namespace treegen
