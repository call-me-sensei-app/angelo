#include "leaf_marks.hpp"

namespace treegen::leaf {

using std::abs, std::atan2, std::cos, std::exp, std::floor, std::hypot, std::max, std::min, std::pow, std::sin;

namespace {

// The same noise at the same place, whatever is drawn before it.
double cell(double i, double j, double k) {
  const double s = sin(i * 127.1 + j * 311.7 + k * 74.7) * 43758.5453;
  return s - floor(s);
}

double blotches(double x, double y, double k) {
  const double i = floor(x), j = floor(y), u = smooth(x - i), v = smooth(y - j);
  const double low = mix(cell(i, j, k), cell(i + 1, j, k), u), high = mix(cell(i, j + 1, k), cell(i + 1, j + 1, k), u);
  return mix(low, high, v);
}

// A blade between two ends: how wide it is where `t` goes from 0 to 1.
double hump(double t, double power) { return pow(sin(PI * min(1.0, t)), power); }

Marking tinted(bool is_leaf, double amount, const Colour& tint, double light = 1) {
  return {is_leaf, tint, amount, light};
}

// Crimson blotches spread inwards from the margin of yellow-green blades.
Marking horopito(const Spot& p, double width) {
  const double f = p.strand.f, s = p.x * p.strand.side;
  const int variant = p.strand.variant;
  const double wave =
      0.62 * blotches(s * 3.1 + 7, f * 5.2 + 3 * variant, 1) + 0.38 * blotches(s * 8, f * 13, 5 + variant);
  const double rim = clamp((p.x / max(0.05, width) - 0.62) * 2.4), share = variant % 2 ? 0.11 : -0.12;
  return tinted(true, 0.92 * clamp((wave + 0.36 * rim + share - 0.68) * 7), {0.72, 0.13, 0.17});
}

// The caterpillar of a looper moth leaves almost no blade whole.
Marking kawakawa(const Spot& p) {
  // Between the ribs: where across and along the blade, and how large.
  constexpr double bites[2][9][3] = {
      {{-0.5, 0.34, 0.085}, {0.42, 0.27, 0.06}, {0.58, 0.47, 0.1}, {-0.3, 0.6, 0.07}, {0.27, 0.68, 0.055},
       {-0.62, 0.5, 0.05}, {0.2, 0.4, 0.04}, {-0.24, 0.24, 0.04}, {0.46, 0.62, 0.045}},
      {{0.52, 0.31, 0.09}, {-0.38, 0.42, 0.075}, {-0.6, 0.29, 0.055}, {0.3, 0.56, 0.08}, {-0.21, 0.71, 0.05},
       {0.6, 0.5, 0.05}, {-0.5, 0.56, 0.085}, {0.2, 0.28, 0.035}, {-0.2, 0.52, 0.035}}};
  const double f = p.strand.f, s = p.x * p.strand.side;
  bool is_leaf = true;
  for (const auto& [a, b, r] : bites[p.strand.variant % 2]) {
    const double dx = (s - a) * 0.92, dy = f - b, turn = atan2(dy, dx);
    if (hypot(dx, dy) < 0.68 * r * (1 + 0.3 * sin(2 * turn + 9 * a) + 0.17 * sin(5 * turn + 21 * b))) is_leaf = false;
  }
  // Ribs like the fingers of a hand, paler than the blade.
  const double angle = atan2(p.x, f - 0.14), reach = hypot(p.x, f - 0.14);
  const double rib = min({abs(angle), abs(angle - 0.42 - 0.12 * reach), abs(angle - 0.92 - 0.2 * reach),
                          abs(angle - 1.55)});
  return tinted(is_leaf, 0.55 * exp(-rib * reach * 46) * clamp(1.3 - reach), {0.76, 0.82, 0.44});
}

// A slim blade on a wider card keeps a clean edge from afar. The young tips of toro flush red.
Marking slim(const Spot& p) {
  const double f = p.strand.f, x = p.x;
  const double edge = 0.5 * hump(0.04 + 0.96 * f, 0.62) * (0.8 + 0.36 * f);
  const double flush = p.strand.variant == 3 ? 0.4 * clamp(1.6 * f - 0.7) : 0;
  return tinted(f > 0 && f < 1 && x < max(edge, 0.03), max(0.5 * exp(-x * 60), flush), {0.78, 0.68, 0.34});
}

// Shallow, angular lobes make a wavy polygon of the big soft blade.
Marking rangiora(const Spot& p) {
  const double f = p.strand.f, x = p.x;
  const double q = f * 3.3 + 0.24 * p.strand.side + 0.31 * p.strand.variant - 0.35 * x, tooth = q - floor(q);
  const double lobe = tooth < 0.62 ? tooth / 0.62 : (1 - tooth) / 0.38;
  const double edge = 0.95 * hump(0.05 + 0.95 * f, 0.52) * (1.2 - 0.46 * f) * (0.84 + 0.16 * sin(1.57 * lobe));
  const bool is_leaf = (f > 0.02 + 0.06 * exp(-x * 5) && f < 1 && x < edge) || (x < 0.026 && f < 0.4);
  return tinted(is_leaf, 0.5 * exp(-x * 34), {0.78, 0.82, 0.62});
}

// The young leaf of toothed lancewood: a stiff, dark ruler with a few coarse hooks that point back to the stem. Each
// rises slowly on the side of the tip and is cut off square below.
Marking ferox(const Spot& p) {
  const double f = p.strand.f, x = p.x;
  const double along = f * 9 + (p.strand.side > 0 ? 0.42 : 0) + 0.13 * p.strand.variant, step = along - floor(along);
  const double hook = f > 0.07 && f < 0.95 ? max(0.0, 1 - step * 2.5) * (0.55 + 0.45 * f) : 0;
  const double club = 0.2 * exp(-square((f - 0.9) / 0.09));
  const double body = (0.32 + 0.1 * f + club) * std::sqrt(clamp(f * 14)) * pow(clamp((1 - f) * 16), 0.6);
  const bool is_leaf = x < body + min(0.36, 0.52 * hook);
  const double rib = clamp((0.135 - x) * 14);
  if (rib > 0) return tinted(is_leaf, 0.9 * rib, {0.72, 0.42, 0.13});
  const double spot = clamp((0.36 - abs(step - 0.72) * 6) * 4) * clamp((x - body * 0.45) * 9);
  return tinted(is_leaf, 0.75 * spot, {0.63, 0.6, 0.42});
}

// The margin is even. Its crisp wave is only light and shade.
Marking akiraho(const Spot& p) {
  const double f = p.strand.f, x = p.x;
  const double wave = sin(22 * f + 1.6 * p.strand.variant + (p.strand.side > 0 ? 0 : 1.9));
  return tinted(x < 0.95 * hump(0.03 + 0.97 * f, 0.42) * (1 + 0.02 * wave), 0.5 * exp(-x * 26), {0.8, 0.82, 0.5},
                1 + 0.2 * wave * pow(x, 1.6));
}

// Sharp spines stand between shallow scoops of a long, grey-green blade.
Marking holly(const Spot& p) {
  const double f = p.strand.f, x = p.x;
  const double q = 9 * f + (p.strand.side > 0 ? 0.45 : 0) + 0.2 * p.strand.variant;
  const double cusp = abs(2 * (q - floor(q)) - 1), body = hump(0.05 + 0.95 * f, 0.55) * (1.1 - 0.42 * f);
  const double rib = q - x * 1.4, vein = 0.2 * exp(-abs(rib - rounded(rib)) * 16);
  return tinted(x < 0.9 * body * (0.72 + 0.34 * pow(cusp, 2.6)), max(0.6 * exp(-x * 30), vein), {0.82, 0.86, 0.68},
                1 + 0.26 * (cusp - 0.45) * x);
}

// Broadest above the middle, with a few blunt teeth near the tip.
Marking kaikomako(const Spot& p) {
  const double f = p.strand.f, x = p.x, q = (f - 0.5) / 0.145 + (p.strand.side > 0 ? 0.35 : 0);
  const double notch = f > 0.52 && f < 0.95 ? pow(abs(cos(PI * q)), 7) : 0;
  return tinted(x < 0.95 * hump(0.03 + 0.95 * pow(f, 1.35), 0.62) * (1 - 0.2 * notch), 0.6 * exp(-x * 30),
                {0.78, 0.84, 0.42});
}

// Many separate, oblong leaflets along an axis.
Marking kowhai(const Spot& p) {
  constexpr double pairs = 14, pitch = 0.062;
  const double f = p.strand.f, x = p.x, q = (f - 0.07 - 0.03 * x) / pitch - (p.strand.side > 0 ? 0.3 : 0);
  const double row = min(pairs - 1, max(0.0, rounded(q)));
  const double reach =
      0.96 - 0.34 * pow(abs(row / (pairs - 1) - 0.42), 1.5) * 2 + 0.04 * sin(row * 5 + p.strand.variant);
  const double t = (x - 0.05) / (reach - 0.05), d = abs(q - row), apex = (f - 0.9) / 0.09;
  const bool is_blade = t > 0 && t < 1 && d < 0.33 * hump(0.04 + 0.96 * t, 0.42);
  const bool is_tip = apex > 0 && apex < 1 && x < 0.17 * hump(apex, 0.6), is_axis = x < 0.028 && f < 0.91;
  return tinted(is_blade || is_tip || is_axis || (t > -1 && t <= 0 && d < 0.07),
                is_axis ? 0.6 : 0.4 * exp(-d * 26), {0.8, 0.78, 0.4}, 1.04 - 0.16 * t);
}

// A whole feathery shoot: curved side twigs with leaves as fine as needles, and small flowers with five petals.
Marking kanuka(const Spot& p) {
  const double u = p.x * p.strand.side * 0.34, f = p.strand.f;
  const int variant = p.strand.variant;
  bool is_leaf = false, is_wood = false, is_white = false, is_eye = false;
  double light = 1;
  for (int i = 0; i < 13; i++) {
    double along = f, across = u, length = 0.985;
    if (i) {
      const double y0 = 0.02 + 0.066 * i + 0.02 * cell(i, variant, 3);
      length = (0.4 - 0.021 * i) * (0.86 + 0.24 * cell(i, variant, 5));
      const double s = u * (i % 2 ? 1 : -1), v = f - y0;
      if (s < -0.04 || v < -0.05 || v > length + 0.03) continue;
      // Twigs leave the axis aslant and sweep up to the light.
      const double bow = 0.74 * v - 0.62 * v * v / length;
      along = v * 1.18;
      across = (s - bow) * 0.85;
      length *= 1.1;
    }
    if (along < 0 || along > length) continue;
    const double near = abs(across);
    if (near < 0.0026) is_wood = is_leaf = true;
    if (near < 0.03) {
      const int hand = across > 0;
      const double c = along / 0.0135 - near * 74 + 0.5 * hand, k = rounded(c), h = cell(k, i + 20 * hand, variant);
      const double reach = min(0.029 * (0.7 + 0.4 * h), 0.006 + 0.6 * (length - along) + 0.012);
      if (near < reach && abs(c - k) < 0.3 * hump(0.12 + 0.88 * near / reach, 0.7)) {
        if (!is_wood) light = 0.82 + 0.4 * h;
        is_leaf = true;
      }
    }
    if (near >= 0.04 || along <= 0.05) continue;
    // Flowers sit in rows on the older part of each twig.
    constexpr double step = 0.03;
    for (double j = floor(along / step), last = j + 1; j <= last; j++) {
      const double k = cell(j, i, 11 + variant);
      if (k > (variant % 2 ? 0.8 : 0.3)) continue;
      const double dx = across - 0.03 * (cell(j, i, 7) - 0.5), dy = along - (j + 0.4 * k) * step;
      const double a = atan2(dy, dx) + 9 * k, r = hypot(dx, dy) / 0.0148;
      if (r >= 0.66 + 0.34 * pow(abs(cos(2.5 * a)), 0.7)) continue;
      is_white = is_leaf = true;
      is_eye = r < 0.25;
      light = 1.14 - 0.2 * exp(-abs(r - 0.42) * 9);
    }
  }
  if (is_eye) return tinted(is_leaf, 0.9, {0.5, 0.14, 0.16}, light);
  if (is_white) return tinted(is_leaf, 0.97, {1, 0.99, 0.95}, light);
  return tinted(is_leaf, is_wood ? 0.8 : 0, {0.5, 0.42, 0.28}, light);
}

// A broad base that clasps the stem, then one long taper to a thread.
Marking neinei(const Spot& p) {
  const double f = p.strand.f, x = p.x, edge = 0.94 * pow(1 - f, 0.86) * (0.86 + 0.42 * f);
  return tinted(x < max(edge, 0.035) && f > 0, 0.6 * clamp((f - 0.62) * 2.2) + (p.strand.variant == 1 ? 0.24 : 0),
                {0.52, 0.2, 0.13}, 1.12 - 0.2 * abs(sin(x * 17)) * (1 - f));
}

}  // namespace

Marks readMarks(std::string_view name) {
  static constexpr Word<Marks> words[] = {
      {"horopito", Marks::horopito}, {"kawakawa", Marks::kawakawa}, {"slim", Marks::slim},
      {"rangiora", Marks::rangiora}, {"ferox", Marks::ferox},       {"akiraho", Marks::akiraho},
      {"holly", Marks::holly},       {"kaikomako", Marks::kaikomako}, {"kowhai", Marks::kowhai},
      {"kanuka", Marks::kanuka},     {"neinei", Marks::neinei},
  };
  return read(words, name, Marks::none);
}

Marking markLeaf(Marks marks, const Spot& p, double width, bool is_leaf) {
  Marking marking;
  // These two keep the outline of their form. All others draw one of their own, most of them without the stalk.
  bool keeps_outline = false, keeps_stalk = true;
  switch (marks) {
    case Marks::none: return {.is_leaf = is_leaf};
    case Marks::horopito: marking = horopito(p, width); keeps_outline = true; break;
    case Marks::kawakawa: marking = kawakawa(p); keeps_outline = true; break;
    case Marks::slim: marking = slim(p); keeps_stalk = false; break;
    case Marks::rangiora: marking = rangiora(p); break;
    case Marks::ferox: marking = ferox(p); keeps_stalk = false; break;
    case Marks::akiraho: marking = akiraho(p); break;
    case Marks::holly: marking = holly(p); break;
    case Marks::kaikomako: marking = kaikomako(p); break;
    case Marks::kowhai: marking = kowhai(p); break;
    case Marks::kanuka: marking = kanuka(p); keeps_stalk = false; break;
    case Marks::neinei: marking = neinei(p); keeps_stalk = false; break;
  }
  if (keeps_stalk && p.strand.f <= 0.01) marking.is_leaf = is_leaf;
  if (keeps_outline) marking.is_leaf = marking.is_leaf && is_leaf;
  return marking;
}

}  // namespace treegen::leaf
