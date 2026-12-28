// Plants of Brazil: gingers, bromeliads, pickerelweed, sedges and those of the savanna. Ported from nature/brazil.js.
// Its other forms are in jungle.cpp, bower.cpp and epiphytes.cpp.
#include "nature/forms.hpp"

namespace treegen {

using std::cos, std::pow, std::sin, std::sqrt;

namespace {

void spiralGinger(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double a = b.phase + golden * i, l = 0.61 + 0.32 * b.rng();
    const V3 foot = polar(a, 0.211 * sqrt(double(i) / b.count));
    const auto node = [&](double t) { return foot + polar(a, 0.19 * t, l * t) + polar(a + 7 * t, 0.033); };
    for (int j = 0; j < 14; j++) {
      const V3 at = node(j / 14.0);
      b.stem(at, node((j + 1) / 14.0), 0.011, 0.011, b.base);
      if (j > 2)
        b.blade(at, a + j * 0.99, 0.245, 0.072 - j * 0.009, b.width, b.base,
                {.arch = 0.054, .twist = 0.26 * b.random(), .power = 0.67});
    }
    if (i % 3 == 2) continue;
    for (int j = 0; j < 20; j++) {
      const double r = 0.029 - 0.018 * pow(j / 20.0, 3);
      b.blade(node(1) + upward * (0.005 * j), a + j * golden, r, 0.038, 0.78 * r, b.accent,
              {.arch = 0, .fold = 0.52, .curve = 0.005});
    }
  }
}

// A rosette that blushes in the centre, or bears a flat spike of bracts.
void bromeliad(Brush& b) {
  const bool is_blushing = b.form == "carolinae";
  const double scale = is_blushing ? 1.5 : 1;
  for (int i = 0; i < b.count; i++) {
    const double t = double(i) / b.count, a = i * golden + b.phase;
    const double rise = scale * (0.05 + 0.41 * t + 0.051 * b.random());
    const double length = scale * (0.642 - 0.528 * t + 0.043 * b.random());
    b.blade(polar(a, 0.056 * (1 - t), 0.102 * t), a, length, rise, b.width,
            b.base.lerp(b.accent, is_blushing ? clamp(4.6 * (t - 0.56)) : 0.117 * t),
            {.rows = 24, .cols = 10, .arch = 0.32 * length, .fold = 0.391, .twist = 0.273 * b.random(), .power = 0.39,
             .flare = -0.25, .ripple = 0.034, .paint = [](double s, double x, const Colour& c) {
               return c * (0.97 + 0.062 * cos(13 * x) + 0.17 * (1 - s));
             }});
  }
  if (is_blushing) return;
  const Colour gold("#f9c642");
  const V3 end = upward * 0.76;
  b.stem({}, end, 0.014, 0.006, b.accent);
  for (int i = 0; i < 11; i++)
    b.blade(end + upward * (-0.036 * i), b.phase + i * PI, 0.047 + 0.009 * i, 0.132 - 0.004 * i, 0.051, b.accent,
            {.rows = 14, .cols = 8, .arch = -0.028, .fold = 0.652, .power = 0.68,
             .paint = [&](double t, double, const Colour& c) { return c.lerp(gold, clamp(2.4 * t - 1.54)); }});
}

// Plants of the savanna: a ball of scapes on a stalk, or a basal tuft of golden ones.
void campo(Brush& b) {
  const bool is_golden = b.form == "syngonanthus";
  const double l = is_golden ? 0.246 : 0.337;
  for (int j = 0; j < 35; j++) {
    const double t = b.rng();
    b.blade({}, b.phase + j * golden, l * (1 - t * 0.67), l * (t + 0.12), b.width, b.base,
            {.arch = l * 0.19, .fold = 0.43, .power = 0.53});
  }
  const Colour straw(is_golden ? "#d39b3e" : "#b6a462");
  const V3 from = upward * (is_golden ? 0 : 0.524);
  if (!is_golden) b.stem({}, from, 0.019, 0.014, b.base);
  for (int i = 0; i < b.count; i++) {
    const double y = 1 - (is_golden ? 0.169 : 1.47) * (i + 0.23) / b.count;
    const V3 dir = polar(b.phase + i * golden, sqrt(1 - y * y), y);
    const V3 tip = from + dir * (is_golden ? 0.839 + 0.148 * b.random() : 0.472 + 0.039 * b.random());
    b.stem(from, tip, is_golden ? 0.0041 : 0.0028, 0.002, straw, {.cols = 4});
    b.bead(tip, 0.016, is_golden ? 0.021 : 0.014, b.accent, {.axis = dir, .rows = 5, .cols = 7});
  }
}

// Pickerelweed. Leaves with two basal lobes, and a dense blue spike above every fourth.
void pickerelweed(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double d = b.phase + i * golden, reach = 0.196 * b.rng();
    const V3 start = polar(d, 0.107 * sqrt(double(i) / b.count)),
             node = start + polar(d, reach, 0.247 + 0.251 * b.rng());
    b.stem(start, node, 0.011, 0.005, b.base);
    const double lift = 0.149 + 0.135 * b.random();
    b.blade(node, d, 0.291, lift, b.width, b.base,
            {.arch = 0.066, .twist = 0.29 * b.random(), .power = 0.78, .flare = -0.56});
    for (const int side : {-1, 1})
      b.blade(node, d + side * 2.03, 0.069, -0.011, b.width * 0.56, b.base, {.power = 0.52});
    if (i % 4) continue;
    const V3 tip{node.x, 0.924 + 0.156 * b.random(), node.z};
    b.stem(node, tip, 0.006, 0.004, b.base);
    for (int j = 0; j < 49; j++) {
      const double a = d + j * golden, taper = 0.51 + 0.489 * sin(PI * (j + 0.19) / 54);
      const V3 at = tip + upward * (-0.0049 * j), end = at + polar(a, 0.023 * taper, 0.014);
      b.stem(at, end, 0.006, 0.004, b.accent, {.cols = 4});
      b.bloom(end, 0.019 * taper, b.accent, 5, 1, 0.32, {.axis = polar(a, 0.8, 0.6), .is_small = true});
    }
  }
}

// Stalks with a ruff of leaves and a mop of thin ones.
void giantSedge(Brush& b) {
  for (int i = 0; i < b.count; i++) {
    const double d = b.phase + i * golden;
    const V3 foot = polar(d, 0.168 * sqrt(double(i) / b.count)), top = polar(d, 0.319, 0.88 + 0.19 * b.random());
    b.stem(foot, top, 0.009, 0.006, b.base);
    for (int j = 0; j < 28; j++) {
      const bool is_broad = j < 9;
      const double length = b.width * (0.587 + 0.468 * b.rng());
      const double rise = length * (is_broad ? -0.572 : 0.372) + 0.124 * b.random();
      b.blade(top, d + j * golden, length, rise, is_broad ? 0.013 : 0.003, is_broad ? b.base : b.accent,
              {.arch = 0.121, .fold = 0.43, .curve = 0.068 * b.random()});
    }
  }
}

}  // namespace

Form brazilForm(const Row& nature) {
  const std::string_view f = nature.text("form");
  if (f == "pontederia") return pickerelweed;
  if (f == "giganteus") return giantSedge;
  if (f == "paepalanthus" || f == "syngonanthus") return campo;
  if (f == "carolinae" || f == "carinata") return bromeliad;
  return f == "costus" ? spiralGinger : nullptr;
}

}  // namespace treegen
