// From `evergreenPresets` in plants/evergreens.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "Coconut Palm\tbarkType='ringed",
    "Canary Island Date Palm\tbarkType='ringed",
    "Date Palm\tbarkType='ringed",
    "Cuban Royal Palm\tbarkType='fine",
    "Chilean Wine Palm\tbarkType='ringed",
    "Bismarck Palm\tbarkType='ringed",
    "California Fan Palm\tbarkType='ringed",
    "Windmill Palm\tbarkType='fibrous",
    "Doum Palm\tbarkType='ringed",
    "Traveller\342\200\231s Tree\tbarkType='ringed",
    "Dragon's Blood Tree\tbarkType='fine",
    "Joshua Tree\tbarkType='fibrous",
    "Cabbage Tree\tbarkType='furrowed",
    "Quiver Tree\tbarkType='smooth",
    "Tasmanian Tree Fern\tbarkType='fibrous",
    "Silver Tree Fern\tbarkType='fibrous",
    "Italian Cypress\tbarkType='fibrous",
    "Monterey Cypress\tbarkType='furrowed",
    "Monkey Puzzle\tbarkType='scaly",
    "Siberian Fir\tbarkType='fine",
    "English Yew\tbarkType='fibrous",
    "Kauri\tbarkType='lace",
    "Outeniqua Yellowwood\tbarkType='plate",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& evergreens(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
