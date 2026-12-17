cmake_minimum_required(VERSION 3.25)
project(AI-Vocal-Studio VERSION 1.0.0 LANGUAGES CXX C)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/cmake")
include(CompilerWarnings)

# Output directories
set(CMAKE_RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
set(CMAKE_LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/lib")
set(CMAKE_ARCHIVE_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/lib")

# Core libraries
add_subdirectory(src/core)
add_subdirectory(src/pal)
add_subdirectory(src/storage)
add_subdirectory(src/models)
add_subdirectory(src/audio)
add_subdirectory(src/worker)
add_subdirectory(src/media)
add_subdirectory(src/publish)
add_subdirectory(src/ui)

# Testing
enable_testing()
add_subdirectory(tests)

# ==============================================================================
# CPack Packaging Configuration (Windows NSIS/ZIP & macOS Bundle/DMG)
# ==============================================================================
set(CPACK_PACKAGE_NAME "AI-Vocal-Studio")
set(CPACK_PACKAGE_VENDOR "AI-Vocal-Studio Contributors")
set(CPACK_PACKAGE_DESCRIPTION_SUMMARY "Native C++20 Cross-Platform AI Vocal & Karaoke Studio")
set(CPACK_PACKAGE_VERSION_MAJOR 1)
set(CPACK_PACKAGE_VERSION_MINOR 0)
set(CPACK_PACKAGE_VERSION_PATCH 0)
set(CPACK_PACKAGE_INSTALL_DIRECTORY "AI-Vocal-Studio")
set(CPACK_RESOURCE_FILE_LICENSE "${CMAKE_CURRENT_SOURCE_DIR}/LICENSE")

install(TARGETS AI-Vocal-Studio avs_worker
    RUNTIME DESTINATION bin
    BUNDLE DESTINATION .
)

install(FILES "${CMAKE_CURRENT_SOURCE_DIR}/models/manifest.v1.json"
    DESTINATION models
)

if(WIN32)
    set(CPACK_GENERATOR "ZIP;NSIS")
    set(CPACK_NSIS_PACKAGE_NAME "AI-Vocal-Studio")
    set(CPACK_NSIS_DISPLAY_NAME "AI-Vocal-Studio")
    set(CPACK_NSIS_MODIFY_PATH ON)
elseif(APPLE)
    set(CPACK_GENERATOR "DragNDrop")
    set(CPACK_DMG_VOLUME_NAME "AI-Vocal-Studio")
else()
    set(CPACK_GENERATOR "TGZ")
endif()

include(CPack)
