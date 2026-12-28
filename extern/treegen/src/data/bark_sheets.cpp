// From `skins` in plants/sheet-bark.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "Yellow Birch\tstyle='curl\tacross=4\talong=17\tshed=0.42\tunder.0=0.76\tunder.1=0.64\tunder.2=0.48\tunder.length=3\tlip.0=1.24\tlip.1=1.21\tlip.2=1.13\tlip.length=3\tcontrast=1.15",
    "Dahurian Birch\tstyle='curl\tacross=4\talong=11\tshed=0.6\tunder.0=0.83\tunder.1=0.6\tunder.2=0.47\tunder.length=3\tlip.0=1.17\tlip.1=1.15\tlip.2=1.12\tlip.length=3\tcontrast=1.3",
    "Manchurian Birch\tstyle='curl\tacross=3\talong=10\tshed=0.42\tunder.0=0.98\tunder.1=0.72\tunder.2=0.52\tunder.length=3\tlip.0=1.12\tlip.1=1.1\tlip.2=1.06\tlip.length=3\tcontrast=0.95",
    "Broad-leaved Paperbark\tstyle='layers\tacross=9\talong=2\tshed=0.4\tunder.0=0.98\tunder.1=0.79\tunder.2=0.6\tunder.length=3\tlip.0=1.09\tlip.1=1.09\tlip.2=1.08\tlip.length=3\tcontrast=1.1",
    "Narrow-leaved Paperbark\tstyle='layers\tacross=11\talong=2\tshed=0.42\tunder.0=0.9\tunder.1=0.78\tunder.2=0.65\tunder.length=3\tlip.0=1.1\tlip.1=1.1\tlip.2=1.08\tlip.length=3\tcontrast=1.1",
    "Coastal Tea Tree\tstyle='layers\tacross=13\talong=2\tshed=0.45\tunder.0=0.88\tunder.1=0.77\tunder.2=0.66\tunder.length=3\tlip.0=1.1\tlip.1=1.08\tlip.2=1.04\tlip.length=3\tcontrast=1",
    "Paperbark Maple\tstyle='sheet\tacross=5\talong=5\tshed=0.38\tunder.0=0.77\tunder.1=0.72\tunder.2=0.72\tunder.length=3\tlip.0=1.24\tlip.1=1.42\tlip.2=1.5\tlip.length=3\tcontrast=1",
    "Andean Polylepis\tstyle='layers\tacross=10\talong=3\tshed=0.45\tunder.0=0.72\tunder.1=0.58\tunder.2=0.52\tunder.length=3\tlip.0=1.2\tlip.1=1.34\tlip.2=1.4\tlip.length=3\tcontrast=1.3",
    "Polylepis\tstyle='layers\tacross=10\talong=3\tshed=0.45\tunder.0=0.74\tunder.1=0.62\tunder.2=0.55\tunder.length=3\tlip.0=1.17\tlip.1=1.28\tlip.2=1.33\tlip.length=3\tcontrast=1.3",
    "Polylepis reticulata\tstyle='layers\tacross=10\talong=3\tshed=0.45\tunder.0=0.74\tunder.1=0.62\tunder.2=0.55\tunder.length=3\tlip.0=1.17\tlip.1=1.28\tlip.2=1.33\tlip.length=3\tcontrast=1.3",
    "Polylepis incana\tstyle='layers\tacross=10\talong=3\tshed=0.45\tunder.0=0.74\tunder.1=0.62\tunder.2=0.55\tunder.length=3\tlip.0=1.17\tlip.1=1.28\tlip.2=1.33\tlip.length=3\tcontrast=1.3",
    "Polylepis pauta\tstyle='layers\tacross=10\talong=3\tshed=0.45\tunder.0=0.74\tunder.1=0.62\tunder.2=0.55\tunder.length=3\tlip.0=1.17\tlip.1=1.28\tlip.2=1.33\tlip.length=3\tcontrast=1.3",
    "Strawberry Tree\tstyle='layers\tacross=14\talong=4\tshed=0.42\tunder.0=1.12\tunder.1=0.79\tunder.2=0.62\tunder.length=3\tlip.0=1.08\tlip.1=1.06\tlip.2=1.04\tlip.length=3\tcontrast=1",
    "Gumbo Limbo\tstyle='sheet\tacross=5\talong=5\tshed=0.3\tunder.0=0.62\tunder.1=0.9\tunder.2=0.79\tunder.length=3\tlip.0=1.24\tlip.1=1.42\tlip.2=1.48\tlip.length=3\tcontrast=1",
    "Amburana cearensis\tstyle='sheet\tacross=5\talong=5\tshed=0.36\tunder.0=0.9\tunder.1=1.03\tunder.2=0.92\tunder.length=3\tlip.0=1.22\tlip.1=1.35\tlip.2=1.38\tlip.length=3\tcontrast=1",
    "Gugal\tstyle='sheet\tacross=4\talong=4\tshed=0.4\tunder.0=0.78\tunder.1=1.02\tunder.2=0.8\tunder.length=3\tlip.0=1.17\tlip.1=1.2\tlip.2=1.15\tlip.length=3\tcontrast=1",
    "Common Parsley Tree\tstyle='sheet\tacross=5\talong=5\tshed=0.35\tunder.0=0.87\tunder.1=0.78\tunder.2=0.76\tunder.length=3\tlip.0=1.2\tlip.1=1.26\tlip.2=1.24\tlip.length=3\tcontrast=1",
    "Blue Thorn\tstyle='sheet\tacross=5\talong=5\tshed=0.38\tunder.0=0.83\tunder.1=0.75\tunder.2=0.61\tunder.length=3\tlip.0=1.13\tlip.1=1.12\tlip.2=1.06\tlip.length=3\tcontrast=1",
    "Three-hook Thorn\tstyle='sheet\tacross=5\talong=6\tshed=0.4\tunder.0=0.78\tunder.1=0.71\tunder.2=0.6\tunder.length=3\tlip.0=1.15\tlip.1=1.13\tlip.2=1.06\tlip.length=3\tcontrast=1",
    "Paperbark Thorn\tstyle='sheet\tacross=6\talong=5\tshed=0.42\tunder.0=0.79\tunder.1=0.72\tunder.2=0.61\tunder.length=3\tlip.0=1.13\tlip.1=1.12\tlip.2=1.06\tlip.length=3\tcontrast=1",
    "Paperbark Albizia\tstyle='sheet\tacross=4\talong=3\tshed=0.45\tunder.0=1.16\tunder.1=1.17\tunder.2=1.16\tunder.length=3\tlip.0=0.87\tlip.1=0.65\tlip.2=0.49\tlip.length=3\tcontrast=1",
    "Peeling Plane\tstyle='sheet\tacross=4\talong=3\tshed=0.42\tunder.0=0.6\tunder.1=0.47\tunder.2=0.37\tunder.length=3\tlip.0=1.2\tlip.1=1.17\tlip.2=1.1\tlip.length=3\tcontrast=1",
    "Velvet Corkwood\tstyle='sheet\tacross=5\talong=5\tshed=0.27\tunder.0=0.84\tunder.1=0.92\tunder.2=0.75\tunder.length=3\tlip.0=1.12\tlip.1=1.11\tlip.2=1.05\tlip.length=3\tcontrast=1",
    "Tall Corkwood\tstyle='sheet\tacross=5\talong=5\tshed=0.38\tunder.0=0.68\tunder.1=0.84\tunder.2=0.58\tunder.length=3\tlip.0=1.17\tlip.1=1.12\tlip.2=1\tlip.length=3\tcontrast=1",
    "Glossy-leaved Corkwood\tstyle='sheet\tacross=5\talong=5\tshed=0.3\tunder.0=0.76\tunder.1=0.86\tunder.2=0.68\tunder.length=3\tlip.0=1.16\tlip.1=1.12\tlip.2=1.02\tlip.length=3\tcontrast=1",
    "Satin-bark Corkwood\tstyle='sheet\tacross=4\talong=4\tshed=0.25\tunder.0=0.79\tunder.1=0.9\tunder.2=0.7\tunder.length=3\tlip.0=1.1\tlip.1=1.08\tlip.2=1.02\tlip.length=3\tcontrast=0.8",
    "Copper-stem Corkwood\tstyle='sheet\tacross=5\talong=5\tshed=0.45\tunder.0=0.45\tunder.1=0.8\tunder.2=0.72\tunder.length=3\tlip.0=1.2\tlip.1=1.24\tlip.2=1.16\tlip.length=3\tcontrast=1",
    "African Myrrh\tstyle='sheet\tacross=5\talong=5\tshed=0.27\tunder.0=0.77\tunder.1=0.86\tunder.2=0.68\tunder.length=3\tlip.0=1.15\tlip.1=1.12\tlip.2=1.07\tlip.length=3\tcontrast=0.8",
    "K\304\201nuka\tstyle='layers\tacross=12\talong=2\tshed=0.6\tunder.0=0.66\tunder.1=0.56\tunder.2=0.48\tunder.length=3\tlip.0=1.32\tlip.1=1.3\tlip.2=1.24\tlip.length=3\tcontrast=1.7",
    "Mountain Holly\tstyle='layers\tacross=8\talong=6\tshed=0.5\tunder.0=0.82\tunder.1=0.76\tunder.2=0.68\tunder.length=3\tlip.0=1.2\tlip.1=1.2\tlip.2=1.18\tlip.length=3\tcontrast=1.35",
    "Green Corkwood\tstyle='sheet\tacross=7\talong=7\tshed=0.62\tunder.0=0.83\tunder.1=0.98\tunder.2=0.73\tunder.length=3\tlip.0=1.7\tlip.1=1.33\tlip.2=1.12\tlip.length=3\tcontrast=1",
    "Kawaka\tstyle='layers\tacross=9\talong=2\tshed=0.36\tunder.0=1.2\tunder.1=0.78\tunder.2=0.52\tunder.length=3\tlip.0=1.1\tlip.1=1.12\tlip.2=1.12\tlip.length=3\tcontrast=1.1",
    "P\304\201hautea\tstyle='layers\tacross=11\talong=2\tshed=0.4\tunder.0=1.02\tunder.1=0.74\tunder.2=0.6\tunder.length=3\tlip.0=1.16\tlip.1=1.2\tlip.2=1.2\tlip.length=3\tcontrast=1.15",
    "Hall\342\200\231s T\305\215tara\tstyle='layers\tacross=13\talong=5\tshed=0.36\tunder.0=0.94\tunder.1=0.68\tunder.2=0.56\tunder.length=3\tlip.0=1.1\tlip.1=1.12\tlip.2=1.1\tlip.length=3\tcontrast=0.9",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& bark_sheets(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
