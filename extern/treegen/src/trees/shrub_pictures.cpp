// The flowers and fruit of shrubs in the upper two quarters of the picture of leaves. Ported from `paintShrubBlooms`
// in plants/shrub-blooms.js.
#include <algorithm>

#include "pictures.hpp"
#include "shrub_blooms.hpp"

namespace treegen {

namespace {

using std::abs, std::cos, std::exp, std::hypot, std::max, std::min, std::pow, std::sin, std::sqrt;

const double turn = PI * (3 - sqrt(5));
constexpr double hidden = -1;  // far outside of whatever is drawn

struct Ink {
  Colour colour{0, 0, 0};
  double height = 0;
};

// Draws one card, in the proportions that it has on the plant: x spans twice its half width, and y runs from where it
// is attached at -1 to its tip at 1. All colours are sRGB.
class Card {
 public:
  Card(Canvas& canvas, int tile, double aspect, const Colour& ground)
      : aspect(aspect),
        canvas_(canvas),
        cell_(canvas.n / 2),
        first_(size_t(tile / 2 * cell_) * size_t(canvas.n) + size_t(tile % 2 * cell_)),
        scale_x_(cell_ * 0.495 / aspect),
        scale_y_(cell_ * 0.495) {
    for (int y = 0; y < cell_; y++)
      for (int x = 0; x < cell_; x++) {
        const size_t i = texel(x, y);
        for (int c = 0; c < 3; c++) canvas.albedo[4 * i + size_t(c)] = toByte(ground[c] * 255);
        canvas.albedo[4 * i + 3] = 0;
        canvas.orm[4 * i] = 235;
        canvas.orm[4 * i + 1] = 168;
        canvas.height[i] = 0;
      }
  }

  // `shape` gets a place relative to the middle, turned back by the angle. It returns how far inside that lies and
  // sets the ink.
  template <class Shape>
  void draw(double middle_x, double middle_y, double radius, double angle, double shadow, const Shape& shape) {
    const double X = cell_ / 2 + middle_x * scale_x_, Y = cell_ / 2 + middle_y * scale_y_, reach = radius + shadow;
    const int left = int(max(2.0, std::floor(X - reach * scale_x_)));
    const int right = int(min(cell_ - 3.0, std::ceil(X + reach * scale_x_)));
    const int low = int(max(2.0, std::floor(Y - reach * scale_y_)));
    const int high = int(min(cell_ - 3.0, std::ceil(Y + reach * scale_y_)));
    const double c = cos(angle), s = sin(angle), pixel = 1 / min(scale_x_, scale_y_);
    for (int y = low; y <= high; y++)
      for (int x = left; x <= right; x++) {
        const double u = (x + 0.5 - X) / scale_x_, v = (y + 0.5 - Y) / scale_y_;
        const double inside = shape(u * c + v * s, v * c - u * s, ink_), cover = clamp(inside / pixel + 0.5);
        const size_t i = texel(x, y);
        uint8_t* const at = &canvas_.albedo[4 * i];
        if (cover <= 0) {
          // A soft contact shadow separates petals of one colour that overlap.
          if (shadow && inside > -shadow && at[3]) {
            const double light = 1 - 0.34 * (1 + inside / shadow);
            for (int k = 0; k < 3; k++) at[k] = toByte(at[k] * light);
          }
          continue;
        }
        const double old = at[3] / 255.0, share = at[3] ? cover : 1;
        for (int k = 0; k < 3; k++) at[k] = toByte(at[k] + (255 * ink_.colour[k] - at[k]) * share);
        at[3] = toByte(255 * max(old, cover));
        canvas_.height[i] = float(canvas_.height[i] + (ink_.height - canvas_.height[i]) * share);
      }
  }

  const double aspect;

 private:
  size_t texel(int x, int y) const { return first_ + size_t(y) * size_t(canvas_.n) + size_t(x); }

  Canvas& canvas_;
  const int cell_;
  const size_t first_;
  const double scale_x_, scale_y_;
  Ink ink_;  // stays from one shape to the next, for the rims of tiny ones that end between two texels
};

// --- Parts of flowers ---------------------------------------------------------

struct Petal {
  double x, y, angle, length, width;
};
// From its base. The form of the tip changes only the outer edge.
void petal(Card& card, const Petal& p, const Colour& colour, const Colour& base, std::string_view tip = "",
           double shade = 1) {
  const bool is_point = tip == "point", is_strap = tip == "strap", is_crumpled = tip == "crumple",
             is_heart = tip == "heart";
  const bool is_notched = is_heart || tip == "notch";
  const double length = p.length, width = p.width, middle = length / 2;
  card.draw(p.x + cos(p.angle) * middle, p.y + sin(p.angle) * middle, hypot(middle, width), p.angle,
            0.022 + length * 0.05, [&](double u, double v, Ink& ink) {
              const double s = u / length + 0.5, q = abs(v);
              if (s < 0) return hidden;
              if (s > 1.02) return (1 - s) * length - max(0.0, q - width);
              double w = is_point   ? pow(sin(PI * pow(clamp(s), 0.72)), 0.8) * (1.06 - 0.3 * s)
                         : is_strap ? pow(sin(PI * clamp(0.08 + 0.89 * s)), 0.32)
                                    : pow(sin(PI * pow(clamp(s), 1.55) * 0.94 + 0.12), 0.55) * (0.62 + 0.42 * s);
              w *= width;
              if (is_crumpled) w *= 1 + 0.07 * sin(31 * s + 5 * p.angle);
              double inside = min(w - q, (1 - s) * length * (is_point ? 0.6 : 1.4));
              if (is_notched) {
                const double cut = (is_heart ? 0.13 : 0.075) * length;
                inside = min(inside, (1 - s) * length - cut + q * cut / (0.4 * width));
              }
              const double across = q / max(w, 1e-4), vein = 0.05 * sin(v / width * 19) * s;
              const double crease = is_crumpled ? 0.05 * sin(v / width * 11 + s * 9) + 0.04 * sin(s * 23) : 0;
              const double light =
                  shade * (0.9 + 0.12 * s - 0.1 * exp(-across * 9) - 0.07 * pow(across, 4) + vein + crease);
              ink = {base.lerp(colour, clamp(s * 1.9)) * light, 0.05 + 0.09 * (1 - across * across) + 0.1 * s};
              return inside;
            });
}

struct Disc {
  double dome = 0.45, squash = 1, shadow = 0.02, gloss = 0;
};
void disc(Card& card, double x, double y, double r, const Colour& colour, const Disc& look = {}) {
  card.draw(x, y, r, 0, look.shadow, [&](double u, double v, Ink& ink) {
    const double d = hypot(u, v / look.squash) / r, bulge = sqrt(max(0.0, 1 - d * d));
    const double spot =
        look.gloss ? look.gloss * exp(-(square(u / r + 0.3) + square(v / r / look.squash - 0.36)) * 16) : 0;
    const double light = 1 - look.dome + look.dome * bulge;
    ink = {{colour.r * light + spot, colour.g * light + spot, colour.b * light + spot}, 0.1 + 0.25 * bulge};
    return (1 - d) * r;
  });
}

struct Line {
  double x, y, to_x, to_y, radius;
};
void line(Card& card, const Line& l, const Colour& colour, const Colour& end, double taper = 0.6, double shadow = 0) {
  const double dx = l.to_x - l.x, dy = l.to_y - l.y, length = hypot(dx, dy);
  if (!length) return;
  card.draw((l.x + l.to_x) / 2, (l.y + l.to_y) / 2, length / 2 + l.radius, std::atan2(dy, dx), shadow,
            [&](double a, double b, Ink& ink) {
              const double s = clamp(a / length + 0.5), w = l.radius * (1 + (taper - 1) * s);
              const double round = 1 - 0.35 * square(b / w);
              ink = {colour.lerp(end, s) * round, 0.14 * round};
              return w - hypot(max(0.0, abs(a) - length / 2), b);
            });
}
void line(Card& card, const Line& l, const Colour& colour, double taper = 0.6) { line(card, l, colour, colour, taper); }

// An urn, bell or tube seen from the side. It opens along the angle.
void bell(Card& card, const Petal& p, const Colour& colour, const Colour& mouth, bool is_urn, double shade) {
  const double length = p.length, width = p.width;
  card.draw(p.x + cos(p.angle) * length / 2, p.y + sin(p.angle) * length / 2, hypot(length, width * 2) / 1.7, p.angle,
            0.03, [&](double u, double v, Ink& ink) {
              const double s = u / length + 0.5, q = v / width;
              if (s < 0) return min(s * length, (0.3 - abs(q)) * width);
              if (s > 1.25) return -length;
              const double w = is_urn ? pow(sin(PI * min(0.9, 0.07 + s * 0.88)), 0.55) * (1.02 - 0.16 * s) +
                                            0.32 * exp(-square(s - 1) * 90)
                                      : 0.42 + 0.2 * s + 0.6 * pow(s, 5);
              const double edge = 1 - 0.1 * (0.5 - 0.5 * cos(q * PI * 5)), across = abs(q) / w;
              const double light = shade * (1.04 - 0.36 * across * across) * (0.93 + 0.05 * cos(q * 13));
              ink = {colour.lerp(mouth, clamp((s - (is_urn ? 0.86 : 0.66)) * 6)) * light,
                     0.1 + 0.24 * (1 - across * across)};
              return min((w - abs(q)) * width, (edge - s) * length);
            });
}

// --- One picture --------------------------------------------------------------

class BloomPainter {
 public:
  BloomPainter(Canvas& canvas, int tile, const Row& style, const Colour& ground, const Colour& colour,
               const Colour& green, double seed)
      : card_(canvas, tile, 2 * bloomCardWidth(style), ground),
        s_(style),
        colour_(colour),
        green_(green),
        random_(seed + 811 + tile) {
    stem_ = read("stem", green);
  }

  void paint() {
    const std::string_view form = s_.text("form");
    if (form == "face")
      face();
    else if (form == "patch")
      patch();
    else if (form == "puff")
      puff();
    else if (form == "brush")
      brush();
    else if (form == "panicle")
      panicle();
    else if (form == "bead")
      disc(card_, 0, 0, 0.97, colour_, {s_.number("dome", 0.4), 1, 0, s_.number("gloss", 0.4)});
    else if (form == "spike")
      spike();
    else if (form == "bracts")
      bracts();
    else if (form == "tube")
      tube();
    else if (form == "berry")
      berry();
    else if (form == "silk")
      silk();
    else if (form == "capsule")
      capsule();
  }

 private:
  Colour read(std::string_view name, const Colour& otherwise) const {
    const std::string_view hex = s_.text(name);
    return hex.empty() ? otherwise : Colour(hex).toSrgb();
  }

  void corolla(double x, double y, double r, double spin, const Colour& colour, double shade = 1, double squash = 1);
  void centre(double x, double y, double r, double spin);

  void face();
  void patch();
  void puff();
  void brush();
  void panicle();
  void spike();
  void bracts();
  void tube();
  void berry();
  void silk();
  void capsule();

  // One flower of a spike.
  struct Floret {
    double t, x, z, k;  // place along the axis, sideways and towards the viewer, and a number at random
  };
  double outline(double t) const;
  void style(const Floret& f, double y, double wide, const Colour& tint, double tone);
  void floret(const Floret& f, double y, double size, double edge, const Colour& tint, double tone);

  Card card_;
  const Row& s_;
  const Colour colour_, green_;
  Colour stem_;
  Random random_;
};

// Seen from above, or foreshortened on the flank of a flower head.
void BloomPainter::corolla(double x, double y, double r, double spin, const Colour& colour, double shade,
                           double squash) {
  const int petals = int(s_.number("petals", 5)), layers = int(s_.number("layers", 1));
  const double pale = s_.number("pale"), width = s_.number("width", 0.46);
  const Colour base = read("throat", pale ? colour.lerp({1, 1, 1}, pale) : colour * 0.9), blotch = read("blotch", {});
  const bool has_blotch = s_.has("blotch");
  const std::string_view tip = s_.text("tip");
  for (int l = 0; l < layers; l++) {
    const double reach = r * (1 - 0.24 * l);
    const int count = l ? max(4, petals - 2 * l) : petals;
    for (int i = 0; i < count; i++) {
      const int j = i % 2 ? count - i / 2 - 1 : i / 2;
      const double a = spin + l * 0.55 + j * 2 * PI / count;
      // Squashes the turned petals in the direction in which the flower leans.
      const double c = cos(a) * squash, q = sin(a), angle = std::atan2(q, c), k = hypot(c, q);
      petal(card_, {x, y, angle, reach * k * (1 + 0.05 * sin(i * 7 + spin)), reach * width * (0.55 + 0.45 * squash)},
            colour, base, tip, shade * (1 - 0.07 * l) * (0.95 + 0.06 * sin(i * 5.3 + spin * 3)));
      if (has_blotch) petal(card_, {x, y, angle, reach * k * 0.46, reach * 0.17}, blotch, blotch, "", shade);
    }
  }
}

// Stamens and the eye of a flower.
void BloomPainter::centre(double x, double y, double r, double spin) {
  if (const int stamens = int(s_.number("stamens"))) {
    const double length = r * s_.number("stamenLength", 0.4), dot = r * s_.number("antherSize", 0.045);
    const Colour thread = read("thread", Colour("#f2efc8").toSrgb()),
                 anther = read("anther", Colour("#e8b93a").toSrgb());
    for (int i = 0; i < stamens; i++) {
      const double a = spin + i * turn,
                   reach = length * (0.45 + 0.6 * sqrt((i + 1.0) / stamens)) * (0.88 + 0.2 * random_());
      const double u = x + cos(a) * reach, v = y + sin(a) * reach;
      line(card_, {x, y, u, v, r * 0.014 + 0.003}, thread, 0.8);
      disc(card_, u, v, dot, anther, {0.35, 1, 0.01});
    }
  }
  if (!s_.has("eye")) return;
  const Colour eye = read("eye", {});
  const double size = r * s_.number("eyeSize", 0.13);
  disc(card_, x, y, size, eye, {0.42, 1, 0.03});
  if (size <= 0.05) return;
  const int florets = int(s_.number("florets", 26));
  for (int i = 0; i < florets; i++) {
    const double a = i * turn, d = size * 0.92 * sqrt(i / 26.0);
    disc(card_, x + cos(a) * d, y + sin(a) * d, size * 0.14, eye * (0.78 + 0.45 * random_()), {0.3, 1, 0});
  }
}

// An open flower.
void BloomPainter::face() {
  corolla(0, 0, 0.95, 0.3, colour_);
  centre(0, 0, 0.95, 0.3);
}

// Part of a dense head. Ragged outer florets hide the edge of the card.
void BloomPainter::patch() {
  const int count = int(s_.number("n", 14));
  const bool is_loose = s_.number("loose") != 0, is_bud = s_.number("bud") != 0;
  const double r = s_.number("floret", 1) * 0.92 / sqrt(count) * 1.15;
  const auto far = [&](int i) { return (0.98 - r) * sqrt((i + 0.3) / count); };
  if (is_loose) {
    // Loose heads show their stalks, with the plant visible between florets.
    for (int i = 0; i < count; i++)
      line(card_, {0, 0, cos(i * turn) * far(i), sin(i * turn) * far(i), 0.022}, green_, 0.8);
  } else {
    disc(card_, 0, 0, 0.6, s_.has("gap") ? read("gap", {}) * 0.8 : colour_ * 0.62, {0.1, 1, 0});
  }
  for (int i = count - 1; i >= 0; i--) {
    const double x = cos(i * turn) * far(i), y = sin(i * turn) * far(i), spin = random_() * 6,
                 tone = 0.88 + 0.17 * random_();
    if (is_bud)
      disc(card_, x, y, r * 0.8, colour_ * tone, {0.4, 1, 0.04});
    else
      corolla(x, y, r, spin, colour_, tone);
    centre(x, y, r, spin);
  }
}

// Fine stamens leave a common point on a ball.
void BloomPainter::puff() {
  const Colour inner = read("inner", colour_ * 0.82), core = read("core", inner),
               dot = read("anther", Colour("#f3d36a").toSrgb());
  const int count = int(s_.number("hairs", 90));
  const double size = s_.number("coreSize", 0.42), hair = s_.number("hair", 0.02), pin = s_.number("pin");
  const bool is_ring = s_.number("ring") != 0;  // spaces the styles as an even halo
  disc(card_, 0, 0, size, core, {0.35, 1, 0});
  if (s_.number("beaded")) {
    // Small flowers crowd the core.
    for (int i = 0; i < 60; i++) {
      const double a = i * turn, d = size * sqrt((i + 0.3) / 60);
      disc(card_, cos(a) * d, sin(a) * d, 0.055, core * (0.86 + 0.16 * random_()), {0.3, 1, 0.02});
    }
  }
  for (int i = 0; i < count; i++) {
    const double jitter = random_(), a = is_ring ? (i + 0.4 * jitter) * 2 * PI / count : i * turn + 0.1 * jitter;
    const double reach = is_ring ? 0.86 + 0.08 * random_() : 0.72 + 0.25 * random_();
    const double bend = (random_() - 0.5) * (is_ring ? 0.08 : 0.25);
    const double x = cos(a) * reach * 0.55, y = sin(a) * reach * 0.55, u = cos(a + bend) * reach,
                 v = sin(a + bend) * reach;
    if (!is_ring) line(card_, {0, 0, x, y, hair}, inner, colour_, 0.9);
    line(card_, {x, y, u, v, hair}, colour_, colour_ * 1.04, 0.75);
    if (pin) disc(card_, u, v, pin, dot, {0.3, 1, 0});
  }
}

// A shaving brush: stamens spread from one point at the foot of the card.
void BloomPainter::brush() {
  const int count = int(s_.number("hairs", 30));
  const Colour inner = read("inner", colour_ * 0.82), dot = read("anther", Colour("#f3d36a").toSrgb()),
               half = inner.lerp(colour_, 0.75);
  const double wide = card_.aspect * 0.95, hair = s_.number("hair", 0.03), fan = s_.number("fan", 1.45),
               pin = s_.number("pin");
  const double taper = s_.number("feather") ? 0.45 : 0.85;
  disc(card_, 0, -0.95, 0.17, green_, {0.4, 1, 0});
  for (int i = 0; i < count; i++) {
    // Every third stamen is short, which keeps the inside airy.
    const double a = ((i + 0.2 + 0.6 * random_()) / count * 2 - 1) * fan,
                 length = (i % 3 ? 0.86 : 0.62) + 0.14 * random_();
    const double x = sin(a) * length * wide, y = -0.95 + cos(a) * length * 1.9, bow = (random_() - 0.5) * 0.24;
    const double u = x * 0.5 + bow * cos(a), v = -0.95 + (y + 0.95) * 0.5 - bow * sin(a);
    line(card_, {0, -0.95, u, v, hair}, inner, half, 1);
    line(card_, {u, v, x, y, hair}, half, colour_, taper);
    if (pin) disc(card_, x, y, pin, dot, {0.3, 1, 0});
  }
}

// Forking stalks with a separate floret at each end and daylight between.
void BloomPainter::panicle() {
  const int count = int(s_.number("branches", 9));
  const double wide = card_.aspect * 0.95, size = s_.number("floret", 0.1), wood = s_.number("stalk", 0.02),
               foot = s_.number("foot", 0.2);
  const bool is_round = s_.is("taper", "round");
  struct Place {
    double x, y;
  };
  std::vector<Place> flowers;
  line(card_, {0, -1, 0, 0.8, wood * 1.4}, stem_);
  for (int i = 0; i < count; i++) {
    const double t = (i + 0.5) / count, y = -1 + 2 * (foot + (0.9 - foot) * t);
    const int side = i % 2 ? 1 : -1;
    const double share = is_round ? sqrt(max(0.12, 1 - square(1.9 * t - 0.85))) : 1 - 0.82 * pow(t, 0.85);
    const double reach = (wide - size) * share * (0.8 + 0.2 * random_());
    const double rise = reach * s_.number("climb", 0.55) * (0.75 + 0.5 * random_());
    const double x = side * reach, top = min(0.97 - size, y + rise);
    line(card_, {0, y, x, top, wood}, stem_, 0.7);
    flowers.push_back({x, top});
    const int forks = max(1, int(rounded(s_.number("forks", 3) * share)));
    for (int k = 0; k < forks; k++) {
      const double q = (k + 0.55) / (forks + 0.25), px = x * q, py = y + (top - y) * q,
                   d = size * (1.25 + 0.5 * random_());
      const double u = px + side * d * 0.45, v = min(0.97 - size, py + (k % 2 ? d : -d));
      line(card_, {px, py, u, v, wood * 0.8}, stem_, 0.8);
      flowers.push_back({u, v});
    }
  }
  flowers.push_back({0, 0.95 - size});
  for (const Place& at : flowers) {
    const double tone = 0.88 + 0.16 * random_(), spin = 6 * random_();
    corolla(at.x, at.y, size, spin, colour_, tone);
    centre(at.x, at.y, size, spin);
  }
}

// How far the flowers of a spike reach to its sides.
double BloomPainter::outline(double t) const {
  const std::string_view taper = s_.text("taper");
  if (taper == "cone") return 0.32 + 0.68 * sqrt(clamp((1 - t) * 1.12)) * min(1.0, 0.72 + 3 * t);
  if (taper == "blunt") return sqrt(max(0.015, 1 - square(max({0.0, (t - 0.97) / 0.05, (0.08 - t) / 0.12}))));
  if (taper == "round") return sqrt(max(0.1, 1 - square(2 * t - 1)));
  return min(1.0, (1 - t) * 3.2 + 0.32);
}

// An upright, arching or hanging axis covered in florets, those behind it first.
void BloomPainter::spike() {
  const int count = int(s_.number("n", 60));
  const double wide = card_.aspect * 0.97, foot = s_.number("foot", 0.12), r = s_.number("floret", 0.2),
               gaps = s_.number("gapEvery");
  const double young = s_.number("young", 0.45), shade = s_.number("shade", 0.78);
  const bool has_styles = s_.is("kind", "hair"), has_top = s_.has("top");
  const Colour top = read("top", colour_);
  line(card_, {0, -1, 0, 0.86, s_.number("axis", 0.022)}, stem_, 0.4);
  if (s_.is("taper", "blunt")) {
    card_.draw(0, 0, 1.1, 0, 0, [&](double u, double v, Ink& ink) {
      const double w = wide * 0.62 * outline((v + 1) / 2);
      ink = {colour_ * (0.46 - 0.08 * square(u / w)), 0.1};
      return min(w - abs(u), 0.94 - abs(v));
    });
  }
  std::vector<Floret> all;
  for (int i = 0; i < count; i++) {
    const double angle = i * turn + 0.3 * random_();
    all.push_back({(i + 0.5) / count, sin(angle), cos(angle), random_()});
  }
  std::ranges::stable_sort(all, {}, &Floret::z);
  for (const Floret& f : all) {
    if (gaps && std::fmod(f.t * gaps, 1) > 0.62) continue;
    const double y = -1 + 2 * (foot + (0.97 - foot) * f.t), size = r * (1 - young * f.t * f.t);
    const double tone = shade + 0.18 * (f.z + 1) / 2 + 0.1 * f.k;
    const Colour tint = has_top ? colour_.lerp(top, clamp((f.t - 0.55) * 3)) : colour_;
    if (has_styles)
      style(f, y, wide, tint, tone);
    else
      floret(f, y, size, max(0.0, wide * outline(f.t) - size * 0.8), tint, tone);
  }
}

// Styles stand square to the axis, with a hooked tip or one with pollen.
void BloomPainter::style(const Floret& f, double y, double wide, const Colour& tint, double tone) {
  const double length = wide * outline(f.t) * (0.8 + 0.2 * f.k), hair = s_.number("hair", 0.011),
               hook = s_.number("hook", 0.03);
  const double x = f.x * length;
  if (s_.is("taper", "blunt")) {
    // Rows of looped styles hide the axis. Only the flanks show a fringe.
    const double at = y + 0.05 * (f.k - 0.5);
    if (abs(f.x) < 0.8)
      line(card_, {x * 0.86, at - 0.012, x * 0.95, at + 0.022, hair * 2.4}, tint * (0.62 * tone), tint * (tone * 1.12),
           0.8, 0.01);
    else
      line(card_, {x * 0.5, at, x * (0.8 + 0.24 * f.k), at + hook, hair * 1.5}, tint * (0.8 * tone),
           tint * (tone * 1.08), 0.7);
    return;
  }
  if (f.z > 0.75) {
    disc(card_, x, y, hair * 1.5, tint * (tone * 1.1), {0.4, 1, 0.012});
    return;
  }
  line(card_, {f.z > 0 ? 0 : f.x * wide * 0.18, y, x, y + hook, hair}, tint * (0.72 * tone), tint * (tone * 1.08), 0.8);
  if (const double pin = s_.number("pin")) disc(card_, x, y + hook, pin, read("anther", tint * 1.1), {0.3, 1, 0});
}

void BloomPainter::floret(const Floret& f, double y, double size, double edge, const Colour& tint, double tone) {
  const std::string_view kind = s_.text("kind");
  const double x = f.x * edge;
  if (kind == "bell" || kind == "tube") {
    const double nod = s_.number("nod", 1);
    const double angle = PI / 2 * nod + (nod == 0 ? (f.x < 0 ? PI : 0) : -f.x * s_.number("splay", 0.7));
    const double foot = (s_.number("sided") ? 1.1 * abs(f.x) - 0.35 : f.x) * edge * 0.55;
    line(card_, {0, y - 0.07, foot, y, 0.011}, stem_, 0.8);
    bell(card_, {foot, y, angle, size * 1.7, size * (kind == "tube" ? 0.42 : 0.66)}, tint, read("mouth", colour_),
         kind == "bell", tone + 0.06);
  } else if (kind == "berry") {
    line(card_, {0, y - 0.05, x, y, 0.012}, stem_, 0.8);
    disc(card_, x, y, size, tint * (tone + 0.08), {0.5, 1, 0.03, s_.number("gloss", 0.35)});
  } else if (kind == "pea") {
    // Each flower stands on its own stalk: a raised standard behind a keel.
    const bool is_left = f.x < 0;
    const double foot = (is_left ? -1 : 1) * edge * 0.3;
    line(card_, {0, y - size * 0.35, foot, y, 0.016}, stem_, 0.8);
    petal(card_, {foot, y, is_left ? PI - 1.15 : 1.15, size * 1.15, size * 0.56}, tint * (tone + 0.08), tint * 0.9,
          "notch");
    petal(card_, {foot, y, is_left ? PI + 0.1 : -0.1, size * 1.25, size * 0.3}, tint * (tone * 0.9), tint * 0.8);
  } else if (kind == "bract") {
    // Overlapping scales hide the axis completely.
    petal(card_, {x * 0.7, y - size * 0.4, PI / 2 - f.x * 0.75, size * 1.5, size * 0.62}, tint * tone, tint * 0.7,
          s_.text("tip"));
  } else if (kind == "fluff") {
    disc(card_, x, y, size, tint * (tone + 0.05), {0.35, 1, 0.03});
    for (int q = 0; q < 9; q++) {
      const double a = q * turn + f.k * 6;
      line(card_, {x, y, x + cos(a) * size * 1.35, y + sin(a) * size * 1.35, 0.008}, tint * tone, tint * 1.05, 0.7);
    }
  } else {
    const double high = min(y, 0.96 - size);
    corolla(x, high, size, f.k * 6, tint, tone + 0.06, 0.5 + 0.5 * abs(f.z));
    centre(x, high, size, f.k * 6);
  }
}

// A fan of overlapping bracts or petals for goblet-shaped heads.
void BloomPainter::bracts() {
  const int count = int(s_.number("n", 5));
  const double pale = s_.number("pale"), width = s_.number("width", 0.2);
  const Colour base = pale ? colour_.lerp({1, 1, 1}, pale) : colour_ * 0.72;
  const std::string_view tip = s_.has("tip") ? s_.text("tip") : "point";
  for (int i = 0; i < count; i++) {
    const int j = i % 2 ? count - 1 - i / 2 : i / 2;
    const double x = count > 1 ? 2.0 * j / (count - 1) - 1 : 0;
    petal(card_, {x * card_.aspect * 0.42, -0.98, PI / 2 - x * 0.3, 1.94 - 0.16 * abs(x), width}, colour_, base, tip,
          0.94 + 0.08 * (i % 3) / 2);
  }
}

// One pendent or upright tubular flower with stamens that stick out.
void BloomPainter::tube() {
  const double R = card_.aspect, neck = s_.number("neck", 0.42), flare = s_.number("flare", 4),
               lobes = s_.number("lip", 0.09), band = s_.number("band", 0.74);
  const bool is_urn = s_.number("urn") != 0;
  const Colour mouth = read("mouth", colour_), thread = read("thread", Colour("#f4e6b0").toSrgb()),
               anther = read("anther", Colour("#dcae3c").toSrgb());
  line(card_, {0, -1, 0, -0.62, 0.03}, stem_, 1);
  const int stamens = int(s_.number("stamens"));
  for (int i = 0; i < stamens; i++) {
    const double x = ((i + 0.5) / stamens - 0.5) * R * 0.5;
    line(card_, {x * 0.3, 0.3, x, 0.95, 0.018}, thread, 0.8);
    disc(card_, x, 0.93, 0.035, anther, {0.3, 1.5, 0});
  }
  card_.draw(0, 0, 1.4, PI / 2, 0.035, [&](double u, double v, Ink& ink) {
    const double t = (u + 0.76) / 1.5, q = abs(v);
    if (t < 0 || t > 1.15) return -0.02;
    const double w = R * 0.94 *
                     (is_urn ? 0.62 * pow(sin(PI * min(0.93, 0.08 + 0.85 * t)), 0.5)
                             : neck * (0.6 + 0.4 * min(1.0, t * 3)) + (1 - neck) * pow(t, flare));
    const double across = q / w, lip = 1 - lobes * (0.5 - 0.5 * cos(v / (R * 0.94) * PI * 2.5));
    const double light = (1.05 - 0.34 * across * across) * (0.93 + 0.07 * cos(v * 24 / R));
    ink = {colour_.lerp(mouth, clamp((t - band) * 7)) * light, 0.1 + 0.3 * (1 - across * across)};
    return min(w - q, (lip - t) * 1.5);
  });
  if (!s_.has("calyx")) return;
  const Colour calyx = read("calyx", {});
  for (const double x : {-0.4, 0.4, 0.0})
    petal(card_, {0, -0.74, PI / 2 - x, s_.number("calyxLength", 0.5), 0.11}, calyx, calyx, "point");
}

void BloomPainter::berry() {
  const int count = int(s_.number("n", 1));
  if (count == 1) {
    line(card_, {0, -1, 0, -0.5, 0.05}, green_, 0.8);
    disc(card_, 0, 0.05, 0.78, colour_, {0.5, 1.08, 0, s_.number("gloss", 0.4)});
    if (s_.number("speckle")) {
      const Colour speck = colour_.lerp({1, 0.95, 0.8}, 0.6);
      for (int i = 0; i < 40; i++) {
        const double a = i * turn, d = 0.66 * sqrt(i / 40.0);
        disc(card_, cos(a) * d, 0.05 + sin(a) * d, 0.026, speck, {0.1, 1, 0});
      }
    }
    disc(card_, 0, 0.84, 0.1, colour_ * 0.35, {0.2, 0.5, 0});
    return;
  }
  const double r = s_.number("floret", 1) * 0.95 / sqrt(count), gloss = s_.number("gloss", 0.35);
  for (int i = count - 1; i >= 0; i--) {
    const double a = i * turn, d = (0.97 - r) * sqrt((i + 0.25) / count), x = cos(a) * d, y = sin(a) * d;
    line(card_, {0, -0.6, x, y, 0.02}, stem_, 0.8);
    disc(card_, x, y, r, colour_ * (0.9 + 0.18 * random_()), {0.5, 1, 0.04, gloss});
  }
}

// Silky styles that meet at the point of a dome.
void BloomPainter::silk() {
  const Colour base = read("base", colour_);
  for (int i = 0; i < 46; i++) {
    const double x = std::fmod(i * 0.618, 1) * 2 - 1, k = random_(), end = 0.8 + 0.16 * k - 0.35 * x * x;
    line(card_, {x * 0.92, -0.96, x * 0.16, end, 0.05}, base * (0.8 + 0.2 * k), colour_ * (0.9 + 0.12 * k), 0.55, 0.02);
  }
}

// The four lobes of a spindle capsule, parting around orange seeds.
void BloomPainter::capsule() {
  constexpr double lobes[][2] = {{-0.3, 0.02}, {0.3, 0.02}, {-0.22, 0.42}, {0.22, 0.42}},
                   seeds[][2] = {{-0.24, 0.8}, {0.22, 0.82}, {0, 0.72}};
  line(card_, {0, -1, 0, -0.4, 0.05}, green_, 0.8);
  for (const auto& [x, y] : lobes) disc(card_, x, y, 0.42, colour_, {0.45, 1, 0.05});
  for (const auto& [x, y] : seeds) disc(card_, x, y, 0.15, Colour("#ff7a12").toSrgb(), {0.4, 1, 0.03, 0.3});
}

}  // namespace

void paintShrubBlooms(Canvas& canvas, const Recipe& p) {
  const ShrubOrgans organs = shrubOrgans(p);
  if (!organs) return;
  const Colour green = Colour(p.leaf).toSrgb().lerp(Colour("#8d9a4e").toSrgb(), 0.35) * 1.05;
  const auto paint = [&](int tile, const Row& style, std::string_view hex) {
    // Cream petals look like cardboard in warm light. Those that blush keep their hue.
    Colour petal = Colour(hex).toSrgb();
    if (min({petal.r, petal.g, petal.b}) > 0.78 && petal.g >= petal.b) petal = petal.lerp({1, 1, 1}, 0.7);
    const std::string_view fresh = style.text("fresh");
    const Colour colour = fresh.empty() ? petal : petal.lerp(Colour(fresh).toSrgb(), 0.75);
    BloomPainter(canvas, tile, style, petal, colour, green, p.seed).paint();
  };
  const auto colourOf = [&](const Row& style) {
    return style.has("colour") ? style.text("colour") : std::string_view(p.tips);
  };
  const auto& [fruit, flower] = organs;
  if (fruit) paint(2, fruit, fruit.number("show") ? colourOf(fruit) : p.tips);
  if (flower) paint(organs.areBoth() ? 3 : 2, flower, organs.areBoth() ? colourOf(flower) : p.tips);
  if (organs.areBoth()) return;
  // The other quarter is free for a contrasting centre, or for stalks.
  const Row& first = fruit ? fruit : flower;
  if (const Row second = first.part("second")) {
    paint(3, second, colourOf(second));
    return;
  }
  const Colour stalk = first.has("stem") ? Colour(first.text("stem")).toSrgb() : green;
  Card card(canvas, 3, 1, stalk);
  card.draw(0, 0, 2, 0, 0, [&](double u, double v, Ink& ink) {
    ink = {stalk * (1 - 0.3 * u * u), ink.height};
    return 0.97 - max(abs(u), abs(v));
  });
}

}  // namespace treegen
