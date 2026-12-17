add_library(avs_audio STATIC
    src/mix_f64_hardclip.cpp
    src/ab_rms_matcher.cpp
    src/audio_transport.cpp
    src/null_clock_transport.cpp
)

target_include_directories(avs_audio PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

target_link_libraries(avs_audio PUBLIC
    avs_core
    avs_pal
)

if(WIN32)
    target_sources(avs_audio PRIVATE
        src/windows/wasapi_transport.cpp
    )
    target_link_libraries(avs_audio PUBLIC
        ole32
        avrt
    )
elseif(APPLE)
    target_sources(avs_audio PRIVATE
        src/mac/coreaudio_transport.cpp
    )
    target_link_libraries(avs_audio PUBLIC
        "-framework AudioToolbox"
        "-framework CoreAudio"
    )
endif()

avs_set_compiler_warnings(avs_audio)

