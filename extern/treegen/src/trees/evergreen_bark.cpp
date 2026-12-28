// The bark of palms, tree ferns, cypresses, yew, kauri and a few more: those that plants/evergreens.js knows.
// Ported from plants/evergreen-bark.js, and the tree ferns of New Zealand from the end of
// plants/countries/new-zealand/tree-ferns.js.
#include "../table.hpp"
#include "bark_patterns.hpp"

namespace treegen {

using std::abs, std::cos, std::floor, std::max, std::min, std::sin;

namespace {

// What all have in common: how deep it is in the end.
template <typename Look>
BarkPattern carved(const BarkKind& kind, Look look) {
  return [look, depth = kind.groove_depth](BarkSample& s, double u, double v) {
    const BarkCut cut = look(s, u, v);
    s.groove = clamp(cut.groove);
    s.relief = s.scar + depth * (cut.lift - 0.57 * cut.groove);
    s.stain = cut.stain;
    s.fleck = cut.fleck;
  };
}

// A dense mat of roots covers the old bases of the fronds.
BarkPattern rootMat(const BarkKind& kind, const Noise& noise) {
  const int root_columns = kind.period(97), root_rows = kind.period(19);
  const int tangle_columns = kind.period(53), tangle_rows = kind.period(35);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double roots = noise.noise(s.x + 0.013 * s.grain, s.y, root_columns, root_rows) - 0.5;
    const double tangle = noise.noise(s.x + 0.018 * s.chip, s.y, tangle_columns, tangle_rows) - 0.5;
    return BarkCut{.groove = 0.46 * fadeWhole(roots + 0.17 * s.grit, 0.17) + 0.21 * fadeWhole(tangle, 0.13),
                   .lift = 0.31 * roots + 0.29 * tangle + 0.21 * s.chip,
                   .stain = 0.49 * roots + 0.37 * tangle + 0.12 * s.drift - 0.12};
  });
}

// Staggered bases of leaves. Two crossing families of diagonals give a continuous spiral of sockets without a step
// at the border of the picture.
BarkPattern leafBases(const BarkKind& kind, const Noise& noise) {
  const bool is_silver = kind.species == "Silver Tree Fern", is_canary = kind.species == "Canary Island Date Palm";
  const bool is_cycad = kind.species == "Madagascar Cycad";
  const bool is_deep = is_canary || is_cycad || kind.species == "Date Palm" || kind.species == "Jelly Palm";
  const int rows = kind.period(is_silver ? 4 : is_canary ? 6 : is_cycad ? 25 : 8);
  const int columns = kind.period(is_silver ? 7 : is_canary ? 3 : is_cycad ? 7 : 4);
  const int fibre_columns = kind.period(85), fibre_rows = kind.period(7);
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double across = columns * (u + 0.074 * s.grain + 0.037 * s.chip) + 0.06 * s.grit + 0.14 * s.drift;
    const double along = rows * (v + 0.034 * s.drift + 0.021 * s.grain + 0.011 * s.chip) + 0.05 * s.grit;
    const double bow = (is_canary ? 0.071 : 0.049) * cos(4 * PI * across) + 0.041 * sin(2 * PI * along);
    const double a = across + along + bow, b = along - across + bow;
    const double outer = max(fadeWhole(a, 0.14), fadeWhole(b, 0.14));
    const double fibres = noise.noise(s.x + 0.015 * sin(4 * PI * s.y), s.y, fibre_columns, fibre_rows) - 0.5;
    if (is_silver) {
      // Pale bases of stalks stick out of the darker fibres of the trunk.
      const double base = fadeWhole(a - 0.48, 0.44) * fadeWhole(b - 0.48, 0.46);
      const double stub = clamp(2.7 * base + 0.48 * s.chip - 0.16) * clamp(0.81 + s.grain + s.drift);
      return BarkCut{.groove = 0.31 * outer * clamp(0.4 + s.grain + s.chip) + 0.2 * fadeWhole(fibres, 0.16),
                     .lift = 0.42 * stub + 0.37 * fibres + 0.16 * s.chip,
                     .stain = 0.65 * fibres + 0.54 * stub + 0.23 * s.grain,
                     .fleck = stub};
    }
    const double bevel = max(fadeWhole(a - 0.1, 0.18), fadeWhole(b - 0.1, 0.18));
    const double top = a - floor(a) + b - floor(b) - 1;
    const double stain = 0.27 * top + 0.31 * bevel - 0.24 * outer + 0.43 * fibres + 0.53 * s.drift;
    // Old stems of a cycad are dark, with the scars packed close together.
    return BarkCut{.groove = (is_deep ? 0.76 : 0.46) * outer,
                   .lift = 0.186 * bevel + 0.194 * top + 0.19 * fibres,
                   .stain = is_cycad ? 0.6 * stain - 0.36 : stain,
                   .fleck = clamp(0.5 + 0.46 * top - outer)};
  });
}

// Rings where leaves or whorls of branches once stood.
BarkPattern rings(const BarkKind& kind, const Noise& noise) {
  const std::string_view name = kind.species;
  const bool is_royal = name == "Cuban Royal Palm", is_fir = name == "Siberian Fir";
  const bool is_dragon = name == "Dragon's Blood Tree", is_traveller = name == "Traveller’s Tree";
  const bool is_wine = name == "Chilean Wine Palm", is_washingtonia = name == "California Fan Palm";
  const int rows = kind.period(is_royal ? 9 : is_fir ? 16 : is_traveller ? 8 : is_wine ? 15 : 12);
  const int gap_columns = kind.period(9), gap_rows = kind.period(14);
  const int check_columns = kind.period(is_washingtonia ? 26 : 17);
  const int seam_columns = kind.period(12), seam_rows = kind.period(4);
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double interruption = noise.noise(u, v, gap_columns, gap_rows);
    const double lines = rows * v + 0.31 * s.grain + 0.096 * s.chip + 0.042 * s.grit + 0.23 * s.drift +
                         (is_traveller ? 0.51 * cos(2 * PI * u) : 0);
    const double coverage = is_dragon || is_fir ? clamp(6 * interruption - 3.51) : 0.67 + 0.46 * interruption;
    const double scar = fadeWhole(lines, is_royal ? 0.079 : 0.14) * coverage;
    const double lip = fadeWhole(lines - 0.105, 0.125) * coverage;
    const double checks = fadeWhole(check_columns * s.x + 0.18 * s.chip, 0.119) * clamp(3 * s.drift + 0.22);
    BarkCut cut{.groove = (is_royal ? 0.24 : 0.56) * scar + (is_royal || is_fir ? 0.03 : 0.28) * checks,
                .lift = (is_royal ? 0.032 : 0.106) * lip + 0.058 * s.grain + 0.075 * s.drift,
                .stain = 0.17 * lip - 0.22 * scar + 0.142 * s.drift + 0.19 * (interruption - 0.5) - 0.1 * checks,
                .fleck = lip};
    if (is_dragon) {
      const double seam =
          clamp(1 - 6 * noise.cells(s.x, s.y, seam_columns, seam_rows)) * clamp(0.48 - 1.62 * s.drift);
      cut.groove += 0.68 * seam;
      cut.stain -= 0.19 * seam;
    }
    return cut;
  });
}

// The old whorls of a monkey puzzle leave interrupted folds around the stem.
BarkPattern folds(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(6), crease_rows = kind.period(23), rows = kind.period(11);
  return carved(kind, [=, &noise](const BarkSample& s, double, double v) {
    const double crease = noise.noise(s.x, s.y, columns, crease_rows) - 0.5;
    const double line = rows * v + 0.58 * s.grain + 0.31 * s.chip + 0.31 * crease + 0.12 * s.grit;
    const double fold = fadeWhole(line, 0.21) * clamp(0.63 + 1.36 * crease + 0.79 * s.grain);
    const double scale = fadeWhole(crease + 0.22 * s.chip, 0.13) * clamp(0.39 + 1.26 * s.drift);
    return BarkCut{.groove = 0.73 * fold + 0.46 * scale,
                   .lift = 0.18 * fadeWhole(line - 0.17, 0.18) + 0.21 * crease + 0.13 * s.chip,
                   .stain = 0.29 * s.grain + 0.25 * crease - 0.2 * fold,
                   .fleck = scale};
  });
}

// The pale grey skin of a kauri is dimpled as if by a hammer. Small round flakes drop from it and leave darker or
// rusty scars that soon turn grey again.
BarkPattern hammered(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(12), rows = kind.period(16);
  const int small_columns = kind.period(25), small_rows = kind.period(32);
  const int dent_columns = kind.period(24), dent_rows = kind.period(27), lines = kind.period(9);
  return carved(kind, [=, &noise](BarkSample& s, double u, double v) {
    const double a = u + 0.02 * s.grain + 0.004 * s.chip, b = v + 0.016 * s.drift + 0.004 * s.grit;
    const double dent = clamp(1.7 * noise.cells(a, b, dent_columns, dent_rows));
    const double plate = max(markAt(noise, a, b, columns, rows, 0.36),
                             markAt(noise, a + 0.27, b + 0.41, small_columns, small_rows, 0.3));
    const double scar = clamp(6 * plate + 1.3 * s.chip), rim = plate > 0 ? fadeWhole(clamp(plate) - 0.1, 0.1) : 0;
    const double rust = scar * clamp(2.6 * noise.noise(a, b, columns, rows) - 0.9);
    const double line = fadeWhole(lines * v + 0.4 * s.drift + 0.1 * s.grain, 0.022) *
                        clamp(3 * noise.noise(u, v, 7, lines) - 1.2);
    s.tint = {1.26 + 0.17 * rust, 1.34 - 0.09 * rust, 1.49 - 0.36 * rust};
    return BarkCut{.groove = 0.3 * rim + 0.3 * line,
                   .lift = -0.07 * dent - 0.05 * scar + 0.05 * s.chip,
                   .stain = 0.1 * s.drift + 0.08 * s.chip - 0.07 * dent - 0.12 * scar - 0.16 * line};
  });
}

// Thin flakes that fall off a yellowwood, and ochre sheets on a quiver tree.
BarkPattern flakes(const BarkKind& kind, const Noise& noise) {
  const bool is_quiver = kind.species == "Quiver Tree";
  const int columns = kind.period(is_quiver ? 9 : 8), rows = kind.period(is_quiver ? 7 : 8);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double islands = noise.noise(s.x, s.y, columns, rows) + 0.12 * s.chip + 0.049 * s.grit;
    const double plate = islands * 3.1;
    const double seam = fadeWhole(plate, 0.112), lip = fadeWhole(plate - 0.09, 0.108), age = floor(plate) / 3;
    return BarkCut{.groove = (is_quiver ? 0.72 : 0.56) * seam,
                   .lift = 0.155 * lip + 0.14 * age + 0.09 * s.chip,
                   .stain = (age - 0.5) * 0.46 + 0.23 * lip - 0.21 * seam,
                   .fleck = clamp(age + lip * 0.41)};
  });
}

// Torn sheaths of leaves that cross each other.
BarkPattern sheaths(const BarkKind& kind, const Noise& noise) {
  const int fibre_columns = kind.period(82), fibre_rows = kind.period(6), columns = kind.period(18);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double fibre = noise.noise(s.x + 0.013 * s.grain, s.y, fibre_columns, fibre_rows) - 0.5;
    const double folds = columns * s.x + 0.43 * s.drift + 0.083 * s.chip;
    const double locks = fadeWhole(37 * s.x + 15 * s.y + 0.48 * s.drift, 0.22) +
                         fadeWhole(48 * s.x - 17 * s.y + 0.64 * s.grain, 0.18);
    const double split = fadeWhole(folds, 0.175) * clamp(0.93 + 1.15 * s.grain);
    return BarkCut{.groove = 0.34 * split + 0.13 * locks,
                   .lift = 0.25 * fibre + 0.13 * locks,
                   .stain = 0.52 * fibre + 0.19 * locks + 0.18 * s.grain - 0.15};
  });
}

BarkPattern yewBark(const BarkKind& kind, const Noise& noise) {
  const int fibre_columns = kind.period(82), fibre_rows = kind.period(6), columns = kind.period(7);
  const int skin_columns = kind.period(13), skin_rows = kind.period(3);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double fibre = noise.noise(s.x + 0.013 * s.grain, s.y, fibre_columns, fibre_rows) - 0.5;
    const double folds = columns * s.x + 0.43 * s.drift + 0.083 * s.chip;
    const double split = fadeWhole(folds, 0.175) * clamp(0.93 + 1.15 * s.grain);
    const double rim = fadeWhole(folds - 0.136, 0.19);
    const double skin = 2.67 * (noise.noise(s.x, s.y, skin_columns, skin_rows) + 0.088 * s.chip);
    const double flap = fadeWhole(skin - 0.105, 0.135), flake = clamp(floor(skin) * 0.45);
    return BarkCut{.groove = 0.44 * fadeWhole(skin, 0.14) + 0.33 * split,
                   .lift = 0.21 * flap + 0.19 * rim,
                   .stain = 0.31 * flap + 0.46 * fibre + 0.41 * (flake - 0.48),
                   .fleck = flake};
  });
}

// Long splits with short cracks across.
BarkPattern splits(const BarkKind& kind, const Noise& noise) {
  const bool is_cabbage = kind.species == "Cabbage Tree", is_joshua = kind.species == "Joshua Tree";
  const bool is_monterey = kind.species == "Monterey Cypress";
  const int fibre_columns = kind.period(82), fibre_rows = kind.period(6);
  const int columns = kind.period(is_monterey ? 12 : 18), bend_rows = kind.period(is_joshua ? 8 : 4);
  const int scale_rows = kind.period(is_cabbage ? 27 : is_joshua ? 19 : 12);
  const double checks = is_cabbage || is_joshua ? 0.81 : is_monterey ? 0.36 : 0.14;
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double fibre = noise.noise(s.x + 0.013 * s.grain, s.y, fibre_columns, fibre_rows) - 0.5;
    const double folds = columns * s.x + 0.43 * s.drift + 0.083 * s.chip;
    const double bend = noise.noise(s.x, s.y, columns, bend_rows) - 0.5;
    const double line = folds + 0.95 * bend + 0.22 * fibre + 0.12 * s.grit;
    const double open = clamp(0.62 + 1.2 * s.grain + 0.72 * s.chip);
    const double split = fadeWhole(line, 0.175) * open, rim = fadeWhole(line - 0.136, 0.19) * open;
    const double scale = noise.noise(s.x, s.y, columns, scale_rows) - 0.5;
    const double cross =
        fadeWhole(scale + 0.19 * s.chip + 0.08 * s.grit, 0.12) * clamp((is_joshua ? 0.93 : 0.58) - 1.27 * s.drift);
    return BarkCut{.groove = (is_monterey ? 0.46 : 0.67) * split + checks * cross,
                   .lift = 0.17 * rim + 0.29 * fibre + 0.17 * bend + 0.22 * scale,
                   .stain = 0.12 * rim + 0.46 * fibre + 0.21 * s.drift - 0.21 * cross + 0.16 * s.chip,
                   .fleck = rim};
  });
}

// Rows of six-sided scars of fronds on a mamaku, each with a pale rim and small pits.
BarkPattern frondScars(const BarkKind& kind, const Noise& noise) {
  return carved(kind, [&noise](const BarkSample& s, double u, double v) {
    const double w = v * 6 + 0.05 * s.chip, foot = floor(w);
    double hex = 9, across = 0, along = 0;
    for (const double row : {foot, foot + 1}) {
      const double q = u * 6 + (int(row) & 1) * 0.5 + 0.06 * s.grain, dx = q - floor(q) - 0.5, dy = w - row;
      const double near = 2 * max(abs(dx), 0.5 * abs(dx) + 0.75 * abs(dy));
      if (near < hex) hex = near, across = dx, along = dy;
    }
    const double scar = clamp((0.66 - hex) * 9), rim = clamp(1 - abs(hex - 0.7) * 8), gap = clamp((hex - 0.86) * 7);
    const double pit =
        clamp(1 - 8 * min(std::hypot(across, along + 0.12), std::hypot(abs(across) - 0.17, along - 0.04)));
    const double fibre = noise.noise(s.x, s.y, 97, 23) - 0.5;
    return BarkCut{.groove = 0.62 * gap + 0.34 * pit,
                   .lift = 0.38 * rim + 0.12 * scar + 0.24 * fibre + 0.1 * s.grit,
                   .stain = 0.75 * rim + 0.42 * scar - 0.28 * gap - 0.4 * pit + 0.4 * fibre + 0.2 * s.drift};
  });
}

// Matted roots and fibres of the other tree ferns there. Whekī-ponga has the thickest and softest mat.
BarkPattern mattedRoots(const BarkKind& kind, const Noise& noise) {
  const bool is_thick = kind.species == "Whekī-ponga";
  const int columns = is_thick ? 83 : 119, rows = is_thick ? 9 : 15, tangle_rows = is_thick ? 21 : 37;
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double roots = noise.noise(s.x + 0.013 * s.grain, s.y, columns, rows) - 0.5;
    const double tangle = noise.noise(s.x + 0.03 * s.chip, s.y, 47, tangle_rows) - 0.5;
    const double line = clamp(1 - abs(roots + 0.15 * s.grit) * 7), knot = clamp(1 - abs(tangle) * 9);
    return BarkCut{.groove = 0.42 * line + 0.24 * knot,
                   .lift = 0.42 * roots + 0.3 * tangle + 0.2 * s.chip,
                   .stain = 0.7 * roots + 0.42 * tangle + 0.2 * s.drift - 0.08};
  });
}

}  // namespace

BarkPattern evergreenBark(const BarkKind& kind, const Noise& noise) {
  const std::string_view name = kind.species;
  if (kind.type == "fibrous") {
    if (name == "Mamaku") return frondScars(kind, noise);
    if (isOneOf(name, {"Whekī", "Whekī-ponga", "Kātote"})) return mattedRoots(kind, noise);
  }
  // A stout palm or cycad keeps the stubs of its old leaves down to the ground.
  if (kind.type == "ringed" && isOneOf(name, {"Jelly Palm", "Madagascar Cycad"})) return leafBases(kind, noise);
  if (!tables::evergreens(name).is("barkType", kind.type)) return {};
  if (name == "Tasmanian Tree Fern") return rootMat(kind, noise);
  if (isOneOf(name, {"Canary Island Date Palm", "Date Palm", "Bismarck Palm", "Doum Palm", "Silver Tree Fern"}))
    return leafBases(kind, noise);
  if (kind.type == "ringed" || isOneOf(name, {"Cuban Royal Palm", "Siberian Fir", "Dragon's Blood Tree"}))
    return rings(kind, noise);
  if (name == "Monkey Puzzle") return folds(kind, noise);
  if (name == "Kauri") return hammered(kind, noise);
  if (isOneOf(name, {"Quiver Tree", "Outeniqua Yellowwood"})) return flakes(kind, noise);
  if (name == "Windmill Palm") return sheaths(kind, noise);
  if (name == "English Yew") return yewBark(kind, noise);
  return splits(kind, noise);
}

}  // namespace treegen
