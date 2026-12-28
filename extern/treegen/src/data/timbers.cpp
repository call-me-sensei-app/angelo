// From `timbers` in cut-wood.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "oak\theart='#b48b5e\tsap='#dfcba6\tshare=0.76\tlate=0.5\tpores=0.85\trays=0.8",
    "ash\theart='#cfae7f\tsap='#e8d7b2\tshare=0.4\tlate=0.55\tpores=0.8\trays=0.2",
    "pale\theart='#d8bb8f\tsap='#ebdcbc\tshare=0.42\tlate=0.42\tpores=0\trays=0.34",
    "pine\theart='#d2a06a\tsap='#ecd7a8\tshare=0.52\tlate=1\tpores=0\trays=0.12\tresin=1",
    "spruce\theart='#e2c594\tsap='#eedcb4\tshare=0.45\tlate=0.86\tpores=0\trays=0.12\tresin=1",
    "larch\theart='#c08253\tsap='#e9d3a5\tshare=0.76\tlate=1\tpores=0\trays=0.12\tresin=1",
    "cedar\theart='#ab6643\tsap='#ecd9b1\tshare=0.82\tlate=0.72\tpores=0\trays=0.12",
    "yew\theart='#bd7440\tsap='#efe1bb\tshare=0.84\tlate=0.7\tpores=0\trays=0.1",
    "walnut\theart='#6f4f3a\tsap='#d8c4a0\tshare=0.78\tlate=0.45\tpores=0.4\trays=0.12",
    "fruit\theart='#b27650\tsap='#e7cfaa\tshare=0.72\tlate=0.42\tpores=0\trays=0.32",
    "locust\theart='#ab8d45\tsap='#e6dbab\tshare=0.86\tlate=0.55\tpores=0.8\trays=0.2",
    "gum\theart='#a45a3f\tsap='#dfc7a5\tshare=0.84\tlate=0.34\tpores=0.25\trays=0.16",
    "tropical\theart='#a5724b\tsap='#dfcba4\tshare=0.8\tlate=0.3\tpores=0.35\trays=0.16",
    "ebony\theart='#46342c\tsap='#dcc89c\tshare=0.62\tlate=0.3\tpores=0.1\trays=0.1",
    "thorn\theart='#8e5a39\tsap='#e4d09a\tshare=0.74\tlate=0.32\tpores=0.4\trays=0.2",
    "olive\theart='#a9844f\tsap='#e6d6a9\tshare=0.7\tlate=0.6\tpores=0\trays=0.1",
    "soft\theart='#cdb891\tsap='#e0d2b4\tshare=0.4\tlate=0.3\tpores=0.45\trays=0.45",
    "plain\theart='#bf9869\tsap='#e3cfa9\tshare=0.62\tlate=0.45\tpores=0.2\trays=0.25",
    "palm\theart='#ccae80\tsap='#a77c4d\tshare=0.7\tlate=0\tpores=0\trays=0\tstrands=1",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& timbers(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
