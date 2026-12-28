// From `woodyShrubs` in plants/woody.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "American Witch-hazel\theight=4.2\tspread=0.5\tbranches=10\tleafSize=0.25\tleaf='#d6a52c\ttips='#ffc928\tshape='bloom\tbloom='globe\tlift=0.82\tforks=6\tstart=0.08\ttwist=0.52\tbark='#6b5845",
    "American Cranberrybush\theight=3\tspread=0.48\tbranches=12\tleafSize=0.25\tleaf='#467e36\ttips='#fffff5\tshape='bloom\tbloom='lacecap\tlift=0.55\tforks=6\tstart=0.08\ttwist=0.52\tbark='#6b5845",
    "Nannyberry\theight=4.5\tspread=0.37\tbranches=13\tleafSize=0.25\tleaf='#345c2b\ttips='#27243b\tshape='bloom\tbloom='berries\tlift=0.55\tforks=6\tstart=0.08\ttwist=0.52\tbark='#6b5845\tnodes=3\tberries=4\tfruitScale=1.1",
    "American Hazelnut\theight=2.5\tspread=0.58\tbranches=9\tleafSize=0.25\tleaf='#658539\ttips='#b59b49\tshape='bloom\tbloom='berries\tlift=0.55\tforks=6\tstart=0.08\ttwist=0.52\tbark='#6b5845\tnodes=3\tberries=4\tfruitScale=1.1",
    "Pussy Willow\theight=3.6\tspread=0.43\tbranches=10\tleafSize=0.25\tleaf='#804936\ttips='#e1e0d8\tshape='bloom\tbloom='catkin\tlift=0.82\tforks=6\tstart=0.08\ttwist=0.52\tbark='#793e30",
    "Chokecherry\theight=4.8\tspread=0.42\tbranches=6\tleafSize=0.19\tleaf='#39673a\ttips='#651636\tshape='bloom\tbloom='berries\tlift=0.88\tarchitecture='vase\tforks=5\tstart=0.18\ttwist=0.69\tbark='#6b5845\tnodes=2\tberries=13\tfruitScale=0.24",
    "Gray Dogwood\theight=2.4\tspread=0.62\tbranches=12\tleafSize=0.25\tleaf='#557735\ttips='#fffce4\tshape='bloom\tbloom='berries\tlift=0.55\tforks=6\tstart=0.08\ttwist=0.52\tbark='#88837d\tnodes=3\tberries=4\tfruitScale=1.1",
    "Northern Bush-honeysuckle\theight=0.8\tspread=0.72\tbranches=13\tleafSize=0.16\tleaf='#587635\ttips='#ffd221\tshape='bloom\tbloom='trumpets\tlift=0.55\tforks=6\tstart=0.08\ttwist=0.52\tbark='#6b5845",
    "Common Ninebark\theight=2\tspread=0.43\tbranches=13\tleafSize=0.4\tleaf='#669149\ttips='#ffece4\tshape='bloom\tbloom='globe\tlift=0.44\tforks=7\tstart=0.1\ttwist=0.58\tbark='#684637\tbarkType='paper",
    "American Elderberry\theight=2.6\tspread=0.59\tbranches=11\tleafSize=0.4\tleaf='#659442\ttips='#fffce5\tshape='bloom\tbloom='flat\tlift=0.61\tforks=5\tstart=0.21\ttwist=0.47\tbark='#887361",
    "Black Chokeberry\theight=1.5\tspread=0.39\tbranches=13\tleafSize=0.4\tleaf='#609246\ttips='#221d31\tshape='bloom\tbloom='berries\tlift=0.56\tforks=5\tstart=0.12\ttwist=0.39\tnodes=1\tberries=8\tfruitScale=1.48\tbark='#493d38",
    "Winterberry\theight=2.4\tspread=0.61\tbranches=15\tleafSize=0.276\tleaf='#37552a\ttips='#d91621\tshape='bloom\tbloom='berries\tlift=0.81\tforks=6\tstart=0.08\ttwist=0.34\tnodes=4\tberries=3\tbark='#61564a",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& woody_shrubs(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
