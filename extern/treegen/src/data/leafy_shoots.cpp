// From `leafyShoots` in plants/seed-heads.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "Common Reed\tshoots=17\ttall.0=0.66\ttall.1=0.86\ttall.length=2\ttilt=0.06\tleaves=9\tfrom=0.2\tleaf.0=0.21\tleaf.1=0.0062\tleaf.2=0.3\tleaf.length=3\tangle=0.72\tstem=0.0036\troot=0.34",
    "Amur Silvergrass\tshoots=27\ttall.0=0.5\ttall.1=0.74\ttall.length=2\ttilt=0.09\tleaves=8\tfrom=0.1\tleaf.0=0.32\tleaf.1=0.0062\tleaf.2=0.75\tleaf.length=3\tangle=0.62\tstem=0.0032\troot=0.36",
    "Frost Grass\tshoots=18\ttall.0=0.6\ttall.1=0.82\ttall.length=2\ttilt=0.13\tleaves=7\tfrom=0.08\tleaf.0=0.25\tleaf.1=0.0085\tleaf.2=0.3\tleaf.length=3\tangle=1.12\tstem=0.0026\troot=0.26",
    "Kuma Bamboo\tshoots=27\ttall.0=0.42\ttall.1=0.84\ttall.length=2\ttilt=0.16\tleaves=7\tfrom=0.06\tfan=1\tleaf.0=0.33\tleaf.1=0.023\tleaf.2=0.24\tleaf.length=3\tangle=1.02\tstem=0.0028\troot=0.6\tmargin='#fffbe6\tshape=0.45\tlight=1.3",
    "Basketgrass\tshoots=34\trunner=0.86\ttall.0=0.4\ttall.1=0.68\ttall.length=2\ttilt=0.85\tleaves=7\tfrom=0.05\tleaf.0=0.25\tleaf.1=0.021\tleaf.2=0.3\tleaf.length=3\tangle=1.1\tstem=0.0034\tshape=0.62\twave=0.12",
    "Seashore Paspalum\tshoots=60\trunner=0.92\ttall.0=0.24\ttall.1=0.52\ttall.length=2\ttilt=0.45\tleaves=7\tfrom=0.1\tleaf.0=0.34\tleaf.1=0.0075\tleaf.2=0.12\tleaf.length=3\tangle=0.72\tstem=0.0052",
    "Seashore Dropseed\tshoots=38\trunner=0.88\ttall.0=0.42\ttall.1=0.8\ttall.length=2\ttilt=0.16\tleaves=7\tfrom=0.1\tleaf.0=0.25\tleaf.1=0.0066\tleaf.2=0.08\tleaf.length=3\tangle=0.72\tstem=0.003",
    "Beach Spinifex\tshoots=48\trunner=0.92\ttuft=4\ttall.0=0.1\ttall.1=0.2\ttall.length=2\ttilt=0.5\tleaves=9\tfrom=0\tleaf.0=0.78\tleaf.1=0.0058\tleaf.2=0.5\tleaf.length=3\tangle=0.5\tstem=0.005\tropes=0.0036\tshape=0.26\tlight=1.4\told=0.06",
    "Water Paspalum\tshoots=26\trunner=0.92\ttall.0=0.4\ttall.1=0.72\ttall.length=2\ttilt=0.45\tleaves=7\tfrom=0.16\tleaf.0=0.36\tleaf.1=0.0145\tleaf.2=0.4\tleaf.length=3\tangle=0.9\tstem=0.0058\tropes=0.0042",
    "West Indian Marsh Grass\tshoots=34\ttall.0=0.6\ttall.1=0.86\ttall.length=2\ttilt=0.3\tleaves=7\tfrom=0.2\tleaf.0=0.27\tleaf.1=0.0135\tleaf.2=0.4\tleaf.length=3\tangle=0.72\tstem=0.0052\troot=0.55",
    "Echinolaena inflexa\tshoots=52\ttall.0=0.42\ttall.1=0.84\ttall.length=2\ttilt=0.42\tleaves=7\tfrom=0.12\tleaf.0=0.17\tleaf.1=0.0115\tleaf.2=0.12\tleaf.length=3\tangle=0.95\tstem=0.0028\troot=0.62",
    "Stinkgrass\tshoots=20\ttall.0=0.42\ttall.1=0.8\ttall.length=2\ttilt=0.72\tleaves=4\tfrom=0.1\tleaf.0=0.3\tleaf.1=0.0068\tleaf.2=0.4\tleaf.length=3\tangle=0.7\tstem=0.0034\troot=0.12\ttufted=0.35",
    "Molasses Grass\tshoots=46\ttall.0=0.4\ttall.1=0.78\ttall.length=2\ttilt=0.52\tleaves=6\tfrom=0.12\tleaf.0=0.21\tleaf.1=0.0072\tleaf.2=0.4\tleaf.length=3\tangle=0.9\tstem=0.0022\troot=0.6\ttufted=0.25",
    "Wood Millet\tshoots=15\ttall.0=0.4\ttall.1=0.7\ttall.length=2\ttilt=0.2\tleaves=4\tfrom=0.18\tleaf.0=0.3\tleaf.1=0.0076\tleaf.2=0.75\tleaf.length=3\tangle=0.75\tstem=0.0026\troot=0.4\ttufted=0.42",
    "Big Bluestem\tshoots=12\ttall.0=0.42\ttall.1=0.62\ttall.length=2\ttilt=0.12\tleaves=5\tfrom=0.1\tleaf.0=0.28\tleaf.1=0.0042\tleaf.2=0.8\tleaf.length=3\tangle=0.6\tstem=0.0022\troot=0.3\ttufted=0.8",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& leafy_shoots(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
