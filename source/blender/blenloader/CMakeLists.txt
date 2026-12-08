# SPDX-FileCopyrightText: 2006 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  PUBLIC .
  ../editors/include
  ../makesrna

  # RNA_prototypes.hh
  ${CMAKE_BINARY_DIR}/source/blender/makesrna
)

set(INC_SYS
)

set(SRC
  ${CMAKE_SOURCE_DIR}/release/datafiles/userdef/userdef_default_theme.c
  intern/asset_source_paths.cc
  intern/blend_validate.cc
  intern/metadata_scan.cc
  intern/readblenentry.cc
  intern/readfile.cc
  intern/readfile_tempload.cc
  intern/undofile.cc
  intern/versioning_250.cc
  intern/versioning_260.cc
  intern/versioning_270.cc
  intern/versioning_280.cc
  intern/versioning_290.cc
  intern/versioning_300.cc
  intern/versioning_400.cc
  intern/versioning_401.cc
  intern/versioning_402.cc
  intern/versioning_403.cc
  intern/versioning_404.cc
  intern/versioning_405.cc
  intern/versioning_500.cc
  intern/versioning_501.cc
  intern/versioning_502.cc
  intern/versioning_503.cc
  intern/versioning_common.cc
  intern/versioning_defaults.cc
  intern/versioning_dna.cc
  intern/versioning_legacy.cc
  intern/versioning_angelo_gpu_backend.hh
  intern/versioning_userdef.cc
  intern/writefile.cc

  BLO_asset_source_paths.hh
  BLO_blend_validate.hh
  BLO_metadata_scan.hh
  BLO_read_write.hh
  BLO_readfile.hh
  BLO_undofile.hh
  BLO_userdef_default.h
  BLO_writefile.hh
  versioning_common.hh
  intern/checkpoint_write_context.hh
  intern/readfile.hh
  intern/metadata_scan_dna.hh
  intern/metadata_scan_reader.hh
  intern/writefile.hh
  intern/writefile_compression.hh
)

set(LIB
  PRIVATE bf::animrig
  PRIVATE bf::asset_system
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PUBLIC bf::blenloader_core
  PRIVATE bf::blentranslation
  PRIVATE bf::bmesh
  PRIVATE bf::depsgraph
  PRIVATE bf::dna
  PRIVATE bf::draw
  PRIVATE bf::gpu
  PRIVATE bf::imbuf
  PRIVATE bf::imbuf::movie
  PRIVATE bf::intern::clog
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::intern::memutil
  PRIVATE bf::nodes
  PRIVATE bf::render
  PRIVATE bf::sequencer
  PRIVATE bf::windowmanager
  PRIVATE bf::extern::xxhash
  PRIVATE bf::dependencies::zstd
  PRIVATE bf::dependencies::zlib
)

if(WITH_BUILDINFO)
  add_definitions(-DWITH_BUILDINFO)
endif()

if(WITH_CODEC_FFMPEG)
  add_definitions(-DWITH_FFMPEG)
endif()

if(WITH_ALEMBIC)
  list(APPEND INC
    ../io/alembic
  )
  add_definitions(-DWITH_ALEMBIC)
endif()

blender_add_lib(bf_blenloader "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")
add_library(bf::blenloader ALIAS bf_blenloader)

# RNA_prototypes.hh
add_dependencies(bf_blenloader bf_rna)

if(WITH_GTESTS)
  set_property(SOURCE
    intern/writefile.cc
    tests/writefile_checkpoint_binding_test.cc
    tests/writefile_descriptor_test.cc
    tests/writefile_identity_test.cc
    APPEND PROPERTY COMPILE_DEFINITIONS WITH_GTESTS
  )
  # Utility functions for test also used by other tests.
  set(TEST_UTIL_SRC
    tests/blendfile_loading_base_test.cc
    tests/blendfile_loading_base_test.h
  )
  set(TEST_UTIL_INC
    ${INC}
    ../../../tests/gtests
    ../../../intern/ghost
  )
  set(TEST_UTIL_INC_SYS
    ${INC_SYS}
    ${CMAKE_SOURCE_DIR}/extern/gtest/include
  )
  set(TEST_UTIL_LIB
    ${LIB}
    PRIVATE bf::blenfont
    bf_blenloader
    PRIVATE bf::dependencies::gflags
    PRIVATE bf::dependencies::glog
  )
  blender_add_lib(bf_blenloader_test_util "${TEST_UTIL_SRC}" "${TEST_UTIL_INC}" "${TEST_UTIL_INC_SYS}" "${TEST_UTIL_LIB}")

  # Actual `blenloader` tests.
  set(TEST_SRC
    intern/asset_source_paths_test.cc
    tests/blendfile_load_test.cc
    tests/readfile_instancing_cycle_test.cc
    tests/metadata_scan_dna_test.cc
    tests/metadata_scan_test.cc
    tests/readfile_collection_duplicates_test.cc
    tests/readfile_checkpoint_tokens_test.cc
    tests/readfile_expected_identity_test.cc
    tests/readfile_undo_library_names_test.cc
    tests/undofile_slab_test.cc
    tests/versioning_angelo_gpu_backend_test.cc
    tests/writefile_compression_test.cc
    tests/writefile_copybuffer_linked_embedded_test.cc
    tests/writefile_descriptor_test.cc
    tests/writefile_checkpoint_binding_test.cc
    tests/writefile_checkpoint_context_test.cc
    tests/writefile_durable_test.cc
    tests/writefile_identity_test.cc
    tests/writefile_mem_budget_test.cc
    tests/writefile_undo_window_test.cc
    tests/writefile_temporary_link_test.cc
  )
  set(TEST_LIB
    ${LIB}
    bf_blenloader
    bf_blenloader_test_util
  )
  blender_add_test_suite_lib(blenloader "${TEST_SRC}" "${INC}" "${INC_SYS}" "${TEST_LIB}")
endif()

if(WITH_EXPERIMENTAL_FEATURES)
  add_definitions(-DWITH_EXPERIMENTAL_FEATURES)
endif()
