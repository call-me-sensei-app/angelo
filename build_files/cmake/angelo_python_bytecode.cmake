# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Nothing is written inside the installed app (doc/angelo/releasing.rst, "Nothing is written inside
# the app"). Angelo's own interpreter keeps its bytecode in a per-user cache folder
# (`source/blender/python/intern/bpy_interface_pycache.cc`), and the bundled `sitecustomize.py` sends
# a child interpreter's there too, or writes none. A child that bypasses `sitecustomize` (pip's
# isolated build, a `sitecustomize` on PYTHONPATH, a venv, `-S`, `-W`) would still write next to the
# sources, so this install step precompiles the whole bundled library and Blender's scripts with the
# installed interpreter (`build_files/utils/angelo_python_bytecode.py`): checked hash-based .pyc that
# such a child reads and never rewrites. Unchanged modules are skipped on an incremental install.
#
# Include after `angelo_identity.cmake`; `source/creator/CMakeLists.txt` calls
# `angelo_install_python_bytecode()` after the bundled Python, its packages and the scripts are installed.

set(ANGELO_PYTHON_BYTECODE_SCRIPT "${CMAKE_SOURCE_DIR}/build_files/utils/angelo_python_bytecode.py")
set(ANGELO_PRUNE_BUNDLE_SCRIPT "${CMAKE_SOURCE_DIR}/scripts/angelo/prune_app_bundle.py")
set(ANGELO_PACK_COMPONENTS_SCRIPT "${CMAKE_SOURCE_DIR}/scripts/angelo/pack_optional_components.py")

# `angelo_install_python_bytecode(<python executable relative to the install prefix>)`.
function(angelo_install_python_bytecode python_relative)
  install(
    CODE "\
set(_angelo_root \"\${CMAKE_INSTALL_PREFIX}\")\n\
if(DEFINED ENV{DESTDIR})\n\
  set(_angelo_root \"\$ENV{DESTDIR}\${_angelo_root}\")\n\
endif()\n\
set(_angelo_python \"\${_angelo_root}/${python_relative}\")\n\
if(NOT EXISTS \"\${_angelo_python}\")\n\
  message(STATUS \"Angelo bytecode: no bundled Python at \${_angelo_python}, skipped\")\n\
else()\n\
  execute_process(\n\
    COMMAND \"\${_angelo_python}\" -I -B \"${ANGELO_PYTHON_BYTECODE_SCRIPT}\" --seal\n\
    RESULT_VARIABLE _angelo_result\n\
  )\n\
  if(NOT _angelo_result EQUAL 0)\n\
    message(FATAL_ERROR \"Angelo bytecode: \${_angelo_python} failed (\${_angelo_result})\")\n\
  endif()\n\
endif()\n\
"
  )
endfunction()

# `angelo_prune_installed_bundle(<python executable relative to the install prefix>)`.
# Runs `prune_app_bundle.py --apply --skip-strip` on non-Debug release installs (including CPack
# staging, right after `angelo_install_python_bytecode` compiles checked-hash bytecode and before
# `CPACK_PRE_BUILD_SCRIPTS` signs staged PE files).
function(angelo_prune_installed_bundle python_relative)
  install(
    CODE "\
if(\"\${CMAKE_INSTALL_CONFIG_NAME}\" STREQUAL \"Debug\")\n\
  message(STATUS \"Angelo bundle prune: skipped for Debug install\")\n\
else()\n\
  set(_angelo_root \"\${CMAKE_INSTALL_PREFIX}\")\n\
  if(DEFINED ENV{DESTDIR})\n\
    set(_angelo_root \"\$ENV{DESTDIR}\${_angelo_root}\")\n\
  endif()\n\
  set(_angelo_python \"\${_angelo_root}/${python_relative}\")\n\
  if(NOT EXISTS \"\${_angelo_python}\")\n\
    message(STATUS \"Angelo bundle prune: no bundled Python at \${_angelo_python}, skipped\")\n\
  else()\n\
    execute_process(\n\
      COMMAND \"\${_angelo_python}\" -I -B \"${ANGELO_PRUNE_BUNDLE_SCRIPT}\" \"\${_angelo_root}\" --apply --skip-strip\n\
      RESULT_VARIABLE _angelo_prune_result\n\
    )\n\
    if(NOT _angelo_prune_result EQUAL 0)\n\
      message(FATAL_ERROR \"Angelo bundle prune: prune_app_bundle.py failed (\${_angelo_prune_result})\")\n\
    endif()\n\
  endif()\n\
endif()\n\
"
  )
endfunction()

# `angelo_pack_optional_components(<python_relative> <platform_key> <out_dir> <strip_gpu>)`.
# Archives optional non-English locales (and on Windows/Linux, CUDA/OptiX & HIP/HIP RT kernel blobs)
# into `<out_dir>`, writes `component_packs_manifest.json` into the bundled addon, and removes only
# the archived per-machine payloads from the installed tree (including CPack staging).
function(angelo_pack_optional_components python_relative platform_key out_dir strip_gpu)
  set(_gpu_flag "")
  if(strip_gpu)
    set(_gpu_flag " --strip-gpu-kernels")
  endif()
  install(
    CODE "\
if(\"\${CMAKE_INSTALL_CONFIG_NAME}\" STREQUAL \"Debug\")\n\
  message(STATUS \"Angelo optional component packs: skipped for Debug install\")\n\
else()\n\
  set(_angelo_root \"\${CMAKE_INSTALL_PREFIX}\")\n\
  if(DEFINED ENV{DESTDIR})\n\
    set(_angelo_root \"\$ENV{DESTDIR}\${_angelo_root}\")\n\
  endif()\n\
  set(_angelo_python \"\${_angelo_root}/${python_relative}\")\n\
  if(NOT EXISTS \"\${_angelo_python}\")\n\
    message(STATUS \"Angelo optional component packs: no bundled Python at \${_angelo_python}, skipped\")\n\
  else()\n\
    execute_process(\n\
      COMMAND \"\${_angelo_python}\" -I -B \"${ANGELO_PACK_COMPONENTS_SCRIPT}\" pack \"\${_angelo_root}\" --out-dir \"${out_dir}\" --platform \"${platform_key}\" --strip-locales${_gpu_flag} --write-addon-manifest\n\
      RESULT_VARIABLE _angelo_pack_result\n\
    )\n\
    if(NOT _angelo_pack_result EQUAL 0)\n\
      message(FATAL_ERROR \"Angelo optional component packs: pack_optional_components.py failed (\${_angelo_pack_result})\")\n\
    endif()\n\
  endif()\n\
endif()\n\
"
  )
endfunction()
