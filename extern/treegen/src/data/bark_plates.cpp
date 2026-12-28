// From `planes` in plants/sheet-bark.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "American Sycamore\t0.0=0.62\t0.1=0.56\t0.2=0.52\t0.length=3\t1.0=1.08\t1.1=1.1\t1.2=1.14\t1.length=3\t2.0=0.92\t2.1=0.9\t2.2=0.84\t2.length=3",
    "Oriental Plane\t0.0=0.72\t0.1=0.7\t0.2=0.64\t0.length=3\t1.0=1.32\t1.1=1.27\t1.2=1.06\t1.length=3\t2.0=1.02\t2.1=1.03\t2.2=0.9\t2.length=3",
    "Sycamore Maple\t0.0=0.9\t0.1=0.91\t0.2=0.92\t0.length=3\t1.0=1.17\t1.1=1.02\t1.2=0.91\t1.length=3\t2.0=1.02\t2.1=1\t2.2=0.97\t2.length=3",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& bark_plates(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
