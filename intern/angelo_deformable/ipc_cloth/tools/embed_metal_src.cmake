# SPDX-License-Identifier: MIT OR Apache-2.0
# Bundle kernels.metal + metal.h + layout.h + kernels.cu into a self-contained MSL source byte array
# so macOS builds work without Xcode's optional offline MetalToolchain (compiled once at runtime via Metal API).
file(READ "${CARD_DIR}/metal.h" _metal_h)
file(READ "${CARD_DIR}/layout.h" _layout_h)
file(READ "${CARD_DIR}/kernels.cu" _kernels_cu)
file(READ "${CARD_DIR}/kernels.metal" _kernels_metal)

# Strip #pragma once from inlined headers to keep MSL clean.
string(REPLACE "#pragma once" "// #pragma once (inlined)" _metal_h "${_metal_h}")
string(REPLACE "#pragma once" "// #pragma once (inlined)" _layout_h "${_layout_h}")

# Inline the three local includes in kernels.metal in order.
string(REPLACE "#include \"metal.h\"" "${_metal_h}" _bundled "${_kernels_metal}")
string(REPLACE "#include \"layout.h\"" "${_layout_h}" _bundled "${_bundled}")
string(REPLACE "#include \"kernels.cu\"" "${_kernels_cu}" _bundled "${_bundled}")

set(_tmp_msl "${OUT}.msl")
file(WRITE "${_tmp_msl}" "${_bundled}")
file(READ "${_tmp_msl}" _hex HEX)
string(LENGTH "${_hex}" _size)
math(EXPR _size "${_size} / 2")
string(REGEX REPLACE "([0-9a-f][0-9a-f])" "0x\\1," _bytes "${_hex}")
file(WRITE "${OUT}"
"// Auto-generated bundled MSL source for Exact IPC Metal solver.\n"
"extern const unsigned char cloth_metal_source[];\n"
"extern const unsigned long cloth_metal_source_size;\n"
"const unsigned char cloth_metal_source[] = {${_bytes}0x00};\n"
"const unsigned long cloth_metal_source_size = ${_size};\n"
)
