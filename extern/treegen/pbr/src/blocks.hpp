// Block compression, so that a renderer can hand the maps to the card as they are: BC3 keeps colour and alpha in a
// byte a texel, BC5 the two channels of a normal in a byte. A quarter of the memory of plain bytes.
#pragma once
#include <cstdint>
#include <vector>

namespace treegen::pbr {

// Bytes of one compressed level: 16 for every block of 4 x 4 texels, padded at the edges.
inline size_t blockBytes(uint32_t width, uint32_t height) { return size_t((width + 3) / 4) * ((height + 3) / 4) * 16; }

// Compresses one level of `width` x `height` red, green, blue, alpha bytes and appends it to `out`.
void compressBc3(const uint8_t* rgba, uint32_t width, uint32_t height, std::vector<uint8_t>& out);
void compressBc5(const uint8_t* rgba, uint32_t width, uint32_t height, std::vector<uint8_t>& out);

}  // namespace treegen::pbr
