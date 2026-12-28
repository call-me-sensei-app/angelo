// The tree ferns of New Zealand: long fronds on a stem of roots or scars, a skirt of dead ones and coiled young ones.
// Ported from plants/countries/new-zealand/tree-ferns.js.
#include <algorithm>

#include "../plants/surfaces.hpp"
#include "crowns.hpp"

namespace treegen {

namespace {

class TreeFern {
 public:
  TreeFern(Grower& grow, const Limb& stem, double a)
      : grow_(grow), p_(grow.p), form_(*grow.kind.feather), stem_(stem), a_(a), size_(p_.height / form_.number("size")),
        reach_(size_ * (p_.spread / form_.number("reach"))), stalk_(size_ * form_.number("stalk")) {}

  // The frond that is `u` young, from 0 for the lowest to 1.
  void frond(double u);
  // Everything below the living fronds, once for each stem.
  void deadFronds();
  void ribs();
  void stubs();
  void crooks();
  void darkenStem();

 private:
  double r() { return grow_.r(); }
  double j() { return grow_.leaves.j(); }
  // A colour as a factor on top of the picture of the bark.
  Colour over(std::string_view colour, double k = 1) const;

  // A midrib that starts at `foot` and bends in the upright plane of its azimuth. `slope` is its pitch along the way.
  template <class Slope>
  static std::vector<V3> arc(const V3& foot, double a, double length, int steps, double sway, Slope slope);
  // Old fronds bend sharply at the foot and then lie along the stem.
  std::vector<V3> hang(double a, double length, double top, double flare, int steps);
  Limb rod(std::vector<V3> line, double radius, int sides, double end, const Colour& from, const Colour& to, int level = 1);
  void pinnae(const Limb& line, double a, double pairs, double length, double start, double light, bool is_dead);

  Grower& grow_;
  const Recipe& p_;
  const Row& form_;
  const Limb& stem_;
  double a_, size_, reach_, stalk_;
};

Colour TreeFern::over(std::string_view colour, double k) const {
  const Colour a(colour), b(form_.text("wood"));
  Colour factor;
  for (int c = 0; c < 3; c++) factor[c] = std::min(1.0, k * a[c] / std::max(0.012, b[c]));
  return factor;
}

void TreeFern::darkenStem() {
  const Colour dark = over(form_.text("trunkColour"));
  Mesh& mesh = grow_.wood.batch.mesh;
  for (size_t i = 0; i < mesh.corners(); i++) {
    const V3 c = mesh.colour(i);
    mesh.setColour(i, {c.x * dark.r, c.y * dark.g, c.z * dark.b});
  }
}

template <class Slope>
std::vector<V3> TreeFern::arc(const V3& foot, double a, double length, int steps, double sway, Slope slope) {
  std::vector<V3> line{foot};
  const double x = std::cos(a), z = std::sin(a);
  double run = 0, rise = 0;
  for (int i = 1; i <= steps; i++) {
    const double t = double(i) / steps, pitch = slope((i - 0.5) / steps), drift = sway * length * t * t;
    run += std::cos(pitch) * length / steps;
    rise += std::sin(pitch) * length / steps;
    line.push_back({foot.x + x * run - z * drift, foot.y + rise, foot.z + z * run + x * drift});
  }
  return line;
}

std::vector<V3> TreeFern::hang(double a, double length, double top, double flare, int steps) {
  const V3 at = stem_.at(top);
  const double out = 0.84 * p_.radius * fernBole(p_.species, top);
  const V3 root{at.x + std::cos(a) * out, at.y, at.z + std::sin(a) * out};
  return arc(root, a, std::min(length, at.y * 0.96), steps, 0.05 * r(),
             [&](double t) { return -1.52 + flare + (1.45 - flare) * square(1 - std::min(1.0, 5.5 * t)) * 0.9 - 0.1 * t; });
}

Limb TreeFern::rod(std::vector<V3> line, double radius, int sides, double end, const Colour& from, const Colour& to, int level) {
  Batch& batch = grow_.wood.batch;
  const uint32_t start = batch.count, rows = uint32_t(line.size() - 1);
  const Limb limb = grow_.wood.rope(std::move(line), radius, sides, level, end);
  const uint32_t columns = (batch.count - start) / (rows + 1);
  for (uint32_t i = start; i < batch.count; i++) {
    const double t = double((i - start) / columns) / rows, shade = 0.85 + 0.15 * t;
    const Colour colour = from.lerp(to, t) * shade;
    batch.mesh.setColour(i, {colour.r, colour.g, colour.b});
  }
  return limb;
}

// They stay in two ranks that follow the bend of the midrib.
void TreeFern::pinnae(const Limb& line, double a, double pairs, double length, double start, double light, bool is_dead) {
  Foliage& leaves = grow_.leaves;
  const int count = p_.density ? std::max(2, int(rounded(pairs * p_.density))) : 0;
  const uint32_t first = leaves.batch.count;
  const double lx = -std::sin(a), lz = std::cos(a), low = form_.number("sweep.0"), high = form_.number("sweep.1");
  for (int k = 0; k < count; k++)
    for (const int side : {-1, 1}) {
      const double h = (k + 0.5 + 0.13 * side) / count, t = start + (0.996 - start) * h;
      const size_t m = std::min(line.size() - 2, size_t(t * double(line.size() - 1)));
      const V3 along = (line[m + 1] - line[m]).normalized();
      V3 normal{along.y * lz, along.z * lx - along.x * lz, -along.y * lx};
      if (normal.y < 0) normal = -normal;
      const double q = low + (high - low) * h * h;
      const double lean = is_dead ? -0.5 + 0.7 * j() : -form_.number("hang") - 0.1 + 0.12 * j();
      const V3 dir = (V3{lx * side * std::cos(q), 0, lz * side * std::cos(q)} + along * std::sin(q) + normal * lean).normalized();
      const V3 across = (along + dir * -along.dot(dir)).normalized();
      const double shape = form_.has("narrow") ? std::min(1.0, 0.22 + 2.3 * h) * std::pow(1 - std::pow(h, 3.4), 0.8)
                                               : std::min(1.0, 0.52 + 1.7 * h) * std::pow(1 - std::pow(h, 2.7), 0.75);
      // The bare foot of each hides below the midrib.
      const double size = reach_ * length * (0.05 + 0.95 * shape) * (1 + 0.07 * j());
      leaves.blade(line.at(t) + dir * (-0.035 * size), dir, across, size, line[0], light * (0.93 + 0.16 * h),
                   leaves.width * (is_dead ? 0.95 : 1), false);
    }
  // The third quarter of the picture is brown, and belongs to the dead ones. Their tint only shades it.
  Mesh& mesh = leaves.batch.mesh;
  if (is_dead || form_.has("dead"))
    for (size_t i = first; i < leaves.batch.count; i++) {
      float &u = mesh.uvs[2 * i], &v = mesh.uvs[2 * i + 1];
      v = std::fmod(v, 0.5f);
      if (!is_dead) continue;
      u = std::fmod(u, 0.5f);
      v += 0.5f;
      const double shade = 0.68 + 0.32 * std::abs(std::sin(double((i - first) / 6) * 1.7));
      mesh.setColour(i, {shade, shade, shade});
    }
}

void TreeFern::frond(double u) {
  const Node foot = stem_.at(0.965 + 0.033 * u);
  const auto mixed = [&](std::string_view old, std::string_view young, double n) {
    const double from = form_.number(old);
    return from + (form_.number(young) - from) * std::pow(u, n);
  };
  const double from = mixed("old.0", "young.0", form_.number("erect", 1.15)) + 0.08 * r() + 0.4 * (p_.lift - 0.5);
  const double to = mixed("old.1", "young.1", 1.4) + 0.12 * r() - 0.6 * (p_.droop - 0.3);
  const double length = reach_ * form_.number("frond") * (1 - 0.16 * std::pow(u, 3)) * (1 + 0.07 * r());
  const double bend = form_.number("bend");
  const Limb line = rod(arc(foot, a_, length, 22, 0.06 * r(), [&](double t) { return from + (to - from) * std::pow(t, bend); }),
                        stalk_, 7, 0.12, over(form_.text("tint.0")), over(form_.text("tint.1")));
  pinnae(line, a_, form_.number("pairs"), form_.number("pinna"), form_.number("bare"), 0.86 + 0.26 * u, false);
}

void TreeFern::deadFronds() {
  const int count = int(form_.number("dead"));
  const bool is_loose = form_.has("canes");
  for (int k = 0; k < count; k++) {
    const double a = a_ + k * 2.39996 + 0.3 * r(), q = (k + 0.5) / count;
    const double length = size_ * form_.number("deadLength") * (0.72 + 0.36 * std::abs(r()));
    const double flare = is_loose ? 0.22 * std::abs(r()) : 0.02 + 0.16 * q;
    const Limb line = rod(hang(a, length, 0.985 - 0.1 * q, flare, 10), stalk_ * 0.75, 4, 0.2, over(form_.text("dry"), 0.8),
                          over(form_.text("dry")), 2);
    pinnae(line, a, form_.number("pairs") * 0.74, form_.number("pinna") * 1.05, 0.08, 1, true);
  }
}

// Some keep only the bare midribs of their old fronds.
void TreeFern::ribs() {
  const int count = int(form_.number("ribs"));
  for (int k = 0; k < count; k++) {
    const double q = (k + 0.5) / count, tone = 0.6 + 0.6 * std::abs(r()), a = k * 2.39996 + 0.4 * r();
    const double length = size_ * form_.number("ribLength") * (0.62 + 0.45 * std::abs(r()));
    const double flare = -0.05 + 0.14 * std::abs(r()) * (1 - 0.4 * q);
    rod(hang(a, length, 0.99 - 0.16 * q, flare, 9), stalk_ * 0.42, 4, 0.25, over(form_.text("dry"), 0.8 * tone),
        over(form_.text("dry"), 1.25 * tone), 2);
  }
}

// Broken stalks point up around the stem.
void TreeFern::stubs() {
  const int count = int(form_.number("stubs"));
  const bool is_rough = form_.has("rough");
  const Colour from = over(form_.text("tint.0"), 1.15), to = over(is_rough ? "#6b4a30" : form_.text("tint.0"));
  for (int k = 0; k < count; k++) {
    const double q = (k + 0.5) / count, a = k * 2.39996 + 0.35 * r();
    const V3 at = stem_.at(is_rough ? 0.03 + 0.94 * q : 0.955 + 0.035 * q);
    const double wild = std::abs(r()), length = size_ * form_.number("stubLength") * (is_rough ? 0.55 + 0.6 * wild : 0.5 + wild);
    const V3 root{at.x + std::cos(a) * p_.radius * 0.72, at.y, at.z + std::sin(a) * p_.radius * 0.72};
    rod(arc(root, a, length, 2, 0, [&](double t) { return is_rough ? 1.12 + 0.35 * t : 0.7; }), stalk_ * (is_rough ? 0.72 : 1.05),
        is_rough ? 4 : 6, 0.6, from, to, is_rough ? 3 : 2);
  }
}

// Young fronds that are still rolled up.
void TreeFern::crooks() {
  constexpr double turns = 1.9;
  const int count = int(form_.number("koru.0"));
  const std::string_view skin = form_.text("koru.4");
  for (int k = 0; k < count; k++) {
    const double a = a_ + 1.2 + k * 2.2, high = size_ * form_.number("koru.1") * (0.8 + 0.25 * k);
    const double length = high + size_ * form_.number("koru.2") * turns * PI, split = high / length;
    const auto slope = [&](double t) {
      return 1.32 + (t < split ? 0.1 * (t / split) : 0.1 + turns * 2 * PI * (1 - std::sqrt(std::max(0.0, 1 - (t - split) / (1 - split)))));
    };
    rod(arc(stem_.at(0.997), a, length, 46, 0, slope), size_ * form_.number("koru.3"), 9, 0.42, over(skin), over(skin, 1.5));
  }
}

}  // namespace

void growTreeFern(Grower& grow, const std::vector<Limb>& stems, int i, double a) {
  const int order = i / int(stems.size());
  TreeFern fern(grow, stems[size_t(i) % stems.size()], a);
  if (!i) fern.darkenStem();
  fern.frond(clamp((order + 0.5) / (grow.p.branches / double(stems.size()))));
  if (order) return;
  fern.deadFronds();
  fern.ribs();
  fern.stubs();
  fern.crooks();
}

}  // namespace treegen
