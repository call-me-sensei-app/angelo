// From `australianCrowns` in plants/australian-trees.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "River Red Gum\tarms=5\theight=0.78\treach=0.64\tdrop=0.28\tbend=0.94\tadultLength=0.19",
    "Snow Gum\tarms=3\theight=0.69\treach=0.46\tdrop=0.14\tbend=1.26\tbasal=1\tadultLength=0.15",
    "Jarrah\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.13",
    "Yellow Box\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.11",
    "Blakely\342\200\231s Red Gum\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.15",
    "Sydney Red Gum\tarms=4\theight=0.72\treach=0.5\tdrop=0.24\tbend=1.19\tadultLength=0.15",
    "Mountain Ash Eucalypt\tarms=3\theight=0.865\treach=0.38\tdrop=0.175\tbend=0.24\tadultLength=0.17",
    "Ghost Gum\tarms=3\theight=0.79\treach=0.51\tdrop=0.21\tbend=0.66\tadultLength=0.12",
    "Red Mallee\tarms=7\theight=0.69\treach=0.72\tdrop=0.25\tbend=0.66\tbasal=1\tadultLength=0.1",
    "Tasmanian Blue Gum\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.24",
    "Mugga Ironbark\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.12",
    "Red Stringybark\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.13",
    "Scribbly Gum\tarms=4\theight=0.72\treach=0.5\tdrop=0.24\tbend=1.19\tadultLength=0.15",
    "Spotted Gum\tarms=3\theight=0.865\treach=0.38\tdrop=0.175\tbend=0.24\tadultLength=0.17",
    "Manna Gum\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.17",
    "Alpine Ash\tarms=3\theight=0.865\treach=0.38\tdrop=0.175\tbend=0.24\tadultLength=0.17",
    "Karri\tarms=3\theight=0.865\treach=0.38\tdrop=0.175\tbend=0.24\tadultLength=0.13",
    "Messmate\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.16",
    "Blackbutt\tarms=3\theight=0.865\treach=0.38\tdrop=0.175\tbend=0.24\tadultLength=0.15",
    "Tallowwood\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.12",
    "Sydney Blue Gum\tarms=3\theight=0.865\treach=0.38\tdrop=0.175\tbend=0.24\tadultLength=0.16",
    "Grey Ironbark\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.13",
    "Broad-leaved Ironbark\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.13",
    "Yellow Gum\tarms=5\theight=0.73\treach=0.55\tdrop=0.21\tbend=1\tadultLength=0.15",
    "Candlebark\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.13",
    "Mountain Grey Gum\tarms=3\theight=0.865\treach=0.38\tdrop=0.175\tbend=0.24\tadultLength=0.16",
    "Swamp Gum\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.12",
    "Black Box\tarms=4\theight=0.72\treach=0.5\tdrop=0.24\tbend=1.19\tadultLength=0.14",
    "White Box\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.14",
    "Grey Box\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.12",
    "Forest Red Gum\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.17",
    "Rose Gum\tarms=3\theight=0.865\treach=0.38\tdrop=0.175\tbend=0.24\tadultLength=0.17",
    "Mountain Gum\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.15",
    "Brown Stringybark\tarms=4\theight=0.72\treach=0.5\tdrop=0.24\tbend=1.19\tadultLength=0.13",
    "Narrow-leaved Peppermint\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.12",
    "Broad-leaved Peppermint\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.14",
    "Red Tingle\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.11",
    "Wandoo\tarms=4\theight=0.72\treach=0.5\tdrop=0.24\tbend=1.19\tadultLength=0.12",
    "Coral Gum\tarms=5\theight=0.74\treach=0.43\tdrop=0.22\tbend=0.55\tfill=1\tadultLength=0.12",
    "Salmon Gum\tarms=4\theight=0.8\treach=0.52\tdrop=0.13\tbend=0.61\tadultLength=0.1",
    "Sugar Gum\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39\tadultLength=0.12",
    "Red Flowering Gum\tarms=5\theight=0.78\treach=0.41\tdrop=0.35\tbend=0.76\tfill=1\tadultLength=0.15",
    "Lemon-scented Gum\tarms=3\theight=0.865\treach=0.38\tdrop=0.175\tbend=0.24\tadultLength=0.17",
    "Red Bloodwood\tarms=4\theight=0.78\treach=0.49\tdrop=0.23\tbend=0.8\tadultLength=0.14",
    "Marri\tarms=5\theight=0.73\treach=0.55\tdrop=0.21\tbend=1\tadultLength=0.15",
    "Dwarf Apple\tarms=5\theight=0.71\treach=0.42\tdrop=0.18\tbend=0.68\tbasal=1\tfill=1\tadultLength=0.1",
    "Rough-barked Apple\tarms=5\theight=0.73\treach=0.55\tdrop=0.21\tbend=1\tadultLength=0.14",
    "Yellow Tingle\tarms=3\theight=0.865\treach=0.38\tdrop=0.175\tbend=0.24\tadultLength=0.11",
    "Moreton Bay Fig\tarms=6\theight=0.71\treach=0.55\tdrop=0.33\tbend=0.69\tfill=1",
    "Golden Wattle\tarms=5\theight=0.74\treach=0.43\tdrop=0.22\tbend=0.55\tfill=1",
    "Coast Banksia\tarms=5\theight=0.74\treach=0.43\tdrop=0.22\tbend=0.55\tfill=1",
    "Broad-leaved Paperbark\tarms=3\theight=0.82\treach=0.32\tdrop=0.13\tbend=0.48\tfill=1",
    "Illawarra Flame Tree\tarms=5\theight=0.74\treach=0.43\tdrop=0.22\tbend=0.55\tfill=1",
    "Mulga\tarms=4\theight=0.7\treach=0.41\tdrop=0.15\tbend=0.54\tfill=1",
    "Australian Boab\tarms=4\theight=0.61\treach=0.48\tdrop=0.1\tbend=0.94",
    "Old Man Banksia\tarms=4\theight=0.72\treach=0.47\tdrop=0.21\tbend=1.14\tfill=1",
    "Lilly Pilly\tarms=5\theight=0.74\treach=0.43\tdrop=0.22\tbend=0.55\tfill=1",
    "Silver Wattle\tarms=5\theight=0.74\treach=0.43\tdrop=0.22\tbend=0.55\tfill=1",
    "Coastal Tea Tree\tarms=4\theight=0.64\treach=0.51\tdrop=0.18\tbend=1.4\tbasal=1\tfill=1",
    "Narrow-leaved Paperbark\tarms=5\theight=0.71\treach=0.42\tdrop=0.18\tbend=0.68\tbasal=1\tfill=1",
    "Silky Oak\tarms=3\theight=0.825\treach=0.42\tdrop=0.21\tbend=0.39",
    "Firewood Banksia\tarms=5\theight=0.74\treach=0.43\tdrop=0.22\tbend=0.55\tfill=1",
    "Blackwood\tarms=5\theight=0.74\treach=0.43\tdrop=0.22\tbend=0.55\tfill=1",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& scaffolds(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
