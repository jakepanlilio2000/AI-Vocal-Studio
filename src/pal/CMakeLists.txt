add_library(avs_pal STATIC
    src/paths.cpp
    src/secret_store.cpp
    src/secret_store_mock.cpp
    src/process_supervisor.cpp
    src/hw_caps.cpp
)

target_include_directories(avs_pal PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

target_link_libraries(avs_pal PUBLIC avs_core)
avs_set_compiler_warnings(avs_pal)

if(WIN32)
    target_sources(avs_pal PRIVATE
        src/paths_win.cpp
        src/secret_store_win.cpp
        src/process_supervisor_win.cpp
    )
    target_link_libraries(avs_pal PUBLIC advapi32 crypt32)
elseif(APPLE)
    target_sources(avs_pal PRIVATE
        src/paths_mac.cpp
        src/secret_store_mac.cpp
        src/process_supervisor_mac.cpp
    )
    target_link_libraries(avs_pal PUBLIC "-framework Security" "-framework CoreFoundation")
endif()

