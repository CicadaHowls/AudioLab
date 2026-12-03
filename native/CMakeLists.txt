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

# Windows APO/endpoint host is intentionally not built by default in this spike.
# A future option can add the Windows-specific target once the WDK/signing path is selected.
option(AUDIOLAB_BUILD_WINDOWS_HOST "Build Windows audio host prototype" OFF)
if(AUDIOLAB_BUILD_WINDOWS_HOST)
  message(STATUS "AUDIOLAB_BUILD_WINDOWS_HOST=ON, but host target is not implemented yet.")
endif()