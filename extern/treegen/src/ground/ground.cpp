// Earth, sand and litter, and the turf that grows on them. Both look at the same field, so that the picture is
// green where the blades stand. Ported from ground.js and grass.js.
#include <stdexcept>

#include "plant.hpp"

namespace treegen {

using std::abs, std::cos, std::floor, std::max, std::pow, std::sin, std::sqrt;

namespace {

constexpr double golden = 2.399963;

double hash(int x, int y, int seed) {
  uint32_t h = uint32_t(x) * 374761393u ^ uint32_t(y) * 668265263u ^ uint32_t(seed) * 1274126177u;
  h = (h ^ h >> 13) * 1274126177u;
  return (h ^ h >> 16) / 4294967296.0;
}

int wrapped(int i, int n) { return (i % n + n) % n; }

// Smooth noise that repeats after `n` bumps.
double noise(double u, double v, int n, int seed) {
  const double x = u * n, y = v * n, i = floor(x), j = floor(y);
  const int a = wrapped(int(i), n), b = wrapped(int(j), n), c = (a + 1) % n, d = (b + 1) % n;
  const double t = smooth(x - i);
  return mix(mix(hash(a, b, seed), hash(c, b, seed), t), mix(hash(a, d, seed), hash(c, d, seed), t), smooth(y - j));
}

// How a spot is grown over.
struct Growth {
  double cover, dry, vigor;
};

Growth growthAt(const Ground& p, double u, double v) {
  const int n = int(max(2.0, p.size)), s = int(p.seed);
  const double moisture = 0.62 * noise(u, v, n, s) + 0.26 * noise(u, v, 3 * n, s + 31) + 0.12 * noise(u, v, 11 * n, s + 47);
  Growth growth;
  growth.cover = p.density ? smooth(clamp((moisture - 0.7 * p.patchiness + 0.23) * 4.2)) : 0;
  growth.dry = clamp(p.dryness + p.variation * ((0.49 - moisture) * 1.07 + 0.41 * (noise(u, v, n + 1, s + 4) - 0.5)));
  growth.vigor = clamp((moisture - 0.19) * 1.56);
  return growth;
}

// Stones, and the cracks between clods: the distance to the nearest middle, from there to the next cell, and a
// number that belongs to the stone.
struct Stone {
  double r, gap, tone;
};

Stone stoneAt(double u, double v, int n, int seed) {
  const double x = u * n, y = v * n;
  const int i = int(floor(x)), j = int(floor(y));
  double a = 8, b = 8, tone = 0;
  for (int dy = -1; dy <= 1; dy++)
    for (int dx = -1; dx <= 1; dx++) {
      const int ix = wrapped(i + dx, n), iy = wrapped(j + dy, n);
      const double tx = x - i - dx - 0.09 - 0.82 * hash(ix, iy, seed);
      const double ty = y - j - dy - 0.09 - 0.82 * hash(ix, iy, seed + 2);
      const double d = tx * tx + ty * ty;
      if (d < a) {
        b = a;
        a = d;
        tone = hash(ix, iy, seed + 7);
      } else if (d < b) b = d;
    }
  return {sqrt(a), sqrt(b) - sqrt(a), tone};
}

struct SoilKind {
  std::string_view name;
  double colour[3];
  double roughness;
};
constexpr SoilKind soils[] = {
    {"loam", {117, 81, 55}, 0.87},    {"sand", {204, 171, 122}, 0.91}, {"clay", {168, 95, 60}, 0.84},
    {"gravel", {134, 122, 105}, 0.88}, {"litter", {90, 65, 42}, 0.93},  {"mud", {81, 59, 44}, 0.47},
};

// Paints a piece of ground step by step.
class GroundPainter {
 public:
  GroundPainter(const Ground& ground, int n)
      : p_(ground), n_(n), canvas_(n), dryness_(size_t(n) * n), cover_(size_t(n) * n) {
    const auto found = std::ranges::find(soils, ground.soil, &SoilKind::name);
    if (found == std::end(soils)) throw std::invalid_argument("There is no soil called " + ground.soil);
    soil_ = found;
    is_sand_ = ground.soil == "sand";
    is_clay_ = ground.soil == "clay";
    is_gravel_ = ground.soil == "gravel";
    is_litter_ = ground.soil == "litter";
    is_mud_ = ground.soil == "mud";
    green_ = Colour(ground.green).toSrgb() * 255;
    strength_ = clamp(ground.density / 92);
  }

  Maps paint() {
    layEarth();
    layStraw();
    Maps maps;
    maps.normal = normals();
    maps.albedo = {n_, std::move(canvas_.albedo), {}};
    maps.orm = {n_, std::move(canvas_.orm), {}};
    return maps;
  }

 private:
  void layEarth();
  void layStraw();
  Picture normals() const;

  const Ground& p_;
  const int n_;
  Canvas canvas_;  // height goes straight into the alpha of `orm`
  std::vector<uint8_t> dryness_, cover_;
  const SoilKind* soil_;
  bool is_sand_, is_clay_, is_gravel_, is_litter_, is_mud_;
  Colour green_;
  double strength_;
};

void GroundPainter::layEarth() {
  const int s = int(p_.seed), size = int(p_.size), count = size * (is_clay_ ? 4 : is_gravel_ ? 19 : 11);
  const bool has_pebbles = !is_sand_ && !is_mud_ && !is_clay_;
  constexpr double stone_light[] = {86, 89, 92}, straw[] = {184, 147, 73};
  for (int y = 0, k = 0; y < n_; y++)
    for (int x = 0; x < n_; x++, k++) {
      const double u = (x + 0.5) / n_, v = (y + 0.5) / n_;
      const Growth growth = growthAt(p_, u, v);
      const double base = noise(u, v, size * 3, s + 1) - 0.5, grit = noise(u, v, size * 27, s + 11) - 0.5;
      const double fleck = hash(x, y, s + 9) - 0.5, middle = noise(u, v, size * 9, s + 8) - 0.5;
      const Stone stone = stoneAt(u + grit * 0.05 / count, v + middle * 0.12 / count, count, s + 17);
      const double crack = is_clay_ ? 1 - smooth(clamp(stone.gap * 14)) : 0;
      const double pebble = has_pebbles && (is_gravel_ || stone.tone > 0.69)
                                ? smooth(clamp(1 - stone.r / (is_gravel_ ? 0.29 + 0.25 * stone.tone : 0.16)))
                                : 0;
      const double ripple = is_sand_ ? sin(6.283185 * (u * 9 * p_.size + base + middle * 0.22)) * 0.048 : 0;
      const double soil = 1 + base * 0.37 + middle * 0.23 + grit * 0.29 + fleck * (is_sand_ ? 0.16 : 0.28) + ripple -
                          0.54 * crack + (is_clay_ ? 0.22 * (stone.tone - 0.5) : 0);
      const double lift = pebble * (0.2 + 0.74 * stone.tone);
      const double cover = growth.cover * strength_ * clamp(0.79 + grit * 0.45 + fleck * 0.26);
      const double tint = 0.71 + 0.31 * base + 0.33 * grit + 0.32 * fleck;
      const auto i = size_t(k) * 4;
      for (int c = 0; c < 3; c++)
        canvas_.albedo[i + size_t(c)] = toByte(
            mix(soil_->colour[c] * soil + lift * stone_light[c], mix(green_[c], straw[c], growth.dry) * tint, cover));
      canvas_.albedo[i + 3] = 255;
      const double height = 0.43 + base * 0.19 + middle * 0.14 + grit * 0.22 + fleck * (is_sand_ ? 0.045 : 0.122) +
                            ripple - 0.275 * crack + lift * 0.46 + 0.135 * cover;
      canvas_.orm[i] = toByte(222 + grit * 26 + fleck * 19 - 92 * crack + lift * 30);
      canvas_.orm[i + 1] = toByte(255 * clamp(mix(soil_->roughness, 0.89, cover) + 0.1 * grit - 0.13 * lift + (is_mud_ ? 0.28 * base : 0)));
      canvas_.orm[i + 3] = toByte(255 * height);
      cover_[size_t(k)] = toByte(growth.cover * 255);
      dryness_[size_t(k)] = toByte(growth.dry * 255);
    }
}

// Flat straw, bits of leaves and short grass. Every stroke wraps around at the borders.
void GroundPainter::layStraw() {
  Random rand(p_.seed + 438);
  const double leaves = 128 * p_.size * p_.size;
  const int strokes = int(rounded((is_litter_ ? 128 : 0) * p_.size * p_.size + strength_ * n_ * n_ * 0.14));
  for (int k = 0; k < strokes; k++) {
    const double x = rand() * n_, y = rand() * n_, angle = rand() * PI * 2;
    const bool is_leaf = is_litter_ && k < leaves;
    const double length = (is_leaf ? 0.1 : 0.054) * n_ / p_.size * (0.45 + rand());
    const size_t at = size_t(y) * size_t(n_) + size_t(x);
    if (!is_leaf && cover_[at] < 255 * rand()) continue;
    const double dx = cos(angle), dy = sin(angle), shade = 0.76 + 0.51 * rand();
    const bool is_dry = rand() < dryness_[at] / 255.0;
    const double red = is_leaf ? 105 + rand() * 80 : is_dry ? 177 : green_.r;
    const double colour[] = {red, is_leaf ? red * 0.64 : is_dry ? 152 : green_.g, is_leaf ? red * 0.33 : is_dry ? 78 : green_.b};
    const double share = is_leaf ? 0.74 : 0.36;
    for (int t = 0; t <= length; t++) {
      const int w = is_leaf ? int(rounded(length * 0.19 * sin(PI * t / length))) : 0;
      for (int d = -w; d <= w; d++) {
        const int row = wrapped(int(floor(y + t * dy + d * dx)), n_), column = wrapped(int(floor(x + t * dx - d * dy)), n_);
        const size_t i = 4 * (size_t(row) * size_t(n_) + size_t(column));
        for (size_t c = 0; c < 3; c++) canvas_.albedo[i + c] = toByte(mix(canvas_.albedo[i + c], colour[c] * shade, share));
        canvas_.orm[i + 3] = toByte(canvas_.orm[i + 3] + (is_leaf ? 16 : 8));
      }
    }
  }
}

Picture GroundPainter::normals() const {
  Picture picture{n_, std::vector<uint8_t>(size_t(n_) * n_ * 4), {}};
  const auto height = [&](int x, int y) {
    return canvas_.orm[4 * (size_t(wrapped(y, n_)) * size_t(n_) + size_t(wrapped(x, n_))) + 3] / 255.0;
  };
  const double scale = 0.5 * n_ / p_.size * (is_sand_ ? 0.009 : is_gravel_ ? 0.034 : 0.019);
  for (int y = 0, i = 0; y < n_; y++)
    for (int x = 0; x < n_; x++, i += 4) {
      const double dx = scale * (height(x - 1, y) - height(x + 1, y)), dy = scale * (height(x, y - 1) - height(x, y + 1));
      const double size = 127.5 / sqrt(1 + dx * dx + dy * dy);
      uint8_t* texel = &picture.texels[size_t(i)];
      texel[0] = toByte(127.5 + dx * size);
      texel[1] = toByte(127.5 + dy * size);
      texel[2] = toByte(127.5 + size);
      texel[3] = 255;
    }
  return picture;
}

// Takes away blades toward the rim. The first corner of a blade decides for all of it.
void thinRim(Mesh& mesh, double radius) {
  std::vector<bool> kept(mesh.corners());
  bool keep = false;
  int blade = 0;
  for (size_t i = 0; i < kept.size(); i++) {
    if (mesh.uvs[i * 2 + 1] == 0 && (i == 0 || mesh.uvs[i * 2 - 1] > 0)) {
      const double distance = std::hypot(mesh.positions[i * 3], mesh.positions[i * 3 + 2]) / radius;
      keep = distance < 0.55 + 0.45 * std::fmod(++blade * 0.6180339887, 1);
    }
    kept[i] = keep;
  }
  size_t to = 0;
  for (size_t from = 0; from < mesh.index.size(); from += 3) {
    if (!kept[mesh.index[from]]) continue;
    for (size_t k = 0; k < 3; k++) mesh.index[to++] = mesh.index[from + k];
  }
  mesh.index.resize(to);
}

}  // namespace

Ground groundOf(std::string_view preset) {
  struct Preset {
    std::string_view name, soil;
    double density, height, width, bend, patchiness, dryness;
    const char *green, *tips;
  };
  static constexpr Preset presets[] = {
      {"meadow", "loam", 124, .235, .013, .53, .46, .18, "#619438", "#bacc61"},
      {"lawn", "loam", 250, .082, .008, .17, .06, .03, "#478737", "#91c454"},
      {"pasture", "clay", 84, .36, .012, .64, .66, .79, "#847735", "#ddbd68"},
      {"tussock", "sand", 44, .54, .017, .88, .78, .4, "#858545", "#d9cb85"},
      {"prairie", "loam", 92, .63, .014, .48, .4, .42, "#7e8e3f", "#dec264"},
      {"sedge", "mud", 69, .44, .021, .3, .62, .07, "#3f793b", "#8fbc4b"},
      {"woodland", "litter", 64, .21, .014, .65, .82, .36, "#527932", "#b4ba50"},
      {"alpine", "gravel", 86, .14, .009, .49, .72, .28, "#54704a", "#adc172"},
      {"dirt", "loam", 0, .18, .012, .45, .55, .35, "#75813f", "#acbb69"},
  };
  const auto found = std::ranges::find(presets, preset, &Preset::name);
  if (found == std::end(presets)) throw std::invalid_argument("There is no ground called " + std::string(preset));
  Ground ground;
  ground.soil = found->soil;
  ground.density = found->density;
  ground.height = found->height;
  ground.width = found->width;
  ground.bend = found->bend;
  ground.patchiness = found->patchiness;
  ground.dryness = found->dryness;
  ground.green = found->green;
  ground.tips = found->tips;
  return ground;
}

Maps paintGround(const Ground& ground, int texels) { return GroundPainter(ground, texels).paint(); }

Mesh growGrass(const Ground& p, bool is_round) {
  // The limits are per piece, however large or dense it is.
  struct Budget {
    double tufts;
    int blades, steps;
  };
  const Budget budget = p.quality == "high" ? Budget{6400, 8, 4} : p.quality == "mobile" ? Budget{1200, 4, 2} : Budget{3200, 6, 3};
  const int n = int(floor(sqrt(std::min(budget.tufts, p.size * p.size * p.density)))), blades = budget.blades;
  // Triangles to spare go into folded midribs and longer arcs, not into more blades.
  const bool is_folded = p.quality != "mobile" && double(n) * n * blades * (4 * (budget.steps + 2) - 2) <=
                                                      budget.tufts * blades * (2 * budget.steps - 1);
  const int rows = is_folded ? budget.steps + 2 : budget.steps, stride = is_folded ? 3 : 2;
  const double fold = is_folded ? 0.41 : 0.21;
  const Colour green(p.green), tips(p.tips), straw("#cfaa60"), dry_tips("#e4cd8f");
  Random cell(p.seed + 339);
  Mesh mesh;
  const auto add = [](std::vector<float>& to, double x, double y, double z) {
    to.push_back(float(x));
    to.push_back(float(y));
    to.push_back(float(z));
  };
  for (int i = 0; i < n * n; i++) {
    const double u = (i % n + 0.07 + 0.86 * cell()) / n, t = (i / n + 0.07 + 0.86 * cell()) / n;
    const Growth growth = growthAt(p, u, t);
    if (cell() > growth.cover) continue;
    const double x = (u - 0.5) * p.size, z = (0.5 - t) * p.size;
    Random rand(double(int32_t(uint32_t(i + 1) * 15991u)) + p.seed);
    const double angle = rand() * 2 * PI;
    const double vigor = 0.64 + 0.6 * growth.vigor;
    const double tall = p.height * (1 + (vigor - 0.95 + (rand() - 0.5) * 0.48) * p.variation);
    const double phase = rand(), spread = std::min(0.074, tall * 0.27);
    const int stems = blades - int(floor(rand() * blades * 0.32));
    for (int j = 0; j < stems; j++) {
      const double a = angle + j * golden + rand() * 0.39, dx = cos(a), dz = sin(a);
      const double outer = double(j) / blades;
      const double length = tall * (0.68 + rand() * 0.64) * (1 - outer * outer * 0.52);
      const double width = p.width * (0.33 + rand() * 0.35);
      const double bend = p.bend * (0.28 + 0.81 * rand() + 0.29 * j / blades);
      const double twist = (rand() - 0.5) * 1.74, slant = rand() * 0.16;
      const double x0 = x + spread * dx * rand(), z0 = z + spread * dz * rand();
      const double dry = clamp(growth.dry + ((rand() - 0.5) * 0.61 + pow(outer, 4) * 0.58) * p.variation);
      const double shade = 1 + p.variation * (rand() - 0.5) * 0.57;
      const Colour root = green.lerp(straw, dry * dry) * shade, tip = tips.lerp(dry_tips, dry) * shade;
      const auto start = uint32_t(mesh.corners());
      for (int row = 0; row <= rows; row++) {
        const double f = double(row) / rows;
        const bool is_tip = row == rows;
        const double along = length * f * (slant + bend * f * 0.74), y = length * f * (1 - bend * bend * f * f * 0.33);
        const double half = width * (1 - pow(f, 1.62)) * (0.68 + 0.38 * sin(PI * f)), side = a + twist * f;
        const double sx = -sin(side), sz = cos(side);
        const double slope = 0.24 + slant + 1.48 * bend * f, rise = 1 - 0.9 * bend * bend * f * f;
        const Colour c = root.lerp(tip, f * f * 0.9) * (0.19 + 0.84 * sqrt(f));
        for (int col = 0; col < (is_tip ? 1 : stride); col++) {
          const double h = is_tip ? 0 : 2.0 * col / (stride - 1) - 1;
          const double ridge = is_folded ? abs(h) * fold * half : 0;
          add(mesh.positions, x0 + dx * along + sx * half * h - cos(side) * ridge, y, z0 + dz * along + sz * half * h - sin(side) * ridge);
          const double nx = -cos(side) * rise - sx * h * fold, nz = -sin(side) * rise - sz * h * fold;
          const double inverse = 1 / sqrt(nx * nx + slope * slope + nz * nz);
          add(mesh.normals, nx * inverse, slope * inverse, nz * inverse);
          const double tint = h == 0 ? 1.19 : 0.94 + h * 0.085;
          add(mesh.colours, c.r * tint, c.g * tint, c.b * tint);
          mesh.uvs.push_back(float(phase));
          mesh.uvs.push_back(float(f));
        }
        if (!row) continue;
        const auto last = uint32_t(mesh.corners()) - 1, width_of_row = uint32_t(stride);
        for (uint32_t col = 0; col + 1 < width_of_row; col++) {
          const uint32_t b = start + width_of_row * uint32_t(row - 1) + col;
          for (const uint32_t corner : {b, b + 1, is_tip ? last : b + width_of_row}) mesh.index.push_back(corner);
          if (is_tip) continue;
          for (const uint32_t corner : {b + 1, b + width_of_row + 1, b + width_of_row}) mesh.index.push_back(corner);
        }
      }
    }
  }
  if (is_round) thinRim(mesh, p.size / 2);
  return mesh;
}

}  // namespace treegen
