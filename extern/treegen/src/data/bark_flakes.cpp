// From `flaked` in plants/sheet-bark.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "Lacebark Pine\t0.0=0.86\t0.1=0.95\t0.2=0.77\t0.length=3\t1.0=1.2\t1.1=1.28\t1.2=1.34\t1.length=3\t2.0=0.94\t2.1=0.82\t2.2=0.83\t2.length=3",
    "Chinese Elm\t0.0=0.86\t0.1=0.9\t0.2=0.9\t0.length=3\t1.0=1.24\t1.1=1\t1.2=0.76\t1.length=3\t2.0=0.93\t2.1=1\t2.2=0.94\t2.length=3",
    "Chinese Zelkova\t0.0=0.87\t0.1=0.9\t0.2=0.9\t0.length=3\t1.0=1.24\t1.1=0.98\t1.2=0.77\t1.length=3\t2.0=0.96\t2.1=1\t2.2=0.98\t2.length=3",
    "Japanese Stewartia\t0.0=0.85\t0.1=0.86\t0.2=0.9\t0.length=3\t1.0=1.25\t1.1=1.03\t1.2=0.84\t1.length=3\t2.0=1.02\t2.1=0.84\t2.2=0.72\t2.length=3",
    "Guava\t0.0=0.94\t0.1=0.9\t0.2=0.85\t0.length=3\t1.0=1.05\t1.1=1.16\t1.2=1.02\t1.length=3\t2.0=1.1\t2.1=0.97\t2.2=0.83\t2.length=3",
    "Strawberry Guava\t0.0=0.94\t0.1=0.9\t0.2=0.85\t0.length=3\t1.0=1.05\t1.1=1.16\t1.2=1.02\t1.length=3\t2.0=1.1\t2.1=0.97\t2.2=0.83\t2.length=3",
    "Chinese Quince\t0.0=0.88\t0.1=0.9\t0.2=0.86\t0.length=3\t1.0=1.19\t1.1=1.1\t1.2=0.84\t1.length=3\t2.0=0.88\t2.1=1\t2.2=0.8\t2.length=3",
    "Leopard Tree\t0.0=0.76\t0.1=0.78\t0.2=0.76\t0.length=3\t1.0=1.14\t1.1=1.12\t1.2=1.05\t1.length=3\t2.0=0.98\t2.1=0.98\t2.2=0.91\t2.length=3",
    "Commiphora leptophloeos\t0.0=1.13\t0.1=0.94\t0.2=0.78\t0.length=3\t1.0=0.84\t1.1=1.03\t1.2=0.82\t1.length=3\t2.0=1.02\t2.1=0.94\t2.2=0.8\t2.length=3",
    "Queensland Kauri\t0.0=1.28\t0.1=1.29\t0.2=1.36\t0.length=3\t1.0=1.32\t1.1=1.12\t1.2=0.94\t1.length=3\t2.0=1.42\t2.1=1.37\t2.2=1.35\t2.length=3",
    "Dahurian Birch\t0.0=1.27\t0.1=1.31\t0.2=1.33\t0.length=3\t1.0=0.6\t1.1=0.48\t1.2=0.42\t1.length=3\t2.0=1.06\t2.1=0.95\t2.2=0.87\t2.length=3",
    "Ant Tree\t0.0=1.3\t0.1=1.31\t0.2=1.3\t0.length=3\t1.0=1.62\t1.1=1.55\t1.2=1.38\t1.length=3\t2.0=1.44\t2.1=1.42\t2.2=1.36\t2.length=3",
    "White Kirkia\t0.0=0.9\t0.1=0.9\t0.2=0.9\t0.length=3\t1.0=1.1\t1.1=1.08\t1.2=1.03\t1.length=3\t2.0=0.99\t2.1=0.98\t2.2=0.95\t2.length=3",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& bark_flakes(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
