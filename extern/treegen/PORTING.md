# Porting TreeGen

TreeGen exists twice: in JavaScript as [ProcThreeTree](https://github.com/SamG-Coder/ProcThreeTree), and here in C++ 23.
Ported code grows the same plant: every corner and every texel. `src/rocks/rocks.cpp` and `src/plants/surfaces.cpp` show how it looks
when it is done, next to `rocks/*.js` and `plants/surfaces.js`.

## How to check

```
cd tools && npm install && cd ..
node tools/golden.mjs "Common Poppy" kind:fern:20
cmake -S . -B build && cmake --build build --config Release
build/Release/test_treegen "Common Poppy"
```

The second line writes what the JavaScript version grows into `tests/golden`, and the last one compares. Without a name
it compares everything that is there. A plant is done when the test says `ok`. The head of `golden.mjs` lists what else
it can write: plants from afar, only the pictures or the shape of all trees, and trees with settings at random.

Set `TREEGEN` to the folder `src` of a copy of ProcThreeTree to work with another version than the one on GitHub.

The C test runs without JavaScript: `ctest --test-dir build -C Release --output-on-failure`. It opens a recipe for
every species, then checks the new plants at both detail settings for repeatable meshes, indices and pictures.

To compare all 601 additions with the pinned JavaScript release, use a fresh golden folder: existing files are reused.
On a single-configuration build such as Ninja:

```
node tools/golden.mjs since:1536 "River Red Gum" "Snow Gum"
build/test_treegen 'catalog-*' "River Red Gum" "Snow Gum"
```

`since:` uses JavaScript catalog IDs. It writes close-up, balanced and alternate-seed cases. A custom `draw` in
`plants/countries` needs a matching function in `src/plants/countries`. The same function draws into a mesh or
projects onto a card. Run `node tools/tables.mjs` to regenerate the dispatch table as well as the recipes.

## What to watch for

- **Random numbers.** Their order decides the whole plant. C++ does not say in which order the arguments of a call are
  worked out, so draw each number into a variable of its own, in the order in which JavaScript does: left to right,
  also within object literals, default values and `||`.
- **three.js changes its objects in place.** `a.add(b)`, `multiplyScalar`, `lerp`, `normalize`, `sub` and
  `convertLinearToSRGB` change `a`, and everybody else who holds `a` sees it. Only `clone()` makes a copy. `V3` and
  `Colour` are values here, so look for code that relies on the change, such as a point that is scaled and used again.
- **Float32Array.** Numbers that were stored in one and are read again have lost digits. Keep those in `float`.
  Everything else is `double`.
- **Bytes.** Pictures are `Uint8ClampedArray`: write with `toByte`, and read back what was really stored.
- `x % y` keeps the sign of x: `std::fmod`. `Math.round` is `rounded`. `x ** n` of a negative x needs a whole n.
  `a ?? b` falls back on null and undefined only, `a || b` also on zero.
- `Math.max(...[])` and reading beyond the end of an array give values in JavaScript, not crashes.
- Tables of data are never typed by hand: `tools/tables.mjs` turns them into `src/data/*.cpp`, read as `Row`
  (`src/table.hpp`).

## Style

Clean, short and fast, as if it had been written in C++ from the start. Not a transcript: closures become functions or
small classes, options objects become structs with defaults, strings that pick one of many cases may stay strings.
Two spaces, lines up to 120 letters, `snake_case` for variables and members, `camelCase` for functions, `PascalCase` for
types, `_` behind private members. Comments say why, in plain words, and keep what the JavaScript comments explain. No
warnings at /W4. Nothing that is not used. Every file starts with what it holds and where it was ported from.
