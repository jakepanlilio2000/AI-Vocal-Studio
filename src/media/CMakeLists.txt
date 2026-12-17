add_library(avs_media STATIC
    src/subtitle_engine.cpp
    src/video_exporter.cpp
)

target_include_directories(avs_media PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

target_link_libraries(avs_media PUBLIC
    avs_core
    avs_pal
    avs_models
    avs_audio
    avs_worker_core
)

avs_set_compiler_warnings(avs_media)

