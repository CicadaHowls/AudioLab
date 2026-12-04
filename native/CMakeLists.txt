cmake_minimum_required(VERSION 3.20)
project(AudioLabNative LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(audiolab_native_core STATIC
  src/biquad.cpp
  src/config_loader.cpp
  src/engine.cpp
)

target_include_directories(audiolab_native_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/src)

add_executable(audiolab_native_smoke
  src/smoke_main.cpp
)

target_link_libraries(audiolab_native_smoke PRIVATE audiolab_native_core)

if(MSVC)
  target_compile_options(audiolab_native_core PRIVATE /W4 /permissive- /EHsc)
  target_compile_options(audiolab_native_smoke PRIVATE /W4 /permissive- /EHsc)
else()
  target_compile_options(audiolab_native_core PRIVATE -Wall -Wextra -Wpedantic)
  target_compile_options(audiolab_native_smoke PRIVATE -Wall -Wextra -Wpedantic)
endif()

# Windows host experiments. WASAPI diagnostic validates engine in a Windows audio
# render path (not system-wide EQ). APO host requires WDK/APO sample libs.
option(AUDIOLAB_BUILD_WASAPI_DIAG "Build WASAPI diagnostic render host" ON)
option(AUDIOLAB_BUILD_WINDOWS_APO "Build custom Windows APO skeleton (WDK required)" OFF)

if(WIN32 AND AUDIOLAB_BUILD_WASAPI_DIAG)
  add_executable(audiolab_wasapi_diag src/wasapi_diag_main.cpp)
  target_link_libraries(audiolab_wasapi_diag PRIVATE audiolab_native_core ole32 avrt)
  target_compile_options(audiolab_wasapi_diag PRIVATE $<$<CXX_COMPILER_ID:MSVC>:/W4 /permissive- /EHsc>)

  add_executable(audiolab_capture_diag src/wasapi_capture_diag_main.cpp)
  target_link_libraries(audiolab_capture_diag PRIVATE audiolab_native_core ole32 avrt)
  target_compile_options(audiolab_capture_diag PRIVATE $<$<CXX_COMPILER_ID:MSVC>:/W4 /permissive- /EHsc>)
endif()

if(AUDIOLAB_BUILD_WINDOWS_APO)
  if(NOT WIN32)
    message(FATAL_ERROR "AUDIOLAB_BUILD_WINDOWS_APO requires Windows")
  endif()
  add_library(audiolab_apo SHARED
    apo/src/AudioLabApo.cpp
    apo/src/dllmain.cpp
    apo/AudioLabApo.def
  )
  target_include_directories(audiolab_apo PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src ${CMAKE_CURRENT_SOURCE_DIR}/apo/src)
  target_link_libraries(audiolab_apo PRIVATE audiolab_native_core ole32 ksuser)
  target_compile_definitions(audiolab_apo PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX)
  target_compile_options(audiolab_apo PRIVATE $<$<CXX_COMPILER_ID:MSVC>:/W4 /permissive- /EHsc>)
  # WDK APO base libs/headers vary by kit; these are common link candidates.
  target_link_libraries(audiolab_apo PRIVATE AudioBaseProcessingObjectV140 audiomediatypecrt mmdevapi)
  set_target_properties(audiolab_apo PROPERTIES OUTPUT_NAME "AudioLabApo")
  message(STATUS "AUDIOLAB_BUILD_WINDOWS_APO=ON: building APO scaffold (may require WDK libs present).")
endif()