# PBR materials for what TreeGen grows: a library of its own that uses only treegen.h. See README.md.
add_library(treegen_pbr SHARED src/api.cpp src/blocks.cpp src/finish.cpp src/material.cpp src/water.cpp src/blocks.hpp
                               src/finish.hpp src/material.hpp include/treegen/pbr.h)
target_include_directories(treegen_pbr PUBLIC include)
target_compile_definitions(treegen_pbr PRIVATE TG_PBR_BUILD)
set_target_properties(treegen_pbr PROPERTIES CXX_VISIBILITY_PRESET hidden)
target_link_libraries(treegen_pbr PUBLIC treegen)
if(MSVC)
  target_compile_options(treegen_pbr PRIVATE /W4 /permissive- /utf-8 /fp:precise)
else()
  target_compile_options(treegen_pbr PRIVATE -Wall -Wextra -ffp-contract=off)
endif()

if(TREEGEN_SAMPLES)
  add_executable(pbr_maps samples/pbr_maps.c)
  target_link_libraries(pbr_maps PRIVATE treegen_pbr)
endif()

if(TREEGEN_TESTS)
  add_executable(test_pbr tests/test_pbr.cpp)
  target_link_libraries(test_pbr PRIVATE treegen_pbr)
endif()
