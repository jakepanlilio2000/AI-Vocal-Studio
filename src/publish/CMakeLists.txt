add_library(avs_publish STATIC
    src/oauth_pkce.cpp
    src/youtube_uploader.cpp
)

target_include_directories(avs_publish PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

target_link_libraries(avs_publish PUBLIC
    avs_core
    avs_pal
)

if(WIN32)
    target_link_libraries(avs_publish PRIVATE ws2_32)
endif()

avs_set_compiler_warnings(avs_publish)

