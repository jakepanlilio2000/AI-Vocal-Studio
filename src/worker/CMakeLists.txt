add_library(avs_worker_core STATIC
    src/worker_protocol.cpp
    src/qualification.cpp
    src/onnx_separator.cpp
    src/whisper_transcriber.cpp
    src/worker_client.cpp
)

target_include_directories(avs_worker_core PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

target_link_libraries(avs_worker_core PUBLIC
    avs_core
    avs_pal
)

avs_set_compiler_warnings(avs_worker_core)

add_executable(avs_worker
    src/main.cpp
)

target_include_directories(avs_worker PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

target_link_libraries(avs_worker PRIVATE
    avs_worker_core
    avs_core
    avs_pal
)

avs_set_compiler_warnings(avs_worker)

