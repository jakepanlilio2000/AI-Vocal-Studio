add_library(sqlite3_amalgamation STATIC
    "${CMAKE_CURRENT_SOURCE_DIR}/../../vendor/sqlite3/sqlite3.c"
)
target_include_directories(sqlite3_amalgamation PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/../../vendor/sqlite3"
)
if(MSVC)
    target_compile_options(sqlite3_amalgamation PRIVATE /W0)
else()
    target_compile_options(sqlite3_amalgamation PRIVATE -w)
endif()

add_library(avs_storage STATIC
    src/sqlite_store.cpp
    src/project_repository.cpp
    src/lyric_repository.cpp
)

target_include_directories(avs_storage PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

target_link_libraries(avs_storage PUBLIC
    avs_core
    avs_pal
    sqlite3_amalgamation
)

avs_set_compiler_warnings(avs_storage)

