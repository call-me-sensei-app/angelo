// How bark splits, peels and flakes, for every type of bark and for species that have a pattern of their own. The
// same broad field of heights shapes the trunk and its pictures. Whole periods and a bend that comes back to where it
// began keep both axes without seams. Ported from bark-patterns.js.
#include "bark_patterns.hpp"

#include "../table.hpp"

namespace treegen {

using std::abs, std::cos, std::floor, std::max, std::min, std::sin;

namespace {

// Species with a pattern of their own, and the type of bark that has it. Whoever picks another type gets what is
// usual for that one.
struct NativeBark {
  std::string_view species, type;
};
constexpr NativeBark native_barks[] = {
    {"European Beech", "smooth"}, {"American Beech", "smooth"}, {"European Hornbeam", "smooth"},
    {"African Baobab", "smooth"}, {"Grandidier’s Baobab", "smooth"}, {"Indian Banyan", "smooth"},
    {"Moreton Bay Fig", "smooth"}, {"Sacred Fig", "smooth"}, {"Silk Floss Tree", "smooth"},
    {"Blue Palo Verde", "smooth"}, {"Fever Tree", "smooth"}, {"Common Box", "smooth"}, {"Sugar Maple", "shaggy"},
    {"Silver Maple", "shaggy"}, {"Red Maple", "lenticel"}, {"Japanese Maple", "lenticel"},
    {"Tibetan Cherry", "satin"}, {"Striped Maple", "satin"}, {"Red Snakebark Maple", "fibrous"},
    {"Sweet Chestnut", "reticulate"},
    {"American Elm", "reticulate"}, {"Black Walnut", "reticulate"}, {"Northern Red Oak", "reticulate"},
    {"Weeping Willow", "reticulate"}, {"Eastern Cottonwood", "diamond"}, {"Small-leaved Lime", "diamond"},
    {"Golden Ash", "diamond"}, {"Loop-root Mangrove", "box"}, {"Fiddle-leaf Fig", "fine"}, {"Lancewood", "fine"},
    {"Lilly Pilly", "fine"}, {"Sweet Orange", "fine"}, {"Tawa", "fine"}, {"Apricot Tree", "furrowed"},
    {"Chilean Firebush", "fine"},
    {"Golden Wattle", "fine"}, {"Golden Chain Tree", "fine"}, {"Persian Silk Tree", "fine"}, {"Tualang", "fine"},
    {"Silver Birch", "paper"}, {"Paper Birch", "paper"}, {"River Birch", "paper"}, {"Mountain Birch", "paper"},
    {"Himalayan Birch", "scroll"}, {"Quaking Aspen", "lenticel"}, {"Ginkgo", "reticulate"},
    {"Norway Spruce", "scaly"}, {"Black Spruce", "scaly"}, {"Norfolk Island Pine", "scaly"}, {"Paraná Pine", "scaly"},
    {"Sitka Spruce", "scaly"}, {"West Himalayan Spruce", "scaly"}, {"Wollemi Pine", "scaly"}, {"Bunya Pine", "scaly"},
    {"Mountain Pine", "scaly"}, {"White Spruce", "scaly"}, {"Red Spruce", "scaly"}, {"Engelmann Spruce", "scaly"},
    {"Serbian Spruce", "scaly"}, {"Oriental Spruce", "scaly"}, {"Blue Spruce", "scaly"}, {"European Larch", "scaly"},
    {"Japanese Larch", "scaly"}, {"Tamarack", "scaly"}, {"Western Redcedar", "fibrous"},
    {"Douglas Fir", "furrowed"}, {"Aleppo Pine", "plate"}, {"Bald Cypress", "fibrous"}, {"Dawn Redwood", "fibrous"},
    {"Coast Redwood", "fibrous"}, {"Giant Sequoia", "fibrous"},
};

// Across, along and forks are how often the splits repeat. Width is a fraction of the distance between them, and
// checks is how strong the cracks across are. A few species have numbers of their own.
struct Fractures {
  std::string_view name;
  int across, along, forks;
  double width, checks, rough;
};
constexpr Fractures fractures[] = {
    {"Douglas Fir", 10, 3, 26, 0.29, 0.16, 1.18},
    {"Aleppo Pine", 11, 5, 28, 0.2, 0.66, 1.05},
    {"Apricot Tree", 15, 9, 23, 0.23, 0.85, 1.0},
    {"furrowed", 18, 5, 32, 0.235, 0.24, 0.83},
    {"reticulate", 16, 6, 23, 0.245, 0.28, 0.93},
    {"diamond", 13, 5, 16, 0.29, 0.24, 0.83},
    {"plate", 14, 7, 32, 0.235, 0.88, 1.22},
    {"block", 10, 7, 23, 0.235, 0.91, 1.22},
    {"cork", 13, 5, 32, 0.29, 0.64, 1.8},
    {"shaggy", 17, 3, 34, 0.19, 0.24, 0.83},
};

// Zero at every whole number and one between them.
double ridge(double t) { return abs(t - rounded(t)) * 2; }

// What most have in common: how deep it is in the end.
template <typename Look>
BarkPattern carved(const BarkKind& kind, Look look) {
  return [look, depth = kind.groove_depth](BarkSample& s, double u, double v) {
    const BarkCut cut = look(s, u, v);
    s.groove = clamp(cut.groove);
    s.relief = s.scar + depth * (cut.lift - 0.56 * cut.groove + 0.1 * (s.face - 0.5));
    s.stain = cut.stain;
    s.fleck = cut.fleck;
  };
}

// Stress along the trunk opens long splits. Their width and depth vary independently, so that a split can taper out
// while the next one opens.
BarkPattern splitBark(const Fractures& usual, std::string_view pattern, const BarkKind& kind, const Noise& noise) {
  const bool is_block = kind.type == "block", is_cork = kind.type == "cork", is_shaggy = kind.type == "shaggy";
  const bool is_diamond = kind.type == "diamond", is_net = is_diamond || kind.type == "reticulate";
  const bool is_ginkgo = pattern == "Ginkgo", is_red_oak = pattern == "Northern Red Oak";
  const bool is_douglas = pattern == "Douglas Fir";
  const int columns = kind.period(usual.across), forks = kind.period(usual.forks);
  const int rows = kind.period(is_ginkgo ? 9 : usual.along);
  return [=, &noise, usual_width = usual.width, checks = usual.checks, rough = usual.rough,
          depth = kind.groove_depth](BarkSample& s, double, double) {
    const double splinter = noise.noise(s.x, s.y, 83, 14) - 0.5;
    const double ragged = rough * (0.15 * s.chip + 0.078 * s.grit + 0.16 * splinter);
    const double bend = noise.noise(s.x, s.y, columns, rows) - 0.5;
    const double lean = is_diamond ? 3 * s.y : is_net ? 2 * s.y : 0;
    const double axis = s.x * columns + 0.94 * bend + ragged + lean + 0.33 * s.grain;
    const double gap = abs(axis - rounded(axis));
    const double width = usual_width * (1.13 + 0.78 * s.grain + 0.52 * s.chip + 0.6 * splinter);
    const double open = clamp(0.78 + 1.55 * (s.face - 0.5) + 0.75 * s.chip);
    const double seam = fade(gap, width) * open, lip = fade(gap - width, width) * open;

    // Younger fractures cross the older ones on ash and elm. On plates, short cracks across stop the split at
    // uneven heights.
    const double fork = s.x * forks - lean + 1.54 * s.grain - 0.83 * bend + ragged;
    const double branch = fade(ridge(fork), is_diamond ? 0.53 : 0.41) *
                          clamp((is_net ? 0.8 : 0.54) - 1.23 * (s.face - 0.5) + 0.62 * s.chip);
    const double cross =
        noise.noise(s.x, s.y + 0.016 * bend, columns, is_block ? 19 : 32) + 0.097 * s.grit + 0.09 * splinter;
    const double check = fade(cross - 0.48, is_block ? 0.15 : 0.105) *
                         clamp((is_block ? 0.82 : 0.64) + 1.08 * s.chip - 0.63 * s.grain);
    const double split = max({seam, (is_net ? 0.97 : 0.63) * branch, checks * check});
    const double splinters = fade(splinter + 0.19 * s.grit, 0.127) * clamp(0.5 + s.grain + s.chip);
    const double lift = (is_shaggy ? 0.43 : 0.18) * lip + 0.23 * splinter + 0.19 * bend + 0.17 * rough * s.chip;
    s.edge = gap;
    s.groove = clamp(split + (is_cork ? 0.42 : 0.2) * splinters);
    s.relief = s.scar + depth * (lift + 0.18 * (s.face - 0.5) - 0.64 * s.groove);
    s.stain = 0.17 * s.grain + 0.12 * s.drift + (is_red_oak ? 0.34 * lip : is_ginkgo ? 0.21 * bend : 0.12 * splinter) +
              (is_block ? 0.23 * (cross - 0.5) : 0);
    s.fleck = is_shaggy ? lip : check * checks;
    if (is_douglas) {
      // Wide ridges of cork, with breaks the colour of cinnamon along their lips.
      s.relief += depth * (0.17 * lip - 0.21 * seam);
      s.fleck = clamp(lip + 0.45 * branch);
      s.stain += 0.17 * lip - 0.18 * seam;
    }
  };
}

// Rounded knobs of every size stand close together on a grey skin.
BarkPattern wartyBark(const BarkKind& kind, const Noise& noise) {
  const int sizes[] = {kind.period(13), kind.period(23), kind.period(41)};
  return [=, &noise, depth = kind.groove_depth](BarkSample& s, double u, double v) {
    const double a = u + 0.05 * s.drift + 0.022 * s.grain + 0.006 * s.chip;
    const double b = v + 0.05 * s.drift + 0.024 * s.grain + 0.006 * s.grit;
    double dome = 0;
    for (int i = 0; i < 3; i++) {
      const double mark = markAt(noise, a + 0.19 * i, b + 0.27 * i, sizes[i], int(rounded(1.6 * sizes[i])), 0.86);
      dome = max(dome, (1 - 0.2 * i) * (1 - square(1 - mark)));
    }
    const double foot = fade(dome - 0.12, 0.12);
    s.groove = clamp(0.42 * foot + 0.3 * fade(s.grain + 0.6 * s.chip, 0.05));
    s.relief = s.scar + depth * (0.4 * dome + 0.09 * s.chip + 0.05 * s.grit - 0.14 * foot);
    s.stain = 0.16 * (s.face - 0.5) + 0.2 * (dome - 0.4) + 0.08 * s.chip;
  };
}

// Separate warts of cork, which often run together into short upright ridges, stick out of the much smoother grey
// trunk of a hackberry.
BarkPattern corkStacks(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(15), rows = kind.period(9), layers = kind.period(43);
  return [=, &noise, depth = kind.groove_depth](BarkSample& s, double u, double v) {
    const double a = u + 0.03 * s.drift + 0.02 * s.grain + 0.03 * s.chip + 0.008 * s.grit;
    const double b = v + 0.02 * s.drift + 0.034 * s.chip + 0.012 * s.grit;
    const double mark = max(markAt(noise, a, b, columns, rows, 0.62),
                            0.9 * markAt(noise, a + 0.31, b + 0.43, 2 * columns, 2 * rows, 0.42));
    const double wart = clamp(3 * mark + 0.9 * s.chip * clamp(9 * mark)), crest = clamp(1.7 * mark);
    // Each wart is a stack of thin layers.
    const double step = fade(ridge(layers * v + 1.4 * s.grain + 0.4 * s.chip), 0.42) * wart;
    const double foot = mark > 0 ? fade(wart - 0.22, 0.22) : 0;
    s.groove = clamp(0.4 * step + 0.5 * foot);
    s.relief = s.scar + depth * (0.55 * wart + 0.4 * crest + 0.07 * s.chip - 0.2 * step - 0.16 * foot);
    s.stain = 0.14 * (s.face - 0.5) + 0.09 * s.grain + 0.07 * crest - 0.08 * foot;
    s.fleck = 0.14 * wart;
  };
}

// The long straight plates of a hickory hold on near the top and lift at their lower end.
BarkPattern liftedPlates(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(11), rows = kind.period(3);
  return [=, &noise, depth = kind.groove_depth](BarkSample& s, double u, double v) {
    const double wander = noise.noise(u, v, columns, rows * 3) - 0.5;
    const double column = columns * u + 0.11 * s.drift + 0.62 * wander + 0.13 * s.chip + 0.05 * s.grit;
    const double strip = floor(column);
    const double rand = noise.noise((strip - columns * floor(strip / columns)) / columns, 0.37, columns, 9);
    const double end = rows * v + rand * 5 + 0.09 * s.chip + 0.22 * wander + 0.12 * s.grain, step = end - floor(end);
    const double side = min(column - strip, 1 - column + strip);
    const double gap = fade(side, 0.15) * clamp(0.75 + 1.3 * s.grain + 0.5 * s.chip), foot = fade(step, 0.055);
    const double fibre = noise.noise(u + 0.004 * s.grain, v, 91, 9) - 0.5, lip = fade(step - 0.1, 0.09);
    s.edge = side;
    s.groove = clamp(max(0.95 * gap, foot) + 0.25 * fade(fibre - 0.2, 0.1));
    // Each lower end stands proud of the plate that begins beneath it.
    s.relief = s.scar + depth * (0.34 * square(1 - step) + 0.24 * fibre + 0.1 * s.chip +
                                 0.12 * fade(side - 0.17, 0.12) - 0.66 * max(gap, foot));
    s.stain = 0.16 * (rand - 0.5) + 0.13 * s.drift + 0.16 * fibre + 0.17 * lip;
    s.fleck = 0.1 * lip;
  };
}

// Small, squarish blocks in broken courses, like the back of a crocodile.
BarkPattern crocodileBark(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(17), rows = kind.period(kind.species == "Tamboti" ? 21 : 17);
  return [=, &noise, depth = kind.groove_depth](BarkSample& s, double, double) {
    const double row = rows * s.y + 0.5 * (noise.noise(s.x, s.y, columns, 5) - 0.5) + 0.16 * s.chip + 0.05 * s.grit;
    const double course = floor(row);
    const double shift = noise.noise((course - rows * floor(course / rows)) / rows, 0.31, rows, 7);
    const double column = columns * s.x + 1.4 * shift + 0.7 * s.grain + 0.2 * s.chip;
    const double a = abs(column - rounded(column)), b = abs(row - course - 0.5);
    const double gap = max(fade(a, 0.2), fade(0.5 - b, 0.19) * clamp(0.75 + 1.4 * s.grain + s.chip));
    const double dome = clamp(2.4 * a) * clamp(2.4 * (0.5 - b));
    s.edge = a;
    s.groove = gap;
    s.relief = s.scar + depth * (0.3 * dome + 0.12 * s.chip + 0.09 * shift - 0.62 * gap);
    s.stain = 0.22 * dome + 0.3 * (noise.noise(column / columns, course / rows, columns, rows) - 0.5) + 0.1 * s.drift;
  };
}

// Shallow vertical folds under a smooth outer skin.
BarkPattern fluted(const BarkKind& kind, const Noise& noise) {
  const bool is_hornbeam = kind.species == "European Hornbeam";
  const bool is_green = kind.species == "Fever Tree" || kind.species == "Blue Palo Verde";
  const int flute_columns = kind.period(is_hornbeam ? 13 : 8), flute_rows = kind.period(is_hornbeam ? 2 : 3);
  const int columns = kind.period(13), wrinkle_rows = kind.period(85), patch_rows = kind.period(16);
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double flutes = noise.noise(s.x, s.y, flute_columns, flute_rows);
    const double wrinkle = noise.noise(u, v + 0.012 * s.drift + 0.004 * s.grain, columns, wrinkle_rows);
    const double fold = fade(flutes - 0.23, 0.22), line = clamp((wrinkle + 0.065 * s.grit - 0.76) * 7);
    const double mottling = noise.noise(s.x, s.y, columns, patch_rows);
    BarkCut cut{.groove = 0.18 * line + (is_hornbeam ? 0.28 : 0.104) * fold,
                .lift = (is_hornbeam ? 0.39 : 0.14) * (flutes - 0.5) + 0.039 * wrinkle,
                .stain = 0.24 * (flutes - 0.5) + 0.153 * (mottling - 0.5) - 0.117 * line};
    if (is_green) cut.stain += 0.12 * fade(mottling - 0.68, 0.19);
    return cut;
  });
}

// Narrow pale streaks run in pieces along the trunk and bend around scars.
BarkPattern striped(const BarkKind& kind, const Noise& noise) {
  const bool is_green = kind.species == "Striped Maple";
  const int columns = kind.period(is_green ? 19 : 24), rows = kind.period(2);
  const double strength = is_green ? 0.7 : 1.05;
  return carved(kind, [=, &noise](const BarkSample& s, double u, double) {
    const double column = u + 0.021 * s.drift + 0.006 * s.grain + 0.002 * s.chip;
    const double stripe = fade(noise.cells(column, s.y, columns, rows), 0.19);
    const double streak = stripe * clamp(strength + 1.6 * s.grain + 0.4 * s.chip);
    return BarkCut{.lift = 0.055 * streak + 0.04 * s.grain,
                   .stain = 0.89 * streak + 0.23 * (s.face - 0.5),
                   .fleck = streak};
  });
}

// Polished skin between tan bands of cork. Thin ribbons lift beside them.
BarkPattern cherryBark(const BarkKind& kind, const Noise& noise) {
  const int pore_columns = kind.period(4), pore_rows = kind.period(31), sheet_rows = kind.period(13);
  const int small_columns = kind.period(13), small_rows = kind.period(57);
  const int film_columns = kind.period(3), film_rows = kind.period(37);
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double yy = v + 0.009 * s.drift + 0.003 * s.grain + 0.001 * s.grit;
    const double pore = poreAt(noise, u, yy, pore_columns, pore_rows, 0.6);
    const double small = poreAt(noise, u + 0.31, yy + 0.17, small_columns, small_rows, 0.34);
    const double film = noise.noise(u, yy, film_columns, film_rows) - 0.5;
    const double sheet = noise.noise(u, yy, pore_columns, sheet_rows) + 0.05 * s.chip;
    const double torn = clamp((sheet - 0.71) * 26), rim = fade(sheet - 0.71, 0.035);
    return BarkCut{.groove = 0.12 * pore + 0.36 * rim,
                   .lift = 0.2 * pore + 0.1 * small + 0.1 * rim - 0.08 * torn + 0.05 * film,
                   .stain = 0.26 * film + 0.22 * pore + 0.12 * small + 0.14 * torn - 0.13 * rim,
                   .fleck = clamp(pore + 0.62 * small + 0.34 * rim)};
  });
}

// Rows of pores around the trunk.
BarkPattern banded(const BarkKind& kind, const Noise& noise) {
  const bool is_japanese = kind.species == "Japanese Maple", is_red = kind.species == "Red Maple";
  const int mark_columns = kind.period(21), mark_rows = kind.period(109);
  const int stripe_columns = kind.period(3), stripe_rows = kind.period(31), seam_columns = kind.period(19);
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double yy = v + 0.009 * s.drift + 0.003 * s.grain + 0.001 * s.grit;
    const double mark = noise.noise(u, yy, mark_columns, mark_rows);
    const double dash = clamp((mark + 0.039 * s.grit - 0.703) * 9), lip = fade(mark - 0.694, 0.091);
    if (is_red) {
      // Older trunks break into long grey plates with scattered pores.
      const double seam = ridge(s.x * seam_columns + 0.82 * s.grain + 0.27 * s.chip + 0.09 * s.grit);
      const double crack = fade(seam, 0.22) * clamp(0.57 - 0.91 * s.drift + 0.59 * s.grain + 0.46 * s.chip);
      return BarkCut{.groove = 0.094 * dash + crack,
                     .lift = 0.12 * fade(seam - 0.24, 0.24) + 0.17 * s.grain,
                     .stain = 0.22 * (s.face - 0.5) + 0.16 * s.chip - 0.09 * dash - 0.12 * crack,
                     .fleck = lip * 0.23};
    }
    const double stripe = noise.noise(u, yy, stripe_columns, stripe_rows);
    BarkCut cut{.groove = 0.38 * dash,
                .lift = 0.13 * lip + 0.12 * (stripe - 0.5) + 0.06 * s.grain,
                .stain = 0.136 * (stripe - 0.5) + lip * 0.17 - 0.26 * dash,
                .fleck = lip};
    if (is_japanese) {
      cut.groove *= 0.32;
      cut.lift *= 0.45;
      cut.stain = 0.26 * cut.stain + 0.15 * s.grain;
      cut.fleck *= 0.19;
    }
    return cut;
  });
}

BarkPattern fineGrained(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(28), crack_rows = kind.period(9), slit_rows = kind.period(118);
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double crack = noise.cells(s.x, s.y, columns, crack_rows);
    const double slit = noise.noise(u, v + 0.01 * s.grain, columns, slit_rows), dash = clamp((slit - 0.78) * 8);
    return BarkCut{.groove = 0.39 * fade(crack, 0.16) * clamp(0.58 + 0.93 * s.drift) + 0.19 * dash,
                   .lift = 0.09 * s.grain + 0.051 * s.chip,
                   .stain = -0.2 * dash + 0.12 * s.grain + 0.19 * (s.face - 0.5)};
  });
}

// Fine pores follow the girth, even where a knot bends the grain.
BarkPattern aspenBark(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(28), rows = kind.period(134);
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double yy = v + 0.016 * s.drift + 0.006 * s.grain + 0.0018 * s.grit;
    const double pores = noise.noise(u, yy, columns, rows), dash = clamp((pores + 0.078 * s.chip - 0.77) * 9);
    const double eye = clamp(s.wound + s.core);
    return BarkCut{.groove = 0.26 * dash + 0.39 * eye,
                   .lift = 0.047 * fade(pores - 0.71, 0.09) + 0.025 * s.chip,
                   .stain = -0.29 * dash - 0.54 * eye - 0.21 * s.collar};
  });
}

// The same pores on overlapping sheets. They lay bare cinnamon bark on River Birch, and darker patches that stay on
// Silver and Mountain Birch.
BarkPattern birchBark(const BarkKind& kind, const Noise& noise) {
  const bool is_river = kind.species == "River Birch", is_smooth = kind.species == "Himalayan Birch";
  const bool is_silver = kind.species == "Silver Birch", is_mountain = kind.species == "Mountain Birch";
  const int pore_columns = kind.period(is_smooth ? 11 : 17), pore_rows = kind.period(134);
  const int columns = kind.period(is_river ? 11 : 6), rows = kind.period(is_smooth ? 9 : 15);
  const double tear = is_river ? 0.55 : is_mountain ? 0.64 : is_silver ? 0.73 : 0.775;
  const double dark = is_smooth ? 0.12 : is_mountain ? 0.55 : is_silver ? 0.51 : 0.19;
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double yy = v + 0.016 * s.drift + 0.006 * s.grain + 0.0018 * s.grit;
    const double pores = noise.noise(u, yy, pore_columns, pore_rows);
    const double dash = clamp((pores + 0.078 * s.chip - 0.735) * 9);
    const double sheet = noise.noise(s.x, yy + (is_river ? 0.039 : 0.013) * s.chip, columns, rows) +
                         (is_river ? 0.33 : 0.122) * s.chip + 0.096 * s.grit;
    const double peeled = clamp((sheet - tear) * 18);
    const double edge = fade(sheet - tear, 0.053), lip = fade(sheet - tear + 0.07, 0.086);
    return BarkCut{.groove = 0.39 * dash + (is_river ? 0.62 : 0.3) * edge + dark * 0.53 * peeled,
                   .lift = 0.047 * fade(pores - 0.71, 0.09) + 0.025 * s.chip +
                           ((is_river ? 0.22 : is_smooth ? 0.036 : 0.11) * lip - 0.067 * peeled),
                   .stain = -dark * peeled - 0.3 * dash + 0.1 * lip - 0.047 + 0.12 * (sheet - 0.5),
                   .fleck = peeled};
  });
}

// Deep, long furrows that divide into narrow stringy splinters.
BarkPattern redwoodBark(const BarkKind& kind, const Noise& noise) {
  const bool is_giant = kind.species == "Giant Sequoia", is_dawn = kind.species == "Dawn Redwood";
  const bool is_bald = kind.species == "Bald Cypress";
  const int columns = kind.period(is_giant ? 10 : is_dawn ? 19 : is_bald ? 22 : 14);
  const int rows = kind.period(is_bald ? 4 : 2);
  const int rib_columns = kind.period(is_giant ? 77 : 96), rib_rows = kind.period(is_dawn ? 13 : 7);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double bend = noise.noise(s.x, s.y, columns, rows) - 0.5;
    const double ribs = noise.noise(s.x + 0.006 * s.chip, s.y, rib_columns, rib_rows);
    const double grooves = ridge(columns * s.x + 0.78 * bend + 0.29 * (ribs - 0.5) + 0.14 * s.chip);
    const double seam = fade(grooves, is_giant ? 0.57 : is_bald ? 0.29 : 0.43) * clamp(0.79 + s.grain + 0.54 * s.chip);
    return BarkCut{.groove = clamp(0.91 * seam + 0.33 * fade(ribs - 0.78, 0.17)),
                   .lift = 0.14 * fade(grooves - 0.31, 0.3) + 0.34 * (ribs - 0.5),
                   .stain = 0.18 * s.grain + 0.26 * (ribs - 0.5) - 0.08 * seam};
  });
}

// An old Wollemi Pine carries soft round knobs of uneven size.
BarkPattern knobbed(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(53), rows = kind.period(46);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double bumps = noise.noise(s.x + 0.004 * s.chip, s.y, columns, rows);
    const double dome = eased((bumps - 0.37 + 0.13 * s.grain) * 2.2);
    return BarkCut{.groove = 0.39 * (1 - dome) * clamp(1 - 1.42 * bumps),
                   .lift = 0.41 * dome + 0.095 * s.chip,
                   .stain = 0.19 * s.grain + 0.23 * (dome - 0.5) + 0.22 * s.chip};
  });
}

// Overlapping scales show a broken lip on just one side of a flake.
BarkPattern spruceBark(const BarkKind& kind, const Noise& noise) {
  const bool is_flat = kind.species == "Paraná Pine";
  const int columns = kind.period(is_flat ? 12 : 24), rows = kind.period(is_flat ? 31 : 22);
  const int scale_columns = kind.period(39), scale_rows = kind.period(51);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double layer = noise.noise(s.x, s.y, columns, rows);
    const double scale = noise.noise(s.x, s.y, scale_columns, scale_rows) - 0.5;
    const double margin = layer + 0.32 * scale + 0.16 * s.chip + 0.06 * s.grit - 0.49;
    const double worn = clamp(0.47 + 1.46 * s.grain + 1.27 * scale + 0.84 * s.chip);
    return BarkCut{.groove = 0.73 * fade(margin, 0.11) * worn + 0.21 * fade(scale, 0.1),
                   .lift = 0.23 * fade(margin - 0.14, 0.16) * worn + 0.34 * scale,
                   .stain = 0.17 * s.grain + 0.24 * s.chip + 0.23 * scale + 0.16 * (s.face - 0.5)};
  });
}

BarkPattern larchBark(const BarkKind& kind, const Noise& noise) {
  const bool is_fine = kind.species == "Tamarack", is_flaky = kind.species == "Japanese Larch";
  const int columns = kind.period(is_fine ? 34 : is_flaky ? 26 : 20);
  const int rows = kind.period(is_fine ? 19 : is_flaky ? 11 : 6);
  const int flake_columns = kind.period(14), flake_rows = kind.period(21);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double edge = noise.noise(s.x, s.y, columns, rows) + 0.25 * s.chip + 0.09 * s.grit - 0.51;
    const double rim = fade(edge, is_flaky ? 0.09 : 0.12) * clamp(0.71 + s.grain + 0.58 * s.chip);
    const double flake = clamp((noise.noise(s.x, s.y, flake_columns, flake_rows) + 0.1 * s.grit - 0.61) * 7);
    return BarkCut{.groove = clamp(rim * 0.91 + 0.27 * flake),
                   .lift = 0.16 * s.face + 0.11 * s.chip + (is_flaky ? 0.21 : 0.09) * fade(edge - 0.12, 0.13),
                   .stain = 0.24 * s.grain + 0.16 * s.chip - 0.17 * flake,
                   .fleck = flake};
  });
}

// The bark of bloodwoods, a mosaic that stays on the tree.
BarkPattern mosaic(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(13), rows = kind.period(9);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double column = s.x * columns + 0.21 * s.grain + 0.06 * s.chip;
    const double row = s.y * rows + 0.54 * noise.noise(floor(column) / columns, s.y, columns, 3) + 0.075 * s.chip;
    return BarkCut{.groove = max(fade(ridge(column), 0.25), fade(ridge(row), 0.21)),
                   .lift = 0.18 * min(ridge(column), ridge(row))};
  });
}

// The nearly black outer bark of a mangrove splits across between smooth patches.
BarkPattern crossSplit(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(9), rows = kind.period(57);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double line = noise.noise(s.x, s.y + 0.012 * s.drift, columns, rows) + 0.09 * s.grit;
    const double groove = 0.74 * fade(line - 0.52, 0.16) * clamp(0.52 + 1.68 * s.grain + s.chip);
    return BarkCut{.groove = groove, .lift = 0.085 * s.grain + 0.14 * s.chip, .stain = 0.21 * s.drift - 0.13 * groove};
  });
}

// Long, torn strips of inner bark with finer fibres in each of them.
BarkPattern cedarBark(const BarkKind& kind, const Noise& noise) {
  const int columns = kind.period(21), rows = kind.period(2);
  const int fibre_columns = kind.period(108), fibre_rows = kind.period(6);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double strand = s.x + 0.009 * s.grain + 0.002 * s.grit, split = noise.cells(strand, s.y, columns, rows);
    const double fibre = noise.noise(strand, s.y, fibre_columns, fibre_rows) - 0.5;
    const double loose = fade(fibre + 0.09 * s.grit, 0.12) * clamp(0.62 + s.grain + 0.6 * s.chip);
    return BarkCut{.groove = clamp(0.84 * fade(split, 0.18) + 0.42 * loose),
                   .lift = 0.56 * fibre + 0.16 * fade(split - 0.22, 0.21),
                   .stain = 0.33 * s.drift + 0.22 * s.grain + 0.28 * fibre,
                   .fleck = clamp(0.47 + 1.45 * fibre - 0.6 * s.drift)};
  });
}

// Long fibres: ironbark, box, stringybark and other fibrous bark.
BarkPattern fibrous(const BarkKind& kind, const Noise& noise) {
  const bool is_iron = kind.type == "ironbark", is_stringy = kind.type == "stringybark", is_box = kind.type == "box";
  const int seam_columns = kind.period(is_iron ? 17 : is_box ? 23 : 31);
  const int seam_rows = kind.period(is_box ? 8 : is_iron ? 4 : 3);
  const int columns = kind.period(is_stringy ? 118 : 64), rows = kind.period(is_stringy ? 4 : 9);
  const int tear_rows = kind.period(9);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double seam = fade(noise.cells(s.x, s.y, seam_columns, seam_rows), is_iron ? 0.38 : is_box ? 0.24 : 0.2);
    const double fibres = noise.noise(s.x + 0.002 * s.grit, s.y, columns, rows);
    const double tear = fade(ridge(3 * (s.y * tear_rows) + 0.5 * s.grain + 0.1 * s.chip), 0.18);
    if (is_iron)
      return BarkCut{.groove = clamp(seam + 0.3 * fade(fibres - 0.41, 0.18) + 0.26 * tear),
                     .lift = 0.26 * s.face + 0.12 * s.chip,
                     .stain = -0.16 + 0.2 * s.grain};
    if (is_box)
      return BarkCut{.groove = max(seam, 0.65 * tear),
                     .lift = 0.16 * s.chip + 0.12 * fibres,
                     .stain = 0.1 * s.grain + 0.11 * s.face};
    const double loose = fade(fibres - 0.53, is_stringy ? 0.12 : 0.24);
    return BarkCut{.groove = clamp(seam * (is_stringy ? 0.62 : 0.35) + 0.37 * loose),
                   .lift = (is_stringy ? 0.49 : 0.29) * (fibres - 0.5) + 0.09 * s.face,
                   .stain = is_stringy ? 0.31 * s.grain + 0.22 * loose : 0.14 * s.face};
  });
}

BarkPattern scaly(const BarkKind& kind) {
  const int columns = kind.period(13), rows = kind.period(9);
  return carved(kind, [=](const BarkSample& s, double, double) {
    const double v = s.y * rows, side = ridge(s.x * columns + 0.26 * sin(v * 2 * PI));
    const double lip = ridge(v + 0.39 * square(side) + 0.22 * s.chip);
    return BarkCut{.groove = max(fade(lip, 0.26), 0.62 * fade(side, 0.23)),
                   .lift = 0.19 * s.face + 0.17 * fade(lip - 0.32, 0.31),
                   .stain = 0.14 * cos(2 * PI * v)};
  });
}

// Skin like that of a cherry: tan pores of cork in short rows around the trunk. On a sweet birch they are long and pale
// and ring the dark bark.
BarkPattern satinBark(const BarkKind& kind, const Noise& noise) {
  const bool is_birch = kind.species == "Sweet Birch";
  const int pore_columns = kind.period(7), pore_rows = kind.period(23);
  const int small_columns = kind.period(17), small_rows = kind.period(67);
  const int film_columns = kind.period(4), film_rows = kind.period(43), line_columns = kind.period(5);
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double yy = v + 0.009 * s.drift + 0.003 * s.grain;
    const double pore = poreAt(noise, u, yy, pore_columns, pore_rows, 0.6);
    const double small = poreAt(noise, u + 0.37, yy + 0.21, small_columns, small_rows, 0.3);
    const double film = noise.noise(u, yy, film_columns, film_rows) - 0.5;
    if (is_birch) {
      const double line = max({pore, 0.8 * small, poreAt(noise, u + 0.11, yy + 0.4, line_columns, film_rows, 0.5)});
      return BarkCut{.groove = 0.1 * line,
                     .lift = 0.17 * line + 0.05 * film,
                     .stain = 0.14 * film + 0.08 * s.drift + 0.85 * line,
                     .fleck = 0.5 * line};
    }
    return BarkCut{.groove = 0.15 * pore,
                   .lift = 0.15 * pore + 0.07 * small + 0.05 * film + 0.05 * s.grain,
                   .stain = 0.17 * film + 0.14 * s.drift + 0.4 * pore + 0.2 * small,
                   .fleck = 0.45 * pore + 0.2 * small};
  });
}

// Dark diamonds in loose rows, and small dashes, on the clean pale skin of an aspen.
BarkPattern diamondMarks(const BarkKind& kind, const Noise& noise) {
  const bool is_bigtooth = kind.species == "Bigtooth Aspen";
  const int columns = kind.period(is_bigtooth ? 11 : 7), rows = kind.period(is_bigtooth ? 27 : 23);
  const int dash_columns = kind.period(17), dash_rows = kind.period(57);
  const int wrinkle_columns = kind.period(9), wrinkle_rows = kind.period(83);
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double yy = v + 0.01 * s.drift + 0.004 * s.grain + 0.001 * s.grit;
    const double wrinkle = noise.noise(u, yy, wrinkle_columns, wrinkle_rows) - 0.5;
    const double eye = clamp(3 * markAt(noise, u + 0.006 * s.chip, yy, columns, rows, 0.33, true));
    const double mark = max(eye, 0.75 * poreAt(noise, u, yy, dash_columns, dash_rows, 0.36));
    return BarkCut{.groove = 0.42 * mark,
                   .lift = 0.05 * fade(eye - 0.35, 0.35) + 0.03 * wrinkle + 0.03 * s.grain,
                   .stain = 0.09 * s.drift + 0.06 * s.grain + 0.05 * wrinkle - 0.52 * mark};
  });
}

// Pores on a smooth skin.
BarkPattern porous(const BarkKind& kind, const Noise& noise) {
  const bool is_smooth = kind.type == "smooth";
  const double strength = is_smooth ? 0.3 : 1, density = is_smooth ? 0.3 : 0.55;
  const int columns = kind.period(is_smooth ? 19 : 11), rows = kind.period(is_smooth ? 73 : 37);
  const int wrinkle_columns = kind.period(9), wrinkle_rows = kind.period(83);
  return carved(kind, [=, &noise](const BarkSample& s, double u, double v) {
    const double yy = v + 0.01 * s.drift + 0.004 * s.grain + 0.001 * s.grit;
    const double pore = poreAt(noise, u, yy, columns, rows, density);
    const double wrinkle = noise.noise(u, yy, wrinkle_columns, wrinkle_rows) - 0.5;
    return BarkCut{.groove = 0.3 * pore * strength,
                   .lift = strength * (0.09 * pore + 0.06 * wrinkle) + 0.065 * s.grain,
                   .stain = 0.12 * s.drift + 0.1 * s.grain + 0.11 * wrinkle - 0.31 * pore * strength};
  });
}

// Fine lines wrap a swollen trunk that stores water: `girdle` in plants/sheet-bark.js.
BarkPattern girdled(BarkPattern skin, const BarkKind& kind, const Noise& noise) {
  constexpr double strength = 0.7;
  return [skin = std::move(skin), rows = kind.period(5), &noise](BarkSample& s, double u, double v) {
    skin(s, u, v);
    const double line = rows * v + 0.34 * s.drift + 0.06 * s.grain, near = abs(line - rounded(line));
    const double mark = eased(1 - near / (0.035 + 0.05 * noise.noise(u, v, 6, rows))) *
                        eased(0.4 + 2.4 * noise.noise(u, v, 4, rows));
    s.groove = clamp(s.groove + 0.5 * strength * mark);
    s.relief += strength * (0.12 * eased(1 - abs(near - 0.1) * 11) - 0.17 * mark);
    s.stain -= 0.24 * strength * mark;
  };
}

// The bases of thorns stay and stand proud of the cork around them. Each lies within a cell of its own, so that even
// its raised collar repeats without seams. From barkField in bark.js.
BarkPattern thorny(BarkPattern skin, int count, bool has_spines, const Noise& noise) {
  struct Base {
    double x, y, size;
  };
  std::vector<Base> bases;
  for (int i = 0; i < count * count; i++) {
    const auto rand = [&](int k) { return noise.noise(i / 97.0, k / 59.0, 97, 59); };
    const double size = rand(1) < 0.3 ? 0 : 0.105 + 0.143 * rand(2), pad = 1.23 * size;
    bases.push_back({pad + (1 - 2 * pad) * rand(3), pad + (1 - 2 * pad) * rand(4), size});
  }
  const double dark = has_spines ? 0.62 : 0.36, tip = has_spines ? 0.05 : 0.66;
  return [=, skin = std::move(skin), bases = std::move(bases)](BarkSample& s, double u, double v) {
    skin(s, u, v);
    const double a = (u + s.drift * 0.084 + s.chip * 0.006) * count, b = (v + s.grain * 0.047) * count;
    const auto wrapped = [count](double cell) { return size_t(cell - count * floor(cell / count)); };
    const Base& base = bases[wrapped(floor(b)) * size_t(count) + wrapped(floor(a))];
    if (base.size <= 0) return;
    const double d = std::hypot(a - floor(a) - base.x, b - floor(b) - base.y) / base.size;
    const double boss = max(0.0, 1 - d), cover = eased(boss * 4);
    const double collar = 1 - eased(abs(d - 0.87) * 5), rim = 1 - eased(abs(d - 1.02) * 5);
    s.relief = s.relief * (1 - cover) + 0.91 * boss + 0.17 * collar;
    s.groove = max(s.groove * (1 - cover), 0.86 * rim);
    s.stain += 0.21 * collar - dark * eased((boss - tip) * 4);
  };
}

// Bark that comes off in shells or ribbons.
BarkPattern shelled(const BarkKind& kind, const Noise& noise) {
  const bool is_lace = kind.type == "lace", is_long = kind.type == "ribbon", is_pale = kind.type == "scribbly";
  const int cell_columns = kind.period(13), cell_rows = kind.period(9);
  const int columns = kind.period(is_long ? 21 : 8), rows = kind.period(is_long ? 3 : 7);
  return carved(kind, [=, &noise](const BarkSample& s, double, double) {
    const double patch = is_lace ? noise.cells(s.x, s.y, cell_columns, cell_rows) * 0.48 + 0.3 * s.face + 0.14 * s.grain
                                 : noise.noise(s.x, s.y, columns, rows) + 0.18 * s.chip + 0.07 * s.grit;
    const double terrace = patch * (is_lace ? 6 : 4), step = ridge(terrace);
    const double layer = clamp((floor(terrace) + 0.5) / 4);
    BarkCut cut{.groove = fade(step, 0.2) * (is_long ? 0.39 : 0.115),
                .lift = (is_long ? 0.18 : 0.062) * layer + 0.12 * fade(step - 0.27, 0.2),
                .stain = (layer - 0.45) * (is_pale ? 0.32 : is_long ? 0.87 : 1.12),
                .fleck = 1 - layer};
    if (is_pale) {
      // The winding gallery of a larva turns back in a narrow, broken band.
      const double v = s.y * cell_rows;
      const double line = s.x * cell_columns + 0.32 * sin(2 * PI * v) + 0.085 * sin(6 * PI * v) + 0.4 * s.grain;
      const double track = fade(ridge(line), 0.1) * clamp((noise.noise(s.x, s.y, cell_columns, 4) - 0.62) * 10);
      cut.stain -= track * 0.73;
      cut.groove += track * 0.24;
    }
    return cut;
  });
}

// What is special to a species on its own type of bark.
BarkPattern nativeBark(const BarkKind& kind, const Noise& noise) {
  const std::string_view type = kind.type, species = kind.species;
  if (tables::broadleaves(species)) {
    if (type == "smooth") return fluted(kind, noise);
    if (species == "Tibetan Cherry") return cherryBark(kind, noise);
    if (type == "lenticel" || type == "satin") return banded(kind, noise);
    if (type == "fine") return fineGrained(kind, noise);
    return crossSplit(kind, noise);
  }
  if (species == "Striped Maple" || species == "Red Snakebark Maple") return striped(kind, noise);
  if (species == "Western Redcedar") return cedarBark(kind, noise);
  if (species == "Quaking Aspen") return aspenBark(kind, noise);
  if (species.ends_with(" Birch")) return birchBark(kind, noise);
  if (type == "fibrous") return redwoodBark(kind, noise);
  if (species == "Wollemi Pine") return knobbed(kind, noise);
  if (species == "Tamarack" || species.ends_with(" Larch")) return larchBark(kind, noise);
  return spruceBark(kind, noise);
}

}  // namespace

BarkPattern woodyBark(const BarkKind& kind, const Noise& noise) {
  const std::string_view type = kind.type, species = kind.species;
  if (type == "cork" && species == "Operculicarya pachypus") return wartyBark(kind, noise);
  if (type == "cork" && species == "Hackberry") return corkStacks(kind, noise);
  if (type == "shaggy" && (species == "Shagbark Hickory" || species == "Shellbark Hickory"))
    return liftedPlates(kind, noise);
  if (type == "block") {
    if (species == "Tamboti" || species == "American Persimmon") return crocodileBark(kind, noise);
    if (species == "Red Bloodwood" || species == "Marri") return mosaic(kind, noise);
  }
  if (type == "fine" && species == "Sandbox Tree") return thorny(fineGrained(kind, noise), 13, true, noise);
  const auto native = std::ranges::find(native_barks, species, &NativeBark::species);
  const bool is_native = native != std::end(native_barks) && native->type == type;
  if (const auto usual = std::ranges::find(fractures, type, &Fractures::name); usual != std::end(fractures)) {
    const std::string_view pattern = is_native ? species : type;
    const auto own = std::ranges::find(fractures, pattern, &Fractures::name);
    const BarkPattern split = splitBark(own != std::end(fractures) ? *own : *usual, pattern, kind, noise);
    const int thorns = type != "cork"                   ? 0
                       : species == "Knob Thorn"        ? 5
                       : species == "Small Knobwood"    ? 7
                       : species == "Sacred Coral Tree" ? 9
                                                        : 0;
    return thorns ? thorny(split, thorns, false, noise) : split;
  }
  if (is_native) return nativeBark(kind, noise);
  if (isOneOf(type, {"ironbark", "box", "stringybark", "fibrous"})) return fibrous(kind, noise);
  if (type == "scaly") return scaly(kind);
  if (type == "satin") return satinBark(kind, noise);
  if (type == "lenticel" && (species == "European Aspen" || species == "Bigtooth Aspen"))
    return diamondMarks(kind, noise);
  if (type == "smooth" && species == "Cavanillesia platanifolia") return girdled(porous(kind, noise), kind, noise);
  if (type == "lenticel" || type == "smooth") return porous(kind, noise);
  if (isOneOf(type, {"spotted", "lace", "scribbly", "ribbon"})) return shelled(kind, noise);
  return {};
}

}  // namespace treegen
