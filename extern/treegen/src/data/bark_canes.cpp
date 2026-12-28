// From `canes` in plants/sheet-bark.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "A\303\247a\303\255 Palm\t0=22\t1=0.8",
    "Solitary A\303\247a\303\255 Palm\t0=22\t1=0.8",
    "Walking Palm\t0=17\t1=0.8",
    "Iriartea deltoidea\t0=15\t1=0.8",
    "Oenocarpus bataua\t0=15\t1=0.9",
    "Quind\303\255o Wax Palm\t0=12\t1=1",
    "Ceroxylon vogelianum\t0=16\t1=1",
    "Peach Palm\t0=22\t1=0.9",
    "Bactris major\t0=27\t1=0.9",
    "Geonoma schottiana\t0=34\t1=0.8",
    "Geonoma undata\t0=30\t1=0.8",
    "Golden Cane Palm\t0=22\t1=0.8",
    "Madagascar Cane Palm\t0=22\t1=0.8",
    "Chrysalidocarpus decipiens\t0=19\t1=0.7",
    "Baron\342\200\231s Palm\t0=18\t1=0.8",
    "Large-leaved Dragon Tree\t0=46\t1=0.55",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& bark_canes(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
