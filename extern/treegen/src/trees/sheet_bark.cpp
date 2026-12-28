// Bark that sheds in thin layers, and the stems of palms like canes. Torn edges are saw-toothed steps rather than
// lines of equal height, so that each layer has a bright lip above the skin that it lays bare. Both only shade the
// colour of the bark, which stays in charge. Ported from plants/sheet-bark.js.
#include "../table.hpp"
#include "bark_patterns.hpp"

namespace treegen {

using std::abs, std::floor, std::max, std::min;

namespace {

Tint tintOf(const Row& row, std::string_view name, const Tint& otherwise) {
  const std::vector<double> list = row.numbers(name);
  return list.size() == 3 ? Tint{list[0], list[1], list[2]} : otherwise;
}

// A random number for each cell of a grid that repeats.
struct Cell {
  Cell(const Noise& noise, double i, double j, int columns, int rows)
      : noise(noise), id(int(i - columns * floor(i / columns)) + columns * int(j - rows * floor(j / rows))) {}
  double random(int k) const { return noise.noise(id % 241 / 241.0, (k + id / 241) / 239.0, 241, 239); }
  const Noise& noise;
  int id;
};

}  // namespace

double poreAt(const Noise& noise, double u, double v, int columns, int rows, double density) {
  const double x = u * columns, y = v * rows, i = floor(x), j = floor(y);
  const Cell cell(noise, i, j, columns, rows);
  if (cell.random(7) > density) return 0;
  const double half = 0.17 + 0.29 * std::pow(cell.random(14), 1.2);
  const double dx = (x - i - half - 0.03 - (0.94 - 2 * half) * cell.random(21)) / half;
  const double dy = (y - j - 0.36 - 0.28 * cell.random(28)) / (0.13 + 0.17 * cell.random(35));
  return eased(1.9 * (1 - dx * dx - abs(dy)));
}

double markAt(const Noise& noise, double u, double v, int columns, int rows, double density, bool is_diamond) {
  const double x = u * columns, y = v * rows, i = floor(x), j = floor(y);
  const Cell cell(noise, i, j, columns, rows);
  if (cell.random(16) > density) return 0;
  const double half = 0.2 + 0.27 * cell.random(27);
  const double dx = abs(x - i - half - 0.02 - (0.96 - 2 * half) * cell.random(38)) / half;
  const double dy = abs(y - j - half - 0.02 - (0.96 - 2 * half) * cell.random(49)) / half;
  return max(0.0, 1 - (is_diamond ? dx + dy : std::sqrt(dx * dx + dy * dy)));
}

bool isSheet(std::string_view type, std::string_view species) {
  return type == "scroll" && species != "Himalayan Birch";
}

BarkPattern sheetBark(const BarkKind& kind, const Noise& noise) {
  if (!isSheet(kind.type, kind.species)) return {};
  const Row& skin = tables::bark_sheets(kind.species);
  const bool is_curl = skin.is("style", "curl"), is_layers = skin.is("style", "layers");
  const int columns = kind.period(skin.number("across", 5)), rows = kind.period(skin.number("along", 4));
  const double shed = skin.number("shed", 0.42), contrast = skin.number("contrast", 1);
  const Tint under = tintOf(skin, "under", {1.08, 0.9, 0.76}), lips = tintOf(skin, "lip", {1.16, 1.1, 1});
  const int pore_columns = kind.period(is_curl ? 9 : 11), pore_rows = kind.period(is_curl ? 46 : 41);
  const int film_rows = kind.period(is_curl ? 53 : 37), lamina_columns = kind.period(67);
  return [=, &noise, depth = kind.groove_depth](BarkSample& s, double u, double v) {
    const double x = u + 0.022 * s.drift + 0.004 * s.chip, y = v + 0.012 * s.drift + 0.004 * s.chip;
    // One sheet spans a period of `phase`. Its free margin is where that starts again.
    const double ragged = 0.18 * s.chip + 0.09 * s.grit, broad = noise.noise(x, y, columns, rows);
    double phase, reach;
    if (is_layers) {
      // Long slabs like paper split up the trunk and overlap sideways.
      phase = columns * x + 1.7 * (noise.noise(x, y, columns, rows * 2) - 0.5) + 0.9 * s.grain + 1.4 * ragged;
      reach = noise.noise(x, y, columns, rows * 4);
    } else if (is_curl) {
      phase = rows * y + 1.7 * (broad - 0.5) + 0.8 * s.grain + 1.2 * ragged;
      reach = noise.noise(x, y, columns * 2, rows);
    } else {
      // Broad sheets loosen in patches around skin that is whole elsewhere.
      const double age = 0.7 * broad + 0.3 * noise.noise(x, y, columns * 3, rows * 3);
      phase = rows * y + 3.4 * (age - 0.5) + 1.1 * s.grain + 1.7 * ragged;
      reach = noise.noise(x, y, columns * 2, rows * 2);
    }
    const double step = phase - floor(phase);
    const double torn = eased((reach - 1 + shed + (is_curl ? 0.14 : is_layers ? 0.33 : 0.2) + 0.4 * s.chip) * 7);
    const double edge = torn * eased(1 - step * (is_layers ? 9 : 11));
    const double bright = torn * eased(1 - abs(step - (is_layers ? 0.86 : 0.9)) * (is_layers ? 9 : 12));
    // The youngest skin is strongest beside the edge and weathers away from it.
    const double bare = torn * eased((is_layers ? 1.05 : 1.25) - step * 1.6) * (0.6 + 0.6 * broad);
    const double pores = is_curl ? poreAt(noise, u + 0.01 * s.grain, v + 0.007 * s.drift, pore_columns, pore_rows, 0.55)
                         : is_layers ? 0
                                     : 0.42 * poreAt(noise, u, v + 0.007 * s.drift, pore_columns, pore_rows, 0.3);
    const double film = noise.noise(u, y, 4, film_rows) - 0.5;
    const double lamina = is_layers ? noise.noise(x + 0.01 * s.chip, y, lamina_columns, 6) - 0.5 : 0;
    const double bloom = noise.noise(x, y, 9, 7) - 0.5;
    // Broad worn panes lie between the torn margins of loose sheets.
    const double pane =
        is_curl || is_layers
            ? 0
            : eased((noise.noise(x, y, columns, rows * 2) + 0.16 * s.chip + 0.1 * s.grit - 0.56) * 13);
    s.groove = clamp(contrast * (0.74 * edge + 0.13 * bare) + 0.3 * pores);
    s.relief = s.scar + depth * (contrast * (0.19 * torn * step + 0.17 * bright - 0.3 * edge) + 0.045 * film +
                                 0.24 * lamina + 0.05 * s.grain - 0.05 * pores);
    s.stain = 0.12 * bloom + 0.07 * pane + 0.09 * film + 0.2 * lamina - 0.24 * edge * contrast -
              (is_curl ? 0.27 : 0.16) * pores;
    s.tint.emplace();
    for (size_t c = 0; c < 3; c++)
      (*s.tint)[c] = 1 + contrast * (max(bare, 0.6 * pane) * (under[c] - 1) + bright * (lips[c] - 1));
    s.peel_roughness = 0.06 * bright - 0.11 * bare;
  };
}

// Small brittle scales fall from smooth bark and leave scars like a jigsaw. Fresh scars are paler. The older skin
// turns grey and thickens towards each broken rim. Planes shed larger plates than the other trees, whatever the
// scale of their grooves.
BarkPattern flakeBark(const BarkKind& kind, const Noise& noise) {
  const Row& plates = tables::bark_plates(kind.species);
  const bool is_plane = kind.type == "lace" && plates;
  if (kind.type != "mottled" && !is_plane) return {};
  const Row& tones = is_plane ? plates : tables::bark_flakes(kind.species);
  const Tint old = tintOf(tones, "0", {0.87, 0.88, 0.89}), bare = tintOf(tones, "1", {1.13, 1.1, 1.04});
  const Tint weathered = tintOf(tones, "2", {1.01, 0.97, 0.92});
  BarkKind size = kind;
  if (is_plane) size.groove_scale = 0.8, size.groove_depth = 1;
  const Noise::Period broad{size.period(6), size.period(5)}, medium{size.period(15), size.period(12)};
  const Noise::Period small{size.period(31), size.period(25)};
  const int columns = size.period(13), rows = size.period(11);
  return [=, &noise, depth = size.groove_depth](BarkSample& s, double u, double v) {
    const double x = u + 0.024 * s.drift + 0.017 * s.grain + 0.011 * s.chip;
    const double y = v + 0.021 * s.grain + 0.013 * s.chip;
    const double age = 0.5 * noise.noise(x, y, broad) + 0.35 * noise.noise(x, y, medium) +
                       0.15 * noise.noise(x, y, small) + 0.07 * s.chip + 0.05 * s.grit;
    const double fresh = eased((age - 0.565) * 34), worn = eased((age - 0.45) * 30) * (1 - fresh);
    const double rim = max(eased(1 - abs(age - 0.565) * 46), 0.7 * eased(1 - abs(age - 0.45) * 52));
    const double lip = eased(1 - abs(age - 0.541) * 50);
    // Thin cracks mark the next scales to lift within the skin that is left.
    const double seam = eased(1 - 7 * noise.cells(x, y, columns, rows)) * (1 - fresh) * clamp(0.3 + 2 * s.grain);
    s.groove = 0.42 * rim + 0.33 * seam;
    s.relief = s.scar + depth * (0.13 * (1 - fresh) - 0.05 * worn + 0.08 * lip + 0.05 * s.chip -
                                 0.17 * rim - 0.1 * seam);
    s.stain = 0.12 * s.drift + 0.09 * s.chip + 0.05 * lip - 0.1 * rim;
    s.tint.emplace();
    for (size_t c = 0; c < 3; c++)
      (*s.tint)[c] = (1 - worn - fresh) * old[c] + fresh * bare[c] + worn * weathered[c];
    s.peel_roughness = -0.1 * fresh;
  };
}

// Stems like canes are smooth between narrow scars of leaves.
BarkPattern caneBark(const BarkKind& kind, const Noise& noise) {
  const Row& cane = tables::bark_canes(kind.species);
  if (kind.type != "ringed" || !cane) return {};
  const int rows = kind.period(cane.number("0"));
  return [=, &noise, dark = cane.number("1"), depth = kind.groove_depth](BarkSample& s, double u, double v) {
    // Scars tilt a little and thicken where the sheath joined the stem.
    const double ring = rows * v + 0.16 * s.drift + 0.045 * s.grain + 0.016 * s.chip, step = ring - floor(ring);
    const double width = 0.05 + 0.045 * noise.noise(u, v, 5, rows);
    const double scar = eased(1 - min(step, 1 - step) / width), collar = eased(1 - abs(step - 0.17) * 9);
    const double checks = noise.noise(u + 0.004 * s.grain, v, 71, rows) - 0.5, bloom = noise.noise(u, v, 7, 5) - 0.5;
    s.groove = dark * 0.62 * scar;
    s.relief = depth * (0.12 * collar - 0.2 * scar + 0.05 * checks + 0.03 * s.grain);
    s.stain = -0.32 * dark * scar + 0.1 * collar + 0.17 * bloom + 0.1 * checks + 0.05 * s.chip + 0.04 * s.grit;
  };
}

}  // namespace treegen
