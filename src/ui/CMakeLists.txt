add_library(avs_ui STATIC
    src/project_ingest_view.cpp
    src/mixer_workspace_view.cpp
    src/model_manager_dialog.cpp
    src/lyric_editor_view.cpp
    src/preview_export_dialog.cpp
    src/youtube_publish_dialog.cpp
    src/studio_window.cpp
)

target_include_directories(avs_ui PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
    "${CMAKE_CURRENT_SOURCE_DIR}/include/avs/ui/qt_compat"
)

target_link_libraries(avs_ui PUBLIC
    avs_core
    avs_pal
    avs_storage
    avs_audio
    avs_models
    avs_media
    avs_publish
)

avs_set_compiler_warnings(avs_ui)

add_executable(AI-Vocal-Studio
    src/main.cpp
)

target_include_directories(AI-Vocal-Studio PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
    "${CMAKE_CURRENT_SOURCE_DIR}/include/avs/ui/qt_compat"
)

target_link_libraries(AI-Vocal-Studio PRIVATE
    avs_ui
)

avs_set_compiler_warnings(AI-Vocal-Studio)

