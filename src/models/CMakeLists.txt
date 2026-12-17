add_library(avs_models STATIC
    src/model_manifest.cpp
    src/model_downloader.cpp
    src/model_manager.cpp
)

target_include_directories(avs_models PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

target_link_libraries(avs_models PUBLIC
    avs_core
    avs_pal
)

if(WIN32)
    target_link_libraries(avs_models PUBLIC winhttp ws2_32)
endif()

avs_set_compiler_warnings(avs_models)

