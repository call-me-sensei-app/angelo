// From `shrubLeaves` in plants/shrub-styles.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "Rosemary\twidth=0.2\tpairs=10\trise=0.42\ttuft=1\tneedled=1\tthin=0.46\tlengthScale=1.2\tdense=0.95",
    "Winter Heath\twidth=0.17\tpairs=9\trise=0.2\ttuft=1\tneedled=1\tthin=0.5\tlengthScale=1.45\tdense=1.05",
    "Bell Heather\twidth=0.16\tpairs=9\trise=0.2\ttuft=1\tneedled=1\tthin=0.5\tlengthScale=1.5\tdense=1.05",
    "White Arctic Heather\twidth=0.05\tscales=1\trows=17\trise=0.06\tlengthScale=1.7\tupright=2.4\tdense=1.38",
    "Silky Emu Bush\twidth=0.13\tdense=1.18",
    "Common Heath\twidth=0.18\tpairs=8\trise=0.36\ttuft=1\tneedled=1\tthin=0.6\tlengthScale=1.75\tdense=1",
    "Western Gorse\twidth=0.05\tform='lance\tlengthScale=0.95\tdense=1.18",
    "Chuquiraga jussieui\twidth=0.2\tpairs=8\trise=0.42\ttuft=1\tneedled=1\tthin=0.75\tlengthScale=1.7\tdense=0.95",
    "Lychnophora ericoides\twidth=0.055\tlengthScale=0.95\tdense=1.05\ttipSpray=1",
    "Dwarf Birch\tlengthScale=0.62\tdense=1.08",
    "Cochlospermum regium\tdense=0.6",
    "Guelder Rose\ttooth=0.028\tdense=0.95",
    "American Cranberrybush\ttooth=0.024",
    "Princess Flower\twidth=0.23\tdense=1.15",
    "Lingonberry\twidth=0.3\tlengthScale=1.05",
    "Common Cotoneaster\tform='ellipse\twidth=0.36\tlengthScale=0.76\tdense=1",
    "Mezereon\tdense=0.4",
    "Chokecherry\tdense=1.35",
    "Common Hazel\tform='elm\twidth=0.41\tribs=9\tteeth=21\tlengthScale=0.72\tdense=1.08",
    "American Witch-hazel\tform='elm\twidth=0.4\tteeth=12\tlengthScale=0.72\tdense=0.62",
    "Japanese Spicebush\tpalm='rounded\tdepth=0.34\ttooth=0\tlengthScale=0.8",
    "Native Fuchsia\twidth=0.27\tform='oblong\tlengthScale=0.72\tdense=1.1",
    "Glossy Abelia\tlengthScale=0.84\tdense=1",
    "Japanese Barberry\tlengthScale=0.8\tdense=1",
    "Common Snowberry\tlengthScale=0.88\tdense=1.1",
    "German Broom\twidth=0.17\tform='lance\tlengthScale=0.82\tdense=1.25",
    "Coastal Rosemary\tlengthScale=0.8\tdense=1.15",
    "Red Elderberry\tcompound=1\tslender=0.4\tpetiolule=0.03\ttooth=0.12\tlengthScale=1.15",
    "Dog Rose\tcompound=1\tslender=0.44\tpetiolule=0.03\ttooth=0.14\tlengthScale=1.1",
    "Leadplant\tcompound=1\tslender=0.33\tpetiolule=0.02\tpairs=9\tlengthScale=1.35\tdense=0.9",
    "Red Sesbania\tcompound=1\tslender=0.3\tpetiolule=0.02\tpairs=9\tlengthScale=1.25\tdense=0.8",
    "Candle Bush\tcompound=1\tslender=0.36\tpetiolule=0.03\tpairs=8\tlengthScale=1.75\tdense=0.62",
    "Indian Indigo\tcompound=1\tslender=0.38\tpetiolule=0.03\tlengthScale=1.05",
    "Cape Honeysuckle\tcompound=1\tslender=0.42\tpetiolule=0.03\ttooth=0.12",
    "Brazilian Ragwort\tcompound=1\tslender=0.26\tpetiolule=0.03\ttooth=0.2",
    "Sickle Bush\tdivided=1\tfinePinnules=1\tpairs=6\tpinnae=10",
    "Fairy Duster\tdivided=1\tfinePinnules=1\tpairs=3\tpinnae=9\tdense=0.62",
    "Cerrado Powder Puff\tdivided=1\tfinePinnules=1\tpairs=4\tpinnae=12",
    "Mimosa tenuiflora\tdivided=1\tfinePinnules=1\tpairs=5\tpinnae=10\tdense=0.8",
    "Sunshine Wattle\tdivided=1\tfinePinnules=1\tpairs=5\tpinnae=8",
    "Dwarf Delonix\tdivided=1\tfinePinnules=1\tpairs=6\tpinnae=8\tlengthScale=1.3",
    "Scalesia helleri\tdivided=1\tlobedPinnae=1\tpairs=4\tpinnae=4",
    "Lecocarpus pinnatifidus\tcompound=1\tslender=0.4\tpetiolule=0\twidth=0.3\tpairs=5\ttooth=0.1\tlengthScale=1.7",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& shrub_leaves(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
