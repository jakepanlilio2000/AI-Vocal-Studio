add_library(avs_core STATIC
    src/sha256.cpp
    src/ndjson_v2.cpp
    src/atomic_file.cpp
)

target_include_directories(avs_core PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

avs_set_compiler_warnings(avs_core)

if(WIN32)
    target_link_libraries(avs_core PUBLIC bcrypt)
endif()

