// Pictures of grasses that are made with strokes of a brush, for the twelve species that have no model of their own
// heads. Ported from `grass`, `plume` and `panicle` in plants/paint.js and from plants/spikelets.js.
#include "plants/flowers.hpp"
#include "plants/paint.hpp"
#include "table.hpp"

namespace treegen {

using std::abs, std::cos, std::pow, std::sin;

namespace {

// Colours are bytes here, see bytesOf. All places are shares of one quarter of the picture.
class GrassPainter {
 public:
  GrassPainter(Canvas& canvas, const Recipe& recipe, int quarter);
  void draw();

 private:
  bool is(std::initializer_list<std::string_view> forms) const {
    return std::ranges::find(forms, form_) != forms.end();
  }

  // Blades. `d` says how far to the left or right they lean, from -1 to 1, and `x` where they start.
  void blade();
  void narrow(double d, double x);
  void plain(double d, double x, double bend, double y);

  // Heads. They start at the end of their stem and grow towards `direction`, which is zero for upright ones.
  struct Head {
    double x, y, direction, length;
    Colour colour;
  };
  void stalk();
  void head(const Head& h);
  void fingers(const Head& h);
  void panicle(const Head& h);
  void brush(const Head& h);

  // Heads of the species for which the number and length of the spikelets is known.
  void spikelets(double x, double y, double direction, const Colour& colour);
  void burrs(const Head& h);
  void pair(const Head& h);
  void tuft(const Head& h);
  void branches(const Head& h);
  void thread(double x, double y, double u, double v, const Colour& colour) {
    draw_.stroke(x, y, u, v, 0.0017, 0.00072, colour * 0.65, colour);
  }

  const Recipe& p_;
  const Row& cover_ = tables::cover(p_.species);
  const std::string_view form_ = cover_.text("form");
  const double size_ = cover_.number("size");
  const int spikelets_ = int(cover_.number("spikelets"));
  const double length_ = cover_.number("length"), arch_ = cover_.number("arch");  // of their heads
  const bool is_seeded_ = p_.variant == "seeded", is_lush_ = p_.variant == "lush";
  const double sweep_ = p_.variant == "windswept" ? 0.2 : 0;
  Painter draw_;
  Random random_;
  Colour leaf_, tip_;
};

GrassPainter::GrassPainter(Canvas& canvas, const Recipe& recipe, int quarter)
    : p_(recipe),
      draw_(canvas, quarter, recipe.roughness),
      random_(recipe.seed + quarter * 19541) {
  const double fade = recipe.variant == "dry" ? 0.86 : 0;
  const Colour leaf = bytesOf(recipe.leaf).lerp({192, 139, 66}, fade);
  leaf_ = leaf * (1 + (random_() - 0.5) * recipe.variation * 0.42);
  tip_ = bytesOf(recipe.tips).lerp({224, 191, 136}, fade);
}

void GrassPainter::draw() {
  const int blades = int(rounded(cover_.number("count") * p_.density * (is_lush_ ? 1.4 : 1)));
  for (int i = 0; i < blades; i++) blade();
  // Some show their heads only when they are full of seeds.
  if (!is_seeded_ && is({"flameBlade", "hummock"})) return;
  const int usual = spikelets_ ? 9 : 11;
  const int stalks = int(rounded(p_.density * usual * (is_seeded_ ? 1.8 : 1) * (is_lush_ ? 0.34 : 1)));
  for (int i = 0; i < stalks; i++) stalk();
}

// --- Blades -----------------------------------------------------------------

void GrassPainter::blade() {
  const double d = random_() * 2 - 1, x = 0.5 + 0.1 * d + 0.07 * (random_() - 0.5), u = abs(d);
  if (spikelets_) return narrow(d, x);
  const double bend = d * (0.16 + 0.19 * random_()) + sweep_ * (1 - u * 0.65);
  const double y = (0.34 + 0.46 * random_()) * (1 - 0.32 * u);
  if (form_ != "hummock") return plain(d, x, bend, y);
  const double rise = 0.57 * (1 - 0.76 * u * u) * (0.68 + 0.37 * random_()), width = size_ * (0.26 + 0.38 * random_());
  draw_.blade(x, 0.01, d * 0.362 + sweep_ * 0.34, rise, 0.09 * u, width, leaf_ * (0.7 + 0.7 * random_()));
}

// The blades of species with known spikelets.
void GrassPainter::narrow(double d, double x) {
  const double run = d * (0.14 + 0.28 * arch_) + sweep_ * 0.48;
  const double rise = (0.44 + 0.34 * random_()) * (1 - 0.67 * arch_ * abs(d));
  const Colour shade = leaf_ * (0.63 + 0.73 * random_());
  const double width = size_ * (0.22 + 0.35 * random_());
  if (form_ == "flameBlade") {
    const Colour middle = shade.lerp(tip_, 0.37);
    draw_.stroke(x, 0.009, x + run * 0.53, rise * 0.53, width * 0.54, width, shade, middle);
    draw_.stroke(x + run * 0.53, rise * 0.53, x + run, rise, 0.95 * width, 0.0004, middle, tip_);
  } else draw_.blade(x, 0.008, run, rise, arch_ * (0.073 + 0.213 * abs(d)), width, shade);
}

void GrassPainter::plain(double d, double x, double bend, double y) {
  const double width = size_ * (0.55 + 0.66 * random_()) * 0.5;
  const Colour shade = leaf_ * (0.66 + random_() * 0.66), highlight = shade.lerp(tip_, random_() * 0.45);
  const double arch = 0.3 * abs(d);
  double a = x, b = 0.016, r = width * 0.76;
  for (int j = 1; j <= 10; j++) {
    const double t = j / 10.0, next = width * (1 - t * t);
    const double u = x + bend * t * (0.36 + 0.64 * t), v = 0.016 + y * t * (1 + arch * (0.72 - t));
    draw_.stroke(a, b, u, v, r, next, shade * (0.65 + 0.45 * t), shade.lerp(highlight, t));
    a = u;
    b = v;
    r = next;
  }
}

// --- Heads ------------------------------------------------------------------

void GrassPainter::stalk() {
  const double d = random_() * 2 - 1, direction = d * 0.7 + sweep_ + 0.31 * (random_() - 0.5);
  const double x = 0.5 + d * (form_ == "buffel" ? 0.31 : 0.23) + sweep_ * 0.55, any = random_();
  const double y = spikelets_ ? 0.435 + 0.259 * any - 0.066 * abs(d) : 0.39 + 0.34 * any - 0.077 * abs(d);
  const Colour colour = tip_ * (0.75 + random_() * 0.42);
  draw_.stroke(0.5 + 0.08 * d, 0.02, x, y, 0.0026, 0.0014, leaf_, colour);
  if (spikelets_) return spikelets(x, y, direction, colour);
  head({x, y, direction, 0.066 + 0.132 * random_(), colour});
}

void GrassPainter::head(const Head& h) {
  if (form_ == "paired") return fingers(h);
  if (form_ == "moor") return panicle(h);
  brush(h);
}

void GrassPainter::fingers(const Head& h) {
  for (const double sign : {-1.0, 1.0}) {
    const double dx = (h.direction + sign * 0.22) * h.length, dy = h.length * (0.83 + 0.22 * random_());
    draw_.stroke(h.x, h.y, h.x + dx, h.y + dy, 0.003, 0.001, h.colour);
    for (int k = 1; k <= 9; k++) {
      const double u = h.x + dx * k / 9, v = h.y + dy * k / 9, side = k % 2 ? 1 : -1;
      draw_.stroke(u, v, u + 0.014 * side + dx * 0.17, v + 0.029, 0.0033, 0.0007, h.colour);
      draw_.stroke(u, v, u + 0.021 * side + dx * 0.22, v + 0.068, 0.0012, 0.0002, h.colour * 1.24);
    }
  }
}

// An open panicle branches from the stem, with a row of tiny flat seeds on each branch.
void GrassPainter::panicle(const Head& h) {
  constexpr int count = 10;
  draw_.stroke(h.x, h.y, h.x + h.direction * h.length, h.y + h.length, 0.0019, 0.00045, h.colour);
  for (int k = 0; k < count; k++) {
    const double t = double(k) / count, u = h.x + t * h.direction * h.length, v = h.y + t * h.length;
    const double dx = (k % 2 ? 1 : -1) * (0.04 + 0.078 * random_()) * (1 - 0.64 * t), dy = 0.045 + 0.039 * random_();
    const Colour shade = h.colour * (0.73 + 0.37 * random_());
    draw_.stroke(u, v, u + dx, v + dy, 0.0013, 0.0005, shade);
    for (int j = 1; j <= 4; j++) {
      const double a = u + dx * j * 0.25, b = v + dy * j * 0.25;
      draw_.stroke(a, b, a + dx * 0.09, b + 0.016, 0.0024, 0.0008, shade, h.colour);
    }
  }
}

// Short strokes to both sides.
void GrassPainter::brush(const Head& h) {
  constexpr int count = 14;
  const double width = form_ == "fine" ? 0.33 : 1;
  for (int k = 0; k < count; k++) {
    const double t = double(k) / count, u = h.x + h.direction * h.length * t, v = h.y + h.length * t;
    const double spread = (k % 2 ? 0.055 : -0.055) * (0.35 + random_() * 0.65) * sin(PI * (0.06 + 0.88 * t));
    draw_.stroke(u, v, u + spread * width, v + 0.03, 0.003, 0.0006, h.colour * (0.8 + random_() * 0.38));
  }
}

// --- Spikelets --------------------------------------------------------------

void GrassPainter::spikelets(double x, double y, double direction, const Colour& colour) {
  const Head h{x, y, direction, length_, colour};
  if (is({"buffel", "sevan"})) return burrs(h);
  if (form_ == "twin") return pair(h);
  if (is({"bunny", "flameBlade"})) return tuft(h);
  branches(h);
}

// Dhaman Grass has a brush of bristly burrs. The raceme of Sevan is slender and jointed, with its spikelets pressed
// against it.
void GrassPainter::burrs(const Head& h) {
  const bool is_bristly = form_ == "buffel";
  const Colour pale = h.colour * 1.23;
  const double step = h.length / spikelets_, height = is_bristly ? 0.013 : 0.019;
  double u = h.x, v = h.y;
  for (int i = 0; i < spikelets_; i++) {
    const double a = h.direction * 0.36 + (h.direction > 0 ? 1 : -1) * arch_ * (i + 1) / spikelets_;
    const double dx = sin(a), dy = cos(a), side = i % 2 ? -1 : 1;
    thread(u, v, u + dx * step, v + dy * step, h.colour);
    u += dx * step;
    v += dy * step;
    const double width = (is_bristly ? 0.017 : 0.005) * (0.64 + 0.5 * random_()) * side;
    draw_.stroke(u, v, u + dx * height + dy * width, v + dy * height - dx * width, 0.004, 0.0013, h.colour, pale);
    for (int j = 0; is_bristly && j < 3; j++) {
      const double angle = a + side * (0.38 + random_());
      draw_.stroke(u, v, u + sin(angle) * 0.025, v + cos(angle) * 0.025, 0.0014, 0.0003, h.colour, pale);
    }
  }
}

// Two arms with spikelets along them.
void GrassPainter::pair(const Head& h) {
  const double sign = h.direction > 0 ? 1 : -1;
  for (const double arm : {-0.31, 0.31}) {
    const double a = arm + h.direction * 0.39;
    double u = h.x, v = h.y;
    for (int i = 0; i < 14; i++) {
      const double b = a + sign * 0.3 * i / 14;
      const double dx = sin(b) * h.length / 14, dy = cos(b) * h.length / 14;
      thread(u, v, u + dx, v + dy, h.colour);
      u += dx;
      v += dy;
      const double reach = (i % 2 ? 1 : -1) * 0.033 * (0.63 + 0.42 * random_());
      draw_.stroke(u, v, u + cos(b) * reach + dx, v - sin(b) * reach + dy, 0.0036, 0.0005, h.colour, h.colour * 1.23);
    }
  }
}

// The soft egg of Hare's-tail Grass, and the flame of Japanese Blood Grass.
void GrassPainter::tuft(const Head& h) {
  const double r = form_ == "bunny" ? h.length : h.length * 0.65;
  for (int i = 0; i < spikelets_; i++) {
    const double t = double(i) / spikelets_, y = h.y + t * 0.138, x = h.x + t * 0.138 * h.direction * 0.37;
    draw_.stroke(x, y, x + cos(i * 2.4) * r * pow(sin(PI * i / spikelets_), 0.62), y + r, 0.005, 0.001, h.colour,
                 h.colour * 1.23);
  }
}

// Branches along a stem that leans over, each with a few grains at its end. Those of a crest all point to one side.
void GrassPainter::branches(const Head& h) {
  const double sign = h.direction > 0 ? 1 : -1;
  const bool is_crest = form_ == "crest";
  double x = h.x, y = h.y;
  for (int i = 0; i < spikelets_; i++) {
    const double t = double(i + 1) / spikelets_;
    const double u = h.x + 0.165 * (h.direction * 0.38 * t + sign * arch_ * t * t);
    const double v = h.y + 0.19 * t * (1 - arch_ * t * 0.91);
    thread(x, y, u, v, h.colour);
    x = u;
    y = v;
    const Colour tone = h.colour * (0.76 + 0.41 * random_() + 0.12 * t);
    const double reach = h.length * (1 - 0.49 * t) * (0.56 + 0.53 * random_());
    const double a = u + (is_crest ? sign : i % 2 ? 1 : -1) * reach, b = v + reach * 0.62;
    thread(u, v, a, b, h.colour);
    for (int k = 0; k < 4; k++) {
      const double dx = (random_() - 0.5) * 0.012, dy = (is_crest ? 0.019 : 0.045) * random_();
      draw_.stroke(a, b, a + dx, b + dy, 0.0037, 0.0006, tone, h.colour * 1.23);
    }
  }
}

}  // namespace

void strokeGrass(const Recipe& recipe, Canvas& canvas) {
  for (int quarter = 0; quarter < 4; quarter++) GrassPainter(canvas, recipe, quarter).draw();
}

}  // namespace treegen
