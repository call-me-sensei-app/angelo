// The fruit of trees as models. Ported from `growFruit` in plants/tree-fruit.js and `forestForms` in
// countries/new-zealand/forest-models.js.
#include "tree_fruit.hpp"

#include <algorithm>
#include <iterator>
#include <map>
#include <utility>

#include "../plants/surfaces.hpp"
#include "leaves.hpp"

namespace treegen {

namespace {

using std::abs, std::cos, std::floor, std::max, std::min, std::pow, std::sin, std::sqrt;

const double golden = PI * (3 - sqrt(5));
const V3 down{0, -1, 0};
const Colour stalk{"#6b5638"}, nut{"#7f8468"}, seed{"#15100f"}, bract{"#8a6b45"};
// Without the panels of a detailed tree, every corner uses one point of the patch in the picture.
constexpr double patch = 3.0 / 128;

double egg(double t) { return pow(sin(PI * t), 0.92); }
double ball(double t) { return sin(PI * t); }
V3 level(double angle) { return radial(angle); }
// Neighbours in rows and around differ, for warts, thorns and scales.
bool isOdd(int i, int j) { return (i + j) % 2; }

// Where a fruit or a cluster of them hangs.
struct Site {
  V3 base, out;
  double extra = 0;  // how far its stalk leaves the bark
  double clear = 0;  // how far it hangs below the leaves
};

// Every surface is a grid, and gets its normals once all are there.
class Brush {
 public:
  Brush(Batch& batch, const Recipe& p)
      : batch_(batch),
        is_fine_(p.isCloseup()),
        has_panels_(isTreeMesh(p)),
        first_(batch.count),
        index_(batch.mesh.index.size()) {}

  // A cord that leaves `a` and sags on its way to `b`.
  void cord(const V3& a, const V3& b, double r, const Colour& colour, double sag = 0, int sides = 4, int steps = 1) {
    const Frame ray((b - a).normalized());
    grid(steps, sides, true, [&](double t, double, int, int i, int) {
      const V3 middle = a.lerp(b, t) + down * (-sag * 4 * t * (1 - t));
      return std::pair{middle + ray(i % sides * (2 * PI / sides)) * r, colour};
    });
  }

  struct Solid {
    V3 base, axis;  // the end at its stalk, and where it points
    double length, radius;
    int rows, cols;
    double bend = 0;
  };
  // A solid of revolution. `shape` is its radius and `paint` mixes the two colours, from the way along, the angle, and
  // the numbers of row and column.
  template <class Shape, class Paint>
  void solid(const Solid& s, const Colour& a, const Colour& b, const Shape& shape, const Paint& paint) {
    const Frame ray(s.axis);
    const V3 side = ray(0);
    grid(s.rows, s.cols, true, [&](double t, double, int j, int i, int n) {
      const int k = i % n;
      const double angle = k * 2 * PI / n;
      V3 at = s.base + s.axis * (s.length * (0.5 - 0.5 * cos(PI * t)));
      if (s.bend) at += side * (s.bend * s.length * sin(PI * t));
      at += ray(angle) * (s.radius * (t == 0 || t == 1 ? 0.012 : max(0.012, shape(t, angle, j, k))));
      return std::pair{at, a.lerp(b, clamp(paint(t, angle, j, k)))};
    });
  }

  // A thin papery wing between two edges.
  void sheet(const V3& base, const V3& axis, const V3& side, const V3& normal, double length, double width,
             const Colour& colour, const Colour& edge, double cup) {
    grid(length < 0.09 ? 4 : 7, 2, false, [&](double t, double u, int, int, int) {
      const double x = u * 2 - 1, w = width * (0.06 + 0.94 * pow(sin(PI * (0.04 + 0.92 * t)), 0.62));
      const V3 at = base + axis * (length * t) + side * (x * w) + normal * (cup * width * (x * x + 0.4 * sin(5 * t)));
      return std::pair{at, colour.lerp(edge, abs(x))};
    });
  }

  // A flat bristle.
  void hair(const V3& root, const V3& out, const V3& side, double length, double width, const Colour& a,
            const Colour& c) {
    grids_.push_back({1, 1, false});
    const uint32_t k = batch_.count;
    for (const auto& [t, x] : {std::pair{0.0, -1.0}, {0.0, 1.0}, {1.0, -0.15}, {1.0, 0.15}})
      batch_.vertex(root + out * (length * t) + side * (width * x) + down * (length * 0.2 * t), out,
                    has_panels_ ? 0.875 : patch, has_panels_ ? 0.625 : patch, t ? c : a);
    batch_.quad(k, k + 1, k + 3, k + 2);
  }

  // Smooths each grid by itself, and welds the first and last column of tubes.
  void finish();

 private:
  struct Grid {
    int rows, cols;
    bool is_tube;
  };

  template <class At>
  void grid(int rows, int cols, bool is_tube, const At& place) {
    if (!is_fine_) {
      rows = max(1, int(rounded(rows * 0.6)));
      cols = max(cols > 2 ? 3 : 1, int(rounded(cols * 0.6)));
    }
    grids_.push_back({rows, cols, is_tube});
    for (int j = 0; j <= rows; j++)
      for (int i = 0; i <= cols; i++) {
        const auto [at, colour] = place(double(j) / rows, double(i) / cols, j, i, cols);
        batch_.vertex(at, down, has_panels_ ? 0.85 + 0.05 * i / cols : patch,
                      has_panels_ ? 0.6 + 0.05 * j / rows : patch, colour);
        if (!i || !j) continue;
        // Every other quad is turned, so that raised points stay pyramids and do not become ridges.
        const uint32_t k = batch_.count - 1, below = k - uint32_t(cols) - 1;
        if (isOdd(i, j)) batch_.quad(k - 1, below - 1, below, k);
        else batch_.quad(below - 1, below, k, k - 1);
      }
  }

  Batch& batch_;
  bool is_fine_, has_panels_;
  uint32_t first_;
  size_t index_;
  std::vector<Grid> grids_;
};

void Brush::finish() {
  Mesh& mesh = batch_.mesh;
  std::fill(mesh.normals.begin() + ptrdiff_t(first_) * 3, mesh.normals.end(), 0.0f);
  for (size_t i = index_; i < mesh.index.size(); i += 3) {
    const V3 a = mesh.position(mesh.index[i]);
    const V3 face = (mesh.position(mesh.index[i + 1]) - a).cross(mesh.position(mesh.index[i + 2]) - a);
    for (size_t k = i; k < i + 3; k++) mesh.setNormal(mesh.index[k], mesh.normal(mesh.index[k]) + face);
  }
  size_t start = first_;
  for (const Grid& grid : grids_) {
    const size_t cols = size_t(grid.cols);
    for (int j = 0; j <= grid.rows; j++, start += cols + 1) {
      if (grid.is_tube) {
        const V3 sum = mesh.normal(start) + mesh.normal(start + cols);
        mesh.setNormal(start, sum);
        mesh.setNormal(start + cols, sum);
      }
      for (size_t i = start; i <= start + cols; i++) mesh.setNormal(i, mesh.normal(i).normalized());
    }
  }
}

// The fruit at one place, in one of the forms.
class Fruit {
 public:
  Fruit(Batch& batch, const Recipe& p, const Row& design);
  void grow(const Site& site);
  void finish() { b_.finish(); }

  Random rng;

 private:
  void knobbly();
  void spiny();
  void soursop();
  void scaled();
  void round();
  void quince();
  void pod();
  void bell();
  void cashew();
  void hairy();
  void bunch();
  void corymb();
  void axil();
  void stalked();
  void string();
  void figs();
  void wings();
  void fourwing();
  void balloon();
  void disc();
  void bean();
  void sausage();
  void aril();
  void burr();

  // Leaves the bark at right angles and then hangs by its weight.
  void hang(double drop, double r, double sag = 0) {
    tip_ = root_ + down * drop + out_ * extra_;
    b_.cord(root_, tip_, r, stalk, extra_ * 0.25 + sag * drop, 5, extra_ ? 3 : 1);
  }
  // The direction of one of `n` fruit that share a stalk.
  V3 fan(int i, int n, double spread) const {
    const double w = n == 1 ? 0.12 : spread * sqrt((i % 7 + 0.6) / min(n, 7)), angle = phase_ + i * golden;
    return V3{cos(angle) * w, -1, sin(angle) * w}.normalized();
  }
  // How long or how many, somewhere from `low` to `low + range`.
  double vary(double low, double range) { return low + range * rng(); }
  int many(double low, double range) { return int(rounded(group_ * vary(low, range))); }
  void drupe(const V3& base, const V3& axis, double r, int i, int rows, int cols) {
    b_.solid({base, axis, 2 * r, r, rows, cols}, a_, c_, [](double t, double, int, int) { return ball(t); },
             [&](double, double, int, int) { return square(std::fmod(i * 0.618, 1)); });
  }

  Brush b_;
  double scale_, size_;
  int group_;
  Colour a_, c_;
  bool is_fine_, is_on_twigs_;
  void (Fruit::*form_)() = nullptr;
  bool is_corymb_;
  // Of the place that it is at.
  V3 root_, tip_, axis_, out_;
  double extra_ = 0, phase_ = 0;
};

// Radius and paint that are the same all over.
constexpr auto always = [](double value) { return [value](double, double, int, int) { return value; }; };
constexpr auto along = [](auto curve) { return [curve](double t, double, int, int) { return curve(t); }; };

Fruit::Fruit(Batch& batch, const Recipe& p, const Row& design)
    : rng(p.seed + 60607), b_(batch, p), group_(int(design.number("group"))), a_(design.text("colour")),
      c_(design.text("second")), is_fine_(p.isCloseup()), is_on_twigs_(design.text("site") == "twig") {
  static const std::map<std::string_view, void (Fruit::*)()> forms{
      {"knobbly", &Fruit::knobbly}, {"spiny", &Fruit::spiny},     {"soursop", &Fruit::soursop},
      {"scaled", &Fruit::scaled},   {"round", &Fruit::round},     {"egg", &Fruit::quince},
      {"pod", &Fruit::pod},         {"bell", &Fruit::bell},       {"cashew", &Fruit::cashew},
      {"hairy", &Fruit::hairy},     {"bunch", &Fruit::bunch},     {"corymb", &Fruit::corymb},
      {"axil", &Fruit::axil},       {"stalked", &Fruit::stalked}, {"string", &Fruit::string},
      {"figs", &Fruit::figs},       {"wings", &Fruit::wings},     {"fourwing", &Fruit::fourwing},
      {"balloon", &Fruit::balloon}, {"disc", &Fruit::disc},       {"bean", &Fruit::bean},
      {"sausage", &Fruit::sausage}, {"aril", &Fruit::aril},       {"burr", &Fruit::burr}};
  form_ = forms.at(design.text("form"));
  is_corymb_ = design.text("form") == "corymb";
  // A little larger than life, like the leaves beside them.
  const double size = design.number("size");
  scale_ = min(1.0, max(0.3, p.height / recipeOf(p.species).height));
  size_ = size * scale_ * (size < 0.03 ? 1.6 : size < 0.15 ? 1.4 : 1.2);
}

void Fruit::grow(const Site& site) {
  root_ = site.base;
  out_ = site.out;
  extra_ = site.extra;
  if (site.clear) {
    // The heads of rowans stand among the leaves at the end. Everything else hangs.
    const double fall = is_corymb_ ? -0.06 : vary(0.12, 0.22);
    root_ = site.base + out_ * (site.clear * 0.3) + down * (site.clear * fall);
    b_.cord(site.base, root_, min(size_ * 0.05, 0.004 + site.clear * 0.008), stalk, 0, 3);
  }
  tip_ = root_;
  phase_ = rng() * 2 * PI;
  axis_ = V3{0.12 * cos(phase_), -1, 0.12 * sin(phase_)}.normalized();
  (this->*form_)();
}

// Checkered rows of raised points, from the low warts of a jackfruit to the thorns of a durian.
void Fruit::knobbly() {
  const double length = size_ * vary(0.72, 0.36);
  hang(size_ * vary(0.18, 0.3), size_ * 0.028);
  const double lean = 0.07 * (rng() - 0.5);
  b_.solid(
      {tip_, axis_, length, length * 0.29, 16, 22, lean}, a_, c_,
      [&](double t, double a, int j, int i) {
        return egg(t) * (1 + 0.09 * cos(2 * a + phase_) + (isOdd(i, j) ? 0.055 : -0.055));
      },
      [](double, double, int j, int i) { return isOdd(i, j) ? 0 : 0.85; });
}

void Fruit::spiny() {
  const double length = size_ * vary(0.82, 0.25);
  hang(size_ * 0.75, size_ * 0.032);
  b_.solid({tip_, axis_, length, length * 0.4, 13, 20}, a_, c_,
           [](double t, double, int j, int i) { return egg(t) * (isOdd(i, j) ? 1.17 : 0.84); },
           [](double, double, int j, int i) { return isOdd(i, j) ? 0 : 0.95; });
}

// Broad shoulders, a blunt lower end and short soft spines.
void Fruit::soursop() {
  const double length = size_ * vary(0.78, 0.34);
  hang(size_ * 0.34, size_ * 0.045);
  b_.solid({tip_, axis_, length, length * 0.4, 15, 18, 0.04}, a_, c_,
           [&](double t, double a, int j, int i) {
             return egg(t) * (1.12 - 0.34 * t) * (1 + 0.07 * cos(a + phase_)) * (isOdd(i, j) ? 1.05 : 0.97);
           },
           [](double, double, int j, int i) { return isOdd(i, j) ? 0.9 : 0.1; });
  if (!is_fine_) return;
  const Frame ray(axis_);
  for (int k = 0; k < 60; k++) {
    const double t = 0.08 + 0.84 * ((k + 0.5) / 60);
    const V3 out = ray(k * golden);
    const V3 at =
        tip_ + axis_ * (length * (0.5 - 0.5 * cos(PI * t))) + out * (length * 0.385 * egg(t) * (1.12 - 0.34 * t));
    b_.hair(at, (out + axis_ * 0.45).normalized(), out.cross(axis_), length * 0.1, length * 0.028, c_, c_);
  }
}

// Rounded segments with dark grooves between them.
void Fruit::scaled() {
  const double length = size_ * vary(0.85, 0.25);
  hang(size_ * (is_on_twigs_ ? 0.2 : 0.42), size_ * 0.045);
  b_.solid({tip_, axis_, length, length * 0.52, 10, 14}, a_, c_,
           [](double t, double, int j, int i) { return egg(t) * (1.09 - 0.24 * t) * (isOdd(i, j) ? 1.07 : 0.92); },
           [](double, double, int j, int i) { return isOdd(i, j) ? 0 : 1; });
}

void Fruit::round() {
  const double length = size_ * vary(0.85, 0.25), ripe = rng();
  hang(size_ * 0.4, size_ * 0.05);
  b_.solid({tip_, axis_, length, length * 0.5, 8, 12}, a_, c_, along(ball),
           [&](double t, double a, int, int) { return 0.5 * ripe + 0.45 * (1 - t) * (0.6 + 0.4 * cos(a + phase_)); });
  b_.solid({tip_ + axis_ * (length * 0.965), axis_, length * 0.055, length * 0.11, 2, 5}, stalk, stalk, always(1),
           always(1));
}

void Fruit::quince() {
  const double length = size_ * vary(0.85, 0.25);
  hang(size_ * 0.12, size_ * 0.03);
  b_.solid({tip_, axis_, length, length * 0.36, 9, 12}, a_, c_, along(egg),
           [](double t, double a, int, int) { return 0.8 - t + 0.15 * cos(3 * a); });
}

void Fruit::pod() {
  const double length = size_ * vary(0.85, 0.25);
  hang(size_ * 0.42, size_ * 0.035);
  b_.solid({tip_, axis_, length, length * 0.29, 10, 12}, a_, c_,
           [](double t, double a, int, int) { return pow(sin(PI * t), 0.7) * (1 + 0.035 * cos(5 * a)); },
           [](double, double, int j, int i) { return 0.35 + 0.3 * sin(i * 7 + j * 11); });
}

void Fruit::bell() {
  const int n = many(0.7, 0.6);
  hang(size_ * 0.5, size_ * 0.035);
  for (int i = 0; i < n; i++) {
    const double length = size_ * vary(0.8, 0.3);
    const V3 axis = fan(i, n, 0.75), foot = tip_ + axis * (size_ * 0.32);
    b_.cord(tip_, foot, size_ * 0.02, stalk);
    // The broad end is hollow around the four dark points of the calyx.
    b_.solid(
        {foot, axis, length, length * 0.46, 8, 10}, a_, c_,
        [](double t, double a, int, int) {
          return (t < 0.93 ? 0.14 + 0.9 * pow(sin(PI * 0.5 * min(1.0, t * 1.24)), 1.4) : 0.62) *
                 (1 + 0.05 * cos(4 * a));
        },
        along([](double t) { return pow(1 - t, 1.6); }));
    b_.solid({foot + axis * (length * 0.96), axis, length * 0.08, length * 0.2, 2, 5}, stalk, stalk, always(1),
             always(0));
  }
}

void Fruit::cashew() {
  const double length = size_ * vary(0.85, 0.3), ripe = rng();
  hang(size_ * 0.9, size_ * 0.035);
  b_.solid({tip_, axis_, length, length * 0.36, 8, 11}, a_, c_,
           along([](double t) { return (0.42 + 0.62 * t) * pow(sin(PI * t), 0.42); }),
           along([&](double t) { return ripe > 0.62 ? 0.9 : 0.55 * (1 - t); }));
  // The nut hangs crosswise from the swollen stalk, like a kidney.
  const V3 side = Frame(axis_)(phase_);
  b_.solid({tip_ + axis_ * (length * 1.05) + side * (-length * 0.24), side, length * 0.48, length * 0.15, 6, 7, -0.18},
           nut, stalk, along(egg), always(0.3));
}

void Fruit::hairy() {
  hang(size_ * 0.9, size_ * 0.05);
  const int n = many(0.7, 0.6);
  for (int i = 0; i < n; i++) {
    const V3 axis = fan(i, n, 1);
    const double r = size_ * 0.42, along_stalk = double(i) / n * size_;
    const V3 foot = tip_ + down * (along_stalk * 1.5) + axis * (size_ * 0.4);
    b_.cord(tip_ + down * (along_stalk * 1.2), foot, size_ * 0.025, stalk, 0, 3);
    b_.solid({foot, axis, 2.2 * r, r, 5, 7}, a_, c_, along(ball), always(0.1));
    const Frame ray(axis);
    for (int k = 0; k < 22; k++) {
      const double z = 1 - 2 * (k + 0.5) / 22;
      const V3 out = ray(k * golden) * sqrt(1 - z * z) + axis * z;
      b_.hair(foot + axis * (1.1 * r) + out * (0.9 * r), out, out.cross(axis).normalized(), r * 0.9, r * 0.1, a_, c_);
    }
  }
}

void Fruit::bunch() {
  const int n = many(0.7, 0.6);
  hang(size_ * sqrt(n) * 1.15, size_ * 0.06);
  for (int i = 0; i < n; i++) {
    const double t = (i + 0.5) / n;
    const V3 node = root_ + (tip_ - root_) * (0.35 + 0.65 * t), axis = fan(i, 7, 1.3);
    const V3 foot = node + axis * (size_ * (0.75 + 0.5 * (i % 2)));
    b_.cord(node, foot, size_ * 0.03, stalk, 0, 3);
    drupe(foot, axis, size_ * 0.5, i, 5, 7);
  }
}

// Flat heads of small pomes above a forked stalk.
void Fruit::corymb() {
  const int n = int(rounded(group_ * (is_fine_ ? 1 : 0.66) * vary(0.7, 0.5)));
  const double reach = size_ * sqrt(n) * 1.05;
  hang(reach * 0.75, size_ * 0.09);
  for (int i = 0; i < n; i++) {
    const double t = sqrt((i + 0.5) / n);
    const V3 at = tip_ + level(i * golden + phase_) * (reach * t) + down * (reach * (0.62 * t * t - 0.35));
    if (i % 3 == 0) b_.cord(tip_, at, size_ * 0.06, stalk, 0, 3);
    drupe(at, down, size_ * 0.54, i, 3, 4);
  }
}

// Berries on short stalks, packed around a leafy node.
void Fruit::axil() {
  const int n = many(0.6, 0.7);
  for (int i = 0; i < n; i++) {
    V3 out = level(i * golden + phase_);
    out.y = 0.7 * cos(i * 2.1);
    V3 at = root_ + out.normalized() * (size_ * (0.75 + 0.22 * (i % 4)));
    at.y -= size_ * 1.1;
    if (i % 2) b_.cord(root_, at, size_ * 0.07, stalk, 0, 3);
    drupe(at, down, size_ * 0.52, i, 4, 6);
  }
}

void Fruit::stalked() {
  const int n = many(0.7, 0.6);
  for (int i = 0; i < n; i++) {
    const V3 at = root_ + fan(i, n, 0.7) * (size_ * vary(3.4, 1.6));
    b_.cord(root_, at, size_ * 0.07, stalk, 0, 3);
    drupe(at, down, size_ * 0.55, i, 5, 7);
  }
}

void Fruit::string() {
  const int n = int(rounded(group_ * (is_fine_ ? 1 : 0.66) * vary(0.7, 0.5)));
  hang(size_ * n * 0.62, size_ * 0.08);
  for (int i = 0; i < n; i++) {
    const double t = (i + 0.4) / n;
    const V3 node = root_ + (tip_ - root_) * t;
    drupe(node + level(i * golden + phase_) * (size_ * (2.1 - 1.4 * t)), down, size_ * 0.5, i, 3, 4);
  }
}

// Branched stalks without leaves from old stalk, loaded with figs.
void Fruit::figs() {
  constexpr int arms = 3;
  const int each = int(rounded(double(group_) / arms * vary(0.7, 0.6)));
  hang(size_ * 3.2, size_ * 0.17);
  for (int a = 0; a < arms; a++) {
    const V3 from = root_ + (tip_ - root_) * (0.45 + 0.27 * a);
    V3 end = from + (level(a * golden + phase_) * 0.72 + out_ * 0.3) * (size_ * 4.2);
    end.y -= size_ * vary(2.4, 2);
    b_.cord(from, end, size_ * 0.1, stalk, 0, 4);
    for (int i = 0; i < each; i++) {
      const V3 node = from.lerp(end, 0.2 + 0.8 * (i + 0.7) / each);
      const V3 axis = (level(i * golden + a) + down * 0.5).normalized();
      const bool is_ripe = std::fmod(i * 0.618 + a * 0.37 + phase_, 1) > 0.5;
      b_.solid({node + axis * (size_ * 0.12), axis, size_, size_ * 0.52, 5, 7}, a_, c_,
               along([](double t) { return (0.45 + 0.6 * t) * pow(sin(PI * t), 0.55); }), always(is_ripe ? 0.95 : 0.1));
    }
  }
}

void Fruit::wings() {
  const int n = many(0.6, 0.8);
  for (int i = 0; i < n; i++) {
    const V3 axis = fan(i, n, 2.1);
    const double length = size_ * vary(0.8, 0.35);
    const V3 foot = root_ + down * (i * size_ * 0.12) + axis * (size_ * 0.3);
    b_.cord(root_, foot, size_ * 0.022, stalk, 0, 3);
    const V3 side = Frame(axis)(phase_ + i * 2.2);
    b_.sheet(foot, axis, side, axis.cross(side), length, length * 0.36, i % 2 ? a_ : c_, c_, 0.16);
    // The seed thickens the middle of the wing.
    if (is_fine_)
      b_.solid({foot + axis * (length * 0.18), axis, length * 0.6, length * 0.075, 3, 3}, a_ * 0.92, a_, along(egg),
               always(0));
  }
}

void Fruit::fourwing() {
  const int n = many(0.7, 0.6);
  for (int i = 0; i < n; i++) {
    const V3 axis = fan(i, n, 0.85);
    const double length = size_ * vary(0.85, 0.3);
    const V3 foot = root_ + down * (i * size_ * 0.18) + axis * (size_ * 0.32);
    b_.cord(root_, foot, size_ * 0.022, stalk, 0, 3);
    b_.solid({foot, axis, length, length * 0.43, size_ < 0.06 ? 4 : 6, 8}, a_, c_,
             [](double t, double, int, int k) { return sqrt(sin(PI * t)) * (k % 2 ? 0.17 : 1); },
             [](double, double, int, int k) { return k % 2 ? 1 : 0; });
  }
}

// Three inflated lobes with keels, narrowing to a point.
void Fruit::balloon() {
  const int n = 1 + int(floor(group_ * rng()));
  hang(size_ * 0.45, size_ * 0.035);
  for (int i = 0; i < n; i++) {
    const V3 axis = fan(i, n, 0.6), foot = tip_ + axis * (size_ * 0.3);
    const double length = size_ * vary(0.85, 0.3);
    b_.cord(tip_, foot, size_ * 0.025, stalk, 0, 3);
    b_.solid({foot, axis, length, length * 0.46, 8, 12}, a_, c_,
             [](double t, double a, int, int) { return sin(PI * pow(t, 0.6)) * (0.86 + 0.24 * cos(3 * a)); },
             [](double t, double a, int, int) { return 0.3 + 0.35 * cos(3 * a) + 0.25 * t; });
  }
}

void Fruit::disc() {
  const int n = 1 + int(floor(group_ * rng()));
  hang(size_ * 0.4, size_ * 0.025);
  for (int i = 0; i < n; i++) {
    const V3 axis = fan(i, n, 0.75);
    const double length = size_ * vary(0.85, 0.25), angle = phase_ + i * 2.2;
    const Frame ray(axis);
    const V3 normal = ray(angle + PI / 2);
    b_.sheet(tip_, axis, ray(angle), normal, length, length * 0.5, a_, a_, 0.12);
    // Bristles make the case of the seed look dark and much thicker than the wing.
    b_.solid(
        {tip_ + axis * (length * 0.5) + normal * (-length * 0.12), normal, length * 0.24, length * 0.21, 4, 12}, a_, c_,
        [](double t, double, int j, int k) { return ball(t) * (isOdd(k, j) ? 1.12 : 0.9); }, always(1));
  }
}

void Fruit::bean() {
  const int n = max(1, many(0.6, 0.8));
  const bool is_long = size_ > 0.4;
  hang(size_ * 0.2, size_ * 0.02);
  for (int i = 0; i < n; i++) {
    const V3 axis = fan(i, n, 0.42);
    const double length = size_ * vary(0.7, 0.45), bend = 0.1 * (rng() - 0.5) + 0.05;
    b_.solid({tip_, axis, length, length * (is_long ? 0.026 : 0.075), 9, 6, bend}, a_, c_,
             [&](double t, double a, int, int) {
               return pow(sin(PI * t), 0.3) * (0.75 + 0.3 * cos(2 * a)) * (1 + (is_long ? 0 : 0.12 * sin(t * 26)));
             },
             along([](double t) { return 0.5 + 0.4 * sin(t * 31); }));
  }
}

// Heavy fruit far below the branch, on a stalk like a rope.
void Fruit::sausage() {
  const double length = size_ * vary(0.75, 0.4);
  hang(size_ * vary(2.2, 3), size_ * 0.022, 0.02);
  b_.solid({tip_, axis_, length, length * 0.125, 10, 12, 0.03}, a_, c_,
           along([](double t) { return pow(sin(PI * t), 0.4); }),
           [](double, double, int j, int i) { return 0.4 + 0.4 * sin(5 * i + 3 * j); });
}

// A split brown capsule holds a pitted scarlet cup with one black seed.
void Fruit::aril() {
  const int n = max(2, many(0.6, 0.7));
  hang(size_ * 0.8, size_ * 0.07);
  for (int i = 0; i < n; i++) {
    const V3 axis = fan(i, n, 1.5);
    const V3 foot = tip_ + down * (size_ * 0.35 * i) + axis * (size_ * (0.7 + 0.3 * (i % 2)));
    b_.cord(tip_ + down * (size_ * 0.3 * i), foot, size_ * 0.05, bract, 0, 3);
    b_.solid({foot, axis, size_ * 0.62, size_ * 0.46, 3, 6}, bract, c_,
             along([](double t) { return pow(sin(PI * min(0.62, t)), 0.7); }), always(0.3));
    b_.solid(
        {foot + axis * (size_ * 0.18), axis, size_ * 0.8, size_ * 0.43, 4, 7}, a_, a_,
        [](double t, double, int j, int k) { return pow(sin(PI * t), 0.8) * (isOdd(k, j) ? 1.06 : 0.92); }, always(0));
    b_.solid({foot + axis * (size_ * 0.66), axis, size_ * 0.56, size_ * 0.33, 3, 6}, seed, seed, along(ball),
             always(0));
  }
}

// Round capsules covered in stiff bristles, in a loose open cluster.
void Fruit::burr() {
  const int n = max(3, many(0.7, 0.6)), spikes = is_fine_ ? 46 : 16;
  const double spread = size_ * sqrt(n) * 0.85, r = size_ * 0.3;
  hang(size_ * 0.5, size_ * 0.07);
  for (int i = 0; i < n; i++) {
    const V3 side = level(i * 2.4 + phase_);
    const double q = sqrt((i + 0.5) / n);
    V3 at = tip_ + side * (spread * q);
    at.y += size_ * (0.9 - 0.7 * q);
    const V3 axis = (side * (0.6 * q) + up).normalized();
    b_.cord(tip_, at, size_ * 0.045, stalk, 0, 3);
    b_.solid({at, axis, 2 * r, r, 5, 7}, a_, a_, along(ball), always(0));
    const Frame ray(axis);
    for (int k = 0; k < spikes; k++) {
      const double z = 1 - 2 * (k + 0.5) / spikes;
      const V3 out = ray(k * 2.39996) * sqrt(1 - z * z) + axis * z;
      b_.hair(at + axis * r + out * (0.86 * r), out, out.cross(axis).normalized(), r * 0.95,
              r * (is_fine_ ? 0.09 : 0.17), a_, c_);
    }
  }
}

// Shoots at the edge of the crown, spread evenly around it, or for `twig` throughout the crown.
std::vector<Site> outerTips(const Recipe& p, const std::vector<V3>& tips, const Row& design) {
  const bool is_twig = design.text("site") == "twig";
  const auto count = size_t(design.number("count"));
  std::vector<V3> chosen;
  if (is_twig) {
    // Short stalks among the leaves. The lowest strands stay clear.
    std::ranges::copy_if(tips, std::back_inserter(chosen), [&](const V3& tip) { return tip.y > 0.24 * p.height; });
  } else {
    // Each shoot counts by how close it comes to the widest one at its height and on its side.
    const auto bin = [&](const V3& at) {
      return 12 * int(floor(8 * at.y / p.height)) + int(floor((std::atan2(at.z, at.x) / PI + 1) * 5.99));
    };
    std::map<int, double> widest;
    for (const V3& tip : tips) {
      double& reach = widest[bin(tip)];
      reach = max(reach, std::hypot(tip.x, tip.z));
    }
    std::vector<std::pair<double, size_t>> ranked;  // the furthest out first
    for (size_t i = 0; i < tips.size(); i++)
      ranked.push_back({widest[bin(tips[i])] - std::hypot(tips[i].x, tips[i].z), i});
    std::ranges::sort(ranked);
    const size_t outer = max(min(count, tips.size()), size_t(std::ceil(double(tips.size()) * 0.3)));
    ranked.resize(min(outer, ranked.size()));
    std::ranges::sort(ranked, {}, &std::pair<double, size_t>::second);
    for (const auto& [_, i] : ranked) chosen.push_back(tips[i]);
  }
  // Leaves are drawn larger than life, so the fruit hang clear of those at the end.
  const double clear = is_twig ? 0 : p.height * 0.1 * p.leaf_size;
  const size_t n = min(count, chosen.size());
  std::vector<Site> sites;
  for (size_t k = 0; k < n; k++) {
    const V3& base = chosen[size_t(floor((double(k) + 0.5) * double(chosen.size()) / double(n)))];
    sites.push_back({.base = base, .out = V3{base.x, 0, base.z}.normalized(), .clear = clear});
  }
  return sites;
}

// Reads the finished bark, so that a stalk starts on it even where the trunk is fluted. Fruit on a limb hang from its
// lower side.
std::vector<Site> oldWood(const Recipe& p, const Wood& wood, const Row& design, Random& rng) {
  const std::string_view form = design.text("form");
  const bool on_trunk = design.text("site") == "trunk";
  const int count = int(design.number("count")), boles = on_trunk ? int(rounded(count * 0.45)) : 0;
  const double size = design.number("size");
  std::vector<const Wood::Support*> boughs;
  for (size_t i = 1; i < wood.supports.size(); i++)
    if (wood.supports[i].top > 0.2 * p.height) boughs.push_back(&wood.supports[i]);
  std::vector<Site> sites;
  for (int k = 0; k < count; k++) {
    const bool is_bole = k < boles || boughs.empty();
    if (is_bole && !on_trunk) break;
    const Wood::Support& limb =
        is_bole ? wood.supports[0]
                : *boughs[size_t(floor(std::fmod((k - boles) * 0.618034 + rng() * 0.05, 1) * double(boughs.size())))];
    const double t = is_bole             ? 0.17 + 0.5 * ((k + 0.6 * rng()) / max(1, boles))
                     : form == "sausage" ? 0.42 + 0.5 * rng()
                                         : 0.12 + 0.42 * rng();
    const int row = max(1, min(limb.segments - 1, int(rounded(t * limb.segments))));
    const auto at = [&](int side) {
      return wood.batch.mesh.position(limb.start + size_t(row * (limb.sides + 1) + side));
    };
    V3 centre;
    for (int s = 0; s < limb.sides; s++) centre += at(s);
    centre *= 1.0 / limb.sides;
    int pick = int(floor(rng() * limb.sides));
    if (!is_bole) {
      // Not exactly the lowest, where they would hide in the shade.
      double low = INFINITY;
      const double lean = (rng() - 0.5) * 1.1;
      for (int s = 0; s < limb.sides; s++) {
        const V3 d = (at(s) - centre).normalized();
        const double score = d.y + lean * (d.x + d.z);
        if (score < low) low = score, pick = s;
      }
    }
    V3 base = at(pick), out = base - centre;
    const double radius = out.length();
    if (radius < 1e-5) continue;
    out *= 1 / radius;
    if (base.y < size * 2 + 0.25) continue;
    base += out * (-0.25 * min(radius, 0.05));
    out.y = max(0.0, out.y);
    const double extra = size * (is_bole ? (form == "soursop" ? 0.62 : 0.36) : 0.12) * (0.8 + 0.4 * rng());
    sites.push_back({.base = base, .out = out, .extra = extra});
  }
  return sites;
}

}  // namespace

void growFruit(Batch& leaves, const Recipe& p, const Row& design, const Wood& wood) {
  Fruit fruit(leaves, p, design);
  const bool on_shoots = design.text("site") == "tip" || design.text("site") == "twig";
  for (const Site& site : on_shoots ? outerTips(p, wood.shoot_ends, design) : oldWood(p, wood, design, fruit.rng))
    fruit.grow(site);
  fruit.finish();
}

}  // namespace treegen
