# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Angelo on-device offline voice dictation helper (`Helpers/angelo_dictate[.exe]`)
# for Windows (SAPI 5.4 in-proc COM, zero external deps) and Linux (dlopen PulseAudio/ALSA
# + dlopen local offline Vosk/Whisper ASR, zero hard audio/ASR DT_NEEDED).
# On macOS, `scripts/angelo/macos/build_dictate_helper.sh` compiles `angelo_dictate.swift`.

if(WIN32)
  add_executable(angelo_dictate
    angelo_dictate_common.hh
    angelo_dictate_win.cpp
  )
  target_compile_features(angelo_dictate PRIVATE cxx_std_17)
  target_compile_definitions(angelo_dictate PRIVATE UNICODE _UNICODE WIN32_LEAN_AND_MEAN NOMINMAX)
  target_link_libraries(angelo_dictate PRIVATE ole32 oleaut32 advapi32 sapi)
  set_target_properties(angelo_dictate PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin/Helpers"
  )
elseif(UNIX AND NOT APPLE)
  find_package(Threads REQUIRED)
  add_executable(angelo_dictate
    angelo_dictate_common.hh
    angelo_dictate_linux.cpp
  )
  target_compile_features(angelo_dictate PRIVATE cxx_std_17)
  target_link_libraries(angelo_dictate PRIVATE ${CMAKE_DL_LIBS} Threads::Threads)
  set_target_properties(angelo_dictate PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin/Helpers"
  )
endif()
