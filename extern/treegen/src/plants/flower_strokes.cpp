// Pictures of flowers that are made with strokes of a brush, for species whose model is not drawn into them. Ported
// from `flowers` and `flowerHead` in plants/paint.js.
#include "plants/flower_parts.hpp"
#include "plants/flowers.hpp"
#include "plants/kinds.hpp"
#include "plants/paint.hpp"

namespace treegen {

using std::abs, std::cos, std::max, std::pow, std::sin, std::sqrt;

namespace {

// Colours are bytes here, see bytesOf.
class FlowerPainter {
 public:
  FlowerPainter(Canvas& canvas, const Recipe& recipe, int quarter)
      : p_(recipe),
        draw_(canvas, quarter, recipe.roughness),
        random_(recipe.seed + quarter * 19541) {
    const double fade = recipe.variant == "faded" ? 0.46 : 0;
    const Colour leaf = bytesOf(recipe.leaf).lerp({192, 139, 66}, fade);
    leaf_ = leaf * (1 + (random_() - 0.5) * recipe.variation * 0.42);
    tip_ = bytesOf(recipe.tips).lerp({224, 191, 136}, fade);
  }
  void draw();

 private:
  // Where a flower sits, and how it looks.
  struct Bloom {
    double x, y, size, angle;
    Colour stem, petals;
  };
  void rosette(double root, const Colour& stem);
  void sideLeaves(double u, double v, double t, int k, const Colour& stem);
  void head(const Bloom& b);
  void spike(const Bloom& b);
  void ball(const Bloom& b);
  void hanging(const Bloom& b);
  void torch(const Bloom& b);
  void bells(const Bloom& b);
  void trout(const Bloom& b);
  void bracts(const Bloom& b);
  void iris(const Bloom& b);
  void open(const Bloom& b);

  const Recipe& p_;
  const Row& cover_ = tables::cover(p_.species);
  const FlowerRow s_{cover_};
  const std::string_view form_ = s_.form;
  const bool is_torch_ = form_ == "torch", is_bells_ = form_ == "bells", is_trout_ = form_ == "trout";
  const bool is_bract_ = form_ == "bract";
  const bool is_iris_ = form_ == "iris" || is_bells_ || is_torch_;
  const bool has_rosette_ = is_trout_ || form_ == "eye";
  const Colour core_ = bytesOf(cover_.text("core"));
  Painter draw_;
  Random random_;
  Colour leaf_, tip_;
};

void FlowerPainter::draw() {
  const double usual = is_iris_ || is_bract_ || is_trout_ ? 4 : 7;
  const double share = p_.variant == "peak" ? 1.66 : p_.variant == "sparse" ? 0.5 : 1;
  const int count = int(max(1.0, rounded(p_.density * s_.stems.value_or(usual) * share)));
  const double lean = p_.variant == "windswept" ? 0.19 : 0;
  const bool is_low = is_bract_ || is_torch_ || is_bells_;
  for (int i = 0; i < count; i++) {
    const double d = (i + 0.18 + 0.64 * random_()) / count * 2 - 1;
    const double x = 0.5 + d * 0.35 + lean * (1 - 0.78 * abs(d));
    const double y = s_.stature
                         ? *s_.stature * (0.77 + 0.25 * random_()) - 0.05 * abs(d)
                         : (is_low ? 0.39 : 0.51) + (is_low || is_trout_ ? 0.23 : 0.34) * random_() - 0.12 * abs(d);
    const double root = 0.5 + 0.16 * d;
    const Colour stem = leaf_ * (0.8 + 0.45 * random_());
    const Colour petals = tip_ * (1 + (random_() - 0.5) * 0.4 * p_.variation);
    const double size = s_.size * (0.75 + 0.45 * random_()), angle = random_() * PI;
    rosette(root, stem);
    double a = root, b = 0.012;
    for (int k = 1; k <= 15; k++) {
      const double t = k / 15.0;
      const double u = root + (x - root) * t + 0.022 * sin(PI * t * 2) * d, v = 0.012 + t * (y - 0.012);
      draw_.stroke(a, b, u, v, 0.0037 - 0.0017 * t, 0.0035 - 0.0017 * t, stem);
      sideLeaves(u, v, t, k, stem);
      a = u;
      b = v;
    }
    if (p_.variant == "buds" && i % 4 != 0) draw_.stroke(x, y, x + 0.008, y + 0.045, 0.01, 0.014, leaf_, petals);
    else head({x, y, size, angle, stem, petals});
  }
}

// Leaves that start at the ground.
void FlowerPainter::rosette(double root, const Colour& stem) {
  if (is_trout_) {
    for (const double sign : {-1.0, 1.0})
      draw_.blade(root, 0.01, sign * (0.14 + random_() * 0.103), 0.19, 0.085, 0.054, stem);
  } else if (is_iris_ || has_rosette_) {
    for (int j = 0; j < 6; j++) {
      const double dx = (random_() - 0.5) * 0.41;
      const double dy = (is_torch_ || is_bells_ ? 0.18 : is_iris_ ? 0.46 : 0.15) + random_() * (is_iris_ ? 0.34 : 0.24);
      draw_.blade(root, 0.012, dx, dy, 0.04, is_iris_ ? 0.014 : 0.025, stem * (0.75 + random_() * 0.56));
    }
  }
}

// Leaves on the stem, at the k-th of fifteen places.
void FlowerPainter::sideLeaves(double u, double v, double t, int k, const Colour& stem) {
  if (s_.stems) {
    const bool is_basal = hasBasalLeaves(form_);
    if (form_ == "whorl" ? k != 10 : is_basal ? k != 1 : k % 3 != 1 || k >= 12) return;
    const double length = s_.blade_length;
    for (const double side : {-1.0, 1.0}) {
      const double dx = side * length * (is_basal ? 0.2 + 0.3 * random_() : 0.76);
      const double dy = length * (is_basal ? 0.51 + 0.44 * random_() : 0.14);
      draw_.blade(u, v, dx, dy, length * 0.19, s_.blade_width * 0.76, stem);
    }
    return;
  }
  if (is_bract_ || form_ == "fiveSpot") {
    if (k % 4 != 1 || k >= 11) return;
    const double dx = (k == 5 ? -1 : 1) * (0.09 + 0.1 * random_());
    draw_.blade(u, v, dx, is_bract_ ? 0.31 : 0.084, 0.05, is_bract_ ? 0.055 : 0.044,
                stem * (0.7 + random_() * 0.62));
    return;
  }
  if (is_iris_ || has_rosette_ || k >= 12 || random_() <= 0.19) return;
  const bool is_fine = form_ == "cup" || form_ == "tickseed";
  const double side = k % 2 ? 1 : -1, length = (0.066 + 0.145 * random_()) * (1 - 0.77 * t);
  const double width = is_fine ? 0.006 : 0.011 + 0.012 * random_();
  const Colour leaf = stem * (0.8 + 0.48 * random_());
  draw_.stroke(u, v, u + side * length * 0.53, v + length * 0.48, 0.001, width, stem, leaf);
  draw_.stroke(u + side * length * 0.53, v + length * 0.48, u + side * length, v + length * 0.64, width, 0.0001, leaf);
  if (!is_fine) return;
  for (int m = 0; m < 6; m++) {
    const double q = m / 7.0;
    draw_.stroke(u + side * length * q, v + q * length * 0.78, u + side * (q + 0.24) * length,
                 v + length * (0.55 * q + (m % 2 ? 0.54 : 0)), 0.004, 0.0005, leaf);
  }
}

void FlowerPainter::head(const Bloom& b) {
  if (isOneOf(form_, {"lip", "orchid", "lilyStar"})) return spike(b);
  if (form_ == "lilyGlobe" || form_ == "whorlTube") return ball(b);
  if (form_ == "snowdrop") return hanging(b);
  if (is_torch_) return torch(b);
  if (is_bells_) return bells(b);
  if (is_trout_) return trout(b);
  if (is_bract_) return bracts(b);
  if (form_ == "iris") return iris(b);
  open(b);
}

void FlowerPainter::spike(const Bloom& b) {
  const int count = form_ == "lip" ? s_.count : form_ == "orchid" ? 5 : 7;
  draw_.stroke(b.x, b.y, b.x, b.y + 0.297, 0.003, 0.001, b.stem);
  for (int i = 0; i < count; i++) {
    const double v = b.y + 0.29 * (i + 1) / count, u = b.x + b.size * cos(i * 2.4 + b.angle) * 1.34;
    draw_.stroke(b.x, v, u, v + 0.014, 0.003, b.size * 0.18, b.stem, b.petals);
    for (int j = 0; j < 5; j++)
      draw_.blade(u, v + 0.014, cos(j * 1.26) * b.size * 0.57, sin(j * 1.26) * b.size * 0.59, 0.007, b.size * 0.151,
                  b.petals);
    draw_.dot(u, v + 0.014, 0.006, core_);
  }
}

void FlowerPainter::ball(const Bloom& b) {
  for (int i = 0; i < s_.count; i++) {
    const double t = sqrt((i + 1.0) / s_.count), a = i * 2.4 + b.angle;
    const double u = b.x + b.size * t * cos(a), v = b.y + b.size * t * sin(a) * 0.71;
    draw_.stroke(b.x, b.y, u, v, 0.002, b.size * 0.093, b.stem, b.petals);
    for (int k = 0; k < 5; k++)
      draw_.stroke(u, v, u + b.size * 0.31 * cos(1.26 * k), v + b.size * 0.31 * sin(1.26 * k), b.size * 0.05,
                   b.size * 0.107, b.petals);
    draw_.dot(u, v, b.size * 0.041, core_);
  }
}

void FlowerPainter::hanging(const Bloom& b) {
  const double u = b.x + b.size * 0.64 * cos(b.angle), y = b.y - b.size * 0.22;
  draw_.stroke(b.x, b.y, u, y, 0.003, 0.003, b.stem);
  for (int k = 0; k < s_.count; k++) {
    const double dx = b.size * cos(k * 2 * PI / s_.count + b.angle) * 0.55;
    draw_.blade(u, y, dx, -b.size, 0.021, b.size * 0.184, b.petals);
  }
  draw_.dot(u, y - b.size * 0.62, b.size * 0.15, core_);
}

void FlowerPainter::torch(const Bloom& b) {
  const double h = b.size * 4;
  draw_.stroke(b.x, b.y, b.x, b.y + h, 0.007, 0.003, b.stem);
  for (int i = 0; i < s_.count; i++) {
    const double t = double(i) / s_.count, y = b.y + t * h, dx = cos(i * 2.4) * b.size * (1 - pow(t, 6) * 0.69);
    draw_.stroke(b.x, y, b.x + dx, y + b.size * (1.28 * t * t - 0.7), b.size * 0.1, b.size * 0.16, b.petals * 0.54,
                 core_.lerp(b.petals, clamp(2.1 * t - 0.38)));
  }
}

void FlowerPainter::bells(const Bloom& b) {
  const double sign = b.x > 0.5 ? -1 : 1;
  double x = b.x, y = b.y;
  for (int i = 1; i <= s_.count; i++) {
    const double t = double(i) / s_.count, u = b.x + sign * 0.19 * t * t, v = b.y + 0.59 * t - 0.39 * t * t;
    draw_.stroke(x, y, u, v, 0.003, 0.002, b.stem);
    draw_.stroke(u, v, u + sign * 0.029, v - 0.014, 0.0019, 0.002, b.stem);
    draw_.stroke(u + sign * 0.029, v - 0.014, u + sign * 0.045, v - 0.014 - b.size, 0.008, 0.018, b.petals * 0.63,
                 b.petals * 1.25);
    x = u;
    y = v;
  }
}

void FlowerPainter::trout(const Bloom& b) {
  const double u = b.x + (b.x > 0.5 ? -1 : 1) * 0.082, y = b.y - 0.01;
  draw_.stroke(b.x, b.y, u, b.y + 0.04, 0.003, 0.002, b.stem);
  draw_.stroke(u, b.y + 0.04, u, y, 0.002, 0.003, b.stem);
  for (int j = 0; j < 6; j++) {
    const double dx = b.size * cos(j * PI / 3 + b.angle);
    draw_.blade(u, y, dx * 0.77, b.size * 0.51, -b.size * 0.5, b.size * 0.137, b.petals * (0.77 + random_() * 0.5));
    draw_.stroke(u, y, u + dx * 0.14, b.y - b.size * 0.69, 0.001, 0.004, core_);
  }
}

void FlowerPainter::bracts(const Bloom& b) {
  for (int k = 0; k < 5; k++) {
    const double dx = (k % 2 ? -1 : 1) * b.size * (1 - 0.12 * k), y = b.y + k * 0.039;
    draw_.stroke(b.x, y, b.x, y + 0.04, 0.006, 0.005, b.petals);
    draw_.blade(b.x, y, dx, 0.112, -0.022, 0.021, b.petals * (0.74 + 0.13 * k));
    draw_.stroke(b.x, y, b.x + dx * 0.41, y + 0.13, 0.006, 0.003, core_);
    draw_.dot(b.x + dx * 0.41, y + 0.13, 0.004, {60, 25, 12});
  }
}

void FlowerPainter::iris(const Bloom& b) {
  for (const double side : {-1.0, 0.0, 1.0}) {
    draw_.blade(b.x, b.y, side * b.size * 0.63, b.size * (side ? 0.86 : 1.11), 0, 0.016, b.petals);
    draw_.blade(b.x, b.y, side * b.size, b.size * (side ? -0.44 : -0.95), 0.038, 0.023, b.petals * 0.92);
    draw_.stroke(b.x, b.y, b.x + side * b.size * 0.54, b.y + 0.004, 0.004, 0.001, core_);
  }
}

// Petals around a disc, seen at an angle.
void FlowerPainter::open(const Bloom& b) {
  const auto& [x, y, size, angle, stem, petals] = b;
  const bool is_cup = isOneOf(form_, {"goblet", "chalice", "cup", "fiveSpot"});
  const bool is_hat = form_ == "hat", is_star = form_ == "star", is_eye = form_ == "eye";
  const bool has_white_tips = cover_.has("whiteTips");
  const double width = size * (is_cup ? 0.45 : is_star ? 0.27 : 2.2 / s_.count);
  const double tilt = 0.44 + 0.53 * random_();
  for (int k = 0; k < s_.count; k++) {
    const double a = k * 2 * PI / s_.count + angle;
    const double dx = size * cos(a) * (0.85 + 0.2 * random_());
    const double dy = size * (tilt * sin(a) * (is_cup ? 0.39 : 1) + (is_cup ? 0.49 : is_hat ? -0.42 : 0));
    const Colour shade = petals * (0.63 + 0.56 * random_());
    draw_.stroke(x, y, x + dx * 0.74, y + dy * 0.74, size * 0.074, width, petals * 0.57, shade);
    draw_.stroke(x + dx * 0.74, y + dy * 0.74, x + dx, y + dy, width, is_star ? 0 : width * 0.45, shade,
                 has_white_tips ? Colour(255, 255, 242) : shade * 1.17);
    draw_.stroke(x, y, x + dx * 0.87, y + dy * 0.87, 0.0016, 0.0004, shade * 0.52, shade * 1.02);
    if (form_ == "rayBand") draw_.stroke(x, y, x + dx * 0.63, y + dy * 0.63, 0.008, width, {95, 26, 18}, core_);
    if (form_ == "flannel") draw_.dot(x + dx, y + dy, width * 0.45, stem);
    if (form_ == "fiveSpot") draw_.dot(x + dx * 0.5, y + dy * 0.5, size * 0.106, {88, 12, 55});
    if (is_eye) draw_.stroke(x, y, x + dx * 0.44, y + dy * 0.44, 0.003, 0.009, core_);
  }
  const double r = size * (is_cup ? 0.19 : is_hat ? 0.34 : 0.255);
  if (is_hat) draw_.stroke(x, y, x, y + size * 1.09, size * 0.21, size * 0.117, core_);
  if (form_ == "corona") draw_.stroke(x, y, x + size * 0.57, y + 0.012, size * 0.17, size * 0.32, core_);
  draw_.dot(x, y, r, is_eye ? Colour(222, 140, 34) : core_);
  for (int k = 0; k < 24; k++) {
    const double u = x + r * 0.82 * cos(k * 2.4) * random_(), v = y + r * 0.72 * sin(k * 2.4) * random_();
    draw_.dot(u, v, r * 0.19, core_ * (0.77 + 0.94 * random_()));
  }
}

}  // namespace

void strokeFlowers(const Recipe& recipe, Canvas& canvas) {
  for (int quarter = 0; quarter < viewsOf(recipe); quarter++) FlowerPainter(canvas, recipe, quarter).draw();
}

}  // namespace treegen
