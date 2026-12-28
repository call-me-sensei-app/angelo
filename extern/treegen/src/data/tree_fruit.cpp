// From `specs` in plants/tree-fruit.js. Written by tools/tables.mjs.
#include "table.hpp"

namespace treegen::tables {

static const char* const rows[] = {
    "Jackfruit\tform='knobbly\tsite='trunk\tcount=26\tsize=0.52\tcolour='#a9a03c\tsecond='#6f7f2c\tgroup=2",
    "Chempedak\tform='knobbly\tsite='trunk\tcount=28\tsize=0.4\tcolour='#c59a34\tsecond='#8f7a2a\tgroup=2",
    "Durian\tform='spiny\tsite='bough\tcount=44\tsize=0.3\tcolour='#96983f\tsecond='#59682a\tgroup=1",
    "Breadfruit\tform='round\tsite='tip\tcount=34\tsize=0.21\tcolour='#9dae48\tsecond='#74883a\tgroup=1",
    "Soursop\tform='soursop\tsite='trunk\tcount=17\tsize=0.21\tcolour='#86ad4f\tsecond='#4c7433\tgroup=1",
    "Cherimoya\tform='scaled\tsite='tip\tcount=44\tsize=0.14\tcolour='#93ad62\tsecond='#66833f\tgroup=1",
    "Sugar Apple\tform='scaled\tsite='twig\tcount=54\tsize=0.07\tcolour='#b5c983\tsecond='#71904a\tgroup=1",
    "Rambutan\tform='hairy\tsite='tip\tcount=64\tsize=0.07\tcolour='#bd1c26\tsecond='#c98a44\tgroup=7",
    "Lychee\tform='bunch\tsite='tip\tcount=80\tsize=0.045\tcolour='#c8323a\tsecond='#d9775a\tgroup=13",
    "Longan\tform='bunch\tsite='tip\tcount=64\tsize=0.034\tcolour='#b08a4d\tsecond='#cdaa68\tgroup=17",
    "Mangosteen\tform='round\tsite='tip\tcount=60\tsize=0.068\tcolour='#4d1730\tsecond='#7a3446\tgroup=1",
    "Guava\tform='round\tsite='tip\tcount=60\tsize=0.075\tcolour='#b9c654\tsecond='#8fa83e\tgroup=1",
    "Strawberry Guava\tform='round\tsite='tip\tcount=90\tsize=0.036\tcolour='#a32232\tsecond='#c2603f\tgroup=1",
    "Rose Apple\tform='round\tsite='tip\tcount=60\tsize=0.05\tcolour='#e4d58c\tsecond='#d9a77c\tgroup=1",
    "Wax Apple\tform='bell\tsite='tip\tcount=75\tsize=0.075\tcolour='#c62f4a\tsecond='#eaa3a0\tgroup=4",
    "Cashew\tform='cashew\tsite='tip\tcount=110\tsize=0.095\tcolour='#d8402b\tsecond='#e6a838\tgroup=1",
    "Sapodilla\tform='round\tsite='tip\tcount=60\tsize=0.075\tcolour='#8a6440\tsecond='#6e4e32\tgroup=1",
    "Cupua\303\247u\tform='pod\tsite='tip\tcount=26\tsize=0.24\tcolour='#8a5a34\tsecond='#6d4527\tgroup=1",
    "Black Sapote\tform='round\tsite='tip\tcount=48\tsize=0.09\tcolour='#6e8a3b\tsecond='#4c662c\tgroup=1",
    "Tamarind\tform='bean\tsite='tip\tcount=80\tsize=0.13\tcolour='#8b6242\tsecond='#6e4b32\tgroup=3",
    "Carob\tform='bean\tsite='tip\tcount=60\tsize=0.17\tcolour='#4d2f24\tsecond='#36211b\tgroup=4",
    "Long-tail Cassia\tform='bean\tsite='tip\tcount=34\tsize=0.5\tcolour='#5a4231\tsecond='#3f2d22\tgroup=1",
    "Sausage Tree\tform='sausage\tsite='bough\tcount=34\tsize=0.56\tcolour='#ada07f\tsecond='#8a7c5e\tgroup=1",
    "European Rowan\tform='corymb\tsite='tip\tcount=95\tsize=0.015\tcolour='#dd3b12\tsecond='#e85a1a\tgroup=26",
    "American Mountain Ash\tform='corymb\tsite='tip\tcount=95\tsize=0.015\tcolour='#e0401c\tsecond='#e8641f\tgroup=26",
    "English Holly\tform='axil\tsite='tip\tcount=210\tsize=0.0135\tcolour='#c5131b\tsecond='#a90e18\tgroup=9",
    "American Holly\tform='axil\tsite='tip\tcount=185\tsize=0.014\tcolour='#c9191c\tsecond='#ad1119\tgroup=6",
    "Longstalk Holly\tform='stalked\tsite='tip\tcount=170\tsize=0.013\tcolour='#d8161d\tsecond='#c0131a\tgroup=3",
    "Peruvian Pepper Tree\tform='string\tsite='twig\tcount=100\tsize=0.011\tcolour='#d8465c\tsecond='#e88890\tgroup=20",
    "African Holly\tform='axil\tsite='tip\tcount=150\tsize=0.014\tcolour='#b91c1c\tsecond='#a01717\tgroup=7",
    "Lilly Pilly\tform='corymb\tsite='tip\tcount=90\tsize=0.018\tcolour='#c58fc4\tsecond='#e3c6e0\tgroup=11",
    "Broom Cluster Fig\tform='figs\tsite='trunk\tcount=46\tsize=0.052\tcolour='#a83c2c\tsecond='#a3ab4c\tgroup=18",
    "African Wild Fig\tform='figs\tsite='trunk\tcount=60\tsize=0.05\tcolour='#d08a3e\tsecond='#a3ab54\tgroup=15",
    "Purple-pod Cluster-leaf\tform='wings\tsite='twig\tcount=240\tsize=0.046\tcolour='#8c2850\tsecond='#ad4366\tgroup=5",
    "Large-fruited Bushwillow\tform='fourwing\tsite='tip\tcount=150\tsize=0.085\tcolour='#b9954f\tsecond='#9c7f3a\tgroup=2",
    "Forest Bushwillow\tform='fourwing\tsite='tip\tcount=120\tsize=0.028\tcolour='#b06a46\tsecond='#c99a62\tgroup=5",
    "River Bushwillow\tform='fourwing\tsite='tip\tcount=115\tsize=0.026\tcolour='#b08d4e\tsecond='#8a6c3a\tgroup=6",
    "Velvet Bushwillow\tform='fourwing\tsite='tip\tcount=120\tsize=0.03\tcolour='#a5713f\tsecond='#8a5a32\tgroup=5",
    "Red Bushwillow\tform='fourwing\tsite='tip\tcount=115\tsize=0.034\tcolour='#9c4c30\tsecond='#7a3a25\tgroup=5",
    "Leadwood\tform='fourwing\tsite='tip\tcount=110\tsize=0.022\tcolour='#c0b06a\tsecond='#a39452\tgroup=6",
    "Bushveld Red Balloon\tform='balloon\tsite='tip\tcount=48\tsize=0.062\tcolour='#c4322b\tsecond='#de6a4c\tgroup=3",
    "Kiaat\tform='disc\tsite='tip\tcount=150\tsize=0.125\tcolour='#c9b27a\tsecond='#7c5c34\tgroup=3",
    "Round-leaved Bloodwood\tform='disc\tsite='tip\tcount=95\tsize=0.06\tcolour='#a88d50\tsecond='#75582f\tgroup=4",
    "Spine-leaved Monkey Orange\tform='round\tsite='tip\tcount=34\tsize=0.125\tcolour='#a9b04c\tsecond='#d39a33\tgroup=1",
    "Black Monkey Orange\tform='round\tsite='tip\tcount=34\tsize=0.11\tcolour='#87a05c\tsecond='#cf9330\tgroup=1",
    "Chinese Quince\tform='egg\tsite='tip\tcount=30\tsize=0.15\tcolour='#e0c03a\tsecond='#b8ac3a\tgroup=1",
    "African Baobab\tform='pod\tsite='tip\tcount=26\tsize=0.24\tcolour='#8f8a55\tsecond='#6f6b3f\tgroup=1",
    "T\304\253toki\tform='aril\tsite='tip\tcount=120\tsize=0.023\tcolour='#d32218\tsecond='#7a5a34\tgroup=4",
    "Black Maire\tform='axil\tsite='tip\tcount=120\tsize=0.013\tcolour='#b5342a\tsecond='#cf8a2c\tgroup=5",
    "Whau\tform='burr\tsite='tip\tcount=24\tsize=0.034\tcolour='#6b4f2e\tsecond='#9a7a48\tgroup=7",
    "M\304\201hoe\tform='axil\tsite='twig\tcount=140\tsize=0.0105\tcolour='#5644b4\tsecond='#8b80d8\tgroup=9",
    "Pukatea\tform='axil\tsite='tip\tcount=60\tsize=0.012\tcolour='#7c8a48\tsecond='#a59b5a\tgroup=3",
};

static const Table& whole() {
  static const Table table(rows);
  return table;
}

const Row& tree_fruit(std::string_view name) { return whole()[name]; }

}  // namespace treegen::tables
