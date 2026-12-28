#include "nature/orchid.hpp"

#include "nature/organs.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

struct FanLip {
  double length, angle, cleft = 0, wave = 0, out = 0.25, bend = 0.3, claw = 0.3;
  int rows = 8, cols = 10;
  std::function<Colour(const Colour&, double, double)> paint{};
};

// Every flower has a frame that faces out of its spray: three sepals, two petals, a lip at the bottom and a small
// smooth column in the centre.
class Orchid {
 public:
  Orchid(Brush& b, const V3& at, const V3& axis, double r, const OrchidStyle& style)
      : b_(b), style_(style), at_(at), axis_(axis), r_(r), lip_tint_(style.lip_tint.value_or(style.tint)) {
    right_ = -axis.cross(upward).normalized();
    top_ = right_.cross(axis).normalized();
    if (top_.y < 0) top_ = -top_;
    top_ *= style.flip;
  }

  void draw() {
    const Tepal &sepal = style_.sepal, &petal = style_.petal;
    const Colour petal_tint = style_.petal_tint.value_or(style_.tint);
    const double low = sepal.angle.value_or(2.25), wide = petal.angle.value_or(1.35);
    addTepal(0, sepal, style_.tint, 0, 0);
    addTepal(low, sepal, style_.tint, 0, 0);
    addTepal(-low, sepal, style_.tint, 0, 0);
    addTepal(wide, petal, petal_tint, 0.045, style_.ruffle);
    addTepal(-wide, petal, petal_tint, 0.045, style_.ruffle);
    addLip();
    const V3 start = place(0, 0.02, 0), nose = place(0, -0.02, 0.17);
    b_.sweep([&](double t) { return start.lerp(nose, t); },
             [&](double t) { return r_ * (0.05 + 0.028 * sin(PI * t)) * sqrt(max(0.05, 1 - pow(t, 8))); },
             style_.column, {.rows = 4, .cols = 6, .tile = 3});
  }

 private:
  V3 ray(double a) const { return top_ * cos(a) + right_ * sin(a); }
  V3 place(double x, double y, double z) const { return at_ + right_ * (x * r_) + top_ * (y * r_) + axis_ * (z * r_); }

  void addTepal(double angle, const Tepal& shape, const Colour& colour, double z, double ruffle) {
    const V3 d = ray(angle), side = ray(angle + PI / 2);
    const Colour tone = b_.varied(colour, 0.1);
    const double spin = b_.rng() * tau, full = shape.fullness;
    const bool is_full = full > 0.5, is_small = style_.is_small;
    b_.patch(is_small ? 6 : b_.close ? 10 : 7, is_small ? 2 : b_.close ? 8 : 4, 2,
             [&](double u, double t) -> Brush::Dot {
      const double x = 2 * u - 1;
      const double w = shape.width * (0.1 * (1 - t) +
                                      (is_full ? pow(sin(PI * pow(min(1.0, 0.03 + t * 0.97), 0.82)), 0.55)
                                               : pow(sin(PI * pow(t, 0.62)), 0.8) * (1 - 0.25 * t)));
      const double out = shape.length * t * (1 - 0.06 * x * x * full);
      const double lift = z + style_.curl * (sin(PI * t * 0.9) - 1.3 * t * t) +
                          0.35 * w * x * x * (is_full ? 0.35 : 0.7) + ruffle * t * x * x * sin(13 * t + 5 * x + spin);
      const Colour shade = tone * (1.03 + 0.09 * t - 0.04 * abs(x));
      return {at_ + d * (r_ * out) + side * (r_ * x * w) + axis_ * (r_ * lift),
              style_.blotch ? style_.blotch(shade, t, x) : shade.lerp(tone * 0.86, abs(x) < 0.04 ? 0.35 * (1 - t) : 0)};
    });
  }

  // A lip that narrows to a claw and may be cleft at its tip.
  void addFan(const FanLip& lip) {
    const int more = b_.close && !style_.is_small;
    b_.patch(lip.rows + more * 4, lip.cols + more * 6, 2, [&](double u, double t) -> Brush::Dot {
      const double x = 2 * u - 1, a = x * lip.angle * min(1.0, lip.claw + 1.4 * t);
      const double reach =
          lip.length * t * (1 - lip.cleft * std::exp(-square(x / 0.2)) * t * t) * (1 - 0.12 * pow(x, 4));
      const double ruff = lip.wave * t * t * sin(16 * x) * (0.3 + 0.7 * abs(x));
      const double z = 0.08 + lip.out * sin(PI * min(1.0, t * 0.8)) - lip.bend * t * t + ruff + 0.12 * x * x * t;
      const Colour shade = lip_tint_ * (1 + 0.08 * t);
      return {place(sin(a) * reach, -cos(a) * reach, z),
              lip.paint ? lip.paint(shade, t, x) : style_.throat.lerp(shade, clamp(t * 3.4 - 0.5))};
    });
  }

  void addLip() {
    const std::string_view lip = style_.lip;
    const bool is_small = style_.is_small;
    if (lip == "trumpet") addTrumpetLip();
    else if (lip == "moth") addMothLip();
    else if (lip == "skirt")
      addFan({.length = style_.lip_length.value_or(1), .angle = style_.lip_spread.value_or(1.25), .cleft = 0.3,
              .wave = 0.05, .out = 0.12, .bend = 0.1, .claw = 0.25, .rows = is_small ? 6 : 8,
              .cols = is_small ? 8 : 12, .paint = style_.lip_paint});
    else if (lip == "tongue")
      addFan({.length = style_.lip_length.value_or(0.55), .angle = style_.lip_spread.value_or(0.5),
              .wave = style_.lip_wave, .out = 0.3, .bend = 0.35, .claw = 0.75, .rows = 6, .cols = 6,
              .paint = style_.lip_paint});
    else if (lip == "beak") addBeakLip();
    else if (lip == "fringe") addFringeLip();
    else if (lip == "shell") addShellLip();
  }

  // Cattleya: the sides roll around the column, then open into a frilled lobe. Dark veins may run to the frill.
  void addTrumpetLip() {
    const double length = style_.lip_length.value_or(0.95), size = style_.lip_size;
    const Colour& throat = style_.throat;
    const Colour tube = style_.tube.value_or(style_.tint);
    b_.patch(b_.close ? 16 : 11, b_.close ? 28 : 14, 2, [&](double u, double t) -> Brush::Dot {
      const double x = 2 * u - 1, open = clamp((t - 0.42) / 0.58), a = x * (PI * 0.96 - PI * 0.42 * pow(open, 0.7));
      const double r = 0.13 + 0.07 * t + 0.34 * pow(open, 1.25) * (1 - 0.18 * x * x);
      const double frill = 0.075 * pow(open, 1.4) * sin(21 * x + 1) * (0.5 + abs(x) * 0.6);
      const double forward = 0.1 + 0.62 * sin(min(1.0, t * 1.15) * PI * 0.5) -
                             0.3 * open * open * (0.4 + 0.6 * cos(a)) + frill;
      const double y = -0.02 - length * 0.55 * t * (0.45 + 0.55 * t) - cos(a) * r * (1 + 0.35 * open) + 0.13;
      const Colour shade = lip_tint_ * (0.96 + 0.12 * t);
      const Colour edge = style_.edge ? shade.lerp(*style_.edge, clamp((t - 0.86) * 9) * 0.8) : shade;
      Colour inner = edge.lerp(throat, clamp(1.25 - abs(t - 0.45) * 5) * clamp(1.4 - 2.6 * abs(x)));
      if (style_.lip_vein) {
        const double line = 0.5 + 0.5 * cos((b_.close ? 14 : 7) * PI * x);
        inner = abs(x) < 0.09 ? shade.lerp(throat, 0.95)
                              : edge.lerp(*style_.lip_vein, (0.45 + 0.55 * line) * clamp((0.9 + 0.08 * line - t) * 9));
      }
      return {place(sin(a) * r * (1 + 0.3 * open) * size, y * size, forward * size),
              t < 0.35 ? inner.lerp(tube, 0.75) : inner};
    });
  }

  // Two raised side lobes, a narrow middle lobe and a pair of fine tendrils.
  void addMothLip() {
    const Colour red("#b8324a"), gold("#f4b81f");
    for (const int s : {-1, 1})
      b_.patch(5, 4, 2, [&](double u, double t) -> Brush::Dot {
        const double x = 2 * u - 1, w = 0.13 * pow(sin(PI * (0.12 + 0.84 * t)), 0.7);
        return {place(s * (0.05 + 0.23 * t + 0.03 * x), -0.12 - 0.02 * t + x * w + 0.12 * t * t,
                      0.1 + 0.27 * t - 0.1 * t * t * x),
                gold.lerp(lip_tint_, clamp(t * 1.9 - 0.3)).lerp(red, (1 - t) * 0.5 * (abs(x) > 0.4 ? 1 : 0.2))};
      });
    b_.patch(7, 6, 2, [&](double u, double t) -> Brush::Dot {
      const double x = 2 * u - 1, w = 0.055 + 0.17 * pow(sin(PI * clamp((t - 0.12) / 0.8)), 1.1) * (1 - 0.35 * t);
      return {place(x * w * (t > 0.96 ? 0.5 : 1), -0.13 - 0.43 * t, 0.13 + 0.2 * sin(PI * t * 0.8) + 0.05 * x * x),
              gold.lerp(lip_tint_, clamp(t * 2.2 - 0.6 + 0.4 * abs(x)))};
    });
    for (const int s : {-1, 1})
      addStrand(b_, [&](double t) {
        return place(s * (0.03 + 0.12 * sin(t * 3.6)), -0.55 - 0.13 * sin(t * 2.6), 0.24 + 0.2 * t);
      }, 0.03 * r_, lip_tint_, {.rows = 5, .side = axis_});
  }

  // Dendrobium: raised sides cup the column, then the lip juts out to a point.
  void addBeakLip() {
    b_.patch(b_.close ? 12 : 8, b_.close ? 10 : 6, 2, [&](double u, double t) -> Brush::Dot {
      const double x = 2 * u - 1, cup = clamp(1.25 - 1.9 * t);
      const double w = 0.25 * pow(sin(PI * pow(min(1.0, 0.22 + 0.78 * t), 0.9)), 0.7) * (1 - 0.25 * t) + 0.004;
      const double stripe = clamp(cos(9 * x) * 1.4) * clamp(1.5 - 1.9 * t);
      return {place(x * w * (1 - 0.25 * cup * x * x), -0.03 - 0.66 * pow(t, 1.15),
                    0.06 + 0.42 * sin(PI * min(1.0, 0.85 * t)) - 0.02 * t + (0.34 * cup + 0.05) * x * x),
              style_.throat.lerp(lip_tint_, clamp(t * 2.6 - 0.25)).lerp(style_.throat, 0.6 * stripe)};
    });
  }

  void addFringeLip() {
    addFan({.length = 0.62, .angle = 1.75, .out = 0.12, .bend = 0.12, .claw = 1, .rows = 5, .cols = 14,
            .paint = [](const Colour& c, double t, double) { return c * (0.8 + 0.35 * t); }});
    for (int i = 0; i < 46; i++) {
      const double a = (i / 45.0 * 2 - 1) * 1.8 + 0.05 * b_.random(), length = 0.34 + 0.2 * b_.rng(),
                   wave = b_.random();
      addStrand(b_, [&](double t) {
        return place(sin(a) * (0.58 + length * t) + 0.05 * wave * sin(4 * t),
                     -cos(a) * (0.58 + length * t) - 0.1 * t * t, 0.1 + 0.05 * t * wave);
      }, 0.05 * r_, lip_tint_ * 0.9, {.rows = 2, .side = ray(a + PI / 2)});
    }
  }

  // Angraecum: one broad, waxy, boat-shaped lip that ends in a short point.
  void addShellLip() {
    const double length = style_.lip_length.value_or(0.85), wide = style_.lip_width.value_or(0.42);
    const Colour green("#dfeab0"), white;
    b_.patch(8, 8, 2, [&](double u, double t) -> Brush::Dot {
      const double x = 2 * u - 1, w = wide * pow(sin(PI * pow(min(1.0, 0.1 + 0.9 * t), 0.72)), 0.75) * (1 - 0.15 * t);
      return {place(x * w * (1 - 0.1 * x * x), -length * t,
                    0.07 + 0.16 * sin(PI * t) + 0.42 * w * x * x - 0.12 * t * t),
              lip_tint_.lerp(green, 0.6 * pow(1 - t, 3)).lerp(white, 0.2)};
    });
  }

  Brush& b_;
  const OrchidStyle& style_;
  V3 at_, axis_;
  double r_;
  Colour lip_tint_;
  V3 right_, top_;
};

}  // namespace

void addOrchidFlower(Brush& b, const V3& at, const V3& axis, double radius, const OrchidStyle& style) {
  Orchid(b, at, axis, radius, style).draw();
}

}  // namespace treegen
