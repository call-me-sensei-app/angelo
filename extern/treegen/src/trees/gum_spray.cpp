// Leafy shoots in the second quarter of the leaf picture: eucalypts, and other trees whose small blades sit close on
// their twigs. All blades are copies of the one in the first quarter, with its veins, wax and outline. Ported from
// plants/gum-spray.js, and `paintSprig` in giants-models.js.
#include <optional>

#include "pictures.hpp"

namespace treegen {

using std::abs, std::cos, std::hypot, std::max, std::min, std::pow, std::sin;

double gumSprayScale(const Recipe& p, const LeafProfile& profile) {
  if (profile.twigs) {
    if (p.leaf_form != "native") return 0;
    return profile.spray && profile.spray->span ? profile.spray->span : *profile.twigs;
  }
  // A graft borrows the blade, not the spacing of the donor's shoots.
  if (!profile.adultLength || profile.blade != p.species || p.leaf_form != "native") return 0;
  const double span = recipeOf(p.species).height / *profile.adultLength;
  // Broad blades need a longer branchlet. A handful of them on a short one looks like a single lobed leaf from afar.
  const double broad = clamp((profile.width.value_or(0) - 0.11) * 14);
  return min(6.0, max(1.8 + 1.4 * broad, (0.29 + 0.07 * broad) * std::sqrt(span)));
}

namespace {

// All coordinates are shares of the length of the shoot, with 0.42 on either side of its middle.
constexpr double span = 2 * spray_width;

struct Leaf {
  double x, y, dx, dy, bow = 0;
};
struct Stem {
  double x, y, dx, dy, thickness = 1;
};

// How the copies are shaded.
struct Style {
  std::optional<Colour> bark{};  // of the stems, in bytes. Without it they take the colour of the blade
  double light = 0.78;
  double shadow = 0.4;  // that a blade throws on those below it
};

class Stamp {
 public:
  Stamp(Canvas& canvas, Random& random, double width, double length, const Style& style)
      : canvas_(canvas), random_(random), width_(width), length_(length), style_(style) {
    for (int row = 0; row < side_; row++)
      for (size_t i = at(row, 0), end = i + size_t(side_); i < end; i++) {
        canvas.albedo[4 * i + 3] = 0;
        canvas.height[i] = 0;
      }
  }
  void stem(const Stem& stem);
  void blade(const Leaf& leaf);
  // The stalk of the blade is too thin to survive at this size.
  void leaf(const Leaf& leaf, double thickness) {
    stem({leaf.x, leaf.y, leaf.dx * 0.16, leaf.dy * 0.16, thickness});
    blade(leaf);
  }

 private:
  size_t at(int row, int column) const { return size_t(row) * canvas_.n + side_ + column; }
  int column(double u) const { return int(std::floor((0.5 + u / span) * side_)); }
  void shadeAround(const Leaf& leaf, double size, double radius);
  void blend(size_t to, double along, double across, double size, double radius, double shade);

  Canvas& canvas_;
  Random& random_;
  const int side_ = canvas_.n / 2;
  const double width_, length_;
  const Style style_;
};

void Stamp::stem(const Stem& s) {
  const double size = hypot(s.dx, s.dy), side = side_;
  if (!size) return;
  const double radius = max(0.6 / side, length_ * 0.018 * s.thickness);
  const bool has_bark = style_.bark.has_value();
  const int left = max(1, column(s.x + min(0.0, s.dx) - radius));
  const int right = min(side_ - 2, column(s.x + max(0.0, s.dx) + radius));
  const int low = max(has_bark ? 0 : 1, int(std::floor((s.y + min(0.0, s.dy) - radius) * side)));
  const int high = min(side_ - 2, int(std::ceil((s.y + max(0.0, s.dy) + radius) * side)));
  for (int row = low; row <= high; row++) {
    const double v = (row + 0.5) / side - s.y;
    for (int col = left; col <= right; col++) {
      const double u = ((col + 0.5) / side - 0.5) * span - s.x;
      const double along = (u * s.dx + v * s.dy) / (size * size);
      const double across = 0.5 + (u * s.dy - v * s.dx) / size / (2 * radius);
      if (along < 0 || along >= 1 || across < 0 || across >= 1) continue;
      // Wood tapers where it is wide enough to show it.
      if (has_bark && radius * (1 - 0.46 * along) > 0.6 / side && abs(across - 0.5) > 0.5 - 0.23 * along) continue;
      const size_t from = 4 * (size_t(along * side) * canvas_.n + size_t(across * side)), to = 4 * at(row, col);
      constexpr uint8_t wood[] = {230, 190, 0};
      for (size_t c = 0; c < 3; c++) {
        canvas_.albedo[to + c] = toByte(has_bark ? (*style_.bark)[int(c)] : canvas_.albedo[from + c] * 0.68);
        canvas_.orm[to + c] = has_bark ? wood[c] : canvas_.orm[from + c];
      }
      canvas_.albedo[to + 3] = 255;
      canvas_.height[to / 4] = 0.04f;
    }
  }
}

void Stamp::blade(const Leaf& leaf) {
  const auto& [x, y, dx, dy, bow] = leaf;
  const double size = hypot(dx, dy), side = side_;
  if (!size) return;
  const double radius = size * width_, sag = abs(bow) * size, shade = style_.light + 0.36 * random_();
  shadeAround(leaf, size, radius);
  const int left = max(1, column(x + min(0.0, dx) - radius - sag));
  const int right = min(side_ - 2, column(x + max(0.0, dx) + radius + sag));
  const int low = max(1, int(std::floor((y + min(0.0, dy) - radius - sag) * side)));
  const int high = min(side_ - 2, int(std::ceil((y + max(0.0, dy) + radius + sag) * side)));
  for (int row = low; row <= high; row++) {
    const double v = (row + 0.5) / side - y;
    for (int col = left; col <= right; col++) {
      const double u = ((col + 0.5) / side - 0.5) * span - x;
      const double along = (u * dx + v * dy) / (size * size);
      const double across = 0.5 + ((u * dy - v * dx) / size - bow * size * 4 * along * (1 - along)) / (2 * radius);
      if (along < 0 || along >= 1 || across < 0 || across >= 1) continue;
      blend(at(row, col), along, across, size, radius, shade);
    }
  }
}

// Each blade throws a narrow shadow on the ones below it. Without it two blades of one colour would merge into a lobed
// one.
void Stamp::shadeAround(const Leaf& leaf, double size, double radius) {
  const auto& [x, y, dx, dy, bow] = leaf;
  const double side = side_, rim = max(1.5 / side, radius * 0.42), reach = radius + rim + abs(bow) * size;
  const int left = max(1, column(x + min(0.0, dx) - reach)), right = min(side_ - 2, column(x + max(0.0, dx) + reach));
  const int low = max(1, int(std::floor((y + min(0.0, dy) - reach) * side)));
  const int high = min(side_ - 2, int(std::ceil((y + max(0.0, dy) + reach) * side)));
  for (int row = low; row <= high; row++) {
    const double v = (row + 0.5) / side - y;
    for (int col = left; col <= right; col++) {
      uint8_t* texel = &canvas_.albedo[4 * at(row, col)];
      if (!texel[3]) continue;
      const double u = ((col + 0.5) / side - 0.5) * span - x;
      const double along = (u * dx + v * dy) / (size * size);
      if (along < 0.12 || along > 1.04) continue;
      const double t = min(1.0, along);
      const double across = abs((u * dy - v * dx) / size - bow * size * 4 * t * (1 - t));
      const double edge = radius * 0.92 * pow(sin(PI * min(1.0, 0.06 + 0.94 * t)), 0.8);
      const double dim = 1 - style_.shadow * max(0.0, 1 - max(0.0, across - edge) / rim);
      for (int c = 0; c < 3; c++) texel[c] = toByte(texel[c] * dim);
    }
  }
}

// The average of the blade over a texel, so that a small leaf keeps a smooth margin. A single sample leaves steps that
// look like teeth.
void Stamp::blend(size_t to, double along, double across, double size, double radius, double shade) {
  constexpr double taps[] = {-0.33, 0, 0.33};
  const double side = side_;
  double colour[3] = {}, surface[3] = {}, cover = 0, rise = 0;
  for (const double v : taps) {
    const int row = int(clamp(std::floor((along + v / (size * side)) * side), 0, side - 1));
    for (const double u : taps) {
      const int col = int(clamp(std::floor((across + u * span / (2 * radius * side)) * side), 0, side - 1));
      const size_t from = size_t(row) * canvas_.n + size_t(col);
      const int alpha = canvas_.albedo[4 * from + 3];
      if (!alpha) continue;
      cover += alpha;
      rise += double(canvas_.height[from]) * alpha;
      for (size_t c = 0; c < 3; c++) {
        colour[c] += canvas_.albedo[4 * from + c] * alpha;
        surface[c] += canvas_.orm[4 * from + c] * alpha;
      }
    }
  }
  if (!cover) return;
  uint8_t *texel = &canvas_.albedo[4 * to], *orm = &canvas_.orm[4 * to];
  const double alpha = cover / 9, over = texel[3] ? min(1.0, alpha / 255) : 1;
  for (int c = 0; c < 3; c++) {
    texel[c] = toByte(texel[c] + (colour[c] / cover * shade - texel[c]) * over);
    orm[c] = toByte(orm[c] + (surface[c] / cover - orm[c]) * over);
  }
  texel[3] = toByte(max<double>(texel[3], alpha));
  canvas_.height[to] = float(rise / cover * length_);
}

int sign(double x) { return (x > 0) - (x < 0); }

// --- Shoots of eucalypts --------------------------------------------------------

// Grown leaves dangle almost parallel from a few wiry twigs, with sky between them. Blades that fan out from the shoot
// and overlap at their feet would fuse into one lobed outline like that of a maple.
class HangingBranchlet {
 public:
  HangingBranchlet(double width, double length, Random& random)
      : length_(length), wide_(max(0.1, width)), broad_(clamp((width - 0.11) * 14)), random_(random) {}
  void grow();

  std::vector<Stem> stems;
  std::vector<Leaf> leaves;

 private:
  // A twig with a kink in its middle.
  struct Twig {
    double x, y, dx, dy, kink;
    std::array<double, 2> at(double t) const {
      return t < 0.5 ? std::array{x + 2 * t * (dx * 0.52 + kink), y + dy * t}
                     : std::array{x + dx * 0.52 + kink + (2 * t - 1) * (dx * 0.48 - kink), y + dy * t};
    }
  };
  struct Site {
    double x, y;
    int side;
    double drift;
  };
  Twig twig(double x, double y, double dx, double dy);
  void hang(const Site& site);

  const double length_, wide_, broad_;
  Random& random_;
  std::vector<std::array<double, 2>> points_;  // along the blades so far
};

HangingBranchlet::Twig HangingBranchlet::twig(double x, double y, double dx, double dy) {
  const double kink = (random_() - 0.5) * 0.16 * hypot(dx, dy);
  stems.push_back({x, y, dx * 0.52 + kink, dy * 0.5});
  stems.push_back({x + dx * 0.52 + kink, y + dy * 0.5, dx * 0.48 - kink, dy * 0.5});
  return {x, y, dx, dy, kink};
}

void HangingBranchlet::grow() {
  const double total = max(7.0, min(64.0, rounded((0.27 - 0.09 * broad_) / (length_ * length_ * wide_))));
  const double fan = 1 - 0.42 * broad_, top = 1 - length_ * 0.92, lean = (random_() - 0.5) * 0.16;
  struct Line {
    Twig twig;
    double size, dx;
  };
  std::vector<Line> lines{{twig(0, 0, lean, top), top, lean}};
  const int forks = int(max(2.0, rounded(1 + 0.8 / length_)));
  const int first = random_() < 0.5 ? 1 : -1;
  double sum = top;
  for (int i = 0; i < forks; i++) {
    const double t = 0.04 + 0.62 * (i + 0.7 * random_()) / forks;
    const auto [x, y] = lines[0].twig.at(t);
    const double dx = (i % 2 ? -first : first) * fan * (spray_width - length_ * 0.2) * (0.62 + 0.32 * random_()) *
                      (1 - 0.3 * t);
    const double dy = min(top - y, abs(dx) * (0.3 + 0.62 * random_()));
    lines.push_back({twig(x, y, dx, dy), hypot(dx, dy), dx});
    sum += lines.back().size;
  }
  std::vector<Site> sites;
  for (size_t k = 0; k < lines.size(); k++) {
    const Line& line = lines[k];
    const int count = int(max(2.0, rounded(total * line.size / sum)));
    for (int i = 0; i < count; i++) {
      const double t = i ? 1 - 0.9 * (i - 0.25 + 0.5 * random_()) / count : 1;
      const auto [x, y] = line.twig.at(t);
      sites.push_back({x, y, i ? i % 2 ? 1 : -1 : 0, k ? sign(line.dx) * 0.1 : 0});
    }
  }
  for (const Site& site : sites) hang(site);
}

// The outer nodes come first. Each blade takes the clearest of a few directions, so that neighbours stay apart.
void HangingBranchlet::hang(const Site& site) {
  const auto& [x, y, side, drift] = site;
  Leaf best{};
  std::array<std::array<double, 2>, 4> best_points{};
  double least = INFINITY;
  for (int i = 0; i < 9; i++) {
    const double angle = drift + (side ? side * (0.62 * random_() - 0.06) : (random_() - 0.5) * 0.3);
    const double size = length_ * (0.74 + 0.27 * random_()), dx = size * sin(angle), dy = size * cos(angle);
    if (abs(x + dx) + size * wide_ * 0.6 > spray_width || y + dy > 0.995) continue;
    const double bow = -(angle < 0 ? -1 : 1) * (0.04 + 0.09 * random_());
    constexpr double samples[] = {0.24, 0.45, 0.66, 0.88};
    std::array<std::array<double, 2>, 4> points;
    double cost = 0;
    for (size_t k = 0; k < 4; k++) {
      const double t = samples[k], b = bow * 4 * t * (1 - t);
      points[k] = {x + dx * t + dy * b, y + dy * t - dx * b};
      for (const auto& other : points_)
        cost += square(max(0.0, 1 - hypot(points[k][0] - other[0], points[k][1] - other[1]) / (size * wide_ * 1.9)));
    }
    if (cost >= least) continue;
    least = cost;
    best = {x, y, dx, dy, bow};
    best_points = points;
  }
  if (least > 3.4) return;
  leaves.push_back(best);
  points_.insert(points_.end(), best_points.begin(), best_points.end());
}

// --- Leafy twigs ----------------------------------------------------------------

// Narrow leaves stand clear of every twig of a paperbark, with daylight between them. Closer together they would merge
// into a flat frond.
void paintBrush(Stamp& stamp, double length, Random& random) {
  const double tip = 1 - length * 0.9, lean = (random() - 0.5) * 0.12;
  std::vector<Stem> shoots{{0, 0, lean, tip, 1.1}};
  const int first = random() < 0.5 ? 1 : -1;
  for (int i = 0; i < 3; i++) {
    const double t = 0.06 + 0.2 * (i + 0.5 * random());
    const double dx = (i % 2 ? first : -first) * (spray_width - length * 0.62) * (0.72 + 0.28 * random());
    const double dy = min(tip * (1 - t), abs(dx) * (1.25 + 0.5 * random()));
    shoots.push_back({lean * t, tip * t, dx, dy, 1.1});
  }
  for (const Stem& shoot : shoots) stamp.stem(shoot);
  for (size_t k = 0; k < shoots.size(); k++) {
    const auto& [x, y, dx, dy, thickness] = shoots[k];
    const double heading = std::atan2(dx, dy);
    const int leaves = int(rounded(hypot(dx, dy) / (length * 0.21)));
    for (int i = k ? 2 : 1; i <= leaves; i++) {
      const double t = double(i) / leaves;
      const int side = i == leaves ? 0 : i % 2 ? 1 : -1;
      const double angle = heading + side * (0.86 - 0.34 * t + 0.34 * (random() - 0.5));
      const double size = length * (0.74 + 0.26 * random());
      const Leaf leaf{x + dx * t, y + dy * t, size * sin(angle), size * cos(angle), 0.05 * side};
      if (abs(leaf.x + leaf.dx) > spray_width - 0.01 || leaf.y + leaf.dy > 0.99) continue;
      stamp.leaf(leaf, 0.8);
    }
  }
}

// Broad blades need air between them, or the twig looks like one lobed leaf. Short side shoots alternate, each with a
// blade at its end and one or two pairs.
void paintTwig(Stamp& stamp, double width, double length, Random& random) {
  const double tip = 1 - length, lean = (random() - 0.5) * 0.12;
  stamp.stem({0, 0, lean, tip});
  stamp.leaf({lean, tip, -lean, length}, 0.7);
  const double slim = min(1.0, 0.3 / max(0.05, width));
  const int nodes = int(rounded(1.15 * pow(slim, 0.45) / length));
  std::vector<Leaf> leaves;
  for (int j = 0; j < nodes; j++) {
    const double t = (j + 0.25 + 0.5 * random()) / nodes, x = lean * t, y = tip * t;
    const double reach =
        max(length * 0.35, (spray_width - length * 0.86) * (1 - 0.72 * t) * (0.72 + 0.28 * random()));
    const double dx = (j % 2 ? 1 : -1) * reach, dy = min(tip - y, reach * (0.55 + 0.5 * random()));
    stamp.stem({x, y, dx, dy});
    const int sites = int(max(1.0, rounded(hypot(dx, dy) * (1.5 + slim * 0.8) / length)));
    for (int k = 0; k <= sites; k++) {
      const double a = (k + 0.35) / (sites + 0.35);
      const double turn = k == sites ? 0 : (k % 2 ? 1 : -1) * (0.75 + 0.35 * random());
      const double angle = std::atan2(dx, dy) + turn, size = length * (0.74 + 0.24 * random());
      leaves.push_back({x + dx * a, y + dy * a, size * sin(angle), size * cos(angle)});
    }
  }
  const double room = spray_width - 0.004 - length * width * 0.6;
  for (Leaf& leaf : leaves) {
    leaf.dx -= sign(leaf.dx) * max(0.0, abs(leaf.x + leaf.dx) - room);
    leaf.dy = min(leaf.dy, 0.985 - leaf.y);
    stamp.leaf(leaf, 0.7);
  }
}

// --- Flat sprays ----------------------------------------------------------------

// Beeches, rātā and others of New Zealand carry many small blades in one plane.
class FlatSpray {
 public:
  FlatSpray(Stamp& stamp, const LeafProfile& profile, double length, Random& random)
      : stamp_(stamp), spray_(*profile.spray), width_(profile.width.value_or(0)), length_(length), random_(random) {}
  void paint(double foot);

 private:
  double jitter() { return 2 * random_() - 1; }
  void place(double x, double y, double angle, double size);
  // Two ranks of blades along an axis.
  void row(double x, double y, double dx, double dy, double from);
  void whorl(double x, double y, double heading, int count, double size);
  void whorls();
  void ranks();

  static constexpr double room = 0.415;
  Stamp& stamp_;
  const Spray& spray_;
  const double width_, length_;
  Random& random_;
  double lean_ = 0, tip_ = 0;
  std::vector<Stem> stems_;
  std::vector<Leaf> leaves_;
};

// A blade that would leave the card is shortened, or left out.
void FlatSpray::place(double x, double y, double angle, double size) {
  const double dx = size * sin(angle), dy = size * cos(angle);
  const double over = abs(x + dx) + 0.6 * width_ * size * abs(cos(angle)) - room;
  const double k = over > 0 ? max(0.35, 1 - over / max(0.001, abs(dx))) : 1;
  if (y + dy * k > 0.985 || y + dy * k < 0.005) return;
  leaves_.push_back({x, y, dx * k, dy * k});
}

void FlatSpray::row(double x, double y, double dx, double dy, double from) {
  const double heading = std::atan2(dx, dy);
  const double pitch = length_ * spray_.gap * (spray_.opposite ? 1.7 : 1);
  const int sites = int(max(1.0, rounded(hypot(dx, dy) * (1 - from) / pitch)));
  for (int k = 0; k < sites; k++) {
    const double t = from + (1 - from) * (k + 0.35) / sites;
    const auto put = [&](int side) {
      const double angle = heading + side * (spray_.turn + 0.2 * jitter()) * (1 - 0.25 * t);
      place(x + dx * t, y + dy * t, angle, length_ * (0.78 + 0.22 * random_()) * (1 - 0.14 * t));
    };
    if (spray_.opposite) {
      put(-1);
      put(1);
    } else {
      put(k % 2 ? 1 : -1);
    }
  }
  const double angle = heading + 0.12 * jitter();
  place(x + dx, y + dy, angle, length_ * (0.82 + 0.16 * random_()));
}

void FlatSpray::whorl(double x, double y, double heading, int count, double size) {
  for (int k = 0; k < count; k++) {
    const double t = 2.0 * k / (count - 1) - 1, angle = heading + 1.25 * t + 0.16 * jitter();
    place(x, y, angle, size * (1 - 0.2 * abs(t)) * (0.88 + 0.2 * random_()));
  }
}

// Mountain toatoa crowds its blades around the end of each short shoot.
void FlatSpray::whorls() {
  for (int i = 0; i < spray_.forks; i++) {
    const double t = 0.1 + 0.72 * (i + 0.4 * random_()) / spray_.forks, x = lean_ * t, y = tip_ * t;
    const int side = i % 2 ? 1 : -1;
    const double reach = (room - length_ * 0.72) * (1 - 0.45 * t) * (0.8 + 0.2 * random_());
    const double dy = min(tip_ - y, reach * (0.75 + 0.35 * random_()));
    stems_.push_back({x, y, side * reach, dy, spray_.thick});
    whorl(x + side * reach, y + dy, side * 0.62, 5, length_);
    whorl(x + side * reach * 0.5, y + dy * 0.5, side * 0.5, 2, length_ * 0.82);
  }
  whorl(lean_, tip_, 0, 6, length_);
}

void FlatSpray::ranks() {
  for (int i = 0; i < spray_.forks; i++) {
    const double t = 0.03 + 0.86 * (i + 0.3 * random_()) / spray_.forks, x = lean_ * t, y = tip_ * t;
    const double bend = spray_.angle * (1 - 0.28 * t) + 0.09 * jitter();
    const double wide = (room - length_ * 0.5) * min(1.0, 0.72 + 1.6 * t) * pow(1 - pow(t, 1.7), 0.8);
    const double reach = max(length_ * 0.5, wide * (0.84 + 0.18 * random_()));
    const double dx = (i % 2 ? 1 : -1) * reach * sin(bend) * 1.16;
    const double dy = min(max(0.0, tip_ - y), reach * cos(bend) + reach * spray_.rise);
    for (const int side : {1, -1}) {
      if (side < 0 && !spray_.opposite) break;
      stems_.push_back({x, y, side * dx, dy, spray_.thick});
      row(x, y, side * dx, dy, 0.12);
    }
  }
  row(0, 0, lean_, tip_, 0.3);
}

void FlatSpray::paint(double foot) {
  const bool has_whorls = spray_.style == "whorl";
  lean_ = 0.05 * jitter();
  tip_ = 1 - length_ * (has_whorls ? 0.75 : 0.9);
  stems_.push_back({0, foot, lean_, tip_ - foot, 1.5 * spray_.thick});
  if (has_whorls) whorls();
  else ranks();
  for (const Stem& stem : stems_) stamp_.stem(stem);
  // From the back to the tip, so that younger blades lie on top.
  std::ranges::stable_sort(leaves_, {}, [](const Leaf& leaf) { return leaf.y + leaf.dy; });
  for (const Leaf& leaf : leaves_) stamp_.leaf(leaf, 0.7 * spray_.thick);
}

// The bytes of a colour such as #4e752d.
Colour bytesOf(std::string_view hex) { return Colour(hex).toSrgb() * 255; }

}  // namespace

void paintGumSpray(Canvas& canvas, const Recipe& p, const LeafProfile& profile) {
  const double scale = gumSprayScale(p, profile);
  if (!scale) return;
  Random random(p.seed + 419);
  const double width = profile.width.value_or(0);
  if (profile.spray) {
    const double length = 1 / *profile.twigs;
    Style style;
    if (!profile.spray->twig.empty()) style.bark = bytesOf(profile.spray->twig);
    Stamp stamp(canvas, random, width, length, style);
    // The first row of texels stays empty.
    return FlatSpray(stamp, profile, length, random).paint(2.0 / canvas.n);
  }
  const double length = 1 / scale;
  if (profile.twigs) {
    Stamp stamp(canvas, random, width, length, {});
    if (profile.brush) paintBrush(stamp, length, random);
    else paintTwig(stamp, width, length, random);
    return;
  }
  Stamp stamp(canvas, random, width, length, {.light = 0.84, .shadow = 0.55});
  HangingBranchlet branchlet(width, length, random);
  branchlet.grow();
  for (const Stem& stem : branchlet.stems) stamp.stem(stem);
  // The stalk of the blade is too thin to survive at this size.
  for (const Leaf& leaf : branchlet.leaves) stamp.stem({leaf.x, leaf.y, leaf.dx * 0.17, leaf.dy * 0.17, 0.5});
  for (const Leaf& leaf : branchlet.leaves) stamp.blade(leaf);
}

}  // namespace treegen
