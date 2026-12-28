// From `countryFlowers` in plants/countries/index.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "Western Trillium\tform='whorl",
    "Twinflower\tform='twin",
    "Showy Fleabane\tform='daisy",
    "New England Aster\tform='rayBand",
    "Lanceleaf Coreopsis\tform='eye",
    "Prairie Smoke\tform='umbel",
    "Desert Marigold\tform='rayBand",
    "Boreal Bunchberry\tform='bunchberry",
    "Canada Mayflower\tform='mayflower",
    "Prairie Crocus\tform='pasque",
    "Tree Dahlia\tform='dahlia",
    "Mexican Sunflower\tform='daisy",
    "Pink Everlasting\tform='gerbera",
    "Swan River Daisy\tform='swan",
    "Japanese Gentian\tform='gentian",
    "Japanese Primrose\tform='candelabra",
    "Chinese Meadow Rue\tform='meadowRue",
    "Chinese Pink\tform='dianthus",
    "Scarlet Sage\tform='lip",
    "Cape Daisy\tform='daisy",
    "Blue Felicia\tform='felicia",
    "Ramsons\tform='starGlobe",
    "Primrose\tform='primrose",
    "Meadow Buttercup\tform='buttercup",
    "White Petunia\tform='petunia",
    "Violet Petunia\tform='petunia",
    "Red Petunia\tform='petunia",
    "Purpletop Vervain\tform='verbena",
    "Pink Wood Sorrel\tform='oxalis",
    "White Rain Lily\tform='chalice",
    "Madagascar Periwinkle\tform='periwinkle",
    "Gentiana sedifolia\tform='daisy",
    "Werneria nubigena\tform='daisy",
    "Gentianella hirculus\tform='chalice",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& country_flowers(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
