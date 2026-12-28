// Boulders, pebbles and formations. The shape is a cube of six grids, projected onto the stone field. Ported
// from rocks/geometry.js and rocks/material.js.
#include <map>
#include <optional>

#include "bands.hpp"
#include "plant.hpp"
#include "rocks/field.hpp"
#include "rocks/formations.hpp"

namespace treegen {

using std::abs, std::max, std::min, std::sin, std::cos;

namespace {

// --- Shape ------------------------------------------------------------------

// Puts the middle over the origin and the foot on the ground, at the size that the recipe asks for.
void settle(Mesh& mesh, const Recipe& p) {
  const Mesh::Box box = mesh.bounds();
  const V3 size = box.size(), middle = box.middle();
  mesh.translate({-middle.x, -box.min.y, -middle.z});
  mesh.scale({p.height * p.width / size.x, p.height / size.y, p.height * p.depth / size.z});
}

// Where a corner lies, and how bright it is.
struct Corner {
  V3 place;
  double shade;
};
// Which part of the picture belongs to a corner: a chart, and a place on it.
struct Window {
  int face;
  double u, v;
};

// One closed body of six grids with n * n squares each, without normals. `corner` gets a point (face, u, v). A small
// part of a formation can borrow a window of a larger face, so the painted stone keeps its scale instead of squeezing
// the whole pattern in.
Mesh body(int n, const auto& corner, const auto& crop) {
  Mesh mesh;
  uint32_t id = 0;
  for (int face = 0; face < 6; face++)
    for (int row = 0; row <= n; row++)
      for (int col = 0; col <= n; col++, id++) {
        const double u = double(2 * col - n) / n, v = double(2 * row - n) / n;
        const Corner at = corner(face, u, v);
        mesh.positions.insert(mesh.positions.end(), {float(at.place.x), float(at.place.y), float(at.place.z)});
        mesh.colours.insert(mesh.colours.end(), 3, float(at.shade));
        const Window window = crop(face, u, v);
        mesh.uvs.push_back(float((window.face % 3 + 0.5 + window.u * (0.5 - inset)) / 3));
        mesh.uvs.push_back(float((window.face / 3 + 0.5 + window.v * (0.5 - inset)) / 2));
        if (!row || !col) continue;
        const uint32_t a = id - uint32_t(n) - 2;
        mesh.index.insert(mesh.index.end(), {a, a + 1, id, a, id, id - 1});
      }
  return mesh;
}

Window whole(int face, double u, double v) { return {face, u, v}; }

// Corners along the edges of the cube exist two or three times, once for each chart. Only their places in the picture
// are split: the normal is the mean of all faces that meet.
void smoothNormals(Mesh& mesh, int n) {
  mesh.computeNormals();
  std::map<std::array<double, 3>, std::vector<uint32_t>> edges;
  uint32_t id = 0;
  for (int face = 0; face < 6; face++)
    for (int row = 0; row <= n; row++)
      for (int col = 0; col <= n; col++, id++) {
        if (col && row && col != n && row != n) continue;
        const V3 direction = project(face, double(2 * col - n) / n, double(2 * row - n) / n);
        const auto place = [](double value) { return rounded(value * 1e6) + 0.0; };
        edges[{place(direction.x), place(direction.y), place(direction.z)}].push_back(id);
      }
  for (const auto& [place, ids] : edges) {
    V3 total;
    for (const uint32_t corner : ids) total += mesh.normal(corner);
    total = total.normalized();
    for (const uint32_t corner : ids) mesh.setNormal(corner, total);
  }
}

Mesh boulder(const Recipe& p, int n) {
  const StoneField field(p);
  Mesh mesh = body(n, [&](int face, double u, double v) -> Corner {
    const V3 direction = project(face, u, v);
    const auto s = field.sample(direction);
    const V3 point = direction * s.radius;
    return {point, 1 - 0.18 * s.cut - 0.08 * s.lip - 0.21 * s.pit - 0.28 * clamp(-point.y * 1.42 - 0.43)};
  }, whole);
  settle(mesh, p);
  smoothNormals(mesh, n);
  return mesh;
}

// The seed as the functions of a formation want it.
double levelOf(const Recipe& p) { return std::fmod(p.seed, 311) * 0.37; }

// Part of a formation: `corner` puts points of the cube where they belong.
Mesh piece(int n, const auto& corner, const auto& crop) {
  Mesh mesh = body(n, [&](int face, double u, double v) -> Corner { return corner(chart(face, u, v)); }, crop);
  smoothNormals(mesh, n);
  return mesh;
}

// How high a heap of scree is, from its middle to its rim.
double mound(double dist) { return 0.24 * std::pow(max(0.0, 1 - dist), 1.25); }

// Angular blocks with skewed corners. Each one is sunk until it touches its bed.
void addBlocks(Mesh& all, Formation kind, int fine, Random& random) {
  const bool is_cliff = kind == Formation::cliff, is_arch = kind == Formation::arch;
  const bool is_scree = kind == Formation::scree;
  const int count = is_cliff ? 14 : is_arch ? 22 : 150;
  for (int i = 0; i < count; i++) {
    const double dist = is_scree ? std::sqrt((i + 0.5) / count) : 0, angle = i * 2.399963;
    const double grade = random();
    const double scale = is_scree ? (0.05 + 0.115 * std::pow(grade, 2.2)) * (0.75 + 0.5 * dist)
                                  : 0.035 + (is_arch ? 0.075 : 0.06) * square(grade);
    double x = cos(angle) * dist * 0.98, z = sin(angle) * dist * 0.98;
    if (is_cliff) {
      x = (random() * 2 - 1) * 1.05;
      z = 0.42 + 0.16 * random();
    } else if (is_arch) {
      // Fallen blocks gather around both feet.
      x = (i % 2 ? 1 : -1) * (0.86 + 0.47 * cos(angle));
      z = 0.5 * sin(angle);
    }
    const double spin = random() * PI * 2;
    const double lean = (random() - 0.5) * 0.9;
    const double roll = (random() - 0.5) * 0.9;
    const double tall = 0.26 + 0.5 * random();
    const double deep = 0.6 + 0.4 * random();
    std::array<V3, 8> corners;
    double lowest = 1;
    for (int k = 0; k < 8; k++) {
      V3 corner{k & 1 ? scale : -scale, (k & 2 ? scale : -scale) * tall, (k & 4 ? scale : -scale) * deep};
      for (int axis = 0; axis < 3; axis++) corner[axis] *= 1 - 0.55 * std::pow(random(), 1.5);
      corners[size_t(k)] = corner.turned({1, 0, 0}, lean).turned({0, 0, 1}, roll).turned({0, 1, 0}, spin);
      lowest = min(lowest, corners[size_t(k)].y);
    }
    const double lift = (is_scree ? mound(dist) : 0) - lowest - 0.18 * scale;
    const double tone = 0.78 + 0.36 * random();
    const double bump = random() * 9;
    Mesh block = body(3 * fine, [&](int face, double u, double v) -> Corner {
      const V3 c = chart(face, u, v);
      V3 at;
      for (int k = 0; k < 8; k++) {
        const double share = (1 + (k & 1 ? c.x : -c.x)) * (1 + (k & 2 ? c.y : -c.y)) * (1 + (k & 4 ? c.z : -c.z)) / 8;
        at += corners[size_t(k)] * share;
      }
      const double swell = 1 + 0.07 * sin(4 * c.x + bump) + 0.06 * sin(5 * c.z + 3 * c.y - bump);
      return {{x + at.x * swell, max(0.0, at.y * swell + lift), z + at.z * swell}, tone};
    }, [&](int face, double u, double v) -> Window {
      if (is_scree) return {face, u, v};
      return {face % 2 ? 5 : 4, 0.5 * sin(5.0 * i) + 0.16 * u, 0.2 * cos(3.0 * i) + 0.2 * v};
    });
    // Broken rubble keeps a hard edge between its faces.
    block.computeNormals();
    all.append(block);
  }
}

void addColumns(Mesh& all, double level, bool hangs, int fine, Random& random) {
  const int count = hangs ? 10 : 9;
  for (int i = 0; i < count; i++) {
    const double dist = std::sqrt(double(i) / count) * (0.88 + 0.24 * random());
    const double angle = i * 2.399963 + 0.4 * random();
    const double tall = i ? 0.24 + 0.5 * std::pow(random(), 1.4) : 1;
    const double girth = (0.17 + 0.06 * random()) * (0.45 + 0.55 * tall);
    const double phase = random() * 9;
    all.append(piece((hangs ? 11 : 13) * fine, [&](const V3& c) -> Corner {
      const V3 at = drip(c, phase, hangs);
      return {{cos(angle) * dist * 0.47 + at.x * girth + 0.02 * sin(5 * at.y + phase) * tall,
               at.y * tall * (hangs ? -1 : 1), sin(angle) * dist * 0.4 + at.z * girth},
              0.8 + 0.22 * at.y};
    }, whole));
  }
  // One shared floor of flowstone, or the ceiling that carries every column. The foot of every column is hidden, so
  // its chart holds the stone of the slab.
  all.append(piece(12 * fine, [&](const V3& c) -> Corner {
    const V3 at = ceiling(c, level);
    const double y = hangs ? (c.y > 0 ? 0.05 : 0.01) + at.y * 0.06 * (1.2 - 0.5 * std::hypot(c.x, c.z))
                           : (c.y > 0 ? 0.02 : 0) + max(0.0, at.y) * 0.045;
    return {{at.x * 0.6, y, at.z * 0.55}, 0.86};
  }, [](int face, double u, double v) -> Window { return {3, u, face == 2 || face == 3 ? v : 0.86 + 0.12 * v}; }));
}

Mesh formation(const Recipe& p, Formation kind) {
  Random random(p.seed + 211);
  const int fine = p.isCloseup() ? 2 : 1;
  const double level = levelOf(p);
  Mesh all;
  if (kind == Formation::cliff)
    all = piece(34 * fine, [&](const V3& c) -> Corner {
      const auto [at, gap] = wall(c, level);
      return {at, (0.9 + 0.12 * (beds(at.y, level) - 0.5)) * (1 - 0.5 * gap)};
    }, whole);
  if (kind == Formation::arch)
    all = piece(36 * fine, [&](const V3& c) -> Corner {
      const V3 at = span(c, level);
      return {at, 0.94 + 0.12 * (beds(at.y * 1.05, level) - 0.5)};
    }, whole);
  if (kind == Formation::scree)
    all = piece(9 * fine, [&](const V3& c) -> Corner {
      const double a = std::atan2(c.z, c.x);
      const double d = max(abs(c.x), abs(c.z)) * (1 + 0.08 * sin(3 * a + level) + 0.05 * sin(7 * a));
      const double y = c.y > 0 ? mound(d) * 0.94 * (c.y > 0.999 ? 1 : (c.y + 1) / 2) : 0;
      return {{cos(a) * d * 0.98, y, sin(a) * d * 0.98}, 0.55};
    }, whole);
  if (kind == Formation::stalagmites || kind == Formation::stalactites)
    addColumns(all, level, kind == Formation::stalactites, fine, random);
  else addBlocks(all, kind, fine, random);
  settle(all, p);
  return all;
}

// --- Surface ----------------------------------------------------------------

double edge(double x, double k) { return square(clamp(1 - abs(x) * k)); }

// Inclusions of uneven size. A middle moves at most .29 from its place, so eight corners cover every sphere.
double cells(const StoneField& field, double x, double y, double z, double f) {
  x *= f;
  y *= f;
  z *= f;
  double best = 0;
  for (int i = 0; i < 8; i++) {
    const int a = int(std::floor(x)) + (i & 1), b = int(std::floor(y)) + (i >> 1 & 1), c = int(std::floor(z)) + (i >> 2);
    const double dx = x - a - 0.29 * field.lattice(a, b, c);
    const double dy = y - b - 0.29 * field.lattice(a + 31, b, c);
    const double dz = z - c - 0.29 * field.lattice(a, b - 11, c);
    const double r = 0.35 + 0.15 * field.lattice(a, b, c + 71);
    best = max(best, 1 - (dx * dx + dy * dy + dz * dz) / (r * r));
  }
  return best;
}

// Rounded pebbles packed against each other: the dome of the nearest one, and what gives each its own colour.
struct Pebble {
  double dome = -1, id = 0, hue = 0;
};

Pebble pebbles(const StoneField& field, double x, double y, double z, double f) {
  x *= f;
  y *= f;
  z *= f;
  Pebble best;
  for (int i = 0; i < 27; i++) {
    const int a = int(std::floor(x)) - 1 + i % 3, b = int(std::floor(y)) - 1 + i / 3 % 3;
    const int c = int(std::floor(z)) - 1 + i / 9;
    const double dx = x - a - 0.5 - 0.42 * field.lattice(a, b, c);
    const double dy = y - b - 0.5 - 0.42 * field.lattice(a + 31, b, c);
    const double dz = z - c - 0.5 - 0.42 * field.lattice(a, b - 11, c);
    const double r = 0.54 + 0.24 * field.lattice(a, b, c + 71);
    const double dome = 1 - (dx * dx + dy * dy + dz * dz) / (r * r);
    if (dome > best.dome) best = {dome, field.lattice(a + 7, b + 3, c), field.lattice(a, b + 17, c + 5)};
  }
  return best;
}

// The colours of the pebbles in a conglomerate, and those of chert: dark, red, tan, grey and cream.
const Colour cobbles[] = {Colour("#7b7a78").toSrgb(), Colour("#b5a68e").toSrgb(), Colour("#8d5a45").toSrgb(),
                          Colour("#d9d0bd").toSrgb(), Colour("#55504d").toSrgb(), Colour("#a98a66").toSrgb(),
                          Colour("#9a9c98").toSrgb(), Colour("#c2a58c").toSrgb()};
const Colour chert[] = {Colour("#4a3630").toSrgb(), Colour("#8a4a37").toSrgb(), Colour("#b5825c").toSrgb(),
                        Colour("#8d8480").toSrgb(), Colour("#e6d6bd").toSrgb()};

// What the stone is made of, and where a point of a formation ends up.
struct Stone {
  const Recipe& p;
  const StoneField& field;
  Formation kind;
  Colour matrix, mineral;

  // Those with a shape of their own.
  bool isShaped() const { return kind != Formation::none && kind != Formation::scree; }
};

// What a mineral does to a spot.
struct Look {
  std::optional<Colour> tone;  // instead of the usual two colours
  double inclusion = 0, shade = 1, cavity = 0, texture = 0, gloss = 0;
};

// The noises that all patterns are mixed from.
struct Grains {
  double grain, chips, wash, fine, vein, dust;
};

// Massive desert sandstone: a few broad, soft-edged beds, mottled and pitted stone, and open joints. Fine level
// streaks would read as wood grain.
void addDesertBeds(Look& look, const Stone& stone, const StoneField::Sample& s, const Grains& g, double height) {
  const StoneField& field = stone.field;
  const auto &x = s.x, &y = s.y, &z = s.z, &macro = s.macro, &wash = g.wash, &chips = g.chips;
  const double rise = height + 0.03 * macro + 0.012 * wash;
  const double tier = field.noise(0.4, rise, 2.7, 4.6);
  const double seam = clamp(1 - abs(field.noise(0.7, rise, 5.1, 5.2)) * 13) * clamp(0.55 + 1.5 * wash);
  const double slant = field.noise(0.2, rise + 0.32 * (x + z), 7.7, 21) * clamp(1.6 * tier + 0.2);
  const double joint =
      edge(field.noise(x + 0.08 * macro, y * 0.3, z, 2.7) + 0.06 * chips, 26) * clamp(0.5 + 1.6 * macro);
  const double hollow = cells(field, x, y * 1.5, z, 9) * clamp(-2.4 * tier + 1.8 * wash);
  const double grit = field.noise(x, y, z, 74);
  look.inclusion = stone.p.layers * clamp(0.32 + 0.95 * tier + 0.2 * wash + 0.13 * slant + 0.12 * chips) * 0.62;
  look.shade += 0.13 * tier + 0.035 * slant + 0.05 * grit - 0.24 * seam - 0.1 * hollow;
  look.texture = 0.07 * tier + 0.02 * slant + 0.05 * grit - 0.12 * seam;
  look.cavity = 0.42 * hollow + 0.62 * joint + 0.16 * seam;
}

// `height` is where a formation has the spot, before its pattern is scaled.
void addPattern(Look& look, const Stone& stone, const StoneField::Sample& s, const Grains& g, double height) {
  const Recipe& p = stone.p;
  const StoneField& field = stone.field;
  const auto& [grain, chips, wash, fine, vein, dust] = g;
  const auto &x = s.x, &y = s.y, &z = s.z, &warp = s.warp, &macro = s.macro;
  const std::string& pattern = p.pattern;
  if (pattern == "granite" || pattern == "diorite") {
    const double fleck = 0.27 * chips + 0.88 * grain + 0.56 * fine;
    const double feldspar = clamp((fleck - 0.13 + 0.24 * wash) * 3.1);
    const double mica = clamp((-fleck - 0.41 - 0.16 * macro) * 4.8);
    look.inclusion = 0.49 * feldspar + 0.19 * clamp(dust + 0.1);
    look.shade *= 1 - mica * (pattern == "diorite" ? 0.48 : 0.4);
    look.gloss = 0.18 * feldspar + 0.23 * mica;
    look.texture = 0.019 * feldspar - 0.021 * mica;
  } else if (pattern == "column") {
    look.inclusion = edge(vein, 43) * 0.55 + 0.18 * clamp(dust);
    look.texture = 0.026 * field.noise(x, y * 0.12, z, 27);
  } else if (stone.kind == Formation::arch && pattern == "strata") {
    addDesertBeds(look, stone, s, g, height);
  } else if (pattern == "strata" || pattern == "iron" || pattern == "slate" || pattern == "folds" ||
             pattern == "schist") {
    const bool is_slate = pattern == "slate", is_folded = pattern == "folds", is_schist = pattern == "schist";
    // Broken scree shows bare grey faces. Full beds would look like wood grain.
    const bool is_scree = stone.kind == Formation::scree;
    const double layers = p.layers * (is_scree ? 0.22 : 1);
    const double line = s.bed + 0.011 * wash + 0.004 * chips + 0.002 * grain;
    const double lamina = field.noise(0.73, line, 2.72, is_slate ? 68 : is_folded ? 17 : 32);
    const double thin = field.noise(0.4, line, 3.57, 92);
    const double ribbon = 0.6 * s.band + 0.39 * lamina + 0.21 * thin;
    look.inclusion = layers * clamp(0.23 + ribbon + 0.11 * dust) * (is_slate ? 0.36 : is_folded ? 0.9 : 0.56);
    if (is_schist) look.inclusion = max(look.inclusion, clamp(1.37 - abs(vein) * 19));
    look.shade += layers * (0.11 * ribbon + 0.085 * thin - 0.09 * s.lip);
    if (is_scree) {
      look.shade *= 1.3;
      const Colour& m = stone.matrix;
      look.tone = Colour(m.r * 0.95, m.g, m.b * 1.06).lerp(stone.mineral, 0.5 * clamp(look.inclusion));
    }
    look.texture = layers * (0.045 * ribbon + 0.027 * thin - 0.083 * s.lip);
    look.gloss = is_schist ? clamp(grain * 2) * 0.32 : 0.075 * look.inclusion;
  } else if (pattern == "chert") {
    // Dense, fine-grained bands with crisp edges, cut across the pebble.
    const double line = 0.62 * x + 0.7 * y + 0.34 * z + 0.5 * warp + 0.012 * wash;
    const double q = line * 9 + 0.8 * field.noise(0.3, line, 1.1, 3), band = std::floor(q);
    const auto pick = [&](double k) { return 0.5 + 0.5 * field.lattice(int(k), 3, 7); };
    const double t = clamp(mix(pick(band - 1), pick(band), clamp((q - band) * 9))) * 4;
    const int stop = min(3, int(t));
    look.tone = chert[stop].lerp(chert[stop + 1], t - stop);
    look.shade = 0.97 + 0.05 * wash + 0.03 * field.noise(0.4, line, 3.57, 62) + 0.02 * grain;
    look.cavity = 0;
    look.texture = 0.012 * wash;
    look.gloss = 0.08;
  } else if (pattern == "lava" || pattern == "pumice") {
    const double hole = cells(field, x + warp * 0.17, y, z, pattern == "lava" ? 8.1 : 14);
    const double rim = clamp(1 - abs(hole - 0.2) * 5);
    look.cavity = p.pores * (hole * 0.92 + clamp((grain - 0.29) * 3.7) * 0.56 + 0.36 * s.pit + 0.32 * look.cavity);
    look.texture = 0.058 * rim - 0.12 * hole;
    look.shade += 0.095 * rim;
    look.inclusion = clamp((wash + 0.6 * macro) * 0.52);
  } else if (pattern == "karst" && stone.isShaped()) {
    // Wet flowstone: pale calcite with drip rings and a few rusty runs.
    const double ring = field.noise(0.3 + 0.2 * macro, y + 0.03 * warp, 1.7, 34);
    const double run = field.noise(x * 4.6, y * 0.12, z * 4.6, 6);
    look.inclusion = clamp(0.86 + 0.24 * ring + 0.22 * wash - 0.55 * clamp(run * 1.8 - 0.3));
    // Fine crystal grain and small popcorn knobs keep the surface matt.
    const double knob = clamp(cells(field, x, y * 1.4, z, 17)) * clamp(0.5 + 2 * macro);
    look.shade = 0.98 + 0.06 * wash + 0.05 * ring + 0.1 * grain + 0.06 * chips + 0.08 * knob;
    look.texture = 0.16 * ring + 0.09 * chips + 0.05 * grain + 0.14 * knob;
    look.cavity = 0.12 * clamp(-chips * 2 - 0.3);
    look.gloss = 0.02;
  } else if (pattern == "karst") {
    look.inclusion = clamp(macro + wash * 0.66 + 0.14) * 0.58;
    look.shade -= 0.18 * edge(vein + wash * 0.16, 13);
    look.texture = -0.054 * edge(dust, 4);
  } else if (pattern == "clasts") {
    // Packed, rounded pebbles of mixed rock in a sandy matrix.
    const double wx = x + 0.05 * warp, wz = z + 0.004 * chips;
    Pebble one = pebbles(field, wx, y * 1.25, wz, 4.1);
    const bool is_big = one.dome > 0.05;
    if (!is_big) one = pebbles(field, wx + 3, y * 1.2, wz, 10.5);
    const double pebble = clamp((one.dome - 0.04) * 11);
    const Colour own = cobbles[int((0.5 + 0.4999 * one.id) * std::size(cobbles))];
    look.tone = (stone.matrix * 0.86).lerp(own * (0.92 + 0.2 * one.hue + 0.1 * wash + 0.12 * grain), pebble);
    look.shade = 0.99 + 0.05 * grain + 0.07 * chips * (1 - pebble);
    look.texture = (is_big ? 0.5 : 0.24) * std::sqrt(max(0.0, one.dome)) - 0.06 + 0.05 * chips * (1 - pebble);
    look.cavity = 0.3 * clamp(1 - abs(one.dome - 0.03) * 16);
    look.gloss = 0.14 * pebble;
  } else if (pattern == "marble" || pattern == "serpentine") {
    const double seams = field.noise(x + warp, y, z, 2.06) + warp * 0.89 + wash * 0.17 + chips * 0.047;
    look.inclusion = 0.33 * edge(seams, 3) + 0.49 * edge(seams, 22) + 0.4 * edge(seams + wash * 0.29, 34);
    look.shade = 0.95 + 0.073 * wash + 0.035 * chips + 0.038 * grain + 0.065 * macro;
    look.texture = -0.047 * look.inclusion;
  } else if (pattern == "river") {
    look.inclusion =
        clamp(1.5 - abs(s.bed + 0.23 * x - 0.07 + wash * 0.019 + chips * 0.005) * 63) * (0.6 + 0.27 * macro);
  } else if (pattern == "glass") {
    look.inclusion = 0.12 * clamp(s.band + 0.4) + 0.14 * clamp(s.ripple);
    look.shade = 1 + 0.09 * wash + 0.07 * macro + 0.16 * s.ripple + 0.7 * clamp(1 - s.dish * 26);
    look.texture = 0.5 * s.ripple;
    look.gloss = 0.14;
  } else if (pattern == "quartz") {
    look.inclusion = clamp(0.23 + wash * 0.39 + grain * 0.18) + 0.42 * edge(vein, 6);
  } else if (pattern == "flint") {
    look.inclusion = clamp((macro + wash * 0.28 - 0.16) * 8);
    look.gloss = -0.28 * look.inclusion;
  }
}

// Reads the pattern of a formation where the point ends up, with level bedding. (u, v) is the place on the chart.
// Returns how high the point is.
double moveToFormation(StoneField::Sample& s, const Stone& stone, int face, double u, double v) {
  const Formation kind = stone.kind;
  const double level = levelOf(stone.p);
  const bool is_column = kind == Formation::stalagmites || kind == Formation::stalactites;
  // The slab under the columns has a chart of its own.
  const bool is_slab = is_column && face == 3;
  const V3 c = chart(face, u, v);
  Spot spot;
  if (is_slab) spot.at = {u * (1 - 2 * inset), 0.5, v * (1 - 2 * inset)};
  else if (kind == Formation::cliff) spot = wall(c, level);
  else spot.at = is_column ? drip(c, level, kind == Formation::stalactites) : span(c, level);
  const double size = is_column ? 0.8 : 0.95;
  // Columns are drawn several times as tall as wide, so narrow the pattern to match.
  const double slim = is_column && !is_slab ? 0.32 : 1;
  const double height = spot.at.y;
  s.x = spot.at.x * size * slim;
  s.y = height * size;
  s.z = spot.at.z * size * slim + 3;
  s.macro = stone.field.noise(s.x, s.y, s.z, 1.9);
  s.warp = 0.1 * s.macro + 0.03 * stone.field.noise(s.x, s.y, s.z, 5);
  s.bed = height * 1.5 + s.warp * 0.12;
  s.band = stone.field.noise(0.47, s.bed, 1.93, 7.65);
  const double soft =
      is_column ? 0 : clamp((0.36 - beds(height * (kind == Formation::arch ? 1.05 : 1), level)) * 3);
  s.lip = soft * stone.p.layers;
  s.cut = s.pit = 0;
  s.crack = spot.gap * 0.7;
  return height;
}

Canvas paintStone(const Recipe& p, int n) {
  Canvas canvas(n);
  const StoneField field(p);
  const Stone stone{p, field, formationOf(p.species), Colour(p.matrix).toSrgb(), Colour(p.mineral).toSrgb()};
  const bool is_polished = p.variant == "polished";
  const double freq = min(158.0, n * 0.103) * p.grain;
  const double smoothness = p.roundness * p.roundness * p.roundness;
  const double wear = p.variant == "worn" ? 0.64 : is_polished ? 0.19 : 1;
  constexpr double lichen[] = {0.53, 0.55, 0.35};
  inBands(0, n, [&](int from, int to) {
    for (int j = from, i = from * n; j < to; j++)
      for (int k = 0; k < n; k++, i++) {
        const double u = 3 * (k + 0.5) / n, v = 2 * (j + 0.5) / n;
        const double column = std::floor(u), row = std::floor(v);
        const int face = int(column + 3 * row);
        const double across = (u - column - 0.5) / (0.5 - inset), down = (v - row - 0.5) / (0.5 - inset);
        V3 d = project(face, across, down);
        auto s = field.sample(d);
        double level = 0;
        if (stone.isShaped()) {
          level = moveToFormation(s, stone, face, across, down);
          d = chart(face, across, down);
        }
        const auto &x = s.x, &y = s.y, &z = s.z, &warp = s.warp, &macro = s.macro;
        Grains g;
        g.grain = field.noise(x, y, z, freq);
        g.chips = field.noise(x, y, z, 32 * p.grain);
        g.wash = field.noise(x + warp, y, z, 7);
        g.fine = field.noise(x, y, z, freq * 2.16);
        g.vein = x * 0.87 - y * 0.49 + z * 0.38 + warp * 1.46 + g.wash * 0.046 + g.chips * 0.014;
        g.dust = field.noise(x + 5.6, y + warp, z, 2.98) + 0.44 * g.wash + 0.21 * g.chips + 0.14 * g.grain;
        Look look;
        look.shade = 0.96 + 0.115 * macro + 0.11 * g.wash + 0.078 * g.chips + 0.1 * g.grain + 0.075 * g.fine;
        look.cavity = s.pit * 0.47 + p.pores * clamp((-g.chips - 0.36) * 3.2);
        addPattern(look, stone, s, g, level);

        const double colony = field.noise(x + 4, y, z, 4.9) + 0.29 * g.chips + 0.24 * g.grain + 0.16 * g.fine + 0.23 * d.y;
        const double bloom = clamp((colony - 0.28) * 7) * p.lichen;
        const double rim = clamp(1 - abs(colony - 0.38) * 11) * bloom;
        const double stain = clamp(g.dust + 0.05 + 0.39 * s.cut - 0.19 * y);
        const double occlusion = clamp(wear * (0.29 * s.cut + 0.63 * s.crack + 0.19 * s.lip + 0.52 * look.cavity));
        const double rough = (1 - 0.72 * smoothness) * (p.pattern == "glass" ? 0.14 : 1);
        const double height =
            clamp(0.55 + wear * p.relief * rough *
                             (look.texture + g.grain * 0.031 + g.fine * 0.017 + g.chips * 0.042 + g.wash * 0.044 -
                              0.14 * s.cut - 0.16 * s.crack - 0.23 * look.cavity + 0.075 * bloom + 0.04 * rim));
        canvas.height[size_t(i)] = float(height);
        const auto at = size_t(i) * 4;
        for (int c = 0; c < 3; c++) {
          const double bare =
              look.tone ? (*look.tone)[c] : mix(stone.matrix[c], stone.mineral[c], clamp(look.inclusion));
          const double oxide = bare * (1 - (look.tone ? 0.3 : 1) * stain * (0.057 + 0.056 * c));
          const double colour = mix(oxide, lichen[c] * (0.99 + 0.38 * g.chips + 0.21 * g.fine + 0.5 * rim), bloom);
          canvas.albedo[at + size_t(c)] = toByte(255 * colour * look.shade * (1 - occlusion * 0.73));
        }
        canvas.albedo[at + 3] = 255;
        canvas.orm[at] = toByte(255 * (1 - occlusion));
        canvas.orm[at + 1] = toByte(255 * clamp((is_polished ? 0.42 : 1) * max(0.12, p.roughness - look.gloss + g.grain * 0.095 +
                                                                                        0.18 * bloom + 0.22 * look.cavity)));
        canvas.orm[at + 3] = toByte(255 * height);
      }
  });
  return canvas;
}

}  // namespace

Plant growRock(const Recipe& recipe) {
  const Formation kind = formationOf(recipe.species);
  Part stone;
  stone.mesh = kind == Formation::none ? boulder(recipe, recipe.isCloseup() ? 96 : 44) : formation(recipe, kind);
  stone.maps = finishMaps(paintStone(recipe, int(recipe.resolution)), Surface::stone, false);
  Plant plant;
  plant.push_back(std::move(stone));
  return plant;
}

}  // namespace treegen
