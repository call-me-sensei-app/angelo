// From `shrubHabits` in plants/shrub-styles.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "Lychnophora ericoides\tstout=2.3\tleggy=1",
    "Cochlospermum regium\tstout=1.3\tleggy=1",
    "Wolf Apple\tstout=1.7",
    "Dwarf Delonix\tstout=2.4\tleggy=1",
    "Golden Bell\tstout=0.8",
    "King Protea\tlight=1.3",
    "Silky Emu Bush\tlight=1.4",
    "Goji\tstout=0.62",
    "European Dewberry\ttrailing=0.45\tstout=0.8",
    "Rangiora\tstout=1.7\tleggy=1",
    "Kawakawa\tstout=1.2\tleggy=1\tzigzag=1\tjoints=1.35\ttwigs=1.9",
    "Taupata\tstout=1.3",
    "Inaka\tstout=1.1\tleggy=1",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& shrub_habits(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
