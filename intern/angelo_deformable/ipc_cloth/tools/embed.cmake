# SPDX-License-Identifier: MIT OR Apache-2.0
# cmake -DIN=kernels.metallib -DOUT=metal.cpp -P embed.cmake: the compiled kernels as part of the library
file(READ ${IN} bytes HEX)
string(LENGTH "${bytes}" size)
math(EXPR size "${size} / 2")
string(REGEX REPLACE "([0-9a-f][0-9a-f])" "0x\\1," bytes "${bytes}")
file(WRITE ${OUT} "// Made from kernels.metal.\nextern const unsigned char cloth_metal[];\nextern const unsigned long cloth_metal_size;\nconst unsigned char cloth_metal[] = {${bytes}};\nconst unsigned long cloth_metal_size = ${size};\n")
