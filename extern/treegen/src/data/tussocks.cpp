// From `tussocks` in plants/seed-heads.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "Cheatgrass\tcount=0.62\tsize=0.42\trise=0.8\troot=0.7",
    "Japanese Forest Grass\tcount=2.6\tsize=0.45\trise=0.62\tarch=1.05\troot=1.35\tpush=0.16\tlow=3",
    "Weeping Lovegrass\tsize=0.72\tarch=1.15",
    "Wood Millet\tsize=0.5\tarch=1.5",
    "Amur Silvergrass\tcount=0",
    "Esparto Grass\tsize=0.75",
    "Pine Muhly\tsize=0.8",
    "Snow Tussock\tcount=1.15\tsize=0.72\troot=0.9\tarch=0.85\tlow=3",
    "Alpine Timothy\tcount=0.92",
    "Cogon Grass\tcount=0.72\tsize=0.4\trise=0.8\troot=4\tarch=1.5\tupright=0.5",
    "Japanese Blood Grass\tcount=0.9\tsize=0.48\trise=0.98\troot=4\tarch=1.5\tlow=9\tupright=0.35",
    "Pampas Grass\tcount=1.25\tsize=0.66\tarch=1.2",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& tussocks(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
