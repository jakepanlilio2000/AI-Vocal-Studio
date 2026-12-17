#if defined(_WIN32)

#include "avs/pal/paths.hpp"
#ifndef WIN32_LEAN_AND_MEAN
    #define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <shlobj.h>
#include <stdexcept>
#include <vector>

namespace avs::pal {

std::filesystem::path get_app_data_dir() {
    PWSTR path_buf = nullptr;
    HRESULT hr = SHGetKnownFolderPath(FOLDERID_LocalAppData, 0, nullptr, &path_buf);
    if (SUCCEEDED(hr) && path_buf != nullptr) {
        std::filesystem::path result(path_buf);
        CoTaskMemFree(path_buf);
        result /= "AI-Vocal-Studio";
        std::filesystem::create_directories(result);
        return result;
    }

    // Fallback to environment variable
    DWORD len = GetEnvironmentVariableW(L"LOCALAPPDATA", nullptr, 0);
    if (len > 0) {
        std::vector<wchar_t> env_buf(len);
        GetEnvironmentVariableW(L"LOCALAPPDATA", env_buf.data(), len);
        std::filesystem::path result(env_buf.data());
        result /= "AI-Vocal-Studio";
        std::filesystem::create_directories(result);
        return result;
    }

    throw std::runtime_error("Failed to determine LocalAppData directory on Windows");
}

} // namespace avs::pal

#endif

