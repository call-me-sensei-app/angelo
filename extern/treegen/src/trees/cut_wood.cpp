#include "cut_wood.hpp"

#include <algorithm>
#include <numeric>

#include "../bands.hpp"
#include "../table.hpp"

namespace treegen {

using std::abs, std::atan2, std::cos, std::exp, std::max, std::min, std::pow, std::sin, std::sqrt;

namespace {

// The outline of an end touches this circle. The rest of its square is bark, so that smaller copies of the picture
// never bring the wood of a neighbour to the edge.
constexpr double cut_reach = 0.47;

// The trunk fills most of the picture when it is cut. Branches share the rest, or a quarter each without one.
std::vector<CutTile> cutTiles(bool has_trunk) {
  std::vector<CutTile> tiles;
  if (!has_trunk) {
    for (int i = 0; i < 4; i++) tiles.push_back({(i % 2) / 2.0, (i / 2) / 2.0, 0.5, false, i % 2 == 1});
    return tiles;
  }
  tiles.push_back({0, 0, 0.75, true, true});
  constexpr int places[][2] = {{3, 0}, {3, 1}, {3, 2}, {3, 3}, {2, 3}, {1, 3}, {0, 3}};
  for (const auto& [x, y] : places) tiles.push_back({x / 4.0, y / 4.0, 0.25, false, tiles.size() % 2 == 0});
  return tiles;
}

using Rgb = std::array<double, 3>;  // sRGB, from 0 to 255
Rgb rgb(std::string_view colour) {
  const Colour c = Colour(colour).toSrgb();
  return {c.r * 255, c.g * 255, c.b * 255};
}
Rgb mixed(const Rgb& a, const Rgb& b, double k) { return {mix(a[0], b[0], k), mix(a[1], b[1], k), mix(a[2], b[2], k)}; }

struct Timber {
  Rgb heart, sap;      // the old wood in the middle, and the young wood around it
  double share;        // of the radius that has turned to heartwood
  double late;         // how clearly the late wood closes each year
  double pores, rays;  // and the light rays between them
  bool has_strands;    // palms, tree ferns and dragon trees have dark strands instead of rings
};

Timber timberOf(std::string_view species) {
  const Row& kind = tables::timber_of(species);
  const Row& row = tables::timbers(kind ? kind.text("value") : "plain");
  return {rgb(row.text("heart")), rgb(row.text("sap")), row.number("share"), row.number("late"),
          row.number("pores"),    row.number("rays"),   row.has("strands")};
}

// What befell the wood, and how much of it: from 0 to 1.
struct Look {
  double age, char_coal;
  bool has_moss, has_snow;
};

// --- Years ------------------------------------------------------------------------

// The growth of all years from the pith outwards. Early years are wide, while droughts and crowding leave runs of
// narrow ones. The bands are averaged over one texel, so that tight rings fade into a tone and never flicker.
class YearRings {
 public:
  YearRings(Random& random, int years, double radius);

  static constexpr int n = 8192;
  std::vector<float> late, pore;
  std::vector<uint8_t> year;

 private:
  static std::vector<float> blurred(const std::vector<float>& source, int span);
};

YearRings::YearRings(Random& random, int years, double radius) : late(n), pore(n), year(n) {
  std::vector<double> widths;
  double slow = random(), total = 0;
  for (int i = 0; i < years; i++) {
    slow = mix(slow, random(), 0.38);
    double width = (1.3 - 0.68 * i / years) * (0.42 + 1.05 * slow);
    width *= 0.72 + 0.56 * random();
    if (random() < 0.08) width *= 0.42;
    widths.push_back(width);
    total += width;
  }
  double start = 0;
  for (int i = 0; i < years; i++) {
    const double width = widths[size_t(i)] / total, strength = 0.62 + 0.5 * random(), share = 0.4 + 0.25 * random();
    const int from = int(rounded(start * n)), to = i == years - 1 ? n : int(rounded((start + width) * n));
    for (int k = from; k < to; k++) {
      const double f = double(k - from) / max(1, to - from);
      late[size_t(k)] = float(strength * pow(clamp((f - share) / (1 - share)), 1.7));
      pore[size_t(k)] = f < 0.26 ? float(strength * sin(PI * f / 0.26)) : 0;
      year[size_t(k)] = uint8_t(i);
    }
    start += width;
  }
  const int span = max(1, int(rounded(0.62 * n / radius)));
  late = blurred(late, span);
  pore = blurred(pore, span);
}

std::vector<float> YearRings::blurred(const std::vector<float>& source, int span) {
  std::vector<float> to(source.size());
  double sum = 0;
  int count = 0;
  for (int k = -span; k < n; k++) {
    if (k + span < n) {
      sum += source[size_t(k + span)];
      count++;
    }
    if (k - span - 1 >= 0) {
      sum -= source[size_t(k - span - 1)];
      count--;
    }
    if (k >= 0) to[size_t(k)] = float(sum / count);
  }
  return to;
}

// --- Splits and strands -------------------------------------------------------------

// Calls work(u, v) for the texels around a spot.
template <class Work>
void around(double x, double y, double reach, int size, const Work& work) {
  for (int v = int(max(0.0, std::floor(y - reach))); v <= min(size - 1.0, y + reach); v++)
    for (int u = int(max(0.0, std::floor(x - reach))); u <= min(size - 1.0, x + reach); u++) work(u, v);
}

// Splits from drying run along the rays: short ones open from the bark inwards, the main ones from the pith.
std::vector<float> dryingSplits(Random& random, const Noise& noise, int size, double radius,
                                const std::array<double, 2>& pith, double age, bool is_trunk) {
  std::vector<float> gap(size_t(size) * size_t(size));
  const double centre = size / 2.0;
  const int main = 1 + (random() < 0.5) + int(rounded(age * 1.6));
  const int small = int(rounded((is_trunk ? 8 : 3) + (is_trunk ? 30 : 11) * age * (0.6 + 0.4 * random())));
  const double turn = random() * 2 * PI;
  for (int i = 0; i < main + small; i++) {
    const bool is_inner = i < main;
    const double angle = turn + (is_inner ? i * 2 * PI / main + 0.9 * (random() - 0.5) : random() * 2 * PI);
    const double from = is_inner ? 0 : 1 - (0.05 + (0.1 + 0.5 * age) * pow(random(), 1.8));
    const double to = is_inner ? 0.22 + (0.28 + 0.42 * age) * random() : 0.985;
    const double width = radius * (is_inner ? 0.0035 + 0.0065 * age : 0.0022 + 0.0048 * age) * (0.5 + random());
    const double lane = (i + 0.5) / 64, bend = 0.1 * (random() - 0.5);
    const double steps = rounded((to - from) * radius * 1.7);
    for (int k = 0; k <= steps; k++) {
      const double t = k / steps, r = mix(from, to, t);
      // A split follows one ray, then steps across to the next.
      const double drift = 0.034 * (noise.noise(r, lane, 9, 64) - 0.5) + 0.012 * (noise.noise(r, lane, 41, 64) - 0.5);
      const double a = angle + bend * t + drift / max(0.12, r), across = sin(a), along = cos(a);
      const double x = centre + radius * (pith[0] * (1 - r) + r * along),
                   y = centre + radius * (pith[1] * (1 - r) + r * across);
      const double open = is_inner ? pow(sin(PI * (0.14 + 0.86 * t)), 0.7) : pow(t, 0.6);
      const double half = width * open * (0.55 + 0.9 * noise.noise(r, lane + 0.37, 23, 64));
      around(x, y, std::ceil(half + 1), size, [&](int u, int v) {
        const double dx = u + 0.5 - x, dy = v + 0.5 - y;
        if (abs(dx * along + dy * across) > 1) return;
        float& here = gap[size_t(v) * size_t(size) + size_t(u)];
        here = max(here, float(clamp(half - abs(dx * across - dy * along) + 0.5) * min(1.0, 0.4 + 0.75 * half)));
      });
    }
  }
  return gap;
}

// The ends of the strands in a palm: dark dots, at random but closer towards the rind.
std::vector<float> strandEnds(Random& random, int size, double radius) {
  std::vector<float> dots(size_t(size) * size_t(size));
  for (int i = 0; i < 2300; i++) {
    const double r = 0.96 * pow(random(), 0.36), a = random() * 2 * PI;
    const double x = size / 2.0 + radius * r * cos(a), y = size / 2.0 + radius * r * sin(a);
    const double dot = max(0.55, radius * (0.0052 + 0.005 * random()) * (1.2 - 0.4 * r)),
                 shade = 0.55 + 0.45 * random();
    around(x, y, std::ceil(dot + 1), size, [&](int u, int v) {
      float& here = dots[size_t(v) * size_t(size) + size_t(u)];
      here = max(here, float(shade * clamp(dot - std::hypot(u + 0.5 - x, v + 0.5 - y) + 0.5)));
    });
  }
  return dots;
}

// --- One end ----------------------------------------------------------------------

class EndPainter {
 public:
  EndPainter(Canvas& canvas, const Recipe& recipe, const CutTile& tile, int index, const Timber& timber,
             const Look& look);
  void paint();

 private:
  // A texel while it is painted.
  struct Texel {
    Rgb colour{};
    double lift = 0.5, rough = 0.95, shade = 1;
  };
  // Where it lies: from -1 to 1 across the end, and the grain there.
  struct Spot {
    double x, y, r, u, v, around, fine, coarse, blotch, rim, band;
  };
  void paintRow(int v);
  void write(int u, int v, const Texel& texel);
  void timber(const Spot& at, size_t texel, Texel& to) const;
  void weather(const Spot& at, double q, double turn, double streak, Texel& to) const;
  void rind(const Spot& at, double skin, Texel& to) const;
  void burn(const Spot& at, Texel& to) const;
  void overgrow(const Spot& at, Texel& to) const;
  void snow(const Spot& at, Texel& to) const;

  static constexpr int angles_ = 2048;
  Canvas& canvas_;
  const Timber& timber_;
  const Look& look_;
  bool is_trunk_, has_snow_;
  int size_, left_, top_;
  Random random_;
  Noise noise_;
  double radius_;
  std::array<double, 2> pith_;
  double inside_;
  std::optional<YearRings> rings_;
  std::vector<float> dots_, gap_;
  double share_, rind_, edge_, saw_, arc_;
  std::vector<float> bands_, fronts_;  // noise that only depends on the angle
  Rgb bark_, inner_bark_;
};

EndPainter::EndPainter(Canvas& canvas, const Recipe& p, const CutTile& tile, int index, const Timber& timber,
                       const Look& look)
    : canvas_(canvas),
      timber_(timber),
      look_(look),
      is_trunk_(tile.is_trunk),
      has_snow_(look.has_snow && tile.is_level),
      size_(int(rounded(tile.size * canvas.n))),
      left_(int(rounded(tile.x * canvas.n))),
      top_(int(rounded(tile.y * canvas.n))),
      random_(p.seed + 6173 + 331 * index),
      noise_(p.seed + 419 + 97 * index),
      radius_(size_ * cut_reach),
      rind_(timber.has_strands ? 0.045
            : is_trunk_        ? 0.052
                               : 0.082),
      edge_(is_trunk_ ? 0.0035 : 0.007),
      bands_(angles_),
      fronts_(angles_) {
  const double a = random_() * 2 * PI, d = (is_trunk_ ? 0.1 : 0.15) * (0.3 + 0.7 * random_());
  pith_ = {d * cos(a), d * sin(a)};
  inside_ = 1 - pith_[0] * pith_[0] - pith_[1] * pith_[1];
  const int years = is_trunk_ ? 46 + int(rounded(16 * random_())) : 11 + int(rounded(9 * random_()));
  rings_.emplace(random_, years, radius_);
  if (timber.has_strands)
    dots_ = strandEnds(random_, size_, radius_);
  else
    gap_ = dryingSplits(random_, noise_, size_, radius_, pith_, max(look.age, 0.9 * look.char_coal), is_trunk_);
  share_ = timber.share * (is_trunk_ ? 1 : 0.86) * (0.94 + 0.12 * random_());
  saw_ = random_() * PI;
  arc_ = 0.12 + 0.2 * random_();
  for (int i = 0; i < angles_; i++) {
    const double turn = (i + 0.5) / angles_;
    bands_[size_t(i)] = float(0.5 + 0.55 * (noise_.noise(turn, 0.13, 11, 7) - 0.5) +
                              0.5 * (noise_.noise(turn, 0.61, 53, 7) - 0.5) - 0.5);
    fronts_[size_t(i)] = float(noise_.noise(turn, 0.3, 9, 5) - 0.5);
  }
  bark_ = rgb(p.bark);
  if (!is_trunk_) bark_ = mixed(bark_, rgb(p.young_bark), 0.25);
  for (double& c : bark_) c *= 0.82;
  inner_bark_ = mixed({150, 98, 62}, bark_, 0.35);
}

void EndPainter::write(int u, int v, const Texel& texel) {
  const size_t at = size_t(top_ + v) * size_t(canvas_.n) + size_t(left_ + u);
  uint8_t *albedo = &canvas_.albedo[4 * at], *orm = &canvas_.orm[4 * at];
  for (size_t c = 0; c < 3; c++) albedo[c] = toByte(texel.colour[c]);
  albedo[3] = 255;
  orm[0] = toByte(255 * clamp(texel.shade));
  orm[1] = toByte(255 * clamp(texel.rough));
  orm[2] = 0;
  orm[3] = toByte(255 * clamp(texel.lift));
  canvas_.height[at] = float(texel.lift);
}

// Rings centre on the pith, but take on the outline of the stem.
void EndPainter::timber(const Spot& at, size_t texel, Texel& to) const {
  const Timber& wood = timber_;
  const double dx = at.x / at.rim - pith_[0], dy = at.y / at.rim - pith_[1], lean = dx * pith_[0] + dy * pith_[1];
  const double away = (lean + sqrt(lean * lean + inside_ * (dx * dx + dy * dy))) / inside_,
               turn = atan2(dy, dx) / (2 * PI) + 0.5;
  const double wave =
      0.022 * (noise_.noise(turn, away * 0.5, 7, 5) - 0.5) + 0.011 * (noise_.noise(turn, away, 23, 9) - 0.5);
  const double q = clamp(away + wave * min(1.0, away * 4));
  const size_t k = size_t(min(rings_->n - 1.0, std::floor(q * rings_->n)));
  const double streak = noise_.noise(turn, (rings_->year[k] + 0.5) / 64, 19, 64);
  const double front_noise = fronts_[size_t(std::floor(turn * angles_)) % angles_];
  const double old =
      wood.has_strands ? 1 - pow(q, 1.6) : 1 - smoothstep(q + 0.09 * front_noise, share_ - 0.035, share_ + 0.025);
  // A darker line often marks the place where sapwood turns to heartwood.
  const double front = wood.has_strands || abs(q - share_) > 0.08 ? 0 : exp(-square((q - share_) / 0.028)) * 0.5 * old;
  const double tone = 1 + 0.09 * at.blotch + 0.07 * at.coarse + 0.075 * at.fine;
  double dark = 0;
  if (wood.has_strands) {
    dark = 0.8 * dots_[texel] + 0.16 * smoothstep(q, 0.72, 1);
    to.lift += 0.2 * dark;
  } else {
    const double late = rings_->late[k] * wood.late * (0.55 + 0.9 * streak);
    const double pores = rings_->pore[k] * wood.pores * (0.35 + 1.3 * pow(clamp(at.fine + 0.5), 1.6));
    const double rays =
        wood.rays * (noise_.noise(turn + 0.004 * sin(9 * q), 0.2 + 0.5 * q, 251, 4) - 0.46) * min(1.0, q * 3);
    dark = 0.5 * late + 0.36 * pores + front * 0.3 - 0.17 * rays;
    to.lift += (0.06 + 0.16 * look_.age) * late - 0.13 * pores + 0.03 * rays;
    // The pith is a small soft core, usually darker and a little sunken.
    const double core = q > 0.1 ? 0 : exp(-square(q / (is_trunk_ ? 0.011 : 0.03)));
    dark += 0.5 * core;
    to.lift -= 0.3 * core;
  }
  // The teeth of the saw leave shallow, slightly curved ridges. Fewer and softer ones fit across a branch.
  const int kerfs = is_trunk_ ? 167 : 59;
  const double along = at.x * cos(saw_) + at.y * sin(saw_), across = at.y * cos(saw_) - at.x * sin(saw_);
  const double pass = along + arc_ * across * across;
  const double teeth = noise_.noise(0.5 + pass * 0.31, 0.5 + across * 0.05, kerfs, 5) - 0.5;
  const double stroke = noise_.noise(0.5 + pass * 0.31, 0.5 + across * 0.03, int(rounded(0.22 * kerfs)), 3) - 0.5;
  const double fresh = (is_trunk_ ? 1 : 0.62) * (1 - 0.75 * look_.age),
               mark = 1 + (0.09 * teeth + 0.05 * stroke) * fresh;
  to.lift += (0.12 * teeth + 0.09 * stroke) * fresh + 0.05 * at.fine;
  constexpr Rgb darkness = {0.62, 0.8, 0.95};
  to.colour = mixed(wood.sap, wood.heart, old);
  for (size_t c = 0; c < 3; c++) to.colour[c] = to.colour[c] * tone * (1 - darkness[c] * dark) * mark;
  to.rough = 0.86 - 0.1 * dark + 0.05 * at.fine;
  weather(at, q, turn, streak, to);
  if (const double split = gap_.empty() ? 0 : gap_[texel]) {
    const double deep = 1 - 0.8 * split;
    to.colour = {to.colour[0] * deep, to.colour[1] * deep * (1 - 0.08 * split),
                 to.colour[2] * deep * (1 - 0.14 * split)};
    to.shade *= 1 - 0.6 * split;
    to.lift -= 0.42 * split;
  }
  // The last few millimetres below the bark are a shade darker.
  const double close = smoothstep(at.r / at.rim, 0.94, 1);
  to.colour = {to.colour[0] * (1 - 0.13 * close), to.colour[1] * (1 - 0.17 * close), to.colour[2] * (1 - 0.21 * close)};
}

// Bleaches the wood to silver, while mould darkens it in patches and the outer sapwood first.
void EndPainter::weather(const Spot& at, double q, double turn, double streak, Texel& to) const {
  const double age = look_.age;
  const double cloud = noise_.noise(at.u + 0.04 * at.coarse, at.v + 0.04 * at.fine, 13, 13) - 0.5;
  const double light = (0.3 * to.colour[0] + 0.59 * to.colour[1] + 0.11 * to.colour[2]) / 196;
  const double mould =
      age * smoothstep(0.52 * q * q + 0.42 * (streak - 0.5) + 0.75 * cloud + 0.5 * at.blotch + 0.2, 0.34, 0.8);
  const double bleach = clamp(pow(age, 0.75) * (0.86 + 0.4 * at.blotch + 0.35 * cloud)) * 0.86;
  // Checks as fine as hairs open all over a face that has stood in the sun.
  const double hair = age * smoothstep(noise_.noise(turn, 0.3 + 1.3 * q, 253, 9), 0.7, 0.9) * min(1.0, q * 4) * 0.42;
  constexpr Rgb grey = {156, 150, 141}, decay = {0.5, 0.48, 0.44};
  for (size_t c = 0; c < 3; c++)
    to.colour[c] = mix(to.colour[c], grey[c] * light, bleach) * (1 - decay[c] * mould) * (1 - hair);
  to.lift -= 0.24 * hair;
  to.rough = mix(to.rough, 0.95, age);
}

void EndPainter::rind(const Spot& at, double skin, Texel& to) const {
  const double q = clamp((at.r - at.rim) / at.band);
  const double crumb = noise_.noise(at.around, at.r, 197, 89) - 0.5,
               layer = noise_.noise(at.around, at.r * 1.7, 29, 151) - 0.5;
  const double chunk = noise_.noise(at.around, 0.4 + 0.3 * at.r, 67, 9);
  const double inner = timber_.has_strands ? 0 : 1 - smoothstep(q + 0.35 * (chunk - 0.5), 0.16, 0.42);
  const double crack = smoothstep(chunk + 0.5 * crumb, 0.62, 0.9) * smoothstep(q, 0.25, 0.7);
  const double tone = (0.72 + 0.5 * crumb + 0.32 * layer + 0.16 * at.coarse) * (1 - 0.5 * crack);
  // A dark line where the living layer dried and pulled off the wood.
  const double seam = exp(-square((at.r - at.rim) / (edge_ * 1.5))) * (0.35 + 0.4 * look_.age);
  Rgb cork = mixed(bark_, inner_bark_, inner);
  for (double& c : cork) c *= tone;
  const double relief = 0.4 + 0.34 * crumb + 0.18 * layer - 0.36 * crack - 0.2 * smoothstep(at.r, 0.8, 1.05);
  const double open = 0.8 - 0.3 * crack;
  if (skin == 1)
    to = {cork, relief, 0.95, open};
  else
    to = {mixed(to.colour, cork, skin), mix(to.lift, relief, skin), mix(to.rough, 0.95, skin),
          mix(to.shade, open, skin)};
  for (double& c : to.colour) c *= 1 - seam;
  to.lift -= 0.25 * seam;
  to.shade *= 1 - 0.4 * seam;
}

// Charcoal keeps the rings as faint relief, under thin patches of ash.
void EndPainter::burn(const Spot& at, Texel& to) const {
  const double light = (0.3 * to.colour[0] + 0.59 * to.colour[1] + 0.11 * to.colour[2]) / 190;
  const double burnt = clamp(look_.char_coal * (1.02 + 0.5 * at.blotch + 0.35 * at.coarse));
  const double coal =
      4 + 24 * light * light * (1 + 0.8 * at.fine) + 17 * smoothstep(at.blotch + 0.45 * at.coarse, 0.1, 0.4);
  const Rgb faint = {0.55 * to.colour[0], 0.42 * to.colour[1], 0.32 * to.colour[2]};
  to.colour = mixed(faint, {1.12 * coal, coal, 0.93 * coal}, burnt);
  to.rough = mix(to.rough, 0.82, burnt);
}

// Moss creeps in over the bark and sits in cushions on the wood.
void EndPainter::overgrow(const Spot& at, Texel& to) const {
  const double hold = 0.5 * smoothstep(at.r, 0.4, 1) +
                      0.95 * (noise_.noise(at.u + 0.05 * at.coarse, at.v + 0.05 * at.fine, 11, 11) - 0.5);
  const double cushion = smoothstep(hold + 0.4 * at.coarse + 0.3 * at.fine, 0.24, 0.44);
  const double tone = 0.86 + 0.75 * at.fine + 0.5 * at.coarse + 0.3 * at.blotch;
  to.colour = mixed(to.colour, {80 * tone, 110 * tone, 40 * tone}, cushion);
  to.lift = mix(to.lift, 0.62 + 0.42 * at.fine + 0.25 * at.coarse, cushion);
  to.rough = mix(to.rough, 0.96, cushion);
  to.shade = mix(to.shade, 0.92 + 0.3 * at.fine, cushion);
}

// One smooth pad that has melted back from the edge here and there.
void EndPainter::snow(const Spot& at, Texel& to) const {
  const double hem =
      0.92 + 0.15 * (noise_.noise(at.around, 0.77, 9, 7) - 0.5) + 0.05 * (noise_.noise(at.around, 0.31, 31, 7) - 0.5);
  const double pad = 1 - smoothstep(at.r + 0.012 * at.fine, hem - 0.022, hem + 0.012);
  const double white = 238 + 12 * at.blotch + 9 * at.coarse + 7 * at.fine;
  to.colour = mixed(to.colour, {0.965 * white, 0.985 * white, 1.012 * white}, pad);
  const double relief =
      0.5 + 0.22 * (1 - smoothstep(at.r, hem - 0.16, hem)) + 0.12 * at.blotch + 0.08 * at.coarse + 0.05 * at.fine;
  to.lift = mix(to.lift, relief, pad);
  to.rough = mix(to.rough, 0.93, pad);
  to.shade = mix(to.shade, 1, pad);
}

void EndPainter::paintRow(int row) {
  const double centre = size_ / 2.0, v = double(row) / size_;
  for (int column = 0; column < size_; column++) {
    Spot at{.x = (column + 0.5 - centre) / radius_,
            .y = (row + 0.5 - centre) / radius_,
            .u = double(column) / size_,
            .v = v};
    at.r = sqrt(at.x * at.x + at.y * at.y);
    const double middle = noise_.noise(at.u, v, 71, 71);
    if (at.r > 1.1) {
      // No end reaches the corners. They only keep smaller copies of the picture clean.
      const double tone = 0.8 + 0.4 * middle;
      Texel corner{{0.72 * bark_[0] * tone, 0.72 * bark_[1] * tone, 0.72 * bark_[2] * tone}, 0.35};
      if (look_.char_coal) corner.colour = {14, 13, 12};
      write(column, row, corner);
      const size_t i = 4 * (size_t(top_ + row) * size_t(canvas_.n) + size_t(left_ + column));
      canvas_.orm[i] = 200;
      canvas_.orm[i + 1] = 240;
      canvas_.orm[i + 3] = 90;
      continue;
    }
    at.around = atan2(at.y, at.x) / (2 * PI) + 0.5;
    at.fine = noise_.noise(at.u, v, 233, 233) - 0.5;
    at.coarse = middle - 0.5;
    at.blotch = noise_.noise(at.u, v, 5, 5) - 0.5;
    at.band = rind_ * (1 + bands_[size_t(std::floor(at.around * angles_)) % angles_]);
    at.rim = 1 - at.band;
    const double skin = clamp((at.r - at.rim) / edge_ + 0.5);
    Texel texel;
    if (skin < 1) timber(at, size_t(row) * size_t(size_) + size_t(column), texel);
    if (skin > 0) rind(at, skin, texel);
    if (look_.char_coal) burn(at, texel);
    if (look_.has_moss) overgrow(at, texel);
    if (has_snow_) snow(at, texel);
    write(column, row, texel);
  }
}

void EndPainter::paint() {
  inBands(0, size_, [&](int from, int to) {
    for (int row = from; row < to; row++) paintRow(row);
  });
}

}  // namespace

// --- Which ends -------------------------------------------------------------------

bool isLopped(std::string_view habit) {
  constexpr std::string_view habits[] = {"pollarded", "dead", "charred", "lightning", "storm"};
  return std::ranges::find(habits, habit) != std::end(habits);
}

CutEnds cutEnds(const Recipe& p) {
  if (p.habit == "pollarded" && plantKind(p.species).empty()) return CutEnds::trunk;
  return p.tip_radius > 0.1 || isLopped(p.habit) ? CutEnds::limbs : CutEnds::none;
}

CutChart::CutChart(const Recipe& p)
    : is_snowy_(p.habit == "snow"), tiles_(cutTiles(cutEnds(p) == CutEnds::trunk)), random_(p.seed + 5501) {
  next_ = size_t(random_() * std::ranges::count(tiles_, false, &CutTile::is_trunk));
}

CutChart::Place CutChart::next(bool is_trunk, bool is_level) {
  std::vector<CutTile> choice;
  for (const CutTile& tile : tiles_)
    if (tile.is_trunk == is_trunk && (is_trunk || !is_snowy_ || tile.is_level == is_level)) choice.push_back(tile);
  const CutTile tile = is_trunk ? choice[0] : choice[next_++ % choice.size()];
  return {tile, random_() * 2 * PI};
}

std::array<double, 2> CutChart::Place::at(double angle, double share) const {
  const double reach = share * cut_reach * tile.size;
  return {tile.x + tile.size / 2 + reach * cos(angle + turn), tile.y + tile.size / 2 + reach * sin(angle + turn)};
}

// Bark repeats, but an end shows its picture once and from close by, so it gets more texels.
Maps paintCutWood(const Recipe& p) {
  const bool has_trunk = cutEnds(p) == CutEnds::trunk;
  const int n = int(p.bark_resolution ? p.bark_resolution : p.resolution);
  Canvas canvas(min(2048, max(n, has_trunk ? min(1024, 4 * n) : min(512, 2 * n))));
  const Timber timber = timberOf(p.species);
  // Every end has stood in the weather for a while, those of dead trees for longer.
  const Look look{p.habit == "dead" || p.habit == "moss" ? 0.6 : 0.25, p.habit == "charred" ? 0.9 : 0,
                  p.habit == "moss", p.habit == "snow"};
  const std::vector<CutTile> tiles = cutTiles(has_trunk);
  for (int i = 0; i < int(tiles.size()); i++) EndPainter(canvas, p, tiles[size_t(i)], i, timber, look).paint();
  return finishMaps(std::move(canvas), Surface::cut, false);
}

}  // namespace treegen
